---
type: plan
status: active
updated: 2026-07-14
component: pipeline-skeleton
campaign: 자동매매 파이프라인 뼈대 완성 (L0 큰틀 → 페이즈 L1 → 슬라이스 L2)
basis:
  - session 냉정평가·팩트체크·시나리오 설계 합의
  - trade/strategy/scenario/{types,zone_scenario,queue,fire,pipeline}.py
  - trade/levels/{api,model}.py
  - trade/entry/trade_style_policy.py
  - flow_V2/03_strategy_scenario/SCENARIO_ARCHETYPE_REDESIGN.md
supersedes_note: PROGRESS "전략 알파 다음" 보다 본 캠페인 우선(대표님 2026-07-14 합의).
---

# 자동매매 파이프라인 뼈대 — 캠페인 계획

> **For agentic workers:** L0=순서·소유권. 각 Phase 착수 시 L1(산정 규칙) → 슬라이스 L2(file:line·테스트).
> 구현 주체=lead. 새 주문경로 금지. 전략별 SL/TP 알고리즘 복제 금지.

**Goal:** 관찰→의견→시나리오 도면→확증→진입→리스크→관리가 한 줄로 흔들리지 않게 하고, archetype×style 맞는 enter/SL/TP/leg가 안정 생성되게 한다.

**Architecture:** 전략=의견·제약. 시나리오 공장=도면(SL/TP/leg/확증). levels=지지저항 SSOT. 관리=도면 상속.

---

## L0 — 큰 틀 (확정)

```
Phase A  계약 고정
Phase B  시나리오 공장 정본 (PULLBACK/RANGE + style + leg)  ← 본진
Phase C  확증 스테이지 + 큐 상태
Phase D  전략→시나리오 의견 배선
Phase E  관리 상속 + 비대칭 핵심
Phase F  관찰 집중 + 최소 데이터 스키마
[게이트] paper smoke · S0=0
(이후) 전략 콘텐츠 / 복기 UX / UI — 본 캠페인 밖
```

| 소유 | 담당 | 금지 |
|---|---|---|
| 지지·저항 레벨 생산 | `trade/levels` (`build_sr_map` / `select_style_sr`) | 시나리오·전략이 레벨 수식 재발명 |
| enter / SL / TP / leg / 확증 도면 | `trade/strategy/scenario` builders | 전략 클래스마다 `compute_sl` |
| 의견·국면·style 힌트·제약 | `StrategySpec` + 엔진 signal | 전략 전용 주문 경로 |
| 집행·가드 | entry/risk/broker | 시나리오 우회 발주 |
| 보유 중 처리 | manage (도면 상속) | 진입 SL을 관리가 재발명(widen-only·trail만) |

**완료 정의:** Scenario 계약·도면 분기·확증·전략 의견 배선·관리 상속·최소 스키마가 코드와 일치하고 paper 경로 smoke 가능.

---

## Phase A — 계약 고정 (L1)

### A-1. 목표
누가 어떤 필드를 쓰는지 고정. 거동 최소 변경. 이후 슬라이스가 필드명으로 말하게.

### A-2. ZoneScenario 필드 계약 (현행 코드 + 의미)

| 필드 | 현행 | 의미 | Phase 후 |
|---|---|---|---|
| `symbol, side, engine` | ✅ | 대상 | 유지 |
| `scenario_type` | ✅ ST_* | 도면/코호트 라벨 | + archetype 명시 매핑 유지 (`archetype_for_scenario_type`) |
| `trade_style` | ✅ default `"scalp"` ⚠️ | scalp/day/swing | **B1: 조용한 scalp 폴백 제거 방향** |
| `enter1` | ✅ | 1차 진입 좌표 | + entry_mode 문서화 |
| `enter2` | ✅ optional | 2차 레그 좌표 | + leg_policy 문서화 |
| `structural_sl` | ✅ | 구조 무효화 SL | 시나리오 권위 (관리 no-retreat) |
| `tp`, `tp2` | ✅ | 목표 | archetype별 산정 |
| `target_lo/hi`, `atr`, `density` | ✅ | 앵커 존 메타 | 유지 |
| `state` | WATCH… | 큐 상태 | C에서 CONFIRM 의미 확장 |
| `confirm_level` | optional | own_level 확증 | C에서 breakout reclaim 등으로 일반화 |
| `strategy_id`, `fire_mode` | ✅ | 의견 귀속 | D에서 소비 강화 |
| `decision_id`, scores, regime… | ✅ | 학습/게이트 carry | F 스키마 |
| `entry_mode` | ❌ 필드 없음 | limit/stop/market | **A 구현: optional 필드 추가 또는 문서-only → B에서 세팅** |
| `leg_policy` | ❌ 필드 없음 | scale_in / pyramid / single | 동일 |
| `invalidation_key` | ❌ | 왜 이 SL인지 | 기록용 문자열 (F/학습) |

