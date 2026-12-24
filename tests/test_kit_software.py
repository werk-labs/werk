import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from helpers import LAYOUTS, PLUGIN, TmpCase, make_tmp, run_ws, run_ws_as_owner

from werk import guard, kitfile, paths, plan, runs, scaffold

KIT = os.path.join(PLUGIN, "kits", "software")
STAGES = ["01_spec", "02_plan", "03_build", "04_verify", "05_ship"]
HEADINGS = ["## Inputs", "## Process", "## Outputs", "## Check"]
SUPERPOWERS = "If the Superpowers plugin is installed, use its %s skill for this stage; it is not required."
FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "software-guard-rules.json")


def read(*parts):
    with open(os.path.join(KIT, *parts), encoding="utf-8") as handle:
        return handle.read()


def contract(stage):
    return read("contracts", stage + ".md")


def kit_json():
    return json.loads(read("kit.json"))


class SoftwareKitDataTest(unittest.TestCase):
    def test_kit_loads_clean(self):
        self.assertEqual(kitfile.problems(paths.load_kit("software"), "software"), [])
        kit = kitfile.load("software")
        self.assertEqual(kit["run_word"], "change")
        self.assertEqual(kit["review_artifact"], "the pull request")
        self.assertEqual(len(kit["questions"]), 2)
        self.assertEqual(len(kit["hard_rules"]), 2)
        self.assertIn("[_shared/lanes.md](_shared/lanes.md)", kit["hard_rules"][1])
        self.assertEqual(kitfile.shared_files("software"), ["checks.md", "lanes.md", "review.md"])

    def test_five_stages_and_review_stage(self):
        kit = kitfile.load("software")
        self.assertEqual(kitfile.stage_folders(kit["stages"]), STAGES)
        self.assertEqual(kit["review_stage"], "05_ship")

    def test_contracts_have_four_headings(self):
        for stage in STAGES:
            with self.subTest(stage=stage):
                text = contract(stage)
                found = [line for line in text.splitlines() if line.startswith("## ")]
                self.assertEqual(found, HEADINGS)
                for run_folders in (True, False):
                    values = dict(scaffold.stage_values("", run_folders), folder=stage, title="T", job="J.")
                    self.assertNotIn("{{", scaffold.fill(text, **values))

    def test_contract_inputs_are_backticked_run_paths_not_links(self):
        for stage in STAGES[1:]:
            with self.subTest(stage=stage):
                inputs = contract(stage).split("## Inputs", 1)[1].split("## Process", 1)[0]
                self.assertNotIn("](", inputs)
                self.assertRegex(inputs, r"`\.\./0\d_[a-z]+/output/<run>/[a-z]+\.md`")
        self.assertIn("`../01_spec/output/<run>/spec.md`", contract("02_plan"))

    def test_superpowers_sentence_in_02_and_03_only(self):
        self.assertIn(SUPERPOWERS % "writing-plans", contract("02_plan"))
        self.assertIn(SUPERPOWERS % "executing-plans", contract("03_build"))
        for stage in ("01_spec", "04_verify", "05_ship"):
            self.assertNotIn("Superpowers", contract(stage))

    def test_plan_contract_states_the_file_rule(self):
        text = contract("02_plan")
        self.assertIn("`./Makefile`", text)
        self.assertIn("a slash or with a dot and an extension", text)

    def test_ship_contract_names_the_path_without_gh_first(self):
        text = contract("05_ship")
        without = text.index("Without gh")
        self.assertLess(without, text.index("gh pr comment"))
        self.assertLess(without, text.index("With gh"))
        self.assertIn('git push -u "<remote>" HEAD', text)
        self.assertNotIn("git push -u origin", text)
        self.assertIn("The remote is `origin`; with no `origin`, the first remote in `git remote -v`.", text)
        self.assertIn("/werk:review", text)
        self.assertNotIn("git diff", text)
        self.assertNotIn("origin/<base branch>", text)
        self.assertIn('gh pr create --repo "<host>/<owner>/<repo>" --base "<base branch>" --head "<branch>"', text)
        self.assertIn('gh pr comment "<pull request link>" --body-file', text)
        self.assertNotIn("<number>", text)
        self.assertIn("`_shared/review.md`", text)
        without_list = text[without:text.index("With gh")]
        with_list = text[text.index("With gh"):text.index("Without a pull request:")]
        for steps in (without_list, with_list):
            gate = steps.index("only when the first line of `check.md` is `pass`")
            self.assertLess(steps.index("ws check 05_ship <run>"), gate)
            self.assertLess(gate, steps.index("On `fail: <why>`, fix what it names"))
        self.assertIn("/werk:review", without_list)
        self.assertIn("base branch", without_list)

    def test_review_files_stay_in_the_workspace(self):
        self.assertEqual(kit_json()["rendered"], ["_review/"])
        text = read("shared", "review.md")
        self.assertIn("`_review/`", text)
        self.assertNotIn("outside the repository", text)
        self.assertIn('git diff "FETCH_HEAD...HEAD" --output="<workspace>/_review/<branch slug>.diff"', text)
        self.assertIn("`_review/` is ignored by git; delete both files once the comment is posted.", text)
        mkdir = text.index('`mkdir -p "<workspace>/_review"`')
        self.assertLess(mkdir, text.index("git diff"))
        self.assertIn("If saving the diff fails, say so and stop.", text)
        self.assertNotIn("outside the repository", contract("05_ship"))
        self.assertIn('--body-file "<workspace>/_review/<branch slug>.md"', contract("05_ship"))

    def test_new_md_keeps_short_lived_files_in_review_and_names_github(self):
        text = read("new.md")
        self.assertIn("`werk/_review/`", text)
        self.assertIn("never in a system temp folder", text)
        self.assertIn('create it first with `mkdir -p "werk/_review"`', text)
        self.assertLess(text.index('mkdir -p "werk/_review"'), text.index("werk/_review/protect.json"))
        self.assertNotIn("outside the repository", text)
        creates = re.findall(r"`(gh pr create [^`]*)`", text)
        self.assertTrue(creates)
        for command in creates:
            self.assertIn('--repo "github.com/<owner>/<repo>"', command)
        apis = re.findall(r"`(gh api [^`]*)`", text)
        self.assertEqual(len(apis), 2)
        for command in apis:
            self.assertTrue(command.startswith("gh api --hostname github.com "), command)

    def test_build_contract_has_the_three_build_rules(self):
        text = contract("03_build")
        self.assertIn("in order", text)
        self.assertIn("a commit after each", text)
        self.assertIn("three failures on the same error", text)
        self.assertIn("build.md", text)

    def test_review_md_names_four_headings_and_risky_line(self):
        text = read("shared", "review.md")
        for heading in ("Matches spec", "Call sites outside the diff", "Not tested", "Risky"):
            self.assertIn("## " + heading, text)
        self.assertIn("Risky: none", text)
        self.assertIn("Risky: <N> items", text)
        self.assertIn("`Reviewed commit: <full SHA>`", text)
        self.assertIn("`Reviewed base: <base branch> <merge base SHA>`", text)
        self.assertIn("`git merge-base FETCH_HEAD HEAD`", text)
        self.assertIn('gh pr comment "<pull request link>" --body-file "<workspace>/_review/<branch slug>.md"', text)
        self.assertNotIn("<number>", text)
        self.assertIn("The remote is `origin`; with no `origin`, the first remote in `git remote -v`.", text)
        fetch = text.index('git fetch "<remote>" "<base branch>"')
        self.assertLess(fetch, text.index('git diff "FETCH_HEAD...HEAD"'))
        self.assertNotIn("origin/<base branch>", text)
        self.assertIn("If the fetch fails", text)
        self.assertIn("the branch the pull request merges into", text)
        self.assertNotIn("<default branch>", text)
        self.assertNotIn("gh pr diff", text)
        self.assertIn("reviewer", text)

    def test_checks_md_holds_the_placeholder_and_skipped_rule(self):
        text = read("shared", "checks.md")
        self.assertTrue(text.startswith("# Checks\n"))
        self.assertIn("| Name | Command |", text)
        self.assertIn("{{checks}}", text)
        self.assertIn("skipped never counts as a pass", text)
        self.assertNotIn("{{", scaffold.fill(text, name="n", purpose="p", checks="| t | `true` |\n"))

    def test_plan_json_is_valid_and_matches_kit_stages(self):
        data = json.loads(read("plan.json"))
        self.assertEqual(plan.validate_plan(data), [])
        self.assertEqual(data["kit"], "software")
        self.assertEqual(kitfile.stage_folders(data["stages"]), STAGES)
        self.assertEqual(data["checks"], [{"name": "test", "command": "python3 -c \"print('tests pass')\""},
                                          {"name": "lint", "command": "true"}])

    def test_new_md_under_5000_bytes_names_real_commands_only(self):
        with open(os.path.join(KIT, "new.md"), "rb") as handle:
            data = handle.read()
        self.assertLess(len(data), 5000)
        text = data.decode("utf-8")
        self.assertIn('"enforce_admins": true', text)
        self.assertIn('gh api --hostname github.com -X PUT "repos/<owner>/<repo>/branches/<default branch>/protection"'
                      ' --input "werk/_review/protect.json"', text)
        commands = re.findall(r"`((?:ws|gh|git|mkdir) [^`]*)`", text)
        self.assertTrue(commands)
        allowed = ("ws new", "git init", "git -C", "git remote -v", "git add", "git commit",
                   "git push -u", "gh auth status", "gh pr create --repo", "gh api", 'mkdir -p "werk/_review"')
        for command in commands:
            with self.subTest(command=command):
                self.assertTrue(any(command == a or command.startswith(a + " ") for a in allowed), command)
        read_call = 'gh api --hostname github.com "repos/<owner>/<repo>/branches/<default branch>/protection"'
        self.assertIn(read_call + "`", text)
        self.assertLess(text.index(read_call + "`"), text.index("gh api --hostname github.com -X PUT"))
        self.assertIn("already has protection rules", text)
        self.assertIn("nothing was changed", text)
        self.assertIn("if it is not on yet", text)
        self.assertNotIn("is set in", text)
        self.assertNotIn("git switch", text)
        self.assertIn("needs a git repository", text)
        self.assertIn("`git init` now, only after a yes", text)
        self.assertIn("go on with the blank kit", text)
        self.assertIn("never on a second branch", text)
        self.assertNotIn("origin exists", text)
        self.assertNotIn("git remote get-url origin", text)
        self.assertIn("`git -C \"<absolute path>\" rev-parse --verify HEAD`", text)
        self.assertIn("has no commit yet", text)
        self.assertIn("nothing to branch from", text)
        self.assertIn("makes no workspace branch", text)
        self.assertIn("opens no pull request", text)
        self.assertIn("the first commit on the current branch", text)
        self.assertIn("every later change uses a branch and a pull request", text)
        self.assertIn("`origin` if its URL points to github.com, else the first remote in `git remote -v` whose URL "
                      "does", text)
        self.assertIn("Name `<owner>/<repo>` once, from that remote's URL", text)
        self.assertIn("the <owner>/<repo> that step 4 named", text)
        self.assertIn('gh pr create --repo "github.com/<owner>/<repo>" --base "<default branch>"', text)
        self.assertEqual(text.count("<owner>/<repo>"), 5)
        self.assertIn("say which one it uses in one line before the push", text)
        self.assertIn("gh is missing or not signed in", text)
        self.assertIn("what is left to do by hand", text)
        self.assertIn("git push -u \"<remote>\" HEAD", text)
        self.assertNotIn("origin/<base branch>", text)

    def test_new_md_stages_the_setup_by_name(self):
        text = read("new.md")
        self.assertIn('`git -C "<absolute path>" add -- werk .gitignore`', text)
        self.assertIn("each instruction file the build changed (`CLAUDE.md`, `.claude/CLAUDE.md`, `AGENTS.md`)", text)
        self.assertIn("never `git add -A`, never `git commit -a`", text)
        self.assertEqual(text.count("stage the setup by name"), 3)  # the rule, the first commit, the normal path

    def test_new_md_never_commits_on_the_default_branch(self):
        text = read("new.md")
        branch = text.index('`git -C "<absolute path>" switch -c werk-workspace`')
        self.assertLess(text.index("current branch is the default branch"), branch)
        self.assertIn("say so in one line", text[branch:])
        self.assertLess(branch, text.index("never on a second branch"))

    def test_new_md_builds_at_the_top_of_the_repository(self):
        text = read("new.md")
        self.assertIn('`git -C "<absolute path>" rev-parse --show-toplevel`', text)
        self.assertIn("use the folder it prints as the absolute path from then on, for `ws` and for git", text)
        self.assertLess(text.index("--show-toplevel"), text.index("2. Checks."))

    def test_readme_names_the_checks_table_and_the_plus_rule(self):
        with open(os.path.join(PLUGIN, "README.md"), encoding="utf-8") as handle:
            text = handle.read()
        trust = text[text.index("## Known limits of the guard"):text.index("The guard reads Write")]
        for words in ("`_shared/checks.md`", "with `sh` and the person's rights", "in both lanes",
                      "may use the network", "like code"):
            self.assertIn(words, trust)
        self.assertIn("refuses a word after `push` that starts with `+` and is not the value of an option", text)
        self.assertIn("a forced refspec", text)
        self.assertIn("a remote whose name starts with `+`", text)

    def test_guard_rules_equal_the_task_4_fixture(self):
        with open(FIXTURE, encoding="utf-8") as handle:
            self.assertEqual(kit_json()["guard"], json.load(handle))

    def test_every_tool_has_probe_reason_and_install(self):
        tools = kit_json()["tools"]
        self.assertEqual([(t["name"], t["required"]) for t in tools],
                         [("git", True), ("python3", True), ("gh", False)])
        self.assertEqual(tools[1], paths.load_kit("blank")["tools"][0])
        for tool in tools:
            with self.subTest(tool=tool["name"]):
                self.assertEqual(tool["probe"], "command -v " + tool["name"])
                self.assertTrue(tool["reason"])
                self.assertEqual(sorted(tool["install"]), ["linux", "macos", "windows"])

    def test_reviewer_agent_tools_are_read_only(self):
        with open(os.path.join(PLUGIN, "agents", "reviewer.md"), encoding="utf-8") as handle:
            text = handle.read()
        front = text.split("---\n")[1]
        fields = dict(line.split(": ", 1) for line in front.strip().splitlines())
        self.assertEqual(fields["name"], "reviewer")
        self.assertTrue(fields["description"])
        raw_tools = fields["tools"].strip("[]")
        self.assertEqual([t.strip() for t in raw_tools.split(",")], ["Read", "Grep", "Glob"])
        self.assertIn("_shared/review.md", text)

    def test_no_em_dash(self):
        files = [os.path.join(root, name) for root, _, names in os.walk(KIT) for name in names]
        files.append(os.path.join(PLUGIN, "agents", "reviewer.md"))
        for path in files:
            with self.subTest(path=path):
                with open(path, encoding="utf-8") as handle:
                    self.assertNotIn("\N{EM DASH}", handle.read())


