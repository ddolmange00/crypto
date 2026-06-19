# 2026-06-03 BNBUSDT scalp TP/SL cause report

## 목적

대표님이 2026-06-03 KST 텔레그램 화면을 기준으로 질문한 다음 이슈를 클로드에게 전달하기 위한 원인 분석 보고서다.

- 진입 알림은 스윙처럼 보이는데 `/positions`에서는 `SCALP (단타)`로 취급되는 이유
- `/positions`의 `추매: 스윙 승격 후 활성` 문구가 현재 스윙 승격을 의미하는지 여부
- 단타인데 BNBUSDT SL/TP가 너무 멀리 잡힌 이유
- 왜 BNB만 이런 것처럼 보였는지

본 보고서는 코드 변경 없이 읽기 전용 확인만 정리한다.

## 핵심 결론

1. 이번 BNBUSDT 포지션은 실행/장부 기준으로 `scalp`가 맞다.
2. 텔레그램 진입 알림의 `스타일: PERSONA_SWING_TREND+LLM_ENTRY_PARAMS`는 실제 `trade_style`이 아니라 `signal.preset_name` 표시값이다.
3. `/positions`의 `추매: 스윙 승격 후 활성`은 "현재 스윙"이라는 뜻이 아니라, 현재 포지션이 swing이 아니므로 추매는 스윙 승격 이후에만 활성화된다는 안내 문구다.
4. SL/TP가 멀어진 직접 원인은 `LongShortRatioExtreme` scalp 신호에 `PERSONA_SWING_TREND`, `LLM_ENTRY_PARAMS`, `structural_stop` 보정이 순차 적용됐기 때문이다.
5. BNB 전용 현상은 아니다. 로그상 BTC/ETH/XRP도 `structural_stop`으로 SL/TP가 확장됐다. 다만 당시 `/positions`에는 BNB만 오픈 포지션으로 남아 있어 BNB만 특이해 보였다.
6. BNB가 이번 조합에 걸린 이유는 `LongShortRatioExtreme`가 ADX 28 미만에서는 허용되지만, 페르소나 분류는 ADX 25 이상 및 추세방향 일치에서 `SWING_TREND`를 부여할 수 있기 때문이다. BNB는 `entry_reason`상 ADX 26으로 이 겹치는 구간에 걸렸다.

## 확인된 런타임/장부 상태

- `bash scripts/restart_bot.sh --status`
  - 봇 가동 중: `PID=90184`
- `python3 scripts/crypto_ledger_audit.py --json`
  - `total_trades`: 325
  - `open_positions`: 1
  - `position_state_records`: 1
  - `broker_position_records`: 1
  - `orphan_position`, `stale_position`, `duplicate_active_position`, `mode_mismatch`, `size_mismatch`, `ledger_only_stale`: 모두 0

따라서 이 분석 시점에는 장부 불일치나 중복 오픈 포지션 문제는 확인되지 않았다.

## 질문 1. 왜 진입은 스윙처럼 보였는데 취급은 단타인가

### 확인된 사실

실제 주문/장부 기준 BNBUSDT는 `scalp`다.

- `reports/binance_virtual_orders.jsonl`
  - order id: `cpv-99ce6b24ebfa`
  - symbol: `BNBUSDT`
  - side: `sell`
  - signal_engine: `LongShortRatioExtreme`
  - trade_style: `scalp`
  - stop_loss: `679.4199576390574`
  - take_profit: `655.0950635414139`
  - take_profit_2: `640.5001270828279`
- `data/trade_log.json`
  - symbol: `BNBUSDT`
  - entry_id: `2bf1ab6a`
  - engine_name: `LongShortRatioExtreme`
  - trade_style: `scalp`
  - sl_basis: `structural`
  - entry_reason: `LSR=2.66 (극단 롱 과열 > 2.5); ADX 26`
  - volatility_zone: `crisis`

### 코드 근거