### A-3. 상태 라벨 (현행 `types.py`)

```
WATCH → APPROACH_CONFIRM → ENTER_1 → ENTER_2 → MANAGE
ABORT (invalidated|runaway|expired)
named: BROKEN / RETESTING / RECLAIMED
```

Phase C L1에서 CONFIRMING/ARMED 와 매핑 표 확정. **A에서는 rename 금지** (큐 영속 호환).

### A-4. Phase A 완료 증거

- [x] 본 문서 L1 계약 표 (본 절)
- [x] (A-impl 2026-07-14) `entry_mode` / `leg_policy` 필드 (`types.py`) + `_assemble_scenario` 기하 유도
- [x] `zone_scenario.py` 모듈 상단 소유권 주석
- [x] pytest `test_scenario_queue` · `test_zone_scenario` · `test_scenario_cohort` PASS

### A-5. Phase A에서 하지 않음

수치 변경, builder 분기, breakout ON, 엔진 추가.

**Phase A 상태: ✅ L1+최소 구현 완료 → 다음 B1**

---

## Phase B — 시나리오 공장 정본 (L1) ⭐본진

### B-0. 한 줄
**지지저항은 levels가 만들고, enter/SL/TP/leg는 archetype builder가 한 세트로 그린다. style은 TF 선택 + (목표) 폭·시간·레그 창.**

---

### B-1. 지지·저항 산정 — **현행 (유지·소비 규칙만 정리)**

**SSOT:** `trade/levels/api.py`

| 단계 | 함수 | 규칙 (실코드) |
|---|---|---|
| 1. TF 선택 | `StyleSpec.sr_tfs` (`trade_style_policy.py`) | scalp=`1m,5m,15m` · day=`15m,1h` · swing=`4h,1d,1w` |
| 2. 맵 구축 | `build_sr_map(snapshot, tfs=sr_tfs)` | TF별 swing·VP·fib 등 **기존 소스 ingest** (레벨 수식 재작성 금지) · tol=`min(0.5×ATR_TF, 0.4% price)` · band width cap 1.0×ATR · center 단일 라우팅 |
| 3. 최근접 선택 | `select_style_sr(srmap, sr_tfs, mark)` | support = `hi < mark` 중 **hi 최대** · resistance = `lo > mark` 중 **lo 최소** · straddle 제외 |
| 4. squeeze | gap = `res.lo − sup.hi` | gap ≤ fee_floor(`K_FEE×2×fee_rate×mark`, default ≈0.16%) → **양쪽 None** (무공간) |

**시나리오 long pullback 소비:**

- `target` = nearest_support  
- `opposite` = nearest_resistance (fallback TP용)  
- straddle / target is opposite → reject  

**Phase B 변경 방침:** 레벨 **생산 공식 재작성 금지**. 바꾸는 것은 **어느 도면이 어떤 앵커를 쓰는지**(breakout→resistance 앵커 등, 이미 `_build_breakout` 골격).

---

### B-2. Pullback / MR 도면 — **현행 산정 (실코드 `_build_meanreversion`)**

| 항목 | Long | Short |
|---|---|---|
| **enter1** | `target.hi` | `target.lo` |
| **born_pct** | `enter1 < mark` 필수 | `enter1 > mark` 필수 |
| **enter2 (deep)** | cross-TF 더 깊은 support.hi (`hi < target.lo`) | 더 높은 resistance.lo |
| **enter2 (tight)** | **None** (single-leg) | **None** |
| **structural_sl (deep)** | `floor_zone.lo − 0.25×ATR_floor` | `ceil_zone.hi + 0.25×ATR` |
| **structural_sl (tight)** | `target.lo − 0.25×ATR` (진입존 직하) | `target.hi + 0.25×ATR` |
| **ATR** | floor/ceil zone의 **해당 TF ATR** (15m 고정 폐기됨) | 동일 |
| **buffer** | `CRYPTO_SCENARIO_SL_BUFFER_ATR` default **0.25** | 동일 |
| **tp** | enter1 **위** 최근접 zone.lo (all style TFs pool); 없으면 opposite.lo | enter1 **아래** 최근접 zone.hi |
| **tp2** | `tp + 0.5×|tp−enter1|` | 미러 |
| **min_sl** | `\|enter1−sl\| ≥ CRYPTO_STOP_FLOOR_PCT` (default **0.35%**) × enter1 | 동일 |
| **room 게이트** | `compute_expected_net_r` · room_sufficient | 동일 |
| **EV 게이트** | `is_negative_ev(rr, p_win, cost_r)` | 동일 |

