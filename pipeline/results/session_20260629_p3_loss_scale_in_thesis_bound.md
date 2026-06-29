# Session 2026-06-29 — P3: 테제-바운드 손실측 scale-in (§b 물타기 일반화 + §6.5 결정트리 배선)

브랜치: feat/entry-gate-score-ensemble. 봇: paper(메인넷-가격 섀도우). 실거래 차단 불변.
설계 SSOT: flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md §b·§6.5 + GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md §6.5.

## 목표
graded-entry §b "물타기 일반화"(테제생존 손실측 scale-in) + §6.5 결정트리 배선 = P3. order-path 최고위험
(마틴게일 차단점). 대표님 비전: "물탔다 바로 손절나면 안 타느니만 못함 / 테제 살아있을 때만 추가 / 무효화 즉시 컷."

## ⭐ 핵심 발견 (구현 전 정밀 진단 — 0-A/0-D)
P2 가 손실측 scale-in *메커니즘*을 이미 구현(resting leg2 @ enter2 구조지지선 + blended-RR B3 + noise B4 +
Σrisk캡). 안티-마틴게일 도리(§b 리서치#1: averaging-down≠scaling-in, scale-in 은 *반드시 사전계획*)상
**P3 는 반응적 물타기 add 를 신설하지 않는다.** 대신 §6.5 결정트리로 *기존 사전계획 leg2 를 거버넌스*한다.

§6.5 트리 현황을 실코드로 매핑(추정 금지):
- ① 테제무효화→CUT: **이미 라이브**(⑤-S4 `position_monitor.py:507`, THESIS_INVALIDATED `_close_full`+continue).
- ② 생존+레벨→scale-in: **이미 라이브**(P2 resting leg2 fill + paper `simulate_resting_fills` orphan-guard
  `paper_broker.py:513` parent 부재/반대방향 same-tick 거부+취소; binance_virtual `evaluate_cancel` parent_flat).
- ③ 헷지: **P4(범위 밖)**. ④ HOLD: 기본.

→ **유일한 진짜 갭(검증)**: 비-SL full-close 의 *eager* leg2 취소 부재. SL-hit 은 `_on_sl_hit_callback` 가
즉시 취소하나, **thesis 무효화·time-stop·disaster·reverse 는 lifecycle 데몬 cancel pass(parent_flat)가
*다음 tick* 에야 정리(lag 창)**. 그 창에서 leg2 가 enter2 도달 시 죽은 테제 고아 fill = 마틴게일(§6.5
불변식#3 "무효화→추가 *영구중단*" 위반). 특히 binance_virtual 은 simulate orphan-guard 가 없어 데몬-lag 전적.

## 변경 (S1 — 핵심 안전 deliverable)
**`bot_app/loops.py` _monitor_loop:**
- SL-hit-only eager 취소(인라인)를 `_eager_cancel_leg2(sym, reason)` **헬퍼로 공통화**(거동 byte-동일 —
  early-return vs 원래 if/elif 둘 다 enabled 게이트). binance_virtual=maker registry cancel REST(testnet),
  paper=`cancel_symbol_resting`(in-memory). lifecycle ON 일 때만(default OFF). 멱등.
- **신규 sweep**: check_and_act 직후·simulate_resting_fills *前* 에 `_flat_after_check = _positions_before −
  positions.keys()` 로 *비-SL full-close* 된 symbol(− `_sl_closed_symbols`) 의 leg2 eager 취소(reason=parent_flat).
  → thesis 무효화 등 모든 full-close 의 데몬-lag 마틴게일 창 제거. simulate 前 실행이라 same-tick paper fill 도 차단.

**`tests/test_p3_loss_scale_in_thesis_bound.py` (신규 5):**
- 반응적 물타기 금지: `evaluate_addon` 손실(R<0) long/short + 본전(R=0) 추가 차단(anti-martingale lock).
- 테제 무효화(parent full-close)→ resting leg2 cross 해도 체결거부+store 정리(고아 차단) + 대조군(생존→정상 fill, 과차단 회귀가드).

## 검수 (order-path 최고위험 — 2-lens REFUTE)
- **자체 inline REFUTE(실코드 대조)**: ①이중취소 멱등(`working_orders_for` 빈→no-op·`cancel_symbol_resting`
  pop→0) ②partial-close false-flat **반증**(paper del 은 qty≤1e-12 *full-close 만*, partial 은 키 유지
  `paper_broker.py:424/467` → sweep 미포함) ③mainnet 누수 0(`_client`=testnet, cancel=노출제거지 신규주문 아님)
  ④신규오픈 끼임 없음(_positions_before~check_and_act 사이 opens 0) ⑤SL-hit 거동 보존 ⑥cancel 실패 시
  lifecycle 데몬 parent_flat backstop(`pending_maker_cancel.py:57`).
- **모델-독립(indie-review deepseek-r1:7b, 오프라인)**: S1 1건(partial-close 오취소 우려) → **rejected**
  (모델이 set-difference 를 partial 포함으로 오독; ②에서 실코드 반증). 모델 스스로 추론력<gpt-5.5 명시.
- **Claude 다관점(context-독립)**: 1차(safety+quant general) 네트워크 끊김(대표님 노트북 이동)으로 600s
  워치독 stall. 네트워크 복구 후 **safety-reviewer S0-집중 재수행 완료 → S0=0**(real_money_leak·policy_break·
  lookahead 3종 전부 file:line 반증: `_client`=testnet, cancel=DELETE(신규주문 아님)·노출제거지 생성 아님·
  past/present 스냅샷만). "본 변경부 자체 차단 사유 없음."
- **정직 한계**: Codex 종료(자급체계). Claude multi-lens 네트워크로 부분완료 → inline+indie 로 보강.
  변경이 *cancel(노출제거)* 경로라 S0 표면 협소(신규주문 아님).

## 검증
- **pytest**: 신규 P3 lock 5 PASS. 직접영향군(imp088_pyramiding·paper_resting_limit·pending_maker_cancel·p3) 54 PASS.
- **전 suite**: 본 변경 **신규 실패 0**. 잔여 4 실패는 전부 본 변경과 무관:
  - `test_active_env_has_no_disallowed_crypto_toggles` = P2 가 .env 에 켠 섀도우 4플래그(LIMIT/PAPER_RESTING/
    LIFECYCLE) governance 미반영(P2 artifact, .env 미터치 — P2 follow-up).
  - ladder_execute/maker_registry/singleton = full-suite 순서/동시성 flake(격리 실행 시 PASS, [[project_concurrent_writers_tests]]).
- import OK(`bot_app.loops`).

## 결론
P3 = §6.5 트리를 *신규 엔진 없이* 기존 자산(⑤-S4 cut + P2 orphan-guard/blended-RR + 신규 eager-cancel sweep)
의 거버넌스 레이어로 실현. **손실측 scale-in = 사전계획 resting leg2 로만, 반응적 물타기 영구금지**(anti-martingale).
데몬-lag 마틴게일 창 제거가 net-new 안전 deliverable.

## 잔여 / 다음
- (P2 follow-up) .env governance allowlist: 섀도우 4플래그 정당활성 반영 or test 갱신.
- (완료) Claude safety lens S0=0 재수행 완료. 최고위험 S0 cross(ChatGPT-웹 수동)는 대표님 판단 — 변경이
  cancel(노출제거) 경로라 S0 표면 협소.
- **P4**(graded §c) = 이벤트-스코프 부분 델타헷지(발동 AND조건·HR·unwind 트리거·안티트랩) + §d style 차등.
- Stage-2: blended RR_min/테이퍼/k/add캡 실데이터 cohort 정합.
