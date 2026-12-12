"""Tests of cslg_to_perfetto: valid JSON whose tree in the viewer is the tree of the trace.

"In the viewer" is checked with perfetto_model, a model of how Perfetto's trace
processor orders and nests the events, because a viewer does not keep the file's
order for events of equal timestamp.
"""

import json
import os
import random
import stat
import time
import unittest

import perfetto_model
import support
from runtime_eyes import cslg_trace as trace
from runtime_eyes.cslg_to_perfetto import to_perfetto

SAMPLES = ("null_deref.trace", "caught_exception.trace", "uncaught_exception.trace",
           "worker_threads.trace", "exit_from_nested.trace", "two_runs.trace", "billing.trace")
ORDERS = (perfetto_model.perfetto_order, perfetto_model.file_order, perfetto_model.reversed_file_order)


def trace_tree(run):
    """[(name, depth)] of a run's lines, calls and events, depth 0 for the first line."""
    base = run.lines[0].depth
    tree = []
    for line in run.lines:
        if line.is_event:
            name = line.event + (" " + line.type_name if line.type_name else "")
        else:
            name = line.name
        tree.append((name, line.depth - base))
    return tree


def open_at_end(run):
    """Positions of the lines the viewer must show as slices that did not end: the calls
    that are [  pending ], have no later line at their own depth or above it, and whose
    callers all qualify too. Worked out from the lines' depths, not the way the exporter
    does it (it walks up from the last line)."""
    lines = run.lines
    shallowest_after = [None] * len(lines)
    lowest = None
    for index in range(len(lines) - 1, -1, -1):
        shallowest_after[index] = lowest
        depth = lines[index].depth
        lowest = depth if lowest is None else min(lowest, depth)
    expected = []
    callers = []  # (depth, qualifies) of the calls around the current line
    for index, line in enumerate(lines):
        while callers and callers[-1][0] >= line.depth:
            callers.pop()
        if line.is_event:
            continue
        runs_to_the_end = shallowest_after[index] is None or shallowest_after[index] > line.depth
        qualifies = line.status == "pending" and runs_to_the_end and (not callers or callers[-1][1])
        callers.append((line.depth, qualifies))
        if qualifies:
            expected.append(index)
    return expected


def boundaries(events, tid):
    """Every start and end of one thread in nanoseconds: [(time, what)]."""
    points = []
    for event in events:
        if event.get("tid") != tid or event["ph"] == "M":
            continue
        ts = perfetto_model.to_ns(event["ts"])
        points.append((ts, event["ph"] + " " + event["name"]))
        if event["ph"] == "X":
            points.append((ts + perfetto_model.to_ns(event["dur"]), "end of " + event["name"]))
    return sorted(points)


class Converted(unittest.TestCase):
    def setUp(self):
        self.dir = support.make_tempdir(self)

    def convert(self, path):
        out = os.path.join(self.dir, os.path.basename(path) + ".json")
        summary = to_perfetto(path, out)
        with open(out, encoding="utf-8") as handle:
            document = json.load(handle)
        return document, summary, out

    def convert_text(self, text, name="hand.trace"):
        path = support.write(self.dir, name, text)
        document, summary, _ = self.convert(path)
        return document["traceEvents"], trace.read_trace_file(path).last_run, summary

    def assert_viewer_tree_equals_trace(self, events, run, tid, what=""):
        expected = trace_tree(run)
        expected_open = open_at_end(run)
        for order in ORDERS:
            track = perfetto_model.import_thread(events, tid, order)
            label = "%s (%s)" % (what, order.__name__)
            # no misplaced end event, no overlapping complete event, no end without a begin
            self.assertEqual(track.problems[:3], (0, 0, 0), label)
            self.assertEqual(track.tree(), expected, label)
            # the slices left open are the frames still pending at the end of the trace
            still_open = [i for i, row in enumerate(track.rows) if row["dur"] == perfetto_model.PENDING]
            self.assertEqual(still_open, expected_open, label)
        points = boundaries(events, tid)
        shared = [(a, b) for a, b in zip(points, points[1:]) if a[0] == b[0]]
        self.assertEqual(shared[:2], [], "%s: two starts or ends share a timestamp" % what)


