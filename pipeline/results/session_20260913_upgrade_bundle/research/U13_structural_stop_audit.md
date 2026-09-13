# U13 — 구조 스탑 + 추격 금지: 사후 측정 → 단일 관문 → 회고 재판정

> 발단: 대표님 2026-09-14 02:2x — *"지금 계속 봇이 개병신같은 자리에서 들어가서 손절나잖아 그게
> 최우선 해결해야할 문제야. 백테스팅이 아니라 거기서 니들이 자체적으로 사고해서 매매 전략 떠올려서
> 계산해서 보완을 하라고"*
>
> 문제 클래스(§3-K) = **"모든 무기가 스탑을 변동성 단위(k×ATR)나 패턴 국소 극값에 두고, 시장이
> 논지를 반증하는 자리(= 진입을 받치는 구조)를 묻지 않으며, 임펄스 끝에서 들어간다."**
> 작업 트리 = `.claude/worktrees/agent-U13`(base `ff2dc023`, 커밋 없음) · 패치 = `C:/pt/U13.patch`
>
> **모든 숫자는 1 차 출처 쿼리 결과다.** 표본 80 이고 in-sample 이므로 방향 판단용이지 통계 단정이
> 아니다(§3-N). 특히 §3 에 **관문에 불리한 결과**가 있고 그것을 먼저 적는다.

---

## 0. 표본과 자 (재현 가능한 정의)

| 항목 | 값 · 출처 |
|---|---|
| 표본 | 청산 완료 shadow 포지션 **80 건**(진입 2026-09-06 이후) — `runtime.sqlite3` `shadow_account_fills`(entry/close 쌍) ⋈ `execution_order_facts`(symbol·strategy·style·armed stop) |
| 결과 | `net_pnl` · `net_r` (같은 테이블) · 복기 = `learning.sqlite3` `exit_reviews`(112 행 중 이 80 건) · MFE = `position_excursions` |
| 봉 | `candle_history.sqlite3` `candle_history_v1`, `tf='15m'` — 표본 6 무기가 **전부 M15 트리거**다(코드 사실: 각 `weapons/*/blueprint.py` 의 `trigger_timeframe` / `_SUPPORTED_TIMEFRAMES`) |
| ATR | `observe/indicators.wilder_atr`, period 14 (`horizons.PER_BAR_CONVENTIONS["atr"]`) — **라이브 함수를 그대로 import** 해서 계산(재구현 0) |
| 스윙 | `observe/indicators.confirmed_swing_lows/highs`, k = `horizons.PIVOT_K[M15]` = 3, 창 = `levels/book.LEVEL_BOOK_STRUCTURAL_WINDOW_BARS[M15]` = 100 봉 |
| 라이브 접근 | 전부 `?mode=ro` URI 읽기 전용. 복제 0. |

**이 회고가 못 잰 것(정직 표기)**: 그 기간의 `observation_snapshots.levels_json` 은
`{price, kind, role, strength, timeframe}` 만 싣는다 — **밴드 끝(lo/hi)이 없고 U12 의 근거리
(`near_levels`) 계보도 없다**(라이브 봇에 U12 미배포). 따라서 아래 "받치는 구조"는 전부
**캔들 피벗 계보**로만 잰 것이고, 레벨북 계보는 회고로 잴 수 없다. 이 한계가 §3 의 거절 건수를
**위쪽으로 편향**시킨다(§3-d 에서 상·하한으로 묶는다).

---

## 1. 사후 측정 (수정 **전** — 상수는 이 표에서 나온다)

### 1-a. ATR 정규화 스탑 폭 vs 결과

| 스탑 ÷ 15m ATR(14) | n | 승 | Σ net_pnl | 평균 net_r |
|---|---|---|---|---|
| < 0.50 | 3 | 0 | −55.9 | −1.352 |
| 0.50 ~ 0.75 | 8 | 2 | −64.9 | +0.245 |
| 0.75 ~ 1.00 | 18 | 1 | −298.5 | −0.947 |
| 1.00 ~ 1.50 | 34 | 14 | −206.9 | −0.089 |
| ≥ 1.50 | 17 | 7 | −225.2 | −0.321 |

분포: 중앙 **1.23** · p25 0.90 · p75 1.47 · min 0.27 · max 5.37.

