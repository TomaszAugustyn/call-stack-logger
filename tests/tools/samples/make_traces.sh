#!/bin/sh
# Builds the sample programs against the checkout and rewrites the traces in
# traces/ that the tools' tests read. Run it after a change to a sample or to
# the trace format:
#
#   tests/tools/samples/make_traces.sh            # build dir: tests/tools/samples/build
#   CSLG_SAMPLES_BUILD=/tmp/b tests/tools/samples/make_traces.sh
#
# Several programs end on purpose with a crash, an uncaught exception or
# exit(1); their traces are what cslg_crash_tail.py is for. The hot loop's
# trace is stored compressed (about 2 MB plain); the tests unpack it.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
build=${CSLG_SAMPLES_BUILD:-$here/build}
out=$here/traces

cmake -S "$here" -B "$build" > /dev/null
cmake --build "$build" -j"$(nproc)" > /dev/null
rm -rf "$out"
mkdir -p "$out"

# A core limit of one byte makes the kernel skip the core dump handler, so a
# desktop crash reporter stays quiet; the crashing samples also mark
# themselves non-dumpable.
if command -v prlimit > /dev/null 2>&1; then
    wrap="prlimit --core=1:1 --"
else
    wrap=""
fi

# run <trace name> <program> [arguments]: the program's stdout and stderr are
# dropped and a non-zero exit status is expected for some of them.
run() {
    name=$1
    shift
    CSLG_OUTPUT_FILE="$out/$name.trace" "$@" > /dev/null 2>&1 || true
}

run null_deref $wrap "$build/null_deref" 7
run uncaught_exception $wrap "$build/uncaught_exception"
run caught_exception "$build/caught_exception"
run worker_threads "$build/worker_threads"
run hot_loop "$build/hot_loop"
run exit_from_nested "$build/exit_from_nested"
run billing $wrap "$build/billing"
run two_runs $wrap "$build/null_deref" 7
run two_runs "$build/null_deref" 3
gzip -9 -n "$out/hot_loop.trace"
ls -l "$out"
