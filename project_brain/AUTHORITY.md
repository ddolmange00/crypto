# AUTHORITY — CRYPTO_PROJECT 권위 파일 bridge

> aibrain은 기존 권위/독트린을 복제하지 않는다. 여기서 가리킬 뿐.
> 충돌 시 아래 권위 파일이 SSOT. 권위 파일 교체는 APPROVAL 대상.

## Active 권위 파일
| 영역 | 권위 파일 | 비고 |
|---|---|---|
| 현재 Phase/커서 | pipeline/improvements/PHASE_STATUS.md | active Phase 유일 권위(SSOT). **3뷰(2026-06-14): phase/PROGRESS(한눈에)·DONE(완료)·DETAIL(디테일)는 가리키는 인덱스 — SSOT 아님** |
| 외부시스템 운영 | ops/README.md | 대시보드·텔레그램 등 관리문서(코드는 engine/ 유지·인덱싱) |
| **활성화 상태** | **aibrain/state/ACTIVATION.md** ⭐ | observe→enforce 순차 추적(AB-0026~0031). 체커 `scripts/activation_readiness.py` |
| **backlog SSOT** | **aibrain/state/backlog/** ⭐ | 2026-06-06 cutover. 신규 SSOT |
| backlog 히스토리 | pipeline/improvements/REGISTRY.md | **동결(read-only archive)**. 신규 추가 금지 |
| 세션 결과 | pipeline/results/session_* | append-only |
| 도메인 독트린 | CLAUDE.md (reference) + .claude/rules/codex_delegation.md | POLICY와 충돌 시 명시 |
| 파일 분류 | pipeline/improvements/PROJECT_FILE_INDEX.md | |

## backlog SSOT 결정 (2026-06-06)
- 선택: **(b) aibrain/state/backlog/로 이주.**
- 이주 방식: REGISTRY(783줄·~388마커)는 **히스토리 아카이브로 동결**. 활성/대기(~122) item만
  정식 AB-#### 으로 이주. 전체 이주는 추적 backlog item(AB-0001)으로 Phase 1에서 검증과 함께.
- 이중 SSOT 금지: cutover 이후 신규 backlog는 aibrain/state/backlog/ 에만 생성.

## CLAUDE.md 관계
- aibrain POLICY.md = CLAUDE.md 0-A~0-F의 일반화. 중복 doctrine 신규 생성 X.
- CLAUDE.md는 도메인 규칙(§1~§9: 실거래차단·심볼·킬스위치·블로그·아키텍처)을 계속 보관.
- 가드레일 충돌 시: 도메인 특정 규칙은 CLAUDE.md/CHARTER, 범용 작업원칙은 engine/POLICY 참조.
- Codex/GPT 위임 = .claude/rules/codex_delegation.md (PROFILE secondary_review와 정합).
