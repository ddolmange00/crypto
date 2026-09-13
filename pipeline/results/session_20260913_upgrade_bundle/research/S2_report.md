# S2′ 구현 결과

[원인·수정 범위]

대표님 요청: “시나리오에 2차진입까지 들어가되, 2차진입 필요한 매매와 아닌 매매를 구분”, “2차매수할 때를 고려해서 처음 진입할 때 RR 판정 계산”.

기준 HEAD는 `4f39dc6a`(S1′), 작업 시작 git status는 변경 항목이 없었습니다. 실측 시각은 `2026-09-14 08:33:08 +09:00`입니다.

19개 blueprint 선언, 정책 보존·복원, LEG1의 형제 ADD 참조, 캠페인 RR 비교 계산을 반영했습니다. **실제 승인 정책 변경은 미완료입니다.** 지정된 RR 1.2 계산은 HEAD에서 이미 승인 게이트가 아닌 `baseline.would_deny` 비교 기록이었습니다. 다른 게이트·스탑·07 실행 수정 금지에 따라 신규 승인 게이트를 만들지 않았습니다. 데스크 리스크 카드도 미연결입니다. 커밋하지 않았습니다.

[무기별 second_entry 값 + 근거 1줄]

PASSIVE의 정책은 코드상 무효화·유지 논지에 근거한 이번 선택이며, 수익 우월성에 대한 실측 결론이 아닙니다. holding 수치는 기존 payoff 선언값이며 실제 시간 청산 가동을 뜻하지 않습니다. 근거 파일은 각 무기의 아래 blueprint입니다.

| 무기 | second_entry | 근거 |
|---|---|---|
| A_pullback_swing | BOTH | 대표님 표. 구조 경계 종가 이탈 전까지 지지 눌림·추세 재개를 유지하며 기존 래더를 보존합니다. |
| A5_htf_day_pullback | BOTH | 대표님 표. pullback swing 이탈 시 무효, 7200초 payoff 계획과 기존 눌림 래더를 보존합니다. |
| A6_breakdown_short_swing | BOTH | 대표님 표. breakdown/breakout stop 복귀·이탈 시 무효, 7200초 추세 유지 계획과 기존 래더를 보존합니다. |
| L3_trendline_bounce_day | BOTH | 대표님 표. projected trendline buffer 종가 이탈 시 무효, 14400초 추세 유지 계획의 기존 래더를 보존합니다. |
| B_breakout_day | PYRAMID_ADD | 대표님 표. 돌파 수용/리테스트의 7200초 계획이며 수익 증명 후 재개하는 불타기만 허용합니다. |
| S_sweep_reversal_swing | NONE | 대표님 표. 스윕 후 레인지 재진입·반대편 회전의 14400초 단일 진입 계획입니다. |
| L1_fvg_reclaim_day | NONE | 대표님 표. FVG far edge 종가 이탈 시 무효인 14400초 계획; ADD를 제거하고 LEG1 0.90·유보 0.10으로 선언합니다. |
| RF3_crowd_fade_scalp | NONE | 대표님 표. crowd-fade 경계 종가 이탈 시 무효인 7200초 단일 회귀 계획입니다. |
| BM2_vol_contraction_scalp | NONE | 대표님 표. structural stop 종가 이탈 시 무효이며 5400초 계획에서 구조 목표에 전량 청산합니다. |
| BM1_momentum_burst_scalp | NONE | 정책 선택. impulse origin+prior ATR 경계 이탈 시 무효인 7200초 단일 임펄스 계획을 유지합니다. |
| BM3_day5m_transition_day | NONE | 정책 선택. supertrend line 종가 이탈 시 무효인 3600초 단일 추세 전환 계획을 유지합니다. |
| C1_topping_reversal_swing | BOTH | 정책 선택. 패턴 경계 종가 이탈 전 넥라인 회전을 유지하는 논지이며 기존 enable_ladder=True를 보존합니다. holding 초 값은 지정 파일에서 미확인입니다. |
| C2_bear_continuation_swing | BOTH | 정책 선택. 패턴 경계 종가 이탈 전 flag/triangle 추세 지속을 유지하는 논지이며 기존 enable_ladder=True를 보존합니다. holding 초 값은 지정 파일에서 미확인입니다. |
| L2_naked_poc_magnet_scalp | NONE | 정책 선택. closed break 또는 POC pretouch가 무효 조건이며, 3600초 계획에서 POC 도달 시 90%를 청산합니다. |
| L4_scalp3m_mr_scalp | NONE | 정책 선택. 3분 rejection extreme+prior ATR 경계 이탈 시 무효인 1800초 단일 평균회귀 계획입니다. |
| RF1_band_fade_scalp | NONE | 정책 선택. band-fade 경계 종가 이탈 시 무효이며 보유 계획은 트리거 8봉의 단일 회귀입니다. |
| RF4_funding_fade_scalp | NONE | 정책 선택. funding-fade 경계 종가 이탈 시 무효인 7200초 단일 회귀 계획입니다. |
| RF6_lsr_flat_funding_scalp | NONE | 정책 선택. LSR-fade 경계 종가 이탈 시 무효인 7200초 단일 회귀 계획입니다. |
| R_gex_reversal_scalp | NONE | 정책 선택. pin에서 벗어난 swing 경계 종가 이탈이 무효 조건이며 보유 계획은 가장 가까운 옵션 만기에 결속됩니다. |

