#!/usr/bin/env python3
"""Converts a call-stack-logger trace into Chrome Trace Event JSON for ui.perfetto.dev.

    python3 cslg_to_perfetto.py trace.out            # writes trace.out.perfetto.json
    python3 cslg_to_perfetto.py trace.out -o run.json

The most recent run of the trace, with the worker files of that run, becomes
one process (pid 1) with one track per thread. Every call is a complete event
("ph": "X") when its duration is known, else a begin/end pair; every `!!` line
is an instant event. Open the file at https://ui.perfetto.dev (drag it into the
page) for a zoomable timeline.

Times are approximate below one millisecond: the trace's timestamps have
millisecond resolution, so a call's start is known to the millisecond while
its duration (from the LOG_ELAPSED column) is exact. Where the rounded start
times conflict with the nesting (a child seeming to start before or end after
its parent), the nesting wins, times are adjusted by the smallest amount, and
the trace's own values are kept in `args`. Standard library only; the logic
is the function to_perfetto(path, output) -> summary line.
"""

import argparse
import json
import os
import sys

try:
    from . import cslg_trace as trace
except ImportError:  # run as a plain script, not as part of the package
    import cslg_trace as trace

PID = 1
NUDGE_NS = 1  # one nanosecond: keeps an end strictly after the ends inside it
ABOUT = ("Converted from a call-stack-logger trace by runtime-eyes. Start times come from the "
         "trace's millisecond timestamps, durations from its LOG_ELAPSED column; where the two "
         "conflicted with the nesting, times were adjusted minimally and the trace's values kept in "
         "args (ts_in_trace, duration_in_trace). Frames still [  pending ] end at the thread's last "
         "timestamp (args.pending); frames an exception or longjmp left carry args.left_by.")


def _us(ns):
    """Nanoseconds -> the microseconds the format wants, with 3 decimals."""
    return ns / 1000.0


def _end_hints(run):
    """For every call line: the timestamp (ms) of the first later line outside its subtree,
    or the run's last timestamp. The end of a frame without a known duration."""
    hints = {}
    last_ts = run.last_ts_ms
    open_frames = []
    for line in run.lines:
        while open_frames and open_frames[-1].depth >= line.depth:
            hints[id(open_frames.pop())] = line.ts_ms
        if not line.is_event:
            open_frames.append(line)
    for frame in open_frames:
        hints[id(frame)] = last_ts
    return hints


def _thread_events(run, tid, t0_ms, events, counters):
    """Place one thread's lines on the timeline, nesting preserved, and append the events.

    All arithmetic is in integer nanoseconds relative to the run's first timestamp,
    so that a sibling's start meets the previous sibling's end exactly. A frame
    starts at its line's timestamp, or later when its parent or the previous
    sibling ends later (the timestamps are rounded to the millisecond). A frame
    with a known duration ends after that duration, or at its last child's end
    plus one nanosecond when the children ran past it; a frame without one ends
    at the first later line outside its subtree, or at the thread's last
    timestamp (a pending frame), and never before one nanosecond after its own
    start and its children's ends. The events are appended sorted by time, a
    parent before the children that start with it and an end before a sibling
    that starts where it ended, so that a viewer which keeps the file's order for
    equal timestamps nests them as the trace does."""
    hints = _end_hints(run)
    start = {}
    cursor = {}  # the end of the last child placed under a frame (None: the roots)
    placed = []  # (ts_ns, rank, order, event); rank 0 ends a frame, 1 starts one

    def line_ns(ts_ms):
        return (ts_ms - t0_ms) * 1_000_000

    order = 0
    stack = [(root, 0) for root in reversed(run.roots)]  # (line, 0 = enter, 1 = leave)
    while stack:
        line, phase = stack.pop()
        parent = line.parent
        slot = id(parent) if parent is not None else None
        if phase == 0:
            lower = cursor.get(slot, start.get(slot, 0))
            begin = max(line_ns(line.ts_ms), lower)
            start[id(line)] = (begin, order)
            order += 1
            if line.is_event:
                placed.append((begin, 1, order, _instant(line, begin, tid)))
                cursor[slot] = begin
                counters["events"] += 1
                continue
            cursor[id(line)] = begin
            stack.append((line, 1))
            stack.extend((child, 0) for child in reversed(line.children))
            continue
        begin, rank = start[id(line)]
        inner_end = cursor[id(line)]
        args = {"caller": line.site or "?"}
        if begin != line_ns(line.ts_ms):
            args["ts_in_trace"] = trace.ms_text(line.ts_ms)
        if line.left_by:
            args["left_by"] = line.left_by
        if line.duration_ns is not None:
            finish = begin + line.duration_ns
            if finish < inner_end:  # the children ran past the rounded end: extend minimally
                finish = inner_end + NUDGE_NS
                args["duration_in_trace"] = line.field.strip() if line.field else "%d ns" % line.duration_ns
            placed.append((begin, 1, rank, {"name": line.name, "cat": "call", "ph": "X", "ts": _us(begin),
                                            "dur": _us(finish - begin), "pid": PID, "tid": tid, "args": args}))
        else:
            if line.status == "pending":
                args["pending"] = True
                counters["pending"] += 1
            elif line.status == "saturated":
                args["duration_in_trace"] = line.field.strip()
            finish = max(line_ns(hints[id(line)]), inner_end)
            if finish <= max(inner_end, begin):
                finish = max(inner_end, begin) + NUDGE_NS
            placed.append((begin, 1, rank, {"name": line.name, "cat": "call", "ph": "B", "ts": _us(begin),
                                            "pid": PID, "tid": tid, "args": args}))
            placed.append((finish, 0, rank, {"name": line.name, "cat": "call", "ph": "E", "ts": _us(finish),
                                             "pid": PID, "tid": tid}))
        counters["calls"] += 1
        cursor[slot] = finish
    placed.sort(key=lambda item: item[:3])
    events.extend(item[3] for item in placed)


