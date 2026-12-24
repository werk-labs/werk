#!/usr/bin/env python3
"""Check 05_ship of the software kit: verifies a GitHub PR (via gh), a GitLab MR (via glab),
or a plain commit on the default branch, with a passing review bound to the exact commit.

    python3 -I checks/05_ship.py WORKSPACE RUN_FOLDER

Prints one fact line (what it read), then the verdict line (the reason ws check stores).
Exits 0 on a pass, 1 on a fail, 4 when a person decides (missing/failing CLI, unknown host,
repository mismatch, another branch, or unknown head commit).
Standard library only, so a copy works as a workspace kit.py.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse

FAIL = 1
PERSON = 4
URL_TOKEN = re.compile(r"https?://[^\s<>()\[\]`\"']+")
GH_PATH = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([0-9]+)$")
GL_PATH = re.compile(r"^/([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)/-/merge_requests/([0-9]+)$")
PR_MR_PATH = re.compile(
    r"(?:/-/merge_requests/|/merge_requests/|/pull-requests/|/pullrequest/|/pulls/|/pull/|/mr/|/pr/)[0-9]+(?:/|$)",
    re.IGNORECASE,
)
DECLARED_URL_LINE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(?:pull request|merge request|review|pr|mr):[ \t]*(.+?)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
MD_LINK_RE = re.compile(
    r"\[[^\]]*\]\(<?(https?://[^>\s)]+)>?(?:\s+[\"'][^\"']*[\"'])?\)",
    re.IGNORECASE,
)
SHIP_COMMIT_LINE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?commit:[ \t]*`?([0-9a-fA-F]{7,40})`?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
REVIEWED_COMMIT_ONLY_LINE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?reviewed[ -]commit:[ \t]*`?([0-9a-fA-F]+)`?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
SCP_REMOTE = re.compile(r"^(?:[^@/\s]+@)?([A-Za-z0-9_.-]+):(.+)$")
RISKY = re.compile(r"^Risky: (none|[0-9]+ items?)$")
RISKY_NONE = re.compile(r"^Risky: none$")
FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
TIMEOUT = 60
GL_PER_PAGE = 100
GL_MAX_PAGES = 100
UNEXPECTED = "unexpected answer"


def _normalize_lines(text):
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def last_nonblank_line(body):
    lines = [line.rstrip() for line in _normalize_lines(body).splitlines() if line.strip()]
    return lines[-1] if lines else ""


def is_review(body):
    """The last non-blank line, spaces at its end dropped and none at its start, is the Risky line."""
    line = last_nonblank_line(body)
    return bool(line) and bool(RISKY.match(line))


def is_risky_none(body):
    """True when the last non-blank line is exactly 'Risky: none'."""
    line = last_nonblank_line(body)
    return bool(line) and bool(RISKY_NONE.match(line))


def review_names_commit(body, sha, require_reviewed_label=True):
    """True when body has an explicit Reviewed commit field containing the exact full SHA."""
    if not sha or not FULL_SHA_RE.match(sha):
        return False
    found = [match.lower() for match in REVIEWED_COMMIT_ONLY_LINE.findall(_normalize_lines(body))]
    return bool(found) and len(set(found)) == 1 and found[0] == sha.lower()


def parse_iso_timestamp(value):
    """Parse an ISO-8601 timestamp into a timezone-aware datetime, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # Python 3.9 accepts up to 6 fractional-second digits.
    match = re.match(r"^([^.]+\.)([0-9]+)(.*)$", text)
    if match and len(match.group(2)) > 6:
        text = match.group(1) + match.group(2)[:6] + match.group(3)
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def ordered_reviews(entries):
    """Return review bodies ordered oldest to newest.

    entries is a list of (body, created_at_str_or_None). When every review entry has a
    parseable timestamp, sort by timestamp (preserving list order for ties). Otherwise
    keep the list order (oldest to newest).
    """
    reviews = [(idx, body, parse_iso_timestamp(ts))
               for idx, (body, ts) in enumerate(entries) if is_review(body)]
    if reviews and all(ts is not None for _, _, ts in reviews):
        reviews.sort(key=lambda item: (item[2], item[0]))
    return [body for _, body, _ in reviews]


def _normalize_repo_path(path):
    cleaned = (path or "").strip("/")
    if cleaned.lower().endswith(".git"):
        cleaned = cleaned[:-4]
    return cleaned.lower()


