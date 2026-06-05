# 엔진/게이트 정밀 감사 — 2026-05-30 (#2+#3 통합)

> 목적: "잘못된 유형으로 공부"하는 사고 차단. 31개 진입 엔진 + 공용 지표 라이브러리 + Tier1 디스패처를
> 9개 서브에이전트 배치로 **lookahead · 방향/기하/RR · 퀀트 로직** 3축 코드라인 단위 감사.
> 방식: 읽기 전용, file:line 인용, 추측 금지. 헤드라인 2건은 총괄(나)이 직접 재검증.
> 범위: 모든 엔진 evaluate()/on_event() 전문 + 의존 지표 함수.

## 0. 총평 (가장 중요)

- **방향 부호(side) 오류: 0건.** mean-reversion(KeltnerRSI/Scalp3m), contrarian(FundingContrarian/LSR/FearGreed),
  CVD divergence, Wyckoff Spring(long)/UTAD(short), Tier1 전부 부호 정확. → **"방향을 거꾸로 학습"하는 위험은 없음.**
- **기하/RR 불변식(long: SL<entry<TP1≤TP2 / short 반대): 사실상 전부 통과.** 거의 모든 엔진이 `risk<=0`,
  `ATR<=0`, 명시적 ordering guard 보유. div-by-zero / None 가드 양호.
- **결론: 유형 자체는 대체로 건전.** 학습 오염 위험은 (a) 1개 엔진의 분기 死, (b) systemic forming-bar
  parity gap, (c) 1개 엔진의 RR 인플레이션 — 이 3가지에 집중됨. 나머지는 실행품질/문서드리프트/휴면.

---

## P0 — 검증 완료, 학습 오염 직결, 우선 수정

### P0-1. [CRITICAL] LiquidationRecover SHORT 분기 영구 도달 불가 (총괄 직접 검증)
- **증거:** `market_data.py:308-309` — short 청산 cascade → `liquidation_usdt = -_magnitude` (음수).
  `liquidation_recover.py:72` — `if liq is None or liq < self._liq_threshold: return None` (`_liq_threshold`=+200,000).
  음수는 항상 `< +200,000` → line 72 에서 early-return → SHORT 분기(`:137-176`)는 의도 트리거(숏 청산)로 **절대 미실행**.
- **영향:** 라이브에서 LiquidationRecover 는 사실상 long-only. 이 엔진의 SHORT attribution 데이터는 null/비정합 →
  Loop A/D 가 이 엔진의 숏을 "학습할 데이터가 없음"으로 오인. **학습 오염 직결.**
- **수정:** gate 를 `abs(liq) < threshold` 로, 분기를 `sign(liq)` 기준으로 (양수→long-recovery, 음수→short-recovery).
  옵션 플래그 불필요(명백한 버그). 회귀 테스트 + StaticMarketDataClient 에 음수 liq 픽스처 추가.

### P0-2. [HIGH/systemic] forming-bar repaint = backtest-live parity gap (총괄 직접 검증)
- **증거:** `binance_live_client.py:124` `get_candles` 가 `/fapi/v1/klines` 전 행 매핑 — 마지막 forming 캔들 미드롭.
  `market_data.py` 스냅샷 빌드에서도 `[:-1]` 드롭 없음. → 라이브 `candles[-1]`=미완료 바.
  9/9 배치 공통 확인: 모든 엔진이 `candles[-1].close/high/low/volume` 를 final 로 취급, `entry=last.close`.
- **백테스트는 clean:** `simulator.py:195` `slot=primary[max(0,i-99):i+1]` → `[-1]`=완결된 과거 바 i;
  진입 i, 청산 체크 i+1+ → 백테스트엔 forming 문제 없음.
- **영향:** (1) 라이브 진입이 미완료 바 조건으로 발화 → intrabar repaint(나타났다 사라짐), 진입가 비최종.
  (2) **백테스트 edge > 라이브 edge** (parity gap) → Loop B 백테스트 파생 파라미터가 낙관 편향.
  최악은 고속 TF: Day5m Supertrend flip(구조상 repaint), Scalp1m/Alma EMA·ALMA 크로스, Scalp3m BB 터치.
  주의: 방향/유형은 그대로 — **type 학습은 오염 X, 측정 edge 가 낙관 편향**.
