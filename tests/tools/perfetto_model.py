"""A model of how Perfetto's trace processor nests Chrome JSON events on a thread track.

The exporter's tests run their output through this model, because the tree a
viewer draws depends on rules the JSON format does not state. The model was
written from Perfetto's source (main branch, November 2026) and reproduces what
ui.perfetto.dev v59.1 displayed for a real export (see
test_perfetto.ViewerOrderTest.test_the_model_reproduces_what_the_viewer_showed):

- src/trace_processor/sorter/trace_sorter.h, TimestampedEvent::SlowOperatorLess.
  As soon as a JSON trace holds a complete event (ph "X"), events are ordered by
  (timestamp, key, arrival order) with key = INT64_MIN for an end event (E),
  INT64_MAX - dur for a complete event, and INT64_MAX for everything else. At
  equal timestamps the viewer therefore handles end events first, then complete
  events (longest first), then begin (B) and instant (i) events in file order.
- src/trace_processor/importers/common/slice_tracker.cc, StartSlice,
  CompleteSliceBegin and MaybeCloseStack: the stack of open slices of a track.
  A complete slice whose time has passed while slices opened by a begin event
  are still open inside it closes them and counts a `misplaced_end_event`.
- src/trace_processor/importers/json/json_trace_parser.cc: B -> Begin, E -> End
  (matched by name and category), X -> Scoped with its duration, a thread-scoped
  instant -> Scoped with duration 0 on the thread's own track.
- json_trace_tokenizer.cc, CoerceToTs: microseconds * 1000, rounded to integer
  nanoseconds.
"""

PENDING = -1
INT64_MAX = 2 ** 63 - 1
INT64_MIN = -(2 ** 63)


def to_ns(microseconds):
    return int(round(microseconds * 1000.0))


def perfetto_order(index_event):
    """The viewer's order for events of equal timestamp (see the module text)."""
    index, event = index_event
    phase = event["ph"]
    if phase == "E":
        key = INT64_MIN
    elif phase == "X":
        key = INT64_MAX - to_ns(event["dur"])
    else:
        key = INT64_MAX
    return (to_ns(event["ts"]), key, index)


def file_order(index_event):
    """A viewer that keeps the file's order for events of equal timestamp."""
    index, event = index_event
    return (to_ns(event["ts"]), index)


def reversed_file_order(index_event):
    """The opposite tie-break, to show that an export does not depend on any."""
    index, event = index_event
    return (to_ns(event["ts"]), -index)


class Track:
    """The slices of one thread track and the import statistics."""

    def __init__(self):
        self.rows = []  # dicts: name, ts, dur, depth, kind ("call" or "instant")
        self.stack = []  # indexes into rows: the open slices, outermost first
        self.misplaced_end_event = 0
        self.overlapping_complete_event = 0
        self.unmatched_end_event = 0

    def _maybe_close_stack(self, new_ts, new_dur):
        incomplete_descendent = False
        i = len(self.stack) - 1
        while i >= 0:
            row = self.rows[self.stack[i]]
            start_ts, dur = row["ts"], row["dur"]
            end_ts = start_ts + dur
            if dur == PENDING:
                incomplete_descendent = True
            elif incomplete_descendent:
                if new_ts > end_ts:
                    self.misplaced_end_event += 1
                    for _ in range(len(self.stack) - 1 - i):  # the open slices inside it
                        child = self.rows[self.stack.pop()]
                        child["dur"] = end_ts - child["ts"]
                    self.stack.pop()
                    incomplete_descendent = False
            elif end_ts < new_ts or (end_ts == new_ts and not (dur == 0 and new_dur == 0)):
                self.stack.pop()
            elif new_dur != PENDING and new_ts < end_ts and new_ts + new_dur > end_ts:
                self.overlapping_complete_event += 1
                return False
            i -= 1
        return True

    def start(self, name, ts, dur, kind):
        if not self._maybe_close_stack(ts, dur):
            return
        self.rows.append({"name": name, "ts": ts, "dur": dur, "depth": len(self.stack), "kind": kind})
        self.stack.append(len(self.rows) - 1)

    def end(self, name, ts):
        if not self.stack or not self._maybe_close_stack(ts, PENDING) or not self.stack:
            self.unmatched_end_event += 1
            return
        for i in range(len(self.stack) - 1, -1, -1):
            row = self.rows[self.stack[i]]
            if row["dur"] == PENDING and (name is None or row["name"] == name):
                row["dur"] = ts - row["ts"]
                if i == len(self.stack) - 1:
                    self.stack.pop()
                return
        self.unmatched_end_event += 1

    @property
    def problems(self):
        return (self.misplaced_end_event, self.overlapping_complete_event, self.unmatched_end_event,
                sum(1 for row in self.rows if row["dur"] == PENDING))

    def tree(self):
        """[(name, depth)] in the order the slices were opened."""
        return [(row["name"], row["depth"]) for row in self.rows]


def import_thread(events, tid, order=perfetto_order):
    """Nest one thread's events the way the trace processor does."""
    mine = [(i, e) for i, e in enumerate(events) if e.get("tid") == tid and e["ph"] in ("X", "B", "E", "i")]
    mine.sort(key=order)
    track = Track()
    for _, event in mine:
        phase, ts = event["ph"], to_ns(event["ts"])
        if phase == "X":
            track.start(event["name"], ts, to_ns(event["dur"]), "call")
        elif phase == "B":
            track.start(event["name"], ts, PENDING, "call")
        elif phase == "E":
            track.end(event.get("name"), ts)
        else:
            track.start(event["name"], ts, 0, "instant")
    return track
