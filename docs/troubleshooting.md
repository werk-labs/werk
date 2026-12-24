---
title: Troubleshooting
---

This page lists failures you can meet. Each entry shows the message you see, why it happens and the way out.

## Example

Start with `ws doctor`. It reports what stops or weakens a workspace and gives one fix for each finding.

```sh
ws doctor
```

```text
Healthy.
[not enabled] No journal yet: ws journal records each session and where the next one starts
0 stop work, 0 weaken it, 1 not enabled
```

Find your message in the headings below. Every line of `ws doctor` is on [Doctor findings](rules/doctor-findings.md). Every refusal of the guard is on [Guard refusals](rules/guard-refusals.md).

## Typing a command

### `ws status` says it could not read the command

```text
ws could not read the command. Why: <what the parser said>. Next: ws help
```

Why: `ws` has nine commands, and `status` is not one of them. The reason names the word, as in `argument command: invalid choice: 'status'`. It then lists the nine commands. The same message appears for any word `ws` does not know.

What to do: `/werk:status` is a skill, so type it in a Claude Code session to see where the work stands. See [/werk:status](skills/status.md). `ws help` lists the commands of `ws`. See [ws help](commands/help.md).

### No workspace here

```text
No workspace here. Why: no _meta/workspace.json at or above <folder>. Next: /werk:new
```

Why: `ws` looks for `_meta/workspace.json` in the folder you are in and in each folder above it. It also looks in a `werk/` folder inside each. It found none, so there is nothing to work on.

What to do: Change into the workspace folder, or start Claude Code there. To build a workspace, type `/werk:new` in a session. See [/werk:new](skills/new.md).

### Could not lock the workspace

```text
Could not lock the workspace. Why: <error>. Next: <the same command again>
```

Why: `ws check` and `ws make` lock the workspace folder, so two commands never write at once. While one command writes, a second command waits. So this message is not ordinary contention. It means the system gave no lock. The system has no file locks, the folder cannot be opened, or `flock` or Windows file locking failed. The Why part says which. `ws make` locks before it writes, so it wrote nothing. `ws check` runs the check scripts first and takes the lock to write the verdict. The check scripts have already run, and a retry runs them again. Any file they wrote stays. No verdict was written.

What to do: Read the Why part. Look at what your own check scripts write, because a retry runs them again. Then run the same command again. A workspace on a disk that refuses locks needs a move to a local disk.

### `ws new --adopt` says the folder is already a workspace

```text
This folder is already a workspace. Why: it holds _meta/workspace.json. Next: ws doctor
```

Why: `ws new --adopt` writes `_meta/workspace.json`, then adds a block to `.gitignore`. If it is cut off, the first file can be empty or cut short, or `.gitignore` can lack the block. The next adopt sees the file and refuses. The message is also right when the folder already is a workspace.

What to do: Check the state first. Run `ls -l _meta/workspace.json`, `ws doctor` and `grep -n 'werk:' .gitignore`. The grep shows both marks, whatever the line ending. A finished block shows a `# werk:start` line, path lines and a `# werk:end` line. See [ws new](commands/new.md) and [/werk:adopt](skills/adopt.md). Then pick the case.
- The adopt was cut off. The file has size 0, or doctor says it is empty or not valid JSON. Or the block has no `# werk:end` line. Remove `_meta/workspace.json`, only if the first adopt wrote it. Copy any custom ignore lines out of the block first, because re-adoption writes default lines only. Then delete the block from `# werk:start` to `# werk:end` in an editor. If there is no end line, delete the start line and the path lines below it. `ws new --adopt` refuses while `# werk:start` is in `.gitignore`. Run it again.
- The adopt finished with a bad value. Doctor prints `[stops work]` and names the key, as in `"run_folders" in _meta/workspace.json must be true or false`. Do not delete `_meta/workspace.json`. Set the value as its Fix part says, then run `ws doctor` again.
- Doctor has no `[stops work]` line and the block is whole. The adopt finished. Nothing is wrong.

## The guard says no

### `WERK-GUARD: this run has passed`

```text
WERK-GUARD: this run has passed. Why: a passed stage is locked. Next: <the ws check command for the stage and the run, with --reopen and the owner's words>
```

