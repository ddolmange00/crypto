---
type: design
status: active
updated: 2026-07-12
component: manage
campaign: trade-rebuild Wave 3
basis: [whitepaper/06_manage.md(+정오표), flow_V2/06_manage/research.md, flow_V2/06_manage/plan.md]
---

# trade/manage — 살아있는 설계 (living map)

> **이 폴더가 답하는 유일 질문:** "보유 포지션을 5초마다 **어떤 상태로 분류하고, 그 상태에 맞는 SL/TP·트레일·승격·부분청산·컷을 어떤 단일 경로로 집행하나**?"
> 이론·문헌 = 백서 06(+말미 정오표) · 조사·판정 = flow_V2/06_manage/{research,plan}.md.

## 데이터 흐름 (Wave 3 M-B 이후)

```
bot_app/loops.py (5초) → position_monitor.check_and_act (trade/manage/position_monitor.py)
  ── 불변 안전층(상태 무관·최우선) ──
  MAX_LOSS_R 백스톱(2.5R, kill 위) → should_block_exit(ALL_BLOCK protective SL carve-out)
  → thesis invalidation → structural SL backstop(no-retreat 좌표만)
  ── 전제 ──
  favorable_r/MFE peak 산출(⭐triple_barrier 게이트 밖 — peak-feed 커플링 해소)
  → classify_state(trade/manage/lifecycle_state.py) = SEED/PROOF/TREND_ALIVE/EXHAUSTION 단일 SSOT
    (구 5곳 중복 판정 삭제 — same-tick 모순 구조적 불가능. 임계 = CRYPTO_MANAGE_PROOF_R/GIVEBACK_CAP 0.5)
  ── 이벤트·정책(유효 순서 = 구 25단계와 byte-identical, 골든마스터 260/260) ──
  SL/TP1/TP2 절대 이벤트 → BE-R ratchet(멱등) → 상태 주입 라우팅(ats·tp_downward·trail_defer)
  → early_loss_cut(구조상 SEED/PROOF에서만 발동 가능) → giveback(상태무관 — M-B2 실측 판정)
  → TIME_STOP(이익러너 부분전환 W2) → 승격(entry_trade_style 보존, M-E) → 불타기(R-트리거 SSOT, M-D)
  → TP1前 구조 트레일 / TP1後 Chandelier(SL write 전부 update_position_sl_ratchet → set_stop_loss no-retreat)
  ── 발주 ──
  _close_full/_close_partial/_pyramid_add → submit_order_with_risk_gate(유일 경로, 증액=리스크 재통과)
```

## 구성 (21 모듈 — M-A/M-B 이주 완료)

- **position_monitor.py**(오케스트레이터) · **lifecycle_state.py**(⭐상태 SSOT, M-B 신설) · preset_safety.py(진단).
- 위성 18: triple_barrier·adaptive_time_stop·breakeven_r(compute_r_multiple=R 좌표 SSOT)·chandelier_stop(update_position_sl_ratchet=SL write 단일 경로)·style_manager(승격+entry_trade_style)·pyramiding_engine(R-트리거 되돌림 SSOT)·early_loss_cut·tp_downward·pre_tp_{profit_trail,giveback,trail_defer}·dynamic_tp_reanchor·partial_exit·stop_tighten_guard·persona_classifier·exit_route_prior·reverse_exit·position_adopter.
- **잔류(경계):** boot re-arm·leg2 re-arm(risk/execute — 06으로 끌어오면 재시작 STOP 공백)·set_stop_loss(base.py)·risk_submit·btc_fast_sl·external_close_accounting(execute)·trade_logger·ainc LLM(learn).
- 봉합 자국 M1~M14 = research §B-2(골든마스터가 기계 증명·매핑 표 = M-B 커밋 3ef9277).

## 정직 기록 (반증·판정 — load-bearing 금지분)

- **M-C 기각(반사실 백테)**: min_sl_pct floor 상향(0.35~0.70%)은 전 후보 EV band 0 관통 — 승자축소 산술확정·패자 2/3=방향오류(stop-hunt 아님)·fee 꼬리 압축 이득 < 승자 과세. fee 축의 정합 레버 = 진입 selectivity(04 cost_R). floor 재론 금지(데이터 갱신 전).
- **M-B2 판정**: 백서 4상태 의사코드의 게이트 재제한 중 giveback→TREND_ALIVE 한정 = **기각(−EV)** — giveback은 되돌림 발화라 발동 순간 fav<proof(TREND_ALIVE 밖 56~67%)이고 sub-1R 러너의 유일한 이익 floor(억제 시 보호 공백). early_loss_cut·tp_downward 한정 = 이미 구조 성립(no-op). **상태기계의 가치 = 판정 SSOT·모순 봉합이지 게이트 재제한이 아님.**
- **M-D 판정**: 되돌림 트리거는 is_rebound_confirmed(R-좌표 [0.2,1.0]R)가 이미 정본 — %-키 배선은 이원화라 삭제(대표님 "이익 중 되돌림 추가" 규율은 현행으로 충족). 발동 이력 n=2.
- **BE 0.8R(scalp)·max_hold 수치 = 내부 실측 SSOT** — 문헌은 방향(저TF BE 지연·vol_state 적응)만 지지, 수치 덮어쓰기 금지(research §A).
- 골든마스터 하니스 = scratchpad/mb_golden/(260 시나리오·시드 20260712 — harness.py RNG 소비 순서 load-bearing).

## 잔여 게이트

| 항목 | 상태 | 해제 조건 |
|---|---|---|
| pre-TP 구조 트레일 + ATR wider-of-two 백업 | ✅ B-WOT 2026-07-14 | offline n=60 Δ+0.0018R wire · peak-ATR(not mark-follow) |
| tp_downward 발동 저널 부재 | 관측 항목 | 저널 스탬프 추가(값싼 봉합) 후 축적 |
| commands_state 불타기 표시 ≠ 실 R-트리거 | ✅ 2026-07-14 | `describe_addon_status` R-SSOT (구 %-profit·스윙전용 거짓말 제거) |
| swing_pyramid_* settings | S3 deprecated | 실 SSOT=`pyramiding_engine._POLICY` · validation 잔존 only |
| 승격 태그 읽기 소비(재귀속) | 데이터 축적 중(M-E) | Wave 4(07_learn) reconstructor 통일 |
| ENTER_2 전이 체결확정 게이트(leg2-standalone) | S2 defer | Wave 4/5 상태기계 확장(03 defer 표 승계) |
| 물타기 사전계획 leg2·헤지 | 보류 | 08 조율·one-way venue 해소(백서 §2-4-6) |
