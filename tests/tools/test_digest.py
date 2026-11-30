"""Tests of cslg_digest: budget, protected lines, folding, depth, focus, threads, speed."""

import os
import time
import unittest

import support
from runtime_eyes import cslg_digest
from runtime_eyes import cslg_names
from runtime_eyes import cslg_trace as trace
from runtime_eyes.cslg_digest import digest

SAMPLES = ["null_deref.trace", "caught_exception.trace", "uncaught_exception.trace",
           "worker_threads.trace", "exit_from_nested.trace", "two_runs.trace", "billing.trace"]


def protected_fragments(path):
    """What every protected line must leave in the output: the name of a call, the
    event's type and message of an event."""
    fragments = []
    for run in trace.select_latest_run(path).runs:
        for line in run.lines:
            if not line.protected:
                continue
            if line.is_event:
                fragments.append("!! %s %s" % (line.event, cslg_names.shorten_name(line.type_name)))
            else:
                fragments.append(cslg_names.shorten_name(line.name))  # the digest prints the short form
    return fragments


class DigestBudgetTest(unittest.TestCase):
    def test_budget_is_respected_and_protected_lines_stay(self):
        for name in SAMPLES:
            path = support.sample(name)
            floor = len(digest(path, budget=1))  # the protected lines alone
            for budget in (floor, floor + 300, 3000, 8000):
                text = digest(path, budget=budget)
                self.assertLessEqual(len(text), budget, "%s at budget %d" % (name, budget))
                for fragment in protected_fragments(path):
                    self.assertIn(fragment, text, "%s at budget %d lost %r" % (name, budget, fragment))
            self.assertTrue(text.splitlines()[-1].startswith(("Hidden:", "Nothing hidden")))

    def test_protected_lines_survive_an_impossible_budget(self):
        path = support.sample("uncaught_exception.trace")
        text = digest(path, budget=1)
        for fragment in protected_fragments(path):
            self.assertIn(fragment, text)
        self.assertIn("[  pending ] main", text)

    def test_sibling_rule_keeps_the_first_and_last_three(self):
        directory = support.make_tempdir(self)
        lines = [support.header("01-01-2026 10:00:00.000", 7),
                 "[01-01-2026 10:00:00.001] [   9.000ms] main  (called from: start.c:1)\n",
                 "[01-01-2026 10:00:00.001] [   8.000ms] |_ run()  (called from: /src/app/main.cpp:10)\n"]
        for i in range(20):
            lines.append("[01-01-2026 10:00:00.00%d] [ 100.000us] |  |_ handler_number_%02d_with_a_long_name()  "
                         "(called from: /src/app/handlers.cpp:%d)\n" % (i % 10, i, 100 + i))
        path = support.write(directory, "wide.trace", "".join(lines))
        full = digest(path, budget=100000)
        self.assertEqual(full.count("handler_number_"), 20)
        text = digest(path, budget=len(full) - 200)
        self.assertLessEqual(len(text), len(full) - 200)
        self.assertIn("handler_number_00", text)
        self.assertIn("handler_number_02", text)
        self.assertNotIn("handler_number_03", text)
        self.assertNotIn("handler_number_16", text)
        self.assertIn("handler_number_17", text)
        self.assertIn("handler_number_19", text)
        self.assertIn("… (+14 sibling calls)", text)
        self.assertIn("14 siblings (14 calls)", text.splitlines()[-1])

    def test_cuts_are_the_last_resort(self):
        directory = support.make_tempdir(self)
        path = support.write(directory, "demo.trace", support.README_DEMO)
        text = digest(path, budget=330)
        self.assertLessEqual(len(text), 330)
        self.assertIn("|_ main", text)
        self.assertIn("|  \u2026 (+6 calls)", text)
        self.assertEqual(text.splitlines()[-1], "Hidden: 6 calls in cut subtrees.")
        self.assertNotIn("call sites relative to", text)  # one libc path is no common prefix


