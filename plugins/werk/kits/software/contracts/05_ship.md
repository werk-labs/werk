# {{folder}} - {{title}}

One job: {{job}}

## Inputs
- Working (this run): `../04_verify/output/<run>/verify.md`
- Spec (this run): `../01_spec/output/<run>/spec.md`
- Plan (this run): `../02_plan/output/<run>/plan.md`
{{reference}}- Review: `../../_shared/review.md`

Leave out: other stages' outputs not named here, earlier runs, and the rest of `_shared/`.

## Process
1. If the verify record is missing or empty, stop and name it.
2. Check which shipping path fits this repository: `gh` works (`gh auth status` exits 0), `glab` works (`glab auth status` exits 0), plain commit on the default branch, or without a forge CLI. Follow the matching list below.
3. For pull requests and merge requests, use one remote and one repository from push to comment. The remote is `origin`; with no `origin`, the first remote in `git remote -v`. Push and fetch name that remote; with `gh`, the repository `<host>/<owner>/<repo>` comes from its URL.
4. In every path, get the review comment by `_shared/review.md`; its diff comes from git, not `gh` or `glab`. The review comment must include `Reviewed commit: <full 40-character SHA>` and end with `Risky: none` (or `Risky: <N> items`).
5. Keep `ship.md` and the verdict outside the reviewed branch so the reviewed head commit does not change after review. If another commit is pushed to the branch after review, get a fresh review for the new head commit and pass `ws check 05_ship <run>` again before merging. Merge only when `_meta/workspace.json` sets `"merge": "agent-after-green"` and every check is green; otherwise leave merging to the owner.

Without gh or glab:
1. Push the branch with `git push -u "<remote>" HEAD`.
2. When the pull request or merge request should not target the default branch, ask the owner which base branch it targets. The owner opens the pull request or merge request against that base branch, with the checks table from `verify.md` in its body, and gives you its link.
3. Show the reviewer's comment (with `Reviewed commit: <full 40-character SHA>`) for the owner to post.
4. Write `ship.md` with the link the owner gave.
5. Run `ws check 05_ship <run>`. It says a person decides; start /werk:review, which asks the owner to record their verdict with the full 40-character shipping SHA in their own words.
6. Go on only when the first line of `check.md` is `pass`. On `fail: <why>`, fix what it names and run `ws check 05_ship <run>` again; a fail is replaced, only a pass is locked.
7. Do not push `ship.md` or the verdict onto the reviewed branch before merge; keep them outside the reviewed branch, or get a fresh review for any new head commit before merging. The owner merges the reviewed commit (unless `_meta/workspace.json` sets `"merge": "agent-after-green"` and every check is green, in which case the agent may merge it).

With glab:
1. Push the branch with `git push -u "<remote>" HEAD`.
2. Open the merge request against the base branch with `glab mr create --target-branch "<base branch>" --source-branch "<branch>"`. Its body holds the checks table from `verify.md`: each command as pass, fail or skipped.
3. Save the reviewer's comment (with `Reviewed commit: <full 40-character SHA>`) to `<workspace>/_review/<branch slug>.md` and post it through stdin: `glab mr note "<merge request link>" < "<workspace>/_review/<branch slug>.md"`.
4. Write `ship.md` with the merge request link, `https://gitlab.com/<group>/<project>/-/merge_requests/<n>`.
5. Run `ws check 05_ship <run>`. If it says a person decides, start /werk:review.
6. Go on only when the first line of `check.md` is `pass`. On `fail: <why>`, fix what it names and run `ws check 05_ship <run>` again; a fail is replaced, only a pass is locked.
7. Do not push `ship.md` or the verdict onto the reviewed branch before merge; keep them outside the reviewed branch, or get a fresh review for any new head commit before merging. The owner merges the reviewed commit (unless `_meta/workspace.json` sets `"merge": "agent-after-green"` and every check is green, in which case the agent may merge it).

Plain commit on the default branch:
1. Get the review before landing on the default branch (see `_shared/review.md`, using the pre-landing base, including when there is no remote). Then land the reviewed commit on the default branch without amending it (and push it when a remote exists, so the remote default ref includes it).
2. Write `ship.md` with `Commit: <full 40-character SHA>` as shipping metadata, followed by the full review comment containing its own `Reviewed commit: <full 40-character SHA>` line and ending with `Risky: none` (or `Risky: <N> items`).
3. Run `ws check 05_ship <run>`. If it says a person decides, start /werk:review.
4. Go on only when the first line of `check.md` is `pass`. On `fail: <why>`, fix what it names and run `ws check 05_ship <run>` again; a fail is replaced, only a pass is locked.
5. Keep `ship.md` and the verdict outside the reviewed commit. If you add another commit, get a fresh review for the new commit and run `ws check 05_ship <run>` again.

With gh:
1. Push the branch with `git push -u "<remote>" HEAD`.
2. Open the pull request against the base branch with `gh pr create --repo "<host>/<owner>/<repo>" --base "<base branch>" --head "<branch>"`. Its body holds the checks table from `verify.md`: each command as pass, fail or skipped.
3. Post the reviewer's comment (with `Reviewed commit: <full 40-character SHA>`) to the pull request's full link, not its number: `gh pr comment "<pull request link>" --body-file "<workspace>/_review/<branch slug>.md"`, the file `_shared/review.md` names.
4. Write `ship.md` with the pull request link, `https://github.com/<owner>/<repo>/pull/<n>`.
5. Run `ws check 05_ship <run>`. If it says a person decides, start /werk:review.
6. Go on only when the first line of `check.md` is `pass`. On `fail: <why>`, fix what it names and run `ws check 05_ship <run>` again; a fail is replaced, only a pass is locked.
7. Do not push `ship.md` or the verdict onto the reviewed branch before merge; keep them outside the reviewed branch, or get a fresh review for any new head commit before merging. The owner merges the reviewed commit (unless `_meta/workspace.json` sets `"merge": "agent-after-green"` and every check is green, in which case the agent may merge it).

## Outputs
- `ship.md` -> `{{output}}`
- the pull request, merge request, or shipped commit, with the checks table and the review comment

## Check
`checks/05_ship.py` reads the GitHub pull request (`gh`), GitLab merge request (`glab`), or plain commit on the default branch in `ship.md`. It verifies the repository remote and full local HEAD commit, evaluates the latest review in chronological order, and passes only when that review ends with `Risky: none` and includes an explicit `Reviewed commit: <full 40-character SHA>` (or the owner passes it in their own terminal with the full shipping SHA in their words). An unknown host, missing or failing CLI, repository mismatch, another branch, or unknown head commit exits 4 and a person decides. The verdict goes in `{{output}}check.md` through `ws check {{folder}}{{run}}`: first line `pass` or `fail: <why>`. Until a verdict exists, edit the output in place; the next stage reads what is here.