Why: A pass locks the run folder after its check. The guard refuses the edits it sees there. It reads commands on a best-effort basis, so a write it cannot see gets through. See the limits on [Guard refusals](rules/guard-refusals.md#limits).

What to do: Only you reopen a passed run. In your own terminal, run `ws check <stage> <run> --reopen "<your words>"`. Then make the correction and pass the check again. See [ws check](commands/check.md) and [Only ws check writes a verdict](rules/only-ws-check-writes-a-verdict.md).

### `WERK-GUARD: <name>/ is protected`

```text
WERK-GUARD: <name>/ is protected. Why: it is on the protected list of this workspace. Next: write somewhere else, or ask the owner to change _meta/workspace.json
```

Why: The video kit protects `footage` and the photo kit protects `originals`, so no agent changes your source files. A link is protected where it points. A write to a path through the link is refused. So is a recursive `rm` of any folder that holds the link's target, also outside the workspace.

What to do: Write the new file in another folder of the workspace. The `protected` list in `_meta/workspace.json` is yours to change. The guard watches only Claude Code's calls, so a command you type yourself in a terminal is not refused. See [Guard refusals](rules/guard-refusals.md).

### `WERK-GUARD` refuses `git push --force` and `--no-verify`

```text
WERK-GUARD: git push --force is refused. Why: a pushed branch is shared history. Next: git pull --rebase, then git push
WERK-GUARD: --no-verify is refused. Why: the hooks are the project's own checks. Next: fix what the hook reports, then run the command again without --no-verify
```

Why: The software kit adds these rules. These count as a forced push: `--force`, `--force-with-lease`, and a word that starts with `+`, such as `git push origin +main`. A remote whose name starts with `+` counts too. `git commit -n` is refused like `--no-verify`. The guard reads an unquoted word as an option, so `git commit -m --no-verify` is refused too.

What to do: After a forced push, run `git pull --rebase`, then `git push`. After a hook failure, fix what the hook reports and run the command again without the flag. Quote a message that starts with dashes, as in `git commit -m "--no-verify"`. See [The software kit](kits/software.md).

## Checks that fail

### A photo check says an original changed since ingest

```text
<file> changed since ingest (sha256 differs)
```

Why: The photo kit keeps the sha256 of each original in the manifest of `02_ingest`. `ws check 02_ingest` and `ws check 05_export` read the originals again. Its bytes changed, so a thumbnail or an export could show another picture. `thumbs.py` refuses for the same reason.

What to do: If the change was a mistake, put the original back from your own copy. Werk keeps no copy. Then run `ws check 02_ingest <run>`, and after it `ws check 05_export <run>`. A stage that passed is locked and the check refuses it, so first run `ws check <stage> <run> --reopen "<your words>"` for that stage. If the new file is the one you want, reopen `02_ingest` if it passed, run `python3 -I _tools/ingest.py <run>` and pass `02_ingest` again. Then reopen `05_export` if it passed, run `python3 -I _tools/export.py <run>` and pass `05_export`. See [The photo kit](kits/photo.md).

### A photo export was made from another file

```text
export v<n>: <id> was made from another <file>: run export.py again
```

Why: Each export record names the sha256 of the file the picture was made from. The check compares it with that file now. The file changed after the export, so the export no longer matches it.

What to do: Run `python3 -I _tools/export.py <run>`. It writes the next version and never writes over an old one. Then run `ws check 05_export <run>`. If the stage had passed, reopen it first with `--reopen`. If the file is an original, follow the entry above first. See [The photo kit](kits/photo.md).

### `05_ship` needs a person because gh is missing

```text
<stage> needs a person. Why: gh is missing: open <url> and decide. Next: <the ws check command with --pass and your words>
```

Why: The software kit's `05_ship` check reads the pull request through `gh`. Without `gh` on the path it cannot, so a person decides. No verdict is written, and the command exits 2.

What to do: Push the branch and open the pull request yourself. Post on it the review comment that Claude shows you. Give Claude the link, which goes in `ship.md`. Then type `/werk:review` and say your verdict in your own words. See [/werk:review](skills/review.md) and [The software kit](kits/software.md).

### `ws brief` says a later stage has work and an earlier one has no pass

```text
order: <stage>/<run> has work, <stage> has no pass
```

Why: Werk does not force stage order. When an earlier stage fails or is reopened, a later stage keeps its pass. The brief names the gap in one line. The later pass stays until someone reopens it.

What to do: Pass the earlier stage again. If its change affects the later work, reopen the later stage with `ws check <stage> <run> --reopen "<your words>"`, fix it and pass it again. See [ws brief](commands/brief.md) and [ws check](commands/check.md).

## Browser and screenshots

### The design kit finds no browser

```text
No browser found. Why: <why>. Next: install one with /werk:tools, or save the screenshot yourself as <screenshot>-pasted.png
```

Why: `_tools/shot.py` looks for Chrome, Chromium or Edge. It tries `WERK_BROWSER` first, then names on the path, then the macOS apps and Windows installs. It found none. The Why part says which case it was, such as `WERK_BROWSER` set and empty, which turns the browser off.

What to do: Save the screenshot yourself, as a file at the path in the Next part. The stage then ends with a partial verdict. Or install a browser with `/werk:tools` and run the script again. See [The design kit](kits/design.md).

### A page under 500 pixels wide cannot be shot

```text
This page cannot be shot at <width> wide. Why: its server forbids frames (<header>), and the browser lays a page out no narrower than <pixels>. Next: save the screenshot yourself as <screenshot>-pasted.png
```

Why: A browser lays a page out no narrower than 500 pixels. So `shot.py` shoots a narrower page inside a frame. A server that sends `X-Frame-Options` or a `frame-ancestors` policy refuses to be framed. A server that redirects gets its own message, which names the address it leads to.

What to do: Save the screenshot yourself at the path in the Next part. The stage then ends with a partial verdict. After a redirect, shoot the address the message names. See [The design kit](kits/design.md).

## Doctor findings

### A `_tools` script differs from the plugin's copy

```text
_tools/<script> differs from the plugin's copy
```

Why: Doctor prints this after the tag `[weakens it]`, then a Fix part. Werk never writes into your files, so a plugin update leaves the old copy of a script in `_tools/`. A copy that you changed shows the same finding. For a script of the kit the tag is `[not enabled]`, and the line is only information.

What to do: Run the commands in the Fix part. They move your copy to `<script>.old` and copy the plugin's file in. `mv -n` and `cp -n` never replace a file, so your old copy stays. See [Doctor findings](rules/doctor-findings.md).

### Doctor says the guard did not answer

```text
[weakens it] The guard did not answer: a write of <path> was not refused. Fix: /plugin install werk, then restart Claude Code
```

Why: Doctor sends the guard a write that it must refuse, and no refusal came back. The plugin may be missing, or `python3` may not be on the path of the hook. Then a second finding says `python3` is missing. Until the guard answers, it refuses nothing.

What to do: Type `/plugin install werk` in Claude Code and restart Claude Code. Run `ws doctor` again. If `python3` is missing, install Python 3.9 or newer first. See [ws guard](commands/guard.md).

### Doctor says no Werk block is loaded

```text
[weakens it] Claude Code loads no Werk block: <what>. Fix: <the command that adds the block>
```

Why: A workspace in a code repository lives in `werk/`. Claude Code reads its rules through a block in the repository's `CLAUDE.md` or `AGENTS.md`, between `<!-- werk:start -->` and `<!-- werk:end -->`. The block or the file is gone. Claude then never reads `werk/AGENTS.md`.

What to do: Run the command in the Fix part. It appends the block and replaces nothing. Claude Code reads the file when a session starts, so start a new session after it. See [Doctor findings](rules/doctor-findings.md).

## Install and start

### Python 3 is missing at session start

```text
Werk: Python 3 is missing. Run /werk:tools.
```

Why: At session start, a hook looks for a workspace and runs `ws brief`. `ws` needs `python3`. The hook found none on the path, so it prints this line and does nothing else. Until Python is back, the guard refuses nothing.

What to do: Type `/werk:tools`. It names the install line for your system and asks before it runs it. Or install Python 3.9 or newer yourself (`winget install Python.Python.3` on Windows) and start a new session. See [/werk:tools](skills/tools.md).

## Limits

- The page lists what `ws`, the guard and the kit scripts print. It does not list the messages of Claude Code itself.
- A name in angle brackets stands for the name in your own folder, stage or run.
- A message of another program, such as `git`, `gh` or `ffmpeg`, belongs to that program.
- Not every failure is here. Run `ws doctor`, and read the way out in [Doctor findings](rules/doctor-findings.md).
