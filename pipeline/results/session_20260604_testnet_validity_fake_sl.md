# Session 결과 — 테스트넷 성능검증 무효성 + 가짜 SL 오염 (2026-06-04)

- Date: 2026-06-04 KST
- Mode: read-only 진단 (주인님 의문 제기 — "테스트넷 성능검증이 맞나? SOL이 +6% 튀며 가짜 손절").
- 결론: **주인님 의심이 정확. 테스트넷 net-R 성능검증은 신뢰 불가.** 오염원 확정 + 정량화 완료.

## 사건 (확정, 코드+데이터)

- 19:06 SOLUSDT 숏 SL이 **72.53**에 집행. 메인넷 SOL 최근 60분 최고 **68.89**(live client 실측), 71/72 도달 0회.
  → 72.53은 메인넷에 없는 **테스트넷(demo-fapi) 마크 스파이크 아티팩트** → 가짜 손절.

## 근본 원인 (코드)

1. `.env CRYPTO_PRICE_AUTHORITY=hybrid`. `_get_mark_price`(bot.py:1469)·`_get_valuation_price`(:1531)·monitor 트리거(:3251/3254)가 `("binance_virtual","hybrid")` 분기 → **SL 트리거에 테스트넷 WS 가격 사용**(메인넷은 비교용만).
2. 방어선 무력: glitch guard 1틱 skip(1/2)→지속 시 accept; divergence H2/H3 1~2틱 bounded-defer일 뿐 메인넷 기준 차단 아님; `reports/price_divergence_events.jsonl` **0/8963건 가격 기록**(관측 비작동).
3. binance_virtual 브로커는 **테스트넷 거래소가로 체결** → 트리거를 고쳐도 체결 PnL은 테스트넷 좌표(주인님 2차 지적).

## 정량화 (93건 SL vs 메인넷 1m 캔들 대조)

| 기준 | 가짜 SL | 최근(06-01+) | 가짜 net-R |
|---|---|---|---|
| 보수(0.2%,±2m) | 6 (6%) | **6/6** | −2.92R |
| 중간(0.1%,±1m) | 9 (10%) | 8 | −3.73R |
| 엄격(0%,±1m) | 12 (13%) | 11 | −4.49R |

- 하한치(메인넷이 그 가격에 *전혀* 미도달만 카운트; 조기발화 미포함).
- **가짜 SL 100%가 최근 regime + 전부 숏**. 최근 tagged regime net +0.19R(63건, breakeven)에서 가짜 −2.9~−4.5R 제거 시 → **+3.1~+4.7R = 트레이드당 +0.05~0.075R 명확히 수익.**
- → IMP-347/348의 "post_instrumentation +0.0067"도 이 오염에 눌린 값. **전략은 데이터가 보여주는 breakeven이 아니라 실제론 (소폭) 수익 가능성.**

## 결정 (주인님)

- 검증 환경: **메인넷-가격 페이퍼로 전환** (테스트넷 체결 PnL = 가짜돈+가짜가격이라 성능 대리 불가).

## 스코핑 (전환 실현성 — Explore 매핑)

- 진입가 `signal.entry_price`(executor.py:769)는 시그널엔진이 **메인넷 캔들**로 계산 → 이미 메인넷. 청산가는 mainnet_public authority면 메인넷.
- PaperBroker는 거래소 독립 `submit_order(req, market_price)` — 넘긴 가격(=메인넷)으로 체결 → PnL 메인넷 좌표.
- bot/monitor의 testnet 전용 broker 호출(reconcile_runtime/_save_positions_to_disk/_client/resync)은 **전부 hasattr/callable 게이트**(930/1809/1817/1854/3164/3340) → PaperBroker가 없어도 안전 skip. ungated 누락 없음.
- 변경: bot.py main() 브로커 선택 분기(플래그 게이트, default binance_virtual=무영향) + paper 모드 시 authority=mainnet_public + testnet WS/user_stream skip. <100줄, isolated.

## 후속 (대기)

- **(즉시 interim) authority hybrid→mainnet_public**: 모니터 SL 트리거가 메인넷 기준 → 가짜 SL **발화** 중단(체결은 여전히 testnet이나 출혈 즉시 감소). 1줄 .env + 재시작.
- **(full) 메인넷-가격 페이퍼 capability**: 플래그 게이트 구축 → 회귀+페이퍼 dry-boot → 스위치. broker_adapter+price path = codex 검증 권장.
- net-R 기반 결론(IMP-347 Kelly/348 metric)은 **오염 보정 전까지 신뢰 보류**. 페이퍼-메인넷 데이터 누적 후 재평가.

## Pitfall

- "testnet=검증환경" 전제(메모리 feedback_backtest_vs_testnet/verified_features_default_on)는 **성능(net-R) 검증엔 무효** — 테스트넷 가격 품질 때문. 코드/안전/메커니즘 검증엔 유효. 향후 net-R 결론은 메인넷-가격 기준에서만.
