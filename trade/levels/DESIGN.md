---
type: design
status: active
updated: 2026-07-11
component: levels
campaign: trade-rebuild Wave 1
tags: [crypto, levels, sr, fibonacci, vwap, liquidation, trendline, stop, tp, ssot]
basis: [whitepaper/02_levels.md, flow_V2/02_levels/plan.md, flow_V2/02_levels/research.md]
---

# trade/levels — 살아있는 설계 (living map)

> **이 폴더가 답하는 유일 질문:** "이 가격 좌표(지지·저항·되돌림·전고저·손절·익절)는 **얼마**이고 **왜**인가?"
> 순수 계산 SSOT — 방향 판단·진입 결정은 하지 않는다(그건 03_strategy·04_entry). 모든 소비처는 좌표를
> 여기서만 가져간다(로컬 재계산 금지, 불변식 I8).
>
> 이 문서 = **현재 코드의 지도**(설계 이론·문헌 근거는 `whitepaper/02_levels.md`, 조사·판정은
> `flow_V2/02_levels/{research,plan}.md` 로 위임 — 여기서 재복사하지 않는다). 코드가 바뀌면 이 지도를 갱신한다.

## 데이터 흐름 (실코드 file 기준)

```
sources/*  (레벨 후보 생산자 — 1 기준점 = 1 파일; 공통 계약 candles→[RawLevel])
   swing · volume_profile · fib · key · round_number        ─┐  수평 SR family
   vwap(⭐신규) · liquidation(⭐신규)                          ├─→ api.build_tf_levels
   trendline(⭐신규, 사선 — SR 편입 안 함)                     ─┘     └ _cluster(병합) → _measure_touch → role → GradedZone
                                                                        └→ api.build_sr_map → SRLevelMap
                                                                        └→ api.select_style_sr / select_directional_sr / select_significant_sr
                                                                        └→ api.mtf_confluence_mult (cross-TF 합류 승수)
   api(SRLevelMap) ─→ 소비:
        · engine/observe/analysis/zone_scenario.py   (최대 소비자 — 진입 좌표 enter1/enter2/sl/tp)   ← Wave 2 소속
        · engine/decide/signal/engine_profile.py     (강도 emit → cluster → tilt) · btc_multitf_state.py
   cluster(강도 합성, 구 zone_score) ─→ engine_profile: zstr_{sup,res}_strength 2필드 → entry_evidence.apply_evidence_tilt (order-path ±5)
   stops(SL floor/structural) ─→ executor(structural→floor 순서) · pre_tp_profit_trail(트레일)
   targets(TP 정책/exit_depth) ─→ simulator(백테 tp_policy) · engine_profile(exit_depth record-only)
   basis(SL 정직 라벨) ─→ engine_profile(귀속) · scan_helpers · stops(floor 재스탬프) · engine_roster(pin)
```

- primitives(`find_swing_highs/lows`·`wilder_atr`)는 **engine/observe/analysis** 에 잔류(레벨 밖 다수 엔진 공용,
  Wave 5 처리) — trade/levels→engine 상향 import는 **실측 9개 모듈**(indicators·technical·grade·effective_breadth·
  entry_quality·volume_profile·trade_style_policy·chart_patterns base·liquidation_gate; deep-review S3
  upward-import-understated 정정 2026-07-11). 후속 wave 이주 때마다 이 목록이 줄어드는 것이 정상 방향.

## 소스 표 (sources/ 8파일)

각 임계 근거 라벨: `[문헌]`=peer/practitioner 문헌 · `[실측]`=본 프로젝트 백테/paper 도출 · `[미검증]`=prior(load-bearing 금지).

