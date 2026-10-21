"""--safe-mode — AI 에 보내기 전에 diff 를 가리고(A) 줄인다(B).

(A) 마스킹: 키·토큰·비밀번호 대입·이메일·전화번호·주민등록번호 꼴을 `***MASKED***` 로 바꾼다.
(B) 전송 상한: 파일 N개(기본 10)·줄 M개(기본 200)까지만 보낸다.
순서가 중요하다 — **가린 다음에 자른다.** 먼저 자르면 여러 줄짜리 개인키가
BEGIN 줄만 잘려 나가 정규식에 안 걸리고 나머지 줄이 그대로 새어 나갈 수 있다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Pattern, Tuple

MASK = "***MASKED***"
DEFAULT_MAX_FILES = 10
DEFAULT_MAX_LINES = 200
LARGE_DIFF_LINES = 1000  # safe-mode 를 안 켰을 때 「크다」고 알려 줄 기준


@dataclass(frozen=True)
class MaskRule:
    name: str
    pattern: Pattern[str]
    keep_group: int = 0  # 이 번호의 그룹(예: `password=`)은 남기고 값만 가린다

    def apply(self, text: str) -> Tuple[str, int]:
        count = 0

        def repl(m: "re.Match[str]") -> str:
            nonlocal count
            if MASK in m.group(0):
                return m.group(0)
            count += 1
            return (m.group(self.keep_group) if self.keep_group else "") + MASK

        return self.pattern.sub(repl, text), count


def _rule(name: str, regex: str, flags: int = 0, keep_group: int = 0) -> MaskRule:
    return MaskRule(name, re.compile(regex, flags), keep_group)


# 구체적인 모양(키 접두사가 있는 것) → 일반적인 모양(이름=값) → 개인정보 순서로 건다.
DEFAULT_RULES: Tuple[MaskRule, ...] = (
    _rule(
        "private_key",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        re.DOTALL,
    ),
    _rule("google_api_key", r"AIza[0-9A-Za-z_\-]{35}"),
    _rule("google_token", r"\b(?:ya29|AQ)[.][0-9A-Za-z_\-]{20,}"),
    _rule("openai_key", r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}"),
    _rule("github_token", r"\bgh[pousr]_[A-Za-z0-9]{36,}|\bgithub_pat_[A-Za-z0-9_]{22,}"),
    _rule("aws_access_key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    _rule("slack_token", r"\bxox[abprs]-[0-9A-Za-z\-]{10,}"),
    _rule("jwt", r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    _rule("bearer", r"(\b[Bb]earer\s+)[A-Za-z0-9._~+/\-]{16,}=*", keep_group=1),
    # 코드·JSON: api_key = "…", "password": "…" — 따옴표 안 값만(따옴표 없는 max_tokens=1024 는 안 건드린다)
    _rule(
        "secret_assignment",
        r"""(\b[\w.-]*(?:api[_-]?key|secret|token|passw(?:or)?d|pwd)[\w.-]*['"]?[ \t]*[:=][ \t]*(['"]))"""
        # 값은 닫는 따옴표까지 통째로 — 빈칸 든 비밀번호(`"correct horse …"`)도 남김없이(OCR 2차)
        # 역슬래시로 이스케이프한 따옴표(\")는 끝으로 보지 않는다(OCR 3차)
        r"""(?!\*\*\*MASKED)(?:\\.|(?!\2)[^\\\n]){6,}(?=\2)""",
        re.IGNORECASE,
        keep_group=1,
    ),
    # .env·셸: API_KEY=…, export DB_PASSWORD=… — 대문자 이름의 줄 단위 대입
    _rule(
        "env_assignment",
        # [ \t] 만 쓴다 — \s 는 줄바꿈도 먹어서 `KEY=`(빈 값) 다음 줄을 값으로 가린다(실제로 겪었다).
        r"""^([+\- ]?[ \t]*(?:export[ \t]+)?[A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|PWD)[A-Z0-9_]*"""
        r"""[ \t]*=[ \t]*)"""
        # 따옴표 값은 닫는 따옴표까지(빈칸 포함), 따옴표 없는 값은 빈칸 전까지(셸 문법과 같다)
        r"""(?!['"]?\*\*\*MASKED)(?:"(?:\\.|[^"\\\n])+"|'(?:\\.|[^'\\\n])+'|[^\s'"]{4,})""",
        re.MULTILINE,
        keep_group=1,
    ),
    _rule("email", r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    _rule("kr_rrn", r"\b\d{6}-[1-4]\d{6}\b"),
    _rule("kr_phone", r"\b01[016789]-?\d{3,4}-?\d{4}\b"),
)


@dataclass
class SafePolicy:
    max_files: int = DEFAULT_MAX_FILES
    max_lines: int = DEFAULT_MAX_LINES
    rules: Tuple[MaskRule, ...] = DEFAULT_RULES


@dataclass
class SafeReport:
    masked: Dict[str, int] = field(default_factory=dict)
    files_total: int = 0
    files_sent: int = 0
    lines_total: int = 0
    lines_sent: int = 0

    @property
    def masked_total(self) -> int:
        return sum(self.masked.values())

    def masked_summary(self) -> str:
        return ", ".join(f"{k} {v}" for k, v in self.masked.items()) or "없음"


def compile_custom_rules(patterns: Iterable[str], prefix: str = "custom") -> Tuple[MaskRule, ...]:
    """사용자가 준 정규식들 → 규칙. 틀린 정규식이면 ValueError(무엇이 틀렸는지 포함)."""
    rules = []
    for i, regex in enumerate(patterns, 1):
        try:
            rules.append(MaskRule(f"{prefix}{i}", re.compile(regex)))
        except re.error as exc:
            raise ValueError(f"마스킹 정규식 `{regex}` 이 올바르지 않습니다: {exc}") from exc
    return tuple(rules)


def mask(text: str, rules: Iterable[MaskRule] = DEFAULT_RULES) -> Tuple[str, Dict[str, int]]:
    counts: Dict[str, int] = {}
    for rule in rules:
        text, n = rule.apply(text)
        if n:
            counts[rule.name] = counts.get(rule.name, 0) + n
    return text, counts


def split_files(diff: str) -> List[str]:
    """diff 전체를 `diff --git` 머리마다 파일 덩어리로 나눈다."""
    chunks: List[str] = []
    current: List[str] = []
    for line in diff.splitlines(keepends=True):
        if line.startswith("diff --git ") and current:
            chunks.append("".join(current))
            current = []
        current.append(line)
    if current:
        chunks.append("".join(current))
    return chunks


def limit(diff: str, max_files: int, max_lines: int) -> Tuple[str, int, int, int, int]:
    """앞에서부터 파일 max_files 개·줄 max_lines 개까지만 남긴다.
    돌려주는 값: (남긴 diff, 전체 파일 수, 보낸 파일 수, 전체 줄 수, 보낸 줄 수)."""
    chunks = split_files(diff)
    total_lines = len(diff.splitlines())
    kept: List[str] = []
    used = 0
    for chunk in chunks[:max_files]:
        lines = chunk.splitlines(keepends=True)
        room = max_lines - used
        if room <= 0:
            break
        if len(lines) > room:
            kept.append("".join(lines[:room]))
            used += room
            break
        kept.append(chunk)
        used += len(lines)
    text = "".join(kept)
    omitted_files = len(chunks) - len(kept)
    omitted_lines = total_lines - used
    if omitted_files > 0 or omitted_lines > 0:
        if text and not text.endswith("\n"):
            text += "\n"
        whole = f", 통째로 빠진 파일 {omitted_files}개" if omitted_files > 0 else ""
        text += f"... (safe-mode 상한: 이 뒤 {omitted_lines}줄 생략{whole})\n"
    return text, len(chunks), len(kept), total_lines, used


def apply(diff: str, policy: Optional[SafePolicy] = None) -> Tuple[str, SafeReport]:
    """가리기 → 자르기. AI 에 보낼 diff 와 무엇을 했는지 보고를 돌려준다."""
    policy = policy or SafePolicy()
    masked, counts = mask(diff, policy.rules)
    text, files_total, files_sent, lines_total, lines_sent = limit(
        masked, policy.max_files, policy.max_lines
    )
    report = SafeReport(
        masked=counts,
        files_total=files_total,
        files_sent=files_sent,
        lines_total=lines_total,
        lines_sent=lines_sent,
    )
    return text, report


def scan(diff: str, rules: Iterable[MaskRule] = DEFAULT_RULES) -> Dict[str, int]:
    """safe-mode 를 안 켰을 때 「이런 게 그대로 나간다」고 경고하려고 세기만 한다."""
    return mask(diff, rules)[1]
