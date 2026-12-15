"""The runtime-eyes MCP server: the three trace readers and the setup text as tools.

    runtime-eyes mcp          # from the installed package
    uvx runtime-eyes mcp      # straight from PyPI

Talks to the AI tool over standard input and output (the "stdio" transport of the
Model Context Protocol) with the official MCP Python SDK. Four tools, each a thin
wrapper around the same functions the command-line scripts run: trace_crash_tail,
trace_digest, trace_to_perfetto and tracing_setup. Read-only, apart from the
.perfetto.json file the exporter writes; no command is run, nothing goes over the
network.
"""

from importlib import resources

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__, cslg_crash_tail, cslg_digest, cslg_to_perfetto
from .cslg_trace import TraceError

INSTRUCTIONS = (
    "Tools for the trace files a C++ program built with call-stack-logger writes "
    "(trace.out and trace.out_tid_<id> for worker threads; every run appends). Start "
    "with trace_crash_tail when a program crashed, aborted or exited unexpectedly; use "
    "trace_digest to see the flow of a run; use these tools instead of reading whole "
    "trace files. tracing_setup explains how to build a traced binary of a CMake "
    "project, without editing the project where that is possible, and must be followed "
    "before the project is configured for tracing."
)

server = MCPServer(
    name="runtime-eyes",
    title="runtime-eyes: call-stack-logger traces",
    instructions=INSTRUCTIONS,
    website_url="https://github.com/TomaszAugustyn/call-stack-logger",
    version=__version__,
)

# What each tool declares about its effects. Without a declaration the protocol's defaults
# apply: a tool that may change or delete things and may reach the network.
ONLY_READS = ToolAnnotations(read_only_hint=True, open_world_hint=False)
# destructive: an output file that exists already is replaced
WRITES_A_FILE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


