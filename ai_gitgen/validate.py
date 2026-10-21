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

from .prompts import COMMIT_TITLE_MAX, COMMIT_TITLE_RECOMMENDED, PR_SECTIONS, PR_TITLE_MAX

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


# ------------------------------------------------------- 팀 컨벤션 타입 ----

def _type_head(title: str) -> str:
    """`Feat(cli): …` → `Feat`. 콜론이 없으면 빈 문자열."""
    if ":" not in title:
        return ""
    return re.sub(r"\(.*?\)|!$", "", title.split(":", 1)[0]).strip()


def normalize_type(title: str, types: Sequence[str]) -> str:
    """대소문자만 다른 타입(`feat:` ↔ `Feat:`)은 호출을 더 쓰지 않고 바로 맞춘다.
    스코프·느낌표(`feat(cli)!:`)는 그대로 둔다 — 타입 글자만 바꾼다."""
    head = _type_head(title)
    if not types or not head or head in types:
        return title
    for t in types:
        if t.lower() == head.lower():
            stripped = title.lstrip()
            return t + stripped[len(head) :]
    return title


def type_problem(title: str, types: Sequence[str]) -> str:
    if not types or not title or _type_head(title) in types:
        return ""
    return f"제목이 `<타입>: <요약>` 꼴이 아니다 — 타입은 {', '.join(types)} 중 하나"


def fallback_title(types: Sequence[str] = ()) -> str:
    """제목이 아예 비었을 때 마지막 수단. 컨벤션이 있으면 그 목록 안의 타입(Chore 우선)을 쓴다."""
    if not types:
        return "chore: 변경 사항 반영"
    default = next((t for t in types if t.lower() == "chore"), types[0])
    return f"{default}: 변경 사항 반영"


def fix_type(title: str, types: Sequence[str]) -> str:
    """재생성 뒤에도 타입이 틀리면: 알 수 없는 머리를 떼고 기본 타입(Chore 가 있으면 Chore)을 붙인다."""
    if not type_problem(title, types):
        return title
    rest = title.split(":", 1)[1].strip() if _type_head(title) else title
    default = next((t for t in types if t.lower() == "chore"), types[0])
    return f"{default}: {rest}"


def check_commit(msg: CommitMessage, changed_paths: Sequence[str], types: Sequence[str] = ()) -> Check:
    """미션 규칙: 제목 1줄 필수·최대 72자(50자 권장), 본문이 있으면 불릿 또는 파일 언급.
    팀 컨벤션(types)이 있으면 제목 타입도 본다."""
    check = Check()
    if type_problem(msg.title, types):
        check.errors.append(type_problem(msg.title, types))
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


def fix_commit(msg: CommitMessage, changed_paths: Sequence[str], types: Sequence[str] = ()) -> CommitMessage:
    """재생성 뒤에도 규칙을 어기면 마지막으로 강제로 맞춘다."""
    title = cut(fix_type(msg.title, types), COMMIT_TITLE_MAX) or fallback_title(types)
    body = msg.body
    if body and not any(BULLET_RE.match(ln) for ln in body.split("\n")):
        if not _mentions_file(body, changed_paths):
            files = ", ".join(changed_paths[:3]) or "(파일 정보 없음)"
            body = f"{body}\n\n- 변경 파일: {files}"
    return CommitMessage(title=title, body=body)


# ---------------------------------------------------------------- PR ----

PR_TITLE_RE = re.compile(r"^\s*(?:\*\*)?(?:TITLE|PR\s*Title|PR\s*제목|제목)(?:\*\*)?\s*[:：]\s*", re.IGNORECASE)
# "## Why", "### Why (변경 배경)", "**What**", "Why:" 처럼 흔들려도 같은 머리글로 읽는다.
HEADER_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*)?\s*(why|what|how\s*to\s*test)\s*"
    r"(?:[(（][^)）]*[)）])?\s*(?:\*\*)?\s*[:：]?\s*(?:\*\*)?\s*$",
    re.IGNORECASE,
)
OTHER_HEADER_RE = re.compile(r"^\s*#{1,6}\s+\S")
EXTRA = "__extra__"
PLACEHOLDER = "- (AI 초안에 없음 — 직접 채우세요)"