- `engine/decide/signal/long_short_ratio_signal.py`
  - 이 엔진 문서/코드상 `trade_style = "scalp"`이다.
  - 숏 진입 반환부에서도 `trade_style="scalp"`, `engine_name="LongShortRatioExtreme"`로 반환한다.
- `engine/infra/notify/telegram.py`
  - 텔레그램 진입 알림의 `스타일:`은 `signal.trade_style`이 아니라 `signal.preset_name.upper()`를 출력한다.
- `engine/execute/execution/persona_classifier.py`
  - 페르소나 적용 시 `preset_name`에 `+PERSONA_{persona}`를 붙인다.
- `engine/learn/ai_native/entry_parameter_policy.py`
  - LLM entry parameter 적용 시 `preset_name`에 `+LLM_ENTRY_PARAMS`를 붙인다.

### 원인

텔레그램의 `스타일: PERSONA_SWING_TREND+LLM_ENTRY_PARAMS`는 포지션의 실제 거래 스타일이 아니라 보정 경로 라벨이다. `/positions`의 `SCALP (단타)`가 실제 `trade_style`에 더 가깝다.

## 질문 2. 왜 `/positions`에 `추매: 스윙 승격 후 활성`이 떠 있나

### 코드 근거

- `bot.py`
  - addon이 비활성화되어 있으면 `추매: 미설정`
  - addon은 켜져 있지만 현재 `_style_val != "swing"`이면 `추매: 스윙 승격 후 활성`
  - 현재 style이 swing이고 TP1 미도달, 최대 legs 미도달이면 추매 예상가를 표시

### 원인

이 문구는 현재 포지션이 이미 스윙으로 승격됐다는 뜻이 아니다. 현재 BNB 포지션은 scalp라서 추매가 바로 가능하지 않고, 스윙 승격이 된 뒤에만 추매 로직이 활성화된다는 상태 안내다.

## 질문 3. 단타인데 왜 SL/TP가 너무 멀리 잡혔나

### 실제 BNB 처리 순서

`/tmp/cryptobot.out` 기준으로 BNBUSDT는 다음 순서로 가격 구조가 바뀌었다.

1. `LongShortRatioExtreme` 원 신호 생성
   - 엔진 의도: LSR 극단 과열 역행 단기 진입
   - 코드상 기본 구조: SL = 1.0 ATR, TP1 = 1.5R, TP2 = 2.5R, `trade_style="scalp"`

2. `PERSONA_SWING_TREND` 적용
   - 로그: `IMP-087 PERSONA BNBUSDT short persona=SWING_TREND`
   - SL/TP가 1차로 넓어짐
   - 예시 로그:
     - SL `674.609831 -> 679.529661`
     - TP1 `662.310254 -> 659.850339`
     - TP2 `657.390424 -> 650.010678`

3. `LLM_ENTRY_PARAMS` 적용
   - 로그: `[entry_parameter_policy] applied BNBUSDT conf=0.85`
   - SL/TP가 다시 조정됨
   - 예시 로그:
     - SL `679.529661 -> 675.593797`
     - TP1 `659.850339 -> 660.834305`
     - TP2 `650.010678 -> 651.978610`

4. `structural_stop` 적용
   - 로그: `structural_stop BNBUSDT`
   - SL을 최근 구조 무효화 지점 너머로 widen-only 확장
   - TP도 RR 보존을 위해 같은 비율로 확대
   - 실제 로그:
     - SL `675.593797 -> 679.419958`
     - distance `0.0088 -> 0.0145`
     - factor `x1.65`
     - `+TP scaled (RR preserved)`

### 최종 거리

진입가 `669.59` 기준:

- SL `679.42`: 약 1.47%
- TP1 `655.10`: 약 2.16%
- TP2 `640.50`: 약 4.34%

### 코드 근거

- `engine/execute/execution/structural_stop.py`
  - default ON: `CRYPTO_STRUCTURAL_STOP_ENABLED` 기본값 1
  - widen-only: 더 넓은 구조적 SL일 때만 적용
  - 구조 레벨: 최근 N봉 스윙 고/저점 + ATR buffer
  - TP scale: `CRYPTO_STRUCTURAL_STOP_SCALE_TP` 기본값 1이라 RR 보존을 위해 TP도 확대
  - max distance cap: 기본 3%

