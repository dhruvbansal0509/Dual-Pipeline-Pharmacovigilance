"""
Privacy check for a folder tree.   py check_privacy.py [folder]      (default: current folder)

Reports FILE NAMES (and line numbers) only, never file contents or secret values.  Exit code 1 if there are findings.
  1. files under a data/ or recon/ folder that the .gitignore rules do NOT ignore (so git would track them);
  2. files with the text PV_SALT, then '=', then a value of 16+ non-space characters
       - spaces and quotes around '=' are allowed (PowerShell, cmd, bash, .env, Python);
       - values starting with < $ % { are placeholders and are not flagged;
       - in a file that .gitignore does NOT ignore: FINDING (exit 1); in an ignored file (.env): NOTE only;
  3. raw_cache folders outside data/.

The .gitignore reader is deliberately simple: blank/# lines skipped, '!' lines skipped (counted in a NOTE),
trailing '/' = folder rule, a '/' inside the pattern anchors it to the root, * ? [..] ** supported.
It is NOT `git ls-files`: files already committed or force-added are not seen.  Only <folder>/.gitignore is read.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "__pycache__", "node_modules", ".pytest_cache"}
MAX_BYTES = 5 * 1024 * 1024
SALT_RE = re.compile(r"PV_SALT[\"']?\]?\s*=\s*([\"']?)(\S+)")
PLACEHOLDER_START = "<$%{"


class Rule:
    def __init__(self, rx, dir_only, anchored):
        self.rx, self.dir_only, self.anchored = rx, dir_only, anchored


def glob_to_re(pat: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?"); i += 3
        elif pat.startswith("**", i):
            out.append(".*"); i += 2
        elif pat[i] == "*":
            out.append("[^/]*"); i += 1
        elif pat[i] == "?":
            out.append("[^/]"); i += 1
        elif pat[i] == "[" and "]" in pat[i + 2:]:
            j = pat.index("]", i + 2)
            body = pat[i + 1:j]
            out.append("[" + ("^" + body[1:] if body.startswith("!") else body) + "]"); i = j + 1
        else:
            out.append(re.escape(pat[i])); i += 1
    return re.compile("".join(out))


def parse_rules(text: str):
    """-> (rules, number of '!' lines skipped)"""
    rules, neg = [], 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            neg += 1
            continue
        dir_only = line.endswith("/")
        pat = line.rstrip("/")
        anchored = "/" in pat
        rules.append(Rule(glob_to_re(pat.lstrip("/")), dir_only, anchored))
    return rules, neg


def is_ignored(rules, rel: str) -> bool:
    """rel = file path relative to the root, with '/'.  A file is ignored if it or any parent folder matches a rule."""
    parts = rel.split("/")
    for i in range(len(parts)):
        is_dir = i < len(parts) - 1
        target = "/".join(parts[:i + 1])
        for r in rules:
            if r.dir_only and not is_dir:
                continue
            if r.rx.fullmatch(target if r.anchored else parts[i]):
                return True
    return False


def salt_lines(path: Path):
    """Line numbers where a non-placeholder PV_SALT value of 16+ characters is assigned. Values are never returned."""
    try:
        if path.stat().st_size > MAX_BYTES:
            return []
        with open(path, "rb") as f:
            if b"\0" in f.read(2048):
                return []
        hits = []
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f, 1):
                for m in SALT_RE.finditer(line.rstrip("\r\n")):
                    q, val = m.group(1), m.group(2)
                    if q and val.endswith(q):
                        val = val[:-1]
                    if val and val[0] not in PLACEHOLDER_START and len(val) >= 16:
                        hits.append(n)
                        break
        return hits
    except OSError:
        return []


def scan(root: Path):
    """-> (findings, notes); each item is (kind, relative path, line number or None)"""
    gi = root / ".gitignore"
    rules, neg = parse_rules(gi.read_text(encoding="utf-8", errors="replace")) if gi.is_file() else ([], 0)
    findings, notes, nfiles = [], [], 0
    if not gi.is_file():
        notes.append(("no-.gitignore-found: every file counts as tracked", ".gitignore", None))
    if neg:
        notes.append((f"{neg} '!' line(s) in .gitignore skipped (negation not supported)", ".gitignore", None))
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        dparts = [] if rel_dir == "." else rel_dir.split("/")
        for d in dirnames:
            if d == "raw_cache" and "data" not in dparts:
                findings.append(("raw_cache-folder-outside-data", "/".join(dparts + [d]) + "/", None))
        for fn in sorted(filenames):
            nfiles += 1
            rel = "/".join(dparts + [fn])
            ignored = is_ignored(rules, rel)
            if any(p in ("data", "recon") for p in dparts) and not ignored:
                findings.append(("not-ignored-under-data-or-recon", rel, None))
            for n in salt_lines(Path(dirpath) / fn):
                (notes if ignored else findings).append(
                    ("PV_SALT-value-in-ignored-file (expected for .env)" if ignored else "PV_SALT-value-in-tracked-file", rel, n))
    return findings, notes, nfiles


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = Path(argv[0] if argv else ".").resolve()
    if not root.is_dir():
        print(f"error: not a folder: {argv[0] if argv else '.'}")
        return 2
    findings, notes, nfiles = scan(root)
    for kind, rel, n in notes:
        print(f"NOTE     {kind}: {rel}{':' + str(n) if n else ''}")
    for kind, rel, n in findings:
        print(f"FINDING  {kind}: {rel}{':' + str(n) if n else ''}")
    print(f"scanned {nfiles} files. RESULT: {'FAIL' if findings else 'PASS'} ({len(findings)} findings, {len(notes)} notes)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
