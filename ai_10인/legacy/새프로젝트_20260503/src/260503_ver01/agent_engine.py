"""
Gemini 에이전트 라우팅 및 단일 턴 대화 (CLI·Streamlit 공통).
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from google import genai
from google.genai import types

from agents import (
    AGENTS,
    get_agent,
    model_for_agent,
    router_catalog_text,
    router_model_id,
)
from config import ensure_loaded, gemini_model_id, team_pipeline_history_turns
from genai_retry import generate_content
from knowledge_store import format_knowledge_instruction_block
from memory import ChatMessage, ConversationMemory, build_gemini_history_contents
from tools import get_tools_for_agent

# CEO 브리프 후 동시에 일하는 직원들용 — 타 부서 산출물은 아직 없을 수 있음
PARALLEL_STAFF_INSTRUCTION = (
    "\n\n[팀 운영] CEO가 업무 지시를 마쳤습니다. 다른 동료들은 **동시에** 각자 담당 업무를 처리 중이라 "
    "이 스레드에는 아직 그들의 결과가 없을 수 있습니다. 지시와 사용자 요청에 맞춰 **당신 역할·전문 분야만** 수행하세요."
)

# CLI·표시용 레거시 단일 기본 (GEMINI_MODEL_ID). 실제 호출은 model_for_agent / router_model_id.
MODEL_ID = gemini_model_id()
DEFAULT_HISTORY_PATH = Path(__file__).resolve().parent / "history.json"


def require_api_key() -> str:
    ensure_loaded()
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY 가 비어 있습니다. .env 파일을 확인하세요."
        )
    return key


def route_agent_id(
    client: Optional[genai.Client],
    memory: ConversationMemory,
    *,
    model_id: Optional[str] = None,
) -> str:
    route_model = model_id if model_id is not None else router_model_id()
    catalog = router_catalog_text()
    prompt = (
        "당신은 조용한 라우터입니다. 아래 후보 중 사용자의 마지막 요청을 처리하기 가장 알맞은 "
        "에이전트 id를 한 단어로만 답하세요. 소문자 영어 id만 출력합니다.\n\n"
        f"{catalog}\n\n"
        "최근 대화:\n"
        f"{memory.recent_text_block(14)}\n\n"
        "출력 예: developer"
    )
    response = generate_content(
        client,
        model=route_model,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.1, top_p=0.9),
    )
    text = (response.text or "").strip().lower()
    token = text.split()[0] if text else ""
    token = token.strip(".,;:[]()\"'")
    if token in AGENTS:
        return token
    for aid in AGENTS:
        if aid in text:
            return aid
    return "ceo"


def run_turn(
    client: Optional[genai.Client],
    memory: ConversationMemory,
    user_text: str,
    *,
    forced_agent: Optional[str] = None,
    model_id: Optional[str] = None,
    knowledge_retrieval_text: Optional[str] = None,
) -> str:
    """한 턴 처리 — 자동 Function Calling (터미널 승인은 tools 의 input 경로).

    model_id: 모든 단계에 동일 모델을 강제할 때만 지정 (미지정 시 agents 프로필별 모델).
    """
    memory.append(ChatMessage(role="user", content=user_text))

    if forced_agent:
        try:
            profile = get_agent(forced_agent)
            agent_id = profile.id
        except KeyError:
            profile = get_agent("ceo")
            agent_id = profile.id
    else:
        route_model = model_id if model_id is not None else router_model_id()
        agent_id = route_agent_id(client, memory, model_id=route_model)
        try:
            profile = get_agent(agent_id)
        except KeyError:
            profile = get_agent("ceo")
            agent_id = profile.id

    gen_model = model_id if model_id is not None else model_for_agent(agent_id)

    system = (
        f"역할: {profile.name_ko} ({profile.title_en})\n"
        f"{profile.system_instruction}\n\n"
        "작업 폴더 루트의 team_handoff.md 에 이전 자동화 미션의 과정·결과·마무리 메모가 있으면 "
        "read_team_handoff 로 확인하고 이어서 수정·분석하세요.\n\n"
        "필요하면 제공된 도구(함수)를 호출해 사실을 보강하세요. "
        "도구가 없으면 일반 지식으로 최선을 다해 답합니다."
    )
    system += format_knowledge_instruction_block(knowledge_retrieval_text or "")

    history_contents = build_gemini_history_contents(memory.as_plain_messages())

    response = generate_content(
        client,
        model=gen_model,
        contents=history_contents,
        config=types.GenerateContentConfig(
            system_instruction=system,
            tools=get_tools_for_agent(agent_id),
            temperature=0.5,
        ),
    )

    answer = (response.text or "").strip()
    if not answer:
        answer = "(모델이 빈 응답을 반환했습니다. safety 차단이나 일시 오류일 수 있습니다.)"
    memory.append(ChatMessage(role="assistant", content=answer, agent_id=agent_id))
    return f"[{profile.name_ko} · {agent_id}]\n{answer}"


def _generate_team_reply(
    client: Optional[genai.Client],
    messages: List[ChatMessage],
    agent_id: str,
    *,
    model_id: Optional[str],
    cap_turns: int,
    kb_suffix: str,
    staff_parallel: bool,
    summarizer_mode: bool,
    strict_gate: bool,
) -> Tuple[str, bool]:
    """
    한 명분의 팀 응답 생성.

    반환 (answer, gate_abort): gate_abort는 CEO(strict_gate)일 때만 True —
    지시 단계 실패 시 병렬 부서·요약까지 진행하지 않음.
    """
    profile = get_agent(agent_id)
    final_note = ""
    if summarizer_mode:
        final_note = (
            "\n\n[이번 라운드 역할] 위 동료들의 발언을 통합하여 "
            "사용자에게 전달할 **최종 답변**만 작성하세요. "
            "불필요한 메타 설명은 줄이고, 실행 가능한 결론과 다음 단계를 명확히 하세요."
        )

    system = (
        f"역할: {profile.name_ko} ({profile.title_en})\n"
        f"{profile.system_instruction}\n\n"
    )
    if summarizer_mode:
        system += (
            "당신은 10인 전문가 팀의 **정리·통합** 역할입니다. "
            "이전 메시지에는 사용자 요청, CEO 지시, 각 부서의 병렬 산출이 시간 순으로 있습니다. "
            "작업 폴더의 team_handoff.md 는 필요 시 read_team_handoff 로 확인할 수 있습니다."
        )
    elif staff_parallel:
        system += (
            "당신은 전문 부서의 담당자입니다. "
            "작업 폴더의 team_handoff.md 는 필요 시 read_team_handoff 로 확인할 수 있습니다."
            f"{PARALLEL_STAFF_INSTRUCTION}"
        )
    else:
        system += (
            "당신은 10인 전문가 팀의 **우선 발언자(CEO)** 입니다. "
            "이번 요청에 대한 방향·우선순위·업무 지시를 명확히 내려 주세요. "
            "이후 각 부서가 동시에 병렬로 실행할 수 있도록 지시 가능한 단위로 나누어도 좋습니다. "
            "작업 폴더의 team_handoff.md 는 필요 시 read_team_handoff 로 확인할 수 있습니다."
        )

    system += f"{final_note}{kb_suffix}"

    history_contents = build_gemini_history_contents(
        messages,
        max_turns=cap_turns,
    )
    use_model = model_id if model_id is not None else model_for_agent(agent_id)

    try:
        response = generate_content(
            client,
            model=use_model,
            contents=history_contents,
            config=types.GenerateContentConfig(
                system_instruction=system,
                tools=get_tools_for_agent(agent_id),
                temperature=0.45,
            ),
        )
        raw = (response.text or "").strip()
        if not raw:
            empty_msg = (
                "(유효한 발언이 없습니다 — "
                "safety 차단·쿼터·일시 오류일 수 있습니다.)"
            )
            return empty_msg, strict_gate
        return raw, False
    except Exception as exc:  # noqa: BLE001
        err = f"(이 단계 오류)\n{type(exc).__name__}: {exc}"
        return err, strict_gate


def run_team_pipeline(
    client: Optional[genai.Client],
    memory: ConversationMemory,
    user_text: str,
    *,
    model_id: Optional[str] = None,
    history_max_turns: Optional[int] = None,
    knowledge_retrieval_text: Optional[str] = None,
    on_agent_done: Optional[Callable[[str, str], None]] = None,
    on_agent_start: Optional[Callable[[str], None]] = None,
) -> List[Tuple[str, str]]:
    """
    사용자 메시지 1건에 대해 **회사형 팀**으로 처리합니다.

    1) CEO가 먼저 방향·업무 지시(브리프).
    2) 나머지 부서원은 지시를 공유한 뒤 **동시에** 각자 담당 업무 수행(병렬 API).
    3) 요약가가 전체를 통합해 사용자에게 전달할 최종 문안 작성.

    CEO 단계에서 오류·빈 응답이면 병렬 부서·요약은 실행하지 않습니다.
    부서원 한 명이 실패해도 다른 병렬 부서 결과는 유지합니다.

    model_id / knowledge_retrieval_text / on_agent_done: 동일 의미.
    on_agent_start: 해당 에이전트의 API 호출이 **시작되기 직전** (모니터에 작업중 표시용).
    """
    ensure_loaded()
    kb_suffix = format_knowledge_instruction_block(knowledge_retrieval_text or "")
    cap_turns = (
        history_max_turns
        if history_max_turns is not None
        else team_pipeline_history_turns()
    )
    memory.append(ChatMessage(role="user", content=user_text))
    results: List[Tuple[str, str]] = []
    team_order = list(AGENTS.keys())
    if len(team_order) < 2:
        return results

    ceo_id = team_order[0]
    summarizer_id = team_order[-1]
    staff_order = team_order[1:-1]

    def _notify_start(aid: str) -> None:
        if on_agent_start is not None:
            try:
                on_agent_start(aid)
            except Exception:  # noqa: BLE001
                pass

    def _emit(agent_id: str, answer: str) -> None:
        results.append((agent_id, answer))
        if on_agent_done is not None:
            try:
                on_agent_done(agent_id, answer)
            except Exception:  # noqa: BLE001
                pass

    # --- 1) CEO: 업무 지시 ---
    _notify_start(ceo_id)
    ceo_answer, gate_abort = _generate_team_reply(
        client,
        memory.as_plain_messages(),
        ceo_id,
        model_id=model_id,
        cap_turns=cap_turns,
        kb_suffix=kb_suffix,
        staff_parallel=False,
        summarizer_mode=False,
        strict_gate=True,
    )
    memory.append(ChatMessage(role="assistant", content=ceo_answer, agent_id=ceo_id))
    _emit(ceo_id, ceo_answer)
    if gate_abort:
        return results

    # --- 2) 부서원 병렬 (CEO는 지시만 하고, 나머지는 동시에 각자 업무) ---
    staff_snapshot = list(memory.as_plain_messages())

    def _run_staff(aid: str) -> Tuple[str, str]:
        _notify_start(aid)
        ans, _fail_gate = _generate_team_reply(
            client,
            staff_snapshot,
            aid,
            model_id=model_id,
            cap_turns=cap_turns,
            kb_suffix=kb_suffix,
            staff_parallel=True,
            summarizer_mode=False,
            strict_gate=False,
        )
        return aid, ans

    staff_results: Dict[str, str] = {}
    max_workers = max(1, len(staff_order))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(_run_staff, aid): aid for aid in staff_order}
        for fut in as_completed(future_map):
            aid = future_map[fut]
            try:
                rid, ans = fut.result()
                staff_results[rid] = ans
            except Exception as exc:  # noqa: BLE001
                staff_results[aid] = f"(부서 작업 예외)\n{type(exc).__name__}: {exc}"

    for aid in staff_order:
        ans = staff_results.get(
            aid,
            "(부서 작업 결과 없음 — 내부 오류)",
        )
        memory.append(ChatMessage(role="assistant", content=ans, agent_id=aid))
        _emit(aid, ans)

    # --- 3) 요약가: 전체 통합 ---
    _notify_start(summarizer_id)
    sum_answer, _ = _generate_team_reply(
        client,
        memory.as_plain_messages(),
        summarizer_id,
        model_id=model_id,
        cap_turns=cap_turns,
        kb_suffix=kb_suffix,
        staff_parallel=False,
        summarizer_mode=True,
        strict_gate=False,
    )
    memory.append(
        ChatMessage(role="assistant", content=sum_answer, agent_id=summarizer_id)
    )
    _emit(summarizer_id, sum_answer)

    return results
