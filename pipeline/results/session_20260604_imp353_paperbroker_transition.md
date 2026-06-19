# IMP-353 — full 메인넷-가격 PaperBroker 전환 (코드 완료·gate CLEAN)

> 2026-06-04. IMP-352 의 "full(대기)" 작업. 테스트넷 net-R 무효(가짜 SL 오염) 근본 해결책.
> 상태: **코드 완료, Codex 3라운드 적대검증 S0/S1=0, 활성화 대기**(주인님 go 필요).

## 목표

테스트넷(binance_virtual) 체결 venue 의 마크/체결 가격이 메인넷과 무관하게 튀어(+6% 스파이크) 가짜 SL 을 유발 → net-R 성능검증 오염(IMP-352 발견). 해결: 체결을 **메인넷-가격 PaperBroker** 로 라우팅(`submit_order(market_price=signal.entry_price)`=메인넷 캔들 기반) → PnL 메인넷 좌표 = 완전 정직. interim(IMP-352, authority=mainnet_public)은 트리거만 메인넷; full 은 체결까지 메인넷-가격.

## 플래그 (env, 단일 IMP=단일 게이트)

| 플래그 | default | 효과 |
|---|---|---|
| `CRYPTO_BROKER` | `binance_virtual` | `=paper` 시 PaperBroker 활성. 미설정=현행 라이브 무영향(롤백) |
| `CRYPTO_PAPER_PERSIST_ENABLED` | `1`(ON) | paper 전체 SSOT(포지션+현금) 디스크 영속. `=0` in-memory only |
| `CRYPTO_PAPER_POSITIONS_LOCK_ENABLED` | `1`(ON) | scan↔monitor write-write race RLock 직렬화. `=0` no-op(롤백) |

## 변경 파일

1. **engine/execute/execution/paper_broker.py** (핵심)
   - 스레드안전: `_position_guard()`(RLock, binance_virtual 동형) — `submit_order` preflight+RMW, `place_protective_orders`, `positions` getter 직렬화. (scan-thread entry ↔ monitor-thread reduce-only exit 동시 `_positions` mutate race 차단.)
   - `submit_order` 재구조화: preflight+포지션/현금 RMW 를 guard 내부, fill 로직을 `_fill_locked()` 추출, `_record_order`/`_save_positions_to_disk` 는 락 밖(I/O 가 SL 집행 블로킹 안 함), 영속은 FILLED 일 때만.
   - 전체 SSOT 영속: `_save_positions_to_disk()`(positions+cash, snapshot under guard, `_save_lock` 으로 전체 save 직렬화 → stale snapshot overwrite race 차단, atomic tmp+replace), `_load_state_from_disk()`(부팅 시 복원), `_deserialize_position()`(enum/datetime 파싱). 거래소 reconcile 부재 → 디스크=유일 SSOT(binance_virtual 은 metadata-only).
2. **config/settings.py**: `paper_positions_path` 필드(`data/positions_paper.json`).
3. **engine/execute/execution/dynamic_tp_reanchor.py**: mode 게이트 `!= "binance_virtual"` → `not in ("binance_virtual","paper")`, reason `mode_not_testnet`→`mode_not_validation_venue`.
4. **engine/learn/ai_native/entry_parameter_policy.py**: `is_enabled` 게이트 `(binance_virtual, paper)`. (3·4 = paper 도 동일 비실거래 검증 venue → 전략 geometry 동일 보존.)
5. **bot.py main()**: `CRYPTO_BROKER` 플래그·`_paper_mode`; testnet 키 hard-exit paper skip; paper 시 `os.environ["CRYPTO_PRICE_AUTHORITY"]="mainnet_public"` 강제(불변식); broker 선택(PaperBroker); testnet WS·user_stream·fast-path skip; **add-on(scan) / dirty(monitor) 시 broker SSOT 재영속**(post-fill pyramid_legs/SL/AI-Native mutation 유실 차단).
6. **tests/conftest.py**: autouse `CRYPTO_PAPER_PERSIST_ENABLED=0`(테스트 격리 — 공유 파일 누설 차단, binance_virtual reconcile=0 와 동일 패턴).
7. **tests**: dynamic_tp/entry_param mode 게이트 테스트 2건 갱신(paper=enabled/live=blocked) + 신규 paper 테스트 4(persistence round-trip[post-fill mutation 포함]·persist-disabled·mode-gate ×2).

