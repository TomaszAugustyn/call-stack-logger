#!/usr/bin/env python3
"""Shows what was running when a traced program ended, and what ended it.

Reads the most recent run of a call-stack-logger trace (with the worker files of
that run) and prints: the frames still `[  pending ]`, innermost first, each with
its call site; the `!! terminate` line and the throw before it, if any; the last
30 lines of that thread; one line per other thread. A run that returned
normally gets one sentence, and its exception events if it has any. For a
directory, one such block per trace whose latest run ended with frames still
active, then one line per trace that returned normally.

    python3 cslg_crash_tail.py trace.out
    python3 cslg_crash_tail.py /path/to/traces/
    python3 cslg_crash_tail.py trace.out --full-names

A frame that was not the first call from its call site says so: `call 4 from
this line` after three calls from that line that came before it, in the same
activation of the caller. It is a count of calls; which loop pass or input item
that is, only the source can tell.

`[  pending ]` means the function had not returned when the process ended. That
happens after a crash, but also after exit(), abort(), a failed assert or a
signal, so the output says "frames active when the process ended", not "crash".
Names and call sites are printed in a short form (cslg_names: `std::string`
for the `basic_string` spelling, no default template arguments, call sites
relative to the project's directory); the lines under the first say so,
and `--full-names` prints the trace's own text. Standard library only; the
logic is the function crash_tail(path, full_names=False) -> str.
"""

import argparse
import os
import sys

try:
    from . import cslg_names as names
    from . import cslg_trace as trace
except ImportError:  # run as a plain script, not as part of the package
    sys.dont_write_bytecode = True  # a reader leaves nothing behind, not even Python's cache of these modules
    import cslg_names as names
    import cslg_trace as trace

TAIL_LINES = 30
READ_COST = (25, 4.5)  # seconds for 1000 MB of trace, and memory as a multiple of the trace's size (cslg_trace)
INNERMOST_SHOWN = 20  # of a long chain of pending frames: the innermost ...
OUTERMOST_SHOWN = 4  # ... and the outermost frames; the middle is counted
OTHER_THREADS_SHOWN = 8

NO_DURATION_COLUMN = (
    "This trace has no duration column (the program was built without "
    "-DLOG_ELAPSED=ON), so the frames still active at the end cannot be told "
    "from frames that returned. Rebuild with -DLOG_ELAPSED=ON for that; what "
    "the trace does show follows."
)
RETURNED_NORMALLY = "the program returned normally; no frames were active at the end"
NO_EXCEPTION_EVENTS = "The run holds no exception event. A build without LOG_EXCEPTIONS records none."
# The same, where the trace itself shows that the build records them.
NO_EXCEPTION_EVENTS_RECORDED = ("The run holds no exception event, and its build records them: %s the mark `!_` or "
                                "`~_`, which only a build with LOG_EXCEPTIONS writes.")
# Printed under the active frames when one of them carries a count.
CALL_COUNT_LEGEND = (
    "  (call N from this line: the Nth time the caller called this function from that "
    "line, within this one call of the caller; a frame without the note was the first. "
    "A count of calls, not of loop passes or input items.)"
)
# Frames were active and no exception ended the run: the trace cannot say what
# did, the exit status of the run can.
_LEFT_BEHIND = ("Frames were still active, which a signal (SIGSEGV, SIGABRT, ...), exit(), abort() "
                "or a failed assert leaves behind.")
