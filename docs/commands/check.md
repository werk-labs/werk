---
title: ws check
---

`ws check` runs the check of a stage for a run and writes the verdict. It is the only command that writes one.

## Example

The stage's work goes in the run folder. Here one `printf` line writes a file named `notes.md`. You pass the stage in your own words. Later you find a fault and reopen it:

```sh
ws make run first-draft
printf 'Notes\n' > stages/01_gather/output/first-draft/notes.md
ws check 01_gather first-draft --pass "Notes read and fine"
ws check 01_gather first-draft --reopen "The last week is missing"
```

The pass prints nothing. The reopen prints one line:

```text
Reopened 01_gather of first-draft. Next: make the correction and pass the check again; then offer /werk:learn in one line so the lesson is kept.
```

## Usage

```text
ws check [-h] [--pass WORDS | --fail WORDS | --skip WORDS | --reopen WORDS] stage [run]
```

`-h` or `--help` prints this usage and exits.

`stage` is a stage folder or its two-digit number. `run` is a run name. Without it, the run named like the git branch is used, else the only unfinished run.

## What it reads and writes

With no flag, `ws check` runs the stage's check scripts. They are the kit's script, or `_tools/checks/<stage>/kit.py` in its place, then every other `.py` in that folder in name order. Each runs as `python3 -I <script> <workspace> <run folder>`. A script exits with one of these codes:

- `0`: pass.
- `1`: fail. The reason is the last non-blank line the script printed on standard output. If it printed none, the reason is `<script> printed no reason`.
- `3`: pass, with the reason noted as partial on the second line of the verdict. The reason follows the same rule as for `1`.
- `4`: a person decides. The reason follows the same rule as for `1`.
- Any other code, or a script that cannot start: fail with `check script crashed`.

All scripts run, and what they print goes to your terminal. The first failure gives the reason. If no script fails and one or more exit `4`, no verdict is written. The command exits `2`. It prints `<stage> needs a person` with the reason of the first script that exited `4`. It also prints the command that records the owner's words. If a script fails and another exits `4`, the verdict is the fail.

With `--pass`, `--fail` or `--skip` no script runs, and the owner's words are the check. A skip is a pass that says `skipped by the owner`. A stage with no script is a person check.

`--pass`, `--skip` and `--reopen` are the owner's. They are refused without a terminal and in a shell that an agent runs. To let an agent use them, set `owner_proxy` in `_meta/workspace.json` to its name, such as `"claude"`. The verdict then holds that name, never `owner`. The software stage `05_ship` takes no proxy: run it in your own terminal.

The verdict goes in `check.md` beside the output. Line one is `pass` or `fail: <why>`. Line two says who or what checked, the date and, for a person, their words:

```text
pass
script: notes-exist | 2026-12-15
```

```text
pass
owner | 2026-12-15 | "Notes read and fine"
```

```text
pass
skipped by the owner | 2026-12-15 | "Not needed this week"
```

```text
fail: notes-exist: not written yet
script: notes-exist | 2026-12-15
```

A script that exits `3` gives a pass with the reason noted as partial:

```text
pass
script: partial-one | 2026-12-15 | partial: partial-one: two screenshots were pasted
```

A pass locks the run folder. The guard refuses edits in it. `ws check` writes `check.md` read-only and stores its SHA-256 digest in `_meta/verdicts/`, one file per run. The older `_meta/verdicts.json` is still read. If a verdict is changed outside `ws check`, `ws doctor` and later `ws check` runs stop with a finding. `--reopen WORDS` turns the pass into `fail: reopened` with the owner's words and unlocks the folder. The reopen prints one line that points to `/werk:learn`, so the lesson is kept. A written verdict rebuilds `NOW.md` under the workspace lock.

## Exit codes

- `0`: the verdict is a pass, or a reopen was written.
- `1`: the verdict is a fail. Or an unexpected file error stopped the command: `ws <name> could not finish`.
- `2`: a refusal. No verdict was written. This covers a stage that waits for a person and a run outside a workspace. It covers a command line `ws` cannot read too.
- A failure to read the checks or to write the verdict is also a refusal. It exits `2`, not `1`.

