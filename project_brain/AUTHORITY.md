# AUTHORITY — CRYPTO_PROJECT 권위 파일 bridge

> aibrain은 기존 권위/독트린을 복제하지 않는다. 여기서 가리킬 뿐.
> 충돌 시 아래 권위 파일이 SSOT. 권위 파일 교체는 APPROVAL 대상.

## Active 권위 파일
| 영역 | 권위 파일 | 비고 |
|---|---|---|
| 현재 Phase/커서 | pipeline/board/PHASE_STATUS.md | active Phase 유일 권위(SSOT). **3뷰(2026-06-14): phase/PROGRESS(한눈에)·DONE(완료)·DETAIL(디테일)는 가리키는 인덱스 — SSOT 아님** |
| 외부시스템 운영 | ops/README.md | 대시보드·텔레그램 등 관리문서(코드는 engine/ 유지·인덱싱) |
| 활성화 상태 | ~~aibrain ACTIVATION 파일~~ (2026-06-27 은퇴 — 휴면 아카이브) | observe→enforce 추적은 pipeline/board/PHASE_STATUS.md 보드로 흡수. 체커 `scripts/activation_readiness.py` (스크립트 부재 — 확인 필요) |
| **backlog SSOT** | **backlog 이력 = pipeline/board/REGISTRY.md(동결) · active backlog = pipeline/board/PHASE_STATUS.md 보드** ⭐ | 2026-06-27 project_brain 은퇴 반영 |
| backlog 히스토리 | pipeline/board/REGISTRY.md | **동결(read-only archive)**. 신규 추가 금지 |
| 세션 결과 | pipeline/results/session_* | append-only |
| 도메인 독트린 | CLAUDE.md (reference) + .claude/rules/review_stack.md | POLICY와 충돌 시 명시 |
| 파일 분류 | pipeline/board/PROJECT_FILE_INDEX.md | |

## backlog SSOT 결정 (2026-06-06 → 2026-06-27 갱신)
- (historical) 2026-06-06: aibrain backlog 이주 결정 — **2026-06-27 project_brain 은퇴로 superseded**
  (과거 뇌 state·backlog 는 외부 tar 아카이브로 은퇴, CLAUDE.md Session Bootstrap 참조).
- **현행:** backlog 이력 = `pipeline/board/REGISTRY.md`(동결 아카이브 — 783줄·~388마커, 신규 추가 금지) ·
  active backlog = `pipeline/board/PHASE_STATUS.md` 보드.
- 이중 SSOT 금지: 신규 backlog 는 PHASE_STATUS 보드에만 생성.

## CLAUDE.md 관계
- aibrain POLICY.md = CLAUDE.md 0-A~0-F의 일반화. 중복 doctrine 신규 생성 X.
- CLAUDE.md는 도메인 규칙(§1~§9: 실거래차단·심볼·킬스위치·블로그·아키텍처)을 계속 보관.
- 가드레일 충돌 시: 도메인 특정 규칙은 CLAUDE.md/CHARTER, 범용 작업원칙은 engine/POLICY 참조.
- 독립 검수 스택 = .claude/rules/review_stack.md (PROFILE secondary_review와 정합; 구 Codex 위임은 2026-07-02 제거).