@dataclass
class PullRequest:
    title: str
    sections: "dict[str, list[str]]"  # 머리글 → 그 아래 줄들
    order: "list[str]" = field(default_factory=list)  # 나온 머리글 순서
    preamble: "list[str]" = field(default_factory=list)  # 머리글 앞에 붙은 잡문

    def render_body(self, checklist: Sequence[str] = ()) -> str:
        chunks = []
        for name in PR_SECTIONS:
            if name in self.sections:
                lines = "\n".join(self.sections[name]).strip("\n")
                chunks.append(f"## {name}\n{lines}".rstrip())
        if checklist:  # 팀 컨벤션의 체크리스트는 AI 가 아니라 설정에서 그대로 붙인다
            chunks.append("## Checklist\n" + "\n".join(f"- [ ] {item}" for item in checklist))
        return "\n\n".join(chunks)


def _canonical(header: str) -> str:
    key = re.sub(r"\s+", " ", header.strip().lower())
    return {"why": "Why", "what": "What", "how to test": "How to Test"}.get(key, header)


def parse_pr(text: str) -> PullRequest:
    title = ""
    sections: "dict[str, list[str]]" = {}
    order: "list[str]" = []
    preamble: "list[str]" = []
    current = None
    for line in clean_text(text).split("\n"):
        m = HEADER_RE.match(line)
        if m:
            current = _canonical(m.group(1))
            if current not in sections:
                sections[current] = []
                order.append(current)
            continue
        if OTHER_HEADER_RE.match(line):
            current = EXTRA  # 템플릿 밖 머리글(## Notes 등) — 그 아래 줄은 출력에서 뺀다
            sections.setdefault(EXTRA, []).append(line)
            continue
        if current is None:
            if not title and line.strip():
                title = strip_title(PR_TITLE_RE.sub("", line))
            elif line.strip():
                preamble.append(line)
            continue
        sections[current].append(line)
    return PullRequest(title=title, sections=sections, order=order, preamble=preamble)


def check_pr(pr: PullRequest, types: Sequence[str] = ()) -> Check:
    """미션 규칙: 제목 1줄·최대 80자, Why/What/How to Test 머리글 + 각 1개 이상 불릿."""
    check = Check()
    if type_problem(pr.title, types):
        check.errors.append(type_problem(pr.title, types))
    if not pr.title:
        check.errors.append("PR 제목이 비어 있다")
    elif len(pr.title) > PR_TITLE_MAX:
        check.errors.append(f"PR 제목이 {len(pr.title)}자다 — 최대 {PR_TITLE_MAX}자")
    for name in PR_SECTIONS:
        if name not in pr.sections:
            check.errors.append(f"`## {name}` 머리글이 없다")
        elif not any(BULLET_RE.match(ln) for ln in pr.sections[name]):
            check.errors.append(f"`## {name}` 아래에 불릿(`- `)이 없다")
    present = [n for n in pr.order if n in PR_SECTIONS]
    if not check.errors and present != list(PR_SECTIONS):
        check.warnings.append("머리글 순서가 Why → What → How to Test 가 아니어서 순서를 맞춰 출력합니다")
    if EXTRA in pr.sections:
        heads = [ln.strip() for ln in pr.sections[EXTRA] if OTHER_HEADER_RE.match(ln)]
        check.warnings.append(f"템플릿 밖 머리글({', '.join(heads)})과 그 내용은 출력에서 뺐습니다")
    if pr.preamble:
        check.warnings.append(f"머리글 앞의 잡문 {len(pr.preamble)}줄은 출력에서 뺐습니다")
    return check


def fix_pr(pr: PullRequest, types: Sequence[str] = ()) -> PullRequest:
    """재생성 뒤에도 어기면: 제목 자르기, 불릿 없는 줄은 불릿으로, 빈 칸은 자리표시 불릿."""
    sections: "dict[str, list[str]]" = {}
    for name in PR_SECTIONS:
        lines = [ln for ln in pr.sections.get(name, []) if ln.strip()]
        if lines and not any(BULLET_RE.match(ln) for ln in lines):
            lines = [f"- {ln.strip()}" for ln in lines]
        sections[name] = lines or [PLACEHOLDER]
    title = cut(fix_type(pr.title, types), PR_TITLE_MAX) or fallback_title(types)
    return PullRequest(title=title, sections=sections, order=list(PR_SECTIONS))
