"""Tests of the shared trace reader: lines, runs, run selection, worker files."""

import os
import unittest

import support
from runtime_eyes import cslg_trace as trace


class ParseLineTest(unittest.TestCase):
    def test_pending_call_line(self):
        line = trace.parse_line("[21-04-2026 15:00:01.501] [  pending ] |  |  |_ parse_header()  (called from: server.cpp:120)")
        self.assertEqual(line.depth, 3)
        self.assertEqual(line.status, "pending")
        self.assertEqual(line.name, "parse_header()")
        self.assertEqual(line.site, "server.cpp:120")
        self.assertEqual(line.site_file, "server.cpp")
        self.assertEqual(line.site_line, 120)
        self.assertTrue(line.protected)
        self.assertFalse(line.is_event)

    def test_depth_zero_line_has_no_glyph(self):
        line = trace.parse_line("[06-11-2026 16:43:54.619] [  pending ] main  (called from: __libc_start_call_main:???)")
        self.assertEqual(line.depth, 0)
        self.assertIsNone(line.glyph)
        self.assertEqual(line.name, "main")
        self.assertIsNone(line.site_line)
        self.assertEqual(line.site_file, "__libc_start_call_main")

    def test_duration_field(self):
        cases = {
            "[ 123.456us]": ("done", " ", 123456),
            "[   1.234ms]": ("done", " ", 1234000),
            "[ 123.000ns]": ("done", " ", 123),
            "[   1.234s ]": ("done", " ", 1234000000),
            "[!  1.234ms]": ("done", "!", 1234000),
            "[  >999.9s ]": ("saturated", " ", None),
            "[  pending ]": ("pending", " ", None),
            "[! unwound ]": ("unwound", "!", None),
            "[~ unwound ]": ("unwound", "~", None),
            "[  throw   ]": ("event", " ", None),
            "[ terminate]": ("event", " ", None),
        }
        for field, expected in cases.items():
            line = trace.parse_line("[01-01-2026 00:00:00.000] %s |_ f()  (called from: a.cpp:1)" % field)
            self.assertEqual((line.status, line.flag, line.duration_ns), expected, field)

    def test_marks_from_glyph_and_flag(self):
        self.assertEqual(trace.parse_line("[01-01-2026 00:00:00.000] |  !_ f()  (called from: a.cpp:1)").left_by, "exception")
        self.assertEqual(trace.parse_line("[01-01-2026 00:00:00.000] |  ~_ f()  (called from: a.cpp:1)").left_by, "longjmp")
        self.assertEqual(trace.parse_line("[01-01-2026 00:00:00.000] [~ unwound ] |  |_ f()  (called from: a.cpp:1)").left_by, "longjmp")
        self.assertIsNone(trace.parse_line("[01-01-2026 00:00:00.000] |  |_ f()  (called from: a.cpp:1)").left_by)

    def test_address_column(self):
        line = trace.parse_line(support.README_ELAPSED_ADDR.strip())
        self.assertEqual(line.address, "0x00007fff12345678")
        self.assertEqual(line.duration_ns, 105323000)
        self.assertEqual(line.name, "main")
        self.assertEqual(line.depth, 1)

    def test_throw_event(self):
        line = trace.parse_line('[25-09-2026 04:07:02.325] [  throw   ] |  |  !! throw std::logic_error "nobody catches this"  (thrown at: main.cpp:42)')
        self.assertTrue(line.is_event)
        self.assertEqual(line.depth, 3)
        self.assertEqual(line.event, "throw")
        self.assertEqual(line.type_name, "std::logic_error")
        self.assertEqual(line.message, "nobody catches this")
        self.assertEqual(line.site, "main.cpp:42")
        self.assertTrue(line.protected)

    def test_message_with_quotes_inside(self):
        line = trace.parse_line('[06-11-2026 16:43:54.625] [ terminate] |  |  |  !! terminate std::runtime_error "line 3: missing \'=\' in "verbose""  (no handler found)')
        self.assertEqual(line.event, "terminate")
        self.assertEqual(line.type_name, "std::runtime_error")
        self.assertEqual(line.message, 'line 3: missing \'=\' in "verbose"')
        self.assertEqual(line.detail, "no handler found")
        self.assertIsNone(line.site)

    def test_other_event_forms(self):
        line = trace.parse_line("[25-09-2026 04:07:02.325] |  !! rethrow std::logic_error  (rethrown at: main.cpp:71)")
        self.assertEqual((line.event, line.type_name, line.message, line.site), ("rethrow", "std::logic_error", None, "main.cpp:71"))
        line = trace.parse_line("[25-09-2026 04:07:02.325] |  !! terminate (no active exception)  (std::terminate called at: main.cpp:75)")
        self.assertEqual((line.type_name, line.site), ("(no active exception)", "main.cpp:75"))
        line = trace.parse_line("[25-09-2026 04:07:02.325] |  !! catch (forced unwind)  (caught at: w.cpp:9)")
        self.assertEqual((line.event, line.type_name), ("catch", "(forced unwind)"))

    def test_not_a_trace_line(self):
        self.assertIsNone(trace.parse_line("*** SIGSEGV ***"))
        self.assertIsNone(trace.parse_line("[21-04-2026 15:00:01.500] "))
        self.assertIsNone(trace.parse_line("[99-99-2026 15:00:01.500] |_ f()  (called from: a.cpp:1)"))
        self.assertIsNone(trace.parse_line("random text"))

    def test_duration_text_matches_the_trace_format(self):
        self.assertEqual(trace.duration_text(123456), "[ 123.456us]")
        self.assertEqual(trace.duration_text(123), "[ 123.000ns]")
        self.assertEqual(trace.duration_text(1234000), "[   1.234ms]")
        self.assertEqual(trace.duration_text(1234000000), "[   1.234s ]")
        self.assertEqual(trace.duration_text(10 ** 12), "[  >999.9s ]")
        for text in ("[ 123.456us]", "[   1.234ms]", "[   1.234s ]"):
            self.assertEqual(len(text), 12)

    def test_timestamp_round_trip(self):
        line = trace.parse_line("[31-12-2026 23:59:59.999] |_ f()  (called from: a.cpp:1)")
        self.assertEqual(trace.ms_text(line.ts_ms), "31-12-2026 23:59:59.999")


class ReadTraceFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_headerless_readme_example_is_one_run_and_malformed_lines_are_counted(self):
        path = support.write(self.dir, "readme.trace", support.README_CRASH)
        file = trace.read_trace_file(path)
        self.assertEqual(len(file.runs), 1)
        run = file.runs[0]
        self.assertIsNone(run.thread_id)
        self.assertEqual([l.name for l in run.lines], ["main", "process_request()", "parse_header()"])
        self.assertEqual(run.malformed, 1)  # *** SIGSEGV ***
        self.assertTrue(run.has_duration_field)
        self.assertEqual([l.name for l in run.pending_frames()], ["parse_header()", "process_request()", "main"])

    def test_tree_from_depths(self):
        path = support.write(self.dir, "demo.trace", support.README_DEMO)
        run = trace.read_trace_file(path).last_run
        self.assertFalse(run.has_duration_field)
        main = run.roots[0]
        self.assertEqual([c.name for c in main.children], ["A::foo()", "B::foo()", "fibonacci(int)"])
        fib = main.children[2]
        self.assertEqual(fib.children[0].children[0].name, "fibonacci(int)")
        self.assertIs(fib.children[0].parent, fib)

    def test_events_are_children_of_the_innermost_frame(self):
        path = support.write(self.dir, "exc.trace", support.README_EXCEPTIONS)
        run = trace.read_trace_file(path).last_run
        catcher = run.roots[0]
        self.assertEqual(catcher.name, "exc_catcher()")
        mid = catcher.children[0]
        thrower = mid.children[0]
        self.assertTrue(thrower.children[0].is_event)
        self.assertEqual(thrower.children[0].event, "throw")
        self.assertEqual(catcher.children[1].event, "catch")
        self.assertEqual(mid.left_by, "exception")
        self.assertEqual(len(run.roots), 2)

    def test_several_runs_keep_their_own_lines(self):
        text = (support.header("01-01-2026 10:00:00.000", 11) + support.README_UNCAUGHT
                + support.header("01-01-2026 11:00:00.000", 12) + support.README_EXCEPTIONS)
        path = support.write(self.dir, "two.trace", text)
        file = trace.read_trace_file(path)
        self.assertEqual([r.thread_id for r in file.runs], [11, 12])
        self.assertEqual(file.runs[0].terminate_line().event, "terminate")
        self.assertIsNone(file.last_run.terminate_line())
        self.assertEqual(file.last_run.header_text, "01-01-2026 11:00:00.000")

    def test_garbage_between_runs_is_counted_not_fatal(self):
        text = support.header("01-01-2026 10:00:00.000", 11) + "noise\n" + support.README_CRASH + "\n\n"
        path = support.write(self.dir, "noisy.trace", text)
        run = trace.read_trace_file(path).last_run
        self.assertEqual(len(run.lines), 3)
        self.assertEqual(run.malformed, 2)

    def test_errors(self):
        with self.assertRaises(trace.TraceError):
            trace.read_trace_file(os.path.join(self.dir, "missing.trace"))
        path = support.write(self.dir, "text.txt", "just some text\nmore text\n")
        with self.assertRaisesRegex(trace.TraceError, "not a call-stack-logger trace"):
            trace.read_trace_file(path)
        with self.assertRaisesRegex(trace.TraceError, "no such file"):
            trace.select_latest_run(os.path.join(self.dir, "missing.trace"))
        with self.assertRaisesRegex(trace.TraceError, "is a directory"):
            trace.select_latest_run(self.dir)

    def test_is_trace_file(self):
        self.assertTrue(trace.is_trace_file(support.sample("null_deref.trace")))
        self.assertTrue(trace.is_trace_file(support.write(self.dir, "r.trace", support.README_CRASH)))
        self.assertFalse(trace.is_trace_file(support.write(self.dir, "x.txt", "hello\n")))
        self.assertFalse(trace.is_trace_file(os.path.join(self.dir, "missing")))


