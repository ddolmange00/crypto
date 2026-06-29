# 스타일별 게이트 분리 — 설계 문서 (2026-06-22)

> 대표님 지시: 단타/스윙(trade_style) 게이트 분리. **신호는 style 구분하나 일부 게이트/로직이 style 무시(통일)** → 단타 게이트가 스윙 신호를 막음(봇 ON 검증서 NEAR/ADA swing short가 rvol로 차단 확인). net 이득 검증 전이라도 **정확한 매매 흐름**이므로 설계로 진행(옳음은 설계로, [[feedback_design_first_data_last]]).
> SSOT = `engine/execute/execution/trade_style_policy.py`(3-tier: scalp/day/swing, `StyleSpec`). 후속 = `TF_STYLE_SR_REDESIGN.md`(2026-06-14 P0, style 결정 단일 owner 확립).
> 전수조사 = 4 researcher(진입게이트·risk·manage·execute/scenario), 본 문서 §2.

---

## 1. 원칙

- **style 소유 = 신호엔진**(signal.trade_style = horizon 의도). grade 와 직교(grade=leverage/risk_pct만).
- **게이트 분류**: ① *품질·안전* 게이트(liquidation_risk·quote_vol 절대유동성·kill_switch) = **style-blind 유지**(모든 style 동일). ② *타이밍·미시구조* 게이트(rvol event-momentum·orderflow align·spread·SEQ age) = **style-aware**(scalp 유지 / swing 완화·면제). ③ *geometry*(SL/TP/S-R TF/hold) = **style별 차등**.
- 수치는 0-A([[feedback_0a_research_consensus_not_guess]]): 직관 박기 금지. 기존 scalp/swing 셀 보간 + 'TBD-data P5 cohort' 주석(leverage_policy 선례).
- order-path(SL·sizing·게이트) 변경 = Codex `/codex-safety`+`/codex-quant` sign-off(codex_delegation §3).

---

## 2. 현황 맵 (전수조사 종합 — file:line)

### ✅ 이미 style-aware (분리됨)
| 영역 | file:line | 거동 |
|---|---|---|
| 신호 emit | 각 엔진 | scalp/day/swing 3-tier 정직 태깅 |
| TP policy | `risk/tp_policy.py:130` | `_SWING_POLICY if style in (swing,day) else _SCALP_POLICY` |
| leverage | `risk/leverage_policy.py:33-43` | (style,grade) 9셀, day 행 존재 |
| S/R zone TF | `trade_style_policy.py:51-56` `StyleSpec.sr_tfs` | scalp 1m/5m/15m · day 15m/1h · swing 4h/1d/1w |
| carry | 신호→scenario→queue→fire→executor→broker | 전구간 보존, 중간 scalp 고정 **폐기됨**(executor:810 resolve_trade_style) |
| pre_tp_trail | `manage/pre_tp_profit_trail.py:32-67` | swing/day vs scalp (trigger_r·atr_mult) |
| time-stop | `manage/triple_barrier.py:253-267` | SWING 1440 / DAY 240 / scalp 60 |
| fail-cooldown | `scenario_queue.py:170` | scalp15/day60/swing240 |

