# 매매 파이프라인 3단계 모듈화 + 중복 통합 + 최적화 계획 (PIPELINE_RESTRUCTURE)

> 작성: 2026-06-13 (주인님 지시: "관찰/진입/관리 큰 단위로 알고리즘 분리, '진입부분 검수' 하면 딱 그 부분만 검수 가능하게, on/off 로 겹치는 함수들은 더 최근/더 좋은 것으로 통합, 각 함수 최적화 전 조사해서 더 좋은 아이디어 제시 — 계획 먼저")
> 근거: 병렬 researcher 4기 전수 지도 (관찰 a2a8650 / 진입 abc5d27 / 관리 a267658 / 횡단 a416f83). 모든 file:line 은 2026-06-13 워킹트리 기준.
> 관계: `TRADING_SYSTEM_REDESIGN_BLUEPRINT.md` 와 상보 — 블루프린트는 *무엇을 매매할지*(전략), 본 계획은 *코드를 어떻게 조직할지*(구조). 충돌 시 블루프린트 Stage 2(상태 SSOT) 방향과 정합하게 설계했다.

---

## 0. 현재 상태 진단 (왜 검수가 안 되는가)

| 근본 문제 | 실측 |
|---|---|
| 거대 단일함수 | `Executor._execute_signal_locked` **~1,354줄**(executor.py:239→1593, 파일의 73%) / `_run_scan_once_impl` **~1,288줄**(bot.py:2206→3494) / `PositionMonitor.check_and_act` **~953줄**(position_monitor.py:193→1146) / `_build_decision_context` ~366줄(engine_profile.py:486→852) |
| 단계 혼재 | bot.py 한 함수 안에 관찰(스캔·컨텍스트)과 진입(게이트 A1~A16)이 섞임 → "진입만 검수"가 물리적으로 불가능 |
| 같은 주제 복수 구현 | regime 6경로, 트레일 3벌, RUNNER 판정 4벌, R:R 계산 4중, SL 이동 트리거 6벌, rvol 정의 6곳+, env 파서 ~130곳, atomic write 20곳 |
| 죽은 코드 | kelly.py·signal_cooldown·conviction_sizer(전부 tests 만 소비), btc_fast_sl(producer 부재+OFF), market_session(소비자 0), dead 플래그 2개 |
| 진입 경로 5개 게이트 비대칭 | scan(full) vs WS 1m·Tier1(snapshot=None → 품질게이트 자동 skip) vs main.py --once(게이트 전무) vs ladder leg2(RiskEngine 만) vs scenario(full) |
| 학습 원장 구멍 | LLM FULL/PARTIAL_EXIT 와 event_reducer 청산이 **trade_logger close 레코드를 안 만듦** → 학습 net-R 재구성에서 이 청산이 빠짐 |

---

## 1. 목표 아키텍처 — 3 스테이지 + 2 횡단 평면

```
engine/
  pipeline/                       ← 신설: 스테이지 오케스트레이션만 (로직 0)
    observation.py                  스캔→컨텍스트→엔진평가→후보선정 (현재 bot.py:2206~2776)
    entry.py                        게이트체인→사이징→발주 위임 (현재 bot.py:2781~3474 + executor 진입부)
    management.py                   틱 관리 오케스트레이션 (현재 check_and_act 골격)
  observation/  (기존 scanner/ + analysis/ 유지, 경계만 강제)
  execution/entry/                ← 신설: 진입 전용 패키지 (§3)
  execution/exits/                ← 신설: 관리/청산 전용 패키지 (§4)
  observe/                        ← 신설: 계측 평면 (record-only contributor 들) (§5)
  common/                         ← 신설: env 파서·atomic IO·indicators 단일화 (§6)
```

검수 명령 매핑(목표): "진입 검수" = `engine/execution/entry/ + engine/risk/risk_engine.py` 만 읽으면 닫힘. "관찰 검수" = `engine/pipeline/observation.py + scanner/ + analysis/`. "관리 검수" = `engine/execution/exits/ + ai_native/`.

**불변 원칙**: ① 전 단계 행동 무변경 리팩터(이동+위임)가 기본 — 각 단계 완료 시 회귀 4,800+ 전수 PASS ② 실거래 차단·kill_switch chokepoint(`evaluate_order` 단일 관문, 진입 5경로 전부 통과 확인됨) 구조 절대 유지 ③ codex_required 영역(executor/risk/청산/학습)은 단계마다 Codex 교차.

