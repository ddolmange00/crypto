---
type: whitepaper
status: active
updated: 2026-07-10
component: 05_risk
tags: [crypto, whitepaper, risk, gate, kill_switch, liquidation, margin_budget]
flow_ref: 08_risk
---

# 05 리스크 — 무엇이 주문을 막나

> **답하는 질문**: 발주 직전 `RiskDecision`이 어떻게 나는가 — 어떤 게이트가 어떤 순서·조건·임계로 주문을 차단하는가, 킬스위치는 어떻게 발동·해제·영속되며 왜 손상 시 진입만 막고 청산은 통과시키는가, SL이 강제청산가 안쪽에 놓였을 때 무엇이 그것을 잡는가, 총노출은 무엇으로 관리되는가.
>
> **불변식(재설계에서도 위반 금지)**: 실거래 절대 차단 · **kill_switch 우회 금지(최상위)** · 주문 단일경로 · regime/macro = 소프트 prior(방향 hard-veto 금지). 리스크 게이트는 유일하게 hard-block이 허용되는 층 — 단 **비방향(안전) 사유만**.

---

## Part 1 — 기존 매매 시스템

### 1-0. 위치와 역할 — 단일 chokepoint

리스크 게이트는 주문 단일경로(`Observe → Scenario → Thesis → [RiskGate] → Broker`)에서 **발주 직전 마지막 관문**이다. 실코드 상 진입점은 오직 하나:

```
executor.execute_signal → OrderRequest 조립(executor.py:960)
  → risk_engine.evaluate_order(executor.py:1016)          ← 이 문서의 대상
  → broker.submit_order(executor.py:1034, 유일 발주 지점)
```

`RiskEngine.evaluate_order()`(`engine/risk/risk/risk_engine.py:249-538`)는 **모든** 자동 진입·사이즈증가가 통과해야 하는 단일 chokepoint이다. 관리 루프의 불타기(pyramiding)·승격(promote) 사이즈증가도 `submit_order_with_risk_gate`(`engine/execute/execution/risk_submit.py`)를 경유해 같은 함수를 재통과한다. 축소(`reduce_only`) 주문은 게이트를 거치되 대부분의 진입 브레이크에서 **면제**된다(포지션 갇힘 방지 — 상세 1-3).

역할은 **차단(gate) + 사이징 재검증** 두 가지뿐이며, **방향 판단은 하지 않는다**. 방향은 상류 setup이 소유하고, 게이트는 품질·안전·집중도만 enforce한다. 안전은 목표가 아니라 코드 가드(제약)다.

### 1-1. 계약 — 입출력

| 구분 | 타입 | 필드 | 출처 `file:line` |
|---|---|---|---|
| 입력 A | `OrderRequest` | symbol · side(BUY/SELL) · quantity · price · stop_loss · leverage · reduce_only · protective_sl_exit · regime · trade_style · strategy_id | `engine/execute/execution/base.py` |
| 입력 B | `RiskContext` | equity · open_positions(dict[str,Position]) · mark_prices(dict[str,float]) · daily_pnl · consecutive_losses | `risk_engine.py:43-49` |
| 출력 | `RiskDecision` | allowed(bool) · reasons(tuple[str,...]) | `risk_engine.py:79-82` |

핵심 계약: **`allowed = not reasons`**(`risk_engine.py:520`). 즉 게이트는 조기 return 하지 않고 **모든 차단 사유를 누적**한다(first-block-wins 아님). 사유가 하나라도 있으면 차단. `assert_allowed()`(`:540`)는 차단 시 `RiskRejected`를 raise한다.

이 "전수 누적" 설계는 계측을 위한 것이다: 결정 직후 진입(비-reduce_only) 주문에 한해 각 사유를 `record_funnel`(`:526-535`)로 기록해 "어느 리스크 게이트가 실제로 가장 많이 fill을 막았나"를 진단한다. 텔레메트리 실패는 주문 경로에 절대 영향을 주지 않는다(`except: pass`, `:536`).

### 1-2. 게이트 전수 — 평가 순서 그대로

아래는 `evaluate_order`가 사유를 append하는 **정확한 코드 순서**다. 두 부류로 나뉜다: **(A) 전역 게이트**(진입·청산 공통, 단 면제 규칙 상이) → **(B) 진입 전용 게이트**(`not reduce_only`) → **(C) 방향 분기 게이트**.

⚠️ **범위 주의**: `evaluate_order` 본체는 `risk_engine.py:249-537`(return `:537`)이지만, (C)의 진입 evaluator 게이트(C1~C13)는 본체가 dispatch하는 **헬퍼 메서드**에 있다 — `_check_abs_notional_cap`(`:545`, C5가 위임), `_evaluate_entry`(`:623-712`, C1~C13)/`_evaluate_short_entry`(`:713+`, 대칭). 즉 "정확한 순서"는 `:249-537`에 국한되지 않고 이 헬퍼들까지 포함한다.

#### (A) 전역 게이트 — 모든 주문

| # | 게이트 | 차단 조건 | reduce_only 면제 | env 기본값 | `file:line` |
|---|---|---|---|---|---|
| A1 | in-memory kill | `self._kill_switch.tripped` | 아니오(사유는 붙되 청산 별도) | — | `:252` |
| A2 | disk kill(진입) | `should_block_entry()` **and** not reduce_only | 예(reduce_only 제외) | fail-closed ON | `:255` |
| A3 | disk kill(ALL_BLOCK) | `should_block_exit()` **and** reduce_only **and** not 보호SL면제 | **보호SL만** 통과 | carve-out ON | `:266` |
| A4 | 심볼 universe | `symbol not in settings.symbols` | 예 | `reduce_only_symbol_exempt=True` | `:275` |
| A5 | leverage cap | not reduce_only **and** `leverage > max_leverage` | 예 | `max_leverage=10` | `:280` |
| A6 | equity 양수 | `equity <= 0` | 예 | `reduce_only_equity_exempt=True` | `:288` |
| A7 | equity 유한 | `not isfinite(equity)` | 예 | — | `:296` |
| A8 | quantity 유한 | `not isfinite(quantity)` | **아니오(무조건)** | — | `:298` |

- **A1~A3 킬스위치 3중**: in-memory(테스트/단순) + 디스크 영속(재시작 생존) 이중. 상세 = 1-4.
- **A3 보호SL carve-out**: ALL_BLOCK이어도 `protective_sl_exit=True`인 reduce_only(정적 보호 SL)는 발화한다. 근거 = ALL_BLOCK이 SL 자동청산까지 막으면 포지션이 SL 없이 갇혀 급변 시 무방비(파산선 사수 위반). event_reducer·reverse-exit·LLM 등 **다른** reduce_only는 ALL_BLOCK에서 계속 차단(carve-out을 SL 전용으로 좁힘). `CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT=0` → blanket block 롤백(`kill_switch.py:247-259`).
- **A8 vs A6/A7 비대칭**: equity 유한성은 reduce_only 청산에서 면제(보호 SL 청산을 막으면 위험 방향), quantity 유한성은 **무조건** 차단(NaN qty는 청산도 실행 불능·회계 오염 = 주문 자체 무결성). NaN이 모든 캡 비교(`>`)를 `False`로 관통해 무제한 통과하던 구멍을 명시 차단으로 봉합(deep-review 2차).

