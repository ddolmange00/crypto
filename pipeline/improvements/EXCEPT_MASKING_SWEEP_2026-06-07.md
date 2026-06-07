# except-masking sweep — 광역 except 가 코드버그를 silent-degrade 로 위장 (2026-06-07)

> 자율 /goal 중, backtest `timedelta` NameError 가 `except Exception` 에 'US indices unavailable'
> 로 위장돼 regime 이 조용히 degrade 한 버그(commit cc032c2)를 발견 → **같은 패턴을 8 모듈군
> 병렬 워크플로로 사냥.** 총 136 findings(high 19 / med 51 / low·cosmetic 나머지).

## 패턴
`try: <import·속성·함수호출·dict키·unpack ...> except Exception: <silent fallback>` 에서, try 블록이
**코드버그 예외**(NameError/AttributeError/TypeError/KeyError/ImportError — 계약 드리프트·import 누락 등)를
낼 수 있는데, except 가 그걸 **데이터 unavailable 처럼 삼키고 의미있는 동작을 조용히 degrade**.

## 처리됨 ✅
- **simulator.py US-indices** (timedelta 미import) → cc032c2 (import + except 를 코드버그 re-raise 로 narrow).
- **action_executor._kill_blocks** (kill-switch fail-OPEN) → aa9be95 (entry-like fail-CLOSED, Codex 검증).

### 2026-06-07 하드닝 세션 — 잔존 17 high 전부 처리 (한 번에 하나씩, pytest 회귀 0, Codex 적대검증)
> **원칙(per-case 0-A):** 안전게이트/제어흐름 = **re-raise(fail-CLOSED)**; additive score/safe-default
> enhancement = **loud-graceful**(코드버그 ERROR 로그 + 안전 degrade 보존, crash/abort 안 함).
> 모든 narrow 후 Codex(gpt-5.5 xhigh) fail-direction 적대검증 → **채택 S0/S1=0**(아래 S1-B 제외, deferred).

**regime 그룹 (re-raise):**
- market_data.py `_resolve_market_regime` — 코드버그 re-raise(provider 가 데이터 흡수→neutral).
- session_risk_schedule.py `_resolve_regime` — 동(risk_regime).
- regime_preset_selector.py `_get_regime` — 동(+기존 warning 보존).
- regime_side_gate.py `_resolve_trend` — 동(classify_regime_cell 은 데이터→"unknown" 반환).
- daily_bias_report.py BTC.D — **per-case**: (NameError,ImportError)만 re-raise(fetch_global 의 외부
  데이터 AttributeError/ValueError 는 graceful). + **caller(bot.py _morning_bias_loop) STAND_DOWN fail-open
  방지** 위해 loud-graceful 로 정정(Codex S1).
- bot.py IMP-021 regime preset import → 직접 import(dead 식별-람다 폴백 제거).
- **caller bot.py 세션게이트(get_session_context)** — `except: pass`(BLOCKED fail-open) → 코드버그 re-raise
  (scan cycle abort=진입 fail-CLOSED, exits 별 스레드 무관). leaf narrow 실효화(Codex S1 case-2).

**gate 그룹 (re-raise, 주문 발주는 게이트 뒤=fail-CLOSED):**
- setup_quality_gate.py `has_verified_profile` + executor Block B(setup_quality) caller.
- executor Block A(regime_side, IMP-254) caller — case-3 S1 closure.
- executor SEQ 게이트 caller + seq_quality `_momentum_state` ema 데이터-safe(Codex S2).
- tier_entry_filter.py `_compute_adx`/`_compute_rsi` — **float 변환(데이터)과 indicator 호출(코드버그)
  분리**(adx() signature drift TypeError 가 None 마스킹→BTC 하드블록 fail-open 하던 Codex S1 해소).
  + caller bot.py(check_adx_tier) 코드버그 re-raise.

**학습/스코어 그룹 (loud-graceful — additive/safe-default):**
- orchestrator.py `_classify_reversal`(keystone) — 코드버그 ERROR+None(position-mgmt 라 re-raise 가
  monitor/exit 위협 → loud-graceful).
