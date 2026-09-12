# 다음 GOAL 자료와 계획 검증 증거

사용자 요청: DOCX·참조 이미지의 데이터/시나리오/익스포저/캠페인/5화면 요구를 다음 세션에서 실행할 수 있게 계획 저장.
**실행 권위는 이 디렉터리가 아니라 [중앙 PLAN](../../../01_flow_V3/PLAN.md#desk-exposure-goal)과 소유 layer plan이다.**

| 파일 | 역할 |
|---|---|
| `source.docx` | 사용자 원문 무변경 복사 |
| `reference.png` | 사용자 화면 참조 무변경 복사 |
| `inputs.json` | 원본 경로·SHA256·385문단·33표·미디어0·준비 시각 |
| `source_extract.md`, `source_paragraphs.json` | 문서 순서의 텍스트·P001~P385 참조 |
| `planning_before.zip` | 변경 전 PHASE/01_flow_V3 문서 보존 |
| `code_before.json`, `git_status_before.txt` | 기존 dirty worktree와 코드/테스트812파일 baseline |
| `provider_research_raw.json`, `provider_research_followup.json` | 공식 API 탐색/본문 결과; 검색 가설과 본문 확인을 구분 |
| `agent_code_mapping.json` | Newton 데이터 mapping·Boole 구조/위험 검토; read-only, 운영 검증 아님 |
| `requirements.json` | 원문 전체→DX/소유 계획의 추적표 |
| `task_packet.md` | 수정 전 Phase 문맥·문서 영향 범위 |
| `prepare_evidence.py` | 최초 source/hash/baseline 보존; 재실행 시 overwrite 거부 |
| `verify_plan.py`, `verification.json` | 링크/anchor/coverage/원본·코드 불변/변경 범위 검증 |
| `plan_review.json` | 후속 두 렌즈 REFUTE 결과·lead 처분 |
| `planning_final.zip` | 검증한 최종 PHASE/01_flow_V3 변경 문서16개 사본 |
| `diff_check.txt` | 계획 문서 git diff --check의 종료 코드와 출력 |
| `artifact_index.json` | 최종 bundle SHA256 목록(자기 파일 제외) |

이번 작업에서 앱/엔진·운영 DB·키·설정·봇/Desk 프로세스를 변경하지 않는다. DOCX는 읽기용이며 편집본을 납품하지 않는다.
공식 문서상 API 존재/요금제와 실제 계정의 접근 권한은 별개다. 라이브 공급자 응답·구독 보유·현재 봇 상태는 미확인이다.
새 구현의 pytest/브라우저 검증은 다음 세션 계획으로 저장했고 이번 결과로 통과했다고 쓰지 않는다.
