# 진입 코어 재구축 — 완벽한 단일 진입 알고리즘 (세션 SSOT, 2026-06-14)

> ⛔ **SUPERSEDED (이력 보존용, 2026-06-20)**
> 본 문서가 지목한 `confluence_zone_map.py:159 build_zone_map` 은 삭제됐다(B5, 2026-06-15).
> 진입좌표 SSOT 는 `engine/observe/analysis/sr_levels.py` (`select_style_sr` / `select_directional_sr`).
> 재설계는 B1~B5+B5C 를 통해 실행됐으며 본 문서는 이력 참조용으로만 보존한다. 현행 설계 SSOT = `SR_ALGORITHM_REDESIGN.md`.

> 대표님 지시(2026-06-14): "포지션 진입까지의 과정을 흠 없이 완벽하게 구축. env true/false 토글로 방식을
> 껐다 켰다 하지 말고 **구조를 수정**해 프로젝트 내엔 완벽한 단일 매매 알고리즘만. 토글은 개별 무기
> (차트패턴/엔진/시그널)만." 이번 세션 = **진입까지만**(포지션 관리는 진입 완성 후).
> 상위 SSOT = [[TF_STYLE_SR_REDESIGN]] / [[S_TIER_ARCHITECTURE]]. 본 문서가 진입 좌표 재구축의 실행 권위.
> 근거 = 7세그먼트 전수 적대검증(57 에이전트, task w3tzq3498, 결과 `pipeline/results/session_20260614_entry_pipeline_audit.json`) + 직접 재검증.
> superseded/SR_QUALITY_ENGINE_DESIGN.md 는 본 문서에 **흡수**(아래 §3가 정정·확장판) — 단독 참조 금지.

---

## 0. 검증된 아키텍처 진실 (감사가 정정한 전제 — 0-D 직접 재확인)

이전 설계(SR_QUALITY v1)의 "S/R 은 observe·byte-identical" 전제는 **거짓**이었다. 실코드·.env 재확인:

1. **zone-entry 가 유일 라이브 진입경로.** `.env:662 CRYPTO_TRADING_STYLE=zone` + `SCENARIO_ENTRY_ENABLED=1` + `SCENARIO_EXECUTE_ENABLED=1` → `is_scenario_entry_enabled()=_zone_style() OR flag` = **항상 True**(scenario_queue.py:117). 즉시진입(executor.execute_signal) 경로는 zone-style 시 **skip**(main.py:283, bot.py). 실 진입은 `scan→maybe_enqueue_scenario→scenario_queue→scenario_fire.build_scenario_signal→executor`.
   ⇒ **`build_zone_map` 의 merged TF-blind 좌표가 실 진입 SL/TP 다.** S/R 품질 = *실거래 진입 품질*(표시 아님). 본 작업 = codex_required·진입좌표 라이브 변경(blow-out 리스크).
2. **1m/3m/5m 캔들은 이미 적재됨.** `CRYPTO_LOW_TF_CANDLES_ENABLED=1`(market_data.py:340), 각 120봉. 단 `confluence_zone_map._collect_levels` 가 **읽지 않을 뿐**. → "1m/5m fetch 추가"는 불필요; 작업은 **S/R 생산자가 그걸 읽게** 하는 것(snapshot 에 1w/1mo·30m 도 적재됨).
3. 진입 SL/TP geometry: 신호엔진 TradeSignal 의 고정 RR 좌표는 zone-style 에서 scenario_fire 가 **구조 좌표로 완전 대체**(scenario_fire.py:71). 즉 "RR vs 구조 충돌"이 아니라 *대체*. legacy 즉시진입 경로는 죽어 있음(삭제 대상).

---

## 1. 단일 근원 (8 S1 + completeness 합치)

