> ⚠️ **흡수·정정됨(2026-06-14 전수 감사 후) → `ENTRY_CORE_REBUILD.md` 가 권위.** 본 v1 은 5개 사실오류
> (zone-entry 가 라이브[observe 아님]·1m/5m 이미 적재·min/max cap 기존존재·2차 소비자 누락·interim prior
> 하드코딩 모순)를 포함. 방향(TF-aware strength-graded 단일 S/R)은 유효하나 **단독 참조 금지** — 정정판은 ENTRY_CORE_REBUILD.

# S/R 품질 엔진 설계 — micro-pivot → 의미 있는 TF-aware 구조 S/R (SSOT) [SUPERSEDED]

> 상위 권위 = `flow/03_levels/structure.md`(TF_STYLE_SR_REDESIGN 계열). 본 문서는 그 **P5(cohort 채점)·P6(per-TF SL enforce)** 의
> "S/R *레벨 품질*" 축을 상세화한다. 재설계 P4 가 측정한 *TF-선택* 결함에, 본 설계가 *레벨-품질* 결함을 더한다.
> 작성 2026-06-14. 근거 = 라이브 검증(아래 §1) + 실코드 매핑(§2). 메모리 [[project_tf_style_sr_redesign]].
> 작업방식 = 재설계 본문과 동일(퀀트/경제 박사 서브에이전트 + Codex 적대검증). 임계는 데이터-도출(직관 금지 0-A).

---

## 1. 진단 (라이브 검증으로 확정 — 직교 결함 2개)

대표님 "지지구간을 잘못 보고 있다" 를 두 *독립* 결함으로 분해한다. 하나만 고치면 나머지가 남는다.

### D1 — TF 선택 결함 (재설계 P4 가 측정)
`build_zone_map`(confluence_zone_map.py)이 **전 TF 레벨을 한 가격축에 투하 + 단일 tol=0.5×ATR(15m)** 로
클러스터하고 "nearest" 를 순수 가격근접으로 고른다. 레벨 소스도 1d/1h 편중(key_levels=1d pdh/pdl+swing,
vpvr=1h, fib=15m 2개, htf=1w/1mo). ⇒ merged "nearest" 가 **스타일 무관하게 ~1h 를 추종**.
- 라이브(1,141 진입행, 2026-06-14): scalp 적정 15m 이나 merged=1h(15m 레벨 0.32% 거리), **swing 적정 4h
  이나 merged=1h(4h 레벨 1.21% 거리 = swing SL/TP 가 ~1.2% 과도하게 타이트)**, day 만 정합.

### D2 — 레벨 품질 결함 (본 검증이 추가)
per-TF S/R(`_nearest_sr`, engine_profile.py:486)과 merged 의 swing family 둘 다 **fractal ±2봉**
(indicators.py:418 `find_swing_highs/lows(left=2,right=2)`)로 후보를 만든다. "양옆 2봉보다 높/낮은 봉"
= **micro-pivot**. 검증(대시보드 9심볼 재계산):
- 계산 자체는 **정확**(실 Binance 캔들 재계산과 39/54 좌표 EXACT). 문제는 정확성이 아니라 *의미*.
- 저TF S/R 밴드가 노이즈 수준: DOGE 15m 지지 0.08772/저항 0.08782 = **0.11% 밴드**, BTC 15m 64189/64298
  = 0.17%, ETH 15m 1676/1677.88 = 0.11%. → 단일봉 잔파동이지 "가격이 존중한 구조선" 아님.
- ±2 는 **강도(prominence)·재테스트(touch)·거래량·confluence 를 전혀 안 본다.** 약한 1봉 wiggle 과
  10번 막힌 주요선이 동급 취급.

### D3 — 부수: 표시 stale + 두 S/R 공존 (정합성)
- 대시보드 S/R·`current` 는 라이브가 아니라 **심볼별 마지막 entry_decision 로그 스냅샷**
  (`build_observe_panel`, crypto_dashboard_state.py:3035 latest-per-symbol). 검증 중 SOL 25분 stale.
- 카드에 **두 종류 S/R 공존** — per-TF swing(`sr_*`, observe) vs merged zone(`near_*`=zone_*_price,
  진입경로). 예: BTC near_support=64000(round) ≠ sr_1h_sup=63862.9(swing). 계산법이 달라 사용자 혼란.

