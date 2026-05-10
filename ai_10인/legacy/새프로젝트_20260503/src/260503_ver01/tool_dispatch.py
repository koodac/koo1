"""Gemini function_call 이름 → 도구 실행 (터미널 승인은 tools → GUI/CLI 브리지)."""

from __future__ import annotations

from typing import Any

import tools


def dispatch_non_shell_tool(name: str, args: dict[str, Any]) -> str:
    if name == "run_terminal_command":
        raise ValueError("run_terminal_command 은 UI 승인 경로에서 처리됩니다.")
    fn = getattr(tools, name, None)
    if fn is None or not callable(fn):
        return f"[오류] 알 수 없는 도구: {name}"
    try:
        return fn(**args)
    except TypeError as exc:
        return f"[도구 인자 오류] {name}: {exc}"
    except Exception as exc:  # noqa: BLE001
        return f"[도구 실행 오류] {name}: {exc}"