### ❌ style-blind / day-collapse (고칠 것)
| # | 영역 | file:line | 문제 | 범주 |
|---|---|---|---|---|
| **P0-1** | grade 임계·ATR geometry | `decide/grade/threshold_resolver.py:44,312-314` + `config/profiles/tier_thresholds.yaml` | `STYLES=("scalp","swing")` — **day 블록 0개** → day 신호가 grade_min·atr_sl/tp·RSI·vol_mult를 **scalp 셀**로 받음(silent collapse). 가장 광범위 | A |
| **P0-2** | SL 산출 | `execute/structural_stop.py:37-50` + `risk/stop_floor.py:50-58` | lookback 10·ATR버퍼 0.25·max 3%·floor 0.35% **전역 고정**. style 인자 자체 없음. 스윙=타이트 SL 조기청산([[feedback_early_exit_opportunity_cost]]). ⚠️ executor SL 스테이지(:569,616)가 style 결정(:810) **前** 실행 → 순서 변경 필요 | B |
| **P0-3** | SEQ age/RR | `risk/seq_quality.py:48-50,408` + `decide/grade/seq_thresholds.py:23-25` | age 2/5/15분·RR floor 단일. 호출(executor:561,1686) style 미전달 → 스윙이 15분에 Stale→QUEUE/SKIP 강등. docstring 자체 "단타 정밀도" | B |
| **P1-1** | alt_gate rvol/orderflow/spread | `decide/signal/alt_gate.py:306-427` | phase_2d 5체크 style-blind, swing 면제 0. `_phase_2d_min_rvol(side)` style 무시 ← **봇 ON서 발견** | B |
| **P1-2** | scenario TTL/runaway | `decide/scenario/scenario_queue.py:129-134` | `_ttl_min`=240·`_runaway_k`=1.5 글로벌. scalp 시나리오가 240분 churn | B |
| **P1-3** | adaptive_time_stop | `manage/adaptive_time_stop.py:101-126` | engine-only cap, trade_style 미참조 → style↔engine 불일치 시 오연장/절단 | B |
| **P1-4** | DAY tier 누락(manage) | `manage/exit_profile.py:56-59`(day 키 없음)·`style_manager.py:114,340`(promotion=SCALP만/pyramid=SWING만)·`config/settings.py:145`(day 파라미터 0) | DAY 포지션이 승격·추매·exit_profile에서 누락→중간 horizon 영구 방치 | A |
| **P2-1** | sizing | `risk/kelly_sizing.py:137`·`vol_target_sizing.py:86`·`risk_engine.py:554` | kelly/vol_target/risk_pct cap style-blind | B |
| **P2-2** | multi_tf 병합 | `decide/signal/multi_tf_confluence.py:99-177` | scalp+day 신호 side만으로 병합, 살아남는 style 우연 | B |
| **P2-3** | engine_profile.tf 불일치 | `decide/signal/engine_profile.py:181-223` | `EngineProfile.tf` ≠ emit trade_style(TrendPullback tf=day지만 emit scalp/swing) → 학습귀속 오라벨 | A |
| **P2-4** | action_executor horizon | `learn/ai_native/action_executor.py:599,610` | EXTEND→SWING/DOWNGRADE→SCALP, **day 타겟 없음** → day downgrade 시 scalp 변질 | A |

---

## 3. 근본 원인

1. **3-tier SSOT(StyleSpec) 미배선**: `sl_basis`(tight_atr/atr_struct/structural)·`max_hold`·`extend_cap` 가 정의만 되고 structural_stop/stop_floor/adaptive_time_stop/scenario가 **안 읽음**. 각자 자체 상수.
2. **2-tier collapse**: threshold_resolver·exit_profile·style_manager가 day 시절 이전 2-tier(scalp/swing) 구조 → day→scalp silent 강등.
3. **4 경쟁 표현**: signal.trade_style / EngineProfile.tf / threshold_resolver.STYLES / THESIS_DEFAULT — day 를 제각각 취급.

---

## 4. 구현 슬라이스 (우선순위 + 안전 게이트)

> 미러 스윕 방식: 슬라이스별 설계→구현→Codex→보완→pytest. 안전한 것(비 order-path) 먼저, order-path는 Codex 무겁게.

### S1 — SSOT 토대 + 가시화 (안전, Codex 불요)
- **collapse WARN 계측**: `threshold_resolver.normalize_style`·`exit_profile`이 day→scalp 강등 시 WARN 1줄(record-only) → 라이브 day 신호 빈도·영향 데이터 확보.
- **StyleSpec 소비 배선 준비**: 흩어진 hold-cap(triple_barrier·adaptive·STYLE_SPECS 3중) 정합 검증 테스트(단조성 scalp<day<swing).
- exit_profile `_STYLE_PROFILE`에 `"day"` 추가(기존 Day5m 프로필값, 신규 수치 0).

### S2 — 게이트 style-aware (Codex `/codex-quant`+`/codex-safety`)
- **threshold_resolver day 셀**(P0-1): `STYLES=(scalp,day,swing)` + yaml day 블록(scalp↔swing 보간, TBD-data). grade/leverage 양쪽 정합. **gate_policy = Codex 필수**, scalp/swing 셀 byte-identical 회귀 확인.
- **alt_gate style-aware**(P1-1): `_phase_2d_min_rvol(side, style)` → swing/day rvol·spread·orderflow 완화/면제. 품질게이트(liquidation/quote_vol) style-blind 유지.
- **SEQ style-aware**(P0-3): `compute_signal_health(..., trade_style)` age 창 style 배수(swing=×N 또는 bypass).

