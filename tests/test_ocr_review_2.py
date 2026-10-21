"""OCR 2차 리뷰 지적 — 재현한 7건을 고쳤고, 그 재현을 여기서 단언한다."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest

from ai_gitgen import config
from ai_gitgen.safe_mode import MASK, mask
from ai_gitgen.validate import CommitMessage, fix_commit, fix_pr, normalize_type, parse_pr
from examples import make_practice_repo
from tests.fakes import FakeTransport
from tests.helpers import TempRepo, write
from tests.test_git_collect import run_cli


class SpacedSecretTest(unittest.TestCase):
    def test_quoted_value_with_spaces(self):
        text, _ = mask('password = "correct horse battery staple"\n')
        self.assertEqual(text, f'password = "{MASK}"\n')

    def test_env_quoted_value_with_spaces(self):
        text, _ = mask("API_KEY='two words here'\n")
        self.assertNotIn("words", text)

    def test_still_idempotent_and_empty_untouched(self):
        once, _ = mask('password = "a b c d e f"\nX_TOKEN=""\nGEMINI_API_KEY=\n')
        self.assertEqual(mask(once), (once, {}))
        self.assertIn('X_TOKEN=""', once)


class SafeModeWholePromptTest(unittest.TestCase):
    def test_context_and_paths_masked(self):
        fake = FakeTransport("chore: x")
        with TempRepo() as repo:
            write(repo, "jhoh@example.com.txt", "x\n")
            from tests.helpers import git

            git(repo, "add", "-A")
            _, _, err = run_cli(["commit", "--safe-mode", "--context", "담당 kim@example.com"], repo, transport=fake)
        sent = fake.body()["contents"][0]["parts"][0]["text"]
        self.assertNotIn("kim@example.com", sent)
        self.assertNotIn("jhoh@example.com", sent)
        self.assertIn("추가 마스킹", err)

    def test_context_kept_when_off(self):
        fake = FakeTransport("chore: x")
        with TempRepo() as repo:
            write(repo, "app.py", "x\n")
            run_cli(["commit", "--context", "담당 kim@example.com"], repo, transport=fake)
        self.assertIn("kim@example.com", fake.body()["contents"][0]["parts"][0]["text"])


class ConventionEdgeTest(unittest.TestCase):
    def test_empty_title_fallback_uses_configured_type(self):
        types = ("Feat", "Fix")
        self.assertEqual(fix_commit(CommitMessage(""), [], types).title, "Feat: 변경 사항 반영")
        self.assertEqual(fix_pr(parse_pr(""), types).title, "Feat: 변경 사항 반영")
        self.assertEqual(fix_commit(CommitMessage(""), []).title, "chore: 변경 사항 반영")

    def test_scope_kept_when_normalizing(self):
        self.assertEqual(normalize_type("feat(cli): 옵션 추가", ("Feat",)), "Feat(cli): 옵션 추가")
        self.assertEqual(normalize_type("feat!: 호환 깨짐", ("Feat",)), "Feat!: 호환 깨짐")

    def test_falsy_non_object_sections_rejected(self):
        for data in ({"convention": []}, {"convention": False}, {"safe_mode": []}, {"safe_mode": 0}):
            with self.subTest(data=data), self.assertRaises(config.ConfigError):
                config.parse(data)

    def test_non_utf8_config(self):
        with TempRepo() as repo:
            with open(os.path.join(repo, ".ai-gitgen.json"), "wb") as f:
                f.write(b'{"a": "\xff"}')
            with self.assertRaises(config.ConfigError) as ctx:
                config.load(repo)
        self.assertIn("UTF-8", str(ctx.exception))


class PracticeQuoteTest(unittest.TestCase):
    def test_paths_with_space_are_quoted(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as out:
            make_practice_repo.main([os.path.join(tmp, "my practice")])
        cd = [ln for ln in out.getvalue().splitlines() if ln.strip().startswith("cd ")][0]
        self.assertTrue(cd.strip().startswith('cd "') and cd.endswith('my practice"'))


if __name__ == "__main__":
    unittest.main()