## 호환성 감사 (실코드 확인)

- Executor: `positions`+`submit_order` 만 사용 → PaperBroker 보유. ai_native action_executor → `submit_order_with_risk_gate` → `cash_balance`/`positions`/`submit_order`. ✅
- bot.py testnet-전용 broker 호출(`_client`·`resync`·`reconcile_runtime`·`refresh_reconcile_snapshot`·`_save_positions_to_disk`·`update_reconcile_snapshot_from_user_stream`) 전부 hasattr/callable 게이트 → PaperBroker 미보유분 safe skip. ✅
- 가격 경로: `_get_mark_price`/`_get_valuation_price`/`_ws_price_for_monitor_enabled` 모두 testnet-WS 분기를 authority∈{binance_virtual,hybrid} 로 게이트 → mainnet_public 에선 mainnet REST(BinanceLiveClient). ws_client=None 은 이미 게이트오프된 fallback 제거일 뿐. ✅
- `place_protective_orders` 는 binance_virtual 내부에서만 호출 → paper 미도달. ✅
- 신규 진입: executor 가 structural_stop/stop_floor 변환 SL/TP/style 을 OrderRequest 에 담아 제출 → PaperBroker 가 생성 시 저장 → fill-time persist 캡처(post-fill mutation gap 없음). ✅

## 검증

- `python3 -m pytest tests/ -q` → **3374 passed / 0 failed** (3370 baseline + 신규 4).
- `scripts/safety_invariant_check.py` → **PASS**.
- 격리 offline smoke: open→영속→재시작 복원(SL/cash/qty/signal_engine/pyramid_legs)→청산 round-trip 정확, 50회 연속 save 무손상.
- **Codex(gpt-5.5) 3라운드 적대검증** (read-only, xhigh):
  - R1 design: S1(restart persistence) 등 사전 발굴 → 설계에 persistence 포함.
  - R2 code: S1 4건 발견 — ①stale snapshot overwrite race ②AI-Native dirty 미영속 ③positions getter unlocked(S2) ④(R3) add-on post-fill 미영속.
  - R3 fix verify: 전부 해소 확인 → **gate CLEAN, accepted S0/S1 = 0**.
  - 모든 finding 실코드 대조 후 채택(0-A). pre-existing/오탐 분리.

## 활성화 (대기 — 주인님 결정)

```bash
# .env
CRYPTO_BROKER=paper
# 그 후 봇 재시작 (PID 17055 중단 → Telegram 409 회피 위해 기존 봇 먼저 정지)
bash scripts/restart_bot.sh --force
```

⚠️ **활성화 = 관측 venue 를 테스트넷→페이퍼로 전환하는 큰 갈림길** → 주인님 go 필요.
**활성화 전 권장 후속**(Defer S3): dashboard/ledger_audit 가 현재 testnet 잔고·가격·`positions_binance_virtual.json` 만 인식 → paper 활성 시 표시·감사 불일치. paper-awareness 추가 후 cutover 권장.

## Defer (S2/S3 — IMP-353 gate 무관)

- **S2 (pre-existing)**: `engine/risk/risk/event_position_reducer.py:241` `broker.execute(req)` 호출 — `Broker` protocol 은 `submit_order` 만 정의, **양 broker(paper·binance_virtual) 다 `execute()` 미구현** → 이벤트 전 포지션 축소가 try/except 로 silent fail. IMP-353 신규 아님(별건 수정 필요). → spawn_task 등록.
- **S3**: `config/settings.py validate()` 가 paper mode 에서도 `binance_virtual_base_url` 검증 → 무관한 testnet URL 오설정이 paper 기동 차단 가능(default 정상이라 실위험 낮음).
- **S3**: dashboard `_active_modes()`/balance/price 가 `CRYPTO_BROKER=paper` 미인지 + ledger_audit positions 파일 경로 binance_virtual 고정 → 위 "활성화 전 권장 후속".

## 후속 — dashboard/audit 표시 paper-awareness (완료, 같은 세션)

