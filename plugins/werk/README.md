# Werk plugin

Werk builds and runs agent workspaces: stages with contracts, checks with verdicts, and a guard, for any kind of work. Version 1.1.0 ships the blank, software, design, video and photo kits.

Full documentation: the docs/ folder of the repository and https://getwerk.dev.

Werk supports Claude Code, Codex, Antigravity and Grok Build. claude.ai refuses plugins that have a `bin/` folder.

## Install

```
claude plugin marketplace add werk-labs/werk
claude plugin install werk@werk
```

## Using ws

Inside a Claude Code session the plugin puts `ws` on the path. For Codex, Antigravity and Grok Build, link `plugins/werk/bin/ws` into `~/.local/bin/ws` (run `bash scripts/install.sh` on macOS and Linux, or `pwsh scripts/install.ps1` on Windows). The launcher re-starts itself with `python3 -I` (`ws.cmd` on Windows), so the program's own imports are isolated (Python's start-up files can still run before that re-start). It needs Python 3.9 or newer on macOS, Linux or Windows.

NOW.md is rebuilt by `ws brief`, `ws check` and `ws journal`.

## The software kit

The software kit gives a code repository five fixed stages: `01_spec`, `02_plan`, `03_build`, `04_verify` and `05_ship`. The stages are fixed: a plan that drops or renames one is refused.

- It needs git. `gh` is optional.
- `ws` itself never opens a network connection.
- The kit's `05_ship` check script runs `gh` for GitHub pull requests or `glab` for GitLab merge requests, so those checks use the network. Plain commits are checked locally with `git`. Without the CLI, or when it cannot read the target or the host is unknown, the stage is a check for a person.
- A check script exits 0 (pass), 1 (fail), 3 (partial pass) or 4 (a person decides).
- A small change uses the small lane and leaves no run folder.
- `_review/` in the workspace holds the review's short-lived files (the diff and the comment) and is ignored by git.

## The design kit

The design kit gives screens and their look five fixed stages: `01_brief`, `02_drafts`, `03_pick`, `04_build` and `05_review`. One run is one screen with its states.

- It needs python3. The kit ships two scripts, `shot.py` and `sheet.py`, and `ws new` copies them into `_tools/`.
- A Chrome-family browser is optional. Only `_tools/shot.py` starts it, with a fresh profile, and `ws` never does. Set `WERK_BROWSER` to a program to use that one. Set it and leave it empty to turn the browser off.
- Without a browser, the person saves each screenshot as a file at a path the agent names, and the stage ends with a partial verdict.
- `shot.py` shoots at 390 and 1280 wide. Under 500 pixels wide it shoots the page inside a frame of the asked size, because the browser lays a page out no narrower than 500.
- A page whose server forbids frames ends like a missing browser: a screenshot the person saves, and a partial verdict.
- A trial shot goes in `_scratch/`, which git ignores.
- The design plugin is optional. The person types its install line; `/werk:tools` shows it. Werk never runs it.
- A kit's `tools/` folder holds scripts for the workspace. It is not the `tools` key in `kit.json`.

## The media kits

The video kit and the photo kit are the media kits. Each has five fixed stages and its own scripts, which `ws new` copies into `_tools/`. `ws` itself never starts ffmpeg, ffprobe or exiftool; only the kit's scripts do, by argument list and never through a shell.

- The video kit has `01_brief`, `02_script`, `03_storyboard`, `04_assemble` and `05_render`. One run is one video. It needs python3, ffmpeg and ffprobe.
- The photo kit has `01_brief`, `02_ingest`, `03_cull`, `04_edit` and `05_export`. One run is one shoot. It needs python3, ffmpeg and exiftool.
- A missing program is a failure with a line that says what to install, never a pass. `/werk:tools` shows the install line.
- The video kit has `clips.py`, `frames.py`, `contact.py` and `render.py`. `clips.py` is a survey of the linked footage, a strip and a table row per clip. The agent reads it before it chooses shots.
- The photo kit has `ingest.py`, `thumbs.py`, `contact.py` and `export.py`. `contact.py` is the same file in both kits.
- The person decides at the contact sheet: the storyboard for video, the cull for photo. The check for that stage waits for the person's words.
- A script runs only inside a workspace, writes only inside it, never over a file, and keeps trial files in `_scratch/`. It refuses a stage run whose check has passed.
- Checks measure the content: frame count, size, fps, loudness, true peak, a clean decode, file type and tags. A file that only exists does not pass.

### The linked originals

The originals stay where they are. After `ws new`, the agent links the folder: `footage` for video, `originals` for photo. The folder is on the protected list, so the guard refuses a write there. The scripts only read it.

- A link is protected where it points: a write to a path through the link is refused.
- Do not link the workspace or a folder above it. The guard would then refuse every write. `01_brief` fails such a link.
- If the drive that holds the originals is not connected, the link is broken. The scripts and `01_brief` say so in one line.
- The guard reads redirects, `tee`, `touch`, `rm`, `cp`, `mv`, Write and Edit. It cannot see the output path of `ffmpeg`, so `ffmpeg -y` typed by hand into the originals is not stopped.
- There is no guard rule for `-y`. A rule judges the words after the first word that is not an option, and ffmpeg takes `-y` first. The hard rule, the scripts (always `-n`) and this page cover it.
- `mv footage/x elsewhere` is not seen: the guard reads only where `mv` writes to.
- A person who prefers to copy the files into `footage/` or `originals/` does it themselves. The guard stops the agent from writing there.

### Versions

