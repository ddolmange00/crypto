# 2026-06-04 ADD_PARTIAL post-call SL write-back 후퇴 가드 (IMP-ADDON-SLWB)

## Scope

`engine/learn/ai_native/action_executor.py` 의 ADD_PARTIAL(추매) 핸들러 post-call SL write-back 후퇴(TOCTOU) 강건화. 2026-06-04 codex-safety 감사가 지적한 **S1**(`action_executor.py:531` 무가드 post-call write)이며, 같은 날 완료된 `binance_virtual.py` `place_protective_orders` 의 write-back no-retreat 수정(IMP-PWBG, `session_20260604_protective_writeback_no_retreat.md` line 57·65)이 **별건으로 spawn 한 항목**이다(다른 모듈·다른 함수, 동일 클래스의 retreat 벡터). 제약: 실거래(mainnet) 완전 차단 불가침, testnet/binance_virtual·paper 전용. **수정 범위 = action_executor.py 단일 파일**(binance_virtual.py 미수정 — 동시 세션 편집 중).

## 핵심 결론

post-call SL write-back no-retreat 가드 완료(단일 플래그 `CRYPTO_ADDON_SL_WRITEBACK_GUARD_ENABLED`, default ON). **Codex safety 2라운드(xhigh) 게이트 통과 — 채택 S0/S1 잔존 0건.** 감사 발견 4건 처리:
- finding #2(S2 frozen stale SL)·#3(S2 import 의존/계층 결합)·#4(S2 no-new_sl stale SL) → **즉시 수정**.
- finding #1(S1 후보, check↔write 비원자성) → **S2/defer 재분류**(Codex 동의). 공유 mutable Position 설계 전반의 기존 속성 → 별건 task 분리(spawn).

## 근본 원인 (0-A 선행 — 실코드 확인)

broker `positions` getter 는 공유 mutable `Position` 을 반환하고(`binance_virtual.py:1296-1300`), `position_monitor.py` 가 별도 daemon 스레드(`bot.py:4090`)에서 같은 객체의 `stop_loss` 를 보호방향 ratchet 한다:
- breakeven_r → `position_monitor.py:611` (`ratchet_breakeven_stop`, LONG max/SHORT min = no-retreat)
- chandelier → `:763` (`update_position_sl_ratchet`, 단방향 ratchet)
- pre_tp_profit_trail → `:418` (`update_position_sl_ratchet`, ratchet-only)

ADD_PARTIAL 의 pre-call no-retreat 검사(`action_executor.py` add-on `sl_retreat_blocked`, ~499-504)는 `_call_broker` REST 창 **전** 스냅샷 기준. REST in-flight(네트워크 I/O = GIL 해제, 수백 ms) 동안 monitor 가 SL 을 T(더 타이트)로 ratchet 해도, 기존 line 531 `position.stop_loss = stop_loss` 가 pre-call 값 R(느슨)을 **무조건** 되써 **T→R 후퇴**(LONG 하향/SHORT 상향) = 리스크 증가.

검증 사실:
- monitor SL 변이 4경로 중 breakeven/chandelier/pre_tp 는 보호방향 ratchet only. `promote_to_swing`(`style_manager.py:124`)만 SL 확대(scalp→swing) — 프로젝트가 P0 위반으로 간주(PHASE_STATUS 2026-05-26). 가드는 확대값을 보존하지 않고 add-on 타이트 SL 로 덮어 P0 정책과 정합(Codex 축 C PASS).
- TIGHTEN_SL(`action_executor.py:359`)은 검사(346-355)-write(359) 사이 broker 호출 없음 → 동일 REST TOCTOU 부재(Codex 축 F PASS).

## 변경 (`engine/learn/ai_native/action_executor.py` 단일 파일)