---

## 2. Phase R0 — 안전망 먼저 (리팩터 ground truth, ~반나절)

리팩터 등가성을 증명할 기준선이 없으면 "이동했는데 같은가"를 말할 수 없다.

- **R0-1 경로×게이트 매트릭스 pin 테스트**: 진입 5경로(scan/WS/Tier1/leg2/scenario) × 게이트(B0~B32) 현재 커버리지를 테스트로 고정. (진입 지도 ③표가 스펙.)
- **R0-2 cap 공식 3사이트 동치 property test**: `_position_size`(executor.py:1849-1861) ↔ RiskEngine `_evaluate_entry`(:515-540) ↔ leg2 pre-clip(executor.py:1712-1737) — 동일 입력→동일 cap 검증(현재 주석 동기 의존 = 드리프트 위험 S2).
- **R0-3 청산 reason 스냅샷 테스트**: exit_reason 발행처 전수(관리 지도 ⑥)를 고정 — 통합 후 reason 보존 증명용.

## 3. Phase R1 — 무위험 청소 (죽은 것 제거 + 공용화, 행동변화 0)

| # | 작업 | 근거 | 위험 |
|---|---|---|---|
| R1-1 | dead 모듈 제거: `engine/risk/kelly.py`(+test_kelly.py), `engine/risk/signal_cooldown.py`, `engine/execution/conviction_sizer.py`(셋 다 소비자=tests 뿐). ⚠️ `btc_fast_sl.py` 는 **제거 대상 아님**(Codex S2 정정: monitor 가 매 틱 호출 position_monitor.py:609 + env 로 켜질 수 있는 dormant feature, regime 외 fast-favorable trigger 도 있음 :113) → "dormant/env-gated" 재분류, regime 결정 뒤 별도 처리 | 횡단 지도 ③, 진입 지도 ④, Codex xhigh | 0 (미배선 확정분만) |
| R1-2 | dead 플래그/키 청소: `.env` `CRYPTO_SUPPRESSION_ENABLED`(reader 0)·`CRYPTO_MAJOR_ALT_RS_ENABLED`(reader 0), `market_session` 생산 제거 or 배선 결정, 미문서 플래그 4종(`CRYPTO_SHADOW_ROUNDTRIP_COST_PCT`·`CRYPTO_RS_TF`·`CRYPTO_MAKER/TAKER_FEE_BPS`) 문서화 | 횡단 지도 ③ | 0 |
| R1-3 | **env 파서 통합**: `engine/common/env.py` (bool ~80곳 + float ~50곳 + `_clamp` 9곳). 시드=`multi_tf/_common.py:35-46`. 파일별 default 차이는 호출부 default 인자로 보존(해석 통일은 별도 커밋) | 횡단 지도 ② — 최대 단일 부채 | 낮음(기계적) |
| R1-4 | **atomic write 통합**: `engine/common/atomic_io.py` (20곳 → 1). 시드=`data_rollup._atomic_write_json:250` | 횡단 지도 ② | 낮음 |
| R1-5 | 표기 버그 즉수정: `max_loss_r_backstop` 소문자 reason → taxonomy 정합(R0-3 스냅샷과 함께), engine_profile.py:774 stale 주석("기본 OFF"인데 실제 ON) 정정 | 관리 지도 ⑥, 관찰 지도 Safety | 0~낮음 |

## 4. Phase R2 — 스테이지 경계 추출 (검수 단위 만들기)

