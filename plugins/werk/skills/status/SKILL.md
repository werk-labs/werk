---
name: status
description: "Use when the person asks where the work stands, what needs them, or what to do next in this workspace."
---
# /werk:status

When naming a Werk skill to the person, use `$werk:<name>` in Codex, `/<name>` in Antigravity, or `/werk:<name>` in Claude Code and Grok Build.

Show where the work stands. Put what needs the person first.

## Steps

1. Run `ws brief` from inside the workspace. It rewrites NOW.md and prints the status.
   If its first line starts with `workspace.json is unreadable:`, such as `workspace.json is unreadable: _meta/workspace.json is not valid JSON (line 1)`, show that line, stop and offer /werk:doctor.
2. Show the "Needs you" section first, as it is. If it says "Nothing.", say so.
3. Then show the open runs and the "Next" line, shortly.
4. For each item in "Needs you", say in one line what the person can do. A "review" line, which may end in `: open <artifact>`, means no verdict exists yet: point to /werk:review, which names what to open and records the person's own words with `ws check <stage> <run>`. `--skip` is the person's choice too, run in their own terminal. Run a verdict only when the person says so. A "fix" line means: the check failed, so the stage's output needs work.
5. `--reopen` applies only to a stage that already passed. Offer it only then.

## Reads

- The output of `ws brief`.

## Produces

- A short status with "Needs you" first. NOW.md is rewritten by the program.

## Done when

- The person has seen what needs them and knows the next step.

## Stop and ask when

- The first line of the brief says workspace.json is unreadable.
- No workspace is found. Point to /werk:new.
- A verdict is needed. Only the person decides it; never choose pass or fail for them.
