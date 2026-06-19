# 2026-06-04 place_protective_orders write-back race 가드 (IMP-PWBG)

## Scope

`engine/execute/execution/binance_virtual.py` 의 `place_protective_orders()` REST 후 metadata write-back race 강건화. 2026-06-04 codex-safety 감사가 지적한 **pre-existing S1**(SL 후퇴)이며, 같은 날 같은 함수의 (a) S2 metadata-write race 수정, (b) S1 orphan-cancel(다른 세션 동시 진행)과 **분리된 항목**. 제약: 실거래(mainnet) 완전 차단 불가침, testnet/binance_virtual·paper 전용.

## 핵심 결론

write-back race 가드 완료(단일 플래그 `CRYPTO_PROTECTIVE_WRITEBACK_GUARD_ENABLED`, default ON). **Codex safety 2라운드(xhigh) 게이트 통과 — place_protective_orders 자체 채택 S0/S1 잔존 0건.** 감사 중 발견한 추가 항목 3건은 분류 후 처리:
- finding 7(S2, TP1 clobber) + finding 6(S2, persistence) → **같은 함수 → 즉시 동시 수정**.
- finding 4(S1, action_executor add-on post-call 후퇴) → **다른 모듈 → 별건 task 분리**(spawn).

## 근본 원인 (0-A 선행 — 실코드 확인)

broker `positions` getter 는 공유 mutable `Position` 을 반환하고, `position_monitor.py`(breakeven_r/chandelier/pre_tp_profit_trail/`style_manager.promote_to_swing`) 와 `action_executor.py` 가 그 객체 필드를 in-place 변이한다. `place_protective_orders` 는 REST 발주를 `_position_guard()` **밖**에서 수행(monitor SL 집행 무차단 설계) → REST in-flight 동안 monitor 가 같은 객체의 `stop_loss`/`take_profit_1` 을 바꿀 수 있다. 재-guard write-back(`if current is position:`)이 **무조건** 덮어쓰면:
- **SL(S1)**: monitor 가 보호방향으로 tighten 한 SL 을 발주 시점의 느슨한 값으로 **후퇴**(LONG 하향/SHORT 상향) = 리스크 증가.
- **TP1(S2)**: `promote_to_swing` 등이 re-anchor 한 TP1 을 **clobber**(목표/부분익절 계획 훼손, 리스크 아님).

검증 사실:
- 신규 진입 Position 은 `stop_loss=request.stop_loss`/`take_profit_1=request.take_profit` 로 생성(`_apply`) → write-back 시 `current==pending`(equal) → 기존 동작 보존 필요.
- `position_monitor.py` 에 `_save_positions` 호출 없음 → monitor SL tighten 은 자체 디스크 영속 경로가 없음(finding 6 의 근거).
- 정당한 SL 확대 경로 없음(모든 진입/추매 no-retreat 의도; `promote_to_swing` 의 SL 확대는 프로젝트가 P0 위반으로 간주 — PHASE_STATUS 2026-05-26).

## 변경 (`engine/execute/execution/binance_virtual.py`)

### 신규 헬퍼
- `is_protective_writeback_guard_enabled()` — env `CRYPTO_PROTECTIVE_WRITEBACK_GUARD_ENABLED`, default ON. 단일 플래그가 SL no-retreat + TP no-clobber 를 함께 가드(효과분리/롤백).
- `_protective_sl_write_allowed(side, current_stop, pending_stop)` — 순수 side-aware no-retreat 판정. None/비정상(≤0/NaN) → 허용(최초 세팅), LONG `pending≥cur` / SHORT `pending≤cur` 허용, 후퇴면 False. 기존 표준(`breakeven_r.ratchet_breakeven_stop`, `action_executor` add-on `sl_retreat_blocked`)과 동일 의미.