PLAN = os.path.join(KIT, "plan.json")
URL = "https://github.com/example/app/pull/1"
FAKE_GH = """#!/bin/sh
if [ "$#" -ne 5 ] || [ "$1" != pr ] || [ "$2" != view ] || [ "$3" != "%s" ] \\
   || [ "$4" != --json ] || [ "$5" != state,comments,headRefName,headRefOid,baseRefName ]; then
  echo "fake gh: unexpected arguments: $*" >&2
  exit 97
fi
cat <<'EOF'
{"state": "OPEN", "comments": [{"body": "Matches spec: yes\\n\\nReviewed commit: @SHA@\\nReviewed base: @BASE@\\nRisky: @RISKY@", "viewerDidAuthor": true}],
 "headRefName": "%s", "headRefOid": "@SHA@", "baseRefName": "@TARGET@"}
EOF
""" % (URL, "feat/sample")
BAD_REASONS = {
    "01_spec": "fail: spec.md: a criterion is not written as - AC<n>: <text>",
    "02_plan": "fail: plan.md: step 2 names no file",
    "03_build": "fail: lint failed (exit 1)",
    "04_verify": "fail: verify.md: AC2 has no evidence",
    "05_ship": "fail: ship.md names no pull request link and no commit",
}


def git(args, cwd):
    subprocess.run(["git", "-c", "commit.gpgsign=false"] + list(args), cwd=cwd, check=True, capture_output=True)


