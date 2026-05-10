"""
프로그램 진입점 — 브라우저 없이 데스크톱 창만 사용합니다.

Gemini 호출 시 모델은 `agents.AgentProfile.gemini_model_id`(에이전트별) 또는
CLI `--model`(전체 강제)로 결정되며, 실제 분기는 agent_engine·mission·backend 에 있습니다.

실행:
  python main.py
  python main_gui.py
"""

from __future__ import annotations

from main_gui import main

if __name__ == "__main__":
    main()
