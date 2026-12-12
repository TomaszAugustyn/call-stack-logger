"""Reads the trace files that call-stack-logger writes.

One module shared by the three tools (cslg_crash_tail, cslg_digest,
cslg_to_perfetto) and by the MCP server, so that every consumer sees the same
runs, threads, lines and call trees. Standard library only.

The format, in short (the README of call-stack-logger is the authority):

    ================================================================
    === New trace run: 17-04-2026 15:18:12.255, thread ID: 12345 ===
    ================================================================
    [17-04-2026 15:18:12.255] [   1.234ms] |_ main  (called from: start.c:74)
    [17-04-2026 15:18:12.255] [  pending ] |  |_ run()  (called from: main.cpp:12)
    [17-04-2026 15:18:12.256] [  throw   ] |  |  !! throw std::runtime_error "bad"  (thrown at: main.cpp:30)

A header starts a run; every run of a program appends to its file. Worker
threads write to `<main file>_tid_<thread id>`. The 12-character field exists
with LOG_ELAPSED, the `addr: [...]` column with LOG_ADDR, the `!!` event lines
and the `!_` / `~_` glyphs with LOG_EXCEPTIONS. A file without any header (a
hand-written example, say) is read as one run.

The library draws the tree for MAX_DRAWN_DEPTH (256) levels. A deeper line has
`|  ` 255 times, then its depth as a number, then its glyph:

    [17-04-2026 15:18:12.257] [   2.000us] |  |  ...  |  (depth 300) |_ descend(int)  (called from: main.cpp:9)

Its depth is the number, not the count of `|  `. Traces of library versions
before that rule have no such lines; there a line deeper than about 660 levels
ended inside its indentation, without a glyph or a name, and is not read.
"""

import datetime
import os
import re

__all__ = [
    "TraceError",
    "Line",
    "Run",
    "TraceFile",
    "Selection",
    "read_trace_file",
    "select_latest_run",
    "find_trace_files",
    "is_trace_file",
    "worker_suffix",
    "duration_text",
    "ms_text",
    "call_ordinal",
    "call_ordinals",
    "few_calls_hint",
    "bytes_to_read",
    "large_trace_warning",
    "tree_prefix",
    "NO_CALL_LINES",
    "FEW_CALLS",
    "LARGE_TRACE_BYTES",
    "MAX_DRAWN_DEPTH",
]

# What the readers print for a run that has a header and nothing after it.
NO_CALL_LINES = (
    "This run has a header and no call line: the trace file was opened, but no call "
    "could be named. The usual cause is a binary without a symbol table and without "
    "debug information (stripped); the program then prints a [call-stack-logger] "
    "WARNING when it starts. Build with debug information and do not strip the binary, "
    "or keep its .debug file next to it."
)


# The library draws the tree for this many levels (MAX_DRAWN_DEPTH in its
# include/format.h); a deeper line carries its depth as a number in front of
# its glyph. tree_prefix() writes a line's prefix the same way.
MAX_DRAWN_DEPTH = 256

# A run with fewer calls than this gets a question from the readers: a program
# whose code lies in a library target that was not linked with the tracing
# target leaves a trace of `main` and little else.
FEW_CALLS = 5


# The tools load a whole trace into memory. Above this size they say what
# that costs, on standard error before they read and in their first lines.
# Measured with Python 3.14 on traces of 49, 395 and 1563 MB: the two readers
# need 4.4 times the file's size, the exporter 7.5 times, and 22 to 49 seconds
# for 1000 MB. Each tool has its own two numbers (READ_COST).
LARGE_TRACE_BYTES = 200 * 1000 * 1000
LARGE_TRACE_ADVICE = ("A smaller input makes a smaller trace, and so does leaving the most frequent functions out "
                      "of the tracing: the digest lists them (`--frequent`, the `frequent` parameter), and the setup "
                      "text says how.")


class TraceError(Exception):
    """A path that cannot be read as a call-stack-logger trace."""


# --- lines -------------------------------------------------------------------

