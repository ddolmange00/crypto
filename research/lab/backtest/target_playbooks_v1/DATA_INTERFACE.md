# 데이터실 → 목표형 LAB 연결 계약

현재 상태: 연결 규격과 순수 정규화 함수만 구현. 실제 데이터실 스키마를 추정하여 접속하지 않았고 수집 작업도 변경하지 않았다.
데이터 SSOT(기존 LAB README): `C:\Users\ddolm\orca\data\bars\crypto.sqlite3`.
연결 담당자는 봉/지표의 컬럼·단위·기간·수정 이력을 확인한 뒤 읽기 전용 투영 어댑터를 붙인다. LAB이 원본 시장 DB를 소유/복제하지 않는다.
대상 연구 universe는 BTCUSDT/ETHUSDT/SOLUSDT/XRPUSDT. 한국 현물 KRW 페어는 별도 원천 신원으로 보존한다.

## JSONL 입력
Bar 한 행의 필드: `symbol, open_at, close_at, available_at, o, h, l, c, volume, source`.
시각은 UTC epoch seconds, OHLC는 quote/base, volume은 base 수량. 공급자의 거래대금과 base 거래량을 혼합하지 않는다.
한 stream은 한 심볼·한 거래소/계약·한 시간봉이어야 한다. spot/perp, USD/USDT/KRW를 이름만 바꿔 합치지 않는다.
Event 필드: `event_id, opportunity_id, symbol, side, kind, observed_at, available_at, anchor, invalidation, target, playbook, facts, level_id, ambiguous, entry_price`.
side는 +1/-1. level_id와 opportunity_id는 단계마다 새로 만들지 않는다. entry_price는 최종 확인 시의 신규 경제성 기준이고 anchor는 원 레벨이다.
Fact 필드: `value, unit, observed_at, available_at, expires_at, source, version`.
자료가 없으면 Fact 자체가 없거나 DATA_UNAVAILABLE이어야 한다. 가짜 0, 중립, 무기한 forward-fill은 금지한다.
같은 시각 안의 모호한 사건 순서는 `ambiguous=true`로 전달한다. 사건 관측 순서는 엄격하게 증가해야 한다.

## 요구 원천과 소비자
| 원천 | 보존할 내용 | 소비 용도 |
|---|---|---|
| Binance 등 국제 현물 | 계약/페어, 봉, 체결가격·거래량, 실제 가용시각 | D의 현물 지지·돌파 |
| 무기한선물 | 계약가격/mark 구분, funding 주기·정산, OI 수량/명목 구분 | D 및 E의 별도 파생 강화형 |
| Upbit/Bithumb 현물 | KRW 페어 봉/거래대금/체결, 원천별 단위 | 국내 프리미엄·국내 수요 연구 맥락 |
| CMC 등 global metrics | btc_dominance, total_market_cap, total_volume_24h, 정의·timestamp·판본 | 시장 맥락·별도 조건부 비교 |
| 환율 | KRW/USDT 또는 동기화된 변환 경로 | 한국 현물과 USDT 현물 비교 |
| 이벤트 | 발표 전 consensus, actual, 공개/가용시각, 조회표 판본 | PB06; 조회표 미측정이면 기권 |

C는 동기화된 종목/BTC 수익률을 사용하고 평가 봉 이전 자료로 beta를 추정한다. D는 현물 지지/돌파와 basis·funding 맥락이 모두 필요하다.
도미넌스는 시총 비율이지 직접 관측한 순자금 유입량이 아니다. 글로벌 24h 거래량은 특정 거래소의 5분 거래량과 별도 변수다.
한국 프리미엄(bps)=10000×[KRW/base ÷ ((USDT/base)×(KRW/USDT))−1]. 함수 호출자는 동일 base 자산인지 확인해야 한다.
Upbit candle은 체결 없는 구간에 없을 수 있다[U2]. 결측을 수집 오류로 단정하거나 거래가 있었던 봉처럼 임의 생성하지 않는다.
정규화 함수는 received_at을 available_at으로 기록한다. 오늘 받은 과거 봉을 당시 수신본으로 가장하지 않는다. 역사 연구용 가용성 가정은 별도 판본으로 선언한다.
CMC history는 실제 quote timestamp를 보존한다. 최신 조회 가능성과 장기 history 접근 범위는 같은 계약이 아니다[C1].
이번 패키지는 CMC/국내 현물 응답 정규화만 포함하며 실제 네트워크·키·구독/과금·자동 수집은 수행하지 않는다.
사용자 발화의 'DMC/빗티'는 이름 미확정이므로 CMC/빗썸 대응은 잠정 매핑이다.

## 공식 자료 확인 — 2026-09-17 KST
[U1] Upbit public quotation: https://docs.upbit.com/kr/docs/first-quotation-api-call
[U2] Upbit candles: https://docs.upbit.com/kr/reference/list-candles-minutes
[B1] Bithumb official API index: https://apidocs.bithumb.com/llms.txt
[C1] CMC global/latest/history: https://coinmarketcap.com/api/documentation/pro-api-reference/global-metrics
각 API의 현재 기능과 실제 확보한 역사 데이터의 coverage는 별도로 감사한다.
