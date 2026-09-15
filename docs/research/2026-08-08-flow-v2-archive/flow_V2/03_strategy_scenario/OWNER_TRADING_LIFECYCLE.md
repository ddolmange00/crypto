---
type: design
status: active
updated: 2026-07-15
component: 03_strategy_scenario
tags: [crypto, owner-contract, strategy, scenario, entry-band, manage, lifecycle]
supersedes_partial:
  - TRADING_STRATEGY_SYSTEM_DESIGN.md (single-leg default · 터치=진입 가정)
  - STRATEGY_ENTRY_GEOMETRY_DESIGN.md (모멘텀/스윕=단발 전제)
  - policy tight→single (2026-07-15 코드 패치로 일부 해소, 본 문서가 계약 권위)
basis:
  - 대표님 구두 계약 2026-07-15 (전략↔시나리오 1:1 · 구간 진입 · 동적 관리)
  - STOCKBOT_V3 flow_V2/strategy/plan_entry_band_invalidation.md
  - STOCKBOT_V3 trade/shared/quant/tranche_plan.py
  - flow_V2/03_strategy_scenario/TRADING_STRATEGY_SYSTEM_DESIGN.md
---

# 오너 매매 생애주기 계약 — Strategy → Scenario → Entry → Manage

> **지위:** 대표님 2026-07-15 **최종 설명 고정본**. 에이전트·구현은 이 문서를 우선한다.  
> 형제 문서와 충돌 시 **이 문서가 이긴다**(부분 supersede 표 §8).  
> **구현 상태:** Phase A~E **코드 1차 완주**(2026-07-15 루프). 검증=`tests/test_owner_lifecycle_phases.py`.  
> **북극성:** 전략마다 자기 시나리오를 갖고, 그 시나리오 안에서만 들어가고, 들어간 뒤에도 시나리오·지표 레벨로 **계획적으로** 관리한다. “신호 한 방 · 전량 · 10분 컷” 금지.

---

## 0. 한 줄 계약 (외우기)

```text
전략 1개  →  시나리오 1개
  SL      = 그 전략 논지가 깨지는 지점 (무효화 고정)
  진입    = 1차·2차 **구간(band)** 안 · 더 좋은 자리 우선 · 구간 최악선+무효 없으면 진입
  RR      = **2차까지 체결된 평단** 기준
  TP 계획 = 그 전략이 목표하는 곳 (초기 도면)
  진입 후 = 시나리오 기준 동적 관리
            (피보·엘리엇·이평·볼밴·매물대 등이 만든 레벨 근접 시
             익절/손절/불타기/SL 상향을 **계획·판단**)
```

**돌파 매수 자체는 허용.** 금지하는 것은 **추세가 이미 끝난 뒤의 끝물 추세추종**이다.  
(“돌파 하지 마” ≠ 대표님 의도. “소진 국면에서 추세 따라가기 하지 마” = 의도.)

---

## 1. 대표님 말씀 — 이해 복기 (왜곡 없이)

### 1-1. 진입 전 (진입 순간까지)

| # | 대표님 문장 (요지) | 시스템 해석 |
|---|---|---|
| 1 | 전략–시나리오 **1:1** | 엔진 발화·StrategySpec 1건 → ScenarioPlan 1건. 공용 “아무 존” 도면으로 전략 정체성 지움 금지. |
| 2 | SL = 속한 전략이 **무효화되는 지점 고정** | SL ≠ 스타일 % · ≠ 10분 감정 컷. SL = thesis invalidation 가격(및/또는 비가격 조건). |
| 3 | 진입은 그 안에서 **1차·2차 분할** | `leg_policy=scale_in` 기본. single 경로 폐기(생산 경로). |
| 4 | 익절(초기 목표) = 그 전략이 **목표하는 곳** | TP1/TP2 = 전략 목표 구조(저항/지지/측정이동 등). 관리 단계에서 레벨로 재해석. |
| 5 | RR = **2차까지 했을 때** 기준 | plan_rr / EV / 사이징 기준 가격 = blended 평단(enter1+enter2 가중), enter1 단독 금지. |
| 6 | 바로 진입 아님 → **1차 구간 · 2차 구간** | enter 점 가격 → **band_best ~ band_worst**. |
| 7 | 구간 안 **더 좋은 자리** 탐색 | WAIT_BETTER. 터치=즉시 전량 금지. |
| 8 | 구간 안 **최고의 자리(마지노선)** 에서 무효 없으면 진입 | FORCE_AT_EDGE. 무한 대기 금지. |

