"""Tests that the skill's text and the tools it describes say the same thing.

The skill (tools/skills/runtime-eyes/SKILL.md) is a text an AI agent follows;
nothing runs it, so nothing fails when a script gets a new option or a section
of the setup text gets another name. These tests fail then.
"""

import os
import re
import subprocess
import sys
import unittest

import support

SKILL = os.path.join(support.TOOLS, "skills", "runtime-eyes", "SKILL.md")
SCRIPTS = os.path.join(support.TOOLS, "runtime_eyes")
ROOT = "${CLAUDE_PLUGIN_ROOT}/runtime_eyes/"


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def frontmatter_and_body():
    text = read(SKILL)
    assert text.startswith("---\n")
    head, _, body = text[4:].partition("\n---\n")
    return head, body


class SkillTextTest(unittest.TestCase):
    def test_only_the_two_readers_run_without_a_question(self):
        head, body = frontmatter_and_body()
        self.assertIn("\nallowed-tools:\n", "\n" + head + "\n")
        rules = re.findall(r"^  - (.+)$", head.split("allowed-tools:\n", 1)[1], re.M)
        self.assertEqual(rules, ["Bash(python3 %scslg_crash_tail.py *)" % ROOT,
                                 "Bash(python3 %scslg_digest.py *)" % ROOT])
        # the exporter writes a file wherever -o points: it must go on asking
        self.assertNotIn("cslg_to_perfetto", head)
        self.assertNotIn("Write", head)
        self.assertNotIn("Edit", head)
        for rule in rules:
            self.assertRegex(rule, r"^Bash\(python3 \S+\.py \*\)$")  # one script each, nothing wider
            command = rule[len("Bash("):-len(" *)")]
            # the body shows the command with the very text the rule begins with
            self.assertIn("\n" + command + " ", body)

    def test_the_plugin_variable_stands_only_where_a_path_is_wanted(self):
        # Claude Code replaces the variable everywhere in the text, also in a sentence about the
        # variable itself: "If <the plugin's folder> is not replaced by a path ..." is what an
        # agent then reads.
        _, body = frontmatter_and_body()
        places = [m.start() for m in re.finditer(re.escape("${CLAUDE_PLUGIN_ROOT}"), body)]
        self.assertEqual(len(places), 4)  # the three command lines and the path of the setup text
        for at in places:
            self.assertTrue(body.startswith(ROOT, at), body[at:at + 60])

    def test_the_two_readers_only_read(self):
        # what the permission above rests on: no reader, and nothing a reader imports, writes or starts anything
        for name in ("cslg_crash_tail.py", "cslg_digest.py", "cslg_trace.py", "cslg_names.py"):
            source = read(os.path.join(SCRIPTS, name))
            for writes in ("os.open", "os.remove", "os.unlink", "os.rename", "shutil", "subprocess", "socket",
                           "urllib", "os.system", "os.popen", "tempfile", ".write("):
                self.assertNotIn(writes, source, name)
            for mode in re.findall(r"\bopen\([^)]*\)", source):
                self.assertRegex(mode, r"""open\(path, "r", """, name)
            imported = set(re.findall(r"^\s*(?:from \. )?import (\w+)", source, re.M))
            imported |= set(re.findall(r"^\s*from (\w+) import", source, re.M))
            self.assertLessEqual(imported, {"argparse", "os", "sys", "re", "datetime", "cslg_trace", "cslg_names"}, name)

    def test_every_script_and_option_the_skill_names_exists(self):
        _, body = frontmatter_and_body()
        synopsis = re.findall(r"^python3 \$\{CLAUDE_PLUGIN_ROOT\}/runtime_eyes/(\w+\.py)(.*)$", body, re.M)
        self.assertEqual([name for name, _ in synopsis], ["cslg_crash_tail.py", "cslg_digest.py", "cslg_to_perfetto.py"])
        for name, arguments in synopsis:
            script = os.path.join(SCRIPTS, name)
            self.assertTrue(os.path.isfile(script), name)
            result = subprocess.run([sys.executable, script, "--help"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, name)
            in_skill = set(re.findall(r"\[(--?[a-z][a-z-]*)", arguments))
            # the first spelling of every option in the help's list (`-o OUTPUT, --output OUTPUT` -> `-o`)
            in_help = set(re.findall(r"^  (--?[a-z][a-z-]*)", result.stdout, re.M)) - {"-h"}
            self.assertEqual(in_skill, in_help, "%s: the skill's synopsis and the script's options differ" % name)
        for name in re.findall(r"`(cslg_\w+\.py)`", body):
            self.assertTrue(os.path.isfile(os.path.join(SCRIPTS, name)), name)

    def test_the_sections_of_the_setup_text_the_skill_points_to_exist(self):
        _, body = frontmatter_and_body()
        setup = read(os.path.join(SCRIPTS, "setup.md"))
        headings = set(re.findall(r"^## (.+)$", setup, re.M))
        self.assertIn("No trace, or an empty one", headings)
        # wherever the skill's lines happen to break
        self.assertIn('"No trace, or an empty one"', " ".join(body.split()))
        # the digest's list of the most frequent functions sends its reader to a section by name, and so does the skill
        from runtime_eyes import cslg_digest
        self.assertIn(cslg_digest.SETUP_SECTION_ON_SIZE, headings)
        self.assertIn('"%s"' % cslg_digest.SETUP_SECTION_ON_SIZE, " ".join(body.split()))
        # the setup text names its own sections in quotes in the numbered steps
        steps = setup.split("## The whole job, in order", 1)[1].split("\n## ", 1)[0]
        named = re.findall(r'\("([^"]+)"\)|see "([^"]+)"', steps.replace("\n   ", " "))
        named = [a or b for a, b in named]
        self.assertGreaterEqual(len(named), 5)
        for name in named:
            self.assertIn(name, headings)

    def test_what_the_tools_print_is_what_the_skill_explains(self):
        _, body = frontmatter_and_body()
        from runtime_eyes import cslg_crash_tail
        self.assertIn("`call N from this line`", body)
        self.assertIn("call N from this line", cslg_crash_tail.CALL_COUNT_LEGEND)
        self.assertIn("`What ended it`", body)
        self.assertIn("exit status", cslg_crash_tail.ENDED_WITHOUT_TERMINATE[1])
        self.assertIn("`N of them matching`", body)
        self.assertIn("--full-names", body)
        # a line deeper than the 256 levels the library draws (cslg_trace.MAX_DRAWN_DEPTH)
        self.assertIn("`(depth N)`", body)
        self.assertIn("256 levels", " ".join(body.split()))


if __name__ == "__main__":
    unittest.main()
