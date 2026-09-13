# U12 — 진입 시점 지지·저항(구조 위치) 전수 감사 + 원천 수리

> 발단: 대표님 2026-09-13 23:3x — *"왜 방금처럼 솔라나가 거기서 추격숏을 들어간건지. 아무리봐도
> 지지구간 여러번 리테스트하고 반등 나올때 롱 들어가고 직전 저점에 스탑 걸고 롱칠 자리인데 거기서
> 왜 숏을 친거지? 전략도 전부 검토해 진입할때 지지,저항구간 제대로 판단로직 있나 체크하고 모든
> 전략들 전부"*
>
> 예시 = SOL 추격숏 1 건. **문제 클래스 = "진입이 근처 구조와 충돌하는데 그것을 보는 로직이
> 파이프라인에 없다"** — 전수 감사 결과 19 무기 중 3 개만 레벨북 S/R 을 진입 판정에 쓰고,
> **여유(room)를 재는 코드는 19/19 어디에도 없었다.**
>
> 작업 트리 = `.claude/worktrees/agent-a51595c026bcdf149`(커밋 없음) · 패치 = `C:/pt/U12.patch`

---

## (a) SOL 13:30Z 재구성 — 19 무기 × 판정, 그리고 "왜 롱이 아니었나"

### a-1. 사실 (전부 라이브 원장 실측 — 추정 0)

| 항목 | 값 | 출처 |
|---|---|---|
| 시나리오 | `scenario-71abbf88b646ac2bc2b7` RF3_crowd_fade_scalp SHORT | `runtime.scenario_candidate_receipts_v1` |
| 물질화 시각 | 2026-09-13T13:30:39.196947Z (frame `frame-19d505c4869043ec8eef7573`) | 같은 행 |
| 진입 밴드 | [99.50, 99.76] ref 99.50 · 트리거 `rf3_crowd_fade_limit`/`mark_inside_band_fade_entry` @15m | 같은 행 |
| 무효화 | **99.80276898805852** (noise_buffer 0.30277 = 1.30×ATR15m 0.23999764) | 같은 행 |
| 목표 | **97.35** (`SOLUSDT:4h:swing:…`, band [97.34, 97.36]) = 2.18% 아래 | 같은 행 |
| 체결 | 99.510048 @ 13:30:58.537Z | `shadow_account_fills` |
| 청산 | 보호스톱 99.81274926 @ 13:45:00Z · **net_r −1.3289** | 같은 테이블 |
| 그 시각 책 | supports = **[97.35 (4h swing, 0.67)] 하나** · resistances = 99.69(1h HVN) 100.75 101.29 101.97 102.33 103.61 · nodes = 99.725(5m POC)… · `structure_abstained_timeframes = []` · quality VALID · regime **transition** · overlays 없음 | `observation_snapshots` 13:31:21Z |

### a-2. 3m 테이프 (캔들 원장 실측 — 대표님이 본 그림)

```
12:36 l99.51 c99.51   12:39 l99.50 c99.54   12:45 l99.52 c99.55   12:48 l99.51 c99.56
13:12 h99.77 c99.75  ← 반등
13:24 l99.38 c99.48  ← 플러시(15m 트리거봉의 저점)
13:27 l99.47 c99.50   13:30 l99.47 c99.52  ← 진입은 여기
13:33 c99.64 → 13:36 c99.74 → 13:42 h99.98 → 13:51 h100.18   (직행 상승)
```

15m 트리거봉 13:15–13:30 = o99.76 h99.78 **l99.38** c99.50.
즉 **55 분 동안 99.47~99.52 를 다섯 번 찍고 매번 되돌린 바닥 위에서, 반등 첫 봉에 숏을 냈다.**

### a-3. 19 무기 × 판정 (`scan_dispositions` 원장 — 합성 재현이 아니라 그 프레임의 실제 기록)

같은 프레임(13:30Z, SOLUSDT, regime=transition)에서 19 무기 × 2 방향 전량:

| 무기 | side | 판정 | 사유(원장) | 근접 실패(near-miss) |
|---|---|---|---|---|
| **RF3_crowd_fade_scalp** | **short** | **candidate** | **`scenario_materialized`** → `scenario-71abbf88…` | — |
| RF3_crowd_fade_scalp | long | abstain | `missing_required_evidence` | `flow_not_flipped` 120 · `no_reversal_candle` 16 |
| A_pullback_swing | long/short | abstain | `regime_not_allowed` | allowed=**trend**, observed=transition |
| L4_scalp3m_mr_scalp | long/short | abstain | `regime_not_allowed` | allowed=**range** |
| RF1_band_fade_scalp | long/short | abstain | `regime_not_allowed` | allowed=**range** |
| BM1_momentum_burst_scalp | long/short | abstain | `regime_not_allowed` | allowed=**trend** |
| C2_bear_continuation_swing | long/short | abstain | `regime_not_allowed` | allowed=**trend** |
| **S_sweep_reversal_swing** | long/short | abstain | `missing_required_evidence` | **`no_sweep_reclaim` 156/156** |
| L3_trendline_bounce_day | long/short | abstain | `missing_required_evidence` | `trendline_not_touched` 69 · `volume_ratio_below_min` 87 |
| C1_topping_reversal_swing | long | abstain | `missing_required_evidence` | `no_neckline_breakout` 67 · (short: `pivots_not_equal…` 156) |
| A5_htf_day_pullback | long/short | abstain | `missing_required_evidence` | `htf_separation_below_min` 156 · `no_pullback_to_mean` |
| A6_breakdown_short_swing | long/short | abstain | `missing_required_evidence` | `h1_trend_against` 156 · `no_mean_break` 89 |
| B_breakout_day | long/short | abstain | `missing_required_evidence` | `no_accepted_break` 156/156 |
| BM2_vol_contraction_scalp | long/short | abstain | `missing_required_evidence` | `no_squeeze` 9 · `no_band_close_beyond_edge` 67 |
| BM3_day5m_transition_day | long/short | abstain | `missing_required_evidence` | `no_supertrend_flip` 149 |
| L1_fvg_reclaim_day | long/short | abstain | `missing_required_evidence` | `no_gap_in_lookback` 80 · `gap_not_touched` 69 |
| L2_naked_poc_magnet_scalp | long/short | abstain | `missing_required_evidence` | `no_naked_poc_reversal` 156 |
| RF4_funding_fade_scalp | long/short | abstain | `missing_required_evidence` | `funding_below_threshold` 156 |
| RF6_lsr_flat_funding_scalp | long/short | abstain | `missing_required_evidence` | `lsr_not_extreme` 115 |
| R_gex_reversal_scalp | long/short | abstain | `missing_required_evidence` | `gamma_pin_fact_missing` 156 |

**RF3 가 발화한 근거** (`weapons/RF3_crowd_fade_scalp/detectors.py`): |crowd_top_divergence_z| ≥ 2.0 ∧
div·z 동부호 ∧ 15m BAR_FLOW `delta_z < 0` ∧ 방향성 반전 캔들. **구조 조건은 한 줄도 없다** — `LevelRole`
은 스톱 앵커 라벨용으로만 등장한다(`:388`).

### a-4. 왜 그 자리에 지지가 "없었나" — 생산자 차원의 원인