**T1 §2-a 정정(§3-N)**: T1 은 스탑을 *가격 대비 %*로 재서 "넓을수록 낫다"는 단조 개선을 보였는데
(≥0.60% 12 건 −14.8), **그 심볼 자신의 ATR 로 정규화하면 그 단조성이 사라진다.** %-표는 심볼·변동성
구성 효과를 함께 담고 있었다. 따라서 **"스탑을 넓히면 성적이 좋아진다"는 주장은 이 표본으로
성립하지 않는다** — 아래 상수들은 그 주장이 아니라 *"스탑이 구조에 닿아 있어야 한다"*는 규칙의
집행 폭이다.

### 1-b. premature_stop 35 건 — 이 거래들이 **실제로 필요로 했던** 스탑 폭

정의: 진입 시각 → (청산 후 4h 창 안의) 마크 최대 유리 지점 **사이의 최대 역행**. 그 폭을 덮는
스탑이면 그 거래는 피크까지 살아 있었다.

| 값 (÷ATR) | 중앙 | p25 | p75 | p90 | max |
|---|---|---|---|---|---|
| 무장 스탑 | 0.99 | 0.80 | 1.33 | — | — |
| **필요했던 폭** | **1.08** | **0.62** | **1.86** | **2.56** | 4.85 |
| 직전 확정 피벗 거리 | 2.54 | 1.90 | 3.72 | — | — |

필요/무장 비율 중앙 **1.18**. 직전 피벗 **너머**에 스탑을 뒀다면 피크까지 살아남았을 건수:

| 완충 | 0.00 | 0.10 | 0.25 | 0.50 (ATR) |
|---|---|---|---|---|
| 생존 | 27/35 | 28/35 | **29/35** | 31/35 |

전체 패자 56 건 기준 필요 폭: 중앙 0.96 · p75 1.78 · **p90 2.56**.

→ **완충 0.25 ATR** 채택(저장소 관례 L3/C1/C2/L1 과 같은 값 · 이득의 대부분 확보) ·
**노이즈 바닥 0.50 ATR** 채택(이 표본의 어떤 거래도 0.5 ATR 미만을 필요로 하지 않았고, 0.5 미만
3 건은 승 0 · −1.35R) · **도달 한계 상한 2.5 ATR** 은 위 p90 2.56 자리.

### 1-c. 진입 이격 (추격) vs 결과

받침 구조 = 100 봉 창 안의 확정 피벗(LONG=아래 저점 / SHORT=위 고점). 78/80 에서 발견.

| 기준 | 중앙 | p25 | p75 | p90 | max |
|---|---|---|---|---|---|
| **가장 가까운** 피벗 ÷ATR | **1.73** | 0.81 | 2.52 | 3.72 | 11.66 |
| 가장 최근 피벗 ÷ATR | 2.74 | 1.82 | 3.71 | 5.43 | 11.66 |

스타일별 가장 가까운 피벗(÷ATR): day n=54 중앙 **1.51** · scalp n=20 중앙 **2.28** · swing n=4 중앙 0.67.

| 가장 가까운 피벗 ÷ATR | n | 승 | Σ net_pnl | 평균 net_r |
|---|---|---|---|---|
| < 0.5 | 4 | 2 | −8.2 | **+1.106** |
| 0.5 ~ 1.0 | 7 | 2 | −113.2 | −0.777 |
| 1.0 ~ 1.5 | 6 | 0 | −102.7 | −1.078 |
| 1.5 ~ 2.0 | 8 | 3 | −67.1 | −0.487 |
| ≥ 2.0 | 55 | 17 | −560.2 | −0.295 |

**정직 표기**: 단조가 아니다. 구조에 **딱 붙은** 4 건만 좋고(+1.1R, n=4 — 주장 불가), 그 위로는
오히려 먼 쪽이 덜 나쁘다. 즉 **이 표본은 "가까이서 들어가면 성적이 좋다"를 지지하지 않는다.**

**설계 결정 한 가지가 이 표에서 나온다**: 스탑 앵커는 *가장 최근* 피벗이 아니라 **가장 가까운**
피벗이다(2.74 → 1.73 ATR). 논지를 반증하는 것은 진입 **바로 뒤**의 구조이고, 그것이 U12
`structure_ahead` 가 돌려주는 "첫 장애물"의 정의와 같다 — 두 계보가 같은 규칙을 쓰게 된다.

