"""앱 진입점 — 여기부터 로직·UI를 다시 쌓습니다."""

from __future__ import annotations

import sys


def main() -> None:
    print(
        "koo_team — 새 베이스 (260503)\n"
        "이전 버전은 상위 폴더의 260503_ver01/ 에 있습니다.\n"
        "CustomTkinter·Gemini·Ollama·Knowledge 등은 단계적으로 여기로 옮기면 됩니다.",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
