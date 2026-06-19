---
material: MAT-XXX
title: <한 줄 제목>
source_type: research      # research | article | github | paper | data | screenshot | user_dump
origin: self               # self(자가생성) | user(대표님 투척)
target_modules: []         # ⭐ 통제어휘(아래) — 이 자료가 어떤 모듈에 적용되나
target_systems: []         # 통제어휘(아래) — 어떤 외부/인프라 시스템
classification: reference   # reference(참고) | idea-source(아이디어 원천) | applied(적용됨) | rejected
derived_ideas: []          # [[IMP-XXX]] — 이 자료에서 파생된 아이디어
derived_backlog: []        # [[AB-XXXX]] — 실행으로 승격된 것
status: classified          # inbox | classified | mined | applied | archived
source_path: <원본 파일/URL>  # 거대 원문 복제 X — 가리킬 뿐
created: 2026-06-XX
updated: 2026-06-XX
---

# {{title}}

## 무엇인가 (1~2문장)

## 타깃 매핑 — 어떤 모듈/시스템에 무엇을 적용
| 항목 | 타깃 모듈/시스템 | 적용 아이디어 | 비고 |
|---|---|---|---|

## 차용 가능/금지 (정직)
- 가능:
- 금지(정책/도메인 밖):

## 관련
- 원천: `source_path`
- 파생: [[IMP-XXX]] / [[AB-XXXX]]

---
> **MATERIAL = 원천 자료**(아이디어 IMP 와 별개 계층). 자료가 *어떤 모듈·시스템에 적용*될지 분류해
> 따로 놀지 않게 한다. 거대 원문은 source_path 로 가리키고 여기엔 *분류·매핑*만.
>
> ## 통제어휘 (target_modules / target_systems — 일관 분류용, 직관 자유어 금지)
> **modules:** `engine/decide/signal`(엔진·차트패턴) · `engine/decide/scenario`(zone_scenario·ThesisBuilder) ·
> `engine/execute/execution`(executor·scenario_queue/fire·gates) · `engine/risk/risk`(kelly·sizing·kill·correlation) ·
> `engine/observe/regime` · `engine/observe/analysis`(confluence_zone·EQS·liquidation_map) ·
> `engine/learning`(engine_profile·conviction·attribution·eligibility·self_evolution) · `infra/backtest` · `infra/data`
> **systems:** `system/dashboard` · `system/telegram` · `system/aibrain`