| 계보 | 그 시각 동작 | 결과 |
|---|---|---|
| SWING(수평 피벗 클러스터) | `levels/book._publishes_swing` 이 **H1 이상만** 발행 (`levels/query.STRUCTURAL_MIN_TIMEFRAME = H1`) | 3m/5m/15m 의 다중 터치 수평선은 **아예 만들어지지 않음** |
| VPVR(거래량 봉우리) | 저TF 도 발행하지만 구조 창이 **100 봉**(`STRUCTURE[tf][1]`)이라 15m=25h·5m=8.3h 창의 거래량 봉우리를 찾는다 | 최근 1 시간의 가격 바닥은 그 창에서 거래량 봉우리가 아니다 |
| abstain | `structure_abstained_timeframes = []` | 어느 TF 도 "판정 못 함"이 아니었다 — **정말로 없었다** |

→ **근본 원인 1**: "여러 번 되돌려진 최근 가격"을 만드는 생산자가 시스템에 없었다.
→ **근본 원인 2**: 있었더라도 그것을 진입 위치 판정에 쓰는 소비자가 없었다(아래 (b)).
→ 그래서 RF3 의 목표 선택(`_nearest_fade_level`)은 "진입 아래 첫 구조"로 **97.35** 를 골랐고,
명목 보상/위험이 7.1:1 로 보였다. 실제로는 **막 버틴 바닥 위에서 판 것**이다.

### a-5. 왜 롱이 아니었나 — 세 겹

1. **레짐 게이트** — 대표님이 묘사한 셋업의 *모양*을 가진 무기 셋이 전부 레짐에서 막혔다:
   A_pullback(`trend` 요구) · L4_MR(`range`) · RF1_band_fade(`range`). 관측 레짐은 **transition**.
   RF3 만이 `{RANGE, TRANSITION}` 이라 그 프레임에서 발화할 수 있는 유일한 페이드였다.
2. **구조 부재** — S_sweep 은 레짐이 맞았지만(`{RANGE, TRANSITION}`) 스윕할 **SWING 레벨이 그 가격대에
   없었다**(`no_sweep_reclaim` 156/156). 99.5 바닥이 책에 없었기 때문이다.
3. **셋업 부재** — 나머지는 다른 셋업을 찾는다: L3 는 **사선** 추세선, C1 은 **넥라인 돌파**,
   L1 은 **FVG**, L2 는 **naked POC**, B 는 **수용된 돌파**. 어느 것도
   "수평 다중-리테스트 지지가 버티고 반등" 을 묻지 않는다.

**정직한 결론**: 대표님의 셋업은 19 무기 중 **A_pullback 의 술어와 정확히 같다**
(`touched` = 리테스트, `reclaimed` = 반등 확인, 스톱 = 더 깊은 구조). 막고 있던 것은 두 가지 —
(i) 그 지지가 3m/15m 이라 책에 없었고, (ii) A 는 TREND 레짐을 요구한다. **이번 슬라이스는 (i) 을
없앴고 (ii) 는 손대지 않았다**(레짐 정책 변경은 전략 변경이라 `.claude/rules/review_stack.md`
§전략 연구 게이트의 모델-독립 감사가 선행해야 한다). (ii) 가 남아 있는 한 **이 특정 프레임의
롱은 여전히 A 로는 나지 않는다** — 그 판정은 대표님/lead 몫으로 올린다.

**S_sweep 으로는 어디까지 되나 (실측 probe)**: 근거리 계보를 켜고 같은 테이프를 돌리면 13:45Z 에
`range_edge_sweep` 이 **LONG 으로 발화한다**(5m 근거리 레벨 99.787, depth 0.00381, reclaim
close 99.86 > 99.81). 그러나 `sweep_reclaim_quality` 가 **`sweep_volume_below_min`** 으로 기권한다
(sweep 봉 거래량비 1.00 < 요구 1.5, 거절 wick 0.30 < 요구 0.45). 즉 **이 반등은 "유동성 스윕"이
아니었다** — 조용한 다중-리테스트 보유였다. S 의 정체성(스윕 = 거래량 이벤트)을 근거 없이 낮추지
않았다. 이 셋업의 정식 소유자는 A(레짐 게이트 해제 후) 또는 신규 무기이며, **신규 무기는 이번
지시 범위에서 금지**다.

---

## (b) 전수 감사 표 — 19 무기 × 6 항목 + 공통 층

컬럼: ①쓰는 레벨 TF ②진입에 S/R role 을 방향대로 쓰는가 ③반대 구조까지 여유(room) 검사 ④역방향
근접 금지 ⑤스톱 근거(구조 vs ATR) ⑥리테스트 수·반등 확인. **"없음"은 전 무기 폴더에
`level_book|supports|resistances|LevelRole|nearest_support|nearest_resistance|levels_between|
invalidation_candidates|min_timeframe|touch|retest|room|opposing|headroom|clearance` 전수 grep 후에만.**

**⑦ = 20년 트레이더가 그 진입 앞에서 요구하는 것** (이번 슬라이스가 채운 것 / 남긴 것).

