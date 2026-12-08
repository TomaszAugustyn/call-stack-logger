"""Tests of cslg_names: the short form of standard-library type names and of call sites.

The long names below are what real demanglers print, not hand-written guesses:
the GNU spellings come from `nm -C` on an object file compiled with GCC 16
(libstdc++), the LLVM spellings from `llvm-cxxfilt` on the same symbols, and
the libc++ spellings from both demanglers on mangled names with libc++'s
`std::__1` namespace. Every expected short form names the type the source
declares.
"""

import unittest

import support
from runtime_eyes import cslg_names
from runtime_eyes import cslg_trace as trace
from runtime_eyes.cslg_names import Shortener, shorten_name, site_root

STRING = "std::__cxx11::basic_string<char, std::char_traits<char>, std::allocator<char> >"
STRING_LLVM = "std::__cxx11::basic_string<char, std::char_traits<char>, std::allocator<char>>"

GNU = [
    # strings and their relatives
    ("price_of(std::map<%s, double, std::less<%s >, std::allocator<std::pair<%s const, double> > > const&, %s const&)"
     % (STRING, STRING, STRING, STRING),
     "price_of(std::map<std::string, double> const&, std::string const&)"),
    ("f_wstring(std::__cxx11::basic_string<wchar_t, std::char_traits<wchar_t>, std::allocator<wchar_t> > const&)",
     "f_wstring(std::wstring const&)"),
    ("f_u8(std::__cxx11::basic_string<char8_t, std::char_traits<char8_t>, std::allocator<char8_t> > const&, "
     "std::__cxx11::basic_string<char16_t, std::char_traits<char16_t>, std::allocator<char16_t> > const&, "
     "std::__cxx11::basic_string<char32_t, std::char_traits<char32_t>, std::allocator<char32_t> > const&)",
     "f_u8(std::u8string const&, std::u16string const&, std::u32string const&)"),
    ("f_view(std::basic_string_view<char, std::char_traits<char> >, std::basic_string_view<wchar_t, std::char_traits<wchar_t> >)",
     "f_view(std::string_view, std::wstring_view)"),
    # sequence containers
    ("f_deque(std::deque<int, std::allocator<int> >&, std::__cxx11::list<%s, std::allocator<%s > >&, "
     "std::forward_list<double, std::allocator<double> >&)" % (STRING, STRING),
     "f_deque(std::deque<int>&, std::list<std::string>&, std::forward_list<double>&)"),
    ("run_billing(std::map<%s, double, std::less<%s >, std::allocator<std::pair<%s const, double> > > const&, "
     "std::vector<Order, std::allocator<Order> > const&)" % (STRING, STRING, STRING),
     "run_billing(std::map<std::string, double> const&, std::vector<Order> const&)"),
    # associative containers
    ("f_multi(std::multimap<int, %s, std::less<int>, std::allocator<std::pair<int const, %s > > > const&, "
     "std::multiset<%s, std::less<%s >, std::allocator<%s > > const&)" % (STRING, STRING, STRING, STRING, STRING),
     "f_multi(std::multimap<int, std::string> const&, std::multiset<std::string> const&)"),
    ("f_uset(std::unordered_set<%s, std::hash<%s >, std::equal_to<%s >, std::allocator<%s > > const&, "
     "std::unordered_multimap<%s, int, std::hash<%s >, std::equal_to<%s >, std::allocator<std::pair<%s const, int> > > const&, "
     "std::unordered_multiset<int, std::hash<int>, std::equal_to<int>, std::allocator<int> > const&)"
     % ((STRING,) * 8),
     "f_uset(std::unordered_set<std::string> const&, std::unordered_multimap<std::string, int> const&, "
     "std::unordered_multiset<int> const&)"),
    ("load_prices(std::unordered_map<%s, std::vector<double, std::allocator<double> >, std::hash<%s >, std::equal_to<%s >, "
     "std::allocator<std::pair<%s const, std::vector<double, std::allocator<double> > > > > const&)" % ((STRING,) * 4),
     "load_prices(std::unordered_map<std::string, std::vector<double> > const&)"),
    ("f_pair(std::pair<char const*, std::vector<int, std::allocator<int> > > const&, "
     "std::map<char const*, int, std::less<char const*>, std::allocator<std::pair<char const* const, int> > >&)",
     "f_pair(std::pair<char const*, std::vector<int> > const&, std::map<char const*, int>&)"),
    # smart pointers, adapters, streams
    ("f_ptr(std::unique_ptr<Rec, std::default_delete<Rec> >, std::unique_ptr<Rec [], std::default_delete<Rec []> >, "
     "std::unique_ptr<Rec, Del>, std::shared_ptr<std::vector<%s, std::allocator<%s > > >)" % (STRING, STRING),
     "f_ptr(std::unique_ptr<Rec>, std::unique_ptr<Rec []>, std::unique_ptr<Rec, Del>, std::shared_ptr<std::vector<std::string> >)"),
    ("f_adapters(std::queue<int, std::deque<int, std::allocator<int> > >&, std::stack<%s, std::deque<%s, std::allocator<%s > > >&, "
     "std::priority_queue<double, std::vector<double, std::allocator<double> >, std::less<double> >&, "
     "std::queue<int, std::__cxx11::list<int, std::allocator<int> > >&)" % (STRING, STRING, STRING),
     "f_adapters(std::queue<int>&, std::stack<std::string>&, std::priority_queue<double>&, std::queue<int, std::list<int> >&)"),
    ("f_streams(std::ostream&, std::istream&, std::iostream&, std::basic_ostream<wchar_t, std::char_traits<wchar_t> >&, "
     "std::basic_ifstream<char, std::char_traits<char> >&, std::basic_ofstream<char, std::char_traits<char> >&, "
     "std::basic_fstream<char, std::char_traits<char> >&, "
     "std::__cxx11::basic_stringstream<char, std::char_traits<char>, std::allocator<char> >&, "
     "std::__cxx11::basic_ostringstream<char, std::char_traits<char>, std::allocator<char> >&, "
     "std::__cxx11::basic_istringstream<char, std::char_traits<char>, std::allocator<char> >&, "
     "std::basic_streambuf<char, std::char_traits<char> >&, std::basic_ios<char, std::char_traits<char> >&)",
     "f_streams(std::ostream&, std::istream&, std::iostream&, std::wostream&, std::ifstream&, std::ofstream&, std::fstream&, "
     "std::stringstream&, std::ostringstream&, std::istringstream&, std::streambuf&, std::ios&)"),
    # nesting, function types, arrays and pointers around the types
    ("f_function(std::function<void (%s const&, std::vector<int, std::allocator<int> >&)> const&, "
     "std::function<std::map<int, int, std::less<int>, std::allocator<std::pair<int const, int> > > ()>)" % STRING,
     "f_function(std::function<void (std::string const&, std::vector<int>&)> const&, std::function<std::map<int, int> ()>)"),
    ("f_array(std::vector<int, std::allocator<int> >* const*, %s const (*) [3], void (*)(%s const&))" % (STRING, STRING),
     "f_array(std::vector<int>* const*, std::string const (*) [3], void (*)(std::string const&))"),
    ("f_optional(std::optional<%s >, std::tuple<int, %s, std::vector<int, std::allocator<int> > >)" % (STRING, STRING),
     "f_optional(std::optional<std::string>, std::tuple<int, std::string, std::vector<int> >)"),
    # inline namespaces and ABI tags
    ("f_path(std::filesystem::__cxx11::path const&)", "f_path(std::filesystem::path const&)"),
    ("parse_section[abi:cxx11](char const* const*, int)", "parse_section(char const* const*, int)"),
    ("f_clock(std::chrono::time_point<std::chrono::_V2::system_clock, std::chrono::duration<long, std::ratio<1l, 1000000000l> > >)",
     "f_clock(std::chrono::time_point<std::chrono::system_clock, std::chrono::duration<long, std::ratio<1l, 1000000000l> > >)"),
    # a program's own templates around the types, constructors, lambdas
    ("Box<%s >::put(%s const&)" % (STRING, STRING), "Box<std::string>::put(std::string const&)"),
    ("f_user(Box<%s >&, Box<std::vector<Box<std::map<int, %s, std::less<int>, std::allocator<std::pair<int const, %s > > > >, "
     "std::allocator<Box<std::map<int, %s, std::less<int>, std::allocator<std::pair<int const, %s > > > > > > >&)" % ((STRING,) * 5),
     "f_user(Box<std::string>&, Box<std::vector<Box<std::map<int, std::string> > > >&)"),
    ("main::{lambda(%s const&, std::vector<int, std::allocator<int> > const&)#1}::operator()(%s const&, "
     "std::vector<int, std::allocator<int> > const&) const" % (STRING, STRING),
     "main::{lambda(std::string const&, std::vector<int> const&)#1}::operator()(std::string const&, std::vector<int> const&) const"),
    ("std::vector<%s, std::allocator<%s > > g_template<%s >(std::map<%s, %s, std::less<%s >, std::allocator<std::pair<%s const, %s > > > const&)"
     % ((STRING,) * 8),
     "std::vector<std::string> g_template<std::string>(std::map<std::string, std::string> const&)"),
    # operators: their angle characters are no brackets
    ("operator<(Rec const&, std::vector<int, std::allocator<int> > const&)", "operator<(Rec const&, std::vector<int> const&)"),
    ("bool operator< <int>(Box<int> const&, std::vector<int, std::allocator<int> > const&)",
     "bool operator< <int>(Box<int> const&, std::vector<int> const&)"),
    ("operator<<(std::ostream&, std::map<%s, int, std::less<%s >, std::allocator<std::pair<%s const, int> > > const&)" % ((STRING,) * 3),
     "operator<<(std::ostream&, std::map<std::string, int> const&)"),
    ("std::ostream& operator<< <int>(std::ostream&, std::vector<int, std::allocator<int> > const&)",
     "std::ostream& operator<< <int>(std::ostream&, std::vector<int> const&)"),
    ("Num::operator std::vector<int, std::allocator<int> >() const", "Num::operator std::vector<int>() const"),
]

