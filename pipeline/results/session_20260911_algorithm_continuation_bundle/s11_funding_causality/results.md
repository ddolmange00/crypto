# S11 펀딩 source 시점 교정 — 세션 종료

**미래 펀딩 source가 통계에 들어가던 S0를 교정했습니다. 엔진8011 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일.** 전체 계획과 S12 경제 비교는 미완료입니다.

기존 `infra/flow_observations.py`는 source time에1초 capture 오차를 허용한 채8hgrid의 최신 행을 골랐습니다. 실제 시각이 판단보다0.5초 뒤인 표본도 오래된 grid 좌표로 반환되어 `app/flow_reader.py`의 음수 freshness를 통과했습니다. 기본20개 표본에서 rank0.05→1.0, 실제 순수 `funding_crowding`이 not_fired→fired로 바뀌었습니다. [원 재현](initial_probe.json), 독립 원행 oracle은 `qa_raw.json`에 있습니다. 주문 실행·현금 손실을 이 probe가 증명한 것은 아닙니다.

두 funding query는 **실제 source<=as_of인 행을 먼저 고른 다음** grid별 최신행을 선택합니다. 관측·물리 availability 상한과 capture의1초 tolerance는 유지합니다. 미래행이 오더라도 같은 grid의 유효한 이전 행을 지우지 않습니다. reader는 freshness에0<=age를 적용하고, 주입된 store의 미래 최신 대표값도 counts/center/scale/digest에서 제외합니다. 이전 대표값의 실제 clock을 알 수 없으면 새 current로 꾸미지 않습니다. 코드2개·테스트2개만 이전7991소스에서 달라졌습니다. [정규화 diff](source_delta.patch).

| 실행 | 실제 결과 |
|---|---|
| `run_checks.py lead_expanded_red --baseline` +infra/app두파일 | 14 failed / 36 passed, source663변경0. 기존 통과 및 실제 실패 원출력 보존 |
| `run_checks.py lead_green` +infra/app/manage세파일 | 97 passed, source663변경0 |
| `run_checks.py full_engine tests/auto_trade` | **8011 passed / 1 skipped**, 실패·오류0, 1017.266초 |
| `run_checks.py consumers` +기존6개소비자파일 | **347 passed**, 실패·오류·skip0, 64.922초 |

실제 argv·cwd·TEMP 경로·로그·JUnit·실행 전후663파일 해시·ZIP은 각 하위폴더에 있습니다. 최종 전체/소비자/관련97의 파일 내용은 모두 동일합니다. skip은 Windows symlink 권한 부족의 `test_process_lease_rejects_symlink_lock_path`입니다. 이전범위/표적/전체 건수를 합산하지 않습니다. 전체 source ZIP SHA `dc1c9ed48f71bd7442dc4d61c38da1be01e5abac23752e6875ef408eeb22598f`. [원 검증](full_engine/verification.json), [소비자 검증](consumers/verification.json).

중단된 Sartre가 보존한 literal 테스트를 lead가 검토·복구해 구현을 이어받았습니다. Mencius의 `review2_green.json`은 최종 ZIP의 독립 TEMP raw-row oracle 검증입니다. source/availability±경계·과거/미래current·8시간경계·thin/stale·재개방·변조된 주입window를 대조했고 원 S0를 해당 범위에서 종결했습니다. 소스663·이전 증거25개가 검수 전후 같습니다. 상세 범위는 `review2_*` 보고서에 있으며 전체 시스템 승인이 아닙니다.

로컬 DeepSeek는27.672초·4547토큰·정상stop으로 고정query/reader를 검수했습니다. mark/takerSQL 경계 오독·구체 반례 없는 filtering 주장 등은 코드와 대조해 기각, 잘못된 as_of를 가정한 일반우려는 uncertain으로 기록했습니다. 채택된 신규결함0건이며 모델 점수를 완료근거로 사용하지 않습니다. [원문·처분](indie_final/disposition.md).

동류 검색에서 OI/taker는 실제 source epoch를 반환하고 reader의 strict필터를 먼저 거칩니다. mark는 observed/availability 상한을 썼고 strategy requirements도 음수age를 거부합니다. inspected factor경로에서 funding과 같은 source 소실/미래 통계 사용은 추가로 확인되지 않았습니다. 프로젝트 모든 미래누설을 전수 부재 증명한 것은 아닙니다. 실제 cash FundingSettlementFact·임계·전략/주문경로·8h표본 cadence는 변경하지 않았습니다. 펀딩 표본 의미 자체는 S11 잔여입니다.

Confucius는 동결 S12 각329파일과 실제 입력을 대조하여604860개 시각·심볼 조합+정산경계210검사를 통과했습니다. 선언된 eventtime_assumed 아래 source<=virtualfetch<=physicalstoreavailability<=decision 경로가 유지되므로 이번 +0.5초 S0는 그 producer에서 배제됩니다. [도달성 증거·제한](s12_reachability_20260911.md). 실제 실행 DB·결과·dynamic deadline 전수 실행 증명은 아닙니다. 기존 A/B를 재시작하거나 main을 이식하지 않았습니다.

대표님 요청에 따라 **이번 보완 검증 후 세션을 종료**하며 새 개선 작업은 시작하지 않습니다. [다음 세션 인수인계](../../session_20260911_algorithm_continuation.md#09-11-세션-종료-인수인계). 운영 재시작·배포·commit/push·env/의존성/자격증명·주문/서명 변경은 없습니다. 적용 절차는 root-cause-trace, safe-probe, 기존 task_packet이며 로컬코드/보존원자료로 재현했습니다. 기존지식·사용자변경·이전실패를 보존했습니다.

[최종 봉인](final_verification.json) · [검증 문서 ZIP](verified_docs.zip) · [증거 파일별 해시](artifact_index_final.json). 실행 중인 S12 DB는 이 봉인에 포함하지 않습니다.
