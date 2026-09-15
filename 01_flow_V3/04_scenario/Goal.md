---
type: design
status: active
updated: 2026-07-16
component: 04_scenario
tags: [crypto, flow_v3, goal, scenario, trade_plan, scale_in, pyramid, capital, structural]
authority: final-form Goal (구현 전 SSOT · 파이프라인 중심)
code_target: 00_auto_trade/src/auto_trade/scenario/
reference_only:
  - trade/strategy/scenario/* (라이브 ZoneScenario·queue — 참고, 목표 아님)
  - docs/research/2026-08-08-flow-v2-archive/flow_V2/03_strategy_scenario/STRATEGY_ENTRY_GEOMETRY_DESIGN.md
  - docs/research/2026-08-08-flow-v2-archive/flow_V2/03_strategy_scenario/SCENARIO_ARCHETYPE_REDESIGN.md
  - docs/research/2026-08-08-flow-v2-archive/flow_V2/04_entry/ENTRY_ARCHITECTURE_REDESIGN.md
  - 00_auto_trade/04_scenario/* (스켈레톤 — 참고)
---

# 04_scenario — Goal (시나리오의 정수 · 최종 구현 형태)

> **구축 방법론:** ① 최종 형태(본 Goal) 확정 → ② 세부 구현 계획 → ③ 슬라이스마다 재조사·구체화 후 구현.  
> **본 문서는 구현 목표 계약이다.** 코드 작성 전 SSOT.  
> 기존 라이브·auto_trade 시나리오는 **참고용**이다. 목표를 기존 필드 목록에 끼워 맞추지 않는다.  
> 이후 구현은 이 Goal에 맞추고, 맞는 조각만 기존 코드에서 가져온다.

---

## 0. 한 줄 · 북극성

**시나리오 = “이 전략이 지금 이 자리에서 어떻게 싸울지”에 대한 완전한 매매 도면 1장.**

도면 한 장에 반드시 들어 있는 것:

| # | 필수 축 | 한 줄 |
|---|---|---|
| 1 | **논지(Thesis plan)** | 무엇을 믿는가 · 언제 틀렸는가 |
| 2 | **1차 진입 계획** | *어디서·무슨 사건이 일어나면* 1차 들어가는가 |
| 3 | **2차 진입 계획** | *어디서·무슨 사건이 일어나면* 2차 들어가는가 (보통 1차와 손절 사이, 그러나 **구조로 정함**) |
| 4 | **널널한 구조 손절** | 휩쏘에 안 털리는 무효가 + 노이즈 버퍼 |
| 5 | **익절·러너 초안** | 목표가·부분청산 힌트 (최종 관리는 08) |
| 6 | **배분 계획** | 최종 수량이 아닌 **1차/2차/add 상대 비율·기준**. 총 risk·레버리지는 06 단독 소유 |
| 7 | **불타기(순방향 add) 계획** | 가격 도달이 아니라 **저항 맞고 눌림 / 저항 뚫고 리테스트** 같은 사건 |
| 8 | **대기·무효·TTL** | 아직 쏘지 말 것 · 도면 폐기 조건 · 유통기한 |

**시나리오가 아닌 것**

- 최종 주문 수량·브로커 전송 (06→07)  
- 체결 후 트레일 실행 (08)  
- 관측 수집·전략 신호 본체 (01·03)  
- “enter1 숫자 하나 + enter2 = enter1↔SL 33% 보간”만 있는 껍데기

---

## 1. 왜 다시 쓰는가 (진단)

### 1.1 대표님 요구 (본질)

1. 시나리오마다 **1차 · 2차 · 전체 계획 · 휩쏘 방지용 널널 손절**이 있어야 한다.  
2. 2차는 “1차와 손절 사이 어딘가”가 **결과 구간**이지, **정의 방법이 아님**.  
3. **얼마나 넣을지**  
   - 1층: 06이 승인할 단일 trade risk budget 안에서 쓸 **상대 배분 풀**  
   - 2층: 그 승인총량 안에서 **1차/2차 비율**을 어떻게 나눌지 · 무슨 기준으로 나눌지 → **시나리오에 박혀 있어야** 한다.  
4. 좌표는 **전략·상황마다 다름** — 돌파 / 눌림 지지 / 반등 리테스트 / 스윕 … 각각 1·2차 사건 정의가 다르다.  
5. **불타기**는 “가격이 X 도달 → add”가 아니다.  
   - 상승 중 저항 맞고 눌리면 불타기 예정  
   - 저항 돌파 후 리테스트 시 불타기 예정  
   - 등 **구조 사건 기반**, 종류가 매우 많다.  
6. 지금 시나리오 구현·구 Goal은 위 정수의 **1도 구현/정의가 안 된 상태**에 가깝다.

### 1.2 기존 시스템에서 배운 것 (참고 · 한계)

| 있는 것 (참고) | 빠진 것 (본 Goal이 채움) |
|---|---|
| enter1/enter2/structural_sl 점·밴드 | **사건(event) 정의** — “무엇이 충족되면 그 가격을 쓸지” |
| scale_in 고정 · fraction 합성 enter2 | 전략별 **구조 앵커**로 2차 정하기 (보간은 fallback일 뿐) |
| confirm retest_reclaim / zone_touch | 1차·2차·불타기 **각각 다른 확증 스토리** |
| leg2 셋업 재판정 씨앗 (F9-b 등) | **SetupValidityGate**를 도면 계약으로 명시 |
| conviction / consensus_size_mult 메타 | **자본 2층 계약**(총예산 → leg 분배) 스키마 |
| pyramid 라벨·관리층 불타기 | 시나리오에 **사전 계획된 불타기 조건 리스트** |
| 아키타입 매트릭스(설계문서) | Goal 수준 **상황 카탈로그 + 필드 계약**으로 승격 |

핵심 교훈 (설계문서 합의):

- **진입 기하는 전략/셋업에 종속**해야 한다. 전 전략 동일 공장 금지.  
- 2차 = 무조건/무조건 금지가 아니라, **도달 시 셋업이 살아 있으면 진입 · 죽었으면 취소(± leg1 정리)**.  
- 전 leg 합산 = **단일 트레이드 리스크 예산** (tranche마다 새로 키우기 = 마틴게일 금지).  
- 손절 = **논지 무효 구조 + 노이즈 버퍼** (ATR로 손절 거리를 키우는 가짜 “널널” 금지).

---

## 2. 시나리오란 무엇인가 (정의)

### 2.1 은유

시나리오는 **미리 써 둔 영화 대본**이다.

- 배우(가격)가 어느 장면에 오면 1막(1차)을 찍고,  
- 더 깊은/재확인 장면이 오면 2막(2차)을 찍고,  
- 스토리가 깨지면 컷(손절·무효),  
- 스토리가 강화되면 속편(불타기),  
- 예산(시드·레버)은 **촬영 전에 배분표**로 박혀 있다.

스캔 한 틱의 “지금 사” 신호가 아니다. **조건을 기다리는 계획**이다.

### 2.2 계층 (한 도면 안의 4층)

```text
┌─────────────────────────────────────────────────────────┐
│ L0  Identity     strategy_id · symbol · side · style · thesis │
├─────────────────────────────────────────────────────────┤
│ L1  Structure    구조 앵커 · 1차/2차 사건 · SL 무효 · TP 초안   │
│                  · invalidation · wait · TTL                    │
├─────────────────────────────────────────────────────────┤
│ L2  Allocation   leg1/leg2/add 상대 분배와 예약 규칙          │
├─────────────────────────────────────────────────────────┤
│ L3  Continuation 불타기(add_on) 사건 목록 · 실패 시 동작        │
└─────────────────────────────────────────────────────────┘
         ↓ 소비
   05_entry  = 사건 충족? → 해당 leg fire 요청
   06_risk   = 총예산·상한·킬로 클램프
   07_execute= 전송
   08_manage = 체결 후 trail / 계획된 add 실행 감시
```

**권위:** L1 좌표·사건 정의 = 시나리오. L2 상대 비율 = 시나리오이고 총 risk cash·notional·leverage는 06만 정한다. L3 계획 = 시나리오, **실행 트리거 감시**는 05/08 협업.

### 2.3 strategy_id 규율

- 도면은 **반드시** 풀네임 `strategy_id` 소속 (예: `A_pullback_swing`, `B_breakout_day`).  
- 약칭·숫자만(`A`, `BM1`) 금지.  
- 전략 없는 시나리오 공장 금지.  
- 엔진 이름은 메타(`engine`); 출처는 전략.

---

## 3. 핵심 불변식

1. **논지 단일성** — 한 도면 = 한 thesis. 여러 전략 의견을 한 도면에 섞지 않는다.  
2. **전략↔Blueprint 전단사** — 각 전략은 고유 Blueprint 하나만 사용하며 unknown/fallback builder는 거부한다.  
3. **구조 우선** — 1·2차·SL·불타기 앵커는 **차트/플로우 구조 사건**. 구조가 없으면 숫자 보간으로 성공시키지 않는다.  
3. **손절 = 무효** — SL 가격 = “이 가격(또는 조건)을 잃으면 논지가 죽었다”.  
4. **널널 = 구조+버퍼** — 휩쏘 방지 = 의미 있는 구조 **너머** + 작은 ATR 버퍼. style로 SL을 임의 확대하지 않는다.  
5. **2차 구간** — long: `structural_sl < enter2_zone ≤ enter1_zone` (대표가 기준; 밴드 허용). short 대칭.  
6. **2차 조건부** — enter2 존 도달 ≠ 자동 체결. **SetupValidityGate 통과** 시에만. 실패 시 계획된 `on_fail` (leg2 취소 / leg1 축소·청산 힌트).  
8. **단일 리스크 예산** — leg1+leg2(+계획 불타기 예약분)의 상대비율 합 ≤ 1.0. 실제 risk budget은 06 승인 하나만 쓰며 손실 회복용 사이즈업 금지.  
8. **불타기 ≠ 물타기** — 불타기는 **이익·구조 강화 방향**(pro). 손실 메우기 counter 사이즈업 금지.  
9. **scale-in vs pyramid 분리**  
   - scale-in(2차): 평단 개선 쪽(보통 손절 방향), **사전 계획·유한**.  
   - pyramid(불타기): 유리 방향, **별도 사건 계획**.  
10. **최신 스캔 실패 ≠ NO PLAN** — 활성 도면은 스캔 실패로 덮어쓰지 않는다.  
11. **실거래 차단** — paper / testnet only. mainnet 주문 경로 없음.

---

## 4. 진입 기하 = 상황 카탈로그 (가격 공식이 아님)

> 모든 전략은 아래 **상황 유형(situation archetype)** 중 하나(또는 명시적 조합)를 고른다.  
> 시나리오는 “enter1=숫자”가 아니라 **“상황 유형 + 구조 앵커 + 사건”** 으로 1·2차를 정의한다.

### 4.1 공통 언어: LegSpec (1차·2차 공통 형태)

각 leg는 다음을 가진다.

| 필드 | 의미 |
|---|---|
| `role` | `leg1` / `leg2` / `add_1` … |
| `intent` | 이 레그가 논지에 하는 일 (한 줄 자연어 + 코드 키) |
| `anchor` | 구조 앵커 (레벨 id / 종류 / 가격 또는 밴드) |
| `trigger` | **사건** — 무엇이 일어나야 진입 후보인가 |
| `confirm` | 확증 — 촉발만으로 부족한 경우 추가 조건 |
| `zone` | 체결 허용 밴드 (best~worst) · 대표가 |
| `size_frac` | 총 시드 예산 대비 비율 (합=1.0 이내; 불타기는 별 풀 가능) |
| `order_hint` | limit / stop / market (힌트; 05가 해석) |
| `on_fail` | 이 leg 실패·무효 시: skip / cancel_resting / close_leg1 / full_abort |
| `revalidate` | 체결 직전 재검사 항목 목록 |

**trigger 예시 (가격 도달만이 아님)**

- `touch_zone` — 밴드 접촉  
- `close_beyond` — 종가가 레벨 돌파  
- `reclaim_close` — 이탈 후 종가 재탈환  
- `rejection_wick` — 레벨에서 거부 윅  
- `hold_above_n_bars` — N봉 지지 유지  
- `break_then_retest` — 돌파 후 깨진 레벨 리테스트  
- `bounce_then_retest` — 반등 후 지지 재시험  
- `liquidity_sweep_then_reclaim` — 스윕 후 리클레임  
- `momentum_resume` — 눌림 후 모멘텀 재개 (EMA/구조 정렬)  
- `resistance_reject_then_pullback` — 저항 거부 후 되돌림 (불타기용)  
- `resistance_break_retest` — 저항 돌파 후 리테스트 (불타기용)

### 4.2 상황 유형 카탈로그 (1·2차 정의 템플릿)

아래는 **Goal 수준의 설계 템플릿**이다. 수치는 Stage-2 실측. 전략 로스터는 유형을 고르고 앵커 소스만 채운다.

#### S1 — 돌파 후 리테스트 (Breakout → Retest)

| | 정의 |
|---|---|
| **논지** | 저항/채널 돌파가 진짜면, 깨진 저항이 지지로 바뀐다. |
| **1차** | **2경로.** ⓐ **기본=retest-limit**(레벨 종가 돌파 확인 후 되돌림 지정가) — payoff 방어 default. ⓑ **돌파 추격(chase)**은 거래량·모멘텀·CVD·비소진 증거만으로 허용하지 않는다. 별도 chase blueprint가 순비용 LCB·시장상태별 비용분포·capacity AcceptanceSpec을 통과했을 때만 후보가 된다. 앵커=`break_level`. |
| **2차** | **더 깊은 리테스트/리클레임** — 리테스트 밴드 하단·리클레임 확증. 앵커=`break_level` 밴드. |
| **손절** | 돌파 레벨 **너머** 구조(스윙/채널) + 버퍼. 휩쏘 관통만으로 안 죽게 종가/버퍼 규칙. |
| **2차 유효** | 리테스트 중 레벨이 여전히 지지 역할 · 상위 추세 유지. 레벨 재이탈 종가 = 무효. |
| **배분 감각** | 04는 총액이 아닌 leg 상대비율만 정한다. 되돌림이 없으면 leg1만 남고, 총 허용량은 06이 edge/capacity/ceiling으로 결정한다. |
| **해당 전략 예** | `B_breakout_day` 및 차트 돌파 엔진들 |

#### S2 — 추세 눌림 · 다층 지지 (Pullback ladder)

| | 정의 |
|---|---|
| **논지** | 추세 살아 있고, 되돌림은 매수 구간. 1차 지지가 완벽하지 않으니 더 깊은 지지에 2차. |
| **1차** | **1차 지지 존** 터치/반등 확증. 앵커=가까운 지지(HTF/LTF 정책은 전략). |
| **2차** | **더 아래 지지** (또는 EMA50/다음 HVN). 앵커=deep_support. |
| **손절** | 최심 계획 지지 **너머** 구조 저점 + 버퍼 (널널). |
| **2차 유효** | 추세 구조 유지 · 지지 붕괴 아님 · 정상 눌림 범위. 붕괴면 leg2 취소 + leg1 정리 검토. |
| **자본 감각** | 1차 40~60% / 2차 잔여. 확신 높으면 1차↑. |
| **해당 전략 예** | `A_pullback_swing`, `A5_htf_day_pullback`, continuation 계열 |

#### S3 — 지지 반등 · 리테스트 (Bounce then retest)

| | 정의 |
|---|---|
| **논지** | 지지에서 반등이 나왔고, 재시험이 오면 강화. |
| **1차** | **반등 확증 후** (rejection/reclaim) 1차 — “닿자마자” 금지 가능. |
| **2차** | (A) 같은 지지 **리테스트** 또는 (B) **한 단계 아래 지지**까지 허용하는 깊은 2차. 전략이 A/B 선택. |
| **손절** | 선택 지지 구조 너머 + 버퍼. |
| **해당 전략 예** | `L1_fvg_reclaim_day`, `L3_trendline_bounce_day`, `L2_naked_poc_magnet_scalp` |

#### S4 — 스윕 / 거짓돌파 리클레임 (Sweep reclaim)

| | 정의 |
|---|---|
| **논지** | 유동성 스윕 후 본진 복귀 = 반대 포지션 청산 에너지. |
| **1차** | **리클레임 확증** (스윕 극점 반대쪽 구조 회복). |
| **2차** | 스윕 윅 **내부** 재시험 또는 약간 깊은 유동성 포켓 (평단). 스윕 극점 **재돌파 종가** = 무효 → 2차 금지. |
| **손절** | 스윕 극점 너머 + 버퍼 (널널하되 논지 경계). |
| **해당 전략 예** | `S_sweep_reversal_swing`, `S_sweep_reversal_scalp` |

#### S5 — 차트 패턴 완성 (Pattern complete)

| | 정의 |
|---|---|
| **논지** | 패턴 완성·넥라인 사건이 thesis. |
| **1차** | 패턴 트리거(넥 돌파/확정 봉). |
| **2차** | 넥라인 **리테스트** 또는 패턴 내부 무효 직전 깊은 존. |
| **손절** | 패턴 무효 경계 (머리/어깨 고점·더블탑 고점 등) 너머. |
| **해당 전략 예** | `C1_topping_reversal_swing`, `C2_bear_continuation_swing` |

#### S6 — 모멘텀 / 임펄스 (Impulse)

| | 정의 |
|---|---|
| **논지** | 확장·수축후 확장. 깊은 2차는 논지 반박 위험. |
| **1차** | 임펄스 트리거 또는 **얕은 되돌림** 존. |
| **2차** | **얕은** 재진입만 (깊은 ladder 금지 기본). 또는 순방향 micro-add는 불타기 쪽. |
| **손절** | 최근 확장 베이스 너머 tight+버퍼. “널널”이 과도하면 이 유형 부적합 → 스킵. |
| **해당 전략 예** | `BM1_momentum_burst_scalp` … `BM7_1m_momentum_scalp` |

#### S7 — 평균회귀 · Fade (MR / fade)

| | 정의 |
|---|---|
| **논지** | 극단에서 회귀. 레벨 이탈 = 죽음. |
| **1차** | 밴드/극단 존 터치 + (선택) rejection. |
| **2차** | 같은 극단 **더 깊은 포켓** 한정 래더 (유한·캡). |
| **손절** | 레인지/밴드 구조 붕괴 너머. |
| **해당 전략 예** | `RF1_band_fade_scalp` … `RF6_lsr_flat_funding_scalp`, `L4_scalp3m_mr_scalp`, `R_range_scalp` |

#### S8 — 2차 진입 전용 (Prior stop → second entry)

| | 정의 |
|---|---|
| **논지** | 1차 손절 후 구조가 다시 맞으면 재진입 (AlBrooks 2nd entry 등). |
| **1차** | 재진입 트리거 봉/패턴. |
| **2차** | 재진입 실패 시 얕은 재시도 또는 단일 비중 재설계. prior_stop_context 필수. |
| **해당 전략 예** | `SW1_albrooks_2nd_entry_day` |

#### S9 — 탐사 / 극단 (Research · Extreme)

| | 정의 |
|---|---|
| **논지** | 약한/실험 thesis. 자본·TTL 작게. |
| **1·2차** | 단순 존 + 엄격 무효. 불타기 기본 OFF. |
| **해당 전략 예** | `R_research`, `R_gex_reversal_scalp`, `Z_counter_extreme_fade` |

### 4.3 상황 선택 규칙

```text
전략(03)이 situation_archetype 힌트(+ 구조 앵커 후보)를 준다
    → 시나리오(04)가 카탈로그 템플릿으로 LegSpec을 채운다
    → 앵커를 02_levels / 01_observe 재료로 가격·밴드로 실현
    → 기하 불변식 검사 실패 시 도면 생성 거부 (억지 보간으로 때우지 않음)
```

**금지:** 전 전략에 `enter2 = enter1 - 0.33*(enter1-sl)` 만 적용.  
**허용:** 구조 앵커를 못 찾을 때만 **명시적 fallback** fraction + reason 기록.

### 4.4 매물대 = 전장 — 돌파 vs 유지 라우팅

> 같은 매물대(02 레벨)에서 "깨질까/버틸까"가 **어느 상황유형을 쓸지 라우팅**한다. "돌파확률"은 별도 숫자 모델이 아니라 **접근 성격 detector들의 조합 등급**(01→03). *근거: 지지 반등 vs 붕괴 5년 연구 — 지지 60% 유지, 붕괴=패닉 접근, 반등=질서 접근 → 판별자 = 접근의 성격.*

```text
              매물대 만남 (02 레벨)
                    │
   ┌────────────────┴────────────────┐
 돌파 신호 조합 강함              유지 신호 조합 강함
 (거래량 폭발·강한 임펄스·         (거래량 소진·매도 흡수·
  CVD 매수우위·다중 터치)          첫 터치·지친 grind)
   │                                 │
 S1 돌파-리테스트                   S2/S3 눌림·반등 지지
 (레벨 위로, B_breakout)           (레벨에서 반등, A/L)
                    │
        섞여서 애매 (coinflip)
                    │
             등급 낮음 → 진입 0  ← 선별(불나방 방지)
```

- 접근 성격 관측 슬롯 = 01 SignalDetectionFeed(거래량·CVD·흡수·터치횟수·모멘텀·펀딩). 조합·라우팅 = 03.
- **"진짜 돌파확률"은 발명이 아니라 측정:** 09가 (접근성격 조합 → 실제 돌파/유지 결과)를 집계해 prior(연구 60%)를 실측으로 교체(§티어 보정).
- 공격성 연결: 돌파 증거 정렬은 후보 품질 설명에 쓰고, 실제 확대는 순비용 edge LCB·capacity·리스크 ceiling 통과분으로만 한다. 애매하거나 LCB≤0이면 FLAT.

---

## 5. 손절 — “널널한”의 정확한 뜻

### 5.0 SL 3자 소유 (04는 저자가 아니라 조립공)

> SL을 04로 “모은다” ≠ 04가 하나의 공식으로 전 전략을 찍는다. **04는 전략이 선언한 무효화를 실현하는 조립공이다.** 제네릭 ATR SL이 전 전략에 찍히던 게 지난 문제 — V3는 전략마다 다른 무효화.

| 누가 | 무엇 | 눌림 롱 예 |
|---|---|---|
| **03 전략** | 무효화의 **의미** — “내 논지가 *어디서/어떤 조건에* 죽나” (스타일이 폭 결정: scalp=미세지지 tight / swing=깊은구조 wide) | “눌림이 추세반전 되는 지점 = 깊은 지지 종가 이탈” |
| **02 levels** | 그 무효화 레벨의 **실제 좌표** (VPVR HVN·스윙 저점) — `invalidate_candidates` | HVN 98.0 / 스윙저점 97.5 |
| **04 scenario** | 그 레벨 **± 노이즈 버퍼** + 종가무효 규칙으로 **조립** + 기하 sanity | SL = 98.0 − 버퍼, “종가로 깨져야 무효” |

- **제네릭 ATR 폴백 금지(원칙):** 04는 SL을 스스로 발명하지 않는다. 전략 구조 무효화가 없으면 **도면 생성 거부**(ATR×배수 자동 폴백 금지 — 있으면 명시 플래그+reason).
- **타이트 SL은 자동 확대 키가 아니다:** 지지 바로 위 진입은 기하상 risk-per-unit을 줄이지만 gap-through·휩쏘·impact·청산버퍼를 함께 반영한 06/07 허용량을 넘길 수 없다. 노이즈 버퍼 + 종가무효 + **올바른 무효화 레벨 선택**(미세 HVN 아니라 논지가 죽는 깊은 레벨)으로 가짜 타이트를 제거한다.
- **가짜-타이트만 거른다:** SL이 노이즈 밴드 안/glue면 → 구조+버퍼로 넓히거나 진입 대기. SL 타이트+TP도 코앞이라 RR 미달이면 → 강등/거부(§5.4 — 올바른 선별).

### 5.1 정의

```text
stop_loss = structural_invalidation_price ± noise_buffer
```

- **structural_invalidation_price** — thesis가 죽는 구조 위치 (스윙, 깨진 레벨 반대편, 패턴 무효선, 스윕 극점 …).  
- **noise_buffer** — 그 구조 **너머** 소량 (예: 0.2~0.35×ATR 감각, 캘리브). **손절 거리를 style로 부풀리지 않음.**

### 5.2 널널 vs 느슨한 가짜

| 널널 (목표) | 가짜 널널 (금지) |
|---|---|
| 구조 무효 **너머**에 두어 윅 한 방에 안 죽음 | 아무 구조 없이 ATR×큰수 |
| 2차 계획 존보다 **밖**에 SL (long: SL < enter2) | enter2와 SL이 붙어 즉시 청산 (glue) |
| 종가 이탈 규칙을 무효에 병행 가능 | 터치만으로 즉시 논지 사망 처리만 있음 |

### 5.3 시나리오가 하는 일 / 안 하는 일

| 시나리오 | 전략/엔진 | 리스크/관리 |
|---|---|---|
| SL 가격·무효 조건을 **도면에 고정** | 구조 무효 후보·버퍼 힌트 산출 | 청산버퍼 게이트, no-retreat 집행 |

### 5.4 익절·러너 좌표 = payoff 설계 (04 소유 · 실행 08)

> SL만큼 TP도 **구조 기반**이다. SL/TP 산출이 대표님이 말한 "창의적·딥한" 알파의 자리 — payoff가 여기서 설계된다.

- **좌표·규칙 산출 = 04** (구조 기반): TP1/TP2/러너 경계를 **다음 구조 레벨**(VPVR HVN/POC, 스윙 고저, measured-move, 채널 상단)로 정한다. "진입가×1.02" 같은 순수 가격 배수 금지 — SL과 대칭으로 구조가 앵커.
- **실행 = 08** (러너·트레일·부분익절 집행). 08이 payoff를 소유하되, **무엇을 목표로 삼을지의 좌표는 04가 준다.**
- **비대칭 설계 원칙 (payoff>1 지향):** 계획 RR이 구조상 확보 안 되면(TP까지 거리 < SL 거리×문턱) **도면 생성 거부 또는 등급 강등.** 얕은 TP로 −payoff 자리를 만들지 않는다.
- **러너 정책:** 강추세 상황(S1/S2/S6)은 TP2 대신 **러너+구조 트레일**을 기본 힌트로 — winner 극대화(08 §0.5)의 씨앗을 도면이 심는다.

---

## 6. 상대 배분 계획 (시나리오 필수 — 총 risk·수량·레버리지는 06)

대표님 구조 그대로 2층.

### 6.1 금지되는 총예산 권한

04는 `risk_budget_r`, `leverage_hint`, `notional_frac_hint`를 산출하지 않는다. grade/confluence는 경제적 edge가 아니며 06의 총량 권한을 선점할 수 없다.

| 입력 (스냅샷) | 출처 감각 |
|---|---|
| `signal_strength` / grade / score / conviction | 03 strategy |
| `regime_prior` / 외부 브리핑 prior (후순위) | 01·03 |
| `style` | scalp/day/swing → 기본 리스크 한도 감각 |
| `planned_rr` (1·2차 평단 기준) | 시나리오 기하 |

완성 geometry 뒤 `EdgeEstimate.net_lcb_after_cost > 0`과 `ExecutionFeasibility`가 있어야 Arbiter가 후보를 선택할 수 있다. 06은 선택된 후보에 hard ceiling 안에서 risk를 새로 산정하며 grade 때문에 확대하지 않는다.

### 6.2 1차/2차 상대 분배 (`AllocationPlan.legs`)

총 예산 \(B\) 를 나눈다.

| 원칙 | 내용 |
|---|---|
| 합 | `leg1_frac + leg2_frac ≤ 1.0` (불타기는 별도 `add_budget_frac` 예약 가능) |
| 기준 | **상황 유형 + 신호강도 + 1·2차 확증 품질** |
| 기록 | 왜 그 비율인지 `split_reason` 문자열 |

**분배 기준 후보 (브레인스토밍 → 구현 시 표로 고정)**

| 기준 | leg1↑ 일 때 | leg2↑ 일 때 |
|---|---|---|
| 상황 S1 돌파 | 돌파 놓치면 기회 소멸 → leg1 비중↑ | 되돌림 확률 높은 장세 |
| 상황 S2 눌림 | 1차 지지 confluence 강함 | 깊은 지지가 더 신뢰 |
| 상황 S6 임펄스 | 거의 전량 leg1, leg2 작거나 0 | — |
| 구조상 즉시성이 높음 | leg1 상대비율↑ | grade가 아니라 blueprint의 경로 의존성 |
| 재확인이 필수 | leg1↓ · leg2 대기 비중↑ | 총액 확대가 아닌 상대 배분 |
| planned 간격 큼 (wide-gap) | 총 B 축소 또는 leg2↓ | 리스크 폭발 방지 |
| 유동성 얇음 | 분할↑ (체결 분산) | — |

**예시 표 (prior — 실측 전 고정값 아님)**

| path_policy | 기본 leg1:leg2 | 비고 |
|---|---|---|
| confirmation_heavy | 40 : 60 | 2차 재확인 우선 |
| balanced | 55 : 45 | 기본 |
| time_critical | 70 : 30 | 경로상 1차 기회 소멸이 빠름 |

상황 유형이 표를 override 한다 (S6: 85:15 등).

### 6.3 불타기 예산

- `add_budget_frac` — 총 리스크의 추가 허용 몫 (0이면 불타기 계획만 있고 시드 0).  
- 체결된 불타기도 **같은 트레이드 예산 장부**에 합산.  
- 관리층이 “기분 add”로 예산 밖 확장 금지.

### 6.4 시나리오 vs 06_risk

```text
Scenario.AllocationPlan → leg1/leg2/add 상대비율과 geometry
Arbiter                 → 비용후 edge/capacity/portfolio 충돌로 SELECT|DEFER|FLAT
06_risk                 → 선택된 후보의 risk_cash/notional/leverage를 hard ceiling 안에서 산정
05_entry                → leg fire 시 AllocationPlan 비율 × 06 승인총량
```

- grade/strength는 journal·귀속용이며 size의 직접 키가 아니다. `allowed_notional=min(edge_budget, depth_capacity, margin_cap, trade_risk_cap)` 계약을 06/07에서 적용한다.

---

## 7. 불타기 (Add-on / Pyramid) — 사건 기반

### 7.1 정의

**불타기 = 이미 논지가 이익·구조 강화 방향일 때, 사전 계획된 구조 사건으로 비중을 더하는 것.**  
가격이 목표에 “닿아서”가 아니라 **스토리의 다음 장**이다.

### 7.2 AddSpec (시나리오에 리스트로 존재)

| 필드 | 의미 |
|---|---|
| `id` | add_1, add_2 … |
| `story` | 자연어 한 줄 (대시보드·복기) |
| `trigger` | 구조 사건 (아래 카탈로그) |
| `zone` | 그 사건이 일어났을 때 진입 허용 밴드 |
| `confirm` | 추가 확증 |
| `size_frac` | add 예산 대비 또는 총 B 대비 |
| `requires` | 최소 이익 R, leg1 체결, structure_intact 등 |
| `cancel_if` | 무효·시간·반대 구조 |
| `max_count` | 횟수 캡 |

### 7.3 불타기 상황 카탈로그 (개다양 — 확장 가능)

| id | 스토리 (대표님 언어에 가깝게) | trigger 감각 |
|---|---|---|
| `A_resist_reject_pullback` | 상승 중 **저항 맞고 눌림** → 그 눌림 존에서 불타기 | 저항 rejection + pullback_zone touch + 추세 유지 |
| `A_resist_break_retest` | **저항 돌파 후 리테스트**가 지지로 바뀌면 불타기 | break_then_retest on next_resistance |
| `A_range_expand_reclaim` | 박스 상단 돌파 후 박스 상단 reclaim | close_beyond + reclaim |
| `A_measured_step` | 목표가1 돌파 후 얕은 깃발 돌파 | flag break |
| `A_htf_hold_ltf_resume` | HTF 지지 유지 + LTF 모멘텀 재개 | momentum_resume |
| `A_funding_relief_cont` | (파생) 펀딩 완화 후 추세 재개 — 전략 한정 | 특수 |
| short 대칭 | 지지 맞고 반등 숏 불타기 / 지지 붕괴 리테스트 숏 불타기 | 미러 |

**명시적 비목표**

- `price >= entry * 1.01` 만으로 add  
- 손실 중 동방향 물타기  
- 신규 전략 신호만으로 예산 무시 stacking (별도 secondary 정책이 있어도 **시나리오 예산을 넘지 않음**)

### 7.4 실행 경계

- 시나리오: AddSpec **사전 기입**.  
- 05/08: 사건 감시 → OrderRequest.  
- 06: 매번 리스크 재통과.  
- 시나리오에 없는 즉흥 불타기 = 기본 금지 (학습 예외는 별도 플래그·Goal 개정 후).

---

## 8. 대기 · 무효 · 확증 · TTL

### 8.1 Wait (아직 쏘지 마)

- 존 밖  
- 확증 미완  
- 세션/뉴스 창 차단 힌트  
- “1차 사건 전” 상태

### 8.2 Invalidation (도면 죽음)

| 종류 | 예 |
|---|---|
| price_stop | structural_sl 관통(규칙: 터치 vs 종가) |
| structure_break | MSS, 지지 붕괴 |
| thesis_fail | 패턴 무효, 스윕 재이탈 |
| time | TTL 만료 |
| regime | 레짐 붕괴 (패밀리별) |

### 8.3 Confirm

- leg1 / leg2 / each add **각자** confirm을 가질 수 있다.  
- 전역 하나의 confirm_mode로 모든 전략을 덮지 않는다 (기존 실패 모드).

### 8.4 TTL

- style·상황별 유통기한.  
- leg2 대기창은 style-aware (스윙 2차가 30분에 죽지 않게).  
- 만료 = 미체결 계획 취소. 이미 체결 leg는 08 관리로 이관.

---

## 9. 도면 스키마 (목표 필드 — 이름 계약)

> 구현 시 dataclass/JSON 키는 본 표를 따른다. 기존 ZoneScenario 필드와 1:1 강제 매핑하지 않음.

### 9.1 Identity

| 필드 | 필수 | 설명 |
|---|---|---|
| `scenario_id` | ✓ | 인스턴스 id |
| `strategy_id` | ✓ | 풀네임 |
| `symbol` | ✓ | |
| `side` | ✓ | long/short |
| `style` | ✓ | scalp/day/swing |
| `situation_archetype` | ✓ | S1…S9 또는 확장 id |
| `thesis_plan` | ✓ | evidence·disqualifiers·eligibility·geometry reference를 가진 구조화 객체 |
| `engine` | 권장 | 발화 엔진 메타 |
| `created_at` / `expires_at` | ✓ | |

### 9.2 Structure

| 필드 | 필수 | 설명 |
|---|---|---|
| `legs` | ✓ | `LegSpec[]` 최소 leg1+leg2 (S6 등 leg2 size 0 명시 가능) |
| `stop_loss` | ✓ | 구조 무효 실현가 |
| `invalidation` | ✓ | 조건 목록 + kind |
| `take_profit` / `take_profit_2` | ✓/권장 | 초안 좌표·규칙 |
| `wait` | ✓ | 대기 조건 |
| `anchors` | 권장 | 사용한 레벨/구조 참조 id |
| `planned_rr` | 권장 | 평단(1+2 가정) 기준 RR |

### 9.3 Allocation

| 필드 | 필수 | 설명 |
|---|---|---|
| `allocation.leg1_frac` / `leg2_frac` | ✓ | 06 승인 총량 안 상대 분배 |
| `allocation.split_reason` | ✓ | 왜 이 비율 |
| `allocation.add_reserve_frac` | 권장 | 같은 trade risk 안 불타기 예약 |

### 9.4 Continuation

| 필드 | 필수 | 설명 |
|---|---|---|
| `add_ons` | ✓ (빈 리스트 허용) | `AddSpec[]` |
| `manage_hints` | 권장 | trail/tp 프로필 이름만 |

### 9.5 Runtime은 Scenario 밖

| 필드 | 설명 |
|---|---|
불변 Scenario에는 mutable `state`, `filled_legs`, `remaining_budget`를 넣지 않는다. 05의 `ScenarioRuntime`이 scenario_id/version을 참조해 상태와 예약 장부를 소유한다.

---

## 10. 생성 파이프라인 (목표 알고리즘 — 코드 아님)

```text
1. 03 StrategyOpinion (strategy_id, side, strength, situation hint, anchor hints, SL/TP seeds)
2. 02/01 재료로 앵커 가격·밴드 실현
3. situation_archetype 선택 (전략 기본값 ∪ 의견)
4. 템플릿으로 legs[] · invalidation · wait 조립
5. 구조 불변식 검사 (SL·leg 순서·glue·min distance)
6. AllocationPlan 조립 (상대비율 → split_reason)
7. add_ons[] 조립 (상황·전략 정책; 기본 빈 가능)
8. TTL/만료 · scenario_id
9. 구조화 ThesisPlan + ScenarioRejection 중 하나 산출
10. 비용후 EdgeEstimate/ExecutionFeasibility 후 OpportunityArbiter가 SELECT|DEFER|FLAT
```

---

## 11. 계층 경계 (누가 뭘 하나)

| 층 | 시나리오에 주는 것 | 시나리오를 쓰는 것 |
|---|---|---|
| 01 observe | 캔들·ATR·플로우·뉴스 재료 | — |
| 02 levels | 확정 S/R·VPVR 노드 | 앵커 실현 |
| 03 strategy | 의견·situation 힌트·무효화 의미·Level ID | 생성 트리거 |
| **04 scenario** | **도면 전체 (본 Goal)** | 자기 검증 |
| 05 entry | — | 사건 판정·leg fire 요청·ladder 예약 |
| 06 risk | — | 예산 클램프·킬·캡 |
| 07 execute | — | 전송 |
| 08 manage | manage_hints · add_ons 계획 | trail · 계획 add 실행 · no-retreat |
| 09 learn | — | 도면 대비 실체결 복기 |

---

## 12. 전략 패밀리 → 기본 상황 매핑 (풀 strategy_id)

> 약칭 금지. 기본값이며, 의견이 다른 situation을 주면 override 가능.

| family | 기본 situation | strategy_id (전수) |
|---|---|---|
| A_trend | S2 (A6는 S1/S5 숏 이탈 변형) | `A_pullback_swing`, `A2_cvd_divergence_swing`, `A3_elliott_wave3_swing`, `A4_mtf_confluence_swing`, `A5_htf_day_pullback`, `A6_breakdown_short_swing` |
| B_breakout | S1 | `B_breakout_day` |
| S_sweep | S4 | `S_sweep_reversal_swing`, `S_sweep_reversal_scalp` |
| C_chart | S5 | `C1_topping_reversal_swing`, `C2_bear_continuation_swing` |
| L_level | S3 (L4→S7) | `L1_fvg_reclaim_day`, `L2_naked_poc_magnet_scalp`, `L3_trendline_bounce_day`, `L4_scalp3m_mr_scalp` |
| BM_momentum | S6 | `BM1_momentum_burst_scalp`, `BM2_vol_contraction_scalp`, `BM3_day5m_transition_day`, `BM4_funding_flow_scalp`, `BM5_crowded_squeeze_scalp`, `BM6_liquidity_gap_scalp`, `BM7_1m_momentum_scalp` |
| RF_fade | S7 | `RF1_band_fade_scalp`, `RF2_basis_cvd_fade_scalp`, `RF3_crowd_fade_scalp`, `RF4_funding_fade_scalp`, `RF5_micro_fade_scalp`, `RF6_lsr_flat_funding_scalp` |
| R_research | S9 (R_range→S7) | `R_range_scalp`, `R_gex_reversal_scalp`, `R_research` |
| Z_extreme | S9 | `Z_counter_extreme_fade` |
| SW_second_entry | S8 | `SW1_albrooks_2nd_entry_day` |

엔진 전수 목록은 로스터 SSOT (`trade/strategy/strategies.py` / `03_strategy` plan). 시나리오 Goal은 **상황·자본·불타기 정수**에 집중하고, 엔진 나열 중복은 03에 맡긴다.

---

## 13. 라이브 대비 “완성” 체크리스트 (구현 완료 조건)

시나리오 층이 “됐다”고 말하려면 최소:

> 2026-08-01 실물 동기화 감사 — 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [~] 도면에 **situation_archetype + legs[].trigger/confirm/anchor** 가 있다 — trigger/confirm/anchor 완비(`scenario/models.py:52-87`), `situation_archetype` 필드만 부재(blueprint_id에 암묵 — 명시 필드 여부 재판정 필요)  
- [x] leg2는 구조 앵커 우선, fraction은 fallback+reason — `geometry_primitives/ladder.py:11-17`(실구조 rung, degenerate→단일leg) + `test_ladder_primitive.py`  
- [x] SL = 구조 무효 + 버퍼, enter2와 glue 안 붙음 — `InvalidationSpec`+`geometry.py:55`·`ladder.py:104 boundary_margin` + 테스트  
- [x] CapitalPlan 2층(총예산·분배·split_reason) 존재 — `AllocationPlan`(`models.py:334-354`), 총량은 06 소유  
- [x] 강도 밴드에 따라 분배가 달라진다 — `ladder.py:89-90` high_conf 0.55/low_conf 0.80 + `test_ladder_primitive.py:55,68,78`  
- [~] add_ons가 사건 기반으로 0개 이상 정의 가능 — 사건 2종 실재하나 **08 소유**(`manage/adds.py:826-882` retest/continuation), 04 도면 `AddSpec` 필드는 부재(소유권 이동 반영 필요)  
- [x] leg2 체결 전 SetupValidityGate — 이름은 없으나 실질 게이트 실재(`adds.py:887,893` fail-closed + 06 재승인 `risk/management.py:228`) + `test_management_intent.py:690-723`  
- [x] 전 leg+add 합산 예산 장부 — `AllocationPlan.__post_init__`(합≤1.0)+`ScenarioCandidate:461` 일치 강제 + 06 차감  
- [x] strategy_id 풀네임 없이 생성 불가 — `registry.py` exact lookup + `test_registry.py`·`test_materializer.py:390`  
- [x] 스캔 실패가 활성 도면을 NO PLAN으로 위장하지 않음 — `scenario_store.py`(만료 삭제만, 상태 플립 없음) + `test_scenario_store.py:400,443`  
- [x] paper 스모크: S1·S2·S4 각 1전략 이상 도면 생성·leg 전이 — `test_materializer.py:190,297,321,352` + `test_shadow_e2e_smoke.py`

---

## 14. 의도적 비범위 · 후속

### 비범위 (지금 Goal에서 숫자 확정 안 함)

- 정확한 fraction·ATR 버퍼·strength 임계 — Stage-2 실측  
- 06 Kelly 공식 재설계  
- 08 트레일 알고리즘 본체  
- 전 엔진 구조 SL 품질 통일 (03 장기)

### 다음 문서 작업

1. `04_scenario/plan.md` — 본 Goal 스키마를 변수 SSOT 표로 정리 (구현 체크리스트)  
2. `03_strategy/Goal` — Opinion에 situation_archetype · strength · anchor hints 슬롯  
3. `05_entry/Goal` — 사건 매칭 엔진 계약  
4. 소수 전략 파일럿: `A_pullback_swing`(S2), `B_breakout_day`(S1), `S_sweep_reversal_swing`(S4)

### 구현 순서 제안 (코드 착수 시)

1. 스키마 + 불변식 검증기 (생성만, bot 미연결)  
2. S2·S1 템플릿 빌더  
3. CapitalPlan  
4. AddSpec 2종  
5. 큐 상태 + ValidityGate  
6. paper 연동  

---

## 15. 요약 — 질문에 대한 답

| 질문 | 답 |
|---|---|
| 시나리오에 뭐가 있어야 하나? | 논지 · 1차사건 · 2차사건 · 널널 구조손절 · 익절초안 · **자본 2층** · 불타기 사건 · 대기/무효/TTL |
| 2차는? | 보통 1차와 SL 사이 **구간**, 정의는 **구조 사건**. 도달 시 셋업 생존 재판정. |
| 얼마나 넣나? | 강도→총 시드/레버 예산 → leg1/leg2 비율. 기준·이유는 도면에 기록. |
| 가격으로만? | 아니다. 전략·상황마다 돌파/눌림/반등/스윕… 템플릿이 다름. |
| 불타기? | 저항 맞고 눌림, 돌파 리테스트 등 **사전 계획 사건**. 가격 터치 자동 add 아님. |
| 지금 구현? | 목표 미달. 본 Goal이 재구현 북극성. 기존 코드는 부품 창고. |

---

## 16. flow_V2 하베스트 반영 (2026-07-16 — 라이브 검증 자산 흡수)

> 구 flow_V2 설계·실측에서 검증된 기하·게이트를 본 Goal에 흡수. 각 항목 출처 = flow_V2 설계문서(라인 드리프트 가능, 심볼명 SSOT).

### 16.1 강추세 굶김 해소 — S2 동적 앵커 (no_target_zone 근본)
- 봇 매매0의 지배 병목 = `no_target_zone` 67~69%(MR/S2가 **정적 S/R**을 요구, 강추세엔 부재). → **S2 앵커 소스 분기: static S/R ∪ dynamic EMA(EMA20 1차·EMA50 2차)**. 동적 앵커는 항상 존재해 병목 원천 우회. side-symmetric(상승눌림 long/하락반등 short). *출처: SCENARIO_ARCHETYPE_REDESIGN §9, TREND-CONTINUATION.*
- **되돌림 깊이 2-면 캡:** `>61.8%`=continuation 무효(reversal 재분류) / `<23.6%`=얕은 눌림→measured-move RR<1 붕괴. 두 축 별개, 단일 임계 금지.

### 16.2 SL/TP 정량 가드
- **measured-move TP `recent-leg×3` 캡** — 전체 swing height로 TP 잡으면 RR 20:1 착시→EV 오판. *출처: TRADING_STRATEGY_SYSTEM_DESIGN §12.*
- **no_target_zone 게이트 = fee_floor 이격:** `gap = res.lo − sup.hi ≤ K_FEE×2×fee_rate×mark(≈0.16%)` → 진입공간 없음=도면 거부(§10 불변식의 정량 수식).
- **holistic geometry:** 변경 단위 = (enter, SL, TP, legs, 게이트) **한 세트**. SL만 고립 확대 금지(RR↓→room 게이트 reject→진입 역감소 실측). **RR/room 게이트도 style-aware**(style-blind 게이트가 빈도 억제 숨은 주범).

### 16.3 규칙 객체화 (스칼라 금지)
- **InvalidationSpec** = `{kind(hvn_close_accept…), anchor_kind, anchor_price, require_volume, volume_mult, close_tf}` — SL이 "가격"이 아니라 "왜 무효인가"를 운반(관리·2차 재판정·귀속이 의미 기반). §9.2 invalidation 강화.
- **ConfirmSpec = 필수2 + 보조1** (AND-전부=진입0). close_accept(N봉 종가)·vol_expand(이탈봉 볼륨≥세션평균×mult)·MSS는 **기존 `invalidated_by_mss` 재사용**(신설 금지). pro(불타기)/counter confirm 오배치 금지 — 임펄스 leg2는 reclaim 게이트 쓰지 않음.
- **on_fail 의미:** `hold_cancel_leg2`(non-destructive: add만 보류·leg1 유지) + **확인 불가 시 fail-CLOSED**. SetupValidityGate는 `invalidated_by_scenario` SSOT 재사용(manage Thesis-Exit 동일 소스, 이원화0).

### 16.4 VPVR v2 전용 · 프로파일 형상 게이트
- **시나리오 좌표 = VPVR v2 전용**(range-overlap·200~400bin·HVN/LVN first-class). v1(mid-price 30bin)=observe 점수용, 좌표에 쓰면 설계 위반. 노드=존폭(`zone_width=max(bin, k×ATR)`, 존 edge 진입=중앙 front-run 회피). naked POC·spent-level(2차+터치=신뢰 감쇠, 저널 영속).
- **D자형 게이트:** VPVR 순수 반등(S3)은 `VA_width/total_range ≥ θ ∧ POC-centrality`(bimodal 배제) ∧ regime≠trending 에서만. 추세형(P/b자)=size↓ 아니라 **OFF**.

### 16.5 S6 임펄스 빌더 (라이브 검증 파라미터)
- tight-stop(3봉 확장base −0.25ATR) + shallow-pullback limit(mark −0.5ATR) + single-leg + RVOL 밴드[2,5] + is_exhaustion 필터 + rejection-wick 필터 + RR floor. long/short는 각각 독립 AcceptanceSpec cell을 통과한 방향만 허용하며 영구 side lock은 두지 않는다. S1(느린 무효=레벨 종가)과 S6(빠른 무효=impulse_origin 복귀, 구조 없이 발화) **경계 명문화**.

### 16.6 디스패처 무결성
- **situation 후보 다중 매칭 시 precedence 고정** — named archetype(sweep/breakout)이 generic(continuation/MR)에 가로채이지 않게. 신규 archetype은 exit-observe proxy 등록 필수(누락 시 MR-tight 폴백→trend winner 조기컷 cohort 오염).

### 16.7 가져오지 말 것 (anti-ideas — flow_V2가 기각)
- `_build_meanreversion` 단일 공장으로 전 엔진(라벨 cosmetic) · `born_pct` 무차별(long enter1<mark 강제=retest-only, breakout 굶김) · engine-name 화이트리스트 라우팅(byte-identical 좌표) · 제네릭 0.25×ATR style-blind SL 버퍼 + 고립 확대 · **제네릭(무조건) stop-entry 돌파 추격**(−EV; 단 강도게이트 추격은 섀도우 학습 예외=S1ⓑ) · 피보/엘리엇 **진입** 좌표(익절 참조로만 유효) · 고정TP first-hit로 EV 판정(winner 버려 −EV 오판) · 하드 K-of-N 합의 발화(√N_eff 삭감) · 그리드(peer-review E=0).

---

**끝.** 이 Goal이 승인되면 PLAN 변수표·Opinion 슬롯·파일럿 템플릿 순으로 내려간다. 코드는 그때.