[선언→관리 배선 설명(어느 seam)]

1. 각 blueprint가 클래스 `second_entry`를 명시하고 모든 `materialize` 반환에 `second_entry=self.second_entry`를 싣습니다. 직접 생성은 ScenarioCandidate 인자, 기존 single-leg/pattern helper 반환은 dataclasses.replace를 사용했습니다.
2. 실제 코드에서는 birth ATR 등이 있는 ManagementCharterSpec가 blueprint 반환 뒤에 조립됩니다. 지정 파일만 수정하면서 관측값 생성 로직을 복제하지 않기 위해 `ScenarioCandidate.second_entry`를 전달 필드로 추가했습니다. 기존 `ScenarioCandidate.__post_init__`의 charter 결속 지점에서 `replace(charter_spec, second_entry=...)`로 인계합니다. blueprint마다 완전한 ManagementCharterSpec 생성자를 중복하지 않았습니다. 관리 층은 기존 확정 charter만 읽습니다.
3. `ScenarioBlueprint.assert_declared_emissions`에서 NONE+ADD 거절, PULLBACK_ADD/BOTH의 래더·trigger 요구, PYRAMID_ADD의 rung 방출 거절을 구현했습니다. 기하 불성립은 기존 helper가 AllocationPlan.reason에 `ladder_geometry_unavailable:`를 붙인 경우만 예외입니다. 래더 가격·분할 산술과 스탑 기하는 바꾸지 않았습니다.
4. scenario_store에 후보 선언과 charter 정책 저장·복원을 추가했습니다. semantic_digest_from_payload에도 신규 선언을 조건부 편입하여 동일 기하의 정책 변경이 재스캔 NOOP로 사라지지 않게 했습니다. 기존 geometry digest 버전과 원장 행은 수정하지 않았습니다.
5. 기존 `manage/charter.py:resolve_management_charter`가 spec.second_entry를 출생 charter에 고정하고, 기존 `manage/adds.py` 두 생산자가 소비합니다. S1′ policy·무효화 게이트 코드는 수정하지 않았습니다.
6. B는 기존 `PlannedAddLeg(..., band=None)` 허용 계획으로 PYRAMID_PROOF_READY에 도달합니다. 새 관리 테스트가 수익 증명·재개봉 조건의 발화와 무효화 증거에 따른 침묵을 확인했습니다. B에 ADD 레그를 추가하지 않았고 L1의 기존 래더 생산은 제거했습니다.

[캠페인 RR 산식·digest 호환]

