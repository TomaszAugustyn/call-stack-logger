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

A call that was not the first one its caller made from that line says which
it was, `(called from: file:line, call 4 from this line)`, as the crash tail
does for its frames; a folded line names the calls it stands for (`calls 2 to
4 from this line`). One line in front of the last one explains the note.

Names and call sites are printed in a short form (cslg_names: `std::string`
for the `basic_string` spelling, no default template arguments, call sites
relative to the project's directory); the lines under the first say so,
`--focus` matches both spellings, and `--full-names` prints the trace's own
text.

Never hidden: `[  pending ]` frames, `!!` event lines, frames marked `!_` or
`~_`, and the path from the root to each of them. When the text exceeds
`--budget` characters (default 8000) it is shortened by fixed rules, in this
order, until it fits: the depth goes down one level at a time (not below two
levels under the root until the next two rules have had their turn); then
long runs of siblings keep their first 3 and last 3 (`... (+K sibling
calls)`); then whole subtrees farthest from the protected lines are cut. The
last line says what was hidden. When the protected lines alone are longer than
the budget, the line before it says that nothing more can be hidden, and how
many protected lines the run has.

With `--focus` the order is another one, so that a call the focus asked for is
hidden last. First fewer levels are shown below the matching calls, then
nothing below them. Only then matching calls go, one line at a time, each with
the path that led to nothing else: the ones farthest from the protected lines
first and, of those equally far, the ones in the middle of the run, so that the
first and the last matches stay longest. A summary line that stands for
matching calls says how many (`... (+12 calls, 3 of them matching)`), and the
last line says how many of all matching calls are hidden.

When the focus matches more than one function, the header names them with
their counts. `--focus` can be given several times: the focus is then on the
calls of each of the names, and a name that matches nothing by itself is
named in the header. `--flat` prints the matching calls as a list and no tree: one
line per call in the order of the trace, with its duration, its call site, the
function it was called in and, where a call was not the first from its line,
which one it was. When no path to a matching call fits the budget, the first
matches are listed that way under the tree, so a focus never shows nothing.

`--count OTHER`, with `--flat`, adds to each listed call how many calls whose
name contains OTHER were made inside it, at any depth. In front of the list it
compares the listed calls that one call of their caller made from one line,
and names a group whose counts differ: `3, 3, 3, 0`.

`--compare`, with `--flat`, needs no name: for the listed calls that one call
of their caller made from one line, it names every function that ran a
different number of times inside them, with one count per call, and the
exception events that differ the same way. What differs in the fewest calls
comes first, and of that what did not happen at all in some of them.

`--only N`, with `--focus` and without `--flat`, makes the call that the list
numbers N the focus, and no other: the tree shows the path to that one call
and what it did inside.

`--called-from FILE:LINE` is a focus by call site: the calls made from that
line, whatever they are called. A text without a line number takes the calls
made from a file whose path contains it. Alone it is a focus like `--focus`;
with `--focus` a call has to match both, so `--focus put --called-from
item.cpp:50` leaves the calls of `put` from other places out. Given several
times, it takes the calls made from each of the places.

`--by-line`, with a focus and without `--flat`, prints a table in place of
the tree: what the matching calls called themselves, counted by the source
line each call was made from. With `--only N` it is the table of that one
call, and under it the order of its calls, in which the passes of a loop that
did the same are folded: `34, (69, 77, 40 \u00d73) \u00d75, 85`. Without `--only`
every matching call of a function has one count in each row.

`--frequent N` adds a list of the N functions with the most calls and their
share of the run's calls: what a large trace is made of.

`--brief` leaves out the sentences that explain the form of the output and
are the same for every trace: the notes under the first line, the paragraph
in front of a list, of a comparison and of a table, the note on `call N from
this line`. A reader who makes twenty calls on one trace has read them after
the first. What an output says about the trace stays: which run was read,
what the focus matched, what is hidden, every warning.

Standard library only; the logic is the function
digest(path, budget, depth, focus, thread, slowest, full_names, flat, count, only, called_from,
compare, frequent, by_line, brief) -> str.
"""

import argparse
import os
import re
import sys

try:
    from . import cslg_names as names
    from . import cslg_trace as trace
except ImportError:  # run as a plain script, not as part of the package
    sys.dont_write_bytecode = True  # a reader leaves nothing behind, not even Python's cache of these modules
    import cslg_names as names
    import cslg_trace as trace

DEFAULT_BUDGET = 8000
READ_COST = (40, 4.5)  # seconds for 1000 MB of trace, and memory as a multiple of the trace's size (cslg_trace)
SIBLINGS_KEPT = 3  # at each end of a long run of siblings (second shortening step)
DEPTH_FLOOR = 2  # the depth rule stops here until the sibling and cut rules have run
FUNCTIONS_LISTED = 8  # with --focus: at most this many matching functions are named in the header
NO_MATCH = ("No call matches: no function with this text in its name ran in this run. Check the spelling "
            "against the source, and that the function's code is compiled with the instrumented target.")
NO_SITE_MATCH = ("No call matches: no call of this run was made from a call site with this text. Copy the call site "
                 "from a line of the output, `(called from: file:line)`; a line number has to be the whole number.")
FLAT_LAST = 3  # --flat under a tight budget: the last matches stay, like the last siblings of a long run
FLAT_FALLBACK = 5  # matches listed under the tree when no path to a matching call fits the budget
FLAT_POSITIONS = 2  # --flat: how many of the nearest repeated calls around a match are named
GROUPS_LISTED = 6  # --count: at most this many groups of calls from one line are named when their counts differ
COUNTS_LISTED = 24  # --count: a group's counts are written out up to this many, runs of equal ones as `0 x5`
NUMBERS_LISTED = 12  # --count: a group's numbers in the list are all named up to this many calls
COUNTED_NAMED = 4  # --count: the functions its word matches are named up to this many, when there are several
COMPARED_NAME = 140  # --compare and --by-line: a name longer than this is cut in the middle
RUNS_NOTE = "`0 \u00d75` stands for five calls in a row with the count 0"
COMPARED_LISTED = 12  # --compare: at most this many functions and events are named for one group of calls
ODD_CALLS_NAMED = 3  # --compare, a long group: a row names the calls that differ when they are at most this many
NOTHING_TO_COMPARE = ("None of the listed calls was made from the same line as another by one call of their caller, "
                      "so there is no group to compare. --by-line in place of --flat puts side by side what the calls "
                      "of one function called themselves, wherever the calls were made.")
SETUP_SECTION_ON_SIZE = "When the trace is too large"  # a heading of setup.md, named under --frequent's list
BY_LINE_FUNCTIONS = 4  # --by-line: this many of the functions a focus matches get a table, and more while the budget lasts
BY_LINE_NAMED = 6  # --by-line: the functions left without a table are named up to this many
ORDER_PERIOD = 12  # --by-line: the longest stretch of calls that is looked for as a repeated pass of a loop
ORDER_ROOM = 600  # --by-line: the order of a call's own calls gets at least this many characters
BY_LINE_ODD_NAMED = 6  # --by-line, many calls of a function: a row names the calls that differ when they are at most this many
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


def _structural_keys(lines, only=None):
    """Bottom-up: one integer per line, equal for lines with identical subtrees
    (name, call site, how the frame ended, and the children's keys).

    `only`, the one call that `--only` picks, gets a key of its own. Its
    callers get one with it, since a key holds the keys of the children, so
    neither the call nor the path to it folds into a line with its neighbours.
    """
    keys = {}
    intern = {}
    for line in reversed(lines):  # children come before their parent in reversed pre-order
        child_keys = tuple(keys[id(c)] for c in line.children)
        if line is only:
            ident = ("the one call",)
        elif line.is_event:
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


_LINE_AT_END = re.compile(r":(?:\d+|\?\?\?)$")


def _site_matcher(text, short):
    """The test `--called-from` applies to a call site.

    A text with a line number at its end (`order.cpp:44`, or `44` alone) takes
    the calls whose call site ends with it, so that `:4` is not line 44. A
    text without one (`order.cpp`) takes the calls whose call site's file
    contains it. The site in the trace and the short form the digest prints
    are both tried, and case is ignored, as for `--focus`.
    """
    wanted = text.strip().lower()
    if wanted.isdigit():
        wanted = ":" + wanted
    whole_line = _LINE_AT_END.search(wanted) is not None
    known = {}

    def matches(site):
        if not site:
            return False
        hit = known.get(site)
        if hit is None:
            hit = False
            for form in (site.lower(), short.site(site).lower()):
                if whole_line:
                    hit = hit or form.endswith(wanted)
                else:
                    file, colon, _ = form.rpartition(":")
                    hit = hit or wanted in (file if colon else form)
            known[site] = hit
        return hit

    return matches


def _texts(value):
    """The texts of `--focus` or of `--called-from`, each of which can be
    given several times: a list without empty and repeated entries. One text
    alone, as the functions here took it at first, is a list of one."""
    if not value:
        return []
    if isinstance(value, str):
        value = [value]
    out = []
    for text in value:
        if text and text not in out:
            out.append(text)
    return out


def _focus_matcher(focus, short, called_from=None):
    """The test that `--focus` and `--called-from` apply to a call (a line of
    the trace), or None without either.

    By its name, a call matches by the name in the trace and by the short form
    the digest prints (`short`, a cslg_names.Shortener); each name is tested
    once. By its call site, see _site_matcher. Each of the two can be several
    texts, and then one of them is enough: the calls of this function or of
    that one, from this line or from that one. With names and call sites, a
    call has to pass both tests.
    """
    wanted = [text.lower() for text in _texts(focus)]
    from_sites = [_site_matcher(text, short) for text in _texts(called_from)]
    if not wanted and not from_sites:
        return None
    known = {}

    def matches(line):
        if wanted:
            name = line.name
            hit = known.get(name)
            if hit is None:
                lowered, shortened = name.lower(), short.name(name).lower()
                hit = known[name] = any(text in lowered or text in shortened for text in wanted)
            if not hit:
                return False
        if not from_sites:
            return True
        site = line.site
        for from_site in from_sites:
            if from_site(site):
                return True
        return False

    return matches


def _either(texts):
    """`'a'`, `'a' or 'b'`, `'a', 'b' or 'c'`."""
    quoted = [repr(text) for text in texts]
    if len(quoted) == 1:
        return quoted[0]
    return ", ".join(quoted[:-1]) + " or " + quoted[-1]


def _focus_words(focus, called_from):
    """What the focus takes, for the header: `calls whose name contains 'put'`,
    `calls made from 'item.cpp:50'`, or both; several texts of one kind as
    `'put' or 'take'`."""
    names, sites = _texts(focus), _texts(called_from)
    if names and sites:
        return "calls whose name contains %s and that were made from %s" % (_either(names), _either(sites))
    if sites:
        return "calls made from %s" % _either(sites)
    return "calls whose name contains %s" % _either(names)


def _no_match(focus, called_from, runs, short):
    """The line under a focus that matched nothing: what that means."""
    names, sites = _texts(focus), _texts(called_from)
    if not sites:
        return NO_MATCH if len(names) == 1 else NO_MATCH.replace("this text", "one of these texts")
    if not names:
        return NO_SITE_MATCH if len(sites) == 1 else NO_SITE_MATCH.replace("this text", "one of these texts")
    by_name = _focus_matcher(names, short)
    by_site = _focus_matcher(None, short, sites)
    named = placed = 0
    for run in runs:
        for line in run.lines:
            if not line.is_event:
                named += by_name(line)
                placed += by_site(line)
    return ("No call matches both the name and the call site: %d match%s the name alone, %d the call site alone."
            % (named, "es" if named == 1 else "", placed))


def _texts_without_a_match(focus, called_from, runs, short):
    """With several texts of one kind in a focus: one line for each that
    matches no call by itself.

    A focus on one text that matches nothing says so in place of an answer.
    With two texts, one of them misspelled, the other one still gives a list,
    and a reader who does not see the misspelled one's calls in it concludes
    that the function never ran. So each text is tried alone, and the header
    names the ones without a call.
    """
    out = []
    for texts, by_site in ((_texts(focus), False), (_texts(called_from), True)):
        if len(texts) < 2:
            continue
        without = []
        for text in texts:
            alone = _focus_matcher(None, short, text) if by_site else _focus_matcher(text, short)
            if not any(alone(line) for run in runs for line in run.lines if not line.is_event):
                without.append(text)
        if not without:
            continue
        one = len(without) == 1
        if by_site:
            out.append("Nothing matches %s alone: no call of this run was made from a call site with %s." % (
                _either(without), "this text" if one else "one of these texts"))
        else:
            out.append("Nothing matches %s alone: no function with %s in its name ran in this run. Check %s "
                       "spelling against the source." % (
                           _either(without), "this text" if one else "one of these texts", "its" if one else "their"))
    return out


def build_tree(run, matches, only=None):
    """The merged tree of one run, with the per-node facts the renderer needs.

    `matches` is the test of `--focus` and `--called-from` (_focus_matcher), or
    None. With `only`, a line of the trace, that one call is the focus and no
    other.
    """
    keys = _structural_keys(run.lines, only)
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
    for node in reversed(order):
        line = node.line
        own = 0 if line.is_event else 1
        node.calls = own * node.count + node.count * sum(c.calls for c in node.children)
        node.depth_below = 1 + max((c.depth_below for c in node.children), default=-1)
        node.protected = line.protected or any(c.protected for c in node.children)
        if only is not None:
            node.focus_hit = line is only
        elif matches is not None and not line.is_event:
            node.focus_hit = matches(line)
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
                 dropped=0, counted=None):
        self.selection = selection
        self.forest = forest
        self.short = short
        self.depth_limit = depth_limit
        self.focus = focus  # whether there is a focus, by name or by call site
        self.sibling_limit = sibling_limit
        self.cuts = cuts
        self.inside_limit = inside_limit  # with --focus: levels shown below a matching call (None: all)
        self.dropped = dropped  # with --focus: how many matching lines have gone, in the order of drop_rank
        self.counted = counted if counted is not None else {}  # trace.call_ordinal's memory, shared by all renderings
        self.noted = 0  # lines that say which call from their line they are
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

    def node_text(self, node, run, ordinal=None):
        """The line of `node`. `ordinal` is given when the line has to say
        which call from its line it was (see visible_items)."""
        line = node.line
        depth = line.depth  # the trace's own depth: the layout stays as in the file
        indent = trace.tree_prefix(depth)  # deeper than 256 levels: `(depth N) ` as in the file
        if line.is_event:
            glyph = "!! "
        else:
            glyph = ((line.glyph or "|_") + " ") if depth > 0 else ""
        body = self.short.body(line)
        if ordinal is not None and body.endswith(")"):
            if node.count > 1:  # a fold of calls that follow each other
                body = "%s, calls %d to %d from this line)" % (body[:-1], ordinal, ordinal + node.count - 1)
            else:
                body = "%s, call %d from this line)" % (body[:-1], ordinal)
            self.noted += 1
        text = self.field_text(node, run) + indent + glyph + body
        if node.count > 1:
            text += "  \u00d7%d" % node.count
            if node.all_known and not line.is_event:
                text += " (total %s)" % trace.duration_text(node.total_ns).strip("[] ")
            self.folded += (node.count - 1) * (node.calls // node.count)
        return text

    def summary_text(self, depth, run, kind, calls, extra, matching=0):
        indent = trace.tree_prefix(depth)
        field = FIELD_BLANK if run.has_duration_field else ""
        plural = "" if calls == 1 else "s"
        if kind in ("depth", "inside"):
            levels = extra
            text = "+%d call%s, %d level%s deeper" % (calls, plural, levels, "" if levels == 1 else "s")
        elif kind == "siblings":  # `extra` siblings, `calls` calls with all that they called
            text = "+%d sibling%s, %d call%s" % (extra, "" if extra == 1 else "s", calls, plural)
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
                items.append(("summary", "siblings", calls, sum(c.count for c in middle), line_depth,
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
        if node is not None:
            # Which call from its line a shown call was, when it was not the
            # first: the item carries the number, and node_text prints it. The
            # rule is the one of the crash tail and of the flat list, so that a
            # line without the note is a first call in all three. Counting the
            # lines above does not replace it: calls from the same line can be
            # folded into one line, stand behind a summary line, or lie a screen
            # apart with their subtrees between them.
            for index, item in enumerate(items):
                if item[0] != "node" or item[1].is_event:
                    continue
                ordinal = trace.call_ordinal(item[1].line, self.counted)
                if ordinal is not None and ordinal > 1:
                    items[index] = ("node", item[1], ordinal)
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
                self.out.append(self.node_text(node, run, item[2] if len(item) > 2 else None))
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


def _frequent(runs, count, short, brief=False):
    """`--frequent N`: the functions with the most calls, and their share.

    A trace is large because of a few small functions, most of the time, and
    which ones differs from project to project. The list names them for the
    trace at hand, so that a reader can decide what to leave out of the
    tracing (the setup text says how).
    """
    totals = {}
    calls = 0
    for run in runs:
        for line in run.lines:
            if not line.is_event:
                calls += 1
                totals[line.name] = totals.get(line.name, 0) + 1
    ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0]))[:max(count, 0)]
    if not ranked:
        return []
    listed = sum(number for _, number in ranked)
    if len(ranked) == len(totals):
        first = "The functions of this run by their number of calls (%s in all):" % _plural(calls, "call")
    else:
        first = "The %d most frequent of the %d functions of this run make %.1f %% of its %d calls:" % (
            len(ranked), len(totals), 100.0 * listed / calls, calls)
    width = len(str(ranked[0][1]))
    out = [first]
    for name, number in ranked:
        out.append("  %*d  %5.1f %%  %s" % (width, number, 100.0 * number / calls, short.name(name)))
    if not brief:
        out.append("For a smaller trace, such functions can be left out of the tracing: the setup text says how, "
                   "under \"%s\"." % SETUP_SECTION_ON_SIZE)
    return out


def _bare(name):
    """A function's name without its parameter list: `A::f(int) const` -> `A::f`."""
    end = name.rfind(")")
    if end < 0:
        return name
    depth = 0
    for at in range(end, -1, -1):
        if name[at] == ")":
            depth += 1
        elif name[at] == "(":
            depth -= 1
            if depth == 0:
                return name[:at] if at > 0 else name
    return name


def _focus_header(words, hits, runs, matches, short, nothing):
    """The header's lines on what the focus matched: how many calls and, when
    more than one function matched, which functions, the most frequent first.
    `words` says what the focus takes (_focus_words), `nothing` what no match
    means (_no_match)."""
    first = "Focus on %s: %d matching call%s" % (words, hits, "" if hits == 1 else "s")
    if not hits:
        return [first, nothing]
    counts = {}
    for run in runs:
        for line in run.lines:
            if not line.is_event and matches(line):
                name = short.name(line.name)
                counts[name] = counts.get(name, 0) + 1
    if len(counts) < 2:
        return [first]
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    width = len(str(ranked[0][1]))
    out = [first + " of %d functions:" % len(ranked)]
    for name, count in ranked[:FUNCTIONS_LISTED]:
        out.append("  %*d  %s" % (width, count, name))
    rest = ranked[FUNCTIONS_LISTED:]
    if rest:
        calls = sum(count for _, count in rest)
        out.append("  %s and %d more function%s (%d call%s); a narrower focus lists them" % (
            ELLIPSIS, len(rest), "" if len(rest) == 1 else "s", calls, "" if calls == 1 else "s"))
    return out


def _calls_inside(runs, counts):
    """For every call of `runs`, how many calls that `counts` matches (a test
    of a call, as _focus_matcher gives it) were made inside it, at any depth:
    {id(line): number}, and the number of such calls in all."""
    inside = {}
    total = 0
    for run in runs:
        for line in reversed(run.lines):  # a call's children come before it in reversed pre-order
            below = 0
            for child in line.children:
                if not child.is_event:
                    below += inside[id(child)] + (1 if counts(child) else 0)
            inside[id(line)] = below
            if not line.is_event and counts(line):
                total += 1
    return inside, total


def _counts_text(counts):
    """`3, 3, 3, 0`; four or more equal counts in a row as `0 \u00d75`; cut after COUNTS_LISTED parts."""
    parts = []
    at = 0
    while at < len(counts):
        end = at
        while end + 1 < len(counts) and counts[end + 1] == counts[at]:
            end += 1
        length = end - at + 1
        if length >= 4:
            parts.append("%d \u00d7%d" % (counts[at], length))
        else:
            parts.extend(str(counts[at]) for _ in range(length))
        at = end + 1
    if len(parts) > COUNTS_LISTED:
        parts = parts[:COUNTS_LISTED] + [ELLIPSIS]
    return ", ".join(parts)


def _differing_counts(runs, matches, short, inside, brief=False):
    """With `--count`: the lines of the answer the option is for.

    The listed calls that one call of their caller made from one line are the
    passes of a loop, most of the time. Where their counts differ, one pass
    did something the others did not: `3, 3, 3, 0`. Such groups are named
    here, in front of the list, so that they are not lost among the listed
    calls of other places, which can be many. Each group comes with the
    numbers its calls have in the list, since the list may be cut in the
    middle and `--only` takes such a number.
    """
    groups = {}
    order = []
    number = 0
    for run in runs:
        for line in run.lines:
            if line.is_event or not matches(line):
                continue
            number += 1  # as _flat_entries numbers the calls
            if line.parent is None or line.site_line is None:
                continue
            key = (id(line.parent), line.name, line.site)
            if key not in groups:
                groups[key] = (line, [], [])
                order.append(key)
            groups[key][1].append(inside[id(line)])
            groups[key][2].append(number)
    repeated = [groups[key] for key in order if len(groups[key][1]) > 1]
    if not repeated:
        return ["None of the listed calls was made from the same line as another by one call of their caller, so "
                "there is no group to compare: read the column."]
    differing = [group for group in repeated if len(set(group[1])) > 1]
    if not differing:
        return ["Where one call of a caller made several of the listed calls from one line, they all have the "
                "same count."]
    out = ["Calls from one line whose counts differ:" if brief else
           "Listed calls that one call of their caller made from one line, where the counts differ, in the order "
           "of the calls:"]
    for line, counts, numbers in differing[:GROUPS_LISTED]:
        out.append("  %s  in %s: %s" % (short.body(line), _bare(short.name(line.parent.name)), _counts_text(counts)))
        if len(numbers) <= NUMBERS_LISTED:
            out.append("    their numbers in the list: " + ", ".join(str(n) for n in numbers))
        else:  # a long loop: the calls that stand out, by the count most of the others have
            usual = max(set(counts), key=lambda count: (counts.count(count), -count))
            odd = [n for n, count in zip(numbers, counts) if count != usual]
            out.append("    the numbers in the list of the calls whose count is not %d: %s%s" % (
                usual, ", ".join(str(n) for n in odd[:NUMBERS_LISTED]),
                ", " + ELLIPSIS if len(odd) > NUMBERS_LISTED else ""))
    rest = len(differing) - GROUPS_LISTED
    if rest > 0:
        out.append("  %s and %s" % (ELLIPSIS, _plural(rest, "more such group")))
    if not brief and any("\u00d7" in line for line in out[1:]):
        out[0] = out[0][:-1] + " (%s):" % RUNS_NOTE
    return out


def _made_inside(line):
    """What happened inside one call, at any depth: {key: how often}, and for
    every key the level below the call at which it first stands, with its place
    in the order of first appearance. A key is a function's name, or for an
    exception event the tuple ("!!", kind, type)."""
    counts = {}
    first = {}
    stack = [(child, 1) for child in reversed(line.children)]
    while stack:
        call, level = stack.pop()
        key = ("!!", call.event, call.type_name) if call.is_event else call.name
        counts[key] = counts.get(key, 0) + 1
        seen = first.get(key)
        if seen is None:
            first[key] = (level, len(first))
        elif level < seen[0]:
            first[key] = (level, seen[1])
        stack.extend((child, level + 1) for child in reversed(call.children))
    return counts, first


def _differing_rows(calls):
    """For the calls of one group: what happened a different number of times
    inside them, as (key, counts) with one count per call. First what differs
    in the fewest calls, measured against the count most of the calls have. Of
    those, first what did not happen at all in some of the calls: a call that
    is there in one pass and missing in another is a branch the code took or
    did not take, where `14, 14, 14, 11` is the same work on less input. Then
    what stands closest to the calls themselves, then the order of the trace.
    A function that every pass calls as often as it has input to read differs
    in all of them and comes last."""
    inside = [_made_inside(call) for call in calls]
    places = {}
    for _, first in inside:
        for key, (level, _) in first.items():
            place = places.get(key)
            if place is None:
                places[key] = [level, len(places)]
            elif level < place[0]:
                place[0] = level
    rows = []
    for key, (level, seen) in places.items():
        counts = [made.get(key, 0) for made, _ in inside]
        if len(set(counts)) == 1:
            continue
        usual = _usual(counts)
        odd = sum(1 for count in counts if count != usual)
        rows.append((odd, 0 if 0 in counts else 1, level, seen, key, counts))
    rows.sort(key=lambda row: row[:4])
    return [(key, counts) for _, _, _, _, key, counts in rows]


def _usual(counts):
    """The count most of them have; of two equally frequent ones the smaller."""
    return max(set(counts), key=lambda count: (counts.count(count), -count))


def _compared(runs, matches, short, brief=False):
    """With `--compare`: the lines in front of the list.

    The listed calls that one call of their caller made from one line are the
    passes of a loop, most of the time. `--count` compares them by one
    function, which the reader has to name; a reader who does not know yet
    what the odd pass did differently has nothing to name. Here every function
    that ran inside the calls of such a group is counted, and the ones whose
    counts differ are named with one count per call. Exception events are
    counted the same way, by their kind and type.
    """
    groups = {}
    order = []
    number = 0
    for run in runs:
        for line in run.lines:
            if line.is_event or not matches(line):
                continue
            number += 1  # as _flat_entries numbers the calls
            if line.parent is None or line.site_line is None:
                continue
            key = (id(line.parent), line.name, line.site)
            if key not in groups:
                groups[key] = ([], [])
                order.append(key)
            groups[key][0].append(line)
            groups[key][1].append(number)
    repeated = [groups[key] for key in order if len(groups[key][0]) > 1]
    if not repeated:
        return [NOTHING_TO_COMPARE]
    blocks = []
    alike = 0
    for calls, numbers in repeated:
        rows = _differing_rows(calls)
        if not rows:
            alike += 1
            continue
        if len(blocks) >= GROUPS_LISTED:
            blocks.append(None)
            continue
        long_group = len(calls) > NUMBERS_LISTED
        if long_group:
            where = "%d calls, numbers %d to %d of the list" % (len(calls), numbers[0], numbers[-1])
        else:
            where = "calls %s of the list" % ", ".join(str(n) for n in numbers)
        block = ["  %s  in %s, %s:" % (short.body(calls[0]), _bare(short.name(calls[0].parent.name)), where)]
        for key, counts in rows[:COMPARED_LISTED]:
            if isinstance(key, tuple):
                name = "!! " + key[1] + (" " + short.name(key[2]) if key[2] else "")
            else:
                name = short.name(key)
            text = "    %s: %s" % (_cut_name(name), _counts_text(counts))
            if long_group:
                usual = _usual(counts)
                odd = [n for n, count in zip(numbers, counts) if count != usual]
                if len(odd) <= ODD_CALLS_NAMED:
                    text += "  (call%s %s of the list)" % ("" if len(odd) == 1 else "s", ", ".join(str(n) for n in odd))
            block.append(text)
        rest = len(rows) - COMPARED_LISTED
        if rest > 0:
            block.append("    %s and %d more that differ, in more of the calls or further down" % (ELLIPSIS, rest))
        blocks.append(block)
    if not blocks:
        return ["Compared: where one call of a caller made several of the listed calls from one line, the same "
                "functions ran the same number of times inside each of them."]
    out = ["Compared, group by group:" if brief else
           "Compared: the listed calls that one call of their caller made from one line, group by group. Under each "
           "group stands what happened a different number of times inside its calls, at any depth: a function that "
           "ran, or an exception event (`!!`), with one count per call in the order of the calls. What differs in "
           "the fewest calls comes first, and of that what did not happen at all in some of them."]
    for block in blocks:
        if block is not None:
            out.extend(block)
    if not brief and any("\u00d7" in line for line in out[1:]):
        out[0] += " " + RUNS_NOTE + "."
    rest = sum(1 for block in blocks if block is None)
    if rest:
        out.append("  %s and %s whose calls differ" % (ELLIPSIS, _plural(rest, "more such group")))
    if alike:
        out.append("  In %s the calls did the same inside." % _plural(alike, "other such group"))
    return out


def _cut_name(name):
    """A name of at most COMPARED_NAME characters: a longer one loses its
    middle. A template's name can fill three lines and hide the rows around
    it."""
    if len(name) <= COMPARED_NAME:
        return name
    return name[:80] + ELLIPSIS + name[-(COMPARED_NAME - 81):]


def _fold_repeats(tokens):
    """The order of a call's own calls in a short form, as [(text, calls)].

    `tokens` names the place of each call, in the order of the calls. The same
    place several times in a row becomes `40 \u00d73`. Then a stretch of up
    to ORDER_PERIOD such parts that repeats becomes `(69, 77, 40 \u00d73) \u00d75`:
    the passes of a loop that did the same (_fold_stretches). A pass that did
    something else stands on its own, which is what a reader looks for.
    """
    runs = []
    for token in tokens:
        if runs and runs[-1][0] == token:
            runs[-1][1] += 1
        else:
            runs.append([token, 1])
    return _fold_stretches([(token if times == 1 else "%s \u00d7%d" % (token, times), times) for token, times in runs])


def _fold_stretches(parts):
    """`parts`, as [(text, calls)], with every stretch of parts that repeats
    folded into one part, `(a, b) \u00d75`. At each position the repeat that
    covers the most parts is taken, and of two that cover the same, the
    shorter stretch. A stretch is folded in itself first, and the whole is
    folded again until nothing changes, so that a loop inside a loop shows as
    `(x, (a, b) \u00d73) \u00d74`.
    """
    while True:
        out = []
        at = 0
        count = len(parts)
        while at < count:
            best_period, best_times = 1, 1
            for period in range(1, min(ORDER_PERIOD, (count - at) // 2) + 1):
                end = at + period
                while end < count and parts[end][0] == parts[end - period][0]:
                    end += 1
                times = (end - at) // period
                if times > 1 and period * times > best_period * best_times:
                    best_period, best_times = period, times
            if best_times == 1:
                out.append(parts[at])
            else:
                stretch = _fold_stretches(parts[at:at + best_period]) if best_period > 2 else parts[at:at + best_period]
                out.append(("(%s) \u00d7%d" % (", ".join(part for part, _ in stretch), best_times),
                            best_times * sum(calls for _, calls in stretch)))
            at += best_period * best_times
        if len(out) == len(parts):
            return out
        parts = out


def _order_text(tokens, room):
    """`34, 40 \u00d73, (69, 77) \u00d75, 85` within `room` characters. A longer
    order keeps its start and its end, where a call began and where it left,
    and says how many calls lie between."""
    parts = _fold_repeats(tokens)
    text = ", ".join(part for part, _ in parts)
    if len(text) <= room or len(parts) < 4:
        return text
    head = []
    used = 0
    for part, _ in parts[:-1]:
        if used + len(part) + 2 > room * 2 // 3:
            break
        head.append(part)
        used += len(part) + 2
    head = head or [parts[0][0]]
    tail = []
    used = 0
    for part, _ in reversed(parts[len(head):]):
        if used + len(part) + 2 > room // 4:
            break
        tail.append(part)
        used += len(part) + 2
    tail.reverse()
    between = sum(calls for _, calls in parts[len(head):len(parts) - len(tail)])
    if not between:
        return text
    return ", ".join(head + ["%s (+%s)" % (ELLIPSIS, _plural(between, "call"))] + tail)


def _own_calls(call, short):
    """What `call` did itself, in order: one (key, what) per line below it,
    a call or an exception event. The key says where it was made from:

    (0, file, line)  a call site with a line number
    (1, "", 0)       no line number in the trace
    (2, "", 0)       the call site of `call` itself

    The third kind is a call that the trace places on the line `call` was
    made from. Either the function's own code lies on that line (a function
    template that calls its next instantiation), or the compiler built the
    called function into this one, as it does with an always-inline function
    in every build and with small functions in an optimized one: the hook of
    such a function reports the place its host was called from.
    """
    made = []
    for child in call.children:
        if child.is_event:
            what = "!! " + child.event + (" " + short.name(child.type_name) if child.type_name else "")
        else:
            what = short.name(child.name)
        site = child.site
        if not site:
            key = (1, "", 0)
        elif site == call.site:
            key = (2, "", 0)
        elif child.site_line is None:
            key = (1, "", 0)
        else:
            key = (0, short.site(child.site_file), child.site_line)
        made.append((key, what))
    return made


def _place_text(key):
    kind, file, line = key
    if kind == 0:
        return "%s:%d" % (file, line)
    return "?" if kind == 1 else "*"


def _by_line_block(title, calls, short, room, numbers=None):
    """The table of one function for `--by-line`: the lines of the block, and
    what the notes in front of the tables have to explain: 1 for the mark `?`,
    2 for the mark `*`, "order" for an order with a fold in it, "counts" for
    rows with one count per call.

    One call: a row per place and called function with the number of calls,
    then the order the calls were made in. Several calls: a row has one count
    per call, as `--count` writes them, and no order, since each call has its
    own. With more than NUMBERS_LISTED calls, a row whose count differs from
    the usual one in a few calls names them by their `numbers` in the list,
    which is what `--only` takes: `0 \u00d719, 1, 0 \u00d74, 1` alone would
    leave the reader counting.
    """
    made = [_own_calls(call, short) for call in calls]
    tallies = []  # per call: {(key, what): how often}
    rows = {}
    for own in made:
        tally = {}
        for entry in own:
            tally[entry] = tally.get(entry, 0) + 1
            rows[entry] = rows.get(entry, 0) + 1
        tallies.append(tally)
    marks = set(key[0] for key, _ in rows if key[0])
    if not rows:
        if len(calls) == 1:
            return [title + " made no traced call itself."], marks
        return [title + ": none of them made a traced call itself."], marks
    files = {}
    for key, _ in rows:
        if key[0] == 0:
            files[key[1]] = files.get(key[1], 0) + 1
    main_file = max(files, key=lambda file: files[file]) if files else None
    ordered = sorted(rows, key=lambda entry: (entry[0][0], entry[0][1] != main_file, entry[0][1], entry[0][2]))
    width = max(len(_place_text(key)) for key, _ in ordered)
    out = []
    if len(calls) == 1:
        made_calls = sum(1 for child in calls[0].children if not child.is_event)
        events = len(calls[0].children) - made_calls
        out.append("%s made %s itself%s, by source line:" % (
            title, _plural(made_calls, "call") if made_calls else "no call",
            " and holds %s" % _plural(events, "exception event") if events else ""))
        count_width = len(str(max(rows.values())))
        for entry in ordered:
            out.append("  %-*s  %*d  %s" % (width, _place_text(entry[0]), count_width, rows[entry], _cut_name(entry[1])))
        tokens = []
        for key, _ in made[0]:
            if key[0] == 0:
                tokens.append(str(key[2]) if key[1] == main_file else "%s:%d" % (os.path.basename(key[1]), key[2]))
            else:
                tokens.append(_place_text(key))
        if len(tokens) > 1:
            lead = "In the order they were made"
            if main_file is not None:
                lead += ", by line of %s" % main_file
            order = _order_text(tokens, room)
            if "\u00d7" in order:
                marks.add("order")
            out.append("%s: %s" % (lead, order))
        call = calls[0]
        if call.pending:  # the order then ends where the process did
            out.append("That call had not returned when the process ended: the last entry is the last call it made.")
        elif call.left_by is not None:
            out.append("That call was left by %s: the last entry is the last thing recorded in it." % (
                "an exception" if call.left_by == "exception" else "a longjmp"))
        return out, marks
    marks.add("counts")
    out.append("%s. What they called themselves, by source line, one count per call:" % title)
    for entry in ordered:
        counts = [tally.get(entry, 0) for tally in tallies]
        text = "  %-*s  %s: %s" % (width, _place_text(entry[0]), _cut_name(entry[1]), _counts_text(counts))
        if numbers is not None and len(calls) > NUMBERS_LISTED:
            usual = _usual(counts)
            odd = [number for number, count in zip(numbers, counts) if count != usual]
            if 0 < len(odd) <= BY_LINE_ODD_NAMED:
                text += "  (call%s %s of the list)" % ("" if len(odd) == 1 else "s", ", ".join(str(n) for n in odd))
        out.append(text)
    return out, marks


def _by_line_notes(marks):
    """The sentences in front of the tables of `--by-line`: what is counted,
    and the notation that the tables at hand use (see _by_line_block)."""
    notes = ["Counted is what a call did itself, not what the calls it made did, and only traced calls: a line of "
             "the source that calls nothing but the standard library has no row."]
    if "counts" in marks:
        notes.append("A row with several counts has one for each call of the function, in the order of the list "
                     "(`1 \u00d75`: five calls in a row with the count 1); --only N shows one of the calls with the "
                     "order of what it called.")
    if "order" in marks:
        notes.append("In an order, `40 \u00d73` is three calls in a row from line 40, and `(69, 77) \u00d75` five "
                     "passes that called from line 69 and then from line 77.")
    if 2 in marks:
        notes.append("`*`: the trace places the call on the line the listed call itself was made from. Either the "
                     "function's own code is on that line, or the compiler built the called function into this one "
                     "(an always-inline function, an optimized build) and its own line is not recorded.")
    if 1 in marks:
        notes.append("`?`: the trace has no line number for the call.")
    return notes


def _by_line(header, tail, runs, matches, short, budget, the_one=None, brief=False):
    """`--by-line`: for the calls a focus matches, what each called itself,
    counted by the source line the calls were made from.

    The tree shows the same calls one line each, with everything they did
    inside: a call that ran a loop of 500 passes fills a screen before the
    reader sees how the loop went. Here one call is a table of a few rows, a
    row per line of its function that made a call, and one line with the order
    of the calls, in which the passes that did the same are folded. That is
    the path the call took through its function, read next to the source.
    Without `--only` every matching call of a function has a column in that
    function's table, so the call that took another path shows as the count
    that differs.
    """
    out = list(header)
    if the_one is not None:
        groups = [("It", [the_one], None)]
    else:
        found = {}
        names = []
        number = 0
        for run in runs:
            for line in run.lines:
                if line.is_event or not matches(line):
                    continue
                number += 1  # as _flat_entries numbers the calls
                if line.name not in found:
                    found[line.name] = ([], [])
                    names.append(line.name)
                found[line.name][0].append(line)
                found[line.name][1].append(number)
        if not names:
            return "\n".join(out + tail)
        groups = []
        for name in names:
            calls, numbers = found[name]
            if len(calls) == 1:
                where = "call %d of the list" % numbers[0] if number > 1 else "the one matching call"
            elif numbers[-1] - numbers[0] + 1 == len(calls):
                where = "calls %d to %d of the list" % (numbers[0], numbers[-1])
            elif len(calls) <= NUMBERS_LISTED:
                where = "calls %s of the list" % ", ".join(str(n) for n in numbers)
            else:
                where = "%d calls between numbers %d and %d of the list" % (len(calls), numbers[0], numbers[-1])
            title = "%s, %s" % (_cut_name(short.name(name)), where)
            groups.append((title + "," if len(calls) == 1 else title, calls, numbers))
    blocks = []
    marks = set()
    # the notes are known only after the tables: room is kept for all of them
    used = sum(len(line) + 1 for line in out + tail + _by_line_notes({1, 2, "order", "counts"}))
    tables = 0
    for title, calls, numbers in groups:
        block, block_marks = _by_line_block(title, calls, short, max(ORDER_ROOM, budget - used - 100), numbers)
        size = sum(len(line) + 1 for line in block)
        if tables >= BY_LINE_FUNCTIONS and used + size > budget:
            break  # the first BY_LINE_FUNCTIONS always, then as many as the budget has room for
        tables += 1
        used += size
        blocks.extend(block)
        marks |= block_marks
    more = len(groups) - tables
    if not brief:
        out.append(" ".join(_by_line_notes(marks)))
    out.extend(blocks)
    if more:  # only without `only`, so `names` is there
        left = [_cut_name(_bare(short.name(name))) for name in names[tables:tables + BY_LINE_NAMED]]
        out.append("%s and %s that the focus matches, without a table: %s%s. A larger budget or a narrower focus "
                   "shows %s." % (ELLIPSIS, _plural(more, "more function"), ", ".join(left),
                                  ", " + ELLIPSIS if more > len(left) else "", "it" if more == 1 else "them"))
    text = "\n".join(out + tail)
    if len(text) > budget:
        text += "\nLonger than the budget of %d characters: a table is not cut." % budget
    return text


def _flat_entries(runs, matches, short, hits, inside=None):
    """The matching calls in the order of the trace, as (run, text): one line
    per call with its number, its duration and mark, the call with its call
    site, and where it was made.

    Where: the function the call was made in, and which call from its line
    that function was when it was not the first. The same for the nearest
    such functions further out, FLAT_POSITIONS in all. That tells the matches
    of one loop pass from those of the next.

    With `inside` (_calls_inside), a column after the duration says how many
    of the counted calls were made inside each listed call.
    """
    counted = {}
    width = len(str(hits))
    inside_width = 0
    if inside is not None:
        inside_width = len(str(max((inside[id(line)] for run in runs for line in run.lines
                                    if not line.is_event and matches(line)), default=0)))
    number = 0
    for run in runs:
        for line in run.lines:
            if line.is_event or not matches(line):
                continue
            number += 1
            text = short.body(line)
            own = trace.call_ordinal(line, counted)
            if own is not None and own > 1 and text.endswith(")"):
                text = "%s, call %d from this line)" % (text[:-1], own)
            field = ("[" + line.field + "] ") if line.field is not None else ""
            if inside is not None:
                field += "%*d inside  " % (inside_width, inside[id(line)])
            glyph = (line.glyph + " ") if line.glyph in ("!_", "~_") else ""
            text = "%*d. %s%s%s" % (width, number, field, glyph, text)
            parent = line.parent
            if parent is not None:
                text += "  in " + _bare(short.name(parent.name))
                outer, named = parent, 0
                while outer is not None and named < FLAT_POSITIONS:
                    ordinal = trace.call_ordinal(outer, counted)
                    if ordinal is not None and ordinal > 1:
                        if outer is not parent:
                            text += ", under " + _bare(short.name(outer.name))
                        text += " (call %d from %s)" % (ordinal, short.site(outer.site))
                        named += 1
                    outer = outer.parent
            yield run, text


def _with_labels(entries, selection, several):
    """The lines of `entries`, with a thread's label in front of its first line."""
    out = []
    current = None
    for run, text in entries:
        if several and run is not current:
            out.append(selection.label(run) + ":")
            current = run
        out.append("  " + text)
    return out


def _flat(header, tail, runs, selection, matches, short, hits, budget, count=None, compare=False, brief=False):
    """`--flat`: the matching calls as a list instead of a tree.

    Under a tight budget the first calls and the last FLAT_LAST stay, and one
    line counts the ones between. With `count`, a part of a function's name,
    every listed call says how many calls of such functions were made inside
    it: the way to see that one item of many did something the others did
    not, without opening each of them. With `compare`, the lines in front of
    the list do that for every function at once (_compared).
    """
    several = len(runs) > 1
    out = list(header)
    if not hits:
        return "\n".join(out + tail)
    inside = None
    if count:
        counts = _focus_matcher(count, short)
        inside, total = _calls_inside(runs, counts)
        counted = {}
        for run in runs:
            for line in run.lines:
                if not line.is_event and counts(line):
                    counted[line.name] = counted.get(line.name, 0) + 1
        if total:
            which = ""
            if len(counted) > 1:  # a word that counts two functions together gives numbers that fit neither
                ranked = sorted(counted.items(), key=lambda item: (-item[1], item[0]))
                which = ": " + ", ".join("%d %s" % (number, short.name(name)) for name, number in ranked[:COUNTED_NAMED])
                if len(ranked) > COUNTED_NAMED:
                    which += ", " + ELLIPSIS
            if brief:
                out.append("The run has %s whose name contains %r, of %s%s." % (
                    _plural(total, "call"), count, _plural(len(counted), "function"), which))
            else:
                out.append("`N inside`: how many calls whose name contains %r the listed call made inside it, at "
                           "any depth. The run has %s of %s%s." % (count, _plural(total, "such call"),
                                                                   _plural(len(counted), "function"), which))
            out.extend(_differing_counts(runs, matches, short, inside, brief))
        elif brief:
            out.append("No call whose name contains %r ran in this run: check the spelling against the source."
                       % count)
        else:
            out.append("`N inside`: how many calls whose name contains %r the listed call made inside it, at any "
                       "depth. No such call ran in this run: check the spelling against the source." % count)
    if compare:
        out.extend(_compared(runs, matches, short, brief))
    if not brief:
        out.append("The matching calls in the order they were made, one line each: number, duration, the call "
                   "with its call site, then `in` the function it was made in. `call N from ...` says which "
                   "call from its line a call was, when it was not the first: on the matching call itself, on "
                   "the function it was made in, and for the nearest callers further out as `under F (call N "
                   "from ...)`. A line has at most two notes on callers, the nearest first. Callers that were the "
                   "first call from their line are not named, so a line without a note was made in first calls "
                   "only.")
    entries = list(_flat_entries(runs, matches, short, hits, inside))
    whole = _with_labels(entries, selection, several)
    all_listed = "Listed the one matching call." if hits == 1 else "Listed all %d matching calls." % hits
    text = "\n".join(out + whole + tail + [all_listed])
    if len(text) <= budget or len(entries) <= FLAT_LAST + 1:
        return text
    last = entries[-FLAT_LAST:]
    fixed = sum(len(line) + 1 for line in out + tail + _with_labels(last, selection, several)) + 200
    first = []
    used = 0
    for entry in entries[:-FLAT_LAST]:
        used += len(entry[1]) + 3 + (len(selection.label(entry[0])) + 2 if several else 0)
        if first and fixed + used > budget:
            break
        first.append(entry)
    between = len(entries) - len(first) - len(last)
    if between <= 0:
        return text
    body = _with_labels(first, selection, several)
    body.append("  %s (+%d matching call%s)" % (ELLIPSIS, between, "" if between == 1 else "s"))
    body.extend(_with_labels(last, selection, several))
    listed = "Listed %d of the %d matching calls: the first %d and the last %d." % (
        len(first) + len(last), hits, len(first), len(last))
    if not brief:
        listed += " A larger budget lists more; a narrower focus matches fewer."
    return "\n".join(out + body + tail + [listed])


def _first_matches(runs, selection, matches, short, hits, room):
    """The lines that go under a tree in which no matching call has a line of
    its own: the first few matches, listed as `--flat` lists them. As many of
    the first FLAT_FALLBACK as fit into `room` characters, and always one."""
    entries = []
    used = 0
    for entry in _flat_entries(runs, matches, short, hits):
        used += len(entry[1]) + 3
        if entries and used > room:
            break
        entries.append(entry)
        if len(entries) == FLAT_FALLBACK:
            break
    out = ["The first %d of the %d matching calls, without their paths:" % (len(entries), hits)]
    out.extend(_with_labels(entries, selection, len(runs) > 1))
    return out


def _plural(count, one, many=None):
    return "%d %s" % (count, one if count == 1 else (many or one + "s"))


def _within_budget_or_said(text, budget, runs, flat=False):
    """`text`, with one more line when it is longer than the budget.

    The digest never hides a frame still pending, an exception line or a frame
    an exception or a longjmp left, nor the path to each, so an output with
    many of them cannot be made as short as the budget asks. A reader who gave
    a budget should not have to guess why the answer is longer. The line goes
    in front of the last one, which stays the line that says what is hidden.
    """
    if len(text) <= budget:
        return text
    if flat:
        note = "Longer than the budget of %d characters: the list keeps its first call and its last %d." % (
            budget, FLAT_LAST)
    else:
        pending = events = left = 0
        for run in runs:
            for line in run.lines:
                if line.is_event:
                    events += 1
                elif line.pending:
                    pending += 1
                elif line.left_by is not None:
                    left += 1
        note = "Longer than the budget of %d characters: nothing more can be hidden." % budget
        kinds = []
        if pending:
            kinds.append(_plural(pending, "frame still pending", "frames still pending"))
        if events:
            kinds.append(_plural(events, "exception line"))
        if left:
            kinds.append(_plural(left, "frame that an exception or a longjmp left",
                                 "frames that an exception or a longjmp left"))
        if kinds:
            listed = kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " and " + kinds[-1]
            note += " This run has %s. The digest never hides these, nor the path to each." % listed
    head, _, last = text.rpartition("\n")
    return head + "\n" + note + "\n" + last


def digest(path, budget=DEFAULT_BUDGET, depth=None, focus=None, thread=None, slowest=None, full_names=False,
           flat=False, count=None, only=None, called_from=None, compare=False, frequent=None, by_line=False,
           brief=False):
    """The shortened call tree of the most recent run of `path`, within `budget` characters.

    Standard-library type names and call sites are printed in their short form
    (cslg_names); `full_names` prints them as the trace has them. `focus`, a
    part of a function's name, and `called_from`, a call site, each make a
    focus, and together a narrower one; each can also be a list of such
    texts, of which one has to fit. With `flat` the calls that the focus
    matches are listed, one line each, and no tree; `count`, a part of a
    function's name, then adds to each listed call how many calls of that
    function were made inside it, and `compare` names every function that ran
    a different number of times inside the listed calls from one line. `only`,
    a number of that list, makes the one call with that number the focus of
    the tree. `frequent`, a number, adds the list of that many functions with
    the most calls. `by_line` prints, in place of the tree, what the calls
    that the focus matches called themselves, counted by source line, and
    with `only` the order in which that one call made its calls. `brief`
    leaves out the sentences that explain the form of the output and are the
    same for every trace; what the output says about this trace stays.
    """
    if os.path.isdir(path):
        return _directory_listing(path)
    focus, called_from = _texts(focus), _texts(called_from)
    focused = bool(focus or called_from)
    if flat and not focused:
        raise trace.TraceError("flat lists the calls that a focus matches: give a focus as well (`focus`, "
                               "`called_from` or both)")
    if count and not flat:
        raise trace.TraceError("`count` adds a column to the list that `flat` prints: give a focus and flat as well")
    if compare and not flat:
        raise trace.TraceError("`compare` puts a comparison in front of the list that `flat` prints: give a focus "
                               "and flat as well")
    if only is not None and (flat or not focused):
        raise trace.TraceError("`only` opens one of the calls that a focus matches, in the tree: give a focus, "
                               "and no flat")
    if by_line and (flat or not focused):
        raise trace.TraceError("`by_line` prints a table for the calls that a focus matches, in place of the tree "
                               "and of the list: give a focus, and no flat")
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
    matches = _focus_matcher(focus, short, called_from)
    words = _focus_words(focus, called_from) if focused else None
    the_one = None  # with `only`: the call it picks, a line of the trace
    if only is not None:
        matching = [line for run in runs for line in run.lines if not line.is_event and matches(line)]
        if not matching:
            raise trace.TraceError("the focus on %s matches no call, so there is none to open" % words)
        if not 1 <= only <= len(matching):
            raise trace.TraceError("the focus on %s matches %s, so `only` is a number from 1 to %d, as the flat list "
                                   "numbers them" % (words, _plural(len(matching), "call"), len(matching)))
        the_one = matching[only - 1]
    forest = []
    order = []
    for run in runs:
        roots, nodes = build_tree(run, matches, the_one)
        _distances(nodes)
        forest.append((run, roots))
        order.extend(nodes)
    max_depth = max((node.depth for node in order), default=0)

    header = [selection.describe(advice=not brief)]
    if not by_line and not brief:  # a table has no durations, and its \u00d7N is explained with it
        header.append("Durations as in the trace, timestamps omitted; \u00d7N = N identical adjacent calls, the first "
                      "one's duration shown.")
    if not brief:
        header.extend(short.lines())
    hint = trace.few_calls_hint(selection.runs)
    if hint:
        header.append(hint)
    if wanted is not None and len(selection.runs) > 1:
        header.append("Thread %d only (the run has %d threads)" % (wanted, len(selection.runs)))
    hits = 0
    if the_one is not None:
        hits = 1
        for number, (_, entry) in enumerate(_flat_entries(runs, matches, short, len(matching)), 1):
            if number == only:
                break
        header.append("Focus on call %d of the %d %s, as --flat numbers them:" % (only, len(matching), words))
        header.append("  " + entry)
        levels = 0  # --depth counts from the root line, and a reader wants "two levels below this call"
        outer = the_one.parent
        while outer is not None:
            levels += 1
            outer = outer.parent
        if levels and not by_line:
            header.append("  That call lies %s below the root line: --depth %d shows two levels of what it did inside." % (
                _plural(levels, "level"), levels + 2))
        header.extend(_texts_without_a_match(focus, called_from, runs, short))
    elif focused:
        hits = sum(root.focus_calls for _, roots in forest for root in roots)
        header.extend(_focus_header(words, hits, runs, matches, short,
                                    None if hits else _no_match(focus, called_from, runs, short)))
        if hits:
            header.extend(_texts_without_a_match(focus, called_from, runs, short))
    tail = _slowest(runs, selection, slowest, short) if slowest else []
    if frequent:
        tail.extend(_frequent(runs, frequent, short, brief))
    if flat:
        return _within_budget_or_said(
            _flat(header, tail, runs, selection, matches, short, hits, budget, count, compare, brief),
            budget, runs, flat=True)
    if by_line:
        return _by_line(header, tail, runs, matches, short, budget, the_one, brief)

    fixed = sum(len(line) + 1 for line in header + tail)

    counted = {}

    def attempt(depth_limit, sibling_limit, cuts, inside_limit=None, dropped=0, complete=False):
        """One rendering under the given limits. A text that is longer than the
        budget may be cut off after the point where that is certain, unless the
        caller wants it `complete` because it will be the result."""
        render = _Render(selection, forest, short, depth_limit, focused, sibling_limit, cuts, inside_limit, dropped,
                         counted)
        body = render.render(None if complete else budget - fixed)
        last = _hidden_line(render, depth_limit, max_depth, hits, brief=brief)
        text = "\n".join(header + body + tail + [last])
        return text, render

    text, render = attempt(depth, None, set())
    depth_limit = depth
    if len(text) <= budget:
        return text
    if hits:
        text, render = _fit_around_the_focus(order, attempt, depth, budget)
        if render.shown_matching == 0 and the_one is None:
            # No path to a matching call fits: a focus that shows nothing is of no
            # use, so the first matches are listed under the tree. The lines the
            # digest never hides stay where they are. (With `only` the header has
            # the one call's line already.)
            listed = _first_matches(runs, selection, matches, short, hits, budget - len(text) - 300)
            last = _hidden_line(render, depth, max_depth, hits, listed=len(listed) - 1, brief=brief)
            text = "\n".join(header + render.out + listed + tail + [last])
        return _within_budget_or_said(text, budget, runs)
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
    return _within_budget_or_said(text, budget, runs)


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

    Returns the text with its rendering, which knows how many matching calls
    have a line of their own.
    """
    matches = [node for node in order if node.focus_hit]
    deepest = max(node.depth_below for node in matches)
    low, high = 1, deepest - 1
    best = None
    while low <= high:  # the most levels below the matching calls that fit
        middle = (low + high) // 2
        result = attempt(depth, None, set(), middle)
        if len(result[0]) <= budget:
            best, low = result, middle + 1
        else:
            high = middle - 1
    if best is not None:
        return best
    if deepest >= 1:
        result = attempt(depth, SIBLINGS_KEPT, set(), 1)
        if len(result[0]) <= budget:
            return result
    result = attempt(depth, None, set(), 0)
    if len(result[0]) <= budget:
        return result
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
        result = attempt(depth, None, set(), 0, middle)
        if len(result[0]) <= budget:
            best, high = result, middle - 1
        else:
            low = middle + 1
    if best is not None:
        return best
    return attempt(depth, None, set(), 0, len(candidates), complete=True)


CALL_NOTE = ("(call N from this line: the Nth call its caller made from that line, within this one call of the "
             "caller; a line without the note was the first.)")


def _hidden_line(render, depth_limit, max_depth, matching=0, listed=0, brief=False):
    """The last line of a tree: what is hidden. When lines of the tree say
    which call from their line they are, one line in front of it explains the
    note, unless the output is to be `brief`."""
    text = _what_is_hidden(render, depth_limit, max_depth, matching, listed)
    return CALL_NOTE + "\n" + text if render.noted and not brief else text


def _what_is_hidden(render, depth_limit, max_depth, matching=0, listed=0):
    parts = []
    if render.hidden_depth_calls:
        parts.append("%d call%s below depth %d (up to %d level%s deeper)" % (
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
    if listed:  # no matching call has a line in the tree; the first ones are listed under it
        text += (" Of the %d matching call%s, none has a line in the tree: no path to one fits the budget. "
                 "The first %d %s listed above without %s; --flat lists them all that way, and a larger "
                 "budget shows paths." % (
                     matching, "" if matching == 1 else "s", listed, "is" if listed == 1 else "are",
                     "its path" if listed == 1 else "their paths"))
    elif missing > 0:  # with --focus: say when calls it asked for are among the hidden ones
        text += " Of the %d matching call%s, %d %s hidden; a larger budget or depth shows more." % (
            matching, "" if matching == 1 else "s", missing, "is" if missing == 1 else "are")
    return text


class _Once(argparse.Action):
    """For an option that takes one text. Given twice, argparse would keep the
    last text and drop the first without a word."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error("%s was given twice and takes one text: give a text that both share, or run the digest "
                         "once for each" % option_string)
        setattr(namespace, self.dest, values)


def main(argv=None, prog=None):
    parser = argparse.ArgumentParser(
        prog=prog or os.path.basename(sys.argv[0]),
        description="Print a shortened call tree of the most recent run of a call-stack-logger "
        "trace, one tree per thread (main thread first), within a character budget. Adjacent "
        "identical calls (same name, call site and children) are folded into one line marked \u00d7N. "
        "A call that was not the first one its caller made from that line says which it was "
        "(call 4 from this line). "
        "Frames still [  pending ], exception events (!!), frames an exception or a longjmp left "
        "(!_ / ~_) and the path from the root to each of them are never hidden.",
        epilog="When the output is longer than the budget it is shortened in this order until it "
        "fits: the depth limit goes down one level at a time (not below two levels under the root "
        "until the next two rules have had their turn); long runs of siblings keep their first 3 "
        "and last 3; whole subtrees farthest from the lines that are never hidden are cut. With "
        "--focus a matching call is hidden last: first what the matching calls did inside goes, "
        "level by level, then matching calls themselves, the ones farthest from the lines that are "
        "never hidden and in the middle of the run first; a summary line that stands for matching "
        "calls says how many. "
        "When no path to a matching call fits, the first matches are listed without their paths. "
        "The last line says what was hidden; when the lines that are never hidden are longer than "
        "the budget, the line before it says so.")
    parser.add_argument("path", help="a trace file (trace.out or a worker file trace.out_tid_<id>); "
                        "for a directory the trace files in it are listed instead")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET, metavar="CHARS",
                        help="the longest output in characters (default %d)" % DEFAULT_BUDGET)
    parser.add_argument("--depth", type=int, default=None, metavar="N",
                        help="show the root line and N levels below it; deeper subtrees become one "
                        "line each (default: no limit)")
    parser.add_argument("--focus", default=None, metavar="FUNCTION", action="append",
                        help="show only the paths to calls whose name contains FUNCTION, with "
                        "those calls' subtrees; under a tight budget these calls are hidden last. "
                        "The header names the functions that matched when there are several. Given "
                        "several times, it takes the calls of each FUNCTION: with --flat, one list of "
                        "them all in the order they were made")
    parser.add_argument("--called-from", default=None, metavar="FILE:LINE", action="append",
                        help="a focus by call site: the calls made from FILE:LINE, as a line of the output "
                        "names it in `(called from: ...)`. A text without a line number takes every call made "
                        "from a file whose path contains it. Given several times, it takes the calls made "
                        "from each place. With --focus: the calls that match both. "
                        "Everything said of --focus below holds for this focus as well")
    parser.add_argument("--flat", action="store_true",
                        help="with a focus: list the matching calls and print no tree. One line per "
                        "call in the order of the trace: its duration, the call with its call site, "
                        "the function it was made in, and which call from its line it was when it "
                        "was not the first")
    parser.add_argument("--count", default=None, metavar="FUNCTION", action=_Once,
                        help="with a focus and --flat: say for each listed call how many calls whose "
                        "name contains FUNCTION were made inside it, at any depth. For a loop over "
                        "items: put the focus on the function that runs once per item and count a "
                        "function that it calls")
    parser.add_argument("--compare", action="store_true",
                        help="with a focus and --flat: compare the listed calls that one call of their caller "
                        "made from one line, the passes of a loop. Every function that ran a different number "
                        "of times inside them is named with one count per call, as in `3, 3, 3, 0`; what "
                        "differs in the fewest calls comes first, and of that what did not run at all in some "
                        "of them. --count does this for one function you name")
    parser.add_argument("--only", type=int, default=None, metavar="N",
                        help="with a focus, without --flat: make the Nth matching call the focus and no "
                        "other, by the number --flat gives it. The tree then shows the path to that one "
                        "call and what it did inside")
    parser.add_argument("--by-line", action="store_true",
                        help="with a focus, without --flat: print no tree, but for the matching calls what each "
                        "called itself, counted by the source line the calls were made from. With --only N: "
                        "the table of that one call and the order of its calls, repeated passes of a loop folded "
                        "as in `(69, 77) \u00d75`. Without: one table per function, with one count per matching call")
    parser.add_argument("--thread", type=int, default=None, metavar="ID",
                        help="show one thread of the run (the thread ID from the file's header)")
    parser.add_argument("--slowest", type=int, default=None, metavar="N",
                        help="also list the N calls with the largest own time (duration minus the "
                        "durations of the direct children); with tracing on, a parent's duration "
                        "mostly measures the tracer's work on the calls inside it")
    parser.add_argument("--frequent", type=int, default=None, metavar="N",
                        help="also list the N functions with the most calls, each with its share of the "
                        "run's calls: what a large trace is made of, and so what to leave out of the tracing "
                        "to get a smaller one")
    parser.add_argument("--brief", action="store_true",
                        help="leave out the sentences that explain the form of the output and are the same for "
                        "every trace: the notes under the first line, the paragraph in front of a list, of a "
                        "comparison and of a table, the note on `call N from this line`. Everything the output "
                        "says about this trace stays, the last line on what is hidden too. Read an output of "
                        "each form once without it")
    parser.add_argument("--full-names", action="store_true",
                        help="print function names and call sites exactly as in the trace; by default "
                        "standard-library types are written in their short form (std::string, no "
                        "default template arguments) and call sites relative to the project's directory")
    args = parser.parse_args(argv)
    focused = args.focus or args.called_from
    if args.flat and not focused:
        parser.error("--flat lists the calls that a focus matches: give --focus FUNCTION or --called-from "
                     "FILE:LINE as well")
    if args.count and not args.flat:
        parser.error("--count adds a column to the list of --flat: give --focus FUNCTION --flat as well")
    if args.compare and not args.flat:
        parser.error("--compare puts a comparison in front of the list of --flat: give a focus and --flat as well")
    if args.only is not None and (args.flat or not focused):
        parser.error("--only opens one of the calls that a focus matches, in the tree: give --focus FUNCTION "
                     "or --called-from FILE:LINE, and no --flat")
    if args.by_line and (args.flat or not focused):
        parser.error("--by-line prints a table for the calls that a focus matches, in place of the tree and of "
                     "the list: give --focus FUNCTION or --called-from FILE:LINE, and no --flat")
    warning = trace.large_trace_warning(args.path, READ_COST)
    if warning:  # before the read, so that it is there when the read takes long or is stopped
        print("cslg_digest: " + warning, file=sys.stderr, flush=True)
    try:
        print(digest(args.path, args.budget, args.depth, args.focus, args.thread, args.slowest,
                     args.full_names, args.flat, args.count, args.only, args.called_from, args.compare,
                     args.frequent, args.by_line, args.brief))
    except trace.TraceError as error:
        print("cslg_digest: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
