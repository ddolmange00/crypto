---
type: whitepaper
status: active
updated: 2026-07-10
component: 00_overview
question: 시스템 전체가 어떻게 하나로 도나 (철학·불변식·조감도·재설계 종합)
flow: 전체
tags: [crypto, whitepaper, overview, philosophy, invariants, roadmap, ssot]
---

# 00 전체 조감 — 철학 · 불변식 · 재설계 종합

> **이 문서가 답하는 질문:** 관측→레벨→전략/시나리오→진입→리스크→집행→관리→학습의 8개 컴포넌트가 어떻게 **하나의 주문 단일경로**로 도는가(조감), 이 시스템이 무엇을 지키는 사상 위에 서 있는가(철학), 무엇이 절대 위반될 수 없는가(불변식), 그리고 8개 파일이 각자 제시한 "정점 재설계"가 어떻게 하나의 통합 로드맵으로 수렴하는가(종합).
>
> 이 문서는 개요다 — 상세는 전부 `01_observation.md`~`08_infra_ops.md`로 위임한다. 여기서는 **연결·순서·교차축**만 서술한다.

---

## 1. 시스템 한 문장

> **크립토 perp 무기(엔진 40여 종)가 시장을 관측해 방향 의견을 생산하고, 그 의견을 구조 좌표 위의 계획형 시나리오로 큐잉했다가, 가격이 되돌아오면 EV·등급·사이징을 확정해 단일 리스크 초크포인트를 통과시켜 발주하고, 보유 중에는 5초 주기로 손익비대칭을 관리하며, 청산 결과에서 net-R을 배워 되먹이는 — 실거래가 물리적으로 차단된 페이퍼/데모 자동매매 시스템.**

핵심 문장 하나로 압축하면: **전략은 의견만 내고, 주문은 단일경로로만 나가며, 국면·매크로는 방향을 막지 않는 소프트 prior이고, 학습은 가드 아래에서만 되먹인다.**

---

## 2. 조감도 — 하나의 주문 단일경로

관측부터 학습까지 8개 컴포넌트가 **직렬 한 줄**로 흐른다. 반응형(WS 급변)조차 별도 발주경로가 아니라 같은 큐로 합류한다(enqueue-only). 각 블록의 상세는 우측 파일로 위임한다.

```
[01 관측]  시장·매크로 국면(소프트) + 심볼 MarketSnapshot(캔들·지표·미시구조)      → 01_observation.md
   │        · 단일 진입점 get_snapshot() · forming-drop(lookahead 차단) · regime=소프트 prior
   ▼
[02 레벨]  SR 존·피보·swing·손절바닥·익절정책 = 가격 좌표의 단일 생산자(SSOT)         → 02_levels.md
   │        · zone_scenario가 최대 소비자 · 방향은 만들지 않음(지지=롱후보는 setup)
   ▼
[03 전략·시나리오]  엔진 evaluate()→후보→argmax → 전략 태깅(strategy_id·fire_mode)   → 03_strategy_scenario.md
   │        → build_zone_scenario(구조 좌표 geometry) → 시나리오 큐(디스크 영속)
   │        · born_pct 불변식(되돌림 강제=끝물 FOMO 차단) · WATCH→APPROACH→ENTER 상태기계
   │        ┌── [반응형] WS 급변 → route_fast_path_signal_to_scenario → 위 큐로 enqueue-only 합류
   ▼
[fire]  가격이 zone 좌표 도달 → 좌표 재앵커 + 전략 재판정 + thesis(D1~D7) 재검증
   │
   ▼
[04 진입]  EV(p_win×RR) → 등급(A+/A/B/C=사이즈 tier) → SEQ 타이밍 → 사이징 곱 → qty   → 04_entry.md
   │        · OrderRequest 조립 = ⭐발주 seam(유일 조립점)
   ▼
[05 리스크]  evaluate_order = 발주 직전 유일 chokepoint(모든 진입·증액 통과)             → 05_risk.md
   │        · kill_switch · 청산버퍼 · heat · 총증거금 예산 · 전수 사유 누적(안전 사유만 hard-block)
   ▼
[집행]  broker.submit_order = 유일 발주 지점(dumb execution) · mainnet 3중 게이트 raise  → 08_infra_ops.md
   │
   ▼
[06 관리]  5초 monitor: MAX_LOSS_R·thesis무효화·SL/TP·트레일·부분익절·승격·불타기      → 06_manage.md
   │        · 청산=reduce_only · 증액=리스크 게이트 재통과 · SL=no-retreat ratchet
   ▼
[07 학습]  trade_log → net-R SSOT 재구성 → 집계(engine_health·attribution) → 되먹임       → 07_learn.md
            · weapon_weights / shrunk_p_win / Kelly R-history (학습 venue=paper 고정)
            → 되먹임이 01의 관측 가중·04의 승률 prior·사이징으로 순환
```