#### (B) 진입 전용 게이트 — `not reduce_only`

| # | 게이트 | 차단 조건 | env 기본값 | `file:line` |
|---|---|---|---|---|
| B1 | risk_state 손상 | `_risk_state_corrupt` (영속 파일 손상 → 당일 손실상태 불명) | fail-closed | `:305` |
| B2 | 일손실 한도 | `min(ctx.daily_pnl, 내부SSOT) <= -(equity × max_daily_loss_pct)` | `max_daily_loss_pct=0.03` | `:319` |
| B3 | 연속손실 한도 | `max(ctx.consec, 내부SSOT) >= max_consecutive_losses` | `max_consecutive_losses=3` | `:321` |
| B4 | 동방향 count | `enforce_count_caps` **and** 동방향 타심볼수 ≥ `max_same_direction_positions` | `4`, 마스터 OFF | `:333` |
| B5 | 동시보유 cap | `enforce_count_caps` **and** 신규심볼 **and** 오픈수 ≥ `max_concurrent_positions`(D8 tighten) | `5`, 마스터 OFF | `:347` |
| B6 | tier별 cap | `enforce_count_caps` **and** 신규심볼 **and** 동tier수 ≥ `max_open_per_tier`(YAML cell) | 마스터 OFF | `:371` |
| B7 | 상관 가드 | 동방향 고상관 포지션 존재(ρ ≥ tier별 임계) | `correlation_block_threshold=0.80` | `:400` |
| B8 | 포트폴리오 heat | projected-total heat + 신규 > `max_portfolio_heat_pct` (mark 불명 → fail-closed) | `0.06`(6%) ON | `:416` |
| B9 | 총증거금 예산 | `used_margin + new_margin > equity × max_total_margin_pct` | `max_total_margin_pct=1.0` | `:477` |

- **B2/B3 worst-case 병합**: 호출자가 넘긴 `context`의 손실상태와 엔진 내부 SSOT(`self._daily_pnl`/`_consecutive_losses`)를 병합해 **더 나쁜 쪽**을 쓴다(일손실은 `min`, 연속손실은 `max`). WS 진입 경로가 손실상태를 누락·stale하게 넘겨도 loss gate가 우회되지 않게 하는 이중 방어(`:317-318`). 내부 카운터는 `_state_lock` 하에 원자 snapshot으로 읽어 record와 정합.
- **B2/B3 KST 일 경계 리셋**: 일손실·연속손실은 **당일** 브레이크다. 읽기 직전 `_maybe_rollover_locked()`(`:186-203`)로 KST 거래일 경계가 지났으면 lazy 리셋한다. 이 lazy 리셋이 없으면 자정 이후 무체결(flat) 상태에서 전일 한도가 신규 진입을 영구 차단(데드락)한다 — close가 없으면 `record_trade_result`가 안 불려 리셋이 안 되기 때문.
- **B4~B6 count 캡 (2026-07-10 폐기 상태)**: 커밋 `a5f28e3`("count 동시보유 한도 5종 폐기 → 시드% 증거금 예산")로 `enforce_position_count_caps` 마스터 토글이 **기본 `False`**가 되어 B4·B5·B6 및 `max_open_positions`가 **일괄 비활성**이다. 주식봇처럼 총 진입을 "시드(equity)의 X%"로 관리하는 방식으로 전환. `=True`로 롤백 가능. **유지되는 것**: duplicate_guard · correlation_guard(B7) · heat(B8) · kill_switch · 총증거금 예산(B9).
- **B8 포트폴리오 heat = projected-total**: side-aware 손실위험 합산 — long은 `max(0, (mark_i − SL_i)×qty_i)`, **short은 `max(0, (SL_i − mark_i)×qty_i)`**(`risk_engine.py:454-457`). `_current_heat = Σ_i side_risk_i / equity`를 **전 오픈 포지션**에 대해 합산(`:430`)한 뒤 신규 주문 heat를 더해(`:460`) 6% 초과면 차단. 즉 이미 projected-total(현재 heat + 신규가 아니라 Σ전체 + 신규)이다. fail-closed(default ON): 오픈 포지션 mark가 불명이면 신규 진입 차단(`:446`). heat 가격은 side-aware 보수 결합 — long은 `max(공급mark, recent_high)`, short는 `min(공급mark, recent_low)`로 과대평가측(안전측)을 취한다(`:433-441`). SL=None 포지션은 heat 기여 0(`:451`).
- **B9 총증거금 예산 = 시드% 체계의 핵심**: `used_margin = Σ(qty_i × mark_i / lev_i)`(`compute_used_margin`, `:52-76`)에 신규 주문 증거금 `qty × mark / lev`를 더해 `equity × max_total_margin_pct`(기본 100%)를 초과하면 차단. **정상 진입은 여기 도달 전에 `executor._position_size`(`executor.py:2414`)가 잔여 예산만큼 축소(size-down)해 통과**하므로, 이 게이트 차단은 축소를 거치지 않은 경로(add-on/leg2/LLM 직접 submit)의 예산 초과에 대한 **최종 안전망**이다. `compute_used_margin`이 executor 축소와 evaluate_order 안전망의 **공유 SSOT**(이원화 방지). mark 불명 시 `request.price` 폴백.

#### (C) 방향 분기 게이트

`request.side`에 따라 4갈래로 분기(`:492-518`):

| side | reduce_only | 처리 | one-way mode 차단 |
|---|---|---|---|
| BUY | False | `_evaluate_entry`(long 진입) | 같은 심볼 SHORT 존재 → LONG 차단(`:499`) |
| BUY | True | `_evaluate_short_exit`(숏 청산) | — |
| SELL | False | `_evaluate_short_entry`(short 진입) | 같은 심볼 LONG 존재 → SHORT 차단(`:512`) |
| SELL | True | `_evaluate_long_exit`(롱 청산) | — |

**진입 evaluator**(`_evaluate_entry` `:623` / `_evaluate_short_entry` `:713` — long/short 대칭):

