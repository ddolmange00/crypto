# S2′ — 시나리오가 2차진입 정책을 선언하고, 진입 RR 이 그것을 반영한다 (astra 구현 브리프)

> **APPROVED-BY-대표님 2026-09-14 (PRINCIPLES §2 ① 브리핑·승인 단계는 lead 가 이미 마쳤다). 브리핑을 다시 내거나 승인을 묻지 말고 즉시 구현하라. 비대화식 실행이라 질문하면 그대로 종료된다. 판단이 갈리는 지점은 보고서 [남은 위험] 에 적고 진행한다.**

You are implementing in this worktree (cwd). Answer in Korean. Read ONLY the files listed. Minimal diff. Do not commit.

## 대표님 규칙 (2026-09-14 확정)
- "시나리오에 2차진입까지 들어가되, 2차진입 필요한 매매와 아닌 매매를 구분한다. 무조건 2차진입은 비효율. 무효화 조건이 뜨면 2차진입 안 하고 그냥 손절."
- "2차매수할 때를 고려해서 처음 진입할 때 RR 판정 계산 잘하도록."
- 핵심: **각 패밀리·진입별로 특화된 시나리오 → 시나리오에 맞는 포지션관리**가 매끄럽게. 즉 2차진입 정책은 무기(blueprint)가 시나리오에 **선언**하고, 관리 층은 그 선언만 읽는다(전역 다이얼 금지).

## 사실 (실측)
- ADD 레그 생산자 = `scenario/geometry_primitives/ladder.py` `ladder_legs_and_allocation`(248-)·`LadderConfig`(68-)·`LADDER_ADD_TRIGGER_KEY`. 사용 무기 5: A_pullback_swing(blueprint 246-320 예시)·A5·A6·L1·L3. 미사용 ACTIVE 4: B_breakout_day(LEG1 202-227, declared_trigger_keys 107)·BM2(LegSpec 152)·RF3(LegSpec 155)·S_sweep(66,153).
- ADD 소비자(완성돼 있음): `manage/adds.py` — `PLANNED_LADDER_READY`(물타기: 계획 rung 밴드 도달 + 확인봉, underwater) · `PYRAMID_PROOF_READY`(불타기: `favorable_r ≥ proof_r` + 추세 정렬 + 얕은 되돌림 후 재개). 무효화 시 rung 취소 = `SCALE_IN_INVALIDATED → ManageAction.CANCEL_RESTING`(`manage/models.py:94-116` docstring, `service._assemble_cancel_resting_directive`).
- 시나리오→관리 인계 seam = `scenario/models.py:645 ManagementCharterSpec(thesis_kind, exit_style)` → `manage/charter.py:359 resolve_management_charter` (출생 시 1회, 불변).
- 진입 RR 게이트 = `risk/economic_geometry.py` 1030-1045(`baseline_rr` vs `min_reward_to_risk` 1.2) ← `risk/engine.py` 171-200 ← `EntryIntent`(`entry/models.py:160`; `entry/idempotency.py:142` 생성, `infra/scenario_store.py:837` 복원, `payload_digest` 동일성 `engine.py:220`). EntryIntent 는 형제 ADD 레그를 모른다.

## 할 것
### S2-a 선언 축
- `scenario/models.py`: `SecondEntryPolicy(str, Enum) = NONE | PULLBACK_ADD | PYRAMID_ADD | BOTH` 신설, `ManagementCharterSpec` 에 `second_entry: SecondEntryPolicy` 추가(기본값 없음 — 모든 blueprint 가 명시). `ScenarioCandidate` 가 이미 charter spec 을 실으면 그 경로, 아니면 `PayoffPlan`/`AllocationPlan` 옆 기존 필드 하나로.
- 무기별 값(대표님 표): A_pullback·A5·A6·L3 = BOTH · B = PYRAMID_ADD · S_sweep·L1 = NONE · RF3·BM2 = NONE · 나머지 PASSIVE 무기는 논지대로 1줄 근거와 함께 채운다(추측 금지 — 각 blueprint 의 invalidation·holding 으로).
- 정합: `NONE` 인데 ADD 레그를 내면 `BlueprintDeclarationError`; `PULLBACK_ADD/BOTH` 는 래더 rung 이 서야 하고(기하 불성립 폴백은 허용, `AllocationPlan.reason` 으로 식별) · `PYRAMID_ADD` 는 rung 없이 불타기만(adds.py 의 PYRAMID_PROOF_READY 가 rung 없이도 도달 가능한지 확인해서, 불가능하면 pyramid 용 ADD 레그를 **진입 밴드 위/아래 = 증명 뒤 재개 밴드**로 선언하는 기존 helper 사용). S_sweep·L1 은 ADD 레그를 내지 않는다(현재 L1 은 래더 사용 중 → 제거).
- 관리 측: `manage/adds.py` 의 두 생산자가 charter 의 `second_entry` 를 읽어 허용된 것만 발화(`NONE` = 둘 다 침묵, `PULLBACK_ADD` = LADDER 만, `PYRAMID_ADD` = PYRAMID 만). 무효화 증거(`SCALE_IN_INVALIDATED`, disqualifier, structural invalidation)가 있으면 ADD 생산 금지 + rung 취소 — 기존 경로 확인만 하고 빠진 배선이 있으면 그것만 잇는다.

### S2-b 진입 RR 이 계획된 2차진입을 반영
- `entry/models.py` `EntryIntent` 에 `planned_add: Optional[PlannedAddRef] = None`(`band: PriceBand`, `allocation_frac: float`, `policy: SecondEntryPolicy`) 추가; `idempotency.py:142` 빌더가 LEG1 후보의 형제 ADD 레그에서 채움; `scenario_store.py:837` 복원 동일; **digest 호환**: None 이면 digest 입력 제외(기존 durable 인텐트 불변).
- `risk/engine.py` 171-200 → `BaselineInputs` 에 `planned_add_reference/planned_add_frac` 전달; `economic_geometry.py` 1030-1045: 있으면 캠페인 기하 `blended=(f1·anchor+f2·rung_ref)/(f1+f2)`, `risk=|blended−baseline_stop|`, `reward=|target_near−blended|`, `campaign_rr` 로 판정, `leg1_reward_to_risk` 도 결과에 남김. 없으면 byte-identical. 리스크 판정 원장/데스크 리더(`dashboard/crypto_reader.py` 리스크 카드)에 두 값이 실리는지 확인, 없으면 보고에 "미연결".

## 테스트 (1회)
`tests/auto_trade/scenario/test_structural_stop_gate.py` · `tests/auto_trade/strategy/test_passive_observe_roster.py`(선언 전수 계약 1개 추가) · `tests/auto_trade/manage/test_adds*.py`(policy 게이트 케이스 1개) · `tests/auto_trade/risk/test_economic_geometry*.py`(캠페인 RR 케이스 1개: LEG1 단독 1.1 → 캠페인 1.4 통과, ADD 없으면 불변) · B/L1 무기 테스트(`ls tests/auto_trade/strategy`). 명령: `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q <파일들> --basetemp=C:/pt/wt_s2/.pt`

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/S2_report.md`: `[무기별 second_entry 값 + 근거 1줄] [선언→관리 배선 설명(어느 seam)] [캠페인 RR 산식·digest 호환] [변경 파일:함수] [테스트 명령 + 요약 줄 원문] [남은 위험]`. 커밋 금지.

## 금지
새 파일(**보고서 `S2_report.md` 1개만 예외**)·새 모듈·`risk/` 의 다른 게이트·07 실행·킬스위치·스탑 기하·무기별 새 상수·전역/env 다이얼·테스트 양산·전체 스위트.