---

## 2. 구현 — geometry primitives 단일 관문

### 2-a. 관습해 기각

관습해 = "각 무기의 ATR 배수를 1.5~2.0 으로 올린다". **기각**: 여전히 변동성 단위지 구조가 아니고,
19 곳을 손대며 20 번째 무기가 또 우회한다. 채택 = **무기는 제안, 관문이 집행**.

### 2-b. 자리와 순서 (우회 0)

`ScenarioCandidate` 를 만드는 곳이 **18 군데**다 — 무기 15 개가 직접 + `single_leg`(B·S) +
`pattern_retest`(C1·C2) + `infra/scenario_store` 복원(grep 실측; 첫 집계는 `grep -v test` 가
경로의 `pattern_retest` 를 함께 지워 17 로 셌다 — 확인 후 정정했다, §3-N). 그 전부가 지나는 유일한 지점이
`scenario/materializer.materialize_scenario` 의 `blueprint.materialize(...)` 한 호출이고, 관문은
거기에 붙는다.

```
blueprint.materialize()            무기의 제안 좌표
  → validate_scenario_geometry()   순서·비용 하한 (기존)
  → resolve_structural_stop()      ★ U13 — 구조 스탑 · 노이즈 바닥 · 도달 한계
     └ widened 면 apply + validate_scenario_geometry() 재실행
  → assess_structure_location()    U12 — **최종 좌표**로 판정
  → _bind_structural_policy_identity()   최종 경계가 정체성 digest 에 들어간다
```

**U12 앞에 있어야 하는 이유**(astra A8 §E): U12 의 `degenerate_stop` · `held_counter` 근접거리 ·
`backing_ratio` 는 전부 **스탑 거리를 자로** 쓴다. 순서가 뒤집히면 U12 는 버려진 좌표를 판정한다.
이 순서는 소스 수준 계약 테스트(`test_every_candidate_passes_this_gate_exactly_once_and_before_u12`)가
잠근다 — `blueprint.materialize(` 호출이 패키지 전체에서 `materializer.py` 한 곳뿐이라는 것까지 함께.

**"19 무기 전부 통과"의 정확한 뜻(과대 주장 방지 — §3-N)**: 증명된 것은 **우회가 없다**는
것이다(모든 후보가 이 관문을 지난다). *각 무기가 관문을 통과해 여전히 물질화된다*는 것은
**증명하지 않았다** — 기존 무기 테스트들은 관문을 명시적으로 끈 채 자기 산술만 보고(§5),
프로덕션 조건에서의 통과 여부는 §3 회고(6 무기 중 4 개가 일부 통과, BM2·A6 는 0)와 배포 후
원장이 답한다. 그 구분을 흐리지 않는다.

### 2-c. 관문의 네 걸음 (`scenario/geometry_primitives/structural_stop.py`)

1. **받치는 구조** = 진입 기준가(LEG1 밴드의 가장 불리한 끝) **뒤**의 첫 구조.
   출처 둘, **더 가까운 쪽**을 쓴다:
   * 레벨북 — `levels/query.structure_ahead(side=반대, exclude_bands=자기 목표, min_timeframe=H1)`.
     U12 가 `backing_ratio` 를 재는 **바로 그 호출**이다(새 술어 0).
   * 트리거 TF 확정 피벗 — `observe/indicators.confirmed_swing_lows/highs`, `PIVOT_K[tf]`.
     `levels/swing`(U12)과 `manage/payoff` 트레일이 공유하는 같은 원시 함수.
   피벗 계보가 필요한 이유: `OWN_STRUCTURE` 무기(추세선·FVG·EMA·슈퍼트렌드·naked POC·GEX·
   포지셔닝 = 19 중 16)는 받침이 책 밖이라 레벨북만 보면 영원히 "구조 없음"이 된다.
   **어느 계보에도 없으면 = 레인지 한복판 → `structural_stop:no_structure` DEFER.**
2. **구조 스탑** = 그 구조의 **먼 쪽 끝** 너머 `0.25 × ATR`. 최종 경계 =
   `farther_of(무기 제안, 구조 스탑)` — 관문은 **넓히기만** 한다.