def head(cwd):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def build(layout, checks=None):
    """ws new from the kit's canned plan, its checks replaced when given. Returns (workspace,
    session root, the ws new result). The nested repository is on main with one commit holding
    README.md."""
    base = os.path.realpath(make_tmp())
    plan = PLAN
    if checks is not None:
        with open(PLAN, encoding="utf-8") as handle:
            data = json.load(handle)
        data["checks"] = checks
        plan = os.path.join(base, "plan one.json")
        with open(plan, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
    if layout == "root":
        root = ws = os.path.join(base, "ws one")
        os.makedirs(root)
    else:
        root = os.path.join(base, "repo two")
        os.makedirs(root)
        git(["init", "-q"], root)
        git(["config", "user.name", "Werk Test"], root)
        git(["config", "user.email", "test@example.com"], root)
        git(["switch", "-q", "-c", "main"], root)
        with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as handle:
            handle.write("# App\n\nA sample app.\n")
        git(["add", "README.md"], root)
        git(["commit", "-q", "-m", "start"], root)
        ws = os.path.join(root, "werk")
    return ws, root, run_ws(["new", plan, "--dir", root], cwd=base)


def copy_sample(name, ws):
    shutil.copytree(os.path.join(KIT, "samples", name), ws, dirs_exist_ok=True)


def fake_gh_env(sha="0" * 40, risky="none", base="main " + "0" * 40):
    """A PATH with a gh whose pull request ships sha, reviewed against base, its review ending in Risky: <risky>."""
    folder = make_tmp()
    if os.name == "nt":
        py = os.path.join(folder, "fake_gh.py")
        with open(py, "w", encoding="utf-8") as handle:
            handle.write(
                "import sys\n"
                "want = ['pr', 'view', %r, '--json', 'state,comments,headRefName,headRefOid,baseRefName']\n"
                "if sys.argv[1:] != want:\n"
                "    sys.stderr.write('fake gh: unexpected arguments: ' + ' '.join(sys.argv[1:]) + '\\n')\n"
                "    sys.exit(97)\n"
                "print(%r)\n" % (URL, json.dumps({
                    "state": "OPEN", "headRefName": "feat/sample", "headRefOid": sha, "baseRefName": base.split()[0],
                    "comments": [{"body": "Reviewed commit: %s\nReviewed base: %s\nRisky: %s" % (sha, base, risky), "viewerDidAuthor": True}]}))
            )
        with open(os.path.join(folder, "gh.cmd"), "w", encoding="utf-8", newline="\r\n") as handle:
            handle.write('@echo off\n"%s" -I "%s" %%*\n' % (sys.executable, py))
        return {"PATH": folder + os.pathsep + os.environ.get("PATH", "")}
    path = os.path.join(folder, "gh")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(FAKE_GH.replace("@SHA@", sha).replace("@RISKY@", risky).replace("@BASE@", base)
                     .replace("@TARGET@", base.split()[0]))
    os.chmod(path, 0o755)
    return {"PATH": folder + os.pathsep + os.environ.get("PATH", "")}


def read_checks(ws):
    """The (name, command) pairs of the workspace's _shared/checks.md, read by 03_build.py itself."""
    spec = importlib.util.spec_from_file_location("software_check_03_build", os.path.join(KIT, "checks", "03_build.py"))
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "dont_write_bytecode", True):
        spec.loader.exec_module(module)
    with open(os.path.join(ws, "_shared", "checks.md"), encoding="utf-8") as handle:
        return module.read_checks(handle.read())