### S3 — SL 산출 style-aware (order-path, Codex 최우선·무겁게)
- structural_stop/stop_floor가 `StyleSpec.sl_basis` 소비(scalp tight_atr / swing structural). ⚠️ executor SL 스테이지를 style 결정(:810) 이후로 재배치 = **SL 좌표/부호 S0 회귀 위험** → `/codex-safety` 필수.

### S4 — DAY tier 완성 (order-path 일부, Codex)
- style_manager day promotion 경로(P1-4) · settings day 파라미터 · action_executor day 타겟 · scenario TTL style별(P1-2) · adaptive_time_stop style(P1-3).

### S5 — 잔여 (P2)
- sizing 차등(risk_pct_mult) · multi_tf 병합 style 그룹화 · engine_profile.tf 정합.

---

## 5. 안전 불변
- mainnet 실거래 차단·kill_switch·심볼제한 불가침.
- S2~S4 전부 order-path/gate_policy = Codex sign-off 게이트(S0 발견 시 즉시 차단).
- 수치=문헌/보간(0-A), 직관 박기 금지. net 이득 검증은 봇 ON cohort(Stage 2) — 단 구조 분리는 설계 정합이므로 데이터 전 진행.

---

## 6. 진행 로그
- 2026-06-22: 전수조사(4 researcher) + 본 설계 문서. 다음 = S1(토대·가시화) 착수.
- 2026-06-22 **S2-b alt_gate style-aware**(P1-1): phase-2D hard gate 의 타이밍/미시구조 게이트(rvol·orderflow·spread)에 단일 enforcement weight 도입 — `_PHASE_2D_TIMING_WEIGHT_DEFAULTS={scalp 1.0, day 0.5, swing 0.0}` + `_phase_2d_timing_weight(style)`(env override `CRYPTO_PHASE_2D_TIMING_WEIGHT_{SCALP|DAY|SWING}`, [0,1] clamp, unknown→scalp=가장 엄격 fail-safe). rvol/orderflow=floor×w(w=0→bypass), spread=ceiling÷w(w=0→면제). **scalp w=1 → byte-identical 회귀 무변**. 단조 scalp≥day≥swing(S1 안전망 원칙 정합). 0-A: rvol/orderflow/spread=장중 타이밍 확증(IMP-269 rvol short EV 0 + BOT_ON 정당 swing short 차단 MFE+1.89%), 보유 horizon↑ → 예측 지평↓. 품질·안전(quote_vol·liquidation·squeeze) style-blind 유지(tier_policy 는 자체 entry_score_min 으로 이미 style-aware).
  - **⭐ Codex /codex-quant xhigh S2 적발+수정**: phase-2D 만 면제하면 그 뒤 **legacy IMP-058 `small_alt_vol_gate`(rvol<3.0x, phase-2D 1.5x 보다 엄격)**가 swing 을 그대로 차단(=NEAR/ADA swing short 실제 차단 지점). → 동일 timing weight 를 legacy 게이트에도 적용(`_small_alt_vol_min_x *= _vol_timing_w` + `>0` 가드). S0/S1=0. S3 2건(테스트 env cleanup 누락·주석 부정확) 보완.
  - 검증: pytest 전체 EXIT=0(신규 8 style 테스트 포함). 커밋 `81fc7bd`.
- 2026-06-22 **S2-c SEQ age style-aware**(P0-3 부분): `seq_quality._age_score(age_min, trade_style)` 가 age 2/5/15분 창에 **StyleSpec.max_hold 배수** 적용(scalp 10/10=1.0 byte-identical / day 60/10=6.0 / swing 1440/10=144.0). `compute_signal_health(..., trade_style=None)` → None 이면 signal.trade_style 추출(executor _apply_seq_gate 무변경). 0-A: 배수=기존 SSOT(trade_style_policy.STYLE_SPECS) 소비(직관 박기 아님), staleness 허용도가 보유 horizon 에 비례. swing 15분 신호 Stale→QUEUE 강등(봇 ON 결함) 해소.
  - **범위 결정(§1 정합)**: 설계 §1 이 타이밍 게이트로 명시한 건 *SEQ age* 뿐 — RR floor 는 *품질* 게이트(reward/risk 는 horizon 무관)라 **style-blind 유지**(seq_thresholds 미변경). age 외 3축(drift '얇은추격'→QUEUE·momentum Broken→SKIP·RR abs floor)은 그대로 enforce → swing age 면제의 안전망.
  - Codex /codex-quant xhigh **clean S0/S1=0**, A~G 전부 rejected(144× 무한Fresh 우려 = swing 도 2160분에 Expired 로 반증, 다른 3축 enforce 확인). pytest 전체 EXIT=0(신규 6 SEQ 테스트 + 안전망 단조). 커밋 `7827222`.
