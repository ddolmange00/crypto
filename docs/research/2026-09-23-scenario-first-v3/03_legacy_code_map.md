---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, code-map, legacy-v3, scenario-first]
---

# 03 · 현행 Python V3 코드 지도 — 시나리오 우선 재설계용 (재사용 / 수정 / 폐기)

> 조사 = research/research-lead(opus) 읽기 전용. 경로 약칭 `…/` = `00_auto_trade/src/auto_trade/`. 범위 = `structure/`·`market_data/`(horizons·indicators·conditions·market_view·kinetics·builder·models)·`setup/`(geometry_primitives 포함)·`entry/`·`position/`·`execution/queue_model.py`·19무기 manifest/blueprint 트리거 선언·`app/loops/scan_loop.py`·`app/bootstrap.py`·`storage/candle_history.py`. detector 본문은 S·A·B만 읽음. 안전 판정(S0/S1) 아님.

## 결론
레벨 장부·구조 질의·04 관문·08 관리 부품은 대부분 재사용 가능. 문제는 **"어느 TF를 자로 쓰느냐"**: 손절·트레일·불타기는 15m 이하(관리는 3m)를 자로 쓰고, 목표는 무기 대부분이 TF를 거르지 않는다. D1은 정책·저장소 백필에는 있지만 스캔 스냅샷에 안 들어오고, W1·MO1은 정책 표에 행이 없어 넣는 순간 스냅샷 생성이 멈춘다.

## A-1. structure/ (레벨 장부)
| 부품 | 하는 일 | TF | 권고 |
|---|---|---|---|
| `build_level_book` `structure/book.py:445-669` | VPVR HVN·LVN·POC, SWING(H1+), NEAR(M1~M15), ROUND, naked POC 조립. 역할은 현재 mark 기준 위치(`:521-523,565`) | 스냅샷 TF | **수정** — TF 표 확장, 상태 필드 |
| `LEVEL_BOOK_STRUCTURAL_WINDOW_BARS` `book.py:50-62` | TF별 구조창 = `STRUCTURE[tf][1]` = 100봉(`market_data/horizons.py:197-199`): H1 ≈ 4.2일, H4 ≈ 16.7일 | M1~H4 | **수정** — D1+ 행. 100봉은 지도에 짧음 |
| SWING `structure/swing.py:146,150,257-316` | 확정 피벗 클러스터, `touch_count`·`rejection_count`·`held_direction`·`held_intact`, 뚫림 = 종가 2봉 | H1+(`book.py:65-69`) | **재사용**(핵심) |
| 극성 `swing.py:87-89,190-200` | 고점·저점 한 축 클러스터링, 마지막 되돌림 방향으로 바닥/천장 | 동일 | 재사용 |
| 교차 TF 병합 `book.py:365-425` | 같은 가격·종류 병합, 대표 = 느린 TF | 전체 | 재사용(D1이 대표가 됨) |
| NEAR `book.py:87-111,533-563`, `structure/models.py:187-208` | 저TF 단기 다중터치 | M1~M15 | 재사용(발화 레이어) |
| VPVR `structure/profile.py:342` | 240 bin, 수수료 폭 이하 창 abstain | 각 TF | 재사용 |
| naked POC `structure/naked_poc.py:135-188`, `book.py:644-651` | H1 봉으로 UTC 일 세션 POC 중 미방문 | D1 | 재사용(유일한 일봉성 레벨) |
| round `structure/round_grid.py:136` | 별도 파티션(`models.py:180-186`) | 전체 | 재사용(맥락) |
| 질의 `structure/query.py:171-184,191-222,386-418,421-466` | `nearest_support/resistance`, `structure_ahead`, `held_counter_levels`, `level_meets_min_timeframe`(`STRUCTURAL_MIN_TIMEFRAME=H1`, `:94`) | — | 재사용 |
| `Level`/`LevelEvidence` `models.py:76-155` | zone, uncertainty, `base_strength` n/(n+1)(`swing.py:99`) | — | **수정** — 상태·역할 이력 |

