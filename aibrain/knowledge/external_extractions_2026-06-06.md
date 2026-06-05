---
type: reference
title: 외부 자료 추출·적용 분석 (supergoal/Hermes/CLAUDE.md 기사)
updated: 2026-06-06
source: 주인님 투척 자료 4건
---

# 외부 자료 추출·적용 (2026-06-06)

> 원칙: 자료들 자신이 "짧은 계약·과도자동화 금지"를 경고 → **선별 적용**(다 박으면 그 함정).
> 대부분 우리가 독립 구축. 진짜 새로운 것만 엔진(전 프로젝트 공통)에 적용.

## ✅ 적용 (엔진 — 전 프로젝트 이득)
| 추출 | 출처 | 적용처 |
|---|---|---|
| Pre-flight 베이스라인 체크(시작 전 테스트 green 확인) | supergoal #7 | LOOP boot — AB-0010(시작 시 red 모름)이 정확히 이 갭 |
| Cleanliness grep(diff에 debug/TODO/print/dead code) | supergoal #3 | LOOP ⑤ VERIFY — 명시 게이트화(P6 보강) |
| Baseline-aware audit(claimed==shipped, 선언≠배송 차단) | supergoal #6 | LOOP ⑦ REFLECT |
| 3-strike 에스컬레이션(재시도→fix-spec→handoff) | supergoal #4 | LOOP — thrash 방지 |
| 행동계약: no-filler·길이매칭·simplest-first·옵션제시 | CLAUDE.md 21지침/Karpathy | POLICY P10 |

## 🟢 이미 보유 (재확인)
- disk-based work spec(컨텍스트 대신 디스크에서 상태) → aibrain/state + LOOP. (supergoal #2)
- memory-informed planning → MEMORY/JOURNAL/PITFALLS boot read. (supergoal #5)
- MEMORY.md → state/MEMORY · ERRORS.md → PITFALLS · 세션핸드오프 → JOURNAL/STATUS.
- 불변팩트 → CHARTER · 자율행동금지 → APPROVAL · Karpathy 4룰 대부분 → POLICY P1/P2/P6.
- 700줄 CLAUDE.md 성능저하 문제 → 방금 706→575 슬림 + POLICY로 SSOT화. (정확히 기사 주장대로)
- connection-finder(최고 레버리지) → 옵시디언 그래프 + Forgotten 맵 + Dataview.
- "5 workflows, build few, 과도자동화=노이즈" → MISSION 1item/cycle 원칙과 일치.

## ❌ 기각/보류
- Hermes 691 스킬 일괄 → 트레이딩봇 무관 다수, 자료 자신이 과도경고. 스킬 *개념*은 이미 /codex-* 슬래시로 보유.
- ComfyUI/manim/ascii-video/popular-web-designs 등 → 도메인 무관(콘텐츠 생성). 블로그 필요 시 재검토.
- ant CLI / NotebookLM → 외부 도구, 현 루프에 즉시 적용점 없음.
- supergoal 통째 채택 → 우리 LOOP/backlog가 동등 기능. 기법만 흡수.

## 향후 옵션 (지금 안 함)
- aibrain "routines"를 Claude Code 스킬(슬래시)로 형식화(connection-finder·daily-brief). 단 과도자동화 경고 준수 — 실제 pain 있을 때만.