| # | 게이트 | 차단 조건 | env 기본값 | `file:line` |
|---|---|---|---|---|
| C1 | reduce_only 오용 | 진입인데 reduce_only=True | — | `:629` |
| C2 | max_open_positions | `enforce_count_caps` **and** 신규심볼 **and** 오픈수 ≥ `max_open_positions` | `5`, 마스터 OFF | `:633` |
| C3 | mark 유효성 | mark None/NaN/≤0 → **early return** | — | `:640` |
| C4 | per-order notional cap | `notional > equity × max_order_notional_pct × max(1,lev)` | `0.25`(×lev=25~250%) | `:649` |
| C5 | 절대 notional cap | 동방향 총합 `total_notional > equity × max_abs_notional_pct` | `0.50`(50%) | `:653`→`:545` |
| C6 | 단일심볼 집중 cap | `margin(=notional/lev) > equity × max_single_symbol_pct`(D8 tighten) | `0.30`(30%) | `:662` |
| C7 | SL 필수 | stop_loss is None | — | `:671` |
| C8 | SL 유한 | `not isfinite(stop_loss)` | — | `:673` |
| C9 | SL 방향 | long: SL≥mark 또는 SL≤0 / short: SL≤mark | — | `:676`/`:765` |
| C10 | per-trade risk cap | `risk_amount(=|mark−SL|×qty) > equity × effective_max_risk_per_trade_pct × sym_mult` | `0.015`×size_scale | `:687` |
| C11 | 근사 청산버퍼 | lev>1 **and** `1/lev < min_liquidation_buffer_pct` | `0.05`(→10x=0.10 통과) | `:690` |
| C12 | SL-청산 하드게이트 | `liq_dist < buffer_mult × sl_dist` (SL이 청산가 안쪽) | `mmr=심볼별`·`buffer=1.5` | `:697` |
| C13 | blended add-on 청산버퍼 | 동방향 add-on 후 평단 이동으로 청산가가 SL 안쪽 | 상동 | `:711`→`:583` |

**청산 evaluator**(`_evaluate_short_exit` `:802` / `_evaluate_long_exit` `:818`):
- 포지션 존재 확인 → 방향 일치 확인 → `qty ≤ position.quantity`(과청산 방지). 이 3개만. 청산은 리스크를 줄이므로 진입 브레이크를 통과시킨다.

### 1-3. reduce_only 면제 체계 — 왜 청산은 거의 다 통과하나

진입 브레이크(kill·universe·leverage·equity·loss·count·heat·margin)는 대부분 **reduce_only에서 면제**된다. 근거는 일관적이다: **reduce_only는 정의상 risk를 줄인다(증액 불가)**. 한도가 트립·손상된 뒤에도 봇이 리스크를 낮출(포지션을 닫을) 수 있어야 하므로, 청산을 막으면 포지션이 갇혀 오히려 위험하다.

| 면제 지점 | 근거 | env |
|---|---|---|
| IMP-362 equity≤0 청산 | 전액소진/동기화오류에서도 SL/TP/TIME_STOP 청산 허용 | `reduce_only_equity_exempt=True` |
| IMP-363 universe 밖 청산 | 동적 축소/복원으로 심볼이 universe 밖이어도 청산 허용 | `reduce_only_symbol_exempt=True` |
| A3 ALL_BLOCK 보호SL | 긴급정지에도 보호 SL은 발화(파산선 사수) | carve-out ON |
| A8 quantity 유한성 | **면제 안 함** — NaN qty는 청산도 불능 | — |

일관성: **비방향(안전) 사유만** 청산을 통과시킨다. 청산 자체의 정합성은 evaluator의 포지션 존재·수량 검증이 보장한다.

### 1-4. 킬스위치 — 발동·해제·영속·fail-CLOSED

`engine/risk/risk/kill_switch.py`. **2모드 + freq-kill + 디스크 영속 + 비대칭 fail-safe**.

**모드**(`KillMode`, `:42`):
- `ENTRY_ONLY` — 신규 진입만 차단, 청산은 항상 허용(기본).
- `ALL_BLOCK` — 전면 차단(긴급정지). 단 A3 보호SL carve-out으로 정적 SL은 통과.

**상태 영속**: `data/kill_switch.json`(main state) + `data/cache/freq_kill_deque.json`(빈도 deque). `set_kill`(`:279`)은 `atomic_write_json`(mkdir+tmp+os.replace)로 원자 기록 → 재시작 생존. `active`·`reason`·`ts`(KST)·`mode` 저장.

**차단 판정 3함수**:
- `should_block_entry()`(`:220`) — 진입 차단. active=True거나 **파일 손상(read_failed)** 시 True.
- `should_block_exit()`(`:242`) — `is_kill_active() and mode==ALL_BLOCK`일 때만 True.
- `protective_exit_carveout_enabled()`(`:247`) — A3 carve-out.

**⭐ fail-CLOSED 비대칭(IMP-361, S0)**: kill 상태 파일이 **존재하는데 읽기/파싱 실패**(손상)하면:
- **진입 = fail-CLOSED**: `should_block_entry()`가 `read_failed and _kill_fail_closed_enabled()` → True로 진입 차단(`:233`). 구 코드는 `except → False`(fail-OPEN)라 손상 시 kill 안전망이 무시되고 진입이 통과했다.
- **청산 = fail-OPEN**: `should_block_exit()`는 `is_kill_active()`에 의존하며 read 실패로 막히지 않는다(포지션 갇힘 방지, IMP-362/363과 정합).
- 정상 file-missing(첫 실행)은 손상이 아님(`_load_kill_data`가 missing과 corrupt를 구분, `:165-182`). 복구 = `/reset`이 파일을 원자 재기록. 롤백 = `CRYPTO_KILL_FAIL_CLOSED_ENABLED=0`.

**freq-kill**(`check_freq_kill`, `:355`): 같은 심볼이 M분(`CRYPTO_FREQ_KILL_WINDOW_MIN=10`) 내 N회(`CRYPTO_FREQ_KILL_COUNT=5`) 거래되면 `entry_only` 자동 발동. deque도 디스크 영속. **auto-disarm**: deque가 prune으로 비면(`prune_freq_kill` `:325`, 스케줄러 60s) `매매빈도` 사유 kill을 자동 해제 — freq-kill만 유일하게 자동 회복 경로가 있다.

**동시성**: `_KILL_LOCK`(RLock)이 set/compare-and-clear를 직렬화. `reset_kill_if_reason`(`:303`)은 read→check→reset을 락 안에서 원자 수행 → 그 사이 다른 스레드가 새 kill을 세우면 reason 불일치로 해제 안 함(fresh kill 보호, TOCTOU 방지).

**RiskEngine 내부 손실상태 영속**(`enable_persistence` `:109`): `daily_pnl`/`consecutive_losses`를 `risk_state.json`에 KST 거래일 기준 영속(`risk_state_persist_enabled=True`). 손상 시 `_risk_state_corrupt=True` → 진입 fail-closed(B1). `record_trade_result`가 valid 재기록에 성공해야 손상 플래그 해제(self-healing, `:225-234`). venue(paper/binance_virtual) 불일치 시 타 venue 상태 carry 방지. NaN pnl은 무시+경고(daily_pnl 영구 NaN화 = 브레이크 침묵 무력화 차단, `:210`).