- 2026-06-22 **S3 SL 산출 style-aware**(P0-2, order-path): structural_stop·stop_floor 가 `signal.trade_style` → `STYLE_SL_GEOMETRY`(SSOT) 배수 소비. scalp 그대로 / swing·day 더 깊은 lookback·넓은 buffer/cap·floor. **신규 `StyleSLGeometry(lookback_mult, width_mult)` + `get_style_sl_geometry`** (trade_style_policy.py). scalp (1.0,1.0)=byte-identical / day (2.0,1.5) / swing (4.0,2.0), TBD-data P5. structural: lookback `max(2,round(base×lookback_mult))`·buffer `×width_mult`·max_pct cap `×width_mult`(≥0.5 폭주만 0.49 클램프). stop_floor: floor `×width_mult`. widen-only·risk% 보존(executor qty 재계산)·fee_edge 심판·zone_scenario carve-out 전부 불변.
  - ⭐ **executor SL 스테이지 재배치 불요(설계 메모 정정)**: `resolve_trade_style(signal)`(:810)은 `signal.trade_style` 만 읽고 grade 무시 — style 은 신호엔진이 set 해 전구간 carry(executor:520 에서 이미 접근). 즉 SL 스테이지(:569,616) 시점에 style 이 이미 signal 에 존재 → SL 함수가 직접 read, 미상→scalp(타이트) 폴백, :810 fail-closed 가 garbage signal 차단 유지. **재배치 안 함 = SL 좌표 변경 0 = S0 회귀 회피**(Codex 확인: "재배치 안 한 쪽이 더 안전").
  - Codex /codex-safety xhigh **S0=0**(invalid-style 진입 허용 0·lookahead 0·kill/mainnet 누수 0·widen-only·부호·risk% 보존·zone carve-out 전부 확인). S3 1건(scalp max_pct env override (0.49,0.5) 시 byte-identical 깨짐) → 스케일 결과 ≥0.5 일 때만 클램프하도록 수정(scalp 절대 미조임). day/swing 수치=S2 uncertain(TBD-data P5, Stage2 튜닝). pytest 전체 EXIT=0(신규 4 SL 테스트 + 안전망). 커밋 `2f9cb8a`.
- 2026-06-22 **S4-a DAY tier 봉합 (non-SL-coordinate)**: ① **action_executor EXTEND/DOWNGRADE 한 칸 사다리**(P2-4) — 구식 2칸 점프(EXTEND→항상 swing / DOWNGRADE→항상 scalp = day 건너뜀·day→scalp 변질)를 신규 `step_style(current, direction)`(trade_style_policy SSOT, scalp↔day↔swing 한 칸) 로 교체. ② **scenario_queue `_ttl_min(style)`**(P1-2) — TTL 사다리 scalp 60/day 240/swing 1440(triple_barrier time-stop 근거), 미상→240(기존 default byte-identical), env=global override. `_runaway_k`는 ×R 정규화라 의도적 style-blind(§1). adaptive_time_stop·style_manager promotion/pyramid·settings 는 **S4-b**(order-path SL/TP·behavior-changing → 별 슬라이스).
  - Codex xhigh(learning_loop §6 + lifecycle) **S0=0**. ⭐ **Codex S1 적발**: `_ttl_min` env override 가 `_env_float` 검증(>0·finite) 누락 → `=0/-5/nan` 즉시 expiry·NaN 비교붕괴 → `v>0 and math.isfinite(v)` 가드 추가(invalid→사다리 폴백). ⭐ **Codex S2 적발(latent)**: `_submit_order` ADD/HEDGE 가 `str(position.trade_style)`='TradeStyle.DAY' → broker coerce 가 invalid→scalp 변질(day/swing 유실) → `coerce_to_valid_style(enum)`(=.value 'day' 추출)로 교체. S3(docstring/orchestrator 표시 2-tier 잔존) 갱신. Codex 재검수 S1/S2/S3 전부 resolved·새 S0/S1=0. pytest 전체 EXIT=0(신규 6 + 구식 5테스트 사다리 갱신). 커밋 `3aa7fb0`.