_HEADER_RE = re.compile(
    r"^=== New trace run: (\d\d)-(\d\d)-(\d{4}) (\d\d):(\d\d):(\d\d)\.(\d{3}), thread ID: (\d+) ===\s*$"
)
_FRAME_RE = re.compile(r"^=+\s*$")
_LINE_RE = re.compile(
    r"^\[(\d\d)-(\d\d)-(\d{4}) (\d\d):(\d\d):(\d\d)\.(\d{3})\] "  # timestamp
    r"(?:\[(.{10})\] )?"  # the 12-character duration field (LOG_ELAPSED)
    r"(?:addr: \[(0x[0-9a-fA-F]+)\] )?"  # the address column (LOG_ADDR)
    r"((?:\|  )*)"  # one `|  ` per nesting level above the line's own, at most 255
    r"(?:\(depth (\d+)\) (?=(?:\|_|!_|~_|!!) ))?"  # a line deeper than 256 levels: its depth
    r"(?:(\|_|!_|~_|!!) )?"  # the glyph; a line at depth 0 has none
    r"(.*)$"
)
_WORKER_RE = re.compile(r"^(.*)_tid_(\d+)$")
_CALLED_FROM = "  (called from: "
_UNIT_NS = {"ns": 1, "us": 1_000, "ms": 1_000_000, "s": 1_000_000_000}
_EVENT_WORDS = ("throw", "rethrow", "catch", "terminate")
_EPOCH_ORDINAL = datetime.date(1970, 1, 1).toordinal()
_DAY_CACHE = {}


def _timestamp_ms(d, m, y, H, M, S, ms):
    """Milliseconds since 1970-01-01 00:00 of the trace's local wall clock."""
    key = (y, m, d)
    base = _DAY_CACHE.get(key)
    if base is None:
        base = (datetime.date(int(y), int(m), int(d)).toordinal() - _EPOCH_ORDINAL) * 86_400_000
        _DAY_CACHE[key] = base
    H, M, S = int(H), int(M), int(S)
    if H > 23 or M > 59 or S > 60:
        raise ValueError("time of day out of range")
    return base + H * 3_600_000 + M * 60_000 + S * 1_000 + int(ms)


def ms_text(ts_ms):
    """The trace's own timestamp text for a value of `_timestamp_ms`."""
    day, rest = divmod(ts_ms, 86_400_000)
    date = datetime.date.fromordinal(day + _EPOCH_ORDINAL)
    hours, rest = divmod(rest, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1_000)
    return "%02d-%02d-%04d %02d:%02d:%02d.%03d" % (
        date.day, date.month, date.year, hours, minutes, seconds, millis)


def _parse_field(inside):
    """The 10 characters inside the duration field -> (status, flag, duration_ns).

    status: "done" (a measured duration), "saturated" (`>999.9s`), "pending",
    "unwound" (left by an exception or longjmp, no exit hook ran), "event" (the
    column word of an event line) or "unknown" (text this reader does not know).
    flag: the field's second byte, ` `, `!` (left by an exception) or `~` (longjmp).
    """
    flag = inside[0]
    word = inside[1:].strip()
    if word == "pending":
        return "pending", flag, None
    if word == "unwound":
        return "unwound", flag, None
    if word in _EVENT_WORDS:
        return "event", flag, None
    if word.startswith(">"):
        return "saturated", flag, None
    unit = inside[8:10].strip()
    scale = _UNIT_NS.get(unit)
    if scale is None:
        return "unknown", flag, None
    try:
        value = float(inside[1:8])
    except ValueError:
        return "unknown", flag, None
    return "done", flag, int(round(value * scale))


def duration_text(ns):
    """A duration in nanoseconds rendered like the trace's field, brackets included."""
    if ns < 1_000:
        value, unit = ns, "ns"
    elif ns < 1_000_000:
        value, unit = ns / 1_000, "us"
    elif ns < 1_000_000_000:
        value, unit = ns / 1_000_000, "ms"
    elif ns < 1_000_000_000_000:
        value, unit = ns / 1_000_000_000, "s "
    else:
        return "[  >999.9s ]"
    return "[ %7.3f%s]" % (value, unit)


