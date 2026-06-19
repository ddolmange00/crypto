# Dynamic TP/SL, Stop, Breakeven, Add-on Review

**Priority Snapshot**

- **✅ 완료/정상:** Phase board 기준 현재 작업 대상은 **Phase 3 - LLM dynamic position manager operationalization**이고, 런타임 기준은 `binance_virtual`, live/mainnet execution은 계속 차단 상태다.
- **🚨 P0 오류:** `bot.py`/`main.py`가 `PositionMonitor.check_and_act()`에 ATR을 넘기지 않아, 구현된 BTC fast SL과 Chandelier trailing이 실제 monitor loop에서 사실상 비활성이다.
- **🚨 P0 오류:** `binance_virtual`은 `PARTIALLY_FILLED`를 로컬 포지션에 반영하지만, `PositionMonitor`와 `ActionExecutor`는 이를 성공으로 보지 않아 중복 청산/재시도/상태 불일치 위험이 있다.
- **🚨 P0 오류:** scalp->swing 승격이 기존 SL을 더 넓히는 방향으로 재계산한다. 이는 post-entry SL retreat 금지 원칙과 충돌한다.
- **⚠️ P1 리스크:** BE-R, TP1 이후 BE, add-on 이후 SL raise가 모두 정확한 entry 가격을 사용한다. 수수료/슬리피지 후 순손익 breakeven이 아니며, 3x/10x 체감 비용도 보고 지표에 드러나지 않는다.
- **⚠️ P1 리스크:** LLM `TIGHTEN_SL`, `EXTEND_HORIZON`, `DOWNGRADE_HORIZON`은 reviewer sanitize를 통과했다는 전제에 의존하고, `ActionExecutor` 최종 방어선에서 가격 방향성/후퇴 방지/TP 순서 검증을 다시 하지 않는다.
- **⚠️ P1 리스크:** LLM `TRAIL_LOOSE`/`TRAIL_TIGHT`는 `trail_atr_mult` 속성만 세팅하고, inspected scope에서 실제 SL ratchet 소비 경로를 찾지 못했다. 현재는 실행된 관리 액션처럼 journal에 남을 수 있는 advisory action이다.
- **➡️ 다음 단계:** Phase 3에서 P0 패치 묶음부터 처리하고, 이어서 fee/slippage-aware BE/net-R 유틸과 ActionExecutor 최종 clamp를 넣은 뒤 Phase 4 shadow/backtest로 재검증한다.

---

## 1. Work goal:

대표님 요청에 따라 현재 동적 TP/SL, 손절, 본절, 추매/불타기 로직을 코드와 데이터 기준으로 재점검하고, 외부 공식 문서와 오픈소스 구현을 참고해 오류, 부족분, 보완 방향, 더 좋은 아이디어를 체계적으로 정리했다.

이번 작업은 **읽기 중심 감사 + 보고서 작성**이다. 실행 로직, `.env`, 런타임, kill switch, Binance endpoint는 변경하지 않았다.

사용한 역할:

- Lead: Phase board, runtime path, 코드 증거, 외부 자료 조사, 보고서 통합.
- Execution/Safety reviewer sub-agent `019e6227-96a5-7d91-97cc-45640368606a`: 정적 monitor, ActionExecutor, partial fill, SL retreat, ATR wiring read-only 감사.
- Backtester/Analytics reviewer sub-agent `019e6227-b63b-7b32-86e4-3176d6dc151e`: gross/net R, fee/slippage/leverage metric, backtest/shadow analytics read-only 감사.

---

## 2. Changed files:

- `pipeline/results/session_20260526_1143_dynamic_tp_sl_management_review.md`
- `pipeline/improvements/PHASE_STATUS.md`

---

## 3. Summary:

### ✅ 현재 정상으로 확인된 점