# An argument that is not the default stays, and with it every argument before it.
KEPT = [
    ("f_custom(std::map<%s, int, Cmp, std::allocator<std::pair<%s const, int> > > const&, std::set<%s, Cmp, std::allocator<%s > > const&)"
     % ((STRING,) * 4),
     "f_custom(std::map<std::string, int, Cmp> const&, std::set<std::string, Cmp> const&)"),
    ("f_custom_hash(std::unordered_map<Rec, int, Hash, Eq, std::allocator<std::pair<Rec const, int> > > const&, "
     "std::unordered_set<Rec, Hash, Eq, std::allocator<Rec> > const&)",
     "f_custom_hash(std::unordered_map<Rec, int, Hash, Eq> const&, std::unordered_set<Rec, Hash, Eq> const&)"),
    ("f_greater(std::map<int, int, std::greater<int>, std::allocator<std::pair<int const, int> > > const&, "
     "std::priority_queue<int, std::vector<int, std::allocator<int> >, std::greater<int> > const&)",
     "f_greater(std::map<int, int, std::greater<int> > const&, std::priority_queue<int, std::vector<int>, std::greater<int> > const&)"),
    ("f_transparent(std::map<%s, int, std::less<void>, std::allocator<std::pair<%s const, int> > > const&)" % (STRING, STRING),
     "f_transparent(std::map<std::string, int, std::less<void> > const&)"),
]

