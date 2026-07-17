---
type: session-result
status: active
updated: 2026-07-18
component: 01_observe
tags: [crypto, flow_v3, stage2, slice19, O2, observe, producer]
---

# 세션 결과 — Stage 2 슬라이스 19: O2 코어필드 생산자 (H2b·H4 언블록)

> 브리프 = `pipeline/tasks/2026-07-18_O2_core_field_producer.md` · 설계 SSOT = 01_observe plan §O2 Task 3.1/3.2
> 의미: V3 최초의 파생 필드 생산 경로 — funding·LSR·taker·OI·mark가 `Observed`로 `SymbolSnapshot.fields`에 흐름. RF4/RF6(H2b)·split-gated 8전략(H4)의 전제.

## [수정 내용]
- `observe/sources/{__init__,base,binance_rest}.py` 신설: 주입식 `PublicRestTransport` Protocol(실 네트워크 0 — fixture 테스트) + `BinancePublicRestSource`(4 엔드포인트→5 코어필드). 요청 전부 `infra/market_data.py` builder 경유(allowlist SSOT 이원화 0).
- 스키마 = legacy binance_live_client.py 실코드 + openInterest time 키만 허용된 공개 무인증 GET 1회 probe로 확정(정책 §2 경계 내).
- 품질 계약: malformed/NaN→INVALID·empty→MISSING(0.0 대체 금지)·이중 timestamp(FieldMeta)·429/418 CooldownRequired·Retry-After(HTTP-date 포함).

## [검수] grok 독립 1렌즈 — **S0=0·lookahead 비활성(builder 게이트 fail-closed)·0.0 대체 우회 없음**. 보완 5건 opus coder 적용:
①[S1] event_time 부재 → UNKNOWN_TIME+value=None(VALID 거짓 양성 제거) ②[S1] 미래 event_time(skew>0.5s SSOT 재사용) → INVALID(이중 방어) ③[S2] 최신 행=max(timestamp)(정렬 가정 제거) ④[S2] 도메인 하한 테이블(funding만 음수 정상 제외) ⑤[S3] 초/ms sanity(1970 위장→STALE 오분류 차단)+symbol/period 사전 검증. RED 23케이스 선확인.

## [검증] tests/auto_trade **754 passed** EXIT=0(슬라이스 전 728→보완 후) · compileall OK · safety PASS · observe 계층 격리 테스트 통과.
## [참고] 전체 tests/ 6 FAILED = 세션 전부터 있던 V2 트리 미커밋 변경분 드리프트(인과 차단 증거 확인 — tests/auto_trade 무관·무접촉 유지).
## [이관] klines bootstrap·exchangeInfo·WS parser(Task 3.3)·라이브 transport 배선(Stage 3) · RF3 전용 3전제(H2c).
