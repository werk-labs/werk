---
name: review
description: "Use when a stage needs a person to decide: a stage with a person check, a ws check answer that a stage needs a person, or a review line in the brief."
---
# /werk:review

When naming a Werk skill to the person, use `$werk:<name>` in Codex, `/<name>` in Antigravity, or `/werk:<name>` in Claude Code and Grok Build.

Hand one artifact to the person and record their verdict in their own words. A gate stays open until they speak.

## Steps

1. Find the stage and the run. Three signals start this skill: a stage with no check script (a person decides it), the answer of `ws check <stage> <run>` that a stage needs a person (its Why line says why), or a line `review <stage>/<run>` in `ws brief`.
2. Read the kit name, `merge` policy (default `owner`), and `owner_proxy` (default `false`) from `_meta/workspace.json` (in `werk/` or in the current folder). Read `review_artifact` from `../../kits/<kit>/kit.json`, seen from this skill's own folder (the "Base directory" Claude Code names when it loads the skill). Open both with the Read tool, never with a shell command.
3. Name the one artifact to open, such as the pull request, with its link or path. If the kit names none, name the stage's output file in the run folder.
4. Stop and wait. Ask what the person decides, pass or fail, and why. Never invent the person's words. Never pass or fail for them.
5. Record it with their own words, copied as they said them: `ws check <stage> <run> --pass '<words>'` or `ws check <stage> <run> --fail '<words>'`. The words are one literal argument in single quotes. Change nothing in them except a single quote, which is written `'\''`. Example: the words `use "x" for $HOME, don't` become `ws check 02_plan add-login --pass 'use "x" for $HOME, don'\''t'`. When `owner_proxy` is `false` (disabled, the default), do not run `--pass` yourself as an agent: `ws check` refuses agent shells and non-terminal stdin. Show the exact command for the owner to run in their own terminal instead. For a software `05_ship` `--pass` or `--skip`, always have the owner run it in their own terminal even when `owner_proxy` is enabled, and include the full 40-character shipping SHA in their words. Without words, ask again. Without them the gate stays open.
6. Show the verdict. After a fail, say what the stage's output needs, and run `ws brief` to show it. When `merge` in `_meta/workspace.json` is `owner` (the default), never merge a pull request; the person does that. When it is `agent-after-green`, the agent may merge only after every check is green.

## Reads

- The output of `ws brief` or `ws check`, `_meta/workspace.json` and the kit's kit.json.
- The artifact, only to name it. The person is the one who opens it.

## Produces

- One verdict file, written by `ws check` with the person's own words in it.

## Done when

- The person gave a verdict in words and `ws check` recorded it, or they said not now and the gate stays open.

## Stop and ask when

- The person gives no words, or only says "ok". Ask for one sentence. Never close a gate without them.
- The kit or the artifact cannot be found. Say so and ask which file to open.
- `ws check` refuses and its Next line does not fix it.
