import hashlib
import json
import os
import re
import subprocess
import unittest

from helpers import LAYOUTS, PLUGIN, MediaKitTests, TmpCase, make_tmp, run_ws, tree

from werk import kitfile, paths, plan, scaffold

KIT = os.path.join(PLUGIN, "kits", "video")
STAGES = ["01_brief", "02_script", "03_storyboard", "04_assemble", "05_render"]
HEADINGS = ["## Inputs", "## Process", "## Outputs", "## Check"]
FIRST_QUESTION = "Where are the original clips?"
SHARED = ["platform-specs.md", "versions.md"]
ROWS = ["| name | width | height | fps | longest | loudness | peak |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        "| wide-4k | 3840 | 2160 | 25 | 600 | -14 | -1 |",
        "| wide-hd | 1920 | 1080 | 25 | 600 | -14 | -1 |",
        "| tall-hd | 1080 | 1920 | 30 | 90 | -14 | -1 |"]
CONTACT = ('python3 -I _tools/contact.py "stages/03_storyboard/output/<run>/sheet.tsv" '
           '"stages/03_storyboard/output/<run>/sheet.html"')
CLIPS = "python3 -I _tools/clips.py <run>"
CLIPS_FOLDER = "python3 -I _tools/clips.py <run> <folder>"
CLIPS_PAGE = ('python3 -I _tools/contact.py "renders/<run>/clips-v<N>/sheet.tsv" '
              '"renders/<run>/clips-v<N>/clips.html"')
ALLOWED = ("ws make run <slug>", "ws check {{folder}}{{run}}", "ws check 03_storyboard <run> --pass '<words>'",
           "ws check <stage> <run> --reopen '<words>'", "python3 -I _tools/frames.py <run>", CONTACT,
           "python3 -I _tools/render.py draft <run>", "python3 -I _tools/render.py full <run>",
           'ln -s "<folder>" footage', "mkdir footage", CLIPS, CLIPS_FOLDER, CLIPS_PAGE)
COMMAND_STARTS = ("ws ", "python3 ", "ln ", "mkdir ", "ffmpeg ", "ffprobe ", "exiftool ", "git ", "cp ", "mv ", "rm ",
                  "sh ", "bash ", "chmod ", "touch ", "cat ", "open ")
BRANDS = ("youtube", "instagram", "tiktok", "facebook", "vimeo", "snapchat", "twitter", "linkedin", "reels",
          "gopro", "dji", "sony", "canon", "nikon", "iphone")


def unlisted_commands(text):
    """Backticked commands in text that the allow list does not hold."""
    return [command for command in re.findall(r"`([^`]*)`", text)
            if command.startswith(COMMAND_STARTS) and command not in ALLOWED]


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
    names = ["new.md"] + ["contracts/%s.md" % stage for stage in STAGES] + ["shared/" + name for name in SHARED]
    return [(name, read(*name.split("/"))) for name in names]


