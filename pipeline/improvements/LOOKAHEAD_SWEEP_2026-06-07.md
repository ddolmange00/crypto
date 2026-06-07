# lookahead-bias sweep — backtest/signal/learning (2026-06-07)

> 자율 /goal 중 except-masking sweep 에 이어, **lookahead(미래데이터 누설, S0 클래스)** 를
> 5 모듈군 병렬 워크플로로 사냥. 58 findings: **50 safe-verified**(주요 경로 lookahead-안전 확인)
> + **1 S0**(fixed) + 1 med(config-gated, 정상) + 나머지 low.

## ✅ S0 FIXED (commit 69c65b4, Codex high "fix correct: yes")
**engine/backtest/simulator.py — HTF forming-bar lookahead**
- `_build_snapshot._higher_slice`(:207) + `_closed_higher_slice`(:273) 이 `b.timestamp < current_ts`
  (HTF **open** time)로 필터 → current_ts 를 포함하는 **미완성(forming) HTF 바**(종가=미래)를 끼움.
  15m primary 의 3/4 바가 미완성 1h 바를 봄(4h/1d 더 심함).
- signal 엔진(trend_pullback/breakdown/cvd/elliott/fib)의 1h/4h/1d close·EMA·ADX 필터가 미래 종가
  peek → **모든 백테 결과 인플레.** live(_drop_forming_bar=ON, 닫힌 바만)와 parity 도 깨졌었음.
  주석의 'forming bar never included' 는 거짓.
- **수정**: tf_duration 을 바 간격으로 도출 → 닫힌 바만(open+tf_delta ≤ current_ts). 백테 118 +
  regime parity green. **영향: SHORT_CHAMPION/regime 데이터(cb45544)는 인플레 → 재측정**(정성결론
  'regime-conditional' 은 유지 예상).
- **잔존 S2(Codex)**: tf_delta=bars[1]-bars[0] 가 leading gap/중복 시 부정확(정상 Binance 캐시는 무관;
  중복 timestamp 면 tf_delta=0→strict-< 폴백=그 degenerate 바만 재누설). 멀티소스 추가 시 min-positive
  spacing 으로 하드닝 권장.

## med (1) — config-gated, 현재 정상
**engine/scanner/market_data.py:234** — `_drop_forming_bar`(CRYPTO_DROP_FORMING_BAR, default ON)가
라이브 6엔진의 forming-bar repaint 를 막는 **정합 컨트롤**. default-ON 정상. **=0 으로 끄면** intrabar
repaint(forming 바 종가를 확정처럼) 재유입 → **끄지 말 것**(owner 결정 영역).

## ✅ 50 safe-verified (주요 lookahead-안전 확인)
signal 엔진 evaluate()는 시점고정 snapshot 만 소비, indicator 는 rolling(center-aligned 아님),
학습 reconstructor 는 closed position 만(미청산 제외), dynamic_regime US/BTC 슬라이스는 (위 수정 후)
닫힌 바만. → 시스템의 lookahead 위생은 전반적으로 양호(except 위 1 S0).
