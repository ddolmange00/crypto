---
type: result
status: complete
updated: 2026-07-12
campaign: trade-rebuild Wave 3
component: entry
---

# Wave 3 — 04_entry 완료 기록

> 슬라이스 판정·근거 상세 = plan.md(행별 ✅ 표기) · 실측 = research.md §A~§D. 살아있는 설계 = trade/entry/DESIGN.md.

## 완료된 모습

- **구조**: 진입층 12모듈이 trade/entry/로 수렴(E1 위성 10 + E2 executor byte-identical, wrapper 3 삭제, 소비처 106파일 재배선). G1~G25 봉합 자국 전수 보존(AST/byte 대조).
- **거동**: ①E3 — 진입 비용을 EV 축 단일 지점(cost_r = 2·fee+slippage+funding항)으로 통합, fee_edge = 게이트 재배치+비용 소스 단일화, live·백테 EV 정합 ②E6 — 11-factor 곱 폐기 → 단일 Kelly(f=(rr·p̂−(1−p̂))/rr, frac=0.5×min(축소축)×consensus×scout 0.25, floor=0, per-trade cap=바인딩 SSOT), 백테 사이징 미러 정합 ③E7 — Thesis dead carry 3필드·pnl_r_history threading via-negativa(−81줄).
- **판정 종결(코드 0)**: E4 un-gate 유지(복귀조건 미충족 실측 — Stage-2 n=16 CI breakeven 관통·k̂ 미식별) · E5 calibrate 기각(score 영속 0%·AUC 0.53) → p̂=win_prior 단독 + entry_score 영속 개시.

## 커밋 사슬 (2026-07-12)

a85ec6e(E1) → 56d3eba(E2) → 74a55b6(E3) → f7fb359(E5-잔여) → 14c3215(E6+scout 캡 복원) → 89b9857(E7) — 이하 E8 마감 배치 별도.

## 검증 기록 (출력 실측)

- **pytest**: 매 슬라이스 전체 스위트 실행, 최종 E7 후 **6462 passed·실제 종료코드 0**(pipestatus — lead 검증 명령의 파이프 종료코드 버그도 이 과정에서 자가 적발·교정). 추이 6390(E1·E2 구조) → 6500(M-E/E5 pin 추가) → 6463(E6 폐기 테스트 정리) → 6462(E7).
- **오프라인 검증(교체 전, 슬라이스별)**: E3 flip replay 27,590+251(slippage 포함 시 revert near-parity·filled stricter-superset) + 등가 probe 72,716 격자 flip=0 · E6 사이즈 분포 replay(§D 예측 정확 일치 — effective median 1.25×·>2× 발산 0/250·cap 초과 0) · E4 paper 250 cohort + Wilson CI · E5 AUC/순열/PAVA/bootstrap.
- **검수**: E2 safety-auditor REFUTE(재배선 5각도 전부 기각) · E3 quant REFUTE(S0=0, S2 2건 즉시 봉합 — 백테 cost_r·framing) · E6 quant REFUTE(S0/S1=0, F1~F5 전부 당일 봉합) · **lead 검수가 scout 0.25× 캡 소실(S1급) 적발·복원**(두 Claude 렌즈 미탐 — 온보딩 계약 맥락은 lead 소유임을 실증). 최종 wave 배치 검수(deep-review+indie)는 E8 기록에.

## 반증·정정 (캠페인 규칙 2 실증 — 이 wave 4건)

1. **k=150/70 "문헌값" 반증**(갭 D): 문헌엔 방법(EPV/VHM)만 존재 — 수치는 내부 판단값. E4는 문헌값 대입이 아니라 자체 정박 경로로 수정.
2. **calibrate(gate_score) 기각**(E5): 입력이 영속조차 안 되고 proxy 무변별 — conviction AUC 0.49 전례 재현.
3. **neutral floor 충돌 적발**(E6 §D): floor(1.5%)==cap(1.5%) → 유지 시 Kelly 장식화. floor=0 채택.
4. **백서 cost_R 공식의 slippage 누락**(E3 §C): 그대로 교체 시 무음 완화(revert 53% 개방 전부 −EV) — 선행 replay가 기각 사유를 사전 적발.

## 마감 검수 (E8 — 2026-07-12)

