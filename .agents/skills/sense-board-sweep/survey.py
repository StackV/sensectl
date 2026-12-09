#!/usr/bin/env python3
"""Prints one block per open specs/ effort: age, open tasks, spec status, cited commits and issues.

Usage: survey.py [--base REF] [--branches] [EFFORT ...]

An effort is open until its spec.md has a closed status (`implemented`, `deferred`, or `withdrawn`). Its age is the days
since the last commit under `specs/<slug>/`, or zero when that directory has working-tree changes; 30 days with neither
makes it stale. A task is open when it has no `resolution` key. Every hex string in the effort's Markdown that names a
commit is listed with whether it is on the base ref (default `origin/main`). Fetch first; the check reads only local
refs.

Without --branches the survey reads the current checkout, uncommitted changes included. With --branches it reads every
local and origin branch instead: each effort is shown once, as it stands on the branch whose last commit under
`specs/<slug>/` is newest, and is left out when its spec is closed there. Branches holding a different version of it are
listed.

Frontmatter is read with the parser in specs/check.py, which also validates it in CI.
"""
import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "specs"))
from check import CLOSED_SPEC_STATUSES, parse_frontmatter  # noqa: E402

STALE_DAYS = 30
SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
ISSUE = re.compile(r"(?<![\w/])(?:StackV/sensectl)?#(\d{1,5})\b")


def git(*args, stdin=None, cwd=None):
    return subprocess.run(["git", *args], input=stdin, capture_output=True, text=True, cwd=cwd)


def repo_root():
    out = git("rev-parse", "--show-toplevel")
    if out.returncode != 0:
        sys.exit("survey.py: not inside a git checkout")
    return Path(out.stdout.strip())


def parse_meta(text):
    """Returns (frontmatter map, error message); the map is empty when the frontmatter is invalid."""
    try:
        return parse_frontmatter(text), None
    except ValueError as error:
        return {}, str(error)


def read_meta(path):
    """parse_meta for a file; a missing file reads as invalid."""
    try:
        return parse_meta(path.read_text(encoding="utf-8"))
    except OSError as error:
        return {}, str(error)


def is_closed(effort):
    return read_meta(effort / "spec.md")[0].get("status") in CLOSED_SPEC_STATUSES


def open_efforts(root):
    """Every directory under specs/ whose spec is not closed."""
    specs = root / "specs"
    if not specs.is_dir():
        return []
    return [p for p in sorted(specs.iterdir()) if p.is_dir() and p.name != "__pycache__" and not is_closed(p)]


def effort_age(root, effort, now):
    """Days since the last commit under the effort, 0 when it has working-tree changes, None with neither."""
    rel = effort.relative_to(root).as_posix()
    if git("status", "--porcelain", "--untracked-files=all", "--", rel, cwd=root).stdout.strip():
        return 0.0
    stamp = git("log", "-1", "--format=%ct", "--", rel, cwd=root).stdout.strip()
    return max(0.0, (now - int(stamp)) / 86400) if stamp else None


def resolve_commits(candidates, cwd=None):
    """Maps each candidate hex string that names exactly one commit to its full SHA."""
    if not candidates:
        return {}
    ordered = sorted(candidates)
    query = "".join(c + "^{commit}\n" for c in ordered)
    out = git("cat-file", "--batch-check=%(objectname) %(objecttype)", stdin=query, cwd=cwd)
    resolved = {}
    for cand, line in zip(ordered, out.stdout.splitlines()):
        parts = line.split()
        if len(parts) == 2 and parts[1] == "commit":
            resolved[cand] = parts[0]
    return resolved


def summarize(root, name, files, text, age, base):
    """Formats one effort's block from its file paths relative to the effort and the text of its Markdown files."""
    tasks = sorted(f for f in files if f.startswith("tasks/") and f.endswith(".md") and f.count("/") == 1)
    open_tasks = []
    for task in tasks:
        meta, error = parse_meta(text[task])
        if error or "resolution" not in meta:
            open_tasks.append(Path(task).stem + (" (invalid frontmatter)" if error else ""))
    meta, error = parse_meta(text["spec.md"]) if "spec.md" in text else ({}, None)

    if age is None:
        lines = [f"{name}: no commit or working-tree change found"]
    else:
        lines = [f"{name}: {age:.0f}d since last change" + (" (stale)" if age >= STALE_DAYS else "")]
    lines.append(f"  tasks: {len(open_tasks)} open of {len(tasks)}"
                 + (f" ({', '.join(open_tasks)})" if open_tasks else ""))
    if "spec.md" not in text:
        lines.append(f"  no spec.md; files: {', '.join(sorted({f.split('/')[0] for f in files}))}")
    elif error:
        lines.append(f"  spec frontmatter invalid: {error}")
    else:
        lines.append(f"  spec status: {meta.get('status', '(none)')}")
        if "\n## Closure" in text["spec.md"]:
            lines.append("  has a ## Closure section but status is not closed")

    commits = resolve_commits({m for t in text.values() for m in SHA.findall(t)}, cwd=root)
    seen = {}
    for short, full in sorted(commits.items()):
        if full not in seen:
            on_base = git("merge-base", "--is-ancestor", full, base, cwd=root).returncode == 0
            seen[full] = f"{short} {'on' if on_base else 'NOT on'} {base}"
    if seen:
        lines.append("  commits: " + "; ".join(seen.values()))
    issues = {int(n) for t in text.values() for n in ISSUE.findall(t)}
    issues.update(i for i in meta.get("issues", []) if isinstance(i, int))
    if issues:
        lines.append("  issues: " + ", ".join(f"#{n}" for n in sorted(issues)))
    return lines, float("inf") if age is None else age


