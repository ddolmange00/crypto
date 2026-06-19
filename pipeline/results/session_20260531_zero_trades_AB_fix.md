# 세션 결과 — 매매 0건 근본대응 A+B + 활성화 (2026-05-31)

> 상태: **코드 완료·검증·.env 활성**. **봇 재시작 필요**(현 PID 70302 는 구코드).
> 전체 pytest **2545 passed, rc=0** (회귀 0).

## 1. 근본원인 진단 (실측)
매매 0건 = 신호는 정상 발생하나 게이트가 전량 차단. 저널 실측:
- persona router(IMP-087, aggressive ON)가 모든 신호 SL/TP 를 `dataclasses.replace` 로 덮어씀.
- 횡보/역추세 regime → SCALP_REVERT(0.7×ATR)/COUNTER_SCALP(0.8×ATR) 로 TP 강등.
- reward~0.5% < 왕복 cost 0.13% → `fee_edge_blocked`(breakeven_wr 0.549>ceiling 0.45) + `seq_blocked`(R:R<1.0) 전량 차단.
- **게이트는 정상**(음수기대 스캘프 거름). 문제 = 작은 스캘프 TP 만 나오고 큰 TP 스윙이 짓눌림.

대표님 결정: 손실매매 양산 X → **좋은 자리 잡는 고확신 스윙 엔진 추가** (A+B 한 쌍).

## 2. 구현 (3 IMP)
- **IMP-273 (B) persona 강등방지**: `persona_classifier.apply_persona_to_signal` 초입에 가드 —
  `trade_style=="swing"` 또는 `analysis_score≥CRYPTO_PERSONA_PRESERVE_MIN_SCORE(75)` 신호는
  persona override 면제(원본 geometry 보존). 플래그 `CRYPTO_PERSONA_PRESERVE_SWING_ENABLED`.
- **IMP-274 RS/섹터 인프라**: 신규 `engine/observe/analysis/relative_strength.py` (순수) —
  `compute_relative_strength`(유니버스 횡단 수익률 순위+vs_btc) / `compute_sector_strength`.
  bot.py 스캔루프 universe-wide 1회 산출 → `dataclasses.replace` 로 snapshot 에 per-symbol 주입
  (`MarketSnapshot.relative_strength`/`sector_strength` 신규 Optional 필드). 플래그 `CRYPTO_RS_ENABLED`.
- **IMP-275 (A) MTF Confluence Swing**: 신규 `engine/decide/signal/multi_tf/mtf_confluence_swing.py` —
  4H+1H EMA20/50 정렬 + RS 주도주 게이트 + 1h RVOL≥1.5 + 1H EMA20 눌림 + 트리거 재개.
  SL 1.8×ATR / TP 2.5R·3.5R, `trade_style="swing"`(→B가 보존). majors 4종. 플래그 `CRYPTO_MTF_SWING_ENABLED`.
  `_build_optional_signal_engines_from_env` 등록 + `_KNOWN_ENGINES` 추가.

## 3. 변경 파일
- `engine/execute/execution/persona_classifier.py` (B)
- `engine/observe/analysis/relative_strength.py` (신규, IMP-274)
- `engine/observe/scanner/market_data.py` (MarketSnapshot 2필드 추가)
- `bot.py` (RS 산출+주입 배선, A 엔진 등록)
- `engine/decide/signal/multi_tf/mtf_confluence_swing.py` (신규, A)
- `engine/learn/ai_native/scenario_analyzer.py` (_KNOWN_ENGINES +MTFConfluenceSwing)
- `tests/`: test_relative_strength(10) + test_mtf_confluence_swing(9) + test_imp087_persona_router(+5) + conftest 격리 픽스처
- `.env`: 3 플래그 활성

## 4. 검증
- 신규 테스트 24건 + 전체 **2545 passed rc=0** (회귀 0).
- conftest `.env` 누출 격리 픽스처 추가(누출 4건 사전 적발·해결).
- 런타임 플래그 로드 실증(load_dotenv override=True → 3 플래그 True), candles_4h 100봉 라이브 충족 확인.
- **백테 불가**: simulator 단일심볼 → cross-symbol RS 주입 불가 → 테스트넷 관측이 검증 venue.

## 5. 다음 (재시작 후 관측)
- 봇 재시작 → `MTFConfluenceSwing` 진입 + `IMP-273 persona PRESERVE` 로그 + fee_edge 통과 확인.
- A 는 majors 풀-confluence 정렬 시에만 발화(소수정예) — 즉시 안 떠도 정상(횡보 대기).
- 2~4주 관측 후 RS 임계/RVOL/eq 튜닝. 향후: RS-backtest 인프라(완전검증) / 섹터순위 정교화.

## 6. 동시 완료 (이 세션 앞부분)
- IMP-272 liquidation TTL/prune, IMP-227 추세전환 승격 활성화, Activation Board 정합화(aggressive 모드 실측).
