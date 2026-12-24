---
title: /werk:review
---

`/werk:review` hands one artifact to you and records your verdict in your own words. A gate stays open until you speak.

## Example

Type this in a Claude Code session inside the workspace:

```sh
/werk:review
```

Claude names what to open, then waits. You say pass or fail and why. It records your words as the verdict.

## What it does

1. Finds the stage and the run. Three signals start it. A stage has no check script, so a person decides it. Or `ws check <stage> <run>` answers that a stage needs a person. Or `ws brief` shows a line `review <stage>/<run>`.
2. Reads the kit name from `_meta/workspace.json`, and the kit's `review_artifact` from its `kit.json`.
3. Names the one artifact to open, with its link or path. A kit that names none gets the stage's output file in the run folder.
4. Stops and waits. It asks what you decide, pass or fail, and why. It never invents your words and never decides for you.
5. Records your words, copied as you said them: `ws check <stage> <run> --pass '<words>'` or `ws check <stage> <run> --fail '<words>'`. A single quote in your words is written `'\''`. A pass is yours to run in your own terminal, unless `owner_proxy` names the agent: see [ws check](../commands/check.md).
6. Shows the verdict. After a fail it says what the stage's output needs and runs `ws brief` to show it. It merges a pull request only when `merge` is `agent-after-green` and every check is green. Else you do that.

The artifact and its stage come from the kit:

- software: stage `05_ship`, the pull request
- design: stage `03_pick`, the side-by-side sheet, sheet.html in the 03_pick run folder
- photo: stage `03_cull`, the contact sheet, sheet.html in the 03_cull run folder
- video: stage `03_storyboard`, the contact sheet, sheet.html in the 03_storyboard run folder
- blank: no stage is named, so Claude names the output file of the stage you pick

In the software kit a reviewer agent writes the one review comment for a pull request. It reads the saved diff, the spec and the plan, and it cannot edit files. The kit's `05_ship` contract says how the comment reaches the pull request. The `05_ship` check can pass by itself. That happens when `gh` finds a pull request for this branch, still open, with a review comment that names the exact commit and base and ends with `Risky: none`. The script then records the pass and the run locks. When `gh` cannot read it, the verdict is yours.

## What it writes

- One verdict file, `check.md`, written by `ws check` with your words in it:

```text
pass
owner | 2026-12-15 | "Notes read and fine"
```

When no check script exists for the stage, `ws check` refuses to guess and says a person decides:

```text
No check script for <stage>. Why: a person decides this stage. Next: <the ws check command with --pass and your words>
```

The page [ws check](../commands/check.md) lists the verdict forms and every message.

## When it stops and asks

- You give no words, or only say "ok". Claude asks for one sentence. Without words the gate stays open.
- The kit or the artifact cannot be found. Claude asks which file to open.
- `ws check` refuses and its Next line does not fix it.

## Limits

- It opens nothing for you. You open the artifact yourself.
- Your words are trusted, not verified. `ws check` writes them as you gave them.
- It records one verdict for one stage and one run.
- A pass locks the run folder. A reopen is a separate step, on the page [ws check](../commands/check.md).