- **indie(deepseek-r1-24k, 4파일)**: 구체 근거 finding 0 — executor·position_monitor 리뷰 전면 환각(비존재 클래스/ccxt), entry_quality_score 일반론(funding 항 실존으로 반증), lifecycle_state "peak-None→EXHAUSTION"은 fav≥proof 한정 보수 방향 확인(정상 설계). **S0/S1=0.**
- **deep-review(56에이전트, 14파일)**: **S1 적발** — E6 클램프 선곱이 축소축·scout 캡을 cap-포화 구간에서 전부 무력화(probe: scout/damper/seq 최종 리스크 동일 1.5%). **당일 봉합 53561df**(바운드 Kelly에 후곱 — probe 재실측 scout 0.250×·damper 0.500×·seq 0.700× + 사이즈-기준 pin 6건 + rr 퇴화 역전 봉합). quant F2("cap이 축소축 마스킹")의 lead 초기 판정("수용")이 **오판이었음을 기록** — 안전 채널(damper·scout)은 마스킹 불가 계약이었다. S2 14·S3 24 = 아래 배정.

### W3 마감 deep-review defer 배정 (S2 이상 — 즉효 배치 외)

| finding | 배정 |
|---|---|
| pwin-keyspace-split(=E4 keying) · dual-lock-trade-log · partial-close-pnl-full-qty · R-4 codec · get_pnl_r_history orphan · entry_trade_style/entry_score 읽기 소비 | **Wave 4(07_learn)** — 학습층 이주·회계 정합 슬라이스 |
| sim-kill-path-global-swap · bt-gap-through-flat-entry · backtest-fee-edge-ceiling 미러 · backtest-next-open-decision | **Wave 4 백테 정합 슬라이스**(F2 계열 — 학습이 백테를 소비하기 전 선결) |
| leg2-lost-ack-orphan · ghost-close-accounting-crash-window · timestop-partial-nonatomic-restart · adoption-TOCTOU · slless-position-skips-maxloss | **Wave 5(execute/infra)** — broker·영속 원자성 이주 시 |
| sl-hotloop-blocking-llm(SL 루프 내 동기 LLM 반복) | **Wave 4 선두 확인**(라이브 성능 — W2 partial 영구-due 재현 검증 후 dedup) |
| pyramiding-persona-routing-dead(실엔진 전부 SCALP_BURST 폴백 → REVERT 추매 금지 도달 불가) | **알파팩토리 온보딩 계약**(엔진→persona 매핑 정비) |
| negative-cost-r-unclamped(funding 수취 완화 무플로어) | funding 배선 슬라이스에서 부호 정책 결정(현재 latent) |
| scout-cap-silent-uncap-efire(E-fire 레지스트리 예외 fail-open 비대칭) · golden-master-ephemeral(repo 밖) · property-test-mirrors-formula | Wave 4 테스트 강화 배치 |

즉효 배치(NaN 게이트·env fallback 배선·ledger flood dedup·주석 거짓 7건·백테 toggle 미러·dead param)는 별도 커밋으로 마감.

## 잔여 (배정 완료)

DESIGN.md "잔여 게이트" 표 = SSOT. 핵심: p̂ un-gate 복귀 조건(추세 n≥10~20)·engine_health keying(Wave 4)·conviction/calibrate 재측정(데이터 축적 중)·funding 배선(스냅샷 확보 후)·역의존 소유권(Wave 5).

## 진입 과차단 잔여 — graded-soft EV/SEQ (2026-07-15) ✅

**목표(대표님 item#3):** "신호는 열고 사이즈로 차별" — fee_edge는 단일 soft 정리됐으나 EV 3점·SEQ SKIP은 hard.

**구현(상세=ENTRY_ARCHITECTURE_REDESIGN.md §8·8.1):**
- `entry_quality_score.py` 신설: `is_deep_negative_ev`(EV<−0.20R deep floor)·`ev_soft_size_mult`(0.5).
- **EV 3점 deep-floor**(enqueue zone_scenario·fire thesis_builder·seq seq_quality): is_negative_ev→is_deep_negative_ev. deep만 hard, 얕은 −EV는 Kelly가 사이징(=−EV 사이징 SSOT).
- **SEQ SKIP 단일 soft**(executor `_apply_seq_gate`, classify_seq/GATE_MODE-legacy 폐기): SKIP(역방향·deep·Expired)=hard, QUEUE positive-EV=ev_soft_size_mult 개방.
- **⭐대표님 판정 = Kelly-governed:** Kelly f=EV/rr이 −EV를 0 사이징(실측 kelly_fraction_from_rr 음수)하는 게 "차별"의 정답 → 얕은 −EV 실개방 안 됨, positive-EV marginal(QUEUE)만 실개방↑.

**검증:** pytest 6763 pass. **2-lens S0=0·S1=0**(safety+quant). A1(백테이원화)=Kelly로 해소. simulator 거짓주석 정직화. classify_seq superseded 문서화.
**Rollback:** CRYPTO_EV_DEEP_FLOOR_R=0(deep=neg 복귀)·env. 메모리=[[project_entry_gate_graded_soft]].