### write-back 블록
- 첫 guard 에 `snap_tp = position.take_profit_1` 스냅샷 추가(TP re-anchor 감지 기준).
- **SL**: `not guard_on or _protective_sl_write_allowed(...)` 일 때만 write. 후퇴면 skip(더 타이트한 기존값 유지) **+ `metadata_written=True` 로 현재 authoritative SL 을 영속**(finding 6: 재시작 restore 갭 차단).
- **TP1**: `not guard_on or current.take_profit_1 == snap_tp`(REST 중 미변경) 일 때만 write. re-anchor 감지 시 skip(finding 7: clobber 차단).
- flag OFF → 두 경로 모두 기존 무조건 덮어쓰기로 정확히 롤백.
- ⚠️ 동시 세션의 orphan-cancel(`else:` 분기, `_cancel_orphan_protective_orders`)과 텍스트·로직 분리 — `metadata_written`/`orphan_cancel_needed` 상호배타 유지(codex 확인).

## 회귀 테스트 (`tests/test_imp_a2_limit_and_native_protection.py`, 신규 8건)

1. LONG 후퇴 차단(REST 중 99000→99500 tighten 유지)
2. SHORT 후퇴 차단(101000→100500 tighten 유지)
3. 최초 세팅 허용(stop_loss=None → write)
4. 보호방향 이동 허용(98000→99000 write)
5. flag OFF 롤백(후퇴 발생 확인)
6. persist-on-skip(skip 시 `_save_positions_to_disk` 호출 spy)
7. TP1 no-clobber(REST 중 101000→102000 re-anchor 유지)
8. TP1 미변경 시 정상 write-back

**전체 회귀**: `python3 -m pytest tests/ -p no:cacheprovider` → **3297 passed, 0 failed (exit 0)**. (동시 세션의 binance_virtual.py·테스트 편집 중 일부 런이 flaky 했으나, 양측 settle 후 전체 green 재확인.)

## Codex 검수 (safety, xhigh 2라운드 — §9)

- **Role/goal**: 독립 2차 모델(gpt-5.5) 적대검증 — 1R 원본 진단, 2R 수정 검증.
- **Inspected scope**: binance_virtual(place_protective_orders/_protective_sl_write_allowed/_apply), breakeven_r, action_executor, position_monitor, style_manager, config/settings(실거래 차단 불변식).
- **Findings (S등급 × accepted/rejected/uncertain)**:
  - S0: **rejected** — mainnet leak/kill bypass/lookahead 없음(보호주문 reduce-only, URL allowlist/mode guard 유지).
  - S1(방향/None처리/fresh-entry/상호배타): **rejected** — 내 SL no-retreat 로직 정상(실코드 대조).
  - S1 **accepted** — `action_executor.py:531` add-on post-call `position.stop_loss=stop_loss` 무가드 → 같은 클래스 후퇴 벡터(별 모듈). → **별건 spawn**.
  - S2 **accepted** ×2 — finding 6(persistence)·finding 7(TP1 clobber, 내 초기 주석 "monitor 미변이"가 오류였음 — `promote_to_swing`→`style_manager:124` 변이 확인). → **즉시 수정**.
  - 2R: A/B/C(snap_tp·persist-on-skip·flag 통합) 전부 clean, 새 S0/S1/S2/S3 없음.
- **S0/S1 미해소 잔존**: place_protective_orders 자체 0건(게이트 통과). action_executor S1 은 별건 추적.
- **Recommendation**: apply now(place_protective_orders) + defer-to-separate-task(action_executor).

## 별건 / 후속

- **[spawn] action_executor add-on post-call SL 후퇴(S1)** — `action_executor.py:531` 무조건 post-call write 가 broker 호출 중 monitor tighten 을 후퇴시킴. no-retreat 재검사 가드 필요(별 워크트리). codex_required(position_sizing/stop_loss_logic) → 완료 전 /codex-safety.
- **동시 세션(정보)**: 다른 세션이 같은 함수의 orphan-cancel S1(`else:` 분기, `_cancel_orphan_protective_orders` 정밀취소)을 병렬 완료. 진행 중 그 세션의 `tests/test_positions_lock_race.py` orphan 테스트 3건이 헬퍼 미정합으로 일시 실패했으나(본 변경과 무관 — else 분기 로그 확인, 충돌 방지 위해 미수정), 그 세션이 곧 수정 → 최종 `test_positions_lock_race.py` 29 passed. 두 세션 변경이 정합 공존(`metadata_written`/`orphan_cancel_needed` 상호배타, codex 확인).
