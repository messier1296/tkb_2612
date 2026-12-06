import unittest

from check_invariants import ROOT, check_markdown_policy, tracked_files


class MarkdownPolicyTests(unittest.TestCase):
    def check_policy(self, paths, readme_bytes=4096, gitignore=".scratch/\n"):
        errors = []
        check_markdown_policy(errors, paths, readme_bytes, gitignore)
        return errors

    def test_rejects_tracked_prose_and_agent_rules(self):
        paths = [
            "docs/notes.md",
            "docs/README.md",
            "rules.mdc",
            "backend/AGENTS.md",
            "CLAUDE.md",
            ".cursorrules",
            ".cursor/rules/local.txt",
            ".scratch/forced.md",
            "docs/日本語\nnotes.md",
        ]
        errors = self.check_policy(["README.md", "docs/api/openapi.yaml", *paths])

        self.assertEqual(len(errors), len(paths))
        for path, error in zip(paths, errors):
            with self.subTest(path=path):
                self.assertIn(repr(path), error)
                self.assertIn("types/lints/tests", error)
                self.assertIn("PR descriptions", error)
                self.assertIn(".scratch/", error)

    def test_readme_byte_limit_is_inclusive(self):
        self.assertEqual(self.check_policy(["README.md"]), [])
        errors = self.check_policy(["README.md"], readme_bytes=4097)
        self.assertEqual(len(errors), 1)
        self.assertIn("README.md", errors[0])
        self.assertIn("4096 bytes", errors[0])

    def test_requires_scratch_ignore(self):
        errors = self.check_policy(["README.md"], gitignore="# .scratch/\n")
        self.assertEqual(len(errors), 1)
        self.assertIn(".gitignore", errors[0])
        self.assertIn(".scratch/", errors[0])

    def test_accepts_current_repository(self):
        self.assertEqual(
            self.check_policy(
                tracked_files(),
                readme_bytes=(ROOT / "README.md").stat().st_size,
                gitignore=(ROOT / ".gitignore").read_text(encoding="utf-8"),
            ),
            [],
        )
