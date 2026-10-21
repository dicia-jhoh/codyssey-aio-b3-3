"""git 변경 사항 수집 — `git status` 와 `git diff` 두 명령만 쓴다.

미션 제약 「Git 변경 사항 수집은 git status, git diff 범위로 제한」을 지키려고
브랜치 이름도 `git status --branch` 의 첫 줄(`## main`)에서 읽는다.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

# 한글 파일 이름이 "\355\225\234" 처럼 깨지지 않게 하고, 사용자의 diff 도구·색 설정을 끈다.
GIT_BASE = ["git", "-c", "core.quotepath=off"]
# 접두사를 a/·b/ 로 못 박는다 — 사용자 설정 diff.mnemonicPrefix·diff.noprefix 가 켜져 있으면
# "c/x i/x"·"x x" 로 바뀌어 파일 경로 뽑기가 틀어진다(이 PC 에서 실제로 겪었다).
DIFF_FLAGS = ["--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/"]

Runner = Callable[[Sequence[str], str], str]


class GitError(Exception):
    """git 을 못 돌렸거나 git 저장소 루트가 아닐 때."""


@dataclass
class FileChange:
    """`git status --porcelain` 한 줄."""

    path: str
    code: str  # 두 글자 상태 코드(예: "M ", " M", "A ", "??")

    @property
    def untracked(self) -> bool:
        return self.code == "??"

    @property
    def staged(self) -> bool:
        return not self.untracked and self.code[0] not in (" ", "?")

    @property
    def label(self) -> str:
        """사람이 읽는 상태 이름."""
        names = {"M": "수정", "A": "추가", "D": "삭제", "R": "이름 변경", "C": "복사", "U": "충돌"}
        if self.untracked:
            return "새 파일(추적 안 됨)"
        for ch in self.code:
            if ch in names:
                return names[ch]
        return self.code.strip() or "?"


@dataclass
class GitChanges:
    """한 번 실행에서 모은 변경 사항 전부."""

    branch: Optional[str]
    files: List[FileChange] = field(default_factory=list)
    staged_diff: str = ""
    unstaged_diff: str = ""
    branch_diff: str = ""  # pr 명령에서만: <base>...HEAD
    base: Optional[str] = None

    @property
    def tracked_files(self) -> List[FileChange]:
        return [f for f in self.files if not f.untracked]

    @property
    def untracked_files(self) -> List[str]:
        return [f.path for f in self.files if f.untracked]

    @property
    def diff(self) -> str:
        """AI 에 넘길 diff 전체(브랜치 커밋분 → 스테이지 → 작업 폴더 순)."""
        parts = [self.branch_diff, self.staged_diff, self.unstaged_diff]
        return "".join(p if p.endswith("\n") or not p else p + "\n" for p in parts)

    @property
    def diff_line_count(self) -> int:
        return len(self.diff.splitlines())

    @property
    def has_diff(self) -> bool:
        return bool(self.diff.strip())

    def only_staged(self) -> "GitChanges":
        """`commit --staged`: 다음 `git commit` 에 실제로 들어갈 것(스테이지)만 남긴다."""
        return GitChanges(
            branch=self.branch,
            files=[f for f in self.files if f.staged],
            staged_diff=self.staged_diff,
            base=self.base,
        )


def default_runner(args: Sequence[str], cwd: str) -> str:
    """git 을 실제로 실행하고 stdout 을 돌려준다. 실패하면 GitError."""
    try:
        proc = subprocess.run(
            list(args),
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git 명령을 찾을 수 없습니다. Git 을 설치했는지 확인하세요.") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        reason = detail[0] if detail else f"종료 코드 {proc.returncode}"
        raise GitError(f"`{' '.join(args[3:])}` 실패: {reason}")
    return proc.stdout


def ensure_repo_root(cwd: str) -> None:
    """실행 위치가 git 저장소 **루트**인지 본다(미션: 프로젝트 루트에서 실행).

    `.git` 이 폴더(보통)든 파일(worktree·submodule)이든 루트에만 있다.
    git 명령을 하나 더 늘리지 않으려고 파일 시스템으로 확인한다.
    """
    if not os.path.exists(os.path.join(cwd, ".git")):
        raise GitError(
            "여기는 Git 저장소의 루트 폴더가 아닙니다. "
            "`git init` 으로 만든(또는 clone 한) 프로젝트의 맨 위 폴더에서 실행하세요."
        )


def parse_status(text: str) -> "tuple[Optional[str], List[FileChange]]":
    """`git status --porcelain=v1 --branch -z` 출력 → (브랜치, 파일 목록).

    `-z` 를 쓰면 항목이 NUL(\\0)로 나뉘고 경로를 따옴표로 감싸지 않는다. 그래서 이름에
    ` -> `·빈칸·탭이 있어도 그대로 읽힌다. 이름 변경(R)·복사(C)는 `XY 새이름\\0옛이름\\0` 꼴이다.
    """
    branch: Optional[str] = None
    files: List[FileChange] = []
    entries = text.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if entry.startswith("## "):
            branch = _parse_branch(entry[3:])
            continue
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if "R" in code or "C" in code:
            i += 1  # 다음 항목은 옛 이름 — 건너뛴다
        files.append(FileChange(path=path, code=code))
    return branch, files


def _parse_branch(head: str) -> Optional[str]:
    if head.startswith("No commits yet on "):
        return head[len("No commits yet on ") :].strip()
    if head.startswith("HEAD (no branch)"):
        return None
    return head.split("...", 1)[0].strip()


_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def c_unquote(path: str) -> str:
    """git 이 특수문자 경로를 감싸는 C 따옴표 형식(\"a\\tb\", \\303\\251 같은 8진수)을 푼다."""
    if not (len(path) >= 2 and path[0] == path[-1] == '"'):
        return path
    body, out, i = path[1:-1], bytearray(), 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            octal = body[i + 1 : i + 4]
            if len(octal) == 3 and all(c in "01234567" for c in octal):
                out.append(int(octal, 8))
                i += 4
                continue
            if nxt in _C_ESCAPES:
                out.append(_C_ESCAPES[nxt])
                i += 2
                continue
        out += ch.encode("utf-8")
        i += 1
    return out.decode("utf-8", errors="replace")


def collect(
    cwd: str,
    *,
    base: Optional[str] = None,
    runner: Runner = default_runner,
) -> GitChanges:
    """status·diff 를 모은다. `base` 를 주면(pr 명령) `<base>...HEAD` 커밋분도 더한다."""
    ensure_repo_root(cwd)
    status = runner(
        [*GIT_BASE, "status", "--porcelain=v1", "--branch", "--untracked-files=all", "-z"], cwd
    )
    branch, files = parse_status(status)
    staged = runner([*GIT_BASE, "diff", "--cached", *DIFF_FLAGS], cwd)
    unstaged = runner([*GIT_BASE, "diff", *DIFF_FLAGS], cwd)
    branch_diff = ""
    if base is not None and branch != base:
        # 세 점(...) = base 와 갈라진 지점부터 HEAD 까지 — PR 에 올라갈 커밋들의 변경.
        branch_diff = runner([*GIT_BASE, "diff", *DIFF_FLAGS, f"{base}...HEAD"], cwd)
    return GitChanges(
        branch=branch,
        files=files,
        staged_diff=staged,
        unstaged_diff=unstaged,
        branch_diff=branch_diff,
        base=base,
    )


def changed_paths_from_diff(diff: str) -> List[str]:
    """diff 텍스트에서 바뀐 파일 경로를 순서대로 뽑는다(중복 제거).

    `diff --git a/X b/X` 머리는 X 에 ` b/` 가 들어 있으면 경계가 모호하다. 그래서 파일마다
    ① `rename to` ② `+++ b/X` ③ `--- a/X`(삭제) ④ 머리의 좌우 대칭 순으로 확인한다.
    첫 `@@` 뒤(내용 줄)는 보지 않는다 — 내용에 `+++ b/` 로 시작하는 줄이 있어도 속지 않는다.
    """
    seen: List[str] = []
    for chunk in _file_chunks(diff):
        path = _chunk_path(chunk)
        if path and path not in seen:
            seen.append(path)
    return seen


def _file_chunks(diff: str) -> List[List[str]]:
    chunks: List[List[str]] = []
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            chunks.append([line])
        elif chunks:
            chunks[-1].append(line)
    return chunks


def _side(raw: str, prefix: str) -> Optional[str]:
    raw = c_unquote(raw.rstrip("\t"))  # 빈칸 든 경로 뒤에 git 이 탭을 붙인다
    if raw == "/dev/null":
        return None
    return raw[len(prefix) :] if raw.startswith(prefix) else raw


def _chunk_path(chunk: List[str]) -> Optional[str]:
    new = old = None
    for line in chunk[1:]:
        if line.startswith("@@"):
            break
        if line.startswith("rename to "):
            return c_unquote(line[len("rename to ") :])
        if line.startswith("+++ "):
            new = _side(line[4:], "b/")
        elif line.startswith("--- "):
            old = _side(line[4:], "a/")
    if new or old:
        return new or old
    return _header_path(chunk[0][len("diff --git ") :])


def _header_path(rest: str) -> str:
    """`a/X b/X`(이름 변경이 아니면 좌우가 같다)에서 X 를 길이로 잘라 낸다."""
    if rest.startswith('"'):
        end = rest.find('" ', 1)
        return _side(rest[: end + 1], "a/") or rest if end > 0 else rest
    n = (len(rest) - len("a/ b/")) // 2
    if n > 0 and rest[2 : 2 + n] == rest[-n:] and rest[2 + n : 2 + n + 3] == " b/":
        return rest[-n:]
    idx = rest.rfind(" b/")
    return rest[idx + 3 :] if idx >= 0 else rest
