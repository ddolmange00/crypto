# CRYPTO_PROJECT Implementation Review - 2026-05-16

대상: 최근 구현된 CRYPTO_PROJECT 전체 파일
목적: 현재 구현을 운영/테스트넷 장기 구동 전에 검수하고, 보완 우선순위를 정리한다.

## 결론

전체 테스트는 통과하지만, 운영 안전 관점에서는 아직 바로 켜면 안 되는 구조적 이슈가 있다.

가장 큰 문제는 세 가지다.

1. `binance_virtual` 중심 운영 정책과 문서/테스트/실행 가드가 아직 완전히 정렬되지 않았다.
2. confluence가 long 기준으로 설계되어 short-favored 환경에서 short signal까지 막을 수 있다.
3. Binance virtual broker와 position monitor의 포지션 상태/청산 경로가 risk gate와 fill 상태를 완전히 보장하지 못한다.

## P0 - 즉시 수정 필요

### 1. Binance virtual/testnet 중심 정책 정렬이 필요하다

파일:
- `config/settings.py:170-173`
- `main.py:126-145`
- `main.py:222-236`
- `bot.py:583-597`
- `AGENTS.md`
- `README.md`
- `docs/SYSTEM_ARCHITECTURE.md`
- `tests/test_settings.py`

현상:
- 프로젝트 방향은 paper 제거 후 Binance virtual/testnet 중심으로 바뀌었다.
- 그런데 `AGENTS.md`와 일부 기존 문서에는 아직 “default paper” 정책이 남아 있다.
- `run_once(..., execute_signals=True)`와 `python3 bot.py` 기본 실행은 testnet 주문 흐름으로 바로 갈 수 있다.
- testnet 주문 자체는 목표에 맞지만, “스캔만 할 것인지 / testnet 주문까지 보낼 것인지”가 명령 레벨에서 더 명확해야 한다.

위험:
- 외부 AI가 `AGENTS.md` 기준으로 paper 복구를 시도하거나, 반대로 현재 코드 기준으로 문서 안전정책을 무시할 수 있다.
- 단순 smoke 실행과 실제 testnet 주문 실행이 섞이면, 테스트넷 포지션/로그가 의도보다 빨리 늘어날 수 있다.
- testnet이어도 실제 exchange API state가 남기 때문에 재시작, partial fill, reduce-only 검증이 더 중요해진다.

권장 수정:
- SSOT를 “paper 제거, Binance virtual/testnet 기본, mainnet/live 절대 차단”으로 정렬한다.
- `AGENTS.md`, `README.md`, `SYSTEM_ARCHITECTURE.md`, 테스트명을 모두 testnet-first 정책에 맞춰 수정한다.
- `--once`에는 스캔 전용 옵션을 계속 유지한다. 현재 `--no-execute`는 유용하므로 삭제하지 않는다.
- 실행 시작 시 Telegram/CLI에 `BINANCE VIRTUAL EXECUTION ENABLED`를 명확히 표시한다.
- mainnet URL, live mode, 비승인 endpoint 차단 테스트는 더 강화한다.

### 2. Short signal이 short-favored 환경에서 차단될 수 있다

파일:
- `engine/observe/analysis/confluence.py:121-137`
- `engine/decide/signal/breakdown_signal.py:69-71`
- `engine/decide/signal/volatility_contraction.py`
- `engine/decide/signal/liquidation_recover.py`
- `engine/decide/signal/funding_flow.py`

현상:
- `confluence.py`는 `market_bias.block_long`이면 reason을 추가하고 `verdict="BLOCK"`으로 만든다.
- 이 reason은 long 진입 차단에는 맞지만, short 진입에는 유리한 정보일 수 있다.
- 그런데 short engine들은 `analysis.verdict == "BLOCK"`이면 바로 `None`을 반환한다.
- `orderbook.signal == "strong_sell"`도 long에는 차단 사유지만 short에는 보조 호재일 수 있다.

위험:
- 시스템 목표인 “롱이 유리한 날은 롱, 숏이 유리한 날은 숏”이 깨진다.
- 가장 숏을 봐야 하는 risk-off 구간에서 short engine이 꺼질 수 있다.

권장 수정:
- `analyze_snapshot(snapshot, side="long"|"short")`처럼 방향 인자를 도입한다.
- 또는 `CryptoAnalysisReport`에 `block_long`, `block_short`를 분리한다.
- signal engine은 자기 방향의 block flag만 보도록 바꾼다.
- 테스트 추가:
  - risk-off market bias에서 long은 block, short는 allow 후보가 되는 케이스
  - strong_sell orderbook이 long에는 penalty, short에는 confidence boost가 되는 케이스

### 3. Binance virtual broker의 short/exit local state가 불안정하다

파일:
- `engine/execute/execution/binance_virtual.py:280-288`
- `engine/execute/execution/binance_virtual.py:340-387`
- `engine/risk/risk/risk_engine.py:103-115`
- `engine/risk/risk/risk_engine.py:163-200`

