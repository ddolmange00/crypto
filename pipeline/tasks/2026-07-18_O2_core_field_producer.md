---
type: task
status: active
updated: 2026-07-18
component: 01_observe
tags: [crypto, flow_v3, stage2, slice19, O2, observe, producer, dispatch-brief]
---

# 슬라이스 브리프 — O2 코어필드 생산자 (funding·LSR·taker·OI → Observed 필드)

> 설계 SSOT = `01_flow_V3/01_observe/plan.md` §Slice O2(Task 3.1 transport 계약 + 3.2 REST adapter — 정독 필수) · 근거 = H2 gap 정정(슬라이스17): RF4/RF6/H4가 이 생산자 부재로 블록.
> 목표: `observe/sources/binance_rest.py` — allowlisted 공개 GET 응답을 `Observed[float]` 코어필드로 조립해 `SymbolSnapshot.fields`에 흘리는 순수 adapter. **실 네트워크 호출은 이 슬라이스 밖**(주입식 transport port + fixture JSON 테스트 — 라이브 배선은 Stage 3).

## 스코프 (이번 슬라이스)
1. `observe/sources/{__init__,base,binance_rest}.py` 신설 — plan Task 3.2 구조 그대로. 지원 필드: **premiumIndex→mark_price·funding_rate / globalLongShortAccountRatio→long_short_ratio / takerlongshortRatio→taker_buy_sell_ratio / openInterest→open_interest**. (klines bootstrap·exchangeInfo = 별도 슬라이스 — 스코프 밖.)
2. transport port 계약: `base.py`에 주입식 Protocol(요청=infra/market_data.py의 기존 request builder 재사용 — allowlist SSOT 이원화 금지, 응답=raw JSON+수신시각). adapter는 파싱+검증+`Observed` 조립만.
3. **품질 계약**(plan Task 3.1 그대로): malformed/NaN→INVALID · empty→MISSING(0.0 대체 절대 금지) · source 응답 timestamp와 local 수신 timestamp 둘 다 보존(`observe/quality.py`의 FieldMeta/assess_quality 실계약 정독 후 사용 — 0-A) · 429/418→shared cooldown 이벤트(타입만 — 라이브 배선 Stage 3) · Retry-After 파싱.
4. builder 통합: 조립된 필드가 `SymbolSnapshot.fields`로 흐르는 경로(builder.py의 기존 "mark" 필드 경로를 정독해 동형 확장 — watermark/quality 게이트 통과 필수, 우회 금지).

## 0-A 필수 정독
`observe/quality.py`(Observed/FieldMeta/FreshnessPolicy/assess_quality) · `observe/builder.py`(mark 필드가 지금 어떻게 들어가나 — 그 경로가 템플릿) · `infra/market_data.py`(request builder 시그니처) · Binance 응답 스키마는 legacy `trade/observe/scanner/binance_live_client.py`에서 실제 파싱 코드 확인(추측 금지 — funding은 premiumIndex의 lastFundingRate, LSR/taker는 /futures/data 배열 응답 최신 원소 등 실코드 근거로).

## 안전 제약
공개 GET만(주문/서명/계정 0 — plan Task 3.1 계약 테스트로 고정: constructor에 credential/signature/order method 부재 assert) · env 토글 0 · 실 네트워크 0(전부 fixture) · execute/risk/weapons 무접촉 · TODO/pass 금지.

## TDD (RED→GREEN, fixture JSON = tests/auto_trade/observe/fixtures/binance/)
plan Task 3.1 목록 전부: allowlist 위반 거부·malformed/NaN→INVALID·empty→MISSING·429/418 cooldown·Retry-After·이중 timestamp 보존 + 각 필드 정상 파싱값 + builder 통합(필드가 snapshot.fields에 quality 게이트 거쳐 등장).

## 완료 (전부 EXIT 0)
```
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```

## 0-A STOP
Observed/builder 계약이 필드 주입을 표현 못 하거나·legacy 파싱과 응답 스키마 불일치 등 미정의 계약 발견 시 file:line STOP.