레벨 상태(터치→돌파→수용→리테스트) durable 상태기계: **확인한 범위에서 미발견**(범위 `structure/*.py`, `position/barrier_facts.py`, 검색어 `role_flip|polarity|flipped|retest`). 리테스트 판정은 B acceptance zone·`setup/geometry_primitives/pattern_retest.py`·`position/barrier_facts.py:394-401`에 흩어짐. 역할 전환 필드 없음 — 위치 재분류만(`position/payoff.py:634-640`, `B_breakout_day/blueprint.py:149-156`).

## A-2. market_data/ (추세·국면)
| 부품 | 하는 일 | TF | 권고 |
|---|---|---|---|
| `structure_direction` `market_view.py:364-392` | EMA20/50 순서 ∧ ATR 정규화 기울기 부호 둘 다 | 각 TF | **재사용** |
| `held_structure_direction` `market_view.py:395-418` | 직전 확정봉에서도 유지 = 전환 확정 | 동일 | 재사용 |
| `build_market_evidence_state` `market_view.py:115-251` | H4=structure/H1=context/M15=setup/M5=trigger 하드코딩(`:134-135`), `structure_reversed`(`:233-235`) | H4·H1·M15·M5 | **수정** — D1+ 역할 |
| `classify_market_conditions` `conditions.py:747-` | H1 ADX+Hurst → TREND/RANGE/TRANSITION/UNKNOWN(방향 없음), VOL_SHOCK 85/70 | H1 | 재사용(오버레이) |
| `resolve_bias` `market_view.py:542-` | BTC 기준 H1·H4 일치·RANGE 아님·H1 테이커 | H1·H4 | 재사용 |
| `build_trend_facts` `indicators.py:653-697` | EMA 스택·S/M/L 빗각 | 정책 TF | W1 들어오면 KeyError |
| `horizons.py` | `POLICY_TIMEFRAMES` = M1~H4 + D1(`:78-81`), W1·MO1 행 없음(`:26-27`) | — | **수정** |
| `kinetics.py:78-91` | 변화율 | M1·M5·M15·H1·H4 | D1 없음 |

시장 차원 성숙도·소진·HH/HL 분류기: 미발견(범위 `market_data/*`·`structure/*`, 검색어 `exhaust|maturit|climax|overextend|trend_age|swing_count|higher_high|lower_low|HH/HL|choch|bos`). 소진은 포지션 차원만(`position/soft_facts.py:11`, `position/signal_health.py:65`).

## A-3. setup/ (04 관문)
| 부품 | 하는 일 | 권고 |
|---|---|---|
| `build_hypothesis_set` `setup/materializer.py:112-232` | **무기 opinion에서** 가설(H4 방향 × H1 × 무기 방향, `:162-176`), 주문 게이트 아님 | **수정/대체** — 생성 입력을 지도로 |
| `update_hypothesis_weights` `setup/weights.py:323` | 새 정보만 움직이는 log-score, 반감기 1d·1w(`:136-146`), "NOT an order gate"(`:35-36`) | 재사용 |
| `materialize_scenario` `materializer.py:506-737` | 기하 검증 → 구조 스탑 → 사다리 → 위치 게이트 | 재사용(최종 관문), 입력 계약 수정 |
| `resolve_structural_stop` `geometry_primitives/structural_stop.py:334-429` | 받침 = 장부(H1+) ∨ 트리거 TF 피벗 중 가까운 쪽(`:404-408`); 버퍼 0.25·바닥 0.5·도달 3.0 ATR **트리거 TF**(`:89,98,116-126,375-380`) | **수정** — HTF 기준 |
| `nearest_target_clearing_cost` `structural_target.py:305-342` | 손익분기 넘는 최근접 | 재사용(원시) |
| `assess_structure_location` `setup/structure_location.py:339-485` | `no_room` = 첫 반대 구조가 `room_floor=max(비용하한, 0×stop)`보다 가까움(`:155,374-406`) | 재사용, `ROOM_FLOOR_MULTIPLE=0.0` 수정 후보 |
| `_build_management_charter` `materializer.py:447-503` | `thesis_atr` = 트리거 TF ATR, ADD 유닛 MR1/MOM2/CONT3, RANGE −1 | 수정 — 시나리오 TF |
| `_build_exit_policy` `materializer.py:353-410` | manifest style로 ExitStyle(`:394`) | **수정** — 카드가 결정 |
| `OpportunityArbiter` `setup/arbiter.py:103-244` | 순엣지 LCB 순위·heat 차감 | 재사용 |
| `LegSpec.execution_preference` `setup/models.py:468-501` | maker/taker 선언, 기본 AGGRESSIVE | 재사용 |
| `ManagementCharterSpec` `models.py:648-744` | `second_entry`·`breakeven_min_r=1.0`·`tp1_target`·`runner_policy` | 재사용(그릇) |

