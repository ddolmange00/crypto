# 시나리오 기반 게이트·엔진 정교화 프로그램 (주인님 2026-06-08)

> 지시: "이 작업(수백 시나리오 → 추세시작vs FOMO 같은 오작동 발굴 → 보완 구현)을 **모든 게이트·엔진마다
> 싹 다 적용**." → 단발 아닌 장기 프로그램. [[feedback_trading_algo_vetting]] 규율의 전면 적용.

## 반복 프로세스 (컴포넌트 1개당)
1. **목적·현 로직 정독**(코드, 0-A) — 이 게이트/엔진이 *무엇을 막거나 잡으려는가*.
2. **2대 오작동 시나리오 생성**(워크플로, 패밀리별 수십개):
   - **false-block / false-miss** (막으면 안 되는데 막음 / 잡아야 하는데 놓침) ← 주인님 핵심 우려(추세시작 놓침 류)
   - **false-pass / false-catch** (막아야 하는데 통과 / 잡으면 안 되는데 잡음)
3. **판별자 종합** — 두 경우를 가르는 *구체 신호*(예: geometry 아니라 flow). 대부분 이미-구현 재료 재사용.
4. **보완 구현** — observe-first(행동 0변경, 데이터 수집) → cohort → Codex(/codex-safety+/codex-quant) → enforce.
5. **추적** — 본 문서 표 갱신 + 세션결과.

## 인벤토리 + 우선순위 (~56 컴포넌트)

### 진입 게이트 (BLOCK 계열 — false-block=좋은매매 놓침 위험 高)
| 게이트 | 상태 | 비고 |
|---|---|---|
| **over_extension_gate** (신규) | ✅ observe-live | 2-factor(geometry×flow). ~175 시나리오 종합. Codex S0/S1=0(4 S2 수정). enforce=cohort 후. |
| support_resistance_gate | ✅ 정교화+enforce 완료 | capitulation 예외(flow 조건). 본 프로그램의 *첫 적용 사례*. |
| reversal_entry_gate | ⏳ observe | 추세전환 분류기. 시나리오 검증 대기. |
| regime_side_gate | ⏳ | 하락장 롱 차단 — support_dip bypass 로 일부 완화. 시나리오 검증. |
| setup_quality_gate | ⏳ | cond_sat side-neutral. |
| seq_quality (SEQ) | ⏳ | "얇은추격/모멘텀" drift — flow 판별 *이미 보유*, 확장. |
| low_vol_entry_gate | ⏳ observe | over_extension 의 클론 원본. |
| fee_edge / alt / micro / adx / cross_engine / tier_entry / entry_danger | ⏳ | 각 시나리오 검증. |

### 시그널 엔진 (~32) — false-fire(나쁜진입) / false-miss(좋은자리 놓침)
| 엔진 | 상태 |
|---|---|
| support_dip_long | ✅ block_long bypass + capit guard (본 프로그램 적용완료) |
| breakdown_signal | ⚠️ funding 게이트 inverted(vet, Task#17) + S/R 무인지 |
| scalp_1m (momentum) | ⛔ 1m price-feature 엣지 OOS 부재 확정(session_2210, 140필터 0생존, Codex검증). #22 빌드 기각. 1m 유일레버=live order-flow(klines無→live observe only) |
| crowd_fade/spot_perp_cvd/max_pain_pin/MTFConfluence | 측정 real 전환 완료, 시나리오 검증 대기 |
| 나머지 ~25 | ⏳ |

### 청산 게이트 (~10) — **PF~0.4 의 최대 레버(exit 비대칭)**
| 게이트 | 상태 |
|---|---|
| adaptive_time_stop / pre_tp_giveback / pre_tp_profit_trail / chandelier / breakeven_r / dynamic_tp_reanchor / partial_exit / reverse_exit | ⏳ — early-exit opportunity cost(capture TP1 69% vs TIME_STOP -12%) 알려진 이슈. 높은 우선순위. |

## 실행 순서 (영향도순)
1. **over_extension_gate** 구현(2-factor, observe) — 모든 진입 동시 개선 + 주인님 핵심.
2. **청산 게이트** 시나리오 검증 — PF 최대 레버.
3. 진입 BLOCK 게이트 순차(reversal→regime_side→setup_quality→SEQ).
4. 시그널 엔진 순차(breakdown→scalp_1m→나머지).

## 공통 원칙
- 한 번에 하나(격리), observe-first, Codex 게이트(S0/S1 미해소 시 enforce 금지), 실거래 차단 불가침.
- 판별자는 *가능한 이미-구현 재료* 재사용(신규 데이터 최소).
- aibrain backlog(state/backlog)와 정합 — 본 문서가 도메인 인덱스.
