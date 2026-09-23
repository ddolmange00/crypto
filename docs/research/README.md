---
type: research
status: archive-index
owner_id: product-lead
updated: 2026-09-23
---

# docs/research — 조사·설계 원문 색인

> 규격 = `~/aibrain/main/instructions/PROJECT_LAYOUT.md` §1·§4. 여기 있는 것은 **계획이 아니라 근거**다.
> 열린 작업은 [`../../PLAN.md`](../../PLAN.md), 완료 요약은 [`../../CHANGELOG.md`](../../CHANGELOG.md), 세대 판정은 `PLAN.md` §9 에 있다.

## 2026-09-23 · 시나리오 우선 v3 설계 근거 (`2026-09-23-scenario-first-v3/`)

| 파일 | 내용 | 반영 |
|---|---|---|
| `README.md` | 색인·조사 방법(읽기 전용 조사팀 5, opus) | — |
| `01_conflict_matrix_and_answers.md` | 기존 설계 vs 대표님 구상 충돌 18건 · GPT `CLAUDE_READ_SCENARIO_FIRST.md` 질문 12개 답 · 누락 계약 · 복잡도 감사 | `STRATEGY.md` D-13~D-21 · `ARCHITECTURE.md` §1 |
| `02_trade_postmortem_BTC_20260918.md` | BTC 롱 +14.09R 원장 복기(관리 워커 34h 정지·저항 밑 역추세 진입·사후 대안 가정 계산) | §1 진단 · MGMT-06 승격 · T35·T39 · I20·I33 |
| `03_legacy_code_map.md` | 현행 Python V3 부품표(재사용/수정/폐기)·19무기 × 4시나리오·D1/W1/MO1 확장 장애물 11·손절/관리 자(尺) 실측 | §14·§15 · I20~I25 |
| `04_stockbot_transfer.md` | 스톡봇 설계 이식표(가져올 10·안 가져올 5·스키마) | OBS-05 · MGMT-03 · RISK-00 |
| `05_weekend_gpt_artifacts.md` | 주말 GPT 산출물 실체(관문형·fast_ab parity·LAB 측정 원문) | D-13 · D-20 · EVID-00 |

## 2026-09-16 · 정답지 v2 외부 조사 (`2026-09-16-target-v2-research/`)

| 파일 | 내용 | 반영 |
|---|---|---|
| `research_academic.md` | 학술 77건(셋업·사이징·스톱·레짐·집행·검증·이벤트·LLM), 산식 34 | `STRATEGY.md` §23-1 |
| `research_crypto_practice.md` | 실전 규칙 204행·사건 문법 12개념·Binance 규격 61행 | §5 번역표·§6 MGMT-07·§18-2·§21-3·§23-5 |
| `research_us_llm.md` | 미 거시·LLM 계약(채택) + 미장 주식(범위 밖) | §18-2·§19·§21-2·§23-3 |

## 2026-09-16 · 목표 정본 원본 (`2026-09-16-target-v1/`)

| 파일 | 내용 | 저장소 반영 |
|---|---|---|
| `TARGET_STATE.md` | 목표 계약·플레이북 5종·관리·리스크·반례 28·출처 10 (설계 제안 v1.0) | 루트 `STRATEGY.md` §1~§13 채택 |
| `PLAN.md` · `plan_queue.json` | 28 작업(D01–07·I01–17·R01–04) 상세 | 루트 `PLAN.md` §2 |
| `MIGRATION.md` · `legacy_mapping.json` | 옛 미완료 30 ID → 새 ID · 전략 19 처분 · 목표 194 노드 | `STRATEGY.md` §15 |
| `archive/` | 완료 42건 · 입력 원본 `cryptoplan_20260915.html` | 역사 |
| `validate_bundle.py` | 건수·ID·의존성·이관 완전성 검사 (`python validate_bundle.py` → PASS) | 검증 명령 |
| `crypto_target_v1.zip` | 대표님 제공 원본 | 보존 |

## 이관하지 않은 이유 (2026-09-15 판정 · 참조 수 실측)

폐기 판정된 설계 6문서(약 420KB)는 **이번에 옮기지 않고 제자리에 두었다.**

**실측(2026-09-15, `.claude/worktrees`·`.git` 제외)**:

| 문서 | 권위 문서 8개 중 참조 | 비고 |
|---|---:|---|
| `DESIGN_PROFIT_BREAKTHROUGH.md` | **3** | `PHASE.md`:144 · `PLAN.md`:479(캠페인 게이트 SSOT) · `CHECKLIST.md`:85 |
| `DESIGN_FLESH_AND_SKIN.md` | **2** | `PLAN.md`:233 · `CHECKLIST.md`:141 |
| `SYSTEM_AUDIT.md` | **1** | 저장소 전체로는 **43개 파일**이 참조 |
| `REPLAY_LAB_DESIGN.md` | **1** | `CHECKLIST.md`:116 |
| `CODEX_SYSTEM_DESIGN.md` | 0 | 저장소 전체로는 **22개 파일**이 참조 |
| `DESIGN_GROUND_UP.md` | 0 | — |

