---
type: design
status: active
updated: 2026-07-16
component: 03_strategy
tags: [crypto, flow_v3, goal, strategy, opinion, final_form]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/strategy/
reference_live: trade/strategy/** · engines · families/*/roster.py
---

# 03_strategy — Goal (최종 구현 형태)

> **상위 계약:** [PLAN.md §설계 철학](../PLAN.md). 03은 **골격 품질의 심장** — 전략별 탐지 증거를 조합해 구조화 의견을 만든다. 어떤 엔진도 발주하지 않으며, 증거 개수 자체를 보편 진입 문턱으로 쓰지 않는다.

---

## 0. 한 줄

**전략별 탐지 증거를 조합해 “왜 / 어느 쪽 / 어떤 상황 유형 / 무엇이 무효화인가”를 구조화 의견으로 낸다.**
시나리오 좌표 확정·경제적 edge 승인·기회 선택·주문·최종 수량은 하지 않는다.

---

## 1. 정체 — 엔진 개혁 (탐지기 강등 + 조합)

```text
01 observe ── ObservationFrame (시점·출처·품질이 있는 시장 사실)
                    │
                    ▼
03 strategy  ── detector 실행 → SignalDetection[] → 조합/등급 → StrategyOpinion
                    │
                    ▼ candidate 또는 명시적 abstain
04 scenario  ── 사건 기반 도면
```

- **엔진 = 탐지기(detector)**: 03 registry가 01 ObservationFrame을 입력으로 실행한다. 구체 신호 알고리듬은
  **”내 조건이 지금 충족됐다”는 탐지만** 내며 독립 발주 권한은 없다.
- **전략 = 조합기**: 관련 탐지기 묶음 + regime/situation 조건으로 **탐지들을 조합**해 확신 등급을 매긴다. **다양성(독립 탐지기)은 무기로 유지**하되, 발주 결정은 조합에 집중.
- **등급 = 증거 요약**: grade는 검증된 경제적 edge나 risk budget이 아니다. 04의 geometry·비용후 `EdgeEstimate`와 06의 hard cap 없이는 size/leverage를 올릴 수 없다.
- **시나리오(04)**: candidate 의견은 전략에 전단사로 등록된 단 하나의 Blueprint로만 사건 기반 도면을 생성한다. abstain은 도면을 만들지 않는다.

전략 1 : 시나리오 1 (왼쪽 절반) · 탐지기 N ⊆ 전략 1 (로스터 engines).

---

## 2. 최종 구현 형태

### 2.1 StrategySpec (로스터)

| 필드 | 역할 |
|---|---|
| `strategy_id` | **풀네임** 필수 (`A_pullback_swing` …) — 약칭 금지 |
| `label` | 사람용 성격 이름 |
| `engines` | frozenset 엔진 이름 전수 |
| `blueprint_id` | 04가 소유한 고유 Blueprint ID. 전략과 전단사 |
| `family` | 엣지 패밀리 — `StrategyFamily` Enum 5값(S08, DESIGN §6). 자유 문자열 아님 |
| `variant` | 그 패밀리 안에서 이 무기가 무엇을 달리 하는가 (패밀리 안 유일) |
| `mechanism` | 엣지 메커니즘 1문장 (사람이 읽는 가설 선언) |
| `evidence_status` | 동작검증 / 연구채택 / 성과승격 — 상향은 `evidence_ref` 필수 |
| `trade_style` | scalp/day/swing |
| `default_situation` | S1…S9 (04 Goal 카탈로그) |
| `regime_condition` | 언제 의견 허용 |
| `entry_condition` | min_rr, 허용 모드 등 |
| `state` | ACTIVE / DISABLED_MAINTENANCE … |

### 2.2 StrategyOpinion (시나리오 입력)

```text
StrategyOpinion:
  strategy_id, symbol, side,
  detections[],                 # 어떤 탐지기가 발화했나 (조합 근거)
  confluence_score,             # 조합 강도 (다중 확증 정도)
  grade,                        # S/A/B/C — confluence_score → 등급 (06 티어 키)
  situation_archetype_hint,     # 04 템플릿 선택
  anchor_hints[],               # 레벨 id/가격 힌트 (확정은 04+02)
  invalidation_intent,            # 무효화 의미, 가격 아님
  reason, disqualifiers[],
  style,
  capital_prior_hints,          # 거시 prior 슬롯 (후순위)
  disposition: CANDIDATE|ABSTAIN
```

### 2.3 등급·강도 (= 공격성의 입력)

- **grade = 상관 조정된 증거 품질 요약**이며 설명·귀속용이다.
- 보편적인 탐지기 개수 문턱은 없다. 전략 spec이 요구하는 핵심 evidence가 충족되면 단일 고품질 탐지도 candidate가 될 수 있고, 여러 상관 탐지는 그룹당 상한으로 중복 감쇠한다.
- `grade`만으로 size/leverage를 정하는 경로는 금지한다. 04 이후 `net_edge_lcb > 0`, execution capacity, 06 hard ceiling의 최소값만 최종 예산을 정한다.