- EntryIntent.planned_add에 형제 ADD의 PriceBand·allocation_frac·정책을 묶습니다. LEG1이고 허용 charter와 ADD 형제가 있을 때만 빌더가 채웁니다. B처럼 rung이 없는 허용 계획은 None입니다. 복수 ADD·잘못된 정책·비유한 배분·LEG1 이외의 참조는 거절합니다.
- f1=LEG1 배분, f2=ADD 배분, a=기존 RR anchor, p=ADD band.reference입니다. 엔진은 `planned_add_frac=f2/(f1+f2)`로 정규화하여 유보 자금을 제외합니다.
- `blended=(f1*a+f2*p)/(f1+f2)`, `risk=abs(blended-baseline_stop)`, `reward=abs(target_near-blended)`, `campaign_rr=reward/risk`입니다. 방향이 뒤집힌 기하·0 위험·비유한 값은 통과시키지 않습니다.
- baseline.reward_to_risk의 하한 비교에는 campaign_rr를 사용하고 leg1_reward_to_risk와 campaign_rr를 함께 직렬화합니다. 목표 비용·entry cost·passive drift 등의 다른 비교와 실제 EconomicGeometry.verdict·수량·스탑 계산은 유지합니다.
- LONG 예: a=100, stop=90, target=111, p=95, f1=0.75, f2=0.25 → LEG1 RR=1.1, blended=98.75, reward=12.25, risk=8.75, campaign RR=1.4입니다. SHORT 대칭 사례도 검증했습니다. 여기서 “통과”는 RR baseline 비교의 통과입니다.
- planned_add가 None이면 digest와 intent JSON에 해당 키를 넣지 않습니다. 기존 payload 키 집합으로 재계산한 digest, byte-stable 직렬화 왕복, _entry_evidence_pair 재구성까지 검증했습니다. 과거 후보에 ADD가 있으나 charter가 기본 NONE인 경우도 planned_add=None을 유지합니다. 신규 planned_add는 digest에 포함되어 배분 변조 시 불일치합니다.
- ADD 참조가 없으면 BaselineComparison 신규 키도 출력하지 않습니다. 기존 비교 payload의 키·값 및 기존 거절 사유 유지를 검증했습니다.
- 결과→원장 경계: `EconomicGeometry.as_payload()`의 baseline 하위에 두 값이 포함됩니다. 실제 writer 파일은 지정 읽기 범위 밖이므로 원장 저장 실행은 **미확인**입니다.
- **데스크 미연결:** `dashboard/crypto_reader.py:6478 risk_decisions_summary`의 최근 판정 SELECT와 카드 투영은 geometry와 두 RR 값을 읽지 않습니다. 리더는 확인만 했고 변경하지 않았습니다.

[변경 파일:함수]

다음 19개 파일의 클래스 second_entry와 materialize 반환을 수정했습니다. L1은 __init__의 폐기된 래더 속성도 제거했습니다.

- `00_auto_trade/src/auto_trade/weapons/A_pullback_swing/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/A5_htf_day_pullback/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/A6_breakdown_short_swing/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/L3_trendline_bounce_day/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/B_breakout_day/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/S_sweep_reversal_swing/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/L1_fvg_reclaim_day/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/RF3_crowd_fade_scalp/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/BM2_vol_contraction_scalp/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/BM1_momentum_burst_scalp/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/BM3_day5m_transition_day/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/C1_topping_reversal_swing/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/C2_bear_continuation_swing/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/L2_naked_poc_magnet_scalp/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/L4_scalp3m_mr_scalp/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/RF1_band_fade_scalp/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/RF4_funding_fade_scalp/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/RF6_lsr_flat_funding_scalp/blueprint.py:materialize`
- `00_auto_trade/src/auto_trade/weapons/R_gex_reversal_scalp/blueprint.py:materialize`

- `00_auto_trade/src/auto_trade/scenario/models.py` — SecondEntryPolicy, ManagementCharterSpec 타입, ScenarioCandidate.__post_init__.
- `00_auto_trade/src/auto_trade/scenario/blueprint.py:110` — ScenarioBlueprint.assert_declared_emissions.
- `00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py:248` — ladder_legs_and_allocation의 기하 불성립 사유.
- `00_auto_trade/src/auto_trade/entry/models.py` — PlannedAddRef, EntryIntent.__post_init__.
- `00_auto_trade/src/auto_trade/entry/idempotency.py` — build_entry_intent, expected_entry_intent_payload_digest.
- `00_auto_trade/src/auto_trade/infra/scenario_store.py` — _charter_spec_payload, _charter_spec_from, _candidate_payload, deserialize_candidate, semantic_digest_from_payload, _intent_payload, deserialize_intent.
- `00_auto_trade/src/auto_trade/risk/engine.py:79` — evaluate_entry_intent의 BaselineInputs 전달.
- `00_auto_trade/src/auto_trade/risk/economic_geometry.py` — BaselineInputs.__post_init__, BaselineComparison.as_payload, _baseline_comparison.
- `tests/auto_trade/strategy/test_passive_observe_roster.py:211` — test_all_blueprints_declare_second_entry_and_none_cannot_emit_adds 1개. 19개 정적 선언·반환 배선, 합성 후보의 charter 저장 왕복·방출 계약을 검사합니다. 19개 시장 상황을 모두 materialize한 검증은 아닙니다.
- `tests/auto_trade/manage/test_adds.py:1241` — test_pyramid_only_policy_reaches_proof_without_a_ladder_rung 1개.
- `tests/auto_trade/scenario/test_structural_stop_gate.py:599` — test_planned_add_campaign_rr_and_durable_intent_compatibility 1개.
- `tests/auto_trade/strategy/test_fvg_reclaim.py` — 기존 LONG/SHORT materialize 테스트에 NONE charter·단일 레그 검사 추가.
- `tests/auto_trade/weapons/test_b_breakout_acceptance.py` — 기존 _materialize helper에 PYRAMID_ADD 선언·단일 레그 검사 추가.
- 이 보고서 `pipeline/results/session_20260913_upgrade_bundle/research/S2_report.md`만 신규 산출 파일입니다.

