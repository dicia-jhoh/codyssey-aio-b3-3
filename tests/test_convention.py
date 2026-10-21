"""보너스 2 — 팀 컨벤션 파일 `.ai-gitgen.json`, 보너스 3 — 설정으로 safe-mode 조정."""

from __future__ import annotations

import json
import os
import unittest

from ai_gitgen import config
from ai_gitgen.validate import CommitMessage, check_commit, fix_commit, normalize_type, parse_pr, check_pr
from tests.fakes import FakeTransport
from tests.helpers import TempRepo, write
from tests.test_git_collect import run_cli

TEAM = {
    "convention": {
        "commit_types": ["Feat", "Fix", "Refactor", "Test", "Docs", "Chore"],
        "rules": ["제목 요약은 「~ 추가」「~ 수정」처럼 명사형으로 끝낸다"],
        "pr_checklist": ["테스트 통과", "README 갱신"],
    },
    "safe_mode": {"enabled": True, "max_lines": 50, "mask_patterns": [r"EMP-\d{6}"]},
}
TYPES = tuple(TEAM["convention"]["commit_types"])


def write_config(repo, data=TEAM, name=".ai-gitgen.json"):
    write(repo, name, json.dumps(data, ensure_ascii=False))


class LoadTest(unittest.TestCase):
    def test_missing_file_is_default(self):
        with TempRepo() as repo:
            cfg = config.load(repo)
        self.assertIsNone(cfg.path)
        self.assertEqual(cfg.convention.commit_types, ())
        self.assertFalse(cfg.safe.enabled)

    def test_load_team_file(self):
        with TempRepo() as repo:
            write_config(repo)
            cfg = config.load(repo)
        self.assertEqual(cfg.convention.commit_types, TYPES)
        self.assertEqual(cfg.safe.max_lines, 50)
        self.assertTrue(cfg.safe.enabled)

    def test_json_error_has_position(self):
        with TempRepo() as repo:
            write(repo, ".ai-gitgen.json", '{"convention": {"commit_types": ["Feat",]}}')
            with self.assertRaises(config.ConfigError) as ctx:
                config.load(repo)
        self.assertIn("1행", str(ctx.exception))

    def test_bad_values(self):
        for data in ({"convention": {"commit_types": ["Feat:"]}}, {"safe_mode": {"max_lines": 0}},
                     {"safe_mode": {"enabled": "yes"}}, []):
            with self.subTest(data=data), self.assertRaises(config.ConfigError):
                config.parse(data)

    def test_unknown_key_warns(self):
        cfg = config.parse({"convention": {"commit_type": ["Feat"]}})
        self.assertIn("commit_type", cfg.warnings[0])

    def test_explicit_missing_file(self):
        with TempRepo() as repo, self.assertRaises(config.ConfigError):
            config.load(repo, "nope.json")


class TypeRuleTest(unittest.TestCase):
    def test_normalize_case_only(self):
        self.assertEqual(normalize_type("feat: 로그인 추가", TYPES), "Feat: 로그인 추가")
        self.assertEqual(normalize_type("feature: x", TYPES), "feature: x")

    def test_check_and_fix(self):
        msg = CommitMessage("update: 설정 변경")
        self.assertFalse(check_commit(msg, [], TYPES).ok)
        self.assertEqual(fix_commit(msg, [], TYPES).title, "Chore: 설정 변경")
        self.assertEqual(fix_commit(CommitMessage("설정 변경"), [], TYPES).title, "Chore: 설정 변경")
        self.assertTrue(check_commit(CommitMessage("Feat(cli): 옵션 추가"), [], TYPES).ok)

    def test_default_has_no_type_rule(self):
        self.assertTrue(check_commit(CommitMessage("아무 제목"), []).ok)

    def test_pr_checklist_rendered(self):
        pr = parse_pr("TITLE: Feat: x\n## Why\n- a\n## What\n- b\n## How to Test\n- c")
        self.assertTrue(check_pr(pr, TYPES).ok)
        self.assertTrue(pr.render_body(["테스트 통과"]).endswith("## Checklist\n- [ ] 테스트 통과"))


class ConventionCliTest(unittest.TestCase):
    def test_before_after(self):
        reply = "feat: 인사말 변경\n\n- app.py 수정"
        with TempRepo() as repo:
            write(repo, "app.py", "def hello():\n    return 'hello'\n")
            write_config(repo)
            before = FakeTransport(reply)
            _, out_before, err_before = run_cli(["commit", "--no-config"], repo, transport=before)
            after = FakeTransport(reply)
            _, out_after, err_after = run_cli(["commit"], repo, transport=after)
        self.assertIn("feat: 인사말 변경", out_before)
        self.assertNotIn("팀 컨벤션 적용", err_before)
        self.assertIn("Feat: 인사말 변경", out_after)  # 대소문자만 다르면 호출 없이 맞춘다
        self.assertEqual(after.calls, 1)
        self.assertIn("팀 컨벤션 적용: .ai-gitgen.json (커밋 타입 6종 · 규칙 1개 · PR 체크리스트 2개)", err_after)
        system = after.body()["systemInstruction"]["parts"][0]["text"]
        self.assertIn("Feat|Fix|Refactor|Test|Docs|Chore", system)
        self.assertIn("명사형으로 끝낸다", system)
        # 설정의 safe_mode.enabled = true → 옵션 없이도 safe-mode, 상한 50줄
        self.assertIn("상한 파일 10개 · 50줄", err_after)

    def test_wrong_type_regenerates(self):
        fake = FakeTransport("update: 인사말 변경", "Fix: 인사말 변경")
        with TempRepo() as repo:
            write(repo, "app.py", "x\n")
            write_config(repo)
            code, out, err = run_cli(["commit", "--plain"], repo, transport=fake)
        self.assertEqual((code, fake.calls, out), (0, 2, "Fix: 인사말 변경\n"))

    def test_pr_checklist_cli(self):
        reply = "TITLE: feat: x\n## Why\n- a\n## What\n- b\n## How to Test\n- c"
        with TempRepo() as repo:
            write(repo, "app.py", "x\n")
            write_config(repo)
            _, out, _ = run_cli(["pr"], repo, transport=FakeTransport(reply))
        self.assertIn("Feat: x", out)
        self.assertIn("## Checklist\n- [ ] 테스트 통과\n- [ ] README 갱신", out)

    def test_config_custom_mask(self):
        fake = FakeTransport("Chore: 사번 추가")
        with TempRepo() as repo:
            write(repo, "app.py", "owner = 'EMP-123456'\n")
            write_config(repo)
            run_cli(["commit"], repo, transport=fake)
        self.assertNotIn("EMP-123456", fake.body()["contents"][0]["parts"][0]["text"])

    def test_config_flag_path_and_conflict(self):
        import contextlib
        import io

        with TempRepo() as repo:
            write_config(repo, name="team.json")
            write(repo, "app.py", "x\n")
            _, _, err = run_cli(["commit", "--dry-run", "--config", "team.json"], repo, env={})
            self.assertIn("팀 컨벤션 적용: team.json", err)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                run_cli(["commit", "--config", "a.json", "--no-config"], repo)

    def test_broken_config_exit_1(self):
        with TempRepo() as repo:
            write(repo, ".ai-gitgen.json", "{")
            write(repo, "app.py", "x\n")
            code, _, err = run_cli(["commit"], repo)
        self.assertEqual(code, 1)
        self.assertIn("설정 파일 오류", err)
        self.assertTrue(os.path.basename(repo))


if __name__ == "__main__":
    unittest.main()
