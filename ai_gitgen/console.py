"""터미널 출력 규칙 한 곳.

진행 로그([INFO]·[WARN]·[ERROR]·[DONE])는 stderr, 복사할 결과물은 stdout 으로 나눈다.
그래야 `python3 main.py commit > msg.txt` 처럼 결과만 파일·클립보드로 넘길 수 있다.
"""

from __future__ import annotations

import sys
from typing import TextIO

RULE_WIDTH = 40


def log(level: str, message: str, stream: TextIO | None = None) -> None:
    """`[LEVEL] 메시지` 한 줄을 stderr 에 쓴다."""
    print(f"[{level}] {message}", file=stream or sys.stderr, flush=True)


def info(message: str) -> None:
    log("INFO", message)


def warn(message: str) -> None:
    log("WARN", message)


def error(message: str) -> None:
    log("ERROR", message)


def done(message: str) -> None:
    log("DONE", message)


def section(title: str) -> str:
    """결과 블록 머리 `--- 제목 ---`."""
    return f"--- {title} ---"


def rule() -> str:
    """결과 블록 끝 구분선."""
    return "-" * RULE_WIDTH