class SelectLatestRunTest(unittest.TestCase):
    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_last_run_of_the_main_file_is_chosen(self):
        selection = trace.select_latest_run(support.sample("two_runs.trace"))
        self.assertEqual(len(selection.main_file.runs), 2)
        self.assertIs(selection.run, selection.main_file.runs[-1])
        self.assertEqual(selection.run.pending_frames(), [])
        self.assertIn("the last of 2 runs", selection.describe())

    def test_worker_files_belong_to_the_run_by_header_time(self):
        main = (support.header("01-01-2026 10:00:00.000", 100) + support.README_DEMO
                + support.header("01-01-2026 11:00:00.000", 100) + support.README_DEMO)
        support.write(self.dir, "t.out", main)
        # a worker of the first run only: header before the main file's last header
        support.write(self.dir, "t.out_tid_101", support.header("01-01-2026 10:00:00.500", 101) + support.README_DEMO)
        # a worker whose last run belongs to the second run
        support.write(self.dir, "t.out_tid_102", support.header("01-01-2026 10:00:00.500", 102) + support.README_DEMO
                      + support.header("01-01-2026 11:00:00.200", 102) + support.README_CRASH)
        # a worker started in the same millisecond as the main header counts too
        support.write(self.dir, "t.out_tid_103", support.header("01-01-2026 11:00:00.000", 103) + support.README_DEMO)
        support.write(self.dir, "t.out_tid_notanumber", support.README_DEMO)  # not a worker file name
        selection = trace.select_latest_run(os.path.join(self.dir, "t.out"))
        self.assertEqual([r.thread_id for r in selection.worker_runs], [102, 103])
        self.assertEqual([os.path.basename(p) for p in selection.skipped_workers], ["t.out_tid_101"])
        self.assertEqual(selection.worker_runs[0].header_text, "01-01-2026 11:00:00.200")
        self.assertEqual([r.thread_id for r in selection.runs], [100, 102, 103])
        self.assertIn("Worker files of this run: t.out_tid_102, t.out_tid_103", selection.describe())
        self.assertIn("not used: t.out_tid_101", selection.describe())

    def test_a_worker_file_path_resolves_to_its_main_file(self):
        tid = support.worker_tids("worker_threads.trace")[1]
        selection = trace.select_latest_run(support.sample("worker_threads.trace_tid_%d" % tid))
        self.assertEqual(os.path.basename(selection.path), "worker_threads.trace")
        self.assertEqual(selection.asked_for_thread, tid)
        self.assertEqual(len(selection.runs), 3)

    def test_find_trace_files(self):
        found = trace.find_trace_files(support.SAMPLES)
        names = [os.path.basename(main) for main, _ in found]
        self.assertIn("worker_threads.trace", names)
        self.assertFalse(any("_tid_" in n for n in names))
        self.assertNotIn("hot_loop.trace.gz", names)
        workers = dict((os.path.basename(m), [os.path.basename(w) for w in ws]) for m, ws in found)
        self.assertEqual(workers["worker_threads.trace"],
                         ["worker_threads.trace_tid_%d" % t for t in support.worker_tids("worker_threads.trace")])
        self.assertEqual(workers["null_deref.trace"], [])


if __name__ == "__main__":
    unittest.main()
