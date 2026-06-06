# ACTIVATION — observe→enforce 순차 활성화 추적 (AB-0026~0031)

> ⭐ **매 세션 데이터 볼 때 먼저 읽는다.** 어떤 기능이 지금 ON/observe 중이고, 관측 게이트의
> enforce 승격 조건이 충족됐는지의 SSOT. 주인님이 잊으셔도 이 파일 + 체커로 상태 복원.
> **체커(자동 뷰):** `python3 scripts/activation_readiness.py` (또는 `--json`).
> 작성 2026-06-06 (주인님 지시 — 순차 활성화 상태를 brain 에 기록).

## 정책 (왜 이렇게 켜는가)
[[feedback_verified_features_default_on]] + 주인님 2026-06-06 지시:
- **독립 + 검증된 것 = 즉시 ON** (testnet=검증환경, engine_name/journal 로 효과 귀속 가능).
- **서로 영향 주는 게이트 = 순차** (사이징 곱연산·진입 직렬중첩이라 동시 enforce 시 귀속 불가).
  → observe 로 다 같이 데이터 수집(무해) → enforce 는 **한 번에 하나씩**, 임계도 그 데이터로 보정.
- ⚠️ "검증 끝났는데 OFF 박고 켤까요" 금지. (2026-06-06 그렇게 했다가 주인님 교정 — 본 정책 신설.)

## 현재 상태 (.env, 봇 다음 기동 시 반영)

### 🟢 독립·검증분 — ON (라이브 동작)
| 기능 | flag | 비고 |
|---|---|---|
| D1 ATR vol-state factor | `CRYPTO_VOL_STATE_ENABLED=1` | 키스톤. SL/TP geometry 변동성 적응. 게이트들의 vol_state 소비 기반. |
| D2 funding_extreme 동적 | `CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED=1` | regime/tier/vol. neutral=기존값(0.0005). |
| E10 VWAPBandReversion | `CRYPTO_VWAP_BAND_REVERSION_ENABLED=1` | 신규 엔진(독립 신호원). |
| E4 NakedPOCRevisit | `CRYPTO_NAKED_POC_ENABLED=1` | 신규 엔진(독립 신호원). |
| E7 BasisExtremeFade | `CRYPTO_BASIS_EXTREME_FADE_ENABLED=1` | 신규 엔진(독립 신호원). basis 극단+OI군집+반전캔들 fade. |
| E7 basis_pct 배선 | `CRYPTO_BASIS_WIRING_ENABLED=1` | 데이터배관: premiumIndex(mark+index) 재사용, 추가 fetch 0. 휴면 basis_dislocation 이벤트리스크 활성. |

**관측 포인트(독립분)**: 신규엔진은 trade_log engine_name 별 net-R / 발화수. D1 은 SL geometry 변화(panic 시 SL 넓어짐) 정상 동작.

### ⏳ 서로 영향 게이트 — observe (데이터 수집 → 순차 enforce)
| 순서 | 기능 | flag | observe 이벤트 | enforce 승격 조건 |
|---|---|---|---|---|
| 1 | AB-0028 vol-of-vol freeze | `CRYPTO_VOL_OF_VOL_FREEZE_MODE=observe` | `vol_of_vol_freeze_observe` | n≥30 + freeze 대상 진입이 실제 −EV(would-block 이 손실회피) 확인 |
| 2 | AB-0031 regime engine gate | `CRYPTO_REGIME_ENGINE_GATE_MODE=observe` | `regime_engine_gate_observe` | n≥30 + 억제 대상(trend-in-range/MR-in-trend)이 −EV 확인 |
| 3 | AB-0030 confluence boost | `CRYPTO_CONFLUENCE_BOOST_MODE=observe` | `confluence_boost` | n≥30 + count 높을수록 outcome 우수(차등베팅 근거) 확인 |
| 4 | AB-0027 D3 RVOL time-of-day | `CRYPTO_RVOL_TOD_ENABLED=1`(observe) + `CRYPTO_RVOL_TOD_ENFORCE` | (로그 `rvol_tod_observe` — engine-evaluate 레벨이라 trade_journal 아님) | provider 건전성(source=live·표본깊이≥5) 확인 + 불일치 델타가 한산대 가짜돌파 억제 방향. **오프라인 시즌성 4.6x 이미 측정** → enforce=`CRYPTO_RVOL_TOD_ENFORCE=1` |
| 5 | AB-0027 D4 동적 세션 | `CRYPTO_SESSION_DYNAMIC_ENABLED=1`(observe) + `CRYPTO_SESSION_DYNAMIC_ENFORCE` | (로그 `session_dynamic_observe` — would-change 델타) | 정적 시계가 ~20% 틀림(측정: 아시아장 폭증 27%·US장 침체 19%). would-downgrade 가 실제 thin/risk-off, would-upgrade 가 실제 활발 off-hours 인지 확인 → enforce. **동적은 절대 BLOCK 안 함(이벤트만), upgrade 서브플래그로 downgrade-first 가능.** 이벤트 자동차단(EVENT_RESOLVE)은 별도 flag. |
| 6 | AB-0027 D5 vol-targeting 사이징 | `CRYPTO_VOL_TARGET_SIZING_MODE=observe`→enforce + `CRYPTO_VOL_TARGET_SIZE_UP_ENABLED` | journal `vol_target_sizing` (factor≠1.0 시) | vol_state 별 cohort net-R(**reconstructor SSOT**)이 차등사이징 정당화하는지(panic 진입이 실제 −EV). **enforce 기본=downside-only(size-up OFF→Q1 안전).** ⚠️ **enforce 전 confluence vol_state edge 중첩 재조정**(둘 다 vol_state→사이징 2회). Codex S0/S1=0. |

**데이터 소스**: `reports/trade_journal.jsonl` (위 이벤트가 append 됨). **체커**: `scripts/activation_readiness.py`.

## enforce 승격 절차 (한 번에 하나씩)
1. 봇 가동 → observe 누적. 주기적으로 `python3 scripts/activation_readiness.py` 확인.
2. 순서 1번(vol-of-vol freeze) 부터: min-sample(n≥30) 충족 시 → 그 cohort outcome 분석
   (would-block 진입의 실제 net-R 이 음수 = 차단이 +EV). 충족이면 임계 보정 후 `=enforce`.
3. **enforce 는 한 턴에 1개만.** 1개 enforce → 봇 재시작 → 며칠 관측(다른 게이트는 observe 유지)
   → 효과 확인 → 다음 게이트로. (동시 enforce 금지 — 귀속 불가.)
4. 임계는 placeholder(연구 추정): vov %ile 90, confluence mult 1.25/0.7, regime ADX 20/25.
   enforce 전 observe 분포로 보정.

## 서로 영향 (왜 순차인가 — 구체)
- **D1 이 기반**: AB-0028(vol_of_vol)·AB-0030(vol_state count)·AB-0031(choppy)·D2(funding factor) 모두 D1 소비.
- **사이징 곱연산**: AB-0030 confluence_factor 가 executor `kelly×grade×confluence×…` 복리.
- **진입 게이트 직렬중첩**: executor 진입경로 vol-of-vol freeze → regime gate 순차 차단.

## 관련
근거 카탈로그 [[project_dynamic_scenario_build]] / IMP-377. 게이트 detail = AB-0028/0030/0031.
도메인 Activation Board(구 기능 IMP-219~368) = `pipeline/improvements/PHASE_STATUS.md` (별도, 본 파일은 AB-0026~0031 전용).
</content>
