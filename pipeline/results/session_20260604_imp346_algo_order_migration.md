# Session 결과 — IMP-346 Binance Algo Order 마이그레이션 (2026-06-04)

- Date: 2026-06-04 KST
- Mode: read-only 진단 → 실코드 수정 (broker_adapter, codex_required)
- Goal: 봇 로그 24h 에서 반복되던 `[IMP-A2] disaster STOP_MARKET failed ... Order type not supported for this endpoint. Please use the Algo Order API endpoints instead.` (HTTP 400 -4120) 근본 원인 규명 + 수정.

## 근본 원인 (실증)

- Binance USDⓈ-M Futures **강제 API 마이그레이션(2025-12-09 발효)**. 조건부 주문
  (STOP_MARKET/TAKE_PROFIT_MARKET/STOP/TAKE_PROFIT/TRAILING_STOP_MARKET)이
  `POST /fapi/v1/algoOrder`(algoType=CONDITIONAL)로 이전됨. 기존 `/fapi/v1/order`는
  이제 `-4120 STOP_ORDER_SWITCH_ALGO` 반환. (공식 Binance 문서 확인.)
- **API 키 문제 아님** — 인증/권한 정상. demo-fapi.binance.com 가 algo 엔드포인트 패밀리를 지원.
- ⇒ 약 6개월간(2025-12-09~) 봇의 거래소-네이티브 protective/disaster STOP/TP 가 발주 실패해
  왔고, 봇 생존 중엔 local 폴링 SL 로 보호되나 **봇 다운/네트워크 단절 시 백스톱이 없었다**(Codex S1).

## 검증 명령 / 결과 (read-only probe)

- `GET /fapi/v1/openAlgoOrders` → 200 빈 list (demo-fapi 지원 확인).
- `POST /fapi/v1/algoOrder`(algoType만) → `-1102 Mandatory parameter 'symbol'` (404 아님 = 라우팅됨).
- `GET /fapi/v2/positionRisk` → OK (인증 정상, 755 entries).
- `GET /fapi/v1/positionSide/dual` → `{'dualSidePosition': False}` (one-way → reduceOnly 유효, positionSide 생략 가능).
- **라이브 end-to-end 라운드트립**(실제 `place_stop_market_order`): ETHUSDT reduce-only STOP_MARKET
  triggerPrice=3000(far-OTM), qty 0.01 발주 → 응답 algoId=1000000095715214 + clientAlgoId + alias
  orderId/clientOrderId 정확, algoStatus=NEW, reduceOnly=true → `list_open_algo_orders` 노출 확인 →
  `cancel_algo_order(clientAlgoId)` 성공 → 잔존 0. (cancel 후 거래소 상태 원복.)

## 변경 파일

- `engine/execute/execution/binance_virtual.py`
  - `_ALGO_ORDER_ENABLED_ENV` 상수 + `is_binance_algo_order_enabled()` (env `CRYPTO_BINANCE_ALGO_ORDER_ENABLED`, **default ON**).
  - 저수준 `BinanceFuturesClient`: `new_algo_order`(POST /fapi/v1/algoOrder), `cancel_algo_order`
    (DELETE /fapi/v1/algoOrder, algoId|clientAlgoId, symbol 없음), `cancel_all_algo_orders`
    (DELETE /fapi/v1/algoOpenOrders), `list_open_algo_orders`(GET /fapi/v1/openAlgoOrders).
    `cancel_all_orders` docstring 갱신(일반 주문 전용 명시).
  - `_place_conditional_order()` 신설 — 플래그 ON 시 algoType=CONDITIONAL+triggerPrice(←stop_price)
    +clientAlgoId(←client_order_id) 발주 후 응답에 `clientOrderId`/`orderId` alias 주입(raw algo 필드 보존).
    OFF 시 legacy `/fapi/v1/order`(진단 롤백). `place_stop_market_order`/`place_take_profit_market_order`
    가 위임(공개 시그니처 불변).
  - `cancel_protective_orders`: 일반 cancel_all + (ON 시) list_open_algo_orders→개별 cancel_algo_order.
  - `_cancel_orphan_protective_orders`: ON 시 coid 를 clientAlgoId 로 algo cancel.
  - `reconcile_runtime`: ghost-drop(`if dropped:`) 후 native/disaster ON 시 dropped 심볼 protective cancel
    (_position_guard 밖) — Codex S1(외부청산 algo orphan 누출) 해소.
