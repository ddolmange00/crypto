# 엔진 v64 설계 — 진입은 많이 걸고, 걸린 자리는 크게 먹는다

- 날짜: 2026-10-20 · 작성: Claude(설계 문서만, 코드·STRATEGY·번들·config 무수정)
- 지시: 정민님 2026-10-20 "권장대로 가자 — 진입을 많이 걸어두면서 매번 큰 수익을 먹을 수 있어야해"
- 기준선: 엔진 v63(D-75~D-85, 본 트리 미커밋 40개 파일, 오늘 23:01 빌드 예정). v64는 v63 위에 얹는다.
- 원칙: PRINCIPLES §2-1(큰 수익·변동성은 기회·근거 없는 감액 곱수 금지), AGENTS §1·§8(kill·보호 청산·reduce-only·SL 후퇴 금지·중복 가드·one-way), 가중치 = 문헌·전문가 사전값, 판정 = 섀도우.
- 표기: **[측정]** = 원장·재생 수치, **[코드]** = 파일:줄 확인, **[추정]** = 측정 없는 추론, `# unverified initial` = 측정 전 사전값.

---

## §0. 한 장 요약

| # | 막힘·감액 | v63 현재 | v64 제안 | 근거 성격 | D-행 |
|---|---|---|---|---|---|
| C1 | 같은 심볼·방향 슬롯 잠금 | 미체결 캠페인 1개도 슬롯 점유(최대 96h) | **미체결 캠페인은 방향당 3개까지 동시 대기**, 구간 겹침 금지, 재고 보유 뒤 신규는 지금처럼 차단, 형제 체결 시 합산 청산선 재인증 | 커널 회계 확인 + 문헌 | D-86 |
| C2 | 점수 숏 비대칭 | `support_long` 롱 SB만 +10 | `resistance_short` 숏 RF +5 추가 | 문헌(Osler 2000) | D-87 |
| C3 | 여지 다이얼 무력화 | max(정렬 행, 패키지 바닥 1.2) | 패키지 바닥 × 정렬 비율(WITH 0.8·NEUTRAL 1.0·AGAINST 1.2) | D-43 의도 복원 | D-88 |
| C4 | M15 TTL 3h | `max_ttl_bars=12`가 M15에도 적용 | 번들 한도를 **시간(h) 단위**로: SHORT_* 12h → M15 24봉(=D-50 공통)·1H 12봉 | 코드 버그성 | D-89 |
| C5 | 단계 재게이트 | SCOUT 다리1 15분, CONFIRMATION 터치가 재게이트 | 유지(근거 있음). 단, C3 변경이 재게이트 문턱에도 같이 적용 | — | D-88에 포함 |
| H1 | 첫 체결 몫 12% | SCOUT 40% × 다리1 30% | 사다리 **50/25/25** → 다리1 = R0의 20% | 문헌(지정가 역선택) | D-90 |
| H2 | PYRAMID 기준 | 0.5 × **R_filled** × 0.5^(n−1) | 0.5 × **R0_plan** × 0.5^(n−1), 캠페인 E 손실 ≤ R0_plan 불변 | Turtle·문헌 | D-91 |
| H3 | 러너 몫 WITH | 0.6 | **0.75** | 문헌(TSMOM·처분효과) | D-92 |
| H4 | T1 근접 거부 조기 익절 | WITH·NEUTRAL 전술 몫 | **WITH만 끔**, NEUTRAL·AGAINST 유지 | 측정 없음 → 대칭 판단 | D-92 |
| H6 | m_align NEUTRAL 0.7 | 0.7 | **정민님 결정 필요**(유일한 측정이 반대 방향) | §5 Q1 | (D-77 ⓓ) |
| H5 | 유지 | 점수 ≥0 문턱·Range 추세 ×0.5·BREAK_FAIL 실현·러너 규칙 C·D-38 러너 0·AGAINST 1다리·m_score ×0.5 | 근거 있는 감액 또는 측정 대기 | §2 H5 | — |

**기대 효과 [추정]**: 진입 v63 대비 약 1.5~2.5배, 승리 거래당 실린 위험 약 1.6~2.5배. D-67 하한 15/일은 **이것만으로 도달한다고 말할 수 없다**(카드 공급 측 측정이 없음, §3). 측정은 정민님 승인 후 11일 기능 재생 → 3.1년 재생 → 섀도우.

---

## §1. 진입 막힘(Choke) 상세

### C1. 같은 심볼·방향 슬롯 잠금 — "많이 걸어두기"의 핵심

#### 1-1. 현재 규칙 [코드]

| 위치 | 내용 |
|---|---|
| `rust/crypto-runtime/src/kernel/level_ban.rs:236-255` | `assess_new_campaign`: `c.is_open() && c.symbol == new.symbol && c.side == new.side` 이면 `SYMBOL_SIDE_OPEN` (`policy.one_campaign_per_side`) |
| `rust/crypto-runtime/src/kernel/state.rs:199-201` | `is_open() = closed.is_none()` → **체결 0인 캠페인도 열린 것** |
| `rust/crypto-runtime/src/kernel/campaign/effects/orders.rs:201-211` | 미체결 캠페인은 남은 주문이 0일 때만 `remove_unfilled_campaign`(state.rs:427) |
| `rust/crypto-scenario/src/intent/ladder.rs:91-92` | 깊은 다리 2·3의 `time_box_end = expiry = ctx.ttl_end`(D-77 ⓑ) → 카드 TTL까지 대기 |
| `strategies/packages/MAJOR_REJECTION/1.0.16/bundle.toml:43` | `max_ttl_bars = 24` → 4H 카드 96h |
| `rust/crypto-scenario/src/trigger/policy.rs:114` | `one_campaign_per_side: true` |
| `rust/crypto-runtime/src/kernel/campaign/entry/approve.rs:120-123, 216-226` | 같은 단계 안에서도 (symbol, side)당 첫 신규 캠페인 1개만 `claimed` |

결과: 4H MAJOR 카드 하나가 깊은 다리를 걸어 둔 채 체결되지 않으면 그 심볼·방향의 다른 레벨 카드 전부가 최대 96시간 `SYMBOL_SIDE_OPEN`. D-52(시간 손절 없음)라 체결된 캠페인도 슬롯을 오래 쥔다.

#### 1-2. 비용 [측정 + 추정]

- v60 11일 재생은 D-58 이전이라 `SYMBOL_SIDE_OPEN` 측정치가 **없다**. v60 당시 겹친 캠페인 약 12건/69건(STRATEGY.md:89) = D-58이 없었을 때 동시 대기가 실제로 생긴 비율의 하한.
- v59 26h whynot은 NOT_ACTIVE 1,610이 지배(D-47로 별도 처리) — 슬롯 잠금 비용은 이 데이터로 못 잰다.
- [추정] v61 이후 깊은 다리가 TTL까지 남으므로(D-77 ⓑ) 슬롯 점유 시간이 v60보다 길다. 4심볼 × 2방향 = 8슬롯이 1H(24h)·4H(96h) 미체결 캠페인에 묶이는 구조라, 카드가 하루 수십 장 나와도 실제 승인 가능 슬롯은 하루 8 × (24h ÷ 평균 점유시간)을 넘지 못한다. 평균 점유가 12h면 상한이 하루 16, 24h면 8. **D-67 15/일과 정면 충돌하는 구조적 상한**이다.
- 측정 방법: v63 11일 재생 whynot의 `SYMBOL_SIDE_OPEN` 축 + 슬롯 점유시간 분포(승인 요청 §3-3).