**style이 지금 바꾸는 것:** `sr_tfs`(어느 TF 존) · enter1 `min_sl` style scale · leg2 창 · max_risk_pct · TTL.  
**style이 의도적으로 안 바꾸는 것 (B2′/B3 프로):** 구조 SL 버퍼×width_mult(고립 확대=RR reject 실측 반증) · 레벨무효화 tight→deep 강제(스윕 왜곡).

**leg2 창 (큐, style-aware 2026-07-14):**

| style | window |
|---|---|
| scalp | 30 min |
| day | 120 min |
| swing | 720 min |

**B-SW ✅ residual(2026-07-14):** enter2 glue = base `min_sl_pct` only(style scale 분리) — swing 2-leg 과다 drop 봉합. tight 모드 leg2=None = 레벨무효화 정당. 라이브 빈도 = Stage-2.

---

### B-3. Phase B 목표 산정 규칙 (변경 방향 — 구현 시 L2로 확정)

#### B-3.1 Holistic 원칙 (불가침)
SL만 단독 확대 금지 (실측: RR/room reject로 빈도↓). 변경 단위 = **(enter, SL, TP, legs, 게이트 플래그)** 한 세트.

#### B-3.2 PULLBACK (라이브 기본 정본)

| 항목 | 목표 규칙 | 근거 |
|---|---|---|
| SR | 현행 `select_style_sr` + style `sr_tfs` | levels SSOT |
| enter | LIMIT retest = 현행 enter1 | born_pct 유지 |
| SL | `invalidation_anchor ∓ base_buf × width_mult(style) × ATR` · TP·room과 동시 재계산 | StyleSLGeometry 부활, 고립 확대 금지 |
| width_mult | scalp 1.0 / day 1.5 / swing 2.0 (현 STYLE_SL_GEOMETRY, **TBD-data 잠정**) | 이미 정의·zone 미소비 |
| min_sl | style-scale 검토 (swing 하한↑) — L2에서 RR 영향 측정 후 | 0-A |
| TP | 현행 enter1 기준 최근접 반대 구조 | 유지 |
| leg | deep: scale-in 역방향 · tight 남용 금지 | swing 차트패턴≠자동 tight |
| tight 허용 | **SWEEP / 명시 breakout-retest 확증 후** 등 정당 archetype만 | B3 재분류 |

#### B-3.3 RANGE_FADE
현 MR과 유사. SL = boundary 밖. single 또는 light scale-in. (B5 이후 명시 분리 가능)

#### B-3.4 SWEEP_RECLAIM
| 항목 | 목표 |
|---|---|
| enter | reclaim 확정 후 |
| SL | sweep wick/레벨 너머 (타이트 **정당**) |
| TP | move origin / 반대 풀 |
| leg | single |

#### B-3.5 BREAKOUT (도면만, **확증 전 체결 금지** — Phase C)

현 `_build_breakout` (flag `CRYPTO_ARCHETYPE_BREAKOUT_ENABLED` default **OFF**):

| 항목 | 현행 (flag ON 시) |
|---|---|
| anchor | nearest_resistance |
| enter1 | res.hi (stop-entry, enter1>mark) |
| SL | res.lo − buf×width_mult×ATR |
| TP | enter1 + height (measured move) |
| room | skip |
| EV | 적용 |
| 실측 | raw stop-entry **전 셀 −EV** → 라이브 flip 비권장 |
| +EV 후보 | retest-reclaim 확증 (close≥res.hi strict) — **C2** |

#### B-3.6 MOMENTUM
Phase B 밖 (늦은 슬라이스). 즉시진입 default OFF.

---

### B-4. Phase B 슬라이스 큐 (L2는 각 착수 시)

