# 세션 결과 — 결정-피드백 작업기억 배선 (LLMReviewRequest.history)

- 일자: 2026-06-08 01:34 KST
- 범위: AI Native 포지션관리 LLM 의 `history` 슬롯 배선 (read-side → orchestrator 소비부)
- 분류: learning_loop (경험체인 response_log → LLM 지각). codex_delegation §6 적용.

## 1. 무엇을 했나

직전 세션에서 작성·테스트만 끝나 있던 read-side 헬퍼 `load_recent_responses`
(engine/learn/review/response_log.py) 를 실제 소비부에 배선. 그동안 `_build_review_request`
(engine/learn/ai_native/orchestrator.py) 의 `history=[]` 가 하드코딩이라 LLM 이 직전 대응을
전혀 못 보던 슬롯을 채움.

### 변경 파일 (194 insertions)
- `engine/learn/ai_native/orchestrator.py` (+43): import + `_history_limit()` 헬퍼
  (env `CRYPTO_AINC_HISTORY_LIMIT`, default 3, 0=롤백) + `_HISTORY_DROP_KEYS` +
  `_build_review_request` 내 history 배선(projection 포함).
- `engine/learn/review/response_log.py` (+60): read-side 헬퍼(직전 세션 작성분) + **S2-1 fail-soft 경화**
  (`except OSError` → `(OSError, UnicodeDecodeError)`; 후자는 ValueError 계열이라 미포착이었음).
- tests: orchestrator history 배선 2건 + utf8 fail-soft 1건 추가.

### 설계 결정
- **projection**: 각 response_log dict 에서 None 값 + plumbing/조인키
  (`symbol`/`pair_id`/`decision_id`/`details`) 드롭 → 작은 ollama 프롬프트에 결정-관련 필드만.
- **rollback**: `CRYPTO_AINC_HISTORY_LIMIT=0` → 헬퍼 `limit<=0` 즉시 `[]` → `history=[]`
  byte-identical 기존 동작. single change = rollback plan 충족.
- **default ON (limit=3)**: history 슬롯은 schema 주석("직전 LLMReviewResponse N건")·
  context_builder("RECENT DECISION HISTORY")·ActionResult docstring 이 이미 소비 설계된
  **미완 배선의 완성**(speculative feature 아님). 안전바운드는 sanitize_response 가
  서버측 강제 → LLM 입력 enrichment 가 안전불변식 약화 안 함.

## 2. 정합성 검증 (배선 전 0-A/0-D)
- **계약**: context_builder `_serialize_dataclass(dict)` → `_serialize_value` → dict 재귀
  직렬화(context_builder.py:86-87). dict 반환이 YAML 정상 렌더 → 프롬프트 안 깨짐.
- **lookahead-clean**: `_build_review_request`(506) → `dual_review`(517) → `apply_proposal`
  →`execute`(548) → 기록은 실행 후. build 시점엔 직전 액션만 = 현재 결정 미혼입.
- **path 정합**: read/write 둘 다 `response_log._PATH` 동일 상수(divergence 0).
- **compact 안전**: history 는 full 프롬프트만 렌더(IMP-370 compact 는 미렌더) → 포화완화 시 자동 제외.

## 3. Codex 적대검증 (gpt-5.5 xhigh, read-only) — learning_loop 필수
**S0/S1 없음 → 완료 차단 아님.** 6축(lookahead/contract/fail-soft/rollback/projection/path) 검증.

### Findings
- **S2-1 accepted (수정완료)**: `load_recent_responses` 가 `except OSError` 만 → 비-UTF8 손상
  jsonl 의 `UnicodeDecodeError`(=ValueError) 미포착. fail-soft 계약 위반. → except 확장 + 테스트.
- **S2-2 accepted (defer)**: context_builder `_scalar`(54-64) 가 내부 quote/backslash/newline
  미escape → 손상/변조된 response_log 의 retained 문자열이 prompt-injection/YAML break 가능.
  **단 (a) 공유 렌더러의 기존 속성**(내 변경이 surface 한계확장만) (b) 로컬 파일 변조 전제
  (c) sanitize_response 가 최종 실행 차단 → perception poisoning 한정. _scalar 경화는 모든
  프롬프트 필드 영향 = 별도 변경(자체 회귀)으로 분리. → **follow-up.**
