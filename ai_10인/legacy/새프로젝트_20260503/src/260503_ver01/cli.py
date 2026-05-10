"""
터미널(CLI) 진입점 — 자율 미션·CEO Enter·터미널 y/n 승인 전체 지원.

데스크톱 UI: python main_gui.py
"""

from __future__ import annotations

import argparse
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from google import genai

from agent_engine import DEFAULT_HISTORY_PATH, require_api_key, run_turn
from config import (
    autostart_exit_after_mission,
    autostart_goal,
    autostart_mission_enabled,
    ensure_loaded,
    llm_backend,
    mission_max_rounds,
    run_setup_wizard,
    skip_ceo_enter_gate,
    summarize_runtime_settings,
)
from handoff import describe_handoff_line, ensure_team_handoff_file
from knowledge_store import retrieve_for_query
from memory import ChatMessage, ConversationMemory
from mission import detect_mission_command, run_mission_loop
from workspace import describe_workspace_line


def _parse_cli() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="10인 Gemini 에이전트 팀 (CLI)")
    p.add_argument(
        "--once",
        metavar="TEXT",
        help="한 번만 질문하고 종료",
    )
    p.add_argument("--clear-memory", action="store_true", help="history.json 초기화")
    p.add_argument(
        "--model",
        default=None,
        metavar="ID",
        help="모든 에이전트·미션에 동일 모델 강제 (미지정 시 agents.AgentProfile.gemini_model_id)",
    )
    p.add_argument(
        "--history",
        type=Path,
        default=None,
        metavar="PATH",
        help=f"기록 파일 (기본: {DEFAULT_HISTORY_PATH})",
    )
    p.add_argument(
        "--setup",
        action="store_true",
        help="config.json 초기 설정 마법사",
    )
    return p.parse_args()


def _parse_agent_prefix(
    user_text: str,
) -> tuple[Optional[str], str, bool]:
    if not user_text.lower().startswith("/agent "):
        return None, user_text, False
    rest = user_text[7:].strip()
    parts = rest.split(maxsplit=1)
    if len(parts) != 2:
        return None, "", True
    return parts[0].lower(), parts[1], True


def main() -> None:
    args = _parse_cli()
    ensure_loaded()
    if args.setup:
        run_setup_wizard()
        return

    use_ollama = llm_backend() == "ollama"
    api_key: Optional[str] = None
    if not use_ollama:
        try:
            api_key = require_api_key()
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            sys.exit(1)

    history_path = args.history or DEFAULT_HISTORY_PATH
    memory = ConversationMemory(path=history_path)
    if args.clear_memory:
        memory.clear()
        memory = ConversationMemory(path=history_path)

    model_id = args.model
    ensure_team_handoff_file()

    model_line = (
        f"모델: 전체 강제 → {model_id}"
        if model_id
        else (
            "모델: Ollama — config/OLLAMA_MODEL (기본 gemma2:2b)"
            if use_ollama
            else "모델: 에이전트 프로필별 (agents.py — 리드/개발자 vs 보조)"
        )
    )
    back_line = (
        "추론: 로컬 Ollama — API 키 불필요 · 도구 자동 호출 없음"
        if use_ollama
        else "추론: Gemini API — GEMINI_API_KEY 필요"
    )
    print(
        f"{back_line}\n{model_line}\n기록: {history_path}\n"
        f"{describe_workspace_line()}\n"
        f"{describe_handoff_line()}\n"
        f"{summarize_runtime_settings()}\n"
        "자율 미션은 이 CLI에서 실행하는 것을 권장합니다.\n"
        "데스크톱 UI: python main_gui.py\n"
        "종료: quit / exit / q\n"
    )

    @contextmanager
    def _client_scope():
        if use_ollama:
            yield None
        else:
            with genai.Client(api_key=api_key) as c:
                yield c

    with _client_scope() as client:
        if autostart_mission_enabled() and autostart_goal():
            print("\n>>> 자동 미션 시작\n")
            memory.append(
                ChatMessage(role="user", content=f"[자동 시작 미션] {autostart_goal()}")
            )
            try:
                kb = retrieve_for_query(autostart_goal())
                fin = run_mission_loop(
                    client,
                    memory,
                    autostart_goal(),
                    model_id=model_id,
                    max_steps=mission_max_rounds(),
                    skip_ceo_enter=skip_ceo_enter_gate(),
                    knowledge_retrieval_text=kb or None,
                )
                print(f"\n[미션 종료 요약]\n{fin}\n")
            except Exception as exc:  # noqa: BLE001
                print(f"오류: {exc}", file=sys.stderr)
            if autostart_exit_after_mission():
                return

        if args.once is not None:
            text = args.once.strip()
            if not text:
                print("오류: --once 내용 비어 있음", file=sys.stderr)
                sys.exit(2)
            forced, user_text, agent_flag = _parse_agent_prefix(text)
            if agent_flag and forced is None:
                print("사용법: /agent <에이전트id> <메시지>", file=sys.stderr)
                sys.exit(2)
            try:
                kb = retrieve_for_query(user_text)
                print(
                    run_turn(
                        client,
                        memory,
                        user_text,
                        forced_agent=forced,
                        model_id=model_id,
                        knowledge_retrieval_text=kb or None,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                print(f"오류: {exc}", file=sys.stderr)
                sys.exit(1)
            return

        while True:
            try:
                user_text = input("사용자> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n종료합니다.")
                break
            if not user_text:
                continue
            if user_text.lower() in {"quit", "exit", "q"}:
                print("종료합니다.")
                break

            forced, body, agent_flag = _parse_agent_prefix(user_text)
            if agent_flag and forced is None:
                print("사용법: /agent <에이전트id> <메시지>")
                continue

            user_text = body

            try:
                if forced is None and detect_mission_command(user_text):
                    memory.append(ChatMessage(role="user", content=user_text))
                    kb = retrieve_for_query(user_text)
                    fin = run_mission_loop(
                        client,
                        memory,
                        user_text,
                        model_id=model_id,
                        max_steps=mission_max_rounds(),
                        skip_ceo_enter=skip_ceo_enter_gate(),
                        knowledge_retrieval_text=kb or None,
                    )
                    print(f"\n[미션 종료 요약]\n{fin}\n")
                    continue

                kb = retrieve_for_query(user_text)
                print(
                    run_turn(
                        client,
                        memory,
                        user_text,
                        forced_agent=forced,
                        model_id=model_id,
                        knowledge_retrieval_text=kb or None,
                    )
                )
                print()
            except Exception as exc:  # noqa: BLE001
                print(f"오류: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