_EXIT_STATUS = (
    "  The exit status of the run tells which: above 128 a signal ended it (`kill -l "
    "<status>` prints its name; 139 is SIGSEGV, 134 is SIGABRT from abort(), a failed "
    "assert or an exception nothing caught), a lower status is the program's own exit "
    "code. A sanitizer or a signal handler of the program reports its own status instead "
    "(AddressSanitizer: 1)."
)
# The run holds no exception line and no marked frame: the build may not record exceptions at all.
ENDED_WITHOUT_TERMINATE = (
    "  no terminate line: no uncaught exception was recorded, and the trace does not say "
    "whether this build records exceptions (only a build with -DLOG_EXCEPTIONS=ON does). " + _LEFT_BEHIND,
    _EXIT_STATUS,
)
# The run holds exception lines or marked frames, so the build records exceptions.
ENDED_WITHOUT_TERMINATE_RECORDED = (
    "  no terminate line: this build records exceptions, and no uncaught one ended the run. " + _LEFT_BEHIND,
    _EXIT_STATUS,
)
_EVENT_PLURALS = (("throw", "throws"), ("rethrow", "rethrows"), ("catch", "catches"), ("terminate", "terminate lines"))


def crash_tail(path, full_names=False):
    """The report for one trace file (main or worker file) or for a directory.

    Standard-library type names and call sites are printed in their short form
    (cslg_names); `full_names` prints them as the trace has them.
    """
    if os.path.isdir(path):
        return _directory_report(path, full_names)
    selection = trace.select_latest_run(path)
    return "\n".join(_report(selection, full_names))


def _thread_label(run, selection):
    return selection.label(run)


def _order_threads(selection):
    """The thread to report first: the one with a terminate line, else the one
    whose last line is the latest; then the others, main first."""
    runs = selection.runs

    def last_key(run):
        last = run.lines[-1] if run.lines else None
        return (last.ts_ms if last else -1, last.number if last else -1)

    first = None
    for run in runs:
        if run.terminate_line() is not None:
            first = run
            break
    if first is None:
        first = max(runs, key=last_key)
    return [first] + [run for run in runs if run is not first]


# Which call from its call site each frame was, as {id(frame): N}. The digest's
# list of matching calls counts the same way, so the function lives in cslg_trace.
call_ordinals = trace.call_ordinals


def _pending_lines(frames, short):
    """The pending frames innermost first, a long chain shortened in the middle.

    A frame that was not the first call from its call site says which one it
    was: three calls of a loop that returned and a fourth that did not read
    `call 4 from this line`. The trace holds this in the lines before the
    frame; counting them here saves the reader the counting.
    """
    out = []
    if len(frames) <= INNERMOST_SHOWN + OUTERMOST_SHOWN + 1:
        shown = frames
        skipped = 0
    else:
        shown = frames[:INNERMOST_SHOWN] + frames[-OUTERMOST_SHOWN:]
        skipped = len(frames) - len(shown)
    ordinals = call_ordinals(shown)
    counts_shown = False
    for index, frame in enumerate(shown):
        if skipped and index == INNERMOST_SHOWN:
            out.append("  ... (%d more frames between)" % skipped)
        text = short.body(frame)
        number = ordinals.get(id(frame), 1)
        if number > 1 and text.endswith(")"):
            text = "%s, call %d from this line)" % (text[:-1], number)
            counts_shown = True
        out.append("  " + text)
    if counts_shown:
        out.append(CALL_COUNT_LEGEND)
    return out


def _event_text(line, short):
    return "  !! " + short.body(line)


def _with_note(out, short, hint=None):
    """Puts the lines on what was shortened right after the first lines, and
    after them the question for a run with very few calls."""
    lead = short.lines() if short is not None else []
    if hint:
        lead.append(hint)
    out[1:1] = lead
    return out


def _records_exceptions(runs):
    """Whether the run shows that its build records exceptions: an event line
    or a frame marked as left by one. Both need the LOG_EXCEPTIONS option."""
    return any(line.is_event or line.left_by is not None for run in runs for line in run.lines)