class ViewerOrderTest(Converted):
    def test_the_tree_in_the_viewer_is_the_tree_of_the_trace_for_every_sample(self):
        for name in SAMPLES:
            document, summary, out = self.convert(support.sample(name))
            self.assertIn(out, summary)
            self.assertEqual(document["displayTimeUnit"], "ms")
            for run in trace.select_latest_run(support.sample(name)).runs:
                self.assert_viewer_tree_equals_trace(document["traceEvents"], run, run.thread_id,
                                                     "%s thread %d" % (name, run.thread_id))

    def test_readme_examples(self):
        for label, text in (("crash", support.README_CRASH), ("exceptions", support.README_EXCEPTIONS),
                            ("uncaught", support.README_UNCAUGHT), ("longjmp", support.README_LONGJMP),
                            ("demo", support.README_DEMO), ("address column", support.README_ELAPSED_ADDR)):
            events, run, _ = self.convert_text(text)
            tid = [e["tid"] for e in events if e["ph"] != "M"][0]
            self.assert_viewer_tree_equals_trace(events, run, tid, label)

    def test_pending_frames_and_completed_calls_of_one_millisecond(self):
        # The case that went wrong in ui.perfetto.dev: every line carries the same
        # millisecond, the pending frames are begin events, their completed children
        # complete events. Perfetto handles complete events before begin events of
        # the same timestamp, so the pending parents must start strictly earlier.
        text = (support.header("12-11-2026 00:53:09.283", 125062)
                + "[12-11-2026 00:53:09.287] [  pending ] main  (called from: start.c:1)\n"
                + "[12-11-2026 00:53:09.287] [  pending ] |_ run_batch()  (called from: a.cpp:53)\n"
                + "[12-11-2026 00:53:09.287] [  55.453us] |  |_ process_request()  (called from: a.cpp:44)\n"
                + "[12-11-2026 00:53:09.287] [  30.031us] |  |  |_ score()  (called from: a.cpp:35)\n"
                + "[12-11-2026 00:53:09.287] [   2.934us] |  |  |  |_ find_record()  (called from: a.cpp:31)\n"
                + "[12-11-2026 00:53:09.287] [   2.864us] |  |  |  |_ label_length()  (called from: a.cpp:31)\n"
                + "[12-11-2026 00:53:09.287] [  pending ] |  |_ process_request()  (called from: a.cpp:44)\n"
                + "[12-11-2026 00:53:09.287] [  pending ] |  |  |_ score()  (called from: a.cpp:35)\n"
                + "[12-11-2026 00:53:09.287] [   1.886us] |  |  |  |_ find_record()  (called from: a.cpp:31)\n"
                + "[12-11-2026 00:53:09.287] [  pending ] |  |  |  |_ label_length()  (called from: a.cpp:31)\n")
        events, run, _ = self.convert_text(text)
        self.assert_viewer_tree_equals_trace(events, run, 125062)
        track = perfetto_model.import_thread(events, 125062)
        still_open = [(row["name"], row["depth"]) for row in track.rows if row["dur"] == perfetto_model.PENDING]
        self.assertEqual(still_open, [("main", 0), ("run_batch()", 1), ("process_request()", 2),
                                      ("score()", 3), ("label_length()", 4)])
        completed = [row for row in track.rows if row["dur"] != perfetto_model.PENDING]
        self.assertEqual([row["dur"] for row in completed], [55453, 30031, 2934, 2864, 1886])

    def test_events_between_calls_of_one_millisecond(self):
        # an event followed by a sibling call, two events in a row, an event as the last line
        text = ("[01-01-2026 10:00:00.000] [  pending ] main  (called from: s.c:1)\n"
                "[01-01-2026 10:00:00.000] [! 20.000us] |_ thrower()  (called from: a.cpp:2)\n"
                '[01-01-2026 10:00:00.000] [  throw   ] |  !! throw int  (thrown at: a.cpp:9)\n'
                '[01-01-2026 10:00:00.000] [  catch   ] !! catch int  (caught at: a.cpp:3)\n'
                "[01-01-2026 10:00:00.000] [   5.000us] |_ after_catch()  (called from: a.cpp:4)\n"
                "[01-01-2026 10:00:00.000] [  pending ] |_ last()  (called from: a.cpp:5)\n"
                '[01-01-2026 10:00:00.000] [  throw   ] |  !! throw std::logic_error "x"  (thrown at: a.cpp:7)\n'
                '[01-01-2026 10:00:00.000] [ terminate] |  !! terminate std::logic_error "x"  (no handler found)\n')
        events, run, _ = self.convert_text(text)
        tid = [e["tid"] for e in events if e["ph"] != "M"][0]
        self.assert_viewer_tree_equals_trace(events, run, tid)

    def test_calls_without_any_length(self):
        # zero duration, a parent as long as its child, calls without a duration column
        text = ("[01-01-2026 10:00:00.000] [   1.000s ] main  (called from: s.c:1)\n"
                "[01-01-2026 10:00:00.000] [   1.000s ] |_ same_length()  (called from: a.cpp:2)\n"
                "[01-01-2026 10:00:00.000] [   0.000ns] |  |_ zero()  (called from: a.cpp:3)\n"
                "[01-01-2026 10:00:00.000] [   0.000ns] |  |_ zero()  (called from: a.cpp:4)\n"
                "[01-01-2026 10:00:00.000] [~ unwound ] |  ~_ jumped()  (called from: a.cpp:5)\n"
                "[01-01-2026 10:00:00.000] [   7.000ns] |  |  |_ inside()  (called from: a.cpp:6)\n"
                "[01-01-2026 10:00:00.000] [   3.000ns] |  |_ after()  (called from: a.cpp:7)\n")
        events, run, _ = self.convert_text(text)
        tid = [e["tid"] for e in events if e["ph"] != "M"][0]
        self.assert_viewer_tree_equals_trace(events, run, tid)
        events, run, _ = self.convert_text(support.README_DEMO, "no_durations.trace")
        tid = [e["tid"] for e in events if e["ph"] != "M"][0]
        self.assertEqual({e["ph"] for e in events if e["ph"] != "M"}, {"B", "E"})
        self.assert_viewer_tree_equals_trace(events, run, tid)

    def test_deep_recursion_and_a_long_loop(self):
        lines = ["[01-01-2026 10:00:00.000] [  pending ] %s%sf()  (called from: r.cpp:%d)\n" % (
            "|  " * max(d - 1, 0), "|_ " if d else "", d) for d in range(3000)]
        events, run, _ = self.convert_text("".join(lines), "deep.trace")
        tid = [e["tid"] for e in events if e["ph"] != "M"][0]
        track = perfetto_model.import_thread(events, tid)
        self.assertEqual(track.problems, (0, 0, 0, 3000))  # 3000 frames, all still pending, all left open
        self.assertEqual([row["depth"] for row in track.rows], list(range(3000)))
        events, run, _ = self.convert_text(support.synthetic_loop(4000), "loop.trace")
        self.assert_viewer_tree_equals_trace(events, run, 4242)

    def test_deep_recursion_as_the_library_draws_it(self):
        # the library draws 256 levels; deeper lines carry their depth as a number
        lines = ["[01-01-2026 10:00:00.000] [  pending ] %s%sf()  (called from: r.cpp:%d)\n" % (
            trace.tree_prefix(d), "|_ " if d else "", d) for d in range(3000)]
        events, run, _ = self.convert_text("".join(lines), "deep.trace")
        tid = [e["tid"] for e in events if e["ph"] != "M"][0]
        track = perfetto_model.import_thread(events, tid)
        self.assertEqual(track.problems, (0, 0, 0, 3000))
        self.assertEqual([row["depth"] for row in track.rows], list(range(3000)))
        path = support.unpack("deep_recursion.trace.gz", self.dir)
        document, _, _ = self.convert(path)
        run = trace.select_latest_run(path).runs[0]
        self.assert_viewer_tree_equals_trace(document["traceEvents"], run, run.thread_id, "deep_recursion")

    def test_random_traces(self):
        # 150 made-up runs with every mix of durations, pending and unwound frames and
        # events, most lines sharing a millisecond: whatever the times, the tree stays.
        rng = random.Random(20261112)
        fields = ["[  pending ]", "[! unwound ]", "[~ unwound ]", "[  >999.9s ]", "[   0.000ns]"]
        for number in range(150):
            lines, depth, ms = [], 0, 0
            for index in range(rng.randint(1, 60)):
                depth = 0 if index == 0 else rng.randint(1, min(depth + 1, 12))
                if rng.random() < 0.2:
                    ms += rng.randint(1, 3)
                stamp = "[01-01-2026 10:00:%02d.%03d] " % (ms // 1000, ms % 1000)
                indent = "|  " * max(depth - 1, 0)
                if depth and rng.random() < 0.15:
                    kind = rng.choice(["throw", "rethrow", "catch", "terminate"])
                    lines.append('%s[%s] %s!! %s int  (%s at: e.cpp:%d)\n' % (
                        stamp, kind.center(10), indent, kind, "seen", index))
                    depth -= 1  # an event has no children: the next line is at most a sibling
                    continue
                if rng.random() < 0.3:
                    field = rng.choice(fields)
                else:
                    field = trace.duration_text(rng.choice([1, 7, 999, 1000, 250000, 3000000, 2 * 10 ** 9]))
                glyph = "" if depth == 0 else rng.choice(["|_ ", "|_ ", "!_ ", "~_ "])
                lines.append("%s%s %s%sf%d()  (called from: r.cpp:%d)\n" % (stamp, field, indent, glyph, index, index))
            events, run, _ = self.convert_text("".join(lines), "random_%d.trace" % number)
            tid = [e["tid"] for e in events if e["ph"] != "M"][0]
            self.assert_viewer_tree_equals_trace(events, run, tid, "random trace %d" % number)

    def test_the_model_reproduces_what_the_viewer_showed(self):
        # The events the first version of the exporter wrote for a run of the null_deref
        # sample (12 November 2026), as (phase, ts, dur, name). ui.perfetto.dev v59.1
        # reported "Data losses: misplaced_end_event 2" for it and drew process_request at
        # depth 0 with main and run_batch as short slices inside find_record. The model
        # must show the same; it is the evidence that the model orders events as the
        # viewer does.
        old_export = [
            ("B", 4000.0, None, "main"),
            ("B", 4000.0, None, "run_batch(Record const*, int, int)"),
            ("X", 4000.0, 55.453, "process_request(Record const*, int, int)"),
            ("X", 4000.0, 30.031, "score(Record const*, int, int)"),
            ("X", 4000.0, 2.934, "find_record(Record const*, int, int)"),
            ("X", 4002.934, 2.864, "label_length(Record const*)"),
            ("X", 4055.453, 28.635, "process_request(Record const*, int, int)"),
            ("X", 4055.453, 17.74, "score(Record const*, int, int)"),
            ("X", 4055.453, 1.467, "find_record(Record const*, int, int)"),
            ("X", 4056.92, 1.885, "label_length(Record const*)"),
            ("X", 4084.088, 28.146, "process_request(Record const*, int, int)"),
            ("X", 4084.088, 18.089, "score(Record const*, int, int)"),
            ("X", 4084.088, 1.956, "find_record(Record const*, int, int)"),
            ("X", 4086.044, 1.885, "label_length(Record const*)"),
            ("B", 4112.234, None, "process_request(Record const*, int, int)"),
            ("B", 4112.234, None, "score(Record const*, int, int)"),
            ("X", 4112.234, 1.886, "find_record(Record const*, int, int)"),
            ("B", 4114.12, None, "label_length(Record const*)"),
            ("E", 4114.121, None, "label_length(Record const*)"),
            ("E", 4114.122, None, "score(Record const*, int, int)"),
            ("E", 4114.123, None, "process_request(Record const*, int, int)"),
            ("E", 4114.124, None, "run_batch(Record const*, int, int)"),
            ("E", 4114.125, None, "main"),
        ]
        events = []
        for phase, ts, dur, name in old_export:
            event = {"ph": phase, "ts": ts, "name": name, "tid": 125062, "cat": "call"}
            if dur is not None:
                event["dur"] = dur
            events.append(event)
        track = perfetto_model.import_thread(events, 125062)
        self.assertEqual(track.misplaced_end_event, 2)
        shown = [(row["name"].split("(")[0], row["depth"], row["dur"]) for row in track.rows]
        self.assertEqual(shown[:6], [("process_request", 0, 55453), ("score", 1, 30031), ("find_record", 2, 2934),
                                     ("main", 3, 2934), ("run_batch", 4, 2934), ("label_length", 5, 2864)])
        # the second process_request: "Start time 55 453, Duration 28us 635ns" in the viewer
        self.assertEqual((track.rows[6]["ts"] - 4000000, track.rows[6]["dur"]), (55453, 28635))
        # the pending label_length: "Duration 0s", three levels down instead of four
        self.assertEqual(shown[-1], ("label_length", 3, 0))
        # a viewer that kept the file's order would have drawn the right tree
        in_file_order = perfetto_model.import_thread(events, 125062, perfetto_model.file_order)
        self.assertEqual(in_file_order.problems, (0, 0, 0, 0))
        self.assertEqual([row["depth"] for row in in_file_order.rows][:6], [0, 1, 2, 3, 4, 4])


class PerfettoContentTest(Converted):
    def test_frames_pending_at_the_end_are_begin_events_without_an_end(self):
        # Perfetto keeps a begin event without an end event as a slice that did not end
        # and draws it fading out to the right: what a pending frame is.
        document, summary, _ = self.convert(support.sample("null_deref.trace"))
        self.assertIn("5 frames still pending", summary)
        events = document["traceEvents"]
        begins = [e for e in events if e["ph"] == "B"]
        self.assertEqual([e["name"].split("(")[0] for e in begins],
                         ["main", "run_batch", "process_request", "score", "label_length"])
        self.assertTrue(all(e["args"]["pending"] is True for e in begins))
        self.assertEqual([e for e in events if e["ph"] == "E"], [])
        completes = [e for e in events if e["ph"] == "X"]
        run = trace.select_latest_run(support.sample("null_deref.trace")).run
        self.assertEqual(len(completes), sum(1 for l in run.lines if l.duration_ns is not None))
        for e in completes:
            self.assertIn("caller", e["args"])
            self.assertEqual(e["cat"], "call")
            self.assertEqual(e["pid"], 1)
        document, summary, _ = self.convert(support.sample("uncaught_exception.trace"))
        events = document["traceEvents"]
        self.assertEqual(sum(e["ph"] == "B" for e in events), 4)
        self.assertEqual(sum(e["ph"] == "E" for e in events), 0)
        self.assertEqual([e["name"] for e in events if e["ph"] == "i"],
                         ["throw std::runtime_error", "terminate std::runtime_error"])

    def test_only_the_frames_pending_at_the_end_of_the_trace_stay_open(self):
        # a pending frame that later lines follow ends where they begin
        text = ("[01-01-2026 10:00:00.000] [  pending ] main  (called from: s.c:1)\n"
                "[01-01-2026 10:00:00.000] [  pending ] |_ left_pending()  (called from: a.cpp:2)\n"
                "[01-01-2026 10:00:00.000] [   5.000us] |  |_ inside()  (called from: a.cpp:3)\n"
                "[01-01-2026 10:00:00.002] [   9.000us] |_ later()  (called from: a.cpp:4)\n")
        events, run, _ = self.convert_text(text, "followed.trace")
        tid = [e["tid"] for e in events if e["ph"] != "M"][0]
        self.assert_viewer_tree_equals_trace(events, run, tid)
        by_phase = lambda phase: [e["name"] for e in events if e["ph"] == phase]
        self.assertEqual(by_phase("B"), ["main", "left_pending()"])
        self.assertEqual(by_phase("E"), ["left_pending()"])
        closed = [e for e in events if e["ph"] == "B" and e["name"] == "left_pending()"][0]
        self.assertIs(closed["args"]["pending"], True)
        end = [e for e in events if e["ph"] == "E"][0]
        self.assertEqual(end["ts"], 2000.0)  # where later() begins, two milliseconds in
        # a pending frame under a caller that returned is closed too: an open slice
        # inside a slice that ended would be drawn running out of it
        text = ("[01-01-2026 10:00:00.000] [  pending ] main  (called from: s.c:1)\n"
                "[01-01-2026 10:00:00.000] [ 250.000us] |_ returned()  (called from: a.cpp:2)\n"
                "[01-01-2026 10:00:00.000] [  pending ] |  |_ under_a_returned_caller()  (called from: a.cpp:3)\n")
        events, run, _ = self.convert_text(text, "returned_caller.trace")
        tid = [e["tid"] for e in events if e["ph"] != "M"][0]
        self.assert_viewer_tree_equals_trace(events, run, tid)
        by_phase = lambda phase: [e["name"] for e in events if e["ph"] == phase]
        self.assertEqual(by_phase("B"), ["main", "under_a_returned_caller()"])
        self.assertEqual(by_phase("E"), ["under_a_returned_caller()"])
        self.assertEqual(by_phase("X"), ["returned()"])
        # without the duration column nothing is known to be pending: every frame ends
        events, run, _ = self.convert_text(support.README_DEMO, "no_durations.trace")
        self.assertEqual(sum(e["ph"] == "B" for e in events), sum(e["ph"] == "E" for e in events))

    def test_durations_of_the_trace_are_kept(self):
        document, _, _ = self.convert(support.sample("caught_exception.trace"))
        run = trace.select_latest_run(support.sample("caught_exception.trace")).run
        completes = [e for e in document["traceEvents"] if e["ph"] == "X"]
        by_start = sorted(completes, key=lambda e: e["ts"])
        lines = [l for l in run.lines if not l.is_event]
        self.assertEqual(len(by_start), len(lines))
        for event, line in zip(by_start, lines):
            self.assertEqual(event["name"], line.name)
            self.assertNotIn("duration_in_trace", event["args"])
            self.assertEqual(perfetto_model.to_ns(event["dur"]), line.duration_ns)

    def test_exception_events_and_marks(self):
        document, summary, _ = self.convert(support.sample("worker_threads.trace"))
        events = document["traceEvents"]
        instants = [e for e in events if e["ph"] == "i"]
        self.assertEqual(len(instants), 2)
        throw = instants[0]
        self.assertEqual(throw["name"], "throw std::runtime_error")
        self.assertEqual(throw["s"], "t")
        self.assertEqual(throw["args"]["type"], "std::runtime_error")
        self.assertEqual(throw["args"]["message"], "worker 2: chunk 3 failed its checksum")
        self.assertEqual(throw["args"]["site"], "/call-stack-logger/tests/tools/samples/worker_threads.cpp:21")
        self.assertEqual(instants[1]["name"], "catch std::runtime_error")
        left = [e for e in events if e.get("args", {}).get("left_by") == "exception"]
        self.assertEqual(sorted(e["name"] for e in left), ["check_chunk(int, int)", "process_chunk(int, int)"])
        names = [e["args"]["name"] for e in events if e["ph"] == "M" and e["name"] == "thread_name"]
        a, b = support.worker_tids("worker_threads.trace")
        self.assertEqual(names, ["main thread (worker_threads.trace)", "thread %d (worker_threads.trace_tid_%d)" % (a, a),
                                 "thread %d (worker_threads.trace_tid_%d)" % (b, b)])
        self.assertEqual(sorted(e["args"]["sort_index"] for e in events if e["name"] == "thread_sort_index"), [0, 1, 2])
        self.assertEqual([e for e in events if e["name"] == "process_name"][0]["args"]["name"], "worker_threads.trace")
        self.assertIn("3 threads", summary)

    def test_adjusted_times_keep_the_trace_values(self):
        document, _, _ = self.convert(support.sample("null_deref.trace"))
        shifted = [e for e in document["traceEvents"] if "ts_in_trace" in e.get("args", {})]
        self.assertTrue(shifted)
        self.assertRegex(shifted[0]["args"]["ts_in_trace"], r"^\d\d-\d\d-\d{4} \d\d:\d\d:\d\d\.\d{3}$")

    def test_children_running_past_a_rounded_parent_end_extend_the_parent(self):
        text = ("[01-01-2026 10:00:00.000] [ 300.000us] main  (called from: s.c:1)\n"
                "[01-01-2026 10:00:00.001] [ 200.000us] |_ child()  (called from: a.cpp:2)\n")
        events, _, _ = self.convert_text(text, "round.trace")
        by_name = dict((e["name"], e) for e in events if e["ph"] == "X")
        parent, child = by_name["main"], by_name["child()"]
        self.assertGreater(parent["ts"] + parent["dur"], child["ts"] + child["dur"])
        self.assertEqual(parent["args"]["duration_in_trace"], "300.000us")
        self.assertNotIn("duration_in_trace", child["args"])
        self.assertNotIn("ts_in_trace", child["args"])  # it starts at its own millisecond

    def test_default_output_path_and_errors(self):
        source = support.write(self.dir, "readme.trace", support.README_UNCAUGHT)
        summary = to_perfetto(source)
        self.assertTrue(os.path.exists(source + ".perfetto.json"))
        self.assertIn(source + ".perfetto.json", summary)
        with self.assertRaisesRegex(trace.TraceError, "no such file"):
            to_perfetto(os.path.join(self.dir, "missing.trace"))
        with self.assertRaisesRegex(trace.TraceError, "holds 7 trace files"):
            to_perfetto(support.SAMPLES)
        only = support.make_tempdir(self)
        support.write(only, "one.trace", support.README_CRASH)
        self.assertIn("one.trace.perfetto.json", to_perfetto(only))

    def test_a_new_export_is_private_like_the_trace(self):
        # the library creates trace files with mode 0600; the export holds the same names and paths
        source = support.write(self.dir, "private.trace", support.README_UNCAUGHT)
        previous = os.umask(0o022)
        try:
            to_perfetto(source)
        finally:
            os.umask(previous)
        self.assertEqual(stat.S_IMODE(os.stat(source + ".perfetto.json").st_mode), 0o600)
        shared = os.path.join(self.dir, "shared.json")
        with open(shared, "w") as handle:
            handle.write("old")
        os.chmod(shared, 0o644)
        to_perfetto(source, shared)  # an existing file keeps its mode, as an existing trace file does
        self.assertEqual(stat.S_IMODE(os.stat(shared).st_mode), 0o644)
        with open(shared, encoding="utf-8") as handle:
            self.assertIn("traceEvents", json.load(handle))

    def test_speed_on_a_long_trace(self):
        path = support.write(self.dir, "big.trace", support.synthetic_loop(100000))
        started = time.process_time()
        summary = to_perfetto(path, os.path.join(self.dir, "big.json"))
        self.assertLess(time.process_time() - started, support.SPEED_LIMIT_SECONDS)
        self.assertIn("calls", summary)

    def test_longjmp_marks(self):
        events, _, _ = self.convert_text(support.README_LONGJMP, "jmp.trace")
        left = sorted(e["name"] for e in events if e.get("args", {}).get("left_by") == "longjmp")
        self.assertEqual(left, ["exc_jump_leaf()", "exc_jump_mid()"])


if __name__ == "__main__":
    unittest.main()
