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


class LargeTraceTest(unittest.TestCase):
    """A trace above LARGE_TRACE_BYTES: what the tools say before they read it, and in their first lines."""

    def setUp(self):
        self.dir = support.make_tempdir(self)
        for name in ("LARGE_TRACE_BYTES", "_available_memory", "_size"):
            self.addCleanup(setattr, trace, name, getattr(trace, name))

    def pretend(self, size, free=10 ** 12):
        """Every file is `size` bytes long, and the machine has `free` bytes of memory left."""
        trace._size = lambda path: size
        trace._available_memory = lambda: free

    def test_how_much_is_read(self):
        main = support.sample("worker_threads.trace")
        workers = [main + "_tid_%d" % tid for tid in support.worker_tids("worker_threads.trace")]
        size = sum(os.path.getsize(path) for path in [main] + workers)
        self.assertEqual(trace.bytes_to_read(main), (size, size))
        self.assertEqual(trace.bytes_to_read(workers[0]), (size, size))  # a worker file is read with its main file
        self.assertEqual(trace.select_latest_run(main).size, size)
        total, at_once = trace.bytes_to_read(support.SAMPLES)  # a directory: one trace after the other
        self.assertGreater(total, at_once)
        self.assertGreaterEqual(at_once, size)
        self.assertEqual(trace.bytes_to_read(os.path.join(self.dir, "none.trace")), (0, 0))

    def test_a_small_trace_gets_no_word_about_its_size(self):
        from runtime_eyes.cslg_crash_tail import crash_tail
        from runtime_eyes.cslg_digest import digest
        path = support.sample("billing.trace")
        self.assertIsNone(trace.large_trace_warning(path, (40, 4.5)))
        self.assertNotIn("Large trace", digest(path) + crash_tail(path))

    def test_the_warning_gives_time_and_memory(self):
        path = support.sample("billing.trace")
        self.pretend(1563 * 10 ** 6)
        self.assertEqual(trace.large_trace_warning(path, (40, 4.5)),
                         "Large trace: 1.6 GB to read. That takes about 63 seconds and about 7.0 GB of memory. "
                         + trace.LARGE_TRACE_ADVICE)
        self.assertIn("about 78 seconds and about 11.7 GB of memory. ", trace.large_trace_warning(path, (50, 7.5)))
        # more than the machine has left: the system would stop the tool without a word of its own
        self.pretend(1563 * 10 ** 6, free=3 * 10 ** 9)
        self.assertIn("about 7.0 GB of memory, more than the 3.0 GB this machine has free: the system may stop this tool. ",
                      trace.large_trace_warning(path, (40, 4.5)))
        # where the free memory cannot be read, the warning does without it
        trace._available_memory = lambda: None
        self.assertNotIn("this machine", trace.large_trace_warning(path, (40, 4.5)))
        # long reads in minutes, sizes below 1 GB in MB, and nothing at the limit itself
        self.pretend(6 * 10 ** 9)
        self.assertIn("Large trace: 6.0 GB to read. That takes about 5 minutes and ", trace.large_trace_warning(path, (50, 7.5)))
        self.pretend(394 * 10 ** 6)
        self.assertIn("Large trace: 394 MB to read. That takes about 10 seconds and about 1.8 GB of memory. ",
                      trace.large_trace_warning(path, (25, 4.5)))
        self.pretend(trace.LARGE_TRACE_BYTES)
        self.assertIsNone(trace.large_trace_warning(path, (40, 4.5)))
        # the advice names an option of the digest and the setup text, which has the section
        self.assertIn("--frequent", trace.LARGE_TRACE_ADVICE)
        self.assertIn("the setup text says how", trace.LARGE_TRACE_ADVICE)

    def test_a_directory_counts_all_for_the_time_and_the_largest_for_the_memory(self):
        files = sum(1 + len(workers) for _, workers in trace.find_trace_files(support.SAMPLES))
        groups = [1 + len(workers) for _, workers in trace.find_trace_files(support.SAMPLES)]
        self.pretend(100 * 10 ** 6)
        text = trace.large_trace_warning(support.SAMPLES, (10, 2))
        self.assertEqual(files, 9)  # seven samples, one of them with two worker files
        self.assertEqual(max(groups), 3)
        self.assertIn("Large trace: 900 MB to read. That takes about 9 seconds and about 600 MB of memory. ", text)

    def test_the_tools_say_it_before_they_read_and_in_their_first_lines(self):
        import contextlib
        import io
        from runtime_eyes import cslg_crash_tail, cslg_digest, cslg_to_perfetto
        path = support.sample("billing.trace")
        self.pretend(1563 * 10 ** 6)
        read = "Large trace: 1.6 GB read. " + trace.LARGE_TRACE_ADVICE
        self.assertIn("\n" + read + "\n", cslg_digest.digest(path))  # what a reader without standard error sees
        self.assertIn("\nLarge trace: 1.6 GB read.\n", cslg_digest.digest(path, brief=True))  # the fact, without the advice
        self.assertIn("\n" + read + "\n", cslg_crash_tail.crash_tail(path))
        out = os.path.join(self.dir, "b.perfetto.json")
        for module, arguments, takes in ((cslg_crash_tail, [path], "about 39 seconds and about 7.0 GB"),
                                         (cslg_digest, [path, "--depth", "1"], "about 63 seconds and about 7.0 GB"),
                                         (cslg_to_perfetto, [path, "-o", out], "about 78 seconds and about 11.7 GB")):
            name = module.__name__.rsplit(".", 1)[-1]
            said, printed = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(said), contextlib.redirect_stdout(printed):
                self.assertEqual(module.main(arguments, prog=name), 0)
            self.assertEqual(said.getvalue(), "%s: Large trace: 1.6 GB to read. That takes %s of memory. %s\n" % (
                name, takes, trace.LARGE_TRACE_ADVICE))
            if module is not cslg_to_perfetto:
                self.assertIn("\n" + read + "\n", printed.getvalue())
        # a small trace: standard error stays empty
        trace._size = os.path.getsize
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
            cslg_digest.main([path])
        self.assertEqual(said.getvalue(), "")