def tree_hash(folder):
    """A hash of every directory path, every file path and every file's bytes below folder."""
    digest = hashlib.sha256()
    for here, dirs, names in os.walk(folder):
        dirs.sort()
        digest.update(b"dir\0" + os.path.relpath(here, folder).encode("utf-8") + b"\0")
        for name in sorted(names):
            path = os.path.join(here, name)
            digest.update(os.path.relpath(path, folder).encode("utf-8") + b"\0")
            with open(path, "rb") as handle:
                digest.update(handle.read() + b"\0")
    return digest.hexdigest()


class SoftwareKitTest(TmpCase):
    def built(self, layout):
        ws, root, result = build(layout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return ws, root

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def remote(self, root):
        """Give root an origin whose name is on GitHub; what git reaches is the bare repository returned."""
        bare = os.path.join(make_tmp(), "bare.git")
        git(["init", "-q", "--bare", "-b", "main", bare], root)
        git(["remote", "add", "origin", "https://github.com/example/app"], root)
        git(["config", "url.%s.insteadOf" % bare, "https://github.com/example/app"], root)
        return bare

    def good_run(self, layout, stages=STAGES):
        """The good sample checked stage by stage, the session root on the branch the fake gh names."""
        ws, root = self.built(layout)
        if layout == "root":
            git(["init", "-q"], root)
            git(["config", "user.name", "Werk Test"], root)
            git(["config", "user.email", "test@example.com"], root)
            git(["switch", "-q", "-c", "feat/sample"], root)
            git(["commit", "-q", "--allow-empty", "-m", "start"], root)
        else:
            git(["switch", "-q", "-c", "feat/sample"], root)
        self.remote(root)
        git(["push", "-q", "origin", "HEAD:refs/heads/main"], root)
        copy_sample("good", ws)
        env = fake_gh_env(head(root), base="main " + head(root))
        for stage in stages:
            self.ok(run_ws(["check", stage, "sample"], cwd=ws, env=env))
        return ws, root

    def test_kit_builds_from_canned_plan(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.built(layout)
                self.assertEqual(runs.stages(ws), STAGES)
                with open(os.path.join(ws, "_meta", "workspace.json"), encoding="utf-8") as handle:
                    self.assertEqual(json.load(handle)["kit"], "software")
                for name in ("checks.md", "lanes.md", "review.md"):
                    self.assertTrue(os.path.isfile(os.path.join(ws, "_shared", name)), name)

    def test_doctor_and_links_pass_on_fresh_build(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.built(layout)
                self.ok(run_ws(["doctor"], cwd=ws))
                self.ok(subprocess.run([sys.executable, "-I", os.path.join(ws, "_tools", "links.py"), ws],
                                       capture_output=True, text=True))

    def test_review_folder_is_ignored_in_both_layouts(self):
        expected = {"root": "/_review/", "nested": "/werk/_review/"}
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root = self.built(layout)
                with open(os.path.join(root, ".gitignore"), encoding="utf-8") as handle:
                    block = handle.read()
                self.assertIn("\n%s\n" % expected[layout], block)
                self.assertLess(block.index(expected[layout]), block.index("# werk:end"))

    def test_workspace_without_review_line_stays_healthy(self):
        # a software workspace built before _review/ was rendered: doctor does not read the block
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root = self.built(layout)
                path = os.path.join(root, ".gitignore")
                with open(path, encoding="utf-8") as handle:
                    lines = [line for line in handle.read().splitlines() if not line.endswith("/_review/")]
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(lines) + "\n")
                result = run_ws(["doctor"], cwd=ws)
                self.ok(result)
                self.assertEqual(result.stdout.splitlines()[0], "Healthy.")

    def test_good_sample_passes(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.good_run(layout)
                self.assertTrue(runs.is_finished(ws, "sample"))
                self.ok(run_ws(["doctor"], cwd=ws))

    def test_bad_sample_fails(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.built(layout)
                copy_sample("bad", ws)
                env = fake_gh_env()
                for stage in STAGES:
                    result = run_ws(["check", stage, "sample"], cwd=ws, env=env)
                    self.assertEqual(result.returncode, 1, stage + result.stdout + result.stderr)
                    path = os.path.join(ws, "stages", stage, "output", "sample", "check.md")
                    with open(path, encoding="utf-8") as handle:
                        self.assertEqual(handle.readline().rstrip("\n"), BAD_REASONS[stage])

    def test_passed_spec_and_plan_are_locked(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.good_run(layout)
                for rel in ("stages/01_spec/output/sample/spec.md", "stages/02_plan/output/sample/plan.md"):
                    payload = {"tool_name": "Write", "cwd": ws,
                               "tool_input": {"file_path": os.path.join(ws, rel), "content": "x"}}
                    reason = guard.decide(payload)
                    self.assertTrue(reason and reason.startswith("WERK-GUARD: this run has passed"), reason)

    def test_ship_waits_in_needs_you(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.good_run(layout, STAGES[:4])
                self.assertTrue(os.path.isfile(os.path.join(ws, "stages", "05_ship", "output", "sample", "ship.md")))
                self.assertIsNone(runs.verdict(ws, "05_ship", "sample"))
                self.ok(run_ws(["brief"], cwd=ws))
                with open(os.path.join(ws, "NOW.md"), encoding="utf-8") as handle:
                    needs = handle.read().split("## Needs you\n")[1].split("\n\n")[0]
                self.assertIn("review 05_ship/sample: open the pull request", needs.splitlines())

    def test_force_push_refused_in_software_workspace(self):
        ws, root = self.built("nested")
        deep = os.path.join(root, "src", "deep")
        os.makedirs(deep)
        reason = guard.decide({"tool_name": "Bash", "cwd": deep, "tool_input": {"command": "git push --force"}})
        self.assertTrue(reason and reason.startswith("WERK-GUARD: git push --force is refused. Why: "), reason)

    def test_setup_commit_holds_what_a_clone_needs(self):
        ws, root = self.built("nested")
        git(["add", "--", "werk", ".gitignore", "CLAUDE.md", "AGENTS.md"], root)  # as new.md stages it
        git(["commit", "-q", "-m", "werk workspace"], root)
        clone = os.path.join(make_tmp(), "clone one")
        git(["clone", "-q", root, clone], os.path.dirname(clone))
        with open(os.path.join(clone, "AGENTS.md"), encoding="utf-8") as handle:
            self.assertIn("<!-- werk:start -->\n## Werk\n", handle.read())
        with open(os.path.join(clone, "CLAUDE.md"), encoding="utf-8") as handle:
            self.assertIn("@AGENTS.md", handle.read())
        with open(os.path.join(clone, ".gitignore"), encoding="utf-8") as handle:
            self.assertIn("# werk:start\n/werk/NOW.md\n", handle.read())
        self.assertTrue(os.path.isfile(os.path.join(clone, "werk", "AGENTS.md")))
        self.assertEqual(subprocess.run(["git", "status", "--short"], cwd=root, capture_output=True,
                                        text=True).stdout, "")

    def test_build_contract_names_the_workspace_stages_folder(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.built(layout)
                with open(os.path.join(ws, "stages", "03_build", "CONTEXT.md"), encoding="utf-8") as handle:
                    text = handle.read()
                self.assertNotIn("werk/stages", text)
                self.assertIn("Commit this run's files in the workspace's `stages/` folder too", text)

    def test_small_lane_leaves_no_trace(self):
        ws, root = self.built("nested")
        git(["add", "--", "werk", ".gitignore", "CLAUDE.md", "AGENTS.md"], root)
        git(["commit", "-q", "-m", "werk workspace"], root)
        git(["switch", "-q", "-c", "feat/add-login"], root)
        self.ok(run_ws(["make", "run", "add-login"], cwd=ws))
        good = os.path.join(KIT, "samples", "good", "stages")
        for stage, name in (("01_spec", "spec.md"), ("02_plan", "plan.md")):
            os.makedirs(os.path.join(ws, "stages", stage, "output", "add-login"), exist_ok=True)
            shutil.copy(os.path.join(good, stage, "output", "sample", name),
                        os.path.join(ws, "stages", stage, "output", "add-login", name))
        self.ok(run_ws(["check", "01_spec", "add-login"], cwd=ws))
        git(["add", "--", "werk"], root)
        git(["commit", "-q", "-m", "add-login at 02_plan"], root)
        git(["switch", "-q", "main"], root)
        git(["switch", "-q", "-c", "fix/typo"], root)
        stages = os.path.join(ws, "stages")
        before = tree_hash(stages)
        with open(os.path.join(root, "README.md"), "a", encoding="utf-8") as handle:
            handle.write("Fixed a typo.\n")
        commands = read_checks(ws)
        self.assertEqual([name for name, _ in commands], ["test", "lint"])
        for _, command in commands:
            self.ok(subprocess.run(["sh", "-c", command], cwd=root, capture_output=True, text=True))
        self.ok(run_ws(["brief"], cwd=ws))
        with open(os.path.join(ws, "NOW.md"), encoding="utf-8") as handle:
            now = handle.read()
        self.assertNotIn("add-login", now)
        self.assertIn("No unfinished runs.", now)
        self.ok(run_ws(["doctor"], cwd=ws))
        self.assertEqual(run_ws(["check", "03_build"], cwd=ws).returncode, 2)
        self.assertEqual(tree_hash(stages), before)
        self.assertEqual([n for _, _, names in os.walk(stages) for n in names if n == "check.md"], [])

    def test_build_runs_shell_characters_end_to_end(self):
        checks = [{"name": "test", "command": "printf '%s\\n' \"a|b\" 'c d' || true"},
                  {"name": "lint", "command": "printf '%s\\n' 'José café' > \"accent out.txt\""}]
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root, result = build(layout, checks)
                self.ok(result)
                self.assertIn(" ", root)
                self.ok(run_ws(["make", "run", "demo"], cwd=ws))
                folder = os.path.join(ws, "stages", "03_build", "output", "demo")
                os.makedirs(folder)
                with open(os.path.join(folder, "build.md"), "w", encoding="utf-8") as handle:
                    handle.write("# Build\n\nNo commits yet.\n")
                result = run_ws(["check", "03_build", "demo"], cwd=ws)
                self.ok(result)
                self.assertIn("a|b\nc d\n", result.stdout)
                with open(os.path.join(root, "accent out.txt"), encoding="utf-8") as handle:
                    self.assertEqual(handle.read(), "José café\n")
                self.assertEqual(runs.verdict(ws, "03_build", "demo"), "pass")

    def follow(self, title, remote=True, base="main", merge="agent-after-green", reviewed=None, risky="none",
               later="none", rewind=False):
        """Do what the ship contract's list title and its last list say as an agent: command by command in the
        order they stand there, up to the first ws check that refuses. The review names reviewed (the commit
        that ships when None) and ends in risky; after the first pass the pull request's review says later,
        and with rewind the base branch goes back one commit.
        Returns (session root, where it lands, the commit, base before, whether every step was done)."""
        ws, root = self.built("nested")
        path = os.path.join(ws, "_meta", "workspace.json")
        with open(path, encoding="utf-8") as handle:
            config = dict(json.load(handle), merge=merge)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(config, handle)
        git(["add", "."], root)
        git(["commit", "-q", "-m", "workspace"], root)
        land = root
        if remote:
            land = self.remote(root)
            git(["push", "-q", "origin", *sorted({"main:main", "main:" + base})], root)
        before = self.at(land, base)
        git(["switch", "-q", "-c", "feat/sample"], root)
        copy_sample("good", ws)
        folder = os.path.join(ws, "stages", "05_ship", "output", "sample")
        os.remove(os.path.join(folder, "ship.md"))
        for stage in STAGES[:4]:
            self.ok(run_ws(["check", stage, "sample"], cwd=ws))
        git(["add", "."], root)
        git(["commit", "-q", "-m", "change"], root)
        sha = head(root)
        onto = "%s %s" % (base, before)
        agent = dict(fake_gh_env(sha, risky, onto), CLAUDECODE="1")
        ship = "Pull request: %s\n" % URL
        if title == "Without a pull request:":
            ship = "Commit: %s\n\nReviewed commit: %s\nReviewed base: %s\nRisky: %s\n" % (sha, reviewed or sha, onto, risky)
        lines = [line for name in (title, "After it landed:")
                 for line in contract("05_ship").split("\n" + name + "\n")[1].split("\n\n")[0].splitlines()]
        for line in lines:
            if "Write `ship.md`" in line:
                with open(os.path.join(folder, "ship.md"), "w", encoding="utf-8") as handle:
                    handle.write(ship)
            for command in re.findall(r"`((?:git|gh|ws check) [^`]*)`", line):
                if "On `fail: <why>`" in line:
                    continue
                for name, value in (("<remote>", "origin" if remote else "."), ("<base branch>", base),
                                    ("<full SHA>", sha), ("<run>", "sample")):
                    command = command.replace(name, value)
                words = shlex.split(command)
                if words[0] == "ws":
                    if run_ws(words[1:], cwd=ws, env=agent).returncode != 0:
                        return root, land, sha, before, False
                    agent.update(fake_gh_env(sha, later, onto))
                    if rewind:
                        rewind, before = False, self.at(land, base + "~1")
                        git(["update-ref", "refs/heads/" + base, before], land)
                elif words[:3] == ["gh", "pr", "merge"]:
                    self.assertEqual(words[words.index("--match-head-commit") + 1], sha)
                    other = os.path.join(make_tmp(), "forge")
                    git(["clone", "-q", "-b", base, land, other], root)
                    git(["-c", "user.name=t", "-c", "user.email=t@example.com", "merge", "-q", "--no-ff", "--no-edit",
                         "origin/feat/sample"], other)
                    git(["push", "-q", "origin", base], other)
                elif words[0] == "git":
                    git(words[1:], root)
            if "bookkeeping commit" in line:
                git(["add", "."], root)
                git(["commit", "-q", "-m", "ship sample"], root)
                if remote:
                    git(["push", "-q", "origin", base], root)
        return root, land, sha, before, True

    def at(self, repo, rev):
        return subprocess.run(["git", "rev-parse", rev], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    def test_ship_contract_order_lands_the_reviewed_commit_then_one_bookkeeping_commit(self):
        for title, more in (("With gh:", {}), ("With gh:", {"base": "release"}), ("Without a pull request:", {}),
                            ("Without a pull request:", {"remote": False})):
            with self.subTest(title=title, more=more):
                root, land, sha, before, done = self.follow(title, **more)
                self.assertTrue(done)
                base = more.get("base", "main")
                self.assertEqual(self.at(land, base), head(root))
                self.assertEqual(self.at(land, base + ("~1^2" if title == "With gh:" else "~1")), sha)
                if base != "main":
                    self.assertEqual(self.at(land, "main"), before)
                changed = subprocess.run(["git", "diff", "--name-only", "HEAD~1", "HEAD"], cwd=root,
                                         capture_output=True, text=True).stdout.split()
                self.assertEqual(changed, ["werk/_meta/verdicts/sample.json",
                                           "werk/stages/05_ship/output/sample/check.md",
                                           "werk/stages/05_ship/output/sample/ship.md"])
                clone = os.path.join(make_tmp(), "clone")
                git(["clone", "-q", "-b", base, land, clone], root)
                self.assertTrue(runs.is_finished(os.path.join(clone, "werk"), "sample"))
                self.ok(run_ws(["doctor"], cwd=os.path.join(clone, "werk")))

    def test_ship_contract_lands_nothing_without_a_clean_review_and_the_right_to_land(self):
        plain, gh = "Without a pull request:", "With gh:"
        for title, more in ((plain, {"reviewed": "1" * 40}), (plain, {"risky": "2 items"}), (plain, {"merge": "owner"}),
                            (plain, {"reviewed": "1" * 40, "remote": False}), (plain, {"risky": "1 item", "remote": False}),
                            (plain, {"merge": "owner", "remote": False}),
                            (gh, {"risky": "2 items"}), (gh, {"later": "1 item"}), (gh, {"merge": "owner"}),
                            (gh, {"rewind": True}), (plain, {"rewind": True}), (plain, {"rewind": True, "remote": False})):
            with self.subTest(title=title, more=more):
                root, land, _, before, done = self.follow(title, **more)
                self.assertFalse(done)
                self.assertEqual(self.at(land, "main"), before)
                if "rewind" not in more:
                    self.assertEqual(self.at(root, "main"), before)
                passed = "merge" in more or "later" in more or "rewind" in more
                self.assertEqual(runs.verdict(os.path.join(root, "werk"), "05_ship", "sample"), "pass" if passed else "fail")

    def test_passed_ship_stage_is_read_again_and_never_rewritten(self):
        ws, root = self.good_run("nested")
        path = os.path.join(ws, "stages", "05_ship", "output", "sample", "check.md")
        with open(path, encoding="utf-8") as handle:
            before = handle.read()
        for risky, code, why in (("none", 0, ""), ("1 item", 2, "Nothing may land now. Why: the review of commit")):
            result = run_ws_as_owner(["check", "05_ship", "sample"], cwd=ws, 
                                     env=fake_gh_env(head(root), risky, "main " + head(root)))
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertIn(why, result.stderr)
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), before)

    def test_kit_json_has_at_most_three_questions(self):
        self.assertLessEqual(len(kit_json()["questions"]), 3)


if __name__ == "__main__":
    unittest.main()