# Nothing in these is a default, a standard template or an inline namespace.
UNCHANGED = [
    "main",
    "label_length(Record const*)",
    "Line::Line(Line const&)",
    "Num::operator->()",
    "Num::operator<(Num const&) const",
    "f_custom_alloc(std::vector<int, MyAlloc<int> > const&, std::map<int, int, std::less<int>, MyAlloc<std::pair<int const, int> > > const&)",
    "f_chrono(std::chrono::duration<long, std::ratio<1l, 1000l> >)",
    "mystd::vector<int, mystd::allocator<int> >::size() const",
    "std::out_of_range",
    "std::__throw_out_of_range(char const*)",
]

LLVM = [
    ("f_custom_hash(std::unordered_map<Rec, int, Hash, Eq, std::allocator<std::pair<Rec const, int>>> const&, "
     "std::unordered_set<Rec, Hash, Eq, std::allocator<Rec>> const&)",
     "f_custom_hash(std::unordered_map<Rec, int, Hash, Eq> const&, std::unordered_set<Rec, Hash, Eq> const&)"),
    ("Box<%s>::put(%s const&)" % (STRING_LLVM, STRING_LLVM), "Box<std::string>::put(std::string const&)"),
    ("f_function(std::function<void (%s const&, std::vector<int, std::allocator<int>>&)> const&, "
     "std::function<std::map<int, int, std::less<int>, std::allocator<std::pair<int const, int>>> ()>)" % STRING_LLVM,
     "f_function(std::function<void (std::string const&, std::vector<int>&)> const&, std::function<std::map<int, int> ()>)"),
    # LLVM writes the template operator without a space; the name is still taken apart rightly
    ("bool operator<<int>(Box<int> const&, std::vector<int, std::allocator<int>> const&)",
     "bool operator<<int>(Box<int> const&, std::vector<int> const&)"),
]

