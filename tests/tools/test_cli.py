"""Tests of the command-line entry points: the plain scripts and `runtime-eyes`."""

import os
import shutil
import subprocess
import sys
import unittest

import support
from runtime_eyes.cslg_crash_tail import crash_tail
from runtime_eyes.cslg_digest import digest

SCRIPTS = os.path.join(support.TOOLS, "runtime_eyes")


def run(args, **kwargs):
    kwargs.setdefault("cwd", support.TOOLS)
    return subprocess.run([sys.executable] + args, capture_output=True, text=True, **kwargs)


class PlainScriptsTest(unittest.TestCase):
    def test_scripts_run_without_the_package(self):
        sample = support.sample("null_deref.trace")
        result = run([os.path.join(SCRIPTS, "cslg_crash_tail.py"), sample], cwd=support.make_tempdir(self))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.rstrip("\n"), crash_tail(sample))
        result = run([os.path.join(SCRIPTS, "cslg_digest.py"), sample, "--budget", "2000"], cwd=support.make_tempdir(self))
        self.assertEqual(result.stdout.rstrip("\n"), digest(sample, 2000))
        directory = support.make_tempdir(self)
        result = run([os.path.join(SCRIPTS, "cslg_to_perfetto.py"), sample, "-o", os.path.join(directory, "x.json")])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.exists(os.path.join(directory, "x.json")))

    def test_plain_scripts_leave_nothing_behind(self):
        # Python would cache the modules a script imports in a __pycache__ folder next to it
        directory = support.make_tempdir(self)
        for name in os.listdir(SCRIPTS):
            if name.endswith(".py"):
                shutil.copy(os.path.join(SCRIPTS, name), directory)
        environment = dict((k, v) for k, v in os.environ.items() if not k.startswith("PYTHON"))
        sample = support.sample("billing.trace")
        out = os.path.join(support.make_tempdir(self), "b.json")
        for arguments in (["cslg_crash_tail.py", sample], ["cslg_digest.py", sample, "--focus", "price_of"],
                          ["cslg_to_perfetto.py", sample, "-o", out]):
            result = run([os.path.join(directory, arguments[0])] + arguments[1:], env=environment,
                         cwd=support.make_tempdir(self))
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(n for n in os.listdir(directory) if not n.endswith(".py")), [])
        self.assertTrue(os.path.exists(out))  # the one file a script writes, where it was told to

    def test_help_explains_every_option(self):
        for script, options in (("cslg_crash_tail.py", ["path", "--full-names"]),
                                ("cslg_digest.py", ["--budget", "--depth", "--focus", "--called-from", "--flat", "--count", "--compare", "--only",
                                                    "--by-line", "--thread", "--slowest", "--frequent", "--brief", "--full-names"]),
                                ("cslg_to_perfetto.py", ["-o", "millisecond"])):
            result = run([os.path.join(SCRIPTS, script), "--help"])
            self.assertEqual(result.returncode, 0)
            for option in options:
                self.assertIn(option, result.stdout, script)

    def test_a_focus_by_call_site_on_the_command_line(self):
        sample = support.sample("billing.trace")
        site = [line for line in digest(sample).splitlines() if "(called from: " in line][-1]
        site = site.rsplit("(called from: ", 1)[1].split(")")[0].split(",")[0]
        result = run([os.path.join(SCRIPTS, "cslg_digest.py"), sample, "--called-from", site, "--flat"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.rstrip("\n"), digest(sample, called_from=site, flat=True))
        self.assertIn("Focus on calls made from %r: " % site, result.stdout)
        # a focus given twice takes the calls of both functions, in one list
        result = run([os.path.join(SCRIPTS, "cslg_digest.py"), sample, "--focus", "price_of", "--focus", "order_total", "--flat"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.rstrip("\n"), digest(sample, focus=["price_of", "order_total"], flat=True))
        self.assertIn("Focus on calls whose name contains 'price_of' or 'order_total': 12 matching calls of 2 functions:", result.stdout)
        # an option that takes one text says so when it is given twice: argparse would drop the first without a word
        result = run([os.path.join(SCRIPTS, "cslg_digest.py"), sample, "--focus", "price_of", "--flat", "--count", "line_total",
                      "--count", "order_total"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("--count was given twice and takes one text", result.stderr)
        # the table of what one call called itself, by source line
        result = run([os.path.join(SCRIPTS, "cslg_digest.py"), sample, "--focus", "order_total", "--only", "3", "--by-line"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.rstrip("\n"), digest(sample, focus="order_total", only=3, by_line=True))
        self.assertIn("\nIt made 3 calls itself, by source line:\n", result.stdout)
        result = run([os.path.join(SCRIPTS, "cslg_digest.py"), sample, "--focus", "order_total", "--flat", "--brief"])
        self.assertEqual(result.stdout.rstrip("\n"), digest(sample, focus="order_total", flat=True, brief=True))
        self.assertEqual(result.stdout.splitlines()[1], "Focus on calls whose name contains 'order_total': 4 matching calls")
        result = run([os.path.join(SCRIPTS, "cslg_digest.py"), sample, "--by-line"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("--by-line prints a table for the calls that a focus matches", result.stderr)
        # a list needs a focus of one kind or the other
        result = run([os.path.join(SCRIPTS, "cslg_digest.py"), sample, "--flat"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("give --focus FUNCTION or --called-from FILE:LINE as well", result.stderr)

    def test_errors_go_to_stderr_with_exit_code_2(self):
        result = run([os.path.join(SCRIPTS, "cslg_crash_tail.py"), "/no/such/trace.out"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("no such file", result.stderr)
        self.assertEqual(result.stdout, "")


class RuntimeEyesCommandTest(unittest.TestCase):
    def test_subcommands_run_the_same_code(self):
        sample = support.sample("uncaught_exception.trace")
        result = run(["-m", "runtime_eyes.cli", "crash-tail", sample])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.rstrip("\n"), crash_tail(sample))
        result = run(["-m", "runtime_eyes.cli", "digest", sample, "--depth", "2"])
        self.assertEqual(result.stdout.rstrip("\n"), digest(sample, depth=2))
        billing = support.sample("billing.trace")
        result = run(["-m", "runtime_eyes.cli", "digest", billing, "--full-names"])
        self.assertEqual(result.stdout.rstrip("\n"), digest(billing, full_names=True))
        result = run(["-m", "runtime_eyes.cli", "crash-tail", billing, "--full-names"])
        self.assertEqual(result.stdout.rstrip("\n"), crash_tail(billing, full_names=True))
        directory = support.make_tempdir(self)
        result = run(["-m", "runtime_eyes.cli", "perfetto", sample, "-o", os.path.join(directory, "u.json")])
        self.assertIn("Wrote", result.stdout)

    def test_usage_and_version(self):
        result = run(["-m", "runtime_eyes.cli"])
        self.assertEqual(result.returncode, 0)
        for command in ("crash-tail", "digest", "perfetto", "mcp"):
            self.assertIn(command, result.stdout)
        self.assertIn("runtime-eyes 0.1.0", run(["-m", "runtime_eyes.cli", "--version"]).stdout)
        result = run(["-m", "runtime_eyes.cli", "digest", "--help"])
        self.assertIn("runtime-eyes digest", result.stdout)
        self.assertEqual(run(["-m", "runtime_eyes.cli", "mcp", "--help"]).returncode, 0)
        result = run(["-m", "runtime_eyes.cli", "frobnicate"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown command", result.stderr)


if __name__ == "__main__":
    unittest.main()