| 항목 | 확인 내용 | 증거 |
|---|---|---|
| Runtime boundary | Phase 3 ACTIVE, `binance_virtual`, live/mainnet blocked | `pipeline/improvements/PHASE_STATUS.md` |
| LLM action authority 구조 | `bot.py` -> `AINativeOrchestrator.evaluate_position()` -> `dual_review()` -> `ActionExecutor.execute()` -> risk-gated broker order | `bot.py:2478-2531`, `engine/learn/ai_native/orchestrator.py:262-272`, `engine/learn/ai_native/action_executor.py:464-473` |
| 거래소 수수료 산식 | `binance_virtual` fill fee는 `quantity * price * fee_rate`, leverage를 다시 곱하지 않음 | `engine/execute/execution/binance_virtual.py:1093-1122` |
| entry SL/TP floor | 신규 진입 전 deterministic floor가 fee/slippage notional cost에서 SL/TP 최소거리 산출 | `engine/execute/execution/entry_distance_floor.py:62-88`, `99-207` |
| 일부 안전 clamp | LLM reviewer는 `new_sl` 후퇴, SL 거리 cap, TP 거리 cap, addon/exit/hedge ratio clamp를 수행 | `engine/learn/ai_native/llm_reviewer.py:100-232` |

### 🚨 P0 - 오류/위험

#### P0-1. BTC fast SL / Chandelier runtime ATR wiring 누락

**판정:** 구현은 있으나 실제 주 monitor 호출에서 ATR이 전달되지 않아 런타임 효과가 없는 상태다.

코드 증거:

- `PositionMonitor.check_and_act(mark_prices, atr_by_symbol=None)`는 ATR을 선택 인자로 받는다.
- BTC fast SL은 `atr_by_symbol`에서 ATR을 가져오며 ATR이 없으면 `missing_atr_or_mark`로 no-op이다. 증거: `engine/execute/execution/position_monitor.py:294-332`, `engine/execute/execution/btc_fast_sl.py:84-127`.
- Chandelier도 `position.tp1_hit and atr_by_symbol is not None`일 때만 동작한다. 증거: `engine/execute/execution/position_monitor.py:520-538`.
- 실제 `bot.py` 호출은 `monitor.check_and_act(mark_prices)`뿐이다. 증거: `bot.py:2470`.
- `main.py` 단회 실행 경로도 `monitor.check_and_act(mark_prices)`뿐이다. 증거: `main.py:240-260`.

영향:

- BTC fast SL과 Chandelier 테스트가 있어도 실제 runtime position loop에서는 작동하지 않는다.
- “동적 손절/트레일링이 있다”는 보고와 실제 운용 상태가 어긋난다.

개선:

- `bot.py`와 `main.py`에서 snapshot 15m candles 또는 기존 ATR builder를 이용해 `atr_by_symbol`을 생성하고 monitor에 전달한다.
- ATR이 없으면 `atr_missing`을 action/report에 남겨 “비활성인지, 데이터 부족인지”를 구분한다.
- 테스트: `bot.py`/`main.py` source-order 또는 integration test, `PositionMonitor` runtime ATR pass-through, BTC fast SL/Chandelier action 발생 확인.

Phase:

- **Phase 3 P0 immediate**: 동적 position manager의 실제 손절/트레일링 동작 보정.
- **Phase 5 regression**: native protection/monitor loop와 함께 runtime evidence 확인.

#### P0-2. `PARTIALLY_FILLED` 상태 불일치

**판정:** broker는 partial fill을 상태에 반영하지만 upper layer는 실패처럼 취급한다.

코드 증거:

- `binance_virtual`은 `OrderStatus.PARTIALLY_FILLED`도 executedQty 기준으로 fill을 만들고 `_apply_local_position_update()`를 호출한다. 증거: `engine/execute/execution/binance_virtual.py:662-689`.
- `PositionMonitor._close_partial()`은 `filled/new`만 성공으로 본다. 증거: `engine/execute/execution/position_monitor.py:578-609`.
- `PositionMonitor._close_full()`도 `filled/new`만 성공으로 본다. 증거: `engine/execute/execution/position_monitor.py:543-573`.
- `ActionExecutor._call_broker()`도 `filled`만 성공으로 본다. 증거: `engine/learn/ai_native/action_executor.py:478-492`.

영향:

- TP1 partial fill 후 실제 수량은 줄었지만 `tp1_hit` / `partial_tp1_done`이 설정되지 않을 수 있다.
- 다음 tick에서 같은 TP1/SL/exit intent가 재시도될 수 있다.
- action journal에는 실패처럼 남고, broker local state는 이미 변해 analytics가 뒤틀릴 수 있다.