| 무기 | ① TF | ② role 방향 | ③ room | ④ 역방향 근접 | ⑤ 스톱 근거 | ⑥ 리테스트/반등 | ⑦ 트레이더 기준 · 이번 상태 |
|---|---|---|---|---|---|---|---|
| **A_pullback_swing** | SWING kind only, TF 무필터(`detectors.py:73,89`) | **예** — 지지 터치 후 종가 리클레임 | **없음** | **없음** | **구조**: 더 깊은 SWING 밴드 하단 −unc(`blueprint.py:107`) | 터치 1회 + 반등봉(방향성 종가) | 되돌림이 **버틴 수평선**이어야 하고 스톱은 **그 아래 직전 저점**. → **근거리 계보 배선 완료**(detector 후보 + `deeper` 스톱 풀). 남은 것: TREND 레짐 요구 |
| A5_htf_day_pullback | TP 만 H1+ 필터(`:254,273`) | 아니오 — 15m EMA20 되돌림 | 없음 | 없음 | 패턴극단 −0.5×ATR(`detectors.py:181`) | 없음 | 평균회귀 되돌림이라도 **머리 위 첫 구조까지 여유**는 봐야 한다 → 공통 게이트가 담당 |
| A6_breakdown_short_swing | TP 만 H1+(`:322`) | 아니오 — "저항"이 **EMA20** | 없음 | 없음 | max(1.5×ATR, 봉극단+0.25×ATR) | EMA 거절 봉 | 이동평균은 지지/저항이 아니다 — **아래 다중터치 바닥까지 여유** 필수 → 공통 게이트 |
| **B_breakout_day** | SWING kind only(`detectors.py:217`) | **예**(role 반전: LONG 이 `supports` 를 읽음 — 돌파 후 그 레벨이 발밑) | **없음** | 없음 | **구조**: 진입 밴드 ±unc(`blueprint.py:162,184`) | 수용 리테스트(6×M15 창) | 돌파는 **다음 저항까지 여유**가 전부다. 여유 없는 돌파 = 수수료 → 공통 게이트(회고에서 가장 많이 걸린 무기: 23/43) |
| BM1_momentum_burst_scalp | **책 미열람**(`del level_book`) | 아니오 | 없음 | 없음 | 원점봉 극단 −0.25×ATR | 없음 | 버스트가 **바로 위 구조에 박히는지** 봐야 한다 → 공통 게이트 |
| BM2_vol_contraction_scalp | TF 무필터(의도 주석) | 아니오 — 볼린저 밴드 | 없음 | 없음 | min(최근5봉 저점, 종가−1.5×ATR) | 없음 | 스퀴즈 돌파도 동일 → 공통 게이트 |
| BM3_day5m_transition_day | TP 만 H1+(`:232,251`) | 아니오 — 슈퍼트렌드 | 없음 | 없음 | min(ST선, 종가−0.5×ATR) | 없음 | 지표 플립 ≠ 구조 → 공통 게이트 |
| C1_topping_reversal_swing | 공용 picker, TF 무필터 | 아니오 — 패턴 넥라인 | 없음 | 없음 | 패턴 극단 ±0.25×ATR | **예** — 넥라인 리테스트 필수 | 넥라인은 진짜 구조다. 목표까지 **중간 구조**가 있는지가 관건 → 공통 게이트 |
| C2_bear_continuation_swing | 공용 picker | 아니오 — 적합 추세선 | 없음 | 없음 | 패턴 극단 ±0.25×ATR | **예** — 이탈 후 리테스트 | 동상 |
| L1_fvg_reclaim_day | TF **무필터**(day 무기인데) | 아니오 — FVG 중앙 | 없음 | 없음 | 갭 반대끝 −0.25×폭 | 갭 미접촉 요구(역방향) | 갭 메움 경로에 **버틴 바닥**이 있으면 그 갭은 안 닫힌다 → 공통 게이트(8/14 걸림) |
| L2_naked_poc_magnet_scalp | `naked_pocs` 파티션 | NODE 방향성(S/R 아님) | 없음 | 없음 | **봉 극단, 버퍼 0** | 반전 wick ≥0.35 | 자석 논지는 정당 — 단 **목표는 장애물이 아니다**(게이트가 목표 밴드 제외) |
| L3_trendline_bounce_day | TF 무필터 | 아니오 — **사선** 추세선 | 없음 | 없음 | 투영선 ∓k×ATR | **예 — 유일하게 터치 수를 센다**(`minimum_touches` 3) | 사선 터치 3회는 좋은 기준. **수평** 다중터치는 못 본다 → 근거리 계보가 그 축을 채움 |
| L4_scalp3m_mr_scalp | **책 미열람** | 아니오 — 볼린저 엔벌로프 | 없음 | 없음 | 봉 극단 −0.15×ATR | 거절 wick ≥0.30 | 밴드 페이드는 **밴드 밖 구조**를 봐야 한다 → 공통 게이트 |
| RF1_band_fade_scalp | TF 무필터(의도) | 아니오 — 켈트너/VWAP±2σ | 없음 | 없음 | max(밴드끝, 봉극단) ∓k×ATR | 켈트너 재진입 | 동상 |
| **RF3_crowd_fade_scalp** | TF 무필터(의도) | **아니오** — 포지셔닝 z | **없음** | **없음** | **순수 1.30×ATR**(wick 바닥) | **없음** | ★ 사고 당사자. 페이드는 **구조에 붙어서** 내야 하고 뒤에 여유가 있어야 한다 → 공통 게이트가 이 사례를 거절(아래 (c)) |
| RF4_funding_fade_scalp | TF 무필터(의도) | 아니오 — 펀딩 극단 | 없음 | 없음 | 순수 1.2×ATR | 없음 | 동상 |
| RF6_lsr_flat_funding_scalp | TF 무필터(의도) | 아니오 — LSR 극단 | 없음 | 없음 | 순수 1.0×ATR | 없음 | 동상 |
| R_gex_reversal_scalp | **책 미열람**(`del level_book`) | 아니오 — GEX 핀 | 없음 | 없음 | 스윙극단 −0.25×ATR | 반전 몸통 ≥0.5 | 핀까지 가는 길의 구조 → 공통 게이트 |
| **S_sweep_reversal_swing** | SWING kind only(`detectors.py:61,67`) | **예** — 스윕 후 리클레임 | **없음** | 없음 | **구조**: 진입 밴드 ±2×unc | **예** — 스윕봉+리클레임봉 쌍 | 스윕 스톱은 **스윕 극단 너머**여야 한다(선언은 그랬는데 구현은 밴드만 봤다) → **수리 완료**(아래 (c)) |

**집계**: ② 3/19 · ③ **0/19** · ④ **0/19** · ⑤ 구조 기반 3/19(A·B·S), 패턴선 4/19, 봉/지표 극단·ATR 12/19 ·
⑥ 터치 **수**를 세는 것은 L3 1/19.

### 공통 층 (같은 6 항목)

| 층 | ① | ② | ③ | ④ | ⑤ | ⑥ |
|---|---|---|---|---|---|---|
| `levels/book.py` | 전 TF 프로파일, 구조창 100 봉 · SWING 은 **H1+만**(`_publishes_swing`) | role 은 **마크 기준** 자동 분할 | 없음 | 없음 | — | `touch_count` **생산은 한다**(소비자 0 이었다) |
| `levels/swing.py` | H1 하한(생산자 자체 가드) | — | 없음 | 없음 | — | `_MIN_TOUCHES_FOR_A_LINE = 2`(서로 다른 봉) |
| `levels/query.py` | `STRUCTURAL_MIN_TIMEFRAME = H1` 소유 · `nearest_*` 는 기본 **필터 없음** | `mid` 비교만 | 없음 | `invalidation_candidates` 가 형태상 가장 근접 — **호출부 0 (dead API)** | — | `level_precision`(밴드 두께, 터치 아님) |
| `scenario/materializer.py` | — | — | 없음 | 없음 | — | 책은 **anchor kind 존재 검사**에만 씀 |
| `scenario/geometry.py` | — | — | 없음 | 없음 | **순서만** 검증(스톱 최소거리 없음) | 비용 하한(목표) |
| `scenario/edge.py`·`arbiter.py`·`feasibility*.py` | 레벨북 참조 **0** | — | — | — | — | — |
| `geometry_primitives/opinion_anchor.py` | role 파티션에서 id 해석 | 예(요청 role) | — | — | — | — |
| `geometry_primitives/pattern_retest.py` | TF 무필터 | 앵커 role 계약만 | 없음 | 없음 | `ATR × 0.25` | 돌파봉 확인 |
| `geometry_primitives/structural_target.py` | — | — | — | — | 스톱과 **의도적으로 분리**(`min_reward_to_risk` 프로덕션 0) | 비용 하한 |
| `entry/{trigger,invalidation,watcher}.py` | **레벨북 전혀 안 봄**(전 파일 grep: `level` 0) | — | — | — | — | — |
| `risk/engine.py` | **구조 술어 0**(grep `level|support|resistance|structur|room` 0 매치) | — | — | — | 사이징은 구조 무지 | — |
| `manage/barrier_facts.py` | 참고: `_room_ok` = **시스템에서 유일한 room 술어**, `continuation_min_room_atr` | — | **있음(08 전용)** | — | — | — |

**한 줄 요약**: `_room_ok` 는 08 에만 있고 피라미딩/트레일용이다. **진입 전에 여유를 재는 코드는
2026-09-13 까지 존재하지 않았다.**

---

## (c) 설계 + 구현 — 모든 상수의 출처

### c-1. 구조 층: 단기 다중-터치 수평선 (`LevelBook.near_levels`)

* **생산자는 새로 만들지 않았다.** 같은 `levels/swing.build_swing_levels` 에 **더 짧은 창**을 준다.
  클러스터링 규칙·분리 거리·"서로 다른 봉 2개 = 선" 정의 전부 기존 그대로.
