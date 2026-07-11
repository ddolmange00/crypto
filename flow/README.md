---
type: board
status: active
updated: 2026-07-04
tags: [crypto, flow, index, restructure]
---

# flow/ — 매매 흐름 설계 SSOT (10 컴포넌트)

> **2026-07-04 재편**: 매매 과정을 흐름 순서 10개 컴포넌트로 재편. 구 `engine/<layer>/<pkg>/` 1:1 미러 구조 → 매매 흐름 순서 폴더. 각 컴포넌트 폴더에 3파일(`plan`·`research`·`structure`)만.
> 마스터맵 = `pipeline/board/FLOW_RESTRUCTURE_MAP.md`(구 pipeline/tasks 작업기록에서 distill).
>
> **문서 거버넌스(대표님 2026-07-04):** 영구 설계 SSOT = 이 flow/. 임시 작업기록 = `pipeline/tasks/`(구현되면 삭제). 재사용 지식(참고문헌·리서치) = `aibrain/domains/invest/crypto/`(프로젝트엔 포인터만). 프로젝트 폴더엔 살아있는 최신만.

## 10 컴포넌트 (흐름 순서)

| # | 폴더 | 역할 (답하는 질문) | engine |
|---|---|---|---|
| 01 | `01_observe_market` | 시장·매크로 국면이 지금 무엇인가 | 40 |
| 02 | `02_observe_symbol` | 이 심볼의 데이터·지표·실시간 상태 | 51 |
| 03 | `03_levels` | 손절·익절·SR·피보·전고저는 얼마인가 (계산 SSOT) — 🪦 2026-07-11 은퇴 → `trade/levels/DESIGN.md` + `flow_V2/02_levels/` | 10 |
| 04 | `04_strategy` | 어느 국면에 어떤 레시피로 (전략 라이브러리) — 🪦 2026-07-11 은퇴 → `trade/strategy/DESIGN.md` + `flow_V2/03_strategy_scenario/` | 7 |
| 05 | `05_scenario` | 언제·어디서 들어가나 (계획형 시나리오 + 신호엔진) — 🪦 2026-07-11 은퇴 → `trade/strategy/DESIGN.md` + `flow_V2/03_strategy_scenario/` | 59 |
| 06 | `06_reactive` | 급변을 즉시 올라타나 (반응형 단타) — 🪦 2026-07-11 은퇴 → `trade/strategy/DESIGN.md` + `flow_V2/03_strategy_scenario/` | 13 |
| 07 | `07_entry` | 진입·게이트·발주 (EV·순노출) | 75 |
| 08 | `08_risk` | 리스크 게이트 + 사이즈 증가 재검증 (불가침) | 25 |
| 09 | `09_manage` | 포지션 관리 (승격·축소·불타기·손절익절) | 59 |
| 10 | `10_learn` | 성적표·학습·성과 되먹임 | 46 |

각 폴더 3파일: **plan**(작업 계획·흡수 이력) · **research**(설계 근거) · **structure**(최종 형태 = 입출력 계약·결정 기준·현재 구현 파일 매핑·개편 방향·연결).

## 재편 밖 (유지)

- `SYSTEM_FLOW_MAP.md` — 전역 실런타임 운영맵(10컴포넌트를 횡단하는 file:line 흐름). 컴포넌트 하나에 안 속함 → 루트 잔존.
- `infra/` — 운영 도구(백테스트·대시보드·텔레그램). `engine/infra/` 코드에 대응하며 매매 판단 로직이 아님(별도 트랙).

## 두 되먹임 루프 (자가발전)

- **성과 → 전략**: 10_learn 성적표(by_strategy·승격 코호트) → 04_strategy 레시피 파라미터 갱신.
- **사이즈 증가 → 재검증**: 09_manage 승격·불타기 → 08_risk 게이트 재통과(청산가 이동 검증). 축소는 즉시.
