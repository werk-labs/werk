#!/usr/bin/env python3
"""Check 05_ship of the software kit: what ship.md names was reviewed at the exact commit that ships, and the review found nothing risky.

    python3 -I checks/05_ship.py WORKSPACE RUN_FOLDER

ship.md names this branch's GitHub pull request, read through gh, or, as "Commit: <full SHA>" with
the review below it, a commit that lands on the default branch without a merge. One place only: any other link beside
it, any other host, and what has already landed go to a person.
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
# The end of a review: the commit it read, the base branch and merge base it read it against, then the
# Risky line as its last line.
REVIEW = re.compile(r"(?:^Reviewed commit: `?([0-9a-f]{40})`?\n+(?:^Reviewed base: `?(\S+ [0-9a-f]{40})`?\n+)?)?"
                    r"^Risky: (none|[0-9]+ items?)\Z", re.MULTILINE)
FIELDS = "state,comments,headRefName,headRefOid,baseRefName"
TIMEOUT = 60
UNEXPECTED = "unexpected answer"


def read_review(body):
    """(the commit and the base the review names, each or None, True when nothing is risky), or None when
    body is no review."""
    match = REVIEW.search("\n".join(line.rstrip() for line in body.splitlines()).rstrip())
    return (match.group(1), match.group(2), match.group(3) == "none") if match else None


def objection(reviews, sha, base):
    """Why sha may not ship onto base by these reviews, or None. reviews: (commit, base, clean, ours). A risky review
    of sha, or of no named commit, counts whoever wrote it and is not undone by a later clean one."""
    if any(not clean and commit in (None, sha) for commit, _, clean, _ in reviews):
        return "the review of commit %s reports risky items: fix them and review the new commit, " \
               "or the owner decides" % sha[:7]
    if not any(clean and ours and (commit, read) == (sha, base) for commit, read, clean, ours in reviews):
        return "no review of ours ends with Reviewed commit: %s, Reviewed base: %s and Risky: none" % (sha, base)
    return None


def first_line(*texts):
    for text in texts:
        for line in (text or "").splitlines():
            if line.strip():
                return line.strip()
    return ""


def read_pull_request(gh, url):
    """(state, comments, head branch or "" when gh names none, head commit, base branch), or raises ValueError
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
            or not isinstance(data.get("headRefOid"), str) or not isinstance(data.get("baseRefName"), str)
            or not isinstance(comments, list)
            or not all(isinstance(c, dict) and isinstance(c.get("body"), str) for c in comments)):
        raise ValueError(UNEXPECTED)
    head = data.get("headRefName")
    return data["state"], comments, head if isinstance(head, str) else "", data["headRefOid"], data["baseRefName"]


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


def read_base(folder, sha, branch=None):
    """(branch, the commit it is at, its merge base with sha), the default branch when none is named. Read
    from the remote now, never from what an earlier fetch left here; without a remote, the local main or
    master. None when git cannot tell."""
    remote = remote_name(folder)
    if remote is None:
        branch = next((name for name in ("main", "master")
                       if git(folder, "rev-parse", "--verify", "--quiet", "refs/heads/" + name)), None)
        tip = branch and git(folder, "rev-parse", "refs/heads/" + branch)
    else:
        if branch is None:
            listed = re.match(r"ref: refs/heads/(\S+)\tHEAD", git(folder, "ls-remote", "--symref", remote, "HEAD") or "")
            branch = listed and listed.group(1)
        fetched = branch and git(folder, "fetch", "--quiet", remote, "refs/heads/" + branch) is not None
        tip = fetched and git(folder, "rev-parse", "FETCH_HEAD")
    base = tip and git(folder, "merge-base", tip, sha)
    return (branch, tip, base) if base else None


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
        state, comments, head, sha, target = read_pull_request(gh, url)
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
    base = read_base(ws, sha, target)
    if base is None or state == "MERGED":  # once it is merged, nothing tells what it was merged onto
        return verdict(fact, "git cannot read what the pull request lands on: open %s and decide" % url, PERSON)
    why = objection(reviews, sha, "%s %s" % (target, base[2]))
    if why:
        return verdict(fact, why, FAIL)
    return verdict(fact, "pull request open, review comment found", 0)


def check_commit(ws, sha, text):
    fact = "ship.md: commit %s" % sha
    if sha != git(ws, "rev-parse", "HEAD"):
        return verdict(fact, "commit %s is not the commit here" % sha[:7], FAIL)
    found = read_base(ws, sha)
    if found is None or found[2] == sha:  # once it has landed, nothing tells what it landed on
        return verdict(fact, "git cannot read what commit %s lands on: look at the default branch and decide" % sha[:7],
                       PERSON)
    branch, tip, base = found
    review = read_review(text)
    why = objection([review + (True,)] if review else [], sha, "%s %s" % (branch, base))
    if why:
        return verdict(fact, why, FAIL)
    if tip != base:
        return verdict(fact, "the default branch has moved: bring it in and review the new commit", FAIL)
    return verdict(fact, "commit %s is reviewed and lands without a merge" % sha[:7], 0)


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
