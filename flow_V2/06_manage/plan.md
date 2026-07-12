---
type: plan
status: active
updated: 2026-07-12
campaign: trade-rebuild Wave 3
component: manage
basis: [whitepaper/06_manage.md Part2, flow_V2/06_manage/research.md]
---

# Wave 3 — 06_manage 실행 계약 (lead 설계, 2026-07-12)

## 착수 게이트 5줄 (PRINCIPLES §7-1)

- **상위 문제:** 관리 정책이 25단계 순차 게이트에 파편화(RUNNER/EXHAUSTION 판정 5곳 중복 = same-tick 모순·임계 drift 구조적 가능) + 손익비대칭 근본 레버(스톱거리 하한) 미적용 + 관리층이 trade/ 뼈대 밖(engine/manage 5,962 LOC).
- **시스템 계층:** trade/manage/ (execute 상류·learn 하류). 상류 계약 = Position(broker 소유)·5초 루프(bot_app/loops.py), 하류 계약 = submit_order_with_risk_gate 유일 발주·set_stop_loss no-retreat SSOT.
- **공통 계약:** M1~M14 봉합 자국 유실 0(research §B-2) · 청산 3-seam 전부 risk gate 경유 · 증액=리스크 재통과(I6) · SL no-retreat(I7) · kill carve-out(보호 SL만) · R 좌표계 = SL-거리 기반 불변(fee 반영은 04 cost_R 단일 지점 — 교차계약 1).
- **검증 명령:** `python3 -m pytest tests/ -q` EXIT=0 · **과거 포지션 replay 패리티**(같은 입력→같은 집행 액션·SL/TP write 시퀀스, 상태기계 교체의 선행 관문) · 구경로 grep 0 · 거동 변경 = 2-lens REFUTE S0/S1=0.
- **경계(불가침):** boot protective re-arm(binance_virtual:2504)·leg2 re-arm(liquidation_gate:147) = **06으로 끌어오지 않는다**(재시작 STOP 공백 위험, 백서 §1-0) · kill_switch·risk_engine·broker = byte-identical(Wave 5) · trade_logger·ainc LLM = learn(Wave 4).

## 설계 판정 (research가 백서를 보강하는 4점)

1. **M-C 방법론 확정(갭 C)**: min_sl_pct 상향의 배치 규칙 = **과거 승자 MAE 분포 80th percentile**(Sweeney 1996, 4출처 합의 — 유일한 이식 가능 통계 방법). 진단 지표 = 승자 MAE/스톱거리 >85% = 과소타이트 확정(우리 −1.12R 병리 시그니처 일치). 표본 하한 = setup 50건(초기)·80~100건(영구).
2. **pre-TP 구조 트레일 보완 후보(갭 B)**: 구조 레벨·ATR 레벨 중 **wider-of-two 백업 하한**(조기 flip 완화, 다출처 권고) — M-B 상태기계 교체 시 TREND_ALIVE 트레일에 오프라인 검증 후 편입 검토. PSAR 기각.
3. **BE 0.8R·max_hold 정밀치 = 내부 실측 SSOT 유지(갭 A/D)** — 문헌은 방향만 지지, 수치 덮어쓰기 금지. vol_state 적응은 문헌 지지 확보.
4. **peak-feed 커플링 해소(§B-6-7, §3-J)**: peak/favorable_r 산출을 triple_barrier.is_enabled() 게이트 **밖**으로 — OFF 시 손실측 관리(early_loss_cut·giveback·W2) 전멸하는 latent 결합을 상태기계 교체(M-B)에서 원천 제거(peak 산출 = classify_state 전제라 자연 해소).

## 슬라이스 (도리 B — 검증 완료 후 전면 교체)

