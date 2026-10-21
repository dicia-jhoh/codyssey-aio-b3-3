"""PR 제목/본문 자동 생성(요구사항 4)과 형식 검증(요구사항 5)."""

from __future__ import annotations

import unittest

from ai_gitgen.validate import PLACEHOLDER, check_pr, fix_pr, parse_pr
from tests.fakes import FakeTransport
from tests.helpers import TempRepo, git, write
from tests.test_git_collect import run_cli

GOOD = """TITLE: feat: 인사말 변경
## Why
- 영어 인사말로 통일하기 위해
## What
- `app.py` 의 `hello()` 반환값을 'hello' 로 변경
## How to Test
- `python3 -c "import app; print(app.hello())"` → hello
"""


def branch_repo(repo):
    git(repo, "checkout", "-q", "-b", "feature/greet")
    write(repo, "app.py", "def hello():\n    return 'hello'\n")
    git(repo, "commit", "-qam", "greet")


class ParsePrTest(unittest.TestCase):
    def test_parse_good(self):
        pr = parse_pr(GOOD)
        self.assertEqual(pr.title, "feat: 인사말 변경")
        self.assertEqual(pr.order, ["Why", "What", "How to Test"])
        self.assertTrue(check_pr(pr).ok)

    def test_header_variants(self):
        text = "**PR 제목:** fix: 버그\n\n### Why (변경 배경)\n- a\n**What**\n- b\nHow to test:\n- c"
        pr = parse_pr(text)
        self.assertEqual(pr.title, "fix: 버그")
        self.assertTrue(check_pr(pr).ok)
        self.assertEqual(pr.render_body(), "## Why\n- a\n\n## What\n- b\n\n## How to Test\n- c")

    def test_missing_section_and_bullet(self):
        pr = parse_pr("TITLE: feat: x\n## Why\n이유 문장\n## What\n- b")
        errors = check_pr(pr).errors
        self.assertIn("`## Why` 아래에 불릿(`- `)이 없다", errors)
        self.assertIn("`## How to Test` 머리글이 없다", errors)

    def test_title_over_80(self):
        pr = parse_pr("TITLE: feat: " + "가" * 80 + "\n## Why\n- a\n## What\n- b\n## How to Test\n- c")
        self.assertIn("최대 80자", check_pr(pr).errors[0])

    def test_order_fixed_and_warned(self):
        pr = parse_pr("TITLE: t\n## What\n- b\n## Why\n- a\n## How to Test\n- c")
        check = check_pr(pr)
        self.assertTrue(check.ok)
        self.assertIn("순서", check.warnings[0])
        self.assertTrue(pr.render_body().startswith("## Why"))

    def test_fix_fills_everything(self):
        pr = fix_pr(parse_pr("TITLE: feat: " + "가" * 90 + "\n## Why\n이유 문장\n"))
        self.assertLessEqual(len(pr.title), 80)
        self.assertEqual(pr.sections["Why"], ["- 이유 문장"])
        self.assertEqual(pr.sections["How to Test"], [PLACEHOLDER])
        self.assertTrue(check_pr(pr).ok)

    def test_bullet_line_starting_with_what_is_not_header(self):
        pr = parse_pr("TITLE: t\n## Why\n- a\nWhat is new here\n## What\n- b\n## How to Test\n- c")
        self.assertIn("What is new here", pr.sections["Why"])


class PrCommandTest(unittest.TestCase):
    def test_pr_on_feature_branch(self):
        fake = FakeTransport(GOOD)
        with TempRepo() as repo:
            branch_repo(repo)
            code, out, err = run_cli(["pr"], repo, transport=fake)
        self.assertEqual((code, fake.calls), (0, 1))
        self.assertIn("[INFO] 현재 브랜치: feature/greet", err)
        self.assertIn("[DONE] PR 초안 생성 완료", err)
        self.assertIn("[INFO] main...HEAD 커밋분 포함: 1개 파일", err)
        self.assertIn("--- PR Title ---\nfeat: 인사말 변경\n\n--- PR Body ---\n## Why\n- 영어", out)
        user = fake.body()["contents"][0]["parts"][0]["text"]
        self.assertIn("main 브랜치에 합칠", user)
        self.assertIn("+    return 'hello'", user)

    def test_pr_on_main_without_changes(self):
        with TempRepo() as repo:
            code, out, err = run_cli(["pr"], repo)
        self.assertEqual((code, out), (0, ""))
        self.assertIn("변경 사항이 없습니다. PR 초안을 생성하지 않고 종료합니다.", err)

    def test_pr_regenerates_when_section_missing(self):
        fake = FakeTransport("TITLE: feat: x\n## Why\n- a\n## What\n- b\n", GOOD)
        with TempRepo() as repo:
            branch_repo(repo)
            code, out, err = run_cli(["pr"], repo, transport=fake)
        self.assertEqual((code, fake.calls), (0, 2))
        self.assertIn("`## How to Test` 머리글이 없다", err)
        self.assertIn("## How to Test", out)

    def test_context_goes_into_prompt(self):
        fake = FakeTransport(GOOD)
        with TempRepo() as repo:
            branch_repo(repo)
            run_cli(["pr", "--context", "고객 요청: 영어 인사"], repo, transport=fake)
        self.assertIn("[참고]\n고객 요청: 영어 인사", fake.body()["contents"][0]["parts"][0]["text"])

    def test_pr_plain(self):
        with TempRepo() as repo:
            branch_repo(repo)
            _, out, _ = run_cli(["pr", "--plain"], repo, transport=FakeTransport(GOOD))
        self.assertTrue(out.startswith("feat: 인사말 변경\n\n## Why\n"))


if __name__ == "__main__":
    unittest.main()
