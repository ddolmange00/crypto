# 최종 통합 구현 플랜 (UNIFIED) — 전략(블루프린트) × 구조(리스트럭처) 합본

> 작성 2026-06-13. 대표님 지시: "블루프린트 잔여 + PIPELINE_RESTRUCTURE 겹쳐서 최종 구현 플랜 세운 뒤 작업".
> 두 권위문서를 **하나의 실행 시퀀스**로 인터리브한다. 충돌 시 — *전략 방향*=BLUEPRINT §0, *코드 구조*=RESTRUCTURE.
> - 전략 SSOT: `TRADING_SYSTEM_REDESIGN_BLUEPRINT.md` §0 (EQS·TrapRisk·MSS·A/B/C·동적청산·대시보드)
> - 구조 SSOT: `PIPELINE_RESTRUCTURE_PLAN.md` (R0 안전망 → R1 청소 → R2 스테이지추출 → R3 dedup → R4 결함 → §7)

---

## 0. 합치는 논리 (왜 이 순서인가)

두 트랙은 같은 hot 파일(executor 1,354줄·bot.py scan 1,288줄·position_monitor 953줄·engine_profile)을 건드린다.
무작정 전략 신기능을 이 덩어리에 더 얹으면 검수 불가가 악화되고, 무작정 리팩터만 하면 돈을 못 번다. 5원칙:

1. **데이터 무결성 먼저.** 모든 observe→enforce 게이트(EQS·regime·eligibility cohort)는 `build_learning_positions`(trade_log close 원장)에 의존. **R4-1 학습원장 구멍**(LLM/event_reducer 청산 미기록)이 이 cohort 를 편향 → 고치기 전엔 어떤 enforce 도 신뢰 불가. = **최우선 선결**.
2. **싼 observe 전략은 격리 블록이라 리팩터 불요** — A1(완료)·A2·B-observe 는 engine_profile observe 블록/신규 analysis 모듈로 독립. 구조작업과 병행하며 cohort 누적.
3. **무거운 신규 빌드(C A/B/C·D 동적청산)는 구조 추출 후에** 깨끗한 패키지(entry/·exits/)로 착지. 덩어리에 안 얹는다.
4. **dedup(R3)은 그것이 가능케 하는 전략(B/D)과 인터리브** — trend primitive→B, RUNNER/trail 통합→D.
5. **enforce 는 forward cohort(n≥30)+/codex-quant 성숙 후. 대시보드(E)+개발경험(§7)은 맨 끝.**

---

## 1. 진행 현황 (DONE / 남은 것)

### BLUEPRINT 전략 트랙
- ✅ P1~P6 코드완료+라이브(zone-style 진입 단일화, MAX_LOSS_R, 차트패턴 13, regime soft, 블리더 정비).
- ✅ **A1 EQS 자리품질 observe**(2026-06-13) — entry_quality_score.py + engine_profile(eqs_rr/eqs_grade/zone_position_in_range) + analyze_eqs_cohort.py. 회귀 4864·Codex S0/S1=0. ⏳라이브=봇 재시작 대기.
- ⏳ A2 Liquidity Trap Risk · B 분봉추세통합/MSS독립 · C A/B/C확률시나리오 · D TP저항구간 · E 대시보드.

### RESTRUCTURE 구조 트랙
- ✅ 계획 수립 + Codex xhigh 구조감사(S0=0, 지적 전부 반영).
- ⏳ R0 안전망 · R1 청소 · R2 스테이지추출 · R3 dedup · R4 결함수정 · §7.

### ⚠️ 합치며 발견한 교차 이슈
- **A1 이 R:R "+1" 추가**: `entry_quality_score.compute_rr` ≡ `setup_quality_gate.compute_rr`(동일 공식). 행동드리프트 0이나 R3 EntryGeometryMetrics 통합 대상(코드 주석 명시 완료).
- **R4-1 이 전략 트랙의 선결**: cohort 편향원 → 아래 U0 최우선.

---

## 2. 통합 실행 시퀀스 (U0 → U6)