3. **노이즈 바닥** = 최종 스탑이 `0.50 × ATR` 보다 좁으면 거기까지 넓힌다.
4. **도달 한계** = 진입 기준가 → 최종 경계 거리가 `K_style × ATR` 초과면
   `structural_stop:stop_beyond_reach` **DEFER**.

**reach 가 곧 위치 규칙이다**(astra A8 §E 요구). "받치는 구조에서 K×ATR 안에서만 진입한다"는 한
부등식이 (a) 스탑을 구조에 두는 것과 (b) 임펄스 끝 추격 금지를 **동시에** 집행한다. 그래서
fade 계열(RF1/RF3/RF4/RF6)이 U12 통과 후에도 아무 데서나 발화하던 구멍이 닫힌다 — 위치 술어를
하나 더 만들지 않는다(같은 질문을 두 번 물으면 두 답이 갈린다, §3-J).

**진입 이격(브리프 iv)도 같은 부등식이다**: reach 는 *진입 기준가*에서 재므로, 임펄스 뒤 시장가
진입은 그 자체로 reach 를 키워 거절된다. B 무기는 이미 두 경로를 갖고 있고
(`_ACCEPTANCE_MAX_REACH_ATR = 1.50` 을 넘으면 수용 존이 `None` → 리테스트 지정가로 하강),
K_scalp 를 **그 저장소 상수와 같은 1.5** 로 두어 두 숫자가 같은 뜻을 유지한다. 무기 쪽에 새 분기를
넣지 않았다(무기 파일 변경 0).

**두 상수가 충돌하지 않는다는 산술**(B 는 `day` = K 2.0): B 의 수용 경로는 자기 검사로
`|진입 − (레벨.lo − uncertainty)| ≤ 1.50 ATR` 을 이미 만족시킨 후보만 낸다. 관문의 reach 는
`진입 − (레벨.lo − 0.25 ATR)` 이므로 B 의 값보다 최대 `0.25 ATR − uncertainty` 만 크다 →
**항상 1.75 ATR 이하 < K_day 2.0**. 즉 관문이 B 의 수용 경로를 사후에 죽이는 일은 구성상 없고,
B 가 자기 1.5 를 넘겼을 때는 관문이 아니라 **B 자신이** 리테스트 지정가로 떨어뜨린다(경로 보존).
거꾸로 RF 계열(scalp, K 1.5)은 받치는 저항/지지가 약 1.25 ATR 안에 있어야만 통과한다 —
그것이 "fade 는 구조에 붙어서만"의 산술적 형태다.

### 2-d. 상수와 근거

| 상수 | 값 | 근거 |
|---|---|---|
| `BUFFER_ATR` | 0.25 `# unverified initial` | 저장소 관례(L3 추세선 ±0.25 · C1/C2 패턴 ±0.25 · L1 갭 0.25) + §1-b 완충표(29/35) |
| `NOISE_FLOOR_ATR` | 0.50 `# unverified initial` | §1-a(<0.5 ATR 3 건 승 0 · −1.35R) + §1-b(필요 폭 p25 0.62 — 이 표본의 어떤 거래도 0.5 미만을 필요로 하지 않았다). **넓히기만 하고 거절하지 않는다** |
| `REACH_ATR_BY_STYLE` | scalp 1.5 · day 2.0 · swing 2.5, 전부 `# unverified initial` | 1.5 = `B_breakout_day._ACCEPTANCE_MAX_REACH_ATR`(저장소 상수, A5/A6 스윙 버퍼도 1.5) · 2.5 ≈ §1-b 필요 폭 p90 2.56 · day 2.0 은 **보간이며 독립 근거 없음** |
| `DEFAULT_REACH_ATR` | = min(표) = 1.5 | 미지 스타일이 가장 관대한 취급을 받는 것은 fail-open |
| `ATR_PERIOD` | `PER_BAR_CONVENTIONS["atr"]` = 14 | 새 숫자 아님 — 책·08 트레일·charter 와 같은 자 |

**K 는 수익 필터로 검증된 값이 아니다**(§3-c 참조). 재측정 지점 = 신규 청산 n≥40.