## A-4. entry/
`mark_inside_band_evaluator` `entry/trigger.py:104-120` · `_closed_reclaim_after_boundary` `:123-191`(leg TF 확정봉 되찾기) · 무효화 `entry/invalidation.py:267-300`(**leg.trigger.timeframe 종가**, decisive ATR `:303-344`, held 2봉) · `resolve_entry_execution` `entry/execution_policy.py:151-267`(AGGRESSIVE = taker, ADAPTIVE/PASSIVE = 측정 비용 비교 이길 때만 post-only) · `entry_region_verdict` `:280-330`. 1m 트리거 무기 0(트리거 TF 분포: 15m 다수, 5m BM3, 3m L4, 1h A).

## A-5. position/ (08 관리)
| 규칙 | 코드 | TF | 권고 |
|---|---|---|---|
| 불타기 | `position/adds.py:1-88,1334-1391` proof 0.5R + 얕은 되돌림 + 재개봉, 밴드 = 최신 **M3 스윙**~mark ∨ H1+ HVN | M3(`charter.py:166`) | 수정 |
| 사다리 2차 | `adds.py:781` `_ladder_dip_hold_resume`, M3 확인창(`:282`) | M3 | 재사용 |
| secondary | `position/secondary.py:1-90` 같은 방향 새 시나리오로 ADD | — | 재사용(생성형에 맞음) |
| 연속 돌파 불타기·여유 | `position/barrier_facts.py:340-461` VPVR_HVN, H1+(`:555,560`) | H1+ | 재사용 |
| BE | `position/payoff.py:1200-`, 구조 입증 BE `:485-536`, 유예 540s = M3 3봉(`:211`) | M3 | 재사용(규칙 변경) |
| 트레일 | `runner_trail_stop_outcome` `payoff.py:554-679` 앵커 = M3 스윙(k=2) ∨ H1+ HVN 중 타이트(`:644 max`), 버퍼 0.5×ATR(M3)×conviction×slack | M3+H1 | **수정** |
| no-retreat | `position/stops.py:27-50` | — | 재사용 |
| 부분익절 | `position/signal_exit.py:1-48`(신호 감쇠) · `barrier_facts.py:209-268`(TF 무필터 HVN 거부, M3 판정) | M3 | 수정 |
| 구조 반전 청산 | `position/disqualifiers.py:38-56` H1/H4 EMA 반전 2봉 = P1 전량 · H1 REVERSAL(`app/manage_execution.py:1065,2559`) | H1·H4 | 재사용(승격 분리) |
| 수명주기·conviction·outlook | `position/lifecycle.py:48-61` · `position/conviction.py:1-45`(H1, `evidence.py:116-119`) · `position/outlook.py:1-32` | — | 재사용 |
| playbook | `position/playbook.py:1-34` — 라이브 미주입(`app/bootstrap.py:791,816-823`), replay 전용 | — | 수정/폐기 판정 |

## A-6. execution/ maker 경로(존재 여부)
`execution/queue_model.py:1-34`(공개 aggTrades 대기열 체결 reducer) · `EntryExecutionRoute.PASSIVE_THEN_TAKER`(`entry/execution_policy.py:56-66`) · 배선 `app/entry_execution.py:3166-3231`. ADAPTIVE 9무기, PASSIVE_PREFERRED 0. 측정 통계 없으면 taker(`execution_policy.py:246-254`). 실제 maker 선택 빈도 미확인.