### 1-2. 진입 후 (시나리오 기준 동적 관리)

| # | 대표님 문장 (요지) | 시스템 해석 |
|---|---|---|
| 9 | 시나리오 기준으로 매매 | manage는 진입 도면(무효화·목표·archetype) 상속. 임의 공통 10분 salvage로 스윙 논지 파괴 금지. |
| 10 | 피보·엘리엇·이평·볼밴·매물대 등으로 **익절/손절 후보선** 산출 | Levels 층이 후보 레벨 생산. Manage가 “닿을 때마다” HOLD/부분익절/전량/불타기/SL 상향 **판단**. |
| 11 | 예: 추세 강 + 전방 저항 → 눌림 예상 → **눌림에서 불타기 계획** | 관리 = 반응형 if문 나열이 아니라 **상황별 ManagePlan**(조건부 액션 트리). |
| 12 | 전략마다 · 심볼 상황마다 지표·환경 다름 → **동적 대처** | StrategySpec / archetype별 manage profile + 실시간 컨텍스트(레짐·레벨 근접·모멘텀). 전 전략 동일 게이트 금지. |

### 1-3. 돌파에 대한 정정 (이전 세션 오해 해소)

- **OK:** 돌파 매수 · 맥락 맞는 추격(여력 있는 돌파).
- **NO:** 추세 **종료/소진** 후 추세추종(저번 손실 패턴).
- 스톡봇에서 “돌파 하지 마”로 들린 것은, **봇이 끝물 추종을 돌파로 포장**해서 화가 난 결과이지, 돌파 전략 자체의 폐기가 아니다.

---

## 2. 목표 데이터 흐름 (시스템 계층)

```text
Observe (시장·심볼 컨텍스트)
  → Levels (피보/스윙/이평/볼밴/VPVR/청산 클러스터 … 후보 레벨 SSOT)
  → Strategy / Engine (의견만: side · thesis · invalidation_rule · 목표 힌트)
  → Scenario Factory (전략 1:1 도면 권위)
        InvalidationSpec → structural_sl
        EntryBand1, EntryBand2 → scale_in
        TargetRefs → 초기 TP / manage 참조
        risk_budget_1R (2차 포함 worst-case)
  → Queue / Confirm (구간 안 WAIT_BETTER | FORCE_AT_EDGE | invalidation DISCARD)
  → RiskGate → Execution (leg1 → leg2, 총 리스크 1R)
  → Manage (시나리오 상속 + 레벨 근접 판단 + 불타기/트레일/부분익절 계획)
  → Learn (시나리오 단위 attribution)
```

| 계층 | 소유 | 금지 |
|---|---|---|
| Levels | 좌표·레벨 생산 | 전략이 레벨 수식 재발명 |
| Strategy | 논지·무효화 **의미** · 목표 힌트 | 주문 경로 직통 · 전략별 broker |
| Scenario | 가격 실현 도면 1:1 | 전 전략 동일 기하 강제 · single 기본 |
| Entry/Queue | 구간 대기·확증·leg fire | 터치=전량 시장가 기본 |
| Risk | 1R·청산버퍼·no-retreat | 시나리오 우회 발주 |
| Manage | 시나리오 기준 동적 계획 | 스타일 무시 전역 10분 전량 컷(스윙) |
| Learn | 시나리오/전략 단위 학습 | lookahead |

---

## 3. 진입 전 계약 (상세)

### 3-1. 전략 ↔ 시나리오 1:1

```text
StrategySpec(strategy_id) + engine fire
  → ScenarioBuilder[archetype of that strategy]
  → ZoneScenario / ScenarioPlan 1건
```

- 동일 심볼에 복수 전략 발화 시: **우선순위/합의 규칙으로 시나리오 1개만 큐 적재**(또는 명시적 경쟁 기록).  
  “엔진 이름은 다른데 도면은 전부 같은 MR 존” = **계약 위반**.
- 시나리오 필수 필드(논리):

```text
scenario_id
strategy_id, engine, side, trade_style, archetype
invalidation: { price_stop, conditions[] }   # 최소 1개
leg[1]: { band_best, band_worst, weight }
leg[2]: { band_best, band_worst, weight }   # 필수 (scale_in)
targets[]: 전략 목표 (초기 TP + manage 참조 레벨 id)
risk_budget_1R
plan_rr_at_full_fill   # 2차 포함 평단 기준
wait_better_policy
force_at_edge: true
```

