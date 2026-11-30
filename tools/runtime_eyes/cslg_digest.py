#!/usr/bin/env python3
"""Prints a shortened call tree of a call-stack-logger trace that fits a size limit.

    python3 cslg_digest.py trace.out
    python3 cslg_digest.py trace.out --budget 4000 --depth 3 --focus parse --thread 4243

One tree per thread of the most recent run, main thread first. Adjacent
identical siblings (same name, same call site, identical children; timestamps
and durations ignored) are printed once with `\u00d7N`. Below `--depth` levels a
subtree becomes one line `... (+K calls, D levels deeper)`. `--focus NAME`
keeps the path to every call whose name contains NAME, with those calls'
subtrees, and summarises the rest as `... (+K other calls)`.

Names and call sites are printed in a short form (cslg_names: `std::string`
for the `basic_string` spelling, no default template arguments, call sites
relative to the project's directory); the second line of the output says so,
`--focus` matches both spellings, and `--full-names` prints the trace's own
text.

Never hidden: `[  pending ]` frames, `!!` event lines, frames marked `!_` or
`~_`, and the path from the root to each of them. When the text exceeds
`--budget` characters (default 8000) it is shortened by fixed rules, in this
order, until it fits: the depth goes down one level at a time (not below two
levels under the root until the next two rules have had their turn); then
long runs of siblings keep their first 3 and last 3 (`... (+K sibling
calls)`); then whole subtrees farthest from the protected lines are cut. The
last line says what was hidden.

With `--focus` the order is another one, so that a call the focus asked for is
hidden last. First fewer levels are shown below the matching calls, then
nothing below them. Only then matching calls go, one line at a time, each with
the path that led to nothing else: the ones farthest from the protected lines
first and, of those equally far, the ones in the middle of the run, so that the
first and the last matches stay longest. A summary line that stands for
matching calls says how many (`... (+12 calls, 3 of them matching)`), and the
last line says how many of all matching calls are hidden.

Standard library only; the logic is the function
digest(path, budget, depth, focus, thread, slowest, full_names) -> str.
"""

import argparse
import os
import sys

try:
    from . import cslg_names as names
    from . import cslg_trace as trace
except ImportError:  # run as a plain script, not as part of the package
    sys.dont_write_bytecode = True  # a reader leaves nothing behind, not even Python's cache of these modules
    import cslg_names as names
    import cslg_trace as trace

DEFAULT_BUDGET = 8000
SIBLINGS_KEPT = 3  # at each end of a long run of siblings (second shortening step)
DEPTH_FLOOR = 2  # the depth rule stops here until the sibling and cut rules have run
FIELD_BLANK = " " * 13  # the width of `[   1.234ms] ` for lines without a field
ELLIPSIS = "\u2026"  # the summary marker, an ellipsis character


class Node:
    """A line of the merged tree: `count` identical adjacent siblings folded into one."""

    __slots__ = (
        "line", "children", "count", "total_ns", "all_known", "calls", "depth_below",
        "protected", "focus_hit", "focus_path", "focus_calls", "drop_rank", "dist", "parent", "depth",
    )

    def __init__(self, line):
        self.line = line
        self.children = []
        self.count = 1
        self.total_ns = line.duration_ns or 0
        self.all_known = line.duration_ns is not None
        self.calls = 0
        self.depth_below = 0
        self.protected = line.protected
        self.focus_hit = False
        self.focus_path = False
        self.focus_calls = 0  # calls matching --focus in this subtree, folded repeats counted
        self.drop_rank = 0  # set by _fit_around_the_focus when matching lines have to go
        self.dist = None
        self.parent = None
        self.depth = 0

    @property
    def is_event(self):
        return self.line.is_event


