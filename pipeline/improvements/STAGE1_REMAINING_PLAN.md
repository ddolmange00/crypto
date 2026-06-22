# Stage 1 잔여 살붙이기 — 순차 루프 계획 (2026-06-22)

> 대표님 지시: "루프로 돌면서 계속 순차적으로 진행 — 어차피 전부 해야 함. 앞에서 기반 다지면서
> 뒤에서 꼬이지 않을 순서로 제대로 정확하게." → Stage 1(이론적 완성) 잔여를 **의존성 순서**로 1슬라이스씩.
> 권위 SSOT = `PHASE_STATUS.md`(5컴포넌트 spine). 본 문서 = 이 루프의 *실행 순서 트래커*. 상세 설계/자료조사
> 누적 = 각 `flow/<layer>/<pkg>.md`(새 파일 남발 금지). 완료 시 PHASE_STATUS spine 갱신.

## 순서 근거 (foundation-first, 뒤가 안 꼬이게)
데이터 흐름 `Observe(①✅③) → Scenario(④) → Manage(⑤) → Learn`. 상류가 하류를 먹이므로 상류부터:
③(SR zone) → ④(scenario 가 zone 소비) → ⑤(manage 가 scenario_type 라우팅). 위생(W5/W6)은 기능 의존
대상 아님 → 비충돌 시점에. **W6(거대함수 분할)은 executor 터치 = kelly 병렬세션 충돌 회피로 맨 뒤.**

## 각 슬라이스 절차 (PHASE_STATUS 작업방식 준수)
자료조사(검색스택 최대동원→실코드 0-A 대조, flow/ 누적) → 구현계획(flow/) → 구현(갈아엎기) →
검수(Codex 영역매칭 슬래시 또는 /deep-review +역할에이전트 ≥2 적대렌즈, S0만 즉시차단) → 보완 → 재검수.
완료 = pytest EXIT=0 + 커밋 + flow/·PHASE_STATUS 갱신 + slice-tree 브리핑.

## 슬라이스 순서 (체크박스)
- ⬜ **R1 — ③ 지지저항 직교 family** (`observe/analysis` zone_score/sr_levels). 직교 zone-strength family
  추가(orderbook-wall·shrunk corr 등 기존 family 와 독립). 가중치 IC 보정·등급 AUC = Stage 2(봇 ON).
  SSOT=`SR_OBSERVE_REDESIGN.md`, flow=`flow/observe/analysis.md`.
- ⬜ **R2 — ④ STEP4 6-named-scenario 종결** (`decide/scenario`). 상태머신이 "MR retest 와 동일=불필요"
  인지 재평가 → 필요시 빌드 / 불필요 확정 시 근거 문서화. SSOT=`STEP4_NAMED_SCENARIOS_DESIGN.md`.
- ⬜ **R3 — ⑤ carry observe P2 (종가 사이드카)** (`manage/monitor`, record-only observe-safe).
- ⬜ **R4 — ⑤ carry observe P3 (CVD)** (`manage/monitor`, record-only).
- ⬜ **R5 — ⑤ carry observe P4 (좌표)** (`manage/monitor`, record-only).
- ⬜ **R6 — W5 monitor 네이밍 정리** (`engine/manage/monitor` 유령 vs 실 monitor 통합/네이밍). 저위험 위생.
- ⬜ **R7 — W6 거대함수 분할** (`_run_scan_once_impl`·`check_and_act`·`_execute_signal_locked` 단계경계
  분할, 행동보존). ⚠️ executor = kelly 병렬세션 종료 확인 後 착수(충돌 회피).
- ⬜ **R8 — multi_tf shadow base_sig style 일관성** (style-sep §7 S3, shadow ledger-only 저우선).

## GATED (루프 제외 — 도달 시 대표님 통보·승인 대기)
- ⛔ **⑤ S4/S5 실청산 enforce** — 실제 청산 액션(order-path). 대표님+Codex 승인 게이트.
- ⛔ **W3 entry_params 부활 여부** — LLM 조정 enqueue 前 적용 vs zone-scenario SL/TP 은퇴 = 설계결정.

## 진행 로그
- 2026-06-22: 계획 수립. style-separation 캠페인 완료(S1~S5, kelly 는 병렬세션). 다음 = R1.
