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
    """`git status --porcelain=v1 --branch` 출력 → (브랜치, 파일 목록)."""
    branch: Optional[str] = None
    files: List[FileChange] = []
    for line in text.splitlines():
        if line.startswith("## "):
            branch = _parse_branch(line[3:])
            continue
        if len(line) < 4:
            continue
        code, path = line[:2], line[3:]
        if " -> " in path:  # 이름 변경: "옛 이름 -> 새 이름"
            path = path.split(" -> ", 1)[1]
        files.append(FileChange(path=_unquote(path), code=code))
    return branch, files


def _parse_branch(head: str) -> Optional[str]:
    if head.startswith("No commits yet on "):
        return head[len("No commits yet on ") :].strip()
    if head.startswith("HEAD (no branch)"):
        return None
    return head.split("...", 1)[0].strip()


def _unquote(path: str) -> str:
    # 공백·특수문자가 든 이름은 "..." 로 감싸져 나온다.
    if len(path) >= 2 and path[0] == path[-1] == '"':
        return path[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return path


def collect(
    cwd: str,
    *,
    base: Optional[str] = None,
    runner: Runner = default_runner,
) -> GitChanges:
    """status·diff 를 모은다. `base` 를 주면(pr 명령) `<base>...HEAD` 커밋분도 더한다."""
    ensure_repo_root(cwd)
    status = runner(
        [*GIT_BASE, "status", "--porcelain=v1", "--branch", "--untracked-files=all"], cwd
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
    """diff 텍스트의 `diff --git a/x b/x` 머리에서 파일 경로를 순서대로 뽑는다(중복 제거)."""
    seen: List[str] = []
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            # "diff --git a/<경로> b/<경로>" — 경로에 공백이 있어도 " b/" 뒤가 새 경로다.
            rest = line[len("diff --git ") :]
            idx = rest.rfind(" b/")
            path = rest[idx + 3 :] if idx >= 0 else rest
            path = _unquote(path)
            if path not in seen:
                seen.append(path)
    return seen