| # | 작업 | 성격 | 오프라인 검증(교체 전) |
|---|---|---|---|
| **M-A** ✅8812da5 | 위성 18모듈 이주 → `trade/manage/`(AST-identical) + legacy shim 4종 삭제(persona_classifier·stop_tighten_guard·reverse_exit·position_adopter) + 테스트 shim 경로 통일 + dead 청산(apply_partial_tp1 hot-path dead·check_pyramid DEPRECATED — 후자 삭제는 M-D 배선과 동일 슬라이스에서 조율) | 구조 | pytest 전체 + import + 구경로 grep 0 + AST 대조 |
| **M-B** ✅3ef9277 | 백서 §2-4-1: check_and_act 25단계 → **4상태 상태기계 전면 교체** + position_monitor 이주 → trade/manage/. `classify_state` = RUNNER/EXHAUSTION 단일 SSOT(5곳 중복 삭제) + peak-feed 커플링 해소(판정 4) + M1~M14 보존 체크리스트 + 트레일=TP1 이벤트 직교 축 | 거동(최대·최고위험) | **과거 포지션 replay 패리티**(액션·SL/TP write 시퀀스) + same-tick 모순 제거 확인 + 2-lens REFUTE + grok 가산 |
| **M-C** | ~~min 스톱거리 하한 상향~~ → **기각 확정(2026-07-12 오프라인 반사실 백테, research §C-2)**: 전 floor 후보 EV band 0 관통·승자축소 산술확정·패자 2/3=방향오류. 잔여 작업 = 백서 06 §2-3/§2-4-2 정오표 + fee 축은 **04 E3(cost_R·fee_edge 통합)로 이관** + maker 라우팅 보완축만 별도 판정(관측 데이터 축적 후) | 기각 기록 | ✅ 완료(1부+2부 백테, 게이트 정상 작동 = S8 전례) — 대표님 승인 게이트 불요(채택이 아닌 기각) |
| **M-B2** ✅판정 종결(거동 변경 0) | **오프라인 백테 판정(2026-07-12)**: ①giveback→TREND_ALIVE 한정 = **기각(−EV)** — 반사실 −0.31~−0.37R/포지션(23 영향, 로버스트 변형 포함): giveback은 되돌림 발화라 발동 순간 fav<proof(56~67%가 TREND_ALIVE 밖)이고 억제 대상=peak 0.6~0.85R sub-러너의 **유일한 이익 floor**(tp_downward는 fav≥1.0R 요구로 보상 불가 = 보호 공백). 현행 상태무관 발화 유지 ②early_loss_cut→SEED/PROOF = **무효 no-op**(predicate가 peak<0.1R 강제 → 구조적으로 발동 불가 밖, 라이브 10/10 확인) ③tp_downward→EXHAUSTION = **무효 no-op**(M-B runner 주입+fav≥1.0R로 이미 배선). 백서 §2-3 정오표 대상(M-F). tp_downward 발동 이력 저널 부재 = 관측 항목 등록. 스크립트=scratchpad/mb2_*.py | 판정 기록 | ✅ 반사실 백테(klines 1m)+상태 재구성 31/31 |
| **M-D** ✅d52f4a4(판정 b=삭제) | is_rebound_confirmed가 이미 R-좌표 되돌림 깊이[0.2R,1.0R] 판정(대표님 규율 충족) → %-키 배선=이원화 기각. dead 키(pullback_pct)+check_pyramid(DEPRECATED)+테스트 7건 청산, scan·monitor=evaluate_addon 단일 SSOT 확인. 런타임 byte-identical(발동 이력 n=2). defer: leg1/2_qty_pct validation-only(S3)·commands_state 표시 불일치(S2)·백서 §2-4-3 정오(M-F) | 판정+정리 | ✅ 발동 이력 전수(n=2)+grep 0 |
| **M-E** | 백서 §2-4-4: 승격 진입 태그 보존 필드(entry_trade_style) — SCALP→승격 오귀속 제거(§3-J) | 거동(소) | 과거 코호트 오프라인 재귀속 검증 |
| **M-F** | trade/manage/DESIGN.md(living map) + SYSTEM_FLOW_MAP·structure.md 드리프트 해소(백서 §2-4-5) + flow_V2 README 갱신 | 문서 | 검수 |

- **보류 유지(백서 §2-4-6):** 물타기 사전계획 leg2(08_risk duplicate guard carve-out 조율 후) · 헤지(one-way venue 해소 후).
- **entry(04)와의 순서:** 구조 슬라이스는 E1(entry 위성) → M-A(manage 위성) → E2(executor 절단) → M-B(상태기계) 순 직렬(공유 소비처 import 충돌 방지 — scan_helpers·executor가 양쪽 모듈 소비). 거동 슬라이스(E3~·M-C~)는 각자 오프라인 검증 완료 순으로 독립 진행. M-C는 E3(cost_R)와 fee 반영 지점이 겹치지 않음을 계약으로 고정(cost_R=EV 항·min_sl_pct=스톱 거리 — R 좌표계 불변).
- **일시정지 조건:** S0 · M-B replay 패리티 발산 설명 불가 · M-C 대표님 승인 대기 · 같은 blocker 3연속.