개선:

- 공통 helper `is_order_effectively_applied(result)`를 도입해 `FILLED`, `PARTIALLY_FILLED`를 구분한다.
- partial fill은 `success=True`, `partial=True`, `remaining_qty`, `filled_qty`를 journal/trade log에 남긴다.
- TP1은 partial fill이면 `partial_tp1_done=True`로 완전 확정하지 말고 `partial_tp1_pending_remaining` 상태를 두거나, 다음 reduce-only 재시도를 idempotency key로 제어한다.
- 테스트: monitor TP1 partial fill, full close partial fill, ActionExecutor partial/full/add-on partial fill, duplicate reduce-only 방지.

Phase:

- **Phase 5 P0**: partial-fill/retry/idempotency hardening.
- **Phase 3 dependency**: action evidence/journal 신뢰도 확보.

#### P0-3. scalp->swing 승격 시 SL retreat

**판정:** 현재 승격 로직은 기존 stop을 보존/상향하지 않고 더 넓힌다.

코드 증거:

- LONG: `new_sl = entry - current_risk * 1.5`. 기존 SL보다 아래로 이동한다. 증거: `engine/execute/execution/style_manager.py:48-58`.
- SHORT: `new_sl = entry + current_risk * 1.5`. 기존 SL보다 위로 이동한다. 증거: `engine/execute/execution/style_manager.py:70-80`.
- 이후 `position.stop_loss = new_sl`로 그대로 반영한다. 증거: `engine/execute/execution/style_manager.py:92-100`.
- 테스트도 이 후퇴를 기대값으로 고정한다. 증거: `tests/test_style_manager.py:115-156`.

영향:

- 진입 후 위험을 넓히는 동작이라 “no SL retreat”와 충돌한다.
- 수익 중 swing 전환이라는 이름으로 손실 가능 금액을 다시 키운다.

개선:

- style promotion은 `trade_style`, TP1/TP2 확장만 허용하고 SL은 `no-retreat ratchet`로 유지한다.
- 정말 swing 전환에서 SL을 넓히려면 runtime 적용이 아니라 Phase 4 candidate/backtest에서 별도 정책으로 검증해야 한다.
- 테스트: long/short promotion에서 SL이 후퇴하지 않는지, TP 확장과 style 변경만 되는지 검증.

Phase:

- **Phase 3 P0 immediate**: 동적 position manager safety invariant.
- **Phase 4 deferred idea**: “swing 전환 시 SL 재확장”은 실험 후보로만 평가.

#### P0-4. monitor 기반 static pyramiding이 `CRYPTO_ADDON_ENABLED`와 signal re-fire 원칙을 우회

**판정:** add-on 로직이 두 갈래다. scan-path `evaluate_addon()`은 default-off이고 same-direction signal re-fire를 요구하지만, `PositionMonitor`의 swing pyramiding은 settings default로 켜져 있고 매 monitor tick 수익률만으로 발동 가능하다.

코드 증거:

- `pyramiding_engine.evaluate_addon()`은 `CRYPTO_ADDON_ENABLED` default OFF와 same-side signal re-fire를 요구한다. 증거: `engine/execute/execution/pyramiding_engine.py:132-241`.
- 반면 `PositionMonitor`는 매 loop에서 `style_mgr.check_pyramid(position, mark)`를 호출한다. 증거: `engine/execute/execution/position_monitor.py:478-519`.
- `StyleManager.check_pyramid()`는 swing, max legs, TP1 미도달, profit pct만 확인한다. 증거: `engine/execute/execution/style_manager.py:102-133`.
- `Settings` 기본값은 `swing_pyramid_max_legs=2`, `swing_pyramid_profit_pct=1.0`, leg ratios 0.50/0.30이다. 증거: `config/settings.py:139-147`.
- 테스트도 swing 포지션 +1.2%에서 자동 추매를 기대한다. 증거: `tests/test_position_monitor.py:355-382`.

영향:

- 대표님이 기대한 “LLM/신호 기반 add-on 가능성 판단 뒤 추매”와 별도로 static pyramiding이 작동할 수 있다.
- fee-aware R, same-direction signal quality, market microstructure, LLM confidence 없이 추가 위험이 생긴다.