### 1-5. 청산버퍼 하드게이트 — SL이 청산가 안쪽인가 (P1)

`engine/risk/risk/liquidation_gate.py`. **고레버리지+wide-SL 조합에서 SL 발화 전 강제청산되는 것을 막는 하드게이트**. 순수 함수(math 표준 라이브러리만), risk_engine이 mmr/buffer_mult를 config에서 주입(하드코딩 0).

**공식 — Binance USDT-M 격리마진 one-way 청산가 닫힌형**(1차출처 워크드예제 재현 검증):
```
long:  liq = entry × (1 − 1/lev) / (1 − mmr)
short: liq = entry × (1 + 1/lev) / (1 + mmr)
```
`estimate_isolated_liquidation_price`(`:25`). long 1x는 청산가 0(부채 없음) → None(미적용). short 1x는 `entry×2/(1+mmr) ≈ +98.7%` 실존 → lev≥1에서 평가.

**차단 조건**(`check_sl_liquidation_buffer` `:70`): `liq_dist < buffer_mult × sl_dist`. 즉 청산까지 거리가 SL까지 거리의 1.5배(buffer_mult 기본)보다 가까우면 차단. 판정은 절대거리 비율(스케일 불변). `%` 표기는 reason 표시용.

**두 검사 병존**(C11 + C12): 구 `1/lev ≥ 0.05` 근사 버퍼(C11)는 **레버리지 상한** 불변식으로 유지되고, 그 위에 **SL·MMR 참조 하드게이트**(C12)를 신설했다. 구 근사 버퍼는 SL 위치·MMR을 몰라 고레버리지+wide-SL에서 계획 손실(per-trade cap) 초과를 놓쳤다.

**MMR 실측표**(P2 probe, SIGNED leverageBracket @demo-fapi, `settings.py:27`):

| 심볼 | mmr | tier |
|---|---|---|
| BTCUSDT | 0.004 | tier-1 (0~50k) |
| ETHUSDT | 0.005 | tier-1 (0~100k) |
| SOLUSDT | 0.010 | tier-1 (0~50k) |
| XRPUSDT | 0.006 | tier-2 보수값 |
| 미지 심볼 폴백 | **0.01** | `liq_gate_mmr` 보수 상한 |

`buffer_mult=1.5`는 margin-of-safety(funding drift·mark-last 스프레드·청산 슬리피지). 10x 문턱 ≈ SL 6%대 → 실 SL 1~3%라 무발동, 차단은 lev=10 + SL 8%에서 발동(long/short 대칭). ⚠️ demo-fapi 값이며 mainnet 동일성 미확인 — 분기별 재실측 권장.

**fail-closed 방어겹**: 비유한 stop_loss → `non_finite_stop_loss` 차단(상류 C8과 이중), 비유한 mmr/buffer_mult → `non_finite_params` 차단(validate 비경유 주입 방어), 계산 예외 → `computation_failed` 차단. 모두 차단 방향, 완화 경로 신설 0.

**blended add-on 청산버퍼**(C13, F9-a, `check_blended_addon_liquidation_buffer` `:157`): 단독-at-mark 검사(C12)는 신규 leg만 보므로 평단 이동으로 청산가가 SL 안쪽으로 당겨지는 add-on을 놓친다. 동방향 add-on이면 (기존 leg + 신규 leg@mark) blended 평단으로 재검증, 위반 시 사유 append(단독·blended 중 하나라도 차단이면 차단 = 보수 min-판정). 보수 SL = 청산가에 더 가까운 쪽(long→min(SL), short→max(SL)). 산출 불가(평단 None·SL 전부 부재)면 None(fail-open — 확실한 위반에만 차단). leverage = `max(신규, 기존)` 실효. F9-a는 항상 적용, F9-b(resting leg2 재무장 재검증)만 `CRYPTO_LEG2_REARM_REVALIDATION_ENABLED=1` gate.

### 1-6. 상관 가드·중복 가드

**상관 가드**(B7, `correlation_guard.py`): 동일 방향 고상관(default ρ≥0.80) 종목 동시 진입 차단(분산 효과 없음 = 실질 단일 베팅). 정적 상관 매트릭스(1y 일봉 close-to-close Pearson ρ) — BTC/ETH 0.85, ETH-alt cluster 0.80~0.85 등. **미등록 쌍은 ρ=None → 차단 안 함**(0.5 같은 대체값 없음 = 미등록은 보수적 무차단). 자기상관(같은 심볼)은 duplicate_guard 영역이라 skip. tier-aware 임계: risk_engine이 YAML cell의 `correlation_block_rho`(BTC 0.85~0.90 / small_alt 0.65~0.70)를 우선, 없으면 `correlation_block_threshold=0.80`(`risk_engine.py:396`). `CRYPTO_CORRELATION_DYNAMIC_ENABLED=1`(기본)이면 rolling 30일 Pearson ρ 우선, 캐시 비면 정적 fallback. 토글 `CRYPTO_CORRELATION_GUARD_ENABLED=0`.

**중복 가드**(`duplicate_position_guard.py`): 같은 심볼에 미청산 포지션(qty>0)이 있으면 신규 entry 차단(여러 scanner/신호엔진 동시 fire 시 중복 누적 차단). broker 종류 무관(Position dict/list 모두 duck typing). ⚠️ **미확인/정정**: 이 모듈은 `evaluate_order` 내부에서 호출되지 않는다(risk_engine이 import하지 않음 — grep 확인). 진입 funnel 상류(scanner/executor 레벨)에서 호출된다. evaluate_order 자체에서 같은 심볼 반대방향은 one-way mode(C 분기)가 차단하고, 같은 심볼 동방향은 add-on(허용)으로 처리된다. 토글 `CRYPTO_DUPLICATE_GUARD_ENABLED=0`.

### 1-7. 사이징 사슬 — 게이트가 재검증하는 대상

게이트는 사이징의 결과를 재검증한다. `executor._compute_combined_mult`(def `executor.py:2158`, 곱 `:2313`, 호출 `:848`)가 **10-factor** 곱을 계산: `ev · seq · kelly · damper · grade · lves · confluence · vol_target · style_regime · trend_phase`(교차계약 정본 = 04 §1.10). 이 곱이 `_position_size`로 qty를 내면 evaluate_order가 per-trade 1.5% cap(C10)으로 **재검증**한다(1.5%가 실효 천장). ⚠️ 구 서술 "8-factor `…grade · lev · confluence…`"는 문서 drift다 — 실제 10개이며 **"lev"는 "lves"(low_vol+over_extension) 오기**이고 `style_regime`·`trend_phase`가 누락됐었다.

