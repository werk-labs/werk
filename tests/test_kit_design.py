import json
import os
import re
import shutil
import subprocess
import sys
import unittest

from helpers import LAYOUTS, PLUGIN, ROOT, TmpCase, doctor_bin, fake_browser, load_tool, make_tmp, png_bytes, run_ws, run_ws_as_owner

from werk import guard, kitfile, paths, plan, runs, scaffold

KIT = os.path.join(PLUGIN, "kits", "design")
STAGES = ["01_brief", "02_drafts", "03_pick", "04_build", "05_review"]
HEADINGS = ["## Inputs", "## Process", "## Outputs", "## Check"]
PLUGIN_SENTENCE = ("If Anthropic's design plugin is installed, you may use it for critique, accessibility and "
                   "copy notes; it is not required.")
PROBE = 'grep -qs \'"design@knowledge-work-plugins"\' "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/installed_plugins.json"'
MARKETPLACE = "claude plugin marketplace add anthropics/knowledge-work-plugins"
INSTALL = "claude plugin install design@knowledge-work-plugins"
BROWSER_PROBE = ('for n in google-chrome google-chrome-stable chromium chromium-browser chrome; do command -v "$n" '
                 '&& exit 0; done; for a in "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" '
                 '"/Applications/Chromium.app/Contents/MacOS/Chromium"; do [ -f "$a" ] && echo "$a" && exit 0; '
                 'done; exit 1')
SHOT = 'python3 -I _tools/shot.py "<page>" <width> "<out>"'
SHEET = 'python3 -I _tools/sheet.py "stages/02_drafts/output/<run>" "stages/03_pick/output/<run>/sheet.html"'
ALLOWED = ("ws make run <slug>", "ws check {{folder}}{{run}}", "ws check 03_pick <run> --pass '<words>'",
           "ws check 03_pick <run> --fail '<words>'", "ws check 02_drafts <run> --reopen '<words>'",
           SHOT, SHEET, "git rev-parse HEAD")


def read(*parts):
    with open(os.path.join(KIT, *parts), encoding="utf-8") as handle:
        return handle.read()


def contract(stage):
    return read("contracts", stage + ".md")


def section(text, heading):
    rest = text.split(heading + "\n", 1)[1]
    return rest.split("\n## ", 1)[0]


def kit_json():
    return json.loads(read("kit.json"))


def kit_texts():
    """(name, text) of new.md, each contract and each shared file."""
    names = ["new.md"] + ["contracts/%s.md" % stage for stage in STAGES] + ["shared/look.md", "shared/screenshots.md"]
    return [(name, read(*name.split("/"))) for name in names]