### U0 — 토대: 데이터 무결성 + 안전망 + 청소 ⭐최우선
| 단계 | 출처 | 내용 | codex |
|---|---|---|---|
| ✅ **U0-1** | R4-1 | **학습원장 구멍 봉합 완료(2026-06-13)** — exit_accounting.py(SSOT close logger) + action_executor·event_reducer 배선(실체결 기반 partial). 11 테스트(데이터증명 포함) + 회귀 4875 + Codex review+quant S0/S1=0. ⚠️현재 LATENT(예방). 라이브=봇 재시작. | ✅ review+quant 완료 |
| U0-2 | R0-1~3 | 안전망 pin: 진입 5경로×게이트 매트릭스 · cap공식 3사이트 동치 property · 청산 reason 스냅샷. 리팩터 ground truth. | review |
| U0-3 | R1-1~5 | 무위험 청소: dead 모듈(kelly/signal_cooldown/conviction_sizer)·dead 플래그 제거 + env파서/atomic IO 공용화(common/) + 표기버그. 행동변화 0. | optional |
| U0-4 | R3(선행분리) + A1발견 | compute_rr 중복 1차 정리: entry_quality_score.compute_rr 를 entry-RR SSOT 로, setup_quality_gate 위임(None↔0.0 계약). EntryGeometryMetrics 의 씨앗. | review |

### U1 — 싼 observe 전략 마무리 (격리, 리팩터 불요)
| 단계 | 출처 | 내용 |
|---|---|---|
| U1-1 | BP A2 | Liquidity Trap Risk observe — liquidation_map(기존 추정) → 진입위험 0~100(저항코앞 청산클러스터) ctx 기록. A1 과 동형 격리블록. analyze_trap_risk_cohort.py. |
| U1-2 | BP B1 + R3추세 | 분봉 단기추세 *통합* observe — trend_direction_from_candles(primitive 재사용) 로 1m/3m/5m/15m 통합상태. (R3 추세 dedup 와 정합.) |
| U1-3 | BP B2 + R3swing | MSS 독립 observe — trend_reversal._find_pivots(lookahead-safe 재사용) 로 LL/LH→HL/HH 전환 독립라벨. |
| — | | **→ 배치 봇 재시작: A1+A2+B observe 라이브, cohort 누적 시작.** |

### U2 — 스테이지 경계 추출 (검수 단위 = 무거운 빌드 착지장)
| 단계 | 출처 | 내용 | codex |
|---|---|---|---|
| U2-A | R2-A | 관찰 스테이지 `engine/pipeline/observation.py`(ScanRuntime 계약 명문화 선행) + 엔진풀 빌더 SSOT(bot/main 드리프트 해소). | review |
| U2-B | R2-B | 진입 스테이지 `engine/execution/entry/`(quality_gates/guards/seq_gate/sl_resolve/sizing/submit) + **EntryGeometryMetrics**(R:R 4중+1 최종 통합=U0-4 완성). | **전구간 review** |
| U2-C | R2-C | 관리 스테이지 `engine/execution/exits/`(decision/sl_mutation/execution/accounting/llm) + U0-1 helper 를 accounting/ 승격. | review+safety |

### U3 — dedup × 그것이 가능케 하는 전략 (인터리브)
| 단계 | 출처 | 내용 |
|---|---|---|
| U3-1 | R3 regime/trend | regime 6경로 `engine/regime/` 결집+rename(이동, byte-identical) · trend primitive 표준화 → **BP B(분봉/MSS) 깨끗이 확장**. |
| U3-2 | R3 RUNNER/trail | RUNNER 상태/행동자격 분리(classify_runner_state SSOT) + pre-TP 트레일 2벌 병합(golden test 선행) → **BP D(동적청산) 토대**. |
| U3-3 | R3 indicators | 인디케이터 단일 패키지(EMA-init·가짜 wilder ATR·swing repaint 수치diff 명시, 모듈별 분리커밋). **중~고위험.** |
| U3-4 | R3 rvol/RS/news/swing | rvol 버킷 정본 · RS per-TF 흡수 · news_feed 일원화 · swing 우측확정 표준. |

