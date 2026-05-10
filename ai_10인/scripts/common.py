"""공용 유틸: 파일 락 + 원자적 JSON 읽기/쓰기.

inbox.json / review_inbox.json 처럼 launcher 와 worker 가
동시에 read-modify-write 하는 파일을 안전하게 다루기 위한 헬퍼.

표준 라이브러리만 사용 (외부 의존성 없음).
- 락: 같은 디렉터리에 `<file>.lock` sentinel 을 O_CREAT|O_EXCL 로 잡는다.
- 쓰기: temp 파일에 쓴 뒤 os.replace 로 원자 교체.
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator


DEFAULT_LOCK_TIMEOUT_SEC = 10.0
LOCK_POLL_INTERVAL_SEC = 0.05


@contextmanager
def file_lock(target_path: Path, timeout_sec: float = DEFAULT_LOCK_TIMEOUT_SEC) -> Iterator[None]:
    """파일 단위 배타 락. target_path 옆에 .lock sentinel 을 만든다.

    같은 PC 안의 다중 프로세스 (launcher_server + run_cycle 워커) 가
    같은 JSON 을 동시에 read-modify-write 할 때 충돌을 막는다.
    """
    target_path = Path(target_path)
    lock_path = target_path.with_name(target_path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    deadline = time.monotonic() + max(0.0, timeout_sec)
    fd = None
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"file_lock timeout: {lock_path}")
            time.sleep(LOCK_POLL_INTERVAL_SEC)

    try:
        try:
            os.write(fd, str(os.getpid()).encode("ascii"))
        except OSError:
            pass
        yield
    finally:
        try:
            if fd is not None:
                os.close(fd)
        except OSError:
            pass
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


def safe_read_json(path: Path, default: Any) -> Any:
    """파일 없거나 비어있으면 default. 깨진 JSON 도 default."""
    p = Path(path)
    if not p.exists():
        return default
    try:
        with p.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def atomic_write_json(path: Path, data: Any) -> None:
    """temp 파일에 쓰고 os.replace 로 원자 교체."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    os.replace(str(tmp), str(p))


def safe_update_json(
    path: Path,
    mutator: Callable[[Any], Any],
    default: Any = None,
    timeout_sec: float = DEFAULT_LOCK_TIMEOUT_SEC,
) -> Any:
    """락 잡고 read → mutator(data) → write 를 원자적으로 수행.

    mutator 는 새 data 를 return 해야 한다.
    """
    path = Path(path)
    if default is None:
        default = []
    with file_lock(path, timeout_sec=timeout_sec):
        data = safe_read_json(path, default)
        new_data = mutator(data)
        if new_data is None:
            new_data = data
        atomic_write_json(path, new_data)
        return new_data


def append_log(log_path: Path, message: str) -> None:
    """runtime 로그에 한 줄 추가 (락 불필요 - append-only)."""
    p = Path(log_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with p.open("a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {message}\n")
