"""실행 진입점 — `python3 main.py commit` / `python3 main.py pr`.

이 파일은 얇게 두고 실제 일은 ai_gitgen 패키지가 한다.
다른 폴더에서 `python3 /경로/main.py commit` 으로 불러도 패키지를 찾도록 경로를 더한다.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ai_gitgen.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