**`build_zone_map`(confluence_zone_map.py:159) 하나가 진입좌표 결함의 공통 뿌리다:**
- 전 TF 레벨(15m fib·1h vpvr·1d key_levels·1w/1mo swing)을 **한 가격축에 무차별 투하**(_collect_levels).
- **단일 tol=0.5×ATR(15m)** 로 클러스터(:181) — 1d/주월봉 레벨까지 15m 척도로 병합/과분할.
- **micro-pivot(±2봉)** swing(indicators.py:418) — 강도(prominence/touch/volume) 미측정, family density(개수)뿐.
- **role=center<price** 단일 라벨(:187) — straddle/round/swing 오분류.
- **StyleSpec.sr_tfs 미소비**(dormant; 유일 소비자=오프라인 분석기) — scalp/day/swing 동일 좌표.

이 하나가 → 대시보드 겹침(SEG1-F2/SEG5-F6) + scalp 가 1d/1w 좌표 수령(SEG1-F1) + swing SL/TP 1.2% 과타이트(SEG2-F3) + straddle band 소실(SEG2-F1) + 이중 S/R 표시(SEG4-F2)를 전부 만든다.

### 겹침 정량(라이브 JSON, 직접 측정)
| 심볼 | 15m 지지↔저항 밴드 | 비고 |
|---|---|---|
| DOGE | **0.046%** | 왕복 fee(~0.1%)보다 좁음 + 지지>현재가 role 역전 |
| BTC | 0.091% | 1봉 잔파동(58달러)을 S/R 로 표기 |
| ETH | 0.11~0.13% | 현재가가 세 밴드(15m/1h/merged)에 동시 포함 = "겹침" 그 자체 |
| XRP | — | near_res·sr_1h_res 둘 다 현재가 아래 = 저항<현재가(stale role 역전) |
9심볼 27밴드 중 5(18.5%)가 폭<0.2%(노이즈). near_support 와 sr_15m_sup 가 7/9 심볼에서 0.06~0.28% 거리로 **같은 선 이중 표기**.

---

## 2. 처방 = 단일 TF-aware strength-graded S/R 생산자 (구조 교체, env 토글 아님)

`engine/observe/analysis/sr_levels.py`(NEW) 가 `_nearest_sr`(micro)·`build_zone_map`(merged) **두 생산자를 하나로 대체**. 진입좌표·진입게이트·대시보드가 **이 단일 SSOT** 만 소비. 기존 두 경로(engine_profile.py:552-555 sr_* + :689-690 zone_*)는 제거(외부 백업).

### 2.1 알고리즘
1. **TF별 레벨 풀**: 각 TF(1m/5m/15m/1h/4h/1d/1w)에서 그 TF 캔들로 레벨 생산(swing·vpvr·fib·key_levels·round). 한 축 투하 금지.
2. **style.sr_tfs 필터**: `select_style_sr(srmap, get_style_spec(style).sr_tfs, mark)` — scalp=1m/5m/15m, day=15m/1h(+4h 맥락), swing=4h/1d/1w 만 진입좌표·카드로.
3. **TF별 tol = k×ATR_of_that_TF** (단일 15m ATR 폐기).
4. **multi-scale swing 후보(±2/±3/±5)** — micro-pivot 편향 완화(컷 아님, 후보 확장).
5. **강도 raw feature**(레벨당): `prominence_atr`·`touch_count`·`volume_at_level`·`family_density`·`age_bars`·`width_atr`. **단일 strength score 합성·게이팅 금지**(cohort 검증 후). 기존 key_levels.strength(하드코딩 1-5)는 **무시**(raw feature 가 대체; v1 §3 모순 해소).
6. **price-relative role**: band 가 현재가 straddle(lo<price<hi)면 lo측=support·hi측=resistance 양쪽 등록(SEG2-F1 해소). round/swing 도 가격상대 role(SEG2-F7/SEG7-F6).
7. **출력**: `SRLevelMap{by_tf:{tf:TFLevels{supports,resistances:[GradedZone(center,lo,hi,role,features...)]}}}` + style-selected `style_sr_sup/res`.

