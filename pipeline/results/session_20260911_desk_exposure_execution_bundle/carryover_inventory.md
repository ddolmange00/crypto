---
type: session-result
status: inventory
updated: 2026-09-11
tags: [crypto, researcher, qa, desk-exposure, carryover]
---

# S06/S10/S13~S18 이월 인수

**2026-09-13 읽기 전용 후속:** 아래 표는 최초 정적 인수 기록입니다. 이후 허용된 현재 crypto registry·예약 원장·공유 receipt 대조에서 **S16 정기 pickup 반복 실행은 확인**, direction 축 실패와 LLM 전체 사이클 품질 등은 잔여로 분리했습니다. 상세·실제 집계·다음 조치는 [S16 control 감사](s16_control/results.md)가 소유합니다. S17 shadow keepalive는 실제 staged에 있으며 실행 기록0입니다. 기존 §15.5 위임은 유효하나 이번 시작 금지 지시 때문에 운영 변경하지 않았습니다. S06은 [동결 bounded 두 oracle 2pass/141.32초·695파일 변경0](s06_acceleration/results.md)을 추가 인수했고, 전체 historical 가속률은 여전히 미측정입니다. S12는 [09-13 00:05 갱신](s12/results.md)에서 A 실행 중·B 대기·경제 INCONCLUSIVE입니다. 최초 증거와 아래 당시 판정은 보존합니다.

**판정: INFO_ONLY.** 8건 모두 잔여 계약이 있으나 기존 구현을 재구축할 일은 아니다. 특히 **S16 cron 오프셋·공유 receipt와 S17 keepalive 함수는 구현됨**, **S17 새 재무 정책·S18 목표별 판정은 구현 근거 부족**, **S13 보유 중 현금 경로·peak는 09-11 구현됨**으로 인수한다. 아래는 현 worktree 정적 대조이며 운영 반영·성과 통과 판정이 아니다.

읽기 순서: `PHASE.md:21` → `01_flow_V3/CHECKLIST.md` → `01_flow_V3/PLAN.md:40` → 아래 layer plan → `01_flow_V3/DESIGN_V2_REBUILD.md:362` → 관련 최근 결과·코드·테스트. 중앙 합류표는 `01_flow_V3/PLAN.md:124`. S12 진행·DX01 데이터 조사는 제외했다.

경로 약칭: **P**=`00_auto_trade/src/auto_trade`, **T**=`tests/auto_trade`, **L**=`01_flow_V3`, **R**=`pipeline/results` (모두 `C:/Users/ddolm/orca/crypto` 기준). `already implemented`는 특정 하위 계약의 구현, `partially-tested`는 전체 슬라이스 완료 증거 부족, `docs-only`는 설계는 있으나 조사 범위에서 실행 구현을 찾지 못한 상태다.

