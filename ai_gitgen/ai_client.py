"""Gemini REST API 클라이언트 — 표준 라이브러리 urllib 만 쓴다.

흐름: ① 요청 만들기(URL·헤더·JSON 본문) → ② 보내기(타임아웃) → ③ 응답 JSON 에서 글 꺼내기
→ ④ 실패하면 원인이 담긴 AIError 로 바꾸기. 키는 헤더(x-goog-api-key)로만 보낸다 —
URL 에 넣으면 오류 메시지·로그에 키가 찍힐 수 있다.
"""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
BASE_ENV = "AI_API_BASE"  # 고급: 다른 주소(사내 프록시·테스트 서버)로 보낼 때만
KEY_ENV_NAMES = ("AI_API_KEY", "GEMINI_API_KEY")

DEFAULT_MODEL = "gemini-flash-lite-latest"
DEFAULT_TEMPERATURE = 0.3
DEFAULT_MAX_TOKENS = 1024
DEFAULT_TIMEOUT = 30.0

# (요청, 타임아웃 초) → 응답 본문 bytes. 테스트는 이 자리에 가짜를 넣어 실제 호출 없이 돈다.
Transport = Callable[[urllib.request.Request, float], bytes]


class AIError(Exception):
    """AI 호출 실패 — 메시지에 사람이 읽을 원인이 들어 있다."""


class MissingKeyError(AIError):
    """키 환경변수가 비어 있다."""


@dataclass
class GenerationParams:
    model: str = DEFAULT_MODEL
    temperature: float = DEFAULT_TEMPERATURE
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout: float = DEFAULT_TIMEOUT


@dataclass
class GenerationResult:
    text: str
    finish_reason: str
    prompt_tokens: Optional[int] = None
    output_tokens: Optional[int] = None


def read_api_key(env: Optional[Mapping[str, str]] = None) -> str:
    """AI_API_KEY → GEMINI_API_KEY 순서로 읽는다. 둘 다 비면 MissingKeyError."""
    env = os.environ if env is None else env
    for name in KEY_ENV_NAMES:
        value = (env.get(name) or "").strip()
        if value:
            return value
    raise MissingKeyError("AI_API_KEY 환경변수가 설정되지 않았습니다.")


def urllib_transport(request: urllib.request.Request, timeout: float) -> bytes:
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (https 고정)
        return response.read()


class AIClient:
    """한 번 실행에서 쓰는 클라이언트. `calls` 가 이번 실행의 API 호출 횟수다."""

    def __init__(
        self,
        api_key: str,
        params: GenerationParams,
        transport: Transport = urllib_transport,
        api_root: Optional[str] = None,
    ) -> None:
        self._api_key = api_key
        self.params = params
        self._transport = transport
        self.api_root = (api_root or os.environ.get(BASE_ENV) or API_ROOT).rstrip("/")
        self.calls = 0
        self.prompt_tokens = 0  # 이번 실행 누적 — 비용 감각용(무료 할당량도 토큰으로 센다)
        self.output_tokens = 0

    # ① 요청 만들기 -----------------------------------------------------------
    def build_request(self, system: str, user: str) -> urllib.request.Request:
        body: Dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": self.params.temperature,
                "maxOutputTokens": self.params.max_tokens,
            },
        }
        url = f"{self.api_root}/models/{self.params.model}:generateContent"
        return urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "x-goog-api-key": self._api_key,
            },
            method="POST",
        )

    # ②③④ 보내고 꺼내기 --------------------------------------------------------
    def generate(self, system: str, user: str) -> GenerationResult:
        request = self.build_request(system, user)
        self.calls += 1
        try:
            raw = self._transport(request, self.params.timeout)
        except urllib.error.HTTPError as exc:
            raise AIError(self._redact(describe_http_error(exc))) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise AIError(self._timeout_message()) from exc
            raise AIError(f"네트워크 오류 — AI 서버에 연결하지 못했습니다({exc.reason}). 인터넷 연결을 확인하세요.") from exc
        except (socket.timeout, TimeoutError) as exc:
            raise AIError(self._timeout_message()) from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AIError("응답을 JSON 으로 읽지 못했습니다(서버 응답 형식 오류).") from exc
        result = parse_response(payload, self.params.max_tokens)
        self.prompt_tokens += result.prompt_tokens or 0
        self.output_tokens += result.output_tokens or 0
        return result

    def _timeout_message(self) -> str:
        return (
            f"시간 초과 — {self.params.timeout:g}초 안에 응답이 없습니다. "
            "잠시 후 다시 하거나 --timeout 을 늘리세요."
        )

    def _redact(self, text: str) -> str:
        # 서버가 어떤 경우에도 키를 되돌려 보내면 화면에 찍히지 않게 한 번 더 지운다.
        return text.replace(self._api_key, "***") if self._api_key else text


