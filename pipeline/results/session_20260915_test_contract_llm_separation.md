# 2026-09-15 관리 계약 테스트 교정 · LLM 역할 분리

## 목표

- 대표님 지시: “개명 커밋 여파”인 관리 정책 테스트 세 계열을 판정·교정하고 커밋한다.
- 대표님 지시: 대시보드 수치·근거·매매 복기는 코드로 정확히 조립하고, LLM은 필요한 원문 해석을 대표님이 요청할 때만 사용한다.

## 원인과 판정

- `ddef4acd` 이후 생산 계약은 `PARTIAL_EXIT` 축소 지시와 현재 관리 헌장 명칭을 의도대로 강제했지만, 테스트 픽스처와 기대값 일부가 구 명칭·구 액션을 계속 사용했다. 생산 코드가 맞고 테스트가 낡은 것으로 판정했다.
- Desk의 일반 GET 응답이 `_capture_desk_response`를 거쳐 전체 payload를 LLM 원장에 append/re-read했고, 페이지 로드·상시 스케줄러가 Ollama 브리핑·복기·관리 섀도우를 자동 실행했다. 관찰 응답처럼 시각 필드가 계속 바뀌는 큰 payload는 dedup되지 않아 응답 지연과 원장 팽창을 만들었다.

## 변경

- 관리 정책 테스트 3계열과 같은 개명 여파 픽스처를 현재 생산 계약에 맞췄다. 코드 변경 없이 `39731623`으로 별도 커밋했다.
- 일반 GET의 LLM 증거 저장, 페이지 로드 Ollama 상태 조회, 구 LLM 브리핑·청산 복기·관리 섀도우 소비, 자동 `llm-scheduler` lane을 제거했다.
- 외부 제어면에 남을 수 있는 구 `llm-scheduler` 호출은 환경·DB·Ollama를 건드리지 않는 성공 no-op으로 격리했다.
- 방향 설명은 저장된 관찰 core의 엔진 verdict·그룹·모순·결측·무효화 코드를 결정론적으로 한국어 매칭한다. 별도 축 수집이나 모델 호출을 하지 않는다.
- 청산 회고는 기존 `exit_reviews`의 `markout_peak_r`, `markout_peak_offset_seconds`, `markout_span_seconds`, verdict/regret를 그대로 표시한다.
- LLM 경로는 `POST /api/llm/interpret-content`로 한정했다. 사용자가 선택한 뉴스·공개발언의 `kind + source_key`만 서버 현재 수집본에서 재확인한 뒤 별도 `ollama_content_interpretation.sqlite3`에 보존한다. 동시 요청·오프라인·저장 실패는 증거를 남기기 전에 명시 거절한다.
- 자연어 전략 초안→검증 번들 생성은 기존의 별도 명시 버튼 경로로 남겼다. 숫자 직접 변주는 계속 LLM을 거치지 않는다.

## 독립 검수

- Claude Opus `code-reviewer` 읽기 전용 검수: S0 0, S1 0, S2 2, S3 3.
- S2 선택 행/서버 재조회 불일치, S2 실행 중 두 번째 요청의 미처리 pending, S3 저장 실패 오표기, S3 미사용 JS 중복 함수, S3 소비자 없는 GET 상태 probe를 모두 채택·반영했다.
- 추가 직접 검수에서 Ollama 오프라인 시 pending만 남는 경로를 발견해 모델 상태 확인을 저장보다 앞으로 옮겼다.

## 검증

- 관리 계약 대상: 최초 `6 failed, 260 passed`; 교정 재검증 `8 passed in 21.53s`.
- LLM 분리 대상 전체 1차: `11 failed, 394 passed, 17 errors in 235.42s`; 낡은 공통 픽스처·기대값 교정 후 실패 재검증 `24 passed, 2 failed`, 이어 `2 passed`.
- 독립 검수 반영 후 핵심 경로: `15 passed in 9.87s`.
- Python 문법: 변경 Python 6개 `py_compile` 통과.
- JavaScript 문법: 변경 모듈 3개와 `shell.html` inline script 통과.
- `prompt_drift_audit.py`: PASS.
- `safety_invariant_check.py`: `0 errors, 3 warnings`; 경고 3건은 이번 diff에 없는 기존 공개 시세 URL 문자열이다.
- 전체 `tests/auto_trade` 회귀는 커밋 후 최종 검수 단계에서 1회 실행한다.

## 남은 경계

- 봇·Desk·Ollama를 시작·정지·재기동하지 않았다. 따라서 실행 중 Desk에는 다음 승인 재기동 전까지 새 코드가 발효되지 않는다.
- 기존 대용량 `ollama_desk_brief.sqlite3`는 보호 원장을 임의 삭제하지 않는 규칙에 따라 삭제·수정하지 않았다. 새 일반 GET은 이 원장을 읽거나 쓰지 않는다.
