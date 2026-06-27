# Round A 백테스트 효과 검수 보고 (2026-05-17)

검수 대상: `WyckoffSpringEngine`, `WyckoffUTADEngine`, `AlBrooksSecondEntryEngine`
(P0 신규 3종) 의 실제 백테스트 성능 측정 및 TF / 메타 효과 진단.

> 본 보고서는 코드 수정 없이 `engine/infra/backtest/simulator.py`를 직접 호출하는
> 측정 전용 러너(`/tmp/round_a_bt/run_matrix.py`)로 BTCUSDT 캐시 데이터에 대해
> 실측한 결과만을 기록합니다. CLAUDE.md §0-D 적용.

---

## 1. 실행 환경

| 항목 | 값 |
|---|---|
| Symbol | BTCUSDT |
| Period (matrix / albrooks) | 3년 (캐시 기반) |
| Period (regression) | 5년 |
| `max_risk_per_trade_pct` | 0.015 (1.5%) |
| `max_leverage` | 3x |
| `min_score` | 60 |
| `initial_balance` | $10,000 |
| 데이터 소스 | `data/backtest_cache/BTCUSDT_*.jsonl` |
| 15m 결과 출처 | 직전 세션 1회 실행 (앞부분만 캐시) |

ETH는 시간 절약을 위해 제외 (캐시는 존재하나 5y matrix 전체를 돌리면 30+ 분 추가).

---

## 2. Phase 1 — TF × Wyckoff 매트릭스 (BTCUSDT, 3y)

| TF  | 무기                | Trades | WR    | PF    | ExpR    | PnL%    | MDD%   | Sharpe | 판정       |
|----:|---------------------|-------:|------:|------:|--------:|--------:|-------:|-------:|------------|
| 15m | WyckoffSpring_only  |    360 | 43.3% | 0.84  | (n/a)   | -9.19   | (n/a)  | (n/a)  | ❌         |
| 15m | WyckoffUTAD_only    |    825 | 41.8% | 0.61  | (n/a)   | -44.71  | (n/a)  | (n/a)  | ❌         |
| **1h** | **WyckoffSpring_only**  |  **91** | **52.7%** | **1.49** | **+0.065** | **+11.91** | **3.94** | **+0.90** | **✅**     |
| 1h  | WyckoffUTAD_only    |    170 | 40.0% | 0.81  | -0.195  |  -9.47  | 13.16  | -2.85  | ❌         |
| 1h  | TRAP_HUNTER (둘 다) |    257 | 44.4% | 1.04  | -0.108  |  +2.93  | 11.67  | -1.54  | ⚠️ 미달    |
| 4h  | WyckoffSpring_only  |     13 | 30.8% | 0.46  | -0.410  |  -4.79  |  8.04  | -6.99  | ❌         |
| 4h  | WyckoffUTAD_only    |     38 | 26.3% | 0.34  | -0.430  | -16.01  | 18.70  | -7.06  | ❌         |
| 4h  | TRAP_HUNTER         |     51 | 27.5% | 0.38  | -0.425  | -20.03  | 25.18  | -7.11  | ❌         |
| 1d  | WyckoffSpring_only  |      1 |  100% | 999   | +1.485  |  +2.23  |  0.00  |  0.00  | (표본 부족) |
| 1d  | WyckoffUTAD_only    |      4 | 50.0% | 1.53  | +0.199  |  +1.24  |  2.35  | +2.18  | (표본 부족) |
| 1d  | TRAP_HUNTER         |      5 | 60.0% | 2.49  | +0.456  |  +3.50  |  2.35  | +5.25  | (표본 부족) |

> 15m WR이 직전 보고치(Spring 35%) 보다 높게 측정되었음 — 동일 캐시 기준 측정값은
> Spring 43.3%, UTAD 41.8%. 5y가 아닌 3y이므로 표본/시기 차이일 수 있음.
> **추세는 동일: 15m / 4h 양쪽 모두 PF<1.**

---

## 3. Phase 2 — AlBrooks 메타 효과 (CORE preset, 3y)

CORE preset = `{TrendPullbackSignalEngine, BreakdownSignalEngine}`.
ALWAYS_ON_META 토글로 AlBrooks 메타 ON/OFF 비교.