class DeepLinesTest(unittest.TestCase):
    """The library draws the tree for 256 levels; a deeper line has `|  ` 255 times,
    then its depth as a number, then its glyph."""

    TS = "[12-12-2026 10:00:00.000] "
    DRAWN = "|  " * 255

    def test_a_call_line_deeper_than_the_drawn_tree(self):
        text = self.TS + "[   2.000us] " + self.DRAWN + "(depth 300) |_ descend(int, int)  (called from: deep.cpp:17)"
        line = trace.parse_line(text)
        self.assertEqual((line.depth, line.glyph, line.name, line.site), (300, "|_", "descend(int, int)", "deep.cpp:17"))
        self.assertEqual(text[line.body_at:], "descend(int, int)  (called from: deep.cpp:17)")

    def test_a_marked_line_with_both_columns_and_an_event_line(self):
        line = trace.parse_line(self.TS + "[!  2.000us] addr: [0x0000000000401136] " + self.DRAWN
                                + "(depth 257) !_ descend(int, int)  (called from: deep.cpp:17)")
        self.assertEqual((line.depth, line.left_by, line.address, line.name),
                         (257, "exception", "0x0000000000401136", "descend(int, int)"))
        event = trace.parse_line(self.TS + "[  throw   ] " + self.DRAWN
                                 + '(depth 301) !! throw std::runtime_error "bottom reached"  (thrown at: deep.cpp:15)')
        self.assertEqual((event.depth, event.is_event, event.event, event.type_name, event.message, event.site),
                         (301, True, "throw", "std::runtime_error", "bottom reached", "deep.cpp:15"))

    def test_only_lines_below_the_drawn_levels_have_a_number(self):
        self.assertEqual(trace.MAX_DRAWN_DEPTH, 256)
        self.assertEqual(trace.tree_prefix(0), "")
        self.assertEqual(trace.tree_prefix(1), "")
        self.assertEqual(trace.tree_prefix(256), "|  " * 255)
        self.assertEqual(trace.tree_prefix(257), "|  " * 255 + "(depth 257) ")
        for depth in (0, 1, 2, 255, 256, 257, 300, 1002, 100000):
            glyph = "|_ " if depth else ""
            line = trace.parse_line(self.TS + trace.tree_prefix(depth) + glyph + "f()  (called from: a.cpp:1)")
            self.assertEqual((line.depth, line.name), (depth, "f()"), depth)
        # a line of an older library, `|  ` for every level, still reads by the count
        line = trace.parse_line(self.TS + "|  " * 299 + "|_ f()  (called from: a.cpp:1)")
        self.assertEqual(line.depth, 300)

    def test_the_sample_gives_every_line_its_depth(self):
        directory = support.make_tempdir(self)
        run = trace.read_trace_file(support.unpack("deep_recursion.trace.gz", directory)).last_run
        self.assertEqual(run.malformed, 0)
        descents = [line for line in run.lines if line.name == "descend(int, int)"]
        self.assertEqual([line.depth for line in descents], list(range(1, 301)))
        self.assertTrue(all(line.parent is above for line, above in zip(descents[1:], descents)))
        self.assertTrue(all(line.left_by == "exception" for line in descents))
        throws = [line for line in run.lines if line.is_event and line.event == "throw"]
        self.assertEqual([(line.depth, line.parent) for line in throws], [(301, descents[-1])])
        self.assertEqual([line.depth for line in run.lines if line.name == "report(char const*)"], [1])


if __name__ == "__main__":
    unittest.main()