#### 1-3. D-58 ①이 왜 있었나, 풀면 무엇이 깨지나 [코드 확인]

D-58 ①의 측정 근거(STRATEGY.md:89)는 **같은 레벨 중복**이다: SOL 87.2~87.5 숏 3회, XRP 숏 2개 동시 손절 −$68. 회계 필요조건은 아니었다. 확인한 것:

| 불변식 | 지금 누가 지키나 | 캠페인 여럿이면? |
|---|---|---|
| one-way(심볼당 순방향 1개, D-27) | 체결 시점 재고로 판정: `kernel/protection.rs:182-200` `has_opposite_inventory` → `OPPOSITE_INVENTORY_NO_FILL`, 같은 단계 주문 틱에서 취소(`UpstreamCancel::OppositeInventory`) | 캠페인 존재가 아니라 재고 기준이라 **그대로 성립**. 양방향 대기 주문은 이미 공존 가능, 먼저 체결된 쪽이 이기고 반대편은 취소 |
| reduce-only 수량 | `crypto-shadow/src/effect_gate.rs:224-249` `calculate_reduce_limit` — 캠페인별 잔량 + (symbol, side) 합산 | 캠페인 여럿 전제로 이미 작성됨 → **그대로** |
| 증거금 용량 | `approve.rs:189-194` `committed` = 열린(미체결 포함) 캠페인의 claim 합 → `allocate.rs:209-217` 용량 초과 시 `CAPACITY_RANKED_OUT` | 대기 주문도 증거금을 예약하므로 **자동으로 묶임** |
| 합산 청산 실행 가능성(T97·T131) | `approve.rs:37-95` `build_joint_check`: **보유 재고(`inventory > 0`) + 이번 단계 승인분**만 합산, 바깥 E로 `resolve_outermost_emergency` | **구멍**: 다른 미체결 캠페인의 대기 다리는 합산선에 안 들어감. 두 형제가 같은 분에 체결되면 합산 포지션이 승인 때 검사되지 않은 상태가 됨. D-58 ①이 있는 동안은 형제가 없어 드러나지 않았음 → **v64에서 반드시 막는다(S0 인접)** |
| 같은 레벨 중복 | `arbitrate.rs:169-180`: 같은 방향·같은 level_id 살아 있는 캠페인 → 흡수(ABSORB), 반대 방향 열린 포지션 → `OPPOSITE_CAMPAIGN_OPEN`, T1 구간 소유 → `T1_ZONE_OWNED`; D-58 ② `LEVEL_BANNED` | 그대로 유지 → D-58 ①의 측정 사례(같은 레벨 3회)는 여전히 차단 |
| 이월 예산 | `state.rs:427-457` `pending_carry`(상한 64, `trigger/policy.rs:113`) | 미체결 캠페인이 늘면 항목 증가. 64 상한 안에서 오래된 것부터 버림 — 4심볼 × 2방향 × 3 = 24 < 64 |
| kill | D-53: kill은 새 다리만 막고 남은 다리 취소·청산은 허용 | 캠페인 N개도 같은 경로로 전부 취소. **변경 없음** |

#### 1-4. v64 규칙 (D-86 제안)

```
SYMBOL_SIDE 슬롯 (symbol, side)
  inventory_live  = 그 (symbol, side)에 재고 > 0 인 캠페인이 하나라도 있음
  unfilled_live   = 체결 0 · 미종료 캠페인 집합

신규 캠페인 승인 조건(모두 만족):
  ① ¬inventory_live                                   (재고 보유 중 신규 = 지금처럼 SYMBOL_SIDE_OPEN)
  ② |unfilled_live| + 이번 단계 신규 < entry.side_slot.max_unfilled = 3      → 초과: SIDE_UNFILLED_CAP
  ③ Σ R0_plan(unfilled_live ∪ 신규) ≤ entry.side_slot.max_pending_risk_r = 4 × r_fraction × Equity
                                                        → 초과: SIDE_PENDING_RISK_CAP
  ④ 신규 카드의 고정 앵커 구간 [lo, hi](D-60 ① TOUCH 동결 기하)가 형제의 앵커 구간과 겹치지 않음
                                                        → 겹침: SIDE_ZONE_OVERLAP
  ⑤ 합산 청산선: 보유 재고 + 형제 대기 다리 전량 + 이번 단계 승인분을 모두 체결 가정, 바깥 E로 liq_feasible
                                                        → 실패: CAPACITY_LIQ_JOINT (기존 LiqBeforeEmergency 경로)
형제 체결 시(캠페인 A 첫 체결):
  ⑥ 남은 형제 B의 대기 다리를 A 재고를 held로 넣어 합산 청산선 재인증
     통과 → 계속 대기 / 실패 → 그 다리 취소, 사유 SIBLING_LIQ_INFEASIBLE
  ⑦ 형제를 A의 계획 물타기로 바꾸지 않는다(각자 R0_plan, R_filled ≤ R0_plan 계약 보존)
```

설계 판단:

- **① 재고 보유 뒤 신규 차단 유지.** "걸어두기"는 체결 전 대기의 문제다. 체결된 뒤의 추가는 지금 계약대로 그 캠페인의 단계·사다리·PYRAMID로만 한다(D-18). 이렇게 하면 동시 보유 재고는 "A 체결 전에 이미 걸려 있던 형제"에서만 생기고 개수는 최대 3으로 묶인다.
- **② 3개** `# unverified initial`: 4H·1H·15m 세 시나리오 TF에 방향당 한 장씩 동시 대기할 수 있는 최소값. 실무 근거 = 프랍 데스크·스윙 트레이더의 "레벨 사다리" 관행(Dalton *Mind Over Markets* 2판 2013, 가치 영역 경계별 주문 배치), 정민님 "진입을 많이 걸어두면서".
- **③ 4R** `# unverified initial`: 최상 등급(×3) 한 장 + 기본 한 장, 또는 기본 셋 + 여유. 동시 체결 최악 손실을 심볼·방향당 4R로 고정한다. 근거: Elder *Come Into My Trading Room*(2002) 6% 규칙 계열(동시 노출 상한), Van Tharp(2006) 포트폴리오 heat 개념. D-8(heat 정책 플래그 기본 false)은 계좌 전체 heat이고, 이것은 **D-58 ① 1개 제한을 완화하는 대체 상한**이라 D-8과 충돌하지 않는다(현재보다 넓다).
- **④ 구간 겹침 금지**: 띠는 사다리 가격이 아니라 카드의 고정 앵커 구간 [lo, hi]로 정의한다 — 사다리가 없는 진입(D-73 CounterTrend·SECONDARY의 CONFIRMATION 개시, AGAINST 1다리)에도 같은 대상이 있고, 점수(D-60 ①)·arbitrate가 이미 읽는 기하라 단계별 장부가 필요 없다. D-58 ① 측정 사례(같은 가격대 중복 동시 손절)의 일반형. 같은 level_id는 arbitrate가 이미 흡수하지만, 1H 뷰와 4H 뷰가 다른 level_id로 같은 가격대를 가리키는 경우는 지금 아무도 안 막는다.
- **⑤⑥ 합산 청산선**: 1-3의 구멍을 막는다. `build_joint_check`의 `held`에 형제 대기 다리(남은 수량 × 지정가, 그 다리의 E)를 넣고, 체결 경로(`effects/orders.rs` 체결 정산 뒤)에서 형제 재인증. 재인증은 `build_joint_check`가 쓰는 것과 같은 원시 함수(`crypto-campaign/src/feasibility` `evaluate_feasibility`/`liq_feasible`, `resolve_outermost_emergency`)를 A 재고를 held로 넣어 새로 호출한다. `validate_liquidation`(commitment.rs:483-521)은 인증서를 **승인 당시 출처**와 대조하는 함수라 이 용도가 아니다 — 체결 경로에 새 호출 지점이 하나 생긴다(새 계산기는 아님).
- **오래된 대기 주문은 공짜 옵션**(Copeland & Galai 1983, *J. Finance* "Information effects on the bid-ask spread"): 대기 지정가는 시장에 공짜 옵션을 준다. 그래서 TTL·카드 무효·mark E 관통·TRIGGERED 취소(D-53)는 그대로 두고, 형제 수가 늘어도 각자 수명은 늘리지 않는다.

