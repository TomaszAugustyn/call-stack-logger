"""runtime-eyes: tools that read the trace files call-stack-logger writes.

Three readers (cslg_crash_tail, cslg_digest, cslg_to_perfetto) share one
parser (cslg_trace); cli puts them behind one command, mcp_server offers them
to AI tools over the Model Context Protocol.
"""

__version__ = "0.1.0"