- **Kelly**(`kelly_sizing.py`): Half-Kelly(`CRYPTO_KELLY_FRACTION=0.5`) × 5% cap(`CRYPTO_KELLY_MAX_PCT`)의 **ceiling**(target 아님). `f* = (b·p − q)/b`, `min_sample=20`. **음수/미검증/zero-win edge → 중립 base(fallback 2%)**(2026-07-08 확정 — 구 eighth-Kelly scout 0.125 나선 삭제: 음수 edge를 1/8로 조여봐야 손실은 손실이고 combined_mult만 붕괴해 .env FLOOR band-aid를 유발했다). 진입 차단은 RR<1/coord/min_sl/risk/kill에만 위임, 사이징은 death-spiral(0-fill) 방지를 위해 0을 반환하지 않는다. magnitude 스케일업은 별도 `CRYPTO_SIZE_SCALE`(1~100, 기본 10→size_scale=1.0) 노브 관할.
- **Drawdown damper**(`drawdown_damper.py`, default ON): 연속손실 → 사이즈 배수 `[1.0, 1.0, 0.75, 0.50, 0.25]`(index=연속손실). 5+는 이미 연속손실 hard kill(B3) 영역. 추가로 equity DD taper(`get_dd_factor`): dd≤5%→1.0, 5~15% 선형감쇠, ≥15%→floor 0.25. streak-기반과 **min 결합**(곱 아님 = 이중감쇠 방지). 항상 ≤1.0(사이즈 상향 없음).
- **Leverage policy**(`leverage_policy.py`): (grade,style,symbol) → 레버리지. scalp A+ 10x / A 7x / B 5x / C(scout) 4x(BTC 기준), day·swing 차등. 심볼 계수 BTC 1.0 / ETH 0.8 / SOL·XRP 0.6 / 미지 0.5. 최종 = `round(base×factor)`, 1~`max_leverage` clamp.

### 1-8. 안전 모니터 — 게이트 밖에서 kill을 세우는 경로

게이트는 요청을 평가만 한다. **kill 자체를 세우는** 상시 감시 스레드가 별도로 돈다:

- **safety-monitor**(`_safety_monitor_loop`, `bot_app/loops.py:1772`, 10s tick): 거래소 사고·depeg → kill_switch.
- **거래소 사고 모니터**(`exchange_incident_monitor.py`): REST ping 지연(>2000ms) 또는 연속 실패(default 5회 + 최소 지속시간 AND, F7 완화) → `entry_only`; 연속 실패 ≥5(critical) 또는 Binance system status(maintenance/withdrawal halt) → `all_block`. ping URL은 **거래 venue에 정렬**(구 mainnet-only ping이 봇 venue와 무관하게 실패해 며칠 0-fill을 유발한 버그 정정). auto-recover: 3회 연속 OK ping이면 health-origin kill 자동 해제(IMP-291).
- **stablecoin depeg 모니터**(`stablecoin_monitor.py`): |1−price| ≥1% → `entry_only`, ≥2% → `all_block`(2022 UST·2023 USDC 근거 — depeg=시장 폭락 트리거). `auto_trigger`가 `set_kill` 직접 호출.
- **live drawdown 모니터**(`live_drawdown_monitor.py`, `is_enabled()` **기본 ON**, 60s tick, `bot.py:731+`에서 스레드 기동): equity peak 대비 DD ≥ `CRYPTO_LIVE_DD_KILL_PCT`(**기본 15%**, `:91`) → `set_kill(reason="live_dd_kill", mode="entry_only")`(`bot.py:752-759`). **계정 DD kill의 chokepoint** — 이 스레드가 세운 kill이 다음 요청에서 A2로 진입을 차단한다(G2 재설계의 max-DD 브레이커가 신설이 아니라 이 기존 경로의 강화·통합인 이유).

이들은 진입·청산 요청과 무관하게 시스템 리스크를 감지해 킬스위치를 세우고, 그 kill이 다음 요청에서 A2/A3로 차단을 발생시킨다.

////

## Part 2 — 진단과 정점 재설계

### 2-1 진단

**강점(먼저 인정)**: 단일 chokepoint·주문 단일경로·전수 사유 누적(계측)·reduce_only 면제의 일관된 논리·fail-CLOSED 비대칭·청산버퍼 하드게이트·NaN class 봉합·killswitch 3중 영속 — 안전 코어의 골격은 외부 합의와 정합하며 "재설계"가 아니라 "완결"이 정답인 부분이 많다. 아래는 그 위에서의 갭이다.

**G1. 포트폴리오 수준 리스크가 선형합이다 (가장 큰 구조적 갭).** heat(B8)는 `Σ 개별위험`을 단순 합산하며 **심볼 간 상관을 무시**한다. BTC 롱 + ETH 롱(ρ≈0.85)은 실질적으로 1.85배가 아니라 ~1.9배 단일 베팅에 가까운데, 게이트는 이를 두 독립 위험으로 계산해 **과소평가**한다. 상관 가드(B7)는 이를 binary veto로만 잡지 3번째·4번째 상관 심볼의 **누적 net exposure**나 **베타 조정 노출**을 계량하지 않는다. 즉 "심볼 간 net exposure·베타 조정" 층이 부재하다(연구 합의는 binary veto보다 연속 risk-contribution 감쇠).

**G2. drawdown 대응이 부분적으로만 다층화됐다.** damper·dd_taper는 사이즈를 줄이고(soft), **계정 수준 max-DD peak 브레이커는 이미 가동 중**이다 — `live_drawdown_monitor`는 `is_enabled()` **기본 ON**(`:59`)이고, equity peak 대비 DD ≥ **15%**(`CRYPTO_LIVE_DD_KILL_PCT`, `:91`)면 `entry_only` kill을 세운다(`bot.py:752-759`, §1-8). 따라서 재설계는 **신설이 아니라 기존 15% entry_only kill의 강화·통합**이다: **신규 요소 = weekly 7% 층 · cooldown_until(무회복 kill의 자동 재개 완화) · "80% 버퍼" soft taper**. 현 공백은 "max-DD 브레이커 자체"가 아니라 **주간(weekly) 중간층과 다층 mode 승격(entry_only→all_block) 사다리**다(prop-desk 표준: 일 5% 중단 + 8% 강제 휴식; research.md C절).

**G3. 사이즈증가 후 청산가 이동 재검증 공백(F9 잔여).** add-on leg은 evaluate_order를 재통과하나(개별 order 기준 per-trade cap 재검, blended 청산버퍼 C13도 신설됨), **여러 add 누적 후 레버리지 basis 변경(청산가 이동)**과 승격 시 promote_risk_basis 변경은 evaluate_order 재검 없이 관리 루프 내부에서 처리된다. "총위험 ≤ 초기 테제 예산" 불변식(leg_risk_budget Σ고정)이 코드로 강제되지 않는다.

