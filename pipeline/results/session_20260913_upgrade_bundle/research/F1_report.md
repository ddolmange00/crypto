# F1 전략 패밀리 메타데이터 도입 보고

## [변경 파일:함수]

- 00_auto_trade/src/auto_trade/strategy/spec.py:47,55,62 — FamilyId, EvidenceRole, ExecutionProfile enum 추가.
- 00_auto_trade/src/auto_trade/strategy/spec.py:377,418 — StrategySpec에 필수 필드 7개 추가, enum 타입과 필수 문자열을 __post_init__에서 fail-closed 검증.
- 아래 19개 manifest의 SPEC에 대표님 승인 표를 그대로 선언. 기존 state, family, variant, style 및 주문·판정 파라미터는 변경하지 않음.
  - A_pullback_swing/manifest.py:38
  - A5_htf_day_pullback/manifest.py:47
  - A6_breakdown_short_swing/manifest.py:75
  - L3_trendline_bounce_day/manifest.py:29
  - C2_bear_continuation_swing/manifest.py:37
  - B_breakout_day/manifest.py:28
  - BM1_momentum_burst_scalp/manifest.py:33
  - BM2_vol_contraction_scalp/manifest.py:41
  - BM3_day5m_transition_day/manifest.py:35
  - C1_topping_reversal_swing/manifest.py:37
  - S_sweep_reversal_swing/manifest.py:23
  - L1_fvg_reclaim_day/manifest.py:28
  - RF1_band_fade_scalp/manifest.py:42
  - L4_scalp3m_mr_scalp/manifest.py:28
  - L2_naked_poc_magnet_scalp/manifest.py:24
  - R_gex_reversal_scalp/manifest.py:78
  - RF3_crowd_fade_scalp/manifest.py:85
  - RF4_funding_fade_scalp/manifest.py:57
  - RF6_lsr_flat_funding_scalp/manifest.py:50
- tests/auto_trade/strategy/test_passive_observe_roster.py:102 — 19개 전수 필드·타입·legacy ID 및 ACTIVE=EXECUTABLE 계약 테스트 1개 추가.

## [성과·깔때기 원장에 family/variant 키를 실을 자리 file:line]

- 성과 귀속: 00_auto_trade/src/auto_trade/learn/attribution.py:755의 PositionAttribution 필드와 :895의 생성 지점. 지정한 strategy_id grep 결과는 이 파일에서 미발견이므로, 후속 단계에서 전략 provenance를 먼저 이 레코드까지 전달한 뒤 family_id/variant_id를 함께 실어야 함.
- 깔때기 원장: 00_auto_trade/src/auto_trade/learn/scan_disposition.py:384의 ScanDispositionRecord, :397의 기존 strategy_id 옆이 메모리 계약 위치. 내구 저장은 :884의 scan_dispositions 스키마와 :1163의 INSERT 열 목록에 같은 키를 추가하는 자리. 이번 단계에서는 읽기만 했고 스키마·집계 키를 변경하지 않음.

## [테스트 명령 + 요약 줄 원문]

지정 명령은 PowerShell이 네이티브 명령 인수의 test_manifest*.py를 확장하지 않아 테스트를 수집하지 못함.

~~~text
ERROR: file or directory not found: tests/auto_trade/strategy/test_manifest*.py
no tests ran in 0.50s
~~~

동일 대상 파일을 PowerShell에서 명시적으로 확장해 실제 테스트를 1회 실행함.

~~~powershell
$manifestTests = Get-ChildItem -LiteralPath 'tests/auto_trade/strategy' -Filter 'test_manifest*.py' | ForEach-Object { $_.FullName }; & 'C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe' -m pytest -o addopts= -q 'tests/auto_trade/strategy/test_passive_observe_roster.py' @manifestTests --basetemp='C:/pt/wt_f1/.pt'
~~~

~~~text
........                                                                 [100%]
8 passed in 2.51s
~~~

## [남은 위험]

- 이번 단계에서는 새 메타데이터를 시나리오·관리·성과·깔때기 소비 경로에 배선하지 않았으므로 런타임 동작은 기존과 동일하며, 후속 단계 전까지 새 키는 manifest에만 존재함.
- 기존 family/variant와 새 family_id/variant_id가 공존한다. 후속 소비자는 새 키를 명시적으로 선택해야 함.
- R_gex_reversal_scalp의 기존 style은 day지만 승인 표의 새 execution_profile은 SCALP이다. 이번 변경은 승인 표를 우선해 둘을 그대로 병존시켰으며, 후속 관리층이 두 필드를 동의어로 가정하면 안 됨.
- 금지 범위에 따라 전체 회귀 테스트는 실행하지 않음.