저장소 전체로는 **md 파일 38개**가 이 6문서 중 하나 이상을 참조한다.

**판정**: 6문서는 하나의 세대 묶음이고, 그중 4개가 **아직 살아 있는 실행 큐**(`PHASE.md`·`01_flow_V3/PLAN.md`·`CHECKLIST.md`)에서 직접 참조된다. 일부만 옮기면 세대가 쪼개지고 링크가 반쪽으로 깨진다(`CLAUDE.md` "구조·횡단 변경은 전 대상 일괄 — 반쪽짜리 금지"). **전량 이관 + 38파일 참조 전수 갱신을 대표님 승인 후 한 번에 한다** → `PLAN.md` OWN-2.

**삭제한 파일은 없다.** 아래 표가 이관 시 그대로 쓸 매핑이다.

## 이관 대상 매핑 (승인 시 실행)

| 현재 경로 | 크기 | 판정 | 이관 후보 폴더 | 이 문서만 가진 것 |
|---|---:|---|---|---|
| `01_flow_V3/CODEX_SYSTEM_DESIGN.md` | 127,866 | 폐기 — 자기 선언 `discussion_draft` · `non-SSOT … until owner adoption` | `2026-07-29-codex-system-design/` | Codex 독립 설계의 비교 근거 |
| `01_flow_V3/SYSTEM_AUDIT.md` | 123,343 | 폐기(근거 보존) | `2026-07-29-system-audit/` | 07-29 감사 원장 5분류. "정의만 됨" 목록은 지금도 회귀 방지 참조 |
| `01_flow_V3/DESIGN_PROFIT_BREAKTHROUGH.md` | 83,669 | 부분유효 — G0~G5 는 `PHASE.md` §5 에 편입 | `2026-07-26-profit-breakthrough/` | ⚠️ **§0.3 "일 +10%" 목표가 M 사다리와 충돌** → 이관 시 폐기 헤더 필수 (`PLAN.md` DOC-3) |
| `01_flow_V3/DESIGN_GROUND_UP.md` | 31,586 | 폐기 — 자기 선언 "구현 중단 상태" | `2026-07-29-ground-up/` | V2 병의 file:line 원인 기록 |
| `01_flow_V3/REPLAY_LAB_DESIGN.md` | 28,434 | 폐기 — `authority: non-SSOT until owner adoption` | `2026-09-08-replay-lab/` | S04~S06 구현의 설계 원료 |
| `01_flow_V3/DESIGN_FLESH_AND_SKIN.md` | 26,809 | 폐기(완료됨, F-1~F-8 전부 `[x]`) | `2026-08-16-flesh-and-skin/` | F축 감사 5축 findings 원문 |
| `건의사항.md` (루트) | 28,793 | 폐기 — 본문 :5 가 "아래 `대기 중`은 7월 당시의 역사 원문이며 현재 실행 큐가 아니다"라고 자인 | `2026-07-승인채널/` | 대표님 승인 채널 원문 |
| `HANDOFF-cr4-audit-freeze.md` (루트) | 3,360 | 폐기(자기 선언 완료 2026-09-02) | `2026-09-02-cr4-audit-freeze/` | CR-4 검수 인계 |
| `docs/HANDOFF_CODEX.md` | 8,800 | 폐기(08-18 인계, 이후 2세대 경과) | `2026-08-18-codex-handoff/` | Claude→Codex 인계 계약 |
| `docs/LEAD.md` | 20,349 | 폐기(2026-08-08 이후 미갱신) | `2026-08-08-lead-doctrine/` | 구 lead 운영 규약 |
| `flow_V2/` 전량 | ≈132KB+ | 폐기 — `PHASE.md`:63 "역사 설계 문서다 … V3 목표·진행 권위가 아니다" | 제자리 유지 권고 | anti-idea 원장의 근거 |

## 제자리 유지 (권위 문서 — 옮기면 안 됨)

| 경로 | 판정 |
|---|---|
| `01_flow_V3/DESIGN_V2_REBUILD.md` | **현행** — 목표 정의(M0~M4)와 설계 근거 |
| `01_flow_V3/DESIGN_DESK_V2.md` | **현행(부분)** — S16 화면 계약. §23 은 미배포 |
| `pipeline/results/session_*` | 완료 증거 원장. `PLAN.md`·`CHANGELOG.md` 가 링크로 참조한다 |
| `pipeline/results/session_20260914_entry_structure_pipeline.md` | **미채택 설계안**(git 미추적). 채택 전이면 여기가 정위치 — 이관 후보 |