- confluence.py VWAP — 코드버그 ERROR + score 0(additive 컴포넌트 격리 보존).
- trade_logger.py `_r_history_from_positions` — 코드버그 ERROR + [](Kelly base-size 안전 폴백 보존,
  quant math 불변 Codex 확인).

**bot.py 안전 그룹:**
- IMP-101 orphan 진입차단 불변식(scan path) — 코드버그 re-raise=cycle abort(fail-CLOSED), disk OSError graceful.
- **WS orphan guard**(WS path, Codex S1-A) — 코드버그 fail-CLOSED skip(scan path #12 와 동형).
- WS-SCALP kill-switch check — `pass`(fail-OPEN) → fail-CLOSED skip(정책3, aa9be95 정합, **bonus**).
- WS-SCALP grade-C 필터 — `pass`(fail-OPEN) → fail-CLOSED skip(등급 미상=진입 안 함).
- monitor outer except — 코드버그 **CRITICAL+traceback**(daemon 절대 안 죽임, re-raise 금지=exits 보호).

**simulator(backtest, 비-codex_required) loud-graceful:**
- engine.evaluate 코드버그 DEBUG→ERROR(엔진 '미발화' 위장 차단), alt_gate 코드버그 ERROR+별도 라벨.

### S1-B 처리됨 ✅ (2026-06-07 dedicated task)
- **S1-B (해소)**: `PositionMonitor.check_and_act()` per-position 격리 추가 — for-loop body(262)
  전체를 per-iteration `try/except` 로 감싸, 한 포지션 관리 중 예외 시 `logger.critical(exc_info=True)`
  + **그 포지션만 skip(continue)** → 같은 틱의 다른 포지션 SL/TP/TIME_STOP/trail 집행 보호.
  - **순수 try-wrap**: body byte-identical(`diff -w` = `try:` + `except` 블록만 추가), `continue` 15개·
    granular try/except backstop 보존, break/return 없음(scope/계약 불변).
  - **exit fail-direction 안전**: 예외 시 그 틱만 skip·다음 틱 재시도(포지션 가둠 X). `should_block_exit()`
    는 read 실패 시 False(anti-trapping) 유지 — wrap 이 이를 안 바꿈. `_close_full()` 은 이미 내부
    try/except→False 라 SL-close 실패는 본래 격리됨(wrap 은 unguarded glue 의 진짜 backstop).
  - **회귀**: pytest 전체 PASS(exit 0) + 신규 `test_per_position_isolation_protects_other_exits`
    (bad 포지션 먼저 → opened_at.timestamp() 예외 주입 → good 포지션 SL 집행 보호 + bad 는 열린 채 retry).
  - **Codex(gpt-5.5 xhigh) 적대검증**: 불변식 (a)격리보호 (b)no-trap (c)actions 불변 (d)mask 없음 전부
    HOLD, **채택 S0/S1=0**. 잔여 S3(아래) defer.

### 잔존 (accepted, deferred)
- **S3 (defer, log-flood — Codex 안전감사 2026-06-07)**: per-position 격리 except 가 매 틱
  `CRITICAL+traceback` 를 찍어, 한 포지션이 매 틱 터지면 로그/알림 누적. **정정 아님(현 동작 유지)**:
  ① 빈도 회귀 아님(구 동작도 bot.py outer except 로 매 틱 critical 찍고 *전 포지션* skip — 신규가 엄격 우위),
  ② loud=의도(코드버그 표면화 강제 — throttle 은 진행 중 문제를 가릴 위험), ③ last-resort backstop 은
  throw-proof 하게 최소 유지(except 안 dict/throttle 로직이 터지면 격리 자체 무력화). throttle 원하면
  logging 필터 계층에 분리 추가가 옳음(별도 작업). 안전영향 0.
- **S2 (defer)**: confluence VWAP 의 TypeError code-bug 잔여(compute_vwap/_cts signature drift, additive
  라 무영향); trade_logger non-dict ledger row 가 'code bug' 로 오분류 가능(메시지 'code bug or corrupt
  ledger' 로 정직화 — 안전영향 0).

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
