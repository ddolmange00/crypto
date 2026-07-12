---
type: code-map
status: active
updated: 2026-07-11
tags: [crypto, trade, architecture, single-order-path, ssot]
---

# trade/ — 매매 시스템 본체 (whitepaper 목차의 물질화)

> **이 트리의 규칙 하나:** 폴더 순서 = 매매 흐름 순서. 관측 → 레벨 → 전략/시나리오 → 진입 → 리스크 → 집행 → 관리 → 학습이 **하나의 주문 단일경로**로 흐르고, 각 폴더를 열면 그 단계의 설계(무엇을 입력받아 → 어떤 알고리즘으로 → 무엇을 내놓나)가 `DESIGN.md`와 파일 구조 자체로 보인다.
> 설계 기준서 = `whitepaper/`(00~08). 캠페인 진행 기록 = `flow_V2/`. 이주 중에는 이 README의 이주 지도가 "지금 어디까지 trade/인가"의 SSOT다.

## 조감도 (whitepaper 00 §2 — 단일 주문경로)

```
observe/    [틀]  시장·심볼 관측 → MarketSnapshot (단일 진입점, forming-drop)   = 백서 01
levels/           가격 좌표 SSOT: 소스별 후보(1기준점=1파일) → 병합·강도 → SL/TP geometry = 백서 02
strategy/         엔진(의견 생산자) → mixing(상관할인 결합) → 전략 매트릭스 → 시나리오 큐 = 백서 03
entry/            EV·등급·사이징 → OrderRequest 조립 (⭐발주 seam 유일 조립점)   = 백서 04
risk/       [틀]  evaluate_order = 발주 직전 유일 chokepoint · kill_switch     = 백서 05
execute/    [틀]  broker.submit_order = 유일 발주 지점 (mainnet 3중 게이트)     = 백서 08
manage/           5초 monitor: SL/TP·트레일·승격·부분청산 (SL no-retreat)      = 백서 06
learn/            trade_log → net-R SSOT → attribution → prior 되먹임          = 백서 07
infra/      [틀]  상태 영속·WS·notify·ops                                       = 백서 08
```

`[틀]` = 대표님 지정 고정 프레임 — 데이터 수집과 발주경로. 전략층이 그 사이에서 "무엇을 받아(contract) 어떻게 섞고(mixing) 어떤 리스크로(risk_budget) 신호를 내는지"를 소유한다. 안전코어(kill_switch·mainnet 게이트·chokepoint)는 개선 대상이 아니라 제약(byte-identical 이주만).

## 서브패키지 계약

- 각 서브패키지는 `DESIGN.md`(living 설계)를 갖는다 — **TF별 입력 → 알고리즘 → 출력** 표 + 파라미터의 근거(문헌/실측, 직관 하드코딩 금지) + 백서 해당 절 승계 링크. 이주 완료 순간 백서 Part 1/2를 승계·구체화하며, 구 `flow/<comp>/` 문서는 은퇴한다.
- 가격 좌표는 `levels/`에서만 생산(소비처 로컬 재계산 금지). net-R은 `learn/` reconstructor에서만.
- 불변식 I1~I8(백서 00 §4) — 실거래 절대 차단 · kill_switch 우회 금지 · 주문 단일경로 · regime=소프트 prior(방향 hard-veto 금지) · lookahead 금지 · 사이즈 증가=리스크 재통과 · SL no-retreat · 좌표 SSOT.
- 이주 규칙(도리 B): 한 컴포넌트가 trade/로 오면 **같은 슬라이스에서 구 engine/ 경로 삭제** — 이중 거주 0, 이행 플래그 0.

## 이주 지도 (현황 SSOT — 슬라이스 완료마다 갱신)