> **핵심:** D1+D2 = "**틀린 TF 에서, 의미 없는 micro-pivot 을** 지지/저항이라 부른다." 조기청산 뿌리와 직결
> (재설계 §1 "신호엔진 TP1/TP2=고정 RR geometry, 구조 무지" + merged 가 1.2% 빗나간 4h 를 swing 에 물림).

---

## 2. 현재 코드 지형 (실코드 — 0-A)

| 구성 | 위치 | 역할 | 진입 영향 |
|---|---|---|---|
| `find_swing_highs/lows(2,2)` | indicators.py:418 | fractal ±2 후보 생성기 | (간접) |
| `_nearest_sr(candles, mark)` | engine_profile.py:486 | per-TF swing S/R(15m/1h/4h) → `sr_*` ctx | **observe only(소비자 0)** |
| `analyze_key_levels` | key_levels.py:55 | pdh/pdl/pwh/pwl/swing/round + **strength(1-5 타입별 하드코딩)** | merged 입력 |
| `compute_volume_profile` | volume_profile.py | POC/VAH/VAL(1h) | merged 입력(vpvr family) |
| `detect_fib_levels` | fibonacci.py | golden pocket(15m) | merged 입력(fib family) |
| `build_zone_map(snapshot, tol_atr_mult=0.5)` | confluence_zone_map.py:159 | 전 TF 병합 + ATR(15m) 클러스터 → nearest band | merged 생산자 |
| `zone_scenario.py:70-92` | zone_scenario.py | `zm.nearest_support`→entry target, `nearest_resistance`→TP | **실질 진입좌표 소비자** |
| `engine_profile.py:675-690` | engine_profile.py | `zone_support_price/zone_resist_price` ctx 기록 | observe |
| `StyleSpec.sr_tfs` | trade_style_policy.py:50 | 스타일→참조TF (scalp 1m/5m/15m·day 15m/1h·swing 4h/1d/1w) | **S/R 선택에 미사용**(spec 만) |

**계약:** 진입 SL/TP 는 현재 *신호엔진 TradeSignal*(entry_price/stop_loss/take_profit_1/2)에서 나오고,
zone_map/zone_scenario 는 대체로 observe. ⇒ 대시보드 S/R 과 *실제 진입좌표가 디커플*. 본 설계의 enforce(P6)
종착 = zone_scenario 가 TF-aware strength-graded S/R 을 진입좌표로 공급(신호엔진 RR-only geometry 보강).

---

## 3. 설계 원칙 (재설계에서 상속 — 불가침)

1. **레벨 수식 재작성 금지** — 기존 생산자(find_swing·key_levels·vpvr·fib) 출력만 ingest. 본 설계가 더하는 건
   *후보 레벨의 속성 측정(feature)* 과 *재클러스터링*이지 새 레벨 공식이 아니다.
2. **강도 = raw emit, 가중치 하드코딩 금지 (GPT §8-1, 0-A)** — prominence·touch·volume·density·age 를
   **별도 raw 필드**로 내보내고, 어느 feature 가 hold/break·net-R 변별력 있는지는 **cohort(P5)가 측정**.
   단일 "strength score" 로 합쳐 *진입을 게이팅하지 않는다*(표시 정렬용 interim prior 는 예외 §5-A).
3. **임계 = 데이터-도출** (lookback·tol·"meaningful" 컷) — 직관 상수 금지, docstring 추정치 금지.
4. **style owns TF** (재설계 P0~P3 완료) — `resolve_trade_style(signal)` → `StyleSpec.sr_tfs` 로 참조TF 선택.
5. **observe → cohort → enforce 순차** (진입좌표 변경은 §8 blow-out 리스크 → 반드시 cohort 게이트 + min/max cap).
   ⚠️ 이는 "observe-first 도리"(폐기됨) 가 아니라 *진입좌표 라이브 변경의 리스크* 때문(재설계 §8).
6. **codex_required** — signal/analysis + 진입좌표(position_sizing/stop_loss 인접) → §3·§6 게이트(S0/S1=0).

---

## 4. 엔진 스펙 — `engine/observe/analysis/sr_levels.py` (NEW)

기존 `_nearest_sr`(micro-pivot)·merged nearest(TF-blind) 둘을 대체할 **단일 TF-aware strength-graded S/R 생산자**.