### 2.2 단일 SSOT 통합 (이중·삼중 S/R 제거)
- **진입좌표**: `zone_scenario.build_zone_scenario` 가 `build_zone_map` 대신 `sr_levels.select_style_sr` 소비(enter1/enter2/structural_sl/tp).
- **진입게이트**: `support_resistance_gate`(현재 analyze_key_levels strength≥4 별도 소스)도 동일 SSOT 사용(SEG2-F5/F8).
- **대시보드**: near_*/sr_* 이중 키 → 단일 `srq_<tf>_*` 키셋(crypto_dashboard_state.py:3074-3082). 겹침·모순 표시 소멸.
- **2차 소비자도 동시 전환**(영향범위, deep-dive 보강): btc_multitf_state.py:175, entry_quality.compute_expected_net_r(room/EQS), approach_character.py:126, exit_depth.py, support_dip_long_signal.py:211. 좌표 소스 일괄 교체 + parity 회귀.

---

## 3. 진입 정확성 보조 결함 (감사 P0/P1 — 함께 처리)

| # | 결함 | 위치 | 수정(구조) |
|---|---|---|---|
| P0 | **fire-시점 좌표 동결**(최대 4h stale) — SL/TP=enqueue 시점, fire 시 mark 만 신선 | scenario_fire.py:38·thesis_builder.py:200 | fire 직전 fresh `sr_levels` 재유도 → SL/TP 재산출. drift>임계(예 0.3×ATR)면 skip(재시도). D3/D6 fresh 원칙을 좌표에도(Option B 정합) |
| P0 | **straddle band 소실** | confluence_zone_map.py:192-195 | §2.1-6 price-relative role 로 해소 |
| P1 | **analysis_score=55 하드코딩** → grade 변별 붕괴 | scenario_fire.py:91·zone_scenario.py:162 | carry 된 실 score(`_c.get('analysis_score')`) 읽기(배관 이미 존재) |
| P1 | **단일 argmax 엔진선택** — 다근거 합의 부재 | bot.py:2857 | n_bases 동방향 합의 결합(carry 배관 존재). 상관중복은 [[project_alpha_combination_framework]] 유의 |
| P1 | **EQS 기준 불일치**(계획 entry RR vs fire mark RR) | engine_profile EQS vs thesis_builder.py:214 | 표시·veto 동일 가격기준 |
| P1 | **alt=BTC 베타 미반영** — _thesis_misaligned 가 알트 자체 4h | thesis_builder.py:158 | btc_multitf 앵커 정렬(btc_thesis_aligned carry 존재) |
| P1 | **키스톤 fail-soft 과통과** — thesis 산출 실패·snapshot None 시 무검증 발주 | thesis_builder.py:239/259·bot.py:1063 | 산출 실패=fail-closed skip(R0 가 snapshot 결손만 닫음). tier1 liquidation re-entry bypass(SEG6-F3) 확인 |

---

## 4. 아키텍처 정리 (대표님 no-toggle 원칙 — 단일 알고리즘)

- **즉시진입(legacy execute_signal) 경로 삭제** + `CRYPTO_TRADING_STYLE`/`SCENARIO_ENTRY_ENABLED`/`SCENARIO_EXECUTE_ENABLED` 방식 토글 **제거** → zone-구조 진입이 유일 경로(외부백업 `~/CRYPTO_PROJECT_legacy_backup/2026-06-14_entry_core/`). 방식 분기 소멸 = 검수 단순화.
- **남는 토글 = 개별 무기뿐**: 차트패턴·진입엔진·진입시그널 on/off(검수·테스트 편의). 이건 대표님 허용 범위.
- **WS-scalp 즉시진입 우회 경로(SEG7-F2)·tier1 우회(SEG6-F3)** 도 단일 경로로 흡수 or 동일 게이트 통과 강제.

---

## 5. 빌드 순서 (이번 세션 — 진입까지)

