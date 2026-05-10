"""
Gemini generate_content 래퍼: 429(쿼터·RPM) 시 API가 알려 주는 대기 시간 후 재시도.

LLM_BACKEND=ollama 이면 로컬 Ollama `/api/chat` 사용 (도구 자동 호출 없음 — 텍스트만).
"""

from __future__ import annotations

import os
import re
import time
from types import SimpleNamespace
from typing import Any, Optional

import httpx
from google import genai
from google.genai import types
from google.genai.errors import APIError

from config import (
    ensure_loaded,
    gemini_max_retries,
    llm_backend,
    ollama_base_url,
    ollama_model,
)

_RETRY_HINT = re.compile(r"Please retry in ([\d.]+)\s*s", re.I)

_lazy_gemini_client: Optional[genai.Client] = None


def _resolve_gemini_client(client: Optional[genai.Client]) -> genai.Client:
    """백엔드가 None일 때(예: 앱 시작 시 Ollama만 쓰다가 GUI에서 Gemini로 전환) 지연 생성."""
    global _lazy_gemini_client
    if client is not None:
        return client
    if _lazy_gemini_client is None:
        ensure_loaded()
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise RuntimeError(
                "GEMINI_API_KEY 가 비어 있습니다. .env 를 채우거나 다시 Ollama 로컬 모드를 선택하세요."
            )
        _lazy_gemini_client = genai.Client(api_key=key)
    return _lazy_gemini_client


def _sleep_seconds_for_exception(exc: BaseException) -> float:
    """429 등 레이트 리밋: 메시지의 retry 초를 우선, 없으면 보수적 대기."""
    msg = str(exc)
    m = _RETRY_HINT.search(msg)
    if m:
        return min(float(m.group(1)) + 1.5, 120.0)
    if isinstance(exc, APIError) and exc.code == 429:
        return 62.0
    if "RESOURCE_EXHAUSTED" in msg or "Quota exceeded" in msg:
        return 62.0
    return 15.0


def _is_rate_limit(exc: BaseException) -> bool:
    if isinstance(exc, APIError) and getattr(exc, "code", None) == 429:
        return True
    msg = str(exc)
    return "429" in msg and ("RESOURCE_EXHAUSTED" in msg or "Quota exceeded" in msg)


_LOCAL_TOOLS_NOTE = (
    "\n\n[로컬 추론 모드] 함수·도구 자동 호출은 사용할 수 없습니다. "
    "파일 읽기·터미널·검색이 필요하면 사용자에게 요청하도록 문장으로 안내하세요."
)


def _config_system_temp(config: Optional[types.GenerateContentConfig]) -> tuple[str, float]:
    if config is None:
        return "", 0.45
    si = getattr(config, "system_instruction", None)
    system = si if isinstance(si, str) else str(si or "")
    t = getattr(config, "temperature", None)
    temp = float(t) if t is not None else 0.45
    return system, temp


def _has_tools_config(config: Optional[types.GenerateContentConfig]) -> bool:
    if config is None:
        return False
    tools = getattr(config, "tools", None)
    return bool(tools)


def _ollama_chat_messages(contents: Any, system: str, add_tools_note: bool) -> list[dict[str, str]]:
    sys_full = system.strip()
    if add_tools_note:
        sys_full = (sys_full + _LOCAL_TOOLS_NOTE).strip()
    msgs: list[dict[str, str]] = []
    if sys_full:
        msgs.append({"role": "system", "content": sys_full})

    if isinstance(contents, str):
        msgs.append({"role": "user", "content": contents})
        return msgs

    if not isinstance(contents, list):
        msgs.append({"role": "user", "content": str(contents)})
        return msgs

    for block in contents:
        if isinstance(block, dict):
            role = block.get("role", "user")
            parts = block.get("parts") or []
        else:
            role = getattr(block, "role", "user")
            parts = getattr(block, "parts", []) or []
        texts: list[str] = []
        for p in parts:
            if isinstance(p, dict) and "text" in p:
                texts.append(str(p["text"]))
            elif hasattr(p, "text") and p.text:
                texts.append(str(p.text))
        text = "\n".join(texts).strip()
        if not text:
            continue
        orole = "user" if role == "user" else "assistant"
        msgs.append({"role": orole, "content": text})
    return msgs


def _generate_via_ollama(
    *,
    model: str,
    contents: Any,
    config: Optional[types.GenerateContentConfig] = None,
) -> types.GenerateContentResponse:
    system, temp = _config_system_temp(config)
    add_note = _has_tools_config(config)
    messages = _ollama_chat_messages(contents, system, add_note)
    url = f"{ollama_base_url()}/api/chat"
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temp},
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(600.0, connect=30.0)) as h:
            r = h.post(url, json=payload)
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"Ollama 요청 실패 ({url}). Ollama 실행 및 모델 `{model}` 설치 여부를 확인하세요.\n{exc}"
        ) from exc
    msg = (data or {}).get("message") or {}
    text = (msg.get("content") or "").strip()
    return SimpleNamespace(text=text)  # type: ignore[return-value]


def generate_content(
    client: Optional[genai.Client],
    *,
    model: str,
    contents: Any,
    config: Optional[types.GenerateContentConfig] = None,
    max_attempts: Optional[int] = None,
) -> types.GenerateContentResponse:
    """
    client.models.generate_content 와 동일 시그니처.

    LLM_BACKEND=ollama 이면 client 무시하고 로컬 Ollama만 사용(모델명은 ollama_model()).
    Gemini 429 시 재시도(기본 횟수는 config / GEMINI_MAX_RETRIES).
    """
    ensure_loaded()
    if llm_backend() == "ollama":
        return _generate_via_ollama(
            model=ollama_model(),
            contents=contents,
            config=config,
        )

    gc = _resolve_gemini_client(client)

    attempts = max_attempts if max_attempts is not None else gemini_max_retries()
    attempts = max(1, min(attempts, 24))

    last: Optional[BaseException] = None
    for i in range(attempts):
        try:
            return gc.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except Exception as exc:  # noqa: BLE001
            last = exc
            if not _is_rate_limit(exc) or i == attempts - 1:
                raise
            wait = _sleep_seconds_for_exception(exc)
            time.sleep(wait)

    assert last is not None
    raise last
