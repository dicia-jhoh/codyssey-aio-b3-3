"""git 변경 사항 수집(요구사항 1)."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest

from ai_gitgen import cli
from ai_gitgen.git_collect import (
    GitError,
    changed_paths_from_diff,
    collect,
    ensure_repo_root,
    parse_status,
)
from tests.fakes import FAKE_KEY, FakeTransport
from tests.helpers import TempRepo, git, write


def run_cli(argv, cwd, transport=None, env=None):
    """main() 을 직접 부른다. 가짜 키·가짜 전송층(응답 없음 = 호출되면 실패)이 기본."""
    out, err = io.StringIO(), io.StringIO()
    env = {"AI_API_KEY": FAKE_KEY} if env is None else env
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv, cwd=cwd, env=env, transport=transport or FakeTransport())
    return code, out.getvalue(), err.getvalue()


class ParseStatusTest(unittest.TestCase):
    def test_branch_and_codes(self):
        text = '## feature/x...origin/feature/x [ahead 1]\nM  a.py\n M b.py\n?? "c d.txt"\nR  old.py -> new.py\n'
        branch, files = parse_status(text)
        self.assertEqual(branch, "feature/x")
        self.assertEqual([f.path for f in files], ["a.py", "b.py", "c d.txt", "new.py"])
        self.assertTrue(files[0].staged)
        self.assertFalse(files[1].staged)
        self.assertTrue(files[2].untracked)
        self.assertEqual(files[3].label, "이름 변경")

    def test_no_commits_yet(self):
        branch, files = parse_status("## No commits yet on main\n")
        self.assertEqual(branch, "main")
        self.assertEqual(files, [])

    def test_detached_head(self):
        branch, _ = parse_status("## HEAD (no branch)\n")
        self.assertIsNone(branch)


class CollectTest(unittest.TestCase):
    def test_clean_repo_has_no_diff(self):
        with TempRepo() as repo:
            changes = collect(repo)
            self.assertEqual(changes.branch, "main")
            self.assertEqual(changes.files, [])
            self.assertFalse(changes.has_diff)

    def test_staged_and_unstaged_both_collected(self):
        with TempRepo() as repo:
            write(repo, "app.py", "def hello():\n    return 'hello'\n")
            write(repo, "util.py", "X = 1\n")
            git(repo, "add", "util.py")
            changes = collect(repo)
            self.assertIn("+X = 1", changes.staged_diff)
            self.assertIn("+    return 'hello'", changes.unstaged_diff)
            self.assertEqual(changed_paths_from_diff(changes.diff), ["util.py", "app.py"])
            self.assertEqual(len(changes.files), 2)

    def test_korean_filename_not_escaped(self):
        with TempRepo() as repo:
            write(repo, "한글 파일.txt", "안녕\n")
            git(repo, "add", "한글 파일.txt")
            changes = collect(repo)
            self.assertEqual(changes.files[0].path, "한글 파일.txt")
            self.assertIn("+안녕", changes.diff)

    def test_untracked_only_is_listed_but_has_no_diff(self):
        with TempRepo() as repo:
            write(repo, "new.py", "print(1)\n")
            changes = collect(repo)
            self.assertEqual(changes.untracked_files, ["new.py"])
            self.assertFalse(changes.has_diff)

    def test_branch_diff_against_base(self):
        with TempRepo() as repo:
            git(repo, "checkout", "-q", "-b", "feature/greet")
            write(repo, "app.py", "def hello():\n    return 'hello'\n")
            git(repo, "commit", "-qam", "greet")
            changes = collect(repo, base="main")
            self.assertEqual(changes.branch, "feature/greet")
            self.assertIn("+    return 'hello'", changes.branch_diff)
            self.assertTrue(changes.has_diff)

    def test_missing_base_branch_is_git_error(self):
        with TempRepo() as repo:
            git(repo, "checkout", "-q", "-b", "feature/x")
            with self.assertRaises(GitError) as ctx:
                collect(repo, base="develop")
            self.assertIn("실패", str(ctx.exception))

    def test_not_repo_root(self):
        with TempRepo() as repo:
            sub = os.path.join(repo, "sub")
            os.mkdir(sub)
            with self.assertRaises(GitError):
                ensure_repo_root(sub)
        with tempfile.TemporaryDirectory() as plain, self.assertRaises(GitError):
            collect(plain)


class CliCollectTest(unittest.TestCase):
    def test_no_changes_message_and_exit_0(self):
        with TempRepo() as repo:
            code, out, err = run_cli(["commit"], repo)
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertIn("[INFO] 변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다.", err)

    def test_not_root_is_error_exit_1(self):
        with tempfile.TemporaryDirectory() as plain:
            code, _, err = run_cli(["commit"], plain)
        self.assertEqual(code, 1)
        self.assertIn("[ERROR]", err)
        self.assertIn("루트 폴더가 아닙니다", err)

    def test_collect_summary_lines(self):
        with TempRepo() as repo:
            write(repo, "app.py", "def hello():\n    return 'hello'\n")
            code, _, err = run_cli(["pr", "--dry-run"], repo)
        self.assertIn("[INFO] 현재 브랜치: main", err)
        self.assertIn("[INFO] Git status 수집 완료: 1개 파일 변경 감지", err)
        self.assertRegex(err, r"\[INFO\] Git diff 수집 완료: \d+줄")


if __name__ == "__main__":
    unittest.main()