class Line:
    """One parsed line of a run: a call (`|_`) or an exception event (`!!`)."""

    __slots__ = (
        "number", "text", "body_at", "ts_ms", "field", "status", "flag", "duration_ns", "address",
        "depth", "glyph", "is_event", "name", "site", "event", "type_name", "message",
        "detail", "parent", "children",
    )

    def __init__(self):
        self.parent = None
        self.children = []

    @property
    def left_by(self):
        """"exception", "longjmp" or None: how the frame ended, if abnormally."""
        if self.glyph == "!_" or self.flag == "!":
            return "exception"
        if self.glyph == "~_" or self.flag == "~":
            return "longjmp"
        return None

    @property
    def pending(self):
        return self.status == "pending"

    @property
    def protected(self):
        """A line the digest never hides: a pending frame, an event, a frame left abnormally."""
        return self.is_event or self.status == "pending" or self.left_by is not None

    @property
    def site_line(self):
        """The line number of the call site, or None for `:???` and unknown sites."""
        if not self.site:
            return None
        _, _, number = self.site.rpartition(":")
        return int(number) if number.isdigit() else None

    @property
    def site_file(self):
        if not self.site:
            return None
        head, sep, number = self.site.rpartition(":")
        return head if sep else self.site


def _parse_event(rest, line):
    """`throw std::runtime_error "bad"  (thrown at: a.cpp:3)` -> fields of `line`."""
    head, sep, tail = rest.rpartition("  (")
    if sep and tail.endswith(")"):
        line.detail = tail[:-1]
    else:
        head, line.detail = rest, None
    event, _, remainder = head.partition(" ")
    line.event = event
    remainder = remainder.strip()
    if remainder.endswith('"'):
        type_name, sep, message = remainder[:-1].partition(' "')
        if sep:
            line.type_name, line.message = type_name, message
        else:
            line.type_name, line.message = remainder, None
    else:
        line.type_name, line.message = (remainder or None), None
    site = None
    if line.detail:
        _, sep, after = line.detail.partition(" at: ")
        if sep:
            site = after
    line.site = site


def parse_line(text, number=0):
    """Parse one trace line; returns a Line, or None when the text is not one."""
    match = _LINE_RE.match(text)
    if match is None:
        return None
    (d, m, y, H, M, S, ms, field, address, indent, depth_number, glyph, rest) = match.groups()
    line = Line()
    line.number = number
    line.text = text
    line.body_at = match.start(13)  # where the name (or the event's text) begins
    try:
        line.ts_ms = _timestamp_ms(d, m, y, H, M, S, ms)
    except ValueError:
        return None
    line.field = field
    if field is None:
        line.status, line.flag, line.duration_ns = None, " ", None
    else:
        line.status, line.flag, line.duration_ns = _parse_field(field)
    line.address = address
    if depth_number is not None:
        line.depth = int(depth_number)
    else:
        line.depth = len(indent) // 3 + (1 if glyph else 0)
    line.glyph = glyph
    line.is_event = glyph == "!!"
    if line.is_event:
        line.name = None
        _parse_event(rest, line)
        return line
    line.event = line.type_name = line.message = line.detail = None
    head, sep, tail = rest.rpartition(_CALLED_FROM)
    if sep and tail.endswith(")"):
        line.name, line.site = head, tail[:-1]
    else:
        line.name, line.site = rest, None
    if not line.name:
        return None
    return line


def tree_prefix(depth):
    """What the library writes in front of the glyph of a line at `depth`:
    `|  ` for each level above the line, and for a line deeper than
    MAX_DRAWN_DEPTH the first 255 of them and `(depth N) `."""
    if depth <= 1:
        return ""
    if depth <= MAX_DRAWN_DEPTH:
        return "|  " * (depth - 1)
    return "|  " * (MAX_DRAWN_DEPTH - 1) + "(depth %d) " % depth


def call_ordinal(line, counted):
    """Which call from its call site `line` was.

    1 for the first call the line's caller made of this function from this
    line, 2 for the second, and so on, counted among the calls of this one
    activation of the caller. None for a line without a caller in the trace,
    for an event, and for a call site that has no line number. `counted` is a
    dict the caller of this function keeps between calls, so that each
    caller's calls are walked once.
    """
    caller = line.parent
    if caller is None or line.is_event or line.site_line is None:
        return None
    numbers = counted.get(id(caller))
    if numbers is None:
        numbers = counted[id(caller)] = {}
        seen = {}
        for call in caller.children:
            if call.is_event:
                continue
            key = (call.name, call.site)
            seen[key] = seen.get(key, 0) + 1
            numbers[id(call)] = seen[key]
    return numbers[id(line)]


