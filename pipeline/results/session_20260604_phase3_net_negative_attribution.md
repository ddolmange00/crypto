# Session 결과 — Phase 3 net-negative 원인 분석 (2026-06-04)

- Date: 2026-06-04 KST
- Mode: read-only 분석 (코드/데이터/.env 무변경). Codex quant 독립검증(xhigh) 1회.
- Goal: headline net-R −0.28 / PF 0.48 / win 26%(n=157)의 손실 근본 원인 분해.

## 도구 / SSOT

- `engine/learn/review/position_reconstructor.reconstruct_positions(trades)` (net-R SSOT, `r_multiple`=gross, `r_multiple_net`=gross−fee; **funding 미포함**, slippage 는 fill가 반영분만).
- `scripts/cohort_performance_report.py --by style_basis` (cohort SSOT).
- `scripts/paired_trade_status.py --json` (headline). 데이터 `data/trade_log.json` (374 rows, 161 clean closed).

## 핵심 발견 (Codex 검증 반영)

### 1. headline −0.28 은 레거시(trade_style=None) cohort 가 지배 — ✅ 방어가능
| Cohort | n | netR_sum | netR/trade | win% | grossR/trade | feeDrag |
|---|---|---|---|---|---|---|
| LEGACY (opener trade_style=None, 구) | 98 | **−45.21** | −0.461 | 20% | −0.032 | +0.43 |
| RECENT (tagged scalp/swing, 06-01+) | 63 | +0.19 | +0.003 | 35% | +0.099 | +0.096 |
| └ scalp | 41 | −3.66 | −0.089 | 37% | +0.014 | +0.104 |
| └ swing | 22 | +3.85 | +0.175 | 32% | +0.257 | +0.082 |

- `?/none` cohort(trade_style·sl_basis 둘 다 None) 단독 sumR −39.10 (95%CI [-0.87,-0.39] 유의).
- opener 기준 첫 tagged open_ts = 2026-06-01T19:42 KST. trade_style=None ≈ **구(older) cohort**
  (정확히는 "미계측 배포 이전"보다 "trade_style 미부여 구 트레이드" — repair-tagged close row 가 더 전부터 존재).

### 2. RECENT regime — net breakeven / gross 양수, 단 edge 주장 불가 — ⚠️ 묘사만
- tagged net mean +0.003, **95%CI [−0.15,+0.15] → 0 과 구별 불가.** "breakeven 묘사"는 OK, promotion/edge 근거 아님.
- fee drag 가 레거시 +0.43 → 최근 +0.096 로 **1/4 감소**(fewer-but-better + fee_edge gate 효과 정황).

### 3. swing > scalp — ⚠️ 방어 불가 (방향성 가설)
- swing n22 mean +0.175 (CI [−0.15,+0.50]), scalp n41 mean −0.089 (CI [−0.24,+0.06]). 소표본·CI 0 포함.
  → 적용 근거 아님. forward/shadow cohort 누적 후 판정.

### 4. scalp 손실 기전 — R 분모 극소 → fee 폭발
- 예(레거시 SOL): entry 85.9204 / SL 85.91 → risk ≈ 0.01 → fee 가 R 의 큰 비율. tiny-R-denominator 진입이 fee drag 를 R 단위로 증폭. (scalp gross +0.014 인데 fee drag 0.104 로 net −0.089.)

### 5. ⛔ SSOT 오염 — S1 accepted (실재, 학습/사이징 영향)
- `self_evolution`: reconstruct→window→fill_artifact_guard→clean_stats_by_cell, **trade_style 필터 없음 + 기본 window OFF** → 레거시 섭취 (`self_evolution.py:192/565/622`).
- **Kelly R-history**: `trade_logger._r_history_from_positions` 가 **gross `r_multiple` 를 date/style 필터 없이** 사용 (`trade_logger.py:496/525`) → 레거시 손실 + fee drag 은닉(gross) 둘 다로 active 사이징 왜곡. **현 `.env CRYPTO_KELLY_ENABLED=1`.**
- learned weapon weight 적용은 `.env` OFF + weights neutral → **live 무영향**(rejected as live impact).

## Codex quant 검증 (thread 019e91b2, xhigh)

- A(legacy dominates): split 재현 — S2 accepted, 단 cutover 인과 framing 은 과도 → "구 cohort" 로 정정.
- B(fee drag): r_multiple=gross / r_multiple_net=gross−fee 확인 — funding 미포함. partially accepted.
- C(swing>scalp): 소표본 CI 0 포함 — uncertain/정책적용 reject.
- D(SSOT 오염): **S1 accepted** (self_evo·Kelly 둘 다 필터 없음; Kelly 는 gross 라 더 나쁨). live weapon weight 는 rejected.
- E(bias): open position·over/under-close 10·fill-artifact 4(swing) 제외 → recent +0.003 에 caveat.

## 결론 (방어 수위 명시)

1. headline −0.28 = **레거시 지배** (방어가능).
2. 최근 regime ≈ **net breakeven / gross 양수** (묘사만, edge 아님).
3. swing>scalp = **가설** (미검증).
4. **SSOT 오염 실재** — Kelly(active)·self_evolution 이 레거시/gross 섭취.

## 다음 행동 후보 (Codex 우선순위)

1. **(IMP) Kelly R-history → windowed + net-R 정렬** — active 사이징 경로, 영향 최대. position_sizing(codex_required).
2. **(IMP) metric SSOT 분리** — all-time / post-instrumentation / guarded 3뷰 (단일 headline 의사결정 금지). 3-N / IMP-211 인접.
3. ~~**(IMP) scalp tiny-R-denominator / fee-drag 게이트**~~ → **기각 (2026-06-04, 이미 해소).** stop_floor(IMP-221 default ON, CRYPTO_STOP_FLOOR_PCT=0.0035=0.35%=왕복수수료 4배) + fee_edge_gate(IMP-220 default ON)가 tiny-R 진입을 이미 구조적 차단. 검증: 최근(계측) scalp stop 거리 min 0.324%/median 1.054%, stop<0.20% = **0건**(레거시 SOL 0.012% 예시는 계측 이전). 잔여 scalp fee drag(net −0.089/gross +0.014)는 floored stop 의 정상 수수료 + 얇은 signal 엣지이지 게이트 병리 아님 → 신규 게이트=기존 중복. 잔여 개선 레버는 maker 수수료/RR 튜닝/signal 품질(별 트랙).
4. swing 우대 = **보류** (forward shadow 누적 후).

## Phase 영향

- Phase 3 promotion DEFERRED 유지 — 본 분석은 "왜 net-negative 인가"를 규명(레거시 오염 + 최근 breakeven).
  promotion 은 여전히 인과 증거(p4_counterfactual forward) 필요.
- Phase 6 self-evolution: SSOT 오염(레거시 섭취)이 활성화 전 해소 대상으로 추가됨.
