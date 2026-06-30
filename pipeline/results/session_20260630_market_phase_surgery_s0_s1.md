# 시장국면 읽기 "반창고 수술" — S0 청소 + S1 TrendPhase 합성층 (2026-06-30)

SSOT 설계 = `flow/MARKET_PHASE_READING_REDESIGN.md`. 대표님 지시: 새 전략 추가가 아니라 기존 기계적
하드게이트/반창고를 떼고 "시장 국면 읽기"를 매끄럽게 재설계하는 수술. 근본 = 봇이 phase 를 못 읽어
*틀린 국면에 진입*(하락 초입에 dip-long=칼날 잡기 / 끝물 바닥엔 못 들어감).

## 자료조사 (3 에이전트 수렴)
- **반창고 inventory(af8b2a4)**: scan candidate-loop 게이트 대부분 이미 P1b 에서 no-drop observe 로 격하.
- **시장읽기 조각(a3483385)**: phase 감지(trend_reversal CHoCH/BOS)는 풍부하나 *차단/무효화로만* 소비, 생성 안 함.
- **trend-phase SOTA(add1b42)**: 부품 전부 repo 존재 — 빠진 건 합성층+방향매핑 하나. ⭐키스톤 = "High ADX
  + Low Hurst = 추세소진"(초입 vs 끝물 정량구분), `classify_trend_range` 가 이미 둘 다 반환.

## 설계 결정 (대표님 게이트)
- **B-1 확정**: phase 가 방향을 *강제 안 함* — setup 활성/승격(도리#1 보존). markdown=숏 setup 우대/dip-롱
  억제, bottoming=롱 재활성. 방향은 여전히 setup 생성.
- **청소 즉시 시작** 승인.

## S0 청소 ✅ (커밋 대기)
safety-reviewer 독립 검증으로 제거 안전맵 확정 후:
- 제거: scan candidate-loop `alt_gate`(IMP-052)·`micro_gate`(IMP-055)·`adx_gate` observe 블록-로그
  + `_maybe_log_blocked_opportunity` shadow 기록. 셋 다 P1b 에서 no-drop 격하 → 순수 observe·live consumer 0.
- 교정: `scan.py` reverse_exit 주석 `default OFF`→`default ON`(stale 오기, 오삭제 방지).
- **보류(정직)**: news_gate continue·skew·RSI/ADX score_delta = **reverse_exit(default ON) 의 live consumer**
  (safety-reviewer 가 내 "default OFF" 오인 교정). entry_distance_floor·LLM entry_params scan 호출부 =
  헬퍼가 `loops.py` fire 경로서 live + W3(2026-06-23 대표님 승인) vestige → 단독 제거 안 함.
- 검증: 풀 pytest = 기존 flaky 3(env/maker/ladder, scan 무관) 외 **신규 회귀 0**.

## S1 TrendPhase 합성층 ✅ (커밋 대기)
- 신규 `engine/observe/regime/trend_phase.py`: `classify_trend_phase(snapshot)→TrendPhaseState`.
  - phase: accumulation/markup/distribution/markdown_early/markdown_mid/capitulation/bottoming/undetermined.
  - `phase_bias` ∈ [-1,+1] **연속 소프트 신호**(하드게이트 아님 — "새 하드게이트 금지" 수술원칙·도리#1).
  - 부품 합성(신규 계산 0): classify_trend_range(adx/hurst/소진)+classify_trend_reversal(CHoCH/BOS)+
    classify_approach_character(panic)+detect_capitulation_breakdown. lookahead-free(확정봉만).
- `MarketSnapshot.trend_phase` 필드 추가(append-only default None, backward-compat).
- scan 루프 per-symbol compute+inject+log 배선(`[trend_phase]` 로그 — 봇 재시작 시 라이브 관측).
- 단위테스트 9개(tests/test_trend_phase.py): 상승=롱우호·하락=숏우호·하락후반전=숏 아님·데이터부족=None·
  bias∈[-1,1]·결정론·lookahead-safe·레인지=중립.
- 데모(합성): 하락초입+dip→**markdown_mid(short_favored)** [핵심 수술]·강한상승→markup(long_favored)·레인지→bias≈0.

### ⚠️ 캘리브레이션 교훈
크루드 RSI<35/>65 oversold/overbought override 추가 시도 → **역효과**(강한상승을 distribution, 진동레인지를
capitulation 오분류 — 추세장 RSI 상시극단). → **기각**(=대표님이 없애려는 기계적 RSI 딱딱게이트 그 자체).
capitulation/distribution 은 패닉·소진 신호(detect_capitulation_breakdown·panic approach·High-ADX/Low-Hurst)로만
판정. 끝물 바닥(bottoming)은 *확정 bullish CHoCH 필수*(낙하칼 76.9% 회피, SOTA) — 매끄러운 합성하락은
markdown 정상이고 진짜 패닉 바닥은 실데이터 capitulation breakdown 이 잡음.

## 다음 (S2 — 행동 변경, 2-lens 필수)
phase_bias 소비(소프트): ① markdown 에서 dip-long score penalty(하드veto 아님) ② confirmed flip→양의 시나리오
승격 ③ capitulation_guard 2-state(bottoming 끝물 롱 재활성). 배선점=fire-time zone_aux + support_dip_long.
order-path review_priority → safety-reviewer(falling-knife)+quant(lookahead) 2-lens.

## 안전
S0 잔존 없음(real-money leak/kill 우회/lookahead 0). S0 청소·S1 모두 observe-grade(S1 은 inject+log 만,
fill 영향 0). 코드가드 4종 불변.
