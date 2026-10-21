"""가짜 전송층 — 실제 Gemini 를 부르지 않고 응답·실패를 흉내 낸다."""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any, List, Union

FAKE_KEY = "test-key-not-real-0000"


def gemini_body(text: str, finish: str = "STOP") -> bytes:
    payload = {
        "candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}],
        "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 40, "totalTokenCount": 160},
    }
    return json.dumps(payload).encode("utf-8")


def http_error(code: int, message: str = "") -> urllib.error.HTTPError:
    body = json.dumps({"error": {"code": code, "message": message}}).encode("utf-8")
    return urllib.error.HTTPError("https://example.invalid", code, "err", {}, io.BytesIO(body))  # type: ignore[arg-type]


class FakeTransport:
    """차례대로 응답(bytes) 또는 예외를 돌려준다. 받은 요청은 `requests` 에 쌓인다."""

    def __init__(self, *replies: Union[bytes, str, BaseException]) -> None:
        self.replies: List[Any] = list(replies)
        self.requests: List[Any] = []
        self.timeouts: List[float] = []

    def __call__(self, request: Any, timeout: float) -> bytes:
        self.requests.append(request)
        self.timeouts.append(timeout)
        if not self.replies:
            raise AssertionError("예상보다 API 호출이 많다")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, str):
            return gemini_body(reply)
        return reply

    @property
    def calls(self) -> int:
        return len(self.requests)

    def body(self, index: int = -1) -> dict:
        return json.loads(self.requests[index].data.decode("utf-8"))