개선:

- `PositionMonitor` static pyramiding은 default-off 게이트를 명확히 추가하거나, `pyramiding_engine.evaluate_addon()`로 단일화한다.
- 추매 조건을 profit pct가 아니라 net-R, same-direction fresh signal score, tier policy, spread/slippage, liquidity, partial-fill idempotency까지 통과시키는 단일 AddonDecision으로 합친다.
- 테스트: `CRYPTO_ADDON_ENABLED` off일 때 monitor pyramiding이 발생하지 않음, on일 때 same-direction signal 또는 LLM 승인 없으면 발생하지 않음.

Phase:

- **Phase 3 P0/P1**: add-on authority 단일화.
- **Phase 5**: add-on order idempotency/partial fill.

### ⚠️ P1 - 중요 부족분

#### P1-1. BE가 수수료/슬리피지 후 breakeven이 아님

코드 증거:

- BE-R은 `position.stop_loss = position.entry_price`. 증거: `engine/execute/execution/breakeven_r.py:85-94`.
- TP1 후 monitor도 `position.stop_loss = position.entry_price`. 증거: `engine/execute/execution/position_monitor.py:398-435`.
- standalone partial exit도 `position.stop_loss = position.entry_price`. 증거: `engine/execute/execution/partial_exit.py:136-141`.
- backtest simulator도 TP1 후 `pos.stop_loss = pos.entry_price`. 증거: `engine/infra/backtest/simulator.py:353-377`.

외부 기준:

- Freqtrade는 stoploss 계산에 fee가 포함된다고 명시한다. 또한 leverage 사용 시 같은 자본 위험이 더 작은 가격 움직임에서 발생한다고 설명한다. Source: https://docs.freqtrade.io/en/stable/stoploss/
- Freqtrade leverage 문서는 leveraged bot을 계정 단독 사용자로 가정하고 liquidation level을 계산한다고 설명한다. Source: https://www.freqtrade.io/en/stable/leverage/

현재 비용 해석:

- 기본 fee 0.04% each side + slippage 1bp each side이면 roundtrip cost는 notional 0.10%다.
- margin 기준 체감 비용은 3x 약 0.30%, 10x 약 1.00%다.
- 하지만 runtime BE와 R metric은 이 차이를 반영하지 않는다.

개선:

- 공통 유틸 추가: `roundtrip_cost_pct_notional`, `roundtrip_cost_pct_margin`, `net_breakeven_stop_price`, `gross_r_multiple`, `net_r_multiple`.
- BE stop은 exact entry가 아니라 fee/slippage를 보전한 가격으로 이동한다.
- 기본 buffer는 `max(roundtrip_cost_pct_notional, min_secure_r * initial_risk_pct)` 형태가 적절하다. 예: `min_secure_r=0.1~0.2`는 Phase 4에서 sensitivity test.

#### P1-2. gross/net R, notional/margin return 스키마가 섞임

코드 증거:

- `trade_logger._compute_pnl_pct()`는 fee를 빼지만 entry notional 기준이다. margin/ROE가 아니다. 증거: `engine/learn/review/trade_logger.py:275-294`.
- `trade_logger._compute_r_multiple()`는 fee/slippage/leverage 없는 gross price-distance R이다. 증거: `engine/learn/review/trade_logger.py:411-442`.
- backtest `pnl_r`는 fee를 뺀 net R이다. 증거: `engine/infra/backtest/simulator.py:316-350`.
- shadow `would_pnl_pct`는 단순 가격 이동률이다. 증거: `engine/learn/review/shadow_runner.py:240`, `engine/learn/review/shadow_runner.py:311`.

현재 analytics 확인:

- `scripts/llm_entry_param_analytics.py --json`: 810 decisions, 629 applied, matched_closed 1, unmatched 628.
- `scripts/llm_tp_sl_outcome_analytics.py --json`: 90 action records, 27 management actions analyzed, 24 closed matches, 3 unmatched.
- action summary는 `TIGHTEN_SL` 21건, `TRAIL_LOOSE` 6건이며 `ADD_PARTIAL` summary는 현재 분석 결과에 없다.

개선:

