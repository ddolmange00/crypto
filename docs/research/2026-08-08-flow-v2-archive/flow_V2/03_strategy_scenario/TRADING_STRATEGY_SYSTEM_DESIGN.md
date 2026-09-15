# 매매전략 체계 설계 (Trading Strategy System) — v3 (실행 SSOT)

> **⚠️ 2026-07-15 오너 생애주기 계약:** 전략↔시나리오 1:1 · SL=무효화 · 1·2차 **구간** · RR=2차평단 · 진입 후 레벨 기반 동적 관리 · 돌파OK/소진추종NO = **`OWNER_TRADING_LIFECYCLE.md` 가 우선**. 본 문서의 single-leg·터치=진입 가정은 그 계약에 **부분 supersede**.
>
> **v3 목적(대표님 크로스리뷰 2026-07-15):** v2는 "무엇을 믿는가"는 풍부했으나 "무엇이 데이터 구조로 흐르는가"(소유권·스키마·상태기계)가 비었다. v3는 **시스템 계약**으로 승격 — 소유권·분류·스키마는 본 문서, **생애주기 집행 계약은 OWNER_TRADING_LIFECYCLE**. 형제: STRATEGY_ENTRY_GEOMETRY·SCENARIO_ARCHETYPE·ENTRY_ARCHITECTURE.
> **근거:** 5-트랙 조사 + 실코드(0-A: thesis_type.py·position_thesis.py·volume_profile.py·liquidation_gate.py 확인). 태그: [연구]/[실무통설]/[반증]/[실측필요]/[기각].

---

## 0. 좌표 소유권 원칙 (치명 봉합 — 4문서 충돌 해소)

> **전략 = 논지 + 무효화 *규칙*(의미) · 공장 = 규칙의 *가격 실현*(렌즈 적용) · detector = 논지 발화 재료 · own-level = 공장 *입력 후보*(override 가능, 폐기 아님).**

| 계층 | 소유 | 산출 |
|---|---|---|
| **Producer** (StrategyOpinion / engine fire) | `thesis_archetype` · `invalidation_rule`(구조 서술) · `own_level?`(있으면 후보) · 렌즈 힌트 | 논지·의미 |
| **Factory** (`ScenarioBuilder(archetype)`) | invalidation_rule + 렌즈 → `structural_sl`(가격) · `whip_zone`+confirm → `leg2?` · `tp_refs[]`(관리 참조) · `risk_budget_1R` | 가격 실현 |
| **Consumer** | Entry queue(confirm 상태기계) · Manage(tp_refs/sl_ref 근접 판단) · Risk(1R·청산버퍼·no-retreat 재검증) | 실행 |

own-level은 ENTRY_ARCHITECTURE EV 교훈(엔진 자기좌표가 realizable) 흡수 = **공장 입력 후보로 통합, override 가능**. "side만 공급·공장 재산출"(현행)과 "own-level 직접"(ENTRY_ARCHITECTURE)의 충돌은 이 override 계약으로 봉합.

## 0.5. 런타임/학습 재사용 지도 (15축 검증 2026-07-15 — 재발명 금지)

> 크로스리뷰가 "런타임/학습 계약이 빈다"고 지적한 15축을 실코드 대조. **절반은 이미 완비 → 재구현 금지, 문서는 링크만.** 진짜 신규는 4건. 이벤트버스는 기각 확정.