주인님 지시("활성화 전 후속 먼저") → IMP-353 Defer S3 처리:
- **engine/infra/ops/crypto_dashboard_state.py**: `_fetch_ticker_last_price(base_url, venue)` 코어 추출 → `_fetch_testnet_last_price`(기존 유지)+`_fetch_mainnet_last_price`(신규, venue 캐시키 분리); `_is_paper_broker(env_path)`(CRYPTO_BROKER/BOT_MODE=paper); `_fetch_paper_cash_balance`(positions_paper.json cash); `_active_modes` paper 인식; `build_open_positions` paper→mainnet 가격; `load_crypto_data` balance paper→paper_ssot.
- **scripts/crypto_ledger_audit.py**: `_default_broker_positions_path()` — CRYPTO_BROKER=paper(shell env 또는 .env, 견고 파싱)→positions_paper.json. `--broker-positions` default venue-aware.
- 신규 테스트 4(mainnet price·캐시 격리·_is_paper_broker/_active_modes·paper cash). 전체 **3378 passed/0 fail**, safety PASS.
- **Codex 검증**: open-pos mark/uPnL(mainnet)·balance(paper SSOT)·audit-path = OK.

## ⛔ IMP-354 — venue-분리 trade ledger (활성화 HARD 선결자, 신규 발견)

Codex 가 dashboard 후속 검증 중 **S1** 발견: `data/trade_log.json` 은 venue 무구분 SSOT → dashboard closed PnL/net-R/growth/epoch/engine stats(`reconstruct_positions(trade_log.json)`, crypto_dashboard_state.py:1255~) + **학습루프**가 paper 활성 시 **과거 binance_virtual 가짜-testnet net-R 혼입**. order-log 는 이미 venue 분리되나 paired trade_log·CleanPosition 에 venue 필드 없음.
- **영향**: trade_log.json 소비처 ~24개 = learning_loop SSOT(self_evolution·attribution·data_rollup·daily/weekly_review·threshold_advisor·suppression·Kelly) + analytics.
- **방향(설계 필요)**: ①venue-routed 경로(trade_log_paper.json) ②venue 태그+active-venue 필터.
- **§6: learning_loop 변경 → Codex+Quant 둘 다 감사 필수**(학습 오염=전 엔진 오염). 별도 집중 세션 권장(이 세션에서 rush 안 함 = "차근차근/미흡없도록" 준수).
- **= `CRYPTO_BROKER=paper` 활성화의 HARD 선결 조건.** paper 미활성이라 live 영향 0.
- 부수: `scripts/phase_3r_validate.py` positions 경로 하드코드도 venue-aware 화(S2).

### IMP-354 구현 완료 (같은 세션, 주인님 허락 후 착수 — gate CLEAN)

**Option B (기존 `mode` 태그 필터)** — Codex 설계 자문 채택. trade_log 모든 엔트리에 `mode` 존재(라이브가 settings.mode 태깅) → active venue 만 학습/성과 계산.
- **신규 `engine/learn/review/ledger_venue.py`**: `active_ledger_venue`/`resolve_active_venue`(flag·env=boundary, 학습함수 순수성 보존)/`filter_trades_by_venue`(순수)/`ledger_venue_filter_enabled`.
- **`reconstruct_positions(trades,*,venue=None)`** 순수 prefilter + **`build_learning_positions(venue=)`** passthrough. 순서 venue→reconstruct→window→trade_style→fill_guard.
- **소비처 venue 적용**: Kelly R-history(trade_logger **module+instance** get_pnl_r_history·status·get_stats_by_engine·_r_history_from_positions) / self_evolution(load_clean_engine_cells·run_evolution_from_trades→scheduler 위임) / dashboard(load_crypto_data·_build_system_diagnostics) / paired_trade_status(readiness gate) / ledger_audit(run_audit false-orphan 차단).
- **cross-venue pairing 차단(Codex S1)**: log_trade module+instance close-matcher + merge_addon 에 `mode==` 가드.
- **conftest 격리** `CRYPTO_LEDGER_VENUE_FILTER_ENABLED=0`(fixture default mode=paper vs active=binance_virtual 충돌 회피) + **신규 테스트 7**(인스턴스 Kelly 경로·cross-venue 차단 포함).
- **검증**: 3385 passed/0 fail, safety PASS. **§6 Codex+Quant 듀얼 적대감사 — gate CLEAN(S0/S1=0)**. 발견·해소 S1 2건: ①dashboard 전체-reconstruct 혼입 ②봇 런타임 **instance** Kelly get_pnl_r_history venue 누락. Quant: prefilter 가 partial/full 병합·fee·gross/net/R 의미 보존 확인.
- **현재 no-op**(데이터 전부 binance_virtual=active venue). 롤백 `CRYPTO_LEDGER_VENUE_FILTER_ENABLED=0`.
- **Defer S2**: dashboard entry_algorithms/recent_trades/chart_markers paired 표시 필터·suppression 배선 시·read-only 도구 `--venue`·audit detect_mode_mismatch full-trades 별도검사·phase_3r_validate 경로 하드코드.

