import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from helpers import PLUGIN, ROOT, make_tmp, run_ws

from docs_helpers import (ALLOWED_STARTS, DOCS, MESSAGE_PREFIXES, Page, _part_fault, _subparsers, address_faults, agents_rules,
                          code_constants, doc_pages, link_faults, kits, message_faults, parse_ws, pipeline_segments, sh_faults,
                          shape_faults, skills, subcommands, usage)
from werk import VERSION, cli, doctor, instruction, kitfile
from werk import guard as guard_module
from werk import paths, scaffold
from werk import check as werk_check

MAX_BYTES = 12000
LONG_PAGES = {"troubleshooting.md": 25000, "rules/doctor-findings.md": 25000}
EM_DASH = chr(0x2014)
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️]")
INSTALL_STARTS = ("claude plugin marketplace add ", "claude plugin install ")
INSTALL_FILES = ("README.md", "plugins/werk/README.md", "docs/index.md", "docs/first-five-minutes.md")
# The command pages whose messages are listed from the paths.fail( calls of one module.
MESSAGE_MODULES = {"new": "scaffold", "make": "make", "brief": "brief", "journal": "journal"}
TEXT_BLOCK = re.compile(r"```text\n(.*?)\n```", re.DOTALL)
SH_BLOCK = re.compile(r"```sh\n(.*?)\n```", re.DOTALL)
ORDERED_LINE = re.compile(r"^(\s*)([0-9]+)([.)])\s")  # any ordered-list item: "1." or "1)", indented or not
FLAG_WORD = re.compile(r"(-{1,2}[A-Za-z][\w-]*)(?:=.*)?$")  # --flag and --flag=value are the flag
CODE_SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
OVERRIDE_PAGE = "changing-a-template-or-check.md"
# The templates ws make reads: make._render names each one, and _templates/ may replace it.
MAKE_TEMPLATES = ("stage-CONTEXT.md", "check.py", "decision.md", "SKILL.md")
RULE_PAGES = ("nothing-is-deleted", "only-ws-check-writes-a-verdict", "the-real-source-beats-notes", "guard-refusals",
              "doctor-findings")
README = os.path.join(PLUGIN, "README.md")
HOOK_SCRIPT = os.path.join(PLUGIN, "bin", "ws-hook")
HOOKS = os.path.join(PLUGIN, "hooks", "hooks.json")
TAG_HEADINGS = {doctor.STOPS: "### Stops work", doctor.WEAKENS: "### Weakens it", doctor.NOT_ENABLED: "### Not enabled"}
# Call 17: the finding texts doctor.py builds at run time, so no format string holds them. Each key is the outermost
# function and the tag; each value is a stretch of the real run quoted under that tag on the page.
BUILT_TEXT = {
    ("_config", doctor.STOPS): " in _meta/workspace.json must be ",
    ("_tools", doctor.STOPS): "fix kits/",
    ("_tools", doctor.WEAKENS): " is missing: ",
    ("_tools", doctor.NOT_ENABLED): ". Install with: ",
}
# The one repair of a script copy that is a link, not a file or changed: move it aside, then copy the plugin's file in.
# test_script_copy_repairs_are_the_ones_the_page_shows runs doctor._script_copy to show the code builds it.
SCRIPT_REPAIR = "mv -n <copy> <copy>.old && cp -n <plugin copy> <copy>"
# The one placeholder the guard page may print for the Next part of a passed run: it names ws check, the stage, the
# run and --reopen, and Call 22 reads a lone placeholder in a Next part.
PASSED_RUN_PLACEHOLDER = "<the ws check command for the stage and the run, with --reopen and the owner's words>"
# What each way out of a refusal that guard.py builds must be, with <stage> and <run> for the names (see
# guard_next_commands, which runs guard.py). The line may hold a lone placeholder in its place when Call 22 cannot
# read the command, but the command itself must stand in a span of ## The way out.


def pages():
    return [(rel, Page(rel)) for rel in doc_pages()] if os.path.isdir(DOCS) else []


def read_skill(name):
    with open(os.path.join(PLUGIN, "skills", name, "SKILL.md"), encoding="utf-8") as handle:
        return handle.read()


def shell_faults(rel, block):
    """The shell's own syntax error for an sh block, as a list; /bin/sh -n reads the block and runs nothing."""
    if not os.path.isfile("/bin/sh"):
        return []
    try:
        done = subprocess.run(["/bin/sh", "-n", "-c", block], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=10)
    except subprocess.TimeoutExpired:
        return ["%s: the shell did not finish in 10 seconds" % rel]
    return [] if done.returncode == 0 else ["%s: %s" % (rel, done.stderr.strip() or "exit %d" % done.returncode)]


def repeated_messages(page):
    """The message lines of the page's text blocks that appear more than once, each once."""
    seen, repeated = set(), []
    for _, block in page.blocks("text"):
        for line in block.split("\n"):
            if not (line.startswith(MESSAGE_PREFIXES) or ". Why: " in line or ". Fix: " in line):
                continue
            if line in seen and line not in repeated:
                repeated.append(line)
            seen.add(line)
    return repeated


def command_pages():
    return [(rel[len("commands/"):-len(".md")], page) for rel, page in pages() if rel.startswith("commands/")]


def text_blocks(section):
    return TEXT_BLOCK.findall(section)


def kind_usages():
    """The usage line of each kind of ws make, at 100 columns."""
    make = _subparsers(cli.build_parser()).choices["make"]
    with mock.patch.dict(os.environ, {"COLUMNS": "100"}):
        return [kind.format_usage()[len("usage: "):].rstrip("\n") for kind in _subparsers(make).choices.values()]


