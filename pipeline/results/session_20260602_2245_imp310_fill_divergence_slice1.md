# IMP-310 Slice 1 — 체결-트리거 괴리 측정 완비 + 가시화

## Scope

06:48 root-cause 보고서의 **S1**(TP/SL 트리거 결정가 ↔ demo/testnet 체결가 괴리 → realized PnL·R·**학습데이터** 오염) 대응의 첫 슬라이스.
**측정/관측 전용** — 주문·리스크·SL·학습정책 무변경. 주인님이 우선순위 판단을 위임 → 학습데이터 무결성이 핵심 관심사이므로 본 항목 선택.

## Research (verified, 추측 아님)

- 측정 plumbing 일부 존재: `fill_vs_trigger_bps`(2026-06-01 신설) → `position_monitor._log_exit`(full/partial close)만 `trigger_price=mark` 전달.
- **Blind spot**: `bot._log_reverse_exit_fill`(reverse-exit 청산, `exit_reason=REVERSE_SIGNAL_EXIT`)가 `trigger_price` 미전달 → 역청산 괴리 미측정.
- `binance_virtual._build_fill:1387` `slippage_bps=0.0` 하드코딩(entry-side 미측정 — defer).
- 측정 분포(read-only): close 172건 중 보유 12건. |bps| median 2.9 / max **63.86**(BTC TRAILING_SL_HIT). **divergence 가 SL류 청산에 집중**(TRAILING_SL_HIT abs_mean 19.6 vs TIME_STOP 3.2 / HARD_SL 2.5) → SL exit R 이 엔진 loser/winner 판정 핵심이라 attribution 직격.

## Files Changed (code evidence)

- `engine/learn/review/trade_logger.py`: ① `import math` ② 순수 helper `compute_fill_vs_trigger_bps(fill_price, trigger_price)`(SSOT, NaN/Inf→None) ③ 두 `log_trade`(모듈함수 + `TradeLogger` 메서드) 가 `is_close & trigger_price>0 & fill_vs_trigger_bps None` 일 때 auto-derive(명시값 존중, open 미발화, additive no-op).
- `bot.py`: `_log_reverse_exit_fill` 에 `trigger_price` 파라미터 추가 + log_trade 전달; 호출부(2313) `trigger_price=_close_mark` 배선.
- `scripts/fill_divergence_report.py`(신규, read-only): 분포 / 임계버킷 / exit_reason·engine·symbol 그룹 / coverage / flagged. `--json` 지원.
- `tests/test_imp310_fill_divergence.py`(신규 11건) + `tests/test_imp069_reverse_exit.py`(기존 kwargs 테스트 trigger_price=None 갱신 + 신규 1건).

## Verification

- **Test evidence**: 타겟 50건 PASS + 전체 회귀 `python3 -m pytest tests/ -q` **rc=0**(회귀 0). 신규 11: helper 부호/None/0/NaN-Inf, auto-derive(open제외·명시존중·short·무trigger), report 집계/empty.
- **Data evidence**: `fill_divergence_report.py` 실행 — coverage 172 close(orphan 13 포함 정직), 보유 12, max 63.86bps, TRAILING_SL_HIT 핫스팟.
- **Validation tool**: `python3 scripts/fill_divergence_report.py --json`.
- **Operational**: 가동 봇 PID 75148 에는 재시작 전까지 코드 미반영(다음 부팅부터 reverse-exit close 가 trigger_price 기록). 측정 필드는 소비자 없어 런타임 무영향.

## Codex 적대검증 (high, read-only)

- A) auto-derive 안전: open 미발화·명시값 미덮음·trigger>0 only ✓ (rejected S0/S1)
- B) blind spot 열거: orphan_closer / repair script 잔존 (S2/S3)
- C) value parity: helper == `_log_exit` inline 동일값 ✓ (rejected)
- D) 무행동변경·mainnet-safe·read-only ✓ (rejected)
- **Verdict: S0/S1 없음 — 완료 차단 이슈 0.**

### Findings 처리
- ✅ accepted/수정: (S2) report `_CLOSE_NOTES` 에 `orphan_auto_close` 포함 → coverage 분모 159→172 정직화(dashboard `_is_crypto_closer` SSOT 일치). (S3) helper+report `isfinite` 가드.
- ⏸ accepted/defer: (S2) `orphan_closer.py:184` close trigger 미전달 — 기본 advisory-off, report 가 "미보유"로 정직 노출. (S3) `repair_trade_log_20260601.py` 수동 복구행 — 비런타임.

## Next (defer — REGISTRY 기록)

- **Slice 2**: 학습기(position_reconstructor/clean_stats) divergence 버킷/제외 — flag-gated. **testnet artifact vs 실 slippage 미증명(보고서 Not proven) → 데이터 축적 후 결정**(지금 exclude 박으면 hunch-coding). 학습루프 변경 = Codex + Quant 필수.
- **Slice 3**: dashboard 발동가/체결가 분리 표시 + telegram `현재가`→`판단가`.
- ~~**Slice 4**: `binance_virtual` entry-side slippage_bps 실측.~~ ✅ **완료 (아래)**.
- **Option A(source authority 재설계)** = 주인님 정책결정 보류.

## Slice 4 — binance_virtual fill slippage 실측 (추가 완료)

- **Change**: `engine/execute/execution/binance_virtual.py` `_build_fill` `slippage_bps=0.0` 하드코딩 → side-aware **adverse nonnegative** 실측(`+ import math`). 규약 = `slippage_model.walk_slippage_bps` 일치(BUY fill>ref / SELL fill<ref adverse, 유리방향 0클램프, ref=`market_price`=제출 레퍼런스). entry+exit fill execution-noise 측정 → R 양끝 완성. avgPrice 결측 시 price=fallback → 0.
- **Consumer safety (검증)**: `fill.slippage_bps` 소비자 = position_monitor:854/918 · executor:793 · action_executor:522/623 · trade_logger merge → 전부 informational(quality field/meta). 런타임 BE(`apply_breakeven_r`/`ratchet_breakeven_stop`)는 slippage_bps 미수령(`compute_be_offset_raw` 만 받고 backtest+ENV). 즉 0.0→실측은 **수식 무영향, 로그 필드만 truthful화**.
- **Verification**: 신규 3테스트(BUY adverse ≈+10bps / BUY favorable→0 클램프 / SELL adverse ≈+15bps) + 전체 회귀 **rc=0**.
- **Codex high 적대검증 (동일 스레드, 5축)**: consumer-safety·close parity·mainnet·order-logic·semantics 전부 rejected → **S0/S1=0**. **S2(field 의미 불일치) 해소** — signed→adverse nonnegative 로 `walk_slippage_bps` 규약 통일(부호 괴리는 close 의 `fill_vs_trigger_bps` 가 별도 보유). **S3 defer**: `_positive_float` inf 미차단(pre-existing) / bps 공식 3중복 → neutral helper(`engine/execute/execution/price_metrics.py`) 추출 후속.

## Rollback

5개 diff revert. 측정 필드(`fill_vs_trigger_bps`/`trigger_price`)는 소비자 없어 잔존해도 무해. 스크립트 롤백 = 실행 안 함.