| 이월·소유 plan | 현재 구현·생산→소비 근거 | 해야 할 최소 작업 | 기존 테스트·검증 명령 |
|---|---|---|---|
| **S06 → DX08**. `L/11_replay/plan.md:189`, `:269` | **already implemented / partially-tested**. Hurst 캐시 `P/observe/indicators.py:436` → `P/observe/conditions.py:528`; replay 좌표 캐시 `P/replay/transport.py:1239`. `P/replay/batch.py:379`는 순차 batch 경로. | 초기 색인과 batch 병렬화를 동일 결과/hash oracle 위에서 개선. 초기 로드·전체 replay wall/CPU/RAM을 분리 측정. 국소 Hurst 개선을 전체 가속률로 확대하지 않는다. | `T/replay/test_driver.py:3334`의 실제 체결·관리·복기 동일성. **V06**. |
| **S10 → DX08**. `L/03_strategy/plan.md:639`, `L/11_replay/plan.md:279` | 연구 경로 **already implemented**, 경제 증거 **partially-tested**. `scripts/analysis/rs_leadlag_study.py:473` CLI → `:976` 두 가설 trial 등록. `:942` 계수0 판정 → `P/app/bootstrap.py:1633` 조립 → `P/risk/joint_allocation.py:1611` 소비. | 교정된 OOS/coverage 재측정, BTC bias·R 단위 변환과 동일 위험/비용 정책 비교. 근거 전 `conditional_tilt_r=0.0`, `INCONCLUSIVE` 유지. | cross-symbol predictive·RS/lead-lag·paired-block의 시간축/오류예산/coverage 테스트. **V10**. |
| **S13 → DX06·DX08**. `L/08_manage/plan.md:399`, `:466`; 원계약 `L/DESIGN_V2_REBUILD.md:272` | 현금 경로 **already implemented**: `P/app/manage_execution.py:1616` 관측 저장 → `P/learn/exit_review.py:1406` 경로 포획·보강 기록 → `dashboard/crypto_reader.py:2325` 소비. DX 캠페인 통합은 **docs-only**. | 동일 진입의 패밀리별 보유/트레일/부분청산/ADD 전체 순보상 비교, 순익·순손실 비대칭 진단. 기존 현금 관측·coverage를 부모 target/layer/re-add/재시작에 연결. `L/09_learn/plan.md:103`의 현금 경로 잔여 문구만 보고 재구축하지 않는다. | cash-path/store/capture 및 기존 manage·ADD 회귀. **V13**. |
| **S14 → DX08**. `L/09_learn/plan.md:306`, `:337`; 원계약 `L/DESIGN_V2_REBUILD.md:273` | 보정 저장·졸업 평가 `P/learn/calibration.py:452`, `:1732`, acceptance `P/learn/acceptance.py:334`는 **already implemented**. `P/replay/report.py:1708`은 14개 acceptance 입력을 미생산으로 명시. 전체 승격 증거 종결은 **partially-tested/미확인**. | 기존 추정기→셀/family별 유효표본·보정/OOS·trial 계보→acceptance 소비를 종결. 계좌/position/layer/campaign의 현금·위험 분모 대사. 연구/운영 표본·새 정책/옛 표본을 분리. | calibration store/edge·acceptance/trial/PIT·effective_n. **V14**. |
| **S15 → DX05·DX08**. `L/06_risk/plan.md:200`, `:250`; 원계약 `L/DESIGN_V2_REBUILD.md:274`, `:348` | S07 공동 solver·결속 `P/risk/joint_allocation.py:923`, `:1321`는 **already implemented**. `:1104`는 EVSI 수량 산정 입력의 미생산을 설명. `scripts/ops/desk_data.py:2432` 성장 하한/CVaR는 null 계약. 완성된 강건 성장·EVSI 생산 경로는 **not found in inspected scope**. | 불확실성 유도 사이징·정보가치·증거금/bracket/청산·공동 꼬리를 기존 배분/원자 reservation에 통합. 파산 terminal·90일 운영점 및 5정책 paired 비교. DX 부모 target/예약도 같은 경로에 흡수. | joint allocation·R4 tier·effect-store/청산 회귀. **V15**. |
| **S16 → DX07·DX09**. `L/00_app/plan.md:509`, `L/10_infra/plan.md:287`; `L/DESIGN_DESK_V2.md:250` | **already implemented / 정기 실증 partially-tested**. `scripts/ops/desk_jobs.py:31` 5레인 등록 → `:142` 슬롯 claim → `:369` 기존 생산 함수 → `:324` 성공 receipt 신선도. `scripts/ops/crypto_desk.py:2276` notifier+4생산 스레드 유지. | 현행 control job→정기 실행→receipt/원장→조회 신선도 대사. 아래 cron 정정 반영. `/api/portfolio`와 `/api/risk_policy`의 공유 census 조회 캐시, DX07 화면 계약 마무리. | job/thread 중복 억제 `tests/test_desk_jobs.py:86`, stale 회수 `:131`, 실제 serve 조립 `tests/test_crypto_desk.py:1852`. **V16**. |
| **S17 → DX09**. `L/10_infra/plan.md:287`, `L/00_app/plan.md:536`; 원계약 `L/DESIGN_V2_REBUILD.md:276` | keepalive **already implemented**: `scripts/ops/crypto_ctl.py:880` → `:888` start/중복 억제 → `:1036` dispatch. control 현재 활성 상태 **미확인**. 재무 UCB/e-process는 **docs-only**; 현재 daily-loss 생산/소비는 아래 확인. | control 요청→정책검사→승인기록→실행→확인 및 복구 결속 확인. 새 재무정책을 기존 3개 판단 지점과 단일 kill epoch에 통합; 교정 증거·새 정책 버전으로 재개. notifier 최종 소유도 S17 판정(`L/DESIGN_DESK_V2.md:260`). | 수동 stop/start/restart 의사 보존 `tests/test_crypto_ctl_lock.py:262`, `:282`, `:304`; authority/실행 거부 회귀. **V17**. |
| **S18 → DX08·DX09**. `L/11_replay/plan.md:279`, `L/00_app/plan.md:539`; 원계약 `L/DESIGN_V2_REBUILD.md:277`, `:357` | 일별 자산/log-return `P/replay/report.py:1366`, paired A/B→CLI `P/replay/experiment.py:726`, `:745`, holdout 봉인 `P/learn/trials.py:525`→`P/replay/driver.py:1318`은 **already implemented**. M2~M4 전용 판정 **docs-only**; 최종 성과 증거 **not found in inspected scope**. | 아래 목표별 평가·반복 확인 오류예산을 기존 trial/report에 결속. S17 후 미사용 평가창·용량/비용 스트레스·승인된 paper 실측·전체 회귀로 판정. UI/표적 테스트 성공은 대체 증거가 아니다. | KST/결측·재현성·read-only report, trial/PIT/paired block. **V18**. |