| ID | 내용 | 완료 증거 |
|---|---|---|
| **B1** | `trade_style` 조용한 `"scalp"` 폴백 제거 — `resolve_scenario_trade_style` + enqueue/fire/zone/queue fail-closed | ✅ 2026-07-14 tests/test_scenario_trade_style_b1 + scenario suite PASS |
| **B2** | pullback holistic style SL — `scenario_sl_offset_atr` SSOT (MR=breakout 동일) · min_sl style 스케일 · 중복 `_sl_buffer` 제거 · queue scalp 키 폴백 제거 | ✅ 2026-07-14 pytest scenario suite PASS |
| **B3** | tight 라우팅 재분류: swing 엔진≠자동 tight; tight=whitelist 정당 archetype만 | 라우팅 표 + 테스트 |
| **B4** | leg_policy 명시 (scale_in vs none); 큐 leg2와 일치; pyramid는 후속 | leg2 정책 테스트 |
| **B5** | SWEEP builder 의미 분리 (라벨+기하) | cohort 라벨 분리 |

**default ON 유지:** pullback/MR 계열 (정본화 후).  
**default OFF 유지:** raw breakout.

---

### B-5. 게이트 표 (enqueue)

| 게이트 | Pullback | Breakout raw | 비고 |
|---|---|---|---|
| coord invariant | ✅ | ✅ | |
| min_sl | ✅ | ✅ | |
| room | ✅ | ❌ skip | MR 전용 |
| born_pct | ✅ | ❌ (stop-entry) | |
| EV / rr_poor | ✅ | ✅ | |
| confirmation | C에서 | **필수 후 무장** | raw ON 금지 |

---

## Phase C — 확증 (L1 + A-C1 구현 2026-07-14)

**SSOT 코드:** `trade/strategy/scenario/confirm.py` · 전이 실행=`queue.py`

### C-1. 큐 상태 의미 표 (rename 금지 — 영속 호환)

| 상태 | role | 의미 | armed | confirm_wait |
|---|---|---|---|---|
| WATCH | plan_only | 도면만 | N | N |
| APPROACH_CONFIRM | confirm_wait | 확증 대기(근접) | N | Y |
| RETESTING / BROKEN | confirm_wait | retest / 레벨 붕괴 대기 | N | Y |
| RECLAIMED | confirm_ok | reclaim 완료 표기 | N | N |
| ENTER_1 / ENTER_2 | armed | 1·2차 무장·fire | Y | N |
| MANAGE | terminal | 관리 인계 | N | N |
| ABORT | terminal | invalidated\|runaway\|expired | N | N |

코드 SSOT = `confirm.QUEUE_STATE_MEANING` (dashboard/docs 소비 가능).

### C-2. 확증 모드 (공통 계약)

| mode | 누가 | 무장 조건 | 확증 전 fire |
|---|---|---|---|
| `zone_touch` | MR / pullback / level-retest 라이브 | approach → mark touch enter1 | 불가(터치=확증) |
| `retest_reclaim` | own_level · breakout_stop · 명시 필드 | candle retest+reclaim of `confirm_level` | **금지** |

- `resolve_confirm_mode(rec)` / `needs_candle_confirm` / `evaluate_retest_reclaim` = 공유 판정.
- queue 디스패치: retest 모드 → `_next_state_retest_reclaim` (구 ownlevel 전용 일반화).
- breakout builder: `confirm_mode=retest_reclaim` · `confirm_level=enter1` · `observe_family=breakout_stop`.
- 확증 창: `CRYPTO_CONFIRM_WINDOW` → `CRYPTO_OWNLEVEL_CONFIRM_WINDOW` → 16봉.

### C-3. A-C1 완료 / 잔여

- [x] 공통 확증 계약 모듈 + 상태 의미 표
- [x] own_level + breakout_stop 동일 retest 경로
- [x] MR zone_touch byte-identical
- [x] **A-C2** (2026-07-14): raw OFF pin · level-retest `retest_reclaim` 강제 · path env 롤백
- [x] **A-C3** (2026-07-14 병행): plan_brief 큐상태 의미 + confirm_mode 표시

---

## Phase D/E/F — L1 (D=A-D1 구현 2026-07-14)

| Phase | L1 요지 |
|---|---|
| **D** | 전략=가설 채택·제약. SL 공식 스위치 아님. manage_policy는 이름 힌트만 |
| **E** | monitor는 structural_sl/style/leg 상속. BE 문서↔코드 정합. payoff 핵심 레버만 |
| **F** | 심볼 깊이 차등 + decision 스키마(archetype, style, sl_basis, planned_rr, confirm_result) |

### F+G0 / A-F1·A-G0 완료 정의
- `trade/strategy/scenario/observe_schema.py` — decision 스키마(v1)·focus SSOT
- dashboard observe_panel: `decision` 필드 + `decision_schema_version`
- `scripts/diagnostics/pipeline_paper_smoke.py` — 단일경로 paper smoke · S0=0
- 교차 pytest + smoke CLI PASS