- **S2-3 accepted (defer, 권고)**: LLM 액션이 `ai_native_actions.jsonl` 로만 journal 되고
  `response_log` 엔 미기록 → history 가 **정적 관리액션만**(BE-R/TP/트레일) 보이고 **LLM 자신의
  직전 결정은 못 봄**. 즉 피드백 루프 절반만 닫힘. response_log 자체 docstring 은 "LLM 액션 기록"을
  의도했었음. **consumer-safe 확인됨**: p4_counterfactual 은 response_log 를 `source=="static"`
  으로 필터(line 297) + LLM 은 별도 journal 에서 읽음 → response_log 에 `source="llm"` 추가해도
  static 집계 double-count 0. → 아래 §4 권고.
- **S3-1 accepted (defer)**: compact 분기도 `history_yaml` 을 먼저 계산 후 미사용(미세 낭비).

## 4. 다음 단계 (권고)
1. **S2-3 — 루프 완전봉합 (learning_loop write 변경)**: action_executor `_journal` 경로에서
   LLM 액션을 `record_response(source="llm", ...)` 로 response_log 에도 기록.
   필요 작업: ①`side` 를 execute()→_journal 스레딩 ②게이팅(executed && action!=HOLD 권고,
   HOLD/blocked 스팸 회피) ③LLM `reasoning` 을 history 에 보이려면 droplist/record_response
   스키마 조정(현재 reasoning 이 갈 `details` 는 드롭됨) ④p4 호환 old_sl/new_sl 매핑(_dispatch
   읽고 미러). consumer-safe 확정. → 독립 codex+quant 검증 필요.
2. **증거 품질 fix (engine_profile generic 59% 축소)** — conviction 변별≈0 의 상류 근본.
   별도 스코핑.

## 5. 회귀
- `python3 -m pytest tests/ -q` → **4190 passed** (기준선 4187 + 신규 3), 실패 0.
- ON(limit=3)/OFF(limit=0) 양쪽 테스트 통과.

## 6. S2-3 루프 완전봉합 — 완료 (같은 세션 추가작업, 주인님 "둘 다 순차" 지시)
LLM 액션을 response_log 에도 기록해 history 에 "LLM 자신의 직전 결정" 노출 → 피드백 루프 봉합.
- `engine/learn/ai_native/action_executor.py`: `_llm_response_log_enabled()`(env
  `CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED`, default ON, 0=롤백) + `_record_response_log` 메서드 +
  execute() 실행경로 `if result.executed and action!="HOLD"` 게이트 호출. side 도출(_capture_link_keys
  미러), reasoning[:200] 단일행 정규화, link keys.
- `engine/learn/review/response_log.py`: `record_response` 에 `reasoning` kwarg 추가(빈값=None→정적
  레코드 null-drop).
- tests: action_executor 6건(기록/HOLD제외/blocked제외/flag OFF/fail-soft raise/reasoning 정규화).
- **Codex xhigh 2라운드(codex-reply)**: double-count OK(p4 source 분리집계), lookahead OK,
  gate OK, reasoning additive-safe OK, side 도출 OK. **S2-E fail-soft BUG accepted→수정완료**
  (기록 raise 가 execute() 후 전파되면 apply_proposal 이 실패로 오인 → position_monitor 패턴
  미러로 try/except 감쌈). **S0/S1 없음.**
- 회귀: **4196 passed** (기준선 4187 + 신규 9), 실패 0.

### 잔여 defer (추적)
- **S2-2 (defer)**: context_builder `_scalar`(54-64) 공유 렌더러가 quote/backslash escape 미흡.
  reasoning newline 은 기록시점 처리했으나 임베드 `"` 등 미처리. 공유 렌더러 경화 = 전 프롬프트
  필드 영향 → 별도 변경(자체 회귀).
- **S3-1 (defer)**: compact 분기도 `history_yaml` 계산 후 미사용(미세).

## 7. 다음 (둘 다 순차 — 2번째)
- **증거 품질 fix (engine_profile generic 59% 축소)** — conviction 변별≈0 상류 근본. 별도 스코핑.

## 잔여 S0/S1: 없음.