def commands_without_workspace():
    """The commands whose branch of cli._dispatch calls _no_workspace."""
    with open(cli.__file__, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    dispatch = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_dispatch")
    return {branch.test.comparators[0].value for branch in dispatch.body
            if isinstance(branch, ast.If) and isinstance(branch.test, ast.Compare)
            and any(isinstance(node, ast.Name) and node.id == "_no_workspace" for node in ast.walk(branch))}


def fail_formats(module):
    """The first argument of each paths.fail( call of a module when it is a literal or "fmt" % x, once each."""
    with open(os.path.join(PLUGIN, "lib", "werk", module + ".py"), encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    found = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "fail"
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "paths" and node.args):
            first = node.args[0]
            if isinstance(first, ast.BinOp) and isinstance(first.op, ast.Mod):
                first = first.left
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                found.add(first.value)
    return sorted(found)


def format_pattern(fmt):
    """A regular expression for a format string, each %s, %r and %d read as one <placeholder>."""
    return re.compile("".join("<[^<>]+>" if re.fullmatch("%[sdr]", piece) else re.escape(piece)
                              for piece in re.split("(%[sdr])", fmt)))


def kit_json(kit):
    with open(os.path.join(PLUGIN, "kits", kit, "kit.json"), encoding="utf-8") as handle:
        return json.load(handle)


def skill_pages():
    return [(rel[len("skills/"):-len(".md")], page) for rel, page in pages() if rel.startswith("skills/")]


def ws_words(span):
    """The words of span as the shell reads them (each <placeholder> one word) when the first is exactly ws,
    else None. Leading blanks and any run of spaces or tabs between words do not matter. A span that starts
    with the word ws but does not split, such as an unclosed quote, raises ValueError."""
    try:
        words = shlex.split(re.sub(r"<[^<>]+>", lambda found: found.group(0).replace(" ", "-"), span))
    except ValueError:
        if span.split()[:1] == ["ws"]:
            raise ValueError("the shell cannot split this ws command: %s" % span)
        return None  # not a ws command, such as the quote '\'' in a skill
    return words if words[:1] == ["ws"] else None


def ws_commands(lines):
    """The lines or spans that run a ws command: ws and at least one more word, as the shell reads them."""
    return [line for line in lines if len(ws_words(line) or []) > 1]


def ws_forms(text):
    """(subcommand, kind of ws make or "", flags) of each backticked ws command in text."""
    forms = set()
    for span in CODE_SPAN.findall(text):
        words = ws_words(span)
        if words is None:
            continue
        if len(words) < 2 or not re.fullmatch("[a-z]+", words[1]):
            continue
        if words[1] == "make" and len(words) < 3:
            continue  # a bare ws make names the command, not one of its kinds
        kind = words[2] if words[1] == "make" else ""
        forms.add((words[1], kind, frozenset(match.group(1) for match in map(FLAG_WORD.match, words) if match)))
    return forms


def list_faults(text, count):
    """What is wrong with the ordered list of text: every line that starts with a number and "." or ")" is an
    item, indented or not. There must be exactly count items, none indented, with one marker, numbered 1 to
    count, and only blank lines between the first and the last."""
    lines = text.split("\n")
    found = [(index, match.groups()) for index, match in enumerate(map(ORDERED_LINE.match, lines)) if match]
    faults = []
    if len(found) != count:
        faults.append("%d ordered-list items, not %d" % (len(found), count))
    if any(indent for _, (indent, _, _) in found):
        faults.append("an item is indented")
    if len({marker for _, (_, _, marker) in found}) > 1:
        faults.append("more than one marker")
    if [int(number) for _, (_, number, _) in found] != list(range(1, len(found) + 1)):
        faults.append("the items are not numbered 1, 2, 3 ...")
    if found and any(line.strip() and not ORDERED_LINE.match(line) for line in lines[found[0][0]:found[-1][0] + 1]):
        faults.append("something other than a blank line lies between the items")
    return faults


def form_names(forms):
    return sorted("ws %s %s %s" % (sub, kind, " ".join(sorted(flags))) for sub, kind, flags in forms)


def install_lines(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as handle:
        return [line.strip() for line in handle if line.strip().startswith(INSTALL_STARTS)]


def readme_section(heading):
    """The text under a heading of the plugin README, up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    out, inside = [], False
    with open(README, encoding="utf-8") as handle:
        for line in handle.read().split("\n"):
            if re.match(r"#{1,%d} " % level, line):
                if inside:
                    break
                inside = line == heading
            elif inside:
                out.append(line)
    return "\n".join(out)


def bullets(text):
    """The text of each top-level "- " item of text, without the dash."""
    return [line[2:] for line in text.split("\n") if line.startswith("- ")]


def text_lines(section, prefix):
    """The lines of the section's text blocks that start with prefix."""
    return [line for block in text_blocks(section) for line in block.split("\n") if line.startswith(prefix)]


class ScriptCopy(object):
    """A finding of doctor._script_copy built by move_aside: _tools/<script> and the words in what."""

    def __init__(self, what):
        self.what = what

    def __repr__(self):
        return "ScriptCopy(%r)" % self.what


def finding_text(node):
    """(format string, whether a Fix part follows) of the text of a finding tuple of doctor.py: a literal, "fmt" % x,
    or a _fix( call whose first argument is one of those; None for a text built at run time."""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "move_aside"
            and len(node.args) == 1 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
        return ScriptCopy(node.args[0].value)
    fixed = isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_fix" and bool(node.args)
    if fixed:
        node = node.args[0]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        node = node.left
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, fixed
    return None


def doctor_findings():
    """(outermost function, tag, finding_text) of every finding tuple of doctor.py, by ast. A tuple tagged differs
    takes the tag _script_copy is called with, one entry for each."""
    with open(doctor.__file__, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    tags = {"STOPS": doctor.STOPS, "WEAKENS": doctor.WEAKENS, "NOT_ENABLED": doctor.NOT_ENABLED}
    copied = sorted({tags[call.args[3].id] for call in ast.walk(tree) if isinstance(call, ast.Call)
                     and isinstance(call.func, ast.Name) and call.func.id == "_script_copy" and len(call.args) == 4
                     and isinstance(call.args[3], ast.Name)})
    found = []
    for function in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
        for node in ast.walk(function):
            if not (isinstance(node, ast.Tuple) and len(node.elts) == 2 and isinstance(node.elts[0], ast.Name)):
                continue
            name = node.elts[0].id
            if name in tags:
                found.append((function.name, tags[name], finding_text(node.elts[1])))
            elif name == "differs":
                found += [(function.name, tag, finding_text(node.elts[1])) for tag in copied]
    return found


def script_repair_text(fix, copy, plugin_copy):
    """The Fix printed for a script copy with each real path, quoted for the shell, written as its placeholder.
    Only the quoted path is replaced: the test folder holds a blank, so an unquoted path stays in the text.
    The text is compared whole, so an unquoted path, a quoted && or any other change stays in it."""
    for path, placeholder in ((copy + ".old", "<copy>.old"), (plugin_copy, "<plugin copy>"), (copy, "<copy>")):
        fix = fix.replace(shlex.quote(path), placeholder)
    return fix


def guard_line_ok(line, what, why, nxt):
    """True when line is the page's line for one guard refusal: the format of what, its Why, and a Next that is nxt
    (the command guard.py builds, or the literal Next). A passed run's command may stand as PASSED_RUN_PLACEHOLDER,
    the one placeholder the page may print where Call 22 cannot read the command."""
    ending = re.escape(nxt) + ("|" + re.escape(PASSED_RUN_PLACEHOLDER) if "--reopen" in nxt else "")
    pattern = "WERK-GUARD: %s\\. Why: %s\\. Next: (%s)" % (format_pattern(what).pattern, re.escape(why), ending)
    return re.fullmatch(pattern, line) is not None


def guard_next_commands():
    """{what format: the Next command guard.py builds}, from real calls of guard.check_path in a made workspace,
    with its stage and its run written <stage> and <run>."""
    found = {}
    with tempfile.TemporaryDirectory() as root:
        ws = os.path.realpath(root)
        os.makedirs(os.path.join(ws, "_meta"))
        with open(os.path.join(ws, paths.CONFIG), "w", encoding="utf-8") as handle:
            json.dump(paths.DEFAULT_CONFIG, handle)
        run = os.path.join(ws, "stages", "01_gather", "output", "first-draft")
        os.makedirs(run)
        config = paths.load_config(ws)

        def next_of(full, what):
            reason = guard_module.check_path(ws, config, full)
            body = reason[len(guard_module.PREFIX):]
            assert body.startswith(what), (body, what)
            command = body.rsplit(". Next: ", 1)[1]
            return command.replace("01_gather", "<stage>").replace("first-draft", "<run>").replace("ghost", "<run>")

        found["only ws check writes check.md"] = {next_of(os.path.join(ws, "stages", "check.md"), "only ws check"),
                                                  next_of(os.path.join(run, "check.md"), "only ws check")}
        found["no run named %s"] = {next_of(os.path.join(ws, "stages", "01_gather", "output", "ghost", "n.md"), "no run")}
        with open(os.path.join(run, "check.md"), "w", encoding="utf-8") as handle:
            handle.write("pass\n")
        found["this run has passed"] = {next_of(os.path.join(run, "notes.md"), "this run")}
    return found


def guard_refusals():
    """(what format, why, next) of each _refuse( call of guard.py with a literal or "fmt" % x first argument;
    why and next are None when the call builds them."""
    with open(guard_module.__file__, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    found = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_refuse"
                and len(node.args) == 3):
            continue
        what = node.args[0].left if isinstance(node.args[0], ast.BinOp) else node.args[0]
        if isinstance(what, ast.Constant) and isinstance(what.value, str):
            found[what.value] = tuple(arg.value if isinstance(arg, ast.Constant) else None for arg in node.args[1:])
    return sorted((what,) + rest for what, rest in found.items())


# Task 7: troubleshooting.md and the release files.
MIN_ENTRIES = 15
FROM_ELSEWHERE = re.compile(r"Claude Code|GitHub")  # a heading that names them shows a message the code does not hold
TEST_COMMANDS = ("python3 -W error -m unittest discover -s tests", "/usr/bin/python3 -W error -m unittest discover -s tests")
ADDRESS = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PLACEHOLDER = re.compile(r"<[^<>]+>")


def read_root(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return handle.read()


def hook_messages():
    """The user-facing lines bin/ws-hook defines: MISSING_PYTHON in the Python entrypoint."""
    with open(HOOK_SCRIPT, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    found = set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "MISSING_PYTHON":
                    found.add(node.value.value)
    return found


def first_line_fault(line):
    """None when line is a line Werk prints, else why not. A message line passes Call 22. Any other line passes when
    its stretches between placeholders lie in the code constants as Call 22 reads them, or, with the blanks at their
    ends dropped, when the line holds a placeholder and one stretch has 8 characters or more (doctor builds "%s %s",
    so a constant starts with the word and not with the blank), or when the line is, whole and not empty, a line that
    bin/ws-hook prints: a shell script that holds no constant for ast."""
    faults = message_faults(line)
    if faults:
        return "; ".join(faults)
    if line.startswith(MESSAGE_PREFIXES) or ". Why: " in line or ". Fix: " in line:
        return None
    problem = _part_fault(line, True)
    if problem is None:
        return None
    stretches = [text.strip() for text in PLACEHOLDER.split(line) if text.strip()]
    if PLACEHOLDER.search(line) and stretches and max(map(len, stretches)) >= 8 \
            and all(any(text in constant for constant in code_constants()) for text in stretches):
        return None
    if line and line in hook_messages():
        return None
    return problem


def entry_faults(page):
    """What is wrong with the ### entries of troubleshooting.md: each holds one fenced text block, first, then a
    paragraph starting Why: and one starting What to do:, and nothing else. At least MIN_ENTRIES. The first text
    line is a line Werk prints, unless the heading names Claude Code or GitHub."""
    entries = [(heading, page.section(heading)) for heading in page.headings(3)]
    faults = [] if len(entries) >= MIN_ENTRIES else ["%s: %d entries, not %d or more" % (page.rel, len(entries), MIN_ENTRIES)]
    seen = set()
    for heading, body in entries:
        where = "%s: %s" % (page.rel, heading)
        if heading in seen:
            faults.append("%s: a second entry has this heading" % where)
        seen.add(heading)
        blocks = TEXT_BLOCK.findall(body)
        if len(blocks) != 1 or body.count("```") != 2 or not body.lstrip().startswith("```text"):
            faults.append("%s: it must hold one fenced text block, first, and no other block" % where)
            continue
        paragraphs = [text.strip() for text in re.split(r"\n\s*\n", TEXT_BLOCK.sub("", body, count=1)) if text.strip()]
        if len(paragraphs) != 2 or not paragraphs[0].startswith("Why: ") or not paragraphs[1].startswith("What to do: "):
            faults.append("%s: after the text block it holds a Why: paragraph, then a What to do: paragraph" % where)
        line = blocks[0].split("\n")[0]
        problem = None if FROM_ELSEWHERE.search(heading) else first_line_fault(line)
        if problem:
            faults.append("%s: first line %r: %s" % (where, line, problem))
    return faults


class DocsTest(unittest.TestCase):
    def test_front_matter_and_no_h1(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertTrue(page.text.startswith("---\n"), "no front matter")
                self.assertEqual(len(page.front), 1, "front matter holds only title:")
                self.assertTrue(page.title, "no title: in the front matter")
                self.assertEqual(page.headings(1), [])

    def test_page_shapes(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertEqual(shape_faults(rel, page), [])

    def test_page_sizes(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertLessEqual(len(page.text.encode("utf-8")), LONG_PAGES.get(rel, MAX_BYTES))

    def test_sh_blocks_parse(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertEqual(sh_faults(page), [], "a line starts with one of %s" % (ALLOWED_STARTS,))

    def test_messages_exist_in_code(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertEqual([fault for _, block in page.blocks("text") for fault in message_faults(block)], [])

    def test_pages_use_supported_forms(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertEqual(page.form_faults, [])

    def test_links_resolve(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertEqual(link_faults(rel, page), [])

    def test_index_links_every_page(self):
        self.assertTrue(os.path.isfile(os.path.join(DOCS, "index.md")), "docs/index.md is missing")
        linked = {target.split("#", 1)[0] for _, target in Page("index.md").links()}
        self.assertEqual([rel for rel in doc_pages() if rel != "index.md" and rel not in linked], [])

    def test_install_lines_agree(self):
        want = install_lines("README.md")
        self.assertEqual(len(want), 2, want)
        for path in INSTALL_FILES[1:]:
            with self.subTest(path=path):
                self.assertTrue(os.path.isfile(os.path.join(ROOT, path)), "%s is missing" % path)
                self.assertEqual(install_lines(path), want)

    def test_docs_name_no_local_path_or_address(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                for folder in ("/Users/", "/home/", "/tmp/"):
                    self.assertNotIn(folder, page.text)
                self.assertEqual(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", page.text), [])
                self.assertEqual(address_faults(page.text), [])

    def test_plugin_holds_no_docs_or_site(self):
        found = []
        for here, folders, names in os.walk(PLUGIN):
            found += [os.path.join(here, name) for name in folders if name in ("docs", "site")]
            found += [os.path.join(here, name) for name in names
                      if name.endswith((".astro", ".mjs")) or name == "package.json"]
        self.assertEqual(found, [])

    def test_no_em_dash_or_emoji(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertNotIn(EM_DASH, page.text)
                self.assertEqual(EMOJI.findall(page.text), [])

    def test_five_minutes_limits(self):
        if "first-five-minutes.md" not in doc_pages():
            return
        limits = Page("first-five-minutes.md").section("## Limits")
        for word in ("macOS", "Linux", "Windows", "3.9"):
            self.assertIn(word, limits)

    def test_every_subcommand_has_a_page(self):
        found = {rel[len("commands/"):-len(".md")] for rel in doc_pages() if rel.startswith("commands/")}
        self.assertEqual(found, set(subcommands()))

    def test_usage_blocks_equal_the_parser(self):
        for name, page in command_pages():
            with self.subTest(command=name):
                blocks = text_blocks(page.section("## Usage"))
                self.assertEqual(len(blocks), 1, "## Usage holds one text block")
                want = [usage(name)] + (kind_usages() if name == "make" else [])
                self.assertEqual(blocks[0], "\n".join(want))

    def test_command_pages_name_every_flag(self):
        choices = _subparsers(cli.build_parser()).choices
        for name, page in command_pages():
            flags = {option for action in choices[name]._actions for option in action.option_strings
                     if option.startswith("--")}
            for flag in sorted(flags):
                with self.subTest(command=name, flag=flag):
                    # a whole flag token: --pass-extra does not name --pass
                    self.assertRegex(page.text, r"`[^`\n]*(?<![\w-])%s(?![\w-])[^`\n]*`" % re.escape(flag))

    def test_help_page_lists_the_parser_commands(self):
        help_page = dict(command_pages()).get("help")
        self.assertIsNotNone(help_page, "docs/commands/help.md is missing")
        lines = text_blocks(help_page.section("## Example"))[0].split("\n")
        listed = [match.group(1) for match in (re.match(r"^    (\w+)  ", line) for line in lines) if match]
        self.assertEqual(listed, subcommands())
        self.assertIn("{%s}" % ",".join(subcommands()), "\n".join(lines))

    def test_message_check_reads_a_refusal_inside_json(self):
        good = ('{"hookSpecificOutput": {"permissionDecisionReason": "WERK-GUARD: only ws check writes check.md. '
                'Why: a verdict comes from a check. Next: ws check <stage> <run>"}}')
        self.assertEqual(message_faults(good), [])
        bad = '{"hookSpecificOutput": {"permissionDecisionReason": "WERK-GUARD: no such refusal. Why: x. Next: y"}}'
        self.assertIn("no such refusal", " ".join(message_faults(bad)))
        # a Next that parses but is not the guard's: the stretches must still lie in the code
        stale = good.replace("ws check <stage> <run>", "ws version --help")
        self.assertIn("ws version --help", " ".join(message_faults(stale)))

    @unittest.skipIf(os.name == "nt", "requires /bin/sh")
    def test_examples_reject_a_dangling_redirect(self):
        for line in ("printf 'Notes\\n' >", "printf 'Notes\\n' >>", "printf x > | cat", "ws doctor 2> ;", "printf x > # comment",
                     "printf x >; printf y", "printf x >"):
            self.assertTrue(shell_faults("planted.md", line), line)
        for line in ("printf 'Notes\\n' > stages/a/notes.md", "printf x >> notes.md", "ws doctor 2>&1", "ws doctor",
                     "printf '%s\\n' '>'", "printf x > '|'", "printf '%s\\n' 'a > | b'"):
            self.assertEqual(shell_faults("planted.md", line), [], line)

    def test_no_page_repeats_a_message_line(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertEqual(repeated_messages(page), [])
        with tempfile.TemporaryDirectory() as root:
            line = "No folder at <folder>. Why: ws new writes into a folder that exists. Next: ws doctor"
            twice = self.plant(root, "commands/twice.md", ["```text", line, "```", "", "```text", line, "```", ""])
            self.assertEqual(repeated_messages(twice), [line])
            second_form = self.plant(root, "commands/form.md", ["```text", line, line.replace("exists", "exist"), "```", ""])
            self.assertEqual(repeated_messages(second_form), [])

    def test_exit_codes(self):
        outside = commands_without_workspace()
        self.assertEqual(outside, {"journal", "brief", "make", "check", "doctor"})
        for name, page in command_pages():
            with self.subTest(command=name):
                section = page.section("## Exit codes")
                self.assertRegex(section, r"`2`")
                if name in outside:
                    self.assertIn("outside a workspace", section)
                if name != "guard":
                    self.assertRegex(section, r"`1`")
                    self.assertIn("ws <name> could not finish", section)

    def test_command_pages_list_their_messages(self):
        for name, page in command_pages():
            if name not in MESSAGE_MODULES:
                continue
            lines = [line for block in text_blocks(page.section("## Messages")) for line in block.split("\n")]
            firsts = [line.split(". Why: ", 1)[0] for line in lines if ". Why: " in line]
            for fmt in fail_formats(MESSAGE_MODULES[name]):
                with self.subTest(command=name, message=fmt):
                    pattern = format_pattern(fmt)
                    # one message: the same first part may head more than one form of its line
                    self.assertEqual(len({first for first in firsts if pattern.fullmatch(first)}), 1)

    def test_examples_hold_real_values(self):
        for name, page in command_pages():
            with self.subTest(command=name):
                for _, block in page.blocks("sh"):
                    self.assertNotRegex(block, "<[^<>\n]*>")  # no <placeholder>; a > redirect is fine
                    self.assertEqual(shell_faults(page.rel, block), [])
                if name == "version":
                    self.assertEqual(text_blocks(page.section("## Example")), [VERSION])

    def test_every_skill_has_a_page(self):
        found = {rel[len("skills/"):-len(".md")] for rel in doc_pages() if rel.startswith("skills/")}
        self.assertEqual(found, set(skills()))

    def test_skill_pages_name_every_ws_command_of_the_skill(self):
        for name, page in skill_pages():
            with self.subTest(skill=name):
                section = page.section("## What it does")
                missing = ws_forms(read_skill(name)) - ws_forms(section)
                self.assertEqual(form_names(missing), [], "SKILL.md runs these; ## What it does must name them")
                for span in CODE_SPAN.findall(section):
                    if ws_words(span) is not None:
                        self.assertIsNone(parse_ws(span), span)

    def test_skill_command_check_reads_subcommand_kind_and_flags(self):
        want = ws_forms('Run `ws new "<plan>" --dry-run`.') | ws_forms("`ws make check <stage> <name>`")
        self.assertEqual(form_names(want), ["ws make check ", "ws new  --dry-run"])
        have = ws_forms("`ws new <plan> --dry-run` and `ws make check <stage> <name>`")
        self.assertEqual(want - have, set())
        # each planted fault is exactly one mismatch
        planted = {
            "a missing flag": ("`ws new <plan> --dry-run`", "`ws new <plan>`"),
            "another flag": ("`ws new <plan> --dry-run`", "`ws new <plan> --dir <folder>`"),
            "a missing short flag": ("`ws doctor -h`", "`ws doctor`"),
            "a long flag for a short one": ("`ws doctor -h`", "`ws doctor --help`"),
            "another kind": ("`ws make check <stage> <name>`", "`ws make run <slug>`"),
            "another subcommand": ("`ws doctor`", "`ws brief`"),
        }
        for fault, (wanted, found) in planted.items():
            with self.subTest(fault=fault):
                self.assertEqual(len(form_names(ws_forms(wanted) - ws_forms(found))), 1)
        self.assertEqual(ws_forms("`ws doctor -h`") - ws_forms("`ws doctor -h`"), set())
        # --flag=value is the flag, so both spellings of one form are equal and a missing flag still shows
        self.assertEqual(form_names(ws_forms("`ws new <plan> --dir=<folder>`")), ["ws new  --dir"])
        self.assertEqual(ws_forms("`ws new <plan> --dir <folder>`"), ws_forms("`ws new <plan> --dir=<folder>`"))
        self.assertEqual(len(form_names(ws_forms("`ws new <plan> --dir=<folder>`") - ws_forms("`ws new <plan>`"))), 1)
        # words inside quotes are not flags: only whole tokens that start with a dash are
        quoted = ws_forms('`ws check <stage> <run> --skip "example --dir=report here"`')
        self.assertEqual(form_names(quoted), ["ws check  --skip"])
        self.assertEqual(len(form_names(ws_forms("`ws check <stage> <run> --skip <words>`") - quoted)), 0)
        self.assertEqual(form_names(ws_forms("`ws check <stage> <run> --pass 'use -x for $HOME, don'\\''t'`")),
                         ["ws check  --pass"])
        # a ws command is read the way the shell reads it: leading blanks, and any run of blanks between words
        for spelled in ("`  ws doctor -h`", "`ws\tdoctor -h`", "`ws   doctor -h`", "`\tws doctor -h`"):
            with self.subTest(spelled=spelled):
                self.assertEqual(form_names(ws_forms(spelled)), ["ws doctor  -h"])
        for other in ("`wsx doctor -h`", "`echo ws doctor -h`", "`ws`", "`'\\''`"):
            with self.subTest(other=other):
                self.assertEqual(ws_forms(other), set())
        with self.assertRaises(ValueError):
            ws_forms("`  ws check <stage> <run> --skip 'unclosed`")

    def test_skill_page_example_starts_the_skill(self):
        for name, page in skill_pages():
            with self.subTest(skill=name):
                blocks = SH_BLOCK.findall(page.section("## Example"))
                self.assertEqual(len(blocks), 1, "## Example holds one sh block")
                self.assertIn("/werk:" + name, [line.split(" ")[0] for line in blocks[0].split("\n")])

    def test_tools_page_lists_the_tools_of_every_kit(self):
        lines = Page("skills/tools.md").section("## What it does").split("\n")
        for kit in kits():
            with self.subTest(kit=kit):
                line = next(line for line in lines if line.startswith("- %s: " % kit))
                found = re.findall(r"`([^`]+)` \((required|optional)", line)
                self.assertEqual(found, [(tool["name"], "required" if tool["required"] else "optional")
                                         for tool in kit_json(kit)["tools"]])

    def test_review_page_names_the_review_stage_and_artifact_of_every_kit(self):
        page = Page("skills/review.md").section("## What it does")
        for kit in kits():
            with self.subTest(kit=kit):
                data = kit_json(kit)
                line = next(line for line in page.split("\n") if line.startswith("- %s: " % kit))
                if kit == "software":
                    self.software_review_is_owner_sign_off_or_a_script_pass(page)
                if data.get("review_stage"):
                    self.assertIn("`%s`, %s" % (data["review_stage"], data["review_artifact"]), line)
                else:
                    self.assertEqual(data["review_artifact"], "")
                    self.assertIn("no stage is named", line)

    def software_review_is_owner_sign_off_or_a_script_pass(self, section):
        # 05_ship can pass by itself: the script has a pass path, and the kit page and the review page both say so
        self.assertIn("pull request open, review comment found", code_constants())
        for text in (section, Page("kits/software.md").section("## Stages")):
            self.assertIn("still open", text)
            self.assertIn("review comment", text)
        self.assertIn("can pass by itself", section)
        self.assertIn("When `gh` cannot read it, the verdict is yours", section)

    def test_override_page_names_real_paths(self):
        self.assertEqual(werk_check.KIT_SCRIPT, "kit.py")
        with open(os.path.join(PLUGIN, "lib", "werk", "make.py"), encoding="utf-8") as handle:
            rendered = set(re.findall(r'_render\(ws, "([^"]+)"', handle.read()))
        self.assertEqual(rendered, set(MAKE_TEMPLATES))
        for name in MAKE_TEMPLATES:
            self.assertTrue(os.path.isfile(os.path.join(PLUGIN, "templates", name)), name)
        self.assertIn(OVERRIDE_PAGE, doc_pages())
        page = Page(OVERRIDE_PAGE)
        for path in (("_templates/", "_tools/checks/<stage>/kit.py", "AGENTS.md", "CONTEXT.md", "_shared/werk.md")
                     + MAKE_TEMPLATES + tuple(doctor.COPIED)):
            self.assertIn("`%s`" % path, page.text)
        self.assertEqual(list_faults(page.section("## Limits"), 5), [],
                         "## Limits holds the five things given up as one numbered list")

    def test_override_check_example_starts_in_the_workspace_of_the_new_page(self):
        built = SH_BLOCK.findall(Page("commands/new.md").section("## Example"))[0].split("\n")
        self.assertIn("ws new plan.json --dir report", built)
        block = SH_BLOCK.findall(Page(OVERRIDE_PAGE).section("## Change a check"))[0].split("\n")
        self.assertEqual(block[0], "cd report")
        for example in (block, SH_BLOCK.findall(Page(OVERRIDE_PAGE).section("## Example"))[0].split("\n")):
            self.assertNotIn("cd ..", example)  # a last cd would hide a failing ws command
        first = SH_BLOCK.findall(Page(OVERRIDE_PAGE).section("## Example"))[0].split("\n")
        self.assertEqual(first[0], "cd report")
        self.assertIn("(commands/new.md)", Page(OVERRIDE_PAGE).section("## Example"))

    def test_removing_page_has_three_steps(self):
        self.assertIn("removing-werk.md", doc_pages())
        page = Page("removing-werk.md")
        example = page.section("## Example")
        self.assertEqual(list_faults(example, 3), [])
        self.assertEqual(SH_BLOCK.findall(example), ["claude plugin uninstall werk@werk"])
        self.assertEqual(text_blocks(example), [instruction.BLOCK.replace("%s", "<...>").rstrip("\n")])
        self.assertEqual(ws_commands(segment for _, block in page.blocks("sh") for line in block.split("\n")
                                     for segment in pipeline_segments(line)), [])
        self.assertEqual(ws_commands(CODE_SPAN.findall(page.text)), [])
        # the program name alone runs nothing; a command in any spacing is found
        self.assertEqual(ws_commands(["ws", "wsx doctor", "  ws doctor", "ws\tdoctor"]), ["  ws doctor", "ws\tdoctor"])

    def test_removing_page_says_what_else_the_ignore_block_hides(self):
        text = Page("removing-werk.md").text
        for kit in kits():
            data = kit_json(kit)
            for entry in data.get("protected", []) + data.get("rendered", []):
                with self.subTest(kit=kit, entry=entry):
                    self.assertIn("`%s`" % entry, text)
        for entry in ("NOW.md", "_meta/journal/"):
            self.assertIn("`%s`" % entry, text)
        # the lines of the block are the ones the page names: scaffold writes NOW.md and the journal first
        block = scaffold.ignore_block(kitfile.load("photo"), ["originals"], "").decode("utf-8")
        for entry in ("NOW.md", "_meta/journal/", "originals", "renders/", "exports/", "edited/", "_scratch/"):
            self.assertIn("/" + entry + "\n", block)
        self.assertIn("git status", text)
        self.assertRegex(text, r"keep those lines")

    def adopt_entry(self):
        section = Page("troubleshooting.md").section("### `ws new --adopt` says the folder is already a workspace")
        self.assertTrue(section)
        return section

    def test_adopt_entry_tells_a_cut_off_adopt_from_a_bad_setting(self):
        section = self.adopt_entry()
        self.assertIn("bad value", section)
        self.assertIn("Do not delete `_meta/workspace.json`", section)
        self.assertIn("refuses while `# werk:start` is in `.gitignore`", section)
        self.assertNotIn("sed -n", section)
        # a finished adopt with a bad setting: doctor names the value, so the file is repaired, not deleted
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "stages", "01_a"))
            with open(os.path.join(root, "stages", "01_a", "CONTEXT.md"), "w", encoding="utf-8") as handle:
                handle.write("# a\n")
            self.assertEqual(run_ws(["new", "--adopt"], cwd=root).returncode, 0)
            path = os.path.join(root, "_meta", "workspace.json")
            with open(path, encoding="utf-8") as handle:
                config = json.load(handle)
            config["run_folders"] = "yes"
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(config, handle)
            doctor_run = run_ws(["doctor"], cwd=root)
            self.assertEqual(doctor_run.returncode, 1)
            self.assertRegex(doctor_run.stdout, r'\[stops work\] "run_folders" in _meta/workspace.json must be ')
            # deleting only the config leaves the block, and the next adopt refuses
            os.remove(path)
            again = run_ws(["new", "--adopt"], cwd=root)
            self.assertEqual(again.returncode, 2)
            self.assertIn(".gitignore already holds a Werk block", again.stderr)

    @unittest.skipIf(os.name == "nt", "grep is a Unix command")
    def test_adopt_entry_block_check_shows_both_marks_in_any_line_ending(self):
        spans = [span for span in CODE_SPAN.findall(self.adopt_entry()) if span.startswith("grep ")]
        self.assertEqual(spans, ["grep -n 'werk:' .gitignore"])
        block = scaffold.ignore_block(kitfile.load("blank"), [], "")
        for ending in (b"\n", b"\r\n"):
            with self.subTest(ending=ending), tempfile.TemporaryDirectory() as root:
                with open(os.path.join(root, ".gitignore"), "wb") as handle:
                    handle.write(b"build/\n" + block.replace(b"\n", ending))
                done = subprocess.run(spans[0], shell=True, cwd=root, stdout=subprocess.PIPE, universal_newlines=True)
                self.assertEqual(len(done.stdout.splitlines()), 2, done.stdout)
                self.assertIn("# werk:start", done.stdout)
                self.assertIn("# werk:end", done.stdout)

    def test_lock_refusal_pages_say_when_it_happens_and_that_check_scripts_ran(self):
        for rel in ("troubleshooting.md", "commands/check.md", "commands/make.md"):
            with self.subTest(page=rel):
                text = Page(rel).text
                self.assertNotIn("holds the lock", text)
                self.assertIn("second command waits", text)
        for rel in ("troubleshooting.md", "commands/check.md"):
            with self.subTest(page=rel):
                text = Page(rel).text
                self.assertIn("The check scripts have already run", text)
                self.assertIn("a retry runs them again", text)
        # `ws make` runs nothing before it locks
        self.assertIn("Nothing was written", Page("commands/make.md").text)

    def test_kit_pages_split_the_terminal_from_the_session(self):
        for kit in kits():
            with self.subTest(kit=kit):
                page = Page("kits/%s.md" % kit)
                example = page.section("## Example")
                blocks = [text.split("\n") for _, text in page.blocks("sh")][:2]
                self.assertEqual([line for line in blocks[0] if line.startswith("/werk:")], [])
                self.assertEqual(blocks[1], ["/werk:new"])
                self.assertRegex(example, r"Start your coding agent[^\n]*\n\n```sh\n/werk:new")

    def test_no_sh_block_mixes_terminal_and_session_lines(self):
        for rel, page in pages():
            for start, block in page.blocks("sh"):
                lines = [line for line in block.split("\n") if line.strip()]
                with self.subTest(page=rel, line=start):
                    session = [line for line in lines if line.startswith("/werk:")]
                    self.assertTrue(not session or len(session) == len(lines), "terminal lines beside /werk: lines")
        with tempfile.TemporaryDirectory() as root:
            page = self.plant(root, "kits/mixed.md", ["```sh", "mkdir x", "cd x", "/werk:new", "```", ""])
            lines = [line for line in page.blocks("sh")[0][1].split("\n")]
            self.assertNotEqual(len([line for line in lines if line.startswith("/werk:")]), len(lines))

    def test_adopt_and_make_pages_say_an_adopted_workspace_has_no_run_folders(self):
        message = ('Run folders are off. Why: this workspace keeps one output per stage. Next: move the old outputs '
                   'to _archive and set "run_folders": true in _meta/workspace.json')
        for rel in ("skills/adopt.md", "skills/make.md"):
            with self.subTest(page=rel):
                self.assertIn(message, [line for _, block in Page(rel).blocks("text") for line in block.split("\n")])
        self.assertIn(message.split(". Why: ")[0], code_constants())
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "stages", "01_a"))
            with open(os.path.join(root, "stages", "01_a", "CONTEXT.md"), "w", encoding="utf-8") as handle:
                handle.write("# a\n")
            self.assertEqual(run_ws(["new", "--adopt"], cwd=root).returncode, 0)
            refused = run_ws(["make", "run", "march-report"], cwd=root)
            self.assertEqual((refused.returncode, refused.stderr.strip()), (2, message))

    def test_sh_check_reads_every_command_of_a_pipeline(self):
        self.assertEqual(pipeline_segments("printf x | ws journal"), ["printf x", "ws journal"])
        self.assertEqual(pipeline_segments("printf 'a | ws typo' | ws guard"), ["printf 'a | ws typo'", "ws guard"])
        self.assertEqual(pipeline_segments("printf x; ws a && ws b || ws c"), ["printf x", "ws a", "ws b", "ws c"])
        self.assertEqual(pipeline_segments("ws doctor 2>&1"), ["ws doctor 2>&1"])
        self.assertEqual(pipeline_segments("printf \"a \\\" | b\" | ws guard"), ["printf \"a \\\" | b\"", "ws guard"])
        self.assertEqual(pipeline_segments("printf 'unclosed | ws x"), ["printf 'unclosed | ws x"])
        with tempfile.TemporaryDirectory() as root:
            for line, faulty in (("printf x | ws typo", True), ("printf x | ws journal", False),
                                 ("printf x; ws typo", True), ("printf x && ws make stag x", True),
                                 ("printf 'a | ws typo' | ws journal", False), ("printf x | wsx doctor", False),
                                 ("wsx doctor | ws journal", True), ("ws typo | cat", True)):
                with self.subTest(line=line):
                    page = self.plant(root, "commands/pipe.md", ["## Example", "", "```sh", line, "```", ""])
                    faults = sh_faults(page)
                    self.assertEqual(bool(faults), faulty, faults)

    def test_removing_page_step_three_names_both_gitignores(self):
        step = [line for line in Page("removing-werk.md").section("## Example").split("\n") if line.startswith("3. ")]
        self.assertEqual(len(step), 1)
        self.assertIn("repository's `.gitignore`", step[0])
        self.assertIn("workspace's own", step[0])
        self.assertIn("# werk:start", step[0])
        self.assertIn("# werk:end", step[0])
        for sentence in step[0].split(". "):
            self.assertLessEqual(len(sentence.split()), 20, sentence)

    def test_first_five_minutes_states_measured_machine_time(self):
        example = Page("first-five-minutes.md").section("## Example")
        self.assertRegex(example, r"took \d+ seconds of machine time")
        self.assertRegex(example, r"[Rr]eading and typing time is extra")

    def test_first_five_minutes_example_splits_terminal_from_session(self):
        example = Page("first-five-minutes.md").section("## Example")
        blocks = [text.split("\n") for _, text in Page("first-five-minutes.md").blocks("sh") if "first-workspace" in text or text.startswith("/werk:")]
        self.assertEqual(blocks[0], ["mkdir first-workspace", "cd first-workspace"])
        self.assertEqual([line for line in blocks[0] if line.startswith("/werk:")], [])
        self.assertEqual(blocks[1], ["/werk:new", "/werk:make"])
        self.assertLess(example.index("```sh"), example.index("/werk:new"))
        self.assertRegex(example, r"Start Claude Code, Codex, Antigravity or Grok Build[^\n]*\n\n```sh\n/werk:new")

    def test_numbered_list_check_reads_one_plain_list(self):
        self.assertEqual(list_faults("Intro.\n1. a\n2. b\n\n3. c\n\nafter", 3), [])
        self.assertEqual(list_faults("1) a\n2) b\n3) c", 3), [])
        planted = {
            "no list": "no list",
            "too few": "1. a\n2. b",
            "a fourth item": "1. a\n2. b\n3. c\n4. d",
            "a block between the items": "1. a\n\n```sh\nx\n```\n\n2. b\n3. c",
            "text between the items": "1. a\n2. b\ntext\n3. c",
            "other numbers": "1. a\n3. b\n4. c",
            "a second list after a blank line": "1. a\n2. b\n\n3) c",
            "a second list in the other form": "1. a\n2. b\n3. c\n\nthen\n\n1) x\n2) y\n3) z",
            "a second list right after": "1. a\n2. b\n3. c\n1) x\n2) y",
            "a second list indented by one space": "1. a\n2. b\n3. c\n\n 1) x\n 2) y",
            "an indented list": "  1. a\n  2. b\n  3. c",
            "a nested item": "1. a\n   1. b\n2. c\n3. d",
        }
        for name, text in planted.items():
            with self.subTest(fault=name):
                self.assertNotEqual(list_faults(text, 3), [])

    def test_every_sh_block_passes_the_shell_syntax_check(self):
        for rel, page in pages():
            with self.subTest(page=rel):
                faults = [fault for _, block in page.blocks("sh") for fault in shell_faults(rel, block)]
                self.assertEqual(faults, [])

    def test_new_page_says_what_the_skill_reads_and_stops_on(self):
        page = Page("skills/new.md")
        section = page.section("## What it does")
        step = section[section.index("\n4. "):section.index("\n5. ")]
        self.assertIn("(tools.md)", step)
        self.assertIn("`new.md`", step)
        stops = page.section("## When it stops and asks")
        for name in instruction.INSTRUCTION_FILES:
            self.assertIn("`%s`" % name, stops)

    def test_status_page_shows_the_full_skip_form(self):
        spans = [span for span in CODE_SPAN.findall(Page("skills/status.md").text) if "--skip" in span]
        self.assertIn("ws check <stage> <run> --skip \"<the owner's words>\"", spans)
        self.assertEqual([span for span in spans if not span.startswith("ws check ")], ["--skip"])

    def test_every_kit_has_a_page(self):
        found = {rel[len("kits/"):-len(".md")] for rel in doc_pages() if rel.startswith("kits/")}
        self.assertEqual(found, set(kits()))

    def test_every_rule_has_a_page(self):
        found = {rel[len("rules/"):-len(".md")] for rel in doc_pages() if rel.startswith("rules/")}
        self.assertEqual(found, set(RULE_PAGES))

    def test_kit_pages_equal_kit_json(self):
        for kit in kits():
            with self.subTest(kit=kit):
                data = kitfile.load(kit)
                page = Page("kits/%s.md" % kit)
                folders = kitfile.stage_folders(data["stages"])
                stages = page.section("## Stages")
                self.assertEqual(re.findall(r"`([0-9][0-9]_[a-z0-9_]+)`", stages), folders)
                if not folders:
                    self.assertIn("come from your answers to `/werk:new`", stages)
                lines = [line for line in stages.split("\n") if line.startswith("- ")]
                self.assertEqual(len(lines), len(folders))
                for line, folder, stage in zip(lines, folders, data["stages"]):
                    scripted = os.path.isfile(os.path.join(PLUGIN, "kits", kit, "checks", folder + ".py"))
                    self.assertTrue(line.startswith("- `%s`: " % folder), line)
                    self.assertIn(stage["job"], line)
                    self.assertEqual(("check: script" in line, "check: a person" in line), (scripted, not scripted), line)
                hard = page.section("## Hard rules")
                blocks = text_blocks(hard)
                if data["hard_rules"]:
                    self.assertEqual([block.split("\n") for block in blocks], [data["hard_rules"]])
                else:
                    self.assertEqual(blocks, [])
                    for name in RULE_PAGES[:3]:
                        self.assertIn("(../rules/%s.md)" % name, hard)
                for question in data["questions"]:
                    self.assertIn(question, page.section("## Example"))
                tools = page.section("## Tools")
                self.assertEqual(re.findall(r"`([^`]+)` \((required|optional)\)", tools),
                                 [(tool["name"], "required" if tool["required"] else "optional") for tool in data["tools"]])
                for tool in data["tools"]:
                    line = next(line for line in tools.split("\n") if line.startswith("- `%s` (" % tool["name"]))
                    for value in [tool["reason"]] + list(tool["install"].values()):
                        self.assertIn(value, line)

    def test_video_brief_stage_names_both_sound_choices(self):
        # run the source in a namespace, so no __pycache__ is written into the kit's folder
        path = os.path.join(PLUGIN, "kits", "video", "checks", "01_brief.py")
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        namespace = {"__name__": "video_01_brief"}
        exec(compile(source, path, "exec"), namespace)
        module = types.SimpleNamespace(read_brief=namespace["read_brief"])
        brief = "## Video\n- platform: wide-hd\n- seconds: 30\n- sound: %s\n"
        docstring = ast.get_docstring(ast.parse(source)).split("\n\n")[0]
        self.assertIn("a sound inside footage/ or silent", " ".join(docstring.split()))
        self.assertIsNone(module.read_brief(brief % "silent")["sound"])
        self.assertEqual(module.read_brief(brief % "music/theme.wav")["sound"], "music/theme.wav")
        with self.assertRaises(ValueError):
            module.read_brief(brief % "../theme.wav")
        with self.assertRaises(ValueError):
            module.read_brief(brief % "")
        line = next(line for line in Page("kits/video.md").section("## Stages").split("\n") if line.startswith("- `01_brief`"))
        self.assertIn("a sound file inside `footage/` or `silent`", line)

    def test_kit_pages_name_their_files(self):
        for kit in kits():
            with self.subTest(kit=kit):
                data = kitfile.load(kit)
                page = Page("kits/%s.md" % kit)
                files = page.section("## Files it adds")
                want = (["_shared/" + name for name in kitfile.shared_files(kit)]
                        + ["_tools/" + name for name in kitfile.tool_scripts(kit)] + data["protected"] + data["rendered"])
                spans = CODE_SPAN.findall(files)
                for path in want:
                    self.assertIn(path, spans)
                self.assertEqual([span for span in spans if span.startswith(("_shared/", "_tools/"))],
                                 [path for path in want if path.startswith(("_shared/", "_tools/"))])
                example = "\n".join(text_blocks(page.section("## Example")))
                for path in [name for name in want if name.startswith(("_shared/", "_tools/"))] \
                        + ["stages/%s/CONTEXT.md" % folder for folder in kitfile.stage_folders(data["stages"])]:
                    self.assertRegex(example, r"(?m)^(werk/)?%s$" % re.escape(path))

    def test_kit_pages_take_their_limits_from_the_readme(self):
        software = Page("kits/software.md").section("## Limits")
        for item in bullets(readme_section("## The software kit")):
            if item.startswith(("`ws` itself never", "The kit's `05_ship`")):
                self.assertIn(item, software)
        design = Page("kits/design.md")
        for item in bullets(readme_section("## The design kit")):
            if item.startswith(("`shot.py` shoots", "A page whose server forbids frames")):
                self.assertIn(item, design.section("## Limits"))
        self.assertIn("500 pixels", design.section("## Limits"))
        linked = bullets(readme_section("### The linked originals"))
        paragraphs = {name: readme_section("### " + name).strip() for name in ("RAW and HEIC", "What is not added")}
        self.assertEqual(len(linked), 7)
        for kit in ("video", "photo"):
            with self.subTest(kit=kit):
                limits = Page("kits/%s.md" % kit).section("## Limits")
                allowed = linked + list(paragraphs.values())
                self.assertEqual([item for item in bullets(limits) if item not in allowed], [])
                for item in linked + [paragraphs["What is not added"]] + ([paragraphs["RAW and HEIC"]] * (kit == "photo")):
                    self.assertIn(item, bullets(limits))

    def test_rule_pages_quote_agents_md(self):
        rules = agents_rules()
        self.assertEqual(len(rules), 3)
        rule_pages = {name: Page("rules/%s.md" % name) for name in RULE_PAGES}
        for rule in rules:
            with self.subTest(rule=rule):
                found = [name for name, page in rule_pages.items() if "> %s" % rule in page.text.split("\n")]
                self.assertEqual(len(found), 1, found)
        self.assertIn("> %s" % rules[0], rule_pages["nothing-is-deleted"].text.split("\n"))
        self.assertIn("> %s" % rules[1], rule_pages["only-ws-check-writes-a-verdict"].text.split("\n"))
        self.assertIn("> %s" % rules[2], rule_pages["the-real-source-beats-notes"].text.split("\n"))
        for name, what in (("nothing-is-deleted", "_archive files are not edited"),
                           ("only-ws-check-writes-a-verdict", "only ws check writes check.md")):
            with self.subTest(page=name):
                refusal = [line for line in text_lines(rule_pages[name].section("## What you see"), "WERK-GUARD: ")
                           if line.startswith("WERK-GUARD: %s. Why: " % what)]
                self.assertEqual(len(refusal), 1)

    def test_guard_page_lists_every_refusal(self):
        lines = text_lines(Page("rules/guard-refusals.md").section("## What you see"), "WERK-GUARD: ")
        refusals = guard_refusals()
        self.assertEqual(len(refusals), 5, refusals)
        way_out = CODE_SPAN.findall(Page("rules/guard-refusals.md").section("## The way out"))
        commands = guard_next_commands()
        self.assertEqual(set(commands), {what for what, _, nxt in refusals if nxt is None})
        for what, why, nxt in refusals:
            with self.subTest(what=what):
                if nxt is None:
                    self.assertEqual(len(commands[what]), 1, commands[what])  # every call builds the same command
                    (nxt,) = commands[what]
                    self.assertIn(nxt, way_out)
                self.assertEqual(len([line for line in lines if guard_line_ok(line, what, why, nxt)]), 1)
        self.assertIn("ws check <stage> <run> --reopen \"<the owner's words>\"", commands["this run has passed"])
        kit_rules = [rule for kit in kits() for rule in kitfile.load(kit)["guard"]]
        self.assertEqual(len(kit_rules), 3)
        for rule in kit_rules:
            with self.subTest(what=rule["what"]):
                self.assertEqual(lines.count("WERK-GUARD: %s. Why: %s. Next: %s" % (rule["what"], rule["why"], rule["next"])), 1)

    def test_guard_placeholder_for_a_passed_run_is_pinned(self):
        (command,) = guard_next_commands()["this run has passed"]
        (what, why, _), = [refusal for refusal in guard_refusals() if refusal[0] == "this run has passed"]
        for word in ("ws check", "the stage", "the run", "--reopen"):
            self.assertIn(word, PASSED_RUN_PLACEHOLDER)
        prefix = "WERK-GUARD: %s. Why: %s. Next: " % (what, why)
        # the page's own line is accepted by the matcher the guard-refusals test calls, and passes Call 22
        page_lines = text_lines(Page("rules/guard-refusals.md").section("## What you see"), "WERK-GUARD: ")
        self.assertEqual([line for line in page_lines if guard_line_ok(line, what, why, command)],
                         [prefix + PASSED_RUN_PLACEHOLDER])
        self.assertEqual(message_faults(prefix + PASSED_RUN_PLACEHOLDER), [])
        self.assertTrue(guard_line_ok(prefix + command, what, why, command))
        # planted lines that hold --reopen but are not the pinned placeholder or the command: each is rejected
        for probe in ("<run ws make with --reopen>", "<the ws check command with --reopen and the owner's words>",
                      PASSED_RUN_PLACEHOLDER.replace("ws check", "ws make"), PASSED_RUN_PLACEHOLDER + " ",
                      "<the ws check command for the stage and the run, with --reopen>"):
            with self.subTest(probe=probe):
                self.assertFalse(guard_line_ok(prefix + probe, what, why, command))

    def test_guard_page_repeats_the_readme_limits(self):
        with open(HOOKS, encoding="utf-8") as handle:
            self.assertNotIn("onFailure", handle.read())
        page = Page("rules/guard-refusals.md")
        self.assertIn("`onFailure`", page.text)
        known = readme_section("## Known limits of the guard")
        known = known[known.index("The guard reads Write"):]
        items = bullets(known)
        self.assertGreaterEqual(len(items), 20)
        limits = page.section("## Limits")
        for item in items:
            with self.subTest(item=item):
                self.assertIn(item, limits)

    def test_doctor_page_lists_every_finding(self):
        page = Page("rules/doctor-findings.md")
        sections = {tag: page.section(heading) for tag, heading in TAG_HEADINGS.items()}
        lines = {tag: [line[len("[%s] " % tag):] for line in text_lines(sections[tag], "[%s] " % tag)] for tag in sections}
        found = doctor_findings()
        self.assertGreaterEqual(len(found), 30)
        for function, tag, text in found:
            with self.subTest(function=function, tag=tag, text=text):
                if isinstance(text, ScriptCopy):
                    # one entry of its own for each variant: the finding and its repair on one line of the section
                    own = [line for line in sections[tag].split("\n")
                           if "`_tools/<script> %s`" % text.what in line and "`%s`" % SCRIPT_REPAIR in line]
                    self.assertEqual(len(own), 1, "one line with the finding and the repair under %s" % TAG_HEADINGS[tag])
                    continue
                if text is None:
                    self.assertIn((function, tag), BUILT_TEXT)
                    self.assertIn(BUILT_TEXT[(function, tag)], sections[tag])
                    continue
                fmt, fixed = text
                # "%s%s" in the verdict finding prints a blank between the stage and the run (_shown)
                joined = format_pattern(fmt).pattern.replace("<[^<>]+><[^<>]+>", r"<[^<>]+>\s?<[^<>]+>")
                pattern = re.compile(joined + (r"\. Fix: .+" if fixed else "") + "$")
                self.assertTrue(any(pattern.search(line) for line in lines[tag]), "no line under %s" % TAG_HEADINGS[tag])
        self.assertEqual(set(BUILT_TEXT), {(function, tag) for function, tag, text in found if text is None})
        self.assertEqual(sorted((tag, text.what) for _, tag, text in found if isinstance(text, ScriptCopy)),
                         sorted([(doctor.WEAKENS, "is a link"), (doctor.WEAKENS, "is not a file"),
                                 (doctor.WEAKENS, "differs from the plugin's copy"),
                                 (doctor.NOT_ENABLED, "differs from the plugin's copy")]))

    @unittest.skipIf(os.name == "nt", "file symlinks require developer mode or admin on Windows")
    def test_script_copy_repairs_are_the_ones_the_page_shows(self):
        # a folder whose name holds a blank, so the shell quotes every path of the Fix
        ws = os.path.realpath(tempfile.mkdtemp(prefix="with space "))
        self.addCleanup(shutil.rmtree, ws)
        self.assertIn(" ", ws)
        plugin_copy = os.path.join(ws, "plugin-links.py")
        copy = os.path.join(ws, "_tools", "links.py")
        os.makedirs(os.path.dirname(copy))
        with open(plugin_copy, "w", encoding="utf-8") as handle:
            handle.write("original\n")

        def finding(tag):
            found = doctor._script_copy(ws, "links.py", plugin_copy, tag)
            self.assertIsNotNone(found)
            text, _, fix = found[1].partition(". Fix: ")
            return found[0], text, script_repair_text(fix, copy, plugin_copy)

        if os.name != "nt":
            os.symlink(plugin_copy, copy)
            self.assertEqual(finding(doctor.WEAKENS), (doctor.WEAKENS, "_tools/links.py is a link", SCRIPT_REPAIR))
            os.remove(copy)
        os.mkdir(copy)
        self.assertEqual(finding(doctor.WEAKENS), (doctor.WEAKENS, "_tools/links.py is not a file", SCRIPT_REPAIR))
        os.rmdir(copy)
        with open(copy, "w", encoding="utf-8") as handle:
            handle.write("changed\n")
        self.assertEqual(finding(doctor.WEAKENS), (doctor.WEAKENS, "_tools/links.py differs from the plugin's copy", SCRIPT_REPAIR))
        self.assertEqual(finding(doctor.NOT_ENABLED),
                         (doctor.NOT_ENABLED, "_tools/links.py differs from the plugin's copy", SCRIPT_REPAIR))
        # a planted Fix with a quoted && is not the repair
        quoted = "mv -n %s %s '&&' cp -n %s %s" % tuple(shlex.quote(path) for path in (copy, copy + ".old", plugin_copy, copy))
        self.assertNotEqual(script_repair_text(quoted, copy, plugin_copy), SCRIPT_REPAIR)
        # a planted Fix with unquoted paths is not the repair: the shell would split each path at its blank
        unquoted = "mv -n %s %s && cp -n %s %s" % (copy, copy + ".old", plugin_copy, copy)
        self.assertNotEqual(script_repair_text(unquoted, copy, plugin_copy), SCRIPT_REPAIR)

    def test_command_pages_link_the_rule_pages(self):
        self.assertIn("(../rules/guard-refusals.md)", Page("commands/guard.md").text)
        self.assertIn("(../rules/doctor-findings.md)", Page("commands/doctor.md").text)
        for rel, page in pages():
            with self.subTest(page=rel):
                self.assertEqual(re.findall(r"`[^`\n]*rules/[a-z-]+\.md[^`\n]*`", page.text), [])

    def test_sh_check_reads_a_ws_line_the_way_the_shell_does(self):
        with tempfile.TemporaryDirectory() as root:
            for line, faulty in (("ws\tdoctor", False), ("ws \t doctor", False), ("ws\tfrobnicate", True),
                                 ("ws\tmake stag x", True), ("ws 'doctor", True), ("wsx doctor", True),
                                 ("ws doctor", False)):
                with self.subTest(line=line):
                    page = self.plant(root, "commands/tab.md", ["## Example", "", "```sh", line, "```", ""])
                    faults = sh_faults(page)
                    self.assertEqual(bool(faults), faulty, faults)
                    self.assertEqual(any("starts with none of ALLOWED_STARTS" in fault for fault in faults),
                                     line == "wsx doctor")

    def test_sh_check_allows_the_bare_launcher_line_only(self):
        with tempfile.TemporaryDirectory() as root:
            for line, faulty in (("claude", False), ("claudex", True), ("claude mcp add x", True),
                                 ("claude plugin install werk@werk", False), ("claude -p hi", True)):
                with self.subTest(line=line):
                    page = self.plant(root, "commands/launcher.md", ["## Example", "", "```sh", line, "```", ""])
                    self.assertEqual(bool(sh_faults(page)), faulty, sh_faults(page))

    def plant(self, root, rel, lines):
        os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
        with open(os.path.join(root, rel), "w", encoding="utf-8") as handle:
            handle.write("\n".join(["---", "title: ws planted", "---", "", "A planted page.", ""] + lines))
        return Page(rel, root)

    def test_five_minutes_says_when_each_skill_runs_doctor(self):
        steps = {name: [line for line in read_skill(name).split("\n## Steps\n", 1)[1].split("\n## ", 1)[0].splitlines()
                        if re.match(r"[0-9]+\. ", line)] for name in ("new", "make")}
        doctor = [index for index, step in enumerate(steps["new"]) if "ws doctor" in step][0]
        fill = [index for index, step in enumerate(steps["new"]) if "Process steps" in step][0]
        self.assertLess(doctor, fill)
        self.assertIn("ws doctor", steps["make"][-1])
        section = Page("first-five-minutes.md").section("## Check the workspace")
        self.assertIn("`/werk:new` runs it right after the build, before you fill in the stage contracts.", section)
        self.assertIn("`/werk:make` runs it as its last step.", section)

    def test_checks_catch_planted_faults(self):
        with tempfile.TemporaryDirectory() as root:
            rel = "commands/planted.md"
            page = self.plant(root, rel, [
                "## Example", "", "```sh", "ws make stag x", "```", "", "````sh", "ws frobnicate", "````", "",
                "## Usage", "", "## What it reads and writes", "", "## Exit codes", "", "## Messages", "",
                "```text", "No workspace there. Why: x. Next: y", "[not enabled] <finding>", "WERK-GUARD: <a> <b>",
                "WERK-GUARD: %s %s", "WERK-GUARD: _-",
                "```", "",
                "See [the missing page](missing.md), [a titled one](titled.md \"its title\") and ``[a span](spanned.md)``.",
                "Also [hosts](https://github.com/werk-labs/werk/blob/main//etc/hosts) and "
                "[up](https://github.com/werk-labs/werk/blob/main/../../etc/hosts).", ""])
            sh = " ".join(sh_faults(page))
            self.assertIn("ws make stag x", sh)
            self.assertIn("ws frobnicate", sh)
            messages = " ".join(message_faults(page.blocks("text")[0][1]))
            for part in ("'No workspace there'", "'<finding>'", "'<a> <b>'", "'%s %s'", "'_-'"):
                self.assertIn(part, messages)
            links = " ".join(link_faults(rel, page))
            for target in ("missing.md", "titled.md", "main//etc/hosts", "main/../../etc/hosts"):
                self.assertIn(target, links)
            self.assertNotIn("spanned.md", [target for _, target in page.links()])
            self.assertIn("missing ## Limits", " ".join(shape_faults(rel, page)))
            self.assertEqual(page.form_faults, [])
            open_page = self.plant(root, "commands/open.md", ["## Example", "", "```sh", "ws doctor", ""])
            self.assertIn("unclosed", " ".join(open_page.form_faults))
            odd = self.plant(root, "commands/odd.md", ["[a reference][ref] and [x]( y.md z ).", "", "[ref]: y.md", ""])
            self.assertEqual(len(odd.form_faults), 3, odd.form_faults)
            spanned = self.plant(root, "commands/spanned.md", ["A ``span [x](gone.md)", "still`` here.", ""])
            self.assertIn("a code span runs across a line break", " ".join(spanned.form_faults))
            self.assertNotIn("gone.md", " ".join(link_faults("commands/spanned.md", spanned)))
            closed = self.plant(root, "commands/closed.md", ["[label `x](gone.md) y`", ""])
            self.assertEqual((closed.links(), closed.form_faults), ([], []))
            self.assertNotIn("gone.md", " ".join(link_faults("commands/closed.md", closed)))
            unclosed = self.plant(root, "commands/unclosed.md", ["[label `x](gone.md)", ""])
            self.assertIn("a code span runs across a line break", " ".join(unclosed.form_faults))
            self.assertEqual(unclosed.links(), [])
            labels = self.plant(root, "commands/labels.md",
                                ["[Use `items[0]`](gone.md)", "[a [nested] label](gone.md)", ""])
            self.assertEqual([target for _, target in labels.links()], ["gone.md", "gone.md"])
            self.assertEqual(labels.form_faults, [])
            missing = [fault for fault in link_faults("commands/labels.md", labels) if "gone.md: names no page" in fault]
            self.assertEqual(len(missing), 2, missing)
            blob = "https://github.com/werk-labs/werk/blob/main/CREDITS.md"
            clean = self.plant(root, "commands/clean.md", [
                "See [credits](%s \"or <https://example.org/x>\") and [again](<%s>)." % (blob, blob),
                "An escaped bracket \\]( is plain text.", "[the label]\\!(gone.md)",
                "<[source](https://example.org)http://example.org>", "An escaped backtick \\` is plain text.",
                "Before the block \\` here.", "```text", "a ` b", "```", "After the block \\` here.", ""])
            self.assertEqual([target for _, target in clean.links()], [blob, blob, "https://example.org"])
            self.assertEqual(link_faults("commands/clean.md", clean), [])
            self.assertEqual(clean.form_faults, [])

    @unittest.skipIf(os.name == "nt", "directory symlinks require developer mode or admin on Windows")
    def test_walk_refuses_a_linked_docs_root(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "real"))
            os.symlink(os.path.join(root, "real"), os.path.join(root, "docs"))
            with self.assertRaises(ValueError):
                doc_pages(os.path.join(root, "docs"))

    def test_address_check_reads_whole_segments(self):
        self.assertEqual(address_faults("See github.com/werk-labs/werk and github.com/werk-labs/werk."), [])
        self.assertEqual(address_faults("See github.com/werk-labs/werk.internal here."), ["werk-labs/werk.internal"])
        self.assertEqual(address_faults("See github.com/werk-labs/werkshop here."), ["werk-labs/werkshop"])
        self.assertEqual(address_faults("See github.com/werk-labs/werk./blob/main/README.md here."), ["werk-labs/werk."])
        self.assertEqual(address_faults("See https://github.com/werk-labs/werk/blob/main/README.md."), [])
        self.assertEqual(address_faults("See github.com/werk-labs/werk#readme and github.com/werk-labs/werk?tab=readme-ov-file."), [])
        self.assertEqual(address_faults("See https://github.com/werk-labs?tab=repositories here."), [])

    def test_troubleshooting_entries(self):
        self.assertIn("troubleshooting.md", doc_pages())
        self.assertEqual(entry_faults(Page("troubleshooting.md")), [])

    def test_troubleshooting_check_catches_planted_faults(self):
        with tempfile.TemporaryDirectory() as root:
            fence = "```"
            page = self.plant(root, "troubleshooting.md", [
                "### Wrong first part", "", fence + "text", "No workspace there. Why: x. Next: y", fence, "",
                "Why: a reason.", "", "What to do: a way out.", "",
                "### No way out", "", fence + "text", "Werk: Python 3 is missing. Run /werk:tools.", fence, "",
                "Why: a reason.", "",
                "### A second block", "", fence + "text", "a", fence, "", fence + "text", "b", fence, "",
                "Why: a reason.", "", "What to do: a way out.", "",
                "### Text before the block", "", "Why: a reason.", "", fence + "text", "a", fence, "",
                "What to do: a way out.", "",
                "### Not a line Werk prints", "", fence + "text", "Nothing like this is in the code", fence, "",
                "Why: a reason.", "", "What to do: a way out.", "",
                "### GitHub shows what the code does not hold", "", fence + "text", "Nothing like this is in the code",
                fence, "", "Why: a reason.", "", "What to do: a way out.", "",
                "### Fine", "", fence + "text", "Werk: Python 3 is missing. Run /werk:tools.", fence, "",
                "Why: a reason.", "", "What to do: a way out.", ""])
            faults = " ".join(entry_faults(page))
            self.assertIn("7 entries, not 15 or more", faults)
            self.assertIn("No workspace there", faults)
            for heading in ("### No way out", "### A second block", "### Text before the block"):
                self.assertIn("%s: " % heading, faults)
            self.assertIn("Nothing like this is in the code", faults)
            self.assertEqual(len([line for line in entry_faults(page) if "### Not a line Werk prints" in line]), 1)
            self.assertNotIn("### GitHub shows", faults)
            self.assertNotIn("### Fine", faults)
            twice = self.plant(root, "twice.md", ["### Same", "", "### Same", ""])
            self.assertIn("a second entry has this heading", " ".join(entry_faults(twice)))

    def test_first_line_check_accepts_only_what_werk_prints(self):
        self.assertIsNone(first_line_fault("Werk: Python 3 is missing. Run /werk:tools."))  # the hook's own line
        self.assertIsNone(first_line_fault("export v<n>: <id> was made from another <file>: run export.py again"))
        self.assertIsNone(first_line_fault("_tools/<script> differs from the plugin's copy"))
        for line in ("", " ", "Werk", "Python 3 is missing", "Run /werk:tools.", "Werk: Python 3 is missing. Run",
                     "is missing: open", "was made from another", "<file>", "<a> <b>"):
            with self.subTest(line=line):
                self.assertIsNotNone(first_line_fault(line))
        with tempfile.TemporaryDirectory() as root:
            fence = "```"
            blank = self.plant(root, "blank.md", ["### Nothing printed", "", fence + "text", "", "x", fence, "",
                                                  "Why: a reason.", "", "What to do: a way out.", ""])
            self.assertIn("first line ''", " ".join(entry_faults(blank)))

    def test_release_files_exist(self):
        for name in ("CONTRIBUTING.md", "SECURITY.md"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, name)), "%s is missing" % name)
        contributing, security = read_root("CONTRIBUTING.md"), read_root("SECURITY.md")
        for command in TEST_COMMANDS:
            self.assertIn(command, contributing)
        self.assertIn("private vulnerability reporting", security)
        for name, text in (("CONTRIBUTING.md", contributing), ("SECURITY.md", security)):
            with self.subTest(file=name):
                self.assertEqual(ADDRESS.findall(text), [])
                self.assertEqual(address_faults(text), [])
                self.assertNotIn(EM_DASH, text)
                self.assertEqual(EMOJI.findall(text), [])
                for folder in ("/Users/", "/home/", "/tmp/"):
                    self.assertNotIn(folder, text)

    def test_root_readme_links_the_docs(self):
        page = Page("README.md", ROOT)
        linked = {target.split("#", 1)[0] for _, target in page.links()}
        for want in ("docs/first-five-minutes.md", "docs/index.md", "docs/removing-werk.md", "CONTRIBUTING.md",
                     "SECURITY.md", "CREDITS.md"):
            self.assertIn(want, linked)
        self.assertEqual(link_faults("README.md", page), [])
        self.assertEqual(page.form_faults, [])
        self.assertNotIn(EM_DASH, page.text)
        self.assertEqual(EMOJI.findall(page.text), [])

    def test_plugin_readme_points_to_the_docs(self):
        with open(README, encoding="utf-8") as handle:
            lines = handle.read().split("\n")
        self.assertIn("Full documentation: the docs/ folder of the repository and https://getwerk.dev.", lines[:8])


if __name__ == "__main__":
    unittest.main()
