"""테스트 공용 — 임시 git 저장소 만들기."""

from __future__ import annotations

import os
import subprocess
import tempfile


def git(cwd: str, *args: str) -> str:
    env = dict(os.environ, GIT_AUTHOR_DATE="2026-10-21T12:00:00", GIT_COMMITTER_DATE="2026-10-21T12:00:00")
    proc = subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        env=env,
    )
    return proc.stdout


def write(cwd: str, rel: str, text: str) -> None:
    path = os.path.join(cwd, rel)
    os.makedirs(os.path.dirname(path) or cwd, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class TempRepo:
    """`with TempRepo() as repo:` — main 브랜치에 커밋 하나가 있는 임시 저장소."""

    def __enter__(self) -> str:
        self._dir = tempfile.TemporaryDirectory()
        path = self._dir.name
        git(path, "init", "-q", "-b", "main")
        write(path, "app.py", "def hello():\n    return 'hi'\n")
        git(path, "add", "app.py")
        git(path, "commit", "-q", "-m", "init")
        return path

    def __exit__(self, *exc: object) -> None:
        self._dir.cleanup()