### U4 — 무거운 신규 전략 (깨끗한 구조로)
| 단계 | 출처 | 내용 | codex |
|---|---|---|---|
| U4-1 | BP C | **A/B/C 확률 시나리오 엔진**(지지반등/유동성스윕/붕괴 + 실시간 확률 갱신) — 최대 신규작업. entry/scenario 구조로. | review+quant |
| U4-2 | BP D | TP 저항구간 동적 enforce + SL 눌림목 트레일 정교화 → exits/ 구조로. | review+safety |

### U5 — enforce 게이트 (forward cohort 성숙 후, n≥30 + /codex-quant)
- EQS poor 차단 · Trap Risk size↓/보류 · regime/eligibility verdict · MSS 방향 soft-prior. 각 cohort 근거 + Codex 후 개별 활성.

### U6 — 대시보드 + 개발경험 (맨 끝)
| 단계 | 출처 | 내용 |
|---|---|---|
| U6-1 | BP E | 대시보드: A/B/C확률·EQS·TrapRisk·EV·건강도·추매/손절예정 surface + BTC멀티TF/메이저알트칸 + 엔진인벤토리→상세진단 이동. |
| U6-2 | §7 | GateChain 선언화 · observe 평면(engine/observe/) · /review-entry|exits|observation 슬래시 · 단계간 계약 dataclass · 플래그 *_MODE 수렴. |

---

## 3. 검증 게이트 (불변)
- 매 단계: 회귀 전수 PASS + codex_required(executor/risk/청산/학습/사이징) `/codex-review`|`/codex-safety`, 인디케이터·학습 인접 `/codex-quant` 병행. S0/S1 채택 잔존 시 완료 금지.
- 행동무변경 리팩터(U0-2/3, U2, U3 이동분) = git revert 롤백(플래그 불요). 행동변경(U0-1, U1, U4, U5) = 플래그.
- 실거래 차단·kill_switch chokepoint(evaluate_order 단일관문) 구조 절대 유지.

## 3.9 진행 현황 (2026-06-13 자율 /loop)

**✅ 완료 (build-complete + 라이브 + Codex S0/S1=0 + 회귀 4888):**
- U0-1 R4-1 학습원장 봉합 · U0-3 안전청소(dead 2모듈)
- A1 EQS · A2 Liquidity Trap Risk · B1 분봉추세통합 · B2 MSS · C A/B/C 확률시나리오 (전부 observe·라이브·cohort 누적중)
- D observe(tp_vs_structure·승격 기존 확인) · E 대시보드(crypto observe_panel + V3 렌더 카드)

**⏳ 남은 것 (자율 불가 — 사유별):**
- U5 enforce (EQS/Trap/MSS/regime/eligibility → 게이트): **forward cohort n≥30 데이터 누적 후**(시간문제, 라이브 누적중). cohort 분석기 전부 준비됨.
- U0-2 안전망: ✅ cap 동작 pin(tests/test_cap_binding_pin.py 4개, per-order/single-symbol/baseline/loose) — **R4-5 비대칭 실증**(single-symbol cap=clip 아닌 BLOCK, _position_size 미적용). ⏳ 남은 R0=exit-reason 스냅샷·path×gate 매트릭스. → 이후 U2 스테이지추출(methodical: 행동보존+회귀+Codex per step).
- R4-5(single-symbol clip 전환): behavior 변경(blocked→fill)=codex_required·신중 → pin 락 후 R2-B sizing 통합 시 처리.
- U0-4 compute_rr / kelly.py 정리: → R3 EntryGeometryMetrics.
- E 레이아웃 reorg(엔진인벤토리 이동) + V3 시각검증: 대표님 환경(fastapi/9101) + UX 피드백.

## 4. 즉시 다음 = U0-1 (학습원장 봉합) ✅ 완료
근거: A1/regime/eligibility 등 *이미 누적 중인 forward cohort 가 LLM/event_reducer 청산 누락으로 편향*되어 있으면, 이번 갈아엎기의 핵심인 "observe 로 측정→enforce" 의사결정 전체가 오염된다. = 토대. codex_required(학습=최고위험, review+quant 둘 다).
