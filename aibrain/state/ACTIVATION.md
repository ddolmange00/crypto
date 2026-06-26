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
| 1 | AB-0028 vol-of-vol freeze | ✅**LIVE**(R9 2026-06-23: observe 제거 → `CRYPTO_VOL_OF_VOL_FREEZE_ENABLED=1` default ON=진입동결, off=rollback) | `signal_blocked`(block_layer=vol_of_vol_freeze) | Stage-2 cohort: freeze 대상 진입 실제 −EV 검증 + freeze-engine allowlist 완전성(chart pattern/LiquidityGap 등 breakout 추가 여부=데이터 결정, 직관 확장 금지 0-A). Codex S0/S1=0. ⚠️ fill 과차단 모니터(signal_block_funnel block_layer 분기). |
| 2 | AB-0031 regime engine gate | ✅**LIVE**(S4d 2026-06-26: binary suppress → **score_penalty 강등**, `CRYPTO_REGIME_ENGINE_GATE_ENABLED=1` default ON. 과거 R9 observe 제거) | `regime_engine_penalty`(block_layer=regime_engine_gate, **S4d 이름변경**: 과거 `signal_blocked`) | Stage-2 cohort: 억제 대상(trend-in-range/MR-in-trend) −EV 검증 + ADX 임계(20/25 Wilder) + penalty 크기(default 10) IC 보정. deep-review S0/S1=0. ⚠️ **ADX 이중감점**: zone_aux adx penalty + regime_engine penalty 가 BTC trend 엔진 저-ADX 에서 중첩(-20) → S4e effective_breadth 상관할인(br_eff)으로 dedup 예정. funnel=`regime_engine_penalty`→regime_engine_gate 집계(signal_block_funnel.py S4d 갱신). |
| 3 | AB-0030 confluence boost | ✅**LIVE**(R9 2026-06-23: observe 제거 → `CRYPTO_CONFLUENCE_BOOST_ENABLED=1` default ON, size_mult [0.70,1.25] bounded) | `confluence_boost` | Stage-2 cohort: count 높을수록 outcome 우수(차등베팅 근거) 시 mult 곡선 보정. Codex S0/S1=0. |
| 4 | AB-0027 D3 RVOL time-of-day | `CRYPTO_RVOL_TOD_ENABLED=1`(observe) + `CRYPTO_RVOL_TOD_ENFORCE` | (로그 `rvol_tod_observe` — engine-evaluate 레벨이라 trade_journal 아님) | provider 건전성(source=live·표본깊이≥5) 확인 + 불일치 델타가 한산대 가짜돌파 억제 방향. **오프라인 시즌성 4.6x 이미 측정** → enforce=`CRYPTO_RVOL_TOD_ENFORCE=1` |
| 5 | AB-0027 D4 동적 세션 | `CRYPTO_SESSION_DYNAMIC_ENABLED=1`(observe) + `CRYPTO_SESSION_DYNAMIC_ENFORCE` | (로그 `session_dynamic_observe` — would-change 델타) | 정적 시계가 ~20% 틀림(측정: 아시아장 폭증 27%·US장 침체 19%). would-downgrade 가 실제 thin/risk-off, would-upgrade 가 실제 활발 off-hours 인지 확인 → enforce. **동적은 절대 BLOCK 안 함(이벤트만), upgrade 서브플래그로 downgrade-first 가능.** 이벤트 자동차단(EVENT_RESOLVE)은 별도 flag. |
| 6 | AB-0027 D5 vol-targeting 사이징 | ✅**LIVE**(R9 2026-06-23: observe 제거 → `CRYPTO_VOL_TARGET_SIZING_ENABLED=1` default ON, **downside-only** factor≤1.0) + size-up 별도 opt-in `CRYPTO_VOL_TARGET_SIZE_UP_ENABLED`(default OFF, Q1 안전) | journal `vol_target_sizing` (factor≠1.0 시) | Stage-2 cohort: vol_state 별 net-R(**reconstructor SSOT**)로 factor 배수(panic 0.55 등 0-A placeholder) 보정. confluence vol_state 중첩=**의도된 보수레이어 수용**(택일안①, 둘 다 축소방향=과소사이징=안전). Codex S0/S1=0(R9 재검수). |
| 7 | AB-0027 D6 적응형청산(chandelier) | **비활성무기**(R9 2026-06-23: mode 폐기 → `CRYPTO_EXIT_VOL_CHANDELIER_ENABLED=1` opt-in, default OFF) (필요 `CRYPTO_VOL_STATE_ENABLED=1`) | 로그 `[exit_vol] chandelier` + response_log CHANDELIER `details.vol_state` | trail mult vol 적응(panic wider/calm tighter). ⚠️ **방향 미검증**(elevated 평균회귀 vs noise-stop회피 상충) → default OFF, Stage-2 cohort 로 방향 검증 후 opt-in. ratchet 보호+post-tp1. **하드클램프 [1.0,4.0] env-immune.** Codex S0/S1=0. |
| 8 | AB-0027 D6 적응형청산(partial) | **비활성무기**(R9: `CRYPTO_EXIT_VOL_PARTIAL_ENABLED=1` opt-in, default OFF) (필요 `CRYPTO_VOL_STATE_ENABLED=1`) | 로그 `[exit_vol] partial` | TP1 부분익절 pct vol 적응(panic/elevated 더 잠금, calm 덜). ⚠️ 방향 미검증 → default OFF, Stage-2 검증 후 opt-in. 라이브 경로=PositionMonitor inline. **하드클램프 [0.10,0.99] runner 보존 + finite 가드.** Codex S0/S1=0. |
| 9 | AB-0027 D6 적응형청산(max-hold) | **비활성무기**(R9: `CRYPTO_EXIT_VOL_MAXHOLD_ENABLED=1` opt-in, default OFF) + `CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED`(필요 `CRYPTO_VOL_STATE_ENABLED=1`) | 로그 `[exit_vol] max_hold` | panic/elevated 단축(노출↓·tail 회피). **최고위험 — 치명방향(panic 연장) 2층 구조적 차단(factor 하드 ≤1.0 + downside-only 기본).** ⚠️ default OFF, Stage-2 검증 후 opt-in. ATS 합성 後 적용. Codex S0/S1=0. |
| 10 | AB-0027 D8 regime 리스크한도(concurrent+single) | `CRYPTO_D8_DYNAMIC_LIMITS_ENABLED=1`(observe)→`_ENFORCE` + `CRYPTO_D8_ALLOW_LOOSEN` | 로그 `d8_observe_would_tighten`(would_block 포함) | risk-OFF 타이트닝(concurrent 5→3, single 0.30→0.20)이 실제 −EV 진입 차단하는지. **risk_engine 최고위험 — TIGHTEN-ONLY(루즈닝 4중게이트·ceiling=static·floor lockout방지·비활성 no-op).** correlation 미터치(IMP-075 이미 regime-aware). Codex S0/S1=0. slice1만 — heat/window 후속. |

