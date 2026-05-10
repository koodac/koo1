"""
에이전트 도구가 접근할 수 있는 샌드박스 작업 폴더.

환경 변수 AGENT_WORKSPACE 가 설정되어 있으면 그 경로를 사용하고,
없으면 프로젝트 루트 아래 ./workspace 를 사용합니다.
모든 파일·터미널 작업은 이 루트 아래로만 제한됩니다.
"""

from __future__ import annotations

import os
from pathlib import Path


def get_workspace_root() -> Path:
    raw = os.getenv("AGENT_WORKSPACE", "").strip()
    if raw:
        root = Path(raw).expanduser().resolve()
    else:
        root = Path(__file__).resolve().parent / "workspace"
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_resolve(relative_path: str) -> Path:
    """
    작업 폴더 기준 상대 경로를 절대 경로로 풀되, 상위 디렉터리 탈출(..)을 막습니다.
    """
    root = get_workspace_root()
    rel = relative_path.strip().replace("\\", "/").lstrip("/")
    if not rel or rel == ".":
        return root
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise PermissionError(
            "작업 폴더 밖 경로는 사용할 수 없습니다: "
            f"{relative_path!r} → {candidate}"
        ) from exc
    return candidate


def describe_workspace_line() -> str:
    return f"작업 폴더(샌드박스): {get_workspace_root()}"
