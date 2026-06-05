---
imp: IMP-A2
title: LIMIT 주문 + Exchange-native STOP/TP 동기화
status: done
phase: unassigned
impact: critical
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# LIMIT 주문 + Exchange-native STOP/TP 동기화

PaperBroker: LIMIT IOC 시뮬(price cross 시 LIMIT 가격 체결, 미cross REJECTED), `place_protective_orders` 시뮬. BinanceFuturesClient: `cancel_order/cancel_all_orders/place_stop_market_order/place_take_profit_market_order` 추가. BinanceFuturesVirtualBroker: LIMIT 분기(price + GTC), `place_protective_orders`(STOP_MARKET + TAKE_PROFIT_MARKET 발주, reduce-only side 자동), `cancel_protective_orders`, 진입 성공 직후 옵션 ON 시 자동 hook. env: `CRYPTO_LIMIT_ORDER_ENABLED=0` / `CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED=0`. 신규 23 단위테스트. 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-A2)