def _exception_summary(selection, short):
    """For a run that returned normally: how many exception events it holds,
    the last of them, and where to read more. Nothing for a run without any."""
    runs = selection.runs
    events = [(line.ts_ms, line.number, run, line) for run in runs for line in run.lines if line.is_event]
    if not events:
        return []
    counts = {}
    for _, _, _, line in events:
        counts[line.event] = counts.get(line.event, 0) + 1
    parts = ["%d %s" % (counts[one], one if counts[one] == 1 else many) for one, many in _EVENT_PLURALS if one in counts]
    _, _, run, last = max(events, key=lambda event: event[:2])
    where = "" if len(runs) == 1 else ", in %s" % _thread_label(run, selection)
    out = ["The run recorded exception events: %s. The last one%s:" % (", ".join(parts), where)]
    if last.event not in ("throw", "rethrow"):
        # the place of the throw is what a reader looks for first, and a catch line does not have it
        thrown = [line for line in run.lines[:run.lines.index(last)] if line.is_event and line.event in ("throw", "rethrow")]
        if thrown:
            out[0] = "The run recorded exception events: %s. The last throw and the last event%s:" % (
                ", ".join(parts), where)
            out.append(_event_text(thrown[-1], short))
    out.append(_event_text(last, short))
    out.append("The digest of this trace shows each of them with the calls around it.")
    return out


def _report(selection, full_names=False):
    out = [selection.describe()]
    runs = selection.runs
    if not any(run.lines for run in runs):
        out.append(trace.NO_CALL_LINES)
        return out
    short = names.Shortener(runs, full_names)
    hint = trace.few_calls_hint(runs)
    if not any(run.has_duration_field for run in runs):
        return _with_note(out + _report_without_durations(selection, short), short, hint)
    ordered = _order_threads(selection)
    first = ordered[0]
    pending = first.pending_frames()
    terminate = first.terminate_line()
    any_pending = any(run.pending_frames() for run in runs)
    any_terminate = any(run.terminate_line() is not None for run in runs)
    if not any_pending and not any_terminate:
        out.append(RETURNED_NORMALLY)
        summary = _exception_summary(selection, short)
        if not summary:
            # said in words: a program that catches its exception and returns looks the same from outside
            marked = sum(1 for run in selection.runs for line in run.lines if not line.is_event and line.left_by)
            if marked:  # "no event" then means that none happened
                none = NO_EXCEPTION_EVENTS_RECORDED % ("1 frame carries" if marked == 1 else "%d frames carry" % marked)
            else:
                none = NO_EXCEPTION_EVENTS
            return _with_note(out + [none], None, hint)
        return _with_note(out + summary, short, hint)

    label = _thread_label(first, selection)
    if pending:
        out.append("%s: %d frame%s active when the process ended, innermost first:" % (
            label, len(pending), " was" if len(pending) == 1 else "s were"))
        out.extend(_pending_lines(pending, short))
    else:
        out.append("%s: no frame was still active at the end." % label)

    out.append("What ended it:")
    if terminate is not None:
        thrown = first.last_throw_before(terminate)
        if thrown is not None:
            out.append(_event_text(thrown, short))
        out.append(_event_text(terminate, short))
    elif pending:
        out.extend(ENDED_WITHOUT_TERMINATE_RECORDED if _records_exceptions(runs) else ENDED_WITHOUT_TERMINATE)
    else:
        out.append("  this thread ended normally; another thread had frames active (see below).")

    tail = first.lines[-TAIL_LINES:]
    out.append("Last %d line%s of this thread's run:" % (len(tail), "" if len(tail) == 1 else "s"))
    out.extend("  " + short.line_text(line) for line in tail)

    others = ordered[1:]
    if others:
        out.append("Other threads:")
        shown = others[:OTHER_THREADS_SHOWN]
        for run in shown:
            count = len(run.pending_frames())
            last = short.line_text(run.lines[-1]) if run.lines else "(no lines)"
            out.append("  %s: %d frame%s active; last line: %s" % (
                _thread_label(run, selection), count, "" if count == 1 else "s", last))
        if len(others) > len(shown):
            out.append("  ... (%d more threads)" % (len(others) - len(shown)))
    return _with_note(out, short, hint)


