---
type: session_result
date: 2026-07-19
slice: 문서 스택 개편 무결 점검·보완 (대표님 지시)
component: docs, .claude, pipeline/board
tags: [crypto, docs, governance, phase, checklist, drift-audit]
---

# 지침·phase·설계·flow 문서 개편 점검 — 보완 적용 결과

## [점검 범위·방법]
대표님 개편(미커밋, 117파일 +677/−6,133 — phase 보드 3종·PHASE_STATUS·게이트 체크리스트 삭제, PHASE.md/CHECKLIST.md 신설, 지침·DOC_PLACEMENT·flow_V2·whitepaper 정비)을 doc-curator(read-only 전수 grep/Read) + lead 직접 대조로 검수.

## [판정 — 개편 본체는 무결]
- `PHASE.md → CHECKLIST.md → PLAN.md → layer plan` 권위 사슬 일관 · PLAN §2 슬라이스 표 보존·현재 포인터(42i-d)가 실제와 정확 일치 · 내부 링크 전수 실재 · flow_V2 강등 표기 일관 · whitepaper는 의도된 고정 스냅샷(모순 아님) · REGISTRY/TOOLING_LEDGER 잔존 참조 0 · DOC_PLACEMENT 실트리 부합.

## [보완 적용 (lead 일괄 — working tree)]
1. **S1 wrapper 누락**: `.claude/agents/*.md` 10파일 + `.claude/commands/goal.md`가 삭제된 `pipeline/board/phase/PROGRESS.md`를 권위로 잔존 지목(11회, `pipeline/board/pipeline/board/` 경로중복 버그 포함) → 전부 `PHASE.md`/`01_flow_V3/PLAN.md`로 교정.
2. **S1 재발 방지 게이트**: `scripts/diagnostics/prompt_drift_audit.py` DEFAULT_PATTERNS에 `.claude/agents/*.md`·`.claude/commands/*.md` 추가 — 정확히 이 회귀를 잡도록 설계된 룰(stale_phase_authority·duplicated_board_path)이 스캔 범위 밖이라 테스트가 PASS 위장하던 결함 봉합. 확장 즉시 추가 2건 자동 적발(agents/README stale CLAUDE 인용·deep-review.md "주인님" 잔존) → 정정. **최종 `prompt drift audit: PASS` + pytest GREEN.**
3. **S1 지침 모순**: AGENTS.md V3 팀 편성 표가 Codex를 구현 주력으로 유지 → 역할배분 v2(대표님 2026-07-18: 구현=opus xhigh·독립검수=grok 기본·codex 중단)로 갱신, 팀 불변 규칙 1도 동기화.
4. **S2**: PROJECT_FILE_INDEX에 `CHECKLIST.md` 권위 행 추가 + 2026-05-25 audit 잔재 섹션 제거(git 이력 보존) · Home.md의 CLAUDE 항목에 historical 표기 · review_stack.md §1에 Grok=모델-독립 기본 채널 등재(deepseek=보조 강등, v2 정합) · WORK_news_trading_integration.md 잔존 문구 정정.

## [검증 결과]
`python3 scripts/diagnostics/prompt_drift_audit.py` → **PASS**(확장 스코프) · `pytest tests/test_prompt_drift_audit.py` → PASS · `.claude/agents|commands` 내 `phase/PROGRESS` 잔존 **0건**(구 worktree 사본 제외 — 활성확인 전 무접촉 도리).

## [남은 위험 요소 — 대표님 판단 대기 2건]
1. **🔒 라이브 cron 승인 대기**: `~/.claude/scheduled-tasks/crypto-daily-retro/SKILL.md`(매일 KST 10:32 텔레그램 실발송)가 **존재하지 않는 경로**(`pipeline/improvements/PHASE_STATUS.md`)와 은퇴된 `project_brain` state를 읽도록 지시 — 개편 전부터 깨져 있던 것으로 추정. 외부 발행 채널이라 임의 수정 대신 승인 요청: 읽기 소스를 `PHASE.md`+`01_flow_V3/CHECKLIST.md`+최신 `pipeline/results/session_*`로 교체 제안(승인 시 즉시 적용).
2. **개편 커밋 패키징**: 개편 117파일 + 본 보완이 전부 미커밋 working tree — 커밋 시점·단위는 대표님 개편 세션 소관으로 판단해 lead가 임의 커밋하지 않음(지시 주시면 일괄 커밋).
- 참고: 구 메모리 10건이 은퇴 보드를 인용하나 "작성 시점 사실" 기록 + 메모리 도리(사용 전 검증)로 커버 — 일괄 수정은 과잉이라 생략.