**데이터 소스**: `reports/trade_journal.jsonl`(journal 이벤트) + `/tmp/cryptobot.log`(로그 observe 마커). **체커**: `scripts/activation_readiness.py`(2026-06-07 로그-aware + dormancy 라벨).

## ⭐ 관측 파이프라인 검증 (2026-06-07, end-to-end 실측 — dormant≠broken)

> 자율 /goal 중 "observe 이벤트가 안 쌓인다"를 끝까지 추적. **결론: 버그 아님 — 대부분 게이트는
> 구조적으로 체결/포지션/regime 경로에서만 발화하는데, 현재 저변동 주말 시장이 **0 체결**이라
> 휴면이 정상.** [[project_performance_reality]] (clean n=21, 저변동=fee-drag) 와 일치.

| 게이트 | 관측 현황 | dormancy(0의 사유) |
|---|---|---|
| D3 rvol_tod | 🟢 **수집중**(수백건) | `pre_gate` — engine-evaluate, 체결 무관 상시 |
| D4 session | 🟢 wired, ~0(benign) | `changed-only` 로깅 — elevated+OFF 시 liq mult 상쇄(+0.15−0.15)·downgrade-only → 변경없음 |
| D5 vol_target / confluence / vol_of_vol / regime_engine | 💤 휴면 | `fill_gated` — executor 사이징/진입경로. 체결 0 → 0 |
| D6 chandelier/partial/maxhold | 💤 휴면 | `position_gated` — position monitor. 오픈 0 → 0 |
| D8 regime limits | 💤 휴면 | `regime_gated` — macro regime OFF 일 때만 tighten. 현재 neutral |

