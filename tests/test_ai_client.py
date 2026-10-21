"""AI API 연동(요구사항 2) — 요청 구성·응답 처리·예외 대응."""

from __future__ import annotations

import json
import socket
import unittest
import urllib.error

from ai_gitgen.ai_client import (
    AIClient,
    AIError,
    GenerationParams,
    MissingKeyError,
    parse_response,
    read_api_key,
)
from tests.fakes import FAKE_KEY, FakeTransport, gemini_body, http_error


def client(transport, **params):
    return AIClient(FAKE_KEY, GenerationParams(**params), transport=transport, api_root="https://api.test/v1beta")


class ReadKeyTest(unittest.TestCase):
    def test_ai_api_key_first(self):
        self.assertEqual(read_api_key({"AI_API_KEY": "a", "GEMINI_API_KEY": "g"}), "a")

    def test_gemini_api_key_fallback(self):
        self.assertEqual(read_api_key({"GEMINI_API_KEY": " g "}), "g")

    def test_missing_key(self):
        with self.assertRaises(MissingKeyError) as ctx:
            read_api_key({"AI_API_KEY": "  "})
        self.assertEqual(str(ctx.exception), "AI_API_KEY 환경변수가 설정되지 않았습니다.")


class RequestTest(unittest.TestCase):
    def test_request_shape(self):
        fake = FakeTransport("feat: 안녕")
        c = client(fake, model="m-1", temperature=0.7, max_tokens=300, timeout=12)
        result = c.generate("시스템 지시", "사용자 입력")
        req = fake.requests[0]
        self.assertEqual(req.full_url, "https://api.test/v1beta/models/m-1:generateContent")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("X-goog-api-key"), FAKE_KEY)
        self.assertNotIn(FAKE_KEY, req.full_url)  # 키는 URL 에 넣지 않는다
        body = fake.body()
        self.assertEqual(body["systemInstruction"]["parts"][0]["text"], "시스템 지시")
        self.assertEqual(body["contents"][0]["parts"][0]["text"], "사용자 입력")
        self.assertEqual(body["generationConfig"], {"temperature": 0.7, "maxOutputTokens": 300})
        self.assertEqual(fake.timeouts, [12])
        self.assertEqual(result.text, "feat: 안녕")
        self.assertEqual(result.prompt_tokens, 120)
        self.assertEqual(c.calls, 1)


class ErrorTest(unittest.TestCase):
    def assert_error(self, reply, *needles):
        c = client(FakeTransport(reply))
        with self.assertRaises(AIError) as ctx:
            c.generate("s", "u")
        for needle in needles:
            self.assertIn(needle, str(ctx.exception))
        self.assertEqual(c.calls, 1)
        return str(ctx.exception)

    def test_invalid_key_400(self):
        self.assert_error(http_error(400, "API key not valid. Please pass a valid API key."), "HTTP 400", "인증 실패")

    def test_forbidden_403(self):
        self.assert_error(http_error(403, "Permission denied"), "HTTP 403", "인증 실패", "Permission denied")

    def test_model_not_found_404(self):
        self.assert_error(http_error(404, "models/x is not found"), "HTTP 404", "--model")

    def test_rate_limit_429(self):
        self.assert_error(http_error(429, "Resource has been exhausted"), "HTTP 429", "한도")

    def test_server_500(self):
        self.assert_error(http_error(503, "overloaded"), "HTTP 503", "서버 오류")

    def test_network_error(self):
        self.assert_error(urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")), "네트워크 오류")

    def test_timeout_raw(self):
        self.assert_error(socket.timeout("timed out"), "시간 초과", "--timeout")

    def test_timeout_wrapped(self):
        self.assert_error(urllib.error.URLError(socket.timeout("timed out")), "시간 초과")

    def test_not_json(self):
        self.assert_error(b"<html>bad gateway</html>", "JSON")

    def test_key_never_echoed(self):
        msg = self.assert_error(http_error(400, f"bad key {FAKE_KEY}"), "HTTP 400")
        self.assertNotIn(FAKE_KEY, msg)


class ParseResponseTest(unittest.TestCase):
    def test_skips_thought_parts_and_joins(self):
        payload = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": "생각 중", "thought": True}, {"text": "feat: a"}, {"text": "\n\n- b"}]}}]}
        self.assertEqual(parse_response(payload, 100).text, "feat: a\n\n- b")

    def test_blocked_prompt(self):
        with self.assertRaises(AIError) as ctx:
            parse_response({"promptFeedback": {"blockReason": "SAFETY"}}, 100)
        self.assertIn("blockReason=SAFETY", str(ctx.exception))

    def test_max_tokens_empty(self):
        payload = json.loads(gemini_body("", finish="MAX_TOKENS"))
        with self.assertRaises(AIError) as ctx:
            parse_response(payload, 16)
        self.assertIn("--max-tokens 16", str(ctx.exception))

    def test_max_tokens_partial_text_kept(self):
        payload = json.loads(gemini_body("feat: 잘린", finish="MAX_TOKENS"))
        result = parse_response(payload, 16)
        self.assertEqual((result.text, result.finish_reason), ("feat: 잘린", "MAX_TOKENS"))


class CliOptionTest(unittest.TestCase):
    def parse(self, *argv):
        from ai_gitgen.cli import build_parser, params_from_args

        parser = build_parser()
        return params_from_args(parser, parser.parse_args(list(argv)))

    def test_defaults(self):
        p = self.parse("commit")
        self.assertEqual((p.model, p.temperature, p.max_tokens, p.timeout), ("gemini-flash-lite-latest", 0.3, 1024, 30.0))

    def test_override(self):
        p = self.parse("pr", "--model", "gemini-2.5-flash", "--temperature", "1.2", "--max-tokens", "300")
        self.assertEqual((p.model, p.temperature, p.max_tokens), ("gemini-2.5-flash", 1.2, 300))

    def test_single_dash_aliases_from_mission_text(self):
        p = self.parse("commit", "-model", "m2", "-temperature", "0.9", "-max-tokens", "200")
        self.assertEqual((p.model, p.temperature, p.max_tokens), ("m2", 0.9, 200))

    def test_out_of_range_exit_2(self):
        import contextlib
        import io

        for argv in (["commit", "--temperature", "3"], ["commit", "--max-tokens", "0"], ["pr", "--model", "a/b"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                self.parse(*argv)
            self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
