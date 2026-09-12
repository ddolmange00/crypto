# Historical funding capture — 2026-09-11

**core5 공개 funding 이력을 확보했습니다.** 기존 API/transport로 익명 GET 정확히5회, HTTP200×5, raw symbol·금리·mark·정산/수신 시각 계약과 artifact SHA를 검증했습니다. 재시도·날짜 교정·endpoint 변경 없음.

- 실제 API: `BinancePublicRestSource.funding_rate_history(symbol, limit=1000)`; start/end 지원 없음. `UrllibPublicRestTransport(timeout_seconds=8, network_attempts=1)` 사용. 요청은 `https://fapi.binance.com/fapi/v1/fundingRate?limit=1000&symbol=<CORE_SYMBOL>`뿐입니다.
- BTC/ETH/SOL/XRP/BNB 각각 **500행** 응답(총2500). 1000행을 받았다고 표현하지 않습니다. 서버가500행을 반환한 이유는 미확인이고, 추가 요청하지 않았습니다.
- 각각 최초 정산 **2026-03-28T16:00:00Z**, 최종 **2026-09-11T00:00:00.008Z**. Jul24~Sep09 준비/평가 구간을 앞뒤로 포함합니다.
- 평가 UTC **2026-09-02T15:00:00Z~2026-09-09T15:00:00Z**: 각각21행. 첫 정산09-02 16:00:00.005Z, 마지막09-09 08:00:00.004Z. 시작 전08:00:00.001Z와 끝 후16:00:00.002Z 관측도 보존했습니다.
- 평가 구간 인접 정산 차이는 실제 **28799.991~28800.009초**입니다. 원래 밀리초를 지우거나8시간 경계로 반올림하지 않았습니다. 시각 전량과 구간별 간격 빈도는 summary JSON에 있습니다. 이는 반환 관측의 시간 범위·간격 검사이며, 별도 schedule 증거 없이 누락0·고정 cadence를 추론하지 않습니다.
- 각 파일은 기존 `funding_history_capture.v1`의 source/body/body_sha256/received_at/facts를 보존합니다. body hash 범위는 transport가 반환한 **decoded UTF-8 response body**이며 HTTP wire bytes 해시라고 부르지 않습니다. raw 행의 symbol과 facts의 exact time/rate/mark/available_at을 별도 대조했습니다.
- 수신은09-11 현재 fetch 시점입니다. 역사 사용은 **eventtime_assumed**이며 당시 publication latency는 미관측입니다. 원수신 시각을 과거로 옮기지 않습니다. 캡처 성공이 실거래·전략 성과를 입증하지 않습니다.

실행 명령: `.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_funding_20260911.py` (exit0). 재실행 시 기존 evidence 존재를 확인해 GET 전 거부합니다. 모든 파일 exclusive 생성; 오류 시 body/receipt와 error를 남기도록 helper가 작성됐으며 이번5회에는 실패가 없었습니다.

검증: source/config/transport 3파일 실행 전후 SHA동일, 동결 historical_source_coverage6개 산출 SHA동일. 각 capture file/body SHA와2500 raw-to-fact 계약 재검증, 추가 network0. safe-probe 적용; store/DB 생성·접속·collector·운영 변경·env/source/tests/계획 수정·설치·commit 없음. 쓰기는 historical_funding_20260911 접두 아래뿐입니다.

산출: `historical_funding_20260911/<symbol>-funding-history.json`5개, helper `.py`, `_summary.json`(정확한 요청·기간·시각), `_verification.json`, `_artifacts.json`. OHLC/agg archive 작업은 lead 범위로 유지했습니다.
