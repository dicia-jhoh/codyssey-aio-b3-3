"""명령줄 해석과 실행 흐름."""

from __future__ import annotations

import argparse
import math
import os
import sys
from typing import Mapping, Optional, Sequence

from . import config, console, generate, safe_mode
from .ai_client import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    DEFAULT_TIMEOUT,
    AIClient,
    AIError,
    GenerationParams,
    MissingKeyError,
    Transport,
    read_api_key,
)
from .git_collect import GitChanges, GitError, changed_paths_from_diff, collect
from .prompts import Prompt, commit_prompt, pr_prompt
from .validate import (
    check_commit,
    check_pr,
    fix_commit,
    fix_pr,
    normalize_type,
    parse_commit,
    parse_pr,
)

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
    # 원문 예시의 한 줄 대시 표기(-model·-temperature·-max-tokens·-safe-mode)도 같은 옵션으로 받는다.
    common = argparse.ArgumentParser(add_help=False)
    ai = common.add_argument_group("AI 호출 옵션")
    ai.add_argument("--model", "-model", default=DEFAULT_MODEL, help=f"모델 이름(기본 {DEFAULT_MODEL})")
    ai.add_argument(
        "--temperature",
        "-temperature",
        type=float,
        default=DEFAULT_TEMPERATURE,
        help=f"무작위성 0~2 — 낮을수록 매번 비슷한 글(기본 {DEFAULT_TEMPERATURE})",
    )
    ai.add_argument(
        "--max-tokens",
        "-max-tokens",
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

    ai.add_argument(
        "--context",
        metavar="TEXT",
        help="변경 이유·요구사항 메모 — diff 만으로 안 보이는 배경을 AI 에 함께 넘긴다",
    )

    safe = common.add_argument_group("민감정보 보호(safe-mode)")
    safe.add_argument(
        "--safe-mode",
        "-safe-mode",
        action="store_true",
        help="보내기 전에 키·토큰·이메일 등을 가리고 diff 를 상한까지만 보낸다",
    )
    safe.add_argument(
        "--max-files",
        type=int,
        metavar="N",
        help=f"safe-mode 전송 파일 상한(기본 {safe_mode.DEFAULT_MAX_FILES})",
    )
    safe.add_argument(
        "--max-lines",
        type=int,
        metavar="N",
        help=f"safe-mode 전송 diff 줄 상한(기본 {safe_mode.DEFAULT_MAX_LINES})",
    )
    safe.add_argument(
        "--mask-pattern",
        action="append",
        default=[],
        metavar="REGEX",
        help="safe-mode 에 더할 마스킹 정규식(여러 번 줄 수 있다)",
    )

    team = common.add_argument_group("팀 컨벤션(.ai-gitgen.json)")
    team.add_argument(
        "--config",
        metavar="PATH",
        help=f"컨벤션 설정 파일(생략 = 저장소 루트의 {config.DEFAULT_FILE}, 없으면 기본 규칙)",
    )
    team.add_argument(
        "--no-config",
        action="store_true",
        help="설정 파일을 읽지 않고 기본 규칙만 쓴다(적용 전/후 비교용)",
    )

    out = common.add_argument_group("출력 옵션")
    out.add_argument(
        "--plain",
        action="store_true",
        help="머리줄·구분선 없이 결과 글만 출력(파일로 저장·git commit -F 에 넘길 때)",
    )
    out.add_argument(
        "--dry-run",
        action="store_true",
        help="미전송 — AI 에 보낼 프롬프트만 보여 주고 끝(키 없어도 됨, 호출 0회)",
    )

    sub = parser.add_subparsers(dest="command", metavar="{commit,pr}")
    sub.required = True
    commit = sub.add_parser("commit", parents=[common], help="커밋 메시지 초안 생성")
    commit.add_argument(
        "--staged",
        action="store_true",
        help="스테이지한 변경(git add 한 것)만 보고 쓴다(생략 = 스테이지 + 작업 폴더 전부)",
    )
    pr = sub.add_parser("pr", parents=[common], help="PR 제목·본문 초안 생성")
    pr.add_argument("--base", default="main", help="PR 이 합쳐질 브랜치(기본 main)")
    return parser


def params_from_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> GenerationParams:
    """옵션 범위를 검사한다. 틀리면 parser.error → 종료 코드 2."""
    if not math.isfinite(args.temperature) or not 0.0 <= args.temperature <= 2.0:
        parser.error("--temperature 는 0 이상 2 이하로 주세요")
    if args.max_tokens <= 0:
        parser.error("--max-tokens 는 1 이상으로 주세요")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout 은 0 보다 큰 유한한 숫자로 주세요")
    if not args.model.strip() or "/" in args.model:
        parser.error("--model 은 `gemini-flash-lite-latest` 같은 모델 이름 하나로 주세요")
    if args.config and args.no_config:
        parser.error("--config 와 --no-config 는 함께 쓸 수 없습니다")
    for name, value in (("--max-files", args.max_files), ("--max-lines", args.max_lines)):
        if value is not None and value <= 0:
            parser.error(f"{name} 는 1 이상으로 주세요")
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
    if changes.branch_diff:
        files = len(changed_paths_from_diff(changes.branch_diff))
        console.info(f"{changes.base}...HEAD 커밋분 포함: {files}개 파일 (작업 폴더 변경과 별도)")


def main(
    argv: Optional[Sequence[str]] = None,
    cwd: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    transport: Optional[Transport] = None,
) -> int:
    """종료 코드: 0 성공·변경 없음, 1 실패(git·키·API), 2 옵션 오류(argparse)."""
    parser = build_parser()
    args = parser.parse_args(argv)
    params = params_from_args(parser, args)
    cwd = cwd or os.getcwd()

    try:
        cfg = config.Config() if args.no_config else config.load(cwd, args.config)
    except config.ConfigError as exc:
        console.error(f"설정 파일 오류: {exc}")
        return EXIT_FAIL
    safe_only = [
        name
        for name, value in (
            ("--max-files", args.max_files),
            ("--max-lines", args.max_lines),
            ("--mask-pattern", args.mask_pattern),
        )
        if value
    ]
    if safe_only and not (args.safe_mode or cfg.safe.enabled):
        # 받고도 안 쓰면 사용자는 먹은 줄 안다 — 조용히 무시하지 않고 막는다.
        parser.error(f"{', '.join(safe_only)} 는 --safe-mode 와 함께 써야 합니다")

    try:
        changes = collect(cwd, base=args.base if args.command == "pr" else None)
    except GitError as exc:
        console.error(str(exc))
        return EXIT_FAIL
    if getattr(args, "staged", False):
        changes = changes.only_staged()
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

    # 키는 「부를 일이 있을 때」만 확인한다 — 변경이 없으면 키 없이도 위에서 정상 종료.
    api_key = ""
    if not args.dry_run:  # 미리보기는 호출을 안 하니 키가 없어도 된다
        try:
            api_key = read_api_key(env)
        except MissingKeyError as exc:
            console.error(str(exc))
            print('## 예) export AI_API_KEY="YOUR_KEY"', file=sys.stderr)
            print('## Windows PowerShell 예) $env:AI_API_KEY="YOUR_KEY"', file=sys.stderr)
            return EXIT_FAIL

    report_config(cfg)
    try:
        diff_text = prepare_diff(changes.diff, args, cfg)
    except ValueError as exc:
        console.error(str(exc))
        return EXIT_FAIL
    changed = changed_paths_from_diff(changes.diff)
    note = args.context.strip() if args.context else None
    conv = cfg.convention
    style = {"types": conv.commit_types, "style_rules": conv.rules} if conv.commit_types else {"style_rules": conv.rules}
    if args.command == "pr":
        prompt = pr_prompt(changes, diff_text, note=note, **style)
    else:
        prompt = commit_prompt(changes, diff_text, note=note, **style)
    if args.safe_mode or cfg.safe.enabled:
        # diff 만이 아니라 브랜치·파일 이름·--context 메모도 같은 규칙으로 가린다(OCR 2차).
        # diff 부분은 이미 가려져 있어 다시 세지 않는다(규칙이 멱등).
        user, extra = safe_mode.mask(prompt.user, safe_policy(args, cfg).rules)
        if extra:
            total = sum(extra.values())
            console.info(f"safe-mode: 브랜치·파일 이름·--context 에서 추가 마스킹 {total}건")
        prompt = Prompt(system=prompt.system, user=user)

    if args.dry_run:
        print_prompt(prompt)
        console.info("--dry-run: AI API 를 호출하지 않았습니다 (호출 횟수 0회)")
        return EXIT_OK

    types = conv.commit_types
    client = AIClient(api_key, params, **({"transport": transport} if transport else {}))
    try:
        if args.command == "pr":
            pr_outcome = generate.run(
                client,
                prompt,
                parse=lambda t: _with_type(parse_pr(t), types),
                check=lambda p: check_pr(p, types),
                fix=lambda p: fix_pr(p, types),
            )
            outcome: generate.Outcome = pr_outcome
            body = pr_outcome.value.render_body(conv.pr_checklist)
            blocks = [("PR Title", pr_outcome.value.title), ("PR Body", body)]
        else:
            commit_outcome = generate.run(
                client,
                prompt,
                parse=lambda t: _with_type(parse_commit(t), types),
                check=lambda m: check_commit(m, changed, types),
                fix=lambda m: fix_commit(m, changed, types),
            )
            outcome = commit_outcome
            blocks = [("Commit Message", commit_outcome.value.render())]
    except AIError as exc:
        console.error(f"AI API 호출 실패: {exc}")
        report_calls(client)
        return EXIT_FAIL

    console.done("PR 초안 생성 완료" if args.command == "pr" else "커밋 메시지 생성 완료")
    report_calls(client)
    report_check(outcome)
    print_blocks(blocks, plain=args.plain)
    return EXIT_OK


def _with_type(value, types):
    """파싱 직후 대소문자만 다른 타입을 맞춘다(호출 낭비 없이)."""
    value.title = normalize_type(value.title, types)
    return value


def report_config(cfg: config.Config) -> None:
    for warning in cfg.warnings:
        console.warn(warning)
    if cfg.path:
        conv = cfg.convention
        console.info(
            f"팀 컨벤션 적용: {os.path.basename(cfg.path)} "
            f"(커밋 타입 {len(conv.commit_types) or '기본'}{'종' if conv.commit_types else ''} · "
            f"규칙 {len(conv.rules)}개 · PR 체크리스트 {len(conv.pr_checklist)}개)"
        )


def safe_policy(args: argparse.Namespace, cfg: Optional[config.Config] = None) -> safe_mode.SafePolicy:
    """우선순위: 명령줄 옵션 > 설정 파일 > 기본값(10개·200줄). 정규식은 기본 + 설정 + 명령줄을 모두 쓴다."""
    settings = cfg.safe if cfg else config.SafeSettings()
    custom = safe_mode.compile_custom_rules(settings.mask_patterns, prefix="config")
    custom += safe_mode.compile_custom_rules(args.mask_pattern)
    return safe_mode.SafePolicy(
        max_files=args.max_files or settings.max_files or safe_mode.DEFAULT_MAX_FILES,
        max_lines=args.max_lines or settings.max_lines or safe_mode.DEFAULT_MAX_LINES,
        rules=safe_mode.DEFAULT_RULES + custom,
    )


def prepare_diff(diff: str, args: argparse.Namespace, cfg: Optional[config.Config] = None) -> str:
    """safe-mode 면 가리고 자른 diff, 아니면 원본 + 위험 신호 경고."""
    if args.safe_mode or (cfg is not None and cfg.safe.enabled):
        policy = safe_policy(args, cfg)
        text, report = safe_mode.apply(diff, policy)
        console.info(f"safe-mode: 마스킹 {report.masked_total}건 ({report.masked_summary()})")
        console.info(
            f"safe-mode: 파일 {report.files_sent}/{report.files_total}개 · "
            f"diff {report.lines_sent}/{report.lines_total}줄 전송 "
            f"(상한 파일 {policy.max_files}개 · {policy.max_lines}줄)"
        )
        return text
    found = safe_mode.scan(diff)
    if found:
        summary = ", ".join(f"{k} {v}" for k, v in found.items())
        console.warn(
            f"diff 에 민감정보로 보이는 값 {sum(found.values())}건({summary})이 그대로 전송됩니다 "
            "— --safe-mode 를 권장합니다"
        )
    lines = len(diff.splitlines())
    if lines > safe_mode.LARGE_DIFF_LINES:
        console.warn(f"diff 가 {lines}줄로 큽니다 — 토큰(비용)이 늘어납니다. --safe-mode 로 상한을 거세요")
    return diff


def report_calls(client: AIClient) -> None:
    tokens = ""
    if client.prompt_tokens or client.output_tokens:
        tokens = f" · 토큰 입력 {client.prompt_tokens} / 출력 {client.output_tokens}"
    console.info(f"AI API 호출 횟수: {client.calls}회 (이번 실행 상한 {generate.MAX_CALLS}회){tokens}")


def report_check(outcome: "generate.Outcome") -> None:
    how = "후처리 적용" if outcome.postprocessed else ("재생성 후 통과" if outcome.regenerated else "통과")
    console.info(f"형식 검사: {how}")
    for warning in outcome.check.warnings:
        console.warn(warning)


def print_blocks(blocks: "list[tuple[str, str]]", plain: bool) -> None:
    """결과물만 stdout 으로. 구분선으로 섹션을 나눠 복사할 범위가 보이게 한다."""
    if plain:
        print("\n\n".join(text for _, text in blocks))
        return
    print()
    for title, text in blocks:
        print(console.section(title))
        print(text)
        print()
    print(console.rule())


def print_prompt(prompt: Prompt) -> None:
    print(console.section("System Instruction"))
    print(prompt.system)
    print()
    print(console.section("User Prompt"))
    print(prompt.user)
    print(console.rule())