### 원인

단타 신호 자체가 넓게 만든 것이 아니라, 단타 신호가 진입 후 `SWING_TREND` 페르소나와 `structural_stop` 보정을 함께 받으면서 SL/TP가 스윙성 geometry처럼 커졌다.

## 질문 4. 왜 바로바로 조정되지 않았나

### 확인된 사실

초기 LLM/AI Native의 `TIGHTEN_SL` 제안은 차단됐다.

`/tmp/cryptobot.out`:

- `2026-06-03 01:33:55`
- `BNBUSDT SHORT -> TIGHTEN_SL`
- `exec=False`
- reason: `early_sl_guard:early_block hold=57s<180s & r=0.0<0.50`

### 코드 근거

- `engine/execute/execution/stop_tighten_guard.py`
  - default ON: `CRYPTO_EARLY_SL_GUARD_ENABLED`
  - 기본 최소 보유시간: 180초
  - 기본 최소 우호 이동: 0.5R
  - 둘 중 하나도 충족하지 못하면 진입 직후 SL 조임을 차단

### 추가 확인

초기 57초의 TIGHTEN_SL은 차단됐지만, 이후 가격이 우호적으로 움직이자 별도 pre-TP 이익트레일은 작동했다.

`/tmp/cryptobot.out`:

- `2026-06-03 01:57:38`
  - `이익트레일(pre-TP): BNBUSDT 숏 @ 664.6200 SL 679.4200 -> 674.3064`
- `2026-06-03 01:59:37`
  - `이익트레일(pre-TP): BNBUSDT 숏 @ 664.4700 SL 674.2464 -> 674.1564`
- `2026-06-03 02:00:09`
  - `이익트레일(pre-TP): BNBUSDT 숏 @ 664.4100 SL 674.1464 -> 674.0964`

### 원인

"아예 조정이 안 됨"은 아니다. 진입 직후의 LLM TIGHTEN_SL은 early SL guard가 정상적으로 차단했고, 이후 우호 이동이 발생한 뒤에는 pre-TP 트레일이 SL을 당겼다.

## 질문 5. 왜 BNB만 이런 것처럼 보였나

### 확인된 사실 1: BNB 전용 현상은 아님

`/tmp/cryptobot.out`에서 BTC/ETH/XRP도 structural stop 확장 로그가 확인됐다.

예시:

- ETHUSDT
  - `SL 1947.337655 -> 1978.000345`
  - distance `0.0088 -> 0.0246`
  - factor `x2.81`
- XRPUSDT
  - `SL 1.248587 -> 1.263568`
  - distance `0.0088 -> 0.0209`
  - factor `x2.38`
- BTCUSDT
  - `SL 68292.189972 -> 68912.606244`
  - distance `0.0067 -> 0.0158`
  - factor `x2.37`
- BNBUSDT
  - `SL 675.593797 -> 679.419958`
  - distance `0.0088 -> 0.0145`
  - factor `x1.65`

따라서 structural stop 확장은 BNB만의 전용 현상이 아니다.

### 확인된 사실 2: BNB는 현재 오픈 포지션이라 화면에 남았다

ledger audit 기준 `open_positions=1`이었다. 이 때문에 `/positions` 화면에는 BNB만 남아 BNB 특이 현상처럼 보였다.

### 확인된 사실 3: BNB는 심볼별 프리셋에 없다

`.env`의 `PRESET_PER_SYMBOL`:

```text
{"BTCUSDT":"SCALP_CROWN","SOLUSDT":"SOL_CROWN","ETHUSDT":"SCALP_CROWN","XRPUSDT":"SCALP_CROWN"}
```

BNB는 명시 매핑이 없으므로 `bot.py`에서 기본 `active_preset` 경로를 탄다. 로그상 BNB는 다음처럼 잡혔다.