현상:
- SELL short entry 시 `Position(... side=PositionSide.SHORT)`를 넣지 않아 기본값 LONG으로 저장된다.
- reduce-only SELL은 risk engine에서 “broker preflight”로 넘기지만, Binance virtual broker preflight는 open long 존재 여부를 검증하지 않는다.
- 같은 심볼에 기존 long이 있을 때 SELL non-reduce short entry를 막는 명시 규칙이 없다.
- Binance one-way position mode에서는 SELL non-reduce가 새 short가 아니라 long 감소/청산으로 처리될 수 있다.

위험:
- local broker state가 실제 testnet state와 어긋난다.
- short 포지션이 long으로 인식되어 correlation risk, PnL, TP/SL, Telegram 표시가 틀어질 수 있다.
- reduce-only 안전장치가 브로커/거래소 응답에 과도하게 의존한다.

권장 수정:
- short entry local update에 `side=PositionSide.SHORT`를 명시한다.
- reduce-only BUY/SELL 모두 broker preflight에서 open position side와 quantity를 검증한다.
- 같은 심볼 opposite entry는 hedge mode를 명시적으로 지원하기 전까지 risk gate에서 차단한다.
- Binance virtual order에는 position mode 정책을 문서화한다. 기본은 one-way로 가정하고 `positionSide`를 쓰지 않는다면 같은 심볼 양방향은 금지한다.

## P1 - 운영 안정성 전에 수정 필요

### 4. PositionMonitor가 SL/TP 청산을 risk gate 없이 broker에 직접 보낸다

파일:
- `engine/execute/execution/position_monitor.py:119-152`
- `engine/execute/execution/position_monitor.py:172-192`

현상:
- `_pyramid_add()`는 risk engine을 확인한다.
- 하지만 `_close_full()`과 `_close_partial()`은 `broker.submit_order()`를 직접 호출한다.
- `RiskEngine.evaluate_order()`의 `should_block_exit()` 경로를 타지 않는다.
- 또한 `result.status.value in {"filled", "new"}`를 성공으로 보고, TP1에서는 즉시 `tp1_hit=True`, `stop_loss=entry_price`를 반영한다.

위험:
- `ALL_BLOCK` kill switch가 청산까지 막아야 할 때 우회될 수 있다.
- Binance가 `NEW`만 반환했는데 실제 fill 전 local state가 바뀔 수 있다.
- partial fill, cancel, reject 후에도 TP/SL 상태가 이동한 것으로 기록될 수 있다.

권장 수정:
- 모든 `submit_order()` 앞에 risk gate를 통과시킨다. reduce-only도 예외 없이 `RiskEngine.evaluate_order()`를 호출한다.
- local position mutation은 `FILLED` 이후에만 수행한다.
- `NEW`/`PARTIALLY_FILLED`는 monitor가 별도 poller/reconciliation에 넘기고 상태를 보류한다.

### 5. Runtime state store가 실행 루프에 아직 연결되지 않았다

파일:
- `engine/infra/state/*`
- `main.py`
- `bot.py`
- `engine/execute/execution/binance_virtual.py`

현상:
- position/exposure/cooldown/regime/session store는 존재하지만, 실행 루프와 broker reconciliation에 연결되어 있지 않다.
- Binance virtual broker도 시작 시 testnet account position을 조회하지 않는다.

위험:
- bot 재시작 시 open position을 잊는다.
- testnet에 포지션이 남아 있는데 로컬은 빈 상태라고 판단할 수 있다.
- cooldown, 연속 손절, stop 이동 여부가 프로세스 재시작 후 사라진다.

권장 수정:
- startup sequence:
  1. session state start/heartbeat
  2. broker account/position sync
  3. position/exposure state load
  4. mismatch 발견 시 신규 진입 block
- execution 후 `PositionStateStore`와 `ExposureStateStore`를 업데이트한다.
- monitor의 SL/TP 이동도 state store에 기록한다.

### 6. Exchange filter layer가 아직 없다

파일:
- `engine/execute/execution/executor.py:75-87`
- `engine/execute/execution/binance_virtual.py`

현상:
- quantity는 8자리 floor만 적용한다.
- Binance symbol별 `stepSize`, `tickSize`, `minQty`, `minNotional` 검증이 없다.

위험:
- testnet order reject가 늘어난다.
- reject가 전략 실패인지 exchange filter 실패인지 구분하기 어렵다.

권장 수정:
- `engine/execute/execution/binance_filters.py` 추가
- exchangeInfo public endpoint를 캐시한다.
- executor가 `OrderRequest` 생성 전에 quantity/price를 symbol filter에 맞춰 정규화한다.
- 테스트:
  - step size floor
  - min notional rejection
  - tick size price normalization

## P2 - 전략/리뷰 품질 보완

