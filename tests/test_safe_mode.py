"""--safe-mode — (A) 마스킹, (B) 전송 상한, 보너스 3 정규식·상한 조정."""

from __future__ import annotations

import unittest

from ai_gitgen import safe_mode
from ai_gitgen.safe_mode import MASK, SafePolicy, apply, compile_custom_rules, limit, mask
from tests.fakes import FakeTransport
from tests.helpers import TempRepo, git, write
from tests.test_git_collect import run_cli

# 테스트용 가짜 비밀값 — 모양만 진짜와 같다.
FAKE_GOOGLE = "AIza" + "SyA1234567890abcdefghijklmnopqrstuv"
FAKE_GH = "ghp_" + "abcdefghijklmnopqrstuvwxyz0123456789"
FAKE_AQ = "AQ" + "." + "Ab3dEfGhIjKlMnOpQrStUvWx"  # 소스에 그 접두사를 그대로 두지 않는다

SECRET_DIFF = f"""diff --git a/config.py b/config.py
--- a/config.py
+++ b/config.py
@@ -1,2 +1,8 @@
+API_KEY = "{FAKE_GOOGLE}"
+GITHUB = "{FAKE_GH}"
+TOKEN2 = "{FAKE_AQ}"
+ADMIN_EMAIL = "jhoh@example.com"
+password = "hunter2hunter2"
+max_tokens = 1024
+PHONE = "010-1234-5678"
"""


class MaskTest(unittest.TestCase):
    def test_default_rules(self):
        text, counts = mask(SECRET_DIFF)
        for secret in (FAKE_GOOGLE, FAKE_GH, FAKE_AQ, "jhoh@example.com", "hunter2hunter2", "010-1234-5678"):
            self.assertNotIn(secret, text)
        self.assertIn("max_tokens = 1024", text)  # 비밀이 아닌 숫자 대입은 그대로
        self.assertIn(f'API_KEY = "{MASK}"', text)  # 이름은 남기고 값만 가린다
        self.assertEqual(counts["google_api_key"], 1)
        self.assertEqual(counts["email"], 1)

    def test_env_assignment_does_not_eat_next_line(self):
        text, _ = mask("+GEMINI_API_KEY=\n+contact: me\n+DB_PASSWORD=s3cr3tpw\n")
        self.assertEqual(text, f"+GEMINI_API_KEY=\n+contact: me\n+DB_PASSWORD={MASK}\n")

    def test_private_key_block(self):
        diff = "+-----BEGIN RSA PRIVATE KEY-----\n+MIIEowIBAAKCAQEA\n+-----END RSA PRIVATE KEY-----\n"
        text, counts = mask(diff)
        self.assertNotIn("MIIEow", text)
        self.assertEqual(counts, {"private_key": 1})

    def test_mask_is_idempotent(self):
        once, _ = mask(SECRET_DIFF)
        twice, counts = mask(once)
        self.assertEqual(once, twice)
        self.assertEqual(counts, {})

    def test_custom_rule(self):
        rules = compile_custom_rules([r"EMP-\d{6}"])
        text, counts = mask("+사번 EMP-123456\n", safe_mode.DEFAULT_RULES + rules)
        self.assertEqual(text, f"+사번 {MASK}\n")
        self.assertEqual(counts, {"custom1": 1})

    def test_bad_custom_rule(self):
        with self.assertRaises(ValueError) as ctx:
            compile_custom_rules(["(unclosed"])
        self.assertIn("(unclosed", str(ctx.exception))


def many_files_diff(files: int, lines_each: int) -> str:
    out = []
    for i in range(files):
        out.append(f"diff --git a/f{i}.py b/f{i}.py\n")
        out.extend(f"+line {j}\n" for j in range(lines_each - 1))
    return "".join(out)


