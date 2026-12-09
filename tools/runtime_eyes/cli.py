"""The `runtime-eyes` command: the three trace readers and the MCP server behind one name.

    runtime-eyes crash-tail <trace or directory> [--full-names]
    runtime-eyes digest <trace> [--budget CHARS] [--depth N] [--focus NAME]... [--called-from FILE:LINE]... [--flat] [--count NAME] [--compare] [--only N] [--by-line] [--thread ID] [--frequent N] [--brief] [--full-names]
    runtime-eyes perfetto <trace> [-o OUTPUT]
    runtime-eyes mcp

Each subcommand runs the same code as the plain script of the same name
(cslg_crash_tail.py, cslg_digest.py, cslg_to_perfetto.py); `mcp` starts the
Model Context Protocol server over standard input and output.
"""

import sys

from . import __version__

USAGE = """usage: runtime-eyes <command> [arguments]

Read the trace files a program built with call-stack-logger writes.

commands:
  crash-tail <trace or directory>  what was running when the program ended, and what ended it
  digest <trace> [options]         a shortened call tree that fits a size limit
  perfetto <trace> [-o OUTPUT]     convert the trace for https://ui.perfetto.dev
  mcp                              start the MCP server (stdio) for AI coding tools

`runtime-eyes <command> --help` explains a command's options.
"""


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE, end="")
        return 0
    if argv[0] in ("-V", "--version"):
        print("runtime-eyes %s" % __version__)
        return 0
    command, rest = argv[0], argv[1:]
    if command == "crash-tail":
        from . import cslg_crash_tail
        return cslg_crash_tail.main(rest, prog="runtime-eyes crash-tail")
    if command == "digest":
        from . import cslg_digest
        return cslg_digest.main(rest, prog="runtime-eyes digest")
    if command == "perfetto":
        from . import cslg_to_perfetto
        return cslg_to_perfetto.main(rest, prog="runtime-eyes perfetto")
    if command == "mcp":
        if rest and rest[0] in ("-h", "--help"):
            print("usage: runtime-eyes mcp\n\nStart the runtime-eyes MCP server (stdio transport). The AI tool "
                  "that starts it talks to it over standard input and output; nothing else to configure. "
                  "Needs the mcp package, which the runtime-eyes package installs.")
            return 0
        try:
            from . import mcp_server
        except ImportError as error:
            print("runtime-eyes mcp: the MCP server needs the mcp package (%s); install runtime-eyes with "
                  "pip, pipx or uvx to get it" % error, file=sys.stderr)
            return 2
        return mcp_server.main(rest)
    print("runtime-eyes: unknown command %r\n" % command, file=sys.stderr)
    print(USAGE, end="", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