- 모든 close/outcome record에 아래 필드를 병행 저장한다.
  - `gross_r_multiple`
  - `net_r_multiple`
  - `pnl_pct_notional_net`
  - `pnl_pct_margin_net` 또는 `roe_pct_net`
  - `fee_usdt`
  - `slippage_cost_usdt`
  - `leverage`
  - `initial_margin_usdt`
  - `roundtrip_cost_pct_notional`
  - `roundtrip_cost_pct_margin`
- Phase 4 candidate promotion은 gross R이 아니라 `net_expectancy_r`, `net_profit_factor`, `pnl_pct_margin_net` 중 최소 하나를 필수로 사용한다.

#### P1-3. ActionExecutor 최종 가격 clamp 부족

코드 증거:

- reviewer sanitize는 존재한다. 증거: `engine/learn/ai_native/llm_reviewer.py:100-232`.
- 그러나 `ActionExecutor`는 `TIGHTEN_SL`에서 `float(new_sl)`를 그대로 `position.stop_loss`에 대입한다. 증거: `engine/learn/ai_native/action_executor.py:308-318`.
- `EXTEND_HORIZON`은 `new_tp2`를 그대로 반영한다. 증거: `engine/learn/ai_native/action_executor.py:328-336`.
- `DOWNGRADE_HORIZON`은 `new_tp1`을 그대로 반영한다. 증거: `engine/learn/ai_native/action_executor.py:338-346`.

영향:

- reviewer를 거치지 않은 테스트/미래 호출/수동 호출/버그성 response가 들어오면 executor가 마지막 방어선 역할을 하지 못한다.
- “LLM proposes, deterministic clamps decide” 원칙이 최종 실행 모듈에 완결되어 있지 않다.

개선:

- `ActionExecutor` 내부에 `validate_sl_update()`와 `validate_tp_update()`를 추가한다.
- LONG/SHORT 방향성, current SL 대비 no retreat, entry/current/TP 순서, max distance, NaN/inf, tick-size normalization을 최종 검증한다.
- rejection은 journal에 `executor_level_reject:*` reason으로 남긴다.

#### P1-4. LLM TRAIL action이 실제 trailing stop과 연결되지 않음

검색 범위:

- `rg trail_atr_mult bot.py engine tests scripts`

확인 결과:

- `ActionExecutor`는 `position.trail_atr_mult` 속성만 세팅한다. 증거: `engine/learn/ai_native/action_executor.py:320-326`.
- inspected scope에서 이 속성을 읽어 Chandelier/BTC fast SL/monitor ratchet에 반영하는 runtime consumer는 찾지 못했다.
- `engine/risk/risk/tp_policy.py`에는 policy field로 `trail_atr_mult`가 있지만, LLM action result의 dynamic attr 소비 경로는 확인되지 않았다.

개선:

- 둘 중 하나로 정리해야 한다.
  - 실제 action: LLM trail mode를 `position.dynamic_trail_mode`, `position.dynamic_trail_atr_mult`로 저장하고 Chandelier/ATR ratchet에서 소비.
  - advisory only: broker/state 변경 없음으로 `executed=False`, `reason=advisory_only_not_wired`로 journal.

#### P1-5. add-on fill 로그와 weighted avg accounting 불일치

코드 증거:

- scan add-on 경로는 `TradeLogger.merge_addon_entry()`를 호출해 weighted avg와 fee를 반영한다. 증거: `bot.py:1979-1992`, `engine/learn/review/trade_logger.py:769-852`.
- `PositionMonitor._pyramid_add()`는 order submit만 하고 inspected scope에서 trade_logger merge 호출이 보이지 않았다. 증거: `engine/execute/execution/position_monitor.py:647-683`.
- `ActionExecutor.ADD_PARTIAL` journal broker meta는 fill price/qty만 저장하고 fee/slippage는 저장하지 않는다. 증거: `engine/learn/ai_native/action_executor.py:488-492`.

개선:

- add-on order path를 하나로 통합한다.
- 모든 add-on fill은 weighted avg, cumulative fee, add-on fee, slippage, previous/new avg entry, previous/new SL/TP를 trade log와 action journal에 동시에 남긴다.

---

## 4. External Research Summary

