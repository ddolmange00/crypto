# infra/ws — WebSocket 실시간 마켓데이터 인프라 (완료보고서 · 엔진 대표 소개)

> ⚠️ 라벨 정정(2026-07-05 전면감사 P0-2): 본 파일 = **미러 스윕 완료보고서(감사 아카이브)** — 전향 작업계획(plan)이 아님. 신규 계획은 해당 10컴포넌트 `plan.md` 또는 `flow/SYSTEM_FLOW_MAP.md` Part D(로드맵) 소관.

> 미러 스윕 #21 leaf 완료(2026-06-22). engine 미러 = `engine/infra/ws/` (1620 LOC, 6 파일).
> 자료조사·감사 = [research.md](research.md).
> **상태: ✅ 감사완료 — S0/S1=0(live). ⭐S2=1(listenKey 로그 누수, websockets InvalidURI 실증) + latent S0-hardening(base_url §2 가드) + S3(cleanup) → 보완 완료.**

---

## 1. 목적

**5분 폴링 메인루프와 격리된 push 기반 실시간 채널.** 두 갈래:
1. **공개 스트림**(`binance_ws_client` + `fast_path_runner` + `event_dispatcher`) — aggTrade/depth/forceOrder/kline/markPrice 를 받아 Tier1 신호 평가. **dormant**(CRYPTO_WS_FAST_PATH_ENABLED default OFF + paper 모드 skip). 발화는 **notify-only signal_callback**(주문 안 함).
2. **계좌 user-data**(`user_data_stream`) — listenKey 기반 ACCOUNT_UPDATE 실시간 포지션 push → positionRisk REST 폴링을 push 로 업그레이드(ghost 즉시 감지). **testnet 전용·read-only**. **LIVE**(bot.py:927 배선).
3. **candle_buffer** — 1m 캔들 링버퍼 + kline 파싱(scanner 소비, LIVE-indirect).

**불변**: fast_path=order-path 무관(notify-only, 주문은 정규 Observe→…→Execution 경로). user-data=mainnet 금지(§2 fail-CLOSED)·read-only(주문/SL/청산 0)·listenKey 로그 누수 0. reconnect=지수 backoff+상한.

---

## 2. 구조도 (6 파일, 1620 LOC)

```
engine/infra/ws/
├── fast_path_runner.py   (565)  dormant — WS 이벤트→Tier1 신호→notify-only callback(order-path 무관)
├── binance_ws_client.py  (411)  dormant — asyncio combined-stream + supervisor(지수 backoff/heartbeat). testnet default
├── event_dispatcher.py   (274)  dormant — tier-priority queue + 백프레셔 라우터(네트워크 없음)
├── user_data_stream.py   (246)  ★ LIVE/testnet/read-only — listenKey ACCOUNT_UPDATE 포지션 cache + REST baseline 게이팅
├── candle_buffer.py       (80)  LIVE-indirect — 1m 캔들 링버퍼 + kline→Candle 파싱(scanner 소비)
└── __init__.py            (44)
```

---

## 3. 핵심 알고리즘

### 3.1 user_data_stream — ACCOUNT_UPDATE delta + REST baseline 게이팅 (read-only)
listenKey 발급 → asyncio WS(testnet `{base}/{listenKey}`) → `_handle_message`: ACCOUNT_UPDATE `P`(변경 포지션만)에서 `pa=0`→cache 제거(명시 flat), else qty/side/entry 갱신. **이벤트 단독 SSOT 금지**: 재연결마다 `_refresh_baseline`(REST positionRisk 재취득), `is_fresh()`(연결+baseline+신선) 실패 시 background REST 백스톱 살림 → stale snapshot 의 destructive reconcile 차단. **mainnet base_url fail-CLOSED**(§2).

### 3.2 fast_path_runner — push 신호 (notify-only, dormant)
BinanceWSClient(공개 4스트림) → EventDispatcher(tier-priority+백프레셔) → Tier1 신호 3종(OBIExtreme/FundingCliff/LiquidationReentry, 순수 emitter) → `signal_callback`. 콜백은 bot.py 에서 **notify-only**(텔레그램+로깅) — 주문은 정규 폴링 경로 재사용 설계, fast-path 자체는 입력검증/dispatch 만.

### 3.3 listenKey redaction (#21 Codex S2)
listenKey 는 connect URL 에 직접 삽입(`{base}/{listenKey}`). websockets `InvalidURI`(malformed URL) 가 URL 을 str() 에 담음(실증). → `_redact`=`str(value).replace(self._listen_key,"***")` 가 연결경로 예외 로깅(disconnect/thread-crash)에서 마스킹.

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa binance futures WS SOTA(공식 connector reconnect/combined-stream) → research.md.
- [x] ② 구조매핑 — 6파일 dormant/LIVE + 공개vs계좌 갈래(본 §2).
- [x] ③ 정밀감사 — safety-reviewer 1렌즈(4파일 REFUTE) + 리드 read(user_data_stream) + websockets 누수 실증.
- [x] ④ 검수 — **Codex xhigh(user_data_stream 2번째 렌즈)**: read-only CONFIRM·delta/ghost-drop CONFIRM correct·testnet CONFIRM, listenKey 누수 S2·base_url latent S0-hardening·stop S3 적발.
- [x] ⑤ 보완 3건 — listenKey redaction·base_url mainnet-reject 가드(§2)·keepalive thread join.
- [x] ⑥ 재검수 — pytest 18(user_data_stream, 회귀 4) + 45(ws 전체) PASS + import OK.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #21.

---

## 5. 감사보고서 (S0~S3)

**결론: S0=0 · S1=0(live).** fast_path order-path 누수 0(notify-only dormant)·mainnet 계좌 0·reconnect 폭주 0·user-data read-only·delta 정합 correct(test-locked). ⭐S2 1건(listenKey 로그 누수) + latent S0-hardening(base_url) + S3(cleanup) → 수정 완료.

### ⭐ S2 — listenKey 로그 누수 (websockets InvalidURI 실증, 수정 완료)
listenKey(계좌 user-data 세션토큰)가 connect URL 에 삽입 → websockets 15.0.1 `InvalidURI` 가 URL 을 예외 str 에 담음(실증) → raw 로깅 시 누수(stdout+RotatingFileHandler). `_redact` 마스킹(#20 telegram token redaction 과 동일 패턴, 캠페인 일관 하드닝).

### ⭐ latent S0-hardening — base_url mainnet-reject (§2 자기완결)
Codex 적발: `__init__` 이 base_url 임의 주입 무검증 → 계좌 user-data 가 mainnet 에 붙을 수 있는 *파일 단독* gap(현 배선은 testnet). `fstream/fapi.binance.com` host 시 fail-CLOSED → §2 불변식을 bot.py 배선 의존 없이 자기완결.

### backlog (defer)
- close_listen_key stop() 배선(S3) · forming-candle 소비 일관성(#4/#5 영역) · aggTrade idempotency(fast_path) · fast-path executor 승격 시 order-path 계약 테스트 + Codex 교차.

> **인프라 6/7** — 다음 backtest(1 leaf, 마지막).