### R2-A 관찰 스테이지 (bot.py 다이어트 1차)
- `_run_scan_once_impl` 의 :2206~2776(스냅샷→컨텍스트→엔진평가→후보선정)을 `engine/pipeline/observation.py` 로 추출. WS/Tier1 경로가 재사용할 수 있게 "snapshot→candidates" 순수 흐름으로.
- ⚠️ **추출 전 암묵 계약 명문화 필수**(Codex S1): `BotState` 의 `_state_lock`·`_scan_execution_lock`(bot.py:2189 직렬화)·`_last_snapshots`+`_last_snapshots_lock`(scan 이 쓰고 bot.py:3536 WS/4484 monitor/4573 LLM 이 읽음)·journal 공유 락(bot.py:605 주석)·`signal_engine_pool` 캐시 수명(bot.py:2328) → 추출 시 `ScanRuntime`(또는 ObservationServices) 계약 객체에 락·캐시·journal·엔진풀 수명주기를 명시하고 그것만 주입한다. 전역 직접 참조 금지.
- **엔진 풀 빌더 SSOT**: bot.py `_build_signal_engine_pool`(:2284-2312)과 main.py 하드코딩 15종(:217-239)의 **드리프트 중복 해소** — engine_registry 에 빌더 승격, 양쪽이 같은 빌더 소비(차이는 인자). *통합 1순위* (관찰 지도 ③-9).

### R2-B 진입 스테이지 (`engine/execution/entry/` 6모듈)
`_execute_signal_locked` 1,354줄을 책임별 분해 (진입 지도 ⑥-1안):
1. `quality_gates.py` (B1~B8: regime/vol/reversal/SR/setup/grade)
2. `guards.py` (B9~B11: duplicate/maker/reprice)
3. `seq_gate.py` (B12 + gate_policy 3단)
4. `sl_resolve.py` — **SL 5~7단 무순서 mutate 를 단일 파이프라인으로 계약화**: persona(bot.py:3157)→LLM params(:3388)→distance_floor(:3393)→reprice re-anchor(executor:736)→structural_stop(:884)→stop_floor(:965) 순서를 한 파일에 명시. ⚠️ **stop_floor 는 structural_stop 에 흡수하지 않는다**(Codex S1 기각: structural_stop 은 캔들/스윙/zone 조건으로 no-op 가능 structural_stop.py:82, stop_floor 는 캔들 없이도 최소거리 보장하는 *최종 안전망* stop_floor.py:96 — 흡수 시 floor 소멸 가능). 공통화는 TP scale/widen 계산 유틸만 하부 추출.
5. `sizing.py` — 곱셈 사슬(ev·seq·kelly·damper·grade·lves·confluence·vol_target→combined_mult→clamp→qty) 1파일. cap 공식은 `risk/sizing_caps.py` 단일 모듈로 추출(R0-2 의 3사이트 복제 해소).
6. `submit.py` (B25~B32: OrderRequest→risk gate→broker→기록→leg2/shadow 후크)
- bot.py pre-executor 게이트(A3~A16)도 이 패키지(또는 `pre_gates.py`)로 이관 → "진입 검수" 한 패키지로 닫힘.
- **전 구간 codex_required** — 모듈마다 이동 직후 `/codex-review`.

### R2-C 관리 스테이지 (`engine/execution/exits/` 5레이어, 관리 지도 ⑦-1안)
1. `decision/` — 순수 판정(triple_barrier·adaptive_time_stop·tp_downward·pre_tp_giveback·pre_tp_trail_defer·position_state). 전부 이미 순수함수라 이동만으로 성립.
2. `sl_mutation/` — 쓰기 SSOT(set_stop_loss·update_position_sl_ratchet·stop_tighten_guard·breakeven_r·트레일류). `update_position_sl_ratchet` 가 chandelier 모듈 소속인 부자연 해소(범용 헬퍼 승격).
3. `execution/` — _close_full/_close_partial/risk_submit/protective carve-out.
4. `accounting/` — `_log_exit` 를 "청산 기록 SSOT 헬퍼"로 추출. **LLM FULL/PARTIAL_EXIT 와 event_reducer 도 이 헬퍼 경유로 통일** → 학습 원장 구멍 봉합(§0 표). `close_position(reason)` 단일 진입점 + **exit_reason enum 강제**.
5. `llm/` — ai_native 현행 유지(경계만).
- position_monitor.py:233-238 의 죽은 AINC hook stub 제거(실배선은 bot.py:4528).

## 5. Phase R3 — 중복 통합 (생존자 결정표)