| Source | 핵심 참고점 | 이번 레포트 적용 |
|---|---|---|
| Binance USD-M New Order docs | Futures order endpoint는 `POST /fapi/v1/order`, `reduceOnly`, `positionSide`, `newClientOrderId` 같은 execution semantics가 있다. | reduce-only/idempotency/fill status를 Phase 5에서 명확히 추적해야 함. Source: https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/New-Order |
| Binance Modify Order docs | USD-M modify order는 현재 LIMIT order modification만 지원한다고 설명한다. | STOP/TP/trailing 보호 주문 변경은 modify 기대가 아니라 cancel-replace/reconcile 설계가 필요. Source: https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/Modify-Order |
| Binance Leverage Bracket docs | symbol별 notional bracket, max initial leverage, maint margin ratio가 존재한다. | add-on/position sizing은 단순 leverage cap 외 bracket/maint margin evidence로 Phase 5 강화 필요. Source: https://developers.binance.com/docs/derivatives/usds-margined-futures/account/rest-api/Notional-and-Leverage-Brackets |
| Binance Change Initial Leverage docs | leverage는 symbol별 `POST /fapi/v1/leverage`로 설정되고 1~125 범위다. | 프로젝트 max 10x 제한은 안전 정책으로 유지하되, report는 margin-return 기준을 별도 표기해야 함. Source: https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/Change-Initial-Leverage |
| Freqtrade Stoploss docs | stoploss 계산에 fee가 포함되고, stoploss-on-exchange는 network overhead 없이 exchange에서 보호하지만 너무 타이트하면 위험하다고 설명한다. leverage에서는 작은 가격 움직임이 큰 자본 손실이 된다. | exact-entry BE는 순손익 BE가 아니며, tight SL/TP 데이터는 promotion evidence로 부적합. Source: https://docs.freqtrade.io/en/stable/stoploss/ |
| Hummingbot PositionExecutor source | Triple barrier 구조가 stop loss, take profit, time limit, trailing stop을 하나의 executor에서 관리하고, net PnL은 fees를 뺀다. | CRYPTO_PROJECT도 TP/SL/time/trail/add-on을 단일 position-management state machine으로 통합하는 게 더 안전. Source: https://raw.githubusercontent.com/hummingbot/hummingbot/development/hummingbot/strategy_v2/executors/position_executor/position_executor.py |
| QuantConnect trailing stop docs | trailing stop은 동적 stop market이고, 유리한 방향으로만 stop price가 움직이며 gap/slippage 시 stop price 보장 없음. | SL ratchet 단방향성과 fill slippage 반영을 테스트해야 함. Source: https://www.quantconnect.com/docs/v2/writing-algorithms/trading-and-orders/order-types/trailing-stop-orders |
| Backtrader StopTrail docs | StopTrail은 가격이 유리하게 움직일 때만 stop을 갱신하고, 불리한 방향 갱신은 폐기한다. | style promotion/LLM tighten/trail 모두 공통 no-retreat helper를 써야 함. Source: https://www.backtrader.com/blog/posts/2017-03-22-stoptrail/stoptrail/ |

---

## 5. Better Design Ideas

### A. Position Management State Machine 단일화

현재는 정적 monitor, style manager, pyramiding engine, LLM ActionExecutor, backtest simulator가 각각 TP/SL/BE/add-on 규칙을 일부씩 갖는다. 이 구조에서는 같은 “BE”도 runtime/backtest/LLM path에서 다르게 동작한다.

제안:

- `PositionManagementDecision`을 단일 DTO로 둔다.
- 입력: position, mark, ATR, micro, tier policy, LLM proposal, risk constraints.
- 출력: `sl_update`, `tp_update`, `partial_exit`, `full_exit`, `addon`, `trail_mode`, `reason`, `evidence`.
- static rule과 LLM proposal은 producer이고, 최종 consumer는 deterministic validator 하나로 통과시킨다.

적용:

- Phase 3에서 작은 버전: 공통 SL/TP update validator부터.
- Phase 5에서 order intent/idempotency까지 합류.

### B. Net-R 기반 BE와 Add-on

현재 R은 대부분 price-distance gross R이다. add-on은 gross 1R에 도달해도 fee/slip 후 net edge가 낮을 수 있다.

