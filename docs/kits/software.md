---
title: The software kit
---

The software kit takes each change to your code from a spec to a pull request.

## Example

Open your git repository in a terminal:

```sh
cd my-project
```

Start your coding agent (Claude Code, Codex, Antigravity or Grok Build) there and run the `new` skill (`/werk:new` in Claude Code or Grok Build, `$werk:new` in Codex, `/new` in Antigravity):

```sh
/werk:new
```

Or paste this starter prompt into any supported harness:

```text
Set up Werk here using the software kit. Ask for my test and lint commands, then guide me through my first feature from spec to pull request.
```

Your agent picks this kit automatically in a code repository. The workspace goes in `werk/` and is committed with the code.

Your agent asks two questions of its own:

- Which commands check this project? Name each one as you type it, such as the test command and the lint command.
- Should the default branch be protected on GitHub, so every change needs a pull request?

Your answer to the first fills the table of commands in `_shared/checks.md`. A yes to the second asks `gh` to protect the default branch. That happens once, and only when a GitHub remote exists.

The build is `ws new`. In a repository it also adds a marked block to `.gitignore` and to the instruction files. For two checks named test and lint it wrote these files:

```text
.gitignore
AGENTS.md
CLAUDE.md
werk/AGENTS.md
werk/CONTEXT.md
werk/NOW.md
werk/_meta/workspace.json
werk/_shared/checks.md
werk/_shared/lanes.md
werk/_shared/preferences.md
werk/_shared/review.md
werk/_shared/setup-answers.md
werk/_shared/werk.md
werk/_tools/index.py
werk/_tools/links.py
werk/stages/01_spec/CONTEXT.md
werk/stages/02_plan/CONTEXT.md
werk/stages/03_build/CONTEXT.md
werk/stages/04_verify/CONTEXT.md
werk/stages/05_ship/CONTEXT.md
Next: ws doctor
```

## Stages

The five stages are fixed. A plan that drops or renames one is refused. A check script exits 0 (pass), 1 (fail), 3 (partial pass) or 4 (a person decides). A small change uses the small lane and leaves no run folder.

- `01_spec`: Write what the change does and how to tell it is done, as numbered acceptance criteria. The check reads the acceptance criteria of `spec.md`, each written `- AC<n>: <text>`, with every number once. (check: script)
- `02_plan`: Break the spec into ordered steps, each naming the files it touches. The check wants each numbered step under `## Steps` in `plan.md` to name a file in backticks. (check: script)
- `03_build`: Carry out the plan step by step on the feature branch, with a commit after each step. The check runs every command of `_shared/checks.md` in the session root. Each must exit 0. (check: script)
- `04_verify`: Run the project's checks and give evidence for every acceptance criterion. The check wants a line of evidence under `## Evidence` in `verify.md` for every criterion of the spec. (check: script)
- `05_ship`: Open the pull request with the checks table and the review comment. The check reads the pull request named in `ship.md` through `gh`. It must be this branch's and still open. A review comment posted by your `gh` account must name the exact commit, the base branch and the merge base it was read against, and end with `Risky: none`. A workspace that lands without pull requests names the commit in `ship.md`, with the review below it. `ship.md` holds one link or one commit. Run the check again right before it lands: it reads the reviews again. When `gh` cannot read it, or on any other host, a person decides. (check: script)

## Hard rules

Two rules join the three that every workspace has. They are rules 4 and 5 of the workspace's `AGENTS.md`:

```text
Every change goes through a short branch and a review; only the reviewed commit lands on the default branch, by pull request unless the owner said otherwise.
Name the lane, small or full, in one line before you start; a small change skips the stages: [_shared/lanes.md](_shared/lanes.md).
```

The three others are [Nothing is deleted](../rules/nothing-is-deleted.md), [Only ws check writes a verdict](../rules/only-ws-check-writes-a-verdict.md) and [The real source beats notes](../rules/the-real-source-beats-notes.md). The kit also adds three guard rules, which refuse `git push --force`, `--no-verify` and `git commit -n`. [Guard refusals](../rules/guard-refusals.md) lists them.

## Tools

- `git` (required): branches, commits and pull requests. macOS `brew install git`, Linux `sudo apt install git`, Windows `winget install Git.Git`.
- `python3` (required): the Werk program runs on it. macOS `brew install python`, Linux `sudo apt install python3`, Windows `winget install Python.Python.3`.
- `gh` (optional): 05_ship reads the pull request; without it a person checks. macOS `brew install gh`, Linux `sudo apt install gh`, Windows `winget install GitHub.cli`.

## Files it adds

- `_shared/checks.md`: the commands of your project, one row each. The build check runs them.
- `_shared/lanes.md`: the small lane and the full lane, and how to switch.
- `_shared/review.md`: how the review comment on the pull request is made.
- `_review/`: the diff and the comment of the review. They are short-lived. Git ignores this folder.

The kit ships no script for the `_tools` folder and protects no folder.

## Limits

- It needs a git repository. Without one, `/werk:new` offers `git init` after your yes, or the blank kit.
- `ws` itself never opens a network connection.
- The kit's `05_ship` check script runs `gh`, so that one check uses the network. Without `gh`, when `gh` cannot read the pull request, or on any host but GitHub, the stage is a check for a person.
- `merge` in `_meta/workspace.json` says who merges. `owner` is the default. With `agent-after-green` your agent merges the reviewed commit once every check is green.
- In the software kit, `_shared/checks.md` is code too: the build check runs every command in it with `sh` and the person's rights, in both lanes the agent runs them too, and they may use the network. Read a change to that table like code.
