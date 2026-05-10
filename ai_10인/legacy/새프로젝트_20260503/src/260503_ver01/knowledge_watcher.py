"""
등록된 Knowledge Source 폴더를 감시하여 변경 시 디바운스 후 재인덱싱.

pip install watchdog 필요. 미설치 시 스킵합니다.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Optional

_DEBOUNCE_SEC = 3.0
_timer: Optional[threading.Timer] = None
_lock = threading.Lock()


def _ignore_watch_event(path_str: str) -> bool:
    """
    인덱싱 산출물·SQLite 부속 파일은 프로젝트 안에 있어 쓰일 때마다
    감시 이벤트가 폭주함 → 메인 스레드 로그 큐·재인덱싱 연쇄 유발. 무시.
    """
    low = path_str.replace("\\", "/").lower()
    name = Path(path_str).name.lower()
    if name in (
        "database.db",
        "local_index.json",
        "history.json",
    ):
        return True
    if name.endswith(
        (
            ".db-wal",
            ".db-shm",
            "-journal",
            ".db-journal",
        )
    ):
        return True
    for part in ("/.cursor/", "/.git/", "/__pycache__/"):
        if part in low:
            return True
    return False
Observer: Any = None
FileSystemEventHandler: Any = None

try:
    from watchdog.events import FileSystemEventHandler as _FSEH
    from watchdog.observers import Observer as _Obs

    FileSystemEventHandler = _FSEH
    Observer = _Obs
except ImportError:
    pass


def _schedule_reindex(progress_cb: Optional[Callable[[str], None]]) -> None:
    global _timer

    def _fire() -> None:
        from knowledge_store import index_all_sources

        try:
            index_all_sources(progress_cb=progress_cb)
        except OSError:
            pass

    with _lock:
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(_DEBOUNCE_SEC, _fire)
        _timer.daemon = True
        _timer.start()


def start_knowledge_watchers(
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Optional[Any]:
    """
    등록된 각 소스 루트에 대해 재귀 감시를 시작합니다.
    반환값: watchdog Observer (stop 시 .stop()).
    """
    if Observer is None or FileSystemEventHandler is None:
        if progress_cb:
            progress_cb(
                "[감시] watchdog 미설치 — pip install watchdog 후 파일 변경 자동 인덱스 사용 가능"
            )
        return None

    from knowledge_store import PROJECT_ROOT

    class _Handler(FileSystemEventHandler):
        def on_any_event(self, event):  # noqa: ANN001
            try:
                p = getattr(event, "src_path", "") or ""
            except Exception:  # noqa: BLE001
                return
            if not p:
                return
            if _ignore_watch_event(p):
                return
            low = p.replace("\\", "/").lower()
            for skip in (
                "node_modules",
                ".git",
                "__pycache__",
                ".next",
                "/.venv/",
                "/venv/",
            ):
                if skip in low:
                    return
            if progress_cb:
                progress_cb(f"[파일 변경 감지] {p[:200]}")
            _schedule_reindex(progress_cb)

    root = Path(PROJECT_ROOT)
    if not root.is_dir():
        return None
    obs = Observer()
    h = _Handler()
    obs.schedule(h, str(root.resolve()), recursive=True)
    if not obs._emitters:  # type: ignore[attr-defined]
        return None
    obs.start()
    if progress_cb:
        progress_cb(
            "[감시] 이 프로젝트 폴더 변경 시 자동 재인덱싱(3초 디바운스) — "
            f"{root.name}"
        )
    return obs