**S16·S17에서 낡은 결론을 피할 근거**

- S16 초기 결과의 same-minute 충돌은 최종 결과 `R/session_20260908_s16c_desk_lane_ownership.md:237`에서 **5레인 cron 오프셋·doctor PASS**로 보완됐다. `:238`에서 생산 스레드도 복원됐다. 현재 코드와 일치한다. 중앙 `L/PLAN.md:34`의 충돌 미실증은 정기 발화 증거 잔여로 인수하며, 충돌 수정 전체가 미구현이라고 판정하지 않는다.
- 현재 `tests/test_desk_jobs.py:330`은 **외부 control 저장소를 직접 읽는다**. `:367`의 shadow keepalive `staged_jobs` assertion은 테스트의 기대값이며 **현재 registry 상태의 증거가 아니다**. 이 테스트와 control doctor는 이번 범위에서 실행하지 않았다. 09-03 staged 기록(`R/session_20260903_cr2_control_wiring.md:22`) 역시 역사 증거다.
- S16 조회 캐시는 이미 있다(`scripts/ops/crypto_desk.py:1768`). 다만 두 route가 각각 `scripts/ops/desk_data.py:2455`, `:2546`의 `_r4_geometry_census()`를 호출하며 그 본체 `:2191`은 원장 직독이다. 잔여는 **공유 census 캐시**이며 일반 조회 캐시 부재가 아니다.
- S17 현행 재무 판단은 entry `P/risk/engine.py:298`, ADD `P/risk/management.py:254`, kill `P/infra/kill.py:510`의 고정 일손실이다. `P/app/ticks.py:1360`→`P/infra/kill.py:1463`으로 runtime에 연결된다. `P/infra/kill.py:540`은 다음 KST일 해제다. 새 정책은 `scripts/ops/desk_data.py:2545`에서 UCB/e-process/정책버전을 null로 반환하고 `scripts/ops/crypto_desk.py:1753`에 조회만 등록돼 있다. **조회 route가 있다는 사실로 정책 구현 완료를 주장할 수 없다.**

**S18 목표와 현행 기반의 경계** (`L/DESIGN_V2_REBUILD.md:357`)

| 계약 | 실제 구현 범위 | 최소 잔여 |
|---|---|---|
| M2 월 +50% | KST 일별 자산·로그수익 입력은 있음 | 비중첩 달력월 로그수익 평균 하한 ≥ `log(1.5)` 판정 |
| M3 일 +10% | paired block은 B−A 상대 개선을 계산 | 절대 일 기하평균 하한 ≥ 10%; 3·5%는 이정표 |
| M4 일 +20% 안정 | 일별 경로·꼬리 관측 기반은 있음 | 일 기하평균 하한 ≥ 20% **및** P(일수익≥20%) 하한 ≥95% |
| 반복 확인·최종 평가 | `P/learn/paired_block.py:185` 단회 α 입력, trial/holdout 접근 봉인 있음 | 단계 α=0.0125·look별 α/[k(k+1)] 기록, 후보/정책/데이터·미사용 평가창 결속, 실제 최종 평가 |