### 3-2. SL = 전략 무효화 (고정)

- **의미:** “이 전략이 맞다면 이 가격/조건은 깨지면 안 된다.”
- **실현:** `InvalidationSpec` → `structural_sl` (+ 비가격 조건: TTL, 레벨 재이탈, 레짐 붕괴 등).
- **사이징:** stop 거리로 qty 파생. stop을 사이즈에 맞추어 타이트닝 금지.
- **관리 중:** no-retreat (위험 방향으로 SL 후퇴 금지). 타이트닝·BE·트레일만.

### 3-3. 1차·2차 = 구간(band), 점이 아님

| | 롱 | 숏 |
|---|---|---|
| band_best | 더 유리(낮은) 쪽 | 더 유리(높은) 쪽 |
| band_worst | 마지노선(덜 유리) | 마지노선(덜 유리) |
| 불변 | stop < … ≤ best ≤ worst (leg2는 더 깊은 쪽) | 미러 |

```text
WATCH
  → price enters band_i
       → WAIT_BETTER (더 좋은 자리 탐색, 소프트)
       → FILL (조건/지정가)
       → FORCE_AT_EDGE (band_worst 도달 · 무효 아님)
  → invalidation → DISCARD (전 leg pending 취소)
```

- **금지:** 구간 밖 “조금만 더”.  
- **금지:** band 첫 터치 = 시장가 전량.  
- **허용:** 돌파 전략은 band를 돌파 레벨 재테스트/돌파 확인 구간으로 정의 가능(전략별 기하).

### 3-4. RR · 사이징 기준 = 풀 스케일인

```text
avg = w1·enter1_ref + w2·enter2_ref   # ref = 보수적으로 band_worst 가정 가능
R   = |avg − structural_sl|
RR  = |target − avg| / R
plan_risk = Σ qty_i × |entry_ref_i − structural_sl|  ≤  1R budget
```

- enter1만으로 RR 통과 → 2차 포함 시 깨지는 도면 = **intake 실패**.
- 가중: 기존 `STATIC_BLENDED_LEG_WEIGHTS`(0.6/0.4) 재사용 가능. 전략별 override는 StrategySpec.

### 3-5. 소진 추세추종 게이트 (돌파와 분리)

| 판정 | 결과 |
|---|---|
| 돌파 + 여력(room)·확증·소진 아님 | 시나리오 허용 (돌파 빌더) |
| 레짐/페이즈 = climax·exhaustion + 같은 방향 추종 | **intake skip / fire block** |
| 스윕·소진 반전 (끝에서 반대) | 반전 시나리오 허용 |

→ “역추세 전면 금지” 아님. “끝물 순방향 추종”만 자름.

---

## 4. 진입 후 계약 — 시나리오 기준 동적 관리

### 4-1. 관리의 입력

관리 틱마다 최소:

```text
ManageContext:
  position (side, entry, qty, live_sl, live_tp, hold, style, strategy_id, archetype)
  scenario_snapshot (invalidation, targets[], leg 상태, plan_rr)
  level_map (피보 클러스터, 스윙, EMA/SMA, BB, VPVR HVN/LVN/POC, 청산 밀도 …)
  regime / phase / momentum (추세 강도·소진·방향)
  nearest_levels { above[], below[] }  # 가격 근접 이벤트
```

### 4-2. 레벨 근접 = 트리거, 액션 = 판단

레벨에 “닿았다” = 자동 익절이 아니라 **판단 이벤트**:

```text
on_level_touch(level, side_of_book):
  plan = strategy_manage_playbook(strategy_id, archetype, context)
  decide ∈ {
    HOLD,
    PARTIAL_TP,
    FULL_EXIT,
    TIGHTEN_SL,      # no-retreat
    TRAIL,
    ADD_PYRAMID,     # 유리 방향 불타기 (사전 조건 충족 시)
    EXTEND_TARGET,
    DOWNGRADE_HORIZON
  }
```

**대표님 예시의 일반화 (예시≠전부):**

```text
if trend_strength high
   and resistance ahead within X·ATR
   and not exhaustion:
      expect shallow pullback
      → arm: ADD_PYRAMID on pullback_band (anti-martingale, 유리 방향)
      → arm: TIGHTEN_SL after pullback holds
else if level is plan invalidation:
      → FULL_EXIT or HARD_SL
else if level is plan target cluster and momentum fading:
      → PARTIAL_TP / FULL_EXIT
```

