---
type: board
status: active
updated: 2026-07-16
tags: [crypto, whitepaper, design, ssot]
---

# whitepaper/ — 자동매매 시스템 종합 백서

> **목적(대표님 2026-07-10):** 누적된 파일·코드에 흩어진 매매 시스템 전체를 **이 폴더만 보고 자동매매 시스템을 처음부터 구축할 수 있는 수준**으로 종합한다. 각 파일 = ①기존 시스템(현재 구현 그대로, 자연어) `////` ②진단 + 자료조사 보완 + **정점 재설계**(기존 참고하되 더 좋게, 처음부터 제대로).
> 활성 엔진 작업 큐·캠페인 상태 = **`flow_V2/ENGINE_DESIGN_INDEX.md`** · 횡단 설계 = **`flow_V2/SYSTEM_FLOW_MAP.md`**.
>
> **⚠️ 경로 SSOT (2026-07-16 P0 정오):** 라이브 코드 트리 = **`trade/**` only** (`engine/` Wave 1~5 완주 후 소멸).  
> Part 1 본문의 경로 문자열은 `trade/` 로 일괄 교정됨. **라인 번호는 stale 가능** — 심볼 검색이 SSOT. living 설계 = 각 `trade/*/DESIGN.md`(있는 층) + flow_V2 plan/result.  
> 구→신 맵(요약): 구 `engine/observe/*`→`trade/observe/*` · 구 `engine/decide/scenario/*`→`trade/strategy/scenario/*` · 구 `engine/decide/signal/*`→`trade/strategy/engines/*` · 구 `engine/execute/execution/executor`→`trade/entry/executor` · 구 `engine/execute/execution/*`→`trade/execute/*` · 구 `engine/risk/risk/*`→`trade/risk/*` · 구 `engine/manage/*`→`trade/manage/*` · 구 `engine/learn/review/*`→`trade/learn/*` · 구 `engine/infra/*`→`trade/infra/*`.

## 목차 (매매 흐름 순서)

| # | 파일 | 답하는 질문 | flow 대응 |
|---|---|---|---|
| 00 | `00_overview.md` | 시스템 전체가 어떻게 하나로 도나 (철학·불변식·조감도) | 전체 |
| 01 | `01_observation.md` | 시장·심볼을 무엇으로 어떻게 관측하나 (데이터 소스→국면→지표) | 01+02 |
| 02 | `02_levels.md` | 손절·익절·SR·피보 좌표를 어떻게 계산하나 (레벨 SSOT) | 03 |
| 03 | `03_strategy_scenario.md` | 어떤 전략이 언제 어디서 진입 후보를 내나 (전략·신호·시나리오·반응형) | 04+05+06 |
| 04 | `04_entry.md` | 후보를 어떻게 검증·등급화·사이징해 발주하나 (EV·grade·사이징) | 07 |
| 05 | `05_risk.md` | 무엇이 주문을 막나 (리스크 게이트·킬스위치·청산버퍼) | 08 |
| 06 | `06_manage.md` | 보유 포지션을 어떻게 관리하나 (TP/SL·트레일·승격·부분청산) | 09 |
| 07 | `07_learn.md` | 결과에서 무엇을 어떻게 배워 되먹이나 (net-R·attribution·prior 학습) | 10 |
| 08 | `08_infra_ops.md` | 무엇 위에서 도나 (브로커·주문 lifecycle·상태 영속·스레드·운영) | infra |

## 각 파일 공통 형식 (계약)

```
# NN 제목
## Part 1 — 기존 매매 시스템          ← 현재 구현 그대로. 데이터를 어디서 얻고, 어떻게
   (소제목별 자연어 완전 서술)          계산·판정·등급화하고, 출력이 어디로 가는지.
                                      근거 = 실코드 file:line + env 플래그 기본값.
////                                  ← 구분자 (단독 줄)
## Part 2 — 진단과 정점 재설계
### 2-1 진단                          ← 무엇이 문제·부족·중복·과잉인가 (구조 비판 허용)
### 2-2 자료조사                      ← 외부 SOTA·문헌·업계 관행 (출처 명시, 다출처)
### 2-3 정점 재설계                   ← 처음부터 다시 설계한 최선 형태 (입출력 계약·알고리즘·
                                        파라미터 근거·의사코드 수준까지)
### 2-4 이행 경로                     ← 기존→정점 갭과 마이그레이션 순서
```

## 집필 원칙
- **Part 1 = 사실만**: 실코드 read 근거 없이 서술 금지(0-A). 미확인은 "미확인" 명기.
- **Part 2 = 근거 있는 야망**: 파라미터·임계는 문헌/실측 근거만(직관 하드코딩 금지). 기존 SYSTEM_FLOW_MAP Part B 감사·flow research 조사를 흡수하되, 거기에 갇히지 않고 구조 자체를 재설계할 수 있다.
- **불변식 존중**: 실거래 절대 차단 · kill_switch 우회 금지 · 주문 단일경로 · regime/macro=소프트 prior(방향 hard-veto 금지). 재설계도 이 불변식 위에서.
- **교차 불변식(파일 간 정합 — 혼동 주의)**: ①**학습 venue 와 런타임 venue 는 분리**된다 — 학습·사이징 경로는 `paper` 고정(07 §1.2.4)이고, 런타임 브로커 기본값은 `binance_virtual`(08 §1-4)이다. 같은 "venue"라도 07=학습 소스 필터, 08=실행 브로커로 역할이 다르다. ②**self-evo 스케줄러 default = ON**(`CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED` 미설정=`"1"`, 07 §1.4.1·08 §1-2) — WFA 게이트가 mutation 을 방어하므로 ON 이 안전하다. 코드가 1차출처이며 일부 주석·구 flow 표기("OFF")는 stale.
- **팀 스케일 (개인 규모 판정 금지, 대표님 2026-07-10)**: 작업 주체 = 클로드 에이전트 팀이다 — **"개인 규모/1인/개인 봇"을 기각·범위축소 근거로 쓰지 않는다.** 기각/채택은 오직 기술 근거(회귀 위험·아키텍처 직교·확장 병목 등)로 한다.
- **이행 = 전면 교체 (도리 B, 대표님 2026-07-10)**: 이행 경로는 구 시스템을 살려두고 신 로직을 관측(record-only/shadow/dry-run/병행)하는 방식을 쓰지 않는다. **검증(백테·replay·REFUTE·pytest)은 교체 전 오프라인** 완료 → 기존 파일 수정 or 삭제-후-신규로 전면 교체 → 교체 후 구 로직·이행 플래그 잔존 0. 의존 순서는 유지하되 각 단계 = 교체 슬라이스. (T2 사람 승인은 위반 아님 — 권한 게이트이지 관측-병행이 아니다.)
- 검수: 초안 완료 후 Grok 독립 교차검수(모델-독립) → findings 반영.
