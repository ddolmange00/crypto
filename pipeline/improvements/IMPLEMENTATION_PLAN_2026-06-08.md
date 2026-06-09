# 구현 계획서 — 시나리오 정교화 프로그램 (2026-06-08, 완료 컴포넌트 기반)

> 지시: "컴포넌트 완료된 거 바탕으로 구현 계획 수립." 완료 자산 정리 + 병목 분석 + 단계별 로드맵.

## 1. 완료 자산 (foundation — 이미 깔린 것)
**검증/수정(Codex S0/S1=0)**: rollover 버그+persist S1 / WS observe coverage / #3 observe배선 / TIGHTEN_SL wrong-side S1 / funding 게이트 vet.
**게이트·엔진 정교화(시나리오 방법론 적용 = 3 컴포넌트)**:
- `over_extension_gate` — 2-factor(geometry×flow), **observe-live**(25 events 누적시작). 4 S2 수정.
- `support_resistance_gate` — capitulation 예외, **enforce**(5y 데이터 검증).
- `support_dip_long` — block_long bypass + capit 가드(하락장 지지반등 롱 활성).
**연구·설계(구현 대기)**: 지지선 반등/붕괴(5y), 1m mean-rev(2y, momentum=역엣지/mean-rev=엣지), anticipatory "Coiled Inflection"(PreSqueeze 엔진 + maker), funding 게이트.

## 2. ★ 병목 분석 (계획의 전제)
| 병목 | 현황 | 함의 |
|---|---|---|
| **enforce = cohort n≥30 게이트** | 전 엔진 n<30 (Breakdown18/LSR11/나머지<5), `enforce_ready=false` | enforce 전환은 *데이터 누적 대기*(wall-clock). 추측 박기 금지(0-A). |
| **1m/WS 엔진 paper dormant** | CRYPTO_BROKER=paper → testnet WS skip → 1m 엔진·WS게이트 미발화 | mean-rev/anticipatory 1m 엔진 빌드해도 *paper 검증 불가*. |
| **observe 데이터 누적 중** | low_vol 8910(성숙), over_ext 25, reversal 30 | observe 게이트는 계속 데이터 모음 → 점진 enforce 후보. |
| **maker fill-rate 미검증** | maker default OFF, paper 메이커 체결 모델 없음 | mean-rev/anticipatory(메이커 의존) enforce 선행조건. |

→ **결론: "observe 인프라 빌드"는 즉시 가능하나, "enforce(실 행동개선)"는 데이터/런타임에 게이트됨.** 계획을 3트랙으로 분리.

## 3. 구현 계획 (3트랙)

### 트랙 A — 즉시 구현 (observe/plumbing, cohort 무관) ⏩
| # | 작업 | 영향 | 비고 |
|---|---|---|---|
| A1 | **청산 게이트 시나리오 정교화** (time_stop·trailing·breakeven·giveback·tp_reanchor) | **PF~0.4 최대 레버** | early-exit opportunity cost(capture TP1 69% vs TIME_STOP -12%) 알려진 이슈. observe 게이트/측정 추가. |
| A2 | over_extension 후속 — **P2 signed-OI**(독립 OI 방향 source: taker_flow/positioning), **P3 tick-CVD**(cvd_values use_ws), **P5 maker invalidation**(evaluate_cancel: flow-divergence/side-flip cancel) | over_ext 정밀↑ + maker 안전 | Codex 권고. P5 는 maker 엔진 선행조건. |
| A3 | 진입 BLOCK 게이트 정교화 (reversal→setup_quality→SEQ→regime_side) | false-block 감소 | 각 observe 시나리오 검증 → 2대 오작동 수정. |
| ~~A4~~ | ~~**mean-rev 1m 엔진** 빌드~~ ⛔ **기각**(session_2210: 140필터 OOS 0생존, price-feature 1m 엣지 부재 Codex검증). PreSqueeze 도 OHLCV 기반이면 동일운명 예상 → 보류. | — | **1m 유일레버=live order-flow(klines無). 역사백테 불가→live observe(over_extension flow층)만.** 리포커스=상위TF+청산게이트. |

### 트랙 B — cohort 누적 후 (enforce 전환) ⏳
- low_vol(8910 충분) → **mfe_path engine cohort n≥30** 되면 enforce 후보 1순위.
- over_extension → block-vs-pass net-R cohort 후.
- reversal/regime_engine → cohort 후.
- **데이터 누적이 율속** → 매매 빈도/다양성 ↑ 필요(트랙 C 연계).

### 트랙 C — 런타임 의존 (1m/WS 검증 + 데이터 가속) 🔑
- **핵심 갈림길(주인님 결정 필요)**: **binance_virtual 전환?**
  - 효과: WS-scalp 활성 → 1m 엔진 발화 + 매매빈도↑ → **cohort 누적 가속**(트랙 B 병목 해소) + 1m 엔진 검증 가능.
  - 비용: paper 메인넷-가격 PnL(IMP-353/354, 테스트넷 가짜SL 회피)을 포기 → 테스트넷 venue 분리 재정리 필요.
  - 대안: paper 유지 + WS-scalp 만 별도 활성(가능한지 조사).
- maker fill-rate 검증 인프라(maker_counterfactual cohort).
- ✅ **maker fill-rate 오프라인 검증 완료(2026-06-08, `scripts/maker_fill_simulator.py`)** — 테스트넷 thin-book/실거래 불요 확정. 메인넷-가격 2yr 봉(n=9643)+공개 aggTrades trade-level 캘리브(75%==75% 무편향). 결론: **maker 는 bleed 만 줄임(엣지 창출 X), raw 1m 이벤트는 −EV.** → make-or-break=신호 selectivity. **실거래 자금 게이트: 선별 subset 이 본 harness 에서 +EV 입증 전까지 금지.** Codex S0/S1=0. (`session_20260608_2110`, [[project_maker_fill_study]].)

## 4. 우선순위 + 마일스톤
1. **M1 (즉시)**: A1 청산 게이트 정교화 — PF 최대 레버, cohort 무관. **다음 착수 1순위.**
2. **M2**: A2 over_extension 후속(P2/P3/P5) — 이미 시작한 트랙 마무리.
3. **M3**: A3 진입 게이트 순차 + A4 엔진 빌드(observe).
4. **M4 (데이터)**: 트랙 C 결정(binance_virtual?) → 트랙 B enforce 전환 개시(low_vol 1순위).

## 5. 불변 원칙
한 번에 하나(격리)·observe-first·Codex 게이트(S0/S1 미해소시 enforce 금지)·실거래 차단 불가침·추측 박기 금지(cohort 전 enforce X). 추적 = SCENARIO_VETTING_PROGRAM.md + 본 계획서.
