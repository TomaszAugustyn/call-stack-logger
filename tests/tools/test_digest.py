"""Tests of cslg_digest: budget, protected lines, folding, depth, focus, threads, speed."""

import os
import re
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


OVER = "Longer than the budget of "


def shortest(path, **options):
    """The shortest output the digest can give: the one for a budget of 1,
    without the line that says it is longer than the budget."""
    lines = digest(path, budget=1, **options).splitlines()
    return "\n".join(line for line in lines if not line.startswith(OVER))


class DigestBudgetTest(unittest.TestCase):
    def test_budget_is_respected_and_protected_lines_stay(self):
        for name in SAMPLES:
            path = support.sample(name)
            floor = len(shortest(path))  # the protected lines alone
            for budget in (floor, floor + 300, 3000, 8000):
                text = digest(path, budget=budget)
                self.assertLessEqual(len(text), budget, "%s at budget %d" % (name, budget))
                self.assertNotIn(OVER, text)
                for fragment in protected_fragments(path):
                    self.assertIn(fragment, text, "%s at budget %d lost %r" % (name, budget, fragment))
            self.assertTrue(text.splitlines()[-1].startswith(("Hidden:", "Nothing hidden")))

    def test_an_output_longer_than_the_budget_says_so(self):
        # the line stands in front of the last one, which stays the line on what is hidden
        expected = {
            "null_deref.trace": " This run has 5 frames still pending. The digest never hides these, nor the path to each.",
            "uncaught_exception.trace": " This run has 4 frames still pending and 2 exception lines. The digest never hides "
                                        "these, nor the path to each.",
            "caught_exception.trace": " This run has 2 exception lines and 2 frames that an exception or a longjmp left. "
                                      "The digest never hides these, nor the path to each.",
            "two_runs.trace": "",  # nothing protected: the header and one line for the tree are the least
        }
        for name in SAMPLES:
            path = support.sample(name)
            floor = len(shortest(path))
            for budget in (1, floor - 1):
                lines = digest(path, budget=budget).splitlines()
                said = OVER + "%d characters: nothing more can be hidden." % budget
                self.assertTrue(lines[-2].startswith(said), "%s at budget %d: %r" % (name, budget, lines[-2]))
                self.assertTrue(lines[-1].startswith(("Hidden:", "Nothing hidden")), name)
                self.assertEqual(sum(1 for line in lines if line.startswith(OVER)), 1)
                if name in expected:
                    self.assertEqual(lines[-2], said + expected[name])
                # one line more, and nothing else changed
                self.assertEqual("\n".join(lines[:-2] + lines[-1:]), shortest(path))

    def test_a_flat_list_longer_than_the_budget_says_so(self):
        path = support.sample("null_deref.trace")
        lines = digest(path, focus="e", flat=True, budget=300).splitlines()
        self.assertEqual(lines[-2], OVER + "300 characters: the list keeps its first call and its last 3.")
        self.assertTrue(lines[-1].startswith("Listed 4 of the 17 matching calls: the first 1 and the last 3."))
        self.assertNotIn(OVER, digest(path, focus="e", flat=True, budget=8000))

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
        self.assertIn("… (+14 siblings, 14 calls)", text)
        self.assertIn("14 siblings (14 calls)", text.splitlines()[-1])

    def test_cuts_are_the_last_resort(self):
        directory = support.make_tempdir(self)
        path = support.write(directory, "demo.trace", support.README_DEMO)
        text = digest(path, budget=330)
        self.assertLessEqual(len(text), 330)
        self.assertIn("|_ main", text)
        self.assertIn("|  \u2026 (+6 calls)", text)
        self.assertEqual(text.splitlines()[-1], "Hidden: 6 calls in cut subtrees.")
        self.assertNotIn("Call sites are relative to", text)  # one libc path is no common prefix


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
        self.assertEqual(text.splitlines()[-1], "Hidden: 20010 calls below depth 1 (up to 2 levels deeper).")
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
        self.assertIn("\nCall sites are relative to /call-stack-logger/tests/tools/samples/\n", text)
        self.assertIn("(called from: caught_exception.cpp:45)", text)
        self.assertIn("(called from: __libc_start_call_main:???)", text)

    def test_names_and_call_sites_in_short_form(self):
        path = support.sample("billing.trace")
        text = digest(path)
        lines = text.splitlines()
        self.assertTrue(lines[1].startswith("Durations as in the trace, timestamps omitted; "))
        self.assertEqual(lines[2:4], ["Call sites are relative to /call-stack-logger/tests/tools/samples/",
                                      "Standard-library type names are in short form. --full-names prints the trace's own text."])
        self.assertLess(max(len(line) for line in lines[1:4]), 125)  # short lines, where one long line stood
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
        self.assertIn(expected, digest(path, focus="price_of(std::map<std::string, double>").splitlines()[4])
        self.assertIn(expected, digest(path, focus="price_of(std::map<std::__cxx11::basic_string<char").splitlines()[4])
        self.assertIn(expected, digest(path, focus="PRICE_OF").splitlines()[4])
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

    def test_frequent_lists_the_functions_with_the_most_calls(self):
        # main, three orders, each checked once, with two items priced and checked: 19 calls of 5 functions
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1")]
        for _ in range(3):
            lines.append(tree_line(1, "handle_order(int)", "/src/app/main.cpp:20"))
            lines.append(tree_line(2, "Order::check() const", "/src/app/order.cpp:40"))
            for _ in range(2):
                lines.append(tree_line(2, "price_of(Item const&)", "/src/app/order.cpp:44"))
                lines.append(tree_line(3, "Catalog::check(int) const", "/src/app/price.cpp:12"))
        path = support.write(self.dir, "orders.trace", "".join(lines))
        out = digest(path, frequent=2).splitlines()
        at = out.index("The 2 most frequent of the 5 functions of this run make 63.2 % of its 19 calls:")
        self.assertEqual(out[at + 1:at + 4], [
            "  6   31.6 %  Catalog::check(int) const",
            "  6   31.6 %  price_of(Item const&)",
            'For a smaller trace, such functions can be left out of the tracing: the setup text says how, under '
            '"When the trace is too large".'])
        self.assertTrue(out[-1].startswith(("Hidden: ", "Nothing hidden")))  # the last line stays the one on what is hidden
        self.assertIn("|_ handle_order(int)", "\n".join(out[:at]))  # the tree is still there, above the list
        # a number as large as the run's functions, or larger: all of them, and the line says so
        out = digest(path, frequent=50).splitlines()
        at = out.index("The functions of this run by their number of calls (19 calls in all):")
        self.assertEqual([line.split()[-1] for line in out[at + 1:at + 6]], ["const", "const&)", "const", "handle_order(int)", "main"])
        self.assertEqual(out[at + 5], "  1    5.3 %  main")
        # the list stands under a flat list as well, and one thread's list counts that thread
        self.assertIn("\nThe 2 most frequent of the 5 functions", digest(path, focus="check", flat=True, frequent=2))
        text = digest(support.sample("worker_threads.trace"), frequent=1, thread=support.worker_tids("worker_threads.trace")[0])
        whole = digest(support.sample("worker_threads.trace"), frequent=1)
        self.assertNotEqual([l for l in text.splitlines() if l.startswith("The 1 most")],
                            [l for l in whole.splitlines() if l.startswith("The 1 most")])
        self.assertNotIn("most frequent", digest(path))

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
        started = time.process_time()
        text = digest(path)
        self.assertLess(time.process_time() - started, support.SPEED_LIMIT_SECONDS)
        self.assertLessEqual(len(text), 8000)


def tree_line(depth, name, site, field="   1.000us"):
    return "[01-01-2026 10:00:00.000] [%s] %s%s%s  (called from: %s)\n" % (
        field, "|  " * max(depth - 1, 0), "|_ " if depth else "", name, site)


TREE_LINE = re.compile(r"^.{13}((?:\|  )*)(\|_ |!_ |~_ )?(.*  \(called from: .*?\))(?:  \u00d7(\d+))?")


def shown_matching(text, needle):
    """The calls of `needle` that have a line of their own in a digest of a trace
    with a duration column, worked out from the text alone: a line under a
    parent marked \u00d7N stands for N calls."""
    times = {}  # depth -> how many calls a line at that depth stands for
    total = 0
    for line in text.splitlines():
        match = TREE_LINE.match(line)
        if match is None:
            continue
        depth = len(match.group(1)) // 3 + (1 if match.group(2) else 0)
        times[depth] = times.get(depth - 1, 1) * int(match.group(4) or 1)
        if needle in match.group(3):
            total += times[depth]
    return total