### 2-e. 이 관문이 **하지 않는** 것

* 좁히지 않는다(넓히기 전용). `risk/**` 무접촉 — 수량은 기존 식(`risk_cash = quantity ×
  stop_distance`, `risk/sizing.py:337`)이 알아서 줄인다.
* `noise_buffer` 는 넓힐 때만 다시 쓴다: 새 값 = `|경계 − 구조선|` 이라 08
  (`app/manage_execution`)이 읽는 판정선(`boundary ± noise_buffer`)이 정확히 **구조선 그 자리**에
  선다. 옛 완충을 그대로 두면 그 선이 아무 구조도 가리키지 않게 된다(§3-O①).
* 잴 수 없는 **좌표**(레그 없음·스탑 거리 0)는 통과시킨다 —
  `validate_scenario_geometry` 가 이미 거절한 상태이고 사유 코드를 둘로 갈라 퍼널을 오염시키지
  않는다(U12 와 같은 입장). 잴 수 없는 **자**(트리거 TF 미합의 또는 ATR warm-up 미달)는
  `structural_stop:no_atr` 로 **거절**한다 — 자 없이 통과시키는 것이 바로 조용한 폴백이다(§3-O②).

---

## 3. 회고 재판정 (같은 80 건에 관문을 사후 적용)

버퍼 0.25 · 바닥 0.50 · K = {scalp 1.5, day 2.0, swing 2.5} · 앵커 = 가장 가까운 확정 피벗
(레벨북 계보는 §0 사유로 재현 불가).

### 3-a. 판정 분포

| 판정 | n | 승 | Σ net_pnl | 평균 net_r |
|---|---|---|---|---|
| 통과(kept) | 36 | 7 | −494.5 | **−0.631** |
| `stop_beyond_reach` | 42 | 15 | −391.5 | **−0.264** |
| `no_structure` | 2 | 2 | +34.6 | +3.090 |

### 3-b. 통과 집합의 스탑·수량

* 스탑 ÷ATR 중앙 **1.02 → 1.38** (p75 1.37 → 1.65)
* 36 건 중 **18 건이 넓어졌다**. 구속한 항: 무기 제안 18 · 구조 스탑 17 · 노이즈 바닥 1.
* 수량 배수(= 옛 스탑 ÷ 새 스탑) 중앙 **1.00**, 최소 **0.31** — 즉 절반은 수량이 그대로이고
  가장 크게 물린 건 69% 축소된다.
* premature_stop 35 건 중 21 건은 거절되고 14 건이 통과하는데, 그 14 중 **7 건**에서 새 스탑이
  "필요했던 폭"을 덮는다(옛 무장 스탑은 5 건).

### 3-c. ⚠️ 관문에 **불리한** 결과 (먼저 적는다 — §3-N)

**통과 집합이 거절 집합보다 나쁘다**: −0.631R vs −0.264R, 차이 −0.519R · pooled sd 1.258 ·
se 0.283 · **t = −1.84** (유의하지 않음, in-sample, 선택 기준이 게이트 자신).

| 무기 | 통과 (평균R/n) | 거절 (평균R/n) |
|---|---|---|
| B_breakout_day | −0.31 / 19 | **+0.12 / 23** |
| RF3_crowd_fade_scalp | −1.04 / 6 | **+0.09 / 9** |
| L1_fvg_reclaim_day | −0.87 / 10 | −0.96 / 4 |
| A6_breakdown_short_swing | — / 0 | −0.66 / 3 |
| BM2_vol_contraction_scalp | — / 0 | −0.54 / 5 |
| S_sweep_reversal_swing | −1.83 / 1 | — / 0 |

메커니즘(가설, 미검증): 피벗이 먼 상태 = 방금 크게 움직인 뒤다. 즉 이 프록시 게이트는 **추세
진행 중 진입을 우선적으로 거절**하고, 이 표본에서 가장 덜 나쁜 집단이 바로 그쪽(B 42 건 −55.9)
이었다. 그러므로 §3-a 의 분리는 **구성 효과일 가능성이 크고**, 어느 쪽이든 "게이트가 수익을
만든다"는 주장은 하지 않는다.

### 3-d. 거절 건수의 상·하한 (프록시 편향 교정)