### 4.1 입력
- snapshot 의 candles_{1m,5m,15m,1h,4h,1d,1w} (가용 TF). ⚠️ 현재 snapshot=15m/1h/4h/1d/(1w/1mo) — **scalp용
  1m/5m 캔들 미적재**(market_data.py:332-335). → §7 prerequisite(scalp 적용 전 1m/5m fetch 추가).
- mark_price.

### 4.2 후보 생성 (재사용 — 수식 무재작성)
TF 마다:
- `find_swing_highs/lows` 후보를 **다중 스케일**로 수집: ±2(국소), ±3, ±5(주요). 단일 ±2 의 micro-pivot
  편향을 multi-scale 후보로 완화하되, 컷이 아니라 후보집합 확장(강도는 feature 가 판정).
- key_levels(해당 TF)·vpvr·fib 의 레벨을 같은 TF 풀에 합류(중복은 family density 로 흡수).

### 4.3 레벨 feature (각 후보 → raw 벡터)
| feature | 정의(ATR_TF 정규화) | 의미 |
|---|---|---|
| `prominence_atr` | 스윙이 주변 lookback 창 대비 솟은/꺼진 폭 / ATR_TF | "얼마나 도드라진 선인가" |
| `touch_count` | 가격이 ±(tol=k×ATR_TF) 안으로 재진입·반전한 횟수 | "몇 번 존중된 선인가"(retest) |
| `volume_at_level` | 레벨 형성/테스트 봉 거래량 합/평균 (vpvr 재사용 가능) | "거래가 쌓인 선인가" |
| `family_density` | 같은 band 에 기여한 *서로 다른* 생산자 family 수(기존 Zone.density 재사용) | confluence |
| `age_bars` | 마지막 테스트 이후 경과 봉 수 | 신선도 |
| `width_atr` | band (hi-lo)/ATR_TF | 구간 폭 |

> 전부 **raw 로 ctx 에 적재**. cohort(P5)가 "prominence vs touch vs density 중 무엇이 hold/break·net-R 을
> 예측하나" 를 채점 → *데이터가* "meaningful" 의 정의를 정한다.

### 4.4 클러스터링 (TF별)
- merged 단일 tol(ATR_15m) 폐기 → **TF별 tol = k × ATR_of_that_TF**. (k 초기 0.5; 데이터로 보정.)
- 각 TF 의 support/resistance band 를 center 정렬, mark 상대 role 부여(기존 confluence_zone_map 로직 재사용).

### 4.5 출력 (dataclass)
```
TFLevels(tf, supports: [GradedZone], resistances: [GradedZone])
GradedZone(center, lo, hi, role, prominence_atr, touch_count, volume_at_level,
           family_density, age_bars, width_atr, families)
SRLevelMap(by_tf: {tf: TFLevels})   # 전 TF
```

### 4.6 스타일→TF 선택 레이어
`select_style_sr(srmap, style: StyleSpec, mark) -> StyleSR`:
- `StyleSpec.sr_tfs` 의 TF 들에서만 nearest support/resistance 선정(가격근접 + interim prior 정렬 §5-A).
  scalp=1m/5m/15m, day=15m/1h(+4h 맥락), swing=4h/1d/1w.
- 결과 = `style_sr_sup/res` (+ feature 동반). 이게 대시보드가 보여주고(즉시), P6 에서 진입이 쓸 좌표.

---

## 5. 롤아웃 (observe → cohort → enforce)

### Stage A — observe (행동 무변경, 대시보드 즉시 개선)
- `sr_levels.py` 신설 + engine_profile `_build_decision_context` 가 진입 ctx 에 **TF별 GradedZone feature +
  style-selected S/R** 기록(`srq_<tf>_sup/res` + feature, `style_sr_sup/res`).
