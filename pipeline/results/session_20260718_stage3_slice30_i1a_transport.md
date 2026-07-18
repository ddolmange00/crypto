---
type: session_result
date: 2026-07-18
slice: stage3-30 (I-1a)
component: 01_observe, 10_infra
tags: [crypto, flow_v3, stage3, I-1a, transport, klines, urllib]
---

# Stage 3 슬라이스 30 — I-1a: REST transport 실구현 + klines 변환기 (V3 최초 네트워크 seam)

## [원인/목표]
V3는 "생산자·조립기·품질 계약 완성, 회로에 전기 없음" 상태(researcher 실측 — 네트워크 코드 0·`build_symbol_snapshot` 호출자 0·klines 변환기 부재). I-1a = 데이터 공급 부품 완성(REST only — WS는 `websockets` 의존 승인 대기, 건의 2026-07-18-01).

## [lead 설계 판정]
- **LSR×watermark 3안 → ①미등록**: LSR류 5필드(5m 버킷 event_time)는 builder requirements 등록 금지 — 등록 시 watermark 끌림→전 무기 usable 차단+캔들 절단(회귀 테스트로 해악 재현·lock). 신선도 = 무기 StrategyFieldRequirement 전담(역할 분리가 기설계). ②(watermark 제외 규약)는 R6 불변식 재유도라 기각.
- 동기 Protocol 유지(async화 파급 기각 — 브리지=I-2)·stdlib urllib(의존 0)·콜 중복 제거 기각(예산 6.7배 여유 — via-negativa)·interval 키=I-2 이관.

## [수정 내용]
- `observe/sources/urllib_transport.py` 신규: `UrllibPublicRestTransport` — stdlib only·opener 주입 seam(테스트=fake HTTP)·URL 가드(타입+GET+https+netloc 정확 일치)·status verbatim(삼킴 금지)·wall+monotonic 이중 시계.
- `klines_to_candles` 순수 변환기: **closeTime 정규화**(Binance wire=open+interval−1ms → V3 cadence 계약 위반 함정 해소)·OHLC/정렬/중복 fail-closed·TF 무관(M5/H4 포함).
- `CooldownRetryPolicy`(순수 판단 — sleep/루프 없음, 루프=I-2)·`timeframe_seconds` SSOT 헬퍼·`WEAPON_OWNED_FRESHNESS_FIELDS` 규약 상수+해악 재현 회귀 테스트.
- 검수 보완 5건: ①**redirect 차단**(3xx verbatim — off-host 추적 봉합) ②**path allowlist 재검증+credential 헤더 거부**(transport 방어심화 — 수제작 요청의 비공개 표면 GET·APIKEY 헤더 주입 봉합) ③Retry-After cap ④timestamp overflow 등급화(미등급 예외 탈출 봉합) ⑤received_time 캡처를 body read 전으로(receive-age 과소 왜곡 봉합).

## [영향 범위]
observe/sources 신규+가산·models 헬퍼. execute/risk/전략층·기존 생산자 로직 무접촉. V2 무접촉(알고리즘 참조만).

## [검증 결과]
2렌즈(grok 독립 + **safety-auditor opus** — 이번 슬라이스는 수식보다 안전 표면이 핵심이라 렌즈 편성 조정): **S0=0·S1=0 합산**(실주문/서명/자격증명 표면 0·lookahead 3중 방어·look-alike/duck-typing/https 방어 전부 성립). 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | redirect 자동 추적 → off-host 미재검증 | grok S1·safety S2 | **S2 accepted(방어심화)** — GET+무자격증명이라 실피해 경로 없음(safety 논증 채택), 단 첫 seam이라 봉합 | 보완 ① |
| 2 | transport가 path·credential 헤더 미검사(빌더만 검사) | grok S1·safety S3(rejected as vuln) | **S2 accepted(방어심화)** | 보완 ② — allowlist SSOT 재사용 |
| 3 | Retry-After uncapped(악의 헤더 장시간 동결) | grok S2 | accepted | 보완 ③ |
| 4 | timestamp overflow → 미등급 예외 탈출(등급화 계약 위반) | safety S2(신규 발견) | accepted | 보완 ④ |
| 5 | received_time이 body 완독 후(receive-age 과소) | grok S3 | accepted | 보완 ⑤ |
| 6 | WEAPON_OWNED 상수 런타임 미강제 | grok S2·safety S3 | accepted latent → **이관(I-2 조립 call-site assert 의무)** | 회귀 테스트=유효 anchor(safety 판정 채택) |
| 7 | klines producer fetch 메서드 부재 | grok S3 | 의도 스코프(I-1a=부품) → I-2 이관 | — |
| 8 | look-alike/userinfo/포트/duck-typing/POST/서명 표면·status 삼킴·closeTime 산술 | 양 렌즈 REFUTE 시도 | **REJECTED(방어 성립)** | — |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관]
- I-1b(WS 증분) = `websockets` 의존 승인 대기(건의 2026-07-18-01 — REST 폴링으로 비차단).
- I-2 의무 항목: WEAPON_OWNED 조립 assert·klines producer fetch·`build_symbol_snapshot` 프로덕션 call-site·CooldownRetryPolicy 소비 스케줄러·interval typed settings·transport 브리지(동기→asyncio).
- CORE_FIELD_NAMES와 무기-전담 규약의 명명 관계(coder D항목) = I-2 조립 시 재검(생산 vs 등록의 직교성은 코드 주석으로 정리됨).
