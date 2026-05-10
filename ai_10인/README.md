# ai_10인 (Ollama Local Ops)

로컬 PC에서 돌아가는 멀티 비서 자동화 프로젝트입니다.
핵심 목표는 "생성 작업은 ai_10인이 처리하고, 의심/리스크 건은 검토 비서가 분리 처리"입니다.

## 이 구조가 하는 일
- 일반 작업 큐(`tasks/inbox.json`)를 처리해 결과물 생성
- 검토 큐(`tasks/review_inbox.json`)를 처리해 위험 요소 진단
- 로그/결과를 파일로 남겨 재현성과 운영 가시성 확보
- API 키 없이 Ollama 로컬 모델로 동작

## AI/모델 구성 (API 불필요)
- 추론 엔진: `Ollama`
- 모델 예시:
  - 리서치: `qwen2.5:3b`
  - 작성/검토: `qwen2.5:7b`
- 호출 경로: `http://127.0.0.1:11434`
- 외부 API 키(OpenAI/Gemini 등) 없이 실행 가능

주의:
- "API 비용 0원"이지만 완전 무비용은 아님 (전기/PC 점유/운영 시간)
- PC 꺼지면 중단되므로 장시간 운영 시 자동 재시작 체계 필요

## 폴더 구조
- `config/settings.json`: 모델/재시도/경로/주기 설정
- `agents/researcher.md`: 리서치 프롬프트
- `agents/writer.md`: 작성 프롬프트
- `agents/reviewer.md`: 리스크 검토 프롬프트
- `tasks/inbox.json`: 생성 작업 큐
- `tasks/review_inbox.json`: 검토 작업 큐
- `scripts/run_pipeline.py`: 리서치 -> 작성
- `scripts/run_review.py`: 리스크 검토
- `scripts/run_cycle.py`: 생성 + 검토 통합 루프
- `scripts/watchdog.py`: 기존 생성 루프
- `logs/outputs/`: 생성 결과
- `logs/reviews/`: 검토 결과
- `logs/runtime.log`: 운영 로그

## 단계별 운영 순서 (요청한 루프)
1. 생성 단계 구현/수정
2. `python scripts/run_pipeline.py` 실행 검증
3. 결과 확인 후 검토 단계 구현/수정
4. `python scripts/run_review.py` 실행 검증
5. 통합 루프 `python scripts/run_cycle.py`로 장시간 운영
6. 각 단계 완료 시 로그/출력 검토 후 다음 단계 진행

## 빠른 시작
1. Ollama 실행
   - `ollama serve`
2. 모델 확인
   - `ollama list`
3. 생성 작업 넣기
   - `tasks/inbox.json`에 `status: "pending"` 항목 추가
4. 검토 작업 넣기
   - `tasks/review_inbox.json`에 `status: "pending"` 항목 추가
5. 단계별 실행
   - 생성: `python scripts/run_pipeline.py`
   - 검토: `python scripts/run_review.py`
   - 통합: `python scripts/run_cycle.py`

## GitHub 백업
```powershell
git add .
git commit -m "update ai_10인 local ops workflow"
git push origin main
```