## B. 19무기 × 4시나리오
| 무기 | 폴더/style | ACTIVE | TF → 트리거 | 핵심 트리거 | 대응 |
|---|---|---|---|---|---|
| A_pullback_swing | trend_resume/swing | ACTIVE(`manifest.py:65`) | M15·H1 → 1h(`blueprint.py:251-256`) | SWING/근거리 지지 터치 후 1h 되찾기 | 롱 = 지지반등, 숏 = 저항 거부 |
| A5_htf_day_pullback | trend_resume/day | ACTIVE(`:69`) | M15·H1 → 15m | 1h EMA 정렬 + 15m EMA20 되돌림 돌파 | 지지반등(동적 EMA, 부분) |
| A6_breakdown_short_swing | trend_resume/swing | ACTIVE(`:95`) | M15·H1·H4 → 15m | 15m EMA 거부 후 종가 이탈 | 지지이탈 / 저항돌파(부분) |
| C2_bear_continuation_swing | trend_resume/swing | PASSIVE(`:64`) | M15 → 15m | 플래그·삼각 이탈 후 리테스트 | 지지이탈 / 저항돌파 |
| L3_trendline_bounce_day | trend_resume/day | PASSIVE(`:51`) | M15 → geometry TF | 추세선 밴드 거부 + 볼륨 | 지지반등(사선) |
| B_breakout_day | breakout/day | ACTIVE(`:50`) | M15 → 15m | SWING 돌파 수용 후 리테스트 | **저항돌파 / 지지이탈** |
| BM1_momentum_burst_scalp | breakout/scalp | PASSIVE(`:57`) | M15·H1 → 15m | 임펄스 후 되돌림 되찾기 | 해당없음 |
| BM2_vol_contraction_scalp | breakout/scalp | ACTIVE(`:63`) | M15·H1 → 15m | BB 스퀴즈 종가 돌파 + 볼륨 | 저항돌파 / 지지이탈(부분) |
| BM3_day5m_transition_day | breakout/day | PASSIVE(`:59`) | M5·H1 → 5m | Supertrend 전환 | 해당없음 |
| C1_topping_reversal_swing | breakout/swing | PASSIVE(`:66`) | M15 → 15m | 쌍봉·H&S·웻지 넥라인 이탈 리테스트 | 지지이탈(넥라인) |
| RF3_crowd_fade_scalp | crowding/scalp | ACTIVE(`:105`) | M15 → 15m | 군중-스마트머니 괴리 z + 테이커 반전 | 해당없음(증거) |
| RF4_funding_fade_scalp | crowding/scalp | PASSIVE(`:79`) | M15·H1 → 15m | 극단 펀딩 + 약한 1h 추세 | 해당없음(증거) |
| RF6_lsr_flat_funding_scalp | crowding/scalp | PASSIVE(`:72`) | M15·H1 → 15m | LSR 극단 + 펀딩 평탄 | 해당없음(증거) |
| L1_fvg_reclaim_day | failed_auction/day | ACTIVE(`:48`) | M15 → 15m | FVG 이탈 후 종가 되찾기 | 돌파실패 / 지지반등(부분) |
| S_sweep_reversal_swing | failed_auction/swing | ACTIVE(`:45`) | M15 → 15m | SWING·근거리 스윕(0.1~4%) 후 15m 되찾기(`detectors.py:50-83`) | **돌파실패(숏) / 지지반등(롱)** |
| L2_naked_poc_magnet_scalp | mean_reversion/scalp | PASSIVE(`:46`) | H1·M15 → 15m | 미방문 세션 POC 반전봉 | 해당없음 |
| L4_scalp3m_mr_scalp | mean_reversion/scalp | PASSIVE(`:50`) | M3 → 3m | 3m BB 외곽 거부 | 해당없음 |
| RF1_band_fade_scalp | mean_reversion/scalp | PASSIVE(`:67`) | M15/M5 | 켈트너/VWAP 2σ 재진입 | 해당없음 |
| R_gex_reversal_scalp | mean_reversion/day | PASSIVE(`:108`) | M15 → 15m | 만기 max-pain 핀 | 해당없음 |

ACTIVE 8 / PASSIVE 11(PASSIVE도 탐지는 돌고 04에서 멈춤, `materializer.py:548-549`). 수평 레벨로 4시나리오에 직접 대응 = **B·S·A**(전부 `LevelKind.SWING` 전용). 나머지 대응은 manifest `mechanism` 문구 해석.

