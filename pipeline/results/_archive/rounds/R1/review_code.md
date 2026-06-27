# Round A 코드 품질 검수 보고 (2026-05-17)

검수 대상: WyckoffSpringEngine / WyckoffUTADEngine / AlBrooksSecondEntryEngine
및 simulator·main·engine_presets 통합 변경.

## 1. 전체 결과 요약

| 항목 | 결과 | 비고 |
|---|---|---|
| §0-A 추정 금지 | ✅ | TradeSignal·MarketSnapshot·apply_sltp_multiplier·wilder_atr·confluence.analyze_snapshot 시그니처 모두 실제 코드와 일치. 가짜 함수·필드 없음. |
| §0-B 책임 회피 | ✅ | 실제 동작 검증 (pytest 24/24 신규 PASS, 전체 370 PASS, regression 없음). silent fallback은 `apply_sltp_multiplier`가 None 반환할 때만 원본 `stop_loss`로 폴백 — 기존 엔진 동일 패턴. |
| §0-C 실전 사용 | ✅ | TODO/FIXME/pass 잔존 없음. 미사용 import/변수 없음. div-by-zero 가드 존재(`risk_per_unit <= 0` 등). |
| 추가 검수 | ⚠️ | Critical 0건, Warning 3건, Info 4건. 동작 정확성에는 문제 없으나 인지하고 가야 할 항목 존재. |

검증 실행:
- `python3 -m pytest tests/test_wyckoff_spring_signal.py tests/test_wyckoff_utad_signal.py tests/test_al_brooks_second_entry_signal.py -q` → 24 passed
- `python3 -m pytest tests/ -q` → 370 passed

## 2. 발견된 이슈

### 🔴 Critical (즉시 수정 필요)

없음.

### 🟡 Warning (개선 권장)

**W1. 이중 평가로 인한 백테스트 성능 저하** (simulator.py:473–489)

`self._engines = base_engines + [self._second_entry]`이고, 진입 평가 루프가 모든 엔진을 순회한다. 각 base engine은 1) `self._engines` 루프에서 한 번, 2) `self._second_entry.evaluate()` 내부에서 inner로 한 번 더 호출된다. 결과적으로 모든 base engine이 **봉당 2회 evaluate** 되어 백테스트 비용이 약 2배가 된다.

권장 수정 (선택 A — 캐시):
```python
# simulator.run 루프 안, 메인 평가 시 결과를 dict에 저장하고
# AlBrooks에는 캐시된 결과를 주입할 수 있도록 attach_inner_signals(snapshot, sigs)
# API를 추가하거나, AlBrooks가 외부 candidates를 인자로 받는 두 번째 API를 갖도록 한다.
```

선택 B (간단): 짧게는 두 번 평가하되 백테스트 비용을 감수 — 정합성에는 문제 없음. 라이브에서는 5분 주기이므로 영향 적음. (현재 상태도 동작은 정상.)

**W2. main.py에 preset / `enabled_engines` 필터 미적용** (main.py:173–190)

`simulator.run()`은 `config.enabled_engines`로 inner 엔진을 필터링해 "비활성 엔진 신호가 2차 진입으로 새는 것"을 방지한다. 반면 `main.py`의 `_base_engines`는 무조건 13개 전체를 attach 한다. 라이브 모드는 항상 ALL 동작 의도가 맞다면 OK, 향후 라이브에서도 preset을 적용할 계획이면 동일한 필터링을 main.py에도 노출해야 한다.

권장: 현 단계에서는 코멘트로 의도 명시.
```python
# (main.py 173 위에 주석 추가)
# 라이브 모드는 항상 ALL preset — preset 필터링은 백테스트(simulator)만 지원.
```

**W3. live(main.py) 경로에서 AlBrooks `register_stop_out` 호출 미발견** (main.py 전체)

simulator는 `closed.exit_reason == "sl"` 시점에 `register_stop_out`을 호출하지만, 라이브 경로(main.py / bot.py / executor / paper_broker / binance_virtual)에서는 SL 체결 시 메타 엔진에 통보하는 코드가 보이지 않는다. 결과적으로 **라이브에서는 AlBrooks 2차 진입이 영원히 발화하지 않는다.**

권장: bot.py 스캔 루프 또는 broker SL 체결 콜백에서 `second_entry_engine.register_stop_out(symbol, side, exit_time)` 호출 추가. 본 라운드 범위 밖이면 별도 작업 큐로 분리.

### 🟢 Info (참고)

**I1. swing 윈도우 인덱싱 확인**

Spring: `swing_end = len(c) - 2`, `swing_start = max(0, swing_end - 50)`. 마지막 2봉(스프링·리클레임 후보)을 swing window에서 정확히 제외. ✅ 테스트는 80봉, swing 윈도우 `[28:78]`, 앵커 index 30이 윈도우 내부 → swing_low가 정확히 anchor 됨.

**I2. stable-sort로 inner 우선 선택 검증**