LIBCXX = [
    ("f(std::__1::vector<int, std::__1::allocator<int>> const&)", "f(std::vector<int> const&)"),
    ("g(std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char> > const&)", "g(std::string const&)"),
    ("h(std::__1::map<std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>>, double, "
     "std::__1::less<std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>>>, "
     "std::__1::allocator<std::__1::pair<std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>> const, double>>> const&)",
     "h(std::map<std::string, double> const&)"),
    ("k(std::__1::unique_ptr<Rec, std::__1::default_delete<Rec> >&, std::__1::basic_ostream<char, std::__1::char_traits<char> >&)",
     "k(std::unique_ptr<Rec>&, std::ostream&)"),
]


class ShortenNameTest(unittest.TestCase):
    def check(self, pairs):
        for long_name, short_name in pairs:
            self.assertEqual(shorten_name(long_name), short_name)
            self.assertEqual(shorten_name(short_name), short_name, "the short form is stable")

    def test_names_as_the_gnu_demangler_prints_them(self):
        self.check(GNU)

    def test_an_argument_that_is_not_the_default_stays(self):
        self.check(KEPT)
        # a default before an argument that stays cannot be left out: arguments are positional
        name = "f(std::map<int, int, std::less<int>, MyAlloc<std::pair<int const, int> > >&)"
        self.assertEqual(shorten_name(name), name)

    def test_names_without_anything_to_shorten_are_returned_as_they_are(self):
        for name in UNCHANGED:
            self.assertEqual(shorten_name(name), name)
        self.assertIs(shorten_name("main"), "main")
        self.assertEqual(shorten_name(""), "")
        self.assertIsNone(shorten_name(None))

    def test_names_as_the_llvm_demangler_prints_them(self):
        self.check(LLVM)

    def test_names_of_libcxx(self):
        self.check(LIBCXX)

    def test_a_deeply_nested_type(self):
        inner = "std::map<%s, std::vector<int, std::allocator<int> >, std::less<%s >, std::allocator<std::pair<%s const, " \
                "std::vector<int, std::allocator<int> > > > >" % (STRING, STRING, STRING)
        middle = "std::vector<%s, std::allocator<%s > >" % (inner, inner)
        name = "f_nested(std::vector<%s, std::allocator<%s > > const&)" % (middle, middle)
        self.assertGreater(len(name), 1600)  # what the trace holds for vector<vector<map<string, vector<int>>>>
        self.assertEqual(shorten_name(name), "f_nested(std::vector<std::vector<std::map<std::string, std::vector<int> > > > const&)")

    def test_a_name_that_cannot_be_taken_apart_stays_as_it_is(self):
        # the tracer cuts a line at 2048 bytes: a name can end in the middle of a template
        cut = "price_of(std::map<%s, double, std::less<%s >, std::alloc" % (STRING, STRING)
        self.assertEqual(shorten_name(cut), cut)
        cut = "f(std::vector<int, std::allocator<int"
        self.assertEqual(shorten_name(cut), cut)
        # a bracket of an expression does not close a template argument list
        name = "f(std::array<int, (3)>(2)>&, std::vector<int, std::allocator<int> >&)"
        self.assertEqual(shorten_name(name), "f(std::array<int, (3)>(2)>&, std::vector<int>&)")

    def test_the_result_is_never_longer(self):
        for long_name, _ in GNU + KEPT + LLVM + LIBCXX:
            self.assertLess(len(shorten_name(long_name)), len(long_name))


