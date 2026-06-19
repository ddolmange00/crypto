# Session Result — IMP-357 Low-vol Entry Sufficiency Gate (observe)

- 일자: 2026-06-05
- 영역: gate_policy / execution (codex_required)
- 게이트: Codex safety 2라운드 **S0/S1=0 CLEAN**, 전체 **3517 passed / 0 fail (회귀 0)**
- 우선순위: fee-drag 근본 ★1순위 (IMP-356-360 설계서). 주인님 선택으로 착수.

## 1. 배경·진단 (데이터)
메인넷-가격 PaperBroker 청산 4건 전부 RANGE_LOW_VOL·TIME_STOP·MFE~0.33R. 저변동에서 압축된
SL(`volatility.py` quiet sltp_mult 0.85)이 왕복비용 대비 R 이 얇아 ±0 근처 60분 TIME_STOP →
왕복 수수료만 까먹는 fee-drag. `volatility.py:50-53` 은 quiet 를 막기는커녕 `confluence.py:126`
score 가산 + SL/TP 압축만(block=False) → fee-drag 근본 = 진입 단계.

## 2. 구현 (observe-first, 단일 플래그)
- **신규** `engine/execute/execution/low_vol_entry_gate.py`:
  - `evaluate_entry_sufficiency(side, entry, sl, tp1, zone, atr_pct, percentile, fee, slip)`:
    - `sl_risk_pct = |entry-SL|/entry`, `tp1_r = (|TP1-entry|/entry)/sl_risk_pct`,
    - **핵심 `cost_r = round_trip_cost_pct/sl_risk_pct`** = 왕복비용이 1R 의 몇 배인가
      (압축 SL·저변동일수록↑ = fee-drag signature, 결정적·추측 비의존).
    - zone in {quiet}(env) 일 때 cost_r≥block→block / ≥size_down→size_down / else pass.
  - `is_enabled()`(env `CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED`, default ON),
    `mode()`(`_MODE`=observe|enforce, default observe, unknown→observe).
  - 임계 env COST_R_BLOCK(0.35)/SIZE_DOWN(0.22)/SIZE_DOWN_MULT(0.5,(0,1]클램프)/ZONES(quiet)
    — **placeholder, mfe_path cohort 보정 전 enforce 금지(0-A)**.
- `engine/execute/execution/executor.py` `_execute_signal_locked` stop_floor 후·fee_edge 전 배선:
  - observe: journal `low_vol_entry_sufficiency`(zone/cost_r/tp1_r/would_action) 기록만,
    **행동 무변경**(`lves_size_mult`=1.0).
  - enforce: block→ExecutionReport(blocked)+shadow 기록 / size_down→`lves_size_mult` combined_mult 결선.
  - 예외 fail-open(pass) — 추가 제한 게이트라 fail-open=legacy(안전방향).

## 3. Codex findings (3분류)
- **S0/S1 = 0** (gate CLOSED).
- **accepted S3 3건 즉시수정**:
  - S3-1 nan/inf 입력 → `<=0` 가드 통과해 NaN journal → `_all_finite` 가드 + tp1 isfinite.
  - S3-2 env 임계 nan/inf/역순 → 거동 오염 → `_env_float` finite + `_thresholds`(block≥size_down≥0 복구, mult (0,1] 클램프).
  - S3-3 observe 테스트 강화 → disabled-baseline vs observe would-block qty/SL/TP1/TP2 동일성.
- **defer S2 (WS 커버리지)**: WS 스캘프(`bot.py:2905`)가 execute_signal 에 snapshot 미전달 →
  IMP-357 미평가. snapshot 전달 시 stop_floor(ON)+fee_edge 등 다른 snapshot 의존 로직도 WS 에서
  활성화(스캘프 스탑 widening 등 행동변화) → IMP-357 범위 초과 → **별도 IMP 분리**(Codex 동의).
  현재 scan 경로만 observe 커버. (enforce 임계 보정 시 WS 표본 갭 인지 필요.)
- Codex 재검증(thread 019e964b): S3 전부 RESOLVED, 신규 코드 S0/S1/S2/S3 0.

## 4. 검증
- 신규 `tests/test_imp357_low_vol_entry_gate.py` 17건: cost_r 산식/block·size_down·pass/zone 게이팅/
  short 대칭/env override/clamp/mode/observe no-op/enforce block·size_down/OFF no-op/baseline 동일성/
  nan 가드/임계 폴백.
- 전체 `pytest tests/` → **3517 passed / 0 fail**. import OK.

## 5. 롤백 / 다음
- 롤백: `CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED=0` 또는 `_MODE=observe`.
- ⚠️ **봇 재시작 필요**(현 PID 미가동·미반영). default observe = 무해.
- **enforce 선결**: 봇 재시작 → mfe_path cohort(현 n≤2) 누적(per-engine n≥10~30) →
  `scripts/analyze_mfe_path.py` + journal `low_vol_entry_sufficiency` 로 cell별 cost_r 분포 vs
  net-R 분석 → 임계 보정 후에만 `_MODE=enforce`.
- **후속 IMP(별도)**: WS 스캘프 경로 IMP-357 커버리지(S2) — snapshot 배선이 stop_floor 등 동반
  활성화하므로 그 영향까지 포함한 별도 설계 필요.
- 다음 우선순위(설계서): IMP-358(swing proof)/359(giveback)/360(time-decay) — 동일 observe→enforce,
  cohort 데이터 의존.
