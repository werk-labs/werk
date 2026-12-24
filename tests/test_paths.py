import json
import os
import sys
import types
import unittest
from unittest import mock

from helpers import TmpCase, make_dir_link, make_tmp, make_workspace
from werk import paths


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)


class FindWorkspaceTest(TmpCase):
    def test_finds_root_layout(self):
        ws, _, sub = make_workspace("root")
        self.assertEqual(paths.find_workspace(ws), ws)
        self.assertEqual(paths.find_workspace(sub), ws)

    def test_finds_nested_from_repo_root(self):
        ws, root, _ = make_workspace("nested")
        self.assertEqual(paths.find_workspace(root), ws)
        self.assertTrue(paths.is_nested(ws))
        self.assertEqual(paths.session_root(ws), root)

    def test_finds_nested_from_subfolder(self):
        ws, root, sub = make_workspace("nested")
        self.assertTrue(sub.endswith(os.path.join("repo two", "src", "deep")))
        self.assertEqual(paths.find_workspace(sub), ws)

    def test_nearest_wins(self):
        outer, _, _ = make_workspace("root")
        inner = os.path.join(outer, "inner ws")
        _write(os.path.join(inner, "_meta", "workspace.json"), "{}")
        os.makedirs(os.path.join(inner, "a b"))
        self.assertEqual(paths.find_workspace(os.path.join(inner, "a b")), inner)
        self.assertFalse(paths.is_nested(outer))
        self.assertEqual(paths.session_root(outer), outer)

    def test_none_outside(self):
        base = os.path.realpath(make_tmp())
        self.assertIsNone(paths.find_workspace(base))

    def test_path_with_space_and_accent(self):
        ws = os.path.join(os.path.realpath(make_tmp()), "proyecto café")
        _write(os.path.join(ws, "_meta", "workspace.json"), "{}")
        self.assertEqual(paths.find_workspace(ws), ws)

    def test_symlinked_werk_resolves_the_same(self):
        ws, root, sub = make_workspace("nested")
        real = os.path.join(root, "real werk")
        os.rename(ws, real)
        make_dir_link(real, ws)
        from_root = paths.find_workspace(root)
        from_inside = paths.find_workspace(os.path.join(ws, "stages"))
        self.assertEqual(from_root, from_inside)
        self.assertEqual(from_root, real)

    def test_broken_config_still_marks_workspace(self):
        ws, _, _ = make_workspace("root")
        _write(os.path.join(ws, "_meta", "workspace.json"), "{not json")
        self.assertEqual(paths.find_workspace(ws), ws)


class CodeRepositoryTest(TmpCase):
    def setUp(self):
        self.folder = os.path.join(os.path.realpath(make_tmp()), "repo two")
        os.makedirs(self.folder)

    def test_is_code_repository_git(self):
        os.makedirs(os.path.join(self.folder, ".git"))
        self.assertTrue(paths.is_code_repository(self.folder))

    def test_is_code_repository_manifest(self):
        _write(os.path.join(self.folder, "go.mod"), "module x\n")
        self.assertTrue(paths.is_code_repository(self.folder))

    def test_is_code_repository_csproj(self):
        _write(os.path.join(self.folder, "App.csproj"), "<Project/>\n")
        self.assertTrue(paths.is_code_repository(self.folder))

    def test_is_code_repository_csproj_directory_false(self):
        os.makedirs(os.path.join(self.folder, "App.csproj"))
        self.assertFalse(paths.is_code_repository(self.folder))

    def test_is_code_repository_plain_folder_false(self):
        _write(os.path.join(self.folder, "notes.txt"), "hi\n")
        self.assertFalse(paths.is_code_repository(self.folder))