class DesignKitDataTest(unittest.TestCase):
    def test_kit_loads_clean(self):
        self.assertEqual(kitfile.problems(paths.load_kit("design"), "design"), [])
        kit = kitfile.load("design")
        self.assertEqual(kit["run_word"], "screen")
        self.assertEqual(len(kit["questions"]), 2)
        self.assertEqual(len(kit["hard_rules"]), 2)
        self.assertIn("[_shared/look.md](_shared/look.md)", kit["hard_rules"][0])
        self.assertEqual(kitfile.shared_files("design"), ["look.md", "screenshots.md"])
        self.assertEqual(kit["protected"], [])
        self.assertEqual(kit["guard"], [])
        self.assertNotIn("guard", kit_json())
        self.assertEqual(kit["review_artifact"], "the side-by-side sheet, sheet.html in the 03_pick run folder")
        self.assertEqual(kitfile.tool_scripts("design"), ["sheet.py", "shot.py"])

    def test_five_fixed_stages_and_review_stage(self):
        kit = kitfile.load("design")
        self.assertEqual(kitfile.stage_folders(kit["stages"]), STAGES)
        self.assertEqual(kit["review_stage"], "03_pick")
        self.assertEqual(sorted(os.listdir(os.path.join(KIT, "contracts"))), [s + ".md" for s in STAGES])

    def test_no_check_script_for_03_pick(self):
        self.assertFalse(os.path.exists(os.path.join(KIT, "checks", "03_pick.py")))
        check = section(contract("03_pick"), "## Check")
        self.assertIn("No script: the person decides", check)
        self.assertNotIn("checks/", check)
        self.assertNotIn("ws check {{folder}}", contract("03_pick"))
        self.assertIn("`ws check 03_pick <run> --pass '<words>'`", contract("03_pick"))

    def test_03_pick_names_fail_and_reopen(self):
        text = contract("03_pick")
        self.assertIn("wants none of the drafts", text)
        fail = text.index("`ws check 03_pick <run> --fail '<words>'`")
        self.assertLess(fail, text.index("`ws check 02_drafts <run> --reopen '<words>'`"))

    def test_03_pick_rejection_archives_the_old_sheet(self):
        steps = [line for line in section(contract("03_pick"), "## Process").splitlines() if "wants none" in line]
        self.assertEqual(len(steps), 1)
        step = steps[0]
        self.assertIn("`_archive/<run>-drafts-<n>/`", step)
        self.assertIn("n is 1 for the first rejection", step)
        self.assertIn("`sheet.html`", step)
        self.assertIn("screenshots", step)
        self.assertLess(step.index("--reopen"), step.index("_archive/"))
        self.assertLess(step.index("_archive/"), step.index("make a new sheet"))

    def test_drafts_are_shot_in_their_default_state_only(self):
        sentence = ("A draft gets exactly two screenshots, of its default state: one at 390 and one at 1280 "
                    "(or the two `-pasted` files). Other states are shot in 05_review.")
        self.assertIn(sentence, contract("02_drafts"))
        self.assertIn(sentence, read("shared", "screenshots.md"))

    def test_contracts_have_four_headings(self):
        for stage in STAGES:
            with self.subTest(stage=stage):
                text = contract(stage)
                self.assertEqual([line for line in text.splitlines() if line.startswith("## ")], HEADINGS)
                if stage != "03_pick":  # no script: ws check is refused there, the person decides
                    self.assertTrue(section(text, "## Check").strip().endswith("`ws check {{folder}}{{run}}`."))
                for run_folders in (True, False):
                    values = dict(scaffold.stage_values("", run_folders), folder=stage, title="T", job="J.")
                    self.assertNotIn("{{", scaffold.fill(text, **values))

    def test_contract_inputs_are_backticked_run_paths_not_links(self):
        expected = {
            "02_drafts": ["`../01_brief/output/<run>/brief.md`"],
            "03_pick": ["`../02_drafts/output/<run>/`"],
            "04_build": ["`../01_brief/output/<run>/brief.md`", "`../03_pick/output/<run>/check.md`", "`../02_drafts/output/<run>/`"],
            "05_review": ["`../01_brief/output/<run>/brief.md`", "`../04_build/output/<run>/build.md`"],
        }
        for stage in STAGES:
            with self.subTest(stage=stage):
                inputs = section(contract(stage), "## Inputs")
                self.assertNotIn("](", inputs)
                for path in expected.get(stage, []):
                    self.assertIn(path, inputs)
                for line in inputs.splitlines():
                    if "/" in line and line.startswith("- ") and "{{" not in line:
                        self.assertRegex(line, r"`\.\./[^` ]+`", line)

    def test_look_md_ships_an_empty_token_table(self):
        text = read("shared", "look.md")
        self.assertTrue(text.startswith("# Look of {{name}}\n"))
        tokens = section(text, "## Tokens")
        self.assertIn("Fill this table in 01_brief: at least one --color- and one --radius- token.", tokens)
        rows = [line for line in tokens.splitlines() if line.startswith("|")]
        self.assertEqual(rows, ["| Token | Value | Use |", "| --- | --- | --- |"])
        self.assertTrue(text.endswith("## Rules\n"))
        self.assertNotIn("{{", scaffold.fill(text, name="n", purpose="p", checks=""))

    def test_screenshots_md_names_widths_command_and_pasted_paths(self):
        text = read("shared", "screenshots.md")
        self.assertIn("390 and 1280", text)
        self.assertIn("`%s`" % SHOT, text)
        self.assertIn("from the workspace folder", text)
        self.assertIn("`<name>-<width>.png`", text)
        self.assertIn("`<name>-<width>-pasted.png`", text)
        self.assertIn("exits 3", text)
        self.assertIn("\"partial\" on line 2", text)
        self.assertIn("Never write over, rename or copy a screenshot from another run.", text)
        for stage in ("02_drafts", "05_review"):
            self.assertIn("`../../_shared/screenshots.md`", contract(stage))

    def test_screenshots_md_names_the_frame_and_scratch(self):
        text = read("shared", "screenshots.md")
        self.assertIn("`_scratch/`", text)
        self.assertIn("inside a frame of the asked size", text)
        self.assertIn("no narrower than 500", text)
        self.assertIn("forbids frames", text)
        self.assertIn("repeat the reason shot.py printed", text)
        self.assertNotIn("no browser was found:", text)

    def test_sample_sheets_are_what_sheet_py_writes(self):
        sheet = load_tool(os.path.join(KIT, "tools", "sheet.py"))
        for sample in ("good", "bad"):
            with self.subTest(sample=sample):
                base = os.path.join(KIT, "samples", sample, "stages")
                out = os.path.join(base, "03_pick", "output", "sample", "sheet.html")
                with open(out, encoding="utf-8") as handle:
                    self.assertEqual(handle.read(), sheet.render(os.path.join(base, "02_drafts", "output", "sample"), out))

    def test_kit_text_names_allowed_commands_only(self):
        found = []
        for name, text in kit_texts():
            for command in re.findall(r"`([^`]*)`", text):
                if command.startswith(("ws ", "python3 ", "claude ", "git ")):
                    found.append(command)
                    with self.subTest(file=name, command=command):
                        self.assertIn(command, ALLOWED)
            self.assertNotIn("git add -A", text)
        self.assertEqual(set(found), set(ALLOWED))

    def test_new_md_under_5000_bytes(self):
        with open(os.path.join(KIT, "new.md"), "rb") as handle:
            data = handle.read()
        self.assertLess(len(data), 5000)
        text = data.decode("utf-8")
        self.assertIn("empty folder by default", text)
        self.assertIn("only when the person named the design kit", text)
        self.assertIn("`werk/`", text)
        self.assertIn("They are fixed", text)
        self.assertIn("A missing browser is fine", text)
        self.assertIn("`ws make run <slug>`", text)
        self.assertLess(text.index("After doctor"), text.index("ws make run"))

    def test_design_plugin_is_optional_and_never_installed(self):
        tool = [t for t in kit_json()["tools"] if t["name"] == "design plugin"][0]
        self.assertFalse(tool["required"])
        self.assertEqual(tool["probe"], PROBE)
        self.assertEqual(tool["reason"], "optional Claude Code plugin for critique, accessibility and copy notes in 05_review")
        self.assertEqual(tool["install"], {system: MARKETPLACE + " && " + INSTALL
                                           for system in ("macos", "linux", "windows")})
        text = read("new.md")
        self.assertIn("/werk:tools", text)
        self.assertIn("never run that line", text)
        self.assertNotIn("claude plugin", text)

    def test_design_plugin_probe(self):
        config = os.path.join(make_tmp(), "config one")
        os.makedirs(os.path.join(config, "plugins"))
        listing = os.path.join(config, "plugins", "installed_plugins.json")
        env = dict(os.environ, CLAUDE_CONFIG_DIR=config)

        if os.name == "nt":
            self.skipTest("Unix sh probe tested via doctor._probe_tool on Windows")

        def probe():
            return subprocess.run(["sh", "-c", PROBE], env=env, capture_output=True).returncode

        self.assertNotEqual(probe(), 0)  # no file: grep -s exits 2
        with open(listing, "w", encoding="utf-8") as handle:
            json.dump({"version": 2, "plugins": {"other@knowledge-work-plugins": [{"scope": "user"}]}}, handle)
        self.assertEqual(probe(), 1)
        with open(listing, "w", encoding="utf-8") as handle:
            json.dump({"version": 2, "plugins": {"design@knowledge-work-plugins": [{"scope": "project"}]}}, handle)
        self.assertEqual(probe(), 0)

    def test_plugin_sentence_in_05_review_only(self):
        self.assertIn(PLUGIN_SENTENCE, contract("05_review"))
        for stage in STAGES[:4]:
            self.assertNotIn("design plugin", contract(stage))

    def test_plan_json_is_valid_and_matches_kit_stages(self):
        data = json.loads(read("plan.json"))
        self.assertEqual(plan.validate_plan(data), [])
        self.assertEqual(data["kit"], "design")
        self.assertEqual(data["stages"], kit_json()["stages"])
        self.assertEqual(kitfile.stage_folders(data["stages"]), STAGES)
        self.assertEqual((data["protected"], data["answers"], data["existing_docs"]), ([], [], []))
        self.assertNotIn("checks", data)

    def test_every_tool_has_probe_reason_and_install(self):
        tools = kit_json()["tools"]
        self.assertEqual([(t["name"], t["required"]) for t in tools],
                         [("python3", True), ("browser", False), ("design plugin", False)])
        self.assertEqual(tools[0], paths.load_kit("blank")["tools"][0])
        self.assertEqual(tools[1]["probe"], BROWSER_PROBE)
        self.assertEqual(tools[1]["install"], {"macos": "brew install --cask google-chrome",
                                               "linux": "sudo apt install chromium",
                                               "windows": "winget install Google.Chrome"})
        for tool in tools:
            with self.subTest(tool=tool["name"]):
                self.assertTrue(tool["probe"])
                self.assertTrue(tool["reason"])
                self.assertEqual(sorted(tool["install"]), ["linux", "macos", "windows"])

    def test_no_em_dash(self):
        for root, _, names in os.walk(KIT):
            for name in names:
                if name.endswith(".png"):  # sample screenshots
                    continue
                with self.subTest(name=name):
                    with open(os.path.join(root, name), encoding="utf-8") as handle:
                        self.assertNotIn("\N{EM DASH}", handle.read())