#### 1-5. 지키는 불변식

one-way(재고 기준 판정 불변) · reduce-only(합산 한도 불변) · 중복 가드(intent hash, `spent` 집합 불변) · kill(새 다리만 막음, 취소·청산 허용 불변) · `R_filled ≤ R0_plan`(캠페인별) · SL 후퇴 금지 · 증거금 용량(대기 주문도 claim) · 결정적 배분 순서(D-81 키 그대로, `claimed`를 단일 id → 개수·위험 합 누적으로).

---

### C2. 점수 게이트 — 숏 비대칭

#### 현재 [코드]

- `rust/crypto-scenario/src/score.rs:708-720` `enter = expected_r_e8 >= min_expected_r(0)`; `rust/crypto-runtime/src/kernel/campaign/entry/package.rs:418-433` 거부 시 `SCORE_EXPECTED_R_BELOW`.
- `score.rs:791-805` `compute_logistic_gross`: 기울기 t에서 p = eᵗ/(R_gross + eᵗ), 기대R = p(R_net+1) − 1. 대수 정리하면 **진입 조건 ⇔ t ≥ ln(R_gross / R_net)**. 예: R_net 1.2·R_gross 1.4 → t ≥ 0.154(15.4 hundredths). 중립 카드(t=0)는 비용만큼 항상 음수(D-78).
- `score.rs:631` `support_long = (side == Long && kind == SB)`. 가중치 trend_pullback 10·counter_trend 10·failed_break 0(score.rs:197-245). 숏 RF(저항 거부)에는 대응 특성 없음.
- Range 국면에서 추세 가중 ×0.5(`score/regime.rs:90`), CounterTrend·TURN은 국면 배수 없음(score.rs:695-701).

#### 판단

- **문턱 0은 유지한다.** 무작위 보행에서 T1 먼저 닿을 확률 = 1/(1+R)(도박꾼 파산, Feller 1968 *An Introduction to Probability Theory* Vol.1 XIV장)이고 비용을 빼면 기대R이 음수다. 근거 없는 카드에 비용을 내는 것은 "과감"이 아니라 수수료 기부다(Arm A 역사: 수수료 798 > 실현 +18, session_20261014_full_status_review.md 1-3).
- **숏 비대칭은 근거가 약하다.** 코드 주석(score.rs:174-178)은 Tsinaslanidis "support > resistance"를 든다. 반면 Osler(2000, FRBNY *Economic Policy Review* "Support for Resistance")는 지지·저항 **양쪽** 모두에서 반전 확률이 유의하게 높다고 보고했다. 지지 우위를 반영하되 저항을 0으로 두는 것은 과하다.
- 크립토 장기 상승 드리프트(Liu & Tsyvinski 2021 *RFS* "Risks and Returns of Cryptocurrency")는 롱 우위의 근거가 되지만 그것은 이미 `trend` 특성이 맡는다(이중 계산 방지).

#### v64 (D-87 제안)

- 특성 `resistance_short` = (side == Short ∧ kind == RF) → +1, 가중치 **5**(trend_pullback·counter_trend), failed_break 0(support_long과 대칭). `# unverified initial`(Osler 2000 양방향 + Tsinaslanidis 지지 우위 → 지지 10 : 저항 5).
- 새 `ScorePolicy::V64 = V63 + resistance_short`. D-74 점수 기록에 특성 값 추가(원장 `EntryPayload`).
- Range 추세 ×0.5는 유지: 횡보에서 추세 신호 약화는 Detzel et al. 2021(*Financial Management*)·Kaufman *Trading Systems and Methods* 6판(2019) 효율비 논리와 일치.
- [추정] 효과: 숏 RF 카드 중 t가 문턱 바로 아래(0.05~0.15)에 있던 것이 통과. 숏 카드 통과 +5~15%.

---

### C3. 여지 게이트 — 정렬 다이얼(D-43) 복원

#### 현재 [코드]

- `rust/crypto-scenario/src/cards/policy.rs:394-399` `room_min_r` WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2.
- `rust/crypto-runtime/src/kernel/campaign/entry/trigger.rs:579-581` `thresholds.room_min_r = max(정렬 행, 패키지 min_room_r)` — 패키지 바닥 1.2(MAJOR_*·SHORT_*), IND 1.5. 결과: WITH 0.8과 NEUTRAL 1.0이 전부 1.2로 덮인다 → **D-43 다이얼이 AGAINST 외엔 효과 0**.
- 기준가 = 첫 단계 최악 허용가 `hi + 0.15·A_s`(`crypto-scenario/src/room_gate.rs:5-8, 39-46`, `risk_geometry.rs:319-358`).

#### 판단

- 기준가(최악가)는 **유지한다**: 페그가 실제로 거기까지 가므로 mid로 바꾸면 여지를 과대평가한다. 승자에서 체결되는 것은 다리 1(최악가 쪽)이다.
- 패키지 바닥은 D-60 ②의 의도적 선택이었다(구멍 막기). 그러나 바닥 1.2를 정렬과 무관하게 max로 거는 것은 WITH 카드에 NEUTRAL보다 엄한 문턱을 준다. 추세 방향 눌림은 문헌상 가장 엣지가 큰 축(Moskowitz-Ooi-Pedersen 2012 *JFE* TSMOM, Liu-Tsyvinski 2021 크립토 TSMOM)이라 여지가 작아도 승률로 메운다 — 그리고 그 승률 판정은 C2 점수(기대R ≥ 0)가 이미 한다. **두 게이트가 같은 것(여지)을 두 번 거른다.**