def runs_of(test, text):
    path = support.write(support.make_tempdir(test), "t.trace", text)
    return trace.read_trace_file(path).runs


def call(site, name="f()", depth=1):
    return "[01-01-2026 10:00:00.000] [   1.000us] %s|_ %s  (called from: %s)\n" % ("|  " * (depth - 1), name, site)


class SiteRootTest(unittest.TestCase):
    def test_the_directory_every_call_site_shares(self):
        runs = runs_of(self, call("/home/u/proj/src/a.cpp:1") + call("/home/u/proj/src/core/b.cpp:2") + call("/home/u/proj/tests/t.cpp:3"))
        self.assertEqual(site_root(runs), "/home/u/proj/")

    def test_call_sites_in_system_headers_do_not_decide(self):
        text = (call("/home/u/proj/src/a.cpp:1") + call("/usr/include/c++/16/bits/stl_algo.h:5605") * 50
                + call("/home/u/proj/src/b.cpp:2") + call("__libc_start_call_main:???"))
        runs = runs_of(self, text)
        self.assertEqual(site_root(runs), "/home/u/proj/src/")
        short = Shortener(runs)
        self.assertEqual(short.site("/home/u/proj/src/a.cpp:1"), "a.cpp:1")
        self.assertEqual(short.site("/usr/include/c++/16/bits/stl_algo.h:5605"), "/usr/include/c++/16/bits/stl_algo.h:5605")
        self.assertEqual(short.site("__libc_start_call_main:???"), "__libc_start_call_main:???")

    def test_no_root_without_two_call_sites_that_share_a_directory(self):
        self.assertEqual(site_root(runs_of(self, call("/home/u/proj/a.cpp:1") + call("main.cpp:2"))), "")  # one absolute site
        self.assertEqual(site_root(runs_of(self, call("/home/u/a.cpp:1") + call("/opt/x/b.cpp:2"))), "")  # nothing in common
        self.assertEqual(site_root(runs_of(self, call("/usr/include/a.h:1") + call("/usr/include/b.h:2"))), "/usr/include/")
        self.assertEqual(site_root(runs_of(self, call("/usr/include/a.h:1") * 3 + call("/home/u/p/a.cpp:1"))), "")
        self.assertEqual(site_root(runs_of(self, call("a.cpp:1") + call("b.cpp:2"))), "")

    def test_the_billing_sample_has_call_sites_in_standard_headers(self):
        runs = trace.select_latest_run(support.sample("billing.trace")).runs
        sites = set(line.site for run in runs for line in run.lines if line.site)
        self.assertTrue(any(site.startswith("/usr/") for site in sites))
        self.assertEqual(site_root(runs), "/call-stack-logger/tests/tools/samples/")


