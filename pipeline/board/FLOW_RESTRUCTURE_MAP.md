---
type: task
status: active
updated: 2026-07-04
tags: [crypto, restructure, flow, architecture, master-map]
---

# flow/ 10-컴포넌트 재편 마스터 설계맵

> 대표님 지시(2026-07-04): "매매 과정을 폴더 10개로 분리, 각 폴더에 맞는 엔진 분배 + 현재 어떤 파일이 들어갈지, 그리고 각 폴더에 plan/research/**structure(구조도)** 3파일 = 총 30파일만 존재하도록 설계."
> 근거 조사 = engine 427파일 10컴포넌트 귀속(agent a1b20e6e) + flow 68파일 수렴맵(agent a95e52e).
> 이 파일 = pipeline/tasks 활성 작업기록. 30파일 재편 완료 시 각 structure.md로 distill 후 삭제(DOC_PLACEMENT 규칙).

## 0. 목표 상태

`flow/` = 매매 흐름 순서대로 번호 매긴 10개 컴포넌트 폴더. 각 폴더에 정확히 3파일:
- `plan.md` — 이 컴포넌트를 어떻게 만들/고칠지 (기존 flow plan 재구성)
- `research.md` — 근거 자료조사 (기존 flow research 재구성)
- `structure.md` — **최종 형태 구조도(신규)**: 입출력 계약 + 결정 기준 + 하위 모듈 + 현재 구현 engine 파일 매핑 + 개편 방향

10 × 3 = 30파일. 현 flow 68파일은 이 30으로 distill(유실 0). infra 14파일 = 재편 밖(별도 유지).

## 1. structure.md 표준 목차 (30개 공통 템플릿)

```
# NN_<component> — 구조도
1. 역할 (한 줄: 이 컴포넌트가 답하는 유일 질문)
2. 입출력 계약 (받는 것 → 내보내는 것; file:line 생산자·소비자)
3. 결정 기준 (무엇으로 판단하는가 — 게이트/임계/우선순위)
4. 하위 모듈 (최종 형태 서브구조)
5. 현재 구현 파일 매핑 (engine/*.py 목록 + [걸침]/[shim] 태그)
6. 개편 방향 (SSOT 수렴·통폐합·삭제 대상)
7. 연결 (상류/하류/되먹임 컴포넌트)
```

## 2. 10개 컴포넌트 — 정의·계약·engine 귀속

### 01_observe_market (40)
- 역할: 시장·매크로 국면이 지금 무엇인가.
- 계약: 매크로/뉴스/폴리마켓/BTC 상태 → 국면 라벨 + soft prior.
- 중추: `engine/macro_regime_provider.py` · `macro_bias.py` · `event_calendar.py` · `observe/regime/regime_classifier.py` · `trend_phase.py` · `observe/analysis/daily_bias_report.py` · `session_risk_schedule.py` · `btc_multitf_state.py` · `observe/scanner/us_market_client.py`·`news_feed.py`·`universe_builder.py`
- 개편: 폴리마켓=매크로 국면에만(심볼 레벨 금지). regime SSOT 단일화.

### 02_observe_symbol (51)
- 역할: 이 심볼의 데이터·지표·실시간 상태.
- 계약: klines/오더북/청산맵/LSR/funding + WS 틱 → 심볼 상태벡터.
- 중추: `observe/scanner/binance_live_client.py` · `market_data.py` · `binance_ws_client.py` · `infra/ws/fast_path_runner.py`[걸침 reactive] · `observe/analysis/indicators.py` · `liquidation_map.py` · `positioning.py` · `orderbook.py` · `cvd_imbalance.py` · `microstructure_signal.py`
- 개편: structure.md 신규 작성 비중 큼(기존 flow 대응 폴더 빈약).

### 03_levels (10 — 전부 열거)
- 역할: 손절·익절·지지저항·피보나치·전고저의 **단일 계산 SSOT**.
- 계약: 캔들/TF → 레벨 좌표(모든 컴포넌트가 이것만 참조).
- 파일: `observe/analysis/sr_levels.py` · `key_levels.py` · `fibonacci.py` · `confluence.py` · `zone_score.py` · `exit_depth.py`[걸침 manage] · `risk/risk/stop_floor.py`[걸침 risk] · `tp_policy.py`[걸침 risk] · `execute/execution/structural_stop.py` · `decide/signal/sl_basis_registry.py`
- 개편: **개편 1단계 핵심.** 현재 SL 24파일/TP 17파일/전고저 8곳 중복 → 이 10개로 수렴, 소비처 전부 참조로 리팩터.