```text
Symbol 'BNBUSDT' -> preset 'TRIPLE_CROWN' (13 engines)
```

단, optional engine은 여러 프리셋에 붙을 수 있으므로 "BNB가 TRIPLE_CROWN이라서만 발생했다"는 단정은 맞지 않다. 확인된 차이는 BNB가 BTC/ETH/XRP/SOL처럼 명시적인 심볼별 scalp/symbol preset을 받지 않는다는 점이다.

### 확인된 사실 4: 이번 BNB는 `LongShortRatioExtreme + ADX 26 + crisis` 조합

`data/trade_log.json`:

- `engine_name`: `LongShortRatioExtreme`
- `trade_style`: `scalp`
- `entry_reason`: `LSR=2.66 (극단 롱 과열 > 2.5); ADX 26`
- `volatility_zone`: `crisis`
- `sl_basis`: `structural`

`LongShortRatioExtreme` 코드:

- ADX가 28 이상이면 차단한다.
- BNB는 ADX 26이라 엔진 입장에서는 허용 구간이다.

`persona_classifier` 코드:

- ADX가 25 이상이고 포지션 방향이 1h 추세와 같으면 `PERSONA_SWING_TREND`를 줄 수 있다.
- BNB 숏 당시 1h trend는 bearish로 기록되어 있어 숏 방향과 일치했다.

### 핵심 원인

BNB는 `LongShortRatioExtreme` 엔진의 허용 상한인 ADX 28 미만과 페르소나 `SWING_TREND` 하한인 ADX 25 이상이 겹치는 25~28 구간에 걸렸다. 즉 "scalp contrarian entry는 허용되지만 swing-trend geometry 보정은 적용될 수 있는" 경계 구간이다.

이 경계 구간이 이번 BNB 현상의 가장 중요한 구조적 원인이다.

## 최근 scalp 거리 비교

2026-06-02 이후 `trade_log.json`에서 scalp 포지션의 SL 거리 상위 예시는 다음과 같다.

- SOLUSDT / DonchianVolumeBreakout / structural
  - SL 약 2.86%, TP1 약 4.00%, TP2 약 8.11%
- SOLUSDT / DonchianVolumeBreakout / structural
  - SL 약 2.31%, TP1 약 3.09%, TP2 약 5.46%
- BNBUSDT / LongShortRatioExtreme / structural
  - SL 약 1.47%, TP1 약 2.16%, TP2 약 4.34%
- ETHUSDT / Breakdown / structural
  - SL 약 1.43%, TP1 약 1.77%, TP2 약 3.69%

반대로 과거 BNB scalp 중 더 짧은 예시도 있다.

- 2026-06-02 06:18 KST BNBUSDT / Scalp3m
  - SL 약 0.86%
- 2026-06-02 12:23 KST BNBUSDT / Scalp1mAlma
  - SL 약 0.75%

따라서 "BNB 심볼 자체가 항상 SL/TP가 멀다"는 결론은 확인되지 않았다. 이번 케이스는 특정 엔진/페르소나/구조적 스탑 조합의 결과다.

## 클로드에게 넘길 점검 포인트

아래는 수정 지시가 아니라 원인 분석 기반의 후속 점검 후보이다.

1. 표시 라벨 분리
   - 현재 텔레그램 `스타일:`은 `preset_name`을 보여준다.
   - `trade_style=scalp/day/swing`과 `persona/LLM_ENTRY_PARAMS/structural_stop` 같은 보정 라벨을 분리 표시할지 검토.
   - 목적: 대표님이 본 화면처럼 "스윙 진입처럼 보이는데 왜 단타냐" 혼동 제거.

