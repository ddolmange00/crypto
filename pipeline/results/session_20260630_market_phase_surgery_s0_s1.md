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

---

## S2-(a)+(c) ✅ (커밋 5639c12, 2-lens 반영)
phase_bias 소비(B-1 소프트, 도리#1). 봇 재시작됨(대표님)→[trend_phase] 라이브 로그 수집중.

- **(a) dip-long 억제**: `engine/execute/execution/trend_phase_size.py` `trend_phase_size_factor(snapshot,side)`
  — 역국면(long↔markdown 숏우호 / short↔markup 롱우호) |phase_bias| 비례 down-only 축소(데드밴드 0.3,
  floor 0.3, markdown_early+long→0.3x). executor combined_mult 곱 배선. 방향 veto 아님(size만). 테스트 9.
  ※ 배선 채널 결정: fire-time zone_aux(zone_entry_quality.py)는 도리#1 로 *방향성* 입력 enforce 금지(품질/
  추세강도만 감점) → phase=방향성이라 *사이징 소프트 채널*(confluence_boost/style_regime 동류)이 정합.
- **(c) 끝물 롱 재활성**: `support_dip_long_signal` capitulation_guard 2-state — 진행중 차단 유지,
  bottoming(확정 bullish CHoCH+RSI회복) 시 재활성. 테스트 4(+rollback). 과거 차단-only=진짜 바닥 미진입 해결.

### 2-lens 검수 (safety-reviewer + general-purpose quant, REFUTE)
- **S0 = 0** (양쪽): real-money leak/kill·risk 우회/lookahead 전무. 새 코드 확정봉만, size factor=combined_mult 곱
  (하류 risk/notional cap 보존), capitulation 재활성=엔진 내부가드 해제일 뿐 하류 파이프라인 무변경.
- **Q7a(공통 accepted, S2)**: bottoming 재활성이 주석은 "확정 flip 필수"인데 코드는 KIND_EARLY 허용 →
  **KIND_CONFIRMED 한정으로 수정**(early=dead-cat 조기반등 통과 위험). 비대칭(bearish 억제=early 허용=
  responsive 안전 / bullish 재활성=confirmed만=보수). capitulation 분기도 `not bullish_flip_confirmed` 정합.
- **Q4(quant, S3)**: dead `is_initiation_trend`(branch6/7 동일 MARKUP 출력) 제거.
- **S3 defer(Stage-2 cohort)**: Q1(markdown_early 가 down+exhaustion 시 capitulation 에 선점=risk-first 의도)·
  Q6(trend_phase × style_regime down-only 중첩=상관 페널티, 안전측). bottoming 발화율·재활성 net-R 추적.
- 정직 한계: 양 검수 다 Claude(모델-독립 아님) — Q7a 안전게이트·재사용 4부품 내부 lookahead 는 Codex 가용 시 교차 권장.

## 다음
- S2-(b) 초입 숏 *생성* 보류(신규엔진, (a)+기존 숏엔진으로 상당부분 달성 — 봇 로그 보고 판단).
- S3 ladder phase-gate(2/3차 phase 확정 트리거).
- 봇 ON cohort: [trend_phase] 발화 분포 + 역국면 축소/끝물 재활성 net-R(Stage-2).

## S2-(b) ✅ (커밋 a11f414) + S3 ✅ (커밋 대기)
- **S2-(b) 추세 초입 진입(대칭, 대표님 교정)**: `trend_initiation_signal.py` TrendInitiationSignalEngine —
  확정 flip+phase+bias 삼중정렬 시 하락초입→숏/상승초입(bottoming/markup)→롱. ALWAYS_ON_META(모든 preset
  상시=TRIPLE_CROWN 3엔진 한계 해소)+레지스트리 4곳. 2-lens S0=0, dead markdown_mid 제거, 자기사이즈자해 반증.
- **S3 leg2 phase-gate**: `is_confirmed_counter_flip` → evaluate_cancel `phase_counter_flip` → lifecycle
  callable(loops _last_snapshots.trend_phase). 확정 역행 CHoCH 시 leg2 물타기 취소(de-risk only, 우선순위 보존).
  env CRYPTO_LADDER_PHASE_CANCEL_ENABLED default ON. 테스트 11.

## 수술 종합 (S0~S3 전체 완료)
대표님 3대 문제 해소: ①시장읽기=TrendPhase 합성엔진 ②추세시작감지=TrendInitiation 생성엔진(차단→생성) ③하드코딩→소프트 phase_bias.
- 진입측: markdown 역국면 dip-long 0.3x 억제(S2a) + 추세초입 맞는방향 생성(S2b) + 끝물 롱 재활성(S2c).
- 관리측: leg2 물타기를 확정 역행전환서 취소(S3).
- 청소: 기계적 alt/micro/adx observe 게이트 제거(S0).
커밋: 4688d44(S0+S1)·5639c12(S2a+c)·a11f414(S2b)·[S3 대기]. 전 슬라이스 2-lens S0=0, 신규 회귀 0.
도리#1 보존(방향=setup, phase=소프트), 코드가드 4종 불변. Stage-2=봇 ON cohort(phase 발화분포·net-R).

## ⚠️ 검수 S2-1 봉합 (write-back) — trend_phase 캐시 전파
S3 안전검수가 핵심 efficacy 버그 적발: `_last_snapshots`(scan.py:344 populate)는 *주입 전* 스냅샷이라
trend_phase=None → cross-thread/cross-cycle 소비처(scenario fire 경로 loops.py:360/598→executor S2-(a)
size factor / pending maker lifecycle S3 cancel-pass)가 None 을 봐 **S2-(a)·S3 가 라이브 무력(inert)**.
(in-loop 엔진 S2-(b)/(c)는 loop-local 주입 스냅샷이라 정상.) 안전사고 아님(None=억제/취소 안 함=안전측)
이나 기능 미작동. **봉합**: scan.py 주입 직후 `_last_snapshots[symbol]=injected snapshot` write-back(lock 보호)
→ fire/lifecycle 소비처가 실제 국면 봄. 통합테스트 2(callable 경유 취소 + 예외 보수). 전 슬라이스 신규 회귀 0.
⚠️ 활성화엔 봇 재시작 필요(현 봇은 write-back 前 코드).
