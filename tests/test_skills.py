import argparse
import json
import os
import re

from helpers import PLUGIN, TmpCase

from werk import cli, plan

SKILLS = ("new", "adopt", "make", "doctor", "status", "tools", "learn", "review")
HEADINGS = ("## Reads", "## Produces", "## Done when", "## Stop and ask when")
MAX_BYTES = 8000
EM_DASH = chr(0x2014)
MUST_NAME = {
    "new": ("ws new", "--dry-run", "ws doctor", "existing_docs", "project scope"),
    "adopt": ("ws new --adopt",),
    "make": ("ws make", "empty or taken"),
    "doctor": ("ws doctor",),
    "tools": ("ask", "_meta/workspace.json"),
    "learn": ("ws make check", "_shared/preferences.md", "diff"),
    "review": ("ws check", "--pass", "--fail", "own words"),
    "status": ("ws brief", "/werk:review"),
}


def read(name):
    with open(os.path.join(PLUGIN, "skills", name, "SKILL.md"), encoding="utf-8") as handle:
        return handle.read()


def real_commands():
    """The sub-commands of ws, taken from the program itself."""
    for action in cli.build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    raise AssertionError("ws has no sub-commands")


def frontmatter(text):
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return dict(line.split(": ", 1) for line in match.group(1).splitlines()) if match else {}


