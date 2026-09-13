# F1 — 전략 패밀리 1단계: 메타데이터만 추가, 동작 변경 0 (sol 구현 브리프)

> **APPROVED-BY-대표님 2026-09-14 (PRINCIPLES §2 ① 브리핑·승인 단계는 lead 가 이미 마쳤다). 브리핑을 다시 내거나 승인을 묻지 말고 즉시 구현하라. 비대화식 실행이라 질문하면 그대로 종료된다. 판단이 갈리는 지점은 보고서 [남은 위험] 에 적고 진행한다.**

You are implementing in this worktree (cwd). Answer in Korean. Read ONLY the files listed. Minimal diff. Do not commit. **주문·판정 동작은 1비트도 바꾸지 않는다.**

## 대표님 결정 (2026-09-14)
19 전략을 삭제하지 않고 `5 패밀리 × variant × evidence_role` 로 재정의한다. 1단계 = 메타데이터 도입만. 핵심: "각 패밀리와 진입별로 특화된 시나리오 → 시나리오에 맞는 포지션관리"가 매끄럽게 이어져야 하므로, 이 메타데이터는 이후 시나리오·관리 층이 읽는 **키**가 된다.

## 읽을 파일
- `00_auto_trade/src/auto_trade/strategy/spec.py` — `StrategySpec`(무기 manifest 가 `state=` 를 두는 그 dataclass — **여기에 필드를 추가**) · `strategy/manifest.py` — `WeaponManifest`(읽기).
- `00_auto_trade/src/auto_trade/weapons/*/manifest.py` (19개) — 각 무기의 spec 선언 위치.
- `tests/auto_trade/strategy/test_passive_observe_roster.py` — 로스터 전수 계약 테스트 패턴(여기에 1개 추가).
- 성과·깔때기 집계 키: `00_auto_trade/src/auto_trade/learn/attribution.py`(전략별 성과 집계 키 위치만 grep `strategy_id`), `00_auto_trade/src/auto_trade/learn/scan_disposition.py`(grep `strategy_id` — 깔때기 원장). **읽기만** 하고 이번엔 키를 바꾸지 않는다 — 보고에 "family/variant 키를 실을 자리"를 file:line 으로 적는다.

## 추가할 필드 (StrategySpec — 전부 필수, 기본값 없음 → 19개 모두 채워야 부팅)
```
family_id: FamilyId            # enum: TREND_RESUME | BREAKOUT_ACCEPTANCE | FAILED_AUCTION_RECLAIM | VALUE_REVERSION | CROWDING_FADE
variant_id: str                # 아래 표
evidence_role: EvidenceRole    # enum: EXECUTABLE | CONTEXT | LOCATION | TARGET
execution_profile: ExecutionProfile  # enum: SCALP | DAY | SWING (기존 style 과 같은 값이면 그 enum 재사용 — 새 enum 만들지 마라)
location_type: str             # STRUCTURE | EMA20 | TRENDLINE | RANGE_EDGE | FVG_EDGE | BAND | POC | OPTION_PIN | NONE
trigger_type: str              # CLOSE_RECLAIM | PREVIOUS_BAR_BREAK | REJECTION_BREAK | ACCEPT_RETEST | SQUEEZE_RELEASE | IMPULSE | SWEEP_RECLAIM | BAND_REENTRY | DIVERGENCE_REVERSAL | NONE
legacy_strategy_id: str        # = 현재 strategy_id (불변 참조)
```
검증: `__post_init__` 에서 enum 타입·빈 문자열 fail-closed. 새 전역·env 금지.

