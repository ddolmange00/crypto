# execute/execution — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #11 leaf(최대). engine 미러 = `engine/execute/execution/` (66 파일, 13,439 LOC). ★★review_priority — broker/binance_virtual = **실거래누수 1순위**.
> 권위: 진행/규칙 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/execute/execution/plan.md`.
> 검수 = 자급 3렌즈(broker/executor/gates) + 리드 직접 read + **Codex MCP**(thread 019eebf0).

---

## 2026-06-22 — ① 자료조사 (order execution SOTA, exa: Deribit·BitMEX/Nautilus)
- **post-only(GTX)**: 크로스 시 (a)price-slide(틱 안쪽 재배치) 또는 (b)reject mode(`reject_post_only`/ExecInst 6A — 미체결 즉시 reject). maker 보장. → CRYPTO `post_only=True`→`timeInForce=GTX`(binance_virtual.py:1557), 현재 GTX-reject 를 REJECTED 로 collapse(:2749) → reason 구분 없음(아이디어).
- ⭐**client_order_id 멱등**: 동일 coid 재제출 = "duplicate clOrdID" reject(BitMEX) / Binance `newClientOrderId` "open orders 중 unique"+`-4116` duplicate error. **idempotent replay 보장 아님** → 재시도 시 coid 재사용해야 중복체결 차단. (Nautilus 병렬 fanout 도 *동일 coid* 로 중복 reject 유도.)
- **partial fill**: 누적체결 보존, edit 시 remaining 만 조정. realized 회계는 executedQty 기준.
- **reduce_only**: ReduceOnly exec instruction. 청산 전용.

---

## 2026-06-22 — ③④ 정밀 감사 (자급 3렌즈 + Codex MCP)

### 결론: **S0 = 0 · S1 = 0(감사 시점)** → **검수 중 신규 S1 1건 확정(coid 멱등)**. 보완 = event_reduce None-branch fix(Codex SAFE 검증) 1건 적용.

### 안전 invariant (코드증명)
- ⭐**mainnet 실거래누수 0(3중 게이트)**: allowlist=`("https://demo-fapi.binance.com",)`(settings.py:14) → ①settings.validate:229-231 ②broker `__init__`:674-675 ③client `__init__`:111-112 전부 raise. `_base_url` init 후 불변(재할당 0). env override 도 validate 통과 필수. production=`BinanceFuturesVirtualBroker(settings)`(주입 client 없음, main.py:190·bot.py:448). mainnet `fapi.binance.com` 참조는 전부 **공개 GET 마켓데이터**(klines/funding/OI/ticker — 정책 허용), 주문/서명 0. Codex 검수2 HOLDS.
- **킬스위치 우위**: broker 는 게이트 로직 0(dumb execution). 전 발주 경로가 `evaluate_order`/`submit_order_with_risk_gate` 상류 경유. ⭐**engine 전체 `.submit_order(` 8 호출처 전수**: executor.py:967(직전 evaluate_order:949)·risk_submit.py:67(게이트 내부)·event_reduce_executor None-branch — **유일 비게이트 raw 경로**(나머지 전부 게이트). Group B exhaustive grep + Codex 확인.
- **방향 hard-veto ZERO(도리#1)**: regime_side(veto 제거·품질점수만)·over_extension(observe·geometry)·support_resistance(setup 방향=도리 SSOT)·reversal_entry(대표님 KEEP=추세전환 setup-invalidation quality veto, 지지반등롱 carve-out). LIVE 방향성 hard-block 0.
- **paper 회계 부호**: long realized=`(fill−entry)·qty`(:379)·short=`(entry−fill)·qty`(:422) 정확. fee·평단가중·부분청산·one-way preflight 정확.
- **SL 부호**: structural_stop/entry_distance_floor/btc_fast_sl widen-only-correct-side. disaster STOP long<entry·short>entry 검증(:2678).
- **precision**: apply_lot_size ROUND_FLOOR(qty 절대 up 안 됨), apply_price_tick. reduce_only qty 인플레 불가.

### ⭐ 신규 확정 S1 — coid 멱등 double-fill (Codex 검수3 yes, 별도 슬라이스)
- **경로**: market entry 가 `client_order_id` 미전달(executor.py:906) → broker 가 매 호출 `cpv-{uuid4()}` 생성(binance_virtual.py:1575). `_request` 가 429/5xx 1회 재시도(:502,:526). **timeout-after-match**(주문은 매칭됐는데 응답 유실) → `BinanceVirtualError`→`OrderStatus.REJECTED`(:1598) → **scenario_queue 가 rejected=무주문으로 revert/retry**(scenario_queue.py:596,605) → 새 uuid coid 로 재발주 → **중복체결**.
- **severity**: S1(order-path 중복포지션, 실거래 아님이나 testnet/회계 오염). Binance `newClientOrderId` "open orders unique"+`-4116` → idempotent replay 보장 없음 = 무해 판정 불가(Codex).
- **수정안(별도 커밋, codex_required)**: ①entry `OrderRequest.client_order_id` = **deterministic**(decision_id+symbol+side+leg 기반) → 재시도 collide=Binance dedup reject(중복체결 차단) ②timeout/duplicate 시 `GET /fapi/v1/order` by origClientOrderId 로 reconcile 후 rejected 반환 결정. ⚠️**선결 확인**: scenario_queue retry 가 *같은 decision_id* 로 재fire 하는지(다른 id면 coid collide 안 됨 → retry 경로의 id 수명 확인 필수).

### ✅ 보완 적용 (이 leaf) — event_reduce None-branch ALL_BLOCK 일관화
- `event_reduce_executor.py:67-86`: `risk_engine is None` else-branch 에 `should_block_exit()` 추가 — ALL_BLOCK 킬 활성 시 broker 직접발주 skip(실패 ReduceResult). production(risk_engine 주입)의 evaluate_order ALL_BLOCK 차단과 **동등 불변식** 복원(미러스윕 #9/#11 적발 S2 해소). **Codex 검수1 SAFE 확인**: 동작변화=ALL_BLOCK 차단 +1건뿐, 발주 확대 0, production if-branch 영향 0, try/except 안전. pytest PASS.

### 기타 findings
| sev | finding | 처리 |
|---|---|---|
| S2 | duplicate-guard fail-OPEN(executor.py:1599-1602, broker.positions raise 시) ↔ maker-registry fail-CLOSED 비대칭 | backlog(Codex 의견 — fail-closed 통일 검토) |
| S2 | lost-response window(submit 예외→REJECTED, state 미조회 → orphan-adopt fail-safe) | coid 수정안 ②와 함께 해소 |
| S2 | disaster-STOP min_notional 미사전검사(dust 잔량 STOP 거래소 silent reject 가능) | backlog(low freq, logged) |
| S3 | action_executor round(qty,6)(broker apply_lot_size 재정규화로 무해) · dead wrapper `_apply_local_position_update`(:2371) · namespace | defer |
| S3 | **문서드리프트**: DIRECTION_LOGIC_REDESIGN.md:51,82,131 reversal_entry_gate "(현 default observe)" → 실코드 상시 enforce | **이 커밋 정정**(reversal=execution-leaf 게이트) |
| uncertain | regime_side size_mult 미배선(계획 step4-5 vs 실코드 grade/score 만) — 안전 무해(더 보수적) | defer(Stage 2 사이징 정밀화 시 확정) |

### 생성 아이디어
1. ⭐**deterministic coid + timeout reconcile**(=신규 S1 수정안) — 중복체결 + lost-response window 동시 해소.
2. **post-only reject telemetry**: GTX-reject 를 distinct reason(`post_only_rejected`)으로 → ladder/maker 가 re-price(hard fail 취급 X). hook binance_virtual.py:2749.
3. **slippage_model walk-aware → 진입 사이징 cap**: `estimate_max_qty_within_bps`(완성·default OFF·호출0)를 thin-book 알트 과대주문 방지 size cap 입력으로(Stage 2 데이터).

### 백로그 (우선순위)
1. ⭐⭐**coid 멱등 double-fill S1** — 별도 codex_required 슬라이스(deterministic coid + reconcile). scenario_queue retry decision_id 수명 선확인.
2. blended-RR ④-F1~F0(#10 ENTRY_ORDER_REDESIGN §7) — order-path codex_required.
3. duplicate-guard fail-direction 통일 · disaster-STOP min_notional · post-only reason · slippage walk-aware.