- crypto_dashboard_state 가 동일 키 패널 노출 → 카드가 **style 의 올바른 TF + strength 라벨**(예: "4h 지지
  ×3 touch, prom 1.2ATR") 표시. 기존 micro-pivot `sr_*` 는 *raw 참고*로 격하/병기.
- **진입 byte-identical**(zone_scenario·신호엔진 geometry 무변경). Codex review S0/S1=0.
- ⚠️ 표시 정렬용 **interim prior** 만 사용: `prominence_atr × (1+touch_count) × family_density` 로 *정렬*
  (게이팅 아님). prominence/touch 는 교과서적 유의성 정의라 표시 prior 로 정당. 진입은 절대 안 건드림.

### Stage B — P5 cohort 채점
- 분석기 `scripts/analyze_sr_quality.py`(read-only): 진입 ctx 의 feature × 결과(reconstructor net-R,
  MFE-path hold/break) → **어느 feature/임계가 "가격이 실제 존중한 선"(hold) 과 net-R 을 변별하나** 채점.
  (cohort=style×tf×feature-bucket, n≥30 forward/OOS — in-sample 자명우위 배제.)
- 산출 = 데이터-도출 "meaningful" 컷(예: touch_count≥X ∧ prominence≥Y) + TF별 tol k + 스타일 SL/TP depth cap.

### Stage C — P6 enforce (진입좌표 TF-aware, codex_required)
- `zone_scenario` 가 merged nearest 대신 **style-selected strength-filtered S/R** 사용 → entry zone·SL·TP.
- **structural_sl max-depth cap**(재설계 §1: 현재 전TF supports 최저 = HTF blow-out 가능, max 부재) + min cap.
- 2경로(live scenario_fire ↔ simulator) 일관(재설계 §6 parity). Codex /codex-safety + /codex-quant S0/S1=0.
- 롤백 = enforce 플래그(진입좌표 한정; **방식 토글 아님** — 신규 S/R 산출은 항상 켜짐, *진입 적용*만 게이트).

---

## 6. cohort/검증 게이트 (P5 측정 정의)

- **타깃 변별:** 본 S/R 의 support 에서 long(또는 resistance 에서 short)이 — ① zone hold(반등) ② net-R ③ MFE
  follow-through 가 micro-pivot 기준 대비 개선되나.
- **대조군:** 동일 진입을 (a) 현 micro-pivot per-TF (b) merged TF-blind (c) 본 엔진 style-selected 3좌표로
  병기 기록 → 같은 트레이드에서 어느 좌표계가 실제 가격행동을 맞췄나(진입 무변경 상태에서 측정 가능).
- **게이트:** style×tf cohort n≥30 forward/OOS + /codex-quant(lookahead·과적합·표본) S0/S1=0 → enforce.

---

## 7. 의존/사전작업 (prerequisite)

- **scalp 1m/5m 캔들 적재** (market_data.py): 현 snapshot 미포함. scalp S/R 을 진짜 1m/5m 로 보려면 필요.
  비용 = per-symbol 2 fetch 추가(60s 캐시 완화). → day/swing(15m/1h/4h/1d 기존)부터 적용, scalp 는 1m/5m
  배선 후. (Stage A 는 가용 TF 만으로 시작 가능.)
- 1d/1w/1mo 캔들은 일부 경로만 적재 — swing 4h/1d/1w 풀 적용 시 적재 범위 확인.

---

## 8. 리스크 & 가드 (재설계 §8 정렬)

- per-TF SL 라이브 변경 = 즉시손절/blow-out → **enforce 전 cohort + min/max depth cap 필수**(P6).
- 직관 임계 재발(0-A 위반·학습오염) → feature 는 raw, 컷은 데이터. docstring 추정치 금지.
- 두 S/R 병존 혼란 → Stage A 에서 카드 표기 일원화(style-selected 주축, raw 병기).
- 신호엔진 RR geometry 와 zone S/R 충돌(P6) → 둘 중 보수적(타이트 SL·가까운 TP 아님) 선택 규칙 명시 + parity.
- 표시 prior(§5-A) 가 "검증된 강도" 로 오인 → 카드/문서에 "interim, cohort 검증 전" 라벨.

---

## 9. 산출물 (구현 시)
- NEW `engine/observe/analysis/sr_levels.py` (+ tests).
- engine_profile ctx emit (Stage A) / zone_scenario enforce (Stage C).
- crypto_dashboard_state 패널 키 + V3 렌더.
- `scripts/analyze_sr_quality.py` (Stage B).
- 각 단계 codex_required 게이트 + 회귀.

## 10. 미해결/대표님 확인 포인트
- **착수 단위:** Stage A(observe, 대시보드 즉시 개선·byte-identical) 부터 — 권장.
- **scalp 1m/5m fetch** 비용 수용 여부(§7). 미수용 시 scalp 는 15m 최저로 근사(day 와 동일 출발).
- **multi-scale 후보(±2/3/5)** vs 단일 ±N — 권장은 multi-scale 후보 + feature 판정(컷 아님).