def _report_without_durations(selection, short):
    out = [NO_DURATION_COLUMN]
    ordered = _order_threads(selection)
    first = ordered[0]
    terminate = first.terminate_line()
    if terminate is not None:
        out.append("%s: what ended it:" % _thread_label(first, selection))
        thrown = first.last_throw_before(terminate)
        if thrown is not None:
            out.append(_event_text(thrown, short))
        out.append(_event_text(terminate, short))
    tail = first.lines[-TAIL_LINES:]
    out.append("Last %d line%s of %s:" % (len(tail), "" if len(tail) == 1 else "s",
                                          _thread_label(first, selection)))
    out.extend("  " + short.line_text(line) for line in tail)
    others = ordered[1:]
    if others:
        out.append("Other threads:")
        for run in others[:OTHER_THREADS_SHOWN]:
            last = short.line_text(run.lines[-1]) if run.lines else "(no lines)"
            out.append("  %s: last line: %s" % (_thread_label(run, selection), last))
        if len(others) > OTHER_THREADS_SHOWN:
            out.append("  ... (%d more threads)" % (len(others) - OTHER_THREADS_SHOWN))
    return out


def _directory_report(directory, full_names=False):
    files = trace.find_trace_files(directory)
    if not files:
        return "No call-stack-logger trace files in %s" % directory
    ended_abnormally = []
    normal = []
    unreadable = []
    for main_path, _ in files:
        try:
            selection = trace.select_latest_run(main_path)
        except trace.TraceError as error:
            unreadable.append(str(error))
            continue
        runs = selection.runs
        if any(run.pending_frames() or run.terminate_line() is not None for run in runs):
            try:
                mtime = os.path.getmtime(main_path)
            except OSError:
                mtime = 0
            ended_abnormally.append((mtime, selection))
        else:
            normal.append(selection)
    ended_abnormally.sort(key=lambda item: -item[0])
    out = ["Trace files in %s: %d" % (directory, len(files))]
    for _, selection in ended_abnormally:
        out.append("")
        out.extend(_report(selection, full_names))
    if normal:
        out.append("")
        out.append("Traces whose latest run returned normally:")
        for selection in normal:
            run = selection.run
            lines = sum(len(r.lines) for r in selection.runs)
            events = sum(1 for r in selection.runs for line in r.lines if line.is_event)
            out.append("  %s: run of %s, %d line%s, %s%s" % (
                os.path.basename(selection.path), run.start_text, lines, "" if lines == 1 else "s",
                RETURNED_NORMALLY, "; %d exception event%s" % (events, "" if events == 1 else "s") if events else ""))
    for text in unreadable:
        out.append("  not read: %s" % text)
    return "\n".join(out)


def main(argv=None, prog=None):
    parser = argparse.ArgumentParser(
        prog=prog or os.path.basename(sys.argv[0]),
        description="Show what was running when a program traced with call-stack-logger "
        "ended, and what ended it: the frames still [  pending ] (innermost first, with "
        "their call sites), the terminate line and the throw before it, the last 30 lines "
        "of that thread, and one line per other thread. Reads the most recent run of the "
        "trace together with the worker files of that run.",
        epilog="[  pending ] appears after a crash, but also after exit(), abort(), a failed "
        "assert or a signal; the output therefore speaks of frames active when the process "
        "ended. The trace needs the LOG_ELAPSED build option for that column.")
    parser.add_argument("path", help="a trace file (trace.out or a worker file trace.out_tid_<id>), "
                        "or a directory: then one report per trace whose latest run ended with frames "
                        "active, and one line per trace that returned normally")
    parser.add_argument("--full-names", action="store_true",
                        help="print function names and call sites exactly as in the trace; by default "
                        "standard-library types are written in their short form (std::string, no "
                        "default template arguments) and call sites relative to the project's directory")
    args = parser.parse_args(argv)
    warning = trace.large_trace_warning(args.path, READ_COST)
    if warning:  # before the read, so that it is there when the read takes long or is stopped
        print("cslg_crash_tail: " + warning, file=sys.stderr, flush=True)
    try:
        print(crash_tail(args.path, args.full_names))
    except trace.TraceError as error:
        print("cslg_crash_tail: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