class DigestFocusBudgetTest(unittest.TestCase):
    """`--focus` under a tight budget: a matching call is hidden last, and said to be hidden."""

    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_the_example_of_the_null_pointer_sample(self):
        text = digest(support.sample("null_deref.trace"), focus="label_length", budget=900)
        lines = text.splitlines()
        # the pending call is protected; the three completed ones are behind one summary line, which says so
        self.assertEqual(sum(1 for l in lines if "label_length(Record const*)" in l), 1)
        self.assertIn("             |  \u2026 (+12 calls, 3 of them matching)", lines)
        self.assertTrue(lines[-1].endswith("Of the 4 matching calls, 3 are hidden; a larger budget or depth shows more."))
        self.assertNotIn("matching calls,", digest(support.sample("null_deref.trace"), focus="label_length").splitlines()[-1])

    def test_shown_and_hidden_matches_add_up_at_every_budget(self):
        path = support.sample("billing.trace")
        total = sum(1 for line in trace.select_latest_run(path).run.lines if not line.is_event and line.name.startswith("price_of("))
        whole = digest(path, focus="price_of", budget=100000)
        self.assertEqual(shown_matching(whole, "price_of("), total)
        floor = len(digest(path, focus="price_of", budget=1))
        previous = total
        seen = set()
        for budget in range(len(whole), floor - 1, -40):
            text = digest(path, focus="price_of", budget=budget)
            self.assertLessEqual(len(text), budget)
            shown = shown_matching(text, "price_of(")
            seen.add(shown)
            self.assertLessEqual(shown, previous, "a smaller budget shows more matches (budget %d)" % budget)
            previous = shown
            last = text.splitlines()[-1]
            if shown == total:
                self.assertNotIn("matching call", last)
            else:
                self.assertIn("Of the %d matching calls, %d %s hidden" % (total, total - shown, "is" if total - shown == 1 else "are"), last)
            # the summary lines account for every hidden match that lies under a line shown once
            self.assertIn("pending ] |  |  |  |_ price_of(", text)  # the match the run ended in is never hidden
        self.assertGreater(len(seen), 2)  # the matches went in several steps, not all at once

    def make(self, with_pending):
        """Nine requests, each handled by handle(), which calls two helpers two levels deep."""
        lines = [support.header("01-01-2026 10:00:00.000", 7),
                 tree_line(0, "main", "start.c:1", "  pending " if with_pending else "   9.000ms"),
                 tree_line(1, "setup()", "/src/app/main.cpp:5"),
                 tree_line(2, "read_config()", "/src/app/main.cpp:50")]
        for i in range(9):
            pending = with_pending and i == 8
            lines.append(tree_line(1, "request_%d()" % i, "/src/app/main.cpp:%d" % (10 + i), "  pending " if pending else "   1.000us"))
            lines.append(tree_line(2, "handle(int)", "/src/app/req.cpp:%d" % (100 + i), "  pending " if pending else "   1.000us"))
            lines.append(tree_line(3, "parse_%d()" % i, "/src/app/req.cpp:200"))
            lines.append(tree_line(4, "token_%d()" % i, "/src/app/req.cpp:300"))
            lines.append(tree_line(3, "store_%d()" % i, "/src/app/req.cpp:201"))
        lines.append(tree_line(1, "teardown()", "/src/app/main.cpp:90"))
        return support.write(self.dir, "requests.trace", "".join(lines))

    def test_what_the_matching_calls_did_inside_goes_first(self):
        path = self.make(with_pending=False)
        whole = digest(path, focus="handle", budget=100000)
        self.assertEqual((whole.count("|_ handle(int)"), whole.count("|_ parse_"), whole.count("|_ token_")), (9, 9, 9))
        self.assertIn("3 calls outside the focus", whole.splitlines()[-1])  # setup, read_config, teardown
        stages = []
        for budget in range(len(whole), 0, -10):
            text = digest(path, focus="handle", budget=budget)
            stage = (text.count("|_ handle(int)"), text.count("|_ parse_"), text.count("|_ token_"))
            last = text.splitlines()[-1]
            if stage[0] == 0:  # no path to a match fits any more: the first matches are listed without paths
                self.assertEqual(stage[1:], (0, 0))
                self.assertIn("Of the 9 matching calls, none has a line in the tree", last)
                self.assertRegex(text, r"\nThe first [1-5] of the 9 matching calls, without their paths:\n   ?1\. ")
            elif stage[0] < 9:  # a match is hidden only when nothing below any match is shown any more
                self.assertLessEqual(len(text), budget)
                self.assertEqual(stage[1:], (0, 0))
                self.assertIn("Of the 9 matching calls, %d " % (9 - stage[0]), last)
            else:
                self.assertLessEqual(len(text), budget)
                self.assertNotIn("matching calls,", last)
            if stage[1] < 9:  # the first level below the matches goes after the second
                self.assertEqual(stage[2], 0)
            self.assertEqual(text.count("|_ request_"), stage[0])  # each match with its path, no path without its match
            if not stages or stages[-1] != stage:
                stages.append(stage)
        # in this order: the second level below the matches, the first, then the matches themselves
        self.assertEqual(stages[:3], [(9, 9, 9), (9, 9, 0), (9, 0, 0)])
        self.assertGreater(len(stages), 4)
        self.assertEqual([s[0] for s in stages], sorted((s[0] for s in stages), reverse=True))
        self.assertEqual(stages[-1], (0, 0, 0))
        text = digest(path, focus="handle", budget=len(whole) - 10)
        self.assertIn("\u2026 (+1 call, 1 level deeper)", text)
        self.assertIn("9 calls made inside the matching calls", text.splitlines()[-1])

    def test_matches_go_last_and_from_the_middle(self):
        path = self.make(with_pending=False)
        all_matches = len(digest(path, focus="handle", budget=1900))
        floor = len(digest(path, focus="handle", budget=1))
        text = digest(path, focus="handle", budget=(all_matches + floor) // 2)
        shown = [int(l.split("request_")[1][0]) for l in text.splitlines() if "|_ request_" in l]
        self.assertTrue(0 < len(shown) < 9, shown)
        self.assertIn(0, shown)  # the first and the last request stay longest
        self.assertIn(8, shown)
        self.assertEqual(text.count("|_ handle(int)"), len(shown))  # a path is never left without its match
        hidden = 9 - len(shown)
        self.assertIn("Of the 9 matching calls, %d %s hidden" % (hidden, "is" if hidden == 1 else "are"), text.splitlines()[-1])
        said = sum(int(l.split(", ")[1].split()[0]) for l in text.splitlines() if "of them matching" in l)
        self.assertEqual(said, hidden)  # every hidden match is behind a line that says so
        self.assertEqual(shown, sorted(shown))

    def test_matches_near_the_end_of_a_crashed_run_stay_longest(self):
        path = self.make(with_pending=True)
        floor = len(digest(path, focus="handle", budget=1))
        text = digest(path, focus="handle", budget=floor + 330)
        shown = [int(l.split("request_")[1][0]) for l in text.splitlines() if "|_ request_" in l]
        self.assertIn(8, shown)  # the request the run ended in: protected
        self.assertIn("[  pending ] |  |_ handle(int)", text)
        self.assertLess(len(shown), 9)
        text = digest(path, focus="handle", budget=1)  # impossible: the protected lines alone
        self.assertEqual([l for l in text.splitlines() if "|_ handle(int)" in l], ["[  pending ] |  |_ handle(int)  (called from: req.cpp:108)"])
        self.assertIn("Of the 9 matching calls, 8 are hidden", text.splitlines()[-1])

    def test_a_depth_limit_says_which_matches_it_hides(self):
        path = self.make(with_pending=False)
        text = digest(path, focus="handle", depth=1, budget=100000)
        self.assertEqual(text.count("|_ handle(int)"), 0)
        self.assertEqual(text.count("\u2026 (+4 calls, 3 levels deeper, 1 of them matching)"), 9)
        self.assertIn("Of the 9 matching calls, 9 are hidden", text.splitlines()[-1])

    def test_speed_with_focus(self):
        # the usual shape: a hot loop, the matches folded into a few lines
        path = support.write(self.dir, "big.trace", support.synthetic_loop(100000))
        started = time.process_time()
        text = digest(path, focus="tiny_work")
        self.assertLess(time.process_time() - started, support.SPEED_LIMIT_SECONDS)
        self.assertLessEqual(len(text), 8000)
        # every function inside the 50,000 passes of one loop, compared
        started = time.process_time()
        text = digest(path, focus="step", flat=True, compare=True)
        self.assertLess(time.process_time() - started, support.SPEED_LIMIT_SECONDS)
        self.assertIn("\nCompared: where one call of a caller made several of the listed calls from one line", text)
        # one call that made 50,000 calls itself, and 50,000 calls that made one each, as tables
        started = time.process_time()
        text = digest(path, focus="run_loop", by_line=True)
        self.assertLess(time.process_time() - started, support.SPEED_LIMIT_SECONDS)
        self.assertRegex(text, r"\nIn the order they were made, by line of loop\.cpp: \(25 \u00d71000, 27\) \u00d7\d+, 25 \u00d7\d+$")
        started = time.process_time()
        text = digest(path, focus="step", by_line=True)
        self.assertLess(time.process_time() - started, support.SPEED_LIMIT_SECONDS)
        self.assertRegex(text, r"\n  loop\.cpp:15  tiny_work\(int\): 1 \u00d7\d{5}$")
        # the hard shape: thousands of matches that do not fold, nearly all of them to be dropped
        lines = [support.header("01-01-2026 12:00:00.000", 1), tree_line(0, "main", "start.c:1")]
        for i in range(10000):
            lines.append(tree_line(1, "request_%d()" % i, "/src/app/main.cpp:%d" % i))
            lines.append(tree_line(2, "handle(int)", "/src/app/req.cpp:%d" % i))
            lines.append(tree_line(3, "parse_%d()" % i, "/src/app/req.cpp:200"))
            lines.append(tree_line(4, "token()", "/src/app/req.cpp:300"))
        path = support.write(self.dir, "many.trace", "".join(lines))
        started = time.process_time()
        text = digest(path, focus="handle")
        self.assertLess(time.process_time() - started, support.SPEED_LIMIT_SECONDS)
        self.assertLessEqual(len(text), 8000)
        shown = text.count("|_ handle(int)")
        self.assertGreater(shown, 20)
        self.assertIn("Of the 10000 matching calls, %d are hidden" % (10000 - shown), text.splitlines()[-1])
        self.assertIn("|_ request_0()", text)  # the first and the last stay
        self.assertIn("|_ request_9999()", text)

    def test_without_focus_the_rules_are_the_old_ones(self):
        path = self.make(with_pending=False)
        text = digest(path, budget=1500)
        self.assertLessEqual(len(text), 1500)
        self.assertNotIn("matching", text)
        self.assertIn("below depth", text.splitlines()[-1])


class DigestCallNoteTest(unittest.TestCase):
    """`call N from this line` on the lines of the tree."""

    LEGEND = ("(call N from this line: the Nth call its caller made from that line, within this one call of the "
              "caller; a line without the note was the first.)")

    def make(self):
        text = support.header("01-01-2026 10:00:00.000", 7) + "".join(line + "\n" for line in [
            "[01-01-2026 10:00:00.001] [   9.000ms] main  (called from: start.c:1)",
            "[01-01-2026 10:00:00.001] [   8.000ms] |_ run()  (called from: /src/app/main.cpp:10)",
            "[01-01-2026 10:00:00.001] [ 100.000us] |  |_ step()  (called from: /src/app/run.cpp:5)",
            "[01-01-2026 10:00:00.001] [  10.000us] |  |  |_ extra()  (called from: /src/app/step.cpp:2)",
            "[01-01-2026 10:00:00.002] [ 100.000us] |  |_ step()  (called from: /src/app/run.cpp:5)",
            "[01-01-2026 10:00:00.003] [ 100.000us] |  |_ step()  (called from: /src/app/run.cpp:5)",
            "[01-01-2026 10:00:00.004] [ 100.000us] |  |_ step()  (called from: /src/app/run.cpp:9)",
            "[01-01-2026 10:00:00.005] [ 100.000us] |  |_ other()  (called from: /src/app/run.cpp:5)",
            "[01-01-2026 10:00:00.006] [ 100.000us] |  |_ step()  (called from: /src/app/run.cpp:5)",
            "[01-01-2026 10:00:00.006] [  10.000us] |  |  |_ extra()  (called from: /src/app/step.cpp:2)",
            "[01-01-2026 10:00:00.007] [ 100.000us] |  |_ unknown_site()  (called from: run():???)",
            "[01-01-2026 10:00:00.008] [ 100.000us] |  |_ unknown_site()  (called from: run():???)",
            "[01-01-2026 10:00:00.008] [  10.000us] |  |  |_ extra()  (called from: /src/app/step.cpp:2)",
        ])
        return support.write(support.make_tempdir(self), "notes.trace", text)

    def test_a_call_that_was_not_the_first_from_its_line_says_which_it_was(self):
        lines = digest(self.make()).splitlines()
        tree = [line[13:] for line in lines if line.startswith("[")]
        self.assertEqual(tree, [
            "main  (called from: start.c:1)",
            "|_ run()  (called from: main.cpp:10)",
            "|  |_ step()  (called from: run.cpp:5)",  # the first call: no note
            "|  |  |_ extra()  (called from: step.cpp:2)",
            # two calls that follow each other and did the same, folded: the note covers both
            "|  |_ step()  (called from: run.cpp:5, calls 2 to 3 from this line)  \u00d72 (total 200.000us)",
            "|  |_ step()  (called from: run.cpp:9)",  # the first call from another line
            "|  |_ other()  (called from: run.cpp:5)",  # another function from the same line
            "|  |_ step()  (called from: run.cpp:5, call 4 from this line)",
            "|  |  |_ extra()  (called from: step.cpp:2)",  # the first call of its own caller
            "|  |_ unknown_site()  (called from: run():???)",  # no line number: nothing to count by
            "|  |_ unknown_site()  (called from: run():???)",
            "|  |  |_ extra()  (called from: step.cpp:2)",
        ])
        # the legend stands in front of the last line, once
        self.assertEqual(lines[-2], self.LEGEND)
        self.assertTrue(lines[-1].startswith("Hidden: 1 repeated call folded"))
        self.assertEqual(sum(1 for line in lines if line == self.LEGEND), 1)

    def test_no_note_no_legend(self):
        text = digest(support.sample("exit_from_nested.trace"))
        self.assertNotIn("from this line", text)
        self.assertTrue(text.splitlines()[-1].startswith("Nothing hidden"))

    def test_the_tree_and_the_crash_tail_give_a_frame_the_same_number(self):
        from runtime_eyes.cslg_crash_tail import crash_tail
        found = 0
        for name in SAMPLES:
            path = support.sample(name)
            pending = [line for line in digest(path, budget=10 ** 6).splitlines() if line.startswith("[  pending ]")]
            for frame in crash_tail(path).splitlines():
                if frame.startswith("  ") and re.search(r", call \d+ from this line\)$", frame):
                    found += 1
                    self.assertTrue(any(line.endswith(frame.strip()) for line in pending), "%s: %s" % (name, frame))
        self.assertGreaterEqual(found, 4)  # null_deref, uncaught_exception and two frames of billing

    def test_the_note_stays_when_the_calls_before_it_are_hidden(self):
        path = support.sample("null_deref.trace")
        noted = "process_request(Record const*, int, int)  (called from: null_deref.cpp:44, call 4 from this line)"
        for budget in (8000, 900, 1):
            self.assertIn("[  pending ] |  |_ " + noted, digest(path, budget=budget).splitlines(), budget)
        # with a focus the three calls before it stand behind a summary line
        text = digest(path, focus="label_length", budget=900)
        self.assertIn("[  pending ] |  |_ " + noted, text.splitlines())
        self.assertIn(self.LEGEND, text.splitlines())

    def test_every_number_is_the_count_of_the_trace(self):
        # each note of a whole tree against a count made from the trace's lines
        checked = 0
        for name in SAMPLES:
            path = support.sample(name)
            expected = {}
            for run in trace.select_latest_run(path).runs:
                for line in run.lines:
                    if line.is_event or line.parent is None or line.site_line is None:
                        continue
                    before = sum(1 for call in line.parent.children[:line.parent.children.index(line)]
                                 if not call.is_event and (call.name, call.site) == (line.name, line.site))
                    if before:
                        expected.setdefault(before + 1, 0)
                        expected[before + 1] += 1
            printed = {}
            for line in digest(path, budget=10 ** 6).splitlines():
                one = re.search(r", call (\d+) from this line\)", line)
                many = re.search(r", calls (\d+) to (\d+) from this line\)", line)
                numbers = [int(one.group(1))] if one else (
                    list(range(int(many.group(1)), int(many.group(2)) + 1)) if many else [])
                # a line inside a folded subtree stands for the same call of every repeat
                for number in numbers:
                    printed[number] = printed.get(number, 0) + 1
                    checked += 1
            for number, count in printed.items():
                self.assertLessEqual(count, expected.get(number, 0), "%s: call %d" % (name, number))
        self.assertGreater(checked, 10)


class DigestHintTest(unittest.TestCase):
    def test_a_run_with_very_few_calls_gets_a_question(self):
        path = support.write(support.make_tempdir(self), "readme.trace", support.README_CRASH)
        lines = digest(path).splitlines()
        self.assertEqual(lines[3], trace.few_calls_hint(trace.select_latest_run(path).runs))
        self.assertTrue(lines[3].startswith("This run has only 3 calls. "))
        self.assertNotIn("has only", digest(support.sample("exit_from_nested.trace")))


class DigestFocusListTest(unittest.TestCase):
    """`--focus`: which functions matched, the matches as a list, and never nothing."""

    def setUp(self):
        self.dir = support.make_tempdir(self)

    def make(self):
        """Three orders of two items each: every order is checked, every item priced."""
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1")]
        for _ in range(3):
            lines.append(tree_line(1, "handle_order(int)", "/src/app/main.cpp:20"))
            lines.append(tree_line(2, "Order::check() const", "/src/app/order.cpp:40"))
            for _ in range(2):
                lines.append(tree_line(2, "price_of(Item const&)", "/src/app/order.cpp:44"))
                lines.append(tree_line(3, "Catalog::check(int) const", "/src/app/price.cpp:12"))
        return support.write(self.dir, "orders.trace", "".join(lines))

    def test_the_header_names_the_functions_that_matched(self):
        path = self.make()
        lines = digest(path, focus="check").splitlines()
        at = lines.index("Focus on calls whose name contains 'check': 9 matching calls of 2 functions:")
        self.assertEqual(lines[at + 1:at + 3], ["  6  Catalog::check(int) const", "  3  Order::check() const"])
        self.assertTrue(lines[at + 3].startswith("Thread 7 "))
        # one function: the line as it always was
        self.assertIn("Focus on calls whose name contains 'Order::check': 3 matching calls\n", digest(path, focus="Order::check"))
        self.assertNotIn("functions", digest(path, focus="Order::check"))

    def test_a_long_list_of_functions_is_capped(self):
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1")]
        for i in range(12):
            for _ in range(i + 1):
                lines.append(tree_line(1, "step_%02d()" % i, "/src/app/main.cpp:%d" % (20 + i)))
        path = support.write(self.dir, "steps.trace", "".join(lines))
        text = digest(path, focus="step_")
        self.assertIn("78 matching calls of 12 functions:\n  12  step_11()\n  11  step_10()\n", text)
        self.assertIn("\n   5  step_04()\n  … and 4 more functions (10 calls); a narrower focus lists them\n", text)
        self.assertNotIn("step_03()\n  …", text)

    def test_flat_lists_every_match_with_its_place(self):
        path = self.make()
        text = digest(path, focus="Catalog::check", flat=True)
        lines = text.splitlines()
        start = next(i for i, line in enumerate(lines) if line.startswith("The matching calls in the order"))
        self.assertEqual(lines[start + 1:], [
            "  1. [   1.000us] Catalog::check(int) const  (called from: price.cpp:12)  in price_of",
            "  2. [   1.000us] Catalog::check(int) const  (called from: price.cpp:12)  in price_of (call 2 from order.cpp:44)",
            "  3. [   1.000us] Catalog::check(int) const  (called from: price.cpp:12)  in price_of, under handle_order (call 2 from main.cpp:20)",
            "  4. [   1.000us] Catalog::check(int) const  (called from: price.cpp:12)  in price_of (call 2 from order.cpp:44), under handle_order (call 2 from main.cpp:20)",
            "  5. [   1.000us] Catalog::check(int) const  (called from: price.cpp:12)  in price_of, under handle_order (call 3 from main.cpp:20)",
            "  6. [   1.000us] Catalog::check(int) const  (called from: price.cpp:12)  in price_of (call 2 from order.cpp:44), under handle_order (call 3 from main.cpp:20)",
            "Listed all 6 matching calls.",
        ])
        self.assertNotIn("|_", text)  # a list, no tree
        # a call that was not the first from its own line says so, as in the crash tail
        text = digest(path, focus="price_of", flat=True)
        self.assertIn("  2. [   1.000us] price_of(Item const&)  (called from: order.cpp:44, call 2 from this line)  in handle_order\n", text)
        self.assertIn("  6. [   1.000us] price_of(Item const&)  (called from: order.cpp:44, call 2 from this line)  in handle_order "
                      "(call 3 from main.cpp:20)\n", text)

    def test_flat_keeps_the_first_and_the_last_under_a_tight_budget(self):
        path = self.make()
        whole = digest(path, focus="check", flat=True)
        self.assertIn("Listed all 9 matching calls.", whole)
        text = digest(path, focus="check", flat=True, budget=len(whole) - 300)
        self.assertLessEqual(len(text), len(whole) - 300)
        numbers = [int(line.split(".")[0]) for line in text.splitlines() if re.match(r"^  \d\. ", line)]
        hidden = 9 - len(numbers)
        self.assertGreater(hidden, 0)
        self.assertEqual(numbers[-3:], [7, 8, 9])
        self.assertEqual(numbers[:-3], list(range(1, len(numbers) - 2)))
        self.assertIn("  … (+%d matching call%s)" % (hidden, "" if hidden == 1 else "s"), text.splitlines())
        self.assertEqual(text.splitlines()[-1], "Listed %d of the 9 matching calls: the first %d and the last 3. "
                         "A larger budget lists more; a narrower focus matches fewer." % (len(numbers), len(numbers) - 3))

    def test_flat_marks_and_threads(self):
        text = digest(support.sample("worker_threads.trace"), focus="process_chunk", flat=True)
        labels = [line for line in text.splitlines() if line.startswith("Thread ")]
        self.assertEqual(len(labels), 2)  # the two workers that made such calls, each named once
        self.assertEqual(text.splitlines()[-1], "Listed all 10 matching calls.")
        # the call the run ended in keeps its field
        text = digest(support.sample("null_deref.trace"), focus="label_length", flat=True)
        self.assertRegex(text, r"\n  4\. \[  pending \] label_length\(Record const\*\)  \(called from: ")
        # a frame an exception left keeps its mark, in the field and in front of the name
        text = digest(support.sample("caught_exception.trace"), focus="convert_item", flat=True)
        self.assertRegex(text, r"\n  2\. \[! *[0-9.]+(?:ns|us|ms|s )\] !_ convert_item\(std::string const&\)  \(called from: caught_exception\.cpp:\d+\)"
                               r"  in process_item \(call 2 from caught_exception\.cpp:\d+\)\n")

    def test_flat_needs_a_focus(self):
        path = self.make()
        with self.assertRaises(trace.TraceError):
            digest(path, flat=True)
        # no match: both forms say what that means, and the flat one prints no list
        nothing = digest(path, focus="no_such_function", flat=True)
        self.assertTrue(nothing.splitlines()[-1].startswith("No call matches: no function with this text"), nothing)
        self.assertNotIn("one line each", nothing)
        self.assertIn("\nNo call matches: no function with this text in its name ran in this run.",
                      digest(path, focus="no_such_function"))

    def test_called_from_is_a_focus_by_call_site(self):
        path = self.make()
        # the calls made from one line, whatever they call
        text = digest(path, called_from="order.cpp:44", flat=True)
        self.assertIn("\nFocus on calls made from 'order.cpp:44': 6 matching calls\n", text)
        self.assertEqual(text.splitlines()[-1], "Listed all 6 matching calls.")
        self.assertEqual(text.count("price_of(Item const&)  (called from: order.cpp:44"), 6)
        # the call site as the trace has it, the number alone, and another case
        for site in ("/src/app/order.cpp:44", "44", ":44", "ORDER.cpp:44"):
            self.assertIn(": 6 matching calls\n", digest(path, called_from=site, flat=True), site)
        # a line number is the whole number: line 4 is not line 44
        self.assertIn("'order.cpp:4': 0 matching calls\n" + cslg_digest.NO_SITE_MATCH, digest(path, called_from="order.cpp:4"))
        # without a line number: every call made from that file
        self.assertIn("Focus on calls made from 'order.cpp': 9 matching calls of 2 functions:\n"
                      "  6  price_of(Item const&)\n  3  Order::check() const\n", digest(path, called_from="order.cpp"))
        # the tree keeps the paths to the calls from that line, as for a focus by name
        tree = digest(path, called_from="price.cpp:12")
        self.assertIn("|_ Catalog::check(int) const  (called from: price.cpp:12)", tree)
        self.assertNotIn("Order::check", tree)
        self.assertIn(" outside the focus", tree.splitlines()[-1])

    def test_called_from_narrows_a_focus_by_name(self):
        path = self.make()
        text = digest(path, focus="check", called_from="order.cpp:40", flat=True)
        self.assertIn("\nFocus on calls whose name contains 'check' and that were made from 'order.cpp:40': 3 matching calls\n", text)
        self.assertEqual(text.count("Order::check() const  (called from: order.cpp:40)"), 3)
        self.assertNotIn("Catalog::check", text)
        # none matches both: the line says how many match each alone
        text = digest(path, focus="Catalog", called_from="order.cpp:40")
        self.assertIn(": 0 matching calls\nNo call matches both the name and the call site: 6 match the name alone, "
                      "3 the call site alone.\n", text)
        # the list's numbers are those of the narrowed focus, for `only` too
        lines = digest(path, called_from="order.cpp:44", only=2).splitlines()
        at = lines.index("Focus on call 2 of the 6 calls made from 'order.cpp:44', as --flat numbers them:")
        self.assertIn("price_of(Item const&)  (called from: order.cpp:44, call 2 from this line)  in handle_order", lines[at + 1])
        with self.assertRaises(trace.TraceError) as raised:
            digest(path, called_from="order.cpp:44", only=7)
        self.assertIn("the focus on calls made from 'order.cpp:44' matches 6 calls, so `only` is a number from 1 to 6",
                      str(raised.exception))
        # the count column and its comparison work with a focus by call site alone
        items = self.make_items([1, 2, 1, 0, 1])
        text = digest(items, called_from="load.cpp:31", flat=True, count="Store::put")
        self.assertIn("  handle_item(int)  (called from: load.cpp:31)  in load: 1, 2, 1, 0, 1\n"
                      "    their numbers in the list: 1, 2, 3, 4, 5\n", text)
        self.assertEqual(text.splitlines()[-1], "Listed all 5 matching calls.")  # not the sixth, made from another line

    def test_a_focus_takes_several_texts(self):
        path = self.make()
        # the calls of two functions in one list, in the order they were made
        text = digest(path, focus=["Order::check", "price_of"], flat=True)
        self.assertIn("\nFocus on calls whose name contains 'Order::check' or 'price_of': 9 matching calls of 2 functions:\n"
                      "  6  price_of(Item const&)\n  3  Order::check() const\n", text)
        listed = [re.match(r"^  \d\. \[.{10}\] ([\w:]+)", line) for line in text.splitlines()]
        self.assertEqual([found.group(1) for found in listed if found], ["Order::check", "price_of", "price_of"] * 3)
        self.assertEqual(text.splitlines()[-1], "Listed all 9 matching calls.")
        # one text in a list is the one text, and a text given twice counts once
        self.assertEqual(digest(path, focus=["price_of"], flat=True), digest(path, focus="price_of", flat=True))
        self.assertEqual(digest(path, focus=["price_of", "price_of"], flat=True), digest(path, focus="price_of", flat=True))
        self.assertIn("'Order::check', 'price_of' or 'Catalog': 15 matching calls of 3 functions:",
                      digest(path, focus=["Order::check", "price_of", "Catalog"]))
        # several call sites: the calls made from each of them
        text = digest(path, called_from=["order.cpp:40", "price.cpp:12"], flat=True)
        self.assertIn("\nFocus on calls made from 'order.cpp:40' or 'price.cpp:12': 9 matching calls of 2 functions:\n", text)
        self.assertNotIn("price_of(Item const&)  (called from: order.cpp:44", text)
        # names and call sites: a call needs one of each kind
        text = digest(path, focus=["check", "price_of"], called_from=["order.cpp:40", "order.cpp:44"], flat=True)
        self.assertIn("\nFocus on calls whose name contains 'check' or 'price_of' and that were made from 'order.cpp:40' or "
                      "'order.cpp:44': 9 matching calls of 2 functions:\n", text)
        self.assertNotIn("Catalog::check", text)
        # the tree takes them too, and `only` the numbers of the one list
        tree = digest(path, focus=["Order::check", "Catalog::check"])
        self.assertIn("|_ Order::check() const  (called from: order.cpp:40)", tree)
        self.assertIn("|_ Catalog::check(int) const  (called from: price.cpp:12)", tree)
        lines = digest(path, focus=["Order::check", "price_of"], only=4).splitlines()
        at = lines.index("Focus on call 4 of the 9 calls whose name contains 'Order::check' or 'price_of', as --flat numbers them:")
        self.assertIn("Order::check() const  (called from: order.cpp:40)  in handle_order (call 2 from main.cpp:20)", lines[at + 1])

    def test_a_text_of_several_that_matches_nothing_is_named(self):
        # with one text, no match is the whole answer; with two, the other one's list would hide a misspelled name
        path = self.make()
        text = digest(path, focus=["price_of", "Ordr::check"], flat=True)
        self.assertIn("\nFocus on calls whose name contains 'price_of' or 'Ordr::check': 6 matching calls\n"
                      "Nothing matches 'Ordr::check' alone: no function with this text in its name ran in this run. "
                      "Check its spelling against the source.\n", text)
        self.assertEqual(text.splitlines()[-1], "Listed all 6 matching calls.")
        text = digest(path, called_from=["order.cpp:44", "order.cpp:4"])
        self.assertIn("\nNothing matches 'order.cpp:4' alone: no call of this run was made from a call site with this text.\n",
                      text)
        self.assertIn("\nNothing matches 'Ordr::check' alone: ", digest(path, focus=["price_of", "Ordr::check"], only=2))
        # several texts without a call share one line: a reader may give a handful of names to learn which of them ran
        text = digest(path, focus=["throw_error", "price_of", "retry", "Order::check", "abort_order"], flat=True)
        self.assertIn("\nNothing matches 'throw_error', 'retry' or 'abort_order' alone: no function with one of these texts "
                      "in its name ran in this run. Check their spelling against the source.\n", text)
        self.assertEqual(text.count("Nothing matches"), 1)
        # every text has calls: no such line, also when the two kinds together leave one of them without a call
        self.assertNotIn("Nothing matches", digest(path, focus=["price_of", "Order::check"], called_from="order.cpp:44"))
        # no text has calls: the line of a focus without a match, in the words for several
        text = digest(path, focus=["nope", "neither"])
        self.assertIn(": 0 matching calls\nNo call matches: no function with one of these texts in its name ran in this run. ",
                      text)
        self.assertNotIn("Nothing matches", text)
        self.assertIn(": 0 matching calls\nNo call matches: no call of this run was made from a call site with one of these "
                      "texts. ", digest(path, called_from=["a.cpp:1", "b.cpp:2"]))

    def make_items(self, stores, alike=False):
        """One call of load() that handles len(stores) items from one line; item
        number i stores stores[i] times, two levels below it. The items take
        turns between two ways through handle_item(), so that two neighbours
        never fold into one line, unless they are to be `alike`."""
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1"),
                 tree_line(1, "load()", "/src/app/main.cpp:20")]
        for item, count in enumerate(stores):
            lines.append(tree_line(2, "handle_item(int)", "/src/app/load.cpp:31"))
            lines.append(tree_line(3, "validate(int)", "/src/app/item.cpp:%d" % (10 if alike else 10 + item % 2)))
            for _ in range(count):
                lines.append(tree_line(4, "Store::put(int)", "/src/app/item.cpp:50"))
        lines.append(tree_line(1, "handle_item(int)", "/src/app/main.cpp:22"))  # one more call, from another place
        return support.write(self.dir, "items.trace", "".join(lines))

    def test_count_says_what_each_listed_call_did_inside(self):
        path = self.make_items([1, 2, 1, 0, 1])
        lines = digest(path, focus="handle_item", flat=True, count="Store::put").splitlines()
        at = lines.index("Focus on calls whose name contains 'handle_item': 6 matching calls")
        self.assertEqual(lines[at + 1], "`N inside`: how many calls whose name contains 'Store::put' the listed call made inside "
                                        "it, at any depth. The run has 5 such calls of 1 function.")
        # the answer the option is for: the calls from one line whose counts differ
        self.assertEqual(lines[at + 2:at + 5], [
            "Listed calls that one call of their caller made from one line, where the counts differ, in the order of the calls:",
            "  handle_item(int)  (called from: load.cpp:31)  in load: 1, 2, 1, 0, 1",
            # the numbers the calls have in the list, for --only and for a list that is cut in the middle
            "    their numbers in the list: 1, 2, 3, 4, 5"])
        listed = [line for line in lines if re.match(r"  \d\. ", line)]
        self.assertEqual([line[:30] for line in listed], [
            "  1. [   1.000us] 1 inside  ha", "  2. [   1.000us] 2 inside  ha", "  3. [   1.000us] 1 inside  ha",
            "  4. [   1.000us] 0 inside  ha", "  5. [   1.000us] 1 inside  ha", "  6. [   1.000us] 0 inside  ha"])
        self.assertTrue(listed[3].endswith("handle_item(int)  (called from: load.cpp:31, call 4 from this line)  in load"))
        self.assertEqual(lines[-1], "Listed all 6 matching calls.")
        # the same list without the option has no such column and no such lines
        plain = digest(path, focus="handle_item", flat=True)
        self.assertNotIn("inside", plain)
        self.assertEqual(len(plain.splitlines()), len(lines) - 4)

    def test_count_with_equal_counts_and_with_none(self):
        path = self.make_items([2, 2, 2])
        text = digest(path, focus="handle_item(int)  ", flat=True, count="put")
        self.assertIn("0 matching calls", text)  # a focus is a part of a name, not of a line
        text = digest(path, focus="handle_item", flat=True, count="put")
        self.assertIn("\nWhere one call of a caller made several of the listed calls from one line, they all have the same count.\n",
                      text)
        self.assertNotIn("where the counts differ", text)
        # nothing to count: the word matches no call of the run
        text = digest(path, focus="handle_item", flat=True, count="Store::get")
        self.assertIn("at any depth. No such call ran in this run: check the spelling against the source.\n", text)
        self.assertEqual(text.count(" 0 inside  "), 4)
        # a word that matches several functions says so
        text = digest(path, focus="load", flat=True, count="a")
        self.assertIn("The run has 9 such calls of 4 functions: 4 handle_item(int), 3 validate(int), 1 load(), 1 main.", text)
        self.assertEqual(text.splitlines()[-1], "Listed the one matching call.")
        # every validate() is the only call from its line in its caller: there is nothing to compare, and the output says so
        text = digest(path, focus="validate", flat=True, count="put")
        self.assertIn("\nNone of the listed calls was made from the same line as another by one call of their caller, so there is "
                      "no group to compare: read the column.\n", text)
        self.assertEqual(text.count(" 2 inside  validate(int)"), 3)

    def test_count_columns_line_up_and_long_groups_are_shortened(self):
        path = self.make_items([0] * 9 + [12] + [0] * 5 + [1, 2, 3] + [4] * 30)
        lines = digest(path, focus="handle_item", flat=True, count="put", budget=10 ** 6).splitlines()
        self.assertIn("   1. [   1.000us]  0 inside  handle_item(int)  (called from: load.cpp:31)  in load", lines)
        self.assertTrue(any(line.startswith("  10. [   1.000us] 12 inside  handle_item(int)") for line in lines))
        group = [line for line in lines if line.startswith("  handle_item(int)  (called from: load.cpp:31)  in load: ")]
        self.assertEqual(group, ["  handle_item(int)  (called from: load.cpp:31)  in load: 0 \u00d79, 12, 0 \u00d75, 1, 2, 3, 4 \u00d730"])
        # a long loop: the numbers of the calls that stand out against the count most of them have
        self.assertEqual(lines[lines.index(group[0]) + 1],
                         "    the numbers in the list of the calls whose count is not 4: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, \u2026")
        # the short form of a run of equal counts is explained where it is printed, and only there
        self.assertTrue(any(line.endswith("in the order of the calls (`0 \u00d75` stands for five calls in a row with the "
                                          "count 0):") for line in lines))
        self.assertNotIn("stands for five calls", digest(self.make_items([1, 2, 1, 0, 1]), focus="handle_item", flat=True, count="put"))
        self.assertEqual(cslg_digest._counts_text(list(range(40))), ", ".join(str(n) for n in range(24)) + ", \u2026")

    def test_count_needs_the_list(self):
        path = self.make_items([1, 0])
        with self.assertRaises(trace.TraceError) as raised:
            digest(path, focus="handle_item", count="put")
        self.assertIn("give a focus and flat as well", str(raised.exception))
        with self.assertRaises(trace.TraceError):
            digest(path, count="put")

    def test_compare_names_what_the_calls_from_one_line_did_differently(self):
        path = self.make_items([1, 2, 1, 0, 1])
        lines = digest(path, focus="handle_item", flat=True, compare=True).splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("Compared: the listed calls that one call of "
                                                                       "their caller made from one line, group by group."))
        self.assertEqual(lines[at + 1:at + 3], [
            "  handle_item(int)  (called from: load.cpp:31)  in load, calls 1, 2, 3, 4, 5 of the list:",
            "    Store::put(int): 1, 2, 1, 0, 1"])  # validate(int) ran once in each: not named
        self.assertTrue(lines[at + 3].startswith("The matching calls in the order they were made"))
        # the list itself is the plain flat list
        plain = digest(path, focus="handle_item", flat=True).splitlines()
        self.assertEqual(lines[:at] + lines[at + 3:], plain)
        # with --count as well, both stand in front of the list
        both = digest(path, focus="handle_item", flat=True, compare=True, count="put")
        self.assertIn("where the counts differ", both)
        self.assertIn("\n    Store::put(int): 1, 2, 1, 0, 1\nThe matching calls", both)
        # nothing differs, and nothing to compare
        self.assertIn("\nCompared: where one call of a caller made several of the listed calls from one line, the same "
                      "functions ran the same number of times inside each of them.\n",
                      digest(self.make_items([2, 2, 2]), focus="handle_item", flat=True, compare=True))
        self.assertIn("\n" + cslg_digest.NOTHING_TO_COMPARE + "\n", digest(path, focus="validate", flat=True, compare=True))
        with self.assertRaises(trace.TraceError) as raised:
            digest(path, focus="handle_item", compare=True)
        self.assertIn("give a focus and flat as well", str(raised.exception))

    def test_compare_puts_first_what_tells_most(self):
        # four passes of a loop; the fourth takes another branch and throws
        reads, checks = [3, 5, 2, 4], [2, 2, 2, 1]
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1"),
                 tree_line(1, "run()", "/src/app/main.cpp:20")]
        for number in range(4):
            last = number == 3
            lines.append(tree_line(2, "pass(int)", "/src/app/loop.cpp:10", "!  1.000us" if last else "   1.000us"))
            lines.extend(tree_line(3, "read(int)", "/src/app/pass.cpp:5") for _ in range(reads[number]))
            lines.extend(tree_line(3, "check(int)", "/src/app/pass.cpp:6") for _ in range(checks[number]))
            lines.append(tree_line(3, "parse(int)", "/src/app/pass.cpp:7"))
            lines.append(tree_line(4, "plain()" if last else "quoted()", "/src/app/parse.cpp:%d" % (31 if last else 30)))
            if last:
                lines.append("[01-01-2026 10:00:00.000] [  throw   ] |  |  !! throw std::runtime_error \"bad\"  "
                             "(thrown at: /src/app/pass.cpp:9)\n")
        lines.append("[01-01-2026 10:00:00.000] [  catch   ] |  !! catch std::runtime_error \"bad\"  "
                     "(caught at: /src/app/main.cpp:21)\n")
        path = support.write(self.dir, "passes.trace", "".join(lines))
        text = digest(path, focus="pass(", flat=True, compare=True)
        block = text.split("comes first, and of that what did not happen at all in some of them.\n", 1)[1]
        self.assertEqual(block.split("\nThe matching calls", 1)[0].splitlines(), [
            "  pass(int)  (called from: loop.cpp:10)  in run, calls 1, 2, 3, 4 of the list:",
            # one call differs, and what it is about was not there at all in some: nearest to the call first
            "    !! throw std::runtime_error: 0, 0, 0, 1",
            "    quoted(): 1, 1, 1, 0",
            "    plain(): 0, 0, 0, 1",
            # one call differs, by a number
            "    check(int): 2, 2, 2, 1",
            # every call differs: the same work on more or less input
            "    read(int): 3, 5, 2, 4",
        ])  # parse(int) ran once in each pass and is not named; the catch lies outside the passes

    def test_compare_on_a_long_group_and_many_functions(self):
        # 31 passes: the count most of them have is 2, and the one pass that differs is named by its number
        text = digest(self.make_items([2] * 20 + [0] + [2] * 10), focus="handle_item", flat=True, compare=True, budget=10 ** 6)
        self.assertIn("in some of them. `0 \u00d75` stands for five calls in a row with the count 0.\n", text)
        self.assertIn("\n  handle_item(int)  (called from: load.cpp:31)  in load, 31 calls, numbers 1 to 31 of the list:\n"
                      "    Store::put(int): 2 \u00d720, 0, 2 \u00d710  (call 21 of the list)\n", text)
        # more than three passes differ: the row stays as it is
        text = digest(self.make_items([0] * 9 + [12] + [0] * 5 + [1, 2, 3] + [4] * 30), focus="handle_item", flat=True,
                      compare=True, budget=10 ** 6)
        self.assertIn("\n    Store::put(int): 0 \u00d79, 12, 0 \u00d75, 1, 2, 3, 4 \u00d730\nThe matching calls", text)
        # twenty functions differ: twelve are named, the rest counted
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1")]
        for number in range(2):
            lines.append(tree_line(1, "step(int)", "/src/app/main.cpp:20"))
            lines.extend(tree_line(2, "work_%02d()" % i, "/src/app/step.cpp:%d" % i) for i in range(20 if number else 0))
        text = digest(support.write(self.dir, "many.trace", "".join(lines)), focus="step", flat=True, compare=True)
        self.assertIn("\n    work_11(): 0, 1\n    \u2026 and 8 more that differ, in more of the calls or further down\n", text)
        self.assertNotIn("work_12(): 0, 1", text)
        self.assertNotIn("stands for five calls", text)
        # a name of 300 characters is cut in the middle, so that the rows around it stay in view
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1")]
        long_name = "Matcher<%s>::match(int)" % ", ".join("Alternative<%d>" % i for i in range(20))
        for number in range(2):
            lines.append(tree_line(1, "step(int)", "/src/app/main.cpp:20"))
            lines.extend(tree_line(2, long_name, "/src/app/step.cpp:7") for _ in range(number))
        row = [line for line in digest(support.write(self.dir, "long.trace", "".join(lines)), focus="step", flat=True,
                                       compare=True).splitlines() if line.endswith(": 0, 1")][0]
        self.assertGreater(len(long_name), 300)
        self.assertEqual(len(row), 4 + 140 + len(": 0, 1"))
        self.assertTrue(row.startswith("    Matcher<Alternative<0>, ") and row.endswith(">::match(int): 0, 1") and "\u2026" in row, row)

    def test_only_opens_one_matching_call(self):
        path = self.make_items([1, 2, 1, 0, 1])
        lines = digest(path, focus="handle_item", only=2).splitlines()
        at = lines.index("Focus on call 2 of the 6 calls whose name contains 'handle_item', as --flat numbers them:")
        # the line the flat list has for that call
        flat = digest(path, focus="handle_item", flat=True).splitlines()
        self.assertEqual(lines[at + 1], [line for line in flat if line.startswith("  2. ")][0])
        # how deep the call lies, since --depth counts from the root line
        self.assertEqual(lines[at + 2], "  That call lies 2 levels below the root line: --depth 4 shows two levels of what "
                                        "it did inside.")
        self.assertEqual([line[13:] for line in lines[at + 4:-2]], [
            "main  (called from: start.c:1)",
            "|_ load()  (called from: main.cpp:20)",
            "|  \u2026 (+3 other calls)",  # the first item and what it did
            "|  |_ handle_item(int)  (called from: load.cpp:31, call 2 from this line)",
            "|  |  |_ validate(int)  (called from: item.cpp:11)",
            "|  |  |  |_ Store::put(int)  (called from: item.cpp:50)  \u00d72 (total 2.000us)",
            "|  \u2026 (+8 other calls)",
            "\u2026 (+1 other call)",
        ])
        self.assertEqual(lines[-1], "Hidden: 12 calls outside the focus; 1 repeated call folded into \u00d7N lines.")
        # every number opens the call the flat list gives that number
        for number in range(1, 7):
            text = digest(path, focus="handle_item", only=number)
            self.assertEqual(text.count("|_ handle_item(int)"), 1, number)
            self.assertIn("Focus on call %d of the 6 calls" % number, text)

    def test_only_takes_one_call_out_of_a_fold(self):
        path = self.make_items([1, 1, 1], alike=True)
        whole = digest(path, focus="handle_item")
        self.assertIn("|  |_ handle_item(int)  (called from: load.cpp:31)  \u00d73 (total 3.000us)", whole)
        lines = digest(path, focus="handle_item", only=2).splitlines()
        tree = [line[13:] for line in lines if line.startswith(("[", "     "))]
        self.assertEqual(tree, [
            "main  (called from: start.c:1)",
            "|_ load()  (called from: main.cpp:20)",
            "|  \u2026 (+3 other calls)",
            "|  |_ handle_item(int)  (called from: load.cpp:31, call 2 from this line)",
            "|  |  |_ validate(int)  (called from: item.cpp:10)",
            "|  |  |  |_ Store::put(int)  (called from: item.cpp:50)",
            "|  \u2026 (+3 other calls)",
            "\u2026 (+1 other call)",
        ])

    def test_only_checks_its_number_and_its_company(self):
        path = self.make_items([1, 0])
        for number in (0, 4, -1):
            with self.assertRaises(trace.TraceError) as raised:
                digest(path, focus="handle_item", only=number)
            self.assertIn("matches 3 calls, so `only` is a number from 1 to 3, as the flat list numbers them",
                          str(raised.exception))
        with self.assertRaises(trace.TraceError) as raised:
            digest(path, focus="no_such_function", only=1)
        self.assertIn("matches no call", str(raised.exception))
        for options in ({"only": 1}, {"focus": "handle_item", "flat": True, "only": 1}):
            with self.assertRaises(trace.TraceError) as raised:
                digest(path, **options)
            self.assertIn("give a focus, and no flat", str(raised.exception))

    def test_only_under_a_budget_too_small_for_the_path(self):
        path = self.make_items([1, 2, 1, 0, 1])
        lines = digest(path, focus="handle_item", only=4, budget=1).splitlines()
        # the header still names the call; no list of other matches is put under the tree
        self.assertTrue(any(line.startswith("  4. [   1.000us] handle_item(int)  (called from: load.cpp:31, call 4 from this line)")
                            for line in lines))
        self.assertNotIn("without their paths", "\n".join(lines))
        self.assertTrue(lines[-1].endswith("Of the 1 matching call, 1 is hidden; a larger budget or depth shows more."))

    def test_a_focus_never_shows_nothing(self):
        # sixty levels of long names: the path to one match alone is longer than the budget
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1", "  pending ")]
        for request in range(4):
            for level in range(1, 61):
                lines.append(tree_line(level, "a_function_with_a_rather_long_name_at_level_%02d(int, int)" % level,
                                       "/src/app/deep.cpp:%d" % level))
            lines.append(tree_line(61, "leaf(int)", "/src/app/deep.cpp:99"))
        path = support.write(self.dir, "deep.trace", "".join(lines))
        text = digest(path, focus="leaf", budget=3000)
        lines = text.splitlines()
        self.assertEqual(text.count("|_ leaf(int)"), 0)  # no path fits
        at = lines.index("The first 4 of the 4 matching calls, without their paths:")
        self.assertRegex(lines[at + 1], r"^  1\. \[   1\.000us\] leaf\(int\)  \(called from: deep\.cpp:99\)  in a_function_with_a_rather_long_name_at_level_60$")
        self.assertRegex(lines[at + 4], r"^  4\. .* under a_function_with_a_rather_long_name_at_level_01 \(call 4 from deep\.cpp:1\)$")
        self.assertIn("Of the 4 matching calls, none has a line in the tree: no path to one fits the budget. The first 4 are "
                      "listed above without their paths; --flat lists them all that way, and a larger budget shows paths.", lines[-1])
        self.assertIn("[  pending ] main", text)  # what the digest never hides is still there