| 축 | 판정 | 기존 자산(재사용) / 갭 |
|---|---|---|
| State Machine·런타임흐름·생명주기(1,2,6) | **DONE** | `queue.py:601`(9상태 FSM)·`confirm.py:59`(QUEUE_STATE_MEANING)·`position_thesis.py:1`(Layer A/B 분리)·`base.py:190`(Position). **재구현 금지** |
| Evidence·Journal·Confluence feature(4,5,10) | **DONE** | `entry_decision_codec.py:35`(186 피처 append-only)·`trade/learn/feature_ic.py`·`trade_logger.py`·`scenario_transitions`. feature=학습소비(rule 아님). **재구현 금지** |
| Time/TTL(7) | **DONE** | `queue.py:135`(TTL style)·`confirm_window_bars`·`triple_barrier`(max_hold). **재구현 금지** |
| Detector→Scenario(12) | **DONE** | 엔진→`TradeSignal`→`thesis_builder.py`→`ZoneScenario`. **재구현 금지** |
| **Event 아키텍처(3)** | **REJECTED** | `SYSTEM_FLOW_MAP.md:152` 2026-07-05 이벤트버스 기각(과설계). **재도입 금지** — scan-pass+WS fast-path 유지 |
| Multi-TF 역할(8) | PARTIAL | 로직 있음, **TF→역할 통합 표는 흩어짐** → §6-2 명문화(신규 로직 아님) |
| MarketContext(11) | PARTIAL | `macro_regime_provider.py:52` regime SSOT 통일됨, **전체 단일 context 객체 없음** → 뷰만 |
| Explainability(14) | PARTIAL | block_reason·reasons·structural_invalidation 필드 있음, 타입드 서술객체 없음 → LLM용은 §9 evidence 재사용 |
| **① InvalidationSpec 규칙객체** | **MISSING(신규)** | 현재 structural_sl **가격 스칼라만** 흐름 → 규칙 객체화(§3) |
| **② per-archetype `_build_*` 빌더** | **MISSING(신규)** | 단일 `build_zone_scenario`(`zone_scenario.py:94`) → 아키타입 빌더 분리(§2·§12 S2) |
| **③ Strategy-level risk budget** | PARTIAL→P3 | count cap만(`base.py:261`), 전략별 risk budget = P3 대기(§9 계층) |
| **④ 시나리오 prior 중앙 레지스트리** | PARTIAL | `threshold_resolver`는 중앙(YAML+3층), **시나리오 prior는 per-module env 분산** → 중앙화(§13) |

**결론**: 진짜 신규 작업 = ①InvalidationSpec ②per-archetype builder(ZoneScenario 확장) ③Strategy risk budget(P3) ④prior 레지스트리. 나머지는 **기존 런타임/학습 인프라에 인터페이스 배선**(재발명 아님). 신설 dataclass는 ZoneScenario·entry_decisions 스키마 확장으로 흡수(병존 이원화 금지).

## 1. 시나리오 정의 (SSOT)

> **전략 발화 → ① 무효화 지점 = 손절선(`invalidation_rule` → structural_sl) → ② 휩쏘 대비 손절선 안쪽 2차(`leg2`) → 이 전체 = "그 전략이 발화된 시나리오".** 익손절 = 하드 트리거 아니라 **관리 판단 기준선**(§9).

## 2. 통합 분류 SSOT (유일 — 7×Thesis 매핑)

ThesisType(코드 실값, `thesis_type.py:27`): `BREAKOUT`/`SUPPORT_BOUNCE`/`LIQUIDITY_SWEEP`/`TREND_PULLBACK`/`RANGE_REVERSAL`/`UNKNOWN`.

| 7-archetype(대표님 언어) | ThesisType | builder | add 방향 | confirm 기본 | 비고 |
|---|---|---|---|---|---|
| 지지 반등 | TREND_PULLBACK(추세) / SUPPORT_BOUNCE(레인지) | `_build_pullback` / `_build_range_bounce` | counter-ladder | zone_touch / rejection | 레짐 분기 |
| 지지 이탈(short) | BREAKOUT(mirror) | `_build_breakout` mirror | pro | retest_reclaim | **short EV 미검증 lock** |
| 저항 돌파(long) | BREAKOUT | `_build_breakout` | pro | retest_reclaim | 슬리피지 phantom 교훈(G2) |
| 저항 거부(short) | SUPPORT_BOUNCE / RANGE_REVERSAL | `_build_range_bounce` | counter | rejection | |
| **임펄스** | BREAKOUT **하위(구조 없는 모멘텀)** | `_build_impulse` | pro | immediate / RVOL | **§10 경계 필수** |
| 극단 fade | RANGE_REVERSAL + 렌즈 | `_build_fade` | counter-limited | multi-lens(§8) | 13렌즈→1 action |
| 매물대 순수 | SUPPORT_BOUNCE(VPVR 노드) | `_build_vpvr_pure` | counter | rejection+regime | D자형 게이트(§7) |
| 휩쏘/SFP | LIQUIDITY_SWEEP | `_build_sweep_reclaim` | counter/single | wick-reclaim+MSS | 초타이트 SL |

