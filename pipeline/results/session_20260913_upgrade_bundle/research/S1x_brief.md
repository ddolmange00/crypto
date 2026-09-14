# S1x — 최종 검수 A9 의 accepted 결함 4건 수정 (astra 구현 브리프)

> **APPROVED-BY-대표님 2026-09-14.** 브리핑·질문 없이 즉시 구현. 커밋 금지. worktree `C:/pt/wt_s1`(detached @ 3aaed6ff = 캠페인 착륙 HEAD). Answer in Korean. Read ONLY the files the findings name (+ their direct tests). Minimal diff — 각 finding 당 수정 1곳·테스트 1개.

## A9(astra 검수) accepted findings — 원문 그대로. 각각 (a) 실코드로 재확인 (b) 수정 (c) 기존 테스트 파일에 케이스 1개(수정 전 red → 후 green)
## S1

1. **[accepted · apply now] 저장 경로에서 진입 TP·BE 선언이 소실됩니다.**  
   위치: [infra/scenario_store.py:414](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/scenario_store.py:414), 같은 파일 `432`, `2451`; 소비자 `app/entry_execution.py:3674`.  
   재현: `TP=110, exit_frac=0.60, breakeven_min_r=1.5`인 시나리오를 직렬화하고 실제 `read_charter_spec()` 호출 → **`tp1_target=None, breakeven_min_r=1.0`**.  
   수량 1·목표 도달·conviction 0.9인 관리 tick에서 직접 전달한 charter는 **0.60 청산**, 저장 경로로 복원한 charter는 **0.30 청산**했습니다. `runner_policy`도 기본값으로 복원됩니다.  
   권고: spec 저장·복원에 선언을 보존하고 실제 진입 reader를 검증하십시오. `deserialize_candidate()`는 payoff에서 TP를 재구성하므로 그 경로의 테스트만으로는 누락을 잡지 못합니다.

2. **[accepted · apply now] `second_entry=NONE`을 SECONDARY ADD가 우회합니다.**  
   위치: [manage/adds.py:1081](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/manage/adds.py:1081), `manage/secondary.py:620`, `manage/service.py:2033`.  
   새 선언 게이트는 LADDER/PYRAMID에 적용되지만 SECONDARY permission은 `thesis_kind`와 기존 조건만 검사합니다.  
   재현: CONTINUATION·NONE, LONG 진입 97·현재가 98.4·초기 R 거리 3, 새 시나리오 밴드 `[98,98.6]`·목표 103·확인봉·conviction 0.4 → **`secondary:scenario-fresh-1` ADD intent 생성**, 원장 사유 `add_intent_assembled`. 현재 R도 실제 가격에서 계산했습니다.  
   권고: SECONDARY를 포함한 증량 생성 경로에 선언을 적용하십시오. 하위 06에는 이 선언을 재검사하는 조건이 없습니다. 기존 kill·심볼 게이트는 유지됩니다.

3. **[accepted · apply now] 부분익절을 마친 러너에서 peak 잠금선 초과가 유효한 트레일을 폐기합니다.**  
   위치: [manage/service.py:2895](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/manage/service.py:2895), 같은 파일 `1797`, `1946`.  
   재현: LONG 진입 100·R 거리 5·TP 110, 최고 4R·현재가 108, 기존 SL 100.2, 잔량과 보존 하한 모두 0.4. 구조 트레일과 noise-floor 계산은 모두 **SL 104를 accepted**로 반환합니다.  
   그러나 peak 잠금선 초과 분기가 이를 버리고 PARTIAL로 전환 → 잔여 익절 예산이 없어 **directive=None, `partial_budget_exhausted`**. SL 104가 설치되지 않습니다.  
   권고: 추가 청산이 불가능하면 유효한 트레일을 유지하도록 연결하십시오. EXHAUSTION PARTIAL은 현재 소진된 익절 후보의 선출 해제 집합에도 포함되지 않습니다.

## S2