#### v64 (D-88 제안, D-60 ② 개정)

```
room_min_r(card) = package.min_room_r × align_ratio[alignment]
align_ratio = WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2      (= D-43 행 ÷ NEUTRAL 행)
→ MAJOR/SHORT: WITH 0.96 · NEUTRAL 1.2 · AGAINST 1.44 ;  IND(WITH 전용): 1.2
```

- 같은 문턱을 intent·단계 재게이트(D-60 ②, `sizing_room_floor`) 양쪽에 쓴다(한 곳에서 계산).
- 정책 플래그 `scenario.room_floor_mode = AlignmentScaled`(v63 arm = `MaxOfRowAndFloor`). env 토글이 아니라 엔진 버전 상수(AGENTS §4 "두 번째 코드 경로 금지" — 엔진 id로 갈림).
- 비용 게이트(`cost_multiple` 3.0)는 그대로.
- [추정] v59 ROOM_FAIL 8·COST_FAIL 1로는 크기를 못 잰다. WITH 카드 중 net room 0.96~1.2 구간이 통과 → WITH 카드 +10~25%. 단 이 구간은 C2 점수 문턱(t ≥ ln(R_gross/R_net))이 더 엄해지므로 순효과는 더 작을 수 있다.

---

### C4. M15 레인 TTL 3시간

#### 현재 [코드]

- `strategies/packages/SHORT_REJECTION/1.0.3/bundle.toml:44-47`, `SHORT_ACCEPTANCE/1.0.3/bundle.toml:46-48`, `1.0.2:44-46`: `max_ttl_bars = 12`, 주석 "12 1H bars = half the common 1H card TTL". `scenario_tfs = ["M15","H1"]`.
- `rust/crypto-scenario/src/book/create.rs:403` `ttl_bars = ttl_bars.min(binding.limits.max_ttl_bars)` — TF 구분 없이 같은 봉 수. `bundle/source.rs:35` 필드가 `u32` 하나.
- 공통 M15 TTL = 24봉(`cards/policy.rs:63` `M15_TTL_BARS`, D-50).
- 결과: SHORT_* M15 카드 TTL = min(24, 12) = **12봉 = 3시간**. 작성자 의도(반나절)와 다르다. IND_PULLBACK 1.0.1(`max_ttl_bars=12`, M15·H1·H4)도 같은 문제(M15 3h, H4 48h).

#### v64 (D-89 제안)

- 번들 스키마에 `scenario.limits.max_ttl_hours`(선택 필드)를 추가하고 `create.rs`에서 `min(ttl_bars, floor(max_ttl_hours × 60 / tf_minutes))`. `max_ttl_bars`는 v1 호환으로 남기되 새 버전 번들은 `max_ttl_hours`만 쓴다(스키마 검증: 둘 중 하나).
- SHORT_REJECTION·SHORT_ACCEPTANCE: `max_ttl_hours = 12` → M15 min(24, 48) = 24봉(6h, D-50 공통), 1H 12봉(지금과 동일).
- IND_PULLBACK 1.0.1: 주석이 "12 sTF bars as SHORT_*; a pullback to a moving line is stale after that"(bundle.toml:45)로 **봉 기준 의도가 명시**돼 있어 결함이 아니다. `max_ttl_bars = 12` 그대로(M15 3h·1H 12h·H4 48h). 다만 "as SHORT_*"가 SHORT_*의 반나절 의도를 따라 하려던 것인지는 애매해 §5 Q4에 올린다.
- 대안(스키마 무변경): SHORT_*를 M15 전용·H1 전용 번들로 쪼갬. 패키지 수 2배·레지스트리 우선순위 복잡 → 비권장.
- [추정] M15 카드 대기 시간 2배(3h→6h). 15m 구간 재방문 확률은 시간에 대해 오목 증가하므로 M15 체결 +30~60%.

---

### C5. 단계 재게이트

#### 현재 [코드]

- SCOUT 다리1 시간 상자 `scout_time_box_5m_bars = 3`(15분, `trigger/policy.rs:107`); 만료 몫은 CONFIRMATION에 1회 이월(D-77 ⓐ).
- CONFIRMATION = 게시 시점 최우선 호가, 매분 재페그, 지정가마다 여지 재게이트(D-57 ②③) → 빠른 움직임에서 `STAGE_SKIPPED`.

#### 판단 — 유지

- 터치 가격에서 여지가 모자라면 그 가격은 이미 T1 쪽으로 달려간 추격 가격이다. 그 자리에서의 진입은 여지 게이트 정의상 손익비가 문턱 미만이다. 이것을 푸는 것은 "과감"이 아니라 문턱 무시다.
- 다리1 15분은 다리1이 페그(최우선 호가 추종) 주문이라 오래 두면 추격 주문이 된다. 깊은 다리는 이미 TTL까지 대기(D-77 ⓑ).
- 다만 C3 개정 문턱이 재게이트에도 적용되므로 WITH 카드의 `STAGE_SKIPPED`는 자동으로 줄어든다.

---

### C6. 4H 비-MAJOR 구간 — 패키지 없음

- 현재: MAJOR_* = `scenario_tfs ["H1","H4"]` + `grade = "MAJOR"`, SHORT_* = `["M15","H1"]`, IND = WITH·지표 구간. → **4H MINOR 구조 구간은 어떤 패키지도 받지 않음**(PACKAGE_INELIGIBLE). v59 287건은 SHORT_* 이전 측정이라 v63 크기는 모른다.
- v64 제안: 먼저 v63 11일 재생에서 `PACKAGE_INELIGIBLE`을 (TF, 등급)으로 쪼개 센다. 4H MINOR가 일 2건 이상이면 SHORT_REJECTION 1.0.4의 `scenario_tfs`에 H4 추가(TTL 12h → H4 3봉; 4H 단기 구간이 반나절 안에 반응 없으면 무효). 측정 전 결정은 하지 않는다(§5 Q5).

---

## §2. 수익 쪽 — 걸린 자리를 크게

### 2-0. 크기 사슬 현재값 [코드·측정]

```
R0_plan = 1% × Equity × m_align{1.0, 0.7, 0.5} × m_rank 1.0 × m_score{0.5, 1.0, 2.0, 3.0}
SCOUT 40% → 사다리 30/30/40 → 다리1 = R0의 12%   (cards/policy.rs:150-155, reservation/mod.rs:86-89)
측정: 첫 체결 위험 ÷ R0_plan 중앙값 0.28 (v60 재생, STRATEGY.md:108 D-77)
러너 WITH 0.6 · NEUTRAL 0.4 · AGAINST 0              (cards/policy.rs:431-435)
PYRAMID 층 위험 ≤ 0.5 × R_filled × 0.5^(n−1), 최대 2 (reservation/mod.rs:90-98, pyramid/sizing.rs:154-167)
```

v60 승리 축 T1_REJECT_RUNNER 6/6 +$135(≈ +$22.5/건 = 자산 0.22%)는 **방향은 맞았는데 실린 게 적었다**는 뜻이다. D-57 근거 사례(ETH 숏 4.9% 움직임에 R0의 약 10%만 적재, +0.45R)와 같은 병목.

