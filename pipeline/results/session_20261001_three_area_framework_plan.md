# 2026-10-01 세 영역·전체 전략패키지 프레임워크 계획

대표님 지시: ② 전략패키지를 넣어 돌아가는 데스크/자동매매 환경을 최우선으로 완성하고, ① 동일 커널 연구/백테스트 환경을 완성하여 ③ 국면·시나리오·진입·진입 후 관리 전체 패키지를 계속 생성·교체한다. 이번 작업은 제품 명세/계획 갱신이며 신규 전략 구현·봇 기동·수익성 증명이 아니다.

## 근거·확인 범위

- 현재 코드·생산자→소비자 추적·실행한 감사·연구 결과 제한은 [10-01 감사](session_20261001_progress_code_audit.md)에 보존한다. 이번 계획 작업에서 전체 Rust 회귀·운영 데이터 재생을 새로 실행하지 않았다.
- 현재 RecipePackage 컴파일/검증과 런타임 recipe ID/version 로딩을 전체 패키지 실행으로 구분했다. 국면/시나리오/entry/manage 본문 소비·명시 활성 집합/핀·revision·resident runtime·full-state checkpoint·운영 desk 연결을 열린 작업으로 명시했다.
- 기존 70%는 v3.1 완료 체크포인트 7/10의 역사적 지표다. 확장한 전체 패키지 프레임워크의 완료율로 쓰지 않는다. 신규 I39~I46/R10~R12 구현 완료를 기록하지 않았다.

## 변경 파일과 결과

| 파일 | 변경 |
|---|---|
| `STRATEGY.md` | §0-3 7칸 개정 이력을 먼저 기록하고 대표님 지시를 D-39/D-40 및 세 영역 목표로 반영. D-4/D-20/D-33·EVID 순서 정합. 경제성/holdout 수치 유지 |
| `ARCHITECTURE.md` | §2-1 전체 패키지 schema/compiled IR·소비자·registry generation·immutable pin·명령/관측 경계. 목표 계약이며 미구현으로 표기 |
| `PLAN.md` | I39~I46 플랫폼 작업·R10~R12 연구 환경/패키지 생성 작업 추가. I33/R05/R07-a/I33-p/I36 연구 트랙 분리. I33/R07-a 실제 부분 결과를 진행 상태로 보정 |
| `plan/scenario_first_v3.md` | 각 작업의 부족점·범위·선행·산출·구체 인수 check. 새로운 DAG, 데스크/상주/회계/복구/저장 연결. 활성 90 check 27개·100 check 16개로 개정하고 구 연구 check는 역사 ID 보존 |
| `aibrain/state/STATUS.md` | 현재 방향·다음 작업·70% 해석·마지막 Arm A 실측의 시각/범위·새 Rust authority 미확인 명시 |
| `docs/cryptoplan*.html` 5개 | 기존 생성기로 목표/계획 표시 갱신. 새 데스크 구현이 아닌 정본 문서 화면 |

## 실행한 검증

- `python/.venv/Scripts/python.exe -B scripts/viz/build_cryptoplan.py --check`: exit 0, `parse_failures=0 evidence_missing=0 state_mismatch=0`.
- 같은 생성기 정상 실행: 5장 갱신, 위 3개 검사 0. 플랫폼 표시는 기존 70%로 유지.
- `git diff --check`: 추가한 PLAN 행의 trailing whitespace 1건을 수정한 뒤 최종 exit 0. Git의 LF→CRLF 안내는 남았으나 whitespace 오류 없음.
- 코드 수정·Rust/Python 매매 테스트·설치·기동/중지·kill-clear/full-exit·FINAL 개봉·commit/push 없음. 기존 미커밋 코드/자료를 보존했다.

## 남은 일·제한

1. 다음 구현은 I39 신원/PIT/기술 측정부터. I40~I46 및 I34-b/I35/I37은 계획이며 신규 완료가 아니다.
2. 엔진 의미 버전 충돌·과거 summary 재사용·분석 TTL/join·정산/mark/청산 모형 제한은 구 결과 해석에 계속 적용한다. 경제성 입증/정식 M1 FAIL을 새로 선언하지 않는다.
3. 공유 target 12.9GB(이전 감사 실측)는 Z11 8GB 초과. fresh build 전에 현황/소유/정리 권한을 확인한다. 이번 문서 작업에서 캐시나 데이터 삭제 없음.
4. 생성 결과 `cryptoplan-bigpicture.html` 147,790자: 장별 120,000자 상한 초과 27,790자. 생성기가 기존 OWN-B 분량/폐기 문서 이관 항목으로 보고한 경고이며 내용을 자동 삭제하지 않았다. 생성기 계약 검사는 통과했으나 브라우저 시각 검수는 하지 않았다.
5. 새 성능/일정/경제성 수치를 임의로 정하지 않았다. 상세 일정은 IR/복구 범위와 실제 작업/처리율을 확인한 뒤 산정한다. 기존 안전·성능 예산·soak·holdout 합격선 유지.

작업 재료 정리: 새 scratch/worktree/다운로드/빌드 폴더 생성 0, 삭제/확보 용량 0B. 계획 및 생성 문서와 이 세션 결과만 저장했다. 지침 파일은 수정하지 않았다.