### 활성화 경로 (IMP-353/354 선결 완료 — 주인님 go)

```bash
# .env
CRYPTO_BROKER=paper
bash scripts/restart_bot.sh --force   # PID 17055 중단 후 paper 부팅
```
⚠️ 관측 venue 테스트넷→페이퍼 전환 = 큰 갈림길 → 주인님 결정.

### 활성화 완료 + 후속 (2026-06-04 23:41~23:53, 주인님 허락)

1. **활성화**: `.env CRYPTO_BROKER=paper` → 봇 재시작. 검증: PaperBroker 초기화·paper mode·authority mainnet_public·testnet WS/stream skip·0에러. 사전 미청산 0건(버려진 포지션 없음).
2. **텔레그램 /상태 표시 누수 수정**: 주인님이 paper인데 "실현(오늘) -20.86(14건)"이 떠 의문 제기 → 원인=`_status` today-pnl(bot.py:3692) `reconstruct_positions` 가 venue 미필터(과거 binance_virtual 표시). **수정**: `venue=resolve_active_venue()` 추가 → paper venue 면 오늘 paper 청산만(현재 0건). 검증: venue=paper→0건, OFF→13건(과거 누수 확인). (잔고 5000=하드코딩 아님, `STARTING_BALANCE_USDT` env.)
3. **가짜 SL 데이터 정밀 삭제(주인님 "불건전 테스트넷 버퍼 기록 삭제")**: 오늘 SL 청산 손실 short 3건을 **메인넷 OHLC(보유 시간대)로 가짜 여부 검증**:
   - SOLUSDT(-74.92, HARD_SL): 보유 18:30~19:06 메인넷 high **68.89 < SL 69.90** → ⛔ **가짜 확정**(테스트넷 72.53 스파이크). **삭제**.
   - XRPUSDT(-34.24, HARD_SL): 메인넷 high **1.1987 ≥ SL 1.1956** → ✅ 정상(메인넷도 발화) → **보존**.
   - BTCUSDT(-1.04, TRAILING_SL, 괴리 -0.4bps): 정상 트레일링 → **보존**.
   - → "의심"이던 XRP/BTC 는 검증으로 정상 판명 → 정상거래 오삭제 방지(0-D). **SOL 가짜 1포지션(2 row)만 삭제**. 백업 `data/trade_log.backup_20260604_2343_imp354_fakeSL_sol.json`(385 rows). trade_log 385→383. reconstruct 정상·quarantined 10→10(orphan 0).
4. **봇 재시작**(PID 38969, paper, 표시필터+청소 ledger 적용). 회귀 3385 passed/0 fail. 봇 0에러(gemini 429 는 외부 LLM rate-limit, 무관·graceful).

**잔여 S2(defer)**: dashboard(crypto_dashboard_state) entry_algorithms/recent_trades/chart_markers paired 표시 venue 필터(telegram /상태는 위에서 수정 완료).

## ⛔ 정정 (2026-06-05): 실제 웹 대시보드 = STOCKBOT_V3 (9101), V2 진단은 오진

