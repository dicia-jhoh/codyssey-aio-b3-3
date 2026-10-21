"""커밋 메시지 자동 생성(요구사항 3)과 형식 검증(요구사항 5)."""

from __future__ import annotations

import unittest

from ai_gitgen.validate import CommitMessage, check_commit, clean_text, fix_commit, parse_commit
from tests.fakes import FakeTransport, http_error
from tests.helpers import TempRepo, git, write
from tests.test_git_collect import run_cli

GOOD = "feat: 인사말을 hello 로 변경\n\n- app.py 의 hello() 반환값 수정\n- util.py 상수 추가"


def edited_repo(repo):
    write(repo, "app.py", "def hello():\n    return 'hello'\n")
    write(repo, "util.py", "X = 1\n")
    git(repo, "add", "util.py")


class ParseAndCheckTest(unittest.TestCase):
    def test_clean_fences_and_title_label(self):
        msg = parse_commit("```text\n제목: `feat: 로그인 추가.`\n\n- a.py 수정\n```\n")
        self.assertEqual(msg.title, "feat: 로그인 추가")
        self.assertEqual(msg.body, "- a.py 수정")

    def test_title_only_is_valid(self):
        self.assertTrue(check_commit(CommitMessage("fix: 오타 수정"), ["a.py"]).ok)

    def test_title_51_to_72_is_warning(self):
        check = check_commit(CommitMessage("feat: " + "가" * 50), [])
        self.assertTrue(check.ok)
        self.assertIn("권장 50자 초과", check.warnings[0])

    def test_title_over_72_is_error(self):
        check = check_commit(CommitMessage("feat: " + "가" * 70), [])
        self.assertFalse(check.ok)
        self.assertIn("최대 72자", check.errors[0])

    def test_body_needs_bullet_or_file(self):
        self.assertFalse(check_commit(CommitMessage("feat: x", "그냥 문장입니다"), ["app.py"]).ok)
        self.assertTrue(check_commit(CommitMessage("feat: x", "app.py 의 반환값을 바꿨다"), ["app.py"]).ok)
        self.assertTrue(check_commit(CommitMessage("feat: x", "- 반환값 변경"), ["app.py"]).ok)

    def test_fix_cuts_title_and_adds_files(self):
        fixed = fix_commit(CommitMessage("feat: " + "긴 제목 " * 20, "설명만 있는 본문"), ["app.py", "util.py"])
        self.assertLessEqual(len(fixed.title), 72)
        self.assertIn("- 변경 파일: app.py, util.py", fixed.body)
        self.assertTrue(check_commit(fixed, ["app.py"]).ok)

    def test_clean_text_crlf(self):
        self.assertEqual(clean_text("\r\n a\r\nb\r\n\r\n"), " a\nb")


class CommitCommandTest(unittest.TestCase):
    def test_happy_path_one_call(self):
        fake = FakeTransport(GOOD)
        with TempRepo() as repo:
            edited_repo(repo)
            code, out, err = run_cli(["commit"], repo, transport=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls, 1)
        self.assertIn("[INFO] Git status 수집 완료: 2개 파일 변경 감지", err)
        self.assertIn("[DONE] 커밋 메시지 생성 완료", err)
        self.assertIn("[INFO] AI API 호출 횟수: 1회 (이번 실행 상한 2회) · 토큰 입력 120 / 출력 40", err)
        self.assertIn("--- Commit Message ---\nfeat: 인사말을 hello 로 변경\n\n- app.py", out)
        self.assertTrue(out.rstrip().endswith("-" * 40))
        # 프롬프트에 diff 와 파일 목록이 들어갔다
        user = fake.body()["contents"][0]["parts"][0]["text"]
        self.assertIn("+    return 'hello'", user)
        self.assertIn("- util.py (추가 · 스테이지됨)", user)

    def test_plain_output_is_message_only(self):
        with TempRepo() as repo:
            edited_repo(repo)
            _, out, _ = run_cli(["commit", "--plain"], repo, transport=FakeTransport(GOOD))
        self.assertEqual(out, GOOD + "\n")

    def test_bad_then_good_regenerates_once(self):
        fake = FakeTransport("feat: " + "아주 긴 제목 " * 15, GOOD)
        with TempRepo() as repo:
            edited_repo(repo)
            code, out, err = run_cli(["commit"], repo, transport=fake)
        self.assertEqual((code, fake.calls), (0, 2))
        self.assertIn("1회 재생성", err)
        self.assertIn("AI API 호출 횟수: 2회", err)
        self.assertIn("형식 검사: 재생성 후 통과", err)
        retry_user = fake.body(1)["contents"][0]["parts"][0]["text"]
        self.assertIn("[고칠 점]", retry_user)

    def test_bad_twice_postprocessed_no_third_call(self):
        long = "feat: " + "아주 긴 제목 " * 15
        fake = FakeTransport(long, long)
        with TempRepo() as repo:
            edited_repo(repo)
            code, out, err = run_cli(["commit", "--plain"], repo, transport=fake)
        self.assertEqual((code, fake.calls), (0, 2))
        self.assertIn("후처리", err)
        self.assertLessEqual(len(out.splitlines()[0]), 72)

    def test_retry_call_failure_falls_back_to_first(self):
        fake = FakeTransport("feat: " + "아주 긴 제목 " * 15, http_error(503, "overloaded"))
        with TempRepo() as repo:
            edited_repo(repo)
            code, out, err = run_cli(["commit", "--plain"], repo, transport=fake)
        self.assertEqual(code, 0)
        self.assertIn("재생성 호출 실패", err)

    def test_missing_key_message(self):
        with TempRepo() as repo:
            edited_repo(repo)
            code, out, err = run_cli(["commit"], repo, env={})
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다.\n## 예) export AI_API_KEY=\"YOUR_KEY\"", err)

    def test_api_failure_message_exit_1(self):
        with TempRepo() as repo:
            edited_repo(repo)
            code, out, err = run_cli(["commit"], repo, transport=FakeTransport(http_error(401, "unauthorized")))
        self.assertEqual(code, 1)
        self.assertIn("[ERROR] AI API 호출 실패: HTTP 401 인증 실패", err)
        self.assertIn("AI API 호출 횟수: 1회", err)

    def test_staged_only(self):
        fake = FakeTransport(GOOD)
        with TempRepo() as repo:
            edited_repo(repo)  # util.py 만 스테이지, app.py 는 작업 폴더
            code, _, err = run_cli(["commit", "--staged"], repo, transport=fake)
        user = fake.body()["contents"][0]["parts"][0]["text"]
        self.assertIn("+X = 1", user)
        self.assertNotIn("return 'hello'", user)
        self.assertIn("Git status 수집 완료: 1개 파일", err)

    def test_staged_only_nothing_staged(self):
        with TempRepo() as repo:
            write(repo, "app.py", "changed\n")
            code, _, err = run_cli(["commit", "--staged"], repo)
        self.assertEqual(code, 0)
        self.assertIn("변경 사항이 없습니다", err)

    def test_dry_run_no_key_no_call(self):
        fake = FakeTransport()
        with TempRepo() as repo:
            edited_repo(repo)
            code, out, err = run_cli(["commit", "--dry-run"], repo, transport=fake, env={})
        self.assertEqual((code, fake.calls), (0, 0))
        self.assertIn("--- System Instruction ---", out)
        self.assertIn("<diff>", out)
        self.assertIn("호출 횟수 0회", err)


if __name__ == "__main__":
    unittest.main()