## Messages

Each line below is a refusal. A script's reason is its last non-blank stdout line, or `<script> printed no reason`.

```text
Nothing to check. Why: <folder> holds no work. Next: put the stage's work in <folder>
```

Put the stage's output in the run folder first.

```text
No check script for <stage>. Why: a person decides this stage. Next: <the ws check command with --pass and your words>
```

Look at the work, then record your words with `ws check <stage> <run> --pass "<the owner's words>"`, or with `--fail`.

```text
<stage> needs a person. Why: <the script's reason>. Next: <the ws check command with --pass and your words>
```

The script asks you to look. The Why part is its reason. Record your words with `--pass` or `--fail`, as above.

```text
This stage has passed. Why: a passed stage is locked. Next: <the ws check command with --reopen and your words>
```

Reopen it with `ws check <stage> <run> --reopen "<the owner's words>"`, then fix the work.

The software stage `05_ship` answers otherwise. On its pass, `ws check` reads the reviews again and writes nothing. It exits `0` when the commit may land now, else `2` with one of these:

```text
Nothing may land now. Why: <the script's reason>. Next: <the ws check command with --reopen and your words>
```

A review, the pull request or the branch changed after the pass. Reopen the stage, or decide yourself.

```text
Only the owner lands this. Why: "merge" in _meta/workspace.json is "owner". Next: the owner runs this in their own terminal, then lands it: <the ws check command>
```

An agent asked, and `merge` leaves the landing to you.

```text
Nothing to reopen. Why: <stage> has no pass for this run. Next: ws check <stage> <run>
```

The stage is not passed. Run the check.

```text
No words given. Why: --<flag> needs the owner's words. Next: <the ws check command with the flag and your words>
```

Give the words after the flag.

```text
Only the owner may --<flag>. Why: <why>. Next: the owner runs this in their own terminal: <the ws check command with the flag and your words>
```

There is no terminal, or an agent runs the shell. Run the command yourself.

```text
Could not write the verdict. Why: <path>: <error>. Next: ls -la <folder>
```

A file error. Check that the run folder is writable.

```text
Could not read the checks. Why: <path>: <error>. Next: ls -la <folder>
```

A file error. Check the checks folder of the stage.

```text
Could not lock the workspace. Why: <error>. Next: <the same command again>
```

The system gave no lock. A second command waits for the lock, so this is not ordinary contention. The Why part says what went wrong. The check scripts have already run, and a retry runs them again. No verdict was written. Run the same command again once the cause is gone.

```text
No stage named <name>. Why: stages here: <stages>. Next: ws make stage <name>
```

Use a stage from the list.

```text
No run named <name>. Why: runs here: <runs>. Next: ws make run <name>
```

Use a run from the list, or make it.

```text
No run chosen. Why: there is no unfinished run. Next: ws make run <slug>
```

Name the run, or make one.

```text
No run chosen. Why: <n> unfinished runs: <runs>. Next: ws check <stage> <run>
```

Name the run.

```text
workspace.json is not usable. Why: <problem>. Next: ws doctor
```

The file holds a wrong value. `ws doctor` names it.

```text
No workspace here. Why: no _meta/workspace.json at or above <folder>. Next: /werk:new
```

You ran the command outside a workspace. Change into a workspace, or run `/werk:new` to build one.

```text
ws could not read the command. Why: <what the parser said>. Next: ws help
```

Check what you typed against the usage line above. `ws help` lists every command.

```text
ws <name> could not finish. Why: <error>. Next: ws doctor
```

A file could not be read or written. The Why part names the error. Run `ws doctor` to see what is wrong.

## Limits

- It runs the check scripts a workspace holds, so run it only in a workspace you trust.
- The owner's words are trusted from the agent. They are not verified.
- It runs only when asked. No hook runs a check, and stage order is not enforced.
- It does not fix a failed stage. It records the verdict.