제안:

- add-on trigger: `net_r_multiple >= threshold` + `same_dir_signal_score fresh` + `spread/slippage ok` + `tier confidence floor`.
- BE trigger: `net_breakeven_stop_price` + optional `secure_r_buffer`.
- report: gross R은 참고, promotion은 net R만 사용.

### C. LLM 세부 가격 판단은 “제안”으로만 유지하고 deterministic envelope 강화

대표님 아이디어처럼 LLM에 상황과 가중치를 주고 세부 수치를 판단하게 하는 방향은 가능하다. 단, 지금 형태 그대로면 executor 최종 clamp가 약하다.

제안:

- LLM prompt는 `candidate_levels`를 내고, deterministic policy가 `accepted_levels`로 변환한다.
- LLM은 숫자 제안, deterministic layer는 no-retreat, fee-aware BE, exchange precision, min/max distance, liquidation buffer, bracket/margin cap을 적용한다.
- journal에는 `llm_proposed`, `deterministic_adjusted`, `final_applied`, `reject_reason`을 모두 저장한다.

### D. Trail action을 실제 ATR ratchet으로 승격하거나 advisory로 격하

현재 `TRAIL_LOOSE/TIGHT`가 실제 SL을 바꾸지 않는다면 성과 분석에서 오염이 생긴다.

제안:

- `TRAIL_TIGHT`: Chandelier ATR mult를 1.0~1.5 범위로 적용.
- `TRAIL_LOOSE`: Chandelier ATR mult를 2.5~4.0 범위로 적용.
- LLM mult는 clamp 후 dynamic trail state에 저장하고, 다음 monitor cycle이 SL ratchet을 수행.
- 이 연결 전에는 `executed=false`로 journal 처리.

### E. Partial-fill aware order state

제안:

- `OrderApplyStatus`: `not_applied`, `partially_applied`, `fully_applied`.
- `PositionIntentKey`: `symbol/side/intent/source/request_id`.
- partial exit/add-on/full exit 모두 같은 intent가 pending/partial이면 중복 주문 금지.
- journal에는 original qty, filled qty, remaining qty, retry count를 남긴다.

---

## 6. Tests run and result:

보고서 작성 전 read-only 확인:

- `python3 scripts/session_bootstrap.py` - PASS.
- `python3 scripts/llm_entry_param_analytics.py --json` - PASS when redirected to `/tmp/llm_entry_param_analytics_report.json`.
  - 핵심 결과: 810 decisions, 629 applied, matched_closed 1, unmatched 628.
- `python3 scripts/llm_tp_sl_outcome_analytics.py --json` - PASS when redirected to `/tmp/llm_tp_sl_outcome_analytics_report.json`.
  - 핵심 결과: 90 action records, 27 management actions analyzed, closed matches 24, unmatched 3.

초기 탐색 중 `head -c`로 JSON 출력을 끊은 1회 실행은 `BrokenPipeError`가 발생했다. 이는 스크립트 로직 실패가 아니라 pipe consumer가 먼저 종료된 결과라, 위의 파일 리디렉션 실행으로 다시 검증했다.

보고서/Phase board 문서 변경 후:

- `python3 scripts/prompt_drift_audit.py` - PASS.

---

## 7. Checks before next task:

다음 패치 전 확인 순서:

1. `bot.py`, `main.py`: `PositionMonitor.check_and_act()`에 ATR 전달 경로 추가.
2. `engine/execute/execution/position_monitor.py`: `PARTIALLY_FILLED` success semantics, TP1 partial state, static pyramiding gate.
3. `engine/execute/execution/style_manager.py`: promotion no-retreat clamp.
4. `engine/execute/execution/breakeven_r.py`, `engine/execute/execution/partial_exit.py`, `engine/infra/backtest/simulator.py`: fee/slippage-aware BE 통일.
5. `engine/learn/ai_native/action_executor.py`: final SL/TP validator, trail action wiring/advisory 처리, add-on fee/slippage journal.
6. `engine/learn/review/trade_logger.py`, analytics scripts: gross/net/margin return schema 추가.
7. Run targeted tests plus safety invariant:
   - `python3 -m pytest tests/test_position_monitor.py tests/test_style_manager.py tests/test_imp061_breakeven_r.py tests/test_imp203_action_executor.py`
   - `python3 -m pytest tests/test_executor_exit_integration.py tests/test_chandelier_stop.py tests/test_btc_fast_sl.py`
   - `python3 scripts/safety_invariant_check.py --paths <changed files>`