class DesignKitBrowserTest(TmpCase):
    def test_browser_probe_matches_shot(self):
        shot = load_tool(os.path.join(KIT, "tools", "shot.py"))
        for name in shot.PATH_NAMES:
            self.assertIn(" %s " % name, BROWSER_PROBE.split(";")[0] + " ")
        for app in shot.MAC_APPS:
            self.assertIn('"%s"' % app, BROWSER_PROBE)
        if os.name == "nt":
            return
        folder = os.path.join(make_tmp(), "bin one")
        chromium = fake_browser(folder)
        result = subprocess.run(["/bin/sh", "-c", BROWSER_PROBE], env={"PATH": folder}, capture_output=True,
                                text=True)
        self.assertEqual((result.returncode, result.stdout), (0, chromium + "\n"))


class DesignKitBuildTest(TmpCase):
    def test_rendered_holds_scratch_in_both_layouts(self):
        expected = {"root": "/_scratch/", "nested": "/werk/_scratch/"}
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                base = os.path.realpath(make_tmp())
                root = os.path.join(base, "ws one" if layout == "root" else "repo two")
                os.makedirs(root)
                if layout == "nested":
                    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
                result = run_ws(["new", os.path.join(KIT, "plan.json"), "--dir", root], cwd=base)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                with open(os.path.join(root, ".gitignore"), encoding="utf-8") as handle:
                    block = handle.read()
                self.assertIn("\n%s\n" % expected[layout], block)
                self.assertLess(block.index(expected[layout]), block.index("# werk:end"))


