"""
대화 기록 영속화.

기본 파일은 프로젝트 루트의 history.json 이며, 프로세스 재시작 후에도 맥락을 유지합니다.
오래된 메시지는 선택적으로 정리할 수 있습니다.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional


Role = Literal["user", "assistant", "system"]


@dataclass
class ChatMessage:
    role: Role
    content: str
    agent_id: Optional[str] = None
    ts: Optional[str] = None

    def with_timestamp(self) -> "ChatMessage":
        if self.ts:
            return self
        return ChatMessage(
            role=self.role,
            content=self.content,
            agent_id=self.agent_id,
            ts=_utc_now_iso(),
        )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConversationMemory:
    """history.json 기반 대화 저장소."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        max_messages: int = 200,
        retention_hours: Optional[int] = None,
    ) -> None:
        base = Path(__file__).resolve().parent
        self.path = Path(path) if path else base / "history.json"
        self.max_messages = max_messages
        self.retention_hours = retention_hours
        self._messages: List[ChatMessage] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self._messages = []
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        items = raw.get("messages", [])
        self._messages = []
        for it in items:
            self._messages.append(
                ChatMessage(
                    role=it["role"],
                    content=it["content"],
                    agent_id=it.get("agent_id"),
                    ts=it.get("ts"),
                )
            )
        self._trim()

    def _trim(self) -> None:
        if self.retention_hours is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=self.retention_hours)
            kept: List[ChatMessage] = []
            for m in self._messages:
                if m.ts:
                    try:
                        t = datetime.fromisoformat(m.ts.replace("Z", "+00:00"))
                        if t < cutoff:
                            continue
                    except ValueError:
                        pass
                kept.append(m)
            self._messages = kept
        if len(self._messages) > self.max_messages:
            self._messages = self._messages[-self.max_messages :]

    def _persist(self) -> None:
        payload = {
            "updated_at": _utc_now_iso(),
            "messages": [asdict(m) for m in self._messages],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def append(self, message: ChatMessage) -> None:
        m = message.with_timestamp()
        self._messages.append(m)
        self._trim()
        self._persist()

    def recent_text_block(self, max_turns: int = 20) -> str:
        """프롬프트에 넣기 좋은 간단한 텍스트 히스토리."""
        chunk = self._messages[-max_turns:]
        lines: List[str] = []
        for m in chunk:
            who = m.role.upper()
            if m.agent_id:
                who = f"{who}({m.agent_id})"
            ts = f" [{m.ts}]" if m.ts else ""
            lines.append(f"{who}{ts}: {m.content}")
        return "\n".join(lines)

    def as_plain_messages(self) -> List[ChatMessage]:
        return list(self._messages)

    def clear(self) -> None:
        self._messages = []
        if self.path.exists():
            self.path.unlink()

    def replace_messages(self, messages: List[ChatMessage]) -> None:
        """대화 목록을 통째로 교체하고 저장합니다(GUI/SQLite 복원용)."""
        self._messages = list(messages)
        self._trim()
        self._persist()


def build_gemini_history_contents(
    messages: List[ChatMessage],
    *,
    max_turns: int = 20,
) -> List[Dict[str, Any]]:
    """
    google-genai 멀티턴용 단순 직렬화.

    user / model 역할만 전달하고 system은 호출 측 config에서 처리합니다.
    """
    out: List[Dict[str, Any]] = []
    for m in messages[-max_turns:]:
        if m.role == "system":
            continue
        role = "user" if m.role == "user" else "model"
        label = f"[{m.agent_id}] " if m.agent_id and m.role == "assistant" else ""
        text = f"{label}{m.content}"
        out.append({"role": role, "parts": [{"text": text}]})
    return out