**진입 차단 퍼널**(`scripts/signal_block_funnel.py`, 신규 read-only): 오늘 113 스캔·0 체결.
지배=rvol floor(mtf_swing<1.50 39.8% + alt_gate<0.80 34.2% = **74%**) + fee_edge(13%, R:R~1:1 → be_wr 0.55–0.62 > 0.45 ceiling).
→ **0 체결 = 게이트가 저변동 −EV 시장을 올바르게 거부**(quiet-vol = 문서화된 손실원). **완화 금지**(re-add bleed) — 완화는 owner 결정(리스크표면 변경).

**S++ 함의:** 실행경로 게이트(D5~D8)의 enforce 검증은 **시장이 체결을 줄 때까지 구조적 대기**
(평일·US세션·이벤트로 vol↑ → 자연 체결 → normal-vol cohort 수집). 코드로 앞당기려면 진입엣지
완화가 필요한데 그건 −EV 재유입 = owner 갈림길. 안전·자율 범위에선 **관측 인프라 정확화 + 진단**까지.

### 데이터배관 수정 (2026-06-07): vol_state → trade_log opener (Codex xhigh 검증 S0/S1=0)
**갭:** D1 `vol_state`(calm/normal/elevated/panic)가 trade_log 에 **0건 기록**(`volatility_zone` 만 256건)
→ `cohort_performance_report --by vol_state`(D5 게이트 enforce 검증 도구)가 영구 빈 그룹.
**수정(순수 additive):** `executor._quality_metadata_from_snapshot` 에 진입시점 `snapshot.vol_state` 추가
→ `**quality_meta` 로 `trade_logger.log_trade` 전달 → opener 레코드 보존(close 는 opener 상속).
volatility_zone 배관 그대로 미러. 사이징/리스크/실행 무변경. 회귀 0(3986 pass) + 신규 test 4.
**⚠️ 범위 한정(Codex S2 accepted):**
- `--by vol_state` = **entry-time** 값 → **D5 사이징·AB-0031 진입게이트** 검증엔 정합(동일 소스 executor:260).
- **D8 정정:** D8 은 vol_state 아님 = **macro regime 기반**(regime_limits.py). D8 검증 cohort = `--by regime`.

### 데이터배관 수정 (2026-06-07 #2): exit_vol_state → trade_log close (Codex xhigh 검증 S0/S1=0)
**갭(위 S2 해소):** D6 청산게이트(chandelier/partial/maxhold)는 *청산시점* vol_state
(`position_monitor.vol_state_by_symbol`)를 보므로 opener 의 entry-time `vol_state` 로는 enforce
방향 검증 불가 → `--by vol_state` cohort 가 D6 엔 부적합.
**수정(순수 additive 관측):** `position_monitor._log_exit` → `_close_full`/`_close_partial`(4 call site)이
청산시점 `vol_state_by_symbol.get(symbol)` 를 `exit_vol_state` 로 `trade_logger.log_trade` 에 전달 →
**close 레코드 전용** 기록(opener 상속 금지 — entry-time `vol_state` 와 별개 필드로 공존).
`_attach_quality_fields` 가 observer-flag 게이트 + close-only(exit_reason 존재) 구조강제.
**검증:** `cohort_performance_report --by exit_vol_state`(final_close 레코드로 그룹) 추가.
사이징/리스크/실행 무변경(exit_vol_state 는 log/cohort 외 미참조 — OrderRequest/submit_order 누출 0).
회귀 0(3995 pass) + 신규 test 11. Codex xhigh: B(field-path)/C/D/E/F PASS, A opener 비오염 PASS,
S3(callee close-only 미강제) → exit_reason 가드로 해소. **채택 S0/S1 = 0.**
*(주의: position_monitor.py 워킹트리엔 별개 AB-0027 D6 enforce 코드도 동거 — 본 exit_vol_state 변경과
무관한 기존 dirty. 본 패치 자체는 additive.)*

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