PLAN = os.path.join(KIT, "plan.json")
KITS = os.path.join(PLUGIN, "kits")
TESTS = os.path.dirname(os.path.abspath(__file__))
SCRIPTED = ["01_brief", "02_drafts", "04_build", "05_review"]
BAD_REASONS = {
    "01_brief": "fail: look.md: the token table has no --radius- token",
    "02_drafts": "fail: b-1280.png is 1024 pixels wide, not 1280",
    "04_build": "fail: screen.css:9: the radius 6px is not a token",
    "05_review": "fail: error-1280.png is 1200 pixels wide, not 1280",
}
PLANTED = {("bad", "b-1280.png"): 1024, ("bad", "error-1280.png"): 1200}
REVIEW_LINE = "review 03_pick/%s: open the side-by-side sheet, sheet.html in the 03_pick run folder"
OLD_COMMIT = "9f68cb5"


def git(args, cwd):
    subprocess.run(["git", "-c", "commit.gpgsign=false"] + list(args), cwd=cwd, check=True, capture_output=True)


def session_root(base, layout):
    """The session root of a layout below base: a plain folder, or a git repository on main with one commit."""
    if layout == "root":
        root = os.path.join(base, "ws one")
        os.makedirs(root)
        return root, root
    root = os.path.join(base, "repo two")
    os.makedirs(root)
    git(["init", "-q"], root)
    git(["config", "user.name", "Werk Test"], root)
    git(["config", "user.email", "test@example.com"], root)
    git(["switch", "-q", "-c", "main"], root)
    git(["commit", "-q", "--allow-empty", "-m", "start"], root)
    return root, os.path.join(root, "werk")