### 2.4 패밀리 (엣지 가설 축 — S08 재정의 2026-09-08)

패밀리는 **폴더 조직이 아니라 엣지 가설의 축**이다(구 서술 "로스터를 패밀리 폴더로 나눈다"는
폐기 — 폴더는 `weapons/<strategy_id>/` 1무기 1폴더이고 discovery 계약이 그것을 강제한다).
시나리오 기하의 정본은 여전히 04 situation 카탈로그다.

값 도메인 = `strategy/spec.py`의 `StrategyFamily` 5값(DESIGN §6):

| 패밀리 | 메커니즘 | 현 무기 (19) |
|---|---|---|
| `TREND_CONTINUATION_EXPANSION` ① | 방향 지속·확장 구간에서 비용보다 큰 이동 | B·A5·A6·A·L3·BM1·BM2·BM3·C2 (9) |
| `STRUCTURE_RECLAIM_FAILED_BREAK` ② | 이탈 후 회복 = 지속 실패 | L1·S·L2·L4·RF1·C1 (6) |
| `CROSS_SYMBOL_RELATIVE` ③ | BTC/동종 대비 상대 움직임의 후속 정보 | **0** (RS·시장관은 `observe/market_view.py` 기회 배분에만 있고 detector 없음. **S10(2026-09-09) 이 무기 0 을 유지하기로 측정으로 확정**: RS 순위 IC 는 라이브 지평에서 유의하게 **음수**, lead-lag 는 공통 beta 제거 후 family 보정에서 살아남은 칸 0 — 엣지의 부호도 아직 tilt 계수로 옮기지 못했는데 무기를 세우는 것은 순서가 아니다. [증거](../pipeline/results/session_20260909_s10_rs_vs_leadlag.md)) |
| `POSITIONING_FUNDING_IMBALANCE` ④ | 과밀 포지션·비용·청산 압력의 조건부 기회 | RF3·RF4·RF6·R (4) |
| `EXECUTION_RESEARCH` (연구 가설) | 호가 불균형 마이크로 | **0** (집행 개선 근거로만 — S12) |

규율 셋:

- **재분류는 계보를 끊지 않는다.** durable key 는 `strategy_id`·`blueprint_id`·`detector_id`·`style`
  이고(calibration 셀 키 = `(strategy_id, regime, side, style)`), `family` 는 그 어디에도 없다.
  그래서 라벨만 갈아도 과거 성적표·near-miss census 는 그대로다.
- **부팅 fail-closed(invariant 9).** 도메인 밖 `family` · 같은 패밀리 안 중복 `variant` ·
  근거(`evidence_ref`) 없는 `RESEARCH_ADOPTED` 이상은 조립에서 죽는다(`strategy/manifest.py`).
- **조회는 `StrategyRegistry.specs_in_family()` 하나.** 상태(ACTIVE/PASSIVE)를 섞지 않는다 —
  권한을 물을 때만 `entering_specs` 와 교집합을 취한다.

### 2.5 외부 데이터 슬롯

01 MarketContext → `capital_prior_hints` / 관리 prior.
**지금 필수 자동 주입 아님** — 인터페이스 자리만 최종 형태에 존재.

### 2.6 무효화 의미 소유 + 돌파/유지 라우팅 (SL 3자 소유의 03 몫)

- **`stop_seed` = 좌표가 아니라 무효화의 *의미*.** "내 논지가 어디서/어떤 조건에 죽나"(예: "깊은 지지 종가 이탈", "스윕 극점 재돌파"). 실제 가격은 02가, 버퍼·종가규칙 조립은 04가 한다([04 Goal §5.0](../04_scenario/Goal.md)). **03은 제네릭 ATR SL을 만들지 않는다.**
- **스타일이 SL 폭을 정한다:** scalp = 미세지지 tight, swing = 깊은구조 wide. 같은 눌림도 style로 무효화 레벨이 달라진다.
- **돌파 vs 유지 라우팅 = 03 소유:** 01 접근성격 detection(거래량·CVD·흡수·터치·모멘텀)을 조합해 같은 매물대에서 **돌파(B_breakout/S1) vs 유지(A·L/S2·S3)** 를 고른다. 조합이 애매(coinflip)면 저등급 → 진입 0([04 Goal §4.4](../04_scenario/Goal.md)).

---

## 3. 입·출력 · 경계

| in | out | 금지 |
|---|---|---|
| 01 Snapshot, 02 LevelBook | StrategyOpinion[] | broker.submit |
| | CANDIDATE/ABSTAIN | Scenario 필드 최종 확정 |
| | | 평행 주문 경로 |

**비범위:** 04 도면 스키마 본문, 05 fire, 06 사이징 최종, 엔진 파일 전부 이 문서에 나열(로스터 SSOT).

---

## 4. 불변