S15의 최대 강건 성장 대비 95% 운영점, CVaR₀.₉₅, M4의 달성일 확률 하한 95%는 서로 다른 계약이다. 기존 acceptance의 PF/net-R/DSR/PBO 판정(`P/learn/acceptance.py:31`)을 M2~M4 판정으로 바꿔 부르지 않는다.

**가용 검증 명령**

프로젝트 루트에서 실행한다. 아래는 **존재하는 테스트/노드에 대한 후속 명령이며 이번 조사에서 pytest를 실행하지 않았다.** 새 M2~M4/재무정책/DX 통합의 assertion은 구현 시 추가해야 한다. S16 registry 테스트는 타 프로젝트 읽기 경계 때문에 제외했다. 운영 CLI `--once`는 실제 생산/저장을 하므로 조사 명령으로 실행하지 않는다.

```powershell
# V06 — 캐시 결과 동일성; 전체 가속률 측정은 별도
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/auto_trade/replay/test_driver.py -k 's06_histogram or three_datasets_replay'
# V10 — 연구 경로, 시간/coverage/오류예산
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/auto_trade/learn/test_cross_symbol_predictive.py tests/auto_trade/learn/test_rs_leadlag_study.py tests/auto_trade/learn/test_paired_block.py
# V13 — 현금 경로와 기존 관리/ADD
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/auto_trade/app/test_manage_cash_path.py tests/auto_trade/infra/test_cash_path_store.py tests/auto_trade/learn/test_cash_capture.py tests/auto_trade/manage tests/auto_trade/app/test_manage_add_execution.py
# V14 — 보정·졸업·trial/PIT
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/auto_trade/learn/test_calibration_store.py tests/auto_trade/learn/test_calibration_edge.py tests/auto_trade/learn/test_acceptance_trials_pit.py tests/auto_trade/learn/test_effective_n.py
# V15 — 현행 배분·위험/예약 기반
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/auto_trade/risk/test_joint_allocation.py tests/auto_trade/risk/test_r4_tier_sizing.py tests/auto_trade/infra/test_effect_store.py
# V16 — 외부 registry 테스트 제외; fixture receipt만
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/test_desk_jobs.py -k 'not test_control_jobs_registry_contains_five_offset_desk_lanes'
# V17 — 실제 봇 기동 없이 mock/tmp_path 의사·authority 계약
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/test_crypto_ctl_lock.py::test_manual_stop_clears_the_desire_and_keepalive_stays_down tests/test_crypto_ctl_lock.py::test_manual_start_records_the_desire_and_keepalive_resumes tests/test_crypto_ctl_lock.py::test_restart_does_not_touch_the_desire tests/auto_trade/infra/test_authority_kill.py tests/auto_trade/risk/test_authority_kill_integration.py
# V18 — 현행 평가 기반; M2~M4 성과 검증을 뜻하지 않음
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/auto_trade/replay tests/auto_trade/learn
```

**외부 의존성과 기존 위임**

| 항목 | 의존성·현재 판정 | 인수 시 처리 |
|---|---|---|
| S06 | 기존 데이터/CPU/RAM으로 비교 가능; 현재 사용량 미확인 | §15.5 `L/DESIGN_V2_REBUILD.md:376`: replay ≤2, RAM≤50%, 디스크 여유≥20GB. 이번에 프로세스/자원 조사하지 않음 |
| S10 | BNB·장기 1m coverage 및 재표본 계산 자원; 현 확보 상태 미확인 | `R/session_20260909_s10_rs_vs_leadlag.md:308` 잔여를 기존 담당 데이터 inventory와 결합 |
| S13~S15 | 미사용 holdout·계보 있는 비용/분포/패밀리 표본; 신규 키/유료 원천 필요성 미확인 | 계약/fixture 작업과 실제 성과 증거를 구분; S12 결과는 해당 담당자에게 인수 |
| S16·S17 control | 현재 jobs/staged·scheduler 상태·정기 실행/승인/복구 증거는 **외부 범위라 미확인** | §15.5 `:366`, `:367`, `:375`는 paper 재기동·keepalive 활성·crypto control 경로 변경 상시 위임. **재승인 필요로 분류하지 않음**. 이번 직접 지시의 타 프로젝트 읽기/운영변경 금지가 우선. 후속 담당자가 현재 registry/doctor CLI부터 확인 |
| S18 | 미사용 평가창·충분한 달력 표본·용량/실행모델·paper 실제 증거 | 봉인 API/시험 통과만으로 충족 불가; 표본 미달/지원 불가를 INCONCLUSIVE로 유지 |
| 공통 | 무료 키 발급·유료 구매·외부 계정의 실제 보유 미확인 | §15.5 `:373`, `:374` 무료 의존성 위임과 수동 키 발급 구분. 이번에는 설치/키/계정/알림 전송 없음 |