* **창** = `NEAR_STRUCTURE_WINDOW_BARS` = `bars_for(STRUCTURE[tf][0], tf)` = **50 봉**
  — 정책 표(`observe/horizons.STRUCTURE`, R3 "HH/HL structure 50/100/200")의 **S(단기)** 지평.
  새 숫자 0 개. 시간으로 M1 50 분 · M3 2.5h · M5 4.2h · M15 12.5h.
* **대상 TF** = `_publishes_swing` 의 **else 가지** — 구조 하한(H1)을 못 넘는 창 정확히 그 집합.
  두 파티션이 한 술어의 양면이라 구멍도 중복도 없다.
* **별도 파티션인 이유**: S/R 파티션은 무기 도면·TP 선택이 **kind 를 안 거르고 순회**하는 표면이다.
  저TF 수평선을 거기 실으면 11 무기의 TP 좌표가 근거 없이 한꺼번에 옮겨간다. 이 계보의 목적은
  **판정용 사실**이지 새 목표 후보가 아니다(`round_levels`·`naked_pocs` 와 같은 입장).
* **새 증거 `rejection_count`**: 터치 봉 중 클러스터 밴드 **밖으로 되돌아 마감한 봉**의 수.
  **정직 표기**: 단일 극성 클러스터에서 밴드 상단은 그 중 한 봉의 자기 저가라, 그 봉에 대한
  판정은 사실상 `close > 자기 저가` — 즉 **약한 증거**이고 실제로 거르는 것은 "극단에 마감한 봉"
  하나다(2렌즈 REFUTE F4 채택, `levels/swing._rejection_bars` 주석에 명시).
* **PIT**: 확정 피벗(오른쪽 k 봉 필요) · 근거리 창은 이미 워터마크로 잘린 구조 창의 **접미사**
  · `validate_closed_candles` 재실행 · `LevelBook.__post_init__` 이 near provenance ≤ watermark 강제.

### c-2. 시나리오 층: 단일 구조 위치 게이트 (`scenario/structure_location.py`)

`materialize_scenario` 안, `validate_scenario_geometry` **바로 뒤**. 어떤 경로로 만들어진 후보든
반드시 지나는 한 관문이다(그 함수가 비용 하한을 거기 둔 것과 같은 이유 — 무기마다 얹으면
20 번째 무기가 또 우회한다). 거절은 `BlueprintCannotMaterialize(code, defer=True)` 이므로
사유가 `scan_dispositions` 원장에 **그대로 durable** 하게 남는다(새 배선 0).

기준 좌표 = LEG1 밴드의 **가장 불리한 끝**(LONG=상단, SHORT=하단) — `geometry._reward_fraction` 이
보상을 재는 자와 같은 끝. 판정 순서와 근거:

| # | 코드 | 술어 | 상수 출처 |
|---|---|---|---|
| 0 | `structure_conflict:degenerate_stop` | 스톱 거리 < 손익분기 거리 | **유도** — 06 은 `armed_stop = invalidation_price` 를 그대로 수량 분모로 쓰고 하한을 두지 않는다(`risk/economic_geometry.py` 실확인). 얇은 근거리 밴드가 진입 앵커가 되면서 도달 가능성이 올라간 경로를 **19 무기 공통 관문에서** 닫는다 |
| 1 | `structure_conflict:held_counter_structure` | **되돌린 이력이 있는** 다중-터치 수평선에 **닿은 채로**(0.0R) 역방향 진입 | `HELD_COUNTER_PROXIMITY_RATIO = 0.0` — 0.5~1.5R 로 넓히면 102 건 중 69~82 건이 걸리는데 **걸린 쪽 평균이 나빠진다**(§(d)). 0.0 은 runway 의 부분집합이라 **거절을 늘리지 않고** 원장에 정확한 사유만 남긴다 |
| 2 | `structure_conflict:no_room` | 가려는 방향 첫 반대 구조까지 거리 < **손익분기 거리** | **유도, 새 상수 0** — `StructuralTargetPolicy.min_cost_recovery_reward_fraction_for(side)`(06 의 `net_reward > 0` 과 **같은 함수**) × 진입 기준가. 기본 요율에서 LONG 0.12007% · SHORT 0.11993%. 배수 `ROOM_FLOOR_MULTIPLE = 1.0`(다이얼, 0.0=명시적 비활성) |
| 3 | `structure_conflict:no_backing_structure` | `AT_STRUCTURE` 선언 무기의 받침 구조가 1R 보다 멀다 | `AT_STRUCTURE_TOLERANCE_RATIO = 1.0` **`# unverified initial`** — "구조에 붙어 있다"는 그 구조가 스톱보다 가깝다는 뜻. 회고 단독 발화 4/102 이라 **효과 주장 없음**(정합성 검사) |

**장애물 자격 두 갈래** (2 렌즈 REFUTE 가 각각 한 갈래를 요구):
* role 이 맞는 레벨(숏에게 지지)은 **거리 0 도 장애물** — "그 바닥 위에 서서 판다" = SOL 사고.
* role 이 다른 레벨은 **엄격히 앞**일 때만 장애물 — 그렇지 않으면 근거리 지지에 붙어 사는 롱이
  **자기 진입 앵커 때문에 100% 자기 거절**된다(strategy F1). 동시에, 마크 아래라 SUPPORT 로
  분류됐지만 진입가 **위**에 있는 H1 밴드는 롱의 진짜 장애물이므로 잡힌다(quant F3).
* **저TF VPVR 노드는 장애물이 아니다** — `level_meets_min_timeframe(H1)`. 근거는 새로 만들지 않고
  `levels/query.py` 상단 유도 그대로(240-bin 격자의 0.019~0.10% 요철은 수수료 바닥 0.303% 가 이미
  지운다). 이 필터 없이 세면 거절이 진입의 8 할까지 올라간다(실측).
* **자기 목표 밴드는 장애물이 아니다** — L2 naked-POC 처럼 목표가 곧 구조인 무기가 자기 목표로
  죽지 않는다. 밴드 **각각**과 겹침 판정(합집합으로 재면 TP1~TP3 사이 진짜 장애물이 지워진다).

### c-3. fade 계열 location_rule — 19/19 선언

`ScenarioBlueprint.location_rule` (ClassVar, 무기 클래스 본문에 **자기 선언** 필수 — 무기고 계약
테스트가 `vars(type(bp))` 로 상속을 거부한다). 두 값뿐 — 세 번째 값을 두면 그것이 면제 서랍이 된다.

* `AT_STRUCTURE` (**3**): A_pullback · B_breakout · S_sweep — detector 가 `level_book.supports/
  resistances` 를 방향에 맞춰 직접 순회하는 무기 정확히 그 셋.
* `OWN_STRUCTURE` (**16**): 받치는 기하가 레벨북 **밖**(패턴 넥라인·적합 추세선·볼린저/켈트너/VWAP·
  EMA·슈퍼트렌드·FVG·naked POC·GEX 핀·measured-move 원점·포지셔닝 극단). **면제가 아니라 표시**다 —
  runway 와 held-counter 는 그대로 걸린다.

**정직한 한계**: 브리프는 "fade 계열은 구조에 붙어서만"을 요구했다. RF 계열에 `AT_STRUCTURE` 를
강제하면 **그 계열이 통째로 거절된다** — 그들의 전제는 좌표가 아니라 통계적 극단이기 때문이다
(감사 ②: 16/19 가 책을 진입 판정에 쓰지 않는다). 그래서 fade 의 위치 규율은 "레벨북 위에 앉아
있을 것"이 아니라 **"버틴 구조를 향해 팔지 말 것 + 뒤에 여유가 있을 것"**(검사 1·2)으로 구현했다.
SOL 사고를 실제로 잡는 것도 그 둘이다.