**G4. 리스크 예산이 계층화되지 않았다.** 현재 캡은 per-trade(C10, 1.5%)·per-symbol(C6, 30%)·account margin(B9, 100%)·heat(B8, 6%)가 **병렬 나열**돼 있고, per-trade → per-symbol → **cluster/portfolio** → account로 흐르는 **top-down 예산 배분**이 없다. 특히 cluster(상관 클러스터) 층이 통째로 빠져 G1과 맞물린다.

**G5. R-기반 한도만 있고 tail(VaR/ES) 인식이 없다.** 모든 한도가 SL 거리 기반 R(선형 손실 가정)이다. 그러나 crypto perp의 실제 tail은 **청산 캐스케이드·ADL·gap**으로 SL을 관통한다(2025-10 $19B 플래시 크래시 — SL이 채워지지 않고 슬리피지로 계획 손실을 초과). R-한도는 "SL이 정상 체결된다"를 가정하므로 실제 단위당 위험을 과소평가하고, 그 결과 **같은 R-캡이 진짜 위험 대비 더 큰 포지션을 허용한다 = systematically 과대 사이징**이다(tail 슬리피지가 계획 손실을 초과하는데 캡은 계획 손실만 보므로).

**자기 비판**: (a) count 캡 폐기(B4~B6)로 총노출을 margin 예산 하나에 의존하는데, `max_total_margin_pct=1.0`(100%)은 사실상 매우 느슨하다 — heat 6%가 실질 바인딩이나 SL=None 포지션은 heat 기여 0이라 예산만 남는다. (b) 청산버퍼 MMR이 demo-fapi 실측이라 mainnet 이관 시 재검 필요. (c) B8 heat와 B9 margin이 서로 다른 축(위험 vs 증거금)을 재는데 상호작용이 명시되지 않아 latent coupling 소지(§3-J).

### 2-2 자료조사