### H1. 사다리 앞쪽 비중 (D-90 제안, D-53 개정)

- 현재 30/30/40(실전 관행 1:2:2, stockbot STR-32 인용).
- **문제: 지정가 역선택.** 깊은 지정가가 체결되는 것은 가격이 무효화선 쪽으로 깊이 들어올 때이고, 그 조건부로 손실 확률이 높다. 승자는 다리1만 체결되고 떠난다(측정 0.28이 그 결과). 근거: Linnainmaa(2010) *J. Finance* "Do Limit Orders Alter Inferences about Investor Performance and Behavior?" — 지정가 체결은 불리한 정보에 조건부; Harris *Trading and Exchanges*(2003) 14장 지정가 주문자의 역선택 비용.
- v64: **50/25/25** `# unverified initial`. 다리1 = 40% × 50% = R0의 **20%**(12% → 20%, ×1.67).
- 불변식: 다리마다 `q_i = floor_step(R0_plan × s_SCOUT × w_i / u(P_i))` 그대로 → 몇 다리가 체결되든 E에서의 총손실 ≤ R0_plan × s_SCOUT. **최대 손실은 그대로, 승자 적재만 커진다.** AGAINST 1다리 유지(D-53).
- [추정] 승자(다리1만 체결)의 실린 위험 ×1.67, 패자(3다리 전부 체결)의 E 손실 불변.

### H2. PYRAMID 기준을 R0_plan으로 (D-91 제안)

- 현재 층 위험 ≤ 0.5 × **R_filled** × 0.5^(n−1). R_filled 중앙값이 0.28·R0라 첫 층 상한이 0.14·R0 → 불타기가 사실상 무의미.
- v64: 층 위험 ≤ 0.5 × **R0_plan** × 0.5^(n−1), 최대 2(불변), 그리고 기존 `campaign_loss_after ≤ R0_plan`(pyramid/sizing.rs:167) 불변. 즉 **추가 뒤 래칫된 손절에서의 캠페인 총손실은 여전히 R0_plan 이하** — 이미 낸 이익 쪽으로 손절이 올라간 만큼만 더 실을 수 있다.
- 근거: Faith *Way of the Turtle*(2007) — ½N 진행마다 같은 크기 유닛 추가(최대 4); Livermore/Lefèvre *Reminiscences*(1923) "이익 나는 포지션에만 더한다"; Clenow *Following the Trend*(2013) — 추세 수익은 소수 이상치에서 나온다. 우리는 Turtle보다 보수적(감쇠 0.5, 최대 2).
- 지키는 것: L*·합산 청산선은 PYRAMID 때 합산 포지션으로 다시 구함(T131), 증거금 용량, kill(새 층 차단), D-38 상위 TF 반대 → PYRAMID 금지, AGAINST PYRAMID 0(T90).

### H3. 러너 몫 WITH 0.6 → 0.75 (D-92 제안)

- 근거: 크립토 시계열 모멘텀(Liu & Tsyvinski 2021; Moskowitz et al. 2012), 처분효과(Shefrin & Statman 1985 *J. Finance*; Odean 1998 — 이익 종목을 너무 일찍 판다). WITH(추세 방향)에서만 올린다.
- T1 전술 몫 자체는 **근거 있는 익절**이다: Osler(2003) *J. Finance* "Currency Orders and Exchange Rate Dynamics" — 익절 주문이 S/R·라운드 넘버에 몰려 다음 구간에서 반전이 잦다. 그래서 0으로 만들지 않고 25%는 남긴다.
- NEUTRAL 0.4·AGAINST 0 유지(NEUTRAL이 v60 손실 축이라 러너를 늘릴 근거가 없음). `# unverified initial`.

### H4. T1 근접 거부 조기 익절 — WITH만 끔 (D-92 제안)

- 현재 `crypto-campaign/src/manage/policy.rs:103-110` near_reject: 1.5·A 안에서 CLV ≤ 0.3이면 전술 몫(AGAINST는 전량, `manage/cells.rs:96-100`)을 T1 전에 post-only 청산.
- 측정: 없음(이 사유별 실현 R 집계가 v60 문서에 없다). 근거 없는 조기 익절 → PRINCIPLES §2-1에 따라 기본값에서 뺀다. 단 AGAINST(러너 0, 첫 반대 레벨 목표)와 NEUTRAL은 반응형 거래라 T1 근처 거부봉에서 지키는 것이 Osler(2003) 논리와 맞아 유지.
- v64: `near_reject.enabled_by_alignment = {WITH: false, NEUTRAL: true, AGAINST: true}`.

### H5. 유지하는 감액과 이유

| 항목 | 위치 | 유지 근거 |
|---|---|---|
| BREAK_FAIL 러너 실현 WITH 50%·NEUTRAL 100% | manage/policy.rs:111-114 | 구조 사건(돌파 실패)은 논지 훼손 신호 — 시간·임의 익절이 아님 |
| 러너 규칙 C(D-25) | STRATEGY.md:56 | 평단 + 비용 위 확정 HL 기준 — 구조 기반 트레일 |
| D-38 상위 TF 반대 → 러너 0 | STRATEGY.md:69 | 상위 TF 반대 구조 CONFIRMED(사건 기반) |
| AGAINST 1다리·PROMOTE 불가 | cards/policy.rs:165-169 | 정민님 P2 "역추세는 지켜보다가"(D-73) |
| m_score 하 ×0.5(D-63) | score.rs:189 | 등급 자체가 사전값 근거(기대R < 0.10). 상·최상 ×2·×3과 짝 — 이게 "골라서 크게"의 핵심 레버 |
| Range 추세 ×0.5 | score/regime.rs:90 | C2 참조 |

### H6. m_align NEUTRAL 0.7 — 정민님 결정 (D-77 ⓓ 보류 중)

- PRINCIPLES §2-1만 보면 1.0으로 올려야 한다. 그러나 **유일한 측정이 반대 방향이다**: v60 손실 축 NEUTRAL 38건 −$195(session_20261014_full_status_review.md:57). 0.7 → 1.0이면 v60에서 손실이 약 −$195 × (1/0.7 − 1) ≈ −$84 더 커졌다 [추정, 선형 가정].
- v61~v63이 NEUTRAL을 이미 고쳤을 수 있다(V63 중립 기울기 음수 → 근거 없는 NEUTRAL 카드 거부, D-73 역추세 확인 진입). 확인된 수치는 없다.
- 권고: **(b) NEUTRAL이면서 점수 등급 ≥ 중(기대R ≥ 0.10)일 때만 m_align 1.0**, 하 등급 NEUTRAL은 0.7 유지. **이것은 값이 아니라 공식 변경이다**: RISK-00 1의 `m_align{정렬}`이 `m_align{정렬, 점수 등급}`이 되어 "배수는 이 셋이다" 문장을 개정한다. 이유: 점수가 근거를 준 카드에서는 감액이 겹감액이 되고, 근거 없는 카드에서는 측정된 손실 축을 키우지 않는다. → §5 Q1.