> 전부 codex_required(진입좌표=position_sizing/stop_loss 인접). 각 단계 회귀 + Codex/deep-review S0/S1=0.
> 진입좌표 라이브 변경이므로 min/max depth cap(기존 `_min_sl_pct`/`CRYPTO_STOP_FLOOR_PCT`/buffer 0.25×ATR SSOT 재사용·parity) 유지.

> ⚠️ 설계 패널(task wz3q867qa, 4렌즈+교차비평) staging 정밀화: **B2 = build_zone_scenario(진입좌표)만.**
> support_resistance_gate·2차소비자·삭제는 B3~B5 분리(ZoneScenario 계약 보존 시 하류 무변경=blast radius 최소).

- **B1 ✅(2026-06-14)** `engine/observe/analysis/sr_levels.py` 신설 — TF별 레벨·tol=k×ATR_TF·multi-scale(±2/3/5)·strength raw feature·straddle role(§2.1). 테스트 7. 회귀 5077.
- **B2 ✅(2026-06-14)** `build_zone_scenario` 내부만 `build_zone_map`→`sr_levels`(select_style_sr) 전환. **신설 불변: born_pct(long enter1<mark/short enter1>mark)** + straddle 가드(target.role=='straddle'∨target is opposite→None) + cross-TF deeper pool + **TF-correct ATR**(floor/ceil zone 소속 TF) + parity(_min_sl_pct/_sl_buffer_atr/compute_expected_net_r 무변경 재사용, ssr duck-type). ZoneScenario 계약 보존(하류 무변경). 테스트 21(마이그레이션+신규 S1: straddle/born_pct/atr-floor-tf/density). 회귀 5085. **Codex xhigh S0/S1=0**(accepted S2 1=observe-ctx TF·S3 1=zone_density degrade → B3 이월). ⚠️라이브 진입좌표 변경=봇 재시작 시 발효(대표님 결정).
- **B3a ✅(2026-06-14)** fire-시점 stale-TP/free-fall 게이트 — `refresh_fire_coords(rec,mark,snapshot)` 신설, bot.py _fire_fn 배선(R0 가드 직후·thesis 직전). **SL/TP 미갱신(frozen → R_unit·sizing 불변=blow-out 경로 없음)**, fresh build_sr_map 으로 ①free-fall(진입측 구조 전무) ②tp_room_blocked(현재가 strictly 너머 frozen_tp 안쪽 새 반대구조)만 skip. born_pct(enqueue용)는 fire 부적용. 설계=4렌즈 패널 task wscrqny2w(verdict implement_with_caveats). **⚠️Codex 2라운드 교정**: 원 role 게이트가 정상 fire 과차단(straddle 재분류) → 반대측 검사로 전환; straddle self false-negative → strictly-past-mark pool 로 재교정. 테스트 35(refresh_* 14 incl straddle-through/empty-by_tf 회귀핀). 회귀 5099. **Codex xhigh 3패스 S0/S1/S2=0**(S3=lock-hold build_sr_map 비용 bounded·monitor). 설계상세=`pipeline/results/session_20260614_b3a_fire_fresh_design.json`.
- **B3b ✅(2026-06-14)** 기계적 진입정확성 수정 3건: ④ `analysis_score=55` 하드코딩(scenario_fire)→carry 실값(`_safe_score`: 누락/0/음수/비숫자→55, grade-gate 변별 복원). ① observe-ctx TF 스레딩 — `_build_decision_context(trade_style="")` 시그니처+호출부+observe build_zone_scenario(:880)·executor.py:844 가 실 trade_style 전달(DAY/SWING zs_*·Position metadata scalp-TF 오염 제거). ② `GradedZone.density` property(=family_density) — compute_expected_net_r zone_density silent-0 차단(entry_quality 무수정). 테스트 +6(scenario_fire score 4·sr_levels density 1·corrupt 1). 회귀 5103. **Codex high S0/S1=0**(S2 fail-safe 음수/비숫자 강건화 적용·S3 주석 교정). ⚠️추적: threshold_resolver 가 'day'→'scalp' graceful fallback(crash 아님), DAY 전용 grade_min 미정의=재설계 P1 TBD(별도).
- **B3c — 2차소비자 마이그레이션** (다음): btc_multitf/entry_quality room/approach/exit_depth/support_dip·support_resistance_gate 를 sr_levels 로(parity 회귀).
- **B4 ✅(2026-06-14)** 대시보드 S/R 단일 SSOT 통일 — `_build_decision_context` 의 observe ctx(per-TF sr_15m/1h/4h·near_*=zone_*_price·zone_*_dist_atr/density/families·major_*·position_in_range·eqr_*·tp_*)를 구식 `_nearest_sr`(micro-pivot, 삭제)·`build_zone_map`(전TF 병합) → **sr_levels**(`build_sr_map` 1회 + `select_directional_sr`). **신설 `select_directional_sr`**(표시/room용 방향성: 지지=center<mark·저항=center>mark, id-dedup) — select_style_sr(straddle 양쪽=진입 zone 대기)가 표시에 쓰일 때 만들던 **역전(지지>현재가/저항<현재가)·겹침**(대표님 원 불만 재현) 차단(smoke 검증). compute_expected_net_r/compute_tp_structure_fit 는 StyleSR duck-type 재사용(수식 무변경). `_nearest_sr` dead 제거. **observe(진입 소비자 0 grep 검증 — gate/thesis/executor/sizing 미사용, byte-identical 진입)**. 테스트 +4(directional/density). 회귀 5105. **Codex high S0/S1=0**(S2: 미커밋 배송리스크·center==mark 경계 observe 라벨). 봇 재시작 시 대시보드 반영.
- **B5 ✅(2026-06-15) — 아키텍처 정리·단일 알고리즘 하드와이어**(§4, 대표님 정책 승인). 외부백업 ✅ `~/CRYPTO_PROJECT_legacy_backup/2026-06-15_entry_core_b5/`(6파일). 실행:
  1. btc_multitf_state.py build_zone_map → sr_levels(build_sr_map+select_directional_sr, 1h/4h/1d, TF-correct ATR 거리) 마이그레이션(마지막 런타임 소비자).
  2. is_scenario_entry/execute_enabled 내부만 `True` 하드와이어 + `_env_flag`/`_zone_style` 헬퍼 삭제(함수명 유지=호출부 계약 보존).
  3. 즉시진입 3블록 삭제(main.py run_once·bot.py 스캔루프·bot.py WS-scalp) → 스캔/관측은 유지, 진입은 scenario watcher 단일화.
  4. trading_style.py + .env(CRYPTO_TRADING_STYLE·SCENARIO_ENTRY/EXECUTE) 제거 + OFF-계약 테스트 6종 갱신/제거.
  5. confluence_zone_map.py + test_confluence_zone_map.py 삭제(참조 0 확인).
  - **parity 수정(Codex S2 → 적용)**: ① _fire_fn 에 Kelly R-history(`pnl_r_history`) 공급 복원 — 미공급 시 Half-Kelly 영구 static fallback(S1 사이징 회귀) 차단. engine_name="ZoneScenario"(학습분리 by-design)로 조회=설계정합. ② _fire_fn 에 텔레그램 진입알림 복원 — zone 진입 silent fire 회귀 보강(broker SSOT position 표시, fail-soft).
  - **dead-code 정리(0-C)**: main.py(`Executor`/`RiskContext` import·`executor`·`entry_notifier`·`_session_ctx`·`notifier` 파라미터), bot.py(`_kelly_r_history` 즉시경로·`_send_ws_entry_alert` 함수·WS consumer의 `RiskContext`/`risk_engine`/`executor`/`notifier`/`bot_ref` locals).
  - **Codex xhigh 2패스 S0/S1=0**(thread 019ec729): S1#1(Kelly engine_name)·S1#2(scan-gate bypass) 둘 다 rejected — 전자=ZoneScenario 학습분리 설계정합, 후자=enqueue 가 게이트 상류라 zone 진입은 원래부터 미적용(B5 신규회귀 아님=선재 갭). _state_lock deadlock·None·double-send 무이슈 confirm. **S0/S1 UNRESOLVED: NONE.** 회귀 5097.
  - ⚠️ **라이브 행동변경 아님**(zone 이 이미 .env 유일 경로, legacy 는 dead) — dead 레거시 + rollback 토글 제거 + parity 보강. 봇 재시작 시 발효.
  - **알려진 갭(후속, B5 범위 밖)**: ① WS-scalp 는 scenario enqueue 경로 없음 → 신규 진입 미발화(신호평가·관측은 지속, LLM entry-param 변환은 미실행이라 낭비) → WS→enqueue 배선 or 비활성 결정 필요. ② IMP-122 entry_params 링크 fire 경로 부재(decision_ts 가 scan 에서 consume → scenario carry 스레딩 필요). ③ enqueue 가 `CRYPTO_ENTRY_DECISION_LOG_ENABLED`(로깅 플래그) 뒤 결합 — default ON 이라 라이브 정상이나 디커플 권장.