### 04_strategy (7 — engine 내 최소, 실체=config/strategies.py)
- 역할: 국면별 매매 레시피 라이브러리(상류, 시나리오에 재료 공급).
- 계약: 국면 → 상호배타 전략 선택 → 엔진셋+조건+파라미터 공급.
- 파일: `decide/signal/engine_registry.py` · `engine_roster.py` · `engine_lifecycle.py` · `engine_profile.py`[걸침 observe·learn] · `regime_preset_selector.py` · `infra/policy/tier_policy_resolver.py`[걸침 entry·manage] · `observe/analysis/engine_eligibility.py`
- 개편: 전략→시나리오 상류화(engines 실소유). 상호배타 국면 매핑. SSOT=STRATEGY_LAYER_DESIGN.md 흡수.

### 05_scenario (59 — 계획형 신호엔진 34개 포함)
- 역할: 언제·어디서 들어가는가(계획형 진입 시나리오 조립).
- 계약: 전략+레벨+심볼상태 → zone 좌표+큐+생애주기 상태기계.
- 중추: `decide/scenario/pipeline.py` · `scenario_queue.py` · `scenario_fire.py` · `policy.py` · `types.py` · `decide/thesis/thesis_builder.py` · `observe/analysis/zone_scenario.py` · `trend_reversal.py` + **계획형 신호엔진 무기군 34개**(trend_pullback·breakdown·wyckoff·donchian·fvg·vwap 등, `engines/` 서브그룹)
- 개편: born_pct 되돌림 강제는 여기(스윙)에만. 신호엔진=`engines/` 서브그룹.
- ⚠️ 결정포인트 A: 신호엔진 34개를 scenario 하위에 둘지 별도 11번째 폴더로 뺄지(§4).

### 06_reactive (13 — 전부 열거)
- 역할: 급변 포착 즉시 진입(반응형 단타, 저지연).
- 계약: WS 틱/오더북 다근거 트리거 → 즉시 진입(시나리오 우회).
- 파일: `decide/signal/multi_tf/scalp_1m_signal.py` · `scalp_1m_alma_signal.py` · `scalp_3m_signal.py` · `day_5m_signal.py`·`day_15m_signal.py`[걸침 scenario] · `mtf_confluence_swing.py` · `tier1_obi_extreme.py` · `tier1_funding_cliff.py` · `tier1_liquidation_reentry.py` · `execute/execution/tier1_dispatcher.py`
- 개편: 신규 경로(현재 뼈대 미표현). 다근거 트리거+빡센 손절+빈도제한 필수. structure.md 신규 작성.

### 07_entry (75 — 최대)
- 역할: 진입 결정·게이트·발주.
- 계약: 시나리오/반응 신호 → EV·순노출 조정 → grade·사이징 → OrderRequest.
- 중추: `execute/execution/executor.py`[걸침 risk·manage·strategy] · `entry_pipeline.py` · `gate_policy.py` · `blended_avg_rr_gate.py` · `risk/risk/seq_quality.py`[SEQ SSOT] · `decide/grade/grade.py` · `threshold_resolver.py` · `decide/signal/alt_gate.py` · `observe/analysis/entry_quality_score.py` · 브로커 `base.py`·`binance_virtual.py`·`paper_broker.py`[걸침 manage]
- 개편: RR 하드컷 폐지→EV(승률×RR). 심볼당 방향 충돌 조정 신설. 반응형 데이터 경로 명시.

### 08_risk (25)
- 역할: 리스크 게이트 + 재검증 루프(불가침 안전층).
- 계약: 진입/사이즈증가 요청 → 청산가 거리·heat·사이징·킬스위치 검증.
- 중추: `risk/risk/risk_engine.py` · `kill_switch.py` · `kelly_sizing.py` · `leverage_policy.py` · `correlation_guard.py` · `duplicate_position_guard.py` · `vol_target_sizing.py` · `drawdown_damper.py` · `fee_edge_gate.py` · `execute/execution/grade_sizing.py`
- 개편: **리스크 재검증 루프 신설(피드백1, 최시급)** — 승격·불타기 사이즈증가가 게이트 재통과. 축소는 게이트 없이 즉시.

### 09_manage (59)
- 역할: 포지션 관리(승격·축소·불타기·손절익절 실행).
- 계약: 오픈 포지션 + 심볼상태 → 관리 액션(진입≠관리 유연 전환).
- 중추: `manage/manage/position_monitor.py`(1904줄) · `style_manager.py` · `pyramiding_engine.py` · `chandelier_stop.py` · `tp_downward.py` · `triple_barrier.py` · `breakeven_r.py` · `learn/ai_native/action_executor.py`·`orchestrator.py` · `execute/execution/position_state.py`
- 개편: 불타기=되돌림 트리거(1% 아님). 승격 손절=익절분 방어+구조(본절 당김 아님). 2차진입 duplicate guard carve-out. 단타↔스윙 양방향 전환.

