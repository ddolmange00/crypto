# REPO 정리·최적화 계획 (Consolidation Plan)

> 작성: 2026-06-27 · 트리거: 대표님 "폴더·파일 정리 안 됨, 비슷한 기능 분산, 문서 증식". Stage 1(뼈대+살) 완료 후 구조 최적화.
> 상태: **계획(설계) — 단계별 대표님 승인 후 실행.** 실행 전 이 문서 = SSOT.
> 안전: 봇 런타임(engine/bot.py)은 정리 대상에 비의존(검증됨). 코드 가드 4종 불변.

---

## 1. 진단 (측정 기반, 2026-06-27)

- **전체 .md = 3,540 / 최근 7일 수정 2,742** — 비정상 증식.
- **근본원인 A (74% 비대):** `.claude/worktrees/` 방치 git worktree **3개 = 70MB, ~2,640 .md**(프로젝트 전체 복사본 ×3). 에이전트 격리 worktree 자동정리 실패 잔해.
- **근본원인 B (구조):** "새 문서 어디로?" 규칙 부재 → **4~5개 평행 체계가 각자 누적**:

| 체계 | 규모 | 현 위상 |
|---|---|---|
| `aibrain/state·knowledge` (ideas **306**, backlog 32, JOURNAL) | ~390 md | **휴면**(자율 OODA 시대, 06-19 이후 멈춤) — superseded |
| `aibrain/engine` (POLICY/APPROVAL/CHECKS/EVOLUTION) | 소수 | **유효**(범용 도리, 10곳 active 참조) — 유지 |
| `pipeline/improvements` (PHASE_STATUS + 설계 35 + ideas 29) | — | **현 active 설계 권위** |
| `pipeline/results` | **219** | 세션결과 누적, 가지치기 0 |
| `flow/<layer>/<pkg>.md` | 49 | **현 슬라이스 작업 SSOT** |
| `docs/` 19 · `pets/` 38 · `ops/` 3 | — | 분산 / pets=무관 실험 |
| memory (`~/.claude/.../memory`) | — | 영속 사실 |

- **겹침:** 아이디어(aibrain/knowledge/ideas 306 ↔ pipeline/improvements/ideas 29) · 백로그(aibrain/state/backlog ↔ PHASE_STATUS/REGISTRY) · 세션증거(aibrain/state/JOURNAL ↔ pipeline/results) · 설계(pipeline/improvements ↔ flow ↔ docs).
- **aibrain 미사용 이유:** 2026-06-20 skeleton-first(`/goal`) 전환으로 워크플로가 flow/+PHASE_STATUS+memory 로 이동 → aibrain/state 는 은퇴 안 된 채 버려진 평행 레이어. CLAUDE.md 부트스트랩("aibrain 먼저 읽어라 = 현 운영시스템")이 **현실과 괴리**(거짓).

---

## 2. 목표 구조 — 관심사별 SSOT 1개씩

| 관심사 | 단일 SSOT (확정) | 비고 |
|---|---|---|
| 활성 Phase/설계 권위 | `pipeline/improvements/PHASE_STATUS.md` + 설계 docs | 이미 권위 |
| 슬라이스 작업(조사·계획·구현) | `flow/<layer>/<pkg>.md` | 새 파일 남발 금지(날짜 누적) |
| 세션 증거 | `pipeline/results/` | + 가지치기 정책(Phase 2) |
| 범용 작업도리/가드 | `AGENTS.md` + `aibrain/engine/POLICY·APPROVAL` | engine 유지 |
| 영속 사실(메모리) | `~/.claude/.../memory/` | 유지 |
| 교차프로젝트 지식창고 | `~/aibrain/library/`(흡수원장) | 방금 구축 |
| 동결 이력 | `pipeline/improvements/REGISTRY.md` + git | append-only |

> 한 줄 규칙: **설계=improvements · 슬라이스=flow · 증거=results · 도리=AGENTS+engine · 사실=memory · 지식=~/aibrain/library.** 그 외 신규 doc은 이 중 하나에 귀속 못 하면 만들지 않는다.

---

## 3. Phase 0 — 방치 worktree 제거 (안전·즉시)

