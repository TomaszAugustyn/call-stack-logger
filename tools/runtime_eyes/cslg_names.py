"""Short forms of what a trace spells at full length: type names and call sites.

A trace names every function with its whole signature, the way the C++
demangler prints it, and every call site with its absolute path. Two things
make such lines long. A standard-library type is written with all its default
template arguments: `std::map<std::string, double>` takes about 300 characters.
And the project's directory stands in front of every file name. The crash tail
and the digest print both in a short form, made here:

- `shorten_name()` rewrites the standard-library types inside a function name:
  `std::string` and its relatives for the `basic_string` spellings, the stream
  names (`std::ostream`), containers and smart pointers without the template
  arguments that equal their defaults, and no inline namespaces (`__cxx11`,
  `__1`, `_V2`) or ABI tags (`[abi:cxx11]`).
- `site_root()` finds the directory the call sites are shown relative to.
- `Shortener` applies both to the lines of one selection of runs and says in
  one sentence what it did.

Every rewrite stands for exactly the same type. An argument is left out only
when it is, character for character, the default built from the arguments
before it: a map with its own comparator keeps the comparator. A name this
module cannot take apart with certainty (unbalanced angle brackets, for
instance in an expression inside a template argument) is returned unchanged.
`--full-names` switches all of it off. Standard library only.
"""

import re

__all__ = ["shorten_name", "site_root", "Shortener", "SYSTEM_DIRECTORIES"]

# Call sites under these directories are left out when the project's own
# directory is looked for: headers of the standard library and of the system.
SYSTEM_DIRECTORIES = ("/usr/",)

_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
# `std::__cxx11::`, `std::chrono::_V2::`, `std::__1::`: inline namespaces, which
# belong to the library's binary interface and not to the name a program uses.
_INLINE_NAMESPACE = re.compile(r"(?<![A-Za-z0-9_:])(std::(?:%s::)*?)(?:__cxx11|__1|_V2)::" % _IDENT)
_ABI_TAG = re.compile(r"\[abi:[A-Za-z0-9_]+\]")
# The angle characters of an operator's own name are no brackets.
_OPERATOR = re.compile(r"(?<![A-Za-z0-9_])operator\s*(<<=|>>=|<=>|<<|>>|<=|>=|->\*|->|<|>)")
_TEMPLATE_AFTER_STD = re.compile(r"(%s(?:::%s)*)<" % (_IDENT, _IDENT))
_CALLED_FROM = "  (called from: "
_NO_LINE = ":???"  # a call site without a line: `<function>:???`


class _Unsure(Exception):
    """The name is not built the way this module expects; it stays as it is."""


class _Name:
    """One function or type name being rewritten."""

    def __init__(self, text):
        self.text = text
        self.spaced = "> >" in text  # the GNU demangler's spelling; LLVM's writes `>>`
        masked = set()
        for match in _OPERATOR.finditer(text):
            masked.update(range(match.start(1), match.end(1)))
        at = text.find("->")
        while at >= 0:
            masked.add(at + 1)
            at = text.find("->", at + 2)
        self.masked = masked

    def template(self, head, args):
        """`head<args>` in the spelling of the name it will stand in."""
        inner = ", ".join(args)
        if self.spaced and inner.endswith(">"):
            inner += " "
        return head + "<" + inner + ">"

    def _closing(self, open_at, end):
        depth = 0
        text, masked = self.text, self.masked
        for at in range(open_at, end):
            char = text[at]
            if char == "<" and at not in masked:
                depth += 1
            elif char == ">" and at not in masked:
                depth -= 1
                if depth == 0:
                    return at
        raise _Unsure

    def _arguments(self, start, end):
        """The (start, end) ranges of the template arguments between two brackets."""
        text, masked = self.text, self.masked
        parts = []
        depth = 0
        piece = start
        for at in range(start, end):
            char = text[at]
            if char in "<([{":
                if char != "<" or at not in masked:
                    depth += 1
            elif char in ">)]}":
                if char != ">" or at not in masked:
                    depth -= 1
                    if depth < 0:
                        raise _Unsure
            elif char == "," and depth == 0:
                parts.append((piece, at))
                piece = at + 1
        if depth != 0:
            raise _Unsure
        if text[start:end].strip():
            parts.append((piece, end))
        return parts

    def rewrite(self, start, end):
        """The text between two positions with its standard-library templates shortened."""
        text = self.text
        out = []
        at = start
        while True:
            found = text.find("std::", at, end)
            if found < 0:
                out.append(text[at:end])
                break
            after = found + 5
            before = text[found - 1] if found > 0 else " "
            match = None
            if not (before.isalnum() or before in "_:"):  # `std` starts a name, it does not end one
                match = _TEMPLATE_AFTER_STD.match(text, after, end)
            if match is None or (match.end() - 1) in self.masked:
                out.append(text[at:after])
                at = after
                continue
            open_at = match.end() - 1
            close_at = self._closing(open_at, end)
            args = [self.rewrite(a, b).strip() for a, b in self._arguments(open_at + 1, close_at)]
            piece = self._shortened(match.group(1), args)
            out.append(text[at:found])
            out.append(piece)
            at = close_at + 1
            if not piece.endswith(">") and text.startswith(" >", at) and (at + 1) not in self.masked:
                at += 1  # the space that kept two closing brackets apart has nothing to separate now
        return "".join(out)

    def _shortened(self, name, args):
        rule = _RULES.get(name)
        if rule is not None and len(args) == len(rule.defaults):
            expected = [make(self, args) if make else None for make in rule.defaults]
            kept = list(args)
            while kept and expected[len(kept) - 1] is not None and kept[-1] == expected[len(kept) - 1]:
                kept.pop()
            if rule.alias and len(kept) == 1 and kept[0] in rule.characters:
                return "std::" + rule.characters[kept[0]] + rule.alias
            args = kept
        return self.template("std::" + name, args)


