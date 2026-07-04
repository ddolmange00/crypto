# Session 2026-07-03 09:30 — 진입 0건 진단: scalp squeeze / fee-drag (전략층 무관)

> 계기: 대표님 "엔진·전략 융합되면서 진입 단 0건 발생하는 것 같은데 체크해보자".
> 방법: 라이브 봇 로그 + funnel + safe-probe(공개 GET read-only). 추측 금지(0-A/0-D), 로그·재현 기반.

## [증상]
- 라이브 봇(bot.py, PID 8971, 09:13 KST 재시작) 가동 중이나 **진입 0건**.
- `data/state/scenario_queue.json` = `[]`(빈 큐). `scenario_transitions.jsonl` 09:14 KST 이후 정지.
- entry_decisions.jsonl 은 09:26 까지 살아있음(build_entry_decision 정상) — 신호는 나오는데 진입 안 됨.

## [근본 원인] enqueue 최상류 `no_target_zone`(squeeze) + `rr_poor` — **시장·style 문제, 전략층 무관**
- funnel_events.jsonl 분석: enqueue PASS 가 **2026-07-02 18Z(UTC)=07-03 03시(KST)부터 1000+/h → 1~4/h 폭락**,
  `no_target_zone`/`rr_poor`/`min_sl_distance`/`room_insufficient` 급증.
- **safe-probe 재현**(BNB/ETH/BTC, `scratchpad/probe_zone.py`·`probe_swing.py`): style별 zone_gap

  | style (sr_tfs) | zone_gap | 판정 |
  |---|---|---|
  | scalp (1m/5m/15m) | 0.048~0.067% | `no_target_zone` (squeeze — gap < fee_floor 0.16%) |
  | day (15m/1h) | 0.195~0.318% | `rr_poor` |
  | swing (4h/1d/1w) | 0.47~0.56% | 대부분 `rr_poor`, **BNB swing short 만 통과([])** |

- `_squeeze_tol`(sr_levels.py:73) = `CRYPTO_SR_SQUEEZE_FEE_K(2.0) × 2×taker_fee × mark` = **0.16%×mark**.
  scalp S/R gap(0.05%)이 왕복 수수료 손익분기(0.16%) 미만 = "진입해도 fee 후 -EV" = 정당 무공간 차단.
- 실제 봇 신호(entry_decisions)는 전부 `trade_style=scalp` → scalp zone 만 봄 → squeeze 전멸.

## [전략층 무관 증거 4]
1. probe 에서 `trend_phase=None`(전략층 미개입)인데도 `no_target_zone` 동일 재현.
2. S/R 경로(`sr_levels.py` build_sr_map/select_style_sr)는 trend_phase·carry·strategy_id 를 **안 읽음**.
3. S3 커밋(`9c51893`)은 S/R·snapshot 코어 파일(sr_levels/zone_scenario/market_data) **미변경**.
4. enqueue(`build_zone_scenario`)는 전략 태깅보다 **상류** — 전략층이 개입할 지점 자체가 아님.
- **변곡점 착시**: 07-02 18Z 폭락이 S3 커밋 시각과 겹쳐 "전략 융합"처럼 보였으나, 실제는 그 무렵
  BTC/ETH/BNB 가 타이트 레인지로 전환된 **시장 변화**(07-01 엔 gap 넓어 PASS 1000+/h).

## [판단 — 대표님 "이게 최선의 매매 방식이냐"에 대한 답: 아니오]
1. **scalp 되돌림 진입은 fee 구조상 저변동장에서 구조적 -EV.** gap<0.16% 이면 수수료가 엣지를 먹음.
   임계 완화 = -EV 진입 억지 점화(도리 위반). 과거 메모리 다수 일치([[project_low_freq_root_cause]]
   "fee-drag 근본"·[[project_maker_fill_study]] "1m −EV, make-or-break=selectivity").
2. **진입 TF-신호 TF 미스매치가 키.** 같은 심볼·방향도 swing 프레임이면 gap 0.47~0.56% 로 fee 초과·
   진입 여지(BNB swing short 통과 실증) — 그런데 신호가 scalp 태깅이라 엣지 있는 큰 TF 를 안 봄.
   ([[project_tf_style_sr_redesign]] "TF-blind 병합 S/R + scalp 고정 = TF 미스매치" 실증 재확인).
3. **되돌림 대기 방식이 추세장 부적합.** 현 markup 강추세(adx 35~46)엔 되돌림 미도래 → born_pct 가드로
   발화 0. 추세장엔 breakout-retest(전략B 역할)가 맞으나 그 경로 비활성.
- **무게중심 이동 권고**: 고빈도 scalp 되돌림 주력 하향 → 엣지가 수수료 넘는 **큰 TF 구조 진입 +
  추세장 추세 진입**. 기존 설계 트랙([[project_style_gate_separation]] STYLE_SEPARATION_DESIGN S2-b~S5
  대기 · TF_STYLE_SR_REDESIGN)과 동일 방향.
- **정직 한계**: 본 판단 표본 = 지금 snapshot 3 + funnel + 과거 메모리. 임계/TF 실변경 전
  **전 심볼×전 style gap 분포 실측**으로 "국면 일시 vs 상시 구조" 확정 필요.

## [남은 위험 / 다음]
- squeeze/rr_poor 는 **정당 안전장치**(fee 후 -EV 차단) — 급한 코드 위험 아님. 시장 확대 시 자연 회복.
- 대표님 방향 대기: ① 전 심볼×style gap 분포 실측(판단 데이터 확정) vs ② 재설계 트랙(진입 TF 정합 +
  추세 진입 복원) 현황 점검. 코드 변경(임계/방식)은 정책급 — 대표님 승인 후.
- ⚠️ 이 진단은 S4 전략층 작업(session_20260703_0600)과 별개 — 전략층 자체는 검수 S0/S1=0 완료.