def _normalize_host(hostname, scheme, port):
    host = (hostname or "").lower()
    if port is not None:
        default = {"https": 443, "http": 80, "ssh": 22}.get(scheme)
        if port != default:
            return "%s:%d" % (host, port)
    return host


def _parse_url_parts(raw_url):
    """(scheme, host_with_port, raw_hostname, port, path, query, fragment) or None."""
    try:
        parts = urllib.parse.urlsplit(raw_url)
        port = parts.port
    except ValueError:
        return None
    if not parts.scheme or not parts.hostname:
        return None
    scheme = parts.scheme.lower()
    raw_host = parts.hostname.lower()
    host = _normalize_host(raw_host, scheme, port)
    return scheme, host, raw_host, port, parts.path or "", parts.query or "", parts.fragment or ""


def parse_remote_repo(url):
    """(normalized host, normalized repo path) from a git remote URL, or None."""
    if not isinstance(url, str):
        return None
    text = url.strip()
    if "://" in text:
        parts = _parse_url_parts(text)
        if parts is None or parts[0] not in ("https", "http", "ssh", "git"):
            return None
        repo_path = _normalize_repo_path(parts[4])
        return (parts[1], repo_path) if repo_path else None
    match = SCP_REMOTE.match(text)
    if match:
        repo_path = _normalize_repo_path(match.group(2))
        return (match.group(1).lower(), repo_path) if repo_path else None
    return None


def parse_forge_url(url):
    """(kind, host, repo_path, number) for an exact GitHub PR or GitLab MR URL, or None."""
    parts = _parse_url_parts(url)
    if parts is None:
        return None
    scheme, host, raw_host, port, path, query, fragment = parts
    if scheme != "https" or port not in (None, 443) or query or fragment:
        return None
    if raw_host == "github.com":
        match = GH_PATH.fullmatch(path)
        if match:
            repo_path = ("%s/%s" % (match.group(1), match.group(2))).lower()
            return ("pull request", host, repo_path, match.group(3))
    elif raw_host == "gitlab.com":
        match = GL_PATH.fullmatch(path)
        if match:
            return ("merge request", host, match.group(1).lower(), match.group(2))
    return None


def _clean_url_token(token):
    return token.rstrip(".,;:")


def _classify_shipping_target(content):
    """Return a tuple describing the shipping target in content, or None.

    Possible tuples:
      ("github", url, repo_path, number)
      ("gitlab", url, host, project_path, iid)
      ("unknown", url, host)
    """
    unknown = None
    first_known = None

    def consider(raw, declared=False):
        nonlocal unknown, first_known
        url = _clean_url_token(raw)
        parts = _parse_url_parts(url)
        if parts is None:
            return
        scheme, host, raw_host, port, path, query, fragment = parts
        forge = parse_forge_url(url)
        if forge is not None:
            kind, _, repo_path, number = forge
            if kind == "pull request" and first_known is None:
                first_known = ("github", url, repo_path, number)
            elif kind == "merge request" and first_known is None:
                first_known = ("gitlab", url, host, path.split("/-/merge_requests/", 1)[0].strip("/"), number)
            return
        # Known hosts with default https port and malformed paths stay handled as "no PR link"
        # unless explicitly on a declared shipping line without a PR/MR path.
        is_known_origin = (scheme == "https" and port in (None, 443)
                           and raw_host in ("github.com", "gitlab.com"))
        if is_known_origin and not query and not fragment:
            if declared:
                # e.g. "Pull request: https://github.com/acme/shop/issues/12"
                return
            return
        if declared or PR_MR_PATH.search(path):
            if unknown is None:
                unknown = ("unknown", url, host)

    normalized = _normalize_lines(content)
    for line_match in DECLARED_URL_LINE.finditer(normalized):
        line_value = line_match.group(1)
        md_urls = [m.group(1) for m in MD_LINK_RE.finditer(line_value)]
        if md_urls:
            for md_url in md_urls:
                consider(md_url, declared=True)
        for token_match in URL_TOKEN.finditer(line_value):
            consider(token_match.group(0), declared=True)
    for token_match in URL_TOKEN.finditer(normalized):
        consider(token_match.group(0), declared=False)

    if unknown is not None:
        return unknown
    return first_known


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
    """(state, entries, head branch, head sha, returned url), or raises ValueError."""
    data = run_json(gh, ["pr", "view", url, "--json", "state,comments,headRefName,headRefOid,url"])
    if not isinstance(data, dict):
        raise ValueError(UNEXPECTED)
    state = data.get("state")
    comments = data.get("comments")
    if (not isinstance(state, str) or state not in ("OPEN", "MERGED", "CLOSED")
            or not isinstance(comments, list)
            or not all(isinstance(c, dict) and isinstance(c.get("body"), str) for c in comments)):
        raise ValueError(UNEXPECTED)
    entries = [(c["body"], c.get("createdAt") if isinstance(c.get("createdAt"), str) else None)
               for c in comments]
    head = data.get("headRefName")
    sha = data.get("headRefOid")
    returned_url = data.get("url")
    return (state, entries,
            head if isinstance(head, str) else "",
            sha.strip() if isinstance(sha, str) else "",
            returned_url.strip() if isinstance(returned_url, str) else "")