4. **[accepted · apply now] 캠페인 RR이 실제 계획 스톱 대신 퇴역한 정책 스톱으로 기록됩니다.**  
   위치: [risk/economic_geometry.py:1067](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:1067).  
   재현: LONG 진입 100·실제 스톱 99·TP 102·계획 ADD 99.5·비중 25%, 비교용 `risk_fraction=0.02`, `target_notional_fraction=1`.  
   `solve_economic_geometry()` 출력: 실제 스톱 **99**, 비교용 스톱 **98**, blended **99.875** → 기록된 `campaign_rr=1.133333`; 실제 계획 좌표로는 **2.428571**입니다. SHORT도 대칭 재현했습니다.  
   권고: 실제 캠페인 좌표의 RR을 계산하고 퇴역 정책 비교값과 구분하십시오. 승인 게이트에는 영향을 주지 않는 관측 오류이므로 S2로 판정했습니다.


## 지시 세부
- **#1 저장 경로 charter 소실**: `infra/scenario_store.py` `read_charter_spec()`(414·432·2451)가 `tp1_target`·`breakeven_min_r`·`runner_policy`·`second_entry` 를 payload 에서 복원하도록(직렬화 쪽도 대칭). pre-S1′ 행은 기존 기본값 폴백(byte-identical). 소비자 `app/entry_execution.py:3674` 가 그 값을 그대로 charter 로 넘기는지 확인. 테스트: `tests/auto_trade/infra/test_scenario_store.py` 에 "TP 110/exit_frac 0.60/breakeven_min_r 1.5 선언이 read_charter_spec 왕복에서 보존" 1개.
- **#2 SECONDARY ADD 가 second_entry=NONE 우회**: 증량 생성 경로 전부(`manage/adds.py:1081` SECONDARY permission · `manage/secondary.py:620` · `manage/service.py:2033`)가 charter 의 `second_entry` 를 읽어 `NONE` 이면 침묵(`second_entry_not_permitted` 사유 재사용). 테스트: `tests/auto_trade/manage/test_secondary*.py` 또는 `test_adds.py` 에 A9 재현(CONTINUATION·NONE·LONG 97/98.4/R3·밴드 [98,98.6]·목표 103·conviction 0.4 → ADD intent 0) 1개.
- **#3 peak 잠금선 초과 분기가 유효 트레일 폐기**: `manage/service.py:2895`(1797·1946) — PARTIAL 로 전환했는데 잔여 익절 예산이 없어 directive=None 이면 **유효한 트레일 후보(SL 104)를 설치**하도록 연결(부분익절 불가 → 트레일 유지, 둘 다 불가일 때만 abstain). EXHAUSTION PARTIAL 을 소진된 익절 후보의 선출 해제 집합에도 포함. 테스트: `tests/auto_trade/manage/test_service_soft.py` 에 A9 재현(LONG 100·R5·TP110·peak 4R·현재 108·SL 100.2·잔량 0.4=보존 하한 → SL 104 accepted) 1개.
- **#4 캠페인 RR 이 퇴역 정책 스톱으로 계산**: `risk/economic_geometry.py:1067` — `campaign_rr` 은 **실제 계획 스톱**(baseline_stop 이 아니라 intent.invalidation 기반 실제 스톱 좌표) 로 계산하고, 퇴역 정책 비교값과 필드를 구분(기록 필드명에 드러나게). 테스트: `tests/auto_trade/risk/test_engine.py`(또는 economic_geometry 테스트가 있는 파일) 에 A9 재현(LONG 100·스톱 99·TP 102·ADD 99.5·25% → campaign_rr 2.428571) 1개.

## 실행 1회
`C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_scenario_store.py tests/auto_trade/manage/test_adds.py tests/auto_trade/manage/test_service_soft.py tests/auto_trade/manage/test_secondary*.py tests/auto_trade/risk/test_engine.py tests/auto_trade/app/test_entry_execution*.py --basetemp=C:/pt/wt_s1/.pt4` + `scripts/diagnostics/safety_invariant_check.py --paths <변경 운영 파일>`.

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/S1x_report.md`: finding 별 `[재확인 결과] [수정 파일:함수] [테스트 이름]` + `[테스트 명령 + 요약 줄 원문] [safety 출력] [남은 위험]`.

## 금지
새 파일(보고서 1개 예외)·새 액션 enum·스탑 기하/노이즈 floor 값·07 실행·킬스위치·`risk/` 승인 게이트 변경(#4 는 기록 산식만)·테스트 양산·전체 스위트.