def _run(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except TraceError as error:
        raise ToolError(str(error)) from None


@server.tool(annotations=ONLY_READS)
def trace_crash_tail(path: str, full_names: bool = False) -> str:
    """What was running when a program traced with call-stack-logger ended, and what ended it.

    Returns, for the most recent run of the trace: the frames still active at the end
    (`[  pending ]`), innermost first, each with its call site and, when it was not the
    first call from that line, with `call N from this line` (a count of calls: check the
    loop in the source before naming an input item); the `!! terminate` line
    and the last throw before it, if an exception ended the program; the last 30 lines
    of that thread; one line per other thread. The trace does not record a signal or an
    exit code: when no exception ended the run, the output says how to read the run's
    exit status. A run that returned normally gets one sentence and, if it holds
    exception events, their count and the last one; if it holds none, it says so. For a directory: one such block per trace whose latest run ended with
    frames active, then one line per trace that returned normally. Use it first when a
    traced program crashed, aborted, hit a failed assert or exited unexpectedly. `path`:
    a trace file (trace.out, or a worker file trace.out_tid_<id>) or a directory of
    trace files. Standard-library type names are printed in short form (std::string,
    no default template arguments) and call sites relative to the project's directory;
    `full_names` prints both exactly as in the trace.
    """
    return _run(cslg_crash_tail.crash_tail, path, full_names)


@server.tool(annotations=ONLY_READS)
def trace_digest(
    path: str,
    budget: int = 8000,
    depth: int | None = None,
    focus: str | list[str] | None = None,
    called_from: str | list[str] | None = None,
    flat: bool = False,
    count: str | None = None,
    compare: bool = False,
    only: int | None = None,
    by_line: bool = False,
    thread: int | None = None,
    frequent: int | None = None,
    brief: bool = False,
    full_names: bool = False,
) -> str:
    """A shortened call tree of the most recent run of a call-stack-logger trace, within a size limit.

    One tree per thread, main thread first, at most `budget` characters (default 8000).
    A call that was not the first one its caller made from that line says which it was
    (`call 4 from this line`): a count of calls, which tells the passes of a loop apart.
    Adjacent identical calls are folded into one line marked xN; a subtree more than
    `depth` levels below the root line becomes one summary line; `focus` keeps only the
    paths to calls whose name
    contains that text, with their subtrees, and hides those calls last when the budget
    is tight (a summary line that stands for some of them says how many). When `focus`
    matches several functions, the header lists them with their counts: choose the
    narrowest name, a name with its class works. `focus` can also be a list of such
    texts: the calls of each of them, which with `flat` gives one list of the calls of
    several functions in the order they were made; a text that matches nothing by
    itself is named in the header. `called_from` is a focus by call site,
    `file.cpp:187` as the output writes it in `(called from: ...)`: the calls made from
    that line, whatever they call, or a list of such places; with `focus`, the calls
    that match both. What is said of `focus` here holds for either. `flat`, with a focus, returns the
    matching calls as a list and no tree: one line per call in the order they were
    made, with the function each was made in and which call from its line that was.
    `count`, with `flat`, is a part of another function's name: each listed call then
    says how many calls of that function were made inside it, and the lines in front of
    the list name the calls from one line whose counts differ (`3, 3, 3, 0`). Put the
    focus on a function that runs once per item and count a function it calls.
    `compare`, with `flat`, needs no name: for the same calls from one line it lists
    every function that ran a different number of times inside them, with one count
    per call, and exception events the same way; what differs in the fewest calls
    comes first, and of that what did not run at all in some of them.
    `only`, with a focus and without `flat`, is a number of that list: the tree then
    has that one call as its focus and shows the path to it and what it did inside.
    `by_line`, with a focus and without `flat`, returns a table in place of the tree:
    what the matching calls called themselves, counted by the source line each call
    was made from, with one count per matching call of a function. With `only` it is
    the table of that one call and the order of its calls, in which equal passes of a
    loop are folded, as in `34, (69, 77, 40 x3) x5, 85`: the path the call took
    through its function. Only traced calls are counted.
    `thread` shows one thread (the thread ID from the file's header). Frames still
    pending, exception events and frames an exception or longjmp left are never hidden;
    an output that is longer than `budget` because of them says so. The last line says
    what was hidden. `frequent` adds a list of that many functions with the most calls
    and each one's share of the run: what a large trace is made of; tracing_setup says
    how to leave such functions out of the tracing. Use
    it to see what a run did instead of reading the whole trace file. `brief` leaves
    out the sentences that explain the form of the output and are the same for every
    trace (the notes under the first line, the paragraph in front of a list, of a
    comparison and of a table): pass it once you have read an output of that form.
    What the output says about the trace stays. For a directory
    it lists the trace files and asks for one. Standard-library type names are printed
    in short form and call sites relative to the project's directory; `full_names`
    prints both exactly as in the trace.
    """
    return _run(cslg_digest.digest, path, budget, depth, focus, thread, None, full_names, flat, count, only,
                called_from, compare, frequent, by_line, brief)


@server.tool(annotations=WRITES_A_FILE)
def trace_to_perfetto(path: str, output: str | None = None) -> str:
    """Convert the most recent run of a call-stack-logger trace into a timeline file for https://ui.perfetto.dev.

    Writes Chrome Trace Event JSON with one track per thread (`output`, default
    `<trace>.perfetto.json` next to the trace) and returns the path of the written file
    with a one-line summary. The user opens the file in the browser at ui.perfetto.dev
    for a zoomable timeline. Times are approximate below one millisecond: the trace's
    timestamps have millisecond resolution; durations are exact. The frames that had not
    returned when the process ended are drawn fading out to the right. This is the only
    tool that writes a file.
    """
    return _run(cslg_to_perfetto.to_perfetto, path, output)


@server.tool(annotations=ONLY_READS)
def tracing_setup() -> str:
    """How to trace a C++ program with call-stack-logger: the steps an agent follows before changing any build file.

    Returns the setup text of the runtime-eyes skill: how to build a traced binary of a
    CMake project, without editing any of its files or with a block in its CMake file
    (and why to ask the user first: AGPLv3 license, diagnostic build), which build
    options to switch on, what to do when the traced run ends differently from the
    user's or the trace is too large, where the trace files appear and how to choose the output file, the privacy
    note, and how to remove everything again. Call it when a C++ program should be
    traced and has no call-stack-logger yet.
    """
    return resources.files(__package__).joinpath("setup.md").read_text(encoding="utf-8")


def main(argv=None):
    """Run the server over standard input and output until the client closes the pipe."""
    if argv and argv[0] in ("-h", "--help"):
        print("usage: runtime-eyes mcp\n\nStart the runtime-eyes MCP server (stdio transport). The AI tool that "
              "starts it talks to it over standard input and output; nothing else to configure.")
        return 0
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
