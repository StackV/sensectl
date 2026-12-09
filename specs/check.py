#!/usr/bin/env python3
"""Validate the frontmatter of specs and their tasks.

Usage: check.py [EFFORT_DIR ...]

With no arguments, checks specs/*/spec.md and specs/*/tasks/*.md; with effort directories, checks those instead, such
as a draft under .scratch/. Checks allowed keys and values for each file kind, integer lists without leading zeros, no
`claimed` key, and no `implemented` or `withdrawn` spec with an unresolved task. Body sections are not checked. Prints
one line per violation naming the file and key, and exits 1 when there is any.

`parse_frontmatter` is shared with the board survey script, which imports it.

Standard library only, Python 3.9 compatible.
"""

import re
import sys
from pathlib import Path

FENCE = "---"
KEY_RE = re.compile(r"^[a-z][a-z_]*$")
INT_RE = re.compile(r"^(0|[1-9][0-9]*)$")
SCALAR_FORBIDDEN_START = set("{}\"'|>&*!%@`#,?-")

SPEC_STATUSES = ("draft", "approved", "implemented", "deferred", "withdrawn")
CLOSED_SPEC_STATUSES = ("implemented", "deferred", "withdrawn")
FULLY_RESOLVED_SPEC_STATUSES = ("implemented", "withdrawn")
TASK_TYPES = ("task", "research")
TASK_COMPLEXITIES = ("routine", "complex")
TASK_RESOLUTIONS = ("done", "wontfix", "superseded", "duplicate")


def _parse_list(key, raw):
    inner = raw[1:-1].strip()
    if not inner:
        return []
    numbers = []
    for item in inner.split(","):
        item = item.strip()
        if not INT_RE.match(item):
            if re.match(r"^[0-9]+$", item):
                raise ValueError("%s: integer '%s' has a leading zero" % (key, item))
            raise ValueError("%s: list item '%s' is not an integer" % (key, item))
        numbers.append(int(item))
    return numbers


def _parse_scalar(key, raw):
    if raw[0] in SCALAR_FORBIDDEN_START or ": " in raw or " #" in raw or raw.endswith(":") or "[" in raw or "]" in raw:
        raise ValueError("%s: value '%s' is not a bare scalar or an integer list" % (key, raw))
    return raw


def parse_frontmatter(text):
    """Return the key/value map of a file's frontmatter, or raise ValueError with a message.

    Frontmatter is flat `key: value` lines between `---` fences at the top of the file. A value is a bare scalar
    (returned as str) or a `[n, n]` list of integers without leading zeros (returned as list of int).
    """
    lines = text.splitlines()
    if not lines or lines[0] != FENCE:
        raise ValueError("no frontmatter block: the file must start with a '---' line")
    try:
        end = lines.index(FENCE, 1)
    except ValueError:
        raise ValueError("frontmatter block is not closed by a '---' line") from None
    result = {}
    for number, line in enumerate(lines[1:end], start=2):
        key, sep, raw = line.partition(":")
        if not sep or not KEY_RE.match(key):
            raise ValueError("line %d: '%s' is not a 'key: value' line" % (number, line))
        raw = raw.strip()
        if not raw:
            raise ValueError("%s: value is empty" % key)
        if key in result:
            raise ValueError("%s: key appears twice" % key)
        if raw.startswith("["):
            if not raw.endswith("]"):
                raise ValueError("%s: list '%s' is not closed" % (key, raw))
            result[key] = _parse_list(key, raw)
        else:
            result[key] = _parse_scalar(key, raw)
    return result


def _check_enum(meta, key, allowed, errors):
    value = meta.get(key)
    if value is None:
        return
    if not isinstance(value, str) or value not in allowed:
        errors.append("%s: must be one of %s" % (key, ", ".join(allowed)))


def _check_int_list(meta, key, errors):
    if key in meta and not isinstance(meta[key], list):
        errors.append("%s: must be a list of integers such as [1, 3]" % key)