class DigestRulesTest(unittest.TestCase):
    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_identical_adjacent_siblings_are_folded(self):
        path = support.unpack("hot_loop.trace.gz", self.dir)
        text = digest(path)
        self.assertEqual(text.count("×1000 (total "), 10)
        self.assertEqual(text.count("step(int)"), 10)
        self.assertEqual(text.count("checkpoint(int, long)"), 10)
        self.assertIn("Hidden: 19980 repeated calls folded into ×N lines.", text)
        self.assertLessEqual(len(text), 8000)

    def test_depth_limit_summarises_deeper_levels(self):
        path = support.unpack("hot_loop.trace.gz", self.dir)
        text = digest(path, depth=1)
        self.assertIn("|  … (+20010 calls, 2 levels deeper)", text)
        self.assertEqual(text.splitlines()[-1], "Hidden: 20010 calls below depth 1 (2 levels).")
        self.assertNotIn("step(int)", text)
        text = digest(support.sample("null_deref.trace"), depth=1)
        # the protected path to the pending frames is never cut by the depth rule
        self.assertIn("[  pending ] |  |  |  |_ label_length(Record const*)", text)
        self.assertIn("… (+12 calls, 3 levels deeper)", text)

    def test_focus_keeps_the_paths_to_the_matching_calls(self):
        text = digest(support.sample("null_deref.trace"), focus="label_length")
        # three completed calls folded into one line (inside the request marked ×3) and the pending one
        self.assertIn("Focus on calls whose name contains 'label_length': 4 matching calls", text)
        self.assertEqual(text.count("label_length(Record const*)"), 2)
        self.assertIn("run_batch", text)  # on the path
        self.assertNotIn("find_record", text)  # not on the path, summarised
        self.assertIn("… (+1 other call)", text)
        self.assertIn("calls outside the focus", text.splitlines()[-1])

    def test_focus_counts_calls_not_folded_lines(self):
        path = support.unpack("hot_loop.trace.gz", self.dir)
        text = digest(path, focus="tiny_work")
        self.assertIn("Focus on calls whose name contains 'tiny_work': 10000 matching calls", text)
        self.assertEqual(text.count("tiny_work(int)"), 10)  # ten lines, each inside a step marked ×1000
        self.assertIn("'no_such_function': 0 matching calls", digest(path, focus="no_such_function"))

    def test_one_thread(self):
        first, second = support.worker_tids("worker_threads.trace")
        text = digest(support.sample("worker_threads.trace"), thread=second)
        self.assertIn("Thread %d only (the run has 3 threads)" % second, text)
        self.assertIn("Thread %d (worker_threads.trace_tid_%d):" % (second, second), text)
        self.assertNotIn("Thread %d (" % first, text)
        self.assertNotIn("summarize", text)
        with self.assertRaisesRegex(trace.TraceError, "no thread 5"):
            digest(support.sample("worker_threads.trace"), thread=5)

    def test_a_worker_file_path_shows_that_thread(self):
        first, second = support.worker_tids("worker_threads.trace")
        text = digest(support.sample("worker_threads.trace_tid_%d" % first))
        self.assertIn("Thread %d (worker_threads.trace_tid_%d):" % (first, first), text)
        self.assertNotIn("Thread %d (" % second, text)

    def test_all_threads_main_first(self):
        text = digest(support.sample("worker_threads.trace"))
        main = support.last_run("worker_threads.trace").thread_id
        first, second = support.worker_tids("worker_threads.trace")
        a = text.index("Thread %d (main thread, worker_threads.trace):" % main)
        b = text.index("Thread %d (worker_threads.trace_tid_%d):" % (first, first))
        c = text.index("Thread %d (worker_threads.trace_tid_%d):" % (second, second))
        self.assertLess(a, b)
        self.assertLess(b, c)
        self.assertIn('!! throw std::runtime_error "worker 2: chunk 3 failed its checksum"', text)
        self.assertRegex(text, r"\[! *[0-9.]+us\] \|  !_ process_chunk\(int, int\)")

    def test_most_recent_run(self):
        text = digest(support.sample("two_runs.trace"))
        self.assertIn("the last of 2 runs", text)
        self.assertNotIn("pending", text)

    def test_call_sites_relative_to_the_common_directory(self):
        text = digest(support.sample("caught_exception.trace"))
        self.assertIn("call sites relative to /call-stack-logger/tests/tools/samples/", text)
        self.assertIn("(called from: caught_exception.cpp:45)", text)
        self.assertIn("(called from: __libc_start_call_main:???)", text)

    def test_names_and_call_sites_in_short_form(self):
        path = support.sample("billing.trace")
        text = digest(path)
        lines = text.splitlines()
        self.assertIn("call sites relative to /call-stack-logger/tests/tools/samples/; standard-library type names in short form", lines[1])
        self.assertRegex(text, r"\|_ price_of\(std::map<std::string, double> const&, std::string const&\)  \(called from: billing\.cpp:\d+\)")
        self.assertIn("(called from: /usr/include/", text)  # a call site in a standard header stays whole
        self.assertNotIn("std::__cxx11", text)
        self.assertNotIn("below depth", lines[-1])  # 8000 characters hold the whole run ...
        full = digest(path, full_names=True)
        self.assertIn("std::__cxx11::basic_string", full)
        self.assertNotIn("short form", full)
        self.assertIn("(called from: /call-stack-logger/tests/tools/samples/billing.cpp:", full)
        self.assertIn("below depth", full.splitlines()[-1])  # ... and two levels of it with the trace's own names
        self.assertLessEqual(len(full), 8000)

    def test_focus_matches_the_short_name_and_the_name_in_the_trace(self):
        path = support.sample("billing.trace")
        calls = sum(1 for line in trace.select_latest_run(path).run.lines if not line.is_event and line.name.startswith("price_of("))
        self.assertGreater(calls, 1)
        expected = "%d matching calls" % calls
        self.assertIn(expected, digest(path, focus="price_of(std::map<std::string, double>").splitlines()[2])
        self.assertIn(expected, digest(path, focus="price_of(std::map<std::__cxx11::basic_string<char").splitlines()[2])
        self.assertIn(expected, digest(path, focus="PRICE_OF").splitlines()[2])
        self.assertIn(expected, digest(path, focus="price_of(std::map<std::__cxx11::basic_string<char", full_names=True).splitlines()[2])

    def test_directory_lists_the_files(self):
        text = digest(support.SAMPLES)
        self.assertIn("holds 7 trace files; give one of them:", text)
        self.assertIn("two_runs.trace (2 runs, last of %s)" % support.last_run("two_runs.trace").start_text, text)
        a, b = support.worker_tids("worker_threads.trace")
        self.assertIn("worker files: worker_threads.trace_tid_%d, worker_threads.trace_tid_%d" % (a, b), text)

    def test_slowest(self):
        text = digest(support.sample("worker_threads.trace"), slowest=3)
        self.assertIn("Slowest 3 calls by own time", text)
        self.assertRegex(text, r"own [0-9.]+ms of [0-9.]+ms  main  \(called from")

    def test_readme_examples(self):
        path = support.write(self.dir, "exc.trace", support.README_EXCEPTIONS)
        text = digest(path)
        self.assertIn("|  !_ exc_mid()  (called from: main.cpp:71)", text)
        self.assertIn('!! catch std::runtime_error "bad header"  (caught at: main.cpp:72)', text)
        path = support.write(self.dir, "jmp.trace", support.README_LONGJMP)
        text = digest(path)
        self.assertIn("|  ~_ exc_jump_mid()", text)
        self.assertIn("|  |  ~_ exc_jump_leaf()", text)
        path = support.write(self.dir, "demo.trace", support.README_DEMO)
        text = digest(path)
        self.assertIn("|  |  |  |_ fibonacci(int)", text)
        self.assertNotIn("[", text.splitlines()[-3][:1])  # no duration column in this trace

    def test_run_with_a_header_and_no_call_line_says_why(self):
        path = support.write(self.dir, "stripped.trace", support.header("30-11-2026 01:48:51.542", 230168))
        lines = digest(path).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("run of 30-11-2026 01:48:51.542", lines[0])
        self.assertEqual(lines[1], trace.NO_CALL_LINES)

    def test_speed_on_a_long_trace(self):
        path = support.write(self.dir, "big.trace", support.synthetic_loop(100000))
        started = time.monotonic()
        text = digest(path)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertLessEqual(len(text), 8000)


if __name__ == "__main__":
    unittest.main()
