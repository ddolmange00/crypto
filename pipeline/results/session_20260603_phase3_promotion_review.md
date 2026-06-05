# 2026-06-03 Phase 3 promotion 준비도 리뷰 (read-only)

## 목적

"기존에 하려던 작업"(Active Phase 3 — LLM dynamic position manager · Immediate next task = AI Native action evidence collection) 재개. 주인님 봇 재시작으로 "post-patch restart + open position" blocker 해소됨. 재시작 후 실제 상태를 검증하고 promotion 가능 여부를 판정.

## 핵심 결론

**Phase 3 promotion 보류(defer)가 데이터로 확정됨.** 증거 COUNT floor 는 도달했으나 outcome-quality gate 가 현재 도구로 충족 불가. Codex+Quant(xhigh) 독립 검증 수렴 — 코드 변경 없음.

## 검증된 런타임 상태 (재시작 후)

- `bash scripts/restart_bot.sh --status`: 봇 1개 가동 PID=12492 (binance_virtual)
- `python3 scripts/crypto_ledger_audit.py --json`: total_trades 327, open_positions 1(BNBUSDT), orphan/stale/duplicate/mode/size 이슈 전부 0/null
- `python3 scripts/ai_native_shadow_readiness.py --json`:
  - `active_mode=binance_virtual_applied`, `active_evidence_count=305`, `active_evidence_remaining=0`
  - `testnet_applied_regime_metadata_floor_met=True`, `evidence_floor_met=True`, `controls_ready=True`
  - `config_ready=False` → **blocker 아님**: `paper_shadow_config_ready = controls_ready and dry_run_enabled` 인데 binance_virtual_applied(dry_run=false) 라 paper-shadow 전용 플래그만 False (readiness:191,320)
  - `next_action=review_binance_virtual_applied_evidence_for_phase_3_promotion`

→ stale 보드의 "19/30, 11 remaining" 은 옛 수치. 실제 COUNT floor 는 충족(305).

## 발견 1 — promotion 리뷰 지표 오염 (gross + per-action)

`scripts/llm_tp_sl_outcome_analytics.py` 출력 `TIGHTEN_SL avg_r_multiple +0.18` 은 promotion 근거로 쓸 수 없음:
- `_compute_r_multiple`(llm_tp_sl_outcome_analytics.py:246)이 `closer.r_multiple`(gross, 수수료 미반영) 또는 gross fallback `(exit-entry)/risk` 사용
- `analyze_actions`(:375) per-ACTION loop — 한 포지션의 N개 TIGHTEN_SL 이 N번 카운트
- = IMP-312 #2("per-closer window 다중 attribution") + IMP-313 에서 자가정정한 gross trap 과 동일 class

## 발견 2 — 신뢰 가능한 per-position net-R 재집계 (SSOT)

`reconstruct_positions` → `CleanPosition.r_multiple_net`(net, partial 병합, fee 반영) 로 액션을 opener 에 매칭(build_trade_windows + match_action) 후 포지션당 1회 집계:

| cohort | n | WR | mean net-R | 95%CI |
|---|---|---|---|---|
| with_TIGHTEN_SL | 90 | 32% | −0.156 | [−0.261, −0.051] |
| no_TIGHTEN_SL | 49 | 12% | −0.678 | [−0.975, −0.380] |

(executed-only 변형도 거의 동일: with n=85 −0.157 / no n=54 −0.628.) 관리된 포지션이 **덜 잃지만**, **둘 다 net 음수**.

## 발견 3 — 차이는 selection/survivorship bias (인과 아님)

`early_sl_guard`(180s 또는 0.5R 전 tighten 차단, stop_tighten_guard.py:29,77 · action_executor.py:315) 때문에 즉시 역행해 빨리 죽은 포지션은 tighten 을 못 받고 `no_TIGHTEN_SL`(−0.678)에 쌓임. 살아남아 관리된 포지션이 나은 건 **생존편향**. 역방향 confound(LLM 이 더 위험한 상황에서 TIGHTEN 제안)도 존재. → "managed loses less" 까지만 사실, "TIGHTEN_SL 이 개선했다"는 인과 결론 불가.

## 발견 4 — 프로젝트 자체 도구가 이미 동일 결론

`scripts/p4_counterfactual_analytics.py` (정교한 net-R/strategy-R 반사실: actual vs original SL/TP2 hold, clean/censored 분리)는 docstring 에 이미 명시:
- "clean subset 평균은 selection-biased → **P8 정책 입력 금지**"
- "LLM 액션(ai_native_actions.jsonl)은 **pair_id 미배선 → clean-join 제외(후속)**"

→ 엄밀 반사실 도구가 아직 LLM 액션에 귀속 불가(linkage 부재). 내 발견 1~3 과 정합.

## Codex+Quant 적대검증 (xhigh, thread 019e8969)

A(gross+per-action 오염) accepted / B(SSOT net-R per-position 타당, executed≈attempted) accepted / C(selection·survivorship + 역방향 confound) accepted / D(readiness 는 count gate 지 quality gate 아님 — readiness:114,205,287) accepted / E(최소 방어가능 분석 순위) accepted. **Bottom line: defer promotion.** S0/S1 없음(read-only 분석).

## 판정 / Phase 영향

- **Phase 3 promotion = DEFER.** 코드/.env/주문/리스크/학습 무변경.
- Immediate next task 재정의: "증거 COUNT 수집"은 충족 → 다음은 **outcome-quality 귀속 인프라**.
- **진짜 blocker (다음 작업 후보, 별도 IMP)**:
  1. LLM 액션 저널에 pair_id/decision_id explicit linkage 배선 → p4 반사실이 액션별 value-add 귀속 가능 (learning-loop 인접 → Codex+Quant 필수)
  2. eligible-at-decision event study (tighten 가능했던 포지션끼리 비교) — selection 완화
  3. prospective shadow-holdout/A-B (eligible TIGHTEN 일부 no-op control) — 가장 강한 인과 근거, 신규 수집 설계
- Net-R metric SSOT(Phase 3-N)와 IMP-312 #2 가 이 작업의 선결.

## 사용 명령 (재현)

```bash
bash scripts/restart_bot.sh --status
python3 scripts/crypto_ledger_audit.py --json
python3 scripts/ai_native_shadow_readiness.py --json
python3 scripts/llm_tp_sl_outcome_analytics.py --json     # 오염된 공식 지표(참고)
python3 scripts/cohort_performance_report.py              # IMP-314 SSOT net-R (신뢰)
```
