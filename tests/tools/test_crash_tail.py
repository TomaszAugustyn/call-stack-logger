"""Tests of cslg_crash_tail on the sample traces and the README's examples."""

import os
import time
import unittest

import support
from runtime_eyes import cslg_crash_tail
from runtime_eyes.cslg_crash_tail import crash_tail
from runtime_eyes import cslg_trace as trace


class CrashTailSamplesTest(unittest.TestCase):
    def test_null_pointer_crash_lists_the_active_frames_innermost_first(self):
        text = crash_tail(support.sample("null_deref.trace"))
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("Trace: "))
        self.assertIn("run of %s" % support.last_run("null_deref.trace").start_text, lines[0])
        self.assertIn("5 frames were active when the process ended, innermost first", text)
        names = [l.strip().split("  (called from")[0] for l in lines if l.startswith("  ") and "(called from" in l and not l.strip().startswith("[")]
        self.assertEqual(names[0], "label_length(Record const*)")
        self.assertEqual(names[-1], "main")
        self.assertEqual([n.split("(")[0] for n in names], ["label_length", "score", "process_request", "run_batch", "main"])
        # the second line says what was shortened; the frames follow the thread's line
        self.assertEqual(lines[1], "Shortened for reading: call sites relative to /call-stack-logger/tests/tools/samples/ "
                         "(--full-names, or full_names in the MCP tool, prints the trace's own text).")
        self.assertRegex(lines[3], r"^  label_length\(Record const\*\)  \(called from: null_deref\.cpp:\d+\)$")
        self.assertIn("no terminate line", text)
        # the trace cannot say what ended the run; the reader is pointed at the exit status
        ended = lines.index("What ended it:")
        self.assertEqual(tuple(lines[ended + 1:ended + 3]), cslg_crash_tail.ENDED_WITHOUT_TERMINATE)
        self.assertIn("`kill -l <status>` prints its name; 139 is SIGSEGV, 134 is SIGABRT", lines[ended + 2])
        self.assertNotIn("crash", text.lower().replace("crash_tail", ""))  # the word is not claimed
        self.assertIn("Last 18 lines of this thread's run:", text)
        self.assertLessEqual(len(lines), 80)

    def test_uncaught_exception_shows_terminate_and_the_throw_before_it(self):
        text = crash_tail(support.sample("uncaught_exception.trace"))
        self.assertIn("4 frames were active", text)
        self.assertRegex(text, r'!! throw std::runtime_error "line 3: missing \'=\' in "verbose""  \(thrown at: uncaught_exception\.cpp:\d+\)')
        self.assertIn('!! terminate std::runtime_error "line 3: missing \'=\' in "verbose""  (no handler found)', text)
        ended = text.index("What ended it:")
        self.assertLess(text.index("!! throw", ended), text.index("!! terminate", ended))
        self.assertNotIn("exit status", text)  # the terminate line already says what ended the run
        self.assertEqual(text.splitlines()[3].strip().split("(")[0].split("[")[0], "parse_entry")

    def test_exit_from_a_nested_function_counts_as_frames_active(self):
        text = crash_tail(support.sample("exit_from_nested.trace"))
        self.assertIn("3 frames were active", text)
        self.assertIn("open_port(int)", text.splitlines()[3])
        self.assertIn("exit()", text)

    def test_full_names_prints_the_trace_as_it_is(self):
        text = crash_tail(support.sample("uncaught_exception.trace"), full_names=True)
        lines = text.splitlines()
        self.assertNotIn("Shortened for reading", text)
        self.assertRegex(lines[2], r"^  parse_entry\[abi:cxx11\]\(char const\*, int\)  \(called from: /call-stack-logger/tests/tools/samples/uncaught_exception\.cpp:\d+\)$")
        self.assertIn("parse_section[abi:cxx11](char const* const*, int)", text)
        self.assertRegex(text, r'!! throw std::runtime_error "line 3: missing \'=\' in "verbose""  \(thrown at: /call-stack-logger/tests/tools/samples/uncaught_exception\.cpp:\d+\)')
        # every line of the tail block is a line of the trace file, byte for byte
        with open(support.sample("uncaught_exception.trace"), encoding="utf-8") as handle:
            in_file = set(handle.read().splitlines())
        tail = lines[lines.index("Last 9 lines of this thread's run:") + 1:]
        self.assertEqual(len(tail), 9)
        for line in tail:
            self.assertIn(line[2:], in_file)
        # the short form differs from it only in the names and call sites
        short = crash_tail(support.sample("uncaught_exception.trace"))
        self.assertRegex(short, r"(?m)^  parse_section\(char const\* const\*, int\)  \(called from: uncaught_exception\.cpp:\d+\)$")
        self.assertNotIn("[abi:cxx11]", short)
        self.assertEqual(len(short.splitlines()), len(lines) + 1)

    def test_normal_end(self):
        text = crash_tail(support.sample("caught_exception.trace"))
        self.assertEqual(text.splitlines()[1], cslg_crash_tail.RETURNED_NORMALLY)
        self.assertEqual(len(text.splitlines()), 2)

    def test_most_recent_run_is_used(self):
        text = crash_tail(support.sample("two_runs.trace"))
        self.assertIn("the last of 2 runs", text)
        self.assertIn(cslg_crash_tail.RETURNED_NORMALLY, text)
        self.assertNotIn("label_length", text)  # the first run's crash is not reported

    def test_other_threads_get_one_line_each(self):
        text = crash_tail(support.sample("worker_threads.trace"))
        # every thread returned, so the short answer
        self.assertIn(cslg_crash_tail.RETURNED_NORMALLY, text)
        a, b = support.worker_tids("worker_threads.trace")
        self.assertIn("Worker files of this run: worker_threads.trace_tid_%d, worker_threads.trace_tid_%d" % (a, b), text)

    def test_directory_mode(self):
        text = crash_tail(support.SAMPLES)
        lines = text.splitlines()
        self.assertEqual(lines[0], "Trace files in %s: 7" % support.SAMPLES)
        blocks = [l for l in lines if l.startswith("Trace: ")]
        self.assertEqual(len(blocks), 4)  # null_deref, uncaught_exception, exit_from_nested, billing ended with frames active
        normal = text.index("Traces whose latest run returned normally:")
        self.assertLess(text.index("Trace: "), normal)
        for name in ("caught_exception.trace", "two_runs.trace", "worker_threads.trace"):
            self.assertIn(name, text[normal:])
        # most recently modified first
        order = [os.path.basename(l.split(",")[0][len("Trace: "):]) for l in blocks]
        by_mtime = sorted(order, key=lambda n: -os.path.getmtime(support.sample(n)))
        self.assertEqual(order, by_mtime)