### 4-3. 전략별 · 심볼 상황별 동적성

- **전략 축:** `manage_tp_profile` / `manage_trail_profile` / archetype playbook (이미 필드 존재 → **실제 분기 소비** 강화).
- **상황 축:** 같은 전략이라도 room·레짐·앞 레벨 밀도·보유 R에 따라 액션 트리 분기.
- **금지:** 전 전략·전 스타일 공통 `EARLY_LOSS_CUT 10분`으로 스윙 시나리오 논지 파괴.  
  - scalp: 짧은 시계 salvage 가능  
  - day: 중간  
  - **swing: 구조 무효·시간(스타일 max_hold)·thesis invalid 우선** (분 단위 전역 컷 금지)

### 4-4. 불타기 (pyramiding) vs 분할진입 (scale-in)

| | scale-in (진입 전 계획) | pyramid (진입 후) |
|---|---|---|
| 방향 | 평단 개선(롱↓/숏↑) | 유리 방향 추가 |
| 시점 | 시나리오 leg1/leg2 | manage, 조건 충족 시 |
| 리스크 | 사전 1R에 **포함** | **증액 전 risk gate 재통과** |
| 금지 | 감정 물타기 무한 확대 | 손실 중 더블다운(마틴게일) |

---

## 5. 현 코드 대비 갭 (정직 표)

| 계약 조항 | 현 상태 (2026-07-15 루프 후) | 갭 / 잔여 |
|---|---|---|
| 전략 1:1 시나리오 | C2 strategy_builder_map | 신규 전략 맵 갱신 유지 |
| SL = 무효화 | InvalidationSpec + C3 leg_reap + **비가격(regime/ttl)** | — |
| 1·2차 분할 | scale_in + enter2 필수 | 유지 |
| RR = 2차 평단 | blended + worst plan_rr + fire soft size | 지정가 resting 고도화(선택) |
| 구간 진입 + WAIT_BETTER | EntryBand + WAIT/FORCE + **TTL70% 긴급 FORCE** | 지정가 resting 선택 |
| FORCE_AT_EDGE | 구현 | — |
| 돌파 OK · 소진 추종 NO | exhaustion_gate hard | — |
| 스윙 시계 관리 | ELC style-aware | — |
| 레벨 기반 동적 관리 | playbook + levels + **archetype 차등·EXTEND** | 21결정 점진 |
| 불타기 계획 | playbook arm → evaluate_addon | — |
| 대시보드 E1 | band·무효·sid·FORCE 브리핑 export | — |

---

## 6. 업그레이드 슬라이스 (구현 순서)

> 원칙: 뼈대 계약 먼저 → 진입 구간 → 관리 동적화. 알파/파라미터 튜닝은 이후.

### Phase A — 계약 정합 (즉시 · 손실 패턴 차단)

| ID | 내용 | 검증 |
|---|---|---|
| **A1** | 스윙(및 day 정책)에서 `EARLY_LOSS_CUT` 비적용 또는 min_hold style-aware | swing 10분 peak&lt;0.1R → 컷 안 함 테스트 |
| **A2** | 소진/클라이맥스 순방향 추종 fire·intake 차단 (돌파 빌더는 유지) | exhaustion fixture → skip · clean breakout → pass |
| **A3** | scale_in + enter2 필수 유지(이미 착수) · 대시보드에 enter1/2·source_engine 표시 | 스윕/스윙 시나리오 enter2≠None |

### Phase B — 진입 구간 (스톡봇 EntryBand 정렬)

| ID | 내용 | 검증 |
|---|---|---|
| **B1** | `EntryBand{best,worst}` 를 ZoneScenario 필드/조립에 도입 (점은 band 대표값으로 퇴화 가능) | 스키마·불변식 테스트 |
| **B2** | Queue: IN_BAND → WAIT_BETTER / FORCE_AT_EDGE / DISCARD | 상태 전이 TDD |
| **B3** | plan_rr·사이징·EV 전 경로 = 2차 포함 평단 (band_worst 보수 옵션) | golden RR 수치 |
| **B4** | 전략별 band 기하(StrategySpec / template): 돌파·눌림·스윕 family | 동일 마크에서 전략 다르면 band 다름 |

### Phase C — 무효화·1:1 시나리오