- **미검증:** 라이브 스캔(300초 주기)이 바 마감에 phase-align 되는지 — 안 되면 15m 바를 형성 중 3회 관측.
- **수정 후보(결정 필요):** (A) 데이터 레이어 단일 수정 — fast-TF/REST 경로에서 forming 바 드롭(전 엔진 일괄).
  (B) 엔진별 트리거를 `[-2]`(완결)로 이동 + `[-2].close` 진입(랙 1바). (A) 가 parity(task #9) 와 정합적.
- **결과(2026-05-30, 방식 A 채택·완료):** `LiveMarketDataClient._closed_candles` — limit+1 fetch 후 forming 봉 드롭(봉 수 보존, Elliott len==100 가드 확인). flag `CRYPTO_DROP_FORMING_BAR` default ON, REST 경로만(Static/backtest/WS-close 무영향). 코드 확인 트레이드오프: 실행 MARKET 현재가 + entry_distance_floor 는 SL/TP 넓히기만 → entry 앵커가 closed 종가(bar age×변동성 오차)이나 repaint 제거가 우선. 신규 테스트 4 + 전체 2417 PASS. 봉 재시작 필요. 잔여: WS candles_1m[-1] race(close-트리거로 대부분 완화) 후속.

---

## P1 — 실제 결함, 코드레벨, 격리됨

### P1-1. [NEEDS FIX] VolatilityContraction 가장-가까운-SL 선택 → R 인플레이션
- `volatility_contraction.py:173-178` — `stop_loss = max(recent_low, sl_atr, sl_mid)` (롱). 셋 중 **가장 가까운** SL 선택
  의도(주석 "R:R↑")가 `risk_per_unit` 를 몇 틱으로 압축 → 명목 RR(1.5/3.5) 비현실적, whipsaw 손절 다발.
- **영향:** 이 엔진의 RR·net-R 학습 신호 왜곡. **수정:** risk_per_unit 최소 ATR 분수 floor, 또는 합리적 최원거리 SL 사용.
- 옵션 플래그로 신/구 SL 로직 토글 권장(효과 분리).
- **결과(2026-05-30):** floor 구현 완료(`CRYPTO_VOLCON_SL_FLOOR_ENABLED`, default OFF). 단독 백테(BTCUSDT 15m 3y): floor f=0.5=OFF 동일(미발동), f=0.75 악화. + 엔진 net-negative(PF 0.73). **default OFF 유지.** VolatilityContraction=15m scalp → 주인님 방법론대로 백테 아닌 **테스트넷 관찰 attribution 으로 튜닝**(feedback_backtest_vs_testnet). 따라서 P0-2 forming-bar 수정이 이 관찰 데이터 품질에 직접 기여 → 우선순위 상승.

### P1-2. [NEEDS FIX / §0-C] VWAPReclaim 死코드 + no-op knob
- `vwap_reclaim_signal.py:42` `_ADX_MEAN_REVERT_MAX=0.0` + `:187` `if adx_v.adx <= 0.0` → ADX≥0 이므로
  mean-revert long/short 블록(`:186-257`, ~70줄) **도달 불가**. §0-C "unreachable code 제거" 위반.
- `:86-89` `_adx_min = max(resolver, 25.0)` → resolver 의 adx_min(18~25) 항상 무시되는 **no-op knob**.
- **수정:** 死코드 제거(또는 실 플래그로 게이팅), adx_min floor 정책 명문화.

### P1-3. [HIGH/latent] keltner_channel_series 미래-EMA 미인덱싱 + ema_series 길이 규약
- `indicators.py:507-521` `ema_vals[i-1]` 가 `len-period+1` 배열을 full-length 처럼 인덱싱 → `else ema_vals[-1]`
  fallback 이 거의 매 원소에 발동 → 과거 밴드에 **최신 바 EMA** stamp(repaint). **단, engine/ 에서 미호출**(스칼라
  `keltner_channel` 만 사용) → 라이브 무영향, 백테스트/향후 사용 시 오염.
- 근본: `technical.py:43-55` `ema_series` 가 `len<period`(full) vs `≥period`(`len-period+1`) 경계에서 길이 규약 뒤바뀜.
  `[-1]` 는 항상 안전, **위치 인덱싱은 위험**. `rsi_series`(offset=period)·divergence 정합은 우연히 성립 — 문서화 필요.
- **수정:** `ema_vals[i-period]` + bounds-check; ema_series 규약 단일화·문서화. (라이브 무영향이므로 P1 하단)

---

## P2 — 정합성/잠재/사전활성화 (관측·후속)

- **Fibonacci** `fibonacci_pullback_signal.py:119,163` — reason f-string 중복 volume 재계산이 전부-0 거래량 시
  ZeroDivisionError(현재 simulator try/except 가 삼킴 → 신호 silent null). + docstring "1:2~3" RR 미강제(TP1 ≥0.5R만).
- **Elliott** `elliott.py:98` `in_wave2_zone` 상한이 wave-2 미완 상태 진입 허용(조기진입, 정의 이슈). 미래데이터 누설은 아님.
  + `0.764` vs `0.786` 주석 드리프트, `wave3_target_1618` 필드 오명.
- **VWAP 캐시** `vwap.py:114-122` — 핑거프린트가 OHLCV 콘텐츠 미해시 → forming 바에 stale VWAP 반환 가능.
- **swing/divergence right-look** `indicators.py:418-438`, `divergence.py:80-98` — pivot 우측 `right` 바 확인 →
  pivot 바에서 actionable 로 취급 시 백테스트 lookahead 함정. 현재 엔진들은 진입가로 pivot 가격 미사용(=누설 아님) +
  swing_right=3 가 최신 바 보호 → 실질 안전. divergence 백테스트 인덱싱 정합은 미검증.
- **Tier1 (휴면 — task #18 미배선):** liquidation_reentry pending 큐 무제한·TTL 없음(stale cascade 수분 후 발화),
  dispatcher liquidation `poll` 2경로 double-consume + cooldown 시 matured pending silent discard, 단일 이벤트루프
  가정·lock 없음. **현재 프로덕션 미호출(테스트만)** → 배선 전 수정 항목.
- **LOW 모음:** analysis_score `+5` unclamped(htf_swing_failure, volatility_contraction) → >100 가능;
  FearGreed ADX-None 정책이 LSR 과 불일치; TrendPullback/Breakdown docstring 드리프트(1h EMA20>50 → close>EMA20 완화);
  LiquidityGap 매크로 게이트(block_long/short) 우회 + 60초 stale 오더북; UTAD 가 Spring 의 IMP-075 resolver 미채택;
  scalp_3m `:181` f-string `:.0f` 포맷 버그(reason 표시만); momentum_burst `stoch_in_neutral_long/short` 동일값 死차별.

---

## 부록 — 배치별 verdict 요약

| 배치 | 엔진 | verdict |
|---|---|---|
| 공용지표 | technical/indicators/vwap/divergence | keltner_series HIGH(latent) + ema_series HIGH + 다수 alignment MEDIUM |
| 트렌드/풀백 | TrendPullback(SOUND) Fibonacci(MINOR) AlBrooks(SOUND) VWAPReclaim(NEEDS FIX) | |
| 돌파/하락 | Breakdown(MINOR) Donchian(SOUND) SessionRange(SOUND) HTFSwingFailure(MINOR) | 채널 current-bar 제외 전부 정확 |
| 평균회귀/스퀴즈 | KeltnerRSI(MINOR) CrowdedSqueeze(MINOR) VolatilityContraction(NEEDS FIX) LiquidityGap(MINOR) | |
| 모멘텀/플로우 | MomentumBurst(MINOR) CVDDivergence(MINOR) FundingFlow(MINOR) FundingContrarian(SOUND) | |
| 패턴/구조 | FVG(MINOR) Elliott(MINOR) WyckoffSpring(MINOR) WyckoffUTAD(MINOR) | 부호·구조 정확 |
| 센티/회복 | LSR(SOUND) FearGreed(SOUND) LiquidationRecover(NEEDS FIX=P0-1) | |
| Multi-TF | _common(SOUND) Scalp1m(MINOR) Scalp3m(MINOR) Day5m(NEEDS FIX) Day15m(MINOR) Scalp1mAlma(MINOR) | |
| Tier1 | FundingCliff(SOUND) LiqReentry(NEEDS FIX) OBI(SOUND) Dispatcher(MINOR) | 전부 휴면 |

> 공통 systemic = P0-2 forming-bar. 단일 데이터레이어 수정으로 대부분 해소 가능.