### E / A-E1 완료 정의
- `trade/manage/scenario_inherit.py` — 도면 메타 추출·Order/Position 운반 SSOT
- fire 경로: queue rec → TradeSignal 상속 (재계산 금지)
- executor: signal 상속 우선 · 없으면 observe rebuild
- Position: leg_policy·entry_mode·exit_archetype·manage_* · confirm_mode 영속
- manage: `resolve_exit_archetype` · would_manage_route 힌트 표면화
- 관리가 진입 SL 재발명 금지 (structural_invalidation 상속)

### D / A-D1 완료 정의
- `resolve_strategy_opinion(strategy_id)` — StrategySpec → 의견 스냅샷
- 도면 `_assemble_scenario` 소비: `min_rr`·`allowed_scenario_types` 게이트, manage 프로파일 스탬프
- `maybe_enqueue` carry 에 strategy_id/fire_mode 정합
- 주문 경로 신설 0 · 전략별 compute_sl 금지 유지

---

## 의도적 미룸

전략 알파 양산 · 전략별 레버 분배 · 기존 엔진 보완 양산 · 복기 LLM · 텔레그램 · 물타기/헤지 · 다거래소 · EV prior hard 복귀(Stage-2).

> **대표님 2026-07-14:** 알파/전략 보완은 **최후**. 우선 = 어떤 전략을 꽂아도 소비·시나리오·관리가 완주.

---

## 진행 로그

| 날짜 | 내용 |
|---|---|
| 2026-07-14 | L0 확정. Phase A L1 + Phase B L1(SR/SL/TP 현행·목표) 기록. |
| 2026-07-14 | Phase A-impl: entry_mode/leg_policy 필드·assemble 유도·소유권 주석. scenario 관련 pytest PASS. |
| 2026-07-14 | **B1 완료**: `resolve_scenario_trade_style` · 조용 scalp 제거 · style_unknown fail-closed. |
| 2026-07-14 | **B2 완료**: policy SL SSOT 단일화 (이후 B2′ 로 프로 모델 교정). |
| 2026-07-14 | **B2′ 프로 SL 계약**: SL=구조무효화+노이즈버퍼만 · max risk%=셋업 스킵. |
| 2026-07-14 | **B3 완료**: `scenario_sl_mode` — level invalidation=tight, MR=deep · swing 강제 deep default OFF · calibration JSON/env 후방 배선. |
| 2026-07-14 | **B4 완료**: `scenario_resolve_leg_policy`/`allows_leg2`/`leg2_window_min` · assemble tight→enter2 None · queue leg_policy 권위 · journal 필드. |
| 2026-07-14 | **B5 완료**: `_build_sweep_reclaim` · `observe_family`/`exit_archetype` 필드 · journal 관측 키 · sweep vs mr vs level_retest 집계 축. |
| 2026-07-14 | **A-C1 완료**: `confirm.py` 확증 계약·상태의미표 · retest 경로 일반화 · breakout_stop 확증 전 체결 금지 배선. |
| 2026-07-14 | **A-C2+A-C3 완료**: level-retest retest_reclaim 강제 · raw OFF pin · dashboard plan 상태/확증 표시. |
| 2026-07-14 | **A-D1 완료**: StrategySpec 의견 builder 소비(min_rr/scenario_types/manage 힌트).
| 2026-07-14 | **A-D2 완료**: 하드 S-fire K-of-N **폐기** · 합의=mixing.consensus_size_mult 승계 · validate pin.
| 2026-07-14 | **A-E1 완료**: scenario_inherit · fire→Position 도면/힌트 상속 · exit_route_prior 소비.
| 2026-07-14 | **A-F1+G0 완료**: observe_schema · focus 6 · paper smoke 게이트 PASS.
| 2026-07-14 | 대표님 우선순위 록: 알파/전략보완 최후 · 본진=소비+시나리오운영정합+관리.
| | **다음:** C-ZS1/C-Q/C-EXP (도면 생산·소비 정직) · B residual |

---

## 다음 실행 진입점

> **2026-07-16 정정:** 아래 A-impl/B1/B2 체크리스트는 **이미 완료**(본 문서 로그 2026-07-14 A~G0 · OWNER Phase A~E 1차). 재착수 금지.

```
1) C-ZS1 / C-EXP — 시나리오 도면 생산·소비·export 신선도(운영 정합)
2) C-UI2 / B-TH — 풀브리핑·time-stop 관측 residual
3) 큐 SSOT = flow_V2/ENGINE_DESIGN_INDEX.md §8 Track A 잔여(A-W2-*) · Track C
```