def few_calls_hint(runs):
    """The question the readers put under their first lines for a run with
    very few calls, or None. A small program has few calls for a good reason,
    so it is a question and not a finding."""
    calls = sum(1 for run in runs for line in run.lines if not line.is_event)
    if not 0 < calls < FEW_CALLS:
        return None
    return ("This run has only %d call%s. Only code compiled with the instrumented target is traced: is "
            "every target that holds the program's code linked with callstacklogger::instrumented, its "
            "library targets too?" % (calls, "" if calls == 1 else "s"))


def call_ordinals(frames):
    """`call_ordinal` of several lines, as {id(line): N}; a line without a number has no entry."""
    counted = {}
    ordinals = {}
    for frame in frames:
        number = call_ordinal(frame, counted)
        if number is not None:
            ordinals[id(frame)] = number
    return ordinals


# --- large traces ------------------------------------------------------------

def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def bytes_to_read(path):
    """How much a tool reads for `path`, as (all of it, the most at one time).

    For a trace file: the file with its worker files, both numbers the same.
    For a directory: every trace file in it, read one trace after the other,
    so the second number is the largest trace. (0, 0) for a path that is not
    there.
    """
    if os.path.isdir(path):
        try:
            found = find_trace_files(path)
        except TraceError:
            return 0, 0
        sizes = [_size(main) + sum(_size(worker) for worker in workers) for main, workers in found]
        return sum(sizes), max(sizes, default=0)
    main = path
    if worker_suffix(path) is not None:
        base = path[: path.rfind("_tid_")]
        if os.path.isfile(base):
            main = base
    size = _size(main) + sum(_size(worker) for worker in _worker_files(main))
    return size, size