def unfold_order(text):
    """The places that an order of `--by-line` stands for, one per call:
    `34, (69, 77 \u00d72) \u00d72` -> 34 69 77 77 69 77 77."""
    at = 0

    def sequence():
        nonlocal at
        out = []
        while at < len(text) and text[at] != ")":
            if text[at] == "(":
                at += 1
                part = sequence()
                at += 1  # the closing bracket
            else:
                word = re.match(r"\w+", text[at:])
                part = [word.group(0)]
                at += word.end()
            times = re.match(r" \u00d7(\d+)", text[at:])
            if times:
                part = part * int(times.group(1))
                at += times.end()
            out.extend(part)
            if text.startswith(", ", at):
                at += 2
        return out

    return sequence()


class DigestByLineTest(unittest.TestCase):
    """`--by-line`: what a call called itself, by source line, and in which order."""

    NOTE = ("Counted is what a call did itself, not what the calls it made did, and only traced calls: a line of the "
            "source that calls nothing but the standard library has no row.")
    COUNTS_NOTE = ("A row with several counts has one for each call of the function, in the order of the list (`1 \u00d75`: "
                   "five calls in a row with the count 1); --only N shows one of the calls with the order of what it called.")
    ORDER_NOTE = ("In an order, `40 \u00d73` is three calls in a row from line 40, and `(69, 77) \u00d75` five passes that "
                  "called from line 69 and then from line 77.")

    def setUp(self):
        self.dir = support.make_tempdir(self)

    def make(self):
        """Three calls of scan(). Each tests its stream, reads characters in a
        loop and leaves: the first after five passes, the second after two, the
        third at once and by another way."""
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1")]
        for passes, last in ((5, 85), (2, 85), (0, 99)):
            lines.append(tree_line(1, "scan(Stream&)", "/src/app/main.cpp:20"))
            lines.append(tree_line(2, "Stream::ok() const", "/src/app/scan.cpp:34"))
            for _ in range(passes):
                lines.append(tree_line(2, "Stream::peek() const", "/src/app/scan.cpp:69"))
                lines.append(tree_line(2, "Stream::get()", "/src/app/scan.cpp:77"))
                lines.append(tree_line(3, "Stream::refill()", "/src/app/stream.cpp:12"))  # a call of a call
                for _ in range(3):
                    lines.append(tree_line(2, "is_break(char)", "/src/app/scan.cpp:40"))
            lines.append(tree_line(2, "finish(int)", "/src/app/scan.cpp:%d" % last))
        return support.write(self.dir, "scan.trace", "".join(lines))

    def test_one_call_is_a_table_and_an_order(self):
        path = self.make()
        lines = digest(path, focus="scan(", only=1, by_line=True).splitlines()
        at = lines.index("Focus on call 1 of the 3 calls whose name contains 'scan(', as --flat numbers them:")
        self.assertEqual(lines[at + 1], "  1. [   1.000us] scan(Stream&)  (called from: main.cpp:20)  in main")
        self.assertEqual(lines[at + 2:], [
            self.NOTE + " " + self.ORDER_NOTE,
            "It made 27 calls itself, by source line:",
            "  scan.cpp:34   1  Stream::ok() const",
            "  scan.cpp:40  15  is_break(char)",
            "  scan.cpp:69   5  Stream::peek() const",
            "  scan.cpp:77   5  Stream::get()",
            "  scan.cpp:85   1  finish(int)",
            "In the order they were made, by line of scan.cpp: 34, (69, 77, 40 \u00d73) \u00d75, 85",
        ])
        # a table, no tree: no line of the tree's header, none of its last line, and what the calls called is not counted
        text = "\n".join(lines)
        for absent in ("|_", "Durations as in the trace", "Hidden:", "levels below the root line", "refill"):
            self.assertNotIn(absent, text)
        # the call that left by another way: nothing folds, so the order needs no note
        lines = digest(path, focus="scan(", only=3, by_line=True).splitlines()
        self.assertEqual(lines[-5:], [
            self.NOTE,
            "It made 2 calls itself, by source line:",
            "  scan.cpp:34  1  Stream::ok() const",
            "  scan.cpp:99  1  finish(int)",
            "In the order they were made, by line of scan.cpp: 34, 99",
        ])

    def test_several_calls_of_a_function_have_a_count_each(self):
        path = self.make()
        lines = digest(path, focus="scan(", by_line=True).splitlines()
        at = lines.index("Focus on calls whose name contains 'scan(': 3 matching calls")
        self.assertEqual(lines[at + 1:], [
            self.NOTE + " " + self.COUNTS_NOTE,
            "scan(Stream&), calls 1 to 3 of the list. What they called themselves, by source line, one count per call:",
            "  scan.cpp:34  Stream::ok() const: 1, 1, 1",
            "  scan.cpp:40  is_break(char): 15, 6, 0",
            "  scan.cpp:69  Stream::peek() const: 5, 2, 0",
            "  scan.cpp:77  Stream::get(): 5, 2, 0",
            "  scan.cpp:85  finish(int): 1, 1, 0",
            "  scan.cpp:99  finish(int): 0, 0, 1",
        ])
        # the focus by call site takes the option as well, and a function with one call gets its order
        lines = digest(path, called_from="scan.cpp:77", by_line=True).splitlines()
        self.assertEqual(lines[-1], "  stream.cpp:12  Stream::refill(): 1 \u00d77")
        self.assertIn("Stream::get(), calls 1 to 7 of the list. What they called", lines[-2])
        lines = digest(path, focus="main", by_line=True).splitlines()
        self.assertEqual(lines[-3:], ["main, the one matching call, made 3 calls itself, by source line:",
                                      "  main.cpp:20  3  scan(Stream&)",
                                      "In the order they were made, by line of main.cpp: 20 \u00d73"])
        # a function that calls nothing
        self.assertEqual(digest(path, focus="finish", by_line=True).splitlines()[-1],
                         "finish(int), calls 1 to 3 of the list: none of them made a traced call itself.")
        self.assertEqual(digest(path, focus="finish", only=2, by_line=True).splitlines()[-1],
                         "It made no traced call itself.")

    def test_a_row_names_the_few_calls_that_differ_among_many(self):
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1")]
        for index in range(1, 31):
            lines.append(tree_line(1, "handle(Node&)", "/src/app/main.cpp:20"))
            lines.append(tree_line(2, "Node::kind() const", "/src/app/handle.cpp:5"))
            if index in (7, 19, 30):
                lines.append(tree_line(2, "resolve_alias(Node&)", "/src/app/handle.cpp:9"))
            else:
                lines.append(tree_line(2, "read_value(Node&)", "/src/app/handle.cpp:12"))
            if index % 2:
                lines.append(tree_line(2, "note(int)", "/src/app/handle.cpp:20"))
        path = support.write(self.dir, "nodes.trace", "".join(lines))
        lines = digest(path, focus="handle(", by_line=True).splitlines()
        self.assertEqual(lines[-5:], [
            "handle(Node&), calls 1 to 30 of the list. What they called themselves, by source line, one count per call:",
            "  handle.cpp:5   Node::kind() const: 1 \u00d730",  # the same in every call: nothing to name
            # the calls with the numbers that --only takes
            "  handle.cpp:9   resolve_alias(Node&): 0 \u00d76, 1, 0 \u00d711, 1, 0 \u00d710, 1  (calls 7, 19, 30 of the list)",
            "  handle.cpp:12  read_value(Node&): 1 \u00d76, 0, 1 \u00d711, 0, 1 \u00d710, 0  (calls 7, 19, 30 of the list)",
            "  handle.cpp:20  note(int): " + ", ".join(["1", "0"] * 12) + ", \u2026",  # half of them differ: no names
        ])
        # a short list is read at a glance and names nothing
        self.assertNotIn("of the list)", digest(self.make(), focus="scan(", by_line=True))

    def test_several_functions_get_a_table_each_up_to_a_limit(self):
        path = self.make()
        text = digest(path, focus=["scan(", "Stream::get"], by_line=True)
        # the numbers are those of the one list of both functions
        self.assertIn("\nscan(Stream&), calls 1, 7, 10 of the list. What they called themselves", text)
        self.assertIn("\nStream::get(), calls 2, 3, 4, 5, 6, 8, 9 of the list. What they called themselves", text)
        self.assertTrue(text.endswith("\n  stream.cpp:12  Stream::refill(): 1 \u00d77"))
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1")]
        for index in range(cslg_digest.BY_LINE_FUNCTIONS + 2):
            lines.append(tree_line(1, "step_%d()" % index, "/src/app/main.cpp:%d" % (20 + index)))
            lines.append(tree_line(2, "work()", "/src/app/step.cpp:%d" % (5 + index)))
        many = support.write(self.dir, "steps.trace", "".join(lines))
        # as many tables as the budget has room for
        lines = digest(many, focus="step_", by_line=True).splitlines()
        self.assertEqual(sum(1 for line in lines if line.startswith("step_")), cslg_digest.BY_LINE_FUNCTIONS + 2)
        self.assertNotIn("without a table", "\n".join(lines))
        # and under a tight one the first few, with the others named
        lines = digest(many, focus="step_", by_line=True, budget=600).splitlines()
        self.assertEqual(sum(1 for line in lines if line.startswith("step_")), cslg_digest.BY_LINE_FUNCTIONS)
        self.assertEqual(lines[-2], "\u2026 and 2 more functions that the focus matches, without a table: step_4, step_5. "
                         "A larger budget or a narrower focus shows them.")
        self.assertEqual(lines[-1], "Longer than the budget of 600 characters: a table is not cut.")

    def make_marks(self):
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1"),
                 tree_line(1, "load(Config&)", "/src/app/main.cpp:20"),
                 tree_line(2, "open_file(char const*)", "/src/app/load.cpp:8"),
                 tree_line(2, "View::View(char const*)", "/src/app/main.cpp:20"),  # the call site of load() itself
                 tree_line(2, "parse(View)", "/src/app/load.cpp:9"),
                 tree_line(2, "View::View(char const*)", "/src/app/main.cpp:20"),
                 tree_line(2, "parse(View)", "/src/app/load.cpp:9"),
                 tree_line(2, "helper()", "load(Config&):???"),  # no line number
                 tree_line(2, "check(int)", "/src/app/detail/check.h:3"),  # a line of another file
                 "[01-01-2026 10:00:00.000] [  throw   ] |  !! throw std::runtime_error \"bad\"  (thrown at: /src/app/load.cpp:12)\n"]
        text = "".join(lines)
        text = text.replace("[   1.000us] |_ load(Config&)", "[!  1.000us] !_ load(Config&)")
        return support.write(self.dir, "marks.trace", text)

    def test_marks_other_files_and_exception_events(self):
        lines = digest(self.make_marks(), focus="load(", by_line=True).splitlines()
        self.assertEqual(lines[-9:], [
            "load(Config&), the one matching call, made 7 calls itself and holds 1 exception event, by source line:",
            "  load.cpp:8        1  open_file(char const*)",
            "  load.cpp:9        2  parse(View)",
            "  load.cpp:12       1  !! throw std::runtime_error",
            "  detail/check.h:3  1  check(int)",  # a line of another file: after the function's own
            "  ?                 1  helper()",
            "  *                 2  View::View(char const*)",
            "In the order they were made, by line of load.cpp: 8, (*, 9) \u00d72, ?, check.h:3, 12",
            "That call was left by an exception: the last entry is the last thing recorded in it.",
        ])
        notes = lines[-10]
        self.assertTrue(notes.startswith(self.NOTE + " " + self.ORDER_NOTE + " `*`: the trace places the call on the line the "
                                         "listed call itself was made from."), notes)
        self.assertTrue(notes.endswith("its own line is not recorded. `?`: the trace has no line number for the call."), notes)
        # a call that had not returned says so under its order
        lines = digest(support.sample("billing.trace"), focus="order_total", only=4, by_line=True).splitlines()
        self.assertEqual(lines[-2:], ["In the order they were made, by line of billing.cpp: 53 \u00d72",
                                      "That call had not returned when the process ended: the last entry is the last call it made."])
        # no mark, no word about marks
        self.assertNotIn("`*`", "\n".join(lines))
        self.assertNotIn("`?`", "\n".join(lines))

    def test_a_long_order_keeps_its_start_and_its_end(self):
        lines = [support.header("01-01-2026 10:00:00.000", 7), tree_line(0, "main", "start.c:1"),
                 tree_line(1, "walk()", "/src/app/main.cpp:20")]
        sites = []
        state = 2026
        for _ in range(3000):  # seven lines of a function in an order without a pattern
            state = (state * 1103515245 + 12345) % (1 << 31)
            sites.append(str(40 + (state >> 16) % 7))
        for site in sites:
            lines.append(tree_line(2, "visit(int)", "/src/app/walk.cpp:" + site))
        path = support.write(self.dir, "walk.trace", "".join(lines))
        whole = digest(path, focus="walk", by_line=True, budget=100000)
        self.assertNotIn("\u2026", whole)
        self.assertEqual(unfold_order(whole.splitlines()[-1].split(": ", 1)[1]), sites)
        for budget in (6000, 1000):
            text = digest(path, focus="walk", by_line=True, budget=budget)
            order = [line for line in text.splitlines() if line.startswith("In the order they were made")][0]
            hidden = re.search(r", \u2026 \(\+(\d+) calls\), ", order)
            self.assertIsNotNone(hidden, order)
            start, end = order.split(": ", 1)[1].split(hidden.group(0))
            start, end = unfold_order(start), unfold_order(end)
            # where the call began and where it left both stay, and the line says how many calls lie between
            self.assertEqual(start, sites[:len(start)])
            self.assertEqual(end, sites[len(sites) - len(end):])
            self.assertGreater(len(start), len(end))
            self.assertGreater(len(end), 10)
            self.assertEqual(len(start) + int(hidden.group(1)) + len(end), 3000)
            if budget == 6000:  # the order takes the room that the budget leaves
                self.assertLessEqual(len(text), budget)
                self.assertGreater(len(order), 3000)
            else:  # and never less than its own least: the output then says that it is longer
                self.assertLess(len(order), cslg_digest.ORDER_ROOM + 100)
                self.assertEqual(text.splitlines()[-1], "Longer than the budget of 1000 characters: a table is not cut.")

    def test_folded_orders_unfold_to_the_calls_made(self):
        fold = cslg_digest._fold_repeats
        text_of = lambda tokens: ", ".join(part for part, _ in fold(tokens))
        self.assertEqual(text_of("34 40 40 40 41".split()), "34, 40 \u00d73, 41")
        self.assertEqual(text_of(["34"] + "69 77 40 40 40".split() * 5 + ["85"]), "34, (69, 77, 40 \u00d73) \u00d75, 85")
        self.assertEqual(text_of((["25"] * 1000 + ["27"]) * 49 + ["25"] * 7), "(25 \u00d71000, 27) \u00d749, 25 \u00d77")
        self.assertEqual(text_of(("x " + "a b " * 3).split() * 4), "(x, (a, b) \u00d73) \u00d74")  # a loop in a loop
        self.assertEqual(text_of("a b a b a".split()), "(a, b) \u00d72, a")
        self.assertEqual(text_of([str(n) for n in range(cslg_digest.ORDER_PERIOD + 1)] * 3).count("\u00d7"), 0)  # too long a pass
        self.assertEqual(fold([]), [])
        state = 12345
        for trial in range(200):  # made-up orders over three places: every fold has to give back the calls
            tokens = []
            for _ in range(trial % 61):
                state = (state * 1103515245 + 12345) % (1 << 31)
                tokens.append("abc"[(state >> 16) % 3])
            parts = fold(tokens)
            self.assertEqual(sum(calls for _, calls in parts), len(tokens))
            self.assertEqual(unfold_order(", ".join(part for part, _ in parts)), tokens)

    def test_by_line_needs_a_focus_and_no_list(self):
        path = self.make()
        for options in ({}, {"focus": "scan(", "flat": True}):
            with self.assertRaises(trace.TraceError) as raised:
                digest(path, by_line=True, **options)
            self.assertIn("`by_line` prints a table for the calls that a focus matches", str(raised.exception))
        # no match: the focus says so, and there is no table
        lines = digest(path, focus="no_such_function", by_line=True).splitlines()
        self.assertTrue(lines[-1].startswith("No call matches: no function with this text"), lines[-1])
        self.assertNotIn("Counted is", "\n".join(lines))
        # the lists that the other options add stand under the tables
        text = digest(path, focus="scan(", only=1, by_line=True, frequent=2)
        self.assertIn("5, 85\nThe 2 most frequent of the ", text)