---

## 8. Phase impact:

- **Phase 3 remains ACTIVE/PARTIAL.** 동적 position manager는 구조가 있으나 P0 safety/behavior mismatch를 먼저 패치해야 action evidence를 신뢰할 수 있다.
- **Phase 4 remains PARTIAL.** candidate/backtest promotion 기준은 gross R이 아니라 net-R/margin-return 기준으로 바꿔야 한다.
- **Phase 5 remains PARTIAL.** partial fill, idempotency, native STOP/TP cancel-replace/reconcile은 execution hardening 핵심 남은 과제다.
- **Phase 6 remains BLOCKED.** 현 상태에서 self-evolution/policy tuning은 outcome evidence와 metric schema가 부족하다.

---

## 9. Ideas found:

| Idea | Disposition | Target |
|---|---|---|
| PositionManagementDecision state machine | Defer after P0 patch | Phase 3 -> Phase 5 |
| Net-R and margin-return outcome schema | Apply next as Phase 3 metric patch | Phase 3/4 |
| LLM proposed vs deterministic accepted levels dual logging | Defer until ActionExecutor clamp patch | Phase 3 |
| Partial-fill-aware order apply status and idempotency key | Apply in execution hardening patch | Phase 5 |
| Dynamic trail action wired to Chandelier ATR multiplier | Apply after ATR wiring and ActionExecutor clamp | Phase 3 |

---

## 10. Applied now:

- Created this consolidated audit report.
- Ran current analytics scripts to verify evidence counts.
- Updated Phase board imported session result row.

No runtime, broker, `.env`, kill-switch, endpoint, or trading behavior was changed.

---

## 11. Deferred to phase:

- **Phase 3 P0:** ATR wiring, style promotion no-retreat, static pyramiding gate/unification.
- **Phase 3 P1:** fee/slippage-aware BE/net-R utility, ActionExecutor final clamp, trail action wiring/advisory fix.
- **Phase 4:** backtest/shadow report schema using net-R and margin-return, parameter sensitivity for BE buffer/trailing values.
- **Phase 5:** partial fill, retry, reduce-only/add-on idempotency, native STOP/TP/disaster-SL reconciliation.
- **Phase 6:** self-evolution only after matched net-R outcomes reach minimum evidence floor.

---

## 12. 확인된 한계와 개선방안:

- **외부 GitHub 코드 line rendering 한계:** Hummingbot raw source가 web renderer에서 minified single-line처럼 표시됐다. 그래도 `PositionExecutor`의 control barrier, net PnL, trailing stop 구조는 확인했다. 다음 구현 전에는 필요 시 GitHub clone이 아니라 공식 raw 파일 특정 commit을 직접 저장하지 않고 line-targeted web/open 또는 package docs로 재확인한다. Target: Phase 3 design reference.
- **실제 Binance 통신 검증 미수행:** 현재 학교 Wi-Fi/kill-switch 상황상 runtime collector나 exchange call은 실행하지 않았다. 이번 보고서는 코드/문서/로컬 로그 기준이다. Runtime reset 또는 monitored `binance_virtual` 검증은 대표님 승인 후 Phase 3/5 validation에서 진행한다.
- **부분 체결 실거래 재현 없음:** partial fill 위험은 코드 상태 불일치로 확인했지만 실제 testnet partial fill 이벤트를 새로 발생시키지 않았다. 우선 단위/통합 테스트로 재현 가능한 fake broker 케이스를 만들고, 이후 Phase 5 runtime validation에서 exchange-history-backed reconciliation으로 확인한다.

---

## 13. Blocked items requiring 대표님 decision:

없음.

다만 runtime 재시작, kill-switch reset, `.env` 값 변경, 외부 credential 변경, live/mainnet execution은 이번 보고서 범위 밖이며 별도 대표님 승인이 필요하다.