**기존 실행 증거 — 이번 결과와 합산하지 않음**

| 증거 | 기록된 결과·한계 |
|---|---|
| `L/11_replay/plan.md:203`, `R/session_20260911_algorithm_continuation.md:89` | Hurst 관련 1,267검증·독립9체크, 국소 CPU 감소. ADX 전체봉 캐시는 기각; 전체 replay 가속률 미확인 |
| `R/session_20260909_s10_rs_vs_leadlag.md:328` | 교정 후 97 passed. 교정된 대형 경제 재측정 완료 아님 |
| `R/session_20260911_algorithm_continuation.md:48` | 당시 소비자177·엔진7669/1skip·659파일 동일. S13 현금 경로 후속 근거; S14/S15 성과 완료 근거 아님 |
| `R/session_20260908_s16c_desk_lane_ownership.md:365`, `:381` | 197 passed, cron parser 충돌 0·doctor PASS 기록. 현재 정기 발화/registry 상태 증명 아님 |
| `R/session_20260908_s05_lifecycle_experiment_harness.md:816` | 당시 replay/learn682·엔진6730/1skip. S18 목표 수익 달성 증거 아님 |

**조사·검증 기록**

- 역할: lead researcher/qa(S16·S17·통합), Carson(S06·S10), Euler(S13~S15), Planck(S18); 모두 읽기 전용 조사 후 종료. 별도 스킬 실행 없음. 조사 결과는 위 경로 대조 후 채택했으며 미확인 운영 상태는 채택된 사실로 승격하지 않았다.
- `absence_claim_verification`: `rg`로 `00_auto_trade/src/auto_trade`, `scripts/ops`, `scripts/analysis`, `dashboard`, 관련 `tests`, `01_flow_V3`, 관련 9월 `pipeline/results`의 이름/별칭/등록/생산/소비/테스트를 대조했다. 검색어군: `Hurst/histogram/cache/batch`, `RS/leadlag/conditional_tilt_r`, `cash_path/capture/calibration/acceptance/EVSI`, `desk_jobs/receipt/cron/keepalive`, `continuation_value/e_process/financial_kill/daily_loss`, `daily_equity/paired_block/holdout/M2/M3/M4`. 부재 주장은 이 조사 범위에 한정한다. 외부 control 파일·프로세스·데이터 원장은 열지 않았다.
- 실행: `.venv/Scripts/python.exe -B scripts/research/session_bootstrap.py --latest 1` 및 `task_packet.py --goal 'Read-only S06 S10 S13-S18 carryover inventory; exclude S12 and DX01; crypto only' --paths pipeline/results/session_20260911_desk_exposure_execution_bundle/carryover_inventory.md` → 둘 다 exit 0, docs 범위·backtest_required=false. 출력만 읽고 추가 파일 저장 없음.
- pytest: **미실행**. 요청된 간결한 inventory 우선이며 기존 assertion/실행 기록/명령 경로를 대조했다. 현재 dirty worktree의 전체 테스트 통과·소스 동결은 주장하지 않는다.
- 변경 파일/applied_now: 이 파일 1개. 구현·운영·PHASE/CHECKLIST/plan 변경 없음. deferred_to_phase: 위 표의 기존 DX 합류 작업만; 새 아이디어/별도 backlog 없음. 대표님 추가 결정 요청 없음.