class VideoKitDataTest(unittest.TestCase):
    def test_kit_loads_clean(self):
        self.assertEqual(kitfile.problems(paths.load_kit("video"), "video"), [])
        kit = kitfile.load("video")
        self.assertEqual((kit["name"], kit["run_word"]), ("video", "video"))
        self.assertEqual(len(kit["questions"]), 2)
        self.assertTrue(kit["questions"][0].startswith(FIRST_QUESTION))
        self.assertEqual(len(kit["hard_rules"]), 2)
        self.assertEqual(kitfile.shared_files("video"), SHARED)
        self.assertEqual(kit["protected"], ["footage"])
        self.assertEqual(kit["rendered"], ["renders/", "_scratch/"])
        self.assertEqual(kit["review_artifact"], "the contact sheet, sheet.html in the 03_storyboard run folder")
        self.assertNotIn("guard", kit_json())
        self.assertEqual(kitfile.tool_scripts("video"), ["clips.py", "contact.py", "frames.py", "render.py"])

    def test_five_fixed_stages_and_review_stage(self):
        kit = kitfile.load("video")
        self.assertEqual(kitfile.stage_folders(kit["stages"]), STAGES)
        self.assertEqual(kit["review_stage"], "03_storyboard")
        self.assertEqual(sorted(os.listdir(os.path.join(KIT, "contracts"))), [s + ".md" for s in STAGES])

    def test_contracts_have_four_headings(self):
        for stage in STAGES:
            with self.subTest(stage=stage):
                text = contract(stage)
                self.assertEqual([line for line in text.splitlines() if line.startswith("## ")], HEADINGS)
                self.assertTrue(section(text, "## Check").strip().endswith("`ws check {{folder}}{{run}}`."))
                for run_folders in (True, False):
                    values = dict(scaffold.stage_values("", run_folders), folder=stage, title="T", job="J.")
                    self.assertNotIn("{{", scaffold.fill(text, **values))

    def test_contract_inputs_are_backticked_run_paths(self):
        expected = {
            "01_brief": ["`../../_shared/platform-specs.md`"],
            "02_script": ["`../01_brief/output/<run>/brief.md`"],
            "03_storyboard": ["`../01_brief/output/<run>/brief.md`", "`../02_script/output/<run>/script.md`"],
            "04_assemble": ["`../01_brief/output/<run>/brief.md`", "`../03_storyboard/output/<run>/shots.md`"],
            "05_render": ["`../01_brief/output/<run>/brief.md`", "`../03_storyboard/output/<run>/shots.md`",
                          "`../04_assemble/output/<run>/`", "`../../_shared/platform-specs.md`"],
        }
        for stage in STAGES:
            with self.subTest(stage=stage):
                inputs = section(contract(stage), "## Inputs")
                self.assertNotIn("](", inputs)
                for path in expected[stage]:
                    self.assertIn(path, inputs)
                for line in inputs.splitlines():
                    if "/" in line and line.startswith("- ") and "{{" not in line:
                        self.assertRegex(line, r"`\.\./[^` ]+`", line)

    def test_platform_table_rows(self):
        text = read("shared", "platform-specs.md")
        self.assertTrue(text.startswith("# Platform rows of {{name}}\n"))
        self.assertIn("Edit a row or add one; a brief names one row.", text)
        rows = [line for line in section(text, "## Rows").splitlines() if line.startswith("|")]
        self.assertEqual(rows, ROWS)
        self.assertNotIn("{{", scaffold.fill(text, name="n", purpose="p", checks=""))

    def test_kit_text_names_allowed_commands_only(self):
        found = []
        for name, text in kit_texts():
            for command in re.findall(r"`([^`]*)`", text):
                if command.startswith(COMMAND_STARTS):
                    found.append(command)
                    with self.subTest(file=name, command=command):
                        self.assertIn(command, ALLOWED)
            self.assertEqual(unlisted_commands(text), [], name)
            self.assertNotIn("git add -A", text)
        self.assertEqual(set(found), set(ALLOWED))

    def test_allow_list_check_reports_a_planted_command(self):
        text = contract("03_storyboard") + "\n- `cp a b`\n"
        self.assertEqual(unlisted_commands(text), ["cp a b"])
        self.assertEqual(unlisted_commands(contract("03_storyboard")), [])

    def test_new_md_under_5000_bytes(self):
        with open(os.path.join(KIT, "new.md"), "rb") as handle:
            data = handle.read()
        self.assertLess(len(data), 5000)
        text = data.decode("utf-8")
        self.assertIn("empty folder by default", text)
        self.assertIn("only when the person named the video kit", text)
        self.assertIn("`werk/`", text)
        self.assertIn("They are fixed", text)
        self.assertIn("ffmpeg", text)
        self.assertLess(text.index("After doctor"), text.index('ln -s "<folder>" footage'))
        self.assertLess(text.index('ln -s "<folder>" footage'), text.index("`ws make run <slug>`"))
        self.assertIn("`mkdir footage`", text)
        self.assertNotIn("Glob", text)
        self.assertIn("`%s` lists the footage" % CLIPS, text)

    def test_plan_json_is_valid_and_matches_kit_stages(self):
        data = json.loads(read("plan.json"))
        self.assertEqual(plan.validate_plan(data), [])
        self.assertEqual(data["kit"], "video")
        self.assertTrue(data["name"] and data["purpose"])
        self.assertEqual(data["stages"], kit_json()["stages"])
        self.assertEqual(kitfile.stage_folders(data["stages"]), STAGES)
        self.assertEqual((data["protected"], data["answers"], data["existing_docs"]), ([], [], []))
        self.assertNotIn("checks", data)

    def test_every_tool_has_probe_reason_and_install(self):
        tools = kit_json()["tools"]
        self.assertEqual([(t["name"], t["required"]) for t in tools], [("python3", True), ("ffmpeg", True)])
        self.assertEqual(tools[0], paths.load_kit("blank")["tools"][0])
        self.assertEqual(tools[1]["probe"], "command -v ffmpeg && command -v ffprobe")
        self.assertEqual(tools[1]["reason"], "cuts, drafts, renders and the checks read every clip with it")
        self.assertEqual(tools[1]["install"], {"macos": "brew install ffmpeg", "linux": "sudo apt install ffmpeg",
                                               "windows": "winget install Gyan.FFmpeg"})
        for tool in tools:
            with self.subTest(tool=tool["name"]):
                self.assertTrue(tool["probe"])
                self.assertTrue(tool["reason"])
                self.assertTrue({"macos", "linux"} <= set(tool["install"]))

    def test_no_em_dash(self):
        for root, _, names in os.walk(KIT):
            for name in names:
                with self.subTest(name=name):
                    with open(os.path.join(root, name), encoding="utf-8") as handle:
                        self.assertNotIn("\N{EM DASH}", handle.read())

    def test_names_no_brand_or_person(self):
        for root, _, names in os.walk(KIT):
            for name in names:
                with open(os.path.join(root, name), encoding="utf-8") as handle:
                    words = set(re.findall(r"\w+", handle.read().lower()))
                for brand in BRANDS:
                    with self.subTest(name=name, brand=brand):
                        self.assertNotIn(brand, words)

    def test_01_brief_accepts_a_copied_footage_folder(self):
        step = section(contract("01_brief"), "## Process").splitlines()[1]
        self.assertNotIn("is not a link", step)
        self.assertIn("A real `footage/` folder with clips in it is fine", step)
        for stop in ("missing", "points to nothing", "the workspace or a folder above it"):
            self.assertIn(stop, step)

    def test_03_storyboard_check_writes_no_verdict(self):
        text = contract("03_storyboard")
        self.assertNotIn("Until a verdict exists", text)
        self.assertIn("On exit 4 ws check writes nothing", section(text, "## Check"))
        self.assertIn("only with the person's words", text)
        self.assertIn("`_archive/03_storyboard/<run>-<n>/`", section(text, "## Process"))

    def test_assemble_and_render_state_the_real_rules(self):
        for stage in ("04_assemble", "05_render"):
            with self.subTest(stage=stage):
                check = section(contract(stage), "## Check")
                self.assertIn("the brief's seconds times the row's fps", check)
        repeat = "the clip's fps times the speed is under 0.99 times the output fps, unless its fill is `blend`"
        self.assertIn(repeat, contract("04_assemble"))

    def test_versions_md_states_the_next_number(self):
        text = read("shared", "versions.md")
        self.assertIn("one more than the highest number found on any media file or record of that name", text)
        self.assertIn("A gap is never filled.", text)
        self.assertNotIn("next free number", text)
    def test_storyboard_contract_surveys_before_shots(self):
        process = section(contract("03_storyboard"), "## Process")
        self.assertLess(process.index("`%s`" % CLIPS), process.index("Write `shots.md`"))
        self.assertLess(process.index("`%s`" % CLIPS_PAGE), process.index("Write `shots.md`"))
        self.assertIn("Never list or read `footage/` another way", process)
        self.assertIn("run clips.py again; it writes the next folder", process)
        survey = [line for line in process.splitlines() if "`%s`" % CLIPS in line][0]
        self.assertIn("Bash timeout of 600000 ms, or in the background", survey)
        brief = section(contract("01_brief"), "## Process")
        self.assertIn("sounds included, run `%s`" % CLIPS, brief)
        self.assertIn("a folder `renders/<run>/clips-v<N>/`", read("shared", "versions.md"))
        self.assertIn("The files clips.py writes in a survey folder are never changed; contact.py adds clips.html to "
                      "it once.", read("shared", "versions.md"))

    def test_03_storyboard_archives_before_every_new_sheet(self):
        process = section(contract("03_storyboard"), "## Process")
        self.assertIn("Every time you make the sheet again, after a failed check or a rejection, first move "
                      "`sheet.tsv`, `sheet.html` and `frames/` into `_archive/03_storyboard/<run>-<n>/`", process)
        fail_step = [line for line in process.splitlines() if "when it fails" in line][0]
        self.assertIn("archive", fail_step)

    def test_assemble_and_render_never_edit_a_version(self):
        for stage in ("04_assemble", "05_render"):
            with self.subTest(stage=stage):
                check = section(contract(stage), "## Check")
                self.assertNotIn("edit the output in place", check)
                self.assertIn("A failed check is fixed at its cause; then render.py runs again and writes the next "
                              "version. A render or a record is never edited, renamed or deleted.", check)

    def test_readme_draft_steps_check_04_assemble(self):
        with open(os.path.join(PLUGIN, "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        video = readme.split("- Video:", 1)[1].split("- Photo:", 1)[0]
        self.assertIn("ws check 04_assemble <run>", video[video.index("render.py"):])


class VideoKitBuildTest(TmpCase):
    def built(self, layout):
        base = os.path.realpath(make_tmp())
        root = os.path.join(base, "ws one" if layout == "root" else "repo two")
        os.makedirs(root)
        if layout == "nested":
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        result = run_ws(["new", os.path.join(KIT, "plan.json"), "--dir", root], cwd=base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return root, root if layout == "root" else os.path.join(root, "werk")

    def test_ignore_block_holds_footage_renders_scratch(self):
        prefix = {"root": "/", "nested": "/werk/"}
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                root, _ = self.built(layout)
                with open(os.path.join(root, ".gitignore"), encoding="utf-8") as handle:
                    block = handle.read()
                for entry in ("footage", "renders/", "_scratch/"):
                    line = prefix[layout] + entry
                    self.assertIn("\n%s\n" % line, block)
                    self.assertLess(block.index(line), block.index("# werk:end"))

    def test_workspace_json_protects_footage(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                _, ws = self.built(layout)
                with open(os.path.join(ws, "_meta", "workspace.json"), encoding="utf-8") as handle:
                    self.assertEqual(json.load(handle)["protected"], ["footage"])


STORY = "stages/03_storyboard/output/sample"


class VideoKitSampleTest(MediaKitTests, TmpCase):
    KIT, WORD, REVIEW, LOCKED, MISSING = KIT, "video", "03_storyboard", "shots.md", ("ffmpeg",)
    GOOD = (("check", "01_brief"), ("check", "02_script"), ("tool", "frames.py", "sample"),
            ("tool", "contact.py", STORY + "/sheet.tsv", STORY + "/sheet.html"), ("review",),
            ("tool", "render.py", "draft", "sample"), ("check", "04_assemble"),
            ("tool", "render.py", "full", "sample"), ("check", "05_render"))
    BAD = {
        "01_brief": "brief.md: 120 s is longer than tall-hd allows (90 s)",
        "02_script": "script.md: the beats add up to 100.0 s; the brief asks 120 s (108 to 132)",
        "03_storyboard": "sheet.html has no picture for s03",
        "04_assemble": "s02: day/b.mp4 is 30 fps; at speed 0.5 that is 15 frames a second for 30 fps, so frames "
                       "repeat; set fill to blend or choose a clip of 60 fps or more",
        "05_render": "render v1 is -9.5 LUFS; tall-hd asks -14 (-15 to -13)",
    }

    def test_bad_sample_fails(self):
        self.bad_sample_fails()

    def test_correction_after_render_gives_v2(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, path = self.good_run(layout)
                v1 = {name: tree(os.path.join(ws, folder))[name] for folder, name in (
                    ("renders/sample", "sample-v1.mp4"), ("stages/05_render/output/sample", "render-v1.md"))}
                for stage in ("03_storyboard", "04_assemble", "05_render"):
                    self.ok(self.owner_check(ws, path, stage, "--reopen", "start s02 one second later"))
                archive = os.path.join(ws, "_archive", "03_storyboard", "sample-1")
                os.makedirs(archive)
                for name in ("sheet.tsv", "sheet.html", "frames"):
                    os.rename(os.path.join(ws, STORY, name), os.path.join(archive, name))
                shots = os.path.join(ws, STORY, "shots.md")
                with open(shots, encoding="utf-8") as handle:
                    text = handle.read()
                with open(shots, "w", encoding="utf-8") as handle:
                    handle.write(text.replace("| s02 | day/b.mp4 | 0 |", "| s02 | day/b.mp4 | 1 |"))
                self.run_steps(ws, path, self.GOOD[2:], asks=False)
                records = tree(os.path.join(ws, "stages", "05_render", "output", "sample"))
                digest = hashlib.sha256(tree(os.path.join(ws, STORY))["shots.md"]).hexdigest()
                self.assertIn(("- shots sha256: %s\n" % digest).encode(), records["render-v2.md"])
                self.assertNotIn(("- shots sha256: %s\n" % digest).encode(), records["render-v1.md"])
                self.assertTrue(os.path.isfile(os.path.join(ws, "renders", "sample", "sample-v2.mp4")))
                for folder, name in (("renders/sample", "sample-v1.mp4"),
                                     ("stages/05_render/output/sample", "render-v1.md")):
                    self.assertEqual(tree(os.path.join(ws, folder))[name], v1[name])


if __name__ == "__main__":
    unittest.main()