def check_spec(meta):
    """Return the violations of a spec.md's parsed frontmatter, as 'key: message' strings."""
    errors = []
    for key in meta:
        if key not in ("status", "issues"):
            errors.append("%s: not an allowed key in spec.md" % key)
    if "status" not in meta:
        errors.append("status: required")
    _check_enum(meta, "status", SPEC_STATUSES, errors)
    _check_int_list(meta, "issues", errors)
    return errors


def check_task(meta):
    """Return the violations of a task file's parsed frontmatter, as 'key: message' strings."""
    errors = []
    for key in meta:
        if key == "claimed":
            errors.append("claimed: set during a run and never committed")
        elif key not in ("type", "complexity", "blocked_by", "owner", "resolution"):
            errors.append("%s: not an allowed key in a task file" % key)
    _check_enum(meta, "type", TASK_TYPES, errors)
    _check_enum(meta, "complexity", TASK_COMPLEXITIES, errors)
    _check_enum(meta, "owner", ("human",), errors)
    _check_enum(meta, "resolution", TASK_RESOLUTIONS, errors)
    _check_int_list(meta, "blocked_by", errors)
    is_open = "resolution" not in meta
    if is_open and meta.get("owner") != "human" and "complexity" not in meta:
        errors.append("complexity: required on an open task without owner: human")
    return errors


def _read(path, is_spec, name):
    """Return (parsed frontmatter or None, violations as 'name: key: message' strings) for one file."""
    try:
        meta = parse_frontmatter(Path(path).read_text(encoding="utf-8"))
    except ValueError as error:
        return None, ["%s: %s" % (name, error)]
    except OSError as error:
        return None, ["%s: cannot read: %s" % (name, error)]
    problems = check_spec(meta) if is_spec else check_task(meta)
    return meta, ["%s: %s" % (name, problem) for problem in problems]


def check_file(path, is_spec, name=None):
    """Return the violations of one file as 'name: key: message' strings; `name` defaults to the path."""
    return _read(path, is_spec, name or str(path))[1]


def check_effort(folder, root=None):
    """Check one effort directory: its spec.md, its tasks/*.md, and the status-against-tasks rule.

    Files are named relative to `root` when given, else as `folder` is written. Any directory works, so a draft under
    .scratch/ can be checked before it moves into specs/.
    """
    folder = Path(folder)

    def name(path):
        return path.relative_to(root).as_posix() if root is not None else path.as_posix()

    errors = []
    spec = folder / "spec.md"
    spec_meta = None
    if spec.is_file():
        spec_meta, problems = _read(spec, True, name(spec))
        errors.extend(problems)
    unresolved = []
    for task in sorted((folder / "tasks").glob("*.md")):
        task_meta, problems = _read(task, False, name(task))
        errors.extend(problems)
        if task_meta is not None and "resolution" not in task_meta:
            unresolved.append(task.stem)
    status = (spec_meta or {}).get("status")
    if status in FULLY_RESOLVED_SPEC_STATUSES and unresolved:
        errors.append("%s: status: %s while tasks have no resolution: %s" % (name(spec), status, ", ".join(unresolved)))
    return errors


def check_tree(root):
    """Check every effort under specs/ in the repository root. A missing tree passes."""
    root = Path(root)
    specs = root / "specs"
    if not specs.is_dir():
        return []
    return [e for folder in sorted(p for p in specs.iterdir() if p.is_dir()) for e in check_effort(folder, root)]


def main(argv=None):
    """With no arguments, check every effort under specs/; otherwise check each effort directory named."""
    argv = sys.argv[1:] if argv is None else argv
    errors = []
    for arg in argv:
        if not (Path(arg) / "spec.md").is_file():
            errors.append("%s: no spec.md; pass an effort directory" % arg)
        else:
            errors.extend(check_effort(Path(arg)))
    if not argv:
        errors = check_tree(Path(__file__).resolve().parent.parent)
    for error in errors:
        print(error)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
