---
title: Only ws check writes a verdict
---

Rule 2 of every workspace: only `ws check` writes a verdict, and an agent never writes a `check.md` itself.

## Example

An agent tries to write a verdict file outside any run folder. Your agent harness sends the call to the guard:

```sh
printf '%s\n' '{"tool_name": "Write", "tool_input": {"file_path": "stages/check.md", "content": "pass"}}' | ws guard
```

The path names no stage and no run, so the Next part leaves both to fill in. The guard answers with one line of JSON that denies the call:

```text
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "WERK-GUARD: only ws check writes check.md. Why: a verdict comes from a check. Next: ws check <stage> <run>"}}
```

## Why

Every `AGENTS.md` carries the rule as its second hard rule:

> 2. Only `ws check` writes a verdict; never write a `check.md` yourself.

A verdict is the file `check.md` in a run folder. Its first line is `pass` or `fail: <why>`. [ws check](../commands/check.md) runs the check scripts of the stage and writes it. It locks `check.md` read-only and stores its SHA-256 digest in a per-run file under `_meta/verdicts/` (legacy `_meta/verdicts.json` files are still read). A verdict that an agent typed would prove nothing.

## What you see

The guard refuses any write to a file named `check.md` under `stages/`. Claude sees one line. The Next part names the stage and the run when the path does:

```text
WERK-GUARD: only ws check writes check.md. Why: a verdict comes from a check. Next: ws check <stage> <run>
```

A write into a run that has passed is refused too, with another line. [Guard refusals](guard-refusals.md) lists it.

## The way out

Run the check. It writes the verdict. For a stage with no check script, record your own words:

```sh
ws check 01_gather first-draft
ws check 01_gather first-draft --pass "Notes read and fine"
```

## Limits

- The guard reads Write, Edit and plain shell commands, and it cannot see everything. A program that writes the file in another way is not seen. [Guard refusals](guard-refusals.md) lists its limits.
- The owner's words are trusted from the agent. They are not verified.
- `ws doctor` and later `ws check` runs report a verdict that fails digest checks or has a bad first line. [Doctor findings](doctor-findings.md) shows both lines.