## 19 무기 값 (대표님 승인 표 — 그대로)
| 무기 | family | variant | role | profile | location | trigger |
|---|---|---|---|---|---|---|
| A_pullback_swing | TREND_RESUME | STRUCTURE_RECLAIM | EXECUTABLE | SWING | STRUCTURE | CLOSE_RECLAIM |
| A5_htf_day_pullback | TREND_RESUME | EMA_PULLBACK_BREAK | EXECUTABLE | DAY | EMA20 | PREVIOUS_BAR_BREAK |
| A6_breakdown_short_swing | TREND_RESUME | EMA_REJECTION_RESUME | EXECUTABLE | SWING | EMA20 | REJECTION_BREAK |
| L3_trendline_bounce_day | TREND_RESUME | TRENDLINE_RETEST | EXECUTABLE | DAY | TRENDLINE | CLOSE_RECLAIM |
| C2_bear_continuation_swing | TREND_RESUME | CONTINUATION_PATTERN | CONTEXT | SWING | STRUCTURE | NONE |
| B_breakout_day | BREAKOUT_ACCEPTANCE | GENERIC_ACCEPT_RETEST | EXECUTABLE | DAY | STRUCTURE | ACCEPT_RETEST |
| BM1_momentum_burst_scalp | BREAKOUT_ACCEPTANCE | MOMENTUM_IMPULSE | EXECUTABLE | SCALP | NONE | IMPULSE |
| BM2_vol_contraction_scalp | BREAKOUT_ACCEPTANCE | SQUEEZE_RELEASE | EXECUTABLE | SCALP | BAND | SQUEEZE_RELEASE |
| BM3_day5m_transition_day | BREAKOUT_ACCEPTANCE | REGIME_TRANSITION | CONTEXT | DAY | NONE | NONE |
| C1_topping_reversal_swing | BREAKOUT_ACCEPTANCE | REVERSAL_PATTERN_BREAK | CONTEXT | SWING | STRUCTURE | NONE |
| S_sweep_reversal_swing | FAILED_AUCTION_RECLAIM | RANGE_EDGE_SWEEP | EXECUTABLE | SWING | RANGE_EDGE | SWEEP_RECLAIM |
| L1_fvg_reclaim_day | FAILED_AUCTION_RECLAIM | FVG_RECLAIM | EXECUTABLE | DAY | FVG_EDGE | SWEEP_RECLAIM |
| RF1_band_fade_scalp | VALUE_REVERSION | KELTNER_VWAP | EXECUTABLE | SCALP | BAND | BAND_REENTRY |
| L4_scalp3m_mr_scalp | VALUE_REVERSION | BOLLINGER_3M | EXECUTABLE | SCALP | BAND | BAND_REENTRY |
| L2_naked_poc_magnet_scalp | VALUE_REVERSION | POC_MAGNET | TARGET | SCALP | POC | NONE |
| R_gex_reversal_scalp | VALUE_REVERSION | OPTION_PIN | TARGET | SCALP | OPTION_PIN | NONE |
| RF3_crowd_fade_scalp | CROWDING_FADE | CROWD_SMART_DIVERGENCE | EXECUTABLE | SCALP | NONE | DIVERGENCE_REVERSAL |
| RF4_funding_fade_scalp | CROWDING_FADE | FUNDING_EXTREME | CONTEXT | SCALP | NONE | NONE |
| RF6_lsr_flat_funding_scalp | CROWDING_FADE | LSR_EXTREME | CONTEXT | SCALP | NONE | NONE |
`state`(ACTIVE/PASSIVE_OBSERVE)는 **건드리지 않는다**(강등·승격은 별도 슬라이스).

## 테스트 (1개, 1회)
`tests/auto_trade/strategy/test_passive_observe_roster.py` 에 추가: 19 무기 전수 — 필드 7개가 채워져 있고, `evidence_role != EXECUTABLE` 인 무기가 현재 ACTIVE 로스터에 없음을 단언(현재 ACTIVE 8 = A·A5·A6·B·BM2·L1·RF3·S 전부 EXECUTABLE 이므로 green 이어야 한다). 실행: `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/strategy/test_passive_observe_roster.py tests/auto_trade/strategy/test_manifest*.py --basetemp=C:/pt/wt_f1/.pt`

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/F1_report.md`: `[변경 파일:함수] [성과·깔때기 원장에 family/variant 키를 실을 자리 file:line] [테스트 명령 + 요약 줄 원문] [남은 위험]`.

## 금지
동작 변경·전략 삭제·state 변경·새 파일(**보고서 `F1_report.md` 1개만 예외**)·새 테이블·테스트 양산·전체 스위트.
