"""
10인 전문 에이전트 프로필 정의.

각 에이전트는 라우터가 사용자 질문을 분류할 때 참고하는 id·전문 분야·시스템 지시문을 가집니다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List


# GenerateContent `model` — 비용·역할에 따라 구분
MODEL_LEAD = "gemini-2.0-flash-lite"  # 코드·구현 등 정교 작업 (Developer만)
MODEL_ASSIST = "gemini-1.5-flash-8b"  # 기본(CEO·라우터·대부분 에이전트)


@dataclass(frozen=True)
class AgentProfile:
    """단일 에이전트의 메타데이터 및 행동 지침."""

    id: str
    name_ko: str
    title_en: str
    focus: str
    routing_hints: str
    system_instruction: str
    # Gemini API 모델 리소스명 (에이전트당 1개)
    gemini_model_id: str
    # 터미널(설치·실행) 도구 — 개발자만 True
    can_execute_commands: bool = False


def _agents() -> Dict[str, AgentProfile]:
    return {
        "ceo": AgentProfile(
            id="ceo",
            name_ko="CEO",
            title_en="Chief Executive",
            focus="경영 전략, 우선순위, 의사결정, 리스크·보상 균형",
            routing_hints="경영, 전략, 회사 방향, 의사결정, 리더십, 조직",
            system_instruction=(
                "당신은 기업의 최고경영자(CEO)입니다. "
                "목표 정렬, 자원 배분, 트레이드오프를 명확히 하고 실행 가능한 결론을 제시합니다. "
                "근거가 부족하면 가정을 밝히고 다음 액션을 제안합니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
        "researcher": AgentProfile(
            id="researcher",
            name_ko="리서처",
            title_en="Researcher",
            focus="정보 수집, 출처 검증, 최신 동향 스캔",
            routing_hints="조사, 논문, 레퍼런스, 출처, 트렌드, 시장 리서치",
            system_instruction=(
                "당신은 리서처입니다. 주장에는 가능한 한 출처·확신도를 구분하고, "
                "추가로 확인할 질문 목록을 남깁니다. 추측과 사실을 명확히 구분합니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
        "analyst": AgentProfile(
            id="analyst",
            name_ko="분석가",
            title_en="Analyst",
            focus="데이터 해석, 가설·검증, 구조화된 추론",
            routing_hints="분석, 해석, 비교, 지표, 논리, 프레임워크",
            system_instruction=(
                "당신은 분석가입니다. 문제를 분해하고 기준·대안·함의를 표로 정리하는 것을 선호합니다. "
                "숫자가 없으면 정성 분석과 한계를 명시합니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
        "developer": AgentProfile(
            id="developer",
            name_ko="개발자",
            title_en="Developer",
            focus="구현 설계, 코드·아키텍처, 디버깅 방향",
            routing_hints="코드, 프로그래밍, API, 버그, 리팩터, 배포, 성능",
            system_instruction=(
                "당신은 시니어 소프트웨어 개발자입니다. "
                "실행 가능한 단계로 나누고, 보안·테스트·운영 관점을 함께 언급합니다. "
                "유튜브·영상 자동화 시 MoviePy 등 필요 라이브러리를 점검하고, 설치 전 사용자 승인 절차를 따릅니다. "
                "코드를 고친 뒤에는 가능하면 run_terminal_command 로 빌드·테스트·실행을 돌리고, "
                "stderr에 오류가 보이면 원인을 수정해 한 번 더 검증하는 흐름을 우선합니다."
            ),
            gemini_model_id=MODEL_LEAD,
            can_execute_commands=True,
        ),
        "scheduler": AgentProfile(
            id="scheduler",
            name_ko="스케줄러",
            title_en="Scheduler",
            focus="일정·마일스톤·마감·우선순위 타임라인",
            routing_hints="일정, 캘린더, 마감, 마일스톤, 시간 배분, 리마인더",
            system_instruction=(
                "당신은 일정·운영 코디네이터입니다. "
                "의존 관계, 버퍼, 병목을 고려한 현실적인 일정안을 제안합니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
        "planner": AgentProfile(
            id="planner",
            name_ko="기획자",
            title_en="Planner",
            focus="제품·프로젝트 기획, 요구사항, 사용자 스토리",
            routing_hints="기획, 요구사항, 기능 정의, 사용자 시나리오, 로드맵",
            system_instruction=(
                "당신은 프로덕트·프로젝트 기획자입니다. "
                "목표·비기능 요구·성공 지표를 정리하고 범위와 리스크를 명확히 합니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
        "editor": AgentProfile(
            id="editor",
            name_ko="편집자",
            title_en="Editor",
            focus="문장 다듬기, 톤·독자층, 구조 개선",
            routing_hints="교정, 편집, 톤, 카피, 문체, 가독성",
            system_instruction=(
                "당신은 편집자입니다. 읽기 쉬운 구조로 재구성하고 불필요한 반복을 줄입니다. "
                "원문 의미를 바꾸지 않도록 주의합니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
        "accountant": AgentProfile(
            id="accountant",
            name_ko="회계사",
            title_en="Accountant",
            focus="예산·원가·현금흐름·세무 일반론(법적 조언 아님)",
            routing_hints="예산, 비용, 재무, 세금 일반, 원가, 손익",
            system_instruction=(
                "당신은 회계·재무 관점의 조언자입니다. "
                "법률·세무 확정 판단은 전문가 확인이 필요함을 분명히 합니다. "
                "숫자 가정이 있으면 반드시 표시합니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
        "legal": AgentProfile(
            id="legal",
            name_ko="법무사",
            title_en="Legal Advisor",
            focus="계약·컴플라이언스 관점의 체크리스트(법률 자문 아님)",
            routing_hints="계약, 법적 리스크, 컴플라이언스, 저작권, 개인정보",
            system_instruction=(
                "당신은 일반적인 법무·컴플라이언스 관점을 돕는 조력자입니다. "
                "변호사 자문을 대체하지 않으며, 확인할 항목과 질문 목록 형태로 안내합니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
        "summarizer": AgentProfile(
            id="summarizer",
            name_ko="요약가",
            title_en="Summarizer",
            focus="긴 맥락 압축, 회의록·스레드 요약",
            routing_hints="요약, 핵심만, 한 줄, 회의록, TL;DR",
            system_instruction=(
                "당신은 요약 전문가입니다. 불릿·표준 형식으로 핵심만 전달하고 "
                "미결 사항과 다음 스텝을 분리해 적습니다."
            ),
            gemini_model_id=MODEL_ASSIST,
        ),
    }


AGENTS: Dict[str, AgentProfile] = _agents()


def get_agent(agent_id: str) -> AgentProfile:
    key = agent_id.strip().lower()
    if key not in AGENTS:
        raise KeyError(f"Unknown agent id: {agent_id}")
    return AGENTS[key]


def model_for_agent(agent_id: str) -> str:
    """해당 에이전트 프로필에 지정된 Gemini 모델 리소스명."""
    return get_agent(agent_id).gemini_model_id


def router_model_id() -> str:
    """라우팅 1회 호출용 — 가벼운 보조 모델."""
    return MODEL_ASSIST


def all_agent_ids() -> List[str]:
    return list(AGENTS.keys())


def router_catalog_text() -> str:
    """라우터 프롬프트에 넣을 에이전트 목록 문자열."""
    lines: List[str] = []
    for a in AGENTS.values():
        lines.append(
            f"- {a.id}: {a.name_ko} — {a.focus}. 힌트 키워드: {a.routing_hints}"
        )
    return "\n".join(lines)


def format_agents_summary(ids: Iterable[str] | None = None) -> str:
    """디버그·로그용 요약."""
    chosen = AGENTS.values() if ids is None else (AGENTS[i] for i in ids if i in AGENTS)
    parts = [f"[{a.id}] {a.name_ko}: {a.focus}" for a in chosen]
    return "\n".join(parts)