def _available_memory():
    """The memory this machine can still give to a program, in bytes, as Linux
    reports it in /proc/meminfo; None where that cannot be read."""
    path = "/proc/meminfo"
    try:
        with open(path, "r", encoding="ascii", errors="replace") as handle:
            for text in handle:
                if text.startswith("MemAvailable:"):
                    return int(text.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _size_text(size):
    return "%.1f GB" % (size / 1e9) if size >= 1e9 else "%d MB" % round(size / 1e6)


def large_trace_warning(path, cost):
    """What a tool says before it reads a large trace, or None for a smaller one.

    `cost` is the tool's own pair: seconds for 1000 MB, and the memory it
    needs as a multiple of the trace's size. The warning names the memory the
    machine has left when the read needs more than that, since the system then
    stops the tool without a word of its own.
    """
    total, at_once = bytes_to_read(path)
    if total <= LARGE_TRACE_BYTES:
        return None
    seconds = total / 1e9 * cost[0]
    need = at_once * cost[1]
    took = "%d seconds" % round(seconds) if seconds < 120 else "%d minutes" % round(seconds / 60)
    text = "Large trace: %s to read. That takes about %s and about %s of memory" % (
        _size_text(total), took, _size_text(need))
    free = _available_memory()
    if free is not None and need > free:
        text += ", more than the %s this machine has free: the system may stop this tool" % _size_text(free)
    return text + ". " + LARGE_TRACE_ADVICE


# --- runs and files ----------------------------------------------------------

class Run:
    """One run of a thread: the lines after one header, as a call tree."""

    __slots__ = (
        "file", "header_line", "header_text", "header_ts_ms", "thread_id", "lines", "roots",
        "malformed", "has_duration_field", "has_events",
    )

    def __init__(self, file, header_line=None, header_text=None, header_ts_ms=None, thread_id=None):
        self.file = file
        self.header_line = header_line
        self.header_text = header_text
        self.header_ts_ms = header_ts_ms
        self.thread_id = thread_id
        self.lines = []
        self.roots = []
        self.malformed = 0
        self.has_duration_field = False
        self.has_events = False

    @property
    def first_ts_ms(self):
        if self.header_ts_ms is not None:
            return self.header_ts_ms
        return self.lines[0].ts_ms if self.lines else None

    @property
    def last_ts_ms(self):
        if self.lines:
            return max(self.lines[-1].ts_ms, self.header_ts_ms or 0)
        return self.header_ts_ms

    @property
    def start_text(self):
        """The header's timestamp, or the first line's for a file without header."""
        if self.header_text is not None:
            return self.header_text
        return ms_text(self.lines[0].ts_ms) if self.lines else "unknown time"

    def pending_frames(self):
        """The frames still `[  pending ]`, innermost first (deepest last line first)."""
        frames = [line for line in self.lines if line.status == "pending"]
        frames.sort(key=lambda line: (-line.depth, -line.number))
        return frames

    def terminate_line(self):
        for line in reversed(self.lines):
            if line.is_event and line.event == "terminate":
                return line
        return None

    def last_throw_before(self, stop):
        """The most recent throw or rethrow before `stop` (a line), or None."""
        for line in reversed(self.lines):
            if stop is not None and line.number >= stop.number:
                continue
            if line.is_event and line.event in ("throw", "rethrow"):
                return line
        return None

    def _build_tree(self):
        stack = []
        for line in self.lines:
            depth = line.depth
            while stack and stack[-1].depth >= depth:
                stack.pop()
            if stack:
                line.parent = stack[-1]
                stack[-1].children.append(line)
            else:
                self.roots.append(line)
            if not line.is_event:
                stack.append(line)


class TraceFile:
    """A trace file: the runs it holds, oldest first."""

    __slots__ = ("path", "runs", "thread_id")

    def __init__(self, path, runs):
        self.path = path
        self.runs = runs
        self.thread_id = runs[-1].thread_id if runs else None

    @property
    def last_run(self):
        return self.runs[-1]


def read_trace_file(path):
    """Read every run of one trace file.

    Lines that are neither a header, a header frame nor a trace line are counted
    in the run's `malformed` and skipped, never fatal. Raises TraceError when
    the file cannot be read or holds not a single trace line.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError as error:
        raise TraceError("cannot read %s: %s" % (path, error.strerror or error))
    runs = []
    run = None
    frame_lines_seen = 0
    number = 0
    for raw in text.splitlines():
        number += 1
        if not raw:
            continue
        if raw[0] == "[":
            line = parse_line(raw, number)
            if run is None:
                run = Run(path)  # a file without header: one run
                runs.append(run)
            if line is None:
                run.malformed += 1
                continue
            run.lines.append(line)
            if line.field is not None:
                run.has_duration_field = True
            if line.is_event:
                run.has_events = True
            continue
        if raw[0] == "=":
            header = _HEADER_RE.match(raw)
            if header:
                d, m, y, H, M, S, ms, thread_id = header.groups()
                try:
                    ts = _timestamp_ms(d, m, y, H, M, S, ms)
                except ValueError:
                    ts = None
                run = Run(path, number, "%s-%s-%s %s:%s:%s.%s" % (d, m, y, H, M, S, ms), ts, int(thread_id))
                runs.append(run)
                continue
            if _FRAME_RE.match(raw):
                frame_lines_seen += 1
                continue
        if run is None:
            run = Run(path)
            runs.append(run)
        run.malformed += 1
    if not runs or not any(r.lines for r in runs) and not any(r.header_line for r in runs):
        raise TraceError("%s is not a call-stack-logger trace (no run header and no trace line)" % path)
    for run in runs:
        run._build_tree()
    return TraceFile(path, runs)


def is_trace_file(path):
    """True when the file starts like a trace: a run header or a trace line."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            head = [handle.readline() for _ in range(3)]
    except OSError:
        return False
    for text in head:
        text = text.rstrip("\n")
        if _HEADER_RE.match(text) or parse_line(text) is not None:
            return True
    return False


def worker_suffix(path):
    """The thread id when `path` is named like a worker file, else None."""
    match = _WORKER_RE.match(os.path.basename(path))
    return int(match.group(2)) if match else None


def _worker_files(main_path):
    directory = os.path.dirname(main_path) or "."
    base = os.path.basename(main_path)
    found = []
    try:
        names = os.listdir(directory)
    except OSError:
        return found
    for name in names:
        match = _WORKER_RE.match(name)
        if match and match.group(1) == base:
            found.append((int(match.group(2)), os.path.join(directory, name)))
    found.sort()
    return [path for _, path in found]


class Selection:
    """The most recent run of a main trace file with the worker files of that run."""

    def __init__(self, main_file, run, worker_runs, skipped_workers, asked_for_thread=None, size=0):
        self.main_file = main_file
        self.run = run
        self.worker_runs = worker_runs
        self.skipped_workers = skipped_workers
        self.asked_for_thread = asked_for_thread
        self.size = size  # bytes of the files that were read for this selection

    @property
    def path(self):
        return self.main_file.path

    @property
    def runs(self):
        """Main thread first, then the workers by thread id."""
        return [self.run] + sorted(self.worker_runs, key=lambda r: r.thread_id or 0)

    @property
    def malformed(self):
        return sum(r.malformed for r in self.runs)

    def label(self, run):
        """`Thread 4242 (main thread, trace.out)` / `Thread 4243 (trace.out_tid_4243)`."""
        name = os.path.basename(run.file)
        if run.thread_id is None:
            return "Thread (%s)" % name
        kind = "main thread, " if run is self.run else ""
        return "Thread %d (%s%s)" % (run.thread_id, kind, name)

    def describe(self, advice=True):
        """The lines every tool prints first: which files and which run were used.
        Without `advice`, a large trace is named without the sentence on how to
        get a smaller one."""
        run = self.run
        if run.thread_id is None:
            text = "Trace: %s (no run header: read as one run)" % self.path
        else:
            text = "Trace: %s, run of %s (thread ID %d" % (self.path, run.start_text, run.thread_id)
            if len(self.main_file.runs) > 1:
                text += ", the last of %d runs in the file" % len(self.main_file.runs)
            text += ")"
        if self.worker_runs:
            names = ", ".join(os.path.basename(r.file) for r in self.runs[1:])
            text += "\nWorker files of this run: %s" % names
        if self.skipped_workers:
            text += "\nWorker files of earlier runs, not used: %s" % ", ".join(
                os.path.basename(p) for p in self.skipped_workers)
        if self.malformed:
            text += "\nMalformed lines skipped: %d" % self.malformed
        if self.size > LARGE_TRACE_BYTES:
            # also here, for a reader that does not see standard error (the MCP server's tools)
            text += "\nLarge trace: %s read." % _size_text(self.size)
            if advice:
                text += " " + LARGE_TRACE_ADVICE
        return text


def select_latest_run(path):
    """Resolve a trace file (main or worker) to its most recent run and worker runs.

    The run is the last run of the main file. A worker file `<main>_tid_<id>`
    belongs to it when the worker's last header is at or after the main file's
    last header. Raises TraceError for a missing file, a directory or a file
    that is not a trace.
    """
    if os.path.isdir(path):
        raise TraceError("%s is a directory; give one trace file" % path)
    if not os.path.exists(path):
        raise TraceError("no such file: %s" % path)
    asked_for_thread = None
    main_path = path
    tid = worker_suffix(path)
    if tid is not None:
        base = path[: path.rfind("_tid_")]
        if os.path.isfile(base):
            main_path, asked_for_thread = base, tid
    main_file = read_trace_file(main_path)
    run = main_file.last_run
    worker_runs, skipped = [], []
    size = _size(main_path)
    for worker_path in _worker_files(main_path):
        size += _size(worker_path)
        try:
            worker = read_trace_file(worker_path)
        except TraceError:
            skipped.append(worker_path)
            continue
        last = worker.last_run
        if run.header_ts_ms is None or (last.header_ts_ms is not None and last.header_ts_ms >= run.header_ts_ms):
            worker_runs.append(last)
        else:
            skipped.append(worker_path)
    return Selection(main_file, run, worker_runs, skipped, asked_for_thread, size)


def find_trace_files(directory):
    """The main trace files in a directory (not recursive), with their worker files.

    Returns a list of (main_path, [worker paths]) sorted by name. A worker file
    whose main file is missing is listed as a main file of its own.
    """
    try:
        names = sorted(os.listdir(directory))
    except OSError as error:
        raise TraceError("cannot list %s: %s" % (directory, error.strerror or error))
    paths = [os.path.join(directory, n) for n in names]
    traces = [p for p in paths if os.path.isfile(p) and is_trace_file(p)]
    trace_set = set(traces)
    result = []
    for path in traces:
        tid = worker_suffix(path)
        if tid is not None and path[: path.rfind("_tid_")] in trace_set:
            continue  # listed under its main file
        workers = [w for w in _worker_files(path) if w in trace_set]
        result.append((path, workers))
    return result