class DigestBriefTest(unittest.TestCase):
    """`--brief`: the sentences that explain the form of the output are left out, and nothing else."""

    # how the lines begin that explain a tree
    TREE = ("Durations as in the trace", "Call sites are relative to ", "--full-names prints",
            "Standard-library type names are in short form.", "(call N from this line: ")

    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_a_tree_loses_its_notes_and_keeps_every_other_line(self):
        for name in SAMPLES:
            path = support.sample(name)
            for options in ({}, {"depth": 2}, {"focus": "e"}, {"slowest": 3}):
                full = digest(path, budget=100000, **options).splitlines()
                brief = digest(path, budget=100000, brief=True, **options).splitlines()
                self.assertEqual(brief, [line for line in full if not line.startswith(self.TREE)], (name, options))
                self.assertLess(len(brief), len(full), (name, options))
                self.assertTrue(brief[0].startswith("Trace: "))
                self.assertTrue(brief[-1].startswith(("Hidden:", "Nothing hidden")))
        # a sample with worker files and one with two runs: what was read stays
        self.assertIn("\nWorker files of this run: ", digest(support.sample("worker_threads.trace"), brief=True))
        self.assertIn("the last of 2 runs in the file", digest(support.sample("two_runs.trace"), brief=True))

    def test_a_tight_budget_goes_to_the_calls(self):
        # what the notes took is room for the tree: no shorter than asked, and more of the run in it
        path = support.sample("billing.trace")
        full, brief = digest(path, budget=1500), digest(path, budget=1500, brief=True)
        self.assertLessEqual(len(brief), 1500)
        shown = lambda text: sum(1 for line in text.splitlines() if "(called from: " in line)
        self.assertGreater(shown(brief), shown(full))

    def test_a_list_with_its_counts_and_its_comparison(self):
        path = DigestFocusListTest.make_items(self, [1, 2, 1, 0, 1])
        lines = digest(path, called_from="load.cpp:31", flat=True, count="Store::put", brief=True).splitlines()
        self.assertEqual(lines[1:], [
            "Focus on calls made from 'load.cpp:31': 5 matching calls",
            "The run has 5 calls whose name contains 'Store::put', of 1 function.",
            "Calls from one line whose counts differ:",
            "  handle_item(int)  (called from: load.cpp:31)  in load: 1, 2, 1, 0, 1",
            "    their numbers in the list: 1, 2, 3, 4, 5",
            "  1. [   1.000us] 1 inside  handle_item(int)  (called from: load.cpp:31)  in load",
            "  2. [   1.000us] 2 inside  handle_item(int)  (called from: load.cpp:31, call 2 from this line)  in load",
            "  3. [   1.000us] 1 inside  handle_item(int)  (called from: load.cpp:31, call 3 from this line)  in load",
            "  4. [   1.000us] 0 inside  handle_item(int)  (called from: load.cpp:31, call 4 from this line)  in load",
            "  5. [   1.000us] 1 inside  handle_item(int)  (called from: load.cpp:31, call 5 from this line)  in load",
            "Listed all 5 matching calls.",
        ])
        lines = digest(path, called_from="load.cpp:31", flat=True, compare=True, brief=True).splitlines()
        self.assertEqual(lines[2:5], ["Compared, group by group:",
                                      "  handle_item(int)  (called from: load.cpp:31)  in load, calls 1, 2, 3, 4, 5 of the list:",
                                      "    Store::put(int): 1, 2, 1, 0, 1"])
        # the answers that are no explanation stay as they are
        text = digest(path, called_from="load.cpp:31", flat=True, count="no_such_function", brief=True)
        self.assertIn("\nNo call whose name contains 'no_such_function' ran in this run: check the spelling against the "
                      "source.\n", text)
        same = DigestFocusListTest.make_items(self, [2, 2, 2], alike=True)
        self.assertIn("\nWhere one call of a caller made several of the listed calls from one line, they all have the same "
                      "count.\n", digest(same, called_from="load.cpp:31", flat=True, count="Store::put", brief=True))
        self.assertIn("\nCompared: where one call of a caller made several of the listed calls from one line, the same "
                      "functions ran the same number of times inside each of them.\n",
                      digest(same, called_from="load.cpp:31", flat=True, compare=True, brief=True))
        # a list that is cut says how much of it is there, without the advice
        long_list = DigestFocusListTest.make(self)
        text = digest(long_list, focus="check", flat=True, brief=True, budget=700)
        self.assertRegex(text.splitlines()[-1], r"^Listed \d of the 9 matching calls: the first \d and the last 3\.$")

    def test_a_table_and_the_other_lists(self):
        path = DigestByLineTest.make(self)
        lines = digest(path, focus="scan(", only=1, by_line=True, brief=True).splitlines()
        self.assertEqual(lines[1], "Focus on call 1 of the 3 calls whose name contains 'scan(', as --flat numbers them:")
        self.assertEqual(lines[3], "It made 27 calls itself, by source line:")
        self.assertEqual(lines[-1], "In the order they were made, by line of scan.cpp: 34, (69, 77, 40 \u00d73) \u00d75, 85")
        self.assertNotIn("Counted is", "\n".join(lines))
        text = digest(support.sample("billing.trace"), frequent=3, brief=True)
        self.assertIn("\nThe 3 most frequent of the ", text)
        self.assertNotIn("For a smaller trace", text)

    def test_what_is_said_about_the_trace_stays(self):
        path = DigestFocusListTest.make(self)
        # a focus without a match, and one text of two without a match
        self.assertIn("\n" + cslg_digest.NO_MATCH, digest(path, focus="no_such_function", brief=True))
        self.assertIn("\nNothing matches 'Ordr::check' alone: ", digest(path, focus=["price_of", "Ordr::check"], brief=True))
        # which functions a wide word matched
        self.assertIn("9 matching calls of 2 functions:\n  6  Catalog::check(int) const\n", digest(path, focus="check", brief=True))
        # the call that `only` picks, and how deep it lies
        text = digest(path, focus="Catalog::check", only=2, brief=True)
        self.assertIn("\n  That call lies 3 levels below the root line: --depth 5 shows two levels of what it did inside.\n", text)
        # an output that cannot be as short as asked
        text = digest(support.sample("null_deref.trace"), budget=1, brief=True)
        self.assertIn("\nLonger than the budget of 1 characters: nothing more can be hidden. This run has 5 frames still "
                      "pending.", text)
        # a run with very few calls keeps its question
        few = support.write(self.dir, "few.trace", support.header("01-01-2026 10:00:00.000", 7) + tree_line(0, "main", "start.c:1"))
        self.assertIn("\nThis run has only 1 call. ", digest(few, brief=True))