회고는 **피벗 계보만** 쓸 수 있었다(§0). 자기 무효화 앵커가 **레벨북 레벨**인 무기(A/B/S)는
프로덕션에서 받침이 자기 스탑 자리에 있으므로 reach ≈ 자기 스탑 거리다 — B 의 무장 스탑 중앙은
**1.08 ATR** 로 `K_day = 2.0` 안쪽이라 **거절되지 않는다**. 프록시가 B 를 23 건 거절한 것은
측정 한계이지 게이트의 거동이 아니다.

→ **프로덕션 거절 건수 범위: 하한 21/80 (26%) · 상한 44/80 (55%)**. 실제 값은 U12 의 근거리
계보가 얼마나 자주 더 가까운 받침을 공급하느냐에 달렸고, 그것은 배포 후 `learn/scan_disposition`
의 `structural_stop:*` 카운트로 **직접** 측정된다(추정하지 않는다).

### 3-e. 사례 3 건 (테스트로 고정)

| 사례 | 좌표(실값) | U13 판정 |
|---|---|---|
| SOLUSDT `S_sweep` LONG | 진입 102.86028 · 스탑 102.68(**0.275 ATR**) · ATR 0.58237 · 피벗 102.81 · 실현 **−1.833R** · 필요했던 폭 0.344 ATR · 이후 마크 +1.58 ATR | **통과 + 바닥이 0.50 ATR 로 넓힘** — 필요했던 폭을 덮는다 |
| ETHUSDT `RF3` SHORT | 진입 2531.4868 · 스탑 2537.9107(1.46 ATR) · ATR 4.37759 · 위 첫 피벗 2582.53(**11.66 ATR**) | **`stop_beyond_reach` 거절** — astra §E 의 "fade 가 아무 데서나" 그 자체 |
| XRPUSDT `B_breakout` SHORT | 진입 1.38196 · 스탑 1.38385(0.443 ATR) · ATR 0.0064874 · 위 첫 피벗 1.395(2.01 ATR) · 실현 −1.187R | 프록시에선 2.26 ATR 로 **거절**; 프로덕션에선 돌파 레벨이 책에 있어 통과 예상(§3-d) |

> SOL 2026-09-13 13:30Z **RF3 추격숏**(U12 의 기준 사례)은 **U13 이 잡지 않는다**: 그 진입의
> 받침(SHORT 이므로 위쪽 저항)은 99.69(1h HVN)로 1.26 ATR 거리라 `K_scalp = 1.5` 안쪽이다.
> 그 사고를 막는 것은 U12 의 held-counter/runway 이고, U13 의 몫은 다른 클래스다. 슬라이스가
> 자기 공을 주장하지 않도록 여기 명시한다.

---

## 4. U12 와의 상호작용 (수치)

| U12 항 | 스탑 거리를 읽는가 | U13 이 스탑을 넓히면 |
|---|---|---|
| `room_floor` = `1.0 × min_cost_recovery_reward_fraction_for(side) × reference` | **아니오** — 가격 분수(LONG **0.12007%**) | **불변**. runway 거절 건수는 U13 과 무관하다 |
| `degenerate_stop` (`stop_distance < room_floor`) | 예 | 80 건에서 **0 → 0**. 넓히기는 이 거절을 줄이기만 한다 |
| `held_counter` `max_distance = 0.0 × stop` | 예(계수 0) | **불변** |
| `backing_ratio = backing 거리 ÷ stop` | 예 | **작아진다** → `AT_STRUCTURE` 검사(`> 1.0`)가 **느슨해진다**. 통과 집합 중앙 **0.76 → 0.74** |

**브리프 §2 의 예상을 정정한다(§3-N)**: *"스탑을 넓히면 room 비율이 낮아져 U12 게이트가 더 자주
거절한다"* 는 **코드와 반대다**. `room_ratio` 는 보고용 무차원값이고 판정은 가격 대 가격 비교라
스탑과 무관하며, 스탑을 읽는 두 항(`degenerate_stop` · `backing_ratio`)은 넓히면 **완화**된다.
즉 U13 이 U12 를 더 빡빡하게 만드는 경로는 없고, 추가되는 거절은 전부 U13 자신의 reach 한계다.

---

## 5. 변경 목록

