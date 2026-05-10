"""
자율 미션 루프: CEO가 에이전트를 배치하고, 단계마다 사용자에게 보고·승인을 요청합니다.
"""

from __future__ import annotations

import re
from typing import Callable, Optional

from google import genai
from google.genai import types

from agents import AGENTS, get_agent, model_for_agent
from knowledge_store import format_knowledge_instruction_block
from config import mission_handoff_preview_chars, mission_transcript_max_chars
from genai_retry import generate_content
from memory import ChatMessage, ConversationMemory
from handoff import ensure_team_handoff_file, read_handoff_preview
from tools import get_tools_for_agent
from workspace import describe_workspace_line


def detect_mission_command(text: str) -> bool:
    """유튜브 자동화 프로젝트 시작 등 자율 미션 트리거(일상 대화 오인 방지)."""
    s = text.strip()
    low = s.lower()
    if low.startswith("/mission"):
        return True
    if "미션" in s and ("시작" in s or "가동" in s):
        return True
    if "팀" in s and "가동" in s:
        return True
    has_start = "시작" in s or "가동" in s or "진행해" in s
    if not has_start:
        return False
    if "유튜브" in s and ("자동화" in s or "프로젝트" in s or "채널" in s):
        return True
    if "자동화" in s and "프로젝트" in s:
        return True
    if "프로젝트" in s and ("자동화" in s or "팀" in s or "에이전트" in s):
        return True
    if "유튜브" in s and "편집" in s and "자동화" in s:
        return True
    if "자동화" in s and "프로그램" in s and ("시작" in s or "실행" in s or "돌" in s):
        return True
    return False


def extract_mission_goal(text: str) -> str:
    if text.strip().lower().startswith("/mission"):
        rest = text.strip()[8:].strip()
        return rest or "사용자 정의 미션"
    return text.strip()


_KV_LINE = re.compile(r"^\s*([A-Z_]+)\s*=\s*(.+)\s*$")


