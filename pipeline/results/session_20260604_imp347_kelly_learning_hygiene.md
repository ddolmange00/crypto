# Session 결과 — IMP-347 Kelly + 학습 SSOT 위생 윈도잉 (2026-06-04)

- Date: 2026-06-04 KST
- Mode: 실코드 수정 (position_sizing + learning_loop → codex_review + codex_quant 둘 다 필수)
- Goal: net-negative 분석(session_20260604_phase3_net_negative_attribution)에서 발견한 S1 — Kelly/self_evolution 이 레거시·gross R 을 학습/사이징에 섭취 — 해소.

## 배경 (Codex S1 accepted, 실재)

- Kelly R-history feeder `_r_history_from_positions` 가 **gross `p.r_multiple`** 를 **date/style 필터 없이** 사용 → fee drag 은닉 + 레거시 손실로 active 사이징 오염. (`.env CRYPTO_KELLY_ENABLED=1`.)
- self_evolution 은 net-R 사용하나 window 인프라가 default OFF (현재 dormant).
- 실증: per-engine avg_r gross vs net — Day15m +0.142→−0.029, Breakdown +0.007→−0.191, Scalp3m −0.087→−0.353. **구 gross Kelly 가 fee 후 손실 엔진을 양수 엣지로 오인해 사이징 UP.**

## 변경 파일

- `engine/learn/review/position_reconstructor.py`: `_parse_close_ts` + 순수 window primitive `filter_positions_by_close_ts(positions,*,lookback_days,min_ts,now)` + 공용 코호트 빌더 `build_learning_positions(trades,*,lookback_days,min_ts,require_trade_style,apply_fill_guard,now)` (reconstruct→window→require_trade_style→fill_artifact guard).
- `engine/learn/review/trade_logger.py`: Kelly hygiene 플래그 4종 + `_r_history_from_positions` 가 hygiene ON(default) 시 `build_learning_positions` + **net-R(r_multiple_net)**, OFF 시 legacy gross. 관측성 `get_pnl_r_history_status_by_signal()`.
- `engine/learn/ai_native/self_evolution.py`: `_filter_positions_by_window` → 공유 primitive 위임(거동 보존, CRYPTO_EVOLVE_* env 유지, window 로직 단일 소스화 = divergence 차단).
- `engine/risk/risk/kelly_sizing.py` (**Codex S1 must-fix**): 표본 충분(n≥min_sample) + **승리 0건** = 검증된 음수 엣지 → fallback(base) 이 아니라 **no entry(risk_pct=0, used_fallback=False)**. 손실 0건(전부 승리·payoff 미정의)은 보수적 fallback 유지.
- `engine/execute/execution/executor.py` (**Codex S2 관측성**): Kelly fallback/no-entry 시 `[Kelly]` INFO 로그(silent 방지).

## 플래그 (Codex 권고 = 분리)

| env | default | 효과 |
|---|---|---|
| `CRYPTO_KELLY_RHISTORY_HYGIENE_ENABLED` | **1 (ON)** | net-R + 가드. OFF=긴급 롤백(legacy gross 전체) |
| `CRYPTO_KELLY_RHISTORY_LOOKBACK_DAYS` | 0 (OFF) | Kelly close_ts lookback (표본 붕괴 우려로 기본 미적용) |
| `CRYPTO_KELLY_RHISTORY_MIN_TS` | "" (OFF) | Kelly min_ts cutoff |
| `CRYPTO_KELLY_RHISTORY_REQUIRE_TRADE_STYLE` | 0 (OFF) | 레거시(trade_style None) 제외 — 대표님 승인 시에만(표본 급감) |

> **거동 변경 = Kelly 가 net-R 로 사이징**(유일). window/require_trade_style 하드필터는 Codex 권고대로 **default OFF**(켜면 engine n≥20 표본 붕괴 → Kelly fallback). self_evolution 의 CRYPTO_EVOLVE_* 와 별개(표본 게이트 상이).

## 실행한 테스트와 결과

- 신규 `tests/test_imp347_kelly_learning_hygiene.py` 10 (window primitive/build_learning/net-vs-gross/knobs/status/self_evo 위임) + `test_kelly_sizing` 갱신(no-wins→no-entry, no-losses→fallback) 2.
- 전체 `pytest tests/ -rN` → **3357 passed, 0 failed** (회귀 0).
- 실데이터 효과 검증: hygiene ON 시 Day15m/Breakdown/Scalp3m(n≥20) net-R 음수 → Kelly no-entry/fallback(사이징 축소) = 안전 방향.

## Codex 검증 (learning_loop = review + quant 둘 다, thread 019e91b2 xhigh)

- 설계 리뷰: net-R 전환 endorse, window 하드필터 default-ON 반대(표본 붕괴), shared helper S1, 분리 플래그.
- 구현 감사: **S1 1건 accepted(완료 차단)** — n≥min_sample + zero wins → fallback(base) = 검증된 손실인데 base 진입. → must-fix.
- S1 수정 후 재검증: **accepted S1 resolved=YES, new S0/S1=NO, accepted S0/S1 잔존=NO (gate CLOSED).**
- S2(accepted, 후속): observability 런타임 배선 → executor [Kelly] 로그로 1차 해소(dashboard 배선은 defer). close_ts 문자열 정렬 SSOT화(defer). invalid min_ts 경고(defer).
- defer: self_evolution lookback 강제 ON(dormant), funding 포함 net-R, entry-side fill artifact, swing 우대.

## 활성화 / 롤백

- **default ON**(정합성 수정 — gross 는 fee drag 은닉). 롤백 `.env CRYPTO_KELLY_RHISTORY_HYGIENE_ENABLED=0`(legacy gross, IMP-337 가드는 유지).
- ⚠️ **봇 재시작 필요**: 현 PID 1753 은 pre-IMP-347 코드. 재시작 시 net-R Kelly 가 라이브 사이징에 반영 → Day15m/Breakdown/Scalp3m(현재 net 음수) 진입 사이즈 축소/보류(안전 방향). 운영 행위 → 주인님 통보/승인 후.

## Phase 영향

- Phase 6 self-evolution: 활성화 전 해소 대상이던 "SSOT 레거시 오염"의 Kelly 측(active) 해소. self_evolution 측은 net-R 이미 사용 + window 인프라 공유화(default OFF 유지).
- 후속(별 IMP): metric SSOT 3분리(all-time/post-계측/guarded), scalp fee-drag 게이트, funding net-R.