- `tests/test_imp_a2_limit_and_native_protection.py`: 저수준 payload 테스트 default-ON 거동으로 갱신
  + legacy-OFF/algo-alias/cancel_algo/cancel_protective-algo/orphan-algo 신규 6 테스트.
- `tests/test_positions_lock_race.py`: `_ProtectiveReconcileClient` 에 `cancel_algo_order` 추가,
  orphan 단정에서 symbol 단정 → algo cancel 은 clientAlgoId 전역식별자(symbol 無)로 정정.
- `tests/test_runtime_reconcile_ghost.py`: ghost-drop algo 정리 신규 2 테스트(Codex S2 갭).

## 실행한 테스트와 결과

- `python3 -m pytest tests/ -rN` → **3346 passed, 0 failed** (baseline 3338 + 신규 8).
- `python3 scripts/safety_invariant_check.py` → **PASS**.
- 라이브 demo-fapi 라운드트립(상기) → place/list/cancel/verify 전부 성공.

## Codex 교차검증 (codex_required gate)

- 설계 리뷰(xhigh, codex-reply): cancel/reconcile orphan 갭 2건(S1) 발견 → 둘 다 구현 반영
  (cancel_protective_orders algo 취소, ghost-drop 정리). cancel-all 정확 엔드포인트(/fapi/v1/algoOpenOrders),
  단건 cancel symbol 미포함, one-way 확인 필요 지적 → 전부 반영/검증.
- 안전 감사(xhigh, codex-safety): **accepted S0/S1 잔존 = NO (게이트 통과)**.
  - S0 rejected(실거래 누수 없음, base URL 거부 유지), S1 rejected ×5(legacy 조건부 발주 누락 無/regular
    cancel orphan 누출 無/False 반환이 exit 차단 안 함/alias 가 regular API 로 안 샘/quantity+reduceOnly 정합).
  - S2 accepted ×2: ghost-drop false-flat 2차 확인 부재(기존 grace 가드 존재, **defer**) + reconcile cleanup
    테스트 갭(**apply-now → 신규 2 테스트로 해소**). S3: alias 향후 유지보수 해저드(현재 소비자 영향 無).

## Findings 관리

- accepted(구현): disaster/protective/orphan STOP/TP 모두 algo 엔드포인트로 이관(실코드 확인). ghost-drop 정리.
- rejected: 없음(Codex S1 지적은 환각 아닌 실제 → 채택·해소).
- uncertain/defer: ghost-drop false-flat 시 보호주문 조기취소 가능성(S2) — 기존 drop-grace 가드로 1차 완화,
  2차 flat-confirm 은 별건 defer(REGISTRY 기록). alias 유지보수 해저드(S3) defer.

## 활성화 / 롤백

- **default ON**(코드 default "1"). 정합성/버그 수정이며 testnet=검증환경 → ON 이 기본(CLAUDE.md 정책).
- 롤백: `.env` 에 `CRYPTO_BINANCE_ALGO_ORDER_ENABLED=0` → legacy `/fapi/v1/order` 경로. 단 이는
  **진단용 롤백**(legacy 는 -4120 으로 깨져 있음) — 보호 롤백 아님.
- ⚠️ **봇 재시작 필요**: 현재 PID 76226 은 구버전 코드 가동 중. 본 수정은 디스크 반영됐으나
  재시작 전까지 라이브 봇은 여전히 STOP_MARKET 발주 실패(-4120). 재시작 = 운영 행위 → 주인님 통보/승인 후.

## Phase 영향

- Phase 5(실행 강화 / 거래소-네이티브 보호) PARTIAL — 본 수정으로 네이티브 STOP/TP 발주 경로가 실제 동작.
  재시작 후 운영 관측(발주 성공 로그 + orphan 0)으로 5-A 증거 보강 가능.
- Phase status 기타 불변.