| ID | 내용 | 검증 |
|---|---|---|
| **C1** | `InvalidationSpec` (kind·anchor·tf) → structural_sl 실현 | 전략 샘플 3종 규칙 다름 |
| **C2** | StrategySpec → builder 매핑 고정 (화이트리스트 남발 축소) | 1 strategy_id → 1 archetype builder |
| **C3** | 무효 시 pending leg 전량 reap (스톡봇 plan_reap 정합) | leg2 pending + sl break → cancel |

### Phase D — 동적 관리 (대표님 “계획을 세워라”)

| ID | 내용 | 검증 |
|---|---|---|
| **D1** | ManageContext + nearest level events (levels SSOT 소비) | 레벨 터치 시 이벤트 로그 |
| **D2** | archetype/strategy manage playbook: 근접 시 액션 표 | 단위 테스트 분기표 |
| **D3** | 조건부 불타기 arm (전방 장애물 + 추세 강도 + 비소진) | 증액 전 risk gate |
| **D4** | 스윙: 구조 SL / thesis invalid / style max_hold 우선, 분단위 전역 컷 제거 확인 | replay 패리티 |

### Phase E — 관측·학습

| ID | 내용 |
|---|---|
| **E1** | 대시보드: 시나리오 밴드·1/2차·무효화·관리 계획 한눈에 |
| **E2** | attribution: strategy_id + scenario_id + band fill quality + manage action |

---

## 7. 불변식 (검수 체크리스트)

1. **시나리오 없는 진입 없음** (NO PLAN → 신규 진입 금지; 보유 관리는 별개).  
2. **production leg_policy ≠ single** (scale_in 또는 명시 pyramid 경로만).  
3. **RR/사이징 기준 = 풀 스케일인 평단**.  
4. **SL no-retreat**.  
5. **구간 밖 대기 금지 · 무효 시 폐기**.  
6. **돌파 경로 유지 · 소진 순방향 추종 차단**.  
7. **스윙 논지를 분 단위 전역 salvage로 파괴 금지**.  
8. **불타기 = 유리 방향 + 사전/조건부 + risk 재통과** (손실 마틴게일 금지).  
9. **실거래 mainnet 발주 경로 0 · kill_switch · risk gate 단일 경로**.  
10. **예시 수치/특정 코인 하드코딩 금지** — 전략·심볼 컨텍스트 일반 계약.

---

## 8. 기존 문서와의 관계 (supersede)

| 문서 | 관계 |
|---|---|
| `TRADING_STRATEGY_SYSTEM_DESIGN.md` | 소유권·아키타입 분류 유지. **single / 터치 진입 전제는 본 문서가 폐기.** |
| `STRATEGY_ENTRY_GEOMETRY_DESIGN.md` | “전략마다 기하 다름” 유지. **스윕·모멘텀=단발 전제는 본 문서가 폐기** → 기본 1·2차, 방향(pro/counter)만 다름. |
| `SCENARIO_ARCHETYPE_REDESIGN.md` | 빌더 분리 방향 유지. 각 빌더는 **band+scale_in+InvalidationSpec** 출력 의무. |
| `06_manage/POSITION_MGMT_REDESIGN.md` | 21결정·상태기계 유지. 위에 **레벨 이벤트 + 전략 playbook** 소비 층 추가. |
| STOCKBOT `plan_entry_band_invalidation.md` | 구간·WAIT·FORCE·1R 철학 **정렬 원천**. 크립토 구현 시 필드명만 도메인 정렬. |
| 코드 `scenario_resolve_leg_policy` · `entry_band` (2026-07-15~16) | single→scale_in 강제 = **A3**. **EntryBand + WAIT_BETTER/FORCE_AT_EDGE = B1/B2 코드 1차 완주** (`trade/strategy/scenario/entry_band.py` · queue/fire 소비 · `tests/test_owner_lifecycle_phases.py`). 운영 표본·대시보드 정합은 Track C 잔여. |

---

## 9. 보완 사항 (대표님 말씀 + 설계 측 추가)

대표님 설명에 **반드시 넣을 보완**(말씀에 없거나 암시만 된 것):