def build(layout):
    """ws new of the design kit's canned plan. Returns (workspace, session root, the ws new result)."""
    base = os.path.realpath(make_tmp())
    root, ws = session_root(base, layout)
    return ws, root, run_ws(["new", PLAN, "--dir", root], cwd=base)


def copy_sample(name, ws):
    """The sample copied into ws. In the nested layout (ws is werk inside a git repository) build.md
    gets the ## Base that 04_build's step 4 asks for there: the commit git rev-parse HEAD gives."""
    shutil.copytree(os.path.join(KIT, "samples", name), ws, dirs_exist_ok=True)
    if os.path.basename(ws) == "werk":
        base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=os.path.dirname(ws), capture_output=True, text=True,
                              check=True).stdout.strip()
        with open(os.path.join(ws, "stages", "04_build", "output", "sample", "build.md"), "a", encoding="utf-8") as handle:
            handle.write("\n## Base\n`%s`\n" % base)


def tree(folder):
    """{relative path: bytes} of every file below folder."""
    found = {}
    for here, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(here, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, folder)] = handle.read()
    return found


def check_lines(ws, stage, run):
    with open(os.path.join(ws, "stages", stage, "output", run, "check.md"), encoding="utf-8") as handle:
        return handle.read().splitlines()


def needs_you(ws):
    with open(os.path.join(ws, "NOW.md"), encoding="utf-8") as handle:
        return handle.read().split("## Needs you\n")[1].split("\n\n")[0].splitlines()