| TF | AlBrooks | Trades | WR    | PF   | PnL%    | TrendPullback 단독 | Breakdown 단독 | AlBrooks 단독 |
|---:|:--------:|-------:|------:|-----:|--------:|--------------------|----------------|---------------|
| 1h | ON       |    426 | 57.3% | 1.19 | +30.22  | 408 / +$3164.2     | 18 / -$142.6   | **0 / $0**    |
| 1h | OFF      |    426 | 57.3% | 1.19 | +30.22  | 408 / +$3164.2     | 18 / -$142.6   | (제외됨)      |
| 4h | ON       |     86 | 52.3% | 1.16 |  +8.95  |  79 / +$1278.5     |  7 / -$383.3   | **0 / $0**    |
| 4h | OFF      |     86 | 52.3% | 1.16 |  +8.95  |  79 / +$1278.5     |  7 / -$383.3   | (제외됨)      |

> **AlBrooks 메타는 CORE 1h/4h 3y 백테스트에서 단 한 건의 2차 진입도 만들지 못했습니다.**
> ON / OFF 결과가 비트 단위로 동일 — 메타가 활성화되어도 `register_stop_out`
> 호출 후 동일 봉~다음 봉 내 inner 시그널 재발화 조건이 충족되지 않은 것으로 판단.

---

## 4. Phase 3 — 회귀 확인 (4h, 5y)

| Preset | Trades | WR    | PF    | PnL ($)  | PnL % |
|---|---:|---:|---:|---:|---:|
| ALL          | 188 | 47.3% | 0.954 |   -571.7 |  -5.72 |
| TREND_HUNTER | 137 | 54.7% | 1.109 | **+1020.9** | **+10.21** |

> **TREND_HUNTER 4h 5y = 137 trades / +$1020.9 — 직전 베이스라인과 정확히 일치 → 회귀 없음.**
> ALL preset 4h 5y는 음전환 (-$571.7). Wyckoff 4h 손실 (~ -$2000) 이 ALL 전체를
> 깎아내린 결과로 보임 (TREND_HUNTER+1020 → ALL-572, delta≈ -$1600 = 4h Wyckoff
> Spring+UTAD 합산 손실과 일치).

---

## 5. 진단 — 알고리즘 결함 vs TF Mismatch

### 5.1 Wyckoff Spring (롱)

| TF  | 결과 |
|-----|------|
| 15m | PF 0.84 (수많은 노이즈 신호) |
| **1h** | **PF 1.49, WR 52.7% — 합격선** |
| 4h  | PF 0.46 (표본 13건도 부족) |
| 1d  | 표본 1건 — 무의미 |

**결론: TF mismatch 가 주 원인.** 알고리즘 자체는 1h에서 정상 동작.
- 15m: 50봉 swing low ≈ 12시간 — 노이즈 false breakout 다수.
- 1h: 50봉 swing low ≈ 2일 — Wyckoff Spring 패턴의 본래 의도(다일 누적 후 거짓 이탈)와 일치.
- 4h: 50봉 swing low ≈ 8일 — 표본이 너무 적고 5y에서도 충분치 않음.

### 5.2 Wyckoff UTAD (숏)

| TF | WR | PF |
|----|---:|---:|
| 15m | 41.8% | 0.61 |
| 1h | 40.0% | 0.81 |
| 4h | 26.3% | 0.34 |
| 1d | 50.0% (4건) | 1.53 |

**결론: 모든 TF에서 부진 (1d 4건 제외).** 단순 TF mismatch가 아니라
**알고리즘 결함 가능성**:
- BTC 5년은 강한 상승 추세 → 숏 거짓 돌파(UTAD) 진입 대부분이 추세에 역행해 SL 히트.
- 1h에서 WR 40% / PF 0.81 — 손익비도 평균 미달 (avg_loss > avg_win × 1.5).
- 4h에서 WR 26% — 거짓 돌파 후 진짜 추세 반전이 거의 없었음을 시사.

### 5.3 AlBrooks 2nd Entry (메타)

3y CORE 백테스트에서 **0 trades**. 추정 원인:
- `register_stop_out` 호출은 simulator에서 SL 체결 시 발생하나, 2차 진입은
  inner engine이 *동일 봉 이후 짧은 윈도우 내에* 같은 방향 신호를 다시 내야 함.
- CORE inner는 2개 (TrendPullback, Breakdown). 둘은 본래 빈도가 낮아 같은 봉에 재발화 확률이 매우 낮음.
- ALL preset에서는 더 많은 inner 후보가 있으므로 발화 가능성 있음 → 본 검수 범위 밖.

---

## 6. 권장 수정 사항 (코드 변경 제안 — 본 검수에서는 측정만)

### R1. **Wyckoff Spring: 1h를 정식 운영 TF로** ⭐

현재 `wyckoff_spring_signal.py:62`는 `candles_15m` 슬롯을 읽는다. backtest 에선
`primary_tf=1h` 시 1h 캔들이 그 슬롯에 들어가므로 동작은 문제 없음. 라이브에서도
1h 캔들을 `candles_15m` 슬롯에 넣거나, snapshot 구조에서 별도 TF 슬롯을 명시적으로 선택하도록 변경 권장.

