#!/usr/bin/env python3
"""Check 05_ship of the software kit: verifies a GitHub PR (via gh), a GitLab MR (via glab),
or a plain commit on the default branch, with a passing review bound to the exact commit.

    python3 -I checks/05_ship.py WORKSPACE RUN_FOLDER

Prints one fact line (what it read), then the verdict line (the reason ws check stores).
Exits 0 on a pass, 1 on a fail, 4 when a person decides (missing/failing CLI, unknown host,
another branch, or unknown head commit).
Standard library only, so a copy works as a workspace kit.py.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse

FAIL = 1
PERSON = 4
# The whole link: after the number, the end, white space, one of ) ] > , ; ` " ' or a full stop that
# ends a sentence.
END = r"(?=$|\s|[)\]>,;`\"']|\.(?:\s|$))"
GH_LINK = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]+" + END)
GL_LINK = re.compile(
    r"https://(gitlab\.com)/([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)/-/merge_requests/([0-9]+)" + END
)
UNKNOWN_LINK = re.compile(
    r"https://([A-Za-z0-9_.-]+(?::[0-9]+)?)/[^\s)\]>,;`\"']*"
    r"(?:/-/merge_requests/|/merge_requests/|/pull-requests/|/pulls/|/pull/)[0-9]+" + END
)
COMMIT_LINE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?commit:[ \t]*`?([0-9a-fA-F]{7,40})`?[ \t]*$",
                         re.IGNORECASE | re.MULTILINE)
RISKY = re.compile(r"^Risky: (none|[0-9]+ items?)$")
RISKY_NONE = re.compile(r"^Risky: none$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
SHA_TOKEN = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{7,40})(?![0-9a-fA-F])")
TIMEOUT = 60
UNEXPECTED = "unexpected answer"


def last_nonblank_line(body):
    lines = [line.rstrip() for line in body.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def is_review(body):
    """The last non-blank line, spaces at its end dropped and none at its start, is the Risky line."""
    line = last_nonblank_line(body)
    return bool(line) and bool(RISKY.match(line))


def is_risky_none(body):
    """True when the last non-blank line is exactly 'Risky: none'."""
    line = last_nonblank_line(body)
    return bool(line) and bool(RISKY_NONE.match(line))


def names_commit(body, sha):
    """True when body contains sha as a standalone hex token (full or 7+ char prefix)."""
    if not sha or not SHA_RE.match(sha):
        return False
    target = sha.lower()
    for token in SHA_TOKEN.findall(body):
        low = token.lower()
        if len(target) == 40:
            if target.startswith(low):
                return True
        elif low == target:
            return True
    return False


def first_line(*texts):
    for text in texts:
        for line in (text or "").splitlines():
            if line.strip():
                return line.strip()
    return ""


def run_json(cli, args):
    """Run cli with args and return decoded JSON, or raise ValueError with a one-line reason."""
    try:
        result = subprocess.run([cli] + args, capture_output=True, text=True,
                                errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ValueError("no answer in %d seconds" % TIMEOUT)
    except OSError as error:
        raise ValueError(str(error))
    if result.returncode != 0:
        raise ValueError(first_line(result.stderr, result.stdout) or "exit %d" % result.returncode)
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise ValueError(UNEXPECTED)


def read_pull_request(gh, url):
    """(state, comment bodies, head branch, head sha), or raises ValueError."""
    data = run_json(gh, ["pr", "view", url, "--json", "state,comments,headRefName,headRefOid"])
    comments = data.get("comments") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("state") not in ("OPEN", "MERGED", "CLOSED")
            or not isinstance(comments, list)
            or not all(isinstance(c, dict) and isinstance(c.get("body"), str) for c in comments)):
        raise ValueError(UNEXPECTED)
    head = data.get("headRefName")
    sha = data.get("headRefOid")
    return (data["state"], [comment["body"] for comment in comments],
            head if isinstance(head, str) else "",
            sha.strip() if isinstance(sha, str) else "")


def read_merge_request(glab, host, project_path, iid):
    """(state, note bodies, source branch, head sha), or raises ValueError."""
    encoded = urllib.parse.quote(project_path, safe="")
    mr = run_json(glab, ["api", "--hostname", host,
                         "projects/%s/merge_requests/%s" % (encoded, iid)])
    state_map = {"opened": "OPEN", "merged": "MERGED", "closed": "CLOSED"}
    if not isinstance(mr, dict) or mr.get("state") not in state_map:
        raise ValueError(UNEXPECTED)
    notes = run_json(glab, ["api", "--hostname", host,
                            "projects/%s/merge_requests/%s/notes?per_page=100" % (encoded, iid)])
    if (not isinstance(notes, list)
            or not all(isinstance(n, dict) and isinstance(n.get("body"), str) for n in notes)):
        raise ValueError(UNEXPECTED)
    bodies = [n["body"] for n in notes if not n.get("system")]
    head = mr.get("source_branch")
    sha = mr.get("sha")
    return (state_map[mr["state"]], bodies,
            head if isinstance(head, str) else "",
            sha.strip() if isinstance(sha, str) else "")


def git_run(folder, args):
    try:
        return subprocess.run(["git"] + args, cwd=folder, capture_output=True,
                              text=True, errors="replace", timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None


def current_branch(folder):
    """The branch git names in folder; HEAD when it is detached, "" when git cannot say."""
    result = git_run(folder, ["rev-parse", "--abbrev-ref", "HEAD"])
    return result.stdout.strip() if result and result.returncode == 0 else ""


def default_branch(folder):
    """(branch name, ref to check) or (None, None) when git cannot tell."""
    remotes = []
    out = git_run(folder, ["remote"])
    if out and out.returncode == 0:
        found = [line.strip() for line in out.stdout.splitlines() if line.strip()]
        if "origin" in found:
            remotes.append("origin")
        remotes += [r for r in found if r != "origin"]
    for remote in remotes:
        sym = git_run(folder, ["symbolic-ref", "--short", "refs/remotes/%s/HEAD" % remote])
        if sym and sym.returncode == 0:
            name = sym.stdout.strip().split("/", 1)[-1]
            local_ref = "refs/heads/" + name
            res = git_run(folder, ["show-ref", "--verify", "--quiet", local_ref])
            if res and res.returncode == 0:
                return name, local_ref
            return name, "refs/remotes/%s/%s" % (remote, name)
    for name in ("main", "master"):
        ref = "refs/heads/" + name
        res = git_run(folder, ["show-ref", "--verify", "--quiet", ref])
        if res and res.returncode == 0:
            return name, ref
    return None, None


def verdict(fact, line, code):
    print(fact)
    print(line)
    return code


def check_review_bodies(kind, url, state, bodies, head, sha, branch):
    reviews = [body for body in bodies if is_review(body)]
    fact = "%s: %s, %d comments, %d review comments" % (url, state, len(bodies), len(reviews))
    if not head or branch in ("", "HEAD") or head != branch:
        return verdict(fact, "the %s is for branch %s, this is branch %s"
                       % (kind, head or "unknown", branch or "unknown"), PERSON)
    if state == "CLOSED":
        return verdict(fact, "the %s was closed without a merge" % kind, FAIL)
    if not sha or not SHA_RE.match(sha):
        return verdict(fact, "the %s head commit is unknown: open %s and decide" % (kind, url), PERSON)
    if not reviews:
        return verdict(fact, "the %s has no review comment" % kind, FAIL)
    clean = [body for body in reviews if is_risky_none(body)]
    if not clean:
        return verdict(fact, "the review reports risky items; an owner pass is needed", FAIL)
    if not any(names_commit(body, sha) for body in clean):
        return verdict(fact, "the review does not name commit %s" % sha[:7], FAIL)
    if kind == "pull request":
        return verdict(fact, "pull request %s, review comment found" % state.lower(), 0)
    return verdict(fact, "merge request %s, review comment found" % state.lower(), 0)


def check_plain_commit(ws, content, match):
    given = match.group(1)
    resolved = git_run(ws, ["rev-parse", "--verify", given + "^{commit}"])
    if not resolved or resolved.returncode != 0:
        return verdict("ship.md: commit %s; git: not found" % given,
                       "commit %s was not found" % given, FAIL)
    full_sha = resolved.stdout.strip()
    short_sha = full_sha[:7]
    branch_name, ref = default_branch(ws)
    if not branch_name:
        return verdict("ship.md: commit %s; default branch: unknown" % short_sha,
                       "cannot determine the default branch", PERSON)
    ancestor = git_run(ws, ["merge-base", "--is-ancestor", full_sha, ref])
    if not ancestor or ancestor.returncode != 0:
        return verdict("ship.md: commit %s; not on %s" % (short_sha, branch_name),
                       "commit %s is not on default branch %s" % (short_sha, branch_name), FAIL)
    review_text = content[:match.start()] + content[match.end():]
    if not is_review(review_text):
        return verdict("ship.md: commit %s on %s; no review" % (short_sha, branch_name),
                       "commit %s has no review comment" % short_sha, FAIL)
    if not is_risky_none(review_text):
        return verdict("ship.md: commit %s on %s; risky items" % (short_sha, branch_name),
                       "the review reports risky items; an owner pass is needed", FAIL)
    if not names_commit(review_text, full_sha):
        return verdict("ship.md: commit %s on %s; review names no matching commit" % (short_sha, branch_name),
                       "the review does not name commit %s" % short_sha, FAIL)
    return verdict("commit %s: on %s, review comment found" % (short_sha, branch_name),
                   "commit %s on %s, review comment found" % (short_sha, branch_name), 0)


def main():
    path = os.path.join(sys.argv[2], "ship.md")
    if not os.path.isfile(path):
        return verdict("ship.md: not found", "ship.md names no pull request link", FAIL)
    with open(path, encoding="utf-8", errors="replace") as handle:
        content = handle.read()
    ws = sys.argv[1]  # the workspace, inside the session root's repository

    gh_match = GH_LINK.search(content)
    if gh_match:
        url = gh_match.group(0)
        gh = shutil.which("gh")
        if gh is None:
            return verdict("ship.md: %s; gh: not on PATH" % url,
                           "gh is missing: open %s and decide" % url, PERSON)
        try:
            state, bodies, head, sha = read_pull_request(gh, url)
        except ValueError as error:
            return verdict("ship.md: %s; gh: no answer" % url,
                           "gh could not read %s: %s" % (url, error), PERSON)
        return check_review_bodies("pull request", url, state, bodies, head, sha, current_branch(ws))

    gl_match = GL_LINK.search(content)
    if gl_match:
        url = gl_match.group(0)
        host, project_path, iid = gl_match.group(1), gl_match.group(2), gl_match.group(3)
        glab = shutil.which("glab")
        if glab is None:
            return verdict("ship.md: %s; glab: not on PATH" % url,
                           "glab is missing: open %s and decide" % url, PERSON)
        try:
            state, bodies, head, sha = read_merge_request(glab, host, project_path, iid)
        except ValueError as error:
            return verdict("ship.md: %s; glab: no answer" % url,
                           "glab could not read %s: %s" % (url, error), PERSON)
        return check_review_bodies("merge request", url, state, bodies, head, sha, current_branch(ws))

    unknown_match = UNKNOWN_LINK.search(content)
    if unknown_match:
        url = unknown_match.group(0)
        host = unknown_match.group(1)
        return verdict("ship.md: %s; host %s not supported" % (url, host),
                       "unknown host %s: open %s and decide" % (host, url), PERSON)

    commit_match = COMMIT_LINE.search(content)
    if commit_match:
        return check_plain_commit(ws, content, commit_match)

    return verdict("ship.md: no pull request link", "ship.md names no pull request link", FAIL)


if __name__ == "__main__":
    sys.exit(main())