**프롭펌 리스크 규율 (다층 하드 한도의 업계 표준)**: 일 손실 4~5%, 트레일링/정적 max-DD 구분, balance-기반 vs equity-기반(floating loss 반영 여부), per-trade 0.5~1%, **일 한도의 80%만 사용(20% 버퍼)**. 다층 tiered response: 3연속 손실→사이즈 50%↓, 5% DD→당일 중단, 8% DD→2일 강제 휴식. 우리 시스템은 일손실 3%·연속 3회는 있으나 weekly·max-DD 층과 "80% 버퍼" 관행, 강제 cooldown이 없다. ([FunderPro](https://funderpro.com/blog/master-prop-firm-drawdown-rules-in-2025/), [The5ers](https://the5ers.com/prop-firm-drawdown-rules-explained-daily-max-and-trailing-limits-in-2026/), [ThinkCapital](https://www.thinkcapital.com/prop-firm-drawdown-rules/))

**VaR vs Expected Shortfall vs R-한도**: VaR는 임계 초과 손실의 크기를 무시(99% VaR $10M 만족하면서 1% 확률로 $500M 가능) → **ES(임계 초과 평균손실)가 tail·position sizing에 더 나은 인센티브**. Basel Endgame이 VaR→ES로 전환. R-기반 한도는 "SL 정상 체결" 가정이라 tail 미포착 — ES는 **black-swan 생존을 위한 자본 예약**을 강제. ([Risk.net](https://www.risk.net/risk-magazine/technical-paper/1506669/var-versus-expected-shortfall), [TradingMetrics](https://docs.tradingmetrics.com/en/technical-analysis/trading-metrics/risk-metrics/expected-shortfall))

**crypto 청산 캐스케이드·ADL**: 2025-10-10/11 $19B 청산(단일일 최대의 9배) — insurance fund 소진 후 다중 거래소 동시 ADL 발동. 85~90%가 롱 편향 → 하락이 마진콜을 부르고 매도가 하락을 가속하는 피드백 루프, BTC top-of-book depth 90%+ 증발. ADL은 **수익 포지션을 강제 청산**(solvency·revenue·fairness 트릴레마 — 어떤 정책도 셋을 동시 만족 못 함). 2025년 총 $154B 강제청산. 함의: **고레버리지 + 상관 롱 편중이 시스템 tail을 만든다** → 청산버퍼(1-5)·상관 가드(1-6)가 정확히 이 경로의 방어선이며, 여기에 **롱/숏 net skew 한도**와 **funding-spike 선제 de-risk**가 필요. ([FTI](https://www.fticonsulting.com/insights/articles/crypto-crash-october-2025-leverage-met-liquidity), [CoinDesk](https://www.coindesk.com/markets/2025/10/11/how-adl-on-crypto-perp-trading-platforms-can-shock-and-anger-even-advanced-traders), [arXiv ADL](https://arxiv.org/html/2512.01112v2))

**vol targeting / risk parity**: vol targeting은 자산별 σ 역비례로 포트 σ를 일정 유지, risk parity는 위험 기여 균등화. vol-기반 사이징이 profit factor↑·MDD 최대 25%↓ 실증(단 "항상 유효"는 아님 — Conditional Vol Targeting은 악화 사례 존재). Kelly `f*=μ/σ²`와 구조 정합(둘 다 σ² 반비례)이나 **vol_target×kelly 곱은 이중감쇠 위험 — 정량 결합 미검증**. drawdown control의 최강 레버는 position sizing. ([Concretum](https://concretumgroup.com/position-sizing-in-trend-following-comparing-volatility-targeting-volatility-parity-and-pyramiding/), [Macrosynergy](https://macrosynergy.com/research/drawdown-control/), [Man Group](https://www.man.com/insights/the-impact-of-volatility-targeting))

**Kelly 1차출처(MacLean-Thorp-Ziemba)**: 평균 추정오차가 분산·공분산 대비 20:2:1로 치명적, overbetting > underbetting(비대칭), 2×Kelly=무위험 성장률 붕괴. half-Kelly는 성장 ≤25% 희생으로 음성장 보호하나 **"half도 대drawdown 잔존"** — "half면 안전" 인용 금지. drawdown↑→fraction↓ 결합은 1차 확인. 상관 포지션은 Kelly 독립성 위반 → √N_eff haircut. ([MTZ](https://www.stat.berkeley.edu/~aldous/157/Papers/Good_Bad_Kelly.pdf))

### 2-3 정점 재설계 — 4층 리스크 예산 + tail 오버레이

**핵심 이동**: 병렬 캡 나열 → **top-down 4층 예산 계층**(per-trade → per-symbol → cluster/portfolio → account) + **R-한도 위에 tail(ES/청산) 오버레이** + **다층 계정 서킷 브레이커**. 불변식 위에서: 방향 hard-veto 0, 안전 사유만 hard-block, kill 최상위, 실거래 차단, 주문 단일경로.

#### 리스크 계층 이상형 (4층 예산)

```
account 예산 (최상위)
  ├─ 일손실 / 주간손실 / max-DD(peak) 서킷 브레이커 (다층, KST 리셋 + cooldown)
  ├─ 총 heat 예산 R_acct  (예: equity의 6%)  ← 상관조정
  └─ 총증거금 예산        (equity의 X%)
        ↓ 배분
   cluster 예산 (상관 클러스터별 — 신설 층)
     R_cluster = R_acct × w_cluster,  단 Σ risk_contribution(상관조정) ≤ R_cluster
        ↓ 배분
      per-symbol 예산 (단일심볼 집중 cap = R_acct 내 심볼 몫)
        ↓ 배분
       per-trade 예산 (1.5% cap × grade/kelly/vol/dd 사이징)
```

**핵심 = cluster 층 신설 + 상관조정 heat**. 개별 위험 선형합 대신 상관행렬 Σ로 **포트폴리오 분산**을 계산:
```
portfolio_risk = sqrt( wᵀ Σ w )
  where w_i = signed_side_i · R_i / equity
        R_i = long: max(0,(mark_i−SL_i)·qty_i) / short: max(0,(SL_i−mark_i)·qty_i)   # side-aware 절대위험(≥0)
        signed_side_i = +1(long) / −1(short)                                        # 방향 부호는 Σ off-diagonal 상쇄용
```
- **w_i 정의 lock(왜곡 방지)**: `R_i`는 **side-aware 절대위험**(B8 heat와 동일 SSOT, `risk_engine.py:454-457`)으로 항상 ≥0이고, **방향은 별도 부호 `signed_side_i`로만** 반영한다. long·short 혼재 시 부호가 Σ의 off-diagonal에서 상관 상쇄(long+short 헤지 효과)를 올바르게 계산한다. **절대위험 크기에 부호를 섞어 넣지 않는다** — signed R을 그대로 크기로 쓰면 short의 음수 R_i가 diagonal `wᵢ²Σᵢᵢ`를 왜곡(제곱은 부호 소거지만 cross-term 부호가 뒤집힘)하므로 크기(절대)와 부호(방향)를 분리한다.
또는 경량 근사로 **√N_eff haircut**: 클러스터 내 유효 독립 베팅수 `N_eff = (Σρ)⁻¹`로 heat 기여를 `risk_i / √N_eff`가 아니라 상관가중 합으로 감쇠. binary 상관 가드(B7)는 **유지**(안전가드)하되 그 위에 **연속 risk-contribution 감쇠**를 가산(제거 아님 — 학술 정합, research.md/F4).

#### tail(ES/청산) 오버레이

R-한도(SL 정상 체결 가정) 위에, crypto tail을 명시 반영.

**ES/tail 계산 정의 골격(값은 과거 청산·체결 데이터 오프라인 검증 선결 — 직관 하드코딩 금지, 0-A)**:
```
ES_α = E[ loss | loss ≥ VaR_α ]        # 임계 초과 평균손실(VaR가 아니라 ES — Basel Endgame 정합)
  · 신뢰수준 α        = 99%(tail) 후보 — 값은 과거 slippage 데이터 오프라인 검증 후 확정
  · horizon           = 포지션 예상 보유 스타일별(scalp≈분·swing≈일) — 청산 이벤트 window와 정합
  · 표본              = 과거 청산·체결 실현 slippage 데이터(오프라인 — 2025-10 캐스케이드 등 실측 이벤트 포함), 표본 하한 80~100건
  · lookahead 금지     = 손실 분포는 point-in-time만(진입 시점 이후 데이터로 tail 추정 금지 = one-path-two-clocks 계약)
```
값(α·배수·표본 cell)은 **전부 과거 청산·체결 데이터 오프라인 검증으로 확정**한 뒤 교체 투입하며, 문헌 tail 상한은 그 검증의 보수 prior로만 쓴다. "직관 하드코딩된 tail 배수"는 금지.

- **청산-우선 사이징**: per-trade cap을 `min(R_normal, R_liq_tail)`로. R_liq_tail = 청산 슬리피지(예: 계획 손실의 1.5~2배, **이 배수도 위 오프라인 검증 대상**)를 가정한 최악 손실이 예산 내인가. 청산버퍼 게이트(C12/C13)를 **사이징 입력**으로 승격(현재는 사후 차단만).
- **net skew 한도**: 계정 롱/숏 net exposure(베타 조정)에 한도. 2025-10 캐스케이드의 롱 편중(85~90%)이 시스템 tail을 만들었으므로, 한 방향 편중을 상한. 방향 veto가 아니라 **크기 상한**(안전 사유 — 불변식 준수).
- **funding-spike 선제 de-risk**: funding 급등 시 reduce_only 경로 재사용으로 축소(캐스케이드 선행 신호).

#### 킬스위치 정책 (강화)

현행 2모드 + fail-CLOSED 비대칭 + freq-kill **유지**. 추가:
- **다층 계정 브레이커**: 일손실 3%(기존) → 주간손실 7% → max-DD(peak) 15% → 각 트립 시 mode 승격(entry_only → all_block). prop-desk 표준 정합(research.md C: KlawTrade 7-trigger).
- **cooldown_until**: 트립 후 자동 재개 없음(인간 검토) 대신, **명시 cooldown 시간** 후에만 auto-recover 후보(freq-kill 외 브레이커도). 현재 incident/depeg kill은 무회복이라 부팅마다 영구 차단 위험(과거 사고) → cooldown_until로 완화.
- **"80% 버퍼" 관행**: 일 한도의 80% 도달 시 **사이즈 taper 가속**(하드 차단 전 soft 감쇠) → 슬리피지 버퍼 확보.

#### 파라미터 근거

| 파라미터 | 값 | 근거 |
|---|---|---|
| per-trade cap | 1.5% | 현행 유지 — prop 0.5~1% 대비 다소 공격적이나 size_scale 노브로 조정 |
| Kelly fraction | 0.5 (Half) | MTZ 1차: quarter도 정당하나 0.5=합리적 중앙값(성장 ≤25% 희생) |
| 일/주/max-DD | 3% / 7% / 15% | prop-desk 표준(4~5% 일반보다 보수) + KlawTrade 7-trigger |
| 총 heat R_acct | 6% | 현행 유지(상관조정으로 실효 강화) |
| buffer_mult | 1.5 | 청산 슬리피지·funding drift margin-of-safety |
| cluster w | 상관행렬 유도 | 직관 하드코딩 금지 — Σ에서 유도, 과거 데이터 오프라인 정합 |

drawdown↑ → Kelly fraction↓ 결합(MTZ 1차)을 damper와 통합: `f_eff = f_base × dd_factor`. vol_target×kelly 이중감쇠는 **min 결합**(곱 금지, research.md B 미검증 경고 준수).

#### 의사코드 (재설계 evaluate_order 골격)

```python
def evaluate_order(request, context) -> RiskDecision:
    reasons = []
    # ── L0: 우회 불가 최상위 (kill — 불변식) ──
    if kill_blocks(request): reasons.append(...)          # A1~A3 (보호SL carve-out 유지)
    # ── 안전 무결성 (비방향) ──
    reasons += integrity_gates(request, context)          # universe/lev/equity/qty finite/NaN
    if request.reduce_only:
        return decide(validate_exit(request, context))    # 청산 = 면제 + 정합성만
    # ── L1: account 예산 (다층 서킷 브레이커) ──
    reasons += account_breakers(context)                  # 일/주/maxDD (KST 리셋, worst-case 병합)
    reasons += total_margin_budget(request, context)      # B9 유지
    # ── L2: cluster 예산 (신설 — 상관조정) ──
    reasons += cluster_risk_budget(request, context)      # binary corr veto(B7) + 연속 risk-contribution 감쇠
    reasons += portfolio_heat_correlated(request, context)# B8 heat를 sqrt(wᵀΣw)로
    reasons += net_skew_limit(request, context)           # 롱/숏 편중 상한 (tail)
    # ── L3: per-symbol 예산 ──
    reasons += single_symbol_cap(request, context)        # C5/C6 유지
    # ── L4: per-trade + tail 오버레이 ──
    reasons += per_trade_risk_cap(request, context)       # C10, min(R_normal, R_liq_tail)
    reasons += liquidation_buffer_gate(request, context)  # C11/C12/C13 유지 + 사이징 입력 승격
    # ── 사이즈증가 재검증 (F9) ──
    if is_addon_or_promote(request):
        reasons += revalidate_thesis_budget(request, context)  # 총위험 ≤ 초기 테제 예산 Σ고정
    return decide(reasons)   # allowed = not reasons, funnel 계측
```

#### 교차 계약 (04·05·06 공통 SSOT — lead 판정 2026-07-10)

1. **사이징 캡 단일 계약(`apply_caps`)**: 최종 size = `min(Kelly f_frac[04 재설계 cap **5%**], per-trade **1.5%**(C10 `effective_max_risk_per_trade_pct`), heat **6%** 여유(B8), 총증거금 예산(B9))`. 04의 Kelly cap 5%는 **상한일 뿐**이고 **실효 바인딩은 이 문서의 1.5%(C10)·6%(B8)·margin(B9)**이다. "04만 따르면 Kelly 5%로 키운 뒤 05에서 대량 차단되는 이원화"를 **하나의 apply_caps 계약**으로 봉합한다(04 §2-3 의사코드의 `apply_caps` 참조). 정상 경로는 `executor._position_size`가 잔여 예산만큼 size-down해 통과하고(§1-2 B9), evaluate_order의 C10/B8/B9는 축소를 거치지 않은 경로의 최종 안전망이다.
2. **R 좌표계 SSOT**: 회계 R = **SL-거리 기반(현행) 유지**. fee/funding 비용은 **04 EV의 `cost_R` 항 단일 지점**에서만 반영한다(06의 fee-inclusive R 재정의는 이중반영으로 기각). 본 문서의 tail 오버레이(슬리피지)는 R을 재정의하지 않고 **캡 입력(R_liq_tail)으로만** 얹는다.
3. **combined_mult 정본 = 10-factor**(§1-7 교정 참조; "lev"→"lves" 오기, style_regime·trend_phase 포함).

### 2-4 이행 경로

**원칙(전면 교체)**: 각 단계는 ①검증(과거 청산·체결 데이터 백테·replay·2-lens 적대 REFUTE·pytest)을 **교체 전 오프라인 완료** → ②기존 게이트 파일 수정 or 삭제 후 신규 층(전면) → ③교체 후 구 로직·이행용 플래그·observe-only 배선 잔존 금지. 의존 순서는 유지하되 각 단계 = 교체 슬라이스다(섀도우 병행·observe-diff 후 enforce 없음). 급소·이원화는 착수 시점 사전 분리(§3-J).

| 단계 | 교체 슬라이스(기존 수정/삭제 → 신규) | 성격 | 오프라인 검증(교체 전 완료) | 선결 |
|---|---|---|---|---|
| P1 | 계정 다층 브레이커(주간·max-DD peak) + cooldown_until 신규 층 배선 | 안전강화(order-path 무관, 우선) | live_dd peak 영속 + 게이트 pytest(오프라인) → 교체 | — |
| P2 | 선형합 heat 코드 삭제 → 상관조정 heat(√N_eff / sqrt(wᵀΣw))로 전면 교체 | 계산 로직 전면 교체 | 과거 다심볼 체결 데이터로 선형합 대비 편차 오프라인 측정 + pytest → 확정 후 교체(observe-diff 후 enforce 아님) | 과거 다심볼 데이터 |
| P3 | cluster 예산 층 + net skew 한도 신설(교체) | 정책급 | 2-lens 적대 REFUTE(safety+quant) + 과거 데이터 backtest(오프라인) → 교체 | P2 |
| P4 | F9 사이즈증가 후 청산가 이동 재검증 + Σ위험 불변식 배선(교체) | 정책급(승인 게이트) | 청산가 이동 probe·마틴게일 차단 테스트(오프라인) → 교체 | — |
| P5 | tail 오버레이(청산-우선 사이징·funding de-risk)로 R-캡 교체 | 정책급 | ES 추정 vs 과거 청산·slippage 데이터 오프라인 검증 → 교체 | 과거 청산·체결 데이터 |
| P6 | Kelly √N_eff haircut + confidence_frac/shrinkage로 사이징 교체 | 사이징 정밀화 | 문헌 prior → 과거 데이터 오프라인 정합 검증 → 교체 | order-path 승인 |

**마이그레이션 순서 근거**: 안전강화(P1)는 order-path를 안 건드리므로 최우선(공백 = 즉시 위험). 상관조정(P2→P3)은 과거 다심볼 체결 데이터로 선형합 대비 편차를 오프라인 계량·확정한 뒤 선형합 로직을 전면 교체한다(observe-diff 후 enforce 아님 — 측정 환경≠실제 로직 금지, §3-G). tail(P5)은 과거 청산·slippage 데이터 오프라인 검증이 교체 선결(직관 하드코딩 금지, 0-A). 전 단계 공통: 방향 hard-veto 도입 금지 — 모든 신규 게이트는 **안전(비방향) 사유**로만 차단하고 사이즈 감쇠는 ≤1.0(상향 없음).

---

> **불변식 재확인**: 위 재설계 어디에도 (a) 실거래 경로 (b) kill_switch 우회 (c) 복수 발주 경로 (d) 방향 hard-veto는 도입되지 않는다. 신규 층(cluster·net skew·tail)은 전부 **비방향 안전 한도**이며, 리스크 게이트가 유일하게 hard-block을 허용받는 근거(안전 사유)를 준수한다.
