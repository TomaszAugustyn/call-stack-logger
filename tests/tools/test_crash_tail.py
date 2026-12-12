"""Tests of cslg_crash_tail on the sample traces and the README's examples."""

import os
import time
import unittest

import support
from runtime_eyes import cslg_crash_tail
from runtime_eyes import cslg_names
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
        # the lines under the first say what was shortened, the directory on a line of its own;
        # the frames follow the thread's line
        self.assertEqual(lines[1:3], ["Call sites are relative to /call-stack-logger/tests/tools/samples/",
                                      "--full-names prints the trace's own text."])
        self.assertLess(max(len(line) for line in lines[1:3]), 100)  # short lines, where one long line stood
        self.assertRegex(lines[4], r"^  label_length\(Record const\*\)  \(called from: null_deref\.cpp:\d+\)$")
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
        self.assertEqual(text.splitlines()[4].strip().split("(")[0].split("[")[0], "parse_entry")

    def test_exit_from_a_nested_function_counts_as_frames_active(self):
        text = crash_tail(support.sample("exit_from_nested.trace"))
        self.assertIn("3 frames were active", text)
        self.assertIn("open_port(int)", text.splitlines()[4])
        self.assertIn("exit()", text)

    def test_a_frame_says_which_call_from_its_line_it_was(self):
        # the sample's loop calls process_request() four times from one line; the fourth crashes
        text = crash_tail(support.sample("null_deref.trace"))
        frames = [l for l in text.splitlines() if l.startswith("  ") and "(called from" in l and not l.strip().startswith("[")]
        self.assertRegex(frames[2], r"^  process_request\(Record const\*, int, int\)  \(called from: null_deref\.cpp:\d+, call 4 from this line\)$")
        for other in frames[:2] + frames[3:]:
            self.assertNotIn("from this line", other)  # each of them was the first call from its line
        lines = text.splitlines()
        self.assertEqual(lines[lines.index(frames[-1]) + 1], cslg_crash_tail.CALL_COUNT_LEGEND)
        self.assertEqual(text.count("call N from this line"), 1)

    def test_the_count_is_what_the_trace_holds(self):
        # worked out here from the lines themselves, for every active frame of every sample
        for name in ("null_deref.trace", "uncaught_exception.trace", "exit_from_nested.trace", "billing.trace"):
            run = trace.select_latest_run(support.sample(name)).run
            text = crash_tail(support.sample(name))
            expected = 0
            for frame in run.pending_frames():
                earlier = 0
                if frame.parent is not None:
                    for sibling in frame.parent.children:
                        if sibling is frame:
                            break
                        if not sibling.is_event and sibling.name == frame.name and sibling.site == frame.site:
                            earlier += 1
                start = cslg_names.shorten_name(frame.name) + "  (called from: "
                shown = [l for l in text.splitlines() if l.startswith("  " + start)]
                self.assertEqual(len(shown), 1, name)
                if earlier and frame.site_line is not None:
                    expected += 1
                    self.assertTrue(shown[0].endswith(", call %d from this line)" % (earlier + 1)), shown[0])
                else:
                    self.assertNotIn("from this line", shown[0])
            self.assertEqual(text.count(", call "), expected, name)
            self.assertEqual(text.count(cslg_crash_tail.CALL_COUNT_LEGEND), 1 if expected else 0, name)
        # the order with the missing item is the fourth, the line with it the second of that order
        text = crash_tail(support.sample("billing.trace"))
        self.assertRegex(text, r"order_total\(.*\)  \(called from: billing\.cpp:\d+, call 4 from this line\)")
        self.assertRegex(text, r"line_total\(.*\)  \(called from: billing\.cpp:\d+, call 2 from this line\)")

    def test_full_names_prints_the_trace_as_it_is(self):
        text = crash_tail(support.sample("uncaught_exception.trace"), full_names=True)
        lines = text.splitlines()
        self.assertNotIn("--full-names prints", text)  # nothing was shortened, so nothing is said about it
        self.assertRegex(lines[2], r"^  parse_entry\[abi:cxx11\]\(char const\*, int\)  \(called from: /call-stack-logger/tests/tools/samples/uncaught_exception\.cpp:\d+, call 3 from this line\)$")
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
        self.assertEqual(len(short.splitlines()), len(lines) + 2)  # the two lines on what was shortened

    def test_normal_end(self):
        # a run that returned and holds no exception: the one sentence
        lines = crash_tail(support.sample("two_runs.trace")).splitlines()
        # and that no exception is in it: a program that catches one and returns looks the same from outside
        self.assertEqual(lines[1:], [cslg_crash_tail.RETURNED_NORMALLY, cslg_crash_tail.NO_EXCEPTION_EVENTS])

    def test_normal_end_names_the_exceptions_of_the_run(self):
        # the program caught its exception and returned: the events are the lead, so they are named
        lines = crash_tail(support.sample("caught_exception.trace")).splitlines()
        self.assertEqual(lines[1:3], ["Call sites are relative to /call-stack-logger/tests/tools/samples/",
                                      "Standard-library type names are in short form. --full-names prints the trace's own text."])
        self.assertEqual(lines[3], cslg_crash_tail.RETURNED_NORMALLY)
        # the throw stands with the catch: a catch line does not say where the exception was thrown
        self.assertEqual(lines[4], "The run recorded exception events: 1 throw, 1 catch. The last throw and the last event:")
        self.assertRegex(lines[5], r'^  !! throw std::invalid_argument ""x7" is not a number"  \(thrown at: .+\)$')
        self.assertRegex(lines[6], r'^  !! catch std::invalid_argument ""x7" is not a number"  \(caught at: caught_exception\.cpp:\d+\)$')
        self.assertEqual(lines[7], "The digest of this trace shows each of them with the calls around it.")
        self.assertEqual(len(lines), 8)
        # with several threads the sentence says whose event the last one was
        text = crash_tail(support.sample("worker_threads.trace"))
        self.assertRegex(text, r"\nThe run recorded exception events: 1 throw, 1 catch\. The last throw and the last event, in Thread \d+ \(worker_threads\.trace_tid_\d+\):\n")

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
        # a normal end with exceptions in the run says so in its line; one without does not
        self.assertRegex(text[normal:], r"\n  caught_exception\.trace: run of [^\n]*no frames were active at the end; 2 exception events\n")
        self.assertRegex(text[normal:], r"\n  two_runs\.trace: run of [^\n]*no frames were active at the end\n")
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
        self.assertEqual(lines[4].strip(), "parse_header()  (called from: server.cpp:120)")
        self.assertEqual(lines[6].strip(), "main  (called from: …)")
        self.assertLessEqual(len(lines), 80)

    def test_a_run_with_very_few_calls_gets_a_question(self):
        # three calls, as when the target that holds the program's code was not linked with the tracing target
        path = support.write(self.dir, "readme.trace", support.README_CRASH)
        lines = crash_tail(path).splitlines()
        self.assertEqual(lines[2], "This run has only 3 calls. Only code compiled with the instrumented target is traced: is every "
                         "target that holds the program's code linked with callstacklogger::instrumented, its library targets too?")
        self.assertEqual(lines[2], trace.few_calls_hint(trace.select_latest_run(path).runs))
        # five calls are a small program, not a sign of anything
        self.assertEqual(trace.FEW_CALLS, 5)
        self.assertNotIn("has only", crash_tail(support.sample("exit_from_nested.trace")))
        self.assertIsNone(trace.few_calls_hint(trace.select_latest_run(support.sample("exit_from_nested.trace")).runs))
        # a run that returned normally gets the question too, a run without any call line gets its own text
        calls = ("[01-01-2026 10:00:00.000] [   2.000us] |_ main  (called from: start.c:1)\n"
                 "[01-01-2026 10:00:00.000] [   1.000us] |  |_ parse(std::istream&)  (called from: parse.cpp:40)\n")
        lines = crash_tail(support.write(self.dir, "two.trace", calls)).splitlines()
        self.assertTrue(lines[-3].startswith("This run has only 2 calls. "), lines)
        self.assertEqual(lines[-2:], [cslg_crash_tail.RETURNED_NORMALLY, cslg_crash_tail.NO_EXCEPTION_EVENTS])
        # a frame with a mark shows that the build records exceptions: "no event" then means that none happened
        marked = support.write(self.dir, "jump.trace", support.header("01-01-2026 10:00:00.000", 7) + "".join([
            "[01-01-2026 10:00:00.000] [   1.000ms] main  (called from: start.c:1)\n",
            "[01-01-2026 10:00:00.000] [~ unwound ] ~_ parse(char const*)  (called from: /src/app/main.cpp:9)\n",
            "[01-01-2026 10:00:00.000] [   1.000us] |_ report()  (called from: /src/app/main.cpp:12)\n"]))
        self.assertEqual(crash_tail(marked).splitlines()[-1],
                         "The run holds no exception event, and its build records them: 1 frame carries the mark `!_` or "
                         "`~_`, which only a build with LOG_EXCEPTIONS writes.")
        self.assertNotIn("has only", crash_tail(support.write(self.dir, "none.trace", support.header("01-01-2026 10:00:00.000", 1))))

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

    def test_call_counts_by_call_site_within_one_call_of_the_caller(self):
        def line(depth, name, site, field="   1.000us"):
            return "[01-01-2026 10:00:00.000] [%s] %s%s%s  (called from: %s)\n" % (
                field, "|  " * max(depth - 1, 0), "|_ " if depth else "", name, site)
        text = (line(0, "main", "start.c:1", "  pending ")
                + line(1, "batch()", "m.cpp:10")            # an earlier call of the caller: its calls do not count
                + line(2, "step(int)", "m.cpp:20")
                + line(2, "step(int)", "m.cpp:20")
                + line(1, "batch()", "m.cpp:10", "  pending ")
                + line(2, "step(int)", "m.cpp:20")
                + line(2, "other()", "m.cpp:20")            # another function from the same line
                + line(2, "step(int)", "m.cpp:25")          # the same function from another line
                + "[01-01-2026 10:00:00.000] [  throw   ] |  |  !! throw int  (thrown at: m.cpp:26)\n"
                + line(2, "step(int)", "m.cpp:20")
                + line(2, "step(int)", "m.cpp:25", "  pending ")
                + line(3, "leaf()", "lib_function:???")     # no line number: nothing to count by
                + line(3, "leaf()", "lib_function:???", "  pending "))
        path = support.write(self.dir, "count.trace", text)
        out = crash_tail(path)
        self.assertIn("  leaf()  (called from: lib_function:???)\n", out)
        self.assertIn("  step(int)  (called from: m.cpp:25, call 2 from this line)\n", out)
        self.assertIn("  batch()  (called from: m.cpp:10, call 2 from this line)\n", out)
        self.assertIn("  main  (called from: start.c:1)\n", out)
        self.assertEqual(out.count("from this line)"), 2)
        self.assertIn(cslg_crash_tail.CALL_COUNT_LEGEND, out)
        run = trace.select_latest_run(path).run
        ordinals = cslg_crash_tail.call_ordinals(run.lines)
        steps = [ordinals[id(l)] for l in run.lines if l.name == "step(int)"]
        self.assertEqual(steps, [1, 2, 1, 1, 2, 2])
        self.assertNotIn(id(run.lines[0]), ordinals)  # main has no caller in the trace

    def test_no_count_and_no_legend_for_first_calls(self):
        path = support.write(self.dir, "readme.trace", support.README_CRASH)
        text = crash_tail(path)
        self.assertNotIn("from this line", text)
        self.assertIn("a frame without the note was the first", cslg_crash_tail.CALL_COUNT_LEGEND)

    def test_a_missing_terminate_line_does_not_rule_out_an_exception(self):
        # A build without LOG_EXCEPTIONS writes no exception lines: its trace of an exception
        # nothing caught has pending frames and no terminate line, like the trace of a crash.
        path = support.write(self.dir, "readme.trace", support.README_CRASH)
        text = crash_tail(path)
        self.assertIn("no terminate line: no uncaught exception was recorded, and the trace does not say whether this "
                      "build records exceptions (only a build with -DLOG_EXCEPTIONS=ON does).", text)
        self.assertNotIn("so no uncaught exception", text)
        self.assertIn("134 is SIGABRT from abort(), a failed assert or an exception nothing caught", text)

    def test_a_run_that_shows_exceptions_is_known_to_record_them(self):
        # an exception line earlier in the run, or a frame marked as left: the build has LOG_EXCEPTIONS,
        # so the missing terminate line does mean that no uncaught exception ended the run
        caught = ("[01-01-2026 10:00:00.000] [  pending ] |_ main  (called from: start.c:1)\n"
                  "[01-01-2026 10:00:00.000] [!  1.000us] |  !_ try_it()  (called from: m.cpp:5)\n"
                  '[01-01-2026 10:00:00.000] [  throw   ] |  |  !! throw std::runtime_error "bad"  (thrown at: m.cpp:9)\n'
                  '[01-01-2026 10:00:00.000] [  catch   ] |  !! catch std::runtime_error "bad"  (caught at: m.cpp:6)\n'
                  "[01-01-2026 10:00:00.001] [  pending ] |  |_ crash_here()  (called from: m.cpp:7)\n")
        jumped = ("[01-01-2026 10:00:00.000] [  pending ] |_ main  (called from: start.c:1)\n"
                  "[01-01-2026 10:00:00.000] [~ unwound ] |  ~_ jump_out()  (called from: m.cpp:5)\n"
                  "[01-01-2026 10:00:00.001] [  pending ] |  |_ crash_here()  (called from: m.cpp:7)\n")
        for name, lines in (("caught.trace", caught), ("jumped.trace", jumped)):
            text = crash_tail(support.write(self.dir, name, lines))
            self.assertIn("\n".join(cslg_crash_tail.ENDED_WITHOUT_TERMINATE_RECORDED), text, name)
            self.assertIn("no terminate line: this build records exceptions, and no uncaught one ended the run.", text)
            self.assertNotIn("does not say whether", text)
        self.assertEqual(cslg_crash_tail.ENDED_WITHOUT_TERMINATE[1], cslg_crash_tail.ENDED_WITHOUT_TERMINATE_RECORDED[1])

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
        started = time.process_time()
        crash_tail(path)
        self.assertLess(time.process_time() - started, support.SPEED_LIMIT_SECONDS)