### c-4. 대표님 기대 셋업 보강 (신규 무기 0)

| 변경 | 파일 | 이유 |
|---|---|---|
| 근거리 파티션을 앵커 해석에 포함 | `geometry_primitives/opinion_anchor.py` | 검출기가 지목한 레벨을 도면이 못 찾으면 `opinion_anchor_missing` 으로 자기 구조를 잃는다 |
| 근거리 파티션을 앵커 kind 존재 검사에 포함 | `scenario/materializer.py` | 책의 유일한 SWING 이 근거리 레벨일 때 `required_anchor_missing` 으로 닫히던 경로(quant F2) |
| S_sweep 후보 순회에 근거리 지지/저항 추가 | `S_sweep/detectors.py` | 술어 한 글자도 안 바꾸고 후보만 넓힘 |
| **S_sweep 스톱 = 레벨 밴드 ∧ 스윕 극단 둘 다의 바깥** | `S_sweep/{detectors,blueprint}.py` | 이 무기의 무효화 **선언**은 처음부터 "closes beyond the sweep extreme"였는데 구현은 밴드만 봤다. `min`/`max` 라 기존 H1/H4 스톱은 **같거나 더 멀어질 뿐** 좁아지지 않는다(단조 확대 — 2 렌즈 모두 확인) |
| A_pullback 후보 순회 + `deeper` 무효화 풀에 근거리 추가 | `A_pullback/{detectors,blueprint}.py` | 이 무기의 술어가 곧 대표님 셋업. `deeper` 를 함께 넓히지 않으면 진입 바로 아래 바닥이 있어도 스톱이 **진입 밴드 자신**으로 접힌다 |

**남긴 것(명시)**: A 의 `regimes={TREND}`, S 의 스윕 품질 다이얼(거래량비 1.5·wick 0.45·
리클레임 거래량 < 스윕 거래량). 둘 다 전략 파라미터 변경이라 모델-독립 감사가 선행해야 한다.

---

## (d) 회고 수치 — 최근 shadow 진입을 새 게이트로 재판정

**방법**: 종료된 shadow 포지션 전량(2026-09-02 ~ 09-13). 각 진입 시각의 **결정 순간**에 대해
캔들 원장에서 레벨북을 **프로덕션 함수로 재구성**(구조 창 100 봉 · 근거리 50 봉 · VPVR · 교차-TF
병합)하고, 실제 진입 밴드(`scenario_candidate_receipts_v1`)와 무장 스톱(`execution_order_facts`)으로
**프로덕션 `assess_structure_location` 을 그대로 호출**했다(회고가 게이트를 재구현하지 않는다).
포지션 실현 R = 코드베이스 SSOT `learn/attribution` 의 `Σ청산 net_pnl / Σ청산 initial_risk_cash`
(per-fill `net_r` 의 수량가중 평균이 아니다 — ADD 가 끼면 최대 2 배 어긋난다, quant F6 채택).

| 구성 | n | 걸림 | 걸린 쪽 평균 R | 통과 쪽 평균 R | 승 |
|---|---|---|---|---|---|
| **기저(전량)** | **102** | — | **−0.359** (중앙 −0.498) | — | 32/102 |
| **A. 근거리 계보 ON (이 패치 이후)** | 102 | **55** | **−0.481** (승 12) | **−0.217** (승 20) | — |
| B. 근거리 계보 OFF (이 패치 이전) | 102 | 40 | −0.347 | −0.366 | — |

사유별(A): `no_room` 31 (**−0.625**) · `held_counter_structure` 20 (−0.217) · `no_backing_structure` 4 (−0.681).
무기별 걸림률: B_breakout 23/43 · RF3 **11/17** · L1 8/14 · BM3 3/5 · A_pullback 2/4 · 나머지 ≤2.
근거리 레벨 밀도: 책당 평균 4.6 개(중앙 5, 최대 10).

**SOL 사고 건**: `structure_conflict:held_counter_structure`, room **0.0**, held 1,
stop_distance 0.30277, required_room 0.11933 → **거절**. (뮤테이션: 근거리 계보를 빼면 통과.)

### 이 수치를 읽는 법 (정직 표기 — 2 렌즈가 둘 다 지적, 전면 채택)

* **통계적으로 유의하지 않다.** 차이 −0.264R, pooled sd 0.934, se 0.186, **t = −1.42 (p ≈ 0.16)**.
* **in-sample 이다.** 임계(근접 0.0R, 증거 하한 1)를 같은 102 건에서 스윕해 골랐다. 홀드아웃 없음,
  미관측 심볼 없음, 전진 검증 없음.
* **혼재 요인 미제거.** 12 무기·11 일·같은 6 심볼. B_breakout 과 RF3 만으로 걸림의 62% 다.
* 따라서 **"게이트가 수익을 만든다"는 주장은 하지 않는다.** 읽을 수 있는 것은 **비교** 하나다:
  같은 게이트를 근거리 계보 **없이** 돌리면 분리가 사라진다(−0.347 vs −0.366). **이 슬라이스가
  실제로 더한 정보는 임계가 아니라 단기 다중-터치 수평선의 존재다.**
* **`no_backing_structure` n=4 는 측정이 아니다**(승 0 이 우연일 확률 ≈ 0.2).
* **회고는 이 패치 이후의 시스템을 기술하지 않는다** — A/S 가 근거리 레벨에 앵커할 수 있게 된
  지금은 후보 모집단 자체가 달라진다. 전진 표본이 유일한 확증 경로다.

---

## (e) 검증 — 요약행 원문

변경 파일을 실제로 태우는 모듈 전량(`levels`·`scenario`·`strategy`·`weapons`):

```
tests/auto_trade/scenario tests/auto_trade/levels     →  475 passed in 34.73s
tests/auto_trade/strategy tests/auto_trade/weapons    →  782 passed in 35.58s
tests/auto_trade/scenario/test_structure_location_gate.py (신규 24 건 포함)
```

**뮤테이션 증거** (신규 테스트가 잠그는 것):

| 뮤테이션 | 기대 | 테스트 |
|---|---|---|
| 근거리 계보 제거 | SOL 숏이 **통과** | `test_sol_short_passes_once_the_near_level_is_removed_mutation` |
| held 검사 무력화(`min_held_rejections=99`) | SOL 숏이 여전히 `no_room` 으로 거절 | `test_sol_short_still_rejected_when_the_held_check_is_disabled_mutation` |
| 같은 좌표를 3m→1h 계보로 승격 | 통과 → `no_room` 으로 반전 | `test_sub_structural_vpvr_node_is_not_an_obstacle` |
| 기본 인자로 물질화(프로덕션 경로) | `DEFER structure_conflict:*` | `test_default_materialization_applies_the_structure_location_gate` |
| 근거리 앵커 LONG(대표님 셋업 모양) | **물질화 통과** | `test_near_anchored_long_materializes_end_to_end` |
| 병합이 되돌림 증거를 잃는가 | `rejection_count` 보존 | `test_cross_timeframe_merge_preserves_rejection_evidence` |

---

## (f) 못 한 것 / 남긴 것 — 범위를 조용히 좁히지 않는다

