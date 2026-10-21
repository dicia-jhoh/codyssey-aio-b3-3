"""생성 → 검사 → (1회 재생성) → (후처리) 흐름 한 곳."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Generic, TypeVar

from . import console
from .ai_client import AIClient, AIError
from .prompts import Prompt, retry_prompt
from .validate import Check

T = TypeVar("T")

MAX_CALLS = 2  # 첫 호출 1 + 재생성 1 — 미션 권장 「1회 실행 1~2회」


@dataclass
class Outcome(Generic[T]):
    value: T
    check: Check
    regenerated: bool = False
    postprocessed: bool = False


def run(
    client: AIClient,
    prompt: Prompt,
    parse: Callable[[str], T],
    check: Callable[[T], Check],
    fix: Callable[[T], T],
) -> Outcome[T]:
    """첫 호출이 규칙을 지키면 끝(1회). 어기면 무엇이 틀렸는지 알려 주고 1회 재생성(2회).
    재생성도 어기거나 재생성 호출 자체가 실패하면 후처리로 규칙을 강제한다."""
    _announce(client)
    first = client.generate(prompt.system, prompt.user)
    value = parse(first.text)
    result = check(value)
    _warn_truncated(first.finish_reason)
    if result.ok:
        return Outcome(value, result)

    console.warn("형식 검사 실패: " + " / ".join(result.errors))
    console.info(f"규칙 위반 이유를 붙여 1회 재생성합니다 ({client.calls + 1}/{MAX_CALLS})")
    try:
        second = client.generate(*_pair(retry_prompt(prompt, first.text, result.errors)))
    except AIError as exc:
        console.warn(f"재생성 호출 실패 — 첫 결과를 후처리합니다: {exc}")
        return _postprocess(value, check, fix, regenerated=False)
    value2 = parse(second.text)
    result2 = check(value2)
    _warn_truncated(second.finish_reason)
    if result2.ok:
        return Outcome(value2, result2, regenerated=True)
    console.warn("재생성 결과도 규칙 위반: " + " / ".join(result2.errors))
    return _postprocess(value2, check, fix, regenerated=True)


def _postprocess(value: T, check: Callable[[T], Check], fix: Callable[[T], T], *, regenerated: bool) -> Outcome[T]:
    fixed = fix(value)
    console.warn("후처리로 규칙에 맞췄습니다(자르기·빠진 항목 채우기) — 적용 전에 꼭 읽어 보세요")
    return Outcome(fixed, check(fixed), regenerated=regenerated, postprocessed=True)


def _pair(prompt: Prompt) -> "tuple[str, str]":
    return prompt.system, prompt.user


def _announce(client: AIClient) -> None:
    p = client.params
    console.info(
        f"AI API 요청 중... (모델 {p.model} · temperature {p.temperature:g} · max-tokens {p.max_tokens})"
    )


def _warn_truncated(finish_reason: str) -> None:
    if finish_reason == "MAX_TOKENS":
        console.warn("출력이 --max-tokens 상한에서 잘렸습니다. 끝부분이 빠졌을 수 있어요 — 값을 늘려 보세요")