**임펄스 ≠ 돌파(§10 핵심 한 줄):** 돌파 = *구조 레벨 관통 후 확증*(retest). 임펄스 = *구조 없이도* 변동성/모멘텀 확장(즉시). 현 코드는 MomentumBurst 등을 BREAKOUT에 뭉쳐 MR 폴백 → no_target_zone. `_build_impulse`는 신규 빌더(alias 아님).

## 3. ScenarioPlan 스키마 (런타임 계약 — 가격 비교 퇴화 방지)

> ⚠️ **이원화 방지(§3-J, 15축 검증 2026-07-15)**: 아래는 **신설 dataclass가 아니라 기존 `ZoneScenario`(`types.py:96`, 40+필드) 확장**으로 흡수한다. 병존하면 이원화. `ZoneScenario`가 이미 enter1/enter2/structural_sl/tp/tp2/confirm_mode/confirm_level/leg_policy를 가지므로, **진짜 신규는 `InvalidationSpec`(현재 structural_sl 가격 스칼라만 흐름 → 규칙 객체화)와 `ManageHint`뿐**. ScenarioPlan은 ZoneScenario의 뷰/별칭.

```python
@dataclass(frozen=True)
class InvalidationSpec:            # "왜 그 가격이 무효화인가" 규칙 객체
    kind: str          # "hvn_close_accept" | "level_reclaim_fail" | "wick_extreme" | "impulse_origin_lost" | "va_reaccept"
    anchor_kind: str   # "hvn" | "vah" | "val" | "swing" | "impulse_origin"
    anchor_price: float
    require_volume: bool
    volume_mult: Optional[float]   # None=env prior 자리(하드코딩 금지, [실측필요])
    close_tf: str                  # "15m" | style 유도

@dataclass(frozen=True)
class ConfirmSpec:                 # §8 상태기계 입력
    required: tuple[str, ...]      # 필수 인자(예: ("zone_reclaim_close","vol_or_mss"))
    cancel_if: InvalidationSpec    # 폐기 조건
    window_bars: int               # 대기 창(style-aware, 고정 30분 금지)
    add_direction: str             # "pro" | "counter"

@dataclass(frozen=True)
class Leg2Spec:
    price: float
    size_frac: float               # of 1R budget
    confirm: ConfirmSpec
    on_fail: str                   # "close_all" | "to_sl" | "hold_cancel_leg2"

@dataclass(frozen=True)
class ManageHint:                  # 시나리오가 관리층에 넘기는 "판단 재료"(실행은 06)
    sl_ref: float
    tp_refs: tuple[float, ...]     # 하드 트리거 아님
    hold_bias_rules: tuple[str, ...]   # "trend_strong→trail_up"
    add_bias_rules: tuple[str, ...]

@dataclass(frozen=True)
class ScenarioPlan:
    archetype: str; thesis_type: str; style: str
    enter1: float; enter1_mode: str           # limit|stop|market
    structural_sl: float; invalidation: InvalidationSpec
    leg2: Optional[Leg2Spec]
    manage: ManageHint
    risk_budget_r: float                       # =1.0 불변식(전 tranche 합산)
    evidence: dict                             # 렌즈 id, confluence grade
```
→ structural_sl "가격"만이 아니라 `InvalidationSpec` "규칙"이 흐르므로 관리·2차 재판정·저널 attribution이 의미 기반.

## 4. 진입 좌표 렌즈 실증등급 + Confluence 수식

진입 좌표 = 실증 강한 렌즈만(피보·엘리엇 진입 금지[반증], 익손절 참조는 §5 유효).
- **1차 축**: 수평 터치S/R[연구] · VPVR[연구] · VWAP[연구+기관] · **2차 보조**: 청산맵(BTC/ETH)[반사성] · **가산점**: 라운드넘버·MA·피봇.

