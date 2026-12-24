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
2. Check whether gh works: `gh auth status` exits 0. Then follow one of the two lists below.
3. In both, one remote and one repository from push to comment. The remote is `origin`; with no `origin`, the first remote in `git remote -v`. Push and fetch name that remote; with gh, the repository `<host>/<owner>/<repo>` comes from its URL.
4. In both, get the review comment by `_shared/review.md`; its diff comes from git, not gh.
5. In both, the commit of `ship.md` and the verdict is the last of the pull request. Merge only when `_meta/workspace.json` sets `"merge": "agent-after-green"` and every check is green; otherwise leave merging to the owner.

Without gh:
1. Push the branch with `git push -u "<remote>" HEAD`.
2. When the pull request should not target the default branch, ask the owner which base branch it targets. The owner opens the pull request against that base branch, with the checks table from `verify.md` in its body, and gives you its link.
3. Show the reviewer's comment for the owner to post on the pull request.
4. Write `ship.md` with the link the owner gave.
5. Run `ws check 05_ship <run>`. It says a person decides; start /werk:review, which records the owner's words as the verdict.
6. Go on only when the first line of `check.md` is `pass`. On `fail: <why>`, fix what it names and run `ws check 05_ship <run>` again; a fail is replaced, only a pass is locked.
7. Commit `ship.md` and the verdict, push them, then the owner merges the pull request (unless `_meta/workspace.json` sets `"merge": "agent-after-green"` and every check is green, in which case the agent may merge it).

With gh:
1. Push the branch with `git push -u "<remote>" HEAD`.
2. Open the pull request against the base branch with `gh pr create --repo "<host>/<owner>/<repo>" --base "<base branch>" --head "<branch>"`. Its body holds the checks table from `verify.md`: each command as pass, fail or skipped.
3. Post the reviewer's comment to the pull request's full link, not its number: `gh pr comment "<pull request link>" --body-file "<workspace>/_review/<branch slug>.md"`, the file `_shared/review.md` names.
4. Write `ship.md` with the pull request link, `https://github.com/<owner>/<repo>/pull/<n>`.
5. Run `ws check 05_ship <run>`. If it says a person decides, start /werk:review.
6. Go on only when the first line of `check.md` is `pass`. On `fail: <why>`, fix what it names and run `ws check 05_ship <run>` again; a fail is replaced, only a pass is locked.
7. Commit `ship.md` and the verdict, push them, then the owner merges the pull request (unless `_meta/workspace.json` sets `"merge": "agent-after-green"` and every check is green, in which case the agent may merge it).

## Outputs
- `ship.md` -> `{{output}}`
- the pull request, with the checks table and the review comment

## Check
`checks/05_ship.py` reads the GitHub pull request (`gh`), GitLab merge request (`glab`), or plain commit on the default branch in `ship.md`. It passes only when a review comment ends with `Risky: none` and names the exact commit that ships (or the owner passes it). An unknown host, missing or failing CLI, another branch, or unknown head commit exits 4 and a person decides. The verdict goes in `{{output}}check.md` through `ws check {{folder}}{{run}}`: first line `pass` or `fail: <why>`. Until a verdict exists, edit the output in place; the next stage reads what is here.