| 소스 | ①무엇을 보나(입력) | ②어떻게 만드나(알고리즘·핵심임계) | ③무엇이 나오나(출력) | ④누가 쓰나(배선) | ⑤등급 |
|---|---|---|---|---|---|
| `swing.py`<br>`raw_swing_levels` | TF별 확정봉 highs/lows + ATR | multi-scale fractal `find_swing_highs/lows` scale∈{2,3,5}`[미검증]` · prominence=(극값−±10봉 반대극값)/ATR | `[(price,"swing",prom_atr)]` | api.build_tf_levels → SRLevelMap → zone_scenario/engine_profile | **T1** 프랙탈 구조 메커니즘. Park-Irwin 미통과 |
| `volume_profile.py`<br>`raw_volume_profile_levels` | 그 TF 캔들 | `compute_volume_profile(buckets=20)`→ POC/VAH/VAL | `[(price,"vpvr",0.0)]` | 동일 SR map 경로 | **T2** 거래량 노드(구조 개연·비용후 edge 미검증). 미통과 |
| `fib.py`<br>`raw_fib_levels` | 캔들(lookback≤60), swing(3,3) | golden pocket 0.5~0.618`[문헌 PDF §3.3]` — `golden_pocket_low/high`=property(호출 아님) | `[(price,"fib",0.0)]` | 동일 SR map + fibonacci_pullback_signal·leg2_placement(detect_fib_levels) | **T3** folklore(DeepSupp 0.449 하위·peer 부정). 미통과 |
| `key.py`<br>`analyze_key_levels` | current_price · candles_1d(≥2→PDH/PDL, ≥7→PWH/PWL) · candles_1h(옵션 intraday) | PDH/PDL=어제 봉`[-2]`(str4) · PWH/PWL=`[-8:-1]` 7봉 max/min(str5) · 1h 스윙(find_swing 2,2,**strict=False**, str2) · round · ±10%`[미검증]` 필터 | `KeyLevelsReport`(levels·nearest·at_support/resistance·confluence_bonus) | api._raw_aux_levels(1d/1w) → SR map; **support_resistance_gate(strength≥4 load-bearing)**·support_dip_long_signal·render_trade_charts | **T1** 기관 참조(PDH/PDL·PWH/PWL). 미통과 |
| `round_number.py`<br>`find_round_numbers` | price · count=3 | step=max(10^(자릿수−2),100)`[미검증 floor]` · base±count 스텝 · ±10% 필터 | `[KeyLevel(round_number,str2)]` | key.analyze_key_levels 가 호출 → SR map | **T1** Osler 2000 주문 클러스터. 미통과 |
| `vwap.py`<br>`compute_anchored_vwaps` ⭐신규 | 확정봉 캔들 + ATR · datetime ts(week_open용) | deterministic anchor(discretionary 금지): 최대 prominence 스윙 고/저(find_swing 3,3)·주 경계(월 00:00 UTC)·거래량 top-1 → 각 anchor부터 Σ(typical×vol)/Σvol. 파라미터 전부 `[미검증]` | `List[AVWAPLevel]`(price·anchor_kind·anchor_ts·bars_since) | **소비 예정 = Wave 2**(VWAPReclaim 강화 / AVWAP reclaim 전략 신설). 현 라이브 소비자 0 — SR family 편입 안 함(ⓑ층위 게이트 후) | **T1 조건부**(anchor 규칙 고정 시). 미통과 |
| `liquidation.py`<br>`project_liq_clusters` ⭐신규 | symbol · mark · open_interest(유효성 게이트) · funding_rate | A계열 전방투영: 레버리지 버킷{5,10,25,50,100,125}`[미검증 균등가중]`별 `estimate_isolated_liquidation_price`(risk SSOT 재사용) + funding 방향편향(gain 50·cap 0.5)`[미검증]` | `List[LiqCluster]`(price·side·leverage·weight) | **소비 예정 = Wave 2**(LiquidationRecover·Tier1LiquidationReentry 레벨 컨텍스트). 현 라이브 소비자 0. SR 편입/단독 anchor 금지 | **T2 score-only**(추정모델·B계열 undercount). 미통과 |
| `trendline.py`<br>`detect_trendlines` ⭐신규 | 확정봉 캔들 + tf + ATR | log(price) 공간 스윙 피벗(find_swing 3,3) → 제약 slope 최적화(비관통, 격자 41스텝`[미검증]`) → 독립터치≥3`[folklore]` tol=0.5×ATR`[미검증]` | `List[Trendline]`(kind·slope·intercept·touches·current_value·value_at()) | **S7 `TrendlineBounce`**(engine/decide/signal/trendline_bounce_signal.py) — **라이브 배선 완료**(engine native 좌표). GradedZone 편입 금지(사선·동적) | **T3** folklore(Yıldırım 2019 부정). 미통과 |

## 파이프라인 표 (병합·강도·SL/TP·라벨)

