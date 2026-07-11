---
type: plan
status: active
updated: 2026-07-12
campaign: trade-rebuild Wave 3
component: entry
basis: [whitepaper/04_entry.md Part2, flow_V2/04_entry/research.md]
---

# Wave 3 — 04_entry 실행 계약 (lead 설계, 2026-07-12)

## 착수 게이트 5줄 (PRINCIPLES §7-1)

- **상위 문제:** 진입 결정이 단일 목적함수(로그 성장률)로 닫혀 있지 않고 11-factor 곱 + 이산 등급 + 무력화된 EV 게이트로 흩어져 있다(백서 04 진단 1~5). + 진입층이 engine/ 4폴더에 산재해 탈부착 뼈대(trade/)에 없다.
- **시스템 계층:** trade/entry/ (전략층 하류·risk 상류). 상류 계약 = TradeSignal(전략층 산출) 불변, 하류 계약 = OrderRequest seam → evaluate_order → submit_order 불변.
- **공통 계약:** 주문 단일경로 · 방향 hard-veto 0 · SL no-retreat · 좌표 levels SSOT · 실거래 차단 · G1~G25 봉합 자국 유실 0 (research §B-2).
- **검증 명령:** `python3 -m pytest tests/ -q`(전체, EXIT=0) · 슬라이스별 오프라인 flip replay(S7/S8 전례 패턴) · 구경로 grep 0건 · 거동 변경 = 2-lens REFUTE(safety-auditor+quant-reviewer) S0/S1=0.
- **경계(불가침):** risk_engine·kill_switch(안전코어, Wave 5 byte-identical) · broker(submit_order 이하) · position_monitor(06 소속) · 학습 reconstructor(07 소속). 물리 위치가 engine/risk/risk/라도 kelly/seq/leverage는 진입 사이징 로직 = entry 소유(경계는 역할, research §B-3).

## 설계 판정 (research가 백서를 수정하는 3점)

1. **S1 수정 — "문헌값 복귀" → "자체 데이터 정박"**: 갭 D 실측 결과 k=150/70은 문헌 수치 정박이 없다(방법 EPV/VHM만 합의). 따라서 E4는 문헌값 대입이 아니라 `estimate_shrink_k_epv_vhm` **배선 + 자체 k̂ 추정**이 정본 경로. prior_trend 0.40 복귀는 대표님 명시 복귀조건(추세 알고리즘 보완 후 Stage-2 WR 실측) 충족 판정 후에만 — un-gate는 대표님 2026-07-05 판정이므로 조건 미충족 시 유지가 맞다.
2. **S3 보강 — Kelly=vol-targeting 등가(갭 A)**: vol_target_factor를 곱에서 제거하고 fraction 단일 스칼라 min-결합으로 재편하는 백서 방향이 문헌 필연(이중할인). damper 기존 min-결합(G22)과 동일 채널로 통합.
3. **factor 수 정정**: 실 곱 항 = 11(consensus 포함, :2365-2369). S3 교체 시 consensus_factor(레버#2, W2-S5 신설)는 **보존** — √N_eff breadth는 "동시발화 독립 베팅 수" 정보라 p̂·fraction 어느 쪽과도 중복 아님. 단 사이징 채널 위치는 fraction 채널로 이동(연속·유계 성질 유지).

## 슬라이스 (각각 = 검증 완료 후 전면 교체, 도리 B)

| # | 작업 | 성격 | 오프라인 검증(교체 전) |
|---|---|---|---|
| **E1** ✅a85ec6e | 위성 모듈 이주: entry_quality_score·win_prior·grade·grade_sizing·threshold_resolver·seq_quality·kelly_sizing·leverage_policy·trade_style_policy·gate_policy → `trade/entry/` (AST-identical) + **wrapper 5~6파일 삭제** + 전 소비처 import 교체 | 구조(무거동) | pytest 전체 + import 검증 + 구경로 grep 0 + AST 대조 |
| **E2** ✅56d3eba | executor 진입부 이주 → `trade/entry/executor.py` — 절단선(research §B-3): 진입결정+게이트위임+사이징+OrderRequest 조립. 진입로깅(learn 인접)·ladder leg2·evaluate_order/submit 경유부는 인터페이스 유지. G1~G25 전수 보존 체크리스트 첨부 | 구조(무거동·최고위험) | pytest + 진입 커버 251케이스 + 2-lens REFUTE(급소=seam) |
| **E3** ✅74a55b6 | 백서 S0(조정판 — 선행 flip replay 완료, research §C): fee_edge_gate 삭제 → `entry_ev`에 cost_R 편입. **필수 조정**: ①cost_R=(2·fee+**slippage 0.0005**+side_sign·funding·settle교차)/risk — slippage 미포함=기각(무음 완화) ②funding=settle 경계 교차 횟수 기반(scalp/day=0) ③3단 분류(EXECUTE/SHADOW/DROP data_gen)의 신 EV 등가 재배선 ④p̂ 종속 문서 lock | 거동 | ✅flip replay 완료(27,590+251 — slippage 포함 시 revert near-parity·filled stricter-superset) + 2-lens(급소=slippage parity·funding 부호) |
| **E4** | 백서 S1(수정판): `estimate_shrink_k_epv_vhm` 배선 + 자체 k̂ 실측 + Stage-2 추세 WR 재측정 → 복귀조건 충족 시에만 prior 문헌값 교체(미충족 = 현 default 유지 + 판정 기록) | 거동(조건부) | paper cohort 실측 + flip replay + 회귀가드 갱신 |
| **E5** | 백서 S2: calibrate(gate_score)→연속 p̂, grade_sizing 이산 배수 폐기(등급=감사 라벨만). cohort n 부족 구간 = shrinkage prior 지배(연속성 유지, 이산 점프 소멸) | 거동 | 과거 체결 cohort isotonic 학습+단조성 검증 + 사이즈 분포 대조 |
| **E6** | 백서 S3: 11-factor 곱 전면 삭제 → 단일 Kelly `f=(rr·p̂−(1−p̂))/rr` + fraction 채널(damper·vol_target min-결합)·p̂ 채널(style_regime·trend_phase prior 조정)·consensus는 fraction 채널 보존. b=이력 payoff→계획 RR 교체는 **사이즈 분포 발산 오프라인 측정 필수** | 거동(최대) | 과거 체결 사이즈 분포 패리티 replay + 2-lens + grok 가산 |
| **E7** | 백서 S4: conviction/entry_evidence dead 필드 via-negativa 삭제 | 정리 | grep 소비처 0 확인 |
| **E8** | Wave 3 마감: trade/entry/DESIGN.md(living map) + 백서 04 정오표(stale 라인·11-factor) + flow_V2 README 갱신 + deep-review+indie 검수 | 문서·검수 | 검수 S0/S1=0 |

- **F2 판정:** S7/S8 전례(505 fire·2,214신호 전수 오프라인 replay)가 슬라이스 검증에 충분함을 실증 — E3~E6 검증은 동일 패턴의 per-slice replay 스크립트로 수행하고, F2 정식 하니스(sim-vs-live one-path-two-clocks)는 별도 트랙 유지(과설계 방지, §7-6).
- **06_manage:** 조사 이중트랙 진행 중 — research 완료 후 별도 plan(같은 Wave 3). E1~E2(구조)와 병렬 가능, E3+(거동)와는 순차.
- **일시정지 조건:** S0 발견 · 같은 blocker 3연속 · 사이즈 분포 발산이 설명 불가 수준(E6) · 대표님 판정 필요(E4 복귀조건 해석 등).