## ⛔ B5C — 단일 알고리즘 *완성* 키스톤 (B5 삭제보다 우선, 2026-06-15 발견·검증)
**zone-entry(단일 알고리즘)가 scan-loop 진입 파이프라인을 통째 우회한다 — 현재 라이브(zone-style)부터 선재결함.**
실코드 검증(0-D): scan 루프 순서 = `build_entry_decision`(zone **enqueue**, bot.py:2890) → persona(3270) → LLM 진입파라미터(3501) → alt/micro/adx/S-R 게이트(2956/3002/3026) → 즉시 execute(3526). enqueue 가 *상류*라 그 *하류* 의 전 변환·게이트가 zone enqueue 에 미반영. 즉시진입(legacy)에만 적용됐고 zone-style 에선 그 즉시진입이 skip → **변환·게이트 출력이 폐기**돼 왔다.
- zone fire(execute_signal, bot.py:1103)가 적용하는 것: kill/duplicate/fee_edge/SEQ/risk + thesis veto(D2/D3/D6). **빠진 것**: ① **진입 품질 게이트 alt/micro/adx/S-R**(저품질 진입 *차단* — RELEVANT, 핵심) ② persona·LLM 진입파라미터·entry-floor(coord *조정* — zone 은 구조좌표라 영향 작음/무관).
- **완성 = 진입 품질 게이트(alt/micro/adx/S-R)를 zone 경로(enqueue 직전 or execute_signal full-gate)에 배선.** 이게 "흠없는 진입"의 실질 핵심(B1~B4 좌표품질 + B5C 게이트커버 = 진입 완성). 이후 B5(legacy 삭제)는 마무리.
- 부수: main.py --once enqueue 부재·WS-scalp enqueue 경로 부재·enqueue 가 CRYPTO_ENTRY_DECISION_LOG_ENABLED 결합.
- **B6 — 다근거 합의·alt 앵커·키스톤 fail-closed**(P1) — 여력 시.

> S-Tier 예측층(Projection N-path·Polarity Flip·Trap Detector = vision ②③⑦⑧, 전부 MISSING)은 진입 *좌표* 코어(B1~B5) 안정 후 — 같은 진입측이나 별도 단계(R5~R7). 본 세션은 좌표 흠결 제거가 목표.

## 6. 검증 게이트
- 회귀 pytest 전체 PASS. 각 라이브-변경 단계 Codex(쿼터) 또는 /deep-review(자급) S0/S1=0.
- 진입좌표 변경(B2/B3) = 봇 재시작 시 발효 → 대표님 결정(진입 완성·확인 후 재시작, 핸드오프 순서).
- 임계(tol k·strength 컷·drift)는 데이터-도출/기존 SSOT 재사용(직관 금지 0-A).