## C. 레벨 장부를 D1/W1/MO1로 넓힐 때 막히는 지점
| # | 지점 | 근거 | D1 | W1 | MO1 |
|---|---|---|---|---|---|
| 1 | 스캔 TF 목록(무기 요구 + floor) | `app/loops/scan_loop.py:737-782` | 선언 무기 없음 → 스냅샷 없음 | 동일 | 동일 |
| 2 | 파생 지표가 모든 TF에 trend·flow 계산 | `market_data/builder.py:288-313` → `TREND_ANGLE[tf]`(`indicators.py:676`), `CVD_DIVERGENCE[tf]`(`:726`) | 통과 | KeyError | KeyError |
| 3 | 봉 길이 계약 | `market_data/models.py:307-334` | 86400 | 604800 | **없음** |
| 4 | 장부 구조창 표 | `book.py:50-62` | 행 없음 → 전체 시리즈(`:72-75`) | KeyError | 동일 |
| 5 | 피벗 k | `horizons.py:216-219` | 5 | 기본 2로 조용히 대체(`book.py:123-125`) | — |
| 6 | 요구 봉 수 | `horizons.py:337-373` | 빗각 L 540일 → 540봉 | 없음 | — |
| 7 | 캔들 저장소 | `storage/candle_history.py:74,548,560-580,1045`, 백필 TF = POLICY_TIMEFRAMES(D1 포함, `:1531`) | 3년 1245봉 백필 범위(실적재 미확인), 스냅샷은 안 읽음 | RETENTION KeyError | 동일 |
| 8 | 리플레이 데이터셋 | `research/replay/dataset.py:225-253` | 일 파티션 있음(기본 제외) | 404 | 동일 |
| 9 | frame_id 정체성 | `scan_loop.py:760-762`, `dataset.py:255-259` | TF 추가 = 기존 번들 거부 | — | — |
| 10 | 파급 | 무기 blueprint가 S/R을 종류 무관 순회(`models.py:192-196`) | D1 레벨이 11무기 TP 후보로 유입 | — | — |
| 11 | 근거 목록 고정 | `setup/weights.py:117-123`, `market_view.py:134-135` | `trend:1d` 추가 시 계약 테스트 동반 | — | — |

## D. 현행 손절·목표·불타기는 "작은 TF 기준"인가 — 예
- 손절 ATR = 트리거 TF(`structural_stop.py:375-380`), 도달 한계 3.0 ATR도 15m ATR 3배(`:116-126`). 받침 = 트리거 TF 피벗 ∨ H1+ 장부 중 가까운 쪽(`:404-408`, 보통 15m 피벗).
- 무효화 = 트리거 TF 봉(`invalidation.py:276`).
- 목표: H1+ 필터는 A5·A6·BM3만. RF3는 "TF 무필터 의도"(`RF3_crowd_fade_scalp/blueprint.py:246-247`). A·S는 근거리 레벨도 목표 후보(`A_pullback_swing/blueprint.py:171-183`).
- 관리 TF = M3 고정(`charter.py:166`, `bootstrap.py:208`): 트레일 앵커 M3 스윙 k=2(`payoff.py:624-626`, `:181`), 버퍼 ATR M3(`:602`), 불타기 밴드 M3(`adds.py:1377-1388`), 확인창 M3(`:282`).
- 예외(HTF): 구조 반전 청산 H1/H4(`disqualifiers.py:38-56`), conviction H1(`evidence.py:118-119`), 연속 돌파 여유 H1+ HVN(`barrier_facts.py:555,560`), A 트리거 1h.

## E. 미확인
`A_pullback_swing/manifest.py:63`("level's own TF") vs `blueprint.py:255`(고정 `"1h"`) 의도 · `query.py:90-91` 주석(H1 269/H4 155봉)은 낡음(현행 100봉) · D1 백필 실적재·maker 선택 빈도(원장 미조회) · 코인별 W1/MO1 이력 · 16개 detector 본문 · 미커밋 `storage/scenario_store.py`·미추적 SPEC 문서 · `build_hypothesis_set` 소비자 전수 추적은 안 함(주석 기준).