### 2-7. 위험 한도는 그대로

`risk.r_fraction` 1% · `risk.max_leverage` 10 · L* = 청산가가 E_rt 바깥에 남는 최고 레버리지(L* < 1 → `LIQ_BEFORE_EMERGENCY`) · ISOLATED · 증거금 용량(Σclaim ≤ Equity_snapshot) · kill(KILL_ENTRIES/FLATTEN) · reduce-only · SL 후퇴 금지 · 거래소 step·minNotional floor(올림 없음). v64는 이 중 어느 것도 바꾸지 않는다. 바뀌는 것은 **같은 한도 안에서 어디에 싣느냐**(앞 다리·불타기·러너)와 **동시에 몇 장 걸어두느냐**다.

### 2-8. 계좌 전체 최악 동시 손실 [추정, 정민님 인지 사항]

- v63: (symbol, side) 슬롯 8개 × 캠페인 1 × 최대 3R(최상 등급) = 이론 최악 24R, 실제로는 one-way라 심볼당 한 방향 → 4 × 3R = 12R.
- v64: 심볼당 한 방향 × 방향당 대기 위험 상한 4R = **최악 16R 동시 노출**(4심볼 전부 같은 방향 전부 체결 후 전부 E). 5심볼은 BTC 상관 1그룹(STRATEGY RISK-00 2). D-8로 계좌 heat 상한은 꺼져 있다. 최후 방어선은 kill과 증거금 용량이다. 계좌 heat를 다시 켤지는 §5 Q2.

---

## §3. 기대 효과와 검증

### 3-1. 진입/일 [추정 — 측정 없음을 명시]

| 단계 | 값 | 성격 |
|---|---|---|
| v60 11일 재생 | 캠페인 69 ÷ 11일 ≈ **6.3/일**(5심볼, D-58 이전) | [측정] |
| v63 | **미측정**. D-84(BNB 제외, ×≈0.8)·D-58·D-60·D-73·V63 점수는 줄이고, D-47 TouchedView·SHORT_* 패키지·D-82는 늘림 | 모름 |
| C1 슬롯 | v63 대비 ×1.2~1.6. 상한 논리: 승인 슬롯이 8 → 최대 24 미체결 | [추정] |
| C4 M15 TTL | M15 레인 ×1.3~1.6, 전체 ×1.05~1.15 | [추정] |
| C3 WITH 여지 | ×1.05~1.15 | [추정] |
| C2 숏 점수 | ×1.03~1.08 | [추정] |
| 합 | v63 대비 **≈1.5~2.5배** | [추정] |

v63이 v60 수준(≈5/일, BNB 제외 환산)이라 가정하면 v64는 ≈7~12/일. **D-67 하한 15에는 못 미칠 가능성이 높다.** 남는 원인은 공급(카드 생성·패키지 적격 C6)일 가능성이 크고, 그것은 v63 재생 whynot 분해로 확인한 뒤 다룬다. 진입을 15로 맞추려고 점수 문턱(0)을 내리는 것은 권하지 않는다(C2: 비용 기부).

### 3-2. 거래당 R [추정]

- 승자: 다리1 몫 ×1.67(H1) · 불타기 첫 층 상한 0.14R0 → 0.5R0(H2, 이익 쪽 손절 래칫 조건부) · WITH 러너 +25%p(H3) · WITH 조기 익절 제거(H4). 승자 실현 R 대략 **×1.6~2.5**.
- 패자: E 손실은 다리 비중 규칙상 R0×s_SCOUT 이하로 불변. 다만 다리1이 커져서 "다리1만 체결 후 손절" 패자의 손실도 ×1.67. v60 패자 중 다리1만 체결 비중을 모르므로 패자 평균 R은 **×1.0~1.67**.
- 순효과의 부호는 승률·승자 체결 구조에 달렸고 **재생 없이 단정할 수 없다**. 역선택 가설(H1)이 맞으면 승자 쪽 증가가 크다.

### 3-3. 검증 계획 (모두 정민님 승인 후 실행 — AGENTS §7 재생 실행은 승인 필요)

| 순서 | 무엇 | 창 | 비교 | 합격 판단(사전 등록) |
|---|---|---|---|---|
| V0 | v63 11일 기능 재생의 whynot 분해(오늘 빌드 산출물로) | BURNED 2026-08-20~31 | — | `SYMBOL_SIDE_OPEN`·슬롯 점유시간·`PACKAGE_INELIGIBLE`(TF×등급)·`SCORE_EXPECTED_R_BELOW`(방향별) 수치 확보. **v64 착수 전 기준선** |
| V1 | v64 11일 기능 재생 | 같은 창 | v63 vs v64 | 기능: 새 사유 코드 발화(`SIDE_UNFILLED_CAP`·`SIDE_ZONE_OVERLAP`·`SIBLING_LIQ_INFEASIBLE`), 합산 청산선 위반 0, one-way 위반 0, `R_filled ≤ R0_plan` 위반 0. 11일 손익은 근거로 쓰지 않음(D-68) |
| V2 | 3.1년 재생 | 2022-08-01~2025-03-27 + 2026-05-15~ (D-68). **2025-03-27~10-01 사용 금지(D-34)** | v63 vs v64 같은 창·같은 비용 | 진입/일, 승자·패자 평균 R, R_filled/R0 분포, PF, 최대 낙폭, 정렬·등급별 실현 R, H6 (a)/(b) 분기 |
| V3 | 섀도우 | 상주 | — | §7-1 등급별 50건 뒤 부호 검증, D-67 일일 보고 |

- V2는 성과 판정의 1차 과거 근거다. 성과 수치는 V2 이전에 보고하지 않는다.
- V2에서 v64가 v63보다 PF·순익이 나쁘면, H1~H4를 개별 arm으로 떼어 어느 것이 원인인지 본다(엔진 상수 arm, env 토글 아님).

---

## §4. 구현 계획

v63 빌드·번들 단계(오늘 23:01)가 끝나고 레지스트리가 1.0.16/1.0.3을 가리킨 뒤 착수한다. 모든 변경은 엔진 id `crypto-runtime.kernel.v64` 아래 묶고 새 genesis를 쓴다(D-56 선례: 정책 바이트·체크포인트 호환 안 함).

