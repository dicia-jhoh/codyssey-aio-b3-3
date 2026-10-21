"""연습용 git 저장소 만들기 — README 「따라 하기」가 쓰는 작은 계산기 프로젝트.

    python3 examples/make_practice_repo.py ../ai-gitgen-practice

만드는 상태:
  main 브랜치      calc.py(add·subtract) 커밋 1개
  feature/divide  ← 지금 여기. calc.py 에 divide 추가(작업 폴더 수정),
                    settings.py 새로 추가(git add 까지 — 가짜 이메일·가짜 키·사내 주소가 들어 있다)
그래서 commit 은 「수정 1 + 추가 1」, safe-mode 는 「가짜 비밀값 가리기」를 바로 보여 준다.
OS 마다 다른 셸 명령(echo·touch) 대신 파이썬 하나로 만들어 Windows 에서도 같게 돈다.
"""

from __future__ import annotations

import os
import subprocess
import sys

CALC_V1 = '''"""아주 작은 계산기."""


def add(a, b):
    return a + b


def subtract(a, b):
    return a - b
'''

CALC_V2 = CALC_V1 + '''

def divide(a, b):
    """a 를 b 로 나눈다. 0 으로 나누면 알아듣기 쉬운 오류를 낸다."""
    if b == 0:
        raise ValueError("0 으로 나눌 수 없습니다")
    return a / b


if __name__ == "__main__":
    print("10 / 4 =", divide(10, 4))
'''

# 가짜 값이다. 진짜 키 모양이라야 safe-mode 가 가리는 걸 볼 수 있어서 모양만 흉내 냈다.
# (코드에 키 모양 문자열을 통째로 두면 GitHub 비밀 검사에 걸릴 수 있어 실행할 때 이어 붙인다.)
FAKE_KEY = "AIza" + "Demo" + "0123456789abcdefghijklmnopqrstu"
SETTINGS = f'''"""계산기 설정 — 연습용 가짜 값."""

SUPPORT_EMAIL = "help@example.com"
WEATHER_API_KEY = "{FAKE_KEY}"
STATS_URL = "https://stats.internal.example.com/v1"
ROUND_DIGITS = 2
'''


def run(cwd: str, *args: str) -> None:
    # 연습 저장소에만 쓰는 이름·이메일 — 전역 git 설정을 건드리지 않는다.
    cmd = ["git", "-c", "user.name=practice", "-c", "user.email=practice@example.invalid", *args]
    subprocess.run(cmd, cwd=cwd, check=True, stdout=subprocess.DEVNULL)


def write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _quote(path: str) -> str:
    """빈칸이 든 경로는 큰따옴표로 감싼다 — bash·zsh·PowerShell·cmd 모두 같은 뜻으로 읽는다."""
    return f'"{path}"' if any(c.isspace() for c in path) else path


def main(argv: "list[str]") -> int:
    if len(argv) != 1:
        print("사용법: python3 examples/make_practice_repo.py <만들 폴더>", file=sys.stderr)
        return 2
    target = os.path.abspath(argv[0])
    if os.path.exists(target) and os.listdir(target):
        print(f"[ERROR] 이미 내용이 있는 폴더입니다: {target}", file=sys.stderr)
        print("        다른 이름을 주거나 그 폴더를 지운 뒤 다시 하세요.", file=sys.stderr)
        return 1
    os.makedirs(target, exist_ok=True)

    run(target, "init", "-q")
    run(target, "symbolic-ref", "HEAD", "refs/heads/main")  # git 2.28 미만도 main 으로
    write(os.path.join(target, "calc.py"), CALC_V1)
    run(target, "add", "calc.py")
    run(target, "commit", "-q", "-m", "첫 계산기: add·subtract")

    run(target, "checkout", "-q", "-b", "feature/divide")
    write(os.path.join(target, "calc.py"), CALC_V2)
    write(os.path.join(target, "settings.py"), SETTINGS)
    run(target, "add", "settings.py")

    tool = os.path.relpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "main.py"), target)
    print(f"[DONE] 연습 저장소를 만들었습니다: {target}")
    print("       브랜치 feature/divide · calc.py 수정 · settings.py 추가(스테이지됨)")
    print("다음 명령:")
    print(f"  cd {_quote(os.path.relpath(target))}")
    print(f"  python3 {_quote(tool)} commit")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
