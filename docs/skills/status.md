---
title: /werk:status
---

`/werk:status` shows where the work stands and puts what needs you first.

## Example

Type this in a Claude Code session inside the workspace:

```sh
/werk:status
```

Claude runs `ws brief` and shows the Needs you section as it is. Here a run waits for your review:

```text
## Needs you
review 01_collect/first-draft

## Runs
first-draft: 01_collect | passed 0 of 2

## Next
Nothing recorded.
```

## What it does

1. Runs `ws brief` from inside the workspace. It rewrites `NOW.md` and prints the status.
2. Shows the Needs you section first, as it is. If it says `Nothing.`, Claude says so.
3. Shows the open runs and the Next line, shortly.
4. Says in one line what you can do about each Needs you item:
   - A `review` line means no verdict exists yet. Claude points to [/werk:review](review.md). That skill names what to open and records your own words as the verdict.
   - A `fix` line means the check failed, so the stage's output needs work.
   - `--skip` is your choice too. To skip, you run `ws check <stage> <run> --skip "<the owner's words>"` in your own terminal.

   Claude runs a verdict only when you say so. A bare `ws check <stage> <run>` runs the stage's scripts, or says that a person decides.
5. Offers `--reopen` only for a stage that already passed.

The four forms of a Needs you line are on the page [ws brief](../commands/brief.md).

## What it writes

- A short status with Needs you first.
- `NOW.md` is rewritten by the program, not by Claude.

## When it stops and asks

- The first line of the brief says `workspace.json` is unreadable. Claude shows it, stops and offers [/werk:doctor](doctor.md):

```text
workspace.json is unreadable: _meta/workspace.json is not valid JSON (line 1)
```

- No workspace is found. Claude points to [/werk:new](new.md).
- A verdict is needed. Only you decide it, so Claude never chooses pass or fail for you.

## Limits

- It reports. It writes no verdict and changes no stage.
- The status stops at the length `ws brief` allows. A long list ends with a line such as `and 3 more`.
- It shows the state at the moment `ws brief` runs. Ask again after a change.
