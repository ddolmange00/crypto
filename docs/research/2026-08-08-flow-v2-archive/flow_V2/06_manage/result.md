---
type: result
status: complete
updated: 2026-07-12
campaign: trade-rebuild Wave 3
component: manage
---

# Wave 3 — 06_manage 완료 기록

> 슬라이스 판정·근거 = plan.md(행별 ✅) · 실측 = research.md §A~§D. 살아있는 설계 = trade/manage/DESIGN.md.

## 완료된 모습

- **구조**: 관리층 21모듈 trade/manage/ 수렴(M-A 위성 18 + M-B position_monitor·preset_safety, execute shim 16종+engine/manage/ 트리 소멸).
- **거동**: M-B — check_and_act 25단계 → **classify_state(SEED/PROOF/TREND_ALIVE/EXHAUSTION) 단일 SSOT** 상태기계(RUNNER/EXHAUSTION 5곳 중복 판정 삭제 = same-tick 모순 구조적 봉합, peak-feed 커플링 해소, 유효 게이트 순서 byte-identical). M-E — 승격 진입 태그(entry_trade_style) 생산·영속(오귀속 4건 실증). M-D — 되돌림 트리거 이원화 제거(dead 키·DEPRECATED 청산).
- **판정 종결(거동 0)**: M-C floor 상향 기각(반사실 백테 — 전 후보 EV band 0 관통) · M-B2 게이트 재제한 기각/no-op(giveback 한정 = −EV 보호 공백).

## 커밋 사슬 (2026-07-12)

8812da5(M-A) → 3ef9277(M-B) → d1c9d90(M-E) → d52f4a4(M-D) — E8/M-F 마감 배치 별도.

## 검증 기록 (출력 실측)

- **⭐골든마스터 패리티**: 260 합성 생애주기(19 아키타입×side×style×4심볼, 결정론 시드) — M-B 교체 **260/260 PASS × 3체크포인트**(in-place 재구축/이주/전체 체인). 기준 = broker submit 시퀀스·틱말 SL/TP/플래그 15필드(round8)·actions_norm. 하니스 = scratchpad/mb_golden/(재실행 명령 포함).
- **pytest**: 매 슬라이스 전체 스위트 — M-A 6390(−12=dead 테스트) · M-B 6489 · M-E 6500(신규 pin 11) · M-D 6500, 전부 실제 EXIT=0(coder+lead 독립).
- **오프라인 백테(교체/기각 전)**: M-C = 251포지션×1m klines 전량(판정불가 0)·모델 충실도 81.7%/총량 2% · M-B2 = 발동 이력 전수(giveback 36·early_loss_cut 10·상태 재구성 31/31) + 반사실 델타.
- **safety_invariant_check PASS**(M-B 신경로 배선) · M1~M14 매핑 표(3ef9277).

## 반증·정정 (이 wave 3건)

1. **M-C(min_sl_pct floor) 기각** — 백서 06의 "손익비대칭 근본 레버"가 반사실에서 순손실(승자축소 산술확정·패자 2/3 방향오류). fee 축은 04 cost_R·selectivity로 이관.
2. **M-B2(상태별 게이트 재제한) 기각/no-op** — 백서 4상태 의사코드의 재제한 부분은 −EV(giveback) 또는 이미 성립. 상태기계의 실가치 = 판정 SSOT·모순 봉합.
3. **M-D "%-키 배선" 기각** — R-좌표 되돌림 판정이 이미 정본, 배선은 이원화.

## 잔여 (배정 완료)

DESIGN.md "잔여 게이트" 표 = SSOT. 핵심: ATR wider-of-two 트레일 후보(오프라인 검증 대기)·tp_downward 저널 스탬프·승격 태그 읽기 소비(Wave 4)·leg2 체결확정 게이트(Wave 4/5)·물타기/헤지 보류(백서 §2-4-6).

## B-BE + B-SW (2026-07-14)

**B-BE ✅:** `should_move_to_breakeven`/`apply_breakeven_r` 에 conviction 인자 · θ/extra_R env · position_monitor 15m conviction 주입.
**B-SW ✅ (2026-07-14 residual 봉합):**
- enter1 `scenario_min_sl_style_scale` (swing 1.35×) — 타이트 도면 reject(SL 고립 확대 아님)
- **잔여 버그 수정:** enter2 glue 가 style scale 을 상속 → swing 정상 2-leg 과다 drop → `scenario_enter2_glue_floor`(**base noise only**) 분리
- leg2 창 style-aware(scalp30/day120/swing720) · B3: tight=레벨무효화 archetype only(sweep/breakout-retest; swing force-deep default OFF)
- 라이브 빈도(n≥50) = Stage-2 관측(코드 잔여 아님)
**Stage-2:** `scripts/analysis/paper_stage2_metrics.py` — WR/style 요약 · n≥50 전 D-EV 대기.

## B-0 + B-TR 재검증 마감 (2026-07-14)

**B-0 ✅ (방식 개편=코드 교체, env 토글 아님):**
1. persona SL 조임금지 — `CRYPTO_PERSONA_SL_WIDEN_ONLY` 토글 **부재**(고정 거동).
2. pre-TP 트레일 ATR mark-추종 **삭제** → `compute_structural_trail_candidate`(스윙∓ATR버퍼).
3. Kelly scout 나선 **삭제** + `CRYPTO_SIZE_SCALE` 파라미터 노브(하드 캡 불변).
+ conviction 구식 복원 토글 삭제 재확인: `*_MSS_DEFER_ENABLED` / `*_CONVICTION_PARTIAL_ENABLED` 함수·소비 0(θ/K 튜닝 env만 존치).

**B-TR ✅:** `pre_tp_profit_trail` → structural · candles 15m 공급. post-TP1=chandelier A'.

**B-WOT ✅ (2026-07-14 offline→wire):**
- pure SSOT: `compute_atr_peak_trail_candidate` · `select_wider_of_two_trail` · `compute_wider_of_two_trail_candidate` (`trade/levels/stops.py`)
- offline: `scripts/analysis/pre_tp_wot_offline.py` paper n=60 — wot mean −0.1145R ≥ struct −0.1162R (Δ+0.0018R) · improves 5 / worsens 3 → **verdict=wire**
- live: pre_tp 가 wider(structure, peak-ATR) · 구조 불가 시 peak-ATR 백업 · mult env `CRYPTO_PRE_TP_WOT_ATR_MULT`(2.0)/`_SWING`(3.0)
- 구 mark-follow 단독 재도입 아님

**검증(2026-07-14):** pre_tp/trail_defer/manage_conviction/partial/BE/B-SW/chandelier/structural_stop/position_thesis 교차 스위트 PASS.

## B-PYR + B-PRO (2026-07-14)

**B-PYR ✅ (로직 이미 라이브 · 표시 잔여 봉합):**
- 결정 SSOT=`evaluate_addon` (수익 R · trend · news 악재 veto · rebound · conviction · persona · SL-raise · total cap) · ADDON default ON
- residual: `commands_state` 가 dead `swing_pyramid_profit_pct` 로 "+1%·스윙 후만" 표시 → `describe_addon_status`/`next_addon_r_trigger` 로 R-SSOT 정합
- settings `swing_pyramid_*` = deprecated(validation 잔존, 실 소비 0)

**B-PRO ✅ (로직 이미 라이브 · 표시 정합):**
- `check_promotion`: profit% · entry_score 타점 · trend flip · conviction · secure floor
- `promote_to_swing`: entry_trade_style 보존 · no-retreat · BE floor
- residual: 포지션 카드 DAY 미표시·진입태그 누락 → commands_state 정합
