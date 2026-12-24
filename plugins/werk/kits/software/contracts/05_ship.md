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
2. Commit every run file of the stages before this one. The commit this makes, the full SHA of `git rev-parse HEAD`, is what is reviewed and what ships. After any later commit, start again here with a new review.
3. Who lands it: `merge` in `_meta/workspace.json`. With `owner`, or no such line, the owner does: give them the command and wait. With `agent-after-green` you do, once `_shared/checks.md` and every check on the pull request pass. "Land" below means this.
4. One remote and one repository from push to comment. The remote is `origin`; with no `origin`, the first remote in `git remote -v`. Push and fetch name that remote; with gh, the repository `<host>/<owner>/<repo>` comes from its URL.
5. Follow one of the three lists below. Take the last one only when the owner said that this workspace lands without pull requests. Otherwise check whether gh works: `gh auth status` exits 0. In each, get the review comment by `_shared/review.md`; its diff comes from git, not gh.
6. Then finish with "After it landed".

Without gh:
1. Push the branch with `git push -u "<remote>" HEAD`.
2. When the pull request should not target the default branch, ask the owner which base branch it targets. The owner opens the pull request against that base branch, with the checks table from `verify.md` in its body, and gives you its link.
3. Show the reviewer's comment for the owner to post on the pull request.
4. Write `ship.md` with the link the owner gave.
5. Run `ws check 05_ship <run>`. It says a person decides; start /werk:review, which has the owner record the verdict.
6. Go on only when the first line of `check.md` is `pass`. On `fail: <why>`, fix what it names and run `ws check 05_ship <run>` again; a fail is replaced, only a pass is locked.
7. The owner lands the pull request.

With gh:
1. Push the branch with `git push -u "<remote>" HEAD`.
2. Open the pull request against the base branch with `gh pr create --repo "<host>/<owner>/<repo>" --base "<base branch>" --head "<branch>"`. Its body holds the checks table from `verify.md`: each command as pass, fail or skipped.
3. Post the reviewer's comment to the pull request's full link, not its number: `gh pr comment "<pull request link>" --body-file "<workspace>/_review/<branch slug>.md"`, the file `_shared/review.md` names.
4. Write `ship.md` with the pull request link, `https://github.com/<owner>/<repo>/pull/<n>`.
5. Run `ws check 05_ship <run>`. If it says a person decides, start /werk:review.
6. Go on only when the first line of `check.md` is `pass`. On `fail: <why>`, fix what it names and run `ws check 05_ship <run>` again; a fail is replaced, only a pass is locked.
7. Land the reviewed commit and no other: `gh pr merge "<pull request link>" --merge --match-head-commit "<full SHA>"`.

Without a pull request:
1. Read the last line of the review. Go on only when it is `Risky: none`. Otherwise nothing lands: fix it and start again at step 2 above, or ask the owner.
2. Land the reviewed commit as it is: `git switch "<default branch>"`, `git merge --ff-only "<full SHA>"` and, when there is a remote, `git push "<remote>" "<default branch>"`. When one refuses, the default branch has moved: bring it into the branch and start again at step 2 above.
3. Write `ship.md`: the line `Commit: <full SHA>`, then the review comment as it is. Put no link in it, a link goes to a person.
4. Run `ws check 05_ship <run>`. If it says a person decides, start /werk:review.

After it landed:
1. Go on only when the first line of `check.md` is `pass`.
2. Stand on the default branch as it landed. After a pull request: `git fetch "<remote>" "<default branch>:<default branch>"`, then `git switch "<default branch>"`.
3. Make one bookkeeping commit with `ship.md`, `check.md` and the run's digest file in `_meta/verdicts/`, and nothing else, and push it when there is a remote. When the default branch takes only pull requests, that commit goes in by a small lane pull request.

## Outputs
- `ship.md` -> `{{output}}`
- the pull request, with the checks table and the review comment

## Check
`checks/05_ship.py` reads what `ship.md` names: the GitHub pull request, through gh, or the commit on the default branch. It passes when that is the commit checked out here and a review of ours ends with `Reviewed commit: <full SHA>` and `Risky: none`. A risky review of that commit fails it, whoever wrote it, also after a clean one. On any other host, without gh, or for another branch, it exits 4 and a person decides. The verdict goes in `{{output}}check.md` through `ws check {{folder}}{{run}}`: first line `pass` or `fail: <why>`. Until a verdict exists, edit the output in place; the next stage reads what is here.