class ConfigTest(TmpCase):
    def setUp(self):
        self.ws, _, _ = make_workspace("root")
        self.file = os.path.join(self.ws, "_meta", "workspace.json")

    def test_load_config_reads_file(self):
        _write(self.file, json.dumps({"kit": "other", "protected": ["a"]}))
        config = paths.load_config(self.ws)
        self.assertEqual(config["kit"], "other")
        self.assertEqual(config["protected"], ["a"])
        self.assertTrue(config["run_folders"])
        self.assertIsNone(paths.config_problem(self.ws))

    def test_load_config_defaults_on_empty_file(self):
        _write(self.file, "")
        self.assertEqual(paths.load_config(self.ws), paths.DEFAULT_CONFIG)

    def test_load_config_defaults_on_invalid_json(self):
        _write(self.file, "{oops")
        self.assertEqual(paths.load_config(self.ws), paths.DEFAULT_CONFIG)

    def test_load_config_defaults_on_list(self):
        _write(self.file, "[1, 2]")
        self.assertEqual(paths.load_config(self.ws), paths.DEFAULT_CONFIG)

    def test_config_problem_names_the_file(self):
        for text in ("", "{oops", "[1]"):
            _write(self.file, text)
            problem = paths.config_problem(self.ws)
            self.assertIn("_meta/workspace.json", problem)
            self.assertNotIn("\n", problem)

    def test_config_readers_never_raise_on_deep_nesting(self):
        _write(self.file, "[" * 100000)
        self.assertEqual(paths.load_config(self.ws), paths.DEFAULT_CONFIG)
        problem = paths.config_problem(self.ws)
        self.assertIn("_meta/workspace.json", problem)
        self.assertNotIn("\n", problem)

    def test_config_readers_never_raise_on_huge_integer(self):
        _write(self.file, '{"kit": ' + "9" * 5000 + "}")
        config = paths.load_config(self.ws)
        problem = paths.config_problem(self.ws)
        if problem is None:
            self.assertIsInstance(config["kit"], int)
        else:
            self.assertEqual(config, paths.DEFAULT_CONFIG)
            self.assertIn("_meta/workspace.json", problem)
            self.assertNotIn("\n", problem)

    def test_protected_entry_with_a_control_character_is_a_problem(self):
        for entry in ("raw\n/x", "a\tb", "x\x7f"):
            _write(self.file, json.dumps({"protected": [entry]}))
            config, problem = paths.read_config(self.ws)
            self.assertIn('"protected" in _meta/workspace.json must be', problem or "", repr(entry))
            self.assertEqual(config["protected"], [])

    def test_a_non_breaking_space_in_a_protected_path_is_valid(self):
        _write(self.file, json.dumps({"protected": ["photos\u00a0archive", "raw"]}))
        config, problem = paths.read_config(self.ws)
        self.assertIsNone(problem)
        self.assertEqual(config["protected"], ["photos\u00a0archive", "raw"])

    def test_one_line(self):
        self.assertEqual(paths.one_line("a\nb\rc\td\x7fe\u2028f\u2029g\u00a0h"), "a?b?c?d?e?f?g\u00a0h")
        self.assertEqual(paths.fail("x\ny", "w\nhy", "n\next").count("\n"), 0)

    def test_config_problem_unreadable_never_raises(self):
        os.remove(self.file)
        os.makedirs(self.file)
        self.assertIn("_meta/workspace.json", paths.config_problem(self.ws))
        self.assertEqual(paths.load_config(self.ws), paths.DEFAULT_CONFIG)

    def test_merge_policy_default_and_validation(self):
        self.assertEqual(paths.DEFAULT_CONFIG.get("merge"), "owner")
        for valid in ("owner", "agent-after-green"):
            _write(self.file, json.dumps({"merge": valid}))
            cfg, problem = paths.read_config(self.ws)
            self.assertIsNone(problem)
            self.assertEqual(cfg["merge"], valid)
        _write(self.file, json.dumps({"merge": "always"}))
        _, problem = paths.read_config(self.ws)
        self.assertIsNotNone(problem)
        self.assertIn('"merge"', problem)

    def test_owner_proxy_default_and_validation(self):
        self.assertIs(paths.DEFAULT_CONFIG.get("owner_proxy"), False)
        for valid in (False, True, "claude-code"):
            _write(self.file, json.dumps({"owner_proxy": valid}))
            cfg, problem = paths.read_config(self.ws)
            self.assertIsNone(problem)
            self.assertEqual(cfg["owner_proxy"], valid)
        for invalid in ("owner", "Owner", "the owner", "The Owner", "the-owner", "the_owner",
                        "THE_OWNER", "the.owner", "human", "self", "bot|fake",
                        "bot | 2026-01-01 | fake", "a b", "\nbot", "", "  ", 42):
            _write(self.file, json.dumps({"owner_proxy": invalid}))
            _, problem = paths.read_config(self.ws)
            self.assertIsNotNone(problem, repr(invalid))
            self.assertIn('"owner_proxy"', problem)


class FailAndKitTest(unittest.TestCase):
    def test_fail_shape(self):
        self.assertEqual(paths.fail("a", "b", "c"), "a. Why: b. Next: c")

    def test_load_kit_blank(self):
        kit = paths.load_kit("blank")
        self.assertEqual(kit["name"], "blank")
        self.assertEqual(kit["run_word"], "run")
        self.assertIn("blank", paths.kits())

    def test_unknown_kit_lists_kits(self):
        with self.assertRaises(paths.KitError) as caught:
            paths.load_kit("nope")
        message = str(caught.exception)
        self.assertTrue(message.startswith("No kit named nope. Why: kits here: "))
        self.assertIn("blank", message)
        self.assertIn("Next: ws new <plan file>", message)
        self.assertTrue(message.endswith('Next: ws new <plan file>, after you set "kit" to one of them'))


    def test_is_relative_path_rejects_windows_absolute_and_parent(self):
        for bad in (r"C:\footage", "D:footage", r"\footage", r"a\..\b", "/etc"):
            self.assertFalse(paths.is_relative_path(bad), bad)
        for good in ("footage", "footage/", "a/b", r"a\b"):
            self.assertTrue(paths.is_relative_path(good), good)

    def test_locked_uses_msvcrt_when_fcntl_absent(self):
        calls = []
        fake_msvcrt = types.SimpleNamespace(
            LK_LOCK=1,
            LK_UNLCK=0,
            locking=lambda fd, mode, nbytes: calls.append((mode, nbytes)),
        )
        folder = make_tmp()
        with mock.patch.dict(sys.modules, {"fcntl": None, "msvcrt": fake_msvcrt}):
            with paths.locked(folder, required=True):
                self.assertEqual(calls, [(1, 1)])
        self.assertEqual(calls, [(1, 1), (0, 1)])


if __name__ == "__main__":
    unittest.main()