class LimitTest(unittest.TestCase):
    def test_file_limit(self):
        text, total, sent, lines_total, lines_sent = limit(many_files_diff(12, 5), 10, 200)
        self.assertEqual((total, sent, lines_total, lines_sent), (12, 10, 60, 50))
        self.assertNotIn("f10.py", text)
        self.assertIn("safe-mode 상한: 이 뒤 10줄 생략, 통째로 빠진 파일 2개", text)

    def test_line_limit_cuts_inside_file(self):
        text, total, sent, lines_total, lines_sent = limit(many_files_diff(3, 100), 10, 200)
        self.assertEqual((sent, lines_sent), (2, 200))
        self.assertEqual(len(text.splitlines()), 201)  # 200줄 + 생략 안내 1줄
        self.assertTrue(text.endswith("... (safe-mode 상한: 이 뒤 100줄 생략, 통째로 빠진 파일 1개)\n"))

    def test_under_limit_untouched(self):
        diff = many_files_diff(2, 3)
        self.assertEqual(limit(diff, 10, 200)[0], diff)

    def test_mask_before_limit(self):
        # 개인키가 상한 경계에 걸쳐도, 자르기 전에 가리므로 본문 줄이 새지 않는다.
        diff = "diff --git a/k b/k\n+-----BEGIN RSA PRIVATE KEY-----\n+SECRETLINE1\n+SECRETLINE2\n+-----END RSA PRIVATE KEY-----\n"
        text, report = apply(diff, SafePolicy(max_lines=2))
        self.assertNotIn("SECRETLINE", text)
        self.assertEqual(report.masked, {"private_key": 1})


class SafeModeCliTest(unittest.TestCase):
    GOOD = "chore: 설정 값 추가\n\n- config.py 에 설정 상수 추가"

    def secret_repo(self, repo):
        write(repo, "config.py", "")
        git(repo, "add", "config.py")
        git(repo, "commit", "-qm", "config")
        write(repo, "config.py", "".join(ln[1:] + "\n" for ln in SECRET_DIFF.splitlines() if ln.startswith("+") and not ln.startswith("+++")))

    def test_off_sends_raw_and_warns(self):
        fake = FakeTransport(self.GOOD)
        with TempRepo() as repo:
            self.secret_repo(repo)
            code, _, err = run_cli(["commit"], repo, transport=fake)
        sent = fake.body()["contents"][0]["parts"][0]["text"]
        self.assertIn(FAKE_GOOGLE, sent)
        self.assertIn("[WARN] diff 에 민감정보로 보이는 값", err)
        self.assertIn("--safe-mode 를 권장", err)

    def test_on_masks_before_send(self):
        fake = FakeTransport(self.GOOD)
        with TempRepo() as repo:
            self.secret_repo(repo)
            code, _, err = run_cli(["commit", "--safe-mode"], repo, transport=fake)
        sent = fake.body()["contents"][0]["parts"][0]["text"]
        for secret in (FAKE_GOOGLE, FAKE_GH, FAKE_AQ, "jhoh@example.com", "hunter2hunter2"):
            self.assertNotIn(secret, sent)
        self.assertIn("[INFO] safe-mode: 마스킹", err)
        self.assertIn("[INFO] safe-mode: 파일 1/1개", err)
        self.assertEqual(code, 0)

    def test_limits_from_options(self):
        with TempRepo() as repo:
            for i in range(4):
                write(repo, f"m{i}.py", "x = 0\n")
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "m")
            for i in range(4):
                write(repo, f"m{i}.py", "x = 1\n")
            code, out, err = run_cli(["commit", "--dry-run", "--safe-mode", "--max-files", "2"], repo, env={})
        self.assertIn("safe-mode: 파일 2/4개", err)
        self.assertIn("상한 파일 2개 · 200줄", err)
        self.assertNotIn("m3.py b/m3.py", out)

    def test_safe_options_need_safe_mode(self):
        import contextlib
        import io

        with TempRepo() as repo, contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as ctx:
            run_cli(["commit", "--max-lines", "50"], repo)
        self.assertEqual(ctx.exception.code, 2)

    def test_bad_regex_is_error(self):
        with TempRepo() as repo:
            write(repo, "app.py", "x\n")
            code, _, err = run_cli(["commit", "--safe-mode", "--mask-pattern", "(oops"], repo)
        self.assertEqual(code, 1)
        self.assertIn("마스킹 정규식", err)


if __name__ == "__main__":
    unittest.main()