1. 전략 없는 시나리오 생성 금지 (04와 공동).
2. `strategy_id` 풀네임.
3. 의견만 — 실행 우회 금지. **엔진(탐지기)은 발주 못 한다.**
4. 탐지 개수만으로 candidate를 허용·거부하는 하드 K-of-N 금지. 필수 evidence와 품질·상관조정 규칙은 전략별 spec에 명시한다.
5. DISABLED 전략은 의견/시나리오 생성 거부.
6. **03은 시스템에서 on/off가 허용되는 유일한 층이다** — 개별 전략/무기를 로스터 `state`(ACTIVE/DISABLED)로 켜고 끈다. 파이프라인 나머지 층은 필수 장기라 `*_ENABLED` 토글 대상이 아니다([PLAN §env 정책](../PLAN.md)).

---

## 5. 완성 조건

> 2026-08-01 실물 동기화 감사 — 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [~] StrategySpec + Opinion 스키마 — 스키마 자체는 완료(`strategy/spec.py`·`models.py:207-283`+테스트), 단 문구의 confluence_score·grade는 S9-7 승인으로 **삭제된 필드**(문구 stale)
- [x] **엔진 = 탐지기 어댑터** (탐지만, 발주 권한 없음) — `strategy/detector.py:44-51` Protocol + arch test `test_architecture.py:16,31`
- [~] **조합기: 1..N 탐지 → 연속 evidence** — 하드 K 부재+그룹내 max 감쇠 완료(`confluence.py:24-29`+테스트), breadth/grade는 삭제됨(문구 stale)
- [x] 결측·모순·불충분 evidence → 명시적 ABSTAIN 테스트 — `confluence.py:136-155` + `test_confluence.py:99,109`
- [x] StrategySpec ↔ ScenarioBlueprint 전단사 및 unknown fail-closed 테스트 — `registry.py:27-44` + `test_registry.py` + boot 불변식(`manifest.py:318`)
- [x] 파일럿 3전략 이상 Opinion 생성 (A_pullback_swing, B_breakout_day, S_sweep_reversal_swing) — 3종 전부 ACTIVE + `test_pilot_detectors.py`
- [x] CANDIDATE → 고유 04 Blueprint 연결 스모크 — `app/scan.py:482→829` + `test_materializer.py`·`test_scan.py`
- [ ] 로스터 33 id와 문서 동기화 스크립트/테스트 — 미구현. 현행 roster=**19 ACTIVE**라 "33" 수치 자체도 stale(재정의 필요)

---

## 6. 참고

`trade/strategy/strategies.py`, `families/*/roster.py`, 엔진 TradeSignal.
라이브는 방향만 zone에 던지는 경로와 own-level이 혼재 — V3는 **Opinion → 04 도면**으로 단일화.

---

## 7. flow_V2 하베스트 반영 (2026-07-16)

### 7.1 Confluence 산식 = 6직교그룹, 그룹별 연속 상한 (가짜 확증 차단)
- 그룹은 `{structure, volume_flow, trend_momentum, positioning_sentiment, cross_asset_macro, execution_liquidity}` 여섯 개로 고정한다. 각 그룹 내부 상관 evidence는 합산하지 않고 max/신뢰도 감쇠로 요약한다. 검증 전 연구 배수는 운영 기본값으로 고정하지 않는다.
- 등급은 설명용 bucket이며 도면 생성과 size의 보편 hard gate가 아니다. 전략별 필수 evidence가 없거나 서로 모순이면 `ABSTAIN`한다.

### 7.2 진입 렌즈 실증 등급 (진입 ≠ 익절 좌표)
- 1차축 = 수평 S/R·VPVR·VWAP[연구 근거] / 2차 = 청산맵 / 가산 = 라운드넘버·MA·피봇.
- **피보·엘리엇 = 진입 좌표 반증(record-only)**, 단 피보확장(1.272/1.618)·엘리엇 목표는 **익절 참조로는 유효**.

### 7.3 소진 게이트 (끝물 추세추종만 차단, 돌파는 허용)
- `is_exhaustion = High ADX + Low Hurst`(keystone) → climax/소진 국면 **순방향 추종** 신호는 03 detection 단계에서 skip/block. "돌파 자체는 허용, 소진 후 추세추종만 자름."

### 7.4 귀속·short 원칙
- **attribution·p_win = archetype-keyed**(observe_family SSOT 유도). engine-keyed면 추세/모멘텀 archetype이 engine native MR revert prior(0.55) 상속→EV·Kelly 무력화. min(trend,revert) capital-safety 가드.
- **short = 방향 veto 아님** — hit-rate는 롱과 대칭, tail(스퀴즈·relief·funding)만 나쁨 → `f=EV/rr`이 낮은 p̂→작은 사이즈로 **자동 흡수**. G6 short-lock은 EV 미입증 시 임시 비활성(검증 후 복권)이지 영구 veto 아님.

### 7.5 가져오지 말 것
- 하드 K-of-N 합의 발화(√N_eff breadth 삭감→IR 캡; 연속 사이즈 배수로) · conviction/gate_score 기반 사이징(AUC 0.49~0.53 무변별) · 피보/엘리엇 진입 좌표.
