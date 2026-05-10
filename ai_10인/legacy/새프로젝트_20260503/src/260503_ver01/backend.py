"""
에이전트 백엔드: 워커 스레드, SQLite·history.json 동기화, GUI 승인 브리지.

UI 창을 닫아도 워커는 계속 동작할 수 있도록 비 데몬 스레드로 유지합니다.
"""

from __future__ import annotations

import queue
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from google import genai

from agent_engine import DEFAULT_HISTORY_PATH, require_api_key, run_team_pipeline
from agents import AGENTS, get_agent
from config import ensure_loaded, llm_backend, mission_max_rounds, skip_ceo_enter_gate
from memory import ChatMessage, ConversationMemory
from knowledge_store import init_knowledge_tables, retrieve_for_query
from mission import detect_mission_command, run_mission_loop
from tools import set_command_approval_handler, set_terminal_stream_callback

ROOT = Path(__file__).resolve().parent
DATABASE_PATH = ROOT / "database.db"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _init_sqlite() -> None:
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=8000")
    except sqlite3.OperationalError:
        pass
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            agent_id TEXT,
            ts TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_runtime (
            agent_id TEXT PRIMARY KEY,
            status TEXT,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS automation_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            phase TEXT NOT NULL,
            detail TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def bootstrap_local_database() -> Dict[str, int]:
    """
    앱 데이터베이스를 한 번에 준비합니다.

    - chat_messages / agent_runtime / automation_log 스키마
    - Knowledge 테이블 + 이 프로젝트 폴더 고정 소스 (init_knowledge_tables)
    - agents.AGENTS 의 각 id에 대해 agent_runtime 행이 없으면 「대기중」으로 삽입
    """
    _init_sqlite()
    try:
        init_knowledge_tables()
    except OSError:
        pass
    inserted = 0
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        for aid in AGENTS:
            cur = conn.execute(
                "SELECT 1 FROM agent_runtime WHERE agent_id = ?", (aid,)
            )
            if cur.fetchone() is None:
                conn.execute(
                    "INSERT INTO agent_runtime (agent_id, status, updated_at) VALUES (?,?,?)",
                    (aid, "대기중", _utc_now()),
                )
                inserted += 1
        conn.commit()
    finally:
        conn.close()
    return {"agents_inserted": inserted}


def log_automation(phase: str, detail: str) -> None:
    """자율 실행·작업 단계를 로컬 DB에 남깁니다."""
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    try:
        conn.execute(
            "INSERT INTO automation_log (ts, phase, detail) VALUES (?,?,?)",
            (_utc_now(), phase[:120], detail[:12000]),
        )
        conn.commit()
    finally:
        conn.close()


def _sqlite_insert_message(msg: ChatMessage) -> None:
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    conn.execute(
        "INSERT INTO chat_messages (role, content, agent_id, ts) VALUES (?,?,?,?)",
        (msg.role, msg.content, msg.agent_id, msg.ts or _utc_now()),
    )
    conn.commit()
    conn.close()


def _sqlite_load_messages() -> List[ChatMessage]:
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    cur = conn.execute(
        "SELECT role, content, agent_id, ts FROM chat_messages ORDER BY id ASC"
    )
    rows = cur.fetchall()
    conn.close()
    out: List[ChatMessage] = []
    for role, content, agent_id, ts in rows:
        out.append(
            ChatMessage(
                role=role,  # type: ignore[arg-type]
                content=content,
                agent_id=agent_id,
                ts=ts,
            )
        )
    return out


def _sqlite_clear_chat() -> None:
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    conn.execute("DELETE FROM chat_messages")
    conn.commit()
    conn.close()


class ApprovalBridge:
    """워커 스레드 ↔ UI 스레드 간 터미널 승인."""

    def __init__(self, log_fn: Callable[[str], None]) -> None:
        self._lock = threading.Lock()
        self._cmd: Optional[str] = None
        self._done = threading.Event()
        self._approved = False
        self._log = log_fn

    def wait_approve(self, command: str) -> bool:
        with self._lock:
            self._cmd = command
            self._done.clear()
            self._approved = False
        self._log(f"[승인 대기] {command[:500]}")
        self._done.wait(timeout=7200)
        with self._lock:
            self._cmd = None
            return self._approved

    def submit(self, approved: bool) -> None:
        with self._lock:
            self._approved = approved
        self._done.set()

    @property
    def pending_command(self) -> Optional[str]:
        with self._lock:
            if self._cmd is None:
                return None
            if self._done.is_set():
                return None
            return self._cmd


class AgentBackend:
    """큐 기반 백엔드 컨트롤러."""

    def __init__(self) -> None:
        ensure_loaded()
        bootstrap_local_database()
        self.memory = ConversationMemory(path=DEFAULT_HISTORY_PATH)
        self._boot_memory_from_sqlite_if_richer()
        self.agent_status: Dict[str, str] = {k: "대기중" for k in AGENTS}
        self._boot_agent_status_from_sqlite()

        self.client: Optional[genai.Client] = None
        if llm_backend() == "ollama":
            pass
        else:
            try:
                self.client = genai.Client(api_key=require_api_key())
            except RuntimeError:
                pass

        self._job_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self._event_queue: "queue.Queue[tuple]" = queue.Queue()
        self._stop = threading.Event()
        self._worker: Optional[threading.Thread] = None

        self.approval = ApprovalBridge(log_fn=self._emit_log)

        self._callbacks: List[Callable[[str], None]] = []

    def _boot_memory_from_sqlite_if_richer(self) -> None:
        sql_msgs = _sqlite_load_messages()
        if len(sql_msgs) > len(self.memory.as_plain_messages()):
            self.memory.replace_messages(sql_msgs)

    def _boot_agent_status_from_sqlite(self) -> None:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        cur = conn.execute("SELECT agent_id, status FROM agent_runtime")
        for aid, st in cur.fetchall():
            if aid in self.agent_status and st:
                self.agent_status[aid] = str(st)
        conn.close()

    def on_event(self, fn: Callable[[str], None]) -> None:
        self._callbacks.append(fn)

    def _emit(self, kind: str, payload: Any = None) -> None:
        self._event_queue.put((kind, payload))
        if kind == "log":
            for cb in self._callbacks:
                try:
                    cb(str(payload))
                except Exception:  # noqa: BLE001
                    pass

    def _emit_log(self, line: str) -> None:
        self._emit("log", line)

    def _emit_terminal_line(self, line: str) -> None:
        self._emit("terminal", line)

    def set_terminal_auto(self, enabled: bool) -> None:
        """터미널 명령 자동 승인 여부."""
        from tools import set_terminal_auto_approve

        set_terminal_auto_approve(enabled)
        log_automation(
            "terminal_mode",
            "자동 승인 ON" if enabled else "단계별 승인(수동)",
        )

    def set_agent_status(self, agent_id: str, status: str) -> None:
        if agent_id in self.agent_status:
            self.agent_status[agent_id] = status
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        conn.execute(
            "INSERT OR REPLACE INTO agent_runtime (agent_id, status, updated_at) VALUES (?,?,?)",
            (agent_id, status, _utc_now()),
        )
        conn.commit()
        conn.close()
        self._emit("status", {"agent_id": agent_id, "status": status})

    def submit_user_text(self, text: str, *, forced_agent: Optional[str] = None) -> None:
        self._job_queue.put(
            {"type": "chat", "text": text.strip(), "forced": forced_agent}
        )

    def submit_mission(self, text: str) -> None:
        self._job_queue.put({"type": "mission", "text": text.strip()})

    def approve_pending(self, approved: bool) -> None:
        self.approval.submit(approved)

    def poll_events(self) -> List[tuple]:
        items: List[tuple] = []
        try:
            while True:
                items.append(self._event_queue.get_nowait())
        except queue.Empty:
            pass
        return items

    def start_worker(self) -> None:
        if self._worker and self._worker.is_alive():
            return

        def worker_loop() -> None:
            set_command_approval_handler(lambda cmd: self.approval.wait_approve(cmd))
            set_terminal_stream_callback(self._emit_terminal_line)
            try:
                while not self._stop.is_set():
                    try:
                        job = self._job_queue.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if self.client is None and llm_backend() != "ollama":
                        self._emit_log("(오류) Gemini 클라이언트 없음 — .env GEMINI_API_KEY 확인")
                        continue
                    self._run_job(job)
            finally:
                set_command_approval_handler(None)
                set_terminal_stream_callback(None)

        self._worker = threading.Thread(target=worker_loop, name="AgentWorker", daemon=False)
        self._worker.start()
        if llm_backend() == "ollama":
            self._emit_log("[백엔드] 워커 시작 — 로컬 Ollama 추론 (도구 자동 호출 없음)")
        else:
            self._emit_log("[백엔드] 워커 스레드 시작됨")

    def stop_worker(self, timeout: float = 8.0) -> None:
        self._stop.set()
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=timeout)

    def _run_job(self, job: Dict[str, Any]) -> None:
        assert self.client is not None
        jt = job.get("type")
        if jt == "mission":
            self._run_mission_job(str(job.get("text", "")))
            return
        if jt != "chat":
            return
        text = str(job.get("text", ""))
        forced = job.get("forced")
        self._run_chat_job(text, forced_agent=forced)

    def _run_mission_job(self, text: str) -> None:
        assert self.client is not None
        self.set_agent_status("ceo", "실행중")
        self._emit_log(f"[미션] 시작 요청: {text[:200]}")
        before_n = len(self.memory.as_plain_messages())
        try:
            self.memory.append(ChatMessage(role="user", content=text))
            _sqlite_insert_message(self.memory.as_plain_messages()[-1])
            kb = retrieve_for_query(text)
            summary = run_mission_loop(
                self.client,
                self.memory,
                text,
                max_steps=mission_max_rounds(),
                skip_ceo_enter=skip_ceo_enter_gate(),
                knowledge_retrieval_text=kb or None,
            )
            self._emit_log(f"[미션 종료]\n{summary}")
            log_automation("mission_done", summary[:4000])
            after = self.memory.as_plain_messages()
            for m in after[before_n + 1 :]:
                _sqlite_insert_message(m)
        except Exception as exc:  # noqa: BLE001
            self._emit_log(f"(미션 오류) {exc}")
            log_automation("mission_error", str(exc)[:2000])
        finally:
            self.set_agent_status("ceo", "대기중")

    def _run_chat_job(self, text: str, forced_agent: Optional[str]) -> None:
        assert self.client is not None
        self._emit_log(f"[사용자] {text}")
        try:
            if detect_mission_command(text):
                self._run_mission_job(text)
                return
            before_n = len(self.memory.as_plain_messages())
            # 한 번의 입력으로 CEO → 요약가까지 순차 협의 (단일 에이전트 라우팅 아님)
            kb = retrieve_for_query(text)

            def _on_agent_start(agent_id: str) -> None:
                self.set_agent_status(agent_id, "실행중")

            def _on_agent_done(agent_id: str, reply: str) -> None:
                prof = get_agent(agent_id)
                self._emit_log(f"[{prof.name_ko} · {agent_id}]\n{reply}")
                self.set_agent_status(agent_id, "대기중")

            run_team_pipeline(
                self.client,
                self.memory,
                text,
                knowledge_retrieval_text=kb or None,
                on_agent_done=_on_agent_done,
                on_agent_start=_on_agent_start,
            )
            for m in self.memory.as_plain_messages()[before_n:]:
                _sqlite_insert_message(m)
            log_automation("chat_team_done", text[:2000])
        except Exception as exc:  # noqa: BLE001
            self._emit_log(f"(오류) {exc}")
            log_automation("chat_error", str(exc)[:2000])
        finally:
            for aid in list(self.agent_status.keys()):
                if self.agent_status.get(aid) == "실행중":
                    self.set_agent_status(aid, "대기중")


def create_backend() -> AgentBackend:
    return AgentBackend()