| 주제 | 구현체 | **생존자** | 근거 | 회귀 위험 |
|---|---|---|---|---|
| Kelly | kelly_sizing.py vs kelly.py | **kelly_sizing.py** | kelly.py 소비자=tests 뿐(R1-1 에서 제거) | 0 |
| RUNNER/EXHAUSTION 판정 4벌 | adaptive_time_stop:120 / pre_tp_trail_defer:67 / tp_downward:71(자체 식, ats 와 다름!) / position_state.classify_runner_state:42 | **classify_runner_state** = *상태* SSOT. 단 (Codex S2) **상태와 행동자격을 분리**: `can_extend/can_lower_tp/can_defer_trail` 행동별 wrapper 를 두고 ats 의 cap/native-hold 조건(adaptive_time_stop.py:123)·tp_downward 의 lock_min_r 1.0R(tp_downward.py:60) 등 기존 env 문턱은 wrapper 에 보존 | BLUEPRINT Stage 2 명문 + position_state.py:56 주석("상태≠행동자격") | 중(tp_downward 의 peak-None 폴백 차이 — 동일 default 검증 필수) |
| pre-TP 트레일 2벌 | pre_tp_profit_trail(ATR) vs pre_tp_giveback(peak 되돌림) — 같은 구간(TP1 전) 트리거만 다름 | **단일 pre-TP profit-protect 모듈**로 병합(두 트리거를 정책 옵션화). (Codex S2) 병합 전 **golden test 로 현재 순서 고정**: "ATR trail enforce 먼저(position_monitor.py:653), defer/giveback observe 나중(:703)" + 현 default(trail ON / giveback observe) 보존 | 관리 지도 ③ | 중(둘 다 라이브 enforce/observe — A/B 보존) |
| R:R 계산 4중+1 | SEQ live_rr(현재가 기준, seq_quality.py:354) / fee_edge breakeven_wr(비용 포함, fee_edge_gate.py:77) / setup_quality rr(진입가 기준 gross, setup_quality_gate.py:73) / gate_policy rr / LLM post-check 재계산 | ⚠️ (Codex S1 기각: r_multiples 는 *기존 포지션* strategy_r/execution_r 라 의미가 다름) → 단일 함수 통일이 아니라 **`EntryGeometryMetrics` 구조체**로 `entry_rr/live_rr/breakeven_wr` + `strategy_r/execution_r` 를 *명시 분리* 산출 → 게이트들이 자기 필드 소비. 계산 1회·의미 보존 | Codex xhigh | 낮음(필드 분리로 의미 불변) |
| favorable_r 사본 | pre_tp_profit_trail._favorable_r:67 ≡ stop_tighten_guard._favorable_r:62 (verbatim 복제) | **r_multiples.execution_r 위임** | fallback(initial_sl 부재 시 현 SL) 의미만 보존 | 낮음 |
| regime 6경로 | macro_provider(A)/regime.py(B)/regime_cell(C)/regime_policy(D)/regime_classifier(E)/regime_engine_gate(F) | A/B/C 는 의도된 분리 유지. **`engine/regime/` 패키지로 물리 결집 + rename 2건**: `classify_regime` 이름충돌(B vs E → E 를 `classify_momentum_verdict`), "on/neutral/off" 어휘충돌(A vs D → D 를 grade_regime 어휘로) | 관찰 지도 ③-1. 이동+rename 만 = byte-identical 검증 가능 | 낮음 |
| 추세판정 5+ | trend_direction_from_candles(technical.py:65) 외 | **trend_direction_from_candles** (primitive) — 최다 소비·신규 코드가 명시 재사용. multi_timeframe/ma_alignment 은 confluence 전용 합성기로 캡슐화. alt_specific/btc_alignment(5m 휴리스틱)는 btc_multitf_state 로 흡수 *검토*(TF 다름 — cohort 검증 후) | 관찰 지도 ③-2 | 낮음~중 |
| 인디케이터 | technical.py+indicators.py+자체구현 7곳 | **단일 indicators 패키지** 통합 후 위임 전환. ⚠️ 수치 변동 확정 지점: EMA init(SMA-init vs first-value — alt RS·daily_bias), **가짜 wilder ATR**(snapshot_builders:43 이름은 wilder 실제 simple), swing 동률·우측확정(key_levels repaint 가능) | 횡단 지도 ① | **중~높음 — 위임 전환은 모듈별 분리 커밋 + 수치 diff 명시** |
| swing/pivot 정책 | indicators(strict) / key_levels(동률+repaint 가능) / trend_reversal(lookahead-safe) 외 | **trend_reversal._find_pivots 의 우측확정 정책을 표준으로** 옵션화 통합 | lookahead 위생 — 학습 입력 정합 | 중(key_levels 레벨 변동 가능) |
| rvol | 인라인 6곳+ 버킷 2벌(regime_classifier 0.8/1.5 vs mistake_ledger 1.0/2.0) | **단일 rvol 헬퍼(closed-only 명시) + regime_classifier.rvol_bucket 정본** | 버킷 분기는 cohort 오염원(S2) | 중(mistake_ledger 재집계 필요) |
| 뉴스 수집 2경로 | social_events(구) vs news_feed(신) | **news_feed** 로 수집 일원화(sanitize·캐시·retro join 설계), social_monitor 는 소셜 전용 축소. news_sentiment_gate 입력 어댑터 수정 동반 | 관찰 지도 ③-5 | 중 |
| RS 3벌 | relative_strength(IMP-274) / alt_relative_strength(IMP-056) / per-TF observe | **relative_strength 규약(vs_btc_pct) 기준 per-TF 확장** — alt_relative_strength 흡수 | 관찰 지도 ③-7 | 중 |
| maker/ladder 가드 2사이트 | executor B10 ≡ bot.py:3171 add-on 가드 | registry 측 단일 helper | 진입 지도 ④ | 낮음 |
| trade_log 직접 파서 15곳+ | self_evolution/dashboard/attribution/engine_health/scripts… | **단일 reader 모듈**(스키마 캡슐화) — 스키마 변경 내성 | 횡단 지도 ④ | 낮음(read-only) |

