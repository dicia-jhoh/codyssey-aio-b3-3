"""명령줄 해석과 실행 흐름."""

from __future__ import annotations

import argparse
import os
from typing import Optional, Sequence

from . import console
from .git_collect import GitChanges, GitError, collect

EXIT_OK = 0
EXIT_FAIL = 1

NO_CHANGES = {
    "commit": "변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다.",
    "pr": "변경 사항이 없습니다. PR 초안을 생성하지 않고 종료합니다.",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="git 변경 사항으로 커밋 메시지·PR 초안을 만든다",
    )
    sub = parser.add_subparsers(dest="command", metavar="{commit,pr}")
    sub.required = True
    sub.add_parser("commit", help="커밋 메시지 초안 생성")
    pr = sub.add_parser("pr", help="PR 제목·본문 초안 생성")
    pr.add_argument("--base", default="main", help="PR 이 합쳐질 브랜치(기본 main)")
    return parser


def report_collected(changes: GitChanges) -> None:
    """수집 결과를 [INFO] 로 보여 준다."""
    console.info(f"Git status 수집 완료: {len(changes.files)}개 파일 변경 감지")
    console.info(f"Git diff 수집 완료: {changes.diff_line_count}줄")


def main(argv: Optional[Sequence[str]] = None, cwd: Optional[str] = None) -> int:
    args = build_parser().parse_args(argv)
    cwd = cwd or os.getcwd()
    try:
        changes = collect(cwd, base=args.base if args.command == "pr" else None)
    except GitError as exc:
        console.error(str(exc))
        return EXIT_FAIL
    if args.command == "pr":
        console.info(f"현재 브랜치: {changes.branch or '(브랜치 없음 — detached HEAD)'}")
    report_collected(changes)
    if not changes.has_diff:
        if changes.untracked_files:
            # git diff 는 추적 안 하는 새 파일을 보여 주지 않는다 → 내용 없이 AI 를 부르지 않는다.
            names = ", ".join(changes.untracked_files[:5])
            console.info(
                f"추적되지 않은 새 파일 {len(changes.untracked_files)}개만 있습니다({names}). "
                "`git add <파일>` 로 스테이지하면 diff 에 들어갑니다."
            )
        console.info(NO_CHANGES[args.command])
        return EXIT_OK
    return EXIT_OK
