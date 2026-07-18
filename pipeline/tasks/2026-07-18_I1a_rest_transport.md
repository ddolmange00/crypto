---
type: task
status: active
updated: 2026-07-18
component: 01_observe, 10_infra
tags: [crypto, flow_v3, stage3, slice30, I-1a, transport, dispatch-brief]
---

# 슬라이스 브리프 — I-1a: REST transport 실구현 + klines→CandleBar 변환기 (stdlib only)

> 실측 SSOT = researcher 산출(태스크 로그 — §1~5). lead 판정: watermark 3안 중 ①(LSR류 미등록·무기 게이트 전담) / 동기 Protocol 유지 / I-1a=REST only(stdlib — 써드파티 의존 0, WS=I-1b 별도) / 콜 중복 제거 기각.

## 구현 (전부 계약 기확정 — A-목록)
1. **`PublicRestTransport` 실구현**(신규 — `infra/` 또는 `observe/sources/` 배치 판단): `base.py:44-47` 동기 fetch. **stdlib urllib.request만**(써드파티 0). 입력 = allowlist 빌더(`market_data.py PublicMarketDataRequestBuilder`) 산출 `PublicRestRequest`만 — 임의 URL 수신 금지(타입/출처 가드). wall+monotonic 이중 시계 캡처(`TransportResponse` :27-41). 실패 = status 그대로 반환(삼킴 금지 — 등급화는 생산자 소유), 네트워크 예외 = 명시 예외 타입. V2 `_get`(`binance_live_client.py:780-803`)의 UA 헤더·HTTPError 분기 알고리즘 참조(코드 복사 아님 — V2 무접촉).
2. **klines→CandleBar 변환기**(신규 순수 함수): `/fapi/v1/klines` row → `CandleBar`. **closeTime 정규화 필수**: Binance closeTime=openTime+interval−1ms → `close_time = open_time + interval`(그대로 매핑하면 `models.py:134-139` wrong_duration+gapped 동시 위반 — 근거 주석). OHLC 정합·aware-tz·정렬·중복/역행 fail-closed. forming 봉은 builder watermark 절단이 처리(변환기는 전체 반환 — 주석).
3. **cooldown-aware fetch 부품**(순수): `CooldownRequired`(base.py:50-111) catch → retry_after 존중 재시도 판단을 캡슐화한 래퍼(sleep/루프 없는 순수 판단 부품 — 폴링 루프 자체는 I-2 조립 소관, 경계 주석). V2 rate governor(:122-212)의 백오프 알고리즘 참조.
4. **LSR류 미등록 규약 lock**: builder `FieldRequirement` 구성 예시/헬퍼가 생기는 자리에 "LSR류 5필드(long_short_ratio·taker_buy_sell_ratio·top_long_short_ratio·crowd_top_divergence(_z))는 builder requirements 등록 금지 — 5m 버킷 event_time이 watermark를 끌어 전 무기 usable 차단+캔들 절단(근거 file:line), 신선도는 무기 StrategyFieldRequirement 전담" 주석 + **회귀 테스트**(이 5필드를 required 등록 시 watermark 끌림·usable 차단이 실제 발생함을 보여주는 테스트 = 규약의 존재 이유 고정 + optional-stale PARTIAL 전파 latent도 테스트로 고정).
5. M5·H4 kline interval 지원 확인(allowlist stream regex와 REST interval 파라미터 — klines 변환기가 TF 무관 동작).

## 경계·안전
- 신설 transport는 `fapi.binance.com` GET·무인증만(allowlist 빌더 경유 강제 — 서명/키/POST 경로 0). mainnet 실거래 차단 불변식 무접촉.
- 기존 파일 수정 최소(가산 위주). V2 트리 무접촉(알고리즘 참조만). 네트워크 호출 테스트 금지 — transport 테스트는 fake HTTP 계층(urllib opener 주입 등)으로.

## TDD·완료
RED: 변환기(closeTime 정규화·OHLC·정렬·중복·TF별)·transport 가드(비 PublicRestRequest 거부·시계 캡처·상태 반환)·cooldown 판단 부품·규약 회귀 테스트(watermark 끌림 재현). 완료 = pytest tests/auto_trade EXIT 0·compileall·safety(risk/execute/infra). git commit 금지. 0-A STOP = 계약이 표현 못 하는 지점.