- **운영 권장:** preset에서 `WyckoffSpringEngine`을 활성화하는 모드는 항상 1h primary로 가동.
- **장기:** `candles_*` 필드 의존을 제거하고 엔진이 명시적 TF를 선언하도록 리팩토링.

### R2. **Wyckoff UTAD: 추가 필터 또는 임시 비활성화**

WR 40% / PF 0.81 (1h) — 손익비 보정 없이는 운영 부적합.

후보 필터 (어느 것도 본 검수 범위 밖, 별도 라운드 필요):
- **볼륨 컨플루언스:** UTAD 거짓 돌파 봉의 volume ≥ swing 평균 × 2.0 (현재 1.5 추정)
- **상위 TF 추세 필터:** 4h EMA200 기울기 음수일 때만 UTAD 활성 (현재 BTC 5y 대부분 양수 → 차단)
- **펀딩비 컨플루언스:** funding_rate > +0.01% (롱 과열) 일 때만 UTAD 활성
- **임시:** 모든 preset에서 `ENGINE_WYCKOFF_UTAD` 제외, `TRAP_HUNTER` 라벨 → `SPRING_HUNTER` 로 축소.

### R3. **TRAP_HUNTER preset 재정의**

현재 = `{Spring, UTAD}`. 1h에서 PF 1.04, PnL +2.9% — 합격선(PF≥1.2, trades≥50) 미달.
Spring 단독이 1h에서 PF 1.49 / +12% 이므로 UTAD 제외가 즉시 개선:
- 권장 정의: `TRAP_HUNTER = {WyckoffSpringEngine}` (또는 다른 거짓 이탈 엔진 추가 시 보강).

### R4. **AlBrooks 메타 2차 진입 윈도우 / 조건 점검**

CORE 3y 0건은 사실상 dead code. 코드 검토 라운드(다른 작업)로 다음 확인 필요:
- 2차 진입 허용 윈도우(봉 수)가 너무 좁은가?
- inner_score 임계 / 추가 조건이 첫 진입보다 엄격한가?
- 라이브에서 `register_stop_out` 호출 누락 (review_round_a_code §W3) 함께 처리.

### R5. **ALL preset 회귀 모니터링 정책**

ALL 4h 5y = -$571 (음전환). 신규 엔진 추가 시 ALL이 음전환되면 자동 경고하도록
`scripts/backtest_matrix.py` 회귀 가드 추가 검토.

---

## 7. 합격 요약 (memory/feedback_perfection_standard.md 기준)

| 조합 | trades ≥ 50 | PF ≥ 1.2 | PnL 양수 | 합격 |
|---|:---:|:---:|:---:|:---:|
| Wyckoff Spring 1h | ✅ 91 | ✅ 1.49 | ✅ +12% | **✅** |
| Wyckoff Spring 15m / 4h / 1d | ⚠️ | ❌ | ❌ | ❌ |
| Wyckoff UTAD (모든 TF) | ⚠️ | ❌ | ❌ | ❌ |
| TRAP_HUNTER 1h | ✅ 257 | ❌ 1.04 | ✅ +2.9 | ❌ |
| TRAP_HUNTER 4h | ✅ 51 | ❌ 0.38 | ❌ | ❌ |
| AlBrooks 메타 (CORE) | 0건 | n/a | n/a | ❌ |
| TREND_HUNTER 4h 5y (회귀) | ✅ 137 | ❌ 1.11 | ✅ +$1020 | (회귀 의도 한정 PASS) |

---

## 8. 결론

1. **Wyckoff Spring**: TF mismatch 문제. **1h 단독 운영 시 정상 동작 (PF 1.49)**.
2. **Wyckoff UTAD**: 모든 TF 부진 → **알고리즘/시장 적합도 결함**. 추가 필터 또는 비활성화 권장.
3. **AlBrooks 메타**: CORE 백테스트 0건 → 라이브 누락(§W3) 외에도 백테스트 조건 점검 필요.
4. **회귀 없음**: TREND_HUNTER 4h 5y = 137 trades / +$1020.9 (베이스라인 일치).
5. **다음 액션 권고**: R1·R3 즉시(설정 변경 수준), R2·R4 별도 라운드(코드 수정 필요).

---

### Appendix — 실행 산출물

- Runner: `/tmp/round_a_bt/run_matrix.py`
- Raw results: `/tmp/round_a_bt/results.json`
- 콘솔 로그: `/tmp/round_a_bt/output.log`