class DesignKitTest(TmpCase):
    def built(self, layout):
        ws, root, result = build(layout)
        self.ok(result)
        return ws, root

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def good_run(self, layout):
        """The good sample checked stage by stage, the pick passed in the person's words."""
        ws, root = self.built(layout)
        copy_sample("good", ws)
        for stage in SCRIPTED[:2]:
            self.ok(run_ws(["check", stage, "sample"], cwd=ws))
        self.ok(run_ws_as_owner(["check", "03_pick", "sample", "--pass", "b, the calmer header"], cwd=ws))
        for stage in SCRIPTED[2:]:
            self.ok(run_ws(["check", stage, "sample"], cwd=ws))
        return ws, root

    def test_kit_builds_from_canned_plan(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.built(layout)
                self.assertEqual(runs.stages(ws), STAGES)
                for path in ("_shared/look.md", "_shared/screenshots.md", "_tools/shot.py", "_tools/sheet.py"):
                    self.assertTrue(os.path.isfile(os.path.join(ws, path)), path)
                self.assertFalse(os.path.exists(os.path.join(ws, "_tools", "checks")))
                with open(os.path.join(ws, "AGENTS.md"), encoding="utf-8") as handle:
                    agents = handle.read()
                self.assertIn("| starting a new screen |", agents)
                rules = kitfile.load("design")["hard_rules"]
                self.assertIn("4. %s\n5. %s\n" % tuple(rules), agents)
                where = agents.split("## Where to look\n", 1)[1].split("\n## ", 1)[0]
                self.assertIn("[look.md](_shared/look.md)", where)
                self.assertIn("[screenshots.md](_shared/screenshots.md)", where)
                self.assertNotEqual(run_ws(["make", "stage", "x"], cwd=ws).returncode, 0)
                self.assertFalse([name for name in os.listdir(os.path.join(ws, "stages")) if name.endswith("x")])

    def test_design_render_same_bytes_twice(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                one, _ = self.built(layout)
                two, _ = self.built(layout)
                self.assertEqual(tree(one), tree(two))

    def test_every_kit_has_a_failing_bad_sample(self):
        for name in sorted(os.listdir(KITS)):
            if not os.path.isdir(os.path.join(KITS, name)):
                continue
            with self.subTest(kit=name):
                for sample in ("good", "bad"):
                    self.assertTrue(os.path.isdir(os.path.join(KITS, name, "samples", sample)), sample)
                path = os.path.join(TESTS, "test_kit_%s.py" % name)
                self.assertTrue(os.path.isfile(path), path)
                with open(path, encoding="utf-8") as handle:
                    self.assertIn("def test_bad_sample_fails(self):", handle.read())

    def test_doctor_and_links_pass_on_fresh_build(self):
        bin_folder = doctor_bin()
        no_browser = {"PATH": bin_folder}  # only what doctor needs: no browser on PATH (the probe may still find a macOS app by its path)
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.built(layout)
                doctor = run_ws(["doctor"], cwd=ws, env=no_browser)
                self.ok(doctor)
                self.assertEqual(doctor.stdout.splitlines()[0], "Healthy.")
                self.ok(subprocess.run([sys.executable, "-I", os.path.join(ws, "_tools", "links.py"), ws],
                                       capture_output=True, text=True))

    def test_good_sample_passes(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.built(layout)
                copy_sample("good", ws)
                for stage in SCRIPTED[:2]:
                    self.ok(run_ws(["check", stage, "sample"], cwd=ws))
                    self.assertNotIn("partial", "\n".join(check_lines(ws, stage, "sample")))
                before = tree(ws)
                self.assertEqual(run_ws(["check", "03_pick", "sample"], cwd=ws).returncode, 2)
                self.assertEqual(tree(ws), before)
                self.ok(run_ws(["brief"], cwd=ws))
                self.assertIn(REVIEW_LINE % "sample", needs_you(ws))
                self.ok(run_ws_as_owner(["check", "03_pick", "sample", "--pass", "b, the calmer header"], cwd=ws))
                for stage in SCRIPTED[2:]:
                    self.ok(run_ws(["check", stage, "sample"], cwd=ws))
                    self.assertNotIn("partial", "\n".join(check_lines(ws, stage, "sample")))
                self.assertTrue(runs.is_finished(ws, "sample"))
                self.ok(run_ws(["doctor"], cwd=ws))

    def test_bad_sample_fails(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.built(layout)
                copy_sample("bad", ws)
                for stage in SCRIPTED:
                    result = run_ws(["check", stage, "sample"], cwd=ws)
                    self.assertEqual(result.returncode, 1, stage + result.stdout + result.stderr)
                    self.assertEqual(check_lines(ws, stage, "sample")[0], BAD_REASONS[stage])

    def drafts_and_shots(self, layout, env):
        """ws make run sign-in, two drafts, shot.py at both widths for each. Returns (workspace, folder,
        the shot.py results)."""
        ws, _ = self.built(layout)
        self.ok(run_ws(["make", "run", "sign-in"], cwd=ws))
        folder = "stages/02_drafts/output/sign-in"
        os.makedirs(os.path.join(ws, folder), exist_ok=True)
        results = []
        for name in ("a", "b"):
            shutil.copy(os.path.join(KIT, "samples", "good", folder.replace("sign-in", "sample"), name + ".html"),
                        os.path.join(ws, folder, name + ".html"))
            for width in ("390", "1280"):
                results.append(subprocess.run(
                    [sys.executable, "-I", os.path.join(ws, "_tools", "shot.py"), "%s/%s.html" % (folder, name),
                     width, "%s/%s-%s.png" % (folder, name, width)],
                    cwd=ws, capture_output=True, text=True, env=dict(os.environ, **env)))
        return ws, folder, results

    def sheet_and_brief(self, ws, folder, suffix=".png"):
        """sheet.py on the drafts, the sheet pointing at both drafts at both widths (each file name ends
        -<width><suffix>), then ws brief and the review line in NOW.md."""
        self.ok(subprocess.run([sys.executable, "-I", os.path.join(ws, "_tools", "sheet.py"), folder,
                                "stages/03_pick/output/sign-in/sheet.html"], cwd=ws, capture_output=True, text=True))
        with open(os.path.join(ws, "stages", "03_pick", "output", "sign-in", "sheet.html"), encoding="utf-8") as handle:
            sheet = handle.read()
        for name in ("a", "b"):
            for width in (390, 1280):
                self.assertIn('src="../../../02_drafts/output/sign-in/%s-%d%s"' % (name, width, suffix), sheet)
        self.ok(run_ws(["brief"], cwd=ws))
        self.assertIn(REVIEW_LINE % "sign-in", needs_you(ws))

    def test_drafts_shot_and_sheet_end_to_end(self):
        browser = fake_browser(os.path.join(make_tmp(), "bin one"))
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, folder, results = self.drafts_and_shots(layout, {"WERK_BROWSER": browser})
                for result in results:
                    self.ok(result)
                self.ok(run_ws(["check", "02_drafts", "sign-in"], cwd=ws))
                self.assertNotIn("partial", "\n".join(check_lines(ws, "02_drafts", "sign-in")))
                self.sheet_and_brief(ws, folder)

    def test_no_browser_ends_in_partial(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, folder, results = self.drafts_and_shots(layout, {"WERK_BROWSER": ""})
                for result in results:
                    self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                    self.assertTrue(result.stderr.startswith("No browser found. Why: WERK_BROWSER is set and empty"),
                                    result.stderr)
                for name in ("a", "b"):
                    for width in (390, 1280):
                        with open(os.path.join(ws, folder, "%s-%d-pasted.png" % (name, width)), "wb") as handle:
                            handle.write(png_bytes(width * 2, 1))
                self.ok(run_ws(["check", "02_drafts", "sign-in"], cwd=ws))
                self.assertIn("| partial: ", check_lines(ws, "02_drafts", "sign-in")[1])
                self.sheet_and_brief(ws, folder, "-pasted.png")

    def test_passed_pick_is_locked(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.good_run(layout)
                path = os.path.join(ws, "stages", "03_pick", "output", "sample", "sheet.html")
                reason = guard.decide({"tool_name": "Write", "cwd": ws,
                                       "tool_input": {"file_path": path, "content": "x"}})
                self.assertTrue(reason and reason.startswith("WERK-GUARD: this run has passed"), reason)

    def test_sample_pngs_match_their_names(self):
        import struct
        import zlib

        found = 0
        for sample in ("good", "bad"):
            for here, _, names in os.walk(os.path.join(KIT, "samples", sample)):
                for name in names:
                    if not name.endswith(".png"):
                        continue
                    found += 1
                    with self.subTest(sample=sample, name=name):
                        width = int(re.match(r"^[a-z0-9-]+-(390|1280)\.png$", name).group(1))
                        expected_width = PLANTED.get((sample, name), width)
                        expected = png_bytes(expected_width, 1)
                        with open(os.path.join(here, name), "rb") as handle:
                            actual = handle.read()
                        # Signature + IHDR (first 33 bytes) and IEND (last 12 bytes) match; IDAT
                        # decompresses to the exact same grey pixel row across zlib implementations.
                        self.assertEqual(actual[:33], expected[:33])
                        self.assertEqual(actual[-12:], expected[-12:])
                        idat_len = struct.unpack(">I", actual[33:37])[0]
                        self.assertEqual(actual[37:41], b"IDAT")
                        self.assertEqual(zlib.decompress(actual[41:41 + idat_len]), b"\x00" + b"\x80" * expected_width)
        self.assertEqual(found, 24)

    def test_old_software_workspace_still_healthy(self):
        # Review Focus 4: a workspace built by the 0.2.0 plugin stays Healthy with this branch.
        if subprocess.run(["git", "cat-file", "-e", OLD_COMMIT + "^{commit}"], cwd=ROOT,
                          capture_output=True).returncode != 0:
            if "CI" in os.environ:
                self.fail("git cannot read %s: CI needs fetch-depth 0" % OLD_COMMIT)
            self.skipTest("git cannot read %s" % OLD_COMMIT)
        old = os.path.join(os.path.realpath(make_tmp()), "plugin 0.2.0")
        os.makedirs(old)
        archive = subprocess.run(["git", "archive", OLD_COMMIT, "plugins/werk"], cwd=ROOT, capture_output=True,
                                 check=True).stdout
        subprocess.run(["tar", "-x", "-C", old], input=archive, check=True, capture_output=True)
        old_ws = os.path.join(old, "plugins", "werk", "bin", "ws")
        old_plan = os.path.join(old, "plugins", "werk", "kits", "software", "plan.json")
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                base = os.path.realpath(make_tmp())
                root, ws = session_root(base, layout)
                made = subprocess.run([sys.executable, "-I", old_ws, "new", old_plan, "--dir", root], cwd=base,
                                      capture_output=True, text=True)
                self.ok(made)
                with open(os.path.join(ws, "NOW.md"), encoding="utf-8") as handle:
                    before = handle.read()
                doctor = run_ws(["doctor"], cwd=ws)
                self.ok(doctor)
                non_version = [
                    line for line in doctor.stdout.splitlines()
                    if (line.startswith("[stops work]") or line.startswith("[weakens it]"))
                    and "The workspace was created with Werk 0.2.0" not in line
                ]
                self.assertEqual(non_version, [], doctor.stdout)
                self.ok(run_ws(["brief"], cwd=ws))
                with open(os.path.join(ws, "NOW.md"), encoding="utf-8") as handle:
                    self.assertEqual(handle.read(), before)


if __name__ == "__main__":
    unittest.main()