| trade/ | 이주 원천 (engine/) | 상태 |
|---|---|---|
| `levels/` | observe/analysis/{sr_levels,key_levels,fibonacci,zone_score,exit_depth} · risk/risk/{stop_floor,tp_policy} · execute/execution/structural_stop · decide/signal/sl_basis_registry — trade/levels→engine 상향 import = **실측 9개 모듈**(indicators·technical·grade·effective_breadth·entry_quality·volume_profile·trade_style_policy·base(PositionSide)·liquidation_gate; primitives find_swing/wilder_atr 은 광범위 엔진 공용이라 Wave 5까지 잔류, 나머지는 Wave별 순차 해소), zone_scenario는 Wave 2 소속 | 🟢 Wave 1 완료(S1~S7) — 설계 = `trade/levels/DESIGN.md` |
| `strategy/` | decide/signal/*(엔진 53파일 → `engines/`, byte-identical) · decide/scenario/*(pipeline·queue·fire·zone_scenario → `scenario/`) · config/strategies.py → `strategies.py` · engine_taxonomy+engine_registry+engine_roster → `registry.py` · 신설 `mixing.py`(레버 #2 결합기) — **잔류(engine/)**: 조립층 engine_profile·entry_evidence·thesis_builder·grade·threshold_resolver·trade_style_policy 는 executor/risk/gate_policy 공유 소비라 Wave 3+ 이주(전략층은 소비만) | 🟢 Wave 2 완료(S1~S9, 커밋 3b69af6~b2501b2) — 설계 = `trade/strategy/DESIGN.md` |
| `entry/` | ✅위성 10모듈(E1, 2026-07-12): entry_quality_score·win_prior·grade·threshold_resolver·seq_quality·kelly_sizing·leverage_policy·trade_style_policy·gate_policy + executor(E2 byte-identical) — E3 cost_R 통합·E6 단일 Kelly(scout 캡 계약)·E7 via-negativa·grade_sizing 은퇴(E8-a) 완료. 설계 = trade/entry/DESIGN.md | 🟢 Wave 3 완료(E1~E8) |
| `manage/` | ✅위성 18모듈(M-A, 2026-07-12): triple_barrier·breakeven_r·chandelier_stop·style_manager·pyramiding·early_loss_cut·tp_downward·pre_tp_*(3)·dynamic_tp_reanchor·partial_exit(dead 청산)·stop_tighten_guard·persona·exit_route_prior·reverse_exit·adopter 등(execute shim 16종 삭제, AST-identical 17/18+dead-only 1) + position_monitor·lifecycle_state(M-B 상태기계, 패리티 260/260)·M-D 이원화 제거·M-E 승격 태그 — 설계 = trade/manage/DESIGN.md | 🟢 Wave 3 완료(M-A~M-F) |
| `learn/` | ✅ Wave 4(L-A~L-H + 배치 A/B/C, 40모듈) + Wave 5 S8/S9(engine_params_store·ai_native 16·llm_advisor) | 🟢 완료 |
| `observe/` | ✅ Wave 5 S4/S5(87파일 — scanner·analysis·regime·market_context + 루트 위성 4) | 🟢 완료 |
| `risk/` | ✅ Wave 5 S3(16파일 — kill_switch BYTE-IDENTICAL·adaptive_grade via-negativa 삭제) | 🟢 완료 |
| `execute/` | ✅ Wave 5 S2/S6a(순수 33+브로커 9 — paper_broker BYTE-IDENTICAL·mainnet 3중 게이트 보존) + S6b crash-window 4건 봉합 | 🟢 완료 |
| `infra/` | ✅ Wave 5 S1/S7(common·state·ws·notify·ops·policy·backtest 42) + S9 time_utils | 🟢 완료 |

> 🏁 **이주 캠페인 완주(2026-07-13, Wave 1~5)** — `engine/` 트리 소멸(커밋 710c2d9, 삭제-pin `tests/test_w5_engine_tree_removed.py`). 전 컴포넌트 = trade/ 단일 트리. 조립층(engine_profile 등)은 `trade/strategy/` 루트, 플러그인 facade 는 `trade/strategy/entry_system/`, thesis·score_funnel 은 `trade/entry/`. 기록 = flow_V2/08_infra_ops/result.md.
