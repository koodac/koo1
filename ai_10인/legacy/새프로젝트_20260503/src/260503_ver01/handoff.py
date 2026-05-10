"""
단일 핸드오프 파일(team_handoff.md).

마무리 시점·진행 과정·결과를 누적해, 다음 실행 시 에이전트가 이어서 분석·수정할 수 있게 합니다.
"""

from __future__ import annotations

from pathlib import Path

from workspace import get_workspace_root

HANDOFF_FILENAME = "team_handoff.md"


def handoff_path() -> Path:
    return get_workspace_root() / HANDOFF_FILENAME


DEFAULT_TEMPLATE = """# 팀 작업 핸드오프 (마무리·재개용)

작업 폴더 안의 **이 파일 하나**에 마무리 일시·진행 과정·결과·다음 수정 포인트를 남깁니다.
다음에 `main.py`를 다시 실행하면 에이전트가 이 내용을 읽고 이어갑니다.

## 현재 상태 한 줄 요약
- (진행중 / 보류 / 완료 등 — 담당 에이전트가 갱신)

## 최종 목표(사용자 요청)
- 

---

## 누적 기록 (시간순 · 아래로 갈수록 최신)

"""


def ensure_team_handoff_file() -> Path:
    """핸드오프 파일이 없으면 템플릿을 만듭니다."""
    path = handoff_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(DEFAULT_TEMPLATE, encoding="utf-8", newline="\n")
    return path


def read_handoff_preview(max_chars: int = 12000) -> str:
    """미션·CEO 프롬프트에 넣기 위한 요약 본문 (길면 앞·뒤 일부 유지)."""
    ensure_team_handoff_file()
    path = handoff_path()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"(핸드오프 읽기 실패: {exc})"
    if len(text) <= max_chars:
        return text
    head = max_chars // 2
    tail = max_chars - head
    return (
        text[:head]
        + "\n\n<!-- … 중간 생략 … -->\n\n"
        + text[-tail:]
    )


def describe_handoff_line() -> str:
    """배너용 한 줄."""
    return f"핸드오프(과정·결과 누적): 작업 폴더/{HANDOFF_FILENAME}"