### 7. TradeLogger가 실제 execution과 연결되어 있지 않다

파일:
- `bot.py:331-348`
- `bot.py:423-432`
- `engine/learn/review/trade_logger.py`

현상:
- `_run_scan_once()`에서 execution 성공 후 `trade_logger.log_trade()`를 호출하지 않는다.
- monitor loop는 `trade_logger.update_position_price()`만 호출한다.
- `TradeLogger`는 open trade가 없으면 MFE/MAE update를 skip한다.

위험:
- MFE/MAE, pair matching, PnL 통계가 실제 체결과 연결되지 않는다.
- 전략 회고용 로그가 비어 있거나 실제와 다를 수 있다.

권장 수정:
- entry fill 시 `log_trade()` 호출
- reduce-only exit fill 시 반대 side로 `log_trade()` 호출
- `OrderFill.fee`, `signal.reason`, `mode`, `trade_style`를 함께 저장

### 8. TrendPullback swing 조건이 현재 verdict 체계와 맞지 않는다

파일:
- `engine/decide/signal/trend_pullback.py:143-155`

현상:
- swing 조건이 `analysis.verdict == "GO"`를 요구한다.
- 현재 confluence verdict에는 `GO`가 없다. 값은 `BLOCK`, `STRONG_LONG`, `ALLOW_LONG`, `WAIT`, `AVOID`다.

위험:
- TrendPullback 기반 swing 승격 진입이 사실상 발생하지 않는다.

권장 수정:
- `analysis.verdict in {"STRONG_LONG", "ALLOW_LONG"}` 등 실제 enum에 맞춘다.
- swing 진입 테스트를 추가한다.

### 9. Daily bias / session event gate가 중복되거나 약하게 연결되어 있다

파일:
- `bot.py:628-641`
- `bot.py:438-484`
- `engine/observe/analysis/session_risk_schedule.py`
- `engine/observe/analysis/daily_bias_report.py`

현상:
- bot 시작 시 daily bias는 live data 없이 빈 입력으로 초기화된다.
- `get_session_context()`는 FOMC/econ release flags를 받을 수 있지만, 실제 호출부에서는 인자를 넘기지 않는다.
- 이벤트 차단은 snapshot analysis와 daily bias에 흩어져 있다.

위험:
- 이벤트 window 차단 근거가 여러 레이어에 분산되어 디버깅이 어려워진다.
- 특정 시작 시점에는 daily STAND_DOWN이 비어 있을 수 있다.

권장 수정:
- event calendar output을 session context에도 주입한다.
- entry block reason을 하나의 report에 모은다.
- Telegram alert에 `event gate`, `market bias`, `session`을 함께 표시한다.

### 10. 문서/정책 파일 간 충돌이 있다

파일:
- `AGENTS.md`
- `CLAUDE.md`
- `README.md`
- `docs/SYSTEM_ARCHITECTURE.md`
- `config/settings.py`
- `tests/test_settings.py`

현상:
- `AGENTS.md`는 default mode가 항상 paper라고 한다.
- `CLAUDE.md`와 tests는 `binance_virtual` 기본을 전제로 한다.
- README도 paper default 문구와 current behavior가 섞여 있다.
- 사용자의 현재 운영 방침은 paper 제거 후 Binance virtual/testnet 중심 테스트다.

위험:
- 외부 AI가 서로 다른 정책을 기준으로 수정할 수 있다.
- 테스트가 안전정책 위반을 “정상”으로 고정할 수 있다.

권장 수정:
- SSOT를 하나로 정한다. 현재 방침 기준으로는 “paper 제거, Binance virtual/testnet 기본, mainnet/live 절대 차단”이 맞다.
- 테스트도 “default binance_virtual”과 “mainnet/live 차단”, “scan-only 옵션 유지”를 검증하도록 정리한다.

## 테스트 현황

실행한 명령:

```bash
python3 main.py --health
python3 -m pytest tests/ -q
```

결과:
- health 통과
- 전체 unit test 통과

주의:
- 현재 테스트는 `binance_virtual` 기본 정책을 일부 승인하고 있지만, 문서와 실행 UX가 아직 완전히 정렬된 것은 아니다.
- “테스트 통과 = 운영 안전”은 아니다. testnet에서도 exchange state, partial fill, reduce-only reconciliation이 남는다.

## 추천 수정 순서

1. testnet-first 정책 문서/테스트 정렬 및 mainnet 차단 테스트 강화
2. side-aware confluence (`block_long`, `block_short`) 도입
3. Binance virtual short/reduce-only local state 수정
4. PositionMonitor reduce-only risk gate + fill-state handling 수정
5. state store와 broker/execution/reconciliation 연결
6. exchange filter layer 추가
7. TradeLogger execution 연결
8. swing verdict 조건 수정
9. scan-only/testnet-execution CLI 흐름을 더 명확하게 정리