- 2026-06-22 **S4-b DAY tier 완성 (order-path)**: ① **style_manager check_promotion** `!=SCALP` → `not in (SCALP,DAY)` (DAY 도 SWING 승격, promote_to_swing geometry·임계 day 공유=새 숫자0, 순수 additive). ② **check_pyramid** `!=SWING` → `not in (SWING,DAY)` (DAY 도 추매, swing_pyramid_* 공유). ③ **adaptive_time_stop** `evaluate_time_stop_extension(..., trade_style=None)` 추가 — `cap=min(engine_cap, StyleSpec.extend_cap_min)`(scalp 0/day 240/swing 1440, 연장을 *줄이기만*·None→engine-only backward compat). 호출 position_monitor:520 에 trade_style 전달. settings day 전용 파라미터=미추가(day 가 scalp/swing 임계 재사용, day 전용값 P5 deferred).
  - Codex /codex-safety xhigh **S0=0**(promotion additive·재승격 무한루프 차단·SL no-retreat·TP2 geometry·cap min 단방향·backward compat 전부 확인). ⭐ **Codex S2 적발(S4-a 동일 패턴 재발)**: position_monitor OrderRequest 3곳(exit 1351·partial 1640·**pyramid 1767**)이 `str(position.trade_style)`='TradeStyle.DAY' → tier threshold resolver scalp 변질(DAY 추매 신규 허용으로 노출 확대) → 전부 `coerce_to_valid_style` 교체. S3(promotion 로그 SCALP 고정 → `_from_style` 캡처로 DAY→SWING 정확). exit_route_prior trade_style 전달은 **revert**(record-only archetype-vs-generic 비교 목적이라 style bound 부적합, live 경로만 유지). Codex 재검수 전부 resolved·새 S0/S1=0. pytest 전체 EXIT=0(신규 8: promotion/pyramid day 4 + ATS style bound 4). 커밋 `5993e88`.
- 2026-06-22 **S5 잔여(P2) — 정밀조사 + Codex 적대검증 후 결론**: 3건 모두 file:line 조사 + Codex REFUTE 시도. 결과:
  - **P2-1 sizing**: risk_pct(`max_risk_per_trade_pct`)·vol_target(`snapshot.vol_state` 기반) = **style-blind 가 옳음(Codex UPHELD)** — risk_pct=equity-risk 정규화 상수, horizon 차등은 이미 leverage_policy(style×grade) + S3 SL geometry 가 반영(이중계산 회피); vol_target=market vol regime(horizon 직교). **kelly = Codex REFUTE(S2)**: `compute_kelly_size` 가 `signal_name`만 keyed, Breakdown/TrendPullback 이 같은 엔진명으로 scalp~swing 동적 emit → R-history 가 style 혼합 pooling = sizing EV 오염 가능. **단 즉시 미구현(=후속 슬라이스)**: `pnl_r_history`=plain list[float](style 미부착)·`CleanPosition` 에 trade_style 필드 없음 → 수정=reconstructor+history builder+executor+kelly 다층 learning_loop §6 데이터파이프라인 변경(+ (engine,style) 분할 시 min_sample starve → engine-pool 폴백 설계 필요). 봇 OFF 라 kelly 데이터 무축적 = 즉시이득 0. → §backlog 등재 + chip spawn.
  - **P2-2 multi_tf_confluence**: `combine_multi_tf_signals` side-only 병합, 유일 소비자=`shadow_preset_runtime`(ledger-only shadow, **live order 경로 아님**, Codex 확인) → base_sig=max(score) 로 style 섞임. **Codex REFUTE(S3, shadow analytics 한정)** — preset A/B shadow 통계만 영향. → §backlog 등재(저우선).
  - **P2-3 engine_profile.tf**: **UPHELD(Codex)** — `.tf` 유일 read(engine_profile.py:1329)는 evidence-independence(measurement-TF dedup)용이고 실제 grouping 은 `_group_of(engine)`; 학습 귀속은 data_rollup.py:101 이 *실제* `r['trade_style']` 로 키잉 → 정적 tf 오라벨 **없음**. 회귀 가드 테스트 추가(`test_s5_learning_attribution_partitions_by_trade_style`).
  - 검증: pytest 전체 EXIT=0(신규 1 가드). 커밋 = (아래). **campaign 코어(style-aware GATES S1~S4) 완료** — S5 는 잔여 P2 가 대부분 correct-by-design 으로 판명, 진짜 S2/S3 2건은 §backlog 추적.