class SkillsTest(TmpCase):
    def test_all_skills_exist(self):
        for name in SKILLS:
            with self.subTest(skill=name):
                self.assertTrue(os.path.isfile(os.path.join(PLUGIN, "skills", name, "SKILL.md")))
        self.assertEqual(sorted(os.listdir(os.path.join(PLUGIN, "skills"))), sorted(SKILLS))

    def test_each_has_frontmatter_name_and_description(self):
        for name in SKILLS:
            with self.subTest(skill=name):
                front = frontmatter(read(name))
                self.assertEqual(front.get("name"), name)
                self.assertRegex(front.get("description", ""), r'^"[^"]+"$')

    def test_each_has_four_headings_in_order(self):
        for name in SKILLS:
            with self.subTest(skill=name):
                lines = read(name).splitlines()
                places = [lines.index(heading) for heading in HEADINGS]
                self.assertEqual(places, sorted(places))
                self.assertIn("## Steps", lines)
                self.assertLess(lines.index("## Steps"), places[0])

    def test_each_under_8000_bytes(self):
        for name in SKILLS:
            with self.subTest(skill=name):
                self.assertLess(len(read(name).encode("utf-8")), MAX_BYTES)

    def test_no_skill_names_a_command_ws_does_not_have(self):
        real = real_commands()
        for name in SKILLS:
            with self.subTest(skill=name):
                named = set(re.findall(r"(?<![\w/.-])ws ([a-z][\w-]*)", read(name)))
                self.assertEqual(named - real, set())

    def test_no_bare_werk_command(self):
        for name in SKILLS:
            with self.subTest(skill=name):
                text = read(name)
                code = re.findall(r"`([^`\n]+)`", text)
                code += [line for line in text.splitlines() if line.startswith("    ")]
                for piece in code:
                    self.assertNotRegex(piece.strip(), r"^(\$ )?werk(\s|$)")
                self.assertNotRegex(text, r"\|\s*werk\s")

    def test_each_skill_names_its_commands(self):
        for name, wanted in MUST_NAME.items():
            for phrase in wanted:
                with self.subTest(skill=name, phrase=phrase):
                    self.assertIn(phrase, read(name))

    def test_no_em_dash(self):
        for name in SKILLS:
            with self.subTest(skill=name):
                self.assertNotIn(EM_DASH, read(name))

    def test_new_asks_kit_questions_before_proposing_stages(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        self.assertLess(steps.index("kit's own questions"), steps.index("Turn the answers into stages"))

    def test_new_decides_git_with_rev_parse_and_branches(self):
        text = read("new")
        self.assertIn("rev-parse --is-inside-work-tree", text)
        self.assertNotIn(".git folder", text)
        self.assertIn("switch -c", text)
        self.assertIn("never build on the default branch", text.lower())

    def test_new_passes_an_absolute_dir_and_changes_folder_after_the_build(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        preview = next(line for line in steps.splitlines() if "--dry-run" in line)
        build = next(line for line in steps.splitlines() if "Build. Run" in line)
        self.assertIn('--dir "<absolute path>" --dry-run', preview)
        self.assertIn('--dir "<absolute path>"', build)
        self.assertIn('git -C "<absolute path>"', steps)
        self.assertNotRegex(steps, r'(?<!")<(absolute path|plan)>|<(absolute path|plan)>(?!")')
        self.assertGreater(steps.index("change into the folder"), steps.index(build))

    def test_new_and_tools_read_the_kit_with_the_read_tool(self):
        for name in ("new", "tools"):
            with self.subTest(skill=name):
                text = read(name)
                self.assertIn("Read tool", text)
                self.assertIn("../../kits/<kit>/kit.json", text)
                self.assertNotIn("kits/blank/kit.json", text)

    def test_new_reads_kit_new_md(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        step = next(line for line in steps.splitlines() if line.startswith("4. "))
        self.assertIn("../../kits/<kit>/new.md", step)
        self.assertIn("when it exists", step)

    def test_new_defaults_to_software_in_a_code_repository(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        step = next(line for line in steps.splitlines() if line.startswith("4. "))
        self.assertRegex(step, r"`software` in a code repository")
        self.assertIn("else `blank`", step)

    def test_new_skips_stage_edits_for_a_kit_with_contracts(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        for number in ("5", "14"):
            with self.subTest(step=number):
                step = next(line for line in steps.splitlines() if line.startswith(number + ". "))
                self.assertIn("`contracts/`", step)
                self.assertIn("skip", step.lower())
        stages = next(line for line in steps.splitlines() if line.startswith("5. "))
        self.assertIn("two lanes", stages)
        self.assertIn("do not offer to drop or rename", stages)

    def test_new_keeps_the_uncommitted_files_and_branch_steps(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        self.assertIn("has uncommitted changes, stop", steps)
        self.assertIn("switch -c werk-workspace", steps)

    def test_plan_section_names_the_checks_key(self):
        section = read("new").split("## The plan file")[1].split("## Reads")[0]
        item = next(line for line in section.splitlines() if line.startswith("- `checks`"))
        for phrase in ("name", "command", "slug", "backtick", "line break"):
            self.assertIn(phrase, item)

    def test_tools_reads_the_workspace_kit_not_only_blank(self):
        steps = read("tools").split("## Steps")[1].split("## Reads")[0]
        self.assertLess(steps.index("_meta/workspace.json"), steps.index("../../kits/<kit>/kit.json"))
        self.assertIn("else `blank`", steps)

    def test_new_checks_the_tools_of_the_chosen_kit(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        first = next(line for line in steps.splitlines() if line.startswith("1. "))
        self.assertIn("command -v python3", first)
        self.assertNotIn("kit", first)
        step = next(line for line in steps.splitlines() if line.startswith("4. "))
        self.assertIn("/werk:tools with that kit's name", step)
        self.assertLess(step.index("/werk:tools"), step.index("kit's own questions"))
        self.assertIn("before any question", step)
        self.assertLess(step.index("Choose the kit"), step.index("/werk:tools"))

    def test_new_branches_only_when_the_repository_has_a_commit(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        step = next(line for line in steps.splitlines() if line.startswith("11. "))
        self.assertIn("already has a commit", step)
        self.assertIn("switch -c werk-workspace", step)
        self.assertIn("without a commit", step.lower())

    def test_new_lets_a_kits_new_md_stop_or_redirect(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        step = next(line for line in steps.splitlines() if line.startswith("4. "))
        self.assertIn("may stop or redirect the setup", step)

    def test_tools_takes_the_kit_name_from_the_caller(self):
        steps = read("tools").split("## Steps")[1].split("## Reads")[0]
        self.assertIn("kit name the caller gives", steps)
        self.assertIn("/werk:new passes", steps)

    def test_review_passes_the_words_as_one_literal_argument(self):
        steps = read("review").split("## Steps")[1].split("## Reads")[0]
        self.assertIn("--pass '<words>'", steps)
        self.assertIn("--fail '<words>'", steps)
        self.assertNotIn('--pass "', steps)
        self.assertNotIn('--fail "', steps)
        self.assertIn("single quotes", steps)
        self.assertIn("'\\''", steps)
        example = next(line for line in steps.splitlines() if "Example" in line)
        self.assertIn('"', example)
        self.assertIn("$", example)
        self.assertIn("don'\\''t", example)
        self.assertIn("ws check 02_plan add-login --pass 'use \"x\" for $HOME, don'\\''t'", example)

    def test_status_points_a_review_line_to_the_review_skill(self):
        text = read("status")
        line = next(line for line in text.splitlines() if line.startswith("4. "))
        self.assertIn("/werk:review", line)
        self.assertIn(": open", line)

    def test_review_names_the_artifact_and_never_passes_alone(self):
        text = read("review")
        steps = text.split("## Steps")[1].split("## Reads")[0]
        for phrase in ("review_artifact", "../../kits/<kit>/kit.json", "_meta/workspace.json",
                       "Read tool", "needs a person", "review <stage>/<run>"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, steps)
        self.assertRegex(steps, r"(?i)wait")
        self.assertIn("never invent", steps.lower())
        self.assertIn("never pass or fail", steps.lower())
        self.assertLess(steps.index("review_artifact"), steps.index("--pass"))
        self.assertIn("Never close a gate without", text)

    def test_learn_prefers_a_check(self):
        text = read("learn")
        steps = text.split("## Steps")[1].split("## Reads")[0]
        self.assertLess(steps.index("ws make check"), steps.index("_shared/preferences.md"))
        self.assertIn("never silent", text.lower())
        self.assertIn("40 lines", steps)
        self.assertRegex(steps, r"(?i)only on a yes")
        for trigger in ("corrects", "missed"):
            self.assertIn(trigger, steps)

    def test_new_keeps_the_first_process_step(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        step = next(line for line in steps.splitlines() if "Process steps" in line)
        self.assertIn("Keep the first step", step)

    def test_new_names_the_plan_file_for_the_person_to_delete(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        line = next(line for line in steps.splitlines() if "last message" in line)
        self.assertIn("plan file", line)
        self.assertIn("do not delete it yourself", line)

    def test_new_names_the_plan_path_once(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        self.assertEqual(steps.count("/tmp/werk-plan.json"), 1)
        self.assertGreaterEqual(steps.count('ws new "<plan>"'), 2)

    def test_status_names_the_warning_where_brief_prints_it(self):
        text = read("status")
        steps = text.split("## Steps")[1].split("## Reads")[0]
        line = next(line for line in steps.splitlines() if "workspace.json is unreadable" in line)
        self.assertIn("first line", line)
        self.assertNotIn('"Needs you" holds', text)

    def test_status_offers_no_reopen_for_a_review_item(self):
        text = read("status")
        review = [line for line in text.splitlines() if line.startswith('4. ')]
        self.assertEqual(len(review), 1)
        self.assertNotIn("--reopen", review[0])
        self.assertRegex(text, r"--reopen[^\n]*already passed")

    def test_plan_example_in_new_skill_is_a_valid_plan(self):
        block = re.search(r"```json\n(.*?)\n```", read("new"), re.S)
        self.assertIsNotNone(block)
        self.assertEqual(plan.validate_plan(json.loads(block.group(1))), [])

    def test_new_kit_order(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        step = next(line for line in steps.splitlines() if line.startswith("4. "))
        order = [
            step.index("the one the person names"),
            step.index("else `software` in a code repository"),
            step.index("else `design` when the work is screens and their look"),
            step.index("else `video` for a video"),
            step.index("else `photo` for photographs"),
            step.index("else `blank`"),
        ]
        self.assertEqual(order, sorted(order))

    def test_new_lanes_only_for_software(self):
        steps = read("new").split("## Steps")[1].split("## The plan file")[0]
        step = next(line for line in steps.splitlines() if line.startswith("5. "))
        self.assertIn("(software, design, video and photo do)", step)
        self.assertIn("Show them, with the two lanes for software,", step)

    def test_tools_probe_exit_code_is_the_test(self):
        steps = read("tools").split("## Steps")[1].split("## Reads")[0]
        self.assertIn("A probe that exits 0 means the tool is there; it may print its path.", steps)
        self.assertNotIn("prints a path and exits 0", steps)

    def test_tools_refused_probe_is_unchecked(self):
        steps = read("tools").split("## Steps")[1].split("## Reads")[0]
        step = next(line for line in steps.splitlines() if line.startswith("2. "))
        self.assertIn("If Claude Code refuses to run a probe because it reads a file outside this folder, do not retry "
                      "it: that tool stays unchecked. Treat an optional one as missing and go on.", step)

    def test_tools_shows_but_never_installs_a_plugin(self):
        steps = read("tools").split("## Steps")[1].split("## Reads")[0]
        lines = steps.splitlines()
        rule = next(i for i, line in enumerate(lines) if "starts with `claude plugin` is a Claude Code plugin" in line)
        ask = next(i for i, line in enumerate(lines) if "ask once: install it?" in line)
        run = next(i for i, line in enumerate(lines) if "run the install line for it" in line)
        self.assertLess(rule, ask)
        self.assertLess(rule, run)
        self.assertIn("show its install line for the person to type", lines[rule])
        self.assertIn("never run it", lines[rule])

    def test_plan_file_names_all_five_kits(self):
        section = read("new").split("## The plan file")[1].split("## Reads")[0]
        item = next(line for line in section.splitlines() if line.startswith("- `kit`"))
        for kit in ("blank", "software", "design", "video", "photo"):
            self.assertIn('"%s"' % kit, item)

    def test_review_skill_follows_merge_policy(self):
        text = read("review")
        self.assertRegex(
            text,
            r"When `merge` in `_meta/workspace\.json` is `owner` \(the default\), never merge",
        )
        self.assertRegex(
            text,
            r"When it is `agent-after-green`, the agent may merge only after every check is green\.",
        )

    def test_review_checks_owner_proxy_before_running_pass(self):
        text = read("review")
        self.assertIn("owner_proxy", text)
        self.assertRegex(text, r"(?i)their own terminal")
        self.assertRegex(text, r"(?i)owner_proxy.{0,80}(false|disabled|off)")
        self.assertRegex(text, r"(?i)05_ship.{0,180}(40-character|full.{0,20}sha)")