**최신 운영 대시보드는 `http://127.0.0.1:9101` = STOCKBOT_V3 `python -m dashboard.app`** (cwd `/Users/ljm/STOCKBOT_V3`). V2(`pnl_server.py`, 포트 9000)는 구버전 — 건드리지 말 것.
- **V3 는 `crypto_dashboard.json` 을 직접 읽는다**(`dashboard/app.py:30` DEFAULT_CRYPTO_STATE, `crypto_reader.py::state()` 매 호출 라이브 read, `/api/crypto` 가 raw state 통째 반환 → `venue_comparison` 이미 노출). **즉 CRYPTO 측 crypto_dashboard.json 수정(venue 필터 + venue_comparison)이 정확한 소스였음** — V2 진단은 헛다리(V2 코드는 미수정, 읽기 진단만).
- **봇 재시작(2026-06-05 16:16 UTC)으로 crypto_dashboard.json 재생성 → 9101 paper-clean 확인**: status today -0.46·2건·승률50%·balance_source=paper_ssot. venue_comparison: binance_virtual 166건·25.9%·-494.69 / paper 2건·50%·-0.46.
- **✅ V3 비교 시각화 완료 (2026-06-05, 직접 구현)**: STOCKBOT_V3 `dashboard/templates/index.html` 에 ①테스트넷↔paper **비교 카드**(table 헬퍼: 청산수/승률/net PnL/avg net-R/PF + active 배지 + 전환시각) ②**누적 곡선 오버레이**(`renderVenueCurve`: 테스트넷 누적선 회색 + paper 누적선 초록 + paper 전환 수직 점선마커, 별도 canvas `#ctVenueCurve` — 기존 P&L 차트 무수정). 데이터=`venue_comparison.series`(CRYPTO `build_venue_comparison` 에 venue별 일별 누적 net_pnl 시계열 추가). 검증: node --check PASS, 9101 HTTP 200+코드 서빙, series 라이브(테스트넷 9pts/-494 vs paper 1pt/-0.46). 브라우저 새로고침 반영(템플릿 매요청 재읽기). V2 진단 섹션·V3 칩 폐기.

### 9101 데이터 모순 2건 수정 (2026-06-05, Codex gate CLEAN)
주인님이 9101 에서 "청산내역 순P&L +1.00/+0.53(이익) vs KPI 오늘 -0.46(손실)" 모순 + "export 오프라인" 지적.
1. **순P&L 진입 수수료 누락 버그 (수정)**: `_enrich_trades_with_pairs` 가 청산행 net_pnl 을 `gross−청산fee`만 계산(진입 fee 는 `_parse_order_log` 가 별도 진입 fill 행에 분리 기록 → 청산행 표시 누락). KPI(reconstruct, 양쪽 fee)는 정확. **수정**: opener 매칭 시 진입 fee 를 청산 비율만큼 안분 차감(`net=gross−청산fee−opener_fee×청산qty/진입qty`), recent_trades 는 matched(entry≠None)만(orphan 제거, paired 부재 시 전체 fallback). 검증: 청산내역 net 합계 −0.4616 == KPI today == venue_comparison.paper. **Codex: S0/S1=0**(full/partial/add-on 합산 reconstruct 일치, KPI 경로 무회귀). **핵심 발견**: 스캘프(BTCUSDT 5x, 0.06% 타이트)가 가격은 맞춰도 왕복 수수료(~2 USDT/2500 notional)를 못 이겨 net 손실 — 메인넷-가격 net-R 이 fee-drag 를 정직히 드러냄(paper 전환의 핵심 가치 입증).
2. **"export 오프라인 — 봇 루프 미가동" 오탐 = 근본 수정 완료 (Codex gate CLEAN)**: 근본 원인 = dashboard `loop_running` 이 `_read_healthcheck(healthcheck.log)` state_age<10min 에만 의존 → 별도 healthcheck 프로세스 미가동 시 봇 정상인데 stale(25.9분)→"미가동" 오탐. **근본 수정**: loop_running 을 봇 자신의 scan heartbeat(`_state.last_scan_at`)+실제 pid 기준으로(봇이 export 시 주입) — `_scan_age_min`/`_dash_loop_stale_min`(default 12분, env `CRYPTO_DASH_LOOP_STALE_MIN`) 신설, `_build_system_diagnostics`/`build_crypto_dashboard_state`/`export_crypto_dashboard`/bot `_maybe_export_crypto_dashboard` 에 scan_heartbeat_iso/runtime_pid passthrough, `pid=runtime_pid or hc_pid`, bot_state boot-seed(첫스캔 전 None 창 제거), stale 경고 임계도 `_dash_loop_stale_min` 으로 통일 + 라벨 "스캔 heartbeat". scan_heartbeat 부재(standalone/test)면 healthcheck.log fallback(legacy 보존). **검증**: loop_running=True·pid=현재봇·state_age 0.14분·alerts=['ok'](loop_down/stale_state 없음). Codex S0/S1=0. healthcheck.log 의존 제거. **Defer S3**: cpu_pct/etime 는 여전히 healthcheck 파싱(loop 판정 무관).
3. S2/S3 defer: per-partial entry-fee FIFO 미복원(총합은 정확)·symbol+분 매칭 키 경계·opener qty=0 fallback 보수오차.