def _instant(line, ts_ns, tid):
    args = {"type": line.type_name or "", "message": line.message if line.message is not None else "",
            "site": line.site or ""}
    if line.detail and not line.site:
        args["detail"] = line.detail
    name = line.event + (" " + line.type_name if line.type_name else "")
    return {"name": name, "cat": "exception", "ph": "i", "s": "t", "ts": _us(ts_ns),
            "pid": PID, "tid": tid, "args": args}


def to_perfetto(path, output=None):
    """Write the JSON for the most recent run of `path`; return a one-line summary."""
    if os.path.isdir(path):
        files = trace.find_trace_files(path)
        if len(files) == 1:
            path = files[0][0]
        elif not files:
            raise trace.TraceError("no call-stack-logger trace files in %s" % path)
        else:
            raise trace.TraceError("%s holds %d trace files; give one of them: %s" % (
                path, len(files), ", ".join(os.path.basename(f) for f, _ in files)))
    selection = trace.select_latest_run(path)
    runs = selection.runs
    out_path = output or selection.path + ".perfetto.json"
    t0 = min(run.first_ts_ms for run in runs if run.first_ts_ms is not None)
    program = os.path.basename(selection.path)
    events = [{"name": "process_name", "ph": "M", "pid": PID, "tid": 0, "args": {"name": program}}]
    counters = {"calls": 0, "events": 0, "pending": 0}
    for index, run in enumerate(runs):
        tid = run.thread_id if run.thread_id is not None else index + 1
        label = "main thread" if run is selection.run else "thread %d" % tid
        events.append({"name": "thread_name", "ph": "M", "pid": PID, "tid": tid,
                       "args": {"name": "%s (%s)" % (label, os.path.basename(run.file))}})
        events.append({"name": "thread_sort_index", "ph": "M", "pid": PID, "tid": tid,
                       "args": {"sort_index": index}})
        _thread_events(run, tid, t0, events, counters)
    document = {
        "displayTimeUnit": "ms",
        "traceEvents": events,
        "otherData": {
            "source": os.path.abspath(selection.path),
            "run": selection.run.start_text,
            "threads": len(runs),
            "about": ABOUT,
        },
    }
    try:
        with open(out_path, "w", encoding="utf-8") as handle:
            # dumps() runs the C encoder; dump() streams through the Python one, 10x slower
            handle.write(json.dumps(document, separators=(",", ":")))
            handle.write("\n")
    except OSError as error:
        raise trace.TraceError("cannot write %s: %s" % (out_path, error.strerror or error))
    return ("Wrote %s: %d calls, %d exception events, %d frames still pending, %d thread%s; "
            "open it at https://ui.perfetto.dev" % (
                out_path, counters["calls"], counters["events"], counters["pending"],
                len(runs), "" if len(runs) == 1 else "s"))


def main(argv=None, prog=None):
    parser = argparse.ArgumentParser(
        prog=prog or os.path.basename(sys.argv[0]),
        description="Convert the most recent run of a call-stack-logger trace (with the worker "
        "files of that run) into Chrome Trace Event JSON, the timeline format that "
        "https://ui.perfetto.dev opens. One track per thread; a call is a complete event when its "
        "duration is known, else a begin/end pair; a !! line is an instant event with its type, "
        "message and site in args.",
        epilog="Times are approximate below one millisecond: the trace's timestamps have "
        "millisecond resolution, durations (LOG_ELAPSED) are exact. Where rounded times conflict "
        "with the nesting, the nesting wins, times are adjusted minimally and the trace's own "
        "values are kept in args.")
    parser.add_argument("path", help="a trace file, or a directory holding exactly one trace")
    parser.add_argument("-o", "--output", default=None, metavar="OUTPUT",
                        help="the file to write (default: <trace>.perfetto.json next to the trace)")
    args = parser.parse_args(argv)
    try:
        print(to_perfetto(args.path, args.output))
    except trace.TraceError as error:
        print("cslg_to_perfetto: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