### 10_learn (46)
- 역할: 성적표·학습·성과 되먹임.
- 계약: 청산 결과 → 스타일별·승격 코호트 성적표 → 전략 레시피 파라미터 갱신.
- 중추: `learn/review/data_rollup.py` · `trade_logger.py` · `position_reconstructor.py` · `attribution.py` · `shadow_runner.py` · `feature_ic.py` · `learn/ai_native/self_evolution.py` · `weapon_weights_store.py` · `paired_challenger.py`
- 개편: **성과→전략 되먹임 루프 신설(피드백2)** — S5 rollup에 by_strategy·승격 코호트 차원 추가.

## 3. flow 68파일 → 30파일 distill 맵 (요약)

| 현재 flow 파일 | → structure.md 흡수처 |
|---|---|
| STRATEGY_LAYER_DESIGN.md | 04_strategy (최상위 SSOT) |
| MARKET_ANALYSIS_OBSERVE_REDESIGN.md | 01_observe_market |
| SR_ALGORITHM/SR_OBSERVE/CONFLUENCE_ZONE_DESIGN | 03_levels |
| DIRECTION_LOGIC_REDESIGN, SIGNAL_SCENARIO_REDESIGN | 04_strategy + 05_scenario |
| STYLE_SEPARATION_DESIGN, TF_STYLE_SR_REDESIGN | 05·06·07 분할(스타일 소유권) |
| ENTRY_GATE/ENTRY_ORDER/STEP4/ZONE_SCENARIO_OVERHAUL | 05_scenario + 07_entry (0-fill 진단 3중복→최신본 흡수) |
| PAPER_RESTING_LIMIT_DESIGN | 07_entry |
| POSITION_MANAGE_REDESIGN, S5_STRUCTURAL_SL_ENFORCE_SPEC | 09_manage (+risk) |
| GRADED_ENTRY_*(2파일) | §a→07_entry, §b/c→09_manage, 바운드→08_risk 3분할 |
| MARKET_PHASE_READING_REDESIGN | 01+04+05 3분할 |
| WFA_GATE_DESIGN | 10_learn |
| 각 leaf plan/research (22×2) | 해당 컴포넌트 plan/research로 재배치 |
| SYSTEM_FLOW_MAP.md | 루트 잔존(전역 운영맵, 재라벨링) |
| README.md, MIRROR_SWEEP.md | 폐기→신규 인덱스로 교체(미러 스윕=완료 아카이브) |
| infra/* 14파일 | 재편 밖 유지 |

## 4. 대표님 결정 필요 (3건)

- **A. 신호엔진 무기군 34개 위치** — scenario 하위 `engines/` 서브그룹(10개 유지) vs 별도 11번째 폴더. 추천=scenario 흡수(엔진=시나리오의 재료, 대표님 "전략마다 엔진 조합"과 정합). 단 규모(34개)상 별도 폴더도 일리.
- **B. infra 42파일** — 재편 밖 유지(추천, 매매 로직 아님) vs 11번째 그룹. 추천=밖 유지.
- **C. thesis 귀속** — 조사는 "재검증 게이트"라 reactive 근처로 봤으나 실체(thesis_builder)는 scenario fire 경로. 추천=05_scenario 귀속(fire 재검증은 scenario 생애주기의 일부).

## 5. shim·걸침 처리

- **shim 32개**(11줄 wrapper, execute/execution 17 + decide/signal 15): 소속=타깃 컴포넌트, 상태=legacy, 재편 시 삭제 후보로 각 structure.md에 [shim] 태그.
- **걸침 15건**(executor.py=entry+risk+manage+strategy 등): 주 소속 1곳 + structure.md에 [걸침] 명시. 실제 코드 분할은 개편 구현 슬라이스에서 결정(문서 재편 단계 아님).

## 6. 실행 순서

1. ✅ 마스터맵(이 문서) — engine/flow 전수 매핑 완료.
2. ⬜ 대표님 §4 결정 3건 확정.
3. ⬜ 30파일 생성(flow/NN_<component>/ × plan·research·structure). 기존 68파일 내용 distill.
4. ⬜ 참조 갱신(README 신규 인덱스, PROJECT_FILE_INDEX·DOC_PLACEMENT 반영) + 유실 0 검증.
5. ⬜ 이 tasks 파일 삭제(distill 완료).
