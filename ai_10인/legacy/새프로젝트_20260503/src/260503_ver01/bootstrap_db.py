#!/usr/bin/env python3
"""
로컬 database.db 를 한 번에 준비합니다 (테이블 + Knowledge 고정 소스 + 비서 10인 행).

프로젝트 폴더에서 실행:
    python bootstrap_db.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import bootstrap_local_database  # noqa: E402


def main() -> None:
    stats = bootstrap_local_database()
    db_path = ROOT / "database.db"
    print("[bootstrap_db] 완료.")
    print(f"  - 새로 만든 agent_runtime 행: {stats['agents_inserted']}개")
    print(f"  - DB 파일: {db_path}")
    print("  - 앱을 실행하면 같은 초기화가 자동으로 한 번 더 호출됩니다(중복 삽입 없음).")


if __name__ == "__main__":
    main()