class DeepLinesTest(unittest.TestCase):
    """Lines deeper than the 256 levels the library draws carry their depth as a number."""

    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_the_events_of_the_deep_sample_are_found(self):
        text = crash_tail(support.unpack("deep_recursion.trace.gz", self.dir))
        self.assertIn("the program returned normally; no frames were active at the end", text)
        self.assertIn("The run recorded exception events: 1 throw, 1 catch.", text)
        self.assertIn('!! throw std::runtime_error "bottom reached"  (thrown at: deep_recursion.cpp:15)', text)

    def test_frames_pending_below_the_drawn_levels(self):
        lines = ["[01-01-2026 10:00:00.000] [  pending ] %s%sf%d()  (called from: chain.cpp:%d)\n" % (
            trace.tree_prefix(d), "|_ " if d else "", d, d) for d in range(300)]
        text = crash_tail(support.write(self.dir, "chain.trace", "".join(lines)))
        self.assertIn("300 frames were active", text)
        # the innermost frame heads the chain of active frames, named without the tree, and the
        # block of the last lines keeps the trace's own line
        innermost = [line for line in text.splitlines() if "f299()" in line]
        self.assertEqual(len(innermost), 2)
        self.assertEqual(innermost[0].strip(), "f299()  (called from: chain.cpp:299)")
        self.assertTrue(innermost[1].endswith("|  " * 255 + "(depth 299) |_ f299()  (called from: chain.cpp:299)"),
                        innermost[1][-80:])


if __name__ == "__main__":
    unittest.main()
