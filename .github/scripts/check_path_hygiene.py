#!/usr/bin/env python3
"""Path-hygiene check: keep internal machine names and local paths out of the repo.

Modes
  (default)      CI mode: scan added lines and commit messages in the push/PR range.
  --hook [FILES] pre-commit / pre-push mode: scan the given files (staged content),
                 plus the commit messages of the pushed range when pre-commit
                 provides PRE_COMMIT_FROM_REF / PRE_COMMIT_TO_REF.

Patterns: a generic path/host regex, plus an optional private denylist that lives
OUTSIDE the repo: the LEAK_DENYLIST environment variable (CI secret, newline
separated) or a file given by LEAK_DENYLIST_FILE (default ~/.config/leak-denylist.txt).
Output prints only file:line (or commit:line) and the kind of match, never the
matched text, so denylist entries are never echoed.
"""

import os
import re
import subprocess
import sys

GENERIC = re.compile(
    r"([A-Za-z]:\\Users\\|[A-Za-z]:\\ghaz|/home/[a-z]|/Users/[A-Za-z]|/mnt/|/media/"
    r"|/workspace/|OneDrive|Dropbox|Google Drive|Host ?name:|@[a-z0-9-]+\.local)",
    re.IGNORECASE,
)

# Files that document the patterns themselves are exempt.
EXEMPT = {
    ".github/scripts/check_path_hygiene.py",
    ".github/workflows/path-hygiene.yml",
    ".cursor/rules/no-machine-paths.mdc",
    "AGENTS.md",
}

ZERO = "0" * 40


def git(*args, check=True):
    p = subprocess.run(["git", *args], capture_output=True, check=False)
    if check and p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace"))
    return p.stdout


def load_denylist():
    entries = []
    env = os.environ.get("LEAK_DENYLIST", "")
    path = os.environ.get("LEAK_DENYLIST_FILE") or os.path.expanduser(
        "~/.config/leak-denylist.txt"
    )
    text = env
    if os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as fh:
            text += "\n" + fh.read()
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            entries.append(line.lower())
    return entries


DENY = load_denylist()


def hits(text):
    kinds = []
    if GENERIC.search(text):
        kinds.append("generic path/host pattern")
    low = text.lower()
    if any(e in low for e in DENY):
        kinds.append("private denylist entry")
    return kinds


def scan_lines(label, lines, findings):
    for no, line in lines:
        for k in hits(line):
            findings.append(f"{label}:{no}: {k}")


def decode(b):
    if b"\0" in b[:8000]:
        return None  # binary
    return b.decode("utf-8", "replace")


def scan_diff(base, head, findings):
    raw = git(
        "diff", "--no-color", "--no-ext-diff", "-U0", "--diff-filter=ACMR", base, head
    )
    text = raw.decode("utf-8", "replace")
    path, lineno = None, 0
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            path = None
            continue
        if line.startswith("+++ "):
            p = line[4:]
            path = None if p == "/dev/null" else p.removeprefix("b/")
            if path and path.startswith('"'):
                path = path.strip('"')
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            lineno = int(m.group(1)) if m else 0
            continue
        if path is None or path in EXEMPT:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            scan_lines(path, [(lineno, line[1:])], findings)
            lineno += 1


def scan_commits(base, head, findings):
    rng = f"{base}..{head}" if base else head
    out = git("log", "--format=%H%x1f%B%x1e", rng).decode("utf-8", "replace")
    for rec in out.split("\x1e"):
        rec = rec.strip("\n")
        if not rec or "\x1f" not in rec:
            continue
        sha, msg = rec.split("\x1f", 1)
        scan_lines("commit " + sha[:10], list(enumerate(msg.splitlines(), 1)), findings)


def have(rev):
    return (
        subprocess.run(
            ["git", "cat-file", "-e", rev + "^{commit}"],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def ci_range():
    import json

    ev_name = os.environ.get("GITHUB_EVENT_NAME", "")
    ev_path = os.environ.get("GITHUB_EVENT_PATH", "")
    ev = {}
    if ev_path and os.path.isfile(ev_path):
        with open(ev_path, encoding="utf-8") as fh:
            ev = json.load(fh)
    head = os.environ.get("GITHUB_SHA", "HEAD")
    if ev_name in ("pull_request", "pull_request_target"):
        pr = ev["pull_request"]
        base, head = pr["base"]["sha"], pr["head"]["sha"]
    elif ev_name == "push":
        base, head = ev.get("before", ""), ev.get("after", head)
        if head == ZERO:
            return None  # branch deletion
        if base == ZERO or not have(base):
            base = None
    else:
        base = None
    if base is None:
        # New branch or manual run: compare with the merge-base against the default branch.
        default = (ev.get("repository") or {}).get("default_branch") or "main"
        for ref in (f"origin/{default}", default):
            if have(ref):
                mb = git("merge-base", ref, head, check=False).decode().strip()
                if mb and mb != head:
                    base = mb
                elif mb == head:
                    return (head + "~1" if have(head + "~1") else None, head)
                break
        if base is None:
            base = (
                head + "~1"
                if have(head + "~1")
                else git("hash-object", "-t", "tree", "/dev/null").decode().strip()
            )
    return base, head


def main(argv):
    findings = []
    if argv and argv[0] == "--hook":
        for f in argv[1:]:
            f_norm = f.replace(os.sep, "/")
            if f_norm in EXEMPT or not os.path.isfile(f):
                continue
            staged = subprocess.run(
                ["git", "show", ":" + f_norm], capture_output=True, check=False
            )
            if staged.returncode == 0:
                data = staged.stdout
            else:
                with open(f, "rb") as fh:
                    data = fh.read()
            txt = decode(data)
            if txt is None:
                continue
            scan_lines(f_norm, list(enumerate(txt.splitlines(), 1)), findings)
        a, b = (
            os.environ.get("PRE_COMMIT_FROM_REF"),
            os.environ.get("PRE_COMMIT_TO_REF"),
        )
        if a and b and b != ZERO:
            scan_commits(None if a == ZERO or not have(a) else a, b, findings)
    else:
        rng = ci_range()
        if rng is None:
            print("path-hygiene: nothing to scan")
            return 0
        base, head = rng
        scan_diff(base, head, findings)
        scan_commits(base, head, findings)
    if findings:
        print("path-hygiene: potential internal machine name / local path found:")
        for f in findings:
            print("  " + f)
        print(
            "Remove the machine-specific text (use env vars, relative paths or placeholders) and rebuild the commit if it is already committed."
        )
        return 1
    print("path-hygiene: clean" + ("" if DENY else " (no private denylist configured)"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