def parse_kv_directives(text: str) -> dict[str, str]:
    """응답 본문에서 KEY=VALUE 줄을 수집합니다."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _KV_LINE.match(line.strip())
        if not m:
            continue
        key, val = m.group(1).upper(), m.group(2).strip()
        out[key] = val
    return out


_KO_TO_ID = {
    "ceo": "ceo",
    "리서처": "researcher",
    "researcher": "researcher",
    "분석가": "analyst",
    "analyst": "analyst",
    "개발자": "developer",
    "developer": "developer",
    "스케줄러": "scheduler",
    "scheduler": "scheduler",
    "기획자": "planner",
    "planner": "planner",
    "편집자": "editor",
    "editor": "editor",
    "회계사": "accountant",
    "accountant": "accountant",
    "법무사": "legal",
    "legal": "legal",
    "요약가": "summarizer",
    "summarizer": "summarizer",
}


def _cap_mission_text(text: str, max_chars: int) -> str:
    """CEO 프롬프트용 긴 로그·전사 축소."""
    if len(text) <= max_chars:
        return text
    head = max_chars // 2
    tail = max_chars - head
    return (
        text[:head]
        + "\n\n… (중간 생략 — MISSION_TRANSCRIPT_MAX_CHARS 조정 가능) …\n\n"
        + text[-tail:]
    )


def normalize_agent_id(raw: str) -> str:
    s = raw.strip().lower()
    if s in AGENTS:
        return s
    s2 = raw.strip()
    if s2 in _KO_TO_ID:
        return _KO_TO_ID[s2]
    # 한글/영문 혼합 시 소문자 키 재시도
    if s in _KO_TO_ID:
        return _KO_TO_ID[s]
    for token in re.split(r"[\s,;/|]+", raw):
        t = token.strip().lower()
        if t in AGENTS:
            return t
        if token.strip() in _KO_TO_ID:
            return _KO_TO_ID[token.strip()]
    return "ceo"


def _ceo_max_iterations_summary(
    client: Optional[genai.Client],
    memory: ConversationMemory,
    goal: str,
    transcript: str,
    model_id: str | None,
    *,
    max_rounds_cap: int,
    knowledge_suffix: str = "",
) -> str:
    """라운드 상한 도달 시 CEO가 요약 보고 후 사용자 대기."""
    ceo_model = model_id if model_id is not None else model_for_agent("ceo")
    sys_inst = (
        "당신은 CEO입니다. 최대 실행 라운드 초과로 멈춘 프로젝트를 차분히 요약하고 "
        "재개 방법을 제안합니다."
    ) + knowledge_suffix
    prompt = (
        f"미션 목표:\n{goal}\n\n"
        f"진행 로그:\n{transcript}\n\n"
        f"위 미션은 설정된 단계 상한({max_rounds_cap} 라운드)에 도달했습니다. "
        "현재 진척·막힌 지점·사용자가 취할 다음 행동을 한국어로 요약하세요."
    )
    resp = generate_content(
        client,
        model=ceo_model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=sys_inst,
            tools=get_tools_for_agent("ceo"),
            temperature=0.25,
        ),
    )
    text = (resp.text or "").strip()
    wrap = f"[미션 라운드 상한 도달 — CEO 요약]\n{text}"
    memory.append(ChatMessage(role="assistant", content=wrap, agent_id="ceo"))
    print("\n" + "=" * 60)
    print(f"라운드 상한({max_rounds_cap}) 도달 — CEO 요약 보고")
    print("=" * 60)
    print(text or "(빈 응답)")
    try:
        input("\n확인 후 Enter 키를 누르면 메인 대화로 돌아갑니다… ")
    except (EOFError, KeyboardInterrupt):
        print("\n(입력 없음)")
    return text or "라운드 상한 도달"


def _ceo_system_instruction(goal: str) -> str:
    return (
        "당신은 10인 AI 팀의 CEO(팀장)입니다.\n"
        f"사용자가 요청한 목표:\n{goal}\n\n"
        f"{describe_workspace_line()}\n"
        "모든 산출물은 작업 폴더 안에만 기록하세요. 필요하면 파일 도구로 mission_plan.md 등을 갱신할 수 있습니다.\n"
        "**team_handoff.md** 에 마무리 일시·과정·결과를 append_handoff_record 로 누적하세요. "
        "다음 실행 시 팀이 이 파일을 읽고 이어갑니다.\n"
        "유튜브·영상 편집 자동화 요청 시 MoviePy/ffmpeg 등 의존성 점검·설치 계획은 개발자에게 맡기고, "
        "실행은 터미널 도구로 하며 사용자 승인(y/n) 후에만 진행됩니다.\n\n"
        "매 라운드 답변의 **끝**에 반드시 다음 형식의 줄만 추가하세요(각 줄은 한 줄, 값 안에 줄바꿈 금지):\n"
        "AGENT_ID=<다음에 일할 에이전트 id: ceo|researcher|analyst|developer|scheduler|planner|editor|accountant|legal|summarizer>\n"
        "TASK=<해당 에이전트에게 전달할 구체적 지시>\n"
        "MISSION_STATE=<CONTINUE 또는 DONE>\n"
        "USER_GATE=<APPROVE 또는 SKIP>\n"
        "SUMMARY=<사용자에게 보여 줄 한 줄 진행 보고>\n\n"
        "MISSION_STATE는 목표가 충분히 달성되었을 때만 DONE.\n"
        "USER_GATE=APPROVE는 pip 설치·명령 실행 등 중요 조작 전에 사용자 확인이 필요할 때.\n"
        "USER_GATE=SKIP은 조사·문서 초안 등 저위험 작업 후 바로 다음 단계로 넘어갈 때.\n"
    )


def _worker_system_tail(agent_id: str, mission_goal: str, transcript: str) -> str:
    profile = get_agent(agent_id)
    extra = ""
    if agent_id == "developer":
        extra = (
            "당신은 코드 전문가입니다. 작업 폴더 안에서만 pip install, python 실행, 파일 편집을 수행하세요. "
            "터미널 도구는 cwd가 작업 폴더로 고정되어 있으며, 실행 직전에 사용자에게 "
            "'실행하시겠습니까? (y/n)' 승인을 받습니다.\n"
        )
    elif agent_id == "editor":
        extra = (
            "당신은 영상·문서 편집 코디네이터입니다. 소스 탐색(list)·폴더 구조 정리안·편집 스크립트는 "
            "파일 도구로 작성합니다. 터미널 실행은 개발자 에이전트에게 위임합니다.\n"
        )
    return (
        f"역할: {profile.name_ko} ({profile.title_en})\n"
        f"{profile.system_instruction}\n\n"
        f"{extra}"
        f"전체 미션 목표:\n{mission_goal}\n\n"
        f"지금까지의 팀 로그:\n{transcript}\n\n"
        f"{describe_workspace_line()}\n"
        "반드시 작업 폴더 범위만 사용하세요.\n"
        "중요한 단계가 끝나면 append_handoff_record 로 team_handoff.md 에 과정·결과를 남기세요."
    )


def run_mission_loop(
    client: Optional[genai.Client],
    memory: ConversationMemory,
    user_goal: str,
    *,
    model_id: Optional[str] = None,
    max_steps: Optional[int] = None,
    skip_ceo_enter: Optional[bool] = None,
    on_step: Optional[Callable[[str], None]] = None,
    knowledge_retrieval_text: Optional[str] = None,
) -> str:
    """
    CEO 주도 미션 루프. 종료 시 최종 요약 문자열을 반환합니다.

    model_id: CEO·워커 모두 이 이름으로 고정 (테스트용). 미지정 시 에이전트 프로필별 모델.
    knowledge_retrieval_text: 로컬 인덱스 검색 발췌 — 미션 전반 시스템 프롬프트에 우선 참고로 삽입.
    max_steps: None 이면 config.mission_max_rounds() 사용.
    skip_ceo_enter: None 이면 config.skip_ceo_enter_gate() 사용.
    """
    from config import mission_max_rounds as _cfg_max
    from config import skip_ceo_enter_gate as _cfg_skip

    cap = max_steps if max_steps is not None else _cfg_max()
    skip_enter = skip_ceo_enter if skip_ceo_enter is not None else _cfg_skip()

    ensure_team_handoff_file()

    goal = extract_mission_goal(user_goal)
    kb_suffix = format_knowledge_instruction_block(knowledge_retrieval_text or "")
    transcript_parts: list[str] = []
    final_summary = ""

    for step in range(1, cap + 1):
        transcript = "\n\n".join(transcript_parts) if transcript_parts else "(아직 로그 없음)"
        transcript = _cap_mission_text(transcript, mission_transcript_max_chars())

        handoff_ctx = read_handoff_preview(mission_handoff_preview_chars())
        ceo_contents = (
            "[team_handoff.md 최근·요약]\n"
            f"{handoff_ctx}\n\n"
            f"[라운드 {step}/{cap}]\n"
            f"미션 목표:\n{goal}\n\n"
            f"누적 로그:\n{transcript}\n\n"
            "이번 라운드에서 할 일을 결정하고, 필요하면 도구로 계획·핸드오프를 업데이트하세요."
        )

        ceo_tools = get_tools_for_agent("ceo")
        ceo_model = model_id if model_id is not None else model_for_agent("ceo")
        ceo_resp = generate_content(
            client,
            model=ceo_model,
            contents=ceo_contents,
            config=types.GenerateContentConfig(
                system_instruction=_ceo_system_instruction(goal) + kb_suffix,
                tools=ceo_tools,
                temperature=0.25,
            ),
        )
        ceo_text = (ceo_resp.text or "").strip()
        if on_step:
            on_step(f"[CEO 라운드 {step}]\n{ceo_text}")

        kv = parse_kv_directives(ceo_text)
        summary = kv.get("SUMMARY", "(SUMMARY 없음)")
        gate = kv.get("USER_GATE", "APPROVE").upper()
        state = kv.get("MISSION_STATE", "CONTINUE").upper()
        agent_raw = kv.get("AGENT_ID", "developer")
        task = kv.get("TASK", "현재 목표에 맞게 작업 폴더를 탐색하고 다음 액션을 제안하세요.")

        print(f"\n{'='*60}\n[진행 보고] {summary}\n{'='*60}")

        if state == "DONE":
            final_summary = summary
            memory.append(
                ChatMessage(
                    role="assistant",
                    content=f"[미션 종료] {final_summary}",
                    agent_id="ceo",
                )
            )
            return final_summary or "미션 완료"

        agent_id = normalize_agent_id(agent_raw)

        if gate == "APPROVE" and not skip_enter:
            try:
                user_line = input(
                    "다음 단계를 진행하려면 Enter, 중단은 quit> "
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                user_line = "quit"
            if user_line in {"quit", "q", "exit"}:
                msg = "사용자가 미션을 중단했습니다."
                memory.append(ChatMessage(role="assistant", content=msg, agent_id="ceo"))
                return msg

        profile = get_agent(agent_id)
        worker_instruction = (
            f"{_worker_system_tail(agent_id, goal, transcript)}\n\n"
            f"CEO TASK 지시:\n{task}"
            f"{kb_suffix}"
        )
        worker_tools = get_tools_for_agent(agent_id)
        worker_model = model_id if model_id is not None else model_for_agent(agent_id)

        worker_resp = generate_content(
            client,
            model=worker_model,
            contents=f"TASK를 수행하고 결과를 한국어로 보고하세요:\n\n{task}",
            config=types.GenerateContentConfig(
                system_instruction=worker_instruction,
                tools=worker_tools,
                temperature=0.35,
            ),
        )
        worker_text = (worker_resp.text or "").strip()
        block = (
            f"--- 라운드 {step} · 에이전트 {profile.name_ko} ({agent_id}) ---\n{worker_text}"
        )
        transcript_parts.append(block)

        if on_step:
            on_step(block)

        memory.append(
            ChatMessage(
                role="assistant",
                content=f"[미션 라운드 {step} · {agent_id}] {worker_text[:4000]}",
                agent_id=agent_id,
            )
        )

        print(
            f"\n[{profile.name_ko}] 작업 요약(일부):\n{worker_text[:1200]}"
            + ("..." if len(worker_text) > 1200 else "")
        )

    transcript_final = "\n\n".join(transcript_parts)
    return _ceo_max_iterations_summary(
        client,
        memory,
        goal,
        transcript_final,
        model_id,
        max_rounds_cap=cap,
        knowledge_suffix=kb_suffix,
    )
