# Review

The review is one comment on the pull request, or in `ship.md` when the workspace lands without one, written by the `reviewer` agent, which cannot edit files.

The base branch is the branch the pull request merges into, which is the default branch unless the pull request targets another. Without a pull request it is the default branch, and the review comes before anything lands. The remote is `origin`; with no `origin`, the first remote in `git remote -v`.

1. The main agent runs `git fetch "<remote>" "<base branch>"`, then creates the folder with `mkdir -p "<workspace>/_review"` and saves the diff with `git diff "FETCH_HEAD...HEAD" --output="<workspace>/_review/<branch slug>.diff"`, with no shell redirection; FETCH_HEAD is what the fetch just read, whatever branches the clone tracks. With no remote at all, skip the fetch and use the base branch in place of FETCH_HEAD. If the fetch fails, say so and stop: do not review a stale diff. If saving the diff fails, say so and stop.
2. It starts the `reviewer` agent with three paths: the saved diff, the run's `spec.md` and its `plan.md`, and with three facts: the full SHA of `git rev-parse HEAD`, the name of the base branch and the merge base, the full SHA of `git merge-base FETCH_HEAD HEAD`.
3. The reviewer returns the comment as text. With gh, the main agent writes it to `<workspace>/_review/<branch slug>.md` and posts it to the pull request's full link, not its number: `gh pr comment "<pull request link>" --body-file "<workspace>/_review/<branch slug>.md"`. Without gh, it shows the comment for the owner to post. Without a pull request, that file stays until the comment is in `ship.md`.

`_review/` is ignored by git; delete both files once the comment is posted.

The comment has four headings, in this order:

## Matches spec
Where the diff does not do what the spec says, or does more.

## Call sites outside the diff
Code the diff does not touch that calls what it changed and may now break.

## Not tested
Behaviour the diff changes that no test covers.

## Risky
What could go wrong once this ships.

Write only findings that change what ships; under a heading with none, write "None." The comment ends with three lines. `Reviewed commit: <full SHA>` is the commit you were given, `Reviewed base: <base branch> <merge base SHA>` is what the diff starts from. The last line is `Risky: none` or `Risky: <N> items`, with N the number of items under Risky.