1. **A_pullback 의 `regimes={TREND}`** — 대표님 셋업이 이 프레임에서 롱으로 나려면 이것이 풀려야
   한다. 레짐 정책 변경 = 전략 변경이라 `review_stack.md` §전략 게이트(모델-독립 감사 선행)
   대상이다. **판정을 대표님/lead 께 올린다.**
2. **S_sweep 의 스윕 품질 다이얼**(거래량비 1.5·wick 0.45·리클레임 거래량 <) — SOL 반등이 여기서
   막힌다. 이 무기의 정체성(스윕 = 거래량 이벤트)이라 근거 없이 낮추지 않았다.
3. **통과한 후보의 측정치 저장** — 거절 사유만 원장에 남고, **통과한** 후보의 room/backing 수치는
   저장되지 않는다. `ScenarioCandidate` 에 필드를 얹으려면 `infra/scenario_store.serialize_candidate`
   를 함께 고쳐야 하는데 **`infra/**` 는 이 작업의 금지 경계**다. 후속 항목.
4. **강등(edge 페널티) 채널 없음** — 04 안에 소비자가 없다(`EdgeEstimate` 는 09 보정 산출).
   소비자 없는 필드를 심는 것은 조용한 폴백과 같으므로(§3-O①) **판정을 하나로** 두었다.