주문 단일경로의 실증(03·08): `broker.submit_order` 호출자는 3곳(진입·ladder leg2·이벤트 축소)뿐이고 **세 곳 모두 submit 직전 `risk_engine.evaluate_order`를 통과**한다. 발주 지점 개수가 아니라 **리스크 게이트가 진짜 단일 관문**이다.

---

## 3. 설계 철학 (여덟 컴포넌트가 공유하는 사상)

| 사상 | 내용 | 근거 |
|---|---|---|
| **전략 = 의견 생산자, 주문 아님** | 전략은 컨텍스트 게이트·귀속·사이징만 얹는 참고 정책층. 롤백 = 레지스트리 비우기. 방향은 setup(엔진)이 소유. | 03 §1.0 |
| **주문 단일경로 = 리스크 초크포인트** | 모든 발주·증액이 `evaluate_order` 하나를 통과. 우회·병렬 발주경로 부재. 반응형도 enqueue-only 합류. | 03·04·05·08 |
| **regime/macro = 소프트 prior** | 국면·매크로·BTC 앵커·conviction은 사이즈·선별·prior만 조절. **방향 hard-veto ZERO**(도리#1). 2026-06-15 confluence·regime_side_gate·thesis D3 전부 폐기. | 01·03·04·05·06 전부 |
| **학습 = 가드 아래 되먹임** | net-R SSOT(수수료 반영·진입시점 불변) · 학습 venue=paper 고정 · lookahead 3중 차단 · 클램프·최소표본·fail-closed. 무효 데이터로 배우느니 안 배운다. | 07 |
| **crash-only 복구** | 정상 시작이든 크래시 재기동이든 동일 경로로 디스크 상태 복구. 별도 recovery 모드 없음 → 복구 코드가 매 기동 검증됨. | 08 §1-6 |
| **과정 무겁게 · 산출 얇게** | 조사·검수·교체 전 오프라인 검증은 무겁게, 산출물은 via-negativa로 얇게. dead weight(zone_score·dead 학습경로)는 부채로 인식. | 02·07 §2 |
| **배선 전 오프라인 검증 필수** | 관측을 결정에 연결하되(관측 연옥 졸업), 연결은 **라이브 관측-병행이 아니라 과거 데이터 오프라인 검증**(백테·CPCV·replay·AUC>0.55·Park-Irwin·pytest) 통과 뒤에만. 검증은 교체 *전* 오프라인에서 끝낸다. | 01·02·03·07 §2 |
| **팀 스케일 (개인 규모 판정 금지)** | 작업 주체 = 클로드 에이전트 팀, 서버·하드웨어·AI 구독은 필요 시 증설 가능. **"개인 규모/1인/개인 봇"을 기각·범위축소 근거로 쓰지 않는다** — 기각/채택은 오직 기술 근거(회귀 위험·아키텍처 직교·확장 병목 등)로. | 08 §2-3(event-bus 재판정) |
| **재설계 = 전면 교체 (도리 B)** | 컴포넌트를 바꿀 땐 구 시스템을 살려두고 신 로직을 관측(record-only/shadow/dry-run/병행)하는 이행을 쓰지 않는다. **검증은 교체 전 오프라인**(백테·replay·REFUTE·pytest) 완료 → 기존 파일 수정 or 삭제-후-신규로 **전면 교체** → 교체 후 구 로직·이행 플래그 잔존 0. 의존 순서는 유지하되 각 단계 = 교체 슬라이스. | 07·08 §2-4 |

---

## 4. 불변식 총표 (재설계에서도 위반 불가)

이 시스템의 red line. 8개 파일 전부가 서두에 이 불변식을 재확인하며, 어떤 재설계도 이 위에서만 이뤄진다.

| # | 불변식 | 의미 | 상세 근거 |
|---|---|---|---|
| I1 | **실거래 절대 차단** | 공개 GET/WS만·서명/주문 경로 물리적 부재 · mainnet URL은 자격증명 있어도 3중 게이트 raise · broker=dumb execution | 01 §1-1 · 08 §1-4·1-5 |
| I2 | **kill_switch 우회 금지(최상위)** | 진입 fail-CLOSED(손상 시 차단)·청산 fail-OPEN(갇힘 방지) 비대칭 · 디스크 영속 3중 · 어떤 게이트/명령도 우회 불가 | 05 §1-4 · 06 §1-1 · 08 §1-5 |
| I3 | **주문 단일경로** | 발주·증액 전부 `evaluate_order` chokepoint 통과 · 발주 seam 1개 · 반응형 enqueue-only · Tier1Dispatcher 즉시발주 dormant | 03 §1.7 · 04 §1.12 · 05 §1-0 |
| I4 | **regime/macro = 소프트 prior, 방향 hard-veto 금지** | 리스크 게이트만 hard-block 허용하되 **비방향(안전) 사유만** | 01·03·05 전부 |
| I5 | **lookahead 금지** | forming-drop(closed 봉만)·filtered/forward-only regime·인과창 ±2s·shadow running-mark·WFA purge+embargo | 01 §1-5 · 07 §1.5 · 08 §1-9 |
| I6 | **사이즈 증가 = 리스크 재통과** | 불타기·승격·add-on·ADD_PARTIAL·HEDGE 전부 `submit_order_with_risk_gate` 재검 | 06 §1-8·1-9 |
| I7 | **SL = no-retreat ratchet** | 모든 SL write는 `set_stop_loss`(롱 상향만/숏 하향만) 단일 경로. 승격 SL 넓힘도 거부 | 06 §1-5·1-6 |
| I8 | **좌표 계산 SSOT** | 가격 좌표는 02에서만 생산 · 소비처 로컬 재계산 금지 · net-R은 reconstructor에서만 | 02 §1.12 · 07 §1.0 |

---

## 5. Part 2 재설계 종합 — 통합 로드맵

8개 파일은 각자 "정점 재설계"를 제시했다. 그 결정들을 하나로 묶으면, **골격(단일경로·SSOT·소프트 prior·불변식)은 폐기가 아니라 완결 대상**이며, 재설계는 **동일한 몇 개의 교차축**을 서로 다른 컴포넌트에서 반복 조준한다.

### 5-1. 공통으로 반복 등장하는 교차축 (파일 경계를 관통)

| 축 | 무엇 | 어느 파일에서 반복되나 | 공통 해제 조건 |
|---|---|---|---|
| **A. 관측→결정 배선(측정 연옥 졸업)** | 값진 신호가 `record-only`로 축적만 되고 결정에 안 닿음 — BTC 앵커·conviction·zone_score·S-fire·weapon_weights·engine_params·by_strategy | **01·02·03·04·07 전부** (이 시스템의 최대 반복 실패 모드) | **과거 데이터 오프라인** forward AUC>0.55 / Park-Irwin / CPCV 게이트 통과 후 **전면 배선**(라이브 관측-병행 없이 — 도리 B) |
| **B. EV prior un-gate 해제** | 추세형 `PRIOR_TREND=0.505·k=5000`(임시) → 문헌값 `0.40·k150/70` 복귀 = EV 추세 차단 재도입 | 03 §2·04 §1.5·07 §1.4.2 (값 3파일 일치) | 추세 스캘핑 알고리즘 완성 + Stage-2 봇 paper 실측 승률 |
| **C. shrinkage k 통일** | k값 3종 산재(weapon 20 / EV 5000 / 문헌 150·70)를 Bühlmann `k=EPV/VHM`(`estimate_shrink_k_epv_vhm`) 단일 SSOT로 | 01 §2·04 §2·07 §2 (R1) | 전략/엔진 패널 표본 축적(VHM 추정 가능) |
| **D. R 좌표계 확정(회계 R=SL-거리 유지)** | 실현 −1.12R = 타이트 스톱이 왕복 fee 증폭(회계적 필연). **판정(lead)**: 회계 R 은 SL-거리 분모 그대로 유지하고 fee/funding 은 **EV `cost_R` 단일 지점**에서만 반영한다 — 06 의 fee-inclusive R 재정의는 리스크 이중반영(분모 fee + EV fee) 위험이라 **기각**. 06 레버는 R 분모 변경이 아니라 **최소 스톱거리 하한**으로 왕복-fee 증폭을 막는다 | 04 §2(cost_R 단일 반영)·05 §2(tail/R한도)·06 §2(최소 스톱거리 하한) | **04+05+06 공동 슬라이스** · 실측 fee identity forward 검증 |
| **E. 곱셈 사이징 → 단일 확률-EV-Kelly** | 10-factor 곱(이중카운트·기하붕괴) → 단일 p̂→EV→Kelly. 축소배수는 fraction/prior 2채널로 | 04 §2(핵심)·05 §2(4층 예산이 이를 감쌈)·06(dd→fraction 정합) | 백테 패리티(F2) + 2-lens REFUTE |
| **F. 국면×스타일 매트릭스 + 상관조정** | 전략 커버리지 9셀 완결(레인지 전략 신설·fade 번들) · 상관 이중카운트 보상(BR_eff·cluster budget·N_eff) | 03(전략 매트릭스)·05(cluster 예산)·01(BR_eff)·07(by_strategy) | S5 by_strategy 성적표 소비 배선 |
| **G. 확률 국면(soft posterior)** | 이산 regime 라벨 → JM/BOCPD posterior 확률 → threshold cell soft-weight | 01 §2(핵심) | filtered/forward-only(lookahead 금지) + P4 패리티 |
| **H. 백테-라이브 패리티(one-path-two-clocks)** | 시뮬레이터가 scenario/thesis/EV/risk/manage를 우회 → 라이브 함수 공유·클록만 교체 | 03·04·05·07·08 **전부의 선결** | F2 spine C — 오프라인 parity replay 통과 후 **분기 근사 삭제·`use_scenario_path` 플래그 제거**(도리 B 전면 교체) |

### 5-2. 의존 순서 (무엇이 무엇에 선행하나)

재설계는 **교체 전 오프라인 검증 → 전면 교체** 순으로만 진행한다(도리 B — 라이브 관측-병행 단계 없음). 의존 순서 자체는 유지하되, 구 로드맵의 "거동보존 record-only 병행" 단계는 제거하고 "측정 게이트"는 **교체 전 오프라인 검증**으로 흡수한다. 파일 경계를 넘는 전역 순서:

```
0단계 [기반·order-path 무관]
   · 백테 패리티 F2 (축 H, 도리 B 전면 교체) ── 거의 모든 파라미터 검증의 선결
   · provenance/freshness 집행 (01 M1) · 문서-코드 드리프트 정정 (02 M0·06·08)
        │
1단계 [교체 전 오프라인 검증·게이트 구축 — 배선의 관문]
   · 과거 데이터로 검증할 설계: regime posterior(01 M2)·HAR-RV vol_forecast(01 M3)·zone tier(02 M1)·classify_state SSOT(06)·k 자동정박(07 M2)
   · 오프라인 검증 게이트 구축: Park-Irwin(02 M3)·CPCV+PBO/DSR(07 M3·M4)·conviction AUC(01 M4)
   · (라이브 거동 무변경 — 단, record-only "병행 관측"이 아니라 과거 데이터 오프라인 검증이다. 통과하면 곧바로 2단계 교체로 넘어간다)
        │
2단계 [거동변경 = 오프라인 게이트 통과 후 전면 교체, 2-lens REFUTE]
   · R 좌표계 재정의(축 D, 04+05+06 공동) ← 가장 넓은 파급
   · EV prior 복귀(축 B) ← 추세 알고리즘 완성 하드 선결
   · 단일 Kelly 전환(축 E) · cluster/tail 리스크 층(05) · regime soft-weight 승격(01 M6)
   · (각 항목: 분기 근사·구 상수·이행 플래그를 삭제하며 전면 교체 — 병행 잔존 0)
        │
3단계 [신규 자동화 = 전면 교체·sign-off]
   · BTC 앵커/conviction size 배선(01 M5·M7) · Thompson bandit(07 M8) · S-fire 물질화(03)
   · 전략 risk budget 배선(축 F) · SL geometry 통합(02 M7, 최대 위험)
```

**전역 순서 원칙**: ①안전강화(05 P1 주간·max-DD 브레이커)는 order-path 무관이라 최우선 ②**교체 전 오프라인 검증·게이트(1단계)가 모든 거동변경(2~3단계)의 하드 선결** — 게이트 없이 파라미터를 live화하면 data-snooping 재방. 단 게이트는 라이브 관측-병행으로 얻는 게 아니라 과거 데이터 오프라인에서 통과시킨 뒤 곧바로 교체한다(도리 B) ③가장 파급이 넓은 **R 좌표계 재정의(축 D)**와 **EV prior 복귀(축 B)**는 각각 04+05+06 공동 슬라이스·추세 알고리즘 완성이라는 무거운 선결을 가지므로 2단계에 배치 ④교체 후 구 로직·이행 플래그 잔존 0 — 07·08 §2-4 가 이 도리 B 표준을 이미 이행하며, 01·02·04·05·06 의 이행 표현도 같은 표준으로 정합한다.

### 5-3. 재설계가 절대 건드리지 않는 것 (via-negativa 기각 목록)

전 파일 공통: event-bus 전면 전환 · ML meta-model 신설 · multi-agent LLM 확장 · 7-상태기계 · fade 엔진 통합(다양성 보존, 번들만) · 방향 hard-veto 재도입 — **전부 기술 근거로 기각("개인 규모"는 근거로 쓰지 않는다)**: event-bus 전면 전환 = parity 이득이 아키텍처와 직교 + 검증된 S0=0 안전코어 회귀 위험(08 §2-3, 팀·서버가 있어도 성립하는 판정) · ML meta-model/multi-agent = 실제 실패 지점(되먹임·검증 인프라)을 안 건드리는 복잡도 추가 · 방향 hard-veto = 도리#1 회귀. **골격(단일경로·SSOT·불변식)은 폐기가 아니라 완결하되, 개별 컴포넌트를 바꿀 땐 구 로직 관측-병행 없이 전면 교체(도리 B)한다** — "골격 완결"과 "컴포넌트 전면 교체"는 층위가 다르다.

---

*상세는 각 컴포넌트 파일로: [01 관측](01_observation.md) · [02 레벨](02_levels.md) · [03 전략·시나리오](03_strategy_scenario.md) · [04 진입](04_entry.md) · [05 리스크](05_risk.md) · [06 관리](06_manage.md) · [07 학습](07_learn.md) · [08 인프라·운영](08_infra_ops.md). 형식 계약 = [README](README.md).*
