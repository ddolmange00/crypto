# I38 컨텍스트 층 독립 검수 브리프 (읽기 전용, 수정 금지)

범위: git `0ce73e1a~1..22e1044b` (I38-a~f, 220 files, +18.6k). 테스트·golden·fixture는 필요할 때만 참고.
목적: 외부 무료 데이터(펀딩·OI·포지셔닝·청산맵·거시 일정/ALFRED 초판·Kalshi 기대치·뉴스/공시·DVOL·GEX·거래소 간)를
시나리오 카드 증거로 넣은 컨텍스트 층이 매매 판단을 오염시키지 않는지 확인.

## 우선 확인 (S0 = 즉시 차단)
1. 룩어헤드: 각 외부 행이 결정 시각 t에 실제로 알 수 있었던 값만 쓰는가.
   - 발표시각/수집시각(available_at) 대 사건시각 혼동, ALFRED 초판(vintage) vs 개정치, Kalshi 종가 시점,
     일간 봉 마감 전 사용, 뉴스 published vs ingested, 펀딩 정산 시각, OI/포지셔닝 5m 정렬, 시간대(ET/DST, `macro_ctx/eastern.rs`).
   - 핵심: `rust/crypto-runtime/src/replay/context/*.rs`, `rust/crypto-scenario/src/book/evidence.rs`,
     `rust/crypto-scenario/src/macro_ctx/*`, `rust/crypto-store/src/lake/context_rows.rs`, `python/src/crypto_etl/lake_context_rows.py`, `macro_*.py`.
2. 홀드아웃: 브리핑(`python/src/crypto_research/brief*.py`, `rust/crypto-runtime/src/dump/liqmap.rs`)과 백필이 홀드아웃 구간을 읽거나 노출하지 않는가.
3. 엔드포인트: 수집기가 공개 GET만 쓰는가, 계정/주문/서명/private 경로가 없는가
   (`rust/crypto-runtime/src/live/endpoint.rs`, `live/hyperliquid.rs`, `python/src/crypto_etl/sources/*.py`). 비밀/키 로깅 없음.
4. LLM 분류(`python/src/crypto_semantic/*`): 스키마 enum 밖 출력·저신뢰·실패 시 안전 폴백인가, 카드 증거가 LLM 단독으로 위험 증가를 만들지 않는가.
5. 청산맵(`rust/crypto-map/src/liquidation/*`): 미래 가격/OI 사용, 0 나누기·NaN, 단위(계약 vs 명목) 혼동.
6. 저장 상한: 새 저장 경로(아웃박스·레이크 행)마다 보존·상한이 있는가, 무한 append 없음.

## 출력 형식
finding마다: 등급(S0/S1/S2/S3) · 파일:줄 · 결함 한 문장 · 구체적 실패 시나리오(입력→잘못된 결과) · 근거 코드 인용.
확인했는데 문제 없는 항목은 "확인 범위: …, 결함 미발견"으로 한 줄. 추정은 추정이라고 표시.