def survey(root, effort, base, now):
    """The block for an effort in the current checkout."""
    files = [p for p in effort.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    if not files:
        return [f"{effort.name}: empty directory"], float("inf")
    text = {p.relative_to(effort).as_posix(): p.read_text(errors="replace") for p in files if p.suffix == ".md"}
    rel = [p.relative_to(effort).as_posix() for p in files]
    return summarize(root, effort.name, rel, text, effort_age(root, effort, now), base)


def branch_refs(root):
    """Short names of every local and origin branch, without symbolic refs such as origin/HEAD."""
    out = git("for-each-ref", "--format=%(refname:short) %(symref)", "refs/heads", "refs/remotes/origin", cwd=root)
    return [line.split()[0] for line in out.stdout.splitlines() if len(line.split()) == 1]


def effort_versions(root, refs):
    """Maps each effort slug to {tree id: [refs holding that version]}."""
    versions = {}
    for ref in refs:
        for line in git("ls-tree", ref, "specs/", cwd=root).stdout.splitlines():
            info, path = line.split("\t", 1)
            _, kind, tree = info.split()
            slug = path[len("specs/"):]
            if kind == "tree" and slug != "__pycache__":
                versions.setdefault(slug, {}).setdefault(tree, []).append(ref)
    return versions


def branch_survey(root, refs, base, now, slugs=None):
    """One block per effort open on the branch holding its newest version, oldest change first."""
    blocks = []
    for slug, by_tree in sorted(effort_versions(root, refs).items()):
        if slugs is not None and slug not in slugs:
            continue
        dated = []
        for tree, holders in by_tree.items():
            shown = base if base in holders else holders[0]
            stamp = git("log", "-1", "--format=%ct", shown, "--", f"specs/{slug}", cwd=root).stdout.strip()
            dated.append((int(stamp) if stamp else 0, tree, shown))
        dated.sort(key=lambda d: d[0], reverse=True)
        stamp, tree, shown = dated[0]

        files = git("ls-tree", "-r", "--name-only", tree, cwd=root).stdout.splitlines()
        files = [f for f in files if "__pycache__/" not in f]
        text = {f: git("cat-file", "-p", f"{tree}:{f}", cwd=root).stdout for f in files if f.endswith(".md")}
        if parse_meta(text.get("spec.md", ""))[0].get("status") in CLOSED_SPEC_STATUSES:
            continue
        age = max(0.0, (now - stamp) / 86400) if stamp else None
        lines, key = summarize(root, slug, files, text, age, base)
        lines.insert(1, f"  branch: {shown}")
        others = sorted(ref for _, other, _ in dated[1:] for ref in by_tree[other])
        if others:
            listed = others[:5] + ([f"{len(others) - 5} more"] if len(others) > 5 else [])
            lines.insert(2, "  other versions on: " + ", ".join(listed))
        blocks.append((lines, key))
    return sorted(blocks, key=lambda b: -b[1])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--branches", action="store_true", help="read every local and origin branch, not the checkout")
    parser.add_argument("efforts", nargs="*", help="effort names or paths; default every open effort")
    args = parser.parse_args()

    if git("rev-parse", "--verify", "--quiet", args.base).returncode != 0:
        sys.exit(f"survey.py: base ref {args.base} does not resolve")
    root = repo_root()
    now = time.time()
    if args.branches:
        slugs = {Path(e.rstrip("/")).name for e in args.efforts} or None
        blocks = branch_survey(root, branch_refs(root), args.base, now, slugs)
        print("\n".join("\n".join(lines) for lines, _ in blocks))
        return
    if args.efforts:
        efforts = [root / "specs" / Path(e.rstrip("/")).name for e in args.efforts]
        missing = [e.name for e in efforts if not e.is_dir()]
        if missing:
            sys.exit(f"survey.py: no such effort under {root / 'specs'}: {', '.join(missing)}")
    else:
        efforts = open_efforts(root)

    blocks = sorted((survey(root, e, args.base, now) for e in efforts), key=lambda b: -b[1])
    print("\n".join("\n".join(lines) for lines, _ in blocks))


if __name__ == "__main__":
    main()