### 신규 헬퍼/플래그
- `is_addon_sl_writeback_guard_enabled()` — env `CRYPTO_ADDON_SL_WRITEBACK_GUARD_ENABLED`, default ON. IMP-PWBG 의 `CRYPTO_PROTECTIVE_WRITEBACK_GUARD_ENABLED`(다른 모듈·다른 함수)와 분리 — 효과분리/롤백(단일 IMP=단일 플래그).
- `_addon_sl_write_allowed(is_long, current_stop, pending_stop)` — `binance_virtual._protective_sl_write_allowed` 와 **동형 로컬 구현**. None/비정상(≤0/NaN)→허용, LONG `pending≥cur`/SHORT `pending≤cur` 허용, 후퇴면 False. **로컬 구현 선택 이유(codex finding #3)**: ai_native→broker(binance_virtual) import 의존 회피 + guard OFF 시 신규 의존 0(순수 legacy 롤백). 부호는 pre-call 검사·`breakeven_r.ratchet_breakeven_stop` 와 일치(0-A).

### post-call 가드 블록 (ADD_PARTIAL)
- `_call_broker` 직후, `position.stop_loss` 되쓰기 전에 `cur_now = getattr(position, "stop_loss", None)` 재독.
- `is_addon_sl_writeback_guard_enabled() and not _addon_sl_write_allowed(is_long, cur_now, stop_loss)` → 후퇴면 write **skip**(더 타이트한 현재값 유지) + `meta["new_sl_apply_reason"]="post_call_retreat_skipped"` / `new_sl_current` / `new_sl_proposed`.
- guard OFF → short-circuit 으로 헬퍼 호출 없이 else 분기에서 기존 무조건 write(정확한 legacy 롤백).
- frozen dataclass(AttributeError) → `new_sl_applied=None` / `position_frozen`(기존 동작 보존).

### trade_logger 정합 (finding #2·#4)
- `merge_addon_entry(stop_loss=...)` 인자를 pre-call `stop_loss` → `getattr(position, "stop_loss", None)`(effective SL 재독)으로 변경. 적용/skip/frozen/no-new_sl **모든 경로**에서 position 의 현재 SL 기록 → pre-call 느슨 SL 의 trade_log opener stale 전파 차단(`trade_logger.py:922-923` opener["stop_loss"] 덮어쓰기 소비자).

## 회귀 테스트 (`tests/test_imp203_action_executor.py`, 신규 7건)

1. LONG 후퇴 차단(REST 중 66800→67300 tighten 유지, new_sl=67000 skip)
2. SHORT 후퇴 차단(68200→67700 tighten 유지, new_sl=68000 skip)
3. LONG 정상 조임 적용(동시변경 없음 → new_sl=67000 write)
4. SHORT 정상 조임 적용(→ new_sl=68000 write)
5. guard OFF 롤백(tighten 됐어도 new_sl=67000 무조건 덮어씀 = 후퇴)
6. skip 시 trade_logger effective SL 기록(제안 67000 아닌 현재 67300)
7. no-new_sl 추매 시 trade_logger 가 현재(조여진) SL 기록(pre-call 66800 아님)

헬퍼 부호 단위검증(6 케이스): LONG/SHORT 보호·후퇴 + None/0 비정상 전부 정확.

**전체 회귀**: `python3 -m pytest tests/ -p no:cacheprovider` → **3323 passed, 1 warning, 0 failed (exit 0)** (초기 검증, IMP-SLLOCK 통합 전). (총수 증가분 일부는 동시 세션 테스트 추가가 섞인 것 — 전부 green. 신규 7건 `-k "post_call or no_new_sl"` 전부 PASS 확인.)

**IMP-SLLOCK 통합 후 정합(2026-06-04 14:30)**: 동시 세션이 spawn 후속(IMP-SLLOCK, `base.Position.set_stop_loss` + `sl_mutation_lock_enabled`, flag `CRYPTO_SL_MUTATION_LOCK_ENABLED` default ON)을 같은 파일에 구현해, 본 IMP 의 write 경로(ADD_PARTIAL else 분기 + TIGHTEN_SL)가 `if sl_mutation_lock_enabled() and hasattr(position,"set_stop_loss"): position.set_stop_loss(...) else: position.stop_loss=...` 로 변경됨(내 post-call 가드 블록·skip·meta·trade_logger 재독은 보존). 본 IMP 회귀는 **레이어 격리**를 위해 `_addon_env` 에서 `CRYPTO_SL_MUTATION_LOCK_ENABLED=0` 핀(else 분기=직접 write) → IMP-ADDON-SLWB 단독 검증. lock 의 no-retreat SSOT 검증은 IMP-SLLOCK 자체 테스트 담당. `tests/test_imp203_action_executor.py` 51건 PASS 재확인.

## Codex 검수 (safety, xhigh 2라운드 — §9)

- **Role/goal**: 독립 2차 모델(gpt-5.5) 적대검증 — 1R 수정 진단, 2R 수정 검증.
- **Inspected scope**: action_executor(is_addon_sl_writeback_guard_enabled/_addon_sl_write_allowed/_submit_order ADD_PARTIAL/TIGHTEN_SL), binance_virtual `_protective_sl_write_allowed`(읽기만), position_monitor SL 변이 4경로, breakeven_r/style_manager/chandelier_stop, base.py Position, bot.py 스레드 모델.
- **Findings (S등급 × accepted/rejected/uncertain)**:
  - S0: **rejected** — 이 변경에 mainnet leak/kill bypass/심볼우회/lookahead 없음(broker 발주 경로·OrderRequest.stop_loss 불변, SL write-back 만 가드). 축 E PASS.
  - S1 #1(check↔write 비원자성): **accepted-but-defer** — 넓은 REST 창은 해소. 잔여 μs 창(cur_now 재독↔write)은 공유 mutable Position 설계 전반의 기존 비원자성(monitor 자체 write 도 동일), 진짜 원자화는 monitor+broker 공유 락 필요(단일파일 범위 밖). **Codex 명시: "이 단일파일 IMP 완료 게이트 아님, defer 가능"**.
  - S2 #2(frozen)·#4(no-new_sl) stale SL: **accepted** → effective SL 재독으로 해소. 2R PASS.
  - S2 #3(import 의존/계층 결합 + 축 G 순환 우려): **accepted** → 로컬 동형 헬퍼 전환으로 import 자체 제거. 2R PASS.
  - 2R 부호 회귀(축 A/B/C): 전부 PASS(정상 조임 미차단, LONG/SHORT 부호 정상, promote_to_swing 정합).
- **S0/S1 미해소 잔존**: 0건(게이트 통과). 비원자성은 별건 추적.
- **Recommendation**: apply now(action_executor) + defer-to-separate-task(공유 Position lock/setter).

## 별건 / 후속

- **[spawn→진행중] Position.stop_loss 공유 mutation 단일 lock/setter API (IMP-SLLOCK)** — 본 IMP 의 잔여 S1(check↔write 비원자성) 처분으로 spawn 한 항목을 **동시 세션이 구현 중**(2026-06-04 base.py 09:03 / action_executor.py 14:30). `base.Position.set_stop_loss(new_sl, *, allow_retreat=False)`(per-position RLock + no-retreat SSOT) + `sl_mutation_lock_enabled()`(`CRYPTO_SL_MUTATION_LOCK_ENABLED` default ON) 추가, 모든 SL write 사이트(action_executor ADD_PARTIAL/TIGHTEN_SL 등)를 그 단일 경로로 라우팅. 본 IMP 코드와 **정합 공존**(내 post-call 가드는 상위 레이어로 보존, set_stop_loss 가 하위 원자 레이어). 동형 중복 3곳(`_protective_sl_write_allowed`/`_addon_sl_write_allowed`/inline pre-call)의 SSOT 통합도 IMP-SLLOCK 이 흡수. 완료/게이트는 그 세션 담당.
- **동시 세션(정보)**: `binance_virtual.py` `place_protective_orders` 를 다른 세션이 orphan-cancel(else 분기) + IMP-PWBG(if 분기)로 편집 중. 본 변경은 그 파일 미수정(헬퍼도 import 안 함, 동형 로컬 구현) → 충돌 0.
