# IMP-223 Maker(post-only) 진입 — Owner 결정 Brief (2026-06-07)

> 작성: 아이디어 감사 Phase 4. 목적: "maker 진입으로 fee bleed 절감"의 **실제 구현 상태**를 owner에게
> 정직하게 보고하고 다음 결정을 받기 위함. 결론부터: **"플래그 켜면 되는 win"이 아니다.**

## TL;DR (정정 — 중요)
처음엔 "거의 built, 활성화만 하면 fee 절감"으로 봤으나, **실코드 검증 결과 라이브 maker 진입 실행
(Slice 4)은 미구현**이다. `CRYPTO_MAKER_ENTRY_ENABLED=1`을 켜도 진입이 maker로 가지 **않는다**(가드만
활성). 그리고 그걸 빌드할지 판단할 **shadow 데이터가 너무 얇고 체결률이 낙관 편향**이라 — IMP-091과
**동일한 fill-starved 데이터 게이트**에 걸려 있다. **권고: 지금 빌드 X, shadow 관측 유지.**

## 1. 무엇이 built인가 (검증 완료, 0-A)
| 조각 | 상태 | 증거 |
|---|---|---|
| A′ 순수 가격산정+crossing 가드 | ✅ built + 14 tests | `engine/execute/execution/maker_entry.py` (compute_maker_entry_price) |
| Slice3 **shadow 측정(submit=0)** | ✅ built·**default ON**·라이브 가동 | `engine/learn/review/maker_shadow.py`, bot.py:1855 배선 → `data/maker_shadow.jsonl` |
| 진입 가드(working order 있으면 신규진입 차단) | ✅ built | executor.py:506-544 (fail-closed) |
| pending-maker lifecycle(취소/체결 패스) | ✅ built(ladder leg2가 사용) | `pending_maker_*.py`, bot.py:3400 데몬(default OFF) |

## 2. 무엇이 **미구현**인가 (= owner 결정 대상)
- ❌ **Slice 4 — 라이브 maker 진입 실행**: 일반 진입 신호를 taker MARKET 대신 post-only LIMIT로
  발주하는 라우팅이 **executor에 없다**. `compute_maker_entry_price`/`maker_entry_engine_enabled`
  소비처 = **shadow + 테스트뿐**(라이브 진입경로 0). 노트의 "라이브 submit 0"의 정확한 의미.
- 즉 owner 결정 = "플래그 ON" 이 아니라 **"Slice 4를 빌드할 것인가"**. 빌드는 **codex_required
  (order_execution)** + 첫 실주문 owner 사인 + post-only 특유 리스크(아래).

## 3. Shadow 데이터 (빌드 판단 입력) — 얇고 낙관편향
`data/maker_shadow.jsonl` (2026-06-06, 저변동 fill-starved):
- 관측: would_submit 23 / would_finalize 21 / would_cancel 1. 엔진=Day15m 16·Scalp1m 7.
- **체결률: 21/21 "would_fill" 이지만 전부 `fill_inference=kline_touch_queue_unknown` + `strict_fill=False`.**
  → 모듈 자체 경고: "kline touch = 그 가격에 거래가 있었다 일 뿐, 내 maker가 queue priority 받아
  체결됐단 보장 X = **체결률 낙관편향**." strict(보수) 기준은 0/21. → **진짜 체결률 미상**.
- slippage_vs_taker: mean **−0.20 bps**(음수=maker가 taker보다 유리, adverse selection 거의 0 — 좋은 신호).
- fee 절감 잠재 = taker→maker fee 차(~2 bps/진입) + 유리 slippage. **방향은 맞으나 표본 21로 미검증.**

## 4. Post-only 진입 리스크 표면 (Slice 4 빌드 시)
- **미체결 = 진입 놓침**: post-only가 안 채워지면 그 신호 진입을 통째로 잃음(특히 momentum 엔진 →
  역선택. 노트가 Breakdown/LSR을 초기 제외한 이유). fee 아끼려다 alpha 잃을 위험.
- TTL/취소/repost lifecycle, 부분체결, orphan working order(가드는 있으나 라이브 미검증).
- 청산/SL은 taker 유지(즉시성) — 진입만 maker. 설계는 맞음.

## 5. 권고
**지금 Slice 4 빌드하지 말 것. shadow 관측 유지(zero-risk, default ON).**
- 이유: (a) 체결률(maker 사활)이 낙관편향+표본 21로 미검증 (b) fill-starved 시장이라 더 쌓여야 함.
- 게이트(IMP-091과 동일 패턴): shadow가 **strict_fill 기준 체결률 + per-engine fee 절감**을 충분
  표본(예 n≥50, 평일/US세션 vol↑ 구간 포함)으로 보일 때 → Slice 4 빌드 재상신.
- 공통 근본원인: IMP-091·IMP-090-B·IMP-223 **모두 저변동 fill-starved 시장 데이터 대기**. 시스템은
  잘 지어졌고 binding constraint = 시장 데이터(코드 아님). 평일 변동성↑ 시 자연 해소.

## 6. 다른 needs-owner 2건 (대기)
- IMP-108-B 게이트튜닝(진입엣지 완화=owner) / IMP-206 .env 정리(528줄, 위험). 요청 시 동일 양식 brief.
