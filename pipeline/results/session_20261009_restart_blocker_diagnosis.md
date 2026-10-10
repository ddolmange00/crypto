# 정지 후 재개 실패 읽기 전용 진단

목표: 대표님이 인용한 이전 세션의 설명을 코드와 기존 실행 기록에 대조한다. 수정·재기동 요청으로 확대하지 않는다.

확인한 사실:
- `pipeline/scratch/20261008_framework_repair/restore_retention_resume_result.json`은 2026-10-09 00:24:53 KST 기록이며, phase FAILED / confirmed_phase Market / checkpoint_writes 0이다. runtime_error는 `recorder suffix reconciliation: ... kernel state sections: checkpoint limit: file bytes`다. 이번에 새로 재현한 결과가 아니다.
- 직전 저장 census의 Z5 사용량은 3,211,436,474 B, 상한은 3,221,225,472 B다. 잔여는 9,788,998 B다. 같은 census에서 볼륨 여유는 215,879,905,280 B였다. 볼륨 고갈과 프로젝트 저장 구역 상한을 구별해야 한다.
- `resident/checkpoint_budget.rs::bound_publication`은 체크포인트 파일 상한을 설정값과 저장 구역 잔여 중 작은 값으로 제한한다. 마지막 오류와 구역 잔여의 관계는 코드상 설명 가능하지만, 실패 순간의 실제 적용 limit 및 생성 중 바이트 수를 이번에 계측하지 않았다.
- `checkpoint/recovery/market/phase.rs::prepare_decision_handoff`는 trade recovery readiness와 held marks를 기다린 뒤 Decision으로 이동한다. `advance_phase`/`advance_observed`는 이 이동 전에는 decision 실행을 하지 않는다. 전체 회복 대기와 판단 실행의 결합을 확인했다. 저장소 전체에 별도의 보호 경로가 없다는 부재 주장은 하지 않는다.
- 이번 `ctl.ps1 bot status`는 V3 봇 미가동을 보고했다. 표시된 열린 포지션 0과 kill 정보는 Arm A 자료이고 native v3 durable authority는 미확인이라고 출력했으므로 V3 포지션/권한 확인 결과로 사용하지 않는다.

판단: 기존 포지션의 보호 재개에는 원장 대사와 심볼·방향·수량·진입가·보호 가격·미완료 효과·신선한 가격이 필요하다. 분석 준비와 별개로 이 보호가 가능한 경계를 먼저 검증해야 한다. 신규 진입이나 전략 관리 전체가 가격 정보만으로 정상이라는 뜻은 아니다. 이전 답변의 사과와 설계 제안은 수정/운영 인수 증거가 아니다.

실행: 파일 및 코드 조회, git status, Get-PSDrive, ctl bot status. 테스트·빌드·운영 replay·시작/정지·kill 변경·데이터 변경·commit/push는 실행하지 않았다.

변경 파일: 이 진단 보고서 1개. 임시물 생성/삭제 0건, 확보 용량 0 B. 기존 변경과 다른 작업자의 산출물은 보존했다.
