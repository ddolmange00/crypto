# 세션 결과 — 2026-06-05 (세션 d: IMP-366 Scalp Promotion Profit Guard)

> 봇: paper 모드(현 PID 미반영, IMP-366 default observe 라 무해). 실거래 차단 불가침. 회귀 0.
> 선행: 세션 b(IMP-246 WS 배선), 세션 c(IMP-361~365 risk 강건화 — 별도 세션).

## 배경 — 주인님 지적

방금 청산한 XRPUSDT 숏(+27 USDT)에서 발견: **scalp→swing 승격이 확실한 익절을 버린다.**
- 승격(`style_manager.py`)이 가까운 스캘핑 TP1 을 먼 SWING TP1(1.5R)로 **덮어씀**.
- BE-R(aggressive `.env` ON, `CRYPTO_BREAKEVEN_R_ENABLED=1`, 1.0R)이 SL 을 본절로 당김.
- → 반등 시 본절(+0.35%)로 빠짐. 스캘핑이었다면 가까운 TP1 에서 먹었을 이익 상실.
- XRP 실증: 승격됨(promoted_at 有)·tp1_hit=false·SL 1.15235(+0.35%)·TP1 1.12172(−3%).

## 설계 토론 (Claude ↔ Codex gpt-5.5 xhigh)

**옵션 A**(SL 을 본절 아닌 스캘핑 TP1 기반 확보이익 위치로) vs **옵션 B**(스캘핑 TP1 보존 → 부분익절).
- **Codex: A 기각**(SL 잠금이라 타이트하면 정상 눌림목에 조기 손절 → 스윙 논지 자살, k 데이터 의존).
- **Codex: B(정제판) 채택** — 승격 시 스캘핑 TP1 을 "첫 부분익절 의무"로 보존, TP2 만 swing 확장.
  기존 `_close_partial()`(reduce-only + risk gate + trade logger) 재사용 → **새 주문경로 0 = 안전**.

## 구현 (IMP-366)

| 파일 | 변경 |
|---|---|
| `engine/execute/execution/base.py` | Position `pre_promotion_tp1: Optional[float]` 필드 |
| `engine/execute/execution/style_manager.py` | `scalp_promotion_guard_mode()`(`CRYPTO_SCALP_PROMOTION_GUARD_MODE`=off/observe/enforce, default observe) + `promote_to_swing` enforce 분기(TP1=스캘핑 TP1 유지, TP2 swing) + bool 반환 |
| `engine/execute/execution/paper_broker.py` | 저장 payload + `_deserialize_position` 에 `pre_promotion_tp1` |
| `engine/execute/execution/binance_virtual.py` | 저장 + 복원 2지점(long/short)에 `pre_promotion_tp1` |
| `engine/execute/execution/position_monitor.py` | 승격 블록을 `if promote_to_swing():` 로 감쌈(성공 시에만 로그/알림) |
| `tests/test_style_manager.py` | IMP-366 테스트 11건 |

**동작**:
- **off**: exact legacy no-op(보조상태도 미기록).
- **observe**(default): legacy 행동(swing TP1) + `pre_promotion_tp1` 기록만(관측, 행동 무변경).
- **enforce**: take_profit_1 을 스캘핑 TP1 로 유지(swing TP1 로 안 덮음) → 기존 TP1 부분익절 블록이 스캘핑 TP1 에서 일부 실현 후 잔량 SWING TP2 추격. TP2 는 항상 swing 확장.

## Codex 안전감사 (xhigh, 2R) — S0/S1=0 gate CLEAN

설계 thread 이어서 적대검증. accepted 수정 3건 + S1 분류:

| Finding | 판정 | 처리 |
|---|---|---|
| S2-1 enforce 후 TP1↔TP2 역전(작은 risk + 먼 scalp TP1) | accepted | **수정**: `_keep_scalp_tp1` 에 swing TP2 안쪽 검증(롱 entry<scalp_tp1<TP2 / 숏 TP2<scalp_tp1<entry). 역전이면 swing TP1 fallback |
| S2-3 early-return 해도 STYLE_PROMOTED 로그 | accepted(pre-existing) | **수정**: `promote_to_swing`→bool, monitor 성공 시에만 로그/알림 |
| S3 off 가 exact no-op 아님 | accepted | **수정**: `guard_mode != "off"` 일 때만 `pre_promotion_tp1` 기록 |
| S2-2 scalp TP1 hit 시 33%(swing) vs 50%(scalp) 비율 | accepted | **defer**: enforce 임계(비율)=mfe_path 데이터 결정 |
| S1 TP1 partial crash-window double partial | accepted **pre-existing** | **칩 task_32bd234e**(enforce 선결). IMP-366 도입 아님 + observe 비활성 → observe 완료 차단 안 함(Codex 동의) |

**Codex 재검증 최종: "observe/default 잔존 S0/S1 없음".** S2-1/S2-3/S3 수정 정확 확인.

## 검증
- IMP-366 테스트 11건 + 전체 **3491 passed / 0 fail**.
- import + paper round-trip(신규 복원 + 구 디스크 None 호환) OK.

## 상태 / 다음
- **observe 완료** = 행동 무변경 관측. 봇 재시작 시 발현(default observe, 무해).
- **enforce 선결 2개**: ①partial 비율·trigger 임계 = per-engine mfe_path 표본(현 n<10) 데이터 결정(S2-2) ②TP1 partial crash 멱등성(S1, 칩 task_32bd234e).
- ⚠️ 봇 재시작 필요(현 PID 미반영). 롤백: `CRYPTO_SCALP_PROMOTION_GUARD_MODE=off`.
- Source 메모리: [[feedback_promote_preserve_scalp_profit]].