| 모듈 | ①입력 | ②알고리즘·핵심임계 | ③출력 | ④누가 쓰나(배선) | ⑤등급/성격 |
|---|---|---|---|---|---|
| `api.py`<br>build/select | snapshot·SRLevelMap | `_cluster` 이중조건 병합(gap≤merge_tol=min(0.5×ATR,0.4%mark) ∧ 누적폭≤1.0×ATR) → touch(band±0.25×ATR) → center 단일 라우팅 → squeeze-reject(gap≤fee_floor=2×왕복taker×mark) · mtf 승수=min(1.6,1+0.15n) | `SRLevelMap`·`StyleSR`·`float 승수` | zone_scenario·engine_profile·btc_multitf_state·scripts | 좌표 SSOT(공통 anchor 층위 ⓑ) |
| `cluster.py`<br>(구 zone_score) | GradedZone·vol_ref·ZoneScoreContext | 6 feature 정규화(prominence 임계앵커·retest 역U peak3·family/5·recency exp(−age/τ)·width·volume log) → strength=q_base·(1+s_conf)·mtf·(1+approach). 가중치=`_BASE_PRIOR_WEIGHTS`{s_vol .35/retest .25/prom .20/recency .20}`[문헌 prior, IC-reweightable]`. **grade_zones 프룬됨(S4)** | `ZoneFeatures`·`ZoneStrength` | engine_profile → `zstr_{sup,res}_strength` 2필드 emit → entry_evidence.apply_evidence_tilt(**order-path ±5**) + offline 스크립트 | 강도 합성층 ⓑ — 신규 게이트 배선 = M3/M4 후 |
| `stops.py`<br>(구 stop_floor+structural_stop) | signal(frozen)·ATR·candles | stop_floor=max(orig, `[실측 P1]`0.35%×width_mult×entry [,atr_mult×atr]) widen-only + **zone carve-out**(sl_basis=="zone_scenario"→no-op) · structural=swing_extreme(n봉)∓ATR×0.25 buffer, cap 3%, widen-only, RR 보존 | `(signal,detail)`·trail candidate | executor(**structural→floor 순서**)·pre_tp_profit_trail | ⚠️review_priority=stop_loss_logic. 40엔진 통합=M7(범위 밖) |
| `targets.py`<br>(구 tp_policy+exit_depth) | grade·trade_style / entry·sl·tp1·side·zone_map | TP 정책 테이블(scalp/swing × A+/A/B `[문헌 Donchian]`, day→swing) · exit_depth=tp1_r vs room_fav_r 분류(tol 0.20) | `TPPolicy` · tp_vs_structure dict | ⚠️**resolve_tp_policy=백테 simulator 전용(H-1)** · exit_depth=engine_profile record-only | TP geometry — 백테-라이브 발산 정직기록 |
| `basis.py`<br>(구 sl_basis_registry) | engine_name·persona_applied·kind | 순수 dict 라벨(40+엔진) · last-writer 체인(native→persona→llm→floor→structural→zone_scenario) · `"zone_scenario"`=carve-out 트리거 키 | basis 문자열("" =미상) | engine_profile(귀속)·scan_helpers·stops(재스탬프)·engine_roster(test_engine_roster pin) | ⚠️learning_loop 검수 대상 |

## 보존 불변식 (research §A ⭐ 승계 — 미래 수정자가 깨면 회귀)

- **api / SR 병합·선택(A-1)**: ①center 단일 라우팅(straddle 이중계상 폐기) ②`_cluster` 이중조건(chain-merge megaband 차단) ③squeeze fee_floor(구 0.4% 고정=scalp 100% 사멸; atr_floor 의도적 제거) ④select_style_sr 비교차 선택(sup hi<mark·res lo>mark) ⑤GradedZone.density property 별칭 ⑥fib golden_pocket **property 접근**(구판 함수호출 TypeError→except:pass 삼킴 봉합) ⑦aux except:pass 3곳 fail-open ⑧전 구조 frozen.
- **key(A-2)**: strict=False(관대 tie — sr/fib 와 다름) · PWH/PWL `[-8:-1]` off-by-one · strength 소비처마다 갈림(sr_levels 무시 vs gate load-bearing).
- **fib(A-3)**: property 접근 · levels dict key=float(0.618) · `swing_high<=swing_low→None` 가드 · frozen.
- **primitives(A-4)**: `find_swing` strict 파라미터가 소비처 3곳에서 다름(스윙 이원화 방지 수렴점) — 쪼개면 재이원화.
- **cluster(A-5)**: None=결측(0 위장 금지, honest-cap full Σw) · `_norm_width` NaN→0.0 · `_wt` 비음수 · noisy-OR 이중카운트 차단 · retest 역U(peak=3) · dead τ "2h" 제거됨.
- **stops(A-7/A-9)**: zone carve-out 3지점 · widen-only 양방향 · style-aware(미상→scalp ×1.0 byte-identical) · `_swing_extreme` 진입/트레일 공용 SSOT(쪼개면 이원화) · cap 0.5 폭주가드 · frozen replace fail-safe · **executor 순서 structural→floor**(뒤집으면 회귀).
- **targets(A-8)**: day→swing 테이블(조기절단 방지) · Donchian ratchet(long=max(cur,min(lows[-n:]))).
- **basis(A-10)**: last-writer 체인 · `"zone_scenario"` 문자열=전 carve-out 트리거 키(변경 시 동시 회귀) · 비활성/미등록→"" · 엔진 SL 수식 변경 시 표 동시 갱신.
- 신규 소스 3종(vwap/liquidation/trendline): 확정봉 only(lookahead-free — 피벗 right-confirmation + 상류 forming-drop) · SR family 편입 안 함(vwap/liq는 Wave 2 배선, trendline은 engine native).