def _structural_keys(lines):
    """Bottom-up: one integer per line, equal for lines with identical subtrees
    (name, call site, how the frame ended, and the children's keys)."""
    keys = {}
    intern = {}
    for line in reversed(lines):  # children come before their parent in reversed pre-order
        child_keys = tuple(keys[id(c)] for c in line.children)
        if line.is_event:
            ident = ("E", line.event, line.type_name, line.message, line.detail)
        else:
            ident = ("C", line.name, line.site, line.status == "pending", line.left_by, child_keys)
        key = intern.get(ident)
        if key is None:
            key = intern[ident] = len(intern)
        keys[id(line)] = key
    return keys


def _fold(lines, keys):
    """Merge adjacent lines with equal keys into Nodes (children from the first)."""
    nodes = []
    for line in lines:
        key = keys[id(line)]
        if nodes and nodes[-1][1] == key:
            node = nodes[-1][0]
            node.count += 1
            if line.duration_ns is None:
                node.all_known = False
            else:
                node.total_ns += line.duration_ns
        else:
            nodes.append((Node(line), key))
    return [node for node, _ in nodes]


def build_tree(run, focus, short):
    """The merged tree of one run, with the per-node facts the renderer needs.

    `--focus` matches a call by the name in the trace and by the short form the
    digest prints (`short`, a cslg_names.Shortener).
    """
    keys = _structural_keys(run.lines)
    roots = _fold(run.roots, keys)
    order = []  # pre-order, for the bottom-up pass afterwards
    stack = list(reversed(roots))
    while stack:
        node = stack.pop()
        order.append(node)
        node.children = _fold(node.line.children, keys)
        for child in node.children:
            child.parent = node
            child.depth = node.depth + 1
        stack.extend(reversed(node.children))
    focus_lower = focus.lower() if focus else None
    hits = {}  # name -> whether it matches the focus
    for node in reversed(order):
        line = node.line
        own = 0 if line.is_event else 1
        node.calls = own * node.count + node.count * sum(c.calls for c in node.children)
        node.depth_below = 1 + max((c.depth_below for c in node.children), default=-1)
        node.protected = line.protected or any(c.protected for c in node.children)
        if focus_lower is not None and not line.is_event:
            hit = hits.get(line.name)
            if hit is None:
                hit = hits[line.name] = (focus_lower in line.name.lower()
                                         or focus_lower in short.name(line.name).lower())
            node.focus_hit = hit
        node.focus_path = node.focus_hit or any(c.focus_path for c in node.children)
        node.focus_calls = node.count * (int(node.focus_hit) + sum(c.focus_calls for c in node.children))
    return roots, order


def _distances(order):
    """Tree distance of every node to the nearest protected line (None if none exist)."""
    if not any(n.line.protected for n in order):
        for node in order:
            node.dist = None
        return
    inf = float("inf")
    for node in reversed(order):
        up = 0 if node.line.protected else inf
        for child in node.children:
            up = min(up, child.dist + 1)
        node.dist = up
    for node in order:  # pre-order: the parent is final before its children
        if node.parent is not None:
            node.dist = min(node.dist, node.parent.dist + 1)