- 2026-06-30 **§d phase-fit (style×regime SIZE 모듈레이션) — 캠페인 완성**: STYLE_SEPARATION 은 게이트/SL/
  time-stop/persona 를 style-aware 로 분리했으나 *style×regime SIZE 차등*(deep-spec §d "regime room")이 미배선
  이었음. 신규 `engine/execute/execution/style_regime_size.py` `style_regime_size_factor(trade_style, snapshot)`:
  classify_regime_cell 의 **vol 차원(trend=expansion / chop=accumulation)** 으로 phase-mismatch 셀만 **down-only**
  축소 — scalp×expansion→0.75(추세 fade 자멸), swing×accumulation→0.75(횡보 churn), home/day/unknown→1.0(no-op).
  executor `_compute_combined_mult` 에 9번째 factor 로 곱(clamp 前). 0-A: Upper Hand Lab phase-specific-risk-rules
  (deep-spec §d). 불변식: down-only(clamp[0.3,1.0], >1 거부=위험증가 불가)·방향 veto 아님(size만)·기존 regime-keyed
  threshold(bias on/neutral/off=direction축)와 **비중복**(§d=ADX vol축). env=CRYPTO_STYLE_REGIME_*. 수치=Stage-1
  prior, Stage-2 cohort 정합. 테스트 10(매핑/clamp/no-op/fail-soft). 2-lens 검수. 커밋=(아래).
  → **STYLE_SEPARATION 캠페인 = S1~S5 + §d 전부 완료. style 차등 미완/하드코딩 단일경로 0.**

## 7. Backlog (S5 후속 — 봇 ON cohort/별 슬라이스)
- ✅ **[S2] kelly style-partition**(P2-1) **구현 완료(S5-kelly 슬라이스, 2026-06-22)**: `compute_kelly_size`/R-history 가 (signal, trade_style) keyed. 5-layer:
  ① `CleanPosition.trade_style` 필드 + reconstruct 가 `opener.trade_style` carry(미계측→"", style-blind pool).
  ② `_r_history_from_positions(..., trade_style)`: (engine,style) cell ≥ `kelly_min_sample()` → style-only R, 미달 → engine-pool 폴백(starve 회피, style 필터는 limit 절단 *前*). style None/"" → byte-identical.
  ③ `get_pnl_r_history_by_signal`(module+instance) + `pipeline.kelly_history_for`/`_fire_scenario_order` 가 `signal.trade_style` 전달.
  ④ `compute_kelly_size(..., trade_style)` = reason 라벨만(수식 무영향), executor:1880 호출부 전달.
  ⑤ enum-safe `_norm_trade_style`(`.value` 추출 — `TradeStyle.X` mis-bucket 차단, Codex S2).
  검증: pytest 전체 EXIT=0(신규 7 style-partition 테스트 + scenario_pipeline mock 갱신). risk_pct·vol_target = style-blind 유지(불변). Codex /codex-review+/codex-quant xhigh(learning_loop §6) **S0/S1=0**, 적대 REFUTE(byte-identical/starve/fallback/lookahead/dataclass) 전부 기각, S2(enum)+S3×2(reason tag·limit 회귀가드) 적발→즉시 보완→재검수 resolved. **봇 ON 후 데이터로 per-style EV 검증**(현재 kelly 데이터 무축적=즉시이득 0).
- ✅ **[S3] multi_tf shadow base_sig**(P2-2) **종결(2026-06-30, correct-by-design)**: `combine_multi_tf_signals`
  side-only 병합의 유일 소비자 = `shadow_preset_runtime`(ledger-only shadow A/B 통계, **live order 경로 아님** —
  S5 Codex 확인). 즉 *live 매매엔 미영향* = "style 차등 미완"이 아니라 shadow-analytics 한정 정밀도 이슈. live
  진입은 zone_scenario(scenario_type)·persona·trade_style·grade 로 이미 style-aware. → **live 미완 0, 본 항목은
  shadow 분석 정밀화 Stage-2 로 격하**(봇 ON preset A/B 통계 쓸 때 재검). campaign 완성에 blocking 아님.
