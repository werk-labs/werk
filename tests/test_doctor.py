"""ws doctor: tags, fixes, exit code, and that it changes nothing."""
import hashlib
import json
import os
import shutil
from unittest import mock

import contextlib
import io

from helpers import LAYOUTS, TmpCase, make_dir_link, make_kits, make_tmp, run_ws, run_ws_as_owner

from werk import doctor, paths

PLAN = {
    "kit": "blank",
    "name": "Doctor notes",
    "purpose": "Check the doctor.",
    "stages": [
        {"title": "Spec", "job": "Write what the change must do."},
        {"title": "Plan", "job": "Turn the spec into steps."},
    ],
    "protected": ["vault/"],
    "answers": [],
    "existing_docs": [],
}
HEADINGS = ("## Inputs", "## Process", "## Outputs", "## Check")


def _git(args, cwd):
    import subprocess

    subprocess.run(["git"] + list(args), cwd=cwd, check=True, capture_output=True)


def fresh(layout):
    """A workspace built by the real ws new. Returns (workspace, session root)."""
    base = os.path.realpath(make_tmp())
    plan = os.path.join(base, "plan one.json")
    with open(plan, "w", encoding="utf-8") as handle:
        json.dump(PLAN, handle)
    if layout == "root":
        root = os.path.join(base, "ws one")
        os.makedirs(root)
    else:
        root = os.path.join(base, "repo two")
        os.makedirs(root)
        _git(["init", "-q"], root)
    result = run_ws(["new", plan, "--dir", root], cwd=base)
    assert result.returncode == 0, result.stderr
    return (root if layout == "root" else os.path.join(root, "werk")), root


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def tree_hash(folder):
    found = {}
    for here, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in sorted(dirs + names):
            path = os.path.join(here, name)
            rel = os.path.relpath(path, folder)
            if os.path.isfile(path):
                with open(path, "rb") as handle:
                    found[rel] = hashlib.sha256(handle.read()).hexdigest()
            else:
                found[rel] = "dir"
    return found


def icm_workspace():
    """An icm-architect style workspace (no run folders, no preferences file). Returns its folder."""
    folder = os.path.join(os.path.realpath(make_tmp()), "ws one")
    put(os.path.join(folder, "AGENTS.md"),
        "# Video notes\n\nThis workspace turns raw footage notes into finished scripts.\n\n"
        "## Where things live\n\n| Folder | What it holds |\n|---|---|\n"
        "| stages/ | one folder per step, each with its contract |\n"
        "| _shared/ | rules every stage reads |\n\n"
        "## Routing\n\n| When you are | Read |\n|---|---|\n"
        "| starting a new run | [the first stage](stages/01_x/CONTEXT.md) |\n"
        "| asked for status | [the map](CONTEXT.md) |\n\n"
        "| Stage | Contract |\n|---|---|\n"
        "| 01_x | [CONTEXT](stages/01_x/CONTEXT.md) |\n"
        "| 02_y | [CONTEXT](stages/02_y/CONTEXT.md) |\n")
    put(os.path.join(folder, "CLAUDE.md"), "@AGENTS.md\n")
    put(os.path.join(folder, "CONTEXT.md"), "# Video notes\n\n1. stages/01_x\n2. stages/02_y\n")
    put(os.path.join(folder, "_shared", "rules.md"), "# Rules\n\nWrite plainly.\n")
    os.makedirs(os.path.join(folder, "_tools"))
    shutil.copy(os.path.join(doctor.VENDOR, "links.py"), os.path.join(folder, "_tools", "links.py"))
    inputs = {"01_x": "- `_shared/rules.md`",
              "02_y": "- `stages/01_x/output/draft.md`\n- `_shared/rules.md`"}
    for stage in ("01_x", "02_y"):
        put(os.path.join(folder, "stages", stage, "CONTEXT.md"),
            "# %s\n\n## Inputs\n%s\n\n## Process\nDo it.\n\n## Outputs\n"
            "- `output/draft.md`\n\n## Check\nRead it.\n" % (stage, inputs[stage]))
        put(os.path.join(folder, "stages", stage, "output", "draft.md"), "A draft.\n")
    return folder