---

## (폐기) 이전 오진: 웹 대시보드 = STOCKBOT_V2 (위 정정 참조)

주인님이 웹 대시보드 데이터 이상(승률 100%·청산1 vs 누적 -221 모순) 지적. **진단 결과 웹 대시보드는 CRYPTO 와 무관한 V2 독립 복제본**이라 이번 IMP-353/354 수정이 반영 안 됨. V2 칩 세션이 아래 진단을 반영해야 함:

- **이중구현**: V2 `web/backend/pnl_server.py` 가 crypto 로직 자체 복제(`load_crypto_data`/`_active_modes`/`_load_paired_trade_log`/`_fetch_testnet_usdt_balance`). crypto_dashboard.json 안 읽고 CRYPTO 원시 파일 직접 읽음.
- **V2 현재 실제 출력**(2026-06-05 직접 실행): `_active_modes()={'virtual'}`(BOT_MODE=binance_virtual 기준, CRYPTO_BROKER=paper 무시) → total_trade_count=338·win_rate=24.6%·total_usdt=-509.77·balance=4385(testnet_api). **즉 웹은 paper 아니라 테스트넷 표시 중.** 스크린샷의 모순 숫자(잔고4999/누적-221/청산1/승률100%)는 CRYPTO_BROKER=paper 켠 직후 전환 중간 혼합상태 캡처.
- **order-log 오염**: `reports/paper_orders.jsonl`(888행)·`binance_virtual_orders.jsonl`(7029행) 둘 다 과거 누적, venue/시점 경계 없음. ⛔ **paper 의 깨끗한 소스는 order-log 아니라 `data/trade_log.json` 의 mode=paper**(라이브 봇이 settings.mode 로 태깅, 현재 1 open). balance 는 `data/positions_paper.json` cash.
- **V2 수정 범위**: ①venue 인식(CRYPTO_BROKER=paper → paper, `_active_modes`) ②paper 데이터 소스를 trade_log mode=paper + positions_paper.json 으로(order-log 오염 회피) ③balance paper_ssot ④venue_comparison(테스트넷 vs paper) ⑤dashboard.html 비교 카드 + 누적곡선 전환마커. CRYPTO `engine/infra/ops/crypto_dashboard_state.py`(build_venue_comparison 등) + `engine/learn/review/ledger_venue.py` 패턴 미러. **STOCK 대시보드 공유 서버라 V2 테스트 필수**.
- 결정(2026-06-05): 인라인 급수정 risk(STOCK 깨짐) → **칩 집중 세션으로 분리**(주인님 승인). CRYPTO 측(텔레그램 /상태·학습 venue·데이터정리)은 완료·가동 중.

## CRYPTO 측 후반 변경 — 최종 Codex 적대검수 (2026-06-05, gate CLEAN)

세션 후반 CRYPTO 변경(텔레그램 /상태 venue·dashboard paper-awareness·venue_comparison·ledger_audit venue default·SOL 가짜 삭제)을 Codex 재검수 → **accepted S0/S1 = 0 (gate CLEAN)**. 전체 **3391 passed/0 fail**. Codex 가 ledger_audit `--json`(total_trades=387·0 issues)·SOL 삭제 무결성(2건 삭제·dangling 0·win 보존·paper venue 무관)·venue=None 백compat 직접 확인.
- 수정: build_open_positions docstring stale 주석(testnet→paper/mainnet 분기) 정정.
- **Defer S2(표시 전용, 손익/학습 무관 — 웹 대시보드 칩 또는 후속)**:
  1. `build_open_positions` opener enrich(`_load_open_openers`)가 전체 trade_log 의 pair_id=None opener 사용(venue 미필터). position_state/positions_paper empty 면 무영향 — closer pair_id 차감 방식 권장.
  2. dashboard `changelog` build_id `trade_count` 가 전체 trade_log opener 카운트(표시 숫자만, 손익/학습 무관).
  3. venue helper shell `CRYPTO_BROKER` > .env 우선 vs dashboard `.env` 우선 — stale shell env 시 표시 경로 갈릴 수 있음(현재 shell 미설정 무영향).

## 롤백

`.env CRYPTO_BROKER` 미설정/`=binance_virtual` → 현행 경로 byte-for-byte 복귀(Codex 확인: default path 무변경).
