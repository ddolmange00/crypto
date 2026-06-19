# P4 구조 오염 스윕 + IMP-311 (under-close 격리)

## Scope

인계 "P4 아키텍처 오염 스윕(마지막 검수 영역)" 진행. GPT 구조감사(xhigh, read-only) — 학습/데이터 파이프라인 SSOT·실행계약 스코프. 최고 severity 발견을 실증·수정(IMP-311)하고 나머지를 triage backlog(IMP-312)로 등재.

## P4 구조감사 핵심 Verdict (GPT xhigh)

> **core 학습경로(reconstruct_positions → clean_stats → derive_weapon_deltas)는 SSOT 가 섰으나, 주변 소비자(data_rollup·llm analytics·trade_reviewer·daily_review)가 아직 old row-level close 계약을 병행한다. → "학습 적용은 안전하게 freeze 돼 있으나, unfreeze 가능한 데이터 계약 상태는 아직 아니다."**

**의미**: IMP-307 unfreeze 게이트 = N≥50 **+ 소비자 SSOT 정합** (둘 다 필요). N≥50 만으론 부족.

## Triage (10건, GPT 맹신 금지 — 실코드 대조)

- ✅ **#1 (S0→해소)**: under-close 포지션이 clean 통과 → net_r 희석 → **IMP-311 로 수정 완료** (아래).
- 🔴 **accepted 잔여 (IMP-312 backlog)**:
  - #2 (S1) `llm_tp_sl_outcome_analytics`/`llm_entry_param_analytics` 가 CleanPosition 아닌 per-closer window 사용 → 동일 entry 다중 attribution sample.
  - #3 (S1) `data_rollup` row-level pnl 집계 + 날짜컷 → cross-day/partial 시 position SSOT 와 불일치.
  - #4 (S1) `llm_trade_reviewer` partial_close 포함 + entry_id dedup → partial 먼저 리뷰되면 final outcome 누락.
  - #5 (S1) fee/slippage 정의 분산(fee_edge_gate / entry_distance_floor / breakeven_r / paper_broker) — 단일 cost SSOT 부재 (= IMP-309 기지 S2 재확인).
  - #6 (S1) runtime `engine_name` ↔ `engine_profile` registry 누락(MTFConfluenceSwing·일부 Tier1 → DEFAULT profile) → **attribution 오염**.
  - #7 (S2) under-close **write-side producer** 원인(trade_logger 단독 아님 — execution/state/restart/legacy 경로).
  - #8 (S2) quarantine 관측성 부족(reason/engine/symbol 별 rate 없음) — unfreeze 판단 리스크.
  - #9 (S2) bps 공식 3중복 → neutral helper(`engine/execute/execution/price_metrics.py`) 추출 (IMP-310 인지).
  - #10 (S2) execution↔review 양방향 import 경계오염.

## IMP-311 — under-close 격리 (완료)

- **Change**: `engine/learn/review/position_reconstructor.py` — `_UNDERCLOSE_TOL=0.99` + over-close 대칭 quarantine 브랜치(`closed_qty < oqty*0.99 - _QTY_TOL` → `under_close_qty_mismatch`).
- **근거(실데이터)**: 145 clean 중 9건 under-close(50/66.7/75%). numerator `net`=closed leg / denominator `risk×oqty`=전체 → net_r ~closed/oqty 배 희석 = 학습 신호 오염(현재 freeze 로 잠재).
- **영향**: clean 145→137, win_rate 23.1→24.8 / avg_net_r −0.35→−0.34 / PF 0.295→0.337.
- **Verification**: 신규 2테스트(격리 / 99.5% keep 경계) + 전체 회귀 **rc=0**.
- **Codex + Quant 적대검증 (learning_loop 필수 게이트)**: bug(branch 순서·tolerance 방향·경계) + quant(selection-bias 기각 — 희석 net_r=untrustworthy → 격리가 keep/재계산보다 안전; smaller cohort 소비자 empty-가드 안전) → **채택 S0/S1=0, complete 판정**.

## Next (defer — IMP-312 backlog)

unfreeze 직결 우선순위: **#6 engine_profile parity**(attribution) → **#2/#3/#4 소비자 SSOT 강제**(reconstruct_positions 단일 소비) → **#8 quarantine 관측성**. 각 항목 IMP 승격 시 learning_loop=Codex+Quant. #5 fee SSOT·#9 bps helper·#10 layering 은 cleanup 트랙.

## Rollback

- IMP-311: under-close 브랜치 제거(`position_reconstructor.py`).
- P4 감사: read-only — 상태 변경 0.
