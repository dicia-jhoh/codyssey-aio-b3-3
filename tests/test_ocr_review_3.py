"""OCR 3차 리뷰 지적 — 재현한 3건을 고쳤고, 그 재현을 여기서 단언한다."""

from __future__ import annotations

import unittest

from ai_gitgen.safe_mode import MASK, mask
from ai_gitgen.validate import CommitMessage, fix_commit, fix_pr, parse_pr


class EscapedQuoteTest(unittest.TestCase):
    def test_code_assignment_with_escaped_quote(self):
        text, _ = mask('password = "abcde\\"rest"\n')
        self.assertEqual(text, f'password = "{MASK}"\n')

    def test_env_assignment_with_escaped_quote(self):
        text, _ = mask('+PASSWORD="abcde\\"restsecret"\n')
        self.assertNotIn("restsecret", text)


class LongTypeFallbackTest(unittest.TestCase):
    def test_fallback_respects_limits(self):
        types = ("X" * 80,)
        self.assertLessEqual(len(fix_commit(CommitMessage(""), [], types).title), 72)
        self.assertLessEqual(len(fix_pr(parse_pr(""), types).title), 80)


if __name__ == "__main__":
    unittest.main()