[테스트 명령 + 요약 줄 원문]

`rg --files tests` 경로 검색에서 test_economic_geometry*.py가 발견되지 않았습니다. 새 파일 금지에 따라 캠페인 RR 검증을 지정된 기존 test_structural_stop_gate.py에 추가했습니다. B 테스트는 실제 위치인 tests/auto_trade/weapons/의 두 파일을 사용했습니다.

```powershell
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/scenario/test_structural_stop_gate.py tests/auto_trade/strategy/test_passive_observe_roster.py tests/auto_trade/manage/test_adds.py tests/auto_trade/strategy/test_fvg_reclaim.py tests/auto_trade/weapons/test_b_breakout_acceptance.py tests/auto_trade/weapons/test_b_breakout_retest_window.py --basetemp=C:/pt/wt_s2/.pt
```

```text
1 failed, 164 passed in 6.09s
```

실패 원인은 신규 무기고 테스트가 materialize 외 helper의 replace() 반환도 선언 검증 대상으로 잡은 것입니다. AST 검색 범위를 materialize로 좁혔고 생산 코드는 추가 변경하지 않았습니다. 실패한 파일만 재검증했습니다.

```powershell
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/strategy/test_passive_observe_roster.py --basetemp=C:/pt/wt_s2/.pt
```

```text
9 passed in 1.62s
```

`git -c core.safecrlf=false diff --check`는 무출력·종료코드 0입니다. 변경 경로 검사는 수정 파일 32개가 허용 목록과 정확히 일치하고 신규 파일이 S2_report.md뿐임을 확인했습니다. HEAD는 4f39dc6a로 유지됩니다.

전체 스위트·봇 기동·runtime smoke·외부 모델 검수·별도 safety_invariant_check.py 실행은 하지 않았습니다. 지정 파일 읽기·지정 테스트 범위를 유지했습니다.

[남은 위험]

- **실제 진입 승인 RR 미연결:** HEAD의 1.2는 비교 관측값입니다. 이번 변경으로 “이전에 RR 1.1로 거절되던 실제 주문이 1.4로 승인된다”고 말할 수 없습니다. 실제 gate 신설 또는 기존 경제성 판정 변경은 다른 게이트 수정 금지와 정합하는 후속 범위가 필요합니다.
- **데스크 미연결, 원장 저장 실행 미확인:** 두 RR은 geometry 직렬화까지 연결했습니다. 리스크 카드에서는 보이지 않으며 운영 DB 쓰기를 검증하지 않았습니다.
- **계획 배분과 실제 ADD 수량은 다른 계약:** 기존 ladder.py 주석상 ADD allocation은 선언 값이고 실제 ADD 수량은 남은 위험 예산으로 결정됩니다. 캠페인 RR은 계획 f1/f2가 체결됐을 때의 조건부 기하이며 ADD 미체결·다른 실제 배분·미래 손익을 보장하지 않습니다.
- C1/C2의 기존 helper 래더는 보존했습니다. 해당 helper 본문·전 무기의 실제 시장별 materialize는 읽기/테스트 범위 밖이므로 전량 동작은 미확인입니다. PASSIVE 정책의 수익 효과도 미측정입니다.
- B의 rung 없는 소비자 발화는 검증했습니다. 앱의 permission 생산자 본문·운영 배선은 지정 파일 밖이므로 이번 세션에서 재검증하지 않았습니다.
- 기존 저장 charter를 소급 활성화하지 않습니다. 과거 정책 누락은 NONE으로 복원하고 신규 선언은 후보 semantic digest에 반영합니다.
- L1의 기존 호출 호환성을 위해 ladder_add_wait_seconds 인자는 입력 검증만 유지하며 ADD 생산에는 사용하지 않습니다. manifest/설정 정리는 범위 밖입니다.
- 기존 S1′의 breakeven_min_r·tp1_target·runner_policy를 charter 저장기가 직접 저장하지 않는 문제는 이번 second_entry 저장 수정에 포함하지 않았습니다. 출생 시 직접 charter 조회의 해당 값 보존은 별도 확인이 필요합니다.
