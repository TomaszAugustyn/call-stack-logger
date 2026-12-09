# runtime-eyes

Tools that read the trace files a C++ program writes when it is built with
[call-stack-logger](https://github.com/TomaszAugustyn/call-stack-logger). Such
a trace holds every function call of a run as an indented tree, with the file
and line each call was made from, the duration of each call and every
exception. The trace is long; these tools turn it into short answers:

- `runtime-eyes crash-tail <trace or directory>`: what was running when the
  program ended and what ended it. The frames that were still active (the
  `[  pending ]` lines), innermost first, with their call sites and, for a
  frame that was not the first call from its line, which call it was
  (`call 4 from this line`); the `!! terminate` line and the throw before it,
  or how to read the run's exit status when no exception ended it; the last
  30 lines of that thread; one line per other thread. For a run that returned
  normally it says so, and how many exception events the run holds.
- `runtime-eyes digest <trace> [--budget CHARS] [--depth N] [--focus FUNCTION]... [--called-from FILE:LINE]... [--flat] [--count FUNCTION] [--compare] [--only N] [--by-line] [--thread ID] [--frequent N] [--brief]`:
  a call tree shortened by fixed rules to fit a size limit (8000 characters by
  default). Identical adjacent calls fold into one line marked `×N`; pending
  frames, exception events and the frames an exception left are never hidden,
  and an output that is longer than the limit because of them says so. A
  call that was not the first one its caller made from that line says which
  it was (`call 4 from this line`), as in the crash tail.
  `--focus FUNCTION` keeps the paths to the calls whose name contains
  FUNCTION and hides those calls last; the header lists the functions that
  matched, with the number of calls of each. `--focus FUNCTION --flat` prints
  the matching calls as a list and no tree: one line per call in the order
  they were made, with the function each was made in. `--count OTHER` adds
  to each listed call how many calls of another function were made inside
  it, and names the calls from one line whose counts differ (`3, 3, 3, 0`):
  the item of a loop that did something the others did not. `--compare`
  needs no name: it lists every function that ran a different number of
  times inside those calls. `--focus FUNCTION --only N` opens one call of
  the list alone in the tree. `--called-from FILE:LINE` is a focus by call
  site: the calls made from one line, alone or together with `--focus`.
  Both can be given several times: `--focus A --focus B --flat` lists the
  calls of two functions in the order they were made. `--by-line` prints a
  table in place of the tree: what the matching calls called themselves,
  counted by source line, and with `--only N` the order in which that one
  call made its calls, the passes of a loop folded as in `34, (69, 77, 40
  ×3) ×5, 85`. `--frequent N` adds the functions with the most calls and
  their share of the run, which is what a large trace is made of. `--brief`
  leaves out the sentences that explain the form of the output, for the
  calls after the first.
- Both print names and call sites in a short form: `std::string` for the
  `basic_string` spelling a trace holds, containers without their default
  template arguments, call sites relative to the project's directory. A line
  of a program that passes `std::map<std::string, double>` around is then
  about half as long. `--full-names` prints the trace's own text.
- `runtime-eyes perfetto <trace> [-o OUTPUT]`: the run as a Chrome Trace Event
  JSON file, which https://ui.perfetto.dev opens as a zoomable timeline. The
  frames that had not returned when the process ended fade out to the right.
- `runtime-eyes mcp`: an [MCP](https://modelcontextprotocol.io) server that
  offers the same three readers, plus the setup instructions, to AI coding
  tools over standard input and output.

The three readers use Python's standard library only and also run as plain
scripts (`cslg_crash_tail.py`, `cslg_digest.py`, `cslg_to_perfetto.py` in the
`runtime_eyes` folder). They read files and write nothing, except the
`.perfetto.json` file of the exporter. Nothing goes over the network. They
load a whole trace into memory: above 200 MB each says first, on standard
error, how long the read takes and how much memory it needs.

## Install

```bash
pipx install runtime-eyes          # or: pip install runtime-eyes
runtime-eyes crash-tail trace.out
```

`uvx runtime-eyes crash-tail trace.out` runs it without installing anything
permanently. Python 3.10 or newer.

## The MCP server

Four tools: `trace_crash_tail(path, full_names)`, `trace_digest(path, budget,
depth, focus, called_from, flat, count, compare, only, by_line, thread,
frequent, brief, full_names)`,
`trace_to_perfetto(path, output)` and
`tracing_setup()`, which returns the instructions for tracing a CMake project
(how to ask the user first and why, how to trace the project without editing
it, which options to use, where the traces appear, what to do when a trace
is too large, the privacy note, how to remove everything again).

Claude Code:

```bash
claude mcp add --transport stdio runtime-eyes -- uvx runtime-eyes mcp
```

VS Code (`.vscode/mcp.json` in the workspace, or the user `mcp.json` opened with
**MCP: Open User Configuration**):

```json
{
  "servers": {
    "runtime-eyes": {
      "type": "stdio",
      "command": "uvx",
      "args": ["runtime-eyes", "mcp"]
    }
  }
}
```

Cursor (`.cursor/mcp.json` in the project, or `~/.cursor/mcp.json`) and Claude
Desktop (`claude_desktop_config.json`, opened from **Settings → Developer → Edit
Config**):

```json
{
  "mcpServers": {
    "runtime-eyes": {
      "command": "uvx",
      "args": ["runtime-eyes", "mcp"]
    }
  }
}
```

Claude Desktop needs the full path of `uvx` in `"command"` when it is not on
the PATH the desktop app sees (`which uvx`).

## The Claude Code skill

The same tools are a Claude Code plugin, installed from the library's
repository:

```bash
claude plugin marketplace add TomaszAugustyn/call-stack-logger
claude plugin install runtime-eyes@call-stack-logger
```

The skill tells Claude Code when to use the scripts, how to read `[  pending ]`,
`!!`, `!_` and `~_`, and how to trace a CMake project with call-stack-logger.
It tells Claude Code to ask the user first, and to trace the project without
editing it where that works.

One permission comes with the skill, and it is in its header for everyone to
see (`allowed-tools` in `skills/runtime-eyes/SKILL.md`): while the skill is in
use, Claude Code runs the two readers, `cslg_crash_tail.py` and
`cslg_digest.py`, without asking first. They open the trace for reading and
print text. The exporter, which writes a file, and every other command are
asked for as usual. The permission needs the plugin: in a copy of the skill
that lies in a skills folder, Claude Code asks before the readers too. From
a checkout of the repository, `claude --plugin-dir <checkout>/tools` loads
the plugin for one session.

## Privacy

A trace holds function names, file paths and the messages of thrown
exceptions. An AI agent that reads it sends what it reads to its model
provider.

## License

runtime-eyes (the scripts, the skill and the server) is MIT-licensed,
copyright Tomasz Augustyn. call-stack-logger itself stays under the GNU AGPLv3,
with a commercial license as the alternative.

<!-- mcp-name: io.github.TomaszAugustyn/runtime-eyes -->