| 파일 | 성격 |
|---|---|
| `00_auto_trade/src/auto_trade/scenario/geometry_primitives/structural_stop.py` | **신규** — 관문 전부(정책·판정·적용 + 공용 `worst_entry_reference` / `target_bands`) |
| `00_auto_trade/src/auto_trade/scenario/materializer.py` | `stop_policy` 인자 + 관문 호출 + 넓혔을 때 기하 재검증 (≈20 줄) |
| `00_auto_trade/src/auto_trade/scenario/structure_location.py` | **이원화 제거** — `_entry_reference` / `_target_bands` 사본을 지우고 `structural_stop` 의 것을 가리킨다(동작 불변) |
| `tests/auto_trade/scenario/test_structural_stop_gate.py` | **신규** 20 케이스(방향별 farther_of · 두 계보 · no_structure · 바닥 · reach 경계 · 스타일 표 · no_atr · 비활성 · 적용/noise_buffer · 라이브 사례 2 · 우회 0 계약 2) |
| 무기·경계 테스트 23 파일 | 픽스처에 `stop_policy=_NO_STOP_GATE` **명시적 비활성** 42 곳(U12 `_NO_STRUCTURE_GATE` 와 같은 규율) + RF3 기본-배선 테스트를 두 게이트 모두 증명하도록 확장 |
| `tests/auto_trade/scan_fixtures.py` | e2e 합성 무기의 좌표를 테이프 스케일로 교정 — 구 판은 진입 [63000, 64000] · 스톱 62000 = **3.1% 스톱**(합성 ATR 의 15 배)이라 어떤 무기도 내지 않는 기하였다. 이제 진입 밴드가 테이프 위, 스톱 0.3%(~1.5 ATR)이고 sine 테이프의 확정 피벗이 받친다 — **e2e 스캔이 프로덕션 경로 전부(U13 + U12)를 실제로 지난다**(게이트를 끄지 않는다) |

**무기 blueprint 파일은 한 줄도 고치지 않았다** — 관문이 제안을 덮으므로 19 곳을 손댈 이유가 없다
(이것이 관습해 기각의 실물 증거다). `risk/**` `execute/**` `manage/**` `infra/**` `app/**`
`observe/**` `.env` config 무접촉.

---

## 6. 남은 위험 · 후속

1. **K 가 근거로 검증되지 않았다(가장 큰 위험).** §3-c 가 반대 방향을 가리킨다. 배포 후
   `structural_stop:stop_beyond_reach` 카운트와 신규 청산 n≥40 으로 재판정할 것. 대안은 이미
   측정돼 있다 — K=(2.0,2.5,3.0)이면 프록시 거절 31/80, K=3.0 균일이면 17/80.
2. **`no_structure` 2 건이 둘 다 승자였다**(+3.09R, n=2, B_breakout_day). 프로덕션에선 돌파
   레벨이 책에 있어 이 경로로 떨어지지 않을 것으로 보이지만(§3-d), 배포 후 이 사유 코드의
   빈도와 성격을 우선 관찰 대상으로 둔다.
3. **BM2·A6 가 프록시에서 전량 거절됐다**(5/5, 3/3). BM2 의 무장 스탑 중앙이 3.09 ATR 로 어떤
   K 보다도 넓다 — "스캘프인데 스탑이 3 ATR"은 무기 선언과 좌표의 불일치(§3-J latent coupling)
   이고, 관문은 그 불일치를 사유 코드로 **드러낸다**(조용히 죽이지 않는다). 무기 쪽 교정은
   별도 슬라이스.
4. **회고가 레벨북 계보를 못 쟀다**(§0). 배포 후 `structural_stop` verdict 의 `anchor_source`
   분포(`level_book:` vs `swing_pivot:`)를 보면 바로 메워진다 — 다만 현재 이 판정값은 원장에
   **저장되지 않는다**(U12 와 같은 제약: 후보 직렬화 확장은 `infra/scenario_store` 경계 밖).
   거절 사유 코드만 남는다.
