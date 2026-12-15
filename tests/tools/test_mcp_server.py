"""Tests of the MCP server: four tools, the same text as the scripts, a stdio round trip."""

import asyncio
import os
import sys
import unittest

import support

try:
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    from runtime_eyes import mcp_server
except ImportError:  # the SDK is not installed: the scripts work without it
    Client = None

from runtime_eyes.cslg_crash_tail import crash_tail
from runtime_eyes.cslg_digest import digest
from runtime_eyes.cslg_to_perfetto import to_perfetto

EXPECTED_TOOLS = ["trace_crash_tail", "trace_digest", "trace_to_perfetto", "tracing_setup"]


def run(coroutine):
    return asyncio.run(coroutine)


@unittest.skipIf(Client is None, "the mcp package is not installed")
class McpServerTest(unittest.TestCase):
    def setUp(self):
        self.dir = support.make_tempdir(self)

    def test_exactly_four_tools_with_descriptions(self):
        async def check():
            async with Client(mcp_server.server) as client:
                tools = (await client.list_tools()).tools
                self.assertEqual(sorted(t.name for t in tools), sorted(EXPECTED_TOOLS))
                for tool in tools:
                    self.assertTrue(tool.description and len(tool.description) > 40, tool.name)
                schemas = dict((t.name, t.input_schema) for t in tools)
                self.assertEqual(schemas["trace_crash_tail"]["required"], ["path"])
                self.assertEqual(sorted(schemas["trace_crash_tail"]["properties"]), ["full_names", "path"])
                self.assertEqual(sorted(schemas["trace_digest"]["properties"]),
                                 ["brief", "budget", "by_line", "called_from", "compare", "count", "depth", "flat", "focus",
                                  "frequent", "full_names", "only", "path", "thread"])
                self.assertEqual(sorted(schemas["trace_to_perfetto"]["properties"]), ["output", "path"])
                self.assertEqual(schemas["tracing_setup"].get("properties", {}), {})
        run(check())

    def test_every_tool_declares_whether_it_writes(self):
        async def check():
            async with Client(mcp_server.server) as client:
                declared = dict((t.name, t.annotations) for t in (await client.list_tools()).tools)
                self.assertNotIn(None, declared.values())
                writers = [name for name, hints in declared.items() if hints.read_only_hint is not True]
                self.assertEqual(writers, ["trace_to_perfetto"])
                self.assertIs(declared["trace_to_perfetto"].read_only_hint, False)
                self.assertIs(declared["trace_to_perfetto"].destructive_hint, True)  # it replaces an existing file
                for name, hints in declared.items():
                    self.assertIs(hints.open_world_hint, False, name)  # no tool uses the network
        run(check())

    def test_tools_return_the_scripts_text(self):
        sample = support.sample("worker_threads.trace")
        out = os.path.join(self.dir, "w.json")
        expected_perfetto = to_perfetto(sample, out)
        # a call site of the sample, as the digest prints it
        site = [line for line in digest(sample).splitlines() if "(called from: " in line][-1]
        site = site.rsplit("(called from: ", 1)[1].split(")")[0].split(",")[0]

        async def check():
            async with Client(mcp_server.server) as client:
                result = await client.call_tool("trace_crash_tail", {"path": sample})
                self.assertFalse(result.is_error)
                self.assertEqual(result.content[0].text, crash_tail(sample))
                tid = support.worker_tids("worker_threads.trace")[1]
                result = await client.call_tool("trace_digest", {"path": sample, "budget": 3000, "thread": tid})
                self.assertEqual(result.content[0].text, digest(sample, 3000, None, None, tid))
                result = await client.call_tool("trace_digest", {"path": sample})
                self.assertEqual(result.content[0].text, digest(sample))
                result = await client.call_tool("trace_digest", {"path": sample, "focus": "process_chunk", "flat": True})
                self.assertEqual(result.content[0].text, digest(sample, focus="process_chunk", flat=True))
                result = await client.call_tool("trace_digest", {"path": sample, "focus": ["process_chunk", "check_chunk"],
                                                                 "flat": True})
                self.assertEqual(result.content[0].text, digest(sample, focus=["process_chunk", "check_chunk"], flat=True))
                self.assertIn("'process_chunk' or 'check_chunk': 20 matching calls of 2 functions:", result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": sample, "flat": True})
                self.assertTrue(result.is_error)  # a list of matches needs something to match
                self.assertIn("give a focus as well", result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": sample, "focus": "process_chunk", "flat": True,
                                                                 "count": "check_chunk"})
                self.assertEqual(result.content[0].text, digest(sample, focus="process_chunk", flat=True, count="check_chunk"))
                result = await client.call_tool("trace_digest", {"path": sample, "focus": "process_chunk", "flat": True,
                                                                 "compare": True})
                self.assertEqual(result.content[0].text, digest(sample, focus="process_chunk", flat=True, compare=True))
                self.assertIn("\nCompared: ", result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": sample, "focus": "process_chunk", "count": "check_chunk"})
                self.assertTrue(result.is_error)  # the count is a column of the list
                self.assertIn("give a focus and flat as well", result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": sample, "called_from": site, "flat": True})
                self.assertEqual(result.content[0].text, digest(sample, called_from=site, flat=True))
                self.assertIn("Focus on calls made from %r: " % site, result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": sample, "focus": "process_chunk", "only": 9})
                self.assertEqual(result.content[0].text, digest(sample, focus="process_chunk", only=9))
                result = await client.call_tool("trace_digest", {"path": sample, "focus": "process_chunk", "only": 11})
                self.assertTrue(result.is_error)  # the run has ten such calls
                self.assertIn("so `only` is a number from 1 to 10", result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": sample, "focus": "process_chunk", "only": 9,
                                                                 "by_line": True})
                self.assertEqual(result.content[0].text, digest(sample, focus="process_chunk", only=9, by_line=True))
                self.assertIn("\nIt made 2 calls itself, by source line:\n", result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": sample, "focus": "process_chunk", "flat": True,
                                                                 "brief": True})
                self.assertEqual(result.content[0].text, digest(sample, focus="process_chunk", flat=True, brief=True))
                self.assertNotIn("one line each", result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": sample, "by_line": True})
                self.assertTrue(result.is_error)  # a table of the calls that a focus matches
                self.assertIn("give a focus, and no flat", result.content[0].text)
                billing = support.sample("billing.trace")
                result = await client.call_tool("trace_digest", {"path": billing, "frequent": 3})
                self.assertEqual(result.content[0].text, digest(billing, frequent=3))
                self.assertIn("\nThe 3 most frequent of the ", result.content[0].text)
                result = await client.call_tool("trace_digest", {"path": billing, "full_names": True})
                self.assertEqual(result.content[0].text, digest(billing, full_names=True))
                self.assertIn("std::__cxx11::basic_string", result.content[0].text)
                result = await client.call_tool("trace_crash_tail", {"path": billing, "full_names": True})
                self.assertEqual(result.content[0].text, crash_tail(billing, full_names=True))
                result = await client.call_tool("trace_crash_tail", {"path": billing})
                self.assertEqual(result.content[0].text, crash_tail(billing))
                self.assertNotIn("std::__cxx11::basic_string", result.content[0].text)
                result = await client.call_tool("trace_to_perfetto", {"path": sample, "output": out})
                self.assertEqual(result.content[0].text, expected_perfetto)
                result = await client.call_tool("tracing_setup", {})
                with open(os.path.join(support.TOOLS, "runtime_eyes", "setup.md"), encoding="utf-8") as handle:
                    self.assertEqual(result.content[0].text, handle.read())
        run(check())

    def test_clear_errors(self):
        async def check():
            async with Client(mcp_server.server) as client:
                result = await client.call_tool("trace_crash_tail", {"path": os.path.join(self.dir, "none.trace")})
                self.assertTrue(result.is_error)
                self.assertIn("no such file", result.content[0].text)
                text = support.write(self.dir, "notes.txt", "not a trace at all\n")
                result = await client.call_tool("trace_digest", {"path": text})
                self.assertTrue(result.is_error)
                self.assertIn("is not a call-stack-logger trace", result.content[0].text)
        run(check())

    def test_stdio_round_trip_like_an_ai_tool(self):
        params = StdioServerParameters(command=sys.executable, args=["-m", "runtime_eyes.cli", "mcp"], cwd=support.TOOLS)
        sample = support.sample("exit_from_nested.trace")

        async def check():
            async with Client(params) as client:
                tools = (await client.list_tools()).tools
                self.assertEqual(sorted(t.name for t in tools), sorted(EXPECTED_TOOLS))
                result = await client.call_tool("trace_crash_tail", {"path": sample})
                self.assertEqual(result.content[0].text, crash_tail(sample))
        run(check())


if __name__ == "__main__":
    unittest.main()
