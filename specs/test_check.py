import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check  # noqa: E402


def doc(*lines):
    return "\n".join(("---",) + lines + ("---", "", "# Title", ""))


class ParseTest(unittest.TestCase):
    def test_flat_keys_scalars_and_integer_lists(self):
        meta = check.parse_frontmatter(doc("status: draft", "issues: [1927, 12]", "blocked_by: []"))
        self.assertEqual(meta, {"status": "draft", "issues": [1927, 12], "blocked_by": []})

    def test_missing_frontmatter_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "no frontmatter"):
            check.parse_frontmatter("# Title\n\nStatus: draft\n")

    def test_unclosed_frontmatter_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "not closed"):
            check.parse_frontmatter("---\nstatus: draft\n\n# Title\n")

    def test_line_without_key_value_form_is_an_error(self):
        for line in ("status draft", "Status: draft", "  nested: x", "- item", "# comment"):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "not a 'key: value' line"):
                check.parse_frontmatter(doc("status: draft", line))

    def test_blank_line_inside_the_block_is_an_error(self):
        with self.assertRaises(ValueError):
            check.parse_frontmatter(doc("status: draft", ""))

    def test_empty_value_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "status: value is empty"):
            check.parse_frontmatter(doc("status:"))

    def test_duplicate_key_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "status: key appears twice"):
            check.parse_frontmatter(doc("status: draft", "status: closed"))

    def test_values_beyond_scalar_and_integer_list_are_errors(self):
        for value in ('"draft"', "'draft'", "{a: 1}", "[a, b]", "[1, [2]]", "[1, 2", "|", ">", "a: b", "draft # note",
                      "dr[a]ft", "draft:"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "status:"):
                check.parse_frontmatter(doc("status: " + value))

    def test_leading_zero_in_integer_list_is_an_error(self):
        for value in ("[01]", "[1, 08]", "[00]"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "leading zero"):
                check.parse_frontmatter(doc("blocked_by: " + value))

    def test_zero_alone_is_not_a_leading_zero(self):
        self.assertEqual(check.parse_frontmatter(doc("blocked_by: [0]")), {"blocked_by": [0]})


class SpecRulesTest(unittest.TestCase):
    def violations(self, *lines):
        return check.check_spec(check.parse_frontmatter(doc(*lines)))

    def assertViolation(self, key, *lines):
        self.assertTrue(any(v.startswith(key + ":") for v in self.violations(*lines)), self.violations(*lines))

    def test_valid_specs_pass(self):
        self.assertEqual(self.violations("status: draft"), [])
        self.assertEqual(self.violations("status: approved", "issues: [1, 2]"), [])

    def test_status_is_required(self):
        self.assertViolation("status", "issues: [1]")

    def test_status_must_be_a_known_value(self):
        self.assertViolation("status", "status: in-progress")

    def test_issues_must_be_an_integer_list(self):
        self.assertViolation("issues", "status: draft", "issues: 1927")

    def test_every_status_value_is_accepted(self):
        for status in ("draft", "approved", "implemented", "deferred", "withdrawn"):
            with self.subTest(status=status):
                self.assertEqual(self.violations("status: " + status), [])

    def test_the_old_closed_form_is_rejected(self):
        self.assertViolation("status", "status: closed")
        self.assertViolation("outcome", "status: implemented", "outcome: merged")

    def test_other_keys_are_rejected(self):
        self.assertViolation("owner", "status: draft", "owner: human")
        self.assertViolation("complexity", "status: draft", "complexity: routine")


class TaskRulesTest(unittest.TestCase):
    def violations(self, *lines):
        return check.check_task(check.parse_frontmatter(doc(*lines)))

    def assertViolation(self, key, *lines):
        self.assertTrue(any(v.startswith(key + ":") for v in self.violations(*lines)), self.violations(*lines))

    def test_valid_tasks_pass(self):
        self.assertEqual(self.violations("complexity: routine"), [])
        self.assertEqual(self.violations("type: research", "complexity: complex", "blocked_by: [1, 3]"), [])

    def test_type_must_be_a_known_value(self):
        self.assertViolation("type", "complexity: routine", "type: grilling")

    def test_complexity_must_be_a_known_value(self):
        self.assertViolation("complexity", "complexity: hard")

    def test_complexity_is_required_on_an_open_task(self):
        self.assertViolation("complexity", "type: task")

    def test_complexity_is_not_required_with_owner_human(self):
        self.assertEqual(self.violations("owner: human", "type: task"), [])

    def test_complexity_is_not_required_once_resolved(self):
        for resolution in ("done", "wontfix", "superseded", "duplicate"):
            self.assertEqual(self.violations("resolution: " + resolution), [])

    def test_blocked_by_must_be_an_integer_list(self):
        self.assertViolation("blocked_by", "complexity: routine", "blocked_by: 1")

    def test_owner_may_only_be_human(self):
        self.assertViolation("owner", "complexity: routine", "owner: agent")

    def test_resolution_must_be_a_known_value(self):
        self.assertViolation("resolution", "resolution: finished")

    def test_claimed_is_rejected(self):
        self.assertIn("claimed: set during a run and never committed", self.violations(
            "complexity: routine", "claimed: sense-implementer"))

    def test_other_keys_are_rejected(self):
        self.assertViolation("status", "complexity: routine", "status: ready-for-agent")


class TreeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_absent_specs_tree_passes(self):
        self.assertEqual(check.check_tree(self.root), [])

    def test_empty_specs_tree_passes(self):
        (self.root / "specs").mkdir()
        self.assertEqual(check.check_tree(self.root), [])

    def test_valid_tree_passes(self):
        self.write("specs/a/spec.md", doc("status: approved"))
        self.write("specs/a/tasks/01-x.md", doc("complexity: routine"))
        self.assertEqual(check.check_tree(self.root), [])

    def test_missing_frontmatter_is_an_error_in_either_file_kind(self):
        self.write("specs/a/spec.md", "# Spec\n")
        self.write("specs/a/tasks/01-x.md", "# Task\n\nStatus: ready-for-agent\n")
        errors = check.check_tree(self.root)
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith("specs/a/spec.md: no frontmatter"))
        self.assertTrue(errors[1].startswith("specs/a/tasks/01-x.md: no frontmatter"))

    def test_violation_names_file_and_key(self):
        self.write("specs/a/spec.md", doc("status: closed"))
        self.assertEqual(len(check.check_tree(self.root)), 1)
        self.assertTrue(check.check_tree(self.root)[0].startswith("specs/a/spec.md: status: must be one of"))

    def test_implemented_or_withdrawn_spec_with_an_open_task_is_an_error(self):
        self.write("specs/a/tasks/01-x.md", doc("resolution: done"))
        self.write("specs/a/tasks/02-y.md", doc("complexity: routine"))
        for status in ("implemented", "withdrawn"):
            with self.subTest(status=status):
                self.write("specs/a/spec.md", doc("status: " + status))
                self.assertEqual(check.check_tree(self.root),
                                 ["specs/a/spec.md: status: %s while tasks have no resolution: 02-y" % status])

    def test_closed_spec_with_every_task_resolved_passes(self):
        self.write("specs/a/tasks/01-x.md", doc("resolution: done"))
        self.write("specs/a/tasks/02-y.md", doc("resolution: wontfix"))
        for status in ("implemented", "withdrawn"):
            with self.subTest(status=status):
                self.write("specs/a/spec.md", doc("status: " + status))
                self.assertEqual(check.check_tree(self.root), [])

    def test_deferred_spec_keeps_its_open_tasks(self):
        self.write("specs/a/spec.md", doc("status: deferred"))
        self.write("specs/a/tasks/01-x.md", doc("complexity: routine"))
        self.assertEqual(check.check_tree(self.root), [])

    def test_only_spec_and_task_files_are_checked(self):
        self.write("specs/a/spec.md", doc("status: draft"))
        self.write("specs/a/research.md", "# Notes\n")
        self.write("specs/a/tasks/notes.txt", "x")
        self.assertEqual(check.check_tree(self.root), [])

    def run_main(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = check.main([str(a) for a in args])
        return code, out.getvalue()

    def test_main_checks_a_named_effort_outside_specs(self):
        draft = self.root / ".scratch" / "d"
        self.write(".scratch/d/spec.md", doc("status: draft"))
        self.write(".scratch/d/tasks/01-x.md", doc("complexity: routine"))
        self.assertEqual(self.run_main(draft), (0, ""))
        self.write(".scratch/d/tasks/02-y.md", doc("complexity: easy"))
        code, out = self.run_main(draft)
        self.assertEqual(code, 1)
        self.assertIn("%s: complexity: must be one of" % (draft / "tasks" / "02-y.md").as_posix(), out)

    def test_main_applies_the_status_rule_to_a_named_effort(self):
        self.write("d/spec.md", doc("status: implemented"))
        self.write("d/tasks/01-x.md", doc("complexity: routine"))
        code, out = self.run_main(self.root / "d")
        self.assertEqual(code, 1)
        self.assertIn("while tasks have no resolution: 01-x", out)

    def test_main_rejects_a_directory_without_a_spec(self):
        (self.root / "notes").mkdir()
        code, out = self.run_main(self.root / "notes")
        self.assertEqual(code, 1)
        self.assertIn("no spec.md", out)

    def test_main_defaults_to_the_repository_specs_tree(self):
        seen = []
        original = check.check_tree
        check.check_tree = lambda root: seen.append(Path(root)) or ["x: y: z"]
        try:
            code, out = self.run_main()
        finally:
            check.check_tree = original
        self.assertTrue((seen[0] / "specs" / "check.py").is_file(), seen)
        self.assertEqual((code, out), (1, "x: y: z\n"))

if __name__ == "__main__":
    unittest.main()
