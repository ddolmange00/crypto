---
type: design
status: active
updated: 2026-07-13
component: manage
campaign: position-mgmt-redesign (정교한 동적 포지션관리)
basis: [내부 전수지도(researcher a015838·acbc4de), 진입 aggregator 지도(a78607e), 외부 SOTA 독립재조사(ae33fcf), 설계 적대비평(a636a88), trade/manage/DESIGN.md, lifecycle_state.py SSOT]
supersedes_note: flow/09_manage/*는 engine/ 시대 stale(tombstone) — 인용 금지. 리빙 계약 = trade/manage/DESIGN.md
revision_note: v2(2026-07-13 오후) — 4-에이전트 평가(외부 SOTA + 적대비평) + 대표님 해명 반영. v1 대비 교정 = ①record-only-shadow → 오프라인 replay 우선 ②불리언 AND 백본 → 연속 conviction ③구조파괴 백본 강등(외부검증: 리테일 lore 편중) ④신규 모듈 → 기존 모듈 수정·업그레이드 ⑤MAE/MFE 주력 강등(§C-2 반증) ⑥2차신호·외부정보 팔레트 확장.
---

# 포지션 관리 전면 재설계 — 설계문서 v2

> **대표님 진의(2026-07-13 해명):** 예시(무지성 50배)에 갇히지 말 것 — 그건 예시일 뿐. **진짜 목표 = 좋은 진입 전략으로 매매하되, 진입 후 손실 최소·수익 최대를 실제 트레이더처럼 한다.** 실제 트레이더는 거래량 하나가 아니라 **외부정보(경제지표 발표·이벤트창·확률시장)·포지션 상황·여러 지표를 실시간 종합해 판단**한다. 사람이 실시간 못 하는 그 동시 종합이 **AI를 쓰는 이유**다. **AND게이트로 엮으면 당연히 0 발화 → 하드 AND는 "진짜 확실한 것(안전)"만, 나머지는 전부 연속·동적.** 전략 시스템(팩토리) 도입으로 **포지션 보유 중 다른 전략이 또 발화할 때 대처**를 이 관리설계에 엮는다. 목표 = **시장의 거의 모든 상황·추세에 대응해 수익.**
>
> **단일경로(전략→진입→관리)라 관리 알고리즘 하나가 56엔진 어느 진입이든 동일 적용 = 최고 레버.**

## 0. 정직한 천장 (과대약속 방지 — 실데이터 §C-2)

방향이 틀린 진입을 관리로 수익권 전환하는 건 통계적으로 불가능하다(패자 2/3 = 방향오류, 스톱 완전제거해도 회복 34%). 관리의 실제 레버 = **payoff 비대칭 개선**: 개떡(방향오류) 진입은 빠르게 감지해 **손실 크기 최소화**, 좋은 진입은 정상 눌림에 안 털고 **최대 수익까지 끌고 scale-out으로 부분 확정**, 물타기 영구 금지. "개떡을 수익으로"가 아니라 **"개떡은 덜 잃고, 좋은 건 크게 먹어 장부가 이긴다".** 이것이 [[project_pnl_asymmetry_surgery]]의 payoff<1 뿌리와 정합.

## 1. 외부 SOTA 독립검증이 확정/교정한 것 (§7-2 근거검증 — 2트랙 수렴)

**두 독립 트랙(외부 SOTA ae33fcf + 적대비평 a636a88)이 v1 전제를 교차검증:**

| 인자 | v1 처우 | 외부 SOTA 판정 | v2 교정 |
|---|---|---|---|
| **모멘텀 조건부 트레일**(Kaminski-Lo) | 백본 | ✅ **유일한 peer-reviewed 견고 앵커**(JFM 2014: 스톱은 양의 자기상관서만 이득, MR·랜덤워크선 손해) | ⭐ **유일 load-bearing 백본 유지**(MR엔진 트레일 금지) |
| **구조 저점파괴**(higher-low破/CHoCH) | 백본(load-bearing) | ❌ **리테일 lore 편중**(peer-review 0, "sweep 없으면 fake" 반례). 모멘텀축보다 훨씬 약함 | **강등 → 연속 conviction 강한 축**(하드게이트 X, liquidity-sweep 컨펌 결합 시에만 게이트급) |
| Fib 깊이 임계 | soft only | ✅ 지지(ESA 2022: 랜덤과 통계 구별불가, 크립토선 더 강함) | soft zone only 유지 |
| **scale-out(부분청산)** | 역신호 대응 언급 | ✅ **트레일 단독=기대값 악화, scale-out 결합해야만 유익**(대량 backtest). 고변동 크립토=scale-out 유리 | ⭐ **트레일과 필수 결합**(1R 부분→2R부터 트레일) |
| vol-targeting | 크립토 금지 | ⚠️ **부분 반증**(Sharpe 1.21 vs 0.72 등 찬성증거 다수, 단 in-sample) | 금지 아님 → **shadow 측정 대상** |
| MAE/MFE 유도(Sweeney) | 동적임계 주력 | 방법론 견고하나 표본-hungry(≥50/셋업) | **강등** — 스톱 geometry 유도엔 OK, **손실축소 주력 아님**(§C-2 반증) |
| 물타기(martingale) | 차단 불변식 | ✅ 파산수학 반증 견고 | 차단 불변식 유지 |
| approach 질서/패닉 | observe-only | (외부 corroboration 실패) | observe-only 유지 |
| **triple-barrier+meta-labeling**(Lopez de Prado) | 미언급 | ✅ 학술 견고 — "primary 신호 + secondary가 act/size 결정" = 대표님 "LLM=추가점수"의 학술 형식 | §2-E 프레임으로 채택 |

**결론:** v1의 "백본 2개(구조+모멘텀)" 중 **모멘텀만 진짜 견고**, 구조파괴는 강등. → **다인자 종합의 정답 = 연속 가중종합**: 하드게이트는 (a)모멘텀死→트레일 정당성 상실 (b)안전불변식뿐. 구조파괴·거래량·approach·funding·GEX·macro·event·2차신호 전부 **연속 conviction으로 강도만 조절**(AND 금지 — 대표님 "AND로 엮으면 0"). '거래량만' 실수를 피하되 '약한 인자를 동등 하드게이트化'하는 반대 실수도 피한다.

## 2. 재설계 아키텍처 (기존 모듈 수정·업그레이드 — 신규 병렬 모듈 금지, 대표님 지시)

> **불변 원칙:** 하나 더 만들지 않는다. 기존 관리층(position_monitor 초크포인트 + 위성 21모듈 + `lifecycle_state.classify_state` SSOT)을 **연속 conviction을 소비하도록 재배선·업그레이드**한다. 관리 결정 = `classify_state`(4상태 SSOT) × **연속 conviction_delta**(가중종합). 두 판정을 이원화하지 않는다(§3-J — classify_state가 상태 SSOT, conviction은 그 위 강도축).

### 2-A. 연속 다인자 conviction (기존 결정경로에 주입 — 별도 shadow 모듈 아님)
매 5초 틱, 열린 포지션마다 observe 팔레트를 **하나의 연속 스칼라 `conviction_delta ∈[-1,1]`로 종합**(진입 `market_state_score`의 정규화→직교그룹→shrunk 패턴 재사용, 순수 helper `effective_breadth`·`win_prior.shrunk_p_win` 그대로).
```
conviction_delta(position, snapshot) = 가중종합{
  structure:   구조 여유폭(직전 swing까지 거리, R단위 연속) — 부호=유지/파괴 강도  ← v1 백본에서 강등, 연속축
  momentum:    추세 모멘텀 z-score(연속) — MR엔진은 방향 무효(트레일 게이트만 하드)
  volume:      rvol·CVD·taker_flow·OBI                macro: regime·session·DXY·도미넌스
  derivatives: funding·OI·LSR·basis·GEX·max-pain·청산근접  news/event: daily_bias·severity·경제지표 이벤트창 근접
  approach: orderly/panic(observe)   depth: Fib/ATR(soft)   correlation: cross-asset ρ̂·heat
}  → [-1,1] (정규화 후 직교그룹 가중평균·shrinkage, 하드코딩 가중 금지)
```
- **하드 게이트는 없다**(안전불변식 §5 제외). conviction_delta는 하류 액션의 **임계·강도를 연속 조절**만 — trail tighten/defer·부분청산 비율·컷 여부가 conviction의 연속함수.
- **팔레트 도달성**(acbc4de 지도): 대부분 이미 MarketSnapshot(`loops.py:1431 _snap_cache`)에 in-process 有 → `check_and_act`에 snapshot 전달하는 **배관**이 핵심작업(데이터 신규산출 아님). GEX/heat/correlation/도미넌스만 별도 조회.
- **가중치 = 오프라인 replay로 확정**(§3) — record-only 무기한 대기 폐기. +EV 확인분만 라이브, 미확정은 명시 보류.

### 2-B. 동적 임계 (고정상수 → conviction·ATR·vol_state 연속함수 — 대표님 "AND게이트는 확실한것만")
- **원칙:** 임계 = `f(ATR, vol_state, conviction_delta, 엔진 분포)`, soft-band(경계서 선형 스케일 = "널널"). 하드선 = 청산버퍼·kill_switch·no-retreat·MAX_LOSS_R만.
- **트레일 배수:** Chandelier HH(22)−k·ATR, k=base·f(regime, conviction). scalp 1.0~1.5/day 1.5~2.5/swing 2.0~3.0(방향 건전, 숫자는 코호트 fit). 1.0×ATR보다 타이트 금지·지지선 0.25~0.5ATR 버퍼·바0 트레일 금지·이벤트창 k+0.5.
- **MAE/MFE:** 스톱 geometry(엔진별 wick 바깥 배치) 유도엔 사용하되 **손실축소 주력 레버 아님**(§C-2: 승자는 스톱에 안 죽음, floor↑=순손실). 손실축소 주력 = 방향오류 빠른 감지 컷 + 진입 selectivity(04층).
- **크립토 특수:** 스톱 wick/청산존 바깥·펀딩비 hold-vs-exit 계산 반영·maker exit 선호.

### 2-C. 눌림 vs 반전 (연속 conviction — 불리언 AND 폐기, 대표님 핵심)
v1의 `HEALTHY_DIP = structure ∧ momentum ∧ conv≥−θ`(경성 AND, "당연히 0")를 **연속 결정**으로 교체:
```
trend_health = classify_state(4상태) 위에 conviction_delta 연속 오버레이
  → trail_action_strength = g(conviction_delta)   # 연속: conviction↑ → tighten 보류(러너 room), conviction↓ → 조임/부분청산
  → cut = (모멘텀死 하드) OR (conviction_delta ≤ 연속임계, soft-band)  # 유일 하드 = 모멘텀死(Kaminski-Lo)·구조파괴는 conviction에 큰 음의 기여
```
`pre_tp_trail_defer`의 boolean would_defer를 **conviction 연속 강도**로 재작성(classify_state SSOT 유지, `_state_runner` 주입 계약 보존). 구조파괴는 게이트가 아니라 conviction의 **강한 음의 축**.

### 2-D. 2차 신호 통합 조정층 + 동적 불타기 (전략 팩토리 대응 — 대표님 명시 강조)

> **대표님(2026-07-13):** 불타기가 "너무 하드코딩"이다. 포지션 보유 중 동/역방향 전략이 또 발화할 때 물탈지·손절할지·불탈지를 **정교하게 설계**하라(단순 X). **설계는 정교·복잡, 구현은 깔끔·전상황 대비·정리·배치.**

**문제(현재 3경로 분산·조정층 부재):** reverse_exit(역방향 score≥70 **이진 전량** `scan.py:982`) · pyramiding(동방향 **하드코딩** R[1,2,3]/qty[0.5,0.3,0.2]/SL=직전평균가 `pyramiding_engine.py:47`) · guard(차단). 이원화(§3-J) + 이진·상수 → "정교" 불가.

**해법 = 단일 결정함수 `resolve_secondary_signal(position, new_signal, ctx) → ManageAction`.** 4축 입력→액션 1개, 단일 발주경로 집행. 3경로가 이 함수로 수렴(이원화 제거).

**입력 4축:** ①관계 R{동심볼-동방향, 동심볼-역방향, 상관-동방향, 상관-역방향} ②상태 S=classify_state{SEED,PROOF,TREND_ALIVE,EXHAUSTION}×P&L부호 ③conviction C(새신호 conviction + 현 conviction_delta, **연속**) ④thesis T=structure_intact.

**액션 taxonomy(7):** `PYRAMID`(불타기)·`LADDER_ADD`(계획분할)·`PARTIAL_REDUCE`(부분청산)·`CUT`(손절/청산)·`REVERSE`(청산후 역진입)·`HOLD`·`BLOCK_NEW`(신규차단).

**결정 매트릭스(연속 — 임계 soft-band, 하드는 안전만):**

| 관계 \ 상태 | winner+momentum_alive | winner+EXHAUSTION | PROOF(미확보·thesis intact) | loser(thesis broken) |
|---|---|---|---|---|
| **동방향** | 🔥 **PYRAMID**(C 비례 사이즈) | HOLD(소진엔 추가 X) | ➕ **LADDER_ADD**(계획레그·bounded — 마틴게일 아님) | ⛔ **NO-ADD** + 구조컷(마틴게일 금지선) |
| **역방향** | ✂️ **PARTIAL_REDUCE** + 트레일조임(C 비례) | 🚪 **CLOSE**(이익확보); C↑↑→REVERSE | HOLD / ✂️(C 비례) | 🚪 **CUT**(역신호=thesis붕괴 확증); C↑↑→REVERSE |
| **상관-역방향** | 🔀 PARTIAL_REDUCE(=합성헷지 축소, one-way 정답) | 🔀 PARTIAL_REDUCE | HOLD | 🚪 CUT |
| **상관-동방향** | heat≤6% 내 PYRAMID, 초과 BLOCK_NEW | HOLD | heat 내 LADDER_ADD | ⛔ NO-ADD |

**⚠️ 두 종류의 "2차진입"을 구분(혼동 금지):**
- 🔥 **불타기(PYRAMID)** = 강세에 add(더 **높은** 가격, winner). anti-martingale. Turtle ½N.
- ➕ **계획 분할진입(LADDER_ADD)** = 계획된 눌림 add(더 **낮은** 가격, 좋은 평단). IMP-284 사전계획 레그.

**물타기(averaging down) 정직한 구분 (대표님 "물을탈지"):** 물타기는 단일체가 아니다 —
- ✅ **LADDER_ADD** = thesis 유지 ∧ 사전계획 레그 ∧ bounded ∧ conviction 양수. "손실 만회용 평단낮추기"가 아니라 원래 시나리오의 2차 레그(정당).
- ❌ **마틴게일(loser rescue)** = thesis 붕괴 ∧ 손실만회 목적 add = **영구 금지**(파산수학, §5). 구분선 = `thesis_intact ∧ pre_planned ∧ within_heat`.

**⭐ 2차진입(LADDER) ↔ 손절 충돌 = 동적 conviction 결정 (대표님 2026-07-13: "계획했다고 무조건 2차진입 대기 X — 시장 보며 동적 결정"):** 계획된 2차 레그는 **PRIOR(가설)일 뿐, 집행·대기 여부는 매 틱 LIVE conviction으로 재평가**한다. "계획했으니 무조건 L까지 대기·stop 보호"는 **하드코딩 금지**(내가 처음 적은 fill/만료까지 무조건 보호 규칙 = 바로 그 실수, 폐기).
- 눌림이 L(계획 add가, long이면 현재가 **아래**)로 접근할 때 **매 틱 판정**:
  - **conviction_delta ≥ θ_wait**(구조 유지 ∧ 건강한 눌림 ∧ 역행신호 없음) → **WAIT**: ladder 존 보호(stop을 L 아래 무효화가에 유지, BE/trail suppress), add 대기. = 예상된 건강한 눌림.
  - **conviction_delta < θ_wait**(구조 붕괴 ∨ 모멘텀死 ∨ 역행 funding/CVD/news ∨ macro 이벤트) → **CANCEL + 정상 stop/조기컷**: 계획 폐기, ratchet/trail 재개. = "계획했어도 시장이 아니라 하면 안 기다림."
- 즉 **stop 위치가 ladder-wait 결정의 연속함수**: WAIT면 stop=무효화가 아래(눌림 관용), CANCEL이면 stop 정상 복귀. 만료 = 시간 + **conviction 음전환**(둘 중 먼저).
- **classify_state 연동:** ladder pending ∧ conviction≥θ = SEED/PROOF 눌림 관용(기존 `pre_tp_trail_defer`·SEED grace를 ladder+conviction-aware로 확장, 신규 게이트 아님).
- **물리 충돌**(무효화가가 L 위)은 진입 시점 검출(나쁜 ladder) → 취소, 안전 우선(§5).

**⭐ 통합 원리 (깔끔한 구현 — 대표님 "정리·배치"):** 하나의 연속 `conviction_delta`(§2-A)가 **네 결정을 전부 구동** — ①trail-defer vs cut(2-C) ②pyramid yes/no(2-D 불타기) ③2차신호 매트릭스(2-D) ④ladder wait vs cancel. **단일 conviction 엔진 → 다중 소비처** = 하드코딩·이원화 원천 제거. 어느 결정도 "계획/상수라서 무조건"이 없다(전부 시장-조건부 연속).

**동적 불타기 (하드코딩 폐기):**
- **트리거:** 고정 R[1,2,3] → **Turtle ½N**(N=ATR): +½N 유리이동마다 add 검토, 임계=f(ATR,conviction) 연속.
- **레그 수량:** 고정[0.5,0.3,0.2] → **heat예산·conviction 가중**(감소레그 비율=근거없는 리테일, 설계§4). Σ(stop_dist·qty·price)/equity ≤ 6%(Elder) 잔여 안에서 conviction 비례.
- **whole-stack 스톱:** 현재 "직전 평균가" → **Turtle whole-stack 2N**(전체 스택이 최신 유닛 2N에 보호), no-retreat.
- **자격:** winner+momentum_alive만 ∧ 미실현이익≥다음레그 리스크(코어 리스크 0 유지, Concretum). **캡:** max_legs(persona)+total_qty_mult+heat 6%.

**깔끔한 구현 계약 (대표님 "정리·배치"):** 매트릭스=명시 dispatch 테이블(§H 경우의수), 각 셀=순수 판정→단위테스트. 3경로→`resolve_secondary_signal` 수렴. 전 액션 단일 발주경로(submit_order_with_risk_gate, 증액=리스크 재통과). LLM=conviction bounded 가산만(액션 생성 불가). **검증**: 2차신호 발화 시점을 저널→replay로 "PYRAMID/CUT이 얼마 벌고 줄였나" 오프라인 측정(§3).

### 2-E. LLM = 추가점수 (meta-labeling 프레임 — 대표님 ②)
결정론 2-A~D가 액션·강도 주체, LLM은 conviction_delta에 **bounded 가산(±clamp)만**. Lopez de Prado meta-labeling의 형식(primary=규칙, secondary=LLM이 act/size 조정). 안전게이트·no-retreat·청산취소·규칙금지액션 생성 불가. confidence = verbal 아닌 ECE 캘리브레이션. 14B 업글 후에도 불변(LLM 영원히 보조).

### 2-F. 외부정보·이벤트 팔레트 (대표님 "실제 트레이더처럼")
경제지표 발표 캘린더 근접·이벤트창(FOMC/CPI)·세션 변동성·(가용시)확률시장 → conviction_delta의 **event/macro 축**. 지표 발표 전 de-risk(트레일 조임/부분청산)·발표 후 해석 반영. 청산맵 근접 → 동적 디레버리징(안전축). 전부 연속 soft-prior(하드 이벤트 차단 아님).

## 3. 검증 = 오프라인 반사실 replay 우선 (record-only-shadow 폐기 — 대표님 지시)

**대표님:** "매매 포지션관리는 최근 포지션 잡아서 테스트 — 이렇게 했으면 얼마 벌고 손실 얼마 줄이는지 체크하고 바로 실제 시스템 재편."
- **하니스 = §C-2 오프라인 반사실 replay 재사용/확장**(최근 종결포지션 × 1m klines). baseline(현 관리) vs 재설계 관리 규칙의 **Δ수익 / Δ손실축소 / ΔMFE capture**를 오프라인 측정. *(정확한 하니스 경로·표본크기 = 데이터트랙 a19e09c 복귀 후 확정.)*
- **+EV 확인분만 즉시 라이브**(기존 모듈 수정), 미확정 인자는 명시 보류. record-only 무기한 저널 폐기(~7건/일·n<50 → 통계확정 1년+ = 사실상 불가, 적대비평 top-1).
- 각 슬라이스: 오프라인 replay Δ + **2-lens(safety-auditor+quant-reviewer REFUTE) + /deep-review + /indie-review**(stop_loss/liquidation 최고위험) + pytest + 마틴게일/no-retreat/lookahead 회귀가드.
- **한계(정직):** replay는 관리 상호작용(트레일↔부분청산) 완전모사 못함 → 방향·상대순위만 신뢰, 절대 EV는 소액 라이브 확정.

## 4. 슬라이스 계획 (손실축소 직결분을 앞으로 — 적대비평 Q6 교정)
0. **오프라인 replay 하니스** — 최근 포지션 × 1m klines, baseline vs 대체규칙 Δ측정 도구(신규/확장). 이후 전 슬라이스의 검증 엔진.
1. **연속 conviction 종합기** — 진입 `market_state_score` 패턴 이식(순수 helper 재사용), 팔레트 배관(snapshot→check_and_act). conviction_delta ∈[-1,1] 산출.
2. **눌림 판별 연속화(2-C)** — `pre_tp_trail_defer` boolean → conviction 연속. **손실축소·러너보호 직결 = 우선**. (구조파괴 연속축 포함.)
3. **동적 임계(2-B)** — trail 배수·컷 임계를 conviction·ATR 연속함수. scale-out+트레일 결합.
4. **2차신호 조정층(2-D)** — reverse_exit 이진→연속 부분화, 불타기 Turtle+heat캡.
5. **외부정보·이벤트 팔레트(2-F)** + LLM meta-labeling(2-E) 재배선.

## 5. 안전 불변식 (교체 대상 아님 — 유일한 하드 AND)
실거래 차단 · kill_switch/청산버퍼/MAX_LOSS_R 백스톱 · **no-retreat SL SSOT**(set_stop_loss 단일락, 넓힘 거부) · **마틴게일 차단**(무효화 시 add/hedge 중단→CUT, loser 불타기 금지) · 단일 발주경로(submit_order_with_risk_gate) · reduce_only 출구 · lookahead 0. **이것만 하드 AND, 나머지 전부 연속(대표님).**

## 6. 재사용 지도 (신규 최소 — 대표님 "기존꺼 수정")
- **재사용:** `lifecycle_state.classify_state`(4상태 SSOT) · `effective_breadth`(순수 primitive) · `win_prior.shrunk_p_win`(shrinkage) · `market_state_score` 정규화 패턴 · no-retreat 프리미티브(chandelier/BE/set_stop_loss) · R좌표(breakeven_r.compute_r_multiple) · 구조트레일 · `trend_reversal.detect_structure_shift`(구조축) · `regime_engine_gate._classify`(MR판정 SSOT — scenario_type archetype과 이원화 금지) · deribit GEX.
- **수정·업그레이드(신규 아님):** pre_tp_trail_defer(연속화) · reverse_exit(이진→연속) · pyramiding(고정R→conviction) · position_monitor 결정경로(conviction 주입) · check_and_act 시그니처(snapshot 전달).
- **신규 최소:** 오프라인 replay 하니스(검증도구) · Elder heat 캡 · 이벤트 캘린더 근접 축(가용시).

## 7. 조사 근거 (SSOT)
- 진입 aggregator 지도 = a78607e · 관리 초크·팔레트 지도 = acbc4de · 외부 SOTA 독립재조사 = ae33fcf · 설계 적대비평 = a636a88 (모두 이 세션).
- 세션 종합 = pipeline/results/session_20260713_* (신설 예정).

## 8. 완전 프레임워크 — 관리 21+ 결정 전수 (§3-K: 예시 5개≠큰 틀, 대표님 2026-07-13)

> **대표님:** "불타기만이 아니라 전부 동적으로. 5가지밖에 없는 게 아니잖아 — 큰 틀을 완벽하게." **완성형 = 하나의 conviction 엔진(§2-A)이 아래 전 결정을 구동**(안전불변식만 하드, 나머지 전부 연속 conviction). **다음 세션 = 이 21결정을 루프로 전부 동적화 구현.**

| # | 결정 | 모듈(현존) | 상태 |
|---|---|---|---|
| **A.청산** | | | |
| 1 | 하드 SL / MAX_LOSS 백스톱 | risk backstop | 🔒안전불변식(비대상) |
| 2 | 조기손절(early cut) | early_loss_cut | ⚠️soft-prior 강화 대기(price-only=net-neg 확정, 컷 삭제됨) |
| 3 | 조기익절/부분익절 | tp_downward·partial_exit·pre_tp_giveback | ❌정적→동적화 |
| 4 | 시간 청산(time-stop) | adaptive_time_stop | ✅동적 라이브(conviction, 2026-07-14 slice1 — 2-lens S0=0) |
| 5 | thesis 무효화 청산 | position_monitor·trend_reversal·position_thesis | ✅동적 라이브(4H-MSS-flip 컷의 conviction-defer=winner-timing, ⑤-S5 구조 SL bound, MSS-only·구조실침범 제외, 2026-07-14 캠페인2; slice2b conviction-CUT 과 정반대 방향) |
| 6 | 역신호 청산(2차신호) | reverse_exit | ❌이진 score≥70→§2-D 연속 매트릭스 |
| **B.스톱** | | | |
| 7 | 손절끌어올리기(트레일) | chandelier·pre_tp_profit_trail | ✅동적 라이브 |
| 8 | 트레일 조임/보류 | pre_tp_trail_defer | ✅동적 라이브(conviction, slice2a) |
| 9 | BE 이동 타이밍 | breakeven_r | ❌정적 R트리거→conviction |
| 10 | no-retreat(넓힘거부) | set_stop_loss | 🔒안전불변식 |
| **C.사이즈** | | | |
| 11 | 불타기(pyramid add) | pyramiding_engine | ✅동적 게이트 라이브(slice3, conviction≥θ) |
| 12 | 2차진입(계획 ladder) | pullback_queue | ❌설계만(§2-D ladder↔stop)→배선 |
| 13 | 부분 디레버리징(역conviction) | partial_exit | ❌정적→conviction |
| 14 | heat/상관 캡 | pyramiding max_total_mult·correlation_guard·heat(Elder 6%) | ✅동적 라이브(add-누적 캡 conviction 조임=subtractive, 2026-07-14 캠페인2; 포트폴리오 heat/corr 백스톱은 §5 하드 유지) |
| 15 | 청산가 근접 디레버리징 | (부재) | ❌미구현 신설(안전축) |
| **D.타깃** | | | |
| 16 | 동적 TP 재설정(상/하향) | dynamic_tp_reanchor·tp_downward | ✅동적 라이브(conviction≥θ→하향 금지=러너 더먹기, 2026-07-14 결정16·SL 미변경·None 폴백) |
| 17 | 부분청산 사다리 규모 | partial_exit | ❌정적 비율→conviction |
| **E.컨텍스트** | | | |
| 18 | 펀딩비 hold-cost 관리 | (부재) | ❌미구현 신설(크립토 특수) |
| 19 | 이벤트 리스크 디레버리징 | (부재) | ❌미구현(팔레트 배관중=열쇠) |
| 20 | 스타일 승격(scalp→swing) | style_manager | ✅동적 라이브(conviction 추가 게이트=subtractive, 약추세 호라이즌 확장 차단·trend-flip 유지, 2026-07-14 캠페인2; promote geometry·no-retreat 무손상) |
| 21 | 재진입(stop후 재확증) | (부재) | ❌미구현 신설 |

**⭐구식 복원 토글만 제거·수치는 env 튜닝 유지(2026-07-14 대표님 도리):** conviction 관리는 방식개편(정적→동적)이므로 **구식(정적)으로 되돌리는 on/off 토글(`*_ENABLED`)만 삭제** — `CRYPTO_MANAGE_THESIS_MSS_DEFER_ENABLED`(→즉시컷 구식)·`CRYPTO_EXIT_CONVICTION_PARTIAL_ENABLED`(→non-conviction 구식). conviction 로직은 **항상 단일 경로로 적용**(구식 미잔존). **단, 세부 수치(theta/floor/k/weights)는 env 변수로 유지** — 섀도우모드 관찰하며 조금씩 튜닝해야 하므로(`CRYPTO_MANAGE_*_THETA`·`*_FLOOR`·`EXIT_CONVICTION_PARTIAL_K`·`MANAGE_CONVICTION_WEIGHTS` 전부 튜닝점 존치). conviction=None 은 캔들 부족 시 데이터부재 자연분기(토글 아님). floor [0,1] clamp 는 heat>static 초과 방지 안전 clamp(튜닝 제한 아님). 하드코딩 금지 도리 진의 = 직관 magic number 금지이지 튜닝 수치를 env 로 노출 못 하게가 아님 — **수치는 조정 가능해야 섀도우 튜닝**(대표님 명시).

**현황(2026-07-14 캠페인2 — 전 21결정 disposition 완료, 대표님 코드 팩트체크 반영 정정): 11 conviction/동적 + 1 이미 라이브 안전(19) + 2 안전불변식(비대상) + 7 잔여/defer(2·9·12·13·15·18·21 — 9=BE 정적 R트리거로 conviction 미배선, 구 12 오카운트 정정).** 모든 결정이 [동적화·라이브·하드불변·rigorous 사유 disposition] 중 하나로 종결 = **캠페인 완결**(더 억지 배선 시 dead-code[15]·net-neg[13/2/18]·scope-out[21]·infra-gated[12] = 도리 위반). defer 6건은 각각 **soft-prior 팔레트 IC 성숙**(2·13·18)·**infra**(12=pullback_queue enforce+paper-resting)·**redundant**(15)·**entry-layer scope**(21)에 gated — 별 work-stream.
- ✅**동적 라이브(11)**: 3·17(부분익절/사다리=partial conviction)·4(time-stop)·6(역신호=§2-D 연속 매트릭스)·7(트레일=ATR chandelier 동적, conviction 아님)·8(트레일-defer conviction)·11(불타기 conviction 게이트)·**16(동적 TP=conviction≥θ 하향금지)·14(heat/누적 캡 conviction 조임)·20(스타일 승격 conviction 게이트)·5(thesis 무효화=4H-MSS-flip 컷 conviction-defer)**.
  **⚠️정정(2026-07-14 대표님 코드 팩트체크): 구 요약은 12로 9(BE-defer)를 포함했으나 오류 — 실코드 `apply_breakeven_r(position, mark)`(position_monitor.py:1116)는 conviction 없는 정적 R 트리거(표 라인 참조). "BE-defer"는 §8.1 replay 레버 이름일 뿐 라이브 미배선(트레일-defer[결정8]와 혼동). → 9 는 잔여(정적)로 이동, 동적 12→11.**
- 🔧**부분(§2-D resolver 가 신규신호-트리거분만 커버, 독립 결정은 근거상 defer)(2)**: 12(2차진입 ladder)·13(부분 디레버리징). **⚠️독립 결정 defer 판정(2026-07-14 캠페인2, 조사 근거):**
  - **12(planned ladder wait/cancel conviction) = 상류 blocker 로 defer.** pullback_queue.py 는 **observe-only(journal-only·진입 무변경, enforce 미배선)** + ladder resting 은 **paper-resting 미지원**(venue 제약) → 라이브 "대기 중 ladder leg" 상태 자체가 없음. wait/cancel 을 gate 할 라이브 훅 부재 → conviction 배선 시 dead code(§D). **선결 = pullback_queue observe→enforce + paper-resting 인프라(진입층, manage 캠페인 밖).** §2-D resolver 의 LADDER_ADD(신규신호 add)는 이미 conviction-aware 라이브.
  - **13(hold중 역conviction 부분 디레버리징) = slice2b 클래스라 defer.** conviction-driven **loss-side reduction** = slice2b conviction-CUT(net-negative 확정·삭제)와 동일 클래스(price-only conviction 은 "물렸다 되살아날 winner 눌림 vs 죽을 loser" 구분 불가 — persist 1/3/5 net-neg). partial(전량 아닌) 이어도 뿌리 동일 → **soft-prior(팔레트 IC) 성숙 후 재개**(결정2 조기손절과 동일 disposition). 결정17(TP1 partial pct conviction 스케일)은 winner-side 라 별개·이미 라이브. §2-D resolver 의 PARTIAL_REDUCE(역/상관 신규신호)도 이미 라이브.
- 🔒**안전불변식(비대상)(2)**: 1(하드SL)·10(no-retreat).
- ✅**이미 라이브 안전 메커니즘(1)**: **19(이벤트 디레버리징=IMP-049 EventPositionReducer, FOMC/CPI 전 reduce_pct 축소, loops.py:1744 라이브)** — 구 "미구현" 마킹은 stale(2026-07-14 정정). conviction refinement(reduce_pct 를 conviction 으로)은 **거부**: 안전 축소를 미검증 conviction 으로 *완화*하는 잘못된 방향(강한 conviction→덜 축소=vol 이벤트에 더 노출) → 정적 안전 축소 유지.
- ⏸️**잔여/defer(6, 각 rigorous 사유 — 2026-07-14 캠페인2 조사)**:
  - **9(BE 이동 타이밍) = 정적 R 트리거(미배선).** `apply_breakeven_r(position, mark)`(breakeven_r.py:281·호출 position_monitor.py:1116)는 conviction 없는 정적 R-multiple 트리거(`should_move_to_breakeven`). §8.1 replay 가 "BE-defer +0.096" 레버로 측정했으나 **라이브 미배선**(트레일-defer 결정8 과 혼동돼 memory/구 요약이 done 으로 오기재). 배선하려면 apply_breakeven_r 에 conviction 인자 추가(pre_tp_trail_defer 패턴). = 정적→conviction 전환 대기.
  - **2(조기손절) = soft-prior defer.** price-only conviction 컷 net-neg 확정(slice2b) → 팔레트 IC 성숙 후.
  - **13(hold중 역conviction 부분축소) = soft-prior defer.** slice2b 클래스(loss-side conviction reduction) 동일 뿌리.
  - **18(펀딩 hold-cost) = soft-prior defer.** funding 은 팔레트 factor(record-only, forward IC 대기) — funding 이 라이브 exit 을 modulate 하려면 IC 검증 선결(팔레트 전체 규율 정합). funding=결정론 비용이나 exit 판정에 쓰면 winner over-cut 위험 → IC 로 부호/가중 확정 후.
  - **15(청산가근접 디레버리징) = redundant decline(via-negativa).** entry liq gate(check_sl_liquidation_buffer)+no-retreat(SL 은 liq 서 *멀어지는* 방향으로만 이동)+addon liq check 가 SL 을 liq 안쪽에 **불변 유지** → mark 가 SL 먼저 안 치고 liq 도달 불가(정상 게이트 하). 커버되는 실패모드(addon MMR drift)는 blended addon liq check 가 이미 처리. 정상운영서 발화 0 + 오탐 위험 → 추가 안 함.
  - **21(재진입=stop 후 재확증) = entry-layer 스코프.** stop 후 재진입 = 새 진입 결정(entry/strategy 층) — manage 층 아님(tier1_liquidation_reentry 등 진입엔진 영역). manage 캠페인 밖.
- **캠페인 후속(별 work-stream, manage-conviction 캠페인 밖):** ①**팔레트 forward IC 검증**(funding/OI/LSR/basis/taker record-only → IC>0 factor 만 conviction 편입) 성숙 시 → 2·13·18 재개(soft-prior conviction 이 loss-side reduction 을 winner 손상없이 하게 되면). ②pullback_queue observe→enforce + paper-resting 인프라 → 12 재개. ③21(재진입)은 entry/strategy 층 과제. 각 replay(진입+관리 EV)+2-lens+pytest. conviction 엔진=manage_conviction.py.
- **⚠️결정14 스코프 명시(2026-07-14):** 포트폴리오-레벨 heat(risk_engine max_portfolio_heat_pct)·correlation_guard(ρ≥0.80 진입차단)은 **안전 백스톱(§5)이라 하드 유지** — conviction 으로 *완화* 금지(백스톱 loosening = S1). conviction 이 조이는 대상은 **불타기 add-누적 캡(pyramiding max_total_mult, Elder per-position heat proxy)** 뿐이며 방향은 **subtractive only**(약한 conviction → 코어 쪽으로 조임, 정적 캡 절대 초과 불가·코어 1.0× 항상 보호). secondary_signal 의 heat_ok 게이트는 현재 dead(scan 호출부 heat_pct=0·same_symbol=True → CORR_* 미도달)라 미대상. **조임은 항상 적용(구식 복원 토글 없음)·강도 floor 는 env 섀도우 튜닝(default 0.5, CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR).**

## 8.1. slice 1 측정 결과 (winner-timing 3·4·9·17 conviction-조건화 — 2026-07-14)

**replay 격리 실험**(manage_replay.py `policy_winner_timing`, 실 포지션 n=80, venue=paper): 같은 진입/트레일 백본에서 winner-timing 레버(BE 이동·time-stop·partial 비중)만 **static(고정) vs conviction(조건화)** 로 갈라 순가치 측정.

| 정책 | mean R | win% | vs actual(−0.1615) |
|---|---|---|---|
| wt_static(고정 winner타이밍) | −0.1732 | 33.8% | − |
| **wt_conviction(조건화★)** | **−0.0868** | 37.5% | **+0.075R/건** |

- **Δ 조건화 순가치 = +0.0864R/건** (개선 13건 +9.6R / 악화 46건 −2.7R). median 은 −0.011(소폭 음) = **tail-driven** — 소수 큰 추세 winner 가 mean 견인 = payoff 비대칭(§0 정직한 천장 정합, "좋은 건 크게").
- **레버 ablation**(각 단독): BE-defer +0.096 · time-stop-extend +0.093 · partial-scale +0.100. **세 레버는 substitute(같은 ~10-12 tail winner 를 각자 살림) — additive 아님**(합쳐도 +0.086). ⇒ +EV 가 단일 fragile 레버 의존 아님(robust), 아무거나 하나만 켜도 이득.

**외부 SOTA 검증(researcher, peer-review 대조 — §7-2):**
- ⭐ **이론 spine = drift-uncertainty optimal-stopping**("Optimal Liquidation of an Asset under Drift Uncertainty", *SIAM J. Fin. Math* 2016, arXiv:1509.00686 — venue/abstract 검증됨, **저자명 Ekström–Vaicenavicius 는 2차출처 attribution·1차 미검증**): 최적 청산 = **posterior drift 가 이동경계를 하향돌파하는 first-passage** → 네 winner-timing 결정 전부 "하나의 연속 drift/conviction 상태의 함수"가 최적, 고정상수는 dominated. = 본 설계 "단일 conviction 엔진" 아키텍처의 peer-reviewed 근거.
- BE-defer 방향(모멘텀 강하면 BE 지연) = 부호 SUPPORTED(Kaminski–Lo 메커니즘), 단 정확한 timing 은 lore-only → **soft 연속 factor, 하드게이트 금지**(replay +0.096 corroborate).
- time-stop 상태조건화 = SUPPORTED(Moskowitz TSM + drift-boundary; 고정 N-bar dominated).
- ⚠️ **교정: "scale-out 이 EV 를 올린다" = retail lore, 추세추종엔 likely false** — scale-out 은 EV↔variance 교환(Sharpe/PF↑, raw mean 평탄~하락). 우리 partial-scale 은 **conviction-sized fraction(meta-labeling)** 이라 정당하나 "EV 엔진"으로 팔지 말 것(variance 제어 + 신뢰도-사이징). replay +0.10 는 tail-driven 이라 이 프레임과 정합.
- ⚠️ **cross-cutting caveat: 모든 peer-review 근거는 monthly-horizon** — 1m~5m 크립토선 부호 반전 가능(단기 mean-reversion). ⇒ **임계는 반드시 데이터 유도(replay), 조건화는 soft 연속**(둘 다 준수). 
- ⭐ **신규 robustness 레버(후속 슬라이스): vol-scaling**(Barroso–Santa-Clara / Daniel–Moskowitz, JFE, peer-reviewed) = **가장 crypto-portable**(vol 은 intraday 측정가능, drift 는 아님). conviction 엔진에 vol 축 추가 = drift-조건화보다 신뢰. → manage_conviction 팔레트에 vol_state 축 편입 후보.

**판정:** replay +EV(+0.0864R) + peer-review spine 수렴 → winner-timing 조건화 **라이브 배선 정당**. 배선 = review_priority(stop_loss/liquidation) → 각 레버 2-lens(safety-auditor+quant REFUTE)+pytest 별도 슬라이스. **다음: 결정 4(time-stop) 우선 배선**(injection 존재=adaptive_time_stop.runner param, SL 안 넓힘=최저위험, replay+0.093). 이후 3/17(partial)·9(BE-defer). ⚠️**실배선 현황(2026-07-14 코드 팩트체크): 4·3/17 = 배선 완료 · 9(BE-defer) = 미배선(apply_breakeven_r 여전히 정적 R 트리거). §8.1 이 measure 한 "라이브 배선 정당"은 4·8·3/17·16·5 에 적용됐고 9 는 예외(잔여).** 측정 엔진·근거 = 본 §8.1, 세션결과 = pipeline/results/session_20260714_manage_winner_timing.md.