### 5-R. R3 divergent-dedup 독립판정 결과 (Codex xhigh 2026-06-13, thread 019ec0cb)

> **핵심: "R3 100%"=모든 후보 *병합*이 아니라 각 후보 *판정 완료*.** byte-identical 항목
> (Kelly·favorable_r·trade_log reader·regime 패키지 결집/rename)은 **완료**. divergent 후보는
> Codex 독립판정으로 아래처럼 종결 — **지금 byte-identical 안전 통합 가능한 항목 = 없음**.
> 코드만으로 더 진행 불가(행동변경=forward 검증·승인 / 의도적 발산=병합 금지). 표시·기준=실코드 file:line.

| 후보 | 판정 | 근거(Codex file:line) |
|---|---|---|
| **EntryGeometryMetrics (R:R 4중+1)** | **defer-behavior-change (S2)** | 코어 비율식만 동일·반환계약 발산(round 4 vs 3·0.0 vs None·side alias·가드). 직접 위임 통합 시 라이브 `rr_too_low` 게이트가 round 4→3 경계·`buy`·unknown side·inf/nan 4곳에서 flip(setup_quality_gate.py:73·101, entry_quality_score.py:59). byte-identical 하려면 파라미터화 코어+per-consumer 래퍼지만 **가치 음수**(공유 산술<추가 복잡도). live_rr·breakeven_wr은 entry_rr과 다른 메트릭=별도 필드 유지. → **직접 dedup 부적절, 필요시 필드분리 struct+승인 후** |
| **indicators (EMA/ATR/ADX/swing)** | **B/C (S1)** | EMA init(SMA vs first-value)→alt-gate 임계 60/70/80 변경(alt_gate.py:490·499). **simple ATR vs Wilder ATR=의도적 다른 메트릭, 병합 금지**(technical.py:143·151). ADX 근사 vs canonical→BTC hard block 변경(tier_entry_filter.py:195). 수치 통합=행동변경 |
| **trend 방향** | **C (S2)** + Alt/BTC 흡수만 B | primitive(technical.py:65) vs confluence 합성기(multi_timeframe.py:55)는 의도적 다른 계층. Alt/BTC 5m 휴리스틱(btc_alignment.py:12)을 btc_multitf_state로 흡수만 B(forward) |
| **RS 3벌** | **B (S2)** | 같은 vs_btc 계열이나 출력계약·게이트소비 발산(relative_strength.py:103 vs alt_relative_strength.py:60). alt_gate 임계 전파(alt_gate.py:499) → forward 검증 |
| **뉴스 2경로** | **B/C (S2)** | news_feed 재배선=adapter+forward(news_sentiment_gate.py:221 social schema 기대). social_events·news 같은 필드 합치기 부적절(다른 스키마) |
| **RUNNER/EXHAUSTION 4벌** | **부분완료 + 잔여 B (concrete 검증 2026-06-13)** | **상태 SSOT classify_runner_state 이미 존재 + position_monitor.py:529 가 이미 사용**(부분 dedup 완료). ats 상태로직 == SSOT *정확히 일치*(line-by-line 검증: not_proven→NEUTRAL·trend/peak/giveback→EXHAUSTION·else→RUNNER, adaptive_time_stop.py:122-152). tp_downward 는 proof_r=1.0(state 0.5와 다른 floor, tp_downward.py:60). **잔여 3 소비처(ats·pre_tp_trail_defer·tp_downward) 라우팅 = ats 4개 granular reason(not_proven/trend_not_aligned/unknown_peak/exhaustion)이 SSOT 3-state 로 붕괴 = journal reason 출력변경(behavior change, cohort 파서 영향 가능)** 또는 per-consumer reason 재유도(=dedup 아님). → 잔여는 reason 보존 설계+downstream 의존 확인+Codex 후. peak-None 보수처리는 4벌 전부 동일(가짜RUNNER 방지) |

