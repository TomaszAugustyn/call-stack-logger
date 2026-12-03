"""Shared pieces of the tools' tests: paths, sample traces, hand-written inputs.

The tests import the tools from the `tools/` folder of this checkout, two
directories up, so they run with plain `python3 -m unittest discover -s tests/tools`
from the repository root without installing the package.
"""

import gzip
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TOOLS = os.path.join(REPO, "tools")
SAMPLES = os.path.join(HERE, "samples", "traces")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)


def sample(name):
    """The path of a committed sample trace."""
    return os.path.join(SAMPLES, name)


def unpack(name_gz, directory):
    """Decompress a committed `.trace.gz` sample into `directory`; returns the path."""
    target = os.path.join(directory, os.path.basename(name_gz)[:-3])
    with gzip.open(sample(name_gz), "rb") as source, open(target, "wb") as sink:
        shutil.copyfileobj(source, sink)
    return target


def write(directory, name, text):
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def make_tempdir(test):
    directory = tempfile.mkdtemp(prefix="cslg-tools-")
    test.addCleanup(shutil.rmtree, directory, True)
    return directory


HEADER = (
    "=================================================================\n"
    "=== New trace run: %s, thread ID: %d ===\n"
    "=================================================================\n"
)


def header(timestamp, thread_id):
    return HEADER % (timestamp, thread_id)


# --- the README's own examples, as hand-written inputs ---------------------------

# "Crash diagnostics via [  pending ]" (the `*** SIGSEGV ***` line is editorial and malformed)
README_CRASH = """\
[21-04-2026 15:00:01.500] [  pending ] |_ main  (called from: …)
[21-04-2026 15:00:01.500] [  pending ] |  |_ process_request()  (called from: server.cpp:42)
[21-04-2026 15:00:01.501] [  pending ] |  |  |_ parse_header()  (called from: server.cpp:120)
*** SIGSEGV ***
"""

# "Throw, rethrow and catch in the tree"
README_EXCEPTIONS = """\
[25-09-2026 04:07:02.325] |_ exc_catcher()  (called from: main.cpp:233)
[25-09-2026 04:07:02.325] |  !_ exc_mid()  (called from: main.cpp:71)
[25-09-2026 04:07:02.325] |  |  !_ exc_thrower()  (called from: main.cpp:66)
[25-09-2026 04:07:02.325] |  |  |  !! throw std::runtime_error "bad header"  (thrown at: main.cpp:61)
[25-09-2026 04:07:02.325] |  |  |_ ExcGuard::~ExcGuard()  (called from: main.cpp:67)
[25-09-2026 04:07:02.325] |  |  |  |_ exc_helper()  (called from: main.cpp:57)
[25-09-2026 04:07:02.325] |  !! catch std::runtime_error "bad header"  (caught at: main.cpp:72)
[25-09-2026 04:07:02.325] |_ exc_marker_a()  (called from: main.cpp:234)
"""

# "An exception nobody catches"
README_UNCAUGHT = """\
[25-09-2026 04:07:02.325] [  pending ] |_ uncaught_outer()  (called from: main.cpp:58)
[25-09-2026 04:07:02.325] [  pending ] |  |_ uncaught_leaf()  (called from: main.cpp:47)
[25-09-2026 04:07:02.325] [  throw   ] |  |  !! throw std::logic_error "nobody catches this"  (thrown at: main.cpp:42)
[25-09-2026 04:07:02.325] [ terminate] |  |  !! terminate std::logic_error "nobody catches this"  (no handler found)
"""

# "Marking the frames that did not return" (longjmp)
README_LONGJMP = """\
[25-09-2026 10:41:07.118] |_ exc_jump_root()  (called from: main.cpp:236)
[25-09-2026 10:41:07.118] |  ~_ exc_jump_mid()  (called from: main.cpp:160)
[25-09-2026 10:41:07.118] |  |  ~_ exc_jump_leaf()  (called from: main.cpp:151)
[25-09-2026 10:41:07.118] |  |_ exc_jump_after()  (called from: main.cpp:162)
"""

# "Per-function timing" with LOG_ADDR
README_ELAPSED_ADDR = """\
[21-04-2026 15:00:00.123] [ 105.323ms] addr: [0x00007fff12345678] |_ main  (called from: …)
"""

# The demo tree of the project guide (no duration column, deeper recursion)
README_DEMO = """\
[14-03-2021 01:12:00.231] |_ main  (called from: /build/glibc-.../csu/../libc-start.c:310)
[14-03-2021 01:12:00.231] |  |_ A::foo()  (called from: .../src/main.cpp:28)
[14-03-2021 01:12:00.231] |  |_ B::foo()  (called from: .../src/main.cpp:33)
[14-03-2021 01:12:00.231] |  |  |_ A::foo()  (called from: .../src/main.cpp:18)
[14-03-2021 01:12:00.231] |  |_ fibonacci(int)  (called from: .../src/main.cpp:23)
[14-03-2021 01:12:00.231] |  |  |_ fibonacci(int)  (called from: .../src/main.cpp:23)
[14-03-2021 01:12:00.231] |  |  |  |_ fibonacci(int)  (called from: .../src/main.cpp:23)
"""


# The speed tests bound one call of a reader on a long trace, in seconds of this
# process's CPU time (time.process_time), so that other work on the machine does
# not fail them. On the reference host the calls take 0.4 to 1.1 seconds, and up
# to 1.6 on Python 3.10. The bound is far above that on purpose, so that a slow
# or busy CI machine passes. It still catches the mistake these tests are there
# for, a step that walks all earlier lines once per line: in its cheapest form,
# a scan in C, such a step took 22 seconds on a trace of 100,000 lines.
SPEED_LIMIT_SECONDS = 8.0


def synthetic_loop(lines_wanted, with_field=True):
    """A hot-loop trace of about `lines_wanted` lines, for the speed tests."""
    out = [header("01-01-2026 12:00:00.000", 4242)]
    field = "[  10.000us] " if with_field else ""
    out.append("[01-01-2026 12:00:00.001] %smain  (called from: start.c:1)\n" % (
        "[   1.000s ] " if with_field else ""))
    out.append("[01-01-2026 12:00:00.001] %s|_ run_loop(int)  (called from: /src/loop.cpp:35)\n" % (
        "[ 999.000ms] " if with_field else ""))
    i = 0
    while len(out) < lines_wanted + 1:
        ms = (i // 50) % 1000
        ts = "[01-01-2026 12:00:%02d.%03d] " % ((i // 50000) % 60, ms)
        out.append("%s%s|  |_ step(int)  (called from: /src/loop.cpp:25)\n" % (ts, field))
        out.append("%s%s|  |  |_ tiny_work(int)  (called from: /src/loop.cpp:15)\n" % (
            ts, "[   2.000us] " if with_field else ""))
        if i % 1000 == 999:
            out.append("%s%s|  |_ checkpoint(int, long)  (called from: /src/loop.cpp:27)\n" % (
                ts, "[   5.000us] " if with_field else ""))
        i += 1
    return "".join(out)


def worker_tids(main_name):
    """The thread ids of the committed worker files of a sample, ascending."""
    prefix = main_name + "_tid_"
    return sorted(int(n[len(prefix):]) for n in os.listdir(SAMPLES) if n.startswith(prefix))


def last_run(name):
    """The last run of a committed sample (header time, thread id)."""
    from runtime_eyes import cslg_trace
    return cslg_trace.read_trace_file(sample(name)).last_run
