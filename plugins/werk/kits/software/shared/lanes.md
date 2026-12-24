# Lanes

Every change takes one of two lanes. Before you start, name the lane in one line, such as "Lane: small. Say full to switch." The person switches by saying the other lane's name.

## Small lane

For a change that keeps behaviour as it is, such as a typo, a comment or a rename.
- A short branch from the default branch.
- The agent runs every command in [checks.md](checks.md).
- A pull request whose body holds the checks table: each command as pass, fail or skipped.
- No run folder, no verdict and no `ws check`.

## Full lane

For any change to behaviour.
- The five stages: 01_spec, 02_plan, 03_build, 04_verify, 05_ship.
- The run is named by `ws make run <slug>`, with the slug taken from the branch name after its last slash: branch `feat/login-limit` gives `login-limit`.
- Every run file is committed on that branch, except the ones of 05_ship: they come after the reviewed commit has landed, as its contract says.

## Stepping up

Step up to the full lane the moment behaviour changes, even halfway through a small change. Say so in one line and start at 01_spec.