**Confluence 수식 skeleton**(6직교그룹 — Observe A' 복제):
```
그룹 = {구조(수평S/R·스윙·피봇), 물량(VPVR·VWAP·청산), 추세(MA·트렌드라인), 심리(라운드넘버), 내러티브(피보·엘리엇=진입 record-only)}
band = 렌즈레벨 k×ATR 클러스터링 (k=0.25 prior [실측필요])
score = Σ_그룹 [ 그룹당 1표 상한 · w_reliability · validation(터치·거래량·HTF×1.5) ]
등급: A(≥cutA) 진입 우선 / B(≥cutB) 진입 허용 / C 진입 금지·SL 참조만 / cut prior [실측필요] placeholder+lock
```
상관 렌즈 중복 카운트 금지(모멘텀 4지표=1표). fee_floor 이격 검증.

## 5. 익손절 참조선 = 관리 판단 기준 (하드 아님)

여러 렌즈 산출 참조선, 닿기 전 추세·강도 보며 판단(§9):
- **VPVR**(§6): SL 참조=HVN 너머/LVN 뒤, TP 참조=POC/HVN·naked POC.
- **수평 S/R·전고저**: 구조. **피보 확장(1.272/1.618)·엘리엇 목표**: 익절 참조 유효[실무통설](진입 반증과 별개). **VWAP·MA**: 트레일.

## 6. VPVR 생산자 계약 (v1/v2 버전 — 특권 선언 ≠ 함수 이름)

**⚠️ 코드 현실(0-A)**: `volume_profile.py`는 **mid-price (H+L)/2 · 30 bin** 단순화(주석 "buckets=30이면 충분"). 시나리오 좌표를 이 v1에 걸면 설계 위반.

| 버전 | 스펙 | 용도 |
|---|---|---|
| **v1**(현행 유지) | mid-price · 30 bin · POC/VAH/VAL+점수 | observe 점수용 |
| **v2**(신규/확장 API) | **range-overlap 분배 · 200~400 bin · HVN/LVN first-class** | **시나리오 좌표 전용** — 시나리오가 v1 쓰면 테스트 실패 |

**서브스펙(§13 prior 자리 명시):**
1. **앵커 상태기계**: 반등/fade=세션/일/주 프로파일(안정) · 돌파/모멘텀=FRVP(돌파 직전 leg)+돌파캔들 anchored · 휩쏘=sweep된 스윙 anchored. **리셋 조건**: UTC 일/주 경계 · 새 유효 swing · anchored는 이벤트 timestamp 고정. 프로파일 TTL=[실측필요].
2. **노드=존 폭**: `zone_width = max(bin_size, k_zone×ATR)`, k_zone prior [실측필요]. 존 edge 진입(중앙 front-run 회피).
3. **멀티TF conflict resolver**: 일 VAL vs 15m HVN 어긋나면 **HTF 우선**(일>1h>15m), 단 진입 정밀은 LTF. SL 앵커=HTF 무효화 노드, 진입 트리거=LTF 노드.
4. **naked POC / spent-level 저장**: `data/observe` 사이드카 — naked POC(미방문 flag)·노드 터치 카운터(2차+ 터치=신뢰 감쇠). 인메모리 아니라 저널 영속.

## 7. 매물대 순수 전략 + D자형 게이트 (§2 f)

- **진입**: 노드 존 edge + rejection 확인("닿자마자" 금지). 가점=다이버전스.
- **무효화**: 진입 HVN 거래량 종가이탈 → LVN 뒤 SL. wick만=휩쏘→leg2.
- **휩쏘 leg2**: sweep→reclaim+MSS → wick 내부 LVN 골 / 더 깊은 HVN. LVN 거래량 종가관통=폐기.
- **익절 참조**: POC → 반대 VA.
- **D자형 게이트(구현식)**: `shape_metric = VA_width / total_range`. D자형(균형)=VA_width/range ≥ θ_balance(prior [실측필요]) ∧ macro_regime≠trending ∧ TrendPhase∉{markup,markdown}. P/b자형(추세)=**비활성**(size↓ 아니라 OFF). spent-level 회피(1차 터치 우선).
- **동시 발화 우선순위**: 다른 archetype과 겹치면 confluence 가점(같은 방향) 또는 veto(반대 방향 강신호 우선).

## 8. ConfirmSpec 상태기계 (원칙→상태기계)

**인자 공식(말→식):**
- `close_accept` = N봉(close_tf) 연속 종가가 레벨 반대편(N=1~2 [실측필요]).
- `vol_expand` = 이탈봉 볼륨 ≥ 세션평균×mult(mult=1.5 단일출처→[실측필요]).
- `MSS` = **`position_thesis.invalidated_by_mss(side, mss_4h)` 재사용**(4H bearish/bullish flip, 이미 SSOT). 신설 아님. LTF MSS 필요 시 명시 신설.

**archetype별 ConfirmSpec(필수2+보조1 — 전부 필수면 진입0 위험):**
| archetype | leg2 방향 | 필수 확인 | 폐기 조건 | 창 |
|---|---|---|---|---|
| S/R MR·매물대 | counter | zone reclaim close + (vol OR MSS) | level close_accept 이탈 | style TTL |
| 휩쏘 | counter/single | wick sweep + body reclaim + MSS | LVN vol close_through | 짧음 |
| 임펄스 | **pro** | RVOL + HL 유지 / shallow pullback | close back inside impulse_origin | 짧음 |
| fade | counter-limited | rejection + 극단 렌즈 유지 | VA 밖 accept | mid |

**⚠️ pro/counter 분기(비평)**: 임펄스(pro 불타기)에 counter용 reclaim 게이트 쓰면 잘못 — 임펄스 leg2는 "유리방향 진행 확인"(reclaim 아님). **실패 액션**: `on_fail` = leg1만일 때 close_all/to_sl/hold_cancel_leg2 중 archetype별 지정. **F9-b 확장**: 현 `leg2_rearm_revalidation`(청산버퍼 전용, liquidation_gate.py:147)을 **`SetupValidityGate` 상위 개념**으로 — 청산버퍼 + close_accept + MSS + vol 통합 재검증.

## 9. 관리 ManageHint 계약 (하드 TP/SL 포기의 나머지 절반)

시나리오는 `ManageHint`(재료)만, 실행은 06_manage. **기존 관리와 우선순위 명시**:
- 참조선 도달 전 **거리 밴드**: 0.2R or 0.5×ATR(prior [실측필요]) 내 근접 시 판단 활성.
- "추세 강함" 입력 = **TrendPhase(phase·adx) + 모멘텀 z 단일 점수**(신설 or 기존 합성).
- **판단 테이블**: TP 참조 근접 × 추세강함→홀딩/trail_up·부분익절 / 약함→익절. 눌림 참조 근접 × 강함→불타기(leg2 게이트) / 약함→손절.
- **no-retreat 정합**: SL은 `no_sl_retreat=True`(schemas.py:117, widen-only) — **조임만 허용, 확장 금지**(기존 불변, 확장 안 함).
- **불타기 = 신규 주문 → risk gate 재통과**: ManageHint.add_bias → leg2 fire → 기존 risk gate·1R 재검증(신규 경로 아님).
- **우선순위**: POSITION_MGMT structural_stop > LLM manage > ManageHint bias > trail. (충돌 시 안전=structural 우선.)

## 10. 임펄스 vs 돌파 경계 (§2 재확인)

> **돌파 = 구조 레벨 관통 후 확증(retest_reclaim). 임펄스 = 구조 없이 변동성/모멘텀 확장, 즉시 진입(RVOL≥1.5).** 손절: 돌파=前레벨 / 임펄스=ATR·breakout바. 무효화: 돌파=느림(레벨 종가) / 임펄스=빠름(close back inside origin). 이 경계 없으면 빌더 재합체.

## 11. 검증 게이트 G0~G6 (슬라이스 완료 정의에 포함 — 사고 이력 흡수)

| 게이트 | 내용 | 흡수 사고 |
|---|---|---|
| **G0** 좌표 불변식 | side별 enter/sl/tp 순서·1R 예산·no-retreat | — |
| **G1** geometry EV | **구조 SL로 재측정**(k×ATR 프록시 단독 금지) | "style SL만 넓혀 RR 게이트 全滅" |
| **G2** cost stress | 1/5/10/20bps 슬리피지 민감도 — fragile=paper only | "breakout +EV가 20bps phantom" |
| **G3** confirm ablation | 확증 ON/OFF — OFF −EV면 확증 필수 lock | "own-level 확증없는 진입 −EV" |
| **G4** freq vs quality | no_target_zone·rr_poor funnel 분포 Δ | 매매0 근본 |
| **G5** leg2 | 확인 게이트 없는 fire=테스트 실패 · wide-gap 필터 | 마틴게일 선 |
| **G6** short | long만 +EV면 short 비활성 lock | short EV 미검증 |

"페이퍼 캘리브 전에 offline에서 깨질 설계를 거른다."

## 12. 슬라이스 재배치 (S0 계약 먼저 — 이름만 바꾸면 byte-identical 방지)

| 순서 | 슬라이스 | 완료 게이트 |
|---|---|---|
| **S0** | SSOT 통합표(§2) + ScenarioPlan 스키마(§3) + 소유권 계약(§0) | 스키마 pytest·문서 링크 정리 |
| **S1** | InvalidationSpec + **VPVR v2 생산자**(range-overlap/200-400/HVN-LVN/존) | G0·v2 테스트(v1 사용=fail) |
| **S2** | archetype builder 골격(기존 breakout/MR 재사용 매핑) | G0·G1 |
| **S3** | ConfirmSpec + **leg2 재판정 상태기계**(F9-b→SetupValidityGate) | G5 |
| **S4** | `_build_impulse` 분리 + BM 구제 | G1·G2·G3 |
| **S5** | 매물대 순수 + D자형 게이트 | G1·G4 |
| **S6** | ManageHint 배선(06_manage) | 관리 우선순위·no-retreat |
| **S7** | own_level 입력 통합 + dead producer(vwap/liq 소비) | G3·EV |
| **S8** | 로스터 7-archetype 태그 이관 + **학습 키 migration** | attribution 무결 |
| **S9** | 차트 매물대 표시 | 표시 전용(edge 뒤) |

**S8 migration 표(engine_id→archetype+lenses[]+retired?+learning_venue 호환키)** — 학습 저널 engine 키가 archetype로 바뀌면 과거 attribution 단절 방지(호환 키 유지). signal_quality/mixing/engine_health 경로 영향 점검.

**완결성 감사 (2026-07-15):** 5-archetype 디스패치 체인(continuation→impulse→vpvr→MR, 각 st==MR 폴백+게이트)
**precedence 무shadowing 확인**(markup+눌림→continuation·무phase+RVOL버스트→impulse — 각 셋업에 올바른 archetype).
scenario_type→observe_family/exit_archetype 매핑 신규 타입 전부 커버. **봉합한 갭**: `exit_route_prior._ARCH_PROXY_ENGINE`
(출구-observe proxy)가 신규 archetype 누락→MR-tight 폴백(trend archetype winner 조기컷 관측 오염) → trend_continuation·
impulse=TrendPullback(let-run)·vpvr=FundingContrarian 추가(record-only, 라이브 무영향·cohort 정확도 봉합).

**구현 상태 (2026-07-15):**
- **S4 `_build_impulse` = 구현·페이퍼 ON** (§10). 모멘텀-임펄스 엔진 9종(BREAKOUT thesis ∖ retest/breakdown 큐레이션, thesis SSOT 유도)이 MR 폴백→no_target_zone 되던 마지막 누수 봉합. 좌표: tight-stop(3봉 확장base−0.25ATR) + measured-move TP(**전체 swing 을 recent-leg×3 로 캡** — RR-inflation 봉합) + shallow-pullback limit(mark−0.5ATR) + single-leg + retest_reclaim. 필터: RVOL 밴드[2,5] · is_exhaustion · rejection-wick · RR floor. **long-only 출발**(short=G6 lock `CRYPTO_IMPULSE_SHORT_ENABLED` 미설정). default OFF→2-lens REFUTE(safety+quant) **S0=0** 후 `CRYPTO_ARCHETYPE_IMPULSE_ENABLED=1`. 테스트=`tests/test_impulse_scenario.py`(13). continuation(§9)와 동일 패턴.
- **④ scenario_type-aware p_win prior (read-side) = 구현** (2026-07-15). 추세/모멘텀 아키타입(impulse/breakout/
  continuation/breakdown)이 engine `is_trend_following=False` 오분류로 revert prior(0.55) 과대추정 → EV 게이트·
  Kelly 사이징 무력화되던 것 봉합. **observe_family SSOT 유도**(하드코딩 집합 drift 회피) + capital-safety
  min(trend,revert) 가드. enqueue/fire/seq/kelly **5지점 일관 threading**(이원화 방지). MR/sweep/빈값 byte-
  identical. 2-lens REFUTE **S0=0**(Kelly 사이즈 −12~21%@RR2~5 = 실효, 인지적 아님). ⚠️ **순서 게이트**: write-측
  archetype 버킷팅 前 `CRYPTO_EV_SHRINK_K` 문헌값(150/70) 복귀 금지(prior 씻김). 테스트=`tests/test_win_prior.py`.
- **S1 VPVR v2 + S5 매물대 순수 = 구현·페이퍼 ON** (§5·§6·§7, 2026-07-15 — 대표님 "매물대로 지지·손절 구간").
  **VPVR v2**(`compute_volume_profile_v2`): range-overlap 분배 + 병합 prominent HVN/LVN(2차 지지/저항 포착) + POC/VA,
  전부 env. **매물대 archetype**(`_build_vpvr_pure`, side-symmetric): 지지 HVN 반등 진입 · SL=지지 하위 LVN 뒤/HVN
  너머(손절 구간) · **TP=POC 우선**(평균회귀, §7) → 반대 HVN/VA. **D자형 게이트=VA-width θ + POC-centrality**(bimodal·
  P/b 배제, trend_phase-독립). confirm=retest_reclaim(rejection). 2-lens REFUTE **S0=0** → F3(RR-inflation: POC-우선 TP 로
  20:1→~1.3), F4(bimodal 오분류: centrality 게이트), S3(reclaim-tuple 명칭) 봉합. `CRYPTO_ARCHETYPE_VPVR_ENABLED=1`.
  테스트=`tests/test_volume_profile_v2.py`(7)·`test_vpvr_bounce_scenario.py`(7). ⚠️paper-cohort 관측(OBS_FAMILY_VPVR):
  0.55 WR 적정성·θ 캘리브·LVN-void fill 품질·median 임계.
- **S3 leg2 SetupValidityGate(Path A) = 구현·페이퍼 ON** (§8, 2026-07-15 — [[feedback_scale_in_conditional_not_martingale]]).
  scale_in 2차 진입(ENTER_2) add 前 셋업 재판정 = **`invalidated_by_scenario` SSOT 재사용**(manage 층 Thesis-Exit 동일
  소스, 이원화 0): 4H MSS flip + 구조무효화선 종가이탈(closed_close, wick 무시). 무효 → 전이 보류(add 안 함·leg1
  유지=hold_cancel_leg2, non-destructive retry). 기존 `entry_gate_fn` hold hook 옆 ENTER_2 전용 배선(queue.py).
  2-lens REFUTE **S0=0** → **fail-CLOSED 교정**(확인 불가 시 보류, anti-martingale·sibling gate 정합)·closed_close >0
  가드. `CRYPTO_LEG2_SETUP_VALIDITY_ENABLED=1`. 테스트=`tests/test_leg2_setup_gate.py`. **잔여(spawn_task)**: Path B
  ladder resting(F9-b 확장)·Path A blended-liq 커버리지 검증·vol 항([실측필요]).
- **잔여(별도 슬라이스):** ④-write scenario_type-keyed **raw stats**(engine_health 버킷팅 — spawn_task, k 복귀 前 필수)
  + 백테 EV archetype parity · ① InvalidationSpec(§3) · S6 ManageHint 배선.

## 13. 미검증 lock + short/비용/심볼 (전부 [실측필요]·[기각])

- **[실측필요] prior 자리**(하드코딩 금지, env·shrinkage): HVN/LVN prominence σ · 거래량 이탈 mult(1.5=단일출처) · rejection 캔들·볼륨 감쇠 정의 · D자형 θ_balance · sweep 깊이 · MSS/reclaim TF · 2차 size·blended-RR · wide-gap k×ATR · confluence k=0.25·cutA/B · 존폭 k_zone · 표시 HVN N · bin 수 · 거리밴드 0.2R.
- **[기각]** 외부 승률(VPVR 85%·SFP 68%·피보 정확도·naked POC 회귀·80% traverse) — 방향만.
- **short·비용·심볼(비평 7-E)**: ①short 돌파/이탈 EV **미검증 lock**(G6, long만 +EV면 비활성) ②아키타입별 **min net-R / EV 게이트 = fee_floor 이격** 연동(G1) ③**6심볼 고정·공유 전략** 원칙(ENTRY_ARCHITECTURE) 정합 — archetype는 심볼 무관 공유, 심볼별 파라미터는 universe 메타.
- 피보/엘리엇 익절참조는 페이퍼 IC 확정 후 가중.