- simulator: `candidates.sort(key=lambda x: x[0], reverse=True)` → Python의 sort는 stable, `self._engines = base + [AlBrooks]` 순서. 동률 score에서 inner가 앞 → inner 선택. AlBrooks가 가로채지 않음. ✅
- main.py: `max(candidates, key=...)` → Python `max`는 첫 최댓값을 반환. 평가 순서도 `_base + [AlBrooks]` → 동일. ✅

**I3. clear_history 호출 시점**

`simulator.run()` 진입부에서 호출 → 백테스트 간 격리 OK. ✅
라이브(bot.py) 재시작 시는 프로세스 재시작이므로 인스턴스가 새로 생성 → 자동 reset. OK.

**I4. `analysis_score + 5` 보너스**

Wyckoff Spring/UTAD가 inner로 동작할 때, 같은 봉에서 다른 엔진 + Wyckoff가 동시에 시그널 내면 Wyckoff가 +5로 우선 선택된다. 의도된 디자인이지만, 2차 진입 메타에 인수될 때도 이 +5가 inner_score로 그대로 전달되어 AlBrooks가 Wyckoff 시그널을 선호하는 경향이 생긴다. 의도 확인 필요.

## 3. 패턴 일관성 검토

기존 11개 엔진과 비교:

| 항목 | 기존 (trend_pullback / breakdown / vwap_reclaim 등) | 신규 3개 |
|---|---|---|
| `_ALLOWED_SYMBOLS` 상수 | ✅ {BTC,ETH,SOL,XRP} | ✅ 동일 |
| `from engine.decide.signal.trend_pullback import TradeSignal` | ✅ | ✅ |
| `analyze_snapshot(snapshot)` + `block_long`/`block_short` 게이트 | ✅ | ✅ (Spring/UTAD) — AlBrooks는 의도적으로 inner에 위임 |
| `apply_sltp_multiplier` 사용 | ✅ | ✅ (Spring/UTAD). AlBrooks는 inner SL을 그대로 사용 (1.5R/3R만 재정규화) — 의도 명확 |
| `adjusted[...] or stop_loss` 폴백 | ✅ | ✅ |
| `wilder_atr` ATR | ✅ | ✅ |
| `analysis_score`, `analysis_verdict`, `analysis_reasons`, `trade_style` 필드 채움 | ✅ | ✅ |
| `frozen=True` TradeSignal dataclass 사용 | ✅ | ✅ |

신규 3개 모두 기존 패턴 100% 준수. 코드 스타일·로깅(없음)·반환 dict 처리·SL/TP 계산 형식 모두 일관.

## 4. AlBrooks 메타 wrapper 특별 검수

| 검수 항목 | 결과 | 근거 |
|---|---|---|
| simulator의 attach 호출 시점 | ✅ | `__init__`에서 1회 + `run()` 시작에서 preset에 맞춰 재attach. |
| main.py의 attach 호출 시점 | ✅ | `_base_engines` 정의 직후 attach. |
| `register_stop_out` 트리거 (simulator) | ✅ | `closed.exit_reason == "sl"`에서 호출, `closed.side`·`closed.exit_time` 전달. |
| `register_stop_out` 트리거 (라이브) | ❌ | **W3 참조 — 미연결.** |
| `clear_history` 호출 (simulator) | ✅ | `run()` 진입부에서 호출. |
| `clear_history` 호출 (라이브) | N/A | 인스턴스 단명 — 봇 재시작 = 자동 reset. |
| 메타가 inner 가로채지 않는 stable-sort | ✅ | 동률 score 시 inner 우선 (I2 참조). |
| `attach_inner_engines`에서 self 제외 | ✅ | `[e for e in engines if e is not self]` — `test_no_self_loop_when_self_in_inner` PASS. |
| inner None 예외 안전 | ✅ | try/except + logger.debug. |
| 메타 자신은 `_ALLOWED_SYMBOLS` 체크 | ✅ | 라인 125. |
| 동일 방향 정확 매칭 | ✅ | `_has_recent_stop_out`는 `record.side == side`만 True 반환. `test_signal_blocked_if_stop_out_opposite_side` PASS. |
| 윈도우 10봉 = bar_seconds × 10 | ✅ | `_infer_bar_seconds` 사용으로 1m~1d 적응. |

## 5. 권장 보완 작업 (우선순위)

1. **(High) W3 라이브 broker SL 체결 → `register_stop_out` 연결** — 현재 라이브에서는 AlBrooks 2차 진입이 절대 발화하지 않음. bot.py 또는 broker 콜백에 한 줄 추가 필요. (별도 작업 분리 권장)
2. **(Medium) W1 백테스트 이중 평가 제거** — 캔디데이트 캐시 도입으로 봉당 inner evaluate 호출 절반으로 감소.
3. **(Low) W2 main.py에 preset 의도 코멘트 추가** — 향후 혼란 방지.
4. **(Low) I4 Wyckoff `+5` 보너스가 메타 inner 선택을 왜곡할 수 있음 — 의도 재확인.**
