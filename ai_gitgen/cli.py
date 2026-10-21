"""명령줄 해석과 실행 흐름."""

from __future__ import annotations

import argparse
import os
from typing import Optional, Sequence

from . import console
from .ai_client import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    DEFAULT_TIMEOUT,
    GenerationParams,
)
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
    # 옵션은 commit·pr 둘 다 같아서 부모 파서 하나로 묶는다(명령 뒤에 쓴다: `commit --model …`).
    common = argparse.ArgumentParser(add_help=False)
    ai = common.add_argument_group("AI 호출 옵션")
    ai.add_argument("--model", default=DEFAULT_MODEL, help=f"모델 이름(기본 {DEFAULT_MODEL})")
    ai.add_argument(
        "--temperature",
        type=float,
        default=DEFAULT_TEMPERATURE,
        help=f"무작위성 0~2 — 낮을수록 매번 비슷한 글(기본 {DEFAULT_TEMPERATURE})",
    )
    ai.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=f"AI 가 쓸 수 있는 최대 출력 토큰 수(기본 {DEFAULT_MAX_TOKENS})",
    )
    ai.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"응답을 기다릴 최대 초(기본 {DEFAULT_TIMEOUT:g})",
    )

    sub = parser.add_subparsers(dest="command", metavar="{commit,pr}")
    sub.required = True
    sub.add_parser("commit", parents=[common], help="커밋 메시지 초안 생성")
    pr = sub.add_parser("pr", parents=[common], help="PR 제목·본문 초안 생성")
    pr.add_argument("--base", default="main", help="PR 이 합쳐질 브랜치(기본 main)")
    return parser


def params_from_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> GenerationParams:
    """옵션 범위를 검사한다. 틀리면 parser.error → 종료 코드 2."""
    if not 0.0 <= args.temperature <= 2.0:
        parser.error("--temperature 는 0 이상 2 이하로 주세요")
    if args.max_tokens <= 0:
        parser.error("--max-tokens 는 1 이상으로 주세요")
    if args.timeout <= 0:
        parser.error("--timeout 은 0 보다 커야 합니다")
    if not args.model.strip() or "/" in args.model:
        parser.error("--model 은 `gemini-flash-lite-latest` 같은 모델 이름 하나로 주세요")
    return GenerationParams(
        model=args.model.strip(),
        temperature=args.temperature,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
    )


def report_collected(changes: GitChanges) -> None:
    """수집 결과를 [INFO] 로 보여 준다."""
    console.info(f"Git status 수집 완료: {len(changes.files)}개 파일 변경 감지")
    console.info(f"Git diff 수집 완료: {changes.diff_line_count}줄")


def main(argv: Optional[Sequence[str]] = None, cwd: Optional[str] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    params_from_args(parser, args)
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