class DeepLinesTest(unittest.TestCase):
    """A line deeper than the 256 levels the library draws keeps the trace's layout:
    `|  ` 255 times, the depth as a number, the glyph."""

    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_the_deepest_lines_of_the_sample_read_as_in_the_trace(self):
        text = digest(support.unpack("deep_recursion.trace.gz", self.dir))
        self.assertRegex(text, r"\n\[! *[0-9.]+(?:ns|us|ms|s )\] " + re.escape(
            "|  " * 255 + "(depth 300) !_ descend(int, int)  (called from: deep_recursion.cpp:17)") + "\n")
        self.assertIn("\n[  throw   ] " + "|  " * 255 + '(depth 301) !! throw std::runtime_error "bottom reached"', text)
        self.assertRegex(text, r"\n\[! *[0-9.]+(?:ns|us|ms|s )\] " + re.escape("|  " * 255 + "!_ descend(int, int)"))
        self.assertLessEqual(max(line.count("|  ") for line in text.splitlines()), 255)
        # every frame the exception left is a protected line: all 300 are there
        self.assertEqual(text.count("!_ descend(int, int)"), 300)

    def test_a_summary_line_below_the_drawn_levels_has_the_number_too(self):
        # 300 nested calls that returned; the deepest one calls `target` once and `other` three times
        lines = [trace.tree_prefix(d) + ("|_ " if d else "") + "level%d()  (called from: chain.cpp:%d)" % (d, d)
                 for d in range(300)]
        lines.append(trace.tree_prefix(300) + "|_ target()  (called from: chain.cpp:400)")
        lines += [trace.tree_prefix(300) + "|_ other()  (called from: chain.cpp:401)"] * 3
        body = "".join("[01-01-2026 10:00:00.000] %s\n" % line for line in lines)
        text = digest(support.write(self.dir, "chain.trace", body), budget=400000, focus="target")
        self.assertIn("\n" + "|  " * 255 + "(depth 300) |_ target()  (called from: chain.cpp:400)\n", text)
        self.assertIn("\n" + "|  " * 255 + "(depth 300) … (+3 other calls)", text)


if __name__ == "__main__":
    unittest.main()
