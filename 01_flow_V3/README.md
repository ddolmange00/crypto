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
> **V2:** 라이브 코드(`trade/`·`bot_app/`)는 `5dbc104`로 purge(2026-07-20). `docs/research/2026-08-08-flow-v2-archive/flow_V2/`만 역사 문서로 보존.  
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

## 문서 규약 — 층별 3파일 (대표님 확정 2026-08-01)

각 층 폴더의 3파일은 **승인층/실행층 분리** 원칙으로 역할이 고정된다:

| 파일 | 소유 | 내용 | 승인 |
|---|---|---|---|
| `Goal.md` | **대표님 층** | 큰 틀(이 층이 소유하는 질문/소유하지 않는 것) + 대표님이 말씀하신 큼직한 디테일을 **소제목 단위**로. 대표님 발화는 원문 인용(`[확정]`), Claude 보완은 분리 표기 | 큰 틀 변경 시 대표님 재승인 |
| `research.md` | Claude 조사층 | Goal 소제목을 구현하기 위한 조사 기록 — 외부 근거(출처 명시) + 실코드 실측(`file:line`) | 불필요 |
| `plan.md` | Claude 실행층 | 조사를 바탕으로 소제목을 **체크리스트로 분해**. `[ ]` 미착수 · `[~]` 진행중 · `[x]` 완료(**코드·테스트 증거 있을 때만**) · `[-]` 보류 | 불필요 |

**규율 3줄:**
1. **체크 동기화 = 작업과 같은 턴.** 코드가 상태를 바꾸면 그 세션에서 plan.md 체크박스를 갱신한다(0-DOC과 동일 규율). 체크박스는 표기이지 상태가 아니다 — 낡은 체크박스 = 거짓 기록.
2. **세부 계약은 승인 대상이 아니다.** 스키마·함수 경계·엣지케이스는 Claude가 착수 시점에 조사 후 확정하고 근거를 `pipeline/results/session_*`에 남긴다. 대표님께 다시 올라오는 것은 **Goal 큰 틀 변경 · 안전 경계(실거래 차단·kill) · 비가역 결정** 3가지뿐.
3. **CODEX_DESIGN·기타 설계문서 = 참고 자료.** 실행층이 해당 슬라이스 착수 시 실코드 대조 후 채택/기각을 판정해 소비한다. 승인 표면이 아니다.
