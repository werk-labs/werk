#!/usr/bin/env python3
"""Check 05_ship of the software kit: what ship.md names was reviewed at the exact commit that ships, and the review found nothing risky.

    python3 -I checks/05_ship.py WORKSPACE RUN_FOLDER

ship.md names this branch's GitHub pull request, read through gh, or, as "Commit: <full SHA>" with
the review below it, a commit that is on the default branch or lands there without a merge. One place only:
any other link beside it, and any other host, goes to a person.
Prints one fact line (what it read), then the verdict line (the reason ws check stores).
Exits 0 on a pass, 1 on a fail, 4 when a person decides (gh or git cannot tell, or it is for another branch or host).
Standard library only, so a copy works as a workspace kit.py.
"""
import json
import os
import re
import shutil
import subprocess
import sys

FAIL = 1
PERSON = 4
# The whole link: after the number, the end, white space, one of ) ] > , ; ` " ' or a full stop that
# ends a sentence.
LINK = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]+"
                  r"(?=$|\s|[)\]>,;`\"']|\.(?:\s|$))")
ANY_LINK = re.compile(r"[a-z][a-z0-9+.-]*://[^\s)\]>`\"']+", re.IGNORECASE)
COMMIT = re.compile(r"^Commit: `?([0-9a-f]{40})`?\s*$", re.IGNORECASE | re.MULTILINE)
REMOTE = re.compile(r"(?:[a-z+]+://)?(?:[^@/]+@)?(?:ssh\.)?github\.com(?::[0-9]+/|[:/])/?([^/]+/[^/]+?)(?:\.git)?/?",
                    re.IGNORECASE)
# The end of a review: the commit it read, then the Risky line as its last line.
REVIEW = re.compile(r"(?:^Reviewed commit: `?([0-9a-f]{40})`?\n+)?^Risky: (none|[0-9]+ items?)\Z", re.MULTILINE)
FIELDS = "state,comments,headRefName,headRefOid"
TIMEOUT = 60
UNEXPECTED = "unexpected answer"


def read_review(body):
    """(the commit the review names or None, True when nothing is risky), or None when body is no review."""
    match = REVIEW.search("\n".join(line.rstrip() for line in body.splitlines()).rstrip())
    return (match.group(1), match.group(2) == "none") if match else None


def objection(reviews, sha):
    """Why sha may not ship by these reviews, or None. reviews: (commit, clean, ours). A risky review
    of sha, or of no named commit, counts whoever wrote it and is not undone by a later clean one."""
    if any(not clean and commit in (None, sha) for commit, clean, _ in reviews):
        return "the review of commit %s reports risky items: fix them and review the new commit, " \
               "or the owner decides" % sha[:7]
    if not any(clean and ours and commit == sha for commit, clean, ours in reviews):
        return "no review of ours ends with Reviewed commit: %s and Risky: none" % sha
    return None


def first_line(*texts):
    for text in texts:
        for line in (text or "").splitlines():
            if line.strip():
                return line.strip()
    return ""


def read_pull_request(gh, url):
    """(state, comments, head branch or "" when gh names none, head commit), or raises ValueError
    with the reason gh could not read it."""
    try:
        result = subprocess.run([gh, "pr", "view", url, "--json", FIELDS],
                                capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ValueError("no answer in %d seconds" % TIMEOUT)
    except OSError as error:
        raise ValueError(str(error))
    if result.returncode != 0:
        raise ValueError(first_line(result.stderr, result.stdout) or "exit %d" % result.returncode)
    try:
        data = json.loads(result.stdout)
    except ValueError:
        raise ValueError(UNEXPECTED)
    comments = data.get("comments") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("state") not in ("OPEN", "MERGED", "CLOSED")
            or not isinstance(data.get("headRefOid"), str) or not isinstance(comments, list)
            or not all(isinstance(c, dict) and isinstance(c.get("body"), str) for c in comments)):
        raise ValueError(UNEXPECTED)
    head = data.get("headRefName")
    return data["state"], comments, head if isinstance(head, str) else "", data["headRefOid"]