| WU | 내용 | 파일 | 테스트(가드마다 실제 분포 도달 테스트 1개) |
|---|---|---|---|
| WU0 | V0 기준선 측정(코드 변경 없음) | — | — |
| WU1 | 슬롯 재정의 D-86 | `crypto-scenario/src/trigger/policy.rs`(`SideSlotPolicy {max_unfilled: 3, max_pending_risk_r: 4.0, zone_disjoint: true}`, `one_campaign_per_side` 대체) · `crypto-runtime/src/kernel/level_ban.rs:236-255`(술어: 재고 보유 / 미체결 개수·위험 합·띠 겹침) · `kernel/campaign/entry/approve.rs:120-123,216-226`(`claimed` → (symbol, side)별 개수·R0 합·띠 목록) · `approve.rs:37-95`(`held`에 형제 대기 다리 추가) · `kernel/campaign/effects/orders.rs`(체결 정산 뒤 형제 재인증, `SIBLING_LIQ_INFEASIBLE` 취소) · `crypto-campaign/src/feasibility`(기존 `evaluate_feasibility` 재호출, 신규 계산기 없음) · `crypto-runtime/src/funnel.rs`(새 사유 코드 퍼널 축) | `tests/kernel_v64_slot.rs`(기존 `kernel_v61_slot.rs` 확장): ① 같은 방향 비겹침 2장 동시 대기 승인 ② 4번째 `SIDE_UNFILLED_CAP` ③ 최상 등급 2장 → `SIDE_PENDING_RISK_CAP` ④ 띠 겹침 `SIDE_ZONE_OVERLAP` ⑤ 재고 보유 중 신규 `SYMBOL_SIDE_OPEN`(불변) ⑥ 두 형제 같은 분 체결 → 합산 청산선 재인증 실패 다리 취소 ⑦ 반대 방향 대기 공존 → 먼저 체결된 쪽만 남음(`OPPOSITE_INVENTORY_NO_FILL`) ⑧ kill 시 형제 전부 취소 ⑨ 재생·재개 결정성(같은 입력 같은 취소 순서, T73). **도달 테스트**: v60 11일 카드 fixture(표본)에서 ②③④⑥이 각각 1회 이상 발화 |
| WU2 | 여지 다이얼 D-88 | `crypto-scenario/src/cards/policy.rs`(`room_floor_mode`) · `kernel/campaign/entry/trigger.rs:565-582`(정렬 비율 × 바닥, 한 함수) · 단계 사이징 재게이트 호출부 | `crypto-scenario/tests/room_gate.rs`: WITH net 1.0 통과·NEUTRAL 1.0 실패·AGAINST 1.4 실패; intent와 단계 재게이트가 같은 문턱(D-60 ② 계약). **도달**: 실제 v60 카드 분포에서 WITH 0.96~1.2 구간 통과 1건 이상 |
| WU3 | 점수 D-87 | `crypto-scenario/src/score.rs`(특성·`V64`) · 원장 `EntryPayload` 특성 기록 · readmodel 스키마(`whynot`/`cardbook` 특성 열이 있으면) | `crypto-scenario/tests/score.rs`: 숏 RF + resistance_short가 문턱을 넘는 사례, 롱 SB 불변, failed_break 가중 0. **도달**: v60 숏 RF 카드 표본 중 V63 거부·V64 통과 1건 이상 |
| WU4 | TTL 시간 단위 D-89 | `strategies/schema/strategy_bundle.v1.json`·`strategy_bundle_ir.v1.json`(`max_ttl_hours`, 스키마 minor) · `crypto-scenario/src/bundle/source.rs:35`·`validate.rs:247-248` · `book/create.rs:403` | 번들 검증: 둘 다/둘 다 없음 거부; M15·H1·H4 각각 봉 환산; 기존 1.0.16·1.0.3 번들 해시 불변(회귀) |
| WU5 | 크기 D-90·D-91 | `crypto-scenario/src/cards/policy.rs:150-155`(`ScoutLadder::V64 = 50/25/25`) · `crypto-campaign/src/reservation/mod.rs:90-98`·`pyramid/sizing.rs`(기준 R0_plan) | 사다리: 3다리 전부 체결 시 E 손실 ≤ R0×s_SCOUT(불변식), 다리1 = 20%; PYRAMID: 층 상한 0.5·R0, `campaign_loss_after ≤ R0_plan` 위반 시 거부, L* 합산 재계산(T131). **도달**: R_filled 0.28·R0 캠페인에서 v63은 층 0.14R0, v64는 0.5R0 상한이 실제로 걸리는 사례 |
| WU6 | 관리 D-92 | `crypto-scenario/src/cards/policy.rs:431-435`(러너 WITH 0.75) · `crypto-campaign/src/manage/policy.rs:103-110`·`manage/cells.rs:84-108`(정렬별 near_reject) | 관리 매트릭스: WITH near_reject → HOLD, NEUTRAL·AGAINST 기존 동작; 러너 수량 floor_step(재고 × 0.75) |
| WU7 | 번들 버전 | `strategies/packages/SHORT_REJECTION/1.0.4` · `SHORT_ACCEPTANCE/1.0.4`(TTL 시간 단위) · `IND_PULLBACK`은 Q4가 (b)일 때만 1.0.2 · MAJOR_*는 번들 내용 변경이 없어 1.0.16 유지(번들에 엔진 호환 범위 선언이 있으면 그때만 1.0.17) · `config/v3/strategy_registry.major_draft.v1.toml`(resident.toml:14가 읽는 파일) 키 갱신 | 레지스트리 로드·핀 해시·`max_package_versions` 256 이내; 이전 버전 디렉터리 무수정(append-only) |
| WU8 | 문서 | STRATEGY.md D-86~D-92 행·§0-3 이력·RISK-00 1·2·SC-CORE 충돌 해소 표·§12 PARAM-00 · ARCHITECTURE(소유 경계 변화 없음 확인) · 세션 결과 문서 | — |
| WU9 | 검증 | V1 → V2 (승인 후) · `cargo test -p crypto-scenario -p crypto-campaign -p crypto-runtime` 영향 범위 · clippy · `safety_invariant_check.py` | 공유 호스트: `CARGO_BUILD_JOBS=2`, 빌드·시험 순차, 봇 가동 중 무거운 테스트 금지 |

순서: WU0 → (WU1 ∥ WU3 ∥ WU4 — 파일 겹침 없음) → WU2 → WU5 → WU6 → WU7 → WU8 → WU9. WU1이 가장 크고(커널 상태·체결 경로) 오판 비용이 높아 최상위 모델이 맡고 safety-auditor 검수 1회.

### 위험

| 위험 | 대응 |
|---|---|
| 형제 동시 체결 시 합산 청산선 미검사(1-3 구멍) | WU1 ⑤⑥ + 테스트 ⑥. 이게 빠지면 v64는 배포 불가 |
| 대기 주문 증가 → 증거금 예약이 신호 좋은 카드를 밀어냄 | D-81 배분 키(기대R 우선)가 이미 있음. V2에서 `CAPACITY_RANKED_OUT` 수 추적 |
| 다리1 확대가 패자 손실도 키움 | §3-2. V2에서 다리1만 체결 패자 비중 측정, 나쁘면 H1만 arm 분리 |
| 계좌 최악 동시 노출 12R → 16R | §2-8·§5 Q2. kill·증거금 용량 불변 |
| v63 미측정 상태에서 v64 설계 | WU0을 선행 조건으로 둠. V0 결과가 C1 가설(슬롯이 병목)을 반박하면 WU1 범위 재검토 |
| 결정성(재생·재개) | 형제 재인증·취소 순서를 campaign_id 순으로 고정, 체크포인트에 새 상태 없음(정책은 config) |

---

## §5. 정민님 결정 필요 (정민님 수준만)

