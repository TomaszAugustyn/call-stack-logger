#!/usr/bin/env python3
"""Converts a call-stack-logger trace into Chrome Trace Event JSON for ui.perfetto.dev.

    python3 cslg_to_perfetto.py trace.out            # writes trace.out.perfetto.json
    python3 cslg_to_perfetto.py trace.out -o run.json

The most recent run of the trace, with the worker files of that run, becomes
one process (pid 1) with one track per thread. Every call is a complete event
("ph": "X") when its duration is known, else a begin/end pair; every `!!` line
is an instant event. The frames that were still `[  pending ]` when a thread's
trace ended get a begin event and no end: the viewer draws them fading out to
the right, as slices that did not end. Open the file at https://ui.perfetto.dev
(drag it into the page) for a zoomable timeline.

Times are approximate below one millisecond: the trace's timestamps have
millisecond resolution, so a call's start is known to the millisecond while
its duration (from the LOG_ELAPSED column) is exact. Where the rounded start
times conflict with the nesting (a child seeming to start before or end after
its parent), the nesting wins, times are adjusted by the smallest amount, and
the trace's own values are kept in `args`. No two starts or ends of one thread
share a timestamp: a call starts at least one nanosecond after its parent and
after the call before it, so the nesting follows from the times alone and does
not depend on the order in which a viewer handles equal timestamps. Standard
library only; the logic is the function to_perfetto(path, output) -> summary
line.
"""

import argparse
import json
import os
import sys

try:
    from . import cslg_trace as trace
except ImportError:  # run as a plain script, not as part of the package
    sys.dont_write_bytecode = True  # the exported file is the only thing this script writes
    import cslg_trace as trace

PID = 1
STEP_NS = 1  # the smallest distance between two starts or ends of one thread
READ_COST = (50, 7.5)  # seconds for 1000 MB of trace, and memory as a multiple of the trace's size (cslg_trace)
ABOUT = ("Converted from a call-stack-logger trace by runtime-eyes. Start times come from the "
         "trace's millisecond timestamps, durations from its LOG_ELAPSED column; where the two "
         "conflicted with the nesting, times were adjusted minimally and the trace's values kept in "
         "args (ts_in_trace, duration_in_trace). Starts and ends of one thread are at least one "
         "nanosecond apart, so the nesting does not depend on how a viewer orders equal timestamps. "
         "Frames still [  pending ] when their thread's trace ended have a begin event and no end "
         "event (args.pending); Perfetto draws them fading out to the right. Frames an exception or "
         "longjmp left carry args.left_by.")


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


def _open_at_end(run):
    """The frames that were still pending when the thread's trace ended, as a set of ids.

    These are the callers of the run's last line (and the last line itself when it
    is a call), from the outermost one down, for as long as each is `[  pending ]`.
    They get a begin event and no end event. Perfetto keeps such a slice as one
    that did not end and draws it fading out to the right, which is what a pending
    frame is: the function had not returned when the process ended. The walk stops
    at the first caller that is not pending, because an open slice inside a slice
    that ended would be drawn running out of it. A pending frame that later lines
    follow (they are outside its subtree) is not in this set either; it ends
    where those lines begin."""
    if not run.lines:
        return set()
    chain = []
    line = run.lines[-1]
    while line is not None:
        if not line.is_event:
            chain.append(line)
        line = line.parent
    still_open = set()
    for frame in reversed(chain):  # outermost first
        if frame.status != "pending":
            break
        still_open.add(id(frame))
    return still_open