1. **소진 vs 돌파 분리 게이트** — “돌파 괜찮다”를 코드가 끝물 추종으로 오해하지 않게.  
2. **band_worst FORCE** — “최고의 자리에서 무효 없으면 진입”의 운영 정의.  
3. **1R worst-case** — 2차까지 마지노선 체결 가정으로 예산 고정(스톡봇 정합).  
4. **전략 경쟁 시 시나리오 1개** — 1:1 계약이 런타임에서 깨지지 않게.  
5. **관리 = 계획 객체** — 틱마다 즉흥 if가 아니라 playbook + 컨텍스트.  
6. **학습 단위 = 시나리오** — “엔진 이름 ZoneScenario” 껍데기 attribution 금지, strategy_id+scenario 단위.  
7. **대시보드 정합** — live SL/TP vs 구조 도면 vs band 분리 표시(이전 솔 사고 UI 혼란 방지).

---

## 10. 의도적으로 하지 않는 것

- 역추세 **전면** 금지 (바닥 스윕 롱·천장 스윕 숏 죽임).  
- 돌파 전략 삭제.  
- 마틴게일 물타기(손실 중 수량 확대).  
- env 토글로 아키텍처 이중 경로 (“rollback용 신설 OFF”). 잘못되면 git revert.  
- 미완성 관리를 핑계로 진입 뼈대 연기 — **A→B→C→D 순서**로 닫는다.

---

## 11. 다음 액션 (구현 착수 시)

1. 본 문서 **ENGINE_DESIGN_INDEX §8** 에 Track 등록.  
2. **A1** 스윙 EARLY_LOSS_CUT 제거부터 (체감·논지 충돌 최대).  
3. **B1–B2** EntryBand + WAIT/FORCE (스톡봇 계약 이식).  
4. **D1–D2** 레벨 이벤트 관리 playbook.  

대표님 추가 지시 없이 구현 들어가도 되는 최소 단위 = **A1 + A2 + A3 안정화**.  
구간·동적 관리는 B·D로 이어서 뼈대를 스톡봇 북극성에 맞춘다.

---

## 12. 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-07-15 | 초안. 대표님 최종 설명 고정 + 스톡봇 정렬 + 현 코드 갭 + Phase A–E. |
| 2026-07-15 | Phase A~E 코드 1차 완주: ELC style · exhaustion_gate · EntryBand WAIT/FORCE · InvalidationSpec · manage_playbook · attribution/dashboard. |
| 2026-07-15 | 루프2: C2 builder map · C3 leg_reap · B3 fire soft sizing · levels SSOT 소비 · 테스트 보강. |
| 2026-07-15 | 루프3: 비가격 무효 · TTL urgency FORCE · 대시보드 band export · archetype EXTEND/pyramid · plan_rr_worst 필드. |
| 2026-07-15 | 루프4: lifecycle_ensure 영속큐 백필 · ownlevel band · C3 resting CANCEL_REQUESTED · 라이브 큐 band=None 근본 봉합. |
| 2026-07-15 | 루프5: E2 scenario_id 전경로 carry · entry_decision band keys · mid-band 가속 · ADX urgency · transition journal. |
| 2026-07-15 | 루프6: 전략맵 33전량 · NEAR_EDGE_FORCE · armed_limit 유리체결 · unmapped=0. |
| 2026-07-15 | 루프7: fire 재앵커 RR 보존(deep-EV 거부) · skip 비카운트 · cooldown 완화 — 0-fill 루프 근본 봉합. |
| 2026-07-15 | 루프8: reanchor_rejected+room_soft 사이즈 · plan_rr soft thesis · replace 시 fire_block 리셋. |
| 2026-07-15 | 루프9: retest_reclaim 에 EntryBand 가속(DEEP_FAVORABLE/FORCE/urgency) · try_band_leg1_fire SSOT · retest leg2 대기 · deep_fav 사이즈. |
| 2026-07-15 | 루프10: A3 scalp+scale_in ladder 자격 · scenario enter2→leg2 · playbook TIGHTEN/TRAIL/FULL 실행 힌트. |
| 2026-07-15 | 루프11: ENTER_2 scale-in duplicate carve-out · leg2 soft size · playbook PARTIAL/EXTEND 실적용. |
| 2026-07-15 | 루프12: enter2 NEAR(0.85·ATR) · scale_in leg2 창≥90m · residual ladder LIMIT after full leg1. |
| 2026-07-16 | 루프13: scenario scale_in ELC day바닥(10분 salvage 금지) · ENTER_2 full-ladder 이중체결 차단. |
| 2026-07-16 | 루프14: E1 live_queue band/inv/sid · scale_in BE≤0.55R · day/고RR approach 가속 · plan_rr urgency. |