class _Rule:
    """A standard template: how its default arguments are built from the ones
    before them (None for an argument that has no default), and the alias the
    library defines for the character types, if any."""

    __slots__ = ("defaults", "alias", "characters")

    def __init__(self, defaults, alias=None, characters=None):
        self.defaults = defaults
        self.alias = alias
        self.characters = characters or {}


def _of_first(head):
    return lambda name, args: name.template(head, [args[0]])


def _pair_allocator(name, args):
    pair = name.template("std::pair", [args[0] + " const", args[1]])
    return name.template("std::allocator", [pair])


_ALLOCATOR = _of_first("std::allocator")
_LESS = _of_first("std::less")
_HASH = _of_first("std::hash")
_EQUAL_TO = _of_first("std::equal_to")
_TRAITS = _of_first("std::char_traits")
_STRINGS = {"char": "", "wchar_t": "w", "char8_t": "u8", "char16_t": "u16", "char32_t": "u32"}
_STREAMS = {"char": "", "wchar_t": "w"}

_RULES = {
    "basic_string": _Rule([None, _TRAITS, _ALLOCATOR], "string", _STRINGS),
    "basic_string_view": _Rule([None, _TRAITS], "string_view", _STRINGS),
    "vector": _Rule([None, _ALLOCATOR]),
    "deque": _Rule([None, _ALLOCATOR]),
    "list": _Rule([None, _ALLOCATOR]),
    "forward_list": _Rule([None, _ALLOCATOR]),
    "map": _Rule([None, None, _LESS, _pair_allocator]),
    "multimap": _Rule([None, None, _LESS, _pair_allocator]),
    "set": _Rule([None, _LESS, _ALLOCATOR]),
    "multiset": _Rule([None, _LESS, _ALLOCATOR]),
    "unordered_map": _Rule([None, None, _HASH, _EQUAL_TO, _pair_allocator]),
    "unordered_multimap": _Rule([None, None, _HASH, _EQUAL_TO, _pair_allocator]),
    "unordered_set": _Rule([None, _HASH, _EQUAL_TO, _ALLOCATOR]),
    "unordered_multiset": _Rule([None, _HASH, _EQUAL_TO, _ALLOCATOR]),
    "unique_ptr": _Rule([None, _of_first("std::default_delete")]),
    "queue": _Rule([None, _of_first("std::deque")]),
    "stack": _Rule([None, _of_first("std::deque")]),
    "priority_queue": _Rule([None, _of_first("std::vector"), _LESS]),
}
for _stream in ("ios", "streambuf", "istream", "ostream", "iostream", "filebuf", "ifstream", "ofstream", "fstream"):
    _RULES["basic_" + _stream] = _Rule([None, _TRAITS], _stream, _STREAMS)
for _stream in ("stringbuf", "istringstream", "ostringstream", "stringstream"):
    _RULES["basic_" + _stream] = _Rule([None, _TRAITS, _ALLOCATOR], _stream, _STREAMS)


