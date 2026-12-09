"""Tests for survey.py: open-task counting, closed specs left out, the spec, issue, and commit lines, git age, and the
branch-wide survey."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import survey

DAY = 86400


def run_git(root, *args, when=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    if when is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = "%d +0000" % when
    subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)


class RepoCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        run_git(self.root, "init", "-q")

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def commit(self, when):
        run_git(self.root, "add", "-A")
        run_git(self.root, "commit", "-q", "-m", "x", when=when)

    def effort(self, slug, status="approved", tasks=()):
        self.write("specs/%s/spec.md" % slug, "---\nstatus: %s\n---\n\n# %s\n" % (status, slug))
        for name, frontmatter in tasks:
            self.write("specs/%s/tasks/%s.md" % (slug, name), "---\n%s\n---\n\n# t\n" % frontmatter)
        return self.root / "specs" / slug


class OpenTasks(RepoCase):
    def test_counts_tasks_without_a_resolution_key(self):
        effort = self.effort("e", tasks=[("01-a", "resolution: wontfix"), ("02-b", "complexity: routine"),
                                          ("03-c", "complexity: complex\nblocked_by: [2]")])
        lines, _ = survey.survey(self.root, effort, "HEAD", time.time())
        self.assertIn("  tasks: 2 open of 3 (02-b, 03-c)", lines)

    def test_invalid_task_frontmatter_is_listed_as_open(self):
        effort = self.effort("e", tasks=[("01-a", "resolution done")])
        lines, _ = survey.survey(self.root, effort, "HEAD", time.time())
        self.assertTrue(any("01-a (invalid frontmatter)" in line for line in lines))


class ClosedSpecs(RepoCase):
    def test_closed_spec_is_not_listed(self):
        self.effort("live", status="approved")
        self.effort("draft", status="draft")
        for status in ("implemented", "deferred", "withdrawn"):
            self.effort(status, status=status)
        (self.root / "specs" / "__pycache__").mkdir()
        names = [p.name for p in survey.open_efforts(self.root)]
        self.assertEqual(names, ["draft", "live"])


class SpecLines(RepoCase):
    def lines(self, effort):
        return survey.survey(self.root, effort, "HEAD", time.time())[0]

    def test_spec_status_is_reported(self):
        self.assertIn("  spec status: approved", self.lines(self.effort("e")))

    def test_missing_spec_is_reported(self):
        self.write("specs/e/tasks/01-a.md", "---\ncomplexity: routine\n---\n")
        self.assertIn("  no spec.md; files: tasks", self.lines(self.root / "specs" / "e"))

    def test_invalid_spec_frontmatter_is_reported(self):
        self.write("specs/e/spec.md", "# no frontmatter\n")
        lines = self.lines(self.root / "specs" / "e")
        self.assertTrue(any(line.startswith("  spec frontmatter invalid:") for line in lines), lines)

    def test_closure_on_an_open_spec_is_flagged(self):
        self.write("specs/e/spec.md", "---\nstatus: approved\n---\n\n# e\n\n## Closure\n\nDone.\n")
        self.assertIn("  has a ## Closure section but status is not closed", self.lines(self.root / "specs" / "e"))

    def test_issues_merge_frontmatter_and_body_references(self):
        self.write("specs/e/spec.md", "---\nstatus: draft\nissues: [1958]\n---\n\n# e\n")
        self.write("specs/e/tasks/01-a.md", "---\ncomplexity: routine\n---\n\nSee #7, not esnet/StackV#1927.\n")
        self.assertIn("  issues: #7, #1958", self.lines(self.root / "specs" / "e"))

    def test_cited_commits_are_reported_on_or_off_the_base(self):
        self.write("README", "x")
        self.commit(int(time.time()))
        on = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], cwd=self.root, capture_output=True,
                            text=True).stdout.strip()
        run_git(self.root, "checkout", "-q", "-b", "side")
        self.write("side", "y")
        self.commit(int(time.time()))
        off = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], cwd=self.root, capture_output=True,
                             text=True).stdout.strip()
        run_git(self.root, "checkout", "-q", "-")
        self.write("specs/e/spec.md", "---\nstatus: approved\n---\n\nIn %s and %s.\n" % (on, off))
        lines = self.lines(self.root / "specs" / "e")
        commits = next(line for line in lines if line.startswith("  commits:"))
        self.assertIn("%s on HEAD" % on, commits)
        self.assertIn("%s NOT on HEAD" % off, commits)


class Age(RepoCase):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        self.effort("old")
        self.effort("other")
        self.commit(int(self.now - 40 * DAY))
        self.write("specs/other/spec.md", "---\nstatus: approved\n---\n\n# changed\n")
        self.commit(int(self.now - 2 * DAY))
        self.old = self.root / "specs" / "old"

    def test_age_is_days_since_last_commit_under_the_effort_only(self):
        self.assertAlmostEqual(survey.effort_age(self.root, self.old, self.now), 40, delta=0.1)

    def test_working_tree_change_makes_age_zero(self):
        self.write("specs/old/spec.md", "---\nstatus: approved\n---\n\n# edited\n")
        self.assertEqual(survey.effort_age(self.root, self.old, self.now), 0.0)

    def test_untracked_file_makes_age_zero(self):
        self.write("specs/old/tasks/01-new.md", "---\ncomplexity: routine\n---\n")
        self.assertEqual(survey.effort_age(self.root, self.old, self.now), 0.0)

    def test_thirty_days_without_a_change_is_stale(self):
        lines, _ = survey.survey(self.root, self.old, "HEAD", self.now)
        self.assertIn("old: 40d since last change (stale)", lines)

    def test_recent_effort_is_not_stale(self):
        lines, _ = survey.survey(self.root, self.root / "specs" / "other", "HEAD", self.now)
        self.assertIn("other: 2d since last change", lines)


class Branches(RepoCase):
    """Efforts read from branches: base `main`, feature branches cut from it."""

    def setUp(self):
        super().setUp()
        self.now = time.time()
        run_git(self.root, "checkout", "-q", "-b", "main")
        self.write("README", "x")
        self.commit(int(self.now - 50 * DAY))

    def on(self, branch, days_ago, **efforts):
        run_git(self.root, "checkout", "-q", branch)
        for slug, status in efforts.items():
            self.effort(slug, status=status)
        self.commit(int(self.now - days_ago * DAY))
        run_git(self.root, "checkout", "-q", "main")

    def branch(self, name):
        run_git(self.root, "branch", name, "main")

    def blocks(self, slugs=None):
        refs = survey.branch_refs(self.root)
        return {lines[0].split(":")[0]: lines
                for lines, _ in survey.branch_survey(self.root, refs, "main", self.now, slugs)}

    def test_effort_only_on_a_feature_branch_is_shown_from_it(self):
        self.branch("feat")
        self.on("feat", 3, e="approved")
        self.assertIn("  branch: feat", self.blocks()["e"])

    def test_identical_version_on_the_base_is_shown_from_the_base(self):
        self.on("main", 10, e="approved")
        self.branch("feat")
        lines = self.blocks()["e"]
        self.assertIn("  branch: main", lines)
        self.assertFalse(any(line.startswith("  other versions on:") for line in lines), lines)

    def test_newest_version_wins_and_divergent_branches_are_listed(self):
        self.on("main", 10, e="draft")
        self.branch("feat")
        self.on("feat", 2, e="approved")
        lines = self.blocks()["e"]
        self.assertIn("  branch: feat", lines)
        self.assertIn("  spec status: approved", lines)
        self.assertIn("  other versions on: main", lines)

    def test_effort_closed_on_its_newest_branch_is_left_out(self):
        self.on("main", 10, e="approved")
        self.branch("feat")
        self.on("feat", 2, e="implemented")
        self.assertNotIn("e", self.blocks())

    def test_older_closure_does_not_hide_a_newer_open_version(self):
        self.branch("old")
        self.on("old", 20, e="withdrawn")
        self.branch("feat")
        self.on("feat", 2, e="approved")
        self.assertIn("  branch: feat", self.blocks()["e"])

    def test_age_counts_the_last_commit_under_the_effort_on_the_shown_branch(self):
        self.on("main", 40, e="approved")
        self.write("README", "y")
        self.commit(int(self.now - DAY))
        self.assertEqual(self.blocks()["e"][0], "e: 40d since last change (stale)")

    def test_named_efforts_limit_the_survey(self):
        self.on("main", 5, a="approved", b="approved")
        self.assertEqual(list(self.blocks({"b"})), ["b"])


if __name__ == "__main__":
    unittest.main()