def git(folder, *args):
    """What git prints for args in folder; None when it fails."""
    try:
        result = subprocess.run(["git"] + list(args), cwd=folder, capture_output=True, text=True,
                                errors="replace", timeout=TIMEOUT, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def remote_name(folder):
    """origin, else the first remote, else None."""
    remotes = (git(folder, "remote") or "").split()
    return "origin" if "origin" in remotes else remotes[0] if remotes else None


def default_branch(folder):
    """The commit the default branch is at: read from the remote now, never from what an earlier fetch
    left here. Without a remote, the local main or master. None when git cannot tell."""
    remote = remote_name(folder)
    if remote is None:
        found = (git(folder, "rev-parse", "--verify", "--quiet", "refs/heads/" + name) for name in ("main", "master"))
        return next((sha for sha in found if sha), None)
    listed = re.match(r"ref: (refs/heads/\S+)\tHEAD\n([0-9a-f]{40})\tHEAD", git(folder, "ls-remote", "--symref", remote, "HEAD") or "")
    if not listed or git(folder, "fetch", "--quiet", remote, listed.group(1)) is None:
        return None
    return listed.group(2)


def verdict(fact, line, code):
    print(fact)
    print(line)
    return code


def check_pull_request(ws, url):
    gh = shutil.which("gh")
    if gh is None:
        return verdict("ship.md: %s; gh: not on PATH" % url, "gh is missing: open %s and decide" % url, PERSON)
    remote = remote_name(ws)
    here = REMOTE.fullmatch((remote and git(ws, "config", "--get", "remote.%s.url" % remote)) or "")
    if not here or here.group(1).lower() != "/".join(url.split("/")[3:5]).lower():
        return verdict("ship.md: %s" % url, "the pull request is not in this repository's remote: open %s and decide" % url,
                       PERSON)
    try:
        state, comments, head, sha = read_pull_request(gh, url)
    except ValueError as error:
        return verdict("ship.md: %s; gh: no answer" % url, "gh could not read %s: %s" % (url, error), PERSON)
    found = [(read_review(comment["body"]), comment.get("viewerDidAuthor") is True) for comment in comments]
    reviews = [review + (ours,) for review, ours in found if review]
    fact = "%s: %s, %d comments, %d review comments" % (url, state, len(comments), len(reviews))
    branch = git(ws, "rev-parse", "--abbrev-ref", "HEAD") or ""
    if not head or branch in ("", "HEAD") or head != branch:
        return verdict(fact, "the pull request is for branch %s, this is branch %s"
                       % (head or "unknown", branch or "unknown"), PERSON)
    if state == "CLOSED":
        return verdict(fact, "the pull request was closed without a merge", FAIL)
    if sha != git(ws, "rev-parse", "HEAD"):
        return verdict(fact, "the pull request ships commit %s, which is not the commit here" % sha[:7], FAIL)
    why = objection(reviews, sha)
    if why:
        return verdict(fact, why, FAIL)
    return verdict(fact, "pull request %s, review comment found" % state.lower(), 0)


def check_commit(ws, sha, text):
    fact = "ship.md: commit %s" % sha
    if sha != git(ws, "rev-parse", "HEAD"):
        return verdict(fact, "commit %s is not the commit here" % sha[:7], FAIL)
    review = read_review(text)
    why = objection([review + (True,)] if review else [], sha)
    if why:
        return verdict(fact, why, FAIL)
    tip = default_branch(ws)
    if tip is None:
        return verdict(fact, "git cannot read the default branch: look where commit %s lands and decide" % sha[:7], PERSON)
    if git(ws, "merge-base", "--is-ancestor", sha, tip) is not None:
        return verdict(fact, "commit %s is on the default branch and reviewed" % sha[:7], 0)
    if git(ws, "merge-base", "--is-ancestor", tip, sha) is not None:
        return verdict(fact, "commit %s is reviewed and lands without a merge" % sha[:7], 0)
    return verdict(fact, "the default branch has moved: bring it in and review the new commit", FAIL)


def main():
    path = os.path.join(sys.argv[2], "ship.md")
    if not os.path.isfile(path):
        return verdict("ship.md: not found", "ship.md names no pull request link and no commit", FAIL)
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    ws = sys.argv[1]  # the workspace, inside the session root's repository
    pulls = sorted(set(LINK.findall(text)))
    links = ANY_LINK.findall(LINK.sub("", text))
    commits = sorted(set(sha.lower() for sha in COMMIT.findall(text)))
    if len(pulls) == 1 and not links and not commits:
        return check_pull_request(ws, pulls[0])
    if pulls or (commits and links) or not all(link.lower().startswith("https://github.com/") for link in links):
        link = (links + pulls)[0]
        return verdict("ship.md: %s" % link, "ship.md must name one GitHub pull request or one commit, and no other link: "
                                             "open %s and decide" % link, PERSON)
    if len(commits) == 1:
        return check_commit(ws, commits[0], text)
    if commits:
        return verdict("ship.md: %d commits" % len(commits), "ship.md names more than one commit", FAIL)
    return verdict("ship.md: no pull request link", "ship.md names no pull request link and no commit", FAIL)


if __name__ == "__main__":
    sys.exit(main())