- 대상: `.claude/worktrees/{confident-margulis-771718, pedantic-cannon-e17581, sad-visvesvaraya-e343d4}` (70MB, ~2,640 .md).
- 절차: ① **활성 세션 확인**(uncommitted 카운트뿐 아니라 최근 mtime·lock — 활성이면 삭제 금지, 대표님 확인) → ② `git diff > <백업>.patch` 백업 → ③ `git worktree remove <path>`(브랜치 보존) → ④ `git worktree prune`.
- ⚠️ **2026-06-27 사고 교훈([[feedback_worktree_removal_kills_live_sessions]]):** Phase 0 1차 실행 시 `git status` 카운트만 보고 삭제 → confident-margulis worktree 의 **라이브 세션(IMP-372 v2.1)을 중단**시킴(hook-in-worktree 순환 차단). 백업패치로 **무손실 복구**(worktree add + git apply)했으나, **활성 세션 확인 없는 worktree 삭제 금지.** 복구된 2 worktree 는 그 세션이 commit/종료한 *후에만* 재정리.
- 위험: 활성 세션 미확인 시 **중간**(작업 중단). 백업+브랜치로 가역.

---

## 4. Phase 1 — aibrain/state·knowledge 은퇴 + 참조 갱신

> **삭제 아님 = 외부 아카이브 이동**(git 이력 보존 + tar 백업). engine 은 유지.

- **4-1. 외부 백업:** `aibrain/{state,knowledge,_maps,_inbox,research,CHARTER.md,MISSION.md}` → `~/CRYPTO_aibrain_state_archive_<날짜>.tar.gz` 후 워킹트리에서 제거(git rm). **engine/·AUTHORITY/PROFILE/CHECKS 유지**(도리 참조 살아있음).
- **4-2. 브레인 툴링 스크립트 처리:** `scripts/{aibrain_dashboard.py, daily_briefing.py, aibrain_validate_state.py}` = aibrain/state 소비 → 휴면. 옵션: (a) `scripts/dormant/` 이동 (b) 삭제(git 복구). **봇 무관**(런타임 비의존 검증됨).
- **4-3. 참조 갱신(23곳):** CLAUDE.md 부트스트랩(L7~13)을 **"aibrain = 휴면 아카이브, 현 운영 = PHASE_STATUS+flow+memory"** 로 재작성. `aibrain/engine/POLICY·APPROVAL·CHECKS` 참조(L11,25,43)는 **유지**(engine 살림). AGENTS.md 14곳 동일 원칙으로 정정.
- **결정 필요(대표님):** ① aibrain/knowledge/ideas 306개 중 살릴 것? (대부분 superseded 추정 — 표본검토 후 가치분만 ~/aibrain/library 또는 memory 로 승격) ② CHARTER/MISSION 내용은 PHASE_STATUS 북극성으로 대체됨 — 폐기 OK?

---

## 5. Phase 2 — 증식 방지 (정책)

- **5-1. 가지치기 정책:** `pipeline/results/`(219) = 세션결과는 **최근 N(예 30) 유지 + 나머지 `results/_archive/<연-월>/` 이동**(또는 git만 남기고 제거). ideas 덤프 동일.
- **5-2. "새 문서 어디로" 1쪽:** §2 SSOT 표를 `pipeline/improvements/DOC_PLACEMENT.md`(또는 AGENTS 섹션)로 못박아 매 세션 참조. 귀속 불가 doc = 생성 금지.
- **5-3. pets/ 분리(대표님 판단):** `pets/{limit-sentry, noir-assistant-run, soft-secretary*}` = crypto 봇 무관 별도 실험 → 별도 repo/폴더로 이전 권장(이 repo 밖). **대표님 확인 필요**(임의 이동 안 함).
- **5-4. docs/ 정리:** `docs/{architecture,strategy,reviews,research}` 가 pipeline/improvements 와 겹침 → 활성=improvements 로, 정적 레퍼런스(REFERENCES_100 등)만 docs 유지.

---

## 6. 실행 순서·승인 게이트

1. **Phase 0**(worktree) — 저위험, 대표님 "go"면 즉시.
2. **Phase 1**(은퇴+참조) — 중위험(문서/도리 23곳). 4-2/4-3 묶어 1배치, 실행 후 `pytest -q` + import 확인 + 부트스트랩 정합 검증.
3. **Phase 2**(정책+pets/docs) — pets/ 이전은 대표님 명시 승인 필수.

> 각 Phase 후 검수: 봇 import OK · `python3 main.py --health` · 깨진 참조 grep 0. Phase 1 은 가역(tar+git)이나, 참조 갱신은 신중히.

---

## 7. 기대 효과

- .md 3,540 → **~700 (80%↓, worktree+aibrain/state 은퇴)**.
- 운영 체계 5개 → **1 관심사 1 SSOT** (혼동 제거).
- 다음 세션 부트스트랩이 **현실과 일치**(aibrain 괴리 해소).
- 신규 doc 증식 차단(DOC_PLACEMENT 규칙).