def read_merge_request(glab, host, project_path, iid):
    """(state, entries, source branch, head sha, web_url), or raises ValueError."""
    encoded = urllib.parse.quote(project_path, safe="")
    mr = run_json(glab, ["api", "--hostname", host,
                         "projects/%s/merge_requests/%s" % (encoded, iid)])
    state_map = {"opened": "OPEN", "merged": "MERGED", "closed": "CLOSED"}
    state = mr.get("state") if isinstance(mr, dict) else None
    if not isinstance(state, str) or state not in state_map:
        raise ValueError(UNEXPECTED)
    entries = []
    seen_ids = set()
    for page in range(1, GL_MAX_PAGES + 1):
        endpoint = ("projects/%s/merge_requests/%s/notes?per_page=%d&order_by=created_at&sort=asc&page=%d"
                    % (encoded, iid, GL_PER_PAGE, page))
        notes = run_json(glab, ["api", "--hostname", host, endpoint])
        if (not isinstance(notes, list)
                or not all(isinstance(n, dict) and isinstance(n.get("body"), str) for n in notes)):
            raise ValueError(UNEXPECTED)
        for note in notes:
            nid = note.get("id")
            if isinstance(nid, (int, str)) and not isinstance(nid, bool):
                if nid in seen_ids:
                    continue
                seen_ids.add(nid)
            if not note.get("system"):
                created = note.get("created_at") if isinstance(note.get("created_at"), str) else None
                entries.append((note["body"], created))
        if len(notes) < GL_PER_PAGE:
            break
    else:
        raise ValueError("too many notes (more than %d pages)" % GL_MAX_PAGES)
    head = mr.get("source_branch")
    sha = mr.get("sha")
    web_url = mr.get("web_url")
    return (state_map[state], entries,
            head if isinstance(head, str) else "",
            sha.strip() if isinstance(sha, str) else "",
            web_url.strip() if isinstance(web_url, str) else "")