class CrashTailHandWrittenTest(unittest.TestCase):
    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_readme_crash_example(self):
        path = support.write(self.dir, "readme.trace", support.README_CRASH)
        text = crash_tail(path)
        lines = text.splitlines()
        self.assertIn("no run header: read as one run", lines[0])
        self.assertIn("Malformed lines skipped: 1", text)
        self.assertIn("3 frames were active", text)
        self.assertEqual(lines[3].strip(), "parse_header()  (called from: server.cpp:120)")
        self.assertEqual(lines[5].strip(), "main  (called from: …)")
        self.assertLessEqual(len(lines), 80)

    def test_readme_uncaught_example(self):
        path = support.write(self.dir, "u.trace", support.README_UNCAUGHT)
        text = crash_tail(path)
        self.assertIn('!! throw std::logic_error "nobody catches this"  (thrown at: main.cpp:42)', text)
        self.assertIn('!! terminate std::logic_error "nobody catches this"  (no handler found)', text)
        self.assertIn("2 frames were active", text)

    def test_trace_without_duration_column(self):
        path = support.write(self.dir, "demo.trace", support.README_DEMO)
        text = crash_tail(path)
        self.assertIn(cslg_crash_tail.NO_DURATION_COLUMN, text)
        self.assertIn("Last 7 lines", text)
        exc = support.write(self.dir, "exc.trace", support.README_EXCEPTIONS)
        self.assertNotIn("What ended it", crash_tail(exc))  # a catch is not a terminate

    def test_thread_with_terminate_line_comes_first(self):
        support.write(self.dir, "m.out", support.header("01-01-2026 10:00:00.000", 1) + support.README_CRASH)
        support.write(self.dir, "m.out_tid_2", support.header("01-01-2026 10:00:00.100", 2) + support.README_UNCAUGHT)
        text = crash_tail(os.path.join(self.dir, "m.out"))
        self.assertIn("Thread 2 (m.out_tid_2): 2 frames were active", text)
        self.assertIn("Other threads:", text)
        self.assertIn("Thread 1 (main thread, m.out): 3 frames active; last line:", text)

    def test_latest_last_line_decides_without_terminate(self):
        support.write(self.dir, "m.out", support.header("01-01-2026 10:00:00.000", 1) + support.README_CRASH)
        later = support.README_CRASH.replace("15:00:01.50", "15:00:09.50")
        support.write(self.dir, "m.out_tid_2", support.header("01-01-2026 10:00:00.100", 2) + later)
        text = crash_tail(os.path.join(self.dir, "m.out"))
        self.assertIn("Thread 2 (m.out_tid_2): 3 frames were active", text)
        self.assertLess(text.index("Thread 2 (m.out_tid_2): 3 frames"), text.index("Other threads:"))

    def test_long_pending_chain_is_shortened_in_the_middle(self):
        depth = 60
        lines = []
        for d in range(depth):
            lines.append("[01-01-2026 10:00:00.000] [  pending ] %s%sf%d()  (called from: r.cpp:%d)\n" % (
                "|  " * max(d - 1, 0), "|_ " if d else "", d, d))
        path = support.write(self.dir, "deep.trace", "".join(lines))
        text = crash_tail(path)
        self.assertIn("60 frames were active", text)
        self.assertIn("... (36 more frames between)", text)
        self.assertIn("  f59()  (called from: r.cpp:59)", text.splitlines()[2])
        self.assertIn("  f0()  (called from: r.cpp:0)", text)
        self.assertLessEqual(len(text.splitlines()), 80)

    def test_directory_without_traces(self):
        self.assertEqual(crash_tail(self.dir), "No call-stack-logger trace files in %s" % self.dir)

    def test_run_with_a_header_and_no_call_line_says_why(self):
        # what a binary stripped of its symbol table leaves behind
        path = support.write(self.dir, "stripped.trace", "\n" + support.header("30-11-2026 01:48:51.542", 230168) + "\n")
        lines = crash_tail(path).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("run of 30-11-2026 01:48:51.542 (thread ID 230168)", lines[0])
        self.assertEqual(lines[1], trace.NO_CALL_LINES)
        self.assertIn("stripped", lines[1])
        self.assertNotIn("LOG_ELAPSED", lines[1])  # the advice for a missing duration column would mislead here

    def test_speed_on_a_long_trace(self):
        path = support.write(self.dir, "big.trace", support.synthetic_loop(100000))
        started = time.monotonic()
        crash_tail(path)
        self.assertLess(time.monotonic() - started, 2.0)


if __name__ == "__main__":
    unittest.main()
