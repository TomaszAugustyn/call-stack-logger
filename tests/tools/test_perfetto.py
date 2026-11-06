"""Tests of cslg_to_perfetto: valid JSON whose nesting matches the trace."""

import json
import os
import unittest

import support
from runtime_eyes import cslg_trace as trace
from runtime_eyes.cslg_to_perfetto import to_perfetto


def call_intervals(events, tid):
    """(name, start, end, index) for every call of one thread, from X and B/E events."""
    intervals = []
    open_frames = []
    for index, event in enumerate(events):
        if event.get("tid") != tid or event["ph"] == "M":
            continue
        if event["ph"] == "X":
            intervals.append((event["name"], event["ts"], event["ts"] + event["dur"], index))
        elif event["ph"] == "B":
            open_frames.append((event["name"], event["ts"], index))
        elif event["ph"] == "E":
            name, start, index_b = open_frames.pop()
            intervals.append((name, start, event["ts"], index))
    return intervals


EPSILON = 1e-6  # microseconds: the floating-point noise of ts + dur


def contains(outer, inner):
    """Half-open slices, as Perfetto nests them: [start, end) contains a slice
    that starts inside it (a zero-length slice at the end is not inside)."""
    _, outer_start, outer_end, outer_index = outer
    _, start, end, index = inner
    if outer_index == index:
        return False
    if outer_start - EPSILON <= start and end <= outer_end + EPSILON:
        if start < outer_end - EPSILON:
            return (outer_start, outer_end) != (start, end) or outer_index > index
        return start == end == outer_start == outer_end and outer_index > index
    return False


def nesting(intervals):
    """[(name, depth)] in start order; depth = number of slices containing the slice."""
    result = []
    for interval in intervals:
        depth = sum(1 for other in intervals if contains(other, interval))
        result.append((interval[0], interval[1], interval[2], depth))
    result.sort(key=lambda item: (item[1], -item[2]))
    return [(name, depth) for name, _, _, depth in result]


def trace_nesting(run):
    return [(line.name, line.depth - run.roots[0].depth) for line in run.lines if not line.is_event]


class PerfettoTest(unittest.TestCase):
    def setUp(self):
        self.dir = support.make_tempdir(self)

    def convert(self, path):
        out = os.path.join(self.dir, os.path.basename(path) + ".json")
        summary = to_perfetto(path, out)
        with open(out, encoding="utf-8") as handle:
            document = json.load(handle)
        return document, summary, out

    def test_nesting_matches_the_trace_for_every_sample(self):
        for name in ("null_deref.trace", "caught_exception.trace", "uncaught_exception.trace",
                     "worker_threads.trace", "exit_from_nested.trace", "two_runs.trace"):
            document, summary, out = self.convert(support.sample(name))
            self.assertIn(out, summary)
            self.assertEqual(document["displayTimeUnit"], "ms")
            events = document["traceEvents"]
            selection = trace.select_latest_run(support.sample(name))
            for run in selection.runs:
                intervals = call_intervals(events, run.thread_id)
                self.assertEqual(nesting(intervals), trace_nesting(run), "%s thread %d" % (name, run.thread_id))
                # siblings never overlap and every child lies inside its parent
                by_start = sorted(intervals, key=lambda i: (i[1], -i[2]))
                for i, (_, s, e, _) in enumerate(by_start):
                    self.assertLessEqual(s, e)
                    for _, s2, e2, _ in by_start[i + 1:]:
                        self.assertTrue(s2 >= e - EPSILON or e2 <= e + EPSILON,
                                        "%s: partial overlap %s" % (name, (s, e, s2, e2)))

    def test_pending_frames_are_begin_end_pairs_ending_at_the_last_timestamp(self):
        document, summary, _ = self.convert(support.sample("null_deref.trace"))
        self.assertIn("5 frames still pending", summary)
        events = document["traceEvents"]
        begins = [e for e in events if e["ph"] == "B"]
        self.assertEqual(len(begins), 5)
        self.assertTrue(all(e["args"]["pending"] is True for e in begins))
        ends = [e for e in events if e["ph"] == "E"]
        self.assertEqual(len(ends), 5)
        last_ts = max(e["ts"] for e in events if e["ph"] != "M")
        self.assertEqual(max(e["ts"] for e in ends), last_ts)
        completes = [e for e in events if e["ph"] == "X"]
        run = trace.select_latest_run(support.sample("null_deref.trace")).run
        self.assertEqual(len(completes), sum(1 for l in run.lines if l.duration_ns is not None))
        for e in completes:
            self.assertIn("caller", e["args"])
            self.assertEqual(e["cat"], "call")
            self.assertEqual(e["pid"], 1)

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
        path = support.write(self.dir, "round.trace", text)
        document, _, _ = self.convert(path)
        by_name = dict((e["name"], e) for e in document["traceEvents"] if e["ph"] == "X")
        parent, child = by_name["main"], by_name["child()"]
        self.assertGreaterEqual(parent["ts"] + parent["dur"], child["ts"] + child["dur"])
        self.assertEqual(parent["args"]["duration_in_trace"], "300.000us")
        self.assertNotIn("duration_in_trace", child["args"])

    def test_default_output_path_and_errors(self):
        source = support.write(self.dir, "readme.trace", support.README_UNCAUGHT)
        summary = to_perfetto(source)
        self.assertTrue(os.path.exists(source + ".perfetto.json"))
        self.assertIn(source + ".perfetto.json", summary)
        with self.assertRaisesRegex(trace.TraceError, "no such file"):
            to_perfetto(os.path.join(self.dir, "missing.trace"))
        with self.assertRaisesRegex(trace.TraceError, "holds 6 trace files"):
            to_perfetto(support.SAMPLES)
        only = support.make_tempdir(self)
        support.write(only, "one.trace", support.README_CRASH)
        self.assertIn("one.trace.perfetto.json", to_perfetto(only))

    def test_readme_examples_convert(self):
        for text in (support.README_CRASH, support.README_EXCEPTIONS, support.README_LONGJMP, support.README_DEMO):
            path = support.write(self.dir, "x.trace", text)
            document, _, _ = self.convert(path)
            run = trace.read_trace_file(path).last_run
            tid = [e["tid"] for e in document["traceEvents"] if e["ph"] in "XB"][0]
            self.assertEqual(nesting(call_intervals(document["traceEvents"], tid)), trace_nesting(run))

    def test_longjmp_marks(self):
        path = support.write(self.dir, "jmp.trace", support.README_LONGJMP)
        document, _, _ = self.convert(path)
        left = sorted(e["name"] for e in document["traceEvents"] if e.get("args", {}).get("left_by") == "longjmp")
        self.assertEqual(left, ["exc_jump_leaf()", "exc_jump_mid()"])


if __name__ == "__main__":
    unittest.main()