def git_run(folder, args):
    try:
        return subprocess.run(["git"] + args, cwd=folder, capture_output=True,
                              text=True, errors="replace", timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None


def git_remotes(folder):
    """Remote names in folder, with origin first if present."""
    out = git_run(folder, ["remote"])
    if not out or out.returncode != 0:
        return []
    found = [line.strip() for line in out.stdout.splitlines() if line.strip()]
    remotes = []
    if "origin" in found:
        remotes.append("origin")
    remotes += [r for r in found if r != "origin"]
    return remotes


def primary_remote_repos(folder):
    """(primary remote name or None, list of normalized (host, repo_path) URLs for it)."""
    remotes = git_remotes(folder)
    if not remotes:
        return None, []
    remote = remotes[0]
    out = git_run(folder, ["remote", "get-url", "--all", remote])
    if not out or out.returncode != 0:
        out = git_run(folder, ["remote", "get-url", remote])
    if not out or out.returncode != 0:
        return remote, []
    repos = []
    for line in out.stdout.splitlines():
        parsed = parse_remote_repo(line)
        if parsed is not None:
            repos.append(parsed)
    return remote, repos


def current_branch(folder):
    """The branch git names in folder; HEAD when it is detached, "" when git cannot say."""
    result = git_run(folder, ["rev-parse", "--abbrev-ref", "HEAD"])
    return result.stdout.strip() if result and result.returncode == 0 else ""


def current_head_sha(folder):
    """The full 40-char HEAD commit SHA in folder, or "" when git cannot say."""
    result = git_run(folder, ["rev-parse", "--verify", "HEAD"])
    if not result or result.returncode != 0:
        return ""
    sha = result.stdout.strip().lower()
    return sha if FULL_SHA_RE.match(sha) else ""


def default_branch(folder):
    """(branch name, ref to check) or (None, None) when git cannot tell.

    When any remote exists, only the single shipping remote's authoritative default ref
    (refs/remotes/<remote>/HEAD) is trusted; local branch names and other remotes are never guessed.
    """
    remotes = git_remotes(folder)
    if remotes:
        remote = remotes[0]
        sym = git_run(folder, ["symbolic-ref", "--short", "refs/remotes/%s/HEAD" % remote])
        if sym and sym.returncode == 0:
            target = sym.stdout.strip()
            if "/" in target:
                target_remote, name = target.split("/", 1)
                if target_remote == remote:
                    remote_ref = "refs/remotes/%s/%s" % (remote, name)
                    res = git_run(folder, ["show-ref", "--verify", "--quiet", remote_ref])
                    if res and res.returncode == 0:
                        return name, remote_ref
        return None, None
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


def _verify_forge_identity(ws, kind, declared_url, returned_url):
    """None when the declared and returned forge URLs match the repository remote, else (fact, msg)."""
    declared = parse_forge_url(declared_url)
    if declared is None:
        return ("ship.md: %s; unsupported URL" % declared_url,
                "unsupported %s URL %s" % (kind, declared_url))
    _, host, repo_path, number = declared
    if returned_url:
        returned = parse_forge_url(returned_url)
        if returned is None or returned != declared:
            return ("ship.md: %s; forge returned %s" % (declared_url, returned_url),
                    "the %s URL %s does not match %s" % (kind, returned_url, declared_url))
    remote, repos = primary_remote_repos(ws)
    target = (host.lower(), repo_path.lower())
    if target not in repos:
        have = ", ".join("%s/%s" % pair for pair in repos) if repos else "none"
        return ("ship.md: %s; remote %s: %s" % (declared_url, remote or "none", have),
                "the %s is for repository %s/%s, this repository remote is %s"
                % (kind, host, repo_path, have))
    return None


def check_review_bodies(kind, url, state, entries, head, sha, branch, local_sha):
    reviews = ordered_reviews(entries)
    fact = "%s: %s, %d comments, %d review comments" % (url, state, len(entries), len(reviews))
    if not head or branch in ("", "HEAD") or head != branch:
        return verdict(fact, "the %s is for branch %s, this is branch %s"
                       % (kind, head or "unknown", branch or "unknown"), PERSON)
    if state == "CLOSED":
        return verdict(fact, "the %s was closed without a merge" % kind, FAIL)
    if not sha or not FULL_SHA_RE.match(sha):
        return verdict(fact, "the %s head commit is unknown: open %s and decide" % (kind, url), PERSON)
    if not local_sha or not FULL_SHA_RE.match(local_sha):
        return verdict(fact, "local HEAD commit is unknown: open %s and decide" % url, PERSON)
    if sha.lower() != local_sha.lower():
        return verdict(fact, "the %s head commit %s does not match local HEAD %s"
                       % (kind, sha[:7], local_sha[:7]), FAIL)
    if not reviews:
        return verdict(fact, "the %s has no review comment" % kind, FAIL)
    latest = reviews[-1]
    if not is_risky_none(latest):
        return verdict(fact, "the review reports risky items; an owner pass is needed", FAIL)
    if not review_names_commit(latest, sha, require_reviewed_label=True):
        return verdict(fact, "the review does not name commit %s" % sha[:7], FAIL)
    if kind == "pull request":
        return verdict(fact, "pull request %s, review comment found" % state.lower(), 0)
    return verdict(fact, "merge request %s, review comment found" % state.lower(), 0)


def check_plain_commit(ws, content, matches):
    content = _normalize_lines(content)
    values = [m.group(1).lower() for m in matches]
    if len(set(values)) != 1:
        return verdict("ship.md: multiple conflicting commit lines",
                       "ship.md names conflicting commits", FAIL)
    match = matches[0]
    given = match.group(1)
    resolved = git_run(ws, ["rev-parse", "--verify", given + "^{commit}"])
    if not resolved or resolved.returncode != 0:
        return verdict("ship.md: commit %s; git: not found" % given,
                       "commit %s was not found" % given, FAIL)
    full_sha = resolved.stdout.strip().lower()
    short_sha = full_sha[:7]
    local_sha = current_head_sha(ws)
    if not local_sha or not FULL_SHA_RE.match(local_sha):
        return verdict("ship.md: commit %s; local HEAD: unknown" % short_sha,
                       "local HEAD commit is unknown: decide by hand", PERSON)
    if full_sha != local_sha.lower():
        return verdict("ship.md: commit %s; local HEAD is %s" % (short_sha, local_sha[:7]),
                       "commit %s does not match local HEAD %s" % (short_sha, local_sha[:7]), FAIL)
    branch_name, ref = default_branch(ws)
    if not branch_name:
        return verdict("ship.md: commit %s; default branch: unknown" % short_sha,
                       "cannot determine the default branch", PERSON)
    ancestor = git_run(ws, ["merge-base", "--is-ancestor", full_sha, ref])
    if not ancestor or ancestor.returncode != 0:
        return verdict("ship.md: commit %s; not on %s" % (short_sha, branch_name),
                       "commit %s is not on default branch %s" % (short_sha, branch_name), FAIL)
    review_text = SHIP_COMMIT_LINE.sub("", content)
    if not is_review(review_text):
        return verdict("ship.md: commit %s on %s; no review" % (short_sha, branch_name),
                       "commit %s has no review comment" % short_sha, FAIL)
    if not is_risky_none(review_text):
        return verdict("ship.md: commit %s on %s; risky items" % (short_sha, branch_name),
                       "the review reports risky items; an owner pass is needed", FAIL)
    if not review_names_commit(review_text, full_sha, require_reviewed_label=True):
        return verdict("ship.md: commit %s on %s; review names no matching commit" % (short_sha, branch_name),
                       "the review does not name commit %s" % short_sha, FAIL)
    return verdict("commit %s: on %s, review comment found" % (short_sha, branch_name),
                   "commit %s on %s, review comment found" % (short_sha, branch_name), 0)


def main():
    path = os.path.join(sys.argv[2], "ship.md")
    if not os.path.isfile(path):
        return verdict("ship.md: not found", "ship.md names no pull request link", FAIL)
    with open(path, encoding="utf-8", errors="replace") as handle:
        content = _normalize_lines(handle.read())
    ws = sys.argv[1]  # the workspace, inside the session root's repository

    target = _classify_shipping_target(content)
    if target is not None:
        kind = target[0]
        if kind == "unknown":
            url, host = target[1], target[2]
            return verdict("ship.md: %s; host %s not supported" % (url, host),
                           "unknown host %s: open %s and decide" % (host, url), PERSON)
        if kind == "github":
            url = target[1]
            gh = shutil.which("gh")
            if gh is None:
                return verdict("ship.md: %s; gh: not on PATH" % url,
                               "gh is missing: open %s and decide" % url, PERSON)
            try:
                state, entries, head, sha, returned_url = read_pull_request(gh, url)
            except ValueError as error:
                return verdict("ship.md: %s; gh: no answer" % url,
                               "gh could not read %s: %s" % (url, error), PERSON)
            mismatch = _verify_forge_identity(ws, "pull request", url, returned_url)
            if mismatch is not None:
                return verdict(mismatch[0], mismatch[1], PERSON)
            return check_review_bodies("pull request", url, state, entries, head, sha,
                                       current_branch(ws), current_head_sha(ws))
        if kind == "gitlab":
            url, host, project_path, iid = target[1], target[2], target[3], target[4]
            glab = shutil.which("glab")
            if glab is None:
                return verdict("ship.md: %s; glab: not on PATH" % url,
                               "glab is missing: open %s and decide" % url, PERSON)
            try:
                state, entries, head, sha, web_url = read_merge_request(glab, host, project_path, iid)
            except ValueError as error:
                return verdict("ship.md: %s; glab: no answer" % url,
                               "glab could not read %s: %s" % (url, error), PERSON)
            mismatch = _verify_forge_identity(ws, "merge request", url, web_url)
            if mismatch is not None:
                return verdict(mismatch[0], mismatch[1], PERSON)
            return check_review_bodies("merge request", url, state, entries, head, sha,
                                       current_branch(ws), current_head_sha(ws))

    commit_matches = list(SHIP_COMMIT_LINE.finditer(content))
    if commit_matches:
        return check_plain_commit(ws, content, commit_matches)

    return verdict("ship.md: no pull request link", "ship.md names no pull request link", FAIL)


if __name__ == "__main__":
    sys.exit(main())
