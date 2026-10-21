"""생성 결과 검증과 다듬기.

정책(README 「5. 출력 형식 검증」): ① 받은 글을 정리(코드 블록·따옴표 제거) → ② 규칙 검사 →
③ 어기면 이유를 붙여 **1회만 재생성** → ④ 그래도 어기면 **후처리**(자르기·빠진 줄 채우기)로
규칙을 강제하고 [WARN] 으로 알린다. 그래서 API 호출은 최대 2회다.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List, Sequence

from .prompts import COMMIT_TITLE_MAX, COMMIT_TITLE_RECOMMENDED

BULLET_RE = re.compile(r"^\s*[-*•]\s+\S")
FENCE_RE = re.compile(r"^\s*```[\w-]*\s*$")
TITLE_LABEL_RE = re.compile(r"^(?:#+\s*)?(?:커밋\s*)?(?:제목|title|subject)\s*[:：]\s*", re.IGNORECASE)


@dataclass
class Check:
    """검사 결과. errors 가 있으면 규칙 위반(재생성 대상), warnings 는 알림만."""

    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class CommitMessage:
    title: str
    body: str = ""

    def render(self) -> str:
        return self.title + (f"\n\n{self.body}" if self.body else "")


def clean_text(text: str) -> str:
    """AI 가 붙이는 ``` 코드 블록 줄, 앞뒤 빈 줄을 걷어낸다."""
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n") if not FENCE_RE.match(ln)]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def strip_title(line: str) -> str:
    """제목 줄의 `제목:` 라벨, 감싼 따옴표·백틱, 끝 마침표를 뗀다."""
    line = TITLE_LABEL_RE.sub("", line.strip())
    line = line.strip("*").strip()  # **굵게** 표시
    while len(line) >= 2 and line[0] == line[-1] and line[0] in "`\"'":
        line = line[1:-1].strip()
    return line.rstrip("。.").rstrip()


def parse_commit(text: str) -> CommitMessage:
    lines = clean_text(text).split("\n")
    title = strip_title(lines[0]) if lines else ""
    body = "\n".join(lines[1:]).strip("\n")
    return CommitMessage(title=title, body=body.strip())


def _mentions_file(body: str, paths: Sequence[str]) -> bool:
    for path in paths:
        names = {path, os.path.basename(path), os.path.splitext(os.path.basename(path))[0]}
        if any(n and len(n) >= 2 and n in body for n in names):
            return True
    return False


def check_commit(msg: CommitMessage, changed_paths: Sequence[str]) -> Check:
    """미션 규칙: 제목 1줄 필수·최대 72자(50자 권장), 본문이 있으면 불릿 또는 파일 언급."""
    check = Check()
    if not msg.title:
        check.errors.append("커밋 제목(첫 줄)이 비어 있다")
    elif len(msg.title) > COMMIT_TITLE_MAX:
        check.errors.append(f"커밋 제목이 {len(msg.title)}자다 — 최대 {COMMIT_TITLE_MAX}자")
    elif len(msg.title) > COMMIT_TITLE_RECOMMENDED:
        check.warnings.append(f"커밋 제목 {len(msg.title)}자 — 권장 {COMMIT_TITLE_RECOMMENDED}자 초과")
    if msg.body:
        bullets = [ln for ln in msg.body.split("\n") if BULLET_RE.match(ln)]
        if not bullets and not _mentions_file(msg.body, changed_paths):
            check.errors.append("본문에 불릿(`- `)도, 바뀐 파일 이름도 없다 — 둘 중 하나 이상 필요")
        long_lines = [ln for ln in msg.body.split("\n") if len(ln) > COMMIT_TITLE_MAX]
        if long_lines:
            check.warnings.append(f"본문에 {COMMIT_TITLE_MAX}자 넘는 줄 {len(long_lines)}개")
    return check


def cut(text: str, limit: int) -> str:
    """limit 글자 안에서 마지막 빈칸 앞까지 자른다(단어 중간을 덜 자르려고)."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    space = head.rfind(" ")
    return (head[:space] if space >= limit // 2 else head).rstrip(" ,·-:")


def fix_commit(msg: CommitMessage, changed_paths: Sequence[str]) -> CommitMessage:
    """재생성 뒤에도 규칙을 어기면 마지막으로 강제로 맞춘다."""
    title = cut(msg.title, COMMIT_TITLE_MAX) or "chore: 변경 사항 반영"
    body = msg.body
    if body and not any(BULLET_RE.match(ln) for ln in body.split("\n")):
        if not _mentions_file(body, changed_paths):
            files = ", ".join(changed_paths[:3]) or "(파일 정보 없음)"
            body = f"{body}\n\n- 변경 파일: {files}"
    return CommitMessage(title=title, body=body)