class ShortenerTest(unittest.TestCase):
    def test_lines_of_the_billing_sample(self):
        runs = trace.select_latest_run(support.sample("billing.trace")).runs
        short = Shortener(runs)
        self.assertTrue(short.names_shortened)
        lines = runs[0].lines
        long_total = sum(len(line.text) for line in lines)
        short_total = sum(len(short.line_text(line)) for line in lines)
        self.assertLess(short_total * 1.8, long_total)  # the lines are roughly half as long
        pending = [line for line in lines if line.status == "pending"]
        innermost = max(pending, key=lambda line: line.depth)
        self.assertRegex(short.body(innermost),
                         r"^price_of\(std::map<std::string, double> const&, std::string const&\)  \(called from: billing\.cpp:\d+\)$")
        self.assertIn("std::__cxx11::basic_string", innermost.text)
        # columns and tree prefix stay as in the file
        self.assertTrue(short.line_text(innermost).startswith(innermost.text[:innermost.body_at]))
        # the directory on a line of its own, since it can be long; then the rest and how to switch it off
        self.assertEqual(short.lines(), ["Call sites are relative to /call-stack-logger/tests/tools/samples/",
                                         "Standard-library type names are in short form. --full-names prints the trace's own text."])

    def test_events_keep_their_message_and_get_short_types_and_sites(self):
        text = (call("/src/app/a.cpp:1") + call("/src/app/b.cpp:2")
                + '[01-01-2026 10:00:00.000] [  throw   ] |  !! throw %s "std::allocator<char> > in /src/app/ stays"  '
                  "(thrown at: /src/app/a.cpp:9)\n" % STRING
                + '[01-01-2026 10:00:00.000] [  throw   ] |  !! throw std::out_of_range "map::at"  '
                  "(thrown at: std::__throw_out_of_range(char const*):???)\n"
                + "[01-01-2026 10:00:00.000] [ terminate] |  !! terminate (no active exception)  "
                  "(std::terminate called at: /src/app/b.cpp:3)\n")
        runs = runs_of(self, text)
        short = Shortener(runs)
        events = [line for line in runs[0].lines if line.is_event]
        self.assertEqual(short.body(events[0]), 'throw std::string "std::allocator<char> > in /src/app/ stays"  (thrown at: a.cpp:9)')
        self.assertEqual(short.body(events[1]), events[1].text[events[1].body_at:])
        self.assertEqual(short.body(events[2]), "terminate (no active exception)  (std::terminate called at: b.cpp:3)")

    def test_a_function_name_in_the_place_of_a_call_site_is_shortened_too(self):
        runs = runs_of(self, call("handler(%s const&):???" % STRING) + call("/a/b/c.cpp:1"))
        short = Shortener(runs)
        self.assertTrue(short.names_shortened)
        self.assertEqual(short.body(runs[0].lines[0]), "f()  (called from: handler(std::string const&):???)")

    def test_nothing_to_shorten_gives_the_trace_text_and_no_note(self):
        runs = runs_of(self, support.README_EXCEPTIONS + support.README_CRASH)
        short = Shortener(runs)
        self.assertEqual(short.lines(), [])
        for run in runs:
            for line in run.lines:
                self.assertEqual(short.line_text(line), line.text)

    def test_full_names_switches_everything_off(self):
        runs = trace.select_latest_run(support.sample("billing.trace")).runs
        short = Shortener(runs, full_names=True)
        self.assertEqual(short.lines(), [])
        self.assertEqual(short.root, "")
        for line in runs[0].lines:
            self.assertEqual(short.line_text(line), line.text)
            self.assertEqual(short.body(line), line.text[line.body_at:])

    def test_every_sample_line_is_rebuilt_exactly_where_nothing_is_shortened(self):
        # the line is put together from its parts again: columns, tree prefix, name, call site
        for name in ("null_deref.trace", "uncaught_exception.trace", "caught_exception.trace",
                     "worker_threads.trace", "exit_from_nested.trace", "billing.trace"):
            for run in trace.select_latest_run(support.sample(name)).runs:
                short = Shortener([run])
                for line in run.lines:
                    rebuilt = short.line_text(line)
                    if short.root:
                        rebuilt = rebuilt.replace("(called from: ", "(called from: " + short.root, 1) if (
                            line.site and line.site.startswith(short.root) and not line.is_event) else rebuilt
                    if not line.is_event and cslg_names.shorten_name(line.name) == line.name:
                        self.assertEqual(rebuilt, line.text)


if __name__ == "__main__":
    unittest.main()