2. `LongShortRatioExtreme`와 `PERSONA_SWING_TREND` 경계 조정
   - 현재 LSR 엔진 허용: ADX < 28
   - 현재 SWING_TREND 가능: ADX >= 25 and with_trend=True
   - ADX 25~28 구간에서 scalp 엔진이 swing geometry를 받을 수 있음.
   - 후보:
     - LSR 엔진 결과는 `PERSONA_SWING_TREND` 대신 `COUNTER_SCALP` 또는 scalp 계열로 강제할지 검토
     - 또는 LSR 엔진의 ADX 차단 기준과 persona 기준을 일관화할지 검토
   - 주의: 단순히 structural stop을 끄면 노이즈 즉사 방지 목적이 훼손될 수 있음.

3. structural stop의 scalp 적용 범위 점검
   - 현재 default ON, widen-only, RR 보존 TP scale.
   - scalp에서 너무 넓어질 때 max cap만으로 충분한지 검토.
   - 후보:
     - engine별 cap
     - trade_style별 cap
     - `LongShortRatioExtreme` 전용 max distance
     - `sl_basis=structural` 적용 시 텔레그램에 `구조적 SL 적용` 명시

4. BNB 심볼별 프리셋 매핑 검토
   - BNB는 현재 `PRESET_PER_SYMBOL`에 없음.
   - 로그상 `TRIPLE_CROWN`으로 평가된다.
   - BNB를 `SCALP_CROWN` 또는 별도 BNB preset으로 명시할지 검토.
   - 단, optional engine이 공통으로 붙는 구조이므로 이 조치만으로 LSR/structural 조합이 완전히 사라진다고 단정하면 안 된다.

5. 조기 조정 UX/로그 개선
   - early SL guard가 차단한 것과 pre-TP trail이 이후 작동한 것을 Telegram/상태 명령에서 더 명확히 보여줄지 검토.
   - 현재는 사용자가 "바로 조정 안 됨"으로 느끼기 쉽다.

## Phase 영향

- 코드/설정 변경 없음.
- Phase 상태 변경 없음.
- 런타임 정책 변경 없음.
- Binance mainnet/live trading 관련 변경 없음.

## 검증에 사용한 주요 파일/경로

- `pipeline/improvements/PHASE_STATUS.md`
- `.env`
- `bot.py`
- `engine/infra/notify/telegram.py`
- `engine/decide/signal/long_short_ratio_signal.py`
- `engine/execute/execution/persona_classifier.py`
- `engine/learn/ai_native/entry_parameter_policy.py`
- `engine/execute/execution/structural_stop.py`
- `engine/execute/execution/stop_tighten_guard.py`
- `data/trade_log.json`
- `reports/binance_virtual_orders.jsonl`
- `/tmp/cryptobot.out`

## 검증에 사용한 주요 명령

```bash
bash scripts/restart_bot.sh --status
python3 scripts/crypto_ledger_audit.py --json
rg -n "BNBUSDT|structural_stop BNBUSDT|early_sl_guard" /tmp/cryptobot.out
rg -n "structural_stop (ETHUSDT|XRPUSDT|BTCUSDT|SOLUSDT)" /tmp/cryptobot.out
rg -n "cpv-99ce6b24ebfa|\"symbol\": \"BNBUSDT\"|\"trade_style\": \"scalp\"" reports/binance_virtual_orders.jsonl
rg -n "\"symbol\": \"BNBUSDT\"|\"entry_id\": \"2bf1ab6a\"|\"engine_name\": \"LongShortRatioExtreme\"|\"sl_basis\": \"structural\"|\"entry_reason\": \"LSR=2.66" data/trade_log.json
```

## 확인된 한계와 개선방안

- 본 보고서는 원인 분석 및 전달용 문서이며, 수정은 수행하지 않았다.
- 후속 수정이 필요하면 클로드가 위 `점검 포인트` 중 어느 항목을 적용할지 선택하고, risk/execution/LLM management 변경 여부에 따라 `AGENTS.md` 검증 매트릭스를 따라야 한다.
- 특히 `structural_stop`, `persona_classifier`, `LongShortRatioExtreme`를 수정하는 경우 진입 geometry와 리스크 산정에 영향을 주므로 단순 표시 수정과 분리해서 검증해야 한다.
