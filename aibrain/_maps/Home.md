---
type: map
title: Home — 뇌 입구
updated: 2026-06-06
---

# 🧠 aibrain — 뇌 입구 (Obsidian Vault)

> 이 vault = CRYPTO_PROJECT의 자가발전 뇌. Claude는 파일을 읽고, 주인님은 그래프로 본다.
> 같은 파일, 두 개의 뷰.

## 🗺️ 맵 (여기서 출발)
- [[Active-Board]] — 지금 할 일 (자동)
- [[Forgotten]] — 묻힌 것 끌어올리기 (자동) ⭐
- [[Idea-Index]] — 아이디어 280개 자동 분류

## 📂 구조
| 폴더                        | 내용                                |
| ------------------------- | --------------------------------- |
| `state/backlog/`          | 활성 작업 (AB-####, frontmatter 원자노트) |
| `state/JOURNAL/`          | 사이클 기록 (append-only)              |
| `state/MEMORY/`           | 영속 기억 (cache)                     |
| `knowledge/ideas/`        | 아이디어 원자노트 (IMP-###)               |
| `knowledge/phases/`       | Phase 보드 노트                       |
| `knowledge/architecture/` | 설계 노트                             |
| `_inbox/`                 | 미분류 임시 — 태그+링크 붙기 전 못 나감          |
| `engine/`                 | 루프·정책·거버넌스 (불변 코어)                |

## ⚙️ 작동 규칙 (anti-burial)
1. **새 아이디어** → `_inbox/`에 던지고, 태그·phase·impact 붙으면 `knowledge/ideas/`로.
2. **활성화** → 아이디어가 착수되면 `state/backlog/AB-####`로 승격.
3. **자동 인덱스** → 손으로 표 만들지 않는다. Dataview가 [[Active-Board]]·[[Idea-Index]] 생성.
4. **주기 점검** → [[Forgotten]]을 매번 봐서 묻힌 것 되살리거나 기각.

## 🔌 옵시디언 셋업 (주인님)
- Vault 열기: 이 `aibrain/` 폴더를 "Open folder as vault".
- 필수 플러그인: **Dataview** (커뮤니티 플러그인). 이게 자동 인덱스 엔진.
- MCP 연결은 나중 — vault는 마크다운이라 지금도 작동.
