---
title: Doctor findings
---

Every finding of `ws doctor` has a tag, a meaning and one fix. This page lists them all.

## Example

Record where the next session starts, then run the check. A workspace with nothing to report prints `Healthy.` and the count:

```sh
ws journal --next "Start with the draft"
ws doctor
```

```text
Healthy.
0 stop work, 0 weaken it, 0 not enabled
```

With findings, one line per finding comes before the count. The tags and lines are below.

## Why

`ws doctor` is read-only. It looks at the workspace and at the plugin, and it names one fix for each problem. The page [ws doctor](../commands/doctor.md) lists its flags and exit codes.

The tag says how much the finding matters:

- `[stops work]`: the workspace cannot do its work until you fix it. The exit code is 1.
- `[weakens it]`: work goes on with less help. The exit code stays 0.
- `[not enabled]`: a part of Werk is not in use yet. It needs no action.

## What you see

A finding is one line: the tag, the text and, for most, `Fix:` and one fix. A name in angle brackets stands for the name of your file, stage or run. Each line below is printed in that form.

### Stops work

```text
[stops work] "<key>" in _meta/workspace.json must be <value>. Fix: set "<key>" in _meta/workspace.json to <value>
```

A key of the workspace file holds a wrong value. A file that is empty, not JSON or unreadable has its own first part. Its Fix writes the whole file again.

```text
[stops work] No stage: stages/ holds no NN_name folder. Fix: ws make stage <name>
```

The workspace has no stage folder.

```text
[stops work] Stage <stage> has no CONTEXT.md. Fix: write <file> with the headings <headings>
```

A stage has no contract. The Fix names the four headings it needs.

```text
[stops work] <file> has no <heading> heading. Fix: add the line <heading> to <file>
```

A contract lacks one of `## Inputs`, `## Process`, `## Outputs` or `## Check`.

```text
[stops work] No entry file: the workspace has neither AGENTS.md nor CLAUDE.md. Fix: write AGENTS.md in the workspace, saying what it is for and to read CONTEXT.md
```

The agent has nothing to read first.

```text
[stops work] Broken link in <file>: <target>. Fix: point <target> in <file> at a file that exists, or remove it
```

A link in a file of the workspace names a file that is not there. One line per broken link.

```text
[stops work] The verdict of <stage> <run> has a first line that is neither "pass" nor "fail: <why>". Fix: <the ws check command with --pass and your words>
```

A `check.md` was not written by `ws check`. Record the verdict again. The Fix also offers `--fail`.

```text
[stops work] The verdict of <stage> <run> does not match its recorded digest. Fix: <the ws check command with --pass and your words>
```

A `check.md` was changed or forged outside `ws check`. Record the verdict again. The Fix also offers `--fail`.

```text
[stops work] <digest file> is not usable (<error>). Fix: remove <digest file> and record each verdict again with ws check
```

The digest file (`_meta/verdicts.json` or a per-run file under `_meta/verdicts/`) cannot be read, holds bad JSON, or contains invalid entries. Remove only that file and record its verdicts again.

```text
[stops work] "run_word" is <value>. Why: <why>. Fix: fix kits/<kit>/kit.json
```

The kit file of the plugin is not usable. This is a fault in the plugin, not in your workspace. It is one example of several such lines, and each has its own first part and Why part.

```text
[stops work] kits/<kit>/kit.json cannot be read (<error>). Fix: update the werk plugin, then run ws doctor
```

The kit file cannot be opened.

```text
[stops work] The <name> check failed: <type>: <error>. Fix: ws doctor, after you repair <path>
```

A check of doctor met an error it did not expect, such as a file it cannot read. Repair the file it names and run it again.

### Weakens it

```text
[weakens it] The link check did not answer within <n> seconds. Fix: <the command that runs the link check>
```

The link check took more than 10 seconds. Run the command in the Fix part yourself.

```text
[weakens it] The link check failed with exit <n>. Fix: <the command that runs the link check>
```

The link check ended with an error and no list of broken links. Run it yourself to read its output.

```text
[weakens it] _shared/preferences.md has <n> lines, past <n>, so the brief grows long. Fix: cut _shared/preferences.md to <n> lines or fewer
```

The preferences file is longer than 40 lines.

```text
[weakens it] <stage>/<run> has files and no verdict while <stage> has files. Fix: <the ws check command with --pass and your words>
```