5. **레짐 편향 가능성(strategy REFUTE #2, uncertain)** — 근거리 창이 추세에서는 한쪽만 채워져
   게이트가 역추세 진입을 상대적으로 더 막을 수 있다. 회고 표본으로는 분리 불가. 전진 표본에서
   사유 코드 × 레짐 교차표로 확인해야 한다.
6. **모델-독립 감사 미수행** — 이번 2 렌즈는 둘 다 Claude 계열이다. `gate_policy` 는
   review_priority 영역이므로 codex/grok 채널이 **아직 남아 있다**(`self-reviewed, no cross-model`).
7. **replay/S06 미실행** — replay 오라클이 바뀌지 않아 생략.

---

## 2 렌즈 REFUTE 결과 (strategy-reviewer + quant-reviewer, opus, 실코드 대조 후 3 분류)

**S0 잔존: 없음.** 두 렌즈 모두 lookahead 를 전용으로 사냥해 **기각**했다(확정 피벗은 창 안
`range(k, n−k)` 만 보고, 근거리 창은 워터마크로 잘린 구조 창의 접미사이며, 책이 near provenance ≤
watermark 를 강제).

| # | finding | 심각도 | 판정 | 근거 1줄 |
|---|---|---|---|---|
| 1 | 진입 앵커가 자기 장애물이 되어 A/S 근거리 진입이 100% 자기 거절 | S1 | **accepted → 수리** | 두 렌즈 독립 재현; role 2 갈래 규칙으로 수리, 회귀 테스트 2 건 추가 |
| 2 | `available_kinds` 가 near 를 못 봐 `required_anchor_missing` | S2 | **accepted → 수리** | `materializer.py` 실확인, 근거리 포함 |
| 3 | role 이 마크 기준이라 진입가 위의 SUPPORT 를 롱이 못 본다 | S2 | **accepted → 수리** | 세 파티션 통합 순회 + "엄격히 앞" 규칙 |
| 4 | 퇴화 스톱(폭 0 밴드) → 06 이 그대로 수량 분모로 사용 | S1 | **accepted → 수리** | `economic_geometry.py:757-759` 실확인(하한 없음), `degenerate_stop` 검사 추가 |
| 5 | `rejection_count ≥ 1` 이 구조상 거의 항상 참 = 약한 증거 | S2 | **accepted → 문서화** | 밴드 상단이 자기 피벗이라 `close > 자기 저가`; 주석에 명시, 값은 유지 |
| 6 | 회고 R 집계가 코드베이스 SSOT 가 아님 | S2 | **accepted → 재측정** | `attribution.py:476` 기준으로 재계산(n 109→102, 기저 −0.292→−0.359) |
| 7 | 분리가 통계적으로 유의하지 않다·in-sample | S2 | **accepted → 표기 수정** | t=−1.42; 주석·보고서에서 효과 주장 철회 |
| 8 | `room_ratio`/`required_room` 단위 혼동 · 모듈 헤더가 코드와 불일치 | S3 | **accepted → 수리** | 필드 주석 분리 + 헤더를 손익분기 기준으로 정정 |
| 9 | `ROOM_FLOOR_MULTIPLE` 이 R 이 아니라 가격 분수 | S3 | **accepted → 수리** | 단위 주석 추가 |
| 10 | `+inf` 가 sweep_extreme 필터 통과 | S3 | **accepted → 수리** | `math.isfinite` |
| 11 | near 창 표에 도달 불가 H1/H4 행 | S3 | **accepted → 수리** | `_publishes_swing` 술어에서 파생 |
| 12 | `models.py` 의 near 소비자 목록이 낡음 | S3 | **accepted → 수리** | 전량 재작성 |
| 13 | 패치가 워크트리보다 낡음 · 인용한 세션 보고서 부재 | S3 | **accepted → 수리** | 패치 재생성 + 본 문서 작성 |
| 14 | `_entry_reference`(최악 체결)가 한쪽 판정을 느슨하게 한다 | — | **rejected** | LONG 밴드 상단은 위 저항을 최소화하고 아래 지지를 최대화하는 **동시 최악**; tolerance 1.0 에서 기준가가 소거됨(quant 재유도) |
| 15 | `room_floor` 를 장애물 가격에 곱해야 한다 | — | **rejected** | `min_cost_recovery_reward_fraction` 은 **진입가 기준** 분수(`execution_costs.py:230-245`) |
| 16 | 반대편 질의로 backing 을 구하는 짝이 틀렸다 | — | **rejected** | 양방향 재유도 일치; B_breakout(앵커가 SUPPORT) 로 교차 확인 |
| 17 | S_sweep 새 스톱이 좁아질 수 있다 | — | **rejected** | `min`/`max` 라 단조 확대; `None` 이면 기존값과 byte-identical |
| 18 | 자기 목표 너머 구조 때문에 거절될 수 있다 | — | **rejected** | 최근접 장애물만 보고 목표 밴드는 제외; 목표는 이미 같은 하한을 넘었다 |
| 19 | 레짐 편향(추세 필터화) | S2 | **uncertain** | 회고 표본으로 분리 불가 — (f)5 로 추적 |
| 20 | 차단 60% 의 기회비용(defer 후 재진입 경로 미모델링) | S2 | **uncertain** | replay 필요 — (f)7 로 추적 |

---

## 원칙 15 형식 요약

* **[원인]** 진입 시점에 "근처 구조와 충돌하는가"를 묻는 로직이 파이프라인에 **0 개**였고
  (감사 ③④ = 0/19), 그 질문에 답할 **입력**(단기 다중-터치 수평선)도 생산자가 없었다.
* **[수정 내용]** ①`levels/swing` 에 되돌림 증거 추가 ②`LevelBook.near_levels` 파티션(정책 S 지평
  50 봉, 구조 하한 미만 TF) ③`levels/query` 장애물·버틴구조 질의 ④`scenario/structure_location`
  단일 게이트 4 검사 ⑤19 무기 `location_rule` 선언 ⑥A/S + opinion_anchor + materializer 근거리 배선.
* **[영향 범위]** 04 물질화 경계를 지나는 **전 무기**. 회고 기준 진입의 54% 가 걸린다(사유는 원장에
  durable). A/S 의 진입 앵커·스톱 좌표가 근거리 레벨을 볼 수 있게 됨. 나머지 17 무기의 TP 선택은 불변.
* **[검증 결과]** `475 passed in 34.73s` (levels+scenario) · `782 passed in 35.58s`
  (strategy+weapons) · 뮤테이션 6 종 · SOL 사고 건 `held_counter_structure` 로 거절(실좌표).
* **[남은 위험 요소]** (f)1~7 — 특히 A 의 레짐 게이트(대표님 셋업이 아직 롱으로 안 난다),
  회고의 통계적 비유의성, 모델-독립 감사 미수행, 레짐 편향 가능성.

---

# U12b — astra A8 보완 (2026-09-14)

착륙본 `ff2dc023` 에 대한 모델-독립 검수(astra A8: S0 0 · S1 ×4 · S2 ×3, 착륙 승인 보류)를 받아
재작업했다. 작업 트리 `.claude/worktrees/agent-U12b`(base `462bba8b`, 커밋 없음) · 패치
`C:/pt/U12b.patch` · 회고 재현 스크립트 = 같은 폴더 `U12b_retro_repro.py`, 판정표 =
`C:/pt/U12b_retro.json`.

## U12b-(a) astra findings 처리

| astra | 판정 | 무엇을 고쳤나 | 되돌리면 실패하는 테스트 |
|---|---|---|---|
| **S1 role flip** — 마크 한 틱으로 버틴 바닥이 장애물에서 사라진다 | **accepted** | 근거리 레벨이 **자기 극성**을 싣는다: `held_direction`(마지막 되돌림 방향) · `held_at` · `held_intact`(그 뒤 **연속 2봉** 종가 이탈 없음). 게이트는 마크 기반 role 이 아니라 이 극성으로 거리-0 장애물을 자격 심사한다. 자기 앵커 예외는 **id 일치**로만(무관한 구조를 더 이상 지우지 않는다) | `test_mark_tick_cannot_erase_a_held_floor` (SUPPORT/RESISTANCE 양쪽 분류에서 같은 판정) · `test_only_the_candidates_own_anchor_is_exempt_not_any_level_at_distance_zero` |
| **S1 LEG2/ADD 미판정** | **accepted** | 게이트가 **진입측 레그 전부**(LEG1·LEG2·ADD)를 각자의 기준가로 판정한다. `StructureLocationVerdict.legs` + 실패 레그 `leg_id`. 단 `AT_STRUCTURE` 받침 규칙은 **LEG1 전용**(사다리 rung 은 정의상 구조에서 떨어져 있다) | `test_every_entry_side_leg_is_judged_with_its_own_reference` (astra 좌표 그대로: LEG1 [101,101.1] 통과 · LEG2 [100,100.01] `no_room`) |
| **S2 최소-스톱이 최대 거리를 본다** | **accepted** | 최소-스톱 검사는 밴드에서 **스톱에 가장 가까운 끝**(LONG `band.low`/SHORT `band.high`)으로 잰다. runway 기준가는 종전대로 최악 체결 | `test_minimum_stop_is_measured_at_the_band_edge_nearest_the_stop` (LONG [100,101]·스톱 99.9999999 → `degenerate_stop`) |
| **S2 목표 겹침 제외가 과하다** | **accepted** | 제외 조건 = **같은 앵커 id** 또는 **밴드가 목표의 중심을 품음**. 경계 한 점 접촉은 제외하지 않는다 | `test_an_obstacle_that_merely_touches_a_target_band_is_still_an_obstacle` (astra 좌표: 목표 [100.13,100.16] · 장애물 [100.05,100.13] → 여전히 장애물) · 쌍으로 `test_the_target_itself_is_still_excluded_by_identity` |
| **D runway 하한** | **accepted** | `room_floor = max(손익분기 거리, m × 스톱 거리)`, `m = 1.0  # unverified initial`. 표는 아래 §(d) | `test_relative_runway_floor_is_the_larger_of_cost_and_m_times_stop` |
| **S2 테스트 정직성** | **accepted** | 합성 3m 테이프로 **실 생산자 → 실 검출기 → 실 경계** 통합 테스트 신설. 근거리 생산을 끄면 LONG 이 사라진다 | `tests/auto_trade/strategy/test_a_pullback_near_setup.py` 4건(특히 `test_without_the_near_producer_the_same_tape_fires_nothing`) · RF3 기본 물질화 뮤테이션은 책에 버틴 바닥을 얹어 **명시적**으로 재작성 |
| **F 비용** | **accepted** | 피벗 사실을 `(창, TF, 워터마크, config)` 로 메모(`swing._swing_levels_cached`, 256). 마크 기반 역할 분류와 **분리**돼 있어 안전하고, 관리 레인(`manage_execution._level_book`)은 같은 확정봉 창을 넘기므로 **배선 0 줄로** 적중한다 | `test_pivot_facts_are_memoised_per_closed_window` |
| **A 대표님 롱** | **구현** | §(c) | `test_the_owner_long_fires_and_the_gate_passes_it` |
| S1 DEFER 미철회 · S1/E fade-at-structure | **다른 슬라이스** | U3d(premise 재검증) · U13(structural stop + reach) 소관 — `backing_ratio` 측정은 U13 이 쓰도록 남겨 둔다 | — |

**"뚫림 = 수용" 정정(U12b 자체 발견)**: 초판의 `held_intact` 는 "되돌림 이후 밴드를 깨고 마감한
봉이 **하나라도** 있으면 깨진 것"이었다. 그 정의는 대표님 셋업 자체를 불가능하게 만든다 —
"여러 번 리테스트 → **플러시** → 반등"의 플러시가 한 봉이라도 밴드 밖에 마감하면 선이 죽는다.
그래서 **연속 2봉**(`_BREAK_ACCEPTANCE_BARS = 2  # unverified initial`)을 수용으로 본다. 레포 안
선례가 같은 방향이다(`B_breakout_day` 는 돌파를 종가 하나가 아니라 수용된 리테스트로 판정).

## U12b-(c) 대표님 셋업 — 실제로 발화한다

`A_pullback_swing` 에 **근거리 경로**를 얹었다(TREND 경로는 한 줄도 안 바뀐다 — `in_trend` 분기):

* **레짐**: `{TREND, TRANSITION, RANGE}`. 실사고 프레임의 관측 레짐이 transition 이었고 그래서
  이 무기가 `regime_not_allowed` 로 기권했다.
* **앵커 자격**: 근거리 수평선이 `held_direction` 이 방향을 받치고 `held_intact` 이며
  `rejection_count >= 2`(`pullback_near_min_rejections` — 대표님 "여러 번"의 최소 해석).
* **확인 봉 = 그 레벨 자신의 TF**. 이것이 astra 가 지적한 15m 음봉 문제의 뿌리다 — 3m 창이 만든
  수평선을 15m 봉(O99.76/C99.50 음봉)으로 확인하면 영원히 발화하지 않는다.
* **모멘텀 증거**(`required_evidence` 의 TREND_MOMENTUM 을 채운다): 반등 봉이 **직전 봉의
  고점을 넘어 마감**하고 **몸통 ≥ 0.50 × 범위**(`R_gex_reversal_scalp` 의 반전 판정과 같은
  자리·같은 값). 캔들 패턴 프리미티브를 쓰지 않은 이유 = 실 테이프의 반등 봉이 해머·인걸핑
  어느 것도 아니면서 직전 봉 범위를 되찾았기 때문이다.
* **스톱 = 직전 저점 − 0.25×ATR(그 TF)**(`pullback_near_stop_buffer_atr`, A6 의 같은 자리 값).
  "직전 저점" = 레벨의 **마지막 터치 이후** 가격이 찍은 극단. 2026-09-05 무기 감사가 A 를 강등한
  세 사유 중 **"밴드 두께를 스톱으로 씀"의 직접 수리**다.
* **목표**: 근거리 파티션도 목표 후보에 넣었다 — 넣지 않으면 이 경로는 구조상 물질화될 수
  없다(머리 위 첫 구조가 대개 같은 저TF 창의 수평선이라 매번 `pullback_geometry_incomplete`).

**합성 재구성 결과**(`test_the_owner_long_fires_and_the_gate_passes_it`, 실 생산자·실 경계):
바닥 밴드 **[99.50, 99.51]**(터치 4 · 되돌림 4 · 극성 up · intact) → 플러시 저점 **99.38** →
반등 봉이 직전 봉 고점 돌파. 산출 후보 = **진입 [99.50, 99.51] · 스톱 99.38 − 0.25×ATR3m ·
목표 100.00**, 그리고 U12b 게이트 **통과**(LEG1 `reason=None`).

**⚠️ 로스터 상태는 그대로 두었다 — 이것은 대표님/lead 판정이다.** `A_pullback_swing` 은
2026-09-05 무기 감사에서 **`PASSIVE_OBSERVE` 로 강등**됐다(사유 3: ①풀백 정의 부재 ②강도식
역방향 ③밴드 두께를 스톱으로 씀 — 09-04 실거래 표본 6/6 손실). U12b 는 **①과 ③을 고쳤고**
(①=다중 리테스트+반등 확인이 곧 풀백 정의, ③=직전 저점 기반 스톱), **②는 손대지 않았다**
(강도식 변경은 별도 근거가 필요한 전략 변경). 손실 기록으로 강등된 무기를 제가 조용히
ACTIVE 로 되돌리지 않습니다 — `manifest.SPEC.state` 한 줄이고, 위 테스트는
`strategy_state=StrategyState.ACTIVE` 를 명시해 메커니즘이 완성됐음을 증명합니다.

## U12b-(d) 회고 — astra D 가 요구한 표 (재현 스크립트 동봉)

종료 포지션 **103 건**(2026-09-02~09-13, 12 무기 혼합). 포지션 R = `learn/attribution` SSOT.
판정은 프로덕션 `assess_structure_location` 직접 호출.

| 구성 | 걸림 | 걸린 쪽 | 통과 쪽 |
|---|---|---|---|
| **A. 근거리 ON (U12b 프로덕션, m=1.0)** | **82/103** | **−0.456R** (승 23) | **−0.021R** (승 9) |
| B. 근거리 OFF (U12 이전 책) | 63/103 | −0.392R (승 19) | −0.327R (승 13) |

사유별(A): `no_room` 66 · `held_counter_structure` 12 · `no_backing_structure` 4.
무기별 걸림률: RF3 **17/18** · B_breakout 30/43 · L1 12/14 · A_pullback 4/4 · BM3 5/5 · S_sweep 0/1.

### m 스윕 — **추가로** 거절되는 건수와 그 실현 R

| m | 총 걸림 | 걸린 쪽 | 통과 쪽 | m=0.0 대비 **추가** 거절 |
|---|---|---|---|---|
| 0.0 (비용 하한만) | 56 | **−0.517R** (승 12) | −0.188R (승 20) | — |
| 0.5 | 70 | −0.445R | −0.201R | 14 건 · **−0.158R** (승 7) |
| **1.0 (shipped)** | **82** | −0.456R | **−0.021R** (승 9) | **26 건 · −0.323R** (승 11) |
| 1.5 | 88 | −0.425R | −0.027R | 32 건 · −0.263R |

### 통과 건의 runway/R 분포 (m=1.0)

n=18 · min **1.01** · p25 1.38 · 중앙 **1.80** · p75 2.33 · max 14.12 · (장애물 미발견 통과 3 건)

### 이 표의 정직한 읽기 — **상대 항의 가치는 이 표본에서 입증되지 않았다**

전체 표본 평균은 −0.367R 이다. m=1.0 이 m=0.0 대비 **추가로** 거절하는 26 건의 평균은
**−0.323R** 로 **표본 평균과 사실상 같다** — 즉 그 26 건은 "특별히 나쁜 트레이드"가 아니다.
분리의 날은 오히려 m=0.0 에서 가장 예리하다(걸린 −0.517 vs 통과 −0.188). m=1.0 이 개선하는 것은
**통과 집단의 평균**(−0.188 → −0.021)이고, 그 대가가 **거절률 54% → 80%** 다.

지시대로 `m = 1.0` 을 싣되 **효과를 주장하지 않는다.** `ROOM_FLOOR_MULTIPLE` 은 한 줄 다이얼이고,
위 표가 그 판정의 재료 전부다. 남는 제약은 astra §G 그대로다: in-sample · 임계를 같은 표본에서
스윕 · 종료 포지션만(생존 편향) · 거절된 거래가 사라지면 이후 자본·기회·ADD·청산 경로가 달라짐.
**SOL 사고 건은 `held_counter_structure`(room 0.0, held 1)로 거절된다.**

## U12b-(e) 검증

```
tests/auto_trade/levels + scenario + strategy + weapons  →  1273 passed in 14.95s
tests/auto_trade/strategy/test_a_pullback_near_setup.py  →  4 passed (신규, 실 생산자→실 경계)
tests/auto_trade/scenario/test_structure_location_gate.py → 36 passed (신규 12 건 포함)
```
replay 미실행(오라클 무변경). 변경 파일을 태우지 않는 모듈은 돌리지 않았다.

## U12b-(f) 남은 것 / 대표님·lead 판정

1. **`A_pullback_swing` 로스터 상태** — 메커니즘은 완성·검증됐고 `state` 한 줄만 남았다.
   강등 사유 ②(강도식 역방향)는 미수리. **제가 자판하지 않습니다.**
2. **거절률 80%** — m=1.0 의 운영 결과다. 위 표가 판정 재료이고 되돌리기는 한 줄이다.
3. **ADD rung 의 자체 R** — 최소-스톱 검사에서 ADD 를 제외했다(사다리 rung 은 설계상 스톱
   바로 위). "rung 자신의 R 이 작으면 그 rung 수량이 커진다"는 **06 ADD 사이징 소관**이고
   이 슬라이스의 경계(`risk/**` 금지) 밖이다.
4. **`degenerate_stop` 의 새 거절 클래스** — 밴드가 넓고 스톱이 ATR 배수인 무기(RF 계열)는
   밴드 끝 체결의 R 이 손익분기 안쪽일 수 있다. SOL 후보도 그 조건에 해당한다(min_stop 0.043
   vs 0.119). 회고 m=1.0 구성에서는 구조 사유가 먼저 걸려 이 코드로 남은 건수가 0 이지만,
   구조가 깨끗한 프레임에서는 이 사유로 거절된다 — **무기 기하(밴드 폭 vs 스톱)의 결함**이고
   그 수리는 무기별 슬라이스다.
5. **모델-독립 재검수(A8b)** — 전략 변경(레짐 확대·새 진입 경로)이므로 lead 가 astra 에 재발송.