def _thread_events(run, tid, t0_ms, events, counters):
    """Place one thread's lines on the timeline, nesting preserved, and append the events.

    All arithmetic is in integer nanoseconds relative to the run's first timestamp.
    The lines are walked in the trace's order, and every start, end and event gets
    a time strictly later than the one before it on this thread:

    - a line starts at its millisecond timestamp, or one nanosecond after the
      previous start or end when that is later (the timestamps are rounded to the
      millisecond, so most lines of a busy millisecond are placed this way);
    - a call with a known duration ends after that duration, or one nanosecond
      after its last child's end when the children ran past it;
    - a call without one ends at the first later line outside its subtree, or at
      the thread's last timestamp, and not earlier than one nanosecond after
      everything inside it;
    - a frame that was still pending when the thread's trace ended does not end
      at all: it gets a begin event only (see _open_at_end).

    The strict order is what makes the tree in the viewer equal the tree in the
    trace. Viewers do not keep the file's order for events with equal timestamps:
    Perfetto handles an end event first, then complete events (longest first),
    then begin and instant events. A pending frame (a begin event) that started
    in the same nanosecond as its completed first child (a complete event) was
    therefore opened after the child and drawn inside it. With every boundary at
    a time of its own, no such tie exists."""
    hints = _end_hints(run)
    still_open = _open_at_end(run)
    starts = {}
    last = -STEP_NS  # the latest start, end or event placed so far on this thread
    placed = []  # (ts_ns, event): strictly increasing ts for begin, end and instant events

    def line_ns(ts_ms):
        return (ts_ms - t0_ms) * 1_000_000

    stack = [(root, 0) for root in reversed(run.roots)]  # (line, 0 = enter, 1 = leave)
    while stack:
        line, phase = stack.pop()
        if phase == 0:
            begin = max(line_ns(line.ts_ms), last + STEP_NS)
            last = begin
            if line.is_event:
                placed.append((begin, _instant(line, begin, tid)))
                counters["events"] += 1
                continue
            starts[id(line)] = begin
            stack.append((line, 1))
            stack.extend((child, 0) for child in reversed(line.children))
            continue
        begin = starts[id(line)]
        args = {"caller": line.site or "?"}
        if begin != line_ns(line.ts_ms):
            args["ts_in_trace"] = trace.ms_text(line.ts_ms)
        if line.left_by:
            args["left_by"] = line.left_by
        if line.duration_ns is not None:
            finish = begin + line.duration_ns
            if finish <= last:  # the calls inside ran past the rounded end: extend minimally
                finish = last + STEP_NS
                args["duration_in_trace"] = line.field.strip() if line.field else "%d ns" % line.duration_ns
            placed.append((begin, {"name": line.name, "cat": "call", "ph": "X", "ts": _us(begin),
                                   "dur": _us(finish - begin), "pid": PID, "tid": tid, "args": args}))
        else:
            if line.status == "pending":
                args["pending"] = True
                counters["pending"] += 1
            elif line.status == "saturated":
                args["duration_in_trace"] = line.field.strip()
            placed.append((begin, {"name": line.name, "cat": "call", "ph": "B", "ts": _us(begin),
                                   "pid": PID, "tid": tid, "args": args}))
            if id(line) in still_open:  # nothing follows on this thread but its callers, open as well
                counters["calls"] += 1
                continue
            finish = max(line_ns(hints[id(line)]), last + STEP_NS)
            placed.append((finish, {"name": line.name, "cat": "call", "ph": "E", "ts": _us(finish),
                                    "pid": PID, "tid": tid}))
        counters["calls"] += 1
        last = finish
    placed.sort(key=lambda item: item[0])
    events.extend(item[1] for item in placed)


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
        # A new file is created for its owner only, as the library creates the trace
        # itself (mode 0600): the export holds the same function names, paths and
        # exception messages. An existing file keeps the mode it has.
        descriptor = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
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
        "values are kept in args. Starts and ends of one thread are at least one nanosecond "
        "apart, so the tree in the viewer is the tree of the trace. A frame that was still "
        "[  pending ] when its thread's trace ended has no end: the viewer draws it fading out "
        "to the right.")
    parser.add_argument("path", help="a trace file, or a directory holding exactly one trace")
    parser.add_argument("-o", "--output", default=None, metavar="OUTPUT",
                        help="the file to write (default: <trace>.perfetto.json next to the trace); "
                        "a new file is readable by its owner only, like the trace")
    args = parser.parse_args(argv)
    warning = trace.large_trace_warning(args.path, READ_COST)
    if warning:  # before the read, so that it is there when the read takes long or is stopped
        print("cslg_to_perfetto: " + warning, file=sys.stderr, flush=True)
    try:
        print(to_perfetto(args.path, args.output))
    except trace.TraceError as error:
        print("cslg_to_perfetto: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
