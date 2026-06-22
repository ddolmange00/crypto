# infra/ws — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #21 leaf. engine 미러 = `engine/infra/ws/` (1620 LOC, 6 파일). WebSocket 실시간 마켓데이터 인프라 — 공개 스트림(aggTrade/depth/forceOrder/kline/markPrice) + 계좌 user-data(ACCOUNT_UPDATE).
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/infra/ws/plan.md`.
> 검수 = safety-reviewer 1렌즈(fast_path+ws_client+dispatcher+candle_buffer, REFUTE) + 리드 직접 read(user_data_stream) + **Codex xhigh(user_data_stream 단일파일 2번째 렌즈)** + 자급검증(websockets 누수 실증 + 4 회귀테스트).

---

## 2026-06-22 — ① 자료조사 (binance futures WS client reconnect/resilience SOTA, exa)
- ⭐**binance-futures-connector-python**(공식): `UMFuturesWebsocketClient(stream_url="wss://fstream.binance.com")` — combined(`/stream`) vs single(`/ws`), aggTrade=100ms 집계(insurance/ADL 제외), on_message/open/close/error/ping/pong 콜백. 표준 reconnect/heartbeat 패턴.
- **CRYPTO 대조**: `binance_ws_client.py`=asyncio-native combined-stream + supervisor(지수 backoff 1/2/4/8/30 + cap·heartbeat). `user_data_stream.py`=listenKey 기반 ACCOUNT_UPDATE(testnet 전용). SOTA 정렬. 갭=aggTrade dedup(idempotency)·forming-candle 소비 일관성(아이디어).

---

## 2026-06-22 — ③④⑤ 정밀 감사 (safety-reviewer 1렌즈 + 리드 read + Codex xhigh)

### 결론: **S0 = 0 · S1 = 0** (live). ⭐**S2 = 1(listenKey 로그 누수, 실증)** + latent S0-hardening(base_url) + S3(cleanup) → 보완 완료.

### 렌즈 A — safety-reviewer(fast_path/ws_client/dispatcher/candle_buffer, REFUTE)
- ⭐**fast_path order-path 누수 = NO**: `FastPathRunner` 발화는 `signal_callback` 한 곳뿐, bot.py 콜백 `_fast_path_signal_handler`(bot.py:954-973)=**notify-only**(telegram+로깅). executor/broker/SL/청산 호출 0 → risk_gate/kill_switch 우회 *가능 경로 자체가 없음*(주문 안 함). **dormant**(`CRYPTO_WS_FAST_PATH_ENABLED` default OFF + not paper 게이트).
- **mainnet 계좌 누수 = NO**: `DEFAULT_WS_BASE`=testnet, 공개 4스트림만(`_build_stream_names` :122-133), listenKey/userData 없음. mainnet 상수 존재하나 런타임 선택 불가. 설령 mainnet=공개 마켓데이터 GET=§2 허용.
- **reconnect backoff = YES**: 지수(1,2,4,8,30)+상한, stop/restart wake. tight-loop 아님. 콜백 예외 격리(stream 생존). candle close-guard(`k.x` closed 일 때만 enqueue).
- S1-uncert: forming-candle 경합(소비측 bot_loops/scalp = #4/#5 영역, candle_buffer 자체는 clean) → defer. S2-uncert: aggTrade dedup 부재(dormant·window 감쇠·발화 OBI 의존) → defer.

### 렌즈 B — 리드 read + Codex xhigh (user_data_stream.py = 계좌데이터 최고위험)
- ⭐**read-only = CONFIRM**(Codex): 주문/SL/청산/계좌변경 0. start/keepalive/`_handle_message`(:208-246)=cache 갱신 + on_update 콜백만. on_update 실배선=`_reconcile_snapshot` raw cache write(binance_virtual.py:1212-1245).
- ⭐**delta/ghost-drop 정합 = CONFIRM correct**(Codex): ACCOUNT_UPDATE `P`=변경 포지션만 push → 이벤트에 없는 심볼 drop 안 함, `pa=0`만 명시 flat 제거(:227-233, test-locked test:41-48). 재연결마다 REST baseline 재취득(:104-129) + is_fresh 게이팅(:131-140)이 stale destructive reconcile 차단(binance_virtual.py:1296-1314 TTL+mutation guard).
- **testnet 경계 = CONFIRM**(live): bot.py:927-932 base_url 미전달→testnet default. listenKey REST 콜백=binance_virtual testnet allowlist 통과.

### ⭐ 보완 적용 (3건 + 회귀테스트 4)
1. **listenKey redaction(S2, 실증)**: listenKey 가 connect URL(:179)에 직접 삽입 + `:202`/`:167` 가 `exc` raw 로깅. **websockets 15.0.1 `InvalidURI` 가 listenKey-URL 을 str() 에 담음을 실증**(`InvalidURI str contains listenKey? True`). 로그=stdout+RotatingFileHandler(CRYPTO_LOG_FILE). → `_redact(value)`=`str(value).replace(self._listen_key,"***")`, 연결경로 2 로깅 사이트 마스킹. (#20 telegram token redaction 과 동일 패턴.)
2. **base_url mainnet-reject 가드(latent S0-hardening)**: Codex 가 `__init__` 의 base_url 임의 주입 무검증 적발(:47,53,179). 계좌 user-data=mainnet 금지(§2)인데 파일 불변식이 bot.py 배선에만 의존 → `if "fstream.binance.com" in base_url or "fapi.binance.com" in base_url: raise ValueError`(fail-CLOSED, testnet 전용 자기완결). 현 배선은 testnet 이라 production 무영향, 미래 오주입 차단.
3. **keepalive 스레드 정리(S3)**: `stop()` 이 WS thread 만 join(5s)하고 keepalive thread 미join → `_ka_thread.join(timeout=2)` 추가.
- **회귀테스트 4**: mainnet base_url 거부(fstream/fapi 2종) + testnet 허용 + listenKey 마스킹. pytest 18(user_data_stream) + 45(ws 전체) PASS.

### 기타 (S3 — defer)
| sev | finding | 처리 |
|---|---|---|
| S3 | (해소) stop() keepalive join 누락 → 추가 | done |
| S3 | `close_listen_key()`(binance_virtual:473) 가 UserDataStreamClient.stop() 에 미연결 → listenKey 60분 자연만료까지 잔존 | backlog(콜백 배선 필요) |
| S1-uncert | forming-candle 소비 일관성(candle_buffer 는 저장만 clean, 소비=bot_loops/scalp #4/#5) | defer(소비측 추적) |
| S2-uncert | fast_path aggTrade dedup 부재(dormant·영향 경미) | defer |

### 생성 아이디어
1. ⭐**listenKey redaction**(=보완) — 계좌 토큰 로그 누수 차단. ⭐**base_url §2 가드**(=보완) — mainnet 계좌 fail-CLOSED.
2. **forming-candle 일관성 단일화**: `WSCandleBuffer.get_closed_only()` 헬퍼(마지막 미완봉 제외/close 플래그 동반) → scalp 소비가 미완봉을 확정봉 오인하는 latent gap 을 데이터레이어서 봉쇄.
3. **fast-path order-path 계약 테스트**: 향후 `_fast_path_signal_handler` 를 executor 직결로 승격 시, signal_callback 이 broker 직접 호출 못 하고 반드시 build_entry_decision→risk_gate→executor 경유하도록 강제하는 assertion(회귀 방지). + Codex 교차(승격 시점).

### 백로그
- close_listen_key stop() 배선 · forming-candle 소비 일관성(#4/#5) · aggTrade idempotency · fast-path 승격 시 order-path 계약 테스트+Codex 교차.