> 부수 수정 2건(docstring-only, byte-identical): ① entry_quality_score.compute_rr "행동 드리프트 0" 과장(S3) →
> 직접 통합=행동변경 명시(회귀 28 PASS). ② adaptive_time_stop.py:116 "None→giveback 0 취급" stale 주석(S3,
> 실코드 line 140 은 "unknown_peak" 연장보류=정반대) → classify_runner_state 와 동일함을 명시 교정(import OK).
> 둘 다 미래 개발자의 unsafe 통합 유도 차단. **R3 dedup 6종 전부 concrete 검증 완료 — byte-identical 안전 통합 가능=없음(잔여는 behavior-change/병합부적절).**

## 6. Phase R4 — 발견된 실결함 수정 (리팩터 아닌 버그/위생, 우선 처리 가능)

| # | 결함 | 등급 후보 | 처방 |
|---|---|---|---|
| R4-1 | **LLM FULL/PARTIAL_EXIT·event_reducer 청산이 trade_logger close 원장 미기록** → 학습 net-R 이 이 청산을 못 봄 (Codex 실코드 확인: action_executor.py:790 reduce-only 만, event_position_reducer.py:240 risk PnL 만, close 원장은 position_monitor._log_exit:1523 에만) | S2(학습 정합) | (Codex S1 순서 교정) ① 실패 테스트 작성 → ② R2-C 전체를 기다리지 말고 **최소 close/accounting helper 만 선행 추출** → ③ LLM/event_reducer 연결. reconstructor 영향 사전 확인. codex_required |
| R4-2 | exit_profile `is_tp_extend_denied` 가 LLM EXTEND_HORIZON 경로 미적용(역추세 엔진 TP 연장을 LLM 이 할 수 있음) | S2 | action_executor 에 deny set 적용. codex_required |
| R4-3 | WS 1m·Tier1 경로 게이트 커버리지 얇음(snapshot 미전달 → 품질게이트 자동 skip) | S2(구조 비대칭) | R2-A 의 observation 추출 후 snapshot 전달 배선 or 명시적 경로 정책 문서화 |
| R4-4 | main.py --once 와 bot.py pre-executor 경로의 **parity 결여** (Codex S3 표현 교정: executor 내부 risk/stop/fee 게이트는 --once 도 통과 main.py:274 — 빠지는 건 bot.py 의 pre-executor transform/게이트 A3~A16) | S2 | --once 도 entry 패키지 pre-gates 경유(R2-B 후 자동 해결) or --no-execute 강제 |
| R4-5 | `symbol_risk_multiplier` 가 RiskEngine 검증측에만 곱해지고 `_position_size` 는 모름(비대칭) | S2 | sizing.py 통합 시 단일 적용점으로 |
| R4-6 | rvol 버킷 2벌로 cohort 분석 오염 가능 | S2 | R3 rvol 통합 |
| R4-7 | ADX 2계산기(게이트=indicators.adx vs LLM 컨텍스트=snapshot_builders 자체 근사) — LLM 이 다른 값 봄 | S3 | R3 인디케이터 통합 |

