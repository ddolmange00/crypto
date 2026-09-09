---
type: design
status: active
updated: 2026-07-16
component: 01_observe
tags: [crypto, flow_v3, goal, observe, final_form]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/observe/
reference_live: trade/observe/** · trade 스냅샷 소비 경로
---

# 01_observe — Goal (최종 구현 형태)

> **구축 방법론:** 최종 형태(본 문서) → 구현 계획 → 슬라이스별 재조사 후 구현.
> **상위 계약:** [PLAN.md §설계 철학](../PLAN.md). 01은 **골격 마찰 0**의 시작 — 사실을 시점·출처·품질과 함께 수집한다.

---

## 0. 한 줄

**사실을 시점·출처·품질과 함께 모은다.** (A) 장 전체·거시 맥락 + (B) 심볼 순수 시장 데이터 +
(C) 데이터 건강·시장상태 사실. **detector 실행·진입·등급·도면·주문은 절대 결정하지 않는다.**

---

## 1. 정체 · 세 갈래

```text
01_observe
  ├─ A. MarketContext        지수·캘린더·뉴스·센티 (장 전체)
  ├─ B. SymbolSnapshot       코어 심볼 OHLCV·마크·펀딩·OI·호가 …
  └─ C. DataHealth / MarketConditionSet  신선도·시장상태 사실
           │
           ▼
     02_levels / 03_strategy(조합) / (사람·대시보드) / 후순위 prior
```

| 갈래 | 소비자 | 하드 게이트? |
|---|---|---|
| A 거시 | 사람 1순위 · 후순위 03 capital prior · 08 관리 prior | **아니오** (킬·진입 거부로 쓰지 않음) |
| B 심볼 | 02·03·04 재료 · 차트 | 데이터 없으면 하위가 fail-soft |
| C 상태 | 03·05·06·08 | **아니오** — 01은 사실만 산출, 행동정책은 소비층 |

### 1.1 엔진 개혁 (소유권 단일화)

지난 "전략 개판"의 정체 = 엔진들이 각자 **독립 발주**. V3는:

- **시장 사실 수집·정규화 = 01.** 전략 이름과 registry를 모른다.
- **탐지기 정의·실행·수집 = 03/엔진 레지스트리.** 필요한 01 필드를 선언하고 `SignalDetection[]`을 만든다.
- **조합·등급·진입 의견 = 03.** detector가 broker/executor를 호출하지 않는다.

```text
ObservationFrame:
  coherent_watermark,
  market_context,
  symbol_snapshots[],
  source_health
```

---

## 2. 최종 구현 형태

### 2.A MarketContext (거시·시장)

**포함 (확장 가능 목록 — 고정 완결 아님)**

- 미국 주요 지수 상태 (NDX/SPX/VIX 등 가용 범위)  
- 매크로 캘린더 (FOMC/CPI 등) · 결과 플래그  
- 주요 실적 일정 (관련 시)  
- 헤드라인·센티 요약 (NewsAPI/CryptoPanic 등 키가 있을 때)  
- (선택) 세션 리스크 감각 입력 재료  

**산출 객체 (목표)**

```text
MarketContext:
  as_of, sources[],
  indices{}, calendar_events[], headlines[],
  quality: full|partial|empty,
  notes[]
```

**소비**

1. 사람 — 브리핑/대시보드 페이지 (UI는 예시 표면).  
2. 후순위 — `CapitalPlan` prior, 관리 이벤트 창 힌트 (자동 배선은 별 슬라이스).

### 2.B SymbolSnapshot (순수 심볼)

모든 snapshot은 재생·감사 가능한 비어 있지 않은 `frame_id`를 가지며, 02 이후 파생 객체가 같은 ID를 보존한다.

**심볼 집합** = 10_infra env 코어 6 (확장 시 동일 스키마).

**필드 감각**

| 군 | 내용 |
|---|---|
| 가격 | mark, last, (선택) mid |
| 캔들 | 멀티TF (1m~1d 등 정책 세트) — **닫힌 봉 기준** |
| 파생 | funding, OI, (선택) LSR, liquidations |
| 플로우 | taker/CVD 등 가용 시 |
| 품질 | stale, partial, source errors |

**관측 기하 후보 (확정 아님)**

- VPVR/프로파일 **입력 재료** → 02가 큰 S/R 확정  
- 스윙 고저, 빗각 후보 점 — **후보**만, SSOT 레벨 아님  

### 2.C DataHealth / MarketConditionSet

- 모든 필드가 `source/event_time/received_time/sequence/quality`를 운반한다.
- timestamp 미상은 fresh가 아니라 `UNKNOWN_TIME`, stream gap은 `GAPPED`다.
- primary regime(TREND/RANGE/TRANSITION/UNKNOWN)과 shock/liquidity/cascade/dislocation/contagion/event/data
  overlay를 중첩 상태로 산출한다.
- `ALLOW/HALT_NEW/REDUCE` 같은 행동은 01이 정하지 않는다.

**접근 성격 raw facts (03 detector의 입력)**

레벨(02)을 만났을 때 "깰까/버틸까"를 03이 라우팅할 수 있도록 01은 아래 raw facts를 공급한다.
분류·판정은 03 detector가 수행한다.

| 신호 | 돌파 쪽 사실 | 유지 쪽 사실 |
|---|---|---|
| 접근 거래량 | 레벨로 거래량 폭발·팽창 | 거래량 소진·수축 |
| 모멘텀/캔들 | 강한 임펄스·연속 방향봉 | 지친 grind·긴 윅 |
| CVD/흡수 | 방향 CVD 우위, 흡수 없음 | 레벨에서 반대 흡수 |
| 터치 횟수 | 다중 터치(레벨 약화) | 첫 터치(강함) |
| 펀딩/OI | 돌파 방향 쏠림 | — |

→ 이건 **판별 재료(사실)**일 뿐. 돌파/유지 판정·등급·라우팅은 03, 결과 학습은 09(§접근성격→실측 돌파율).

### 2.D 캐시·갱신·신선도

- TF/심볼별 TTL 캐시 (불필요 재호출 방지).
- 실패 = **빈/부분 + 명시 quality**. 가짜 캔들로 진입 유도 금지.
- lookahead 금지 (미래 봉·미확정 봉을 확정처럼 쓰지 않음).
- **신선도(지연) 예산** — 저TF 스캘핑(1m/3m) 전략엔 스냅샷 지연 자체가 엣지 손실. 심볼·TF별 max staleness를 두고, 초과 시 quality=stale 표기 → 03이 저TF 진입을 보수화/스킵. (공격형 = 좋은 자리 크게이므로, 자리 신선도가 품질의 일부.)

---

### 2.E MarketView — 교차심볼 READING (S07 개정)

`observe/market_view.py` 는 BTC 앵커 편향(`btc_bias`)과 심볼별 상대강도 순위(`rs_rank`), 그리고
그 순위를 만든 원재료(`rs_inputs`)를 **관측으로만** 낸다.

- **S07(R4 §2-c 항목 5) 이전**: 이 모듈이 3심볼 유니버스(앵커 + RS 1위/최하)와 고정 2R/2R/3R
  방향 노출 예산까지 소유했고, 04 게이트가 그것을 후보 조립 **전**에 멤버십으로 적용했다.
- **현재**: 두 규칙 모두 폐기됐다. 06 의 `risk/joint_allocation` 이 편향·순위를 **조건부 수익분포의
  입력**(μ 조정항)으로 소비하고 크기는 공동 배분이 정한다. 이 계층은 아무것도 배제하지 않는다.
- `inputs_active`(구 `selection_active`) = 그 READING 을 만들 수 있었나. False 면 06 은 조건부
  조정을 적용하지 않을 뿐 공급을 줄이지 않는다(§3-O⑤ · 대표님 "핑계 금지").
- 조건부 tilt 의 **계수**는 스케일이 미측정이라 다이얼 `allocation.conditional_tilt_r` 기본값 0.0 이다
  (0-A: 사이징 경로에 직관 하드코딩 금지).
- **S10 측정 경로·결과 (2026-09-09).** 패밀리 ③ 은 **무기 0 을 유지**하고, 계수는 오프라인 측정으로만
  채운다 — 채점기 = `learn/cross_symbol_predictive`(순수 함수: 공통 beta 제거·지연 상관 격자 전량·
  랭크 IC·순환 블록 CI), 러너 = `scripts/analysis/rs_leadlag_study.py`(아카이브 klines 직독 →
  `relative_strength` 공식 그대로 재계산 → 격자 전량 + trial 원장). 등재 규칙 = "IC 의 family-보정
  하한 > 0 이고 그 지평이 라이브 RS 지평(1·4 H1봉)과 정합" — 아니면 0.0 유지 + INCONCLUSIVE.
  **1회차 결과 = 0.0 유지(INCONCLUSIVE)**: 40,858 H1 횡단면(2021-12-01~2026-07-30, 아카이브
  4심볼 — BNB 데이터셋 부재)에서 IC 는 라이브 지평에서 **유의하게 음수**(1h -0.0347
  [-0.0444,-0.0252] · 4h -0.0169 [-0.0287,-0.0036])였고, 스케일(풀링 기울기)은 구간이 0 을 품었다.
  즉 방향은 평균회귀 쪽으로 측정됐고 크기는 아직 못 잰다. 증거 =
  `pipeline/results/session_20260909_s10_rs_vs_leadlag.md`.
- 이 측정이 재는 것은 tilt 의 **RS 순위 갈래**뿐이다. `btc_bias` 갈래(앵커 자신)는 O5 레짐·H4 구조·
  taker 불균형 기관을 아카이브 위에서 다시 돌려야 하므로 이 슬라이스 범위 밖이고, 앵커는 초과수익의
  기준이라 횡단면에 애초에 들어가지 않는다.

## 3. 입·출력 · 경계

| in | out | 금지 |
|---|---|---|
| 공개 마켓 데이터 API, 키 있는 선택 소스 | MarketContext, SymbolSnapshot(s) | side/entry/SL 결정 |
| 10: symbol list, credentials 슬롯 | 관측 캐시 핸들 | mainnet **주문** |

**비범위:** 루프 조립(00), 큰 S/R 확정(02), 전략(03), 시나리오(04), 주문(05–07).

---

## 4. 불변

1. 관측 실패 → 진입을 “만들어 내지” 않음.  
2. 거시 = 정보·prior. **kill_switch 대체 금지**.  
3. 시크릿·API 키 로그 금지.  
4. mainnet 공개 GET 마켓데이터는 허용(정책); 서명 주문 경로 없음.

---

## 5. 완성 조건

> 2026-08-01 실물 동기화 감사 — 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [~] MarketContext + SymbolSnapshot + DataHealth + MarketConditionSet 스키마 문서·코드 일치 — 4타입 전부 실재+테스트, 잔여: `ObservationFrame` 미실체화(docstring 1건뿐)·MarketContext 위치 문서 불일치
- [x] 코어 6 동시 스냅샷 paper 스모크 — `test_shadow_e2e_smoke.py:307,399` + core6 잠금 `test_config_endpoints.py:9`
- [x] coherent watermark + 필드별 freshness/sequence 품질 테스트 — `observe/builder.py`·`quality.py`·`orderbook.py` + `test_field_lookahead.py`·`test_quality.py`·`test_orderbook_sync.py`
- [x] quality=partial / stale(신선도 초과) 경로 테스트 — `observe/health.py` + `test_health.py`·`test_lsr_requirement_contract.py`
- [x] 02/03이 본 층 API만 읽음 (직접 REST 우회 0) — ✅2026-08-01 arch test 잠금: `test_architecture.py::test_levels_strategy_weapons_never_import_observe_transport`(levels/strategy/weapons × transport·urllib·socket 금지) + 상수는 transport-free `observe/source_fields.py`로 분리(무기 manifest 4건 재배선)
- [x] 대시보드가 동일 스냅샷 소비 가능 — `infra/observation_snapshots.py` → `dashboard/crypto_reader.py:2480` + `test_observation_snapshots.py`

---

## 6. 참고

라이브 `trade/observe/scanner/*`, `market_data.py` — 소스 어댑터·필드 힌트. 재구축 시 스키마를 Goal에 맞춰 정리.
탐지기 정의·실행은 `03_strategy`가 소유한다.

---

## 7. flow_V2 하베스트 반영 (2026-07-16 — 이미 구현된 자산 명명)

### 7.1 ★ 접근성격 판별기 = 03 이관 대상 (`approach_character.py`)
- "질서 vs 패닉 → 유지/돌파" classifier는 라이브 코드에 있지만 **03 detector로 이관**한다. 01은 필요한 closed
  candles·volume·flow metadata만 제공하며 `SymbolSnapshot`에 판정 결과를 넣지 않는다.
- **관측 전용, 게이트 금지**(uncalibrated, cohort n≥30 + quant 후에만 enforce). 유지/돌파 **결정은 03**. resistance-side 임계는 study mirror = forward 캘리브 대기.
- **스타일별 TF로**(scalp 1m/3m·day 5m/15m·swing 1h) — 현 코드는 15m 단일 하드코딩(`candles_attr` 고정)이라 1m 돌파 오판.

### 7.2 오더북 미시구조 = 돌파/유지 직접 증거
- `analyze_orderbook` → `{imbalance, weighted_imbalance, depth_ratio, spread_bps, iceberg_buy/sell, sweep_buy/sell}` + `detect_liquidity_gap` 를 flow 슬롯으로. **iceberg(반복 대량 동일가)=흡수/방어(유지)** / **sweep·liquidity_gap=관통(돌파)**. 가장 perishable → 초 단위 신선도.

### 7.3 CVD·플로우 축 (모멘텀 vs 흡수)
- **CVD + CVD-price 다이버전스**(레벨로 밀며 CVD 평탄/역행=흡수=유지 / CVD 확증=모멘텀=돌파). WS-정밀 경로는 **forming-drop fail-CLOSED(S0) 유지**(미확정 버킷 금지). candle-approx는 crude.
- **spot-perp CVD**(현물 흡수=질서 유지 / 무기한-only=취약 돌파) · **포지셔닝 사분면**(price↑+LSR↓=스퀴즈 연료=돌파) · **vol_state(calm~panic)**(패닉=돌파확률↑, 접근성격 해석 조건).

### 7.4 capitulation 패닉 플래그를 observe로 승격
- `detect_capitulation_breakdown`(1h RSI<30 + vol≥2× + 6봉≤−3% → ~69% breakdown)를 `trade/execute`에서 **observe 1급 패닉 플래그로 이관**. ⚠️ 현 lazy-import가 `except→False`로 **capitulation을 조용히 영구 False**로 만드는 H-2 함정 제거(무음 흡수 재현 금지).

### 7.5 필드별 신선도 예산 (§2.D 구체화)
- orderbook/CVD/1m-approach = **초 단위** · 멀티TF 캔들 = **분 단위**. 초과 시 그 필드만 `quality=stale` → 03이 보수화. stale 오더북이 "라이브 방어"로 오독되지 않게.

### 7.6 가져오지 말 것
- approach-character를 게이트/veto로 승격(n≥30 전 금지) · zone_score 44필드 emit(CPU 부채) · DeepSupp/ML 레벨 클러스터링(적대검증 반증 0.554<0.603) · CVD forming bucket 사용 · H-2식 silent lazy-import 복제.