def shorten_name(name):
    """A function or type name with its standard-library types in short form.

    Returns the name unchanged when it holds nothing to shorten or cannot be
    taken apart with certainty.
    """
    if not name or ("std::" not in name and "[abi:" not in name):
        return name
    text = name
    while True:
        plain = _INLINE_NAMESPACE.sub(r"\1", text)
        if plain == text:
            break
        text = plain
    text = _ABI_TAG.sub("", text)
    try:
        parsed = _Name(text)
        short = parsed.rewrite(0, len(text))
    except _Unsure:
        return name
    return short if len(short) <= len(name) else name


def _common_directory(counts):
    """The directory every key of `counts` lies in, or "" when the keys share
    less than two path components or stand for fewer than two call lines."""
    if sum(counts.values()) < 2:
        return ""
    prefix = None
    for directory in counts:
        if prefix is None:
            prefix = directory
            continue
        while not directory.startswith(prefix):
            prefix = prefix[: prefix.rfind("/", 0, len(prefix) - 1) + 1]
            if prefix in ("/", ""):
                return ""
    if not prefix or prefix.count("/") < 2:
        return ""
    return prefix


def site_root(runs):
    """The directory the call sites of these runs are shown relative to, or "".

    It is the directory shared by every absolute call site. When the call sites
    share none because some lie in a system directory (a callback called from a
    standard header, say), those are left out and the rest decides; they are
    then printed in full.
    """
    counts = {}
    for run in runs:
        for line in run.lines:
            site = line.site
            if site and site[0] == "/":
                directory = site[: site.rfind("/") + 1]
                counts[directory] = counts.get(directory, 0) + 1
    root = _common_directory(counts)
    if not root:
        own = dict((d, c) for d, c in counts.items() if not d.startswith(SYSTEM_DIRECTORIES))
        if len(own) != len(counts):
            root = _common_directory(own)
    return root


class Shortener:
    """The short form of the names and call sites of one selection of runs.

    With `full_names` nothing is shortened and every method returns the trace's
    own text.
    """

    def __init__(self, runs, full_names=False):
        self.full = bool(full_names)
        self.root = ""
        self.names_shortened = False
        self._names = {}
        if self.full:
            return
        self.root = site_root(runs)
        names = self._names
        for run in runs:
            for line in run.lines:
                text = line.type_name if line.is_event else line.name
                if text and text not in names:
                    names[text] = shorten_name(text)
                site = line.site
                if site and site.endswith(_NO_LINE):
                    text = site[: -len(_NO_LINE)]
                    if text not in names:
                        names[text] = shorten_name(text)
        self.names_shortened = any(short != text for text, short in names.items())

    def name(self, text):
        if self.full or not text:
            return text
        short = self._names.get(text)
        if short is None:
            short = self._names[text] = shorten_name(text)
        return short

    def site(self, text):
        if self.full or not text:
            return text
        if text.endswith(_NO_LINE):  # a function's name stands in for the place
            return self.name(text[: -len(_NO_LINE)]) + _NO_LINE
        if self.root and text.startswith(self.root):
            return text[len(self.root):]
        return text

    def body(self, line):
        """A line without its columns and tree prefix: the name with its call
        site, or the text of an event after `!! `."""
        if line.is_event:
            return self._event(line)
        name = self.name(line.name)
        if line.site:
            return name + _CALLED_FROM + self.site(line.site) + ")"
        return name

    def _event(self, line):
        rest = line.text[line.body_at:]
        if self.full:
            return rest
        type_name = line.type_name
        if type_name:
            short = self.name(type_name)
            start = len(line.event) + 1
            if short != type_name and rest.startswith(type_name, start):
                rest = rest[:start] + short + rest[start + len(type_name):]
        site = line.site
        if site:
            short = self.site(site)
            if short != site and rest.endswith(site + ")"):
                rest = rest[: len(rest) - len(site) - 1] + short + ")"
        return rest

    def line_text(self, line):
        """The whole trace line, columns and tree prefix as in the file."""
        if self.full:
            return line.text
        return line.text[:line.body_at] + self.body(line)

    def lines(self):
        """What was shortened, as the lines a report prints under its first
        line; none when nothing was. The directory the call sites are relative
        to stands on a line of its own, because it can be long."""
        out = []
        if self.root:
            out.append("Call sites are relative to " + self.root)
        whole = "--full-names prints the trace's own text."
        if self.names_shortened:
            out.append("Standard-library type names are in short form. " + whole)
        elif out:
            out.append(whole)
        return out
