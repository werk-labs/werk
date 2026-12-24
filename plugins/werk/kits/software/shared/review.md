# Review

The review is one comment on the pull request, merge request, or shipped commit (for workspaces that land without pull requests), written by the `reviewer` agent, which cannot edit files.

The base branch is the branch the pull request merges into, which is the default branch unless the pull request targets another. The remote is `origin`; with no `origin`, the first remote in `git remote -v`.

1. For pull requests and merge requests, the main agent runs `git fetch "<remote>" "<base branch>"`, then creates the folder with `mkdir -p "<workspace>/_review"` and saves the diff with `git diff "FETCH_HEAD...HEAD" --output="<workspace>/_review/<branch slug>.diff"`, with no shell redirection; FETCH_HEAD is what the fetch just read, whatever branches the clone tracks. If the fetch fails, say so and stop: do not review a stale diff. If saving the diff fails, say so and stop. For a plain commit on the default branch, review before landing: record the pre-landing base commit before the change (from the fetched remote base ref when a remote exists, or `git rev-parse HEAD` before the first commit when there is no remote), create `<workspace>/_review`, and save `git diff "<pre-landing base>..HEAD" --output="<workspace>/_review/<branch slug>.diff"` so the diff is not empty. Do not fetch when there is no remote.
2. It starts the `reviewer` agent with three paths: the saved diff, the run's `spec.md` and its `plan.md`. Give it the full commit SHA from `git rev-parse HEAD` so it can record it in the comment.
3. The reviewer returns the comment as text. With gh, the main agent writes it to `<workspace>/_review/<branch slug>.md` and posts it to the pull request's full link, not its number: `gh pr comment "<pull request link>" --body-file "<workspace>/_review/<branch slug>.md"`. With glab, write it to `<workspace>/_review/<branch slug>.md` and post it through stdin: `glab mr note "<merge request link>" < "<workspace>/_review/<branch slug>.md"` (or show it for the owner to post). For a plain commit on the default branch, place the full review comment in `ship.md` below `Commit: <full 40-character SHA>`, then land the reviewed commit without changing it. Without gh or glab, show the comment for the owner to post.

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

Write only findings that change what ships; under a heading with none, write "None." Right before the last line, write `Reviewed commit: <full 40-character SHA>`. The last line is `Risky: none` or `Risky: <N> items`, with N the number of items under Risky.
