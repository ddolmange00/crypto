---
type: board
status: active
updated: 2026-07-16
tags: [crypto, flow_v3, rebuild, campaign, ssot, pipeline]
---

# 01_flow_V3/ — auto_trade 재구축 캠페인 기록 SSOT

> **코드 도착지:** `00_auto_trade/src/auto_trade/` (번호 폴더는 설계 인덱스).  
> **전체 진행 큰틀·체크리스트:** **[`PLAN.md`](PLAN.md)** ← 진행 SSOT.  
> **각 층 Goal:** `01_flow_V3/<NN_*>/Goal.md`.  
> **V2:** 라이브 코드(`trade/`·`bot_app/`)는 `5dbc104`로 purge(2026-07-20). `flow_V2/`만 역사 문서로 보존.  
> **2026-07-16:** 구 `05_fire` → **`05_entry`에 합침** (번호 재정렬 00~10).

## 파이프라인

```text
00_app        루프 조립만
01_observe    시장·거시 정보 + 시점·출처·품질이 있는 순수 심볼 관측
02_levels     큰 지지/저항 · VPVR
03_strategy   진입 타이밍 의견 + 등급화
04_scenario   전략 1:1 시나리오 자동생성 · 도면 SSOT
05_entry      Fire 판정(존 도달·무효) + 1·2차 진입 함수
06_risk       모드·사이징·게이트
07_execute    broker (paper / mainnet 차단)
08_manage     동적 21 상황 → 액션
09_learn      현: 압축·정리 / 후: LLM
10_infra      state·ws·env 코어6
```

## 폴더 표

| # | Goal | auto_trade |
|---|---|---|
| 00 | [00_app/Goal.md](00_app/Goal.md) | `00_auto_trade/src/auto_trade/app/` |
| 01 | [01_observe/Goal.md](01_observe/Goal.md) | `…/observe/` |
| 02 | [02_levels/Goal.md](02_levels/Goal.md) | `…/levels/` |
| 03 | [03_strategy/Goal.md](03_strategy/Goal.md) | `…/strategy/` |
| 04 | [04_scenario/Goal.md](04_scenario/Goal.md) | `…/scenario/` |
| 05 | [05_entry/Goal.md](05_entry/Goal.md) | `…/entry/` |
| 06 | [06_risk/Goal.md](06_risk/Goal.md) | `…/risk/` |
| 07 | [07_execute/Goal.md](07_execute/Goal.md) | `…/execute/` |
| 08 | [08_manage/Goal.md](08_manage/Goal.md) | `…/manage/` |
| 09 | [09_learn/Goal.md](09_learn/Goal.md) | `…/learn/` |
| 10 | [10_infra/Goal.md](10_infra/Goal.md) | `…/infra/` |