## 정직 기록 (백테-라이브 발산·order-path 잠재결합)

- **H-1** (CONFIRMED): `resolve_tp_policy` 의 라이브 소비자 없음 — grade×style TP1 차등·Donchian 트레일은 **백테 simulator 에만** 존재. position_monitor 는 `settings.scalp/swing_tp1_qty_pct` 직접 사용. 라이브 배선 판정 = **Wave 3(06_manage)**. (백서 02 §1.7 "position_monitor 소비" 서술은 반증됨.)
- **H-7** (RESOLVED W2-S7, 4ecc717): TP2 좌표(`tp±0.5×|tp−anchor|`)가 좌표 SSOT `trade/strategy/scenario/zone_scenario.py`(`compute_tp2`·`_TP2_EXTENSION=0.5`)로 이관 — **enter1 앵커**(구 fire-mark 앵커에서 전환; 오프라인 505 fire 실측이 research 방향예측 반증 = 좁아짐 441/넓어짐 18/동일 46 + 구 앵커 불변식 위반 9건 제거 + sim/라이브 앵커 통일). fire.py 는 `ZoneScenario.tp2` 직접 소비(구 큐 레코드만 fire-mark 폴백). (백서 02 §H-7 서술 = 이관 완료.)
- **H-9** (CONFIRMED, S4 반증): `zstr_sup/res_strength` 2필드는 record-only 가 아니라 `apply_evidence_tilt`(env 기본 ON)가 소비해 `analysis_score ±5 tilt` = **order-path load-bearing**(fire/grade 반영). tilt 유지 vs de-wire 판정 = **D4-b**(M3 AUC 게이트 선행). 나머지 42필드(zf_* 전부 + 비-strength zstr_*)는 진짜 record-only → S4 에서 상시 emit 프룬.
- **신규 소스 파라미터 전부 미검증 prior**: vwap/liquidation/trendline 의 상수(스윙 폭·터치 임계·tol·버킷 가중·funding gain 등)는 문헌 표준 부재 또는 peer 부정 → **load-bearing 금지**. Park-Irwin 3관문(비용·OOS·랜덤레벨 대조)으로 자체 확정 전까지 강도 가산 금지(현재 trendline만 engine native 전략으로 라이브, 나쁘면 전략 OFF).

## 후속 게이트 상태 (Wave 1 범위 밖 — 전부 대기)

| 게이트 | 무엇 | 상태 | 해제 조건 |
|---|---|---|---|
| **M3** | Park-Irwin harness(비용·OOS·랜덤레벨 대조) | 대기 | F2 백테 패리티 선결(캠페인 병행 트랙) |
| **M4** | AUC 측정 게이트 — zstr tilt 정당성(D4-b) | 대기 | M3 harness 가동 후 오프라인 측정 |
| **M5** | T3-only anchor 자격 박탈 | 대기 | M3 통과 후 |
| **M6** | 계단식 room(다단 반대구조) | 대기 | M3 통과 후 |
| **M7** | SL geometry 40엔진 통합(백서 결정3) | 대기 | M3 통과 + F1 정합 선결(최대 위험) |

> 상세 이론·문헌 근거 = `whitepaper/02_levels.md` · 조사·설계 판정 = `flow_V2/02_levels/{research,plan}.md`.
> 구 `flow/03_levels/` 3파일은 2026-07-11 tombstone(이 문서 + flow_V2/02_levels/ 로 승계).
