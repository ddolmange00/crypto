# #1-body 설계문서 — PYRAMID(불타기) 부활: manage-layer synthetic permission (2026-07-23)

> 대표님 승인 "지금 신중히 refactor 착수 · 설계문서 먼저". add-to-positions 경로 = 캠페인 최고위험.
> net-EV 백스톱·ADD 재승인 안전검사는 이미 존재(아래 §안전). 이 문서대로 구현→3채널 검수.

## 1. 문제 + 중대 발견
- 불타기 사실상 死(add_partial 1/7148). 감사: payoff 0.74·89% 매매 CONT.
- **수수료 게이트 완화는 틀린 레버(물타기)**: ladder.py:121-134 자체 41일 실측 — 평단개선=회계
  아티팩트, **역선택**(rung 체결=thesis 깨질 때, 승률 8-27% vs 미체결 55-85%). PLANNED_LADDER(눌림
  rung)는 완화 금물.
- **올바른 레버 = PYRAMID(승자 add, anti-martingale, grok Concretum ~2× 평균승)**. PYRAMID은 동적
  밴드(`pyramid_add_band` 이미 존재)를 쓰고 fee-gated ladder rung과 무관. 병목 = PYRAMID이 발화
  전제로 `planned_add_leg`(fee-gated ladder leg)를 요구(adds.py:387 공통게이트).

## 2. 설계 — manage-layer synthetic PYRAMID permission (scenario 저장소 무변경 = 저blast)
1. **`PlannedAddLeg.band: Optional[Tuple[float,float]]`**(adds.py:188) — band=None = **permission-only**
   (PYRAMID 자격만, ladder rung 없음). leg_id는 유지(멱등/consumption 키).
2. **`_planned_add_leg`(manage_execution.py:2035)**: scenario에 LegRole.ADD leg 있으면 기존대로
   (band 포함) 반환. **없으면**(fee-gated/미배선) + position.exit_policy.thesis_kind ∈ {MOMENTUM,
   CONTINUATION}(PYRAMID 자격 — MR/scalp 제외, codex) → **permission-only PlannedAddLeg**
   (leg_id=`f"pyramid:{scenario_id}"` 안정 synthetic, band=None) 반환.
3. **adds.py classify_add_situations**: 공통게이트(387)의 `planned_add_leg is None` 유지(permission이
   있으면 non-None). **PLANNED_LADDER는 `band is not None` 추가 요구**(permission-only면 skip —
   눌림 rung은 fee-covered band에만). **PYRAMID은 band 무관 발화**(동적 pyramid_add_band 사용).
4. **service.py `_assemble_augmentation_add_intent`(1045)**: `planned_add_leg is None` 게이트 유지.
   `_add_band_candidate`가 이미 situation별 밴드 결정(LADDER=leg.band·PYRAMID=pyramid_add_band) —
   permission-only(band None)면 LADDER 밴드 후보가 None이라 LADDER는 자연 skip, PYRAMID만 동적밴드로
   조립. leg_id=synthetic로 build_add_intent.
5. **max_fills=1 준수**: 첫 PYRAMID fill 후 synthetic leg_id가 consumed_leg_ids 진입 → 재발화 차단
   (position_version bump도 이중 가드). (Turtle 다중 add는 후속 — 지금은 1 add/plan.)

## 3. 안전 (이미 존재 — 검증 완료)
- **consumption = 멤버십만**(management.py:190 `planned_add_leg_id in consumed_leg_ids`) — scenario
  대조 검증 없음 → synthetic leg_id 안전.
- **ADD 재승인(evaluate_management_intent)이 전부 재검사**: version 일치(192)·protected-position
  (unprotected_position_add 195-197)·**band-clears-stop F3(199-204)**·heat(206-208)·**net-EV**
  (131-136 graduated 셀 `net_r_lcb≤0→deny edge_not_selectable_after_current_cost`)·kill/debt/
  liquidation. ADD는 리스크 증가라 kill에도 차단(exit과 달리).
- 봇 거울·단일 주문경로·실거래 차단 불변. #1-a journal 공존버그(a406344)로 augmentation 저널 복구됨.

## 4. 테스트 계획
- adds.py: permission-only(band None)에서 PLANNED_LADDER skip·PYRAMID 발화(동적밴드). MR은 permission
  미부여(thesis_kind 게이트). fee-covered leg에선 둘 다 기존대로.
- _planned_add_leg: scenario leg 없음+CONT → synthetic permission; +MR → None; scenario leg 있음 → 기존.
- service.py assembly: permission-only+PYRAMID → 동적밴드 add_intent; band None인데 LADDER-only → None.
- E2E: PYRAMID fill 후 consumed → 재발화 차단. band-crosses-stop deny 유지. net-EV deny 유지.

## 5. 검수 계획 (add-to-positions = 최고위험)
- 3채널: safety-auditor(리스크증가·kill/liquidation/band-stop) + quant-reviewer(멱등·consumption·
  net-EV·부호) + grok(모델독립). codex 재교차. S0(실거래누수/kill우회/lookahead)만 차단.
- 페이퍼: PYRAMID 발화율·post-add MAE·즉시 stop-out·gross notional·heat·net-R counterfactual(add vs
  no-add). 무장은 되나 발화 死였던 것이 실제 발화하는지 실측.

## 6. 경계
- 허용: adds.py·manage_execution.py(_planned_add_leg)·service.py(assembly)·tests. scenario 저장소·
  ladder.py(fee 게이트)·effect_store 스키마 **무변경**. #3(net-BE)은 별도.