Every render, draft and export is a new file with the next number: `<name>-v1.mp4`, `<name>-v2.mp4`, and for photo `<id>-v1.jpg`. A script never writes over a file. It claims the file, then a small record, and makes both read only. `v10` comes after `v9`.

- The record of a video holds the file, its sha256, the sha256 of `shots.md`, the frames, the size, the fps and the sound. A changed `shots.md` fails the old draft or render in the 04 and 05 checks until `render.py` makes the next version.
- An export record names the `edits.md` and the source file each picture was made from. A changed edit fails the old export.
- A check judges the newest record and names it. It fails when a file is missing or has changed.
- A correction after a pass is `ws check <stage> <run> --reopen '<words>'`, then the next version. The reopen prints one line that points to `/werk:learn`, in every kit.
- Photo thumbnails are named by id and the first 12 characters of the original's sha256, so a changed original shows as a new thumbnail.
- The media kits' `01_brief` applies `_shared/preferences.md` first, so a preference is not asked twice.

### What git keeps

Each kit ignores its linked folder, the folders in its `rendered` list, and, as every kit does, `NOW.md` and `_meta/journal/` (`ws brief` writes `NOW.md` again). Everything else is committed, including the records, which are what git keeps of each version.

- Video: `footage`, `renders/` and `_scratch/` are ignored. A fresh checkout has the briefs, scripts, `shots.md`, the storyboard frames, the contact sheets and the records, not the drafts, renders or footage surveys. To make a render again:
  1. Link the clips again: `ln -s "<folder>" footage` (on Windows: `cmd /c mklink /J footage "<folder>"`).
  2. The stage passed, so it is locked: `ws check 05_render <run> --reopen '<words>'` (`04_assemble` for a draft).
  3. Run `python3 -I _tools/render.py full <run>` (`draft` for a draft). It writes the next version, v2 after v1.
  4. Run `ws check 05_render <run>` (`ws check 04_assemble <run>` for a draft).

  `clips.py` makes a survey again with no reopen.
- Photo: `originals`, `renders/`, `exports/`, `edited/` and `_scratch/` are ignored. A fresh checkout has the briefs, the manifest, the picks, `edits.md`, the contact sheet files and the records, not the thumbnails, the exports or the edited files. To make them again:
  1. Link the photos again: `ln -s "<folder>" originals` (on Windows: `cmd /c mklink /J originals "<folder>"`).
  2. The person puts each edited file back in `edited/<run>/`. Werk keeps no copy, so keep one somewhere else.
  3. Thumbnails: `ws check 03_cull <run> --reopen '<words>'`, move `sheet.tsv` and `sheet.html` of the run to `_archive/03_cull/<run>-<n>/`, run `thumbs.py` and `contact.py`, and pass the cull again with the person's words.
  4. Exports: `ws check 05_export <run> --reopen '<words>'`, run `python3 -I _tools/export.py <run>` (the next version), then `ws check 05_export <run>`.

### RAW and HEIC

Werk assumes ffmpeg reads neither. For a RAW or HEIC original, `thumbs.py` takes the preview inside the file with exiftool. A file with no preview shows as "no preview". Such a pick is exported only from an edited file: the person exports it from their own editor first. Werk has no RAW developer.

### What is not added

Voice, music, captions, transcription, scene detection, a timeline editor, colour grading, a RAW developer, cloud rendering, uploads, a watch folder, face or object recognition, and presets named after a brand. Sound is silent or one file the brief names.

## Removing Werk

Uninstall the plugin in your harness (`claude plugin uninstall werk@werk`, `codex plugin remove werk@werk`, or remove `~/.gemini/config/plugins/werk` / `~/.grok/plugins/werk`), then delete the block between `<!-- werk:start -->` and `<!-- werk:end -->` in your instruction file and the `# werk:start` block in .gitignore. The workspace folders are plain files and stay.

## Known limits of the guard

`ws check` runs the check scripts a workspace holds, so run it only in a workspace you trust.

In the software kit, `_shared/checks.md` is code too: the build check runs every command in it with `sh` and the person's rights, in both lanes the agent runs them too, and they may use the network. Read a change to that table like code.


The guard reads Write, Edit and plain shell commands: redirects, and the commands tee, touch, rm, cp, mv, sed -i and truncate, also after cd or pushd. On Windows it also reads PowerShell and cmd.exe write commands such as Set-Content, Out-File, Remove-Item, Copy-Item, Move-Item, del, copy and move. It is a best-effort reader. It cannot see:

- paths held in variables or built by expansion
- options that take a value (`cp -t dir`, `touch -r ref`)
- `sudo`, `env`, `xargs`, `find -delete` and other wrappers
- other programs that write (`dd`, `ln`, `install`, `python3 -c`, script files, a tool's own output argument)
- `[[ a > b ]]` and `(( a > b ))`
- the `<>` redirect
- `case` patterns
- ANSI-C quotes `$'..'`
- process substitution
- aliases, functions, `eval`
- a session whose working folder is outside the workspace
- an ffmpeg output path, and `mv` of a file out of a linked folder (the guard reads only where `mv` writes to)
- moving a file out of a passed run (the guard reads only the destination of mv)

A kit's guard rules (the software kit's refusals of `git push --force` and `--no-verify`) read the same plain shell commands. They cannot see:

- git aliases
- `git -c core.hooksPath=...`
- commands inside `sh -c`, `env` and other wrappers
- scripts
- commands or options held in variables
- a command inside a `case` branch
- a shell function written as `name() { ...; }`

The force-push rule refuses a word after `push` that starts with `+` and is not the value of an option. That covers a forced refspec (`+main`), also after `--`, and a remote whose name starts with `+`.
