"""examples/make_practice_repo.py — README 「따라 하기」 연습 저장소."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest

from examples import make_practice_repo
from tests.test_git_collect import run_cli


class PracticeRepoTest(unittest.TestCase):
    def test_state_and_safe_mode_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "practice")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(make_practice_repo.main([target]), 0)
            self.assertIn("[DONE] 연습 저장소를 만들었습니다", out.getvalue())
            code, prompt, err = run_cli(["commit", "--dry-run"], target, env={})
            self.assertIn("Git status 수집 완료: 2개 파일 변경 감지", err)
            self.assertIn("- calc.py (수정)", prompt)
            self.assertIn("- settings.py (추가 · 스테이지됨)", prompt)
            self.assertIn(make_practice_repo.FAKE_KEY, prompt)
            self.assertIn("[WARN] diff 에 민감정보로 보이는 값 2건(google_api_key 1, email 1)", err)
            _, safe_prompt, safe_err = run_cli(["commit", "--dry-run", "--safe-mode"], target, env={})
            self.assertNotIn(make_practice_repo.FAKE_KEY, safe_prompt)
            self.assertNotIn("help@example.com", safe_prompt)
            self.assertIn("safe-mode: 마스킹 2건 (google_api_key 1, email 1)", safe_err)
            self.assertIn("stats.internal.example.com", safe_prompt)  # 기본 규칙엔 사내 주소가 없다
            _, custom_prompt, custom_err = run_cli(
                ["commit", "--dry-run", "--safe-mode", "--mask-pattern", r"[\w.-]+\.internal\.[\w.-]+"], target, env={}
            )
            self.assertNotIn("stats.internal.example.com", custom_prompt)
            self.assertIn("custom1 1", custom_err)
            _, _, pr_err = run_cli(["pr", "--dry-run"], target, env={})
            self.assertIn("현재 브랜치: feature/divide", pr_err)

    def test_refuses_non_empty_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "x"), "w").close()
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(make_practice_repo.main([tmp]), 1)
            self.assertIn("이미 내용이 있는 폴더", err.getvalue())


if __name__ == "__main__":
    unittest.main()