A later stage has work while an earlier stage has none checked. Stage order is not enforced, so this only warns.

```text
[weakens it] _tools/<script> is missing. Fix: <the mkdir and cp commands>
```

A script copy is gone. The Fix copies it in again, and never over a file.

```text
[weakens it] No CONTEXT.md at the workspace root, so the agent has no map of the stages. Fix: write CONTEXT.md in the workspace, listing each stage and its job
```

The process map is missing.

```text
[weakens it] The guard did not answer: a write of <path> was not refused. Fix: /plugin install werk, then restart Claude Code
```

Doctor sends the guard a write that it must refuse, and it did not.

```text
[weakens it] <file> is a loose file outside any run folder. Fix: move <file> into stages/<stage>/output/<run>/
```

A file lies in an output folder, outside any run folder. A verdict needs a run folder.

```text
[weakens it] python3 is <version>, older than 3.9. Fix: install Python 3.9 or later as python3
```

The Python on the path is too old for `ws`.

```text
[weakens it] Claude Code loads no Werk block: <what>. Fix: <the command that adds the block>
```

The workspace sits in a repository whose instruction file lacks the Werk block, so Claude Code never reads the rules.

```text
[weakens it] The workspace was created with Werk <version>; the plugin is <version>. Fix: apply the section for your version in UPGRADE.md
```

The plugin has a newer major version than the workspace.

```text
[weakens it] Kit <kit> is not installed in this plugin. Fix: update the werk plugin, then run ws doctor
```

The workspace names a kit that this plugin does not have.

```text
[weakens it] <tool> is missing: <reason>. Fix: <install line>
```

A tool that the kit requires is not found. The Fix is the install line for your system, or a command that proves it is there.

A script that every workspace copies, such as `links.py`, has three more findings. Each has the tag `[weakens it]` and its own text. The Fix of each is the same repair: it moves your copy aside, then copies the plugin's file in.

- `_tools/<script> is a link`: your copy is a link, not a file. Fix: `mv -n <copy> <copy>.old && cp -n <plugin copy> <copy>`.
- `_tools/<script> is not a file`: your copy is a folder or another kind of entry. Fix: `mv -n <copy> <copy>.old && cp -n <plugin copy> <copy>`.
- `_tools/<script> differs from the plugin's copy`: your copy was changed. Fix: `mv -n <copy> <copy>.old && cp -n <plugin copy> <copy>`.

In the Fix, `<copy>` is the full path of your script. `<plugin copy>` is the full path of the plugin's file. `<copy>.old` is the backup name. When that name is taken, the Fix uses `.old-2`, then `.old-3`.

`mv -n` and `cp -n` never replace a file, not even one that appears after doctor printed the Fix.

### Not enabled

```text
[not enabled] No _shared/preferences.md: with it, each session starts with your standing preferences
```

The file is optional.

```text
[not enabled] Run folders are off: with them, each piece of work gets its own folder and its own verdicts
```

The workspace file sets `run_folders` to false.

```text
[not enabled] <tool> is missing: <reason>. Install with: <install line>
```

An optional tool of the kit is not found. A feature of the kit is off until it is installed.

```text
[not enabled] No journal yet: ws journal records each session and where the next one starts
```

No session has ended in this workspace yet. It goes away after the first.

```text
[not enabled] No _shared/werk.md: it tells the agent how stages, runs and checks work
```

The file that explains Werk to the agent is missing.

A script of the kit has one finding under this tag:

- `_tools/<script> differs from the plugin's copy`: your copy of a kit script was changed. Fix: `mv -n <copy> <copy>.old && cp -n <plugin copy> <copy>`.

A changed copy still runs, so the line is information only. A kit script that is a link, not a file or missing is a `[weakens it]` finding.

The lines with `<tool> is missing` come from the kit's tool list. [The kit pages](../kits/software.md) show each tool as required or optional.

## The way out

1. Read the Fix part of each `[stops work]` line, and do it.
2. Run `ws doctor` again.
3. Do the same for `[weakens it]` lines when you can.

A line with no Fix part needs no action.

## Limits

- It reports. It carries out no fix, and the agent does so only when you say so.
- It runs the plugin's own copy of the link check, and not the copy in the workspace.
- It does not run any check script of a stage.
- A check of its own that fails is reported as a finding, never as a crash.