| # | 질문 | 선택지 | 권고 |
|---|---|---|---|
| Q1 | NEUTRAL 크기 0.7 해제(D-77 ⓓ) | (a) 지금 1.0 (b) NEUTRAL·등급 중 이상만 1.0 (c) 50건 검증까지 0.7 | **(b)** (RISK-00 1 공식 개정: m_align이 등급에 따라 달라짐). 유일한 측정(v60 NEUTRAL −$195)이 반대 방향이라, 점수가 근거를 준 카드에서만 감액을 걷는다. V2에서 (a)/(b) 분기를 같이 잰다 |
| Q2 | 계좌 전체 동시 위험 상한 | (a) D-8대로 없음(kill·증거금만) (b) 계좌 heat 16R 상한 신설 | **(a)**. 방향당 4R 상한(D-86 ③)이 실질 상한을 이미 만들고, D-8 결정을 뒤집을 측정이 없다. V2 최대 낙폭을 보고 재판단 |
| Q3 | 방향당 동시 대기 개수 | 2 / **3** / 5 | **3**(시나리오 TF 셋 × 방향당 한 장). V2에서 `SIDE_UNFILLED_CAP` 발화율이 높으면 5 검토 |
| Q4 | IND_PULLBACK TTL 의도 | (a) "12 sTF봉" 유지(M15 3h·1H 12h·H4 48h) (b) "반나절 12h"(M15 24봉·1H 12봉·H4 3봉) | **(a)** — 주석이 봉 기준을 명시. 이동평균 눌림은 sTF 봉 수로 낡는다(같은 선이 봉마다 움직임). SHORT_*는 주석이 "반나절"이라 12h |
| Q5 | 4H MINOR 구간 패키지 | V0 측정 뒤 결정 | 측정 전 보류 |
| Q6 | 실행 승인 | V0(v63 재생 whynot) → 구현 → V1 → V2 | V0을 먼저 승인해 주시면 v64 범위를 수치로 확정해서 다시 보고 |

---

## §6. STRATEGY D-행 초안 (WU8에서 STRATEGY.md에 반영, 지금은 미반영)

- **D-86 | 같은 방향 다중 대기(D-58 ① 개정)** | (symbol, side)에 재고가 있으면 새 캠페인 증가 단계 승인 0(`SYMBOL_SIDE_OPEN`, 불변). 재고가 없으면 체결 0인 캠페인을 방향당 `entry.side_slot.max_unfilled` 3개까지 동시에 대기시킨다(`SIDE_UNFILLED_CAP`). 미체결 캠페인 R0_plan 합 ≤ 4 × r_fraction × Equity(`SIDE_PENDING_RISK_CAP`). 카드 고정 앵커 구간 [lo, hi]가 형제와 겹치면 거부(`SIDE_ZONE_OVERLAP`). 합산 청산선은 보유 재고 + 형제 대기 다리 전량 + 이번 승인분을 체결 가정해 바깥 E로 검사하고, 형제 첫 체결 때 나머지 형제를 재인증해 실패 다리는 취소한다(`SIBLING_LIQ_INFEASIBLE`). 형제는 서로의 물타기가 아니다(캠페인별 `R_filled ≤ R0_plan`). D-58 ② 금지·arbitrate 같은 레벨 흡수·one-way(재고 기준)·kill 취소 경로 불변. 근거: 슬롯 잠금이 하루 승인 상한을 구조적으로 8 × (24h ÷ 점유시간)으로 묶음(D-67 충돌), D-58 ① 측정 사례는 같은 레벨 중복이라 D-58 ②·arbitrate·띠 겹침 금지가 대신 막음. `# unverified initial` 3 · 4R | SC-CORE 충돌 해소 · RISK-00 2 · D-58 · D-67
- **D-87 | 저항 거부 숏 사전값** | 점수 특성 `resistance_short`(숏 RF +1), 가중치 trend_pullback·counter_trend 5, failed_break 0. 근거: Osler 2000 지지·저항 양쪽 반전, 지지 우위(Tsinaslanidis)는 10:5로 유지. `# unverified initial` | 진입 점수 층 · D-54 · D-74
- **D-88 | 여지 문턱 = 패키지 바닥 × 정렬 비율(D-60 ② 개정)** | `room_min_r = package.min_room_r × {WITH 0.8, NEUTRAL 1.0, AGAINST 1.2}`, intent와 단계 재게이트 같은 문턱. 기준가(첫 단계 최악가) 불변. 근거: max 적용이 D-43 다이얼을 무력화, 승률 판정은 점수 게이트가 이미 맡음 | EXEC-00 · D-43 · D-60
- **D-89 | 번들 TTL 시간 단위** | `scenario.limits.max_ttl_hours`, 카드 TTL = min(공통 TTL, floor(h × 60 / TF분)). SHORT_* 12h(M15 24봉·1H 12봉), IND 봉 기준 의도 유지. 근거: `max_ttl_bars` 12가 M15에 3h로 적용된 결함 | D-50 · 패키지 limits
- **D-90 | SCOUT 사다리 50/25/25(D-53 개정)** | 다리1 = R0의 20%. 다리별 E 손실 고정 규칙·AGAINST 1다리 불변. 근거: 지정가 역선택(Linnainmaa 2010, Harris 2003), 측정 첫 체결/R0 0.28. `# unverified initial` | RISK-00 1 · D-53 · D-77
- **D-91 | PYRAMID 층 상한 기준 = R0_plan** | 층 위험 ≤ 0.5 × R0_plan × 0.5^(n−1), 최대 2, 래칫 손절에서 캠페인 손실 ≤ R0_plan 불변, 합산 L* 재계산(T131). 근거: R_filled 기준이면 첫 층 ≈ 0.14·R0로 불타기 무력, Turtle(Faith 2007)·Clenow 2013. `# unverified initial` | MGMT-03 · RISK-00 4
- **D-92 | WITH 러너 0.75 · WITH 근접 거부 익절 끔** | runner_fraction WITH 0.6 → 0.75, near_reject는 NEUTRAL·AGAINST만. 근거: TSMOM(Moskowitz 2012, Liu-Tsyvinski 2021), 처분효과(Shefrin-Statman 1985), 근접 거부 익절은 측정 없음(PRINCIPLES §2-1). `# unverified initial` | MGMT-02 · MGMT-04 · D-43 표
- **D-93 | 엔진 v64 묶음** | D-86~D-92를 `crypto-runtime.kernel.v64`로 함께 발효, 새 genesis. 번들 SHORT_* 1.0.4(IND 1.0.2는 Q4 (b)일 때만) | D-56 선례

---

## §7. 이번 작업 범위 기록

- 변경 파일: 이 문서 1개(`pipeline/results/session_20261020_v64_entry_profit_design.md`). 코드·STRATEGY·번들·config·C:/pt 무수정, cargo 미실행.
- 실행한 검증: 없음(읽기 전용 코드 대조만). 위 [코드] 표기 줄 번호는 2026-10-20 본 트리(v63 미커밋 상태) 기준이며 v63 커밋 뒤 이동할 수 있다.
- 남은 문제: v63 수치 0개(V0 필요), C1 효과 미측정, H1 역선택 가설 미측정, NEUTRAL 손실 축과 감액 해제의 충돌(Q1).
