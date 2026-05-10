## 새프로젝트 → ai_10인 이관 스냅샷 (2026-05-03 기준)

이 폴더는 바탕화면 `새프로젝트`에서 **필요한 핵심만** `ai_10인`으로 가져와 보관한 스냅샷입니다.

### 포함된 것
- `README_원본.md`, `requirements_원본.txt`, `env.example`
- `src/koo_team/`: 새 베이스 진입점(아주 얇은 골격)
- `src/260503_ver01/`: 이전 구현 묶음(팀/라우팅/GUI/지식저장소 등)

### 포함하지 않은 것(의도적)
- `connect-ai-2.47/` 및 그 내부 `node_modules` 등 대용량/빌드 산출물

### 주의
- `src/260503_ver01/agent_engine.py`는 `google-genai`(Gemini) API 키 기반 코드가 포함되어 있습니다.
  - 현재 `ai_10인`의 목표(로컬 Ollama, API 키 없이 운영)와는 다르므로 **참고/이관용**으로만 사용하세요.

### 다음 작업(추천)
- `ai_10인` 쪽에 “직원(에이전트) 상태 모델/이벤트 훅”을 강화할 때,
  `src/260503_ver01/agent_engine.py`의 **병렬 스태프 처리/상태 콜백(on_agent_start/on_agent_done)** 아이디어를 이식하면 좋습니다.