class _Render:
    """Renders the merged trees under the current limits and counts what was hidden."""

    def __init__(self, selection, forest, short, depth_limit, focus, sibling_limit, cuts, inside_limit=None,
                 dropped=0):
        self.selection = selection
        self.forest = forest
        self.short = short
        self.depth_limit = depth_limit
        self.focus = focus
        self.sibling_limit = sibling_limit
        self.cuts = cuts
        self.inside_limit = inside_limit  # with --focus: levels shown below a matching call (None: all)
        self.dropped = dropped  # with --focus: how many matching lines have gone, in the order of drop_rank
        self.too_long = False  # render() stopped early: the text cannot fit
        self.out = []
        self.hidden_depth_calls = 0
        self.hidden_levels = 0
        self.hidden_sibling_calls = 0
        self.hidden_siblings = 0
        self.hidden_focus_calls = 0
        self.hidden_inside_calls = 0
        self.hidden_cut_calls = 0
        self.shown_matching = 0  # calls matching --focus that have a line of their own
        self.folded = 0

    def field_text(self, node, run):
        if not run.has_duration_field:
            return ""
        line = node.line
        return ("[" + line.field + "] ") if line.field is not None else FIELD_BLANK

    def node_text(self, node, run):
        line = node.line
        depth = line.depth  # the trace's own depth: the layout stays as in the file
        indent = "|  " * (depth - 1) if depth > 0 else ""
        if line.is_event:
            glyph = "!! "
        else:
            glyph = ((line.glyph or "|_") + " ") if depth > 0 else ""
        text = self.field_text(node, run) + indent + glyph + self.short.body(line)
        if node.count > 1:
            text += "  \u00d7%d" % node.count
            if node.all_known and not line.is_event:
                text += " (total %s)" % trace.duration_text(node.total_ns).strip("[] ")
            self.folded += (node.count - 1) * (node.calls // node.count)
        return text

    def summary_text(self, depth, run, kind, calls, extra, matching=0):
        indent = "|  " * (depth - 1) if depth > 0 else ""
        field = FIELD_BLANK if run.has_duration_field else ""
        plural = "" if calls == 1 else "s"
        if kind in ("depth", "inside"):
            levels = extra
            text = "+%d call%s, %d level%s deeper" % (calls, plural, levels, "" if levels == 1 else "s")
        elif kind == "siblings":
            text = "+%d sibling call%s" % (calls, plural)
        elif kind == "focus":
            text = "+%d other call%s" % (calls, plural)
        else:
            text = "+%d call%s" % (calls, plural)
        if matching:  # the line stands for calls the focus asked for: it says so
            text += ", %d of them matching" % matching
        return field + indent + ELLIPSIS + " (" + text + ")"

    def visible_items(self, node, inside):
        """The children of `node` as ("node", child) or ("summary", kind, calls,
        extra, depth, matching). `inside` is 0 outside the matching calls of
        `--focus`, and otherwise the number of levels the children lie below the
        nearest matching call."""
        items = []
        plain_run = []  # consecutive unprotected children shown as nodes (for the sibling rule)

        def flush_plain():
            limit = self.sibling_limit
            if limit is not None and len(plain_run) > 2 * limit + 1:
                middle = plain_run[limit:-limit]
                calls = sum(c.calls for c in middle)
                self.hidden_sibling_calls += calls
                self.hidden_siblings += sum(c.count for c in middle)
                items.extend(("node", c) for c in plain_run[:limit])
                items.append(("summary", "siblings", calls, len(middle), line_depth,
                              sum(c.focus_calls for c in middle)))
                items.extend(("node", c) for c in plain_run[-limit:])
            else:
                items.extend(("node", c) for c in plain_run)
            del plain_run[:]

        child_depth = node.depth + 1 if node is not None else 0
        children = node.children if node is not None else self.roots
        # summary lines are laid out at the children's depth in the trace
        line_depth = node.line.depth + 1 if node is not None else (children[0].line.depth if children else 0)
        for child in children:
            if child.protected:
                flush_plain()
                items.append(("node", child))
                continue
            kind = None
            if id(child) in self.cuts or (self.dropped and child.focus_path and child.drop_rank <= self.dropped):
                kind, extra = "cut", 0
                self.hidden_cut_calls += child.calls
            elif self.depth_limit is not None and child_depth > self.depth_limit:
                kind, extra = "depth", child.depth_below + 1
                self.hidden_depth_calls += child.calls
                self.hidden_levels = max(self.hidden_levels, extra)
            elif self.focus and not inside and not child.focus_path:
                kind, extra = "focus", 0
                self.hidden_focus_calls += child.calls
            elif (self.focus and inside and not child.focus_path
                  and self.inside_limit is not None and inside > self.inside_limit):
                kind, extra = "inside", child.depth_below + 1
                self.hidden_inside_calls += child.calls
            if kind is None:
                if self.focus and child.focus_path and self.inside_limit is not None:
                    # a matching call or the way to one, while the output is being
                    # shortened around the focus: the sibling rule passes it by
                    flush_plain()
                    items.append(("node", child))
                else:
                    plain_run.append(child)
                continue
            flush_plain()
            matching = child.focus_calls
            if items and items[-1][0] == "summary" and items[-1][1] == kind:
                _, _, calls, old_extra, _, old_matching = items[-1]
                items[-1] = ("summary", kind, calls + child.calls, max(old_extra, extra), line_depth,
                             old_matching + matching)
            else:
                items.append(("summary", kind, child.calls, extra, line_depth, matching))
        flush_plain()
        return items

    def render(self, room=None):
        """The lines of the trees. With `room`, the rendering stops as soon as
        the lines are longer than that many characters (`too_long`): a caller
        that only asks whether the text fits a budget needs no more."""
        self.out = []
        length = 0
        for run, roots in self.forest:
            if len(self.forest) > 1 or run.thread_id is not None:
                self.out.append(self.selection.label(run) + ":")
            self.roots = roots
            # (item, how many folded repeats of its ancestors it stands for)
            stack = [(item, 0, 1) for item in reversed(self.visible_items(None, 0))]
            while stack:
                item, inside, times = stack.pop()
                if room is not None and length > room:
                    self.too_long = True
                    return self.out
                if item[0] == "summary":
                    _, kind, calls, extra, depth, matching = item
                    self.out.append(self.summary_text(depth, run, kind, calls, extra, matching))
                    length += len(self.out[-1]) + 1
                    continue
                node = item[1]
                self.out.append(self.node_text(node, run))
                length += len(self.out[-1]) + 1
                if node.is_event:
                    continue
                times *= node.count
                if node.focus_hit:
                    self.shown_matching += times
                below = 1 if node.focus_hit else (inside + 1 if inside else 0)
                for child in reversed(self.visible_items(node, below)):
                    stack.append((child, below, times))
        return self.out


def _directory_listing(directory):
    files = trace.find_trace_files(directory)
    if not files:
        return "No call-stack-logger trace files in %s" % directory
    out = ["%s holds %d trace file%s; give one of them:" % (directory, len(files), "" if len(files) == 1 else "s")]
    for main_path, workers in files:
        try:
            main = trace.read_trace_file(main_path)
        except trace.TraceError as error:
            out.append("  %s: %s" % (os.path.basename(main_path), error))
            continue
        runs = len(main.runs)
        text = "  %s (%d run%s, last of %s" % (os.path.basename(main_path), runs, "" if runs == 1 else "s",
                                             main.last_run.start_text)
        if workers:
            text += "; worker files: " + ", ".join(os.path.basename(w) for w in workers)
        out.append(text + ")")
    return "\n".join(out)


def _slowest(runs, selection, count, short):
    rows = []
    for run in runs:
        if not run.has_duration_field:
            continue
        for line in run.lines:
            if line.is_event or line.duration_ns is None:
                continue
            own = line.duration_ns
            partial = False
            for child in line.children:
                if child.is_event:
                    continue
                if child.duration_ns is None:
                    partial = True
                else:
                    own -= child.duration_ns
            rows.append((max(own, 0), partial, line, run))
    rows.sort(key=lambda row: -row[0])
    out = ["Slowest %d call%s by own time (duration minus the durations of the direct children):" % (
        count, "" if count == 1 else "s")]
    if not rows:
        out.append("  no durations in this trace (built without LOG_ELAPSED)")
    for own, partial, line, run in rows[:count]:
        out.append("  own %s%s of %s  %s  (called from: %s)%s" % (
            ">=" if partial else "", trace.duration_text(own).strip("[] "),
            trace.duration_text(line.duration_ns).strip("[] "), short.name(line.name), short.site(line.site),
            "" if len(runs) == 1 else "  [thread %s]" % run.thread_id))
    return out


def digest(path, budget=DEFAULT_BUDGET, depth=None, focus=None, thread=None, slowest=None, full_names=False):
    """The shortened call tree of the most recent run of `path`, within `budget` characters.

    Standard-library type names and call sites are printed in their short form
    (cslg_names); `full_names` prints them as the trace has them.
    """
    if os.path.isdir(path):
        return _directory_listing(path)
    if budget is None:
        budget = DEFAULT_BUDGET
    selection = trace.select_latest_run(path)
    runs = selection.runs
    wanted = thread if thread is not None else selection.asked_for_thread
    if wanted is not None:
        wanted = int(wanted)
        runs = [run for run in runs if run.thread_id == wanted]
        if not runs:
            raise trace.TraceError("no thread %d in this run; threads: %s" % (
                wanted, ", ".join(str(r.thread_id) for r in selection.runs)))
    if not any(run.lines for run in runs):
        return selection.describe() + "\n" + trace.NO_CALL_LINES
    short = names.Shortener(runs, full_names)
    forest = []
    order = []
    for run in runs:
        roots, nodes = build_tree(run, focus, short)
        _distances(nodes)
        forest.append((run, roots))
        order.extend(nodes)
    max_depth = max((node.depth for node in order), default=0)

    header = [selection.describe()]
    notes = "Durations as in the trace, timestamps omitted; \u00d7N = N identical adjacent calls, the first one's duration shown"
    if short.note():
        notes += "; " + short.note()
    header.append(notes)
    if wanted is not None and len(selection.runs) > 1:
        header.append("Thread %d only (the run has %d threads)" % (wanted, len(selection.runs)))
    hits = 0
    if focus:
        hits = sum(root.focus_calls for _, roots in forest for root in roots)
        header.append("Focus on calls whose name contains %r: %d matching call%s" % (
            focus, hits, "" if hits == 1 else "s"))
    tail = _slowest(runs, selection, slowest, short) if slowest else []

    fixed = sum(len(line) + 1 for line in header + tail)

    def attempt(depth_limit, sibling_limit, cuts, inside_limit=None, dropped=0, complete=False):
        """One rendering under the given limits. A text that is longer than the
        budget may be cut off after the point where that is certain, unless the
        caller wants it `complete` because it will be the result."""
        render = _Render(selection, forest, short, depth_limit, focus, sibling_limit, cuts, inside_limit, dropped)
        body = render.render(None if complete else budget - fixed)
        last = _hidden_line(render, depth_limit, max_depth, hits)
        text = "\n".join(header + body + tail + [last])
        return text, render

    text, render = attempt(depth, None, set())
    depth_limit = depth
    if len(text) <= budget:
        return text
    if hits:
        return _fit_around_the_focus(order, attempt, depth, budget)
    # Shortening, in the task's order: the depth goes down one level at a time,
    # then long runs of siblings keep their first and last 3, then whole
    # subtrees farthest from the protected lines are cut. The depth stops at
    # DEPTH_FLOOR levels below the root until the other two rules have had
    # their turn, so that a wide tree keeps its first levels instead of
    # collapsing into a few lines; only when nothing else helps does it go
    # down to the roots alone.
    level = depth if depth is not None else max_depth
    for floor in (DEPTH_FLOOR, 0):
        while len(text) > budget and level > floor:
            level -= 1
            depth_limit = level
            text, render = attempt(depth_limit, None, set())
        if len(text) > budget:
            text, render = attempt(depth_limit, SIBLINGS_KEPT, set())
        if len(text) > budget:
            text = _cut_until_it_fits(order, attempt, depth_limit, budget, text)
        if len(text) <= budget:
            break
    return text


def _cut_until_it_fits(order, attempt, depth_limit, budget, text):
    """Cut the unprotected subtrees farthest from the protected lines, as few as fit."""
    candidates = [n for n in order if not n.protected]
    candidates.sort(key=lambda n: (-(n.dist if n.dist is not None else n.depth), -n.calls))
    low, high = 0, len(candidates)
    best = text
    while low < high:  # the smallest number of cuts that fits; more cuts never lengthen the text
        mid = (low + high) // 2
        cuts = set(id(n) for n in candidates[:mid])
        candidate, _ = attempt(depth_limit, SIBLINGS_KEPT, cuts)
        if len(candidate) <= budget:
            best, high = candidate, mid
        else:
            low = mid + 1
    if len(best) <= budget:
        return best
    everything, _ = attempt(depth_limit, SIBLINGS_KEPT, set(id(n) for n in candidates), complete=True)
    return everything


def _fit_around_the_focus(order, attempt, depth, budget):
    """The shortening when `--focus` found calls: a matching call is hidden last.

    In this order, until the text fits. Fewer and fewer levels are shown below
    the matching calls, down to one. Long runs of siblings below them keep
    their first 3 and last 3. Nothing is shown below them. Then the matching
    calls go, one line at a time, together with the path that led to nothing
    else: the ones farthest from the protected lines first and, of those
    equally far, the ones in the middle of the run first, so that the first
    and the last matches stay longest. A summary line that stands for matching
    calls says how many, and the last line says how many are hidden in all.
    """
    matches = [node for node in order if node.focus_hit]
    deepest = max(node.depth_below for node in matches)
    low, high = 1, deepest - 1
    best = None
    while low <= high:  # the most levels below the matching calls that fit
        middle = (low + high) // 2
        text, _ = attempt(depth, None, set(), middle)
        if len(text) <= budget:
            best, low = text, middle + 1
        else:
            high = middle - 1
    if best is not None:
        return best
    if deepest >= 1:
        text, _ = attempt(depth, SIBLINGS_KEPT, set(), 1)
        if len(text) <= budget:
            return text
    text, _ = attempt(depth, None, set(), 0)
    if len(text) <= budget:
        return text
    candidates = [node for node in matches if not node.protected]
    last = len(candidates) - 1
    place = dict((id(node), index) for index, node in enumerate(candidates))
    candidates.sort(key=lambda node: (-(node.dist or 0), -min(place[id(node)], last - place[id(node)]), place[id(node)]))
    # drop_rank: after how many dropped lines nothing that matches is left in a
    # node's subtree, so that the node goes too (1 for the line that goes
    # first). The renderer then needs one comparison per node, whatever number
    # of lines is tried.
    never = len(candidates) + 1
    for node in order:
        node.drop_rank = never if node.protected else 0
    for rank, node in enumerate(candidates, 1):
        node.drop_rank = rank
    for node in reversed(order):  # children before their parent
        if node.parent is not None and node.drop_rank > node.parent.drop_rank:
            node.parent.drop_rank = node.drop_rank

    low, high = 1, len(candidates)
    best = None
    while low <= high:  # the fewest matching lines dropped that fit
        middle = (low + high) // 2
        text, _ = attempt(depth, None, set(), 0, middle)
        if len(text) <= budget:
            best, high = text, middle - 1
        else:
            low = middle + 1
    if best is not None:
        return best
    return attempt(depth, None, set(), 0, len(candidates), complete=True)[0]


def _hidden_line(render, depth_limit, max_depth, matching=0):
    parts = []
    if render.hidden_depth_calls:
        parts.append("%d call%s below depth %d (%d level%s)" % (
            render.hidden_depth_calls, "" if render.hidden_depth_calls == 1 else "s", depth_limit,
            render.hidden_levels, "" if render.hidden_levels == 1 else "s"))
    if render.hidden_sibling_calls:
        parts.append("%d sibling%s (%d call%s)" % (
            render.hidden_siblings, "" if render.hidden_siblings == 1 else "s",
            render.hidden_sibling_calls, "" if render.hidden_sibling_calls == 1 else "s"))
    if render.hidden_focus_calls:
        parts.append("%d call%s outside the focus" % (
            render.hidden_focus_calls, "" if render.hidden_focus_calls == 1 else "s"))
    if render.hidden_inside_calls:
        parts.append("%d call%s made inside the matching calls" % (
            render.hidden_inside_calls, "" if render.hidden_inside_calls == 1 else "s"))
    if render.hidden_cut_calls:
        parts.append("%d call%s in cut subtrees" % (
            render.hidden_cut_calls, "" if render.hidden_cut_calls == 1 else "s"))
    if render.folded:
        parts.append("%d repeated call%s folded into \u00d7N lines" % (render.folded, "" if render.folded == 1 else "s"))
    if not parts:
        return "Nothing hidden: the whole run is shown (deepest level %d)." % max_depth
    text = "Hidden: " + "; ".join(parts) + "."
    missing = matching - render.shown_matching
    if missing > 0:  # with --focus: say when calls it asked for are among the hidden ones
        text += " Of the %d matching call%s, %d %s hidden; a larger budget or depth shows more." % (
            matching, "" if matching == 1 else "s", missing, "is" if missing == 1 else "are")
    return text


def main(argv=None, prog=None):
    parser = argparse.ArgumentParser(
        prog=prog or os.path.basename(sys.argv[0]),
        description="Print a shortened call tree of the most recent run of a call-stack-logger "
        "trace, one tree per thread (main thread first), within a character budget. Adjacent "
        "identical calls (same name, call site and children) are folded into one line marked \u00d7N. "
        "Frames still [  pending ], exception events (!!), frames an exception or a longjmp left "
        "(!_ / ~_) and the path from the root to each of them are never hidden.",
        epilog="When the output is longer than the budget it is shortened in this order until it "
        "fits: the depth limit goes down one level at a time (not below two levels under the root "
        "until the next two rules have had their turn); long runs of siblings keep their first 3 "
        "and last 3; whole subtrees farthest from the protected lines are cut. With --focus a "
        "matching call is hidden last: first what the matching calls did inside goes, level by "
        "level, then matching calls themselves, the ones farthest from the protected lines and in "
        "the middle of the run first; a summary line that stands for matching calls says how many. "
        "The last line says what was hidden.")
    parser.add_argument("path", help="a trace file (trace.out or a worker file trace.out_tid_<id>); "
                        "for a directory the trace files in it are listed instead")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET, metavar="CHARS",
                        help="the longest output in characters (default %d)" % DEFAULT_BUDGET)
    parser.add_argument("--depth", type=int, default=None, metavar="N",
                        help="show N levels of the tree; deeper subtrees become one line each "
                        "(default: no limit)")
    parser.add_argument("--focus", default=None, metavar="FUNCTION",
                        help="show only the paths to calls whose name contains FUNCTION, with "
                        "those calls' subtrees; under a tight budget these calls are hidden last")
    parser.add_argument("--thread", type=int, default=None, metavar="ID",
                        help="show one thread of the run (the thread ID from the file's header)")
    parser.add_argument("--slowest", type=int, default=None, metavar="N",
                        help="also list the N calls with the largest own time (duration minus the "
                        "durations of the direct children); with tracing on, a parent's duration "
                        "mostly measures the tracer's work on the calls inside it")
    parser.add_argument("--full-names", action="store_true",
                        help="print function names and call sites exactly as in the trace; by default "
                        "standard-library types are written in their short form (std::string, no "
                        "default template arguments) and call sites relative to the project's directory")
    args = parser.parse_args(argv)
    try:
        print(digest(args.path, args.budget, args.depth, args.focus, args.thread, args.slowest,
                     args.full_names))
    except trace.TraceError as error:
        print("cslg_digest: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