## 7. 발전 아이디어 (조사 기반 신규 제안 — 통합 이후)

1. **선언적 GateChain**: 게이트를 `(name, enabled_fn, evaluate_fn, on_block)` 계약으로 등록하는 체인 러너 — 5개 진입 경로의 게이트 차이가 "체인 구성 diff"로 한눈에 드러남 + 게이트별 단독 단위검수 가능. (진입 지도 ⑥-2안. 회귀 면적 커서 R2-B 안정 후.)
2. **observe 평면(`engine/observe/`)**: `_build_decision_context` 의 9개 observe 블록(전부 동일 패턴: flag→fail-soft→ctx 키, 소비자=오프라인 analyzer, 진입결정 결합 0 grep 검증됨)을 contributor 패턴으로 분리 — engine_profile 키스톤이 학습루프 감사 범위에서 분리되어 §6 codex_required 면적 축소. (관찰 지도 ⑥-2안.)
3. **검수 슬래시 명령**: `/review-entry`, `/review-observation`, `/review-exits` — 각 패키지 경로를 고정 인자로 Codex/deep-review 에 넘기는 thin wrapper. 모듈 경계가 생기면 거의 공짜.
4. **단계 간 계약 dataclass**: observation→entry 는 `EntryCandidate`(signal+ctx+decision_id), entry→management 는 OrderRequest/Position 기존 계약 명문화 — 계약 테스트로 단계 간 드리프트 차단.
5. **플래그 다이어트**: 고유 플래그 200~250개(추정) → 주제별 단일 `*_MODE`(off/observe/enforce) 패턴으로 수렴(이미 15개가 이 패턴). R3 통합과 함께 자연 감소.

## 8. 실행 순서·검증 게이트

```
R0 안전망(+Codex 지적 동작보존 테스트: SL resolve 순서·pre-TP trail 순서 golden·R:R 필드 의미) 
→ R1 청소 → R4-1(실패테스트→최소 accounting helper 선행 추출→배선)·R4-2 
→ R2-A 관찰(ScanRuntime 계약 명문화 선행) → R2-B 진입 → R2-C 관리(R4-1 의 helper 를 accounting/ 으로 승격) 
→ R3 통합(저위험→고위험: clamp/atomic→regime rename→EntryGeometryMetrics→RUNNER 상태/행동자격 분리→트레일 병합→인디케이터)
→ §7 아이디어
```
- 매 단계: 회귀 전수 PASS + (codex_required 영역) `/codex-review` 또는 `/codex-safety`, 인디케이터·학습 인접은 `/codex-quant` 병행.
- 매 단계 = 단일 커밋 단위 + rollback 은 git revert (행동 무변경 리팩터라 플래그 불필요; 행동 변경 건(R4 계열)만 플래그).
- 진행 기록: 본 문서 체크박스 갱신 + PHASE_STATUS 연동.

## 8.5 Codex xhigh 구조감사 결과 (2026-06-13, threadId 019ebea4)

평결: **S0=0, 승인 전 수정 필요** → 본 문서에 전부 반영 완료(아래 채택 내역).
- **accepted S1×4**: R:R 단일화 의미 오합침(→EntryGeometryMetrics 분리), stop_floor 흡수 기각(최종 안전망 유지), R4-1 순서 모순(→실패테스트→helper 선행 추출), bot.py 추출 암묵계약(→ScanRuntime 계약 명문화).
- **accepted S2×3**: RUNNER 상태/행동자격 분리, pre-TP trail golden test 선행, btc_fast_sl dead→dormant 재분류.
- **accepted S3×1**: R4-4 "게이트 전무"→"parity 결여" 표현 교정.
- R4-1/R4-2/R4-5 사실관계는 Codex 실코드 확인으로 **참** 판정(file:line 본문 반영).

## 9. 미해소/보류 (정직 고지)

- 플래그 default ON/OFF 전수 분포와 코드↔문서 완전 set-diff 미수행(횡단 지도 자인) — R1-2 때 수행.
- percentile 보간 방식 차이·atomic write fsync 차이 미정독 — 통합 커밋 전 비교.
- LSR 절대임계→percentile 치환, eligibility/regime verdict enforce 등 *전략* 결정은 본 계획 범위 밖(블루프린트 트랙).