5. **ADD 사다리 rung 의 깊이 의미가 어긋난다 (S2 latent_coupling — §3-J, 침묵 금지).**
   `geometry_primitives/ladder.add_rung_band` 은 rung 을 **무기가 만든** (진입 → 무효화) 간격의
   `rung_depth_frac = 0.50` 지점에 놓는다. 관문이 그 뒤에 무효화를 넓히면 rung 은 그 자리에
   남으므로 **새 간격의 50% 가 아니게 된다**(이번 표본에서 가장 크게 넓어진 건은 간격이 3.2 배 →
   rung 은 약 16% 지점). 불변식은 깨지지 않고(rung 은 여전히 진입과 새 경계 **사이**이며 방향도
   맞다) 방향도 보수적이다(진입에 더 가까움 = 덜 마틴게일), 06 ADD 레인이 발화 시점에 경제성을
   **다시** 판정하므로(`risk/management.add_rung_reward_under_fee_floor`) 실해도 없다. 그래도
   *선언된 깊이*와 *실제 깊이*가 갈린 상태이므로 명시한다. 고치려면 관문이 rung 을 재계산해야
   하는데 그것은 04 관문이 사다리 원시를 소유하게 만드는 변경이라 이 슬라이스 밖으로 둔다.
   사다리 사용 무기 = A · A5 · A6 · C1 · C2 · L1 · L3(이 표본에선 L1 · A6 가 해당).
6. **`no_atr` 는 fail-closed 다.** 트리거 TF 캔들이 스냅샷에 없거나 warm-up(140 봉) 미달이면
   DEFER 한다. 프로덕션 M15 는 항상 캡처되므로 워밍업 국면 한정으로 보지만 **미확인**이고,
   배포 후 이 코드의 카운트가 0 이 아니면 즉시 보고 대상이다.

---

## 7. 검증 (요약행 원문)

부하 규율 준수: 모든 실행이 `C:/pt/lowprio.py` 경유(호스트 공용 heavy-run 락 · BELOW_NORMAL +
I/O LOW), 한 번에 묶음 1 개, `--basetemp=C:/pt/<짧은이름>`. 라이브 봇 로그 확인 —
착수 직전·묶음 사이 `tick failed (N consecutive)` 최대 **N=2**(최근 발생 18:39:42Z, `kill` 레인,
`TimeoutError`), 3 연속 없음 → 중단 조건 미발동.

| 묶음 | 요약행 |
|---|---|
| 신규 관문 단위 테스트 | `20 passed in 42.66s` |
| `tests/auto_trade/scenario` | `344 passed in 67.91s (0:01:07)` |
| `strategy + weapons + scenario + app/test_scan*` | `1181 passed, 5 failed in 82.83s` → 픽스처 교정 후 아래 |
| `app/test_scan.py + app/test_scan_disposition_journal.py` | `60 passed in 43.69s` |
| 뮤테이션 (i) farther_of 방향(LONG `min`→`max`) | `CAUGHT` — `11 failed, 9 passed in 3.67s` |
| 뮤테이션 (ii) reach 한계 무력화 | `CAUGHT` — `5 failed, 15 passed in 1.36s` |
| replay 부분집합 `-k "trajectory or s06"` | **미실행 — lead 가 돌린다**(코디네이터 지시, 2026-09-14 04:5x). 호스트 공용 heavy-run 락이 타 워커(U12/U14/U15)의 2~3 시간짜리 실행에 잡혀 있었다(내 스캔 묶음도 락 대기 **1100 초**) |
| `app/` 중 `scan_fixtures` 소비 9 모듈 | **미실행 — 같은 사유로 취소**. `scan_fixtures.SatisfiableAnchorBlueprint` 좌표를 바꿨으므로 이 9 모듈(`test_evidence_expiry`·`test_exit_execution`·`test_manage_campaign_execution`·`test_scan_flow_observation`·`test_scan_liquidation_estimate`·`test_scan_observation_snapshot`·`test_scan_snapshot_publish`·`test_shadow_e2e_smoke`·`test_source_catalog`)이 **다음 실행에서 가장 먼저 확인해야 할 대상**이다 |

뮤테이션 프로브는 원본을 sha256 으로 대조해 **복원 확인**했다(`restored: True`,
`fb49d223947ddd9b`) — 2026-08-04 실사고(미복원 프로브가 커밋에 쓸려 들어감) 재발 방지.
독립 확인: `grep` 으로 두 뮤테이션 문자열이 트리에 남아 있지 않음을 재검했다.