class DoctorTest(TmpCase):
    def doctor(self, cwd):
        return run_ws(["doctor"], cwd=cwd)

    def has(self, ws, tag, words, fix=True):
        found = [text for t, text in doctor.findings(ws) if t == tag and words in text]
        self.assertTrue(found, "no [%s] finding with %r in %r" % (tag, words, doctor.findings(ws)))
        if fix:
            self.assertRegex(found[0], r"Fix: \S")
        else:
            self.assertNotIn("Fix:", found[0])
        return found[0]

    def lacks(self, ws, words):
        self.assertFalse([text for _, text in doctor.findings(ws) if words in text])

    def each_layout(self, plant, tag, words, fix=True):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root = fresh(layout)
                plant(ws, root)
                self.has(ws, tag, words, fix)

    # --- fresh and adopted -------------------------------------------------

    def _healthy(self, layout):
        ws, root = fresh(layout)
        for cwd in (root, os.path.join(ws, "stages")):
            result = self.doctor(cwd)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            lines = result.stdout.splitlines()
            self.assertEqual(lines[0], "Healthy.")
            self.assertTrue(all(line.startswith("[not enabled] ") for line in lines[1:-1]), lines)
            self.assertRegex(lines[-1], r"^0 stop work, 0 weaken it, [0-9]+ not enabled$")
            self.assertEqual(result.stderr, "")

    def test_fresh_workspace_is_healthy_root(self):
        self._healthy("root")

    def test_fresh_workspace_is_healthy_nested(self):
        self._healthy("nested")

    def test_adopted_icm_workspace_has_no_stops_work(self):
        folder = icm_workspace()
        with open(os.path.join(folder, "AGENTS.md"), encoding="utf-8") as handle:
            self.assertIn("## Routing", handle.read())
        self.assertEqual(run_ws(["new", "--adopt", "--dir", folder], cwd=folder).returncode, 0)
        found = doctor.findings(folder)
        self.assertEqual([t for t in found if t[0] == "stops work"], [])
        self.assertTrue(any(t == "not enabled" and "Run folders are off" in x for t, x in found))
        self.assertFalse(any("draft.md" in x for _, x in found))
        self.assertEqual(self.doctor(folder).returncode, 0)

    def test_outside_a_workspace_exits_2(self):
        result = self.doctor(os.path.realpath(make_tmp()))
        self.assertEqual(result.returncode, 2)
        self.assertIn("No workspace here", result.stderr)

    # --- stops work --------------------------------------------------------

    def test_unreadable_workspace_json(self):
        def plant(ws, root):
            put(os.path.join(ws, "_meta", "workspace.json"), "{not json")
        self.each_layout(plant, "stops work", "workspace.json")
        ws, _ = fresh("root")
        plant(ws, None)
        result = self.doctor(ws)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)

    def test_no_stages(self):
        self.each_layout(lambda ws, root: shutil.rmtree(os.path.join(ws, "stages")),
                         "stops work", "No stage")

    def test_stage_without_context(self):
        self.each_layout(lambda ws, root: os.remove(os.path.join(ws, "stages", "02_plan", "CONTEXT.md")),
                         "stops work", "02_plan has no CONTEXT.md")

    def test_stage_contract_missing_heading(self):
        def plant(ws, root):
            path = os.path.join(ws, "stages", "01_spec", "CONTEXT.md")
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            put(path, text.replace("## Check", "## Checks"))
        self.each_layout(plant, "stops work", "## Check")

    def test_no_entry_file(self):
        def plant(ws, root):
            for name in ("AGENTS.md", "CLAUDE.md"):
                if os.path.exists(os.path.join(ws, name)):
                    os.remove(os.path.join(ws, name))
        self.each_layout(plant, "stops work", "No entry file")

    def test_broken_link(self):
        self.each_layout(lambda ws, root: put(os.path.join(ws, "_shared", "note.md"), "[a](gone.md)\n"),
                         "stops work", "gone.md")

    def test_bad_verdict_first_line(self):
        self.each_layout(lambda ws, root: (
            run_ws(["make", "run", "one"], cwd=ws),
            put(os.path.join(ws, "stages", "01_spec", "output", "one", "check.md"), "maybe\n")),
            "stops work", "first line")
        ws, _ = fresh("root")
        run_ws(["make", "run", "one"], cwd=ws)
        put(os.path.join(ws, "stages", "01_spec", "output", "one", "check.md"), "maybe\n")
        text = self.has(ws, "stops work", "first line")
        self.assertIn('Fix: record it again with ws check 01_spec one --pass "<the owner\'s words>" '
                      '(or --fail "<why>")', text)
        result = run_ws_as_owner(["check", "01_spec", "one", "--pass", "looks right"], cwd=ws)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.lacks(ws, "first line")

    # --- weakens it --------------------------------------------------------

    def test_preferences_past_40_lines(self):
        self.each_layout(lambda ws, root: put(os.path.join(ws, "_shared", "preferences.md"), "x\n" * 41),
                         "weakens it", "preferences.md")

    def test_stage_order(self):
        def plant(ws, root):
            run_ws(["make", "run", "one"], cwd=ws)
            put(os.path.join(ws, "stages", "01_spec", "output", "one", "a.md"), "a\n")
            put(os.path.join(ws, "stages", "02_plan", "output", "one", "b.md"), "b\n")
        self.each_layout(plant, "weakens it", "01_spec/one has files and no verdict")

    def _order_findings(self, plant):
        ws, _ = fresh("root")
        run_ws(["make", "run", "one"], cwd=ws)
        plant(ws)
        return [x for t, x in doctor.findings(ws) if "no verdict" in x or "has no pass" in x]

    def test_stage_order_skips_empty_earlier_stage(self):
        self.assertEqual(self._order_findings(lambda ws: put(
            os.path.join(ws, "stages", "02_plan", "output", "one", "b.md"), "b\n")), [])

    def test_stage_order_skips_earlier_stage_with_fail_verdict(self):
        def plant(ws):
            put(os.path.join(ws, "stages", "01_spec", "output", "one", "a.md"), "a\n")
            put(os.path.join(ws, "stages", "01_spec", "output", "one", "check.md"), "fail: no\n")
            put(os.path.join(ws, "stages", "02_plan", "output", "one", "b.md"), "b\n")
        self.assertEqual(self._order_findings(plant), [])

    def test_stage_order_skips_later_stage_with_only_a_verdict(self):
        def plant(ws):
            put(os.path.join(ws, "stages", "01_spec", "output", "one", "a.md"), "a\n")
            put(os.path.join(ws, "stages", "02_plan", "output", "one", "check.md"), "pass\n")
        self.assertEqual(self._order_findings(plant), [])

    def test_copied_script_missing_or_different(self):
        self.each_layout(lambda ws, root: os.remove(os.path.join(ws, "_tools", "index.py")),
                         "weakens it", "_tools/index.py is missing")
        self.each_layout(lambda ws, root: put(os.path.join(ws, "_tools", "links.py"), "print('0 broken')\n"),
                         "weakens it", "_tools/links.py differs")

    def test_doctor_runs_the_bundled_link_check(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root = fresh(layout)
                marker = os.path.join(ws, "ran.txt")
                put(os.path.join(ws, "_tools", "links.py"),
                    "open(%r, 'w').write('x')\nprint('0 broken')\n" % marker)
                put(os.path.join(ws, "_shared", "note.md"), "[a](gone.md)\n")
                self.has(ws, "weakens it", "_tools/links.py differs")
                self.has(ws, "stops work", "gone.md")
                self.assertFalse(os.path.exists(marker))

    def test_missing_copied_scripts_fix_makes_tools_folder(self):
        folder = os.path.join(os.path.realpath(make_tmp()), "ws one")
        put(os.path.join(folder, "CLAUDE.md"), "# Notes\n")
        put(os.path.join(folder, "stages", "01_x", "CONTEXT.md"), "# 01_x\n\n" + "\n\n".join(HEADINGS) + "\n")
        self.assertEqual(run_ws(["new", "--adopt", "--dir", folder], cwd=folder).returncode, 0)
        lines = [line for line in self.doctor(folder).stdout.splitlines() if "_tools/" in line]
        self.assertEqual(len(lines), 2, lines)
        if os.name == "nt":
            return
        import subprocess

        for line in lines:
            self.assertTrue(line.startswith("[weakens it] "), line)
            result = subprocess.run(["sh", "-c", line.split("Fix: ", 1)[1]], cwd=folder,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.lacks(folder, "_tools/")

    def test_folder_at_copied_script_is_a_finding(self):
        ws, _ = fresh("root")
        os.remove(os.path.join(ws, "_tools", "index.py"))
        os.makedirs(os.path.join(ws, "_tools", "index.py"))
        put(os.path.join(ws, "_tools", "index.py", "keep.txt"), "mine\n")
        text = self.has(ws, "weakens it", "_tools/index.py")
        self.assertNotIn("Traceback", self.doctor(ws).stderr)
        if os.name == "nt":
            return
        import subprocess

        command = text.split("Fix: ", 1)[1]
        self.assertEqual(subprocess.run(["sh", "-c", command], cwd=ws).returncode, 0)
        self.lacks(ws, "_tools/index.py")
        self.assertTrue(os.path.isfile(os.path.join(ws, "_tools", "index.py.old", "keep.txt")))

    def test_copy_repair_picks_a_free_backup_name(self):
        ws, _ = fresh("root")
        os.remove(os.path.join(ws, "_tools", "index.py"))
        put(os.path.join(ws, "_tools", "index.py", "keep.txt"), "mine\n")
        put(os.path.join(ws, "_tools", "index.py.old"), "older\n")
        text = self.has(ws, "weakens it", "_tools/index.py is not a file")
        self.assertIn("index.py.old-2", text)
        if os.name == "nt":
            return
        import subprocess

        self.assertEqual(subprocess.run(["sh", "-c", text.split("Fix: ", 1)[1]], cwd=ws).returncode, 0)
        self.lacks(ws, "_tools/index.py")
        with open(os.path.join(ws, "_tools", "index.py.old"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "older\n")
        self.assertTrue(os.path.isfile(os.path.join(ws, "_tools", "index.py.old-2", "keep.txt")))

    def test_protected_null_is_a_finding(self):
        ws, _ = fresh("root")
        path = os.path.join(ws, "_meta", "workspace.json")
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
        put(path, json.dumps(dict(config, protected=None)))
        text = self.has(ws, "stops work", '"protected"')
        self.assertIn('Fix: set "protected" in _meta/workspace.json to a list of folder names, or []', text)
        for key, value in (("run_folders", "yes"), ("kit", 3), ("created_with", 1), ("werk_schema", "1")):
            put(path, json.dumps(dict(config, **{key: value})))
            self.assertRegex(self.has(ws, "stops work", '"%s"' % key),
                             'Fix: set "%s" in _meta/workspace.json to .' % key)
        result = self.doctor(ws)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        self.assertIn("stop work", result.stdout.splitlines()[-1])

# --- final review fixes --------------------------------------------------

    def test_bad_config_values_stop_work_with_the_edit(self):
        ws, _ = fresh("root")
        path = os.path.join(ws, "_meta", "workspace.json")
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
        for key, value in (("protected", None), ("protected", "footage"), ("run_folders", "no"),
                           ("kit", "../x"), ("protected", ["../out"]), ("protected", [""])):
            put(path, json.dumps(dict(config, **{key: value})))
            text = self.has(ws, "stops work", '"%s" in _meta/workspace.json must be' % key)
            self.assertIn('Fix: set "%s" in _meta/workspace.json to ' % key, text)
            result = self.doctor(ws)
            self.assertEqual((result.returncode, result.stderr), (1, ""), key)

    def run_fix(self, text, cwd):
        import subprocess

        return subprocess.run(["sh", "-c", text.split("Fix: ", 1)[1]], cwd=cwd, capture_output=True, text=True)

    def test_copy_repair_never_overwrites_a_file_that_appeared(self):
        if os.name == "nt":
            self.skipTest("runs sh -c mv -n / cp -n repair command")
        ws, _ = fresh("root")
        target = os.path.join(ws, "_tools", "index.py")
        os.remove(target)
        text = self.has(ws, "weakens it", "_tools/index.py is missing")
        put(target, "mine\n")  # appears after doctor printed the fix
        self.run_fix(text, ws)
        with open(target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "mine\n")

    def test_copy_repair_never_overwrites_the_backup_name(self):
        if os.name == "nt":
            self.skipTest("runs sh -c mv -n / cp -n repair command")
        ws, _ = fresh("root")
        target = os.path.join(ws, "_tools", "index.py")
        put(target, "changed\n")
        text = self.has(ws, "weakens it", "_tools/index.py differs from the plugin's copy")
        self.assertIn("mv -n ", text)
        put(target + ".old", "older\n")  # the backup name is taken after doctor printed the fix
        self.run_fix(text, ws)
        for path, data in ((target, "changed\n"), (target + ".old", "older\n")):
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), data)
        self.assertEqual(self.run_fix(self.has(ws, "weakens it", "_tools/index.py differs"), ws).returncode, 0)
        self.lacks(ws, "_tools/index.py")
        with open(target + ".old-2", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "changed\n")

    def test_copy_repair_moves_a_link_and_never_writes_through_it(self):
        if os.name == "nt":
            self.skipTest("file symlinks and sh -c repair command")
        ws, _ = fresh("root")
        outside = os.path.join(os.path.realpath(make_tmp()), "theirs.py")
        put(outside, "their file\n")
        target = os.path.join(ws, "_tools", "links.py")
        os.remove(target)
        os.symlink(outside, target)
        text = self.has(ws, "weakens it", "_tools/links.py is a link")
        self.assertEqual(self.run_fix(text, ws).returncode, 0)
        with open(outside, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "their file\n")
        self.assertTrue(os.path.islink(target + ".old"))
        self.lacks(ws, "_tools/links.py")

    def test_no_root_context(self):
        self.each_layout(lambda ws, root: os.remove(os.path.join(ws, "CONTEXT.md")),
                         "weakens it", "No CONTEXT.md")

    def test_guard_does_not_answer(self):
        silent = os.path.join(os.path.realpath(make_tmp()), "silent hook")
        put(silent, "#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n")
        os.chmod(silent, 0o755)
        with mock.patch.object(doctor, "GUARD_HOOK", silent):
            self.each_layout(lambda ws, root: None, "weakens it", "guard")
        with mock.patch.object(doctor, "GUARD_HOOK", silent + " missing"):
            self.each_layout(lambda ws, root: None, "weakens it", "guard")

    def test_loose_file_in_output(self):
        def plant(ws, root):
            put(os.path.join(ws, "stages", "02_plan", "output", "loose.md"), "x\n")
            put(os.path.join(ws, "stages", "02_plan", "output", ".hidden"), "x\n")
            put(os.path.join(ws, "stages", "02_plan", "output", ".gitkeep"), "")
            put(os.path.join(ws, "stages", "02_plan", "output", ".DS_Store"), "x")
        self.each_layout(plant, "weakens it", "loose.md")
        ws, _ = fresh("root")
        plant(ws, None)
        self.has(ws, "weakens it", "output/.hidden")
        self.lacks(ws, ".gitkeep")
        self.lacks(ws, ".DS_Store")

    def test_old_python(self):
        with mock.patch.object(doctor, "python_version", return_value=(3, 8, 10)):
            self.each_layout(lambda ws, root: None, "weakens it", "3.8")

    def _nested_case(self, files):
        """ws new in a repository holding files; the block is found, then missing, then the
        printed Fix puts it back."""
        base = os.path.realpath(make_tmp())
        root = os.path.join(base, "repo two")
        for rel, text in files.items():
            put(os.path.join(root, rel), text)
        os.makedirs(root, exist_ok=True)
        _git(["init", "-q"], root)
        _git(["-c", "user.name=T", "-c", "user.email=t@example.com", "add", "-A"], root)
        _git(["-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q",
              "--allow-empty", "-m", "start"], root)
        plan = os.path.join(base, "plan one.json")
        with open(plan, "w", encoding="utf-8") as handle:
            json.dump(PLAN, handle)
        self.assertEqual(run_ws(["new", plan, "--dir", root], cwd=base).returncode, 0)
        ws = os.path.join(root, "werk")
        self.lacks(ws, "werk:start")
        self.lacks(ws, "Claude Code loads")
        for rel in ("CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md"):
            path = os.path.join(root, rel)
            if rel in files:
                put(path, files[rel])
            elif os.path.exists(path):
                os.remove(path)
        lines = run_ws(["doctor"], cwd=ws).stdout.splitlines()
        for line in lines:
            self.assertTrue(line.startswith("[") or line == "Healthy." or " stop work, " in line, line)
        line = [x for x in lines if "Claude Code loads" in x][0]
        self.assertTrue(line.startswith("[weakens it] "), line)
        command = line.split("Fix: ", 1)[1]
        if os.name == "nt":
            return
        import subprocess

        self.assertEqual(subprocess.run(["sh", "-c", command], cwd=root).returncode, 0)
        self.lacks(ws, "Claude Code loads")

    def test_nested_case_neither(self):
        self._nested_case({})

    def test_nested_case_agents(self):
        self._nested_case({"AGENTS.md": "# Repo rules\n"})

    def test_nested_case_claude(self):
        self._nested_case({"CLAUDE.md": "# Repo rules\n"})

    def test_nested_case_dot_claude(self):
        self._nested_case({".claude/CLAUDE.md": "# Repo rules\n"})

    def test_nested_case_both_import(self):
        self._nested_case({"CLAUDE.md": "@AGENTS.md\n", "AGENTS.md": "# Repo rules\n"})

    def test_nested_case_both(self):
        self._nested_case({"CLAUDE.md": "# Claude rules\n", "AGENTS.md": "# Repo rules\n"})

    def test_older_major_version(self):
        with mock.patch.object(doctor, "plugin_version", return_value="2.0.0"):
            self.each_layout(lambda ws, root: None, "weakens it", "created with")
        ws, _ = fresh("root")
        with mock.patch.object(doctor, "plugin_version", return_value="2.0.0"):
            self.assertTrue(self.has(ws, "weakens it", "created with").endswith(
                "Fix: apply the section for your version in UPGRADE.md"))

    def _kit(self, required):
        kit = paths.load_kit("blank")
        kit = dict(kit, tools=[{"name": "nothere", "probe": "exit 3", "required": required,
                                "reason": "it makes the thing",
                                "install": {"macos": "brew install nothere",
                                            "linux": "sudo apt install nothere"}}])
        return mock.patch.object(paths, "load_kit", return_value=kit)

    def test_required_tool_probe_fails(self):
        with self._kit(True), mock.patch.object(doctor, "platform", return_value="linux"):
            text = self.has(fresh("root")[0], "weakens it", "nothere")
        self.assertTrue(text.endswith("Fix: sudo apt install nothere"), text)
        with self._kit(True), mock.patch.object(doctor, "platform", return_value="windows"):
            text = self.has(fresh("root")[0], "weakens it", "nothere")
        self.assertTrue(text.endswith("Fix: install nothere, then run exit 3 to confirm"), text)

    def test_doctor_names_uninstalled_kit(self):
        def plant(ws, root):
            path = os.path.join(ws, "_meta", "workspace.json")
            with open(path, encoding="utf-8") as handle:
                config = json.load(handle)
            put(path, json.dumps(dict(config, kit="media")))
        self.each_layout(plant, "weakens it", "Kit media is not installed in this plugin")
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = fresh(layout)
                plant(ws, None)
                result = self.doctor(ws)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertIn("[weakens it] Kit media is not installed in this plugin. Fix: update the "
                              "werk plugin, then run ws doctor", result.stdout)

    def test_doctor_stops_on_a_broken_kit(self):
        kit = dict(paths.load_kit("blank"), stage=[])
        with mock.patch.object(paths, "load_kit", return_value=kit):
            text = self.has(fresh("root")[0], "stops work", '"stage"')
        self.assertTrue(text.endswith("Fix: fix kits/blank/kit.json"), text)
        self.assertNotIn("Next:", text)

    def test_doctor_stops_on_an_unreadable_kit(self):
        with mock.patch.object(paths, "load_kit", side_effect=PermissionError(13, "Permission denied")):
            text = self.has(fresh("root")[0], "stops work", "kits/blank/kit.json")
        self.assertIn("cannot be read", text)

    # --- kit scripts -------------------------------------------------------

    def kit_script_ws(self, layout):
        """A fresh workspace switched to a fixture software kit that ships tools/shot.py.
        Returns (workspace, the KITS_DIR patch)."""
        ws, _ = fresh(layout)
        path = os.path.join(ws, "_meta", "workspace.json")
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
        put(path, json.dumps(dict(config, kit="software")))
        kits = make_kits(tool_scripts={"shot.py": "print('shot')\n"})
        shutil.copy(os.path.join(kits, "software", "tools", "shot.py"), os.path.join(ws, "_tools", "shot.py"))
        return ws, mock.patch.object(paths, "KITS_DIR", kits)

    def report(self, ws):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            doctor.run(ws)
        return out.getvalue().splitlines()

    def test_missing_kit_script_weakens_with_fix(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, kits = self.kit_script_ws(layout)
                with kits:
                    self.assertEqual(self.report(ws)[0], "Healthy.")
                    os.remove(os.path.join(ws, "_tools", "shot.py"))
                    text = self.has(ws, "weakens it", "_tools/shot.py is missing")
                    self.assertIn("cp -n ", text)
                    if os.name == "nt":
                        return
                    self.assertEqual(self.run_fix(text, ws).returncode, 0)
                    self.lacks(ws, "_tools/shot.py")
                    self.assertTrue(os.path.isfile(os.path.join(ws, "_tools", "shot.py")))
                    self.assertEqual(self.report(ws)[0], "Healthy.")

    def test_changed_kit_script_is_information_only(self):
        ws, kits = self.kit_script_ws("root")
        put(os.path.join(ws, "_tools", "shot.py"), "print('mine')\n")
        with kits:
            text = self.has(ws, "not enabled", "_tools/shot.py differs from the plugin's copy")
            self.assertIn("mv -n ", text)
            self.assertEqual(self.report(ws)[0], "Healthy.")
            if os.name == "nt":
                return
            self.assertEqual(self.run_fix(text, ws).returncode, 0)
            self.lacks(ws, "_tools/shot.py")
            self.assertTrue(os.path.isfile(os.path.join(ws, "_tools", "shot.py.old")))

    def test_kit_script_check_quiet_for_blank(self):
        ws, _ = fresh("root")
        self.assertEqual(doctor._kit_scripts(ws, {"kit": "blank"}), [])
        self.assertEqual(doctor._kit_scripts(ws, {"kit": "media"}), [])
        self.assertEqual(self.report(ws)[0], "Healthy.")

    # --- not enabled -------------------------------------------------------

    def test_no_preferences(self):
        self.each_layout(lambda ws, root: os.remove(os.path.join(ws, "_shared", "preferences.md")),
                         "not enabled", "preferences.md", fix=False)

    def test_no_journal(self):
        self.each_layout(lambda ws, root: None, "not enabled", "journal", fix=False)
        ws, _ = fresh("root")
        run_ws(["journal", "--next", "go on"], cwd=ws)
        self.lacks(ws, "journal")

    def test_no_werk_md(self):
        self.each_layout(lambda ws, root: os.remove(os.path.join(ws, "_shared", "werk.md")),
                         "not enabled", "werk.md", fix=False)

    def test_run_folders_off(self):
        def plant(ws, root):
            path = os.path.join(ws, "_meta", "workspace.json")
            with open(path, encoding="utf-8") as handle:
                config = json.load(handle)
            put(path, json.dumps(dict(config, run_folders=False)))
            put(os.path.join(ws, "stages", "01_spec", "output", "loose.md"), "x\n")
        self.each_layout(plant, "not enabled", "Run folders are off", fix=False)
        ws, _ = fresh("root")
        plant(ws, None)
        self.lacks(ws, "loose.md")

    def test_optional_tool_probe_fails(self):
        with self._kit(False):
            self.has(fresh("root")[0], "not enabled", "nothere", fix=False)

    # --- the whole report --------------------------------------------------

    def test_exit_code_1_only_for_stops_work(self):
        ws, _ = fresh("root")
        put(os.path.join(ws, "_shared", "preferences.md"), "x\n" * 41)
        result = self.doctor(ws)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("Healthy.", result.stdout)
        self.assertIn("[weakens it] _shared/preferences.md has 41 lines", result.stdout)
        shutil.rmtree(os.path.join(ws, "stages"))
        result = self.doctor(ws)
        self.assertEqual(result.returncode, 1)
        lines = result.stdout.splitlines()
        order = [line.split("]")[0] for line in lines[:-1]]
        self.assertEqual(order, sorted(order, key=["[stops work", "[weakens it", "[not enabled"].index))
        self.assertRegex(lines[-1], r"^[1-9][0-9]* stop work, [1-9][0-9]* weaken it, [0-9]+ not enabled$")

    def test_doctor_changes_no_file(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root = fresh(layout)
                put(os.path.join(ws, "_shared", "note.md"), "[a](gone.md)\n")
                before = tree_hash(root)
                self.doctor(ws)
                self.assertEqual(tree_hash(root), before)

    def test_finished_run_with_broken_link_is_skipped(self):
        def plant(ws, root):
            run_ws(["make", "run", "one"], cwd=ws)
            for stage in ("01_spec", "02_plan"):
                put(os.path.join(ws, "stages", stage, "output", "one", "check.md"), "pass\n")
            put(os.path.join(ws, "stages", "02_plan", "output", "one", "note.md"), "[a](gone.md)\n")
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root = fresh(layout)
                plant(ws, root)
                self.lacks(ws, "gone.md")

    def test_protected_folder_md_is_skipped(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root = fresh(layout)
                put(os.path.join(ws, "vault", "a.md"), "[a](gone.md)\n")
                self.lacks(ws, "gone.md")

    def test_doctor_healthy_with_linked_protected_folder(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, root = fresh(layout)
                config_path = os.path.join(ws, "_meta", "workspace.json")
                with open(config_path, encoding="utf-8") as handle:
                    config = json.load(handle)
                config["protected"] = ["footage"]
                with open(config_path, "w", encoding="utf-8") as handle:
                    json.dump(config, handle, indent=2)
                    handle.write("\n")
                outside = os.path.join(os.path.dirname(root), "outside clips")
                put(os.path.join(outside, "notes.md"), "[a](gone.md)\n")
                make_dir_link(outside, os.path.join(ws, "footage"))
                result = self.doctor(ws)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stdout.splitlines()[0], "Healthy.", result.stdout)

    def test_tampered_verdict_stops_work_and_fix_clears_it(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = fresh(layout)
                self.assertEqual(run_ws(["make", "run", "one"], cwd=ws).returncode, 0)
                put(os.path.join(ws, "stages", "01_spec", "output", "one", "spec.md"), "spec\n")
                self.assertEqual(run_ws_as_owner(["check", "01_spec", "one", "--pass", "good"], cwd=ws).returncode, 0)
                self.assertEqual(self.doctor(ws).returncode, 0)
                verdict_path = os.path.join(ws, "stages", "01_spec", "output", "one", "check.md")
                os.chmod(verdict_path, 0o644)
                put(verdict_path, "pass\nforged\n")
                text = self.has(ws, "stops work", "does not match its recorded digest")
                self.assertIn('Fix: record it again with ws check 01_spec one --pass "<the owner\'s words>" '
                              '(or --fail "<why>")', text)
                self.assertEqual(self.doctor(ws).returncode, 1)
                self.assertEqual(run_ws_as_owner(["check", "01_spec", "one", "--pass", "verified"], cwd=ws).returncode, 0)
                self.lacks(ws, "does not match its recorded digest")
                self.assertEqual(self.doctor(ws).returncode, 0)

    def test_forged_verdict_without_digest_stops_work_in_v1_1_workspace(self):
        ws, _ = fresh("root")
        config_path = os.path.join(ws, "_meta", "workspace.json")
        with open(config_path, encoding="utf-8") as handle:
            config = json.load(handle)
        config["created_with"] = "1.1.0"
        put(config_path, json.dumps(config, indent=2) + "\n")
        self.assertEqual(run_ws(["make", "run", "one"], cwd=ws).returncode, 0)
        put(os.path.join(ws, "stages", "01_spec", "output", "one", "check.md"), "pass\nforged\n")
        self.has(ws, "stops work", "does not match its recorded digest")
        self.assertEqual(self.doctor(ws).returncode, 1)

    def test_legacy_v1_0_workspace_without_digests_stays_healthy(self):
        ws, _ = fresh("root")
        config_path = os.path.join(ws, "_meta", "workspace.json")
        with open(config_path, encoding="utf-8") as handle:
            config = json.load(handle)
        config["created_with"] = "1.0.0"
        put(config_path, json.dumps(config, indent=2) + "\n")
        self.assertEqual(run_ws(["make", "run", "one"], cwd=ws).returncode, 0)
        put(os.path.join(ws, "stages", "01_spec", "output", "one", "check.md"), "pass\nscript: ok | 2026-01-01\n")
        self.lacks(ws, "does not match its recorded digest")
        self.assertEqual(self.doctor(ws).returncode, 0)

    def test_corrupted_verdicts_json_stops_work(self):
        ws, _ = fresh("root")
        put(os.path.join(ws, "_meta", "verdicts.json"), "{not json")
        text = self.has(ws, "stops work", "_meta/verdicts.json is not usable")
        self.assertIn("Fix: remove _meta/verdicts.json", text)
        self.assertEqual(self.doctor(ws).returncode, 1)

    def test_corrupted_per_run_verdict_file_targets_that_file(self):
        ws, _ = fresh("root")
        put(os.path.join(ws, "_meta", "verdicts.json"), "{}\n")
        put(os.path.join(ws, "_meta", "verdicts", "beta.json"), "{not json")
        text = self.has(ws, "stops work", "_meta/verdicts/beta.json is not usable")
        self.assertIn("Fix: remove _meta/verdicts/beta.json", text)
        self.assertNotIn("remove _meta/verdicts.json", text)
        self.assertEqual(self.doctor(ws).returncode, 1)
