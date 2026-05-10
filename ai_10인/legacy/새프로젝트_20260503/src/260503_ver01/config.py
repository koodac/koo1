"""
실행 설정: config.json + 환경 변수(.env).

장시간 가동 시 MISSION_MAX_ROUNDS 를 크게 두고,
MISSION_SKIP_CEO_ENTER 로 라운드 사이 Enter 대기를 생략할 수 있습니다.
(터미널 명령 전 y/n 승인은 tools.request_command_approval 에서 유지됩니다.)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
CONFIG_JSON = ROOT / "config.json"

_JSON_DATA: dict | None = None
_LOADED = False

ABS_MAX_ROUNDS = 5000


def _truthy(val: str | None) -> bool:
    if val is None:
        return False
    return val.strip().lower() in {"1", "true", "yes", "y", "on"}


def ensure_loaded() -> None:
    """.env 와 config.json 을 읽습니다."""
    global _JSON_DATA, _LOADED
    if _LOADED:
        return
    load_dotenv(ROOT / ".env")
    if CONFIG_JSON.exists():
        try:
            raw = CONFIG_JSON.read_text(encoding="utf-8")
            _JSON_DATA = json.loads(raw) if raw.strip() else {}
        except (json.JSONDecodeError, OSError):
            _JSON_DATA = {}
    else:
        _JSON_DATA = {}
    if not isinstance(_JSON_DATA, dict):
        _JSON_DATA = {}
    _LOADED = True


def _from_env_or_json(env_key: str, json_key: str, default: str | int | bool) -> str | int | bool:
    ensure_loaded()
    ev = os.getenv(env_key)
    if ev is not None and str(ev).strip() != "":
        return ev  # type: ignore[return-value]
    jv = (_JSON_DATA or {}).get(json_key)
    if jv is not None:
        return jv  # type: ignore[return-value]
    return default


def mission_max_rounds() -> int:
    """미션 CEO·워커 라운드 상한 (기본 15, 최대 5000)."""
    raw = _from_env_or_json("MISSION_MAX_ROUNDS", "mission_max_rounds", 15)
    try:
        n = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        n = 15
    return max(1, min(n, ABS_MAX_ROUNDS))


def autostart_mission_enabled() -> bool:
    """프로그램 시작 시 미션 자동 실행."""
    v = _from_env_or_json("AUTOSTART_MISSION", "autostart_mission", False)
    if isinstance(v, bool):
        return v
    return _truthy(str(v))


def autostart_goal() -> str:
    """자동 미션 목표 문장."""
    v = _from_env_or_json("AUTOSTART_GOAL", "autostart_goal", "")
    return str(v).strip()


def gemini_model_id() -> str:
    """
    Gemini 모델 리소스 이름 (GenerateContent model 파라미터).

    기본: gemini-2.5-flash-lite (단가·RPM 부담이 Flash보다 낮은 편).
    GEMINI_MODEL_ID 환경 변수 또는 config.json 의 gemini_model_id 로 덮어쓸 수 있습니다.
    """
    ensure_loaded()
    raw = _from_env_or_json(
        "GEMINI_MODEL_ID",
        "gemini_model_id",
        "gemini-2.5-flash-lite",
    )
    s = str(raw).strip()
    return s if s else "gemini-2.5-flash-lite"


def gemini_max_retries() -> int:
    """429 레이트 리밋 시 generate_content 재시도 횟수 (기본 8)."""
    raw = _from_env_or_json("GEMINI_MAX_RETRIES", "gemini_max_retries", 8)
    try:
        n = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        n = 8
    return max(1, min(n, 24))


def team_pipeline_history_turns() -> int:
    """팀 파이프라인 1회 사용자 입력당 API에 넣는 최근 대화 턴 수(토큰 절약, 기본 16)."""
    raw = _from_env_or_json(
        "TEAM_PIPELINE_MAX_TURNS", "team_pipeline_max_turns", 16
    )
    try:
        n = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        n = 16
    return max(4, min(n, 80))


def mission_handoff_preview_chars() -> int:
    """미션 라운드당 team_handoff 미리보기 최대 글자수 (기본 4500)."""
    raw = _from_env_or_json(
        "MISSION_HANDOFF_PREVIEW_CHARS", "mission_handoff_preview_chars", 4500
    )
    try:
        n = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        n = 4500
    return max(800, min(n, 50000))


def mission_transcript_max_chars() -> int:
    """CEO 프롬프트에 넣는 누적 미션 로그 최대 글자 (기본 12000)."""
    raw = _from_env_or_json(
        "MISSION_TRANSCRIPT_MAX_CHARS", "mission_transcript_max_chars", 12000
    )
    try:
        n = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        n = 12000
    return max(2000, min(n, 200000))


def skip_ceo_enter_gate() -> bool:
    """
    True: USER_GATE=APPROVE 여도 Enter 대기 없이 다음 라운드 진행.
    장시간·무인 실행에 사용. 터미널(y/n) 승인은 그대로.
    """
    v = _from_env_or_json("MISSION_SKIP_CEO_ENTER", "mission_skip_ceo_enter", False)
    if isinstance(v, bool):
        return v
    return _truthy(str(v))


def autostart_exit_after_mission() -> bool:
    """자동 미션만 수행하고 프로세스 종료."""
    v = _from_env_or_json("AUTOSTART_EXIT_AFTER", "autostart_exit_after", False)
    if isinstance(v, bool):
        return v
    return _truthy(str(v))


def run_setup_wizard() -> None:
    """대화형으로 config.json 을 생성·갱신합니다."""
    ensure_loaded()
    print("\n에이전트 팀 — 초기 설정 (config.json)\n")
    print(
        "한 번 저장해 두면, 이후 `python main_gui.py` 또는 `python cli.py` 로 "
        "설정한 자동 미션·라운드 수가 적용됩니다.\n"
    )

    try:
        cur_max = mission_max_rounds()
        r_in = input(f"미션 최대 라운드 수 (현재 {cur_max}, 장시간은 300~2000 권장) [Enter=유지]: ").strip()
        max_r = int(r_in) if r_in else cur_max
    except ValueError:
        max_r = cur_max

    print("\n시작할 때 자동으로 미션을 돌릴까요? (목표 문장을 미리 고정)")
    a_in = input("자동 미션 사용? (y/n) [n]: ").strip().lower()
    auto_m = a_in in {"y", "yes", "예"}

    goal = ""
    if auto_m:
        g_in = input(
            "자동 미션 목표 한 줄 (예: 유튜브 편집 자동화 프로젝트 스캐폴딩): "
        ).strip()
        goal = g_in

    print("\n각 라운드마다 CEO 단계 후 Enter 를 기다릴까요?")
    print("(n 이면 장시간 무인에 가깝게 진행. 터미널 명령 전 y/n 은 유지됩니다.)")
    sk_in = input("CEO Enter 생략? (y/n) [n]: ").strip().lower()
    skip_ent = sk_in in {"y", "yes", "예"}

    print("\n자동 미션만 실행하고 프로그램을 바로 끌까요?")
    ex_in = input("자동 미션 후 종료? (y/n) [n]: ").strip().lower()
    exit_after = ex_in in {"y", "yes", "예"}

    payload = {
        "mission_max_rounds": max(1, min(int(max_r), ABS_MAX_ROUNDS)),
        "autostart_mission": auto_m,
        "autostart_goal": goal,
        "mission_skip_ceo_enter": skip_ent,
        "autostart_exit_after": exit_after,
    }

    CONFIG_JSON.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"\n저장 완료: {CONFIG_JSON}\n")


def default_terminal_auto_approve() -> bool:
    """
    True: `run_terminal_command` 가 기본으로 팝업 승인 없이 실행(자율 run).

    끄기: .env TERMINAL_AUTO_APPROVE=0 · config.json terminal_auto_approve: false
    """
    v = _from_env_or_json("TERMINAL_AUTO_APPROVE", "terminal_auto_approve", True)
    if isinstance(v, bool):
        return v
    return _truthy(str(v))


def llm_backend() -> str:
    """
    추론 백엔드.

    - gemini: Google Gemini API (GEMINI_API_KEY 필요).
    - ollama: 로컬 Ollama HTTP API — 영상의 로컬 추론에 가깝게 API 비용 없음(모델 실행 비용만 PC 부담).

    .env LLM_BACKEND=ollama · config.json llm_backend
    """
    ensure_loaded()
    v = _from_env_or_json("LLM_BACKEND", "llm_backend", "gemini")
    s = str(v).strip().lower()
    if s in ("ollama", "local", "로컬"):
        return "ollama"
    return "gemini"


def ollama_base_url() -> str:
    ensure_loaded()
    raw = _from_env_or_json(
        "OLLAMA_BASE_URL",
        "ollama_base_url",
        "http://127.0.0.1:11434",
    )
    return str(raw).strip().rstrip("/") or "http://127.0.0.1:11434"


def ollama_model() -> str:
    """Ollama 모델 태그 (예: gemma2:2b, llama3.2)."""
    ensure_loaded()
    raw = _from_env_or_json("OLLAMA_MODEL", "ollama_model", "gemma2:2b")
    s = str(raw).strip()
    return s if s else "gemma2:2b"


def auto_index_if_empty() -> bool:
    """
    True: 앱 시작 시 Knowledge 청크가 0이면 이 프로젝트 폴더를 자동 스캔(로컬 DB 갱신).

    끄기: .env 에 AUTO_INDEX_IF_EMPTY=0 또는 config.json auto_index_if_empty: false
    """
    v = _from_env_or_json("AUTO_INDEX_IF_EMPTY", "auto_index_if_empty", True)
    if isinstance(v, bool):
        return v
    return _truthy(str(v))


def summarize_runtime_settings() -> str:
    """배너용 요약 텍스트."""
    ensure_loaded()
    lines = [
        f"미션 최대 라운드: {mission_max_rounds()}",
        f"CEO 단계 Enter 대기: {'생략' if skip_ceo_enter_gate() else '사용'}",
        f"시작 시 자동 미션: {'예 — ' + autostart_goal() if autostart_mission_enabled() and autostart_goal() else '아니오'}",
    ]
    if autostart_mission_enabled() and autostart_goal():
        lines.append(
            "자동 미션 후 종료: 예"
            if autostart_exit_after_mission()
            else "자동 미션 후 종료: 아니오 (대화 루프로 진입)"
        )
    return "\n".join(lines)
