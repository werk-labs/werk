import json
import os
import shutil
import subprocess
import sys

from helpers import LAYOUTS, PLUGIN, TmpCase, make_tmp, run_ws, run_ws_as_owner

from werk import runs

KIT = os.path.join(PLUGIN, "kits", "blank")
PLAN = os.path.join(KIT, "plan.json")
STAGES = ["01_gather", "02_draft", "03_finish"]


def git(args, cwd):
    subprocess.run(["git"] + list(args), cwd=cwd, check=True, capture_output=True)


def build(layout):
    """ws new from the kit's canned plan. Returns (workspace, the ws new result)."""
    base = os.path.realpath(make_tmp())
    if layout == "root":
        folder = os.path.join(base, "ws one")
        os.makedirs(folder)
        ws = folder
    else:
        folder = os.path.join(base, "repo two")
        os.makedirs(folder)
        git(["init", "-q"], folder)
        git(["config", "user.name", "Werk Test"], folder)
        git(["config", "user.email", "test@example.com"], folder)
        git(["commit", "-q", "--allow-empty", "-m", "start"], folder)
        ws = os.path.join(folder, "werk")
    return ws, run_ws(["new", PLAN, "--dir", folder], cwd=base)


def copy_sample(name, ws):
    shutil.copytree(os.path.join(KIT, "samples", name), ws, dirs_exist_ok=True)


class BlankKitTest(TmpCase):
    def built(self, layout):
        ws, result = build(layout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return ws

    def test_kit_builds_from_canned_plan(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws = self.built(layout)
                self.assertEqual(runs.stages(ws), STAGES)
                with open(os.path.join(ws, "_meta", "workspace.json"), encoding="utf-8") as handle:
                    self.assertEqual(json.load(handle)["kit"], "blank")

    def test_doctor_and_links_pass_on_fresh_build(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws = self.built(layout)
                doctor = run_ws(["doctor"], cwd=ws)
                self.assertEqual(doctor.returncode, 0, doctor.stdout + doctor.stderr)
                links = subprocess.run(
                    [sys.executable, "-I", os.path.join(ws, "_tools", "links.py"), ws],
                    capture_output=True, text=True)
                self.assertEqual(links.returncode, 0, links.stdout + links.stderr)

    def test_good_sample_passes(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws = self.built(layout)
                copy_sample("good", ws)
                for stage in STAGES:
                    result = run_ws_as_owner(["check", stage, "sample", "--pass", "ok"], cwd=ws)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                for stage in STAGES:
                    output = os.path.join(ws, "stages", stage, "output", "sample")
                    self.assertTrue([n for n in os.listdir(output) if n != "check.md"], stage)
                self.assertTrue(runs.is_finished(ws, "sample"))
                doctor = run_ws(["doctor"], cwd=ws)
                self.assertEqual(doctor.returncode, 0, doctor.stdout + doctor.stderr)

    def test_bad_sample_fails(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws = self.built(layout)
                copy_sample("bad", ws)
                doctor = run_ws(["doctor"], cwd=ws)
                self.assertEqual(doctor.returncode, 1, doctor.stdout + doctor.stderr)
                self.assertTrue([line for line in doctor.stdout.splitlines()
                                 if "stops work" in line and "02_draft" in line], doctor.stdout)

    def test_kit_json_has_at_most_three_questions(self):
        with open(os.path.join(KIT, "kit.json"), encoding="utf-8") as handle:
            kit = json.load(handle)
        self.assertLessEqual(len(kit["questions"]), 3)
