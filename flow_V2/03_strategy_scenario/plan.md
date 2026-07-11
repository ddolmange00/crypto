---
type: plan
status: approved-pending-implementation
updated: 2026-07-11
component: 03_strategy_scenario
campaign: trade-rebuild Wave 2
author: Fable(lead) — 구현 opus, 대량 기계 이주 sonnet, 검수 2-lens+grok
basis: [whitepaper/03 Part 2, flow_V2/03_strategy_scenario/research.md]
---

# 03_strategy 계획 — trade/strategy 재구축 + 수익 레버 (Wave 2)

## 0. 목표 계약
- **목표 결과**: 전략·시나리오층이 `trade/strategy/`로 수렴(구 경로 잔존 0) + 수익 레버 #1·#2·#4 라이브 + F-1/H-7/style 불일치/배선 이관분 청산. 봇은 슬라이스 사이 항상 온전.
- **검증**: 슬라이스별 pytest 전체 EXIT=0 + 보존 불변식 I-1~I-18 체크리스트 + 거동 변경분은 오프라인 백테/replay 선행 + 2-lens REFUTE + grok 모델독립 검수(review_priority 시).
- **불가침**: 실거래 차단·kill_switch·주문 단일경로(발주 seam 1개)·regime 소프트 prior. **북극성 = 공격적·정교·수익(자체 감속규칙 금지 — record-only 신설 금지, 검증은 페이퍼 실매매+오프라인 백테로).**
- **경계**: executor 본체(04_entry)·risk_engine(05)·manage(06)·learn(07)은 소비 import 전환만.

## 1. 목표 구조
```
trade/strategy/
  DESIGN.md
  strategies.py        # 전략 번들(9셀 매트릭스·risk_budget 필드) ← config/strategies.py 이주
  registry.py          # taxonomy+engine_registry+roster 통합(52논리+WS3, safe_evaluate 표준화)
  mixing.py            # ⭐신설: EWMA→LW shrinkage ρ̂ → N_eff → 합의 사이즈 배수(레버 #2)
  scenario/            # pipeline·queue·fire·zone_scenario 이주(2-pass 상태기계, I-1~I-18)
  engines/             # 52 엔진 물리 이주(chart_patterns/·multi_tf/·tier1 구조 유지)
```

## 2. 슬라이스 (의존 순서 — 각각 독립 커밋·게이트)
| # | 슬라이스 | 내용 | 실행자 | 게이트 |
|---|---|---|---|---|
| W2-S1 | **scenario 계층 이주** | pipeline·scenario_queue·scenario_fire·zone_scenario → trade/strategy/scenario/ (로직 무변경, I-1~I-18 보존, 엔진셋 사본 SSOT 판정=zone_scenario가 정본·strategies는 import로 전환, lazy import 순환 점검, 구경로 wrapper 처리) | opus | pytest+불변식 diff 대조 |
| W2-S2 | **strategies+registry 이주** | config/strategies.py → trade/strategy/strategies.py · taxonomy/engine_registry/engine_roster → registry.py (executor 소비 seam import 전환) | opus | pytest+seam grep |
| W2-S3 | **facade 정리+F-1** | passthrough 무의미 계산 제거(via-negativa: EntryEngine no-op 경로) + adapters를 safe_evaluate로 교체(per-engine 격리 — fail-soft, 더 많은 진입=북극성 정합) + 격리 테스트 신설 | opus | pytest+격리 pin+facade 문자열 pin 유지 |
| W2-S4 | **엔진 52종 물리 이주** | engine/decide/signal/* → trade/strategy/engines/ (로직 무변경 대량 기계 이주 + style 불일치 3엔진(Spring·UTAD·Elliott) resolver 정합 + roster/백서 count drift 정정) | **sonnet**(기계) + opus(3엔진 정정) | pytest 전체+import 잔존 0 |
| W2-S5 | **⭐결합기(레버 #2)** | mixing.py: EWMA(λ=0.97)→LW constant-corr shrinkage→N_eff — conviction/evidence tilt의 상관할인 교체 + S-fire=연속 사이즈 배수(하드게이트 금지) 물질화(S7 잔여) | opus | 오프라인: 과거 entry_decisions로 구/신 N_eff 비교 + pytest + 2-lens |
| W2-S6 | **⭐R_range 번들(레버 #4)** | 8 fade 엔진 → 복합 z-알파 1포지션·단일 risk budget·ADX/Hurst ARM/KILL 서킷브레이커·펀딩 수취 틸트. 그리드 금지 명문화 | opus | 오프라인 백테(레인지 구간 코호트)+2-lens+grok |
| W2-S7 | **H-7 TP2 소유권**(거동 변경) | ZoneScenario에 tp2 필드+refresh 재앵커 확장(I-16)+테스트 핀 2줄 갱신+simulator parity 재검 — 연구 확정 3중 결합 반영 | opus | 오프라인 백테로 TP2 값-변경 방향 확인 후 교체 |
| W2-S8 | **⭐즉시진입 라우팅(레버 #1, S0-인접)** | born_pct를 "엔진 클래스별 좌표 계약"으로 개정: momentum-impulse=즉시(aggressive limit)+E_cap SKIP / 구조형=현행 retest 유지. E_cap·p_min은 자기 데이터 캘리브레이션. 백서 §2-3-2 개정 기록 | opus(설계=lead) | **선행: 오프라인 백테(reach_rate·E_cap별 net-R 분포) — simulator 재사용** + 2-lens+grok(S0-인접 최중검수) |
| W2-S9 | 문서·마감 | DESIGN.md + flow/04·05·06 tombstone + result.md + deep-review pass(S5~S8 diff) | opus | grep 정합+deep-review S0/S1=0 |

- **타 wave 등록**: 레버 #3(vol-targeting+DD 스로틀)→05_risk · 레버 #5(maker-우선 라우팅)→04_entry(W2-S8과 연계 명기) · R-4 codec→07_learn.
- 검수 규율: S5~S8은 gate_policy/position_sizing 인접 — 2-lens 필수, S8은 +grok(`invoke-grok`) 모델독립 가산.

## 3. 보존 불변식 = research.md A-2의 I-1~I-18 전량 (슬라이스 diff마다 대조)
S8만 예외적으로 I-1(born_pct)을 **계약 개정**한다 — 무차별 불변식 → 엔진 클래스별 계약(구조형=유지·momentum=E_cap). 개정은 오프라인 백테 통과 후에만, 백서 00 §4 I-표 갱신 동반.