def describe_http_error(exc: urllib.error.HTTPError) -> str:
    """HTTP 상태 코드 + 서버가 준 error.message 로 원인 문장을 만든다."""
    detail = ""
    try:
        body = json.loads(exc.read().decode("utf-8"))
        detail = str(body.get("error", {}).get("message", "")).strip()
    except Exception:  # 본문이 JSON 이 아니어도 상태 코드로 설명한다
        detail = ""
    finally:
        exc.close()  # HTTPError 도 응답 연결을 들고 있다 — 다 읽었으면 닫는다
    code = exc.code
    lowered = detail.lower()
    if code in (401, 403) or "api key" in lowered:
        reason = "인증 실패 — API 키가 틀렸거나 권한이 없습니다. AI_API_KEY 값을 확인하세요."
    elif code == 404:
        reason = "모델을 찾을 수 없습니다 — --model 이름을 확인하세요."
    elif code == 429:
        reason = "요청 한도 초과 — 무료 할당량·분당 요청 수를 넘었습니다. 잠시 후 다시 하세요."
    elif code == 400:
        reason = "요청 형식 오류 — 옵션 값(--temperature·--max-tokens 등)을 확인하세요."
    elif 500 <= code < 600:
        reason = "AI 서버 오류 — 잠시 후 다시 하세요."
    else:
        reason = "요청 실패"
    suffix = f" (서버 메시지: {detail[:200]})" if detail else ""
    return f"HTTP {code} {reason}{suffix}"


def parse_response(payload: Any, max_tokens: int) -> GenerationResult:
    """`candidates[0].content.parts[].text` 를 이어 붙인다. 비었으면 이유를 붙여 AIError."""
    try:
        return _parse_response(payload, max_tokens)
    except (AttributeError, TypeError, KeyError, IndexError) as exc:
        # JSON 은 맞는데 모양이 다르다(null·배열·문자열 등) — 추적 정보 대신 원인 문장으로.
        raise AIError(f"응답 구조가 예상과 다릅니다({type(exc).__name__}). --model 이 generateContent 모델인지 확인하세요.") from exc


def _parse_response(payload: Any, max_tokens: int) -> GenerationResult:
    if not isinstance(payload, dict):
        raise TypeError("최상위가 객체가 아님")
    usage = payload.get("usageMetadata") or {}
    candidates = payload.get("candidates") or []
    if not candidates:
        block = (payload.get("promptFeedback") or {}).get("blockReason")
        if block:
            raise AIError(f"입력이 안전 필터에 막혔습니다(blockReason={block}). --safe-mode 로 다시 해 보세요.")
        raise AIError("응답에 생성 결과(candidates)가 없습니다.")
    first = candidates[0]
    finish = str(first.get("finishReason") or "UNKNOWN")
    parts = (first.get("content") or {}).get("parts") or []
    # thought: true 인 조각은 모델의 「생각」이라 결과물에서 뺀다.
    text = "".join(str(p.get("text", "")) for p in parts if not p.get("thought"))
    if not text.strip():
        if finish == "MAX_TOKENS":
            raise AIError(
                f"출력 토큰 상한(--max-tokens {max_tokens})에 걸려 글이 비었습니다. 값을 늘리세요."
            )
        raise AIError(f"생성된 글이 비어 있습니다(finishReason={finish}).")
    return GenerationResult(
        text=text,
        finish_reason=finish,
        prompt_tokens=usage.get("promptTokenCount"),
        output_tokens=usage.get("candidatesTokenCount"),
    )
