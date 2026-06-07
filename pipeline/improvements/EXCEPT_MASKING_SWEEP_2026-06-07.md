# except-masking sweep — 광역 except 가 코드버그를 silent-degrade 로 위장 (2026-06-07)

> 자율 /goal 중, backtest `timedelta` NameError 가 `except Exception` 에 'US indices unavailable'
> 로 위장돼 regime 이 조용히 degrade 한 버그(commit cc032c2)를 발견 → **같은 패턴을 8 모듈군
> 병렬 워크플로로 사냥.** 총 136 findings(high 19 / med 51 / low·cosmetic 나머지).

## 패턴
`try: <import·속성·함수호출·dict키·unpack ...> except Exception: <silent fallback>` 에서, try 블록이
**코드버그 예외**(NameError/AttributeError/TypeError/KeyError/ImportError — 계약 드리프트·import 누락 등)를
낼 수 있는데, except 가 그걸 **데이터 unavailable 처럼 삼키고 의미있는 동작을 조용히 degrade**.

## 처리됨 (2 / 19 high) ✅
- **simulator.py US-indices** (timedelta 미import) → cc032c2 (import + except 를 코드버그 re-raise 로 narrow).
- **action_executor._kill_blocks** (kill-switch fail-OPEN) → aa9be95 (entry-like fail-CLOSED, Codex 검증).

## 잔존 17 high — **현재 미발화(dormant)** robustness debt
라이브 로그(/tmp/cryptobot.log)에 해당 경고 0건 = 계약 현재 intact, **지금 버그 아님**. FUTURE 리팩터가
계약을 깨면 silent degrade 할 위험. **권장 수정: except 를 (NameError, AttributeError, ImportError,
TypeError, KeyError) re-raise 로 narrow** + 데이터/네트워크/parse 만 graceful. **codex_required**(risk/
execution/signal 다수) — 한 번에 하나씩 per-case 판정(일부는 의도적 broad 일 수 있음, 0-A).

### regime → neutral silent degrade 군 (timedelta 동형)
- engine/scanner/market_data.py:28 — regime→'neutral' (signal threshold cell 공급 상실)
- engine/analysis/session_risk_schedule.py:289 — regime→'NEUTRAL' (RVOL×regime 세션사다리 상실)
- engine/signal/regime_preset_selector.py:83 — regime→'NEUTRAL' (preset 스위칭 무력화)
- engine/execution/regime_side_gate.py:72 — regime None→방향대칭 favorability 미적용(long-bias 부활)
- engine/analysis/daily_bias_report.py:272 — BTC 도미넌스 score 누락
- bot.py:1794 — IMP-021 risk-OFF→CORE preset 전환 silent 비활성

### gate/품질필터 silent skip 군
- engine/execution/setup_quality_gate.py:52 — has_verified_profile False→setup_quality 게이트 skip
- engine/execution/executor.py:378 — _gate_score raw(long-bias) 폴백 + side_permission_blocked skip
- engine/execution/executor.py:652 — SEQ fail-open(seq_mode None·size_mult 1.0)→품질·사이징 게이트 무력
- engine/signal/tier_entry_filter.py:92 — adx None→BTC ADX<18 무추세 하드블록 비활성
- bot.py:2997 — WS scalp C등급(block tier) 필터 silent 우회
- bot.py:1945 — IMP-101 orphan 신규진입 전면차단 불변식 silent 우회

### 학습/기록/관리 군
- engine/ai_native/orchestrator.py:335 — trend_reversal classify None→AB-0020/0021 트리거 영영 미발화
- engine/analysis/confluence.py:224 — VWAP 위치 score silent 0 degrade
- engine/review/trade_logger.py:609 — r_history 빈리스트→Kelly 동적사이징 전역 silent 비활성
- engine/backtest/simulator.py:898 — 엔진 신호 silent skip(엔진 코드버그가 '미발화'로 위장)
- engine/backtest/simulator.py:956 — alt_gate 코드버그가 '진입차단'으로 위장
- bot.py:3933 — monitor tick SL/TP/TIME_STOP/trail 집행 silent 실패(logger.error 는 있음·데몬 지속)

## med 51 — 우선순위 낮음(파일:라인은 워크플로 결과 보존). low/cosmetic 66 제외.
