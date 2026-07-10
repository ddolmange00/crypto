---
type: whitepaper
status: draft
updated: 2026-07-10
component: 08_infra_ops
question: 무엇 위에서 도나 (브로커·주문 lifecycle·상태 영속·스레드·운영)
flow: infra
---

# 08 인프라·운영 — 무엇 위에서 도나

> 이 백서는 매매 시스템의 **런타임 기반(substrate)** 을 답한다: 시스템이 어떤 프로세스·스레드 위에서 돌고(§1-1~1-3), 어떤 브로커 추상화로 주문을 내며(§1-4~1-5), 재시작 시 무엇을 복구하고 무엇을 잃는지(§1-6), 시장 데이터·알림·백테스트·운영 도구가 어떻게 배선되는지(§1-7~1-10)를 실코드 기준으로 서술한다. Part 1 은 현재 구현 그대로(추측 0, 미확인은 "미확인" 명기), Part 2 는 진단·자료조사·정점 재설계다.

---

## Part 1 — 기존 매매 시스템

### 1-1. 프로세스 모델 — 단일 프로세스 + flock 싱글톤

시스템은 **단일 OS 프로세스**로 돈다. 진입점은 `bot.py`의 `main()`(`bot.py:326`)이며, `python3 bot.py`로 기동한다. 프로세스가 하나여야 하는 이유는 실측 사고에서 왔다: 2026-05-24 두 봇 인스턴스가 동시에 가동돼 `trade_log` 동시 쓰기 + `broker._positions` 캐시 분리로 SOL SHORT 4건 중복 발주 + orphan 6건이 발생했다. 이 사고를 근본 차단하는 것이 **싱글톤 가드**다.

`main()` 최상단에서 `acquire_or_exit()`(`bot.py:334` → `engine/infra/state/singleton_guard.py:155`)을 호출한다. 구현은 **`fcntl.flock(LOCK_EX | LOCK_NB)`** 기반이다(`singleton_guard.py:215`):

- lock 파일을 `O_RDWR|O_CREAT|O_NOFOLLOW`로 열고(`:188-189`), 배타 비차단 락을 시도한다. 다른 인스턴스가 보유 중이면 `BlockingIOError`→`sys.exit(2)`(`:220-231`).
- 락 fd 를 모듈 전역(`_LOCK_FD`)에 보관해 프로세스 생존 동안 락을 유지한다(`:261`). fd 가 닫히면 flock 이 풀리므로 지역 변수로 두지 않는다.
- 프로세스 사망 시(정상 종료·SIGKILL 무관) OS 가 flock 을 자동 해제하므로 **stale 정리 로직·PID 파일 unlink 가 불필요**하다. 구 O_EXCL+unlink 패턴이 갖던 stale-simultaneous TOCTOU race 를 원천 소멸시킨 재설계다(2026-06-22, Codex S1 확정).
- lock 경로 기본값 = `~/.cryptobot/singleton.lock`(0700, 유저소유 — world-writable `/tmp` 회피). env `CRYPTO_SINGLETON_LOCK_PATH`로 재지정, `CRYPTO_SINGLETON_GUARD_ENABLED=0`으로 비활성(테스트용).
- caveat: flock 은 로컬 FS 전용(NFS 미보장), 비-POSIX(`fcntl` 부재)에선 no-op(경고). 본 배포는 단일 유저(macOS/Linux) 전용.

프로세스는 크게 두 부분으로 나뉜다: **메인 스레드**는 텔레그램 long-poll(`bot.start_polling()`, `bot.py:1050`)로 블로킹되고, 실제 매매·관리·관측은 아래 **백그라운드 데몬 스레드**들이 담당한다.

### 1-2. 스레드 구조 (데몬 12+2종)

`main()`이 spawn 하는 데몬 스레드 표. 모든 스레드는 `daemon=True`(메인 종료 시 함께 종료)이며, 대부분 `while True: ... time.sleep(interval)` 루프에서 매 tick `_state._shutdown_requested`를 확인한다.

| 스레드(name) | 진입함수(file:line) | 주기 | 역할 | 기본 활성 |
|---|---|---|---|---|
| `scan-loop` | `loops.py:998 _scan_loop` | 30s (`SCAN_INTERVAL_SECONDS`) | 진입 탐색 REST 스캔(`_run_scan_once`) + scenario watcher fire | ON |
| `position-monitor` | `loops.py:1239 _monitor_loop` | 5s (`MONITOR_INTERVAL_SECONDS`) | 보유 포지션 SL/TP·트레일·thesis 관리(`check_and_act`) | ON |
| `reconcile-bg` | `loops.py:1025 _reconcile_snapshot_loop` | 90s (`CRYPTO_BG_RECONCILE_INTERVAL_SEC`) | open 포지션 시 positionRisk fast-fetch → broker snapshot cache 갱신(monitor hot-path 격리) | ON |
| `safety-monitor` | `loops.py:1772 _safety_monitor_loop` | 10s tick(stable 300s·exchange 60s) | 스테이블코인 depeg·거래소 사고 감지 → kill_switch 자동 발동 + 상태변화 알림 | ON |
| `data-rollup` | `loops.py:975 _data_rollup_loop` | 60s tick(KST 일경계 게이트) | 어제 raw 집계(영구 보존) + 14일↑ raw gzip prune. read-only 위생 | ON(`CRYPTO_DATA_ROLLUP_ENABLED`) |
| `dashboard-export` | `loops.py:954 _dashboard_export_loop` | 10s (`CRYPTO_DASHBOARD_EXPORT_INTERVAL_SEC`) | `crypto_dashboard.json` 집계 export(display-only) | ON(`CRYPTO_DASHBOARD_EXPORT_ENABLED`) |
| `heartbeat` | `loops.py:692 _heartbeat_loop` | 1h (`CRYPTO_HEARTBEAT_HOUR`) | 텔레그램 alive ping(상태 메시지) | ON(=0 비활성) |
| `freq-kill-prune` | `loops.py:933 _freq_kill_prune_loop` | 60s (`CRYPTO_FREQ_KILL_PRUNE_INTERVAL_SEC`) | freq-kill deque 자동 해제 backstop(scan 죽어도 독립) | ON |
| `morning-bias` | `loops.py:1844 _morning_bias_loop` | 60s tick(13:30 UTC 발송) | 일일 방향성 바이어스 레포트 + STAND_DOWN 캐싱 | ON |
| `thread-supervisor` | `loops.py:910 _thread_supervisor_loop` | 60s (`CRYPTO_THREAD_SUPERVISOR_INTERVAL_SEC`) | 등록 4데몬 `is_alive()` 점검 → 사망 시 재기동 + 경보(§1-10) | ON(`CRYPTO_THREAD_SUPERVISOR_ENABLED`) |
| `ws-kline-consumer` | `loops.py:322 _ws_kline_consumer` | 이벤트(queue) | WS kline_1m closed → scalp 엔진 즉시 평가 → **enqueue-only**(build_entry_decision, 즉시발주 없음) | ON(`CRYPTO_WS_SCALP_ENABLED`), paper skip |
| `self-evo-scheduler` | `bot.py:699` (인라인) | 60s tick | 자가발전 스케줄러(매일 Loop A weapon_weight 학습·영속 + 주간 Loop C 소견) | **ON**(`CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED` default `"1"`) |
| `live-dd-monitor` | `loops.py:723 _live_dd_monitor_loop` | 60s | equity peak-vs-current DD 추적 → 경고/entry-only kill | **OFF**(`CRYPTO_LIVE_DD_MONITOR_ENABLED`) |
| `pending-maker-lifecycle` | `loops.py:1047 _pending_maker_lifecycle_loop` | 45s (`..._INTERVAL_SEC`) | ladder leg2 maker 주문 폴링→체결 흡수·귀속·취소 | **OFF**(`CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED`, registry inert) |

> **⚠️ self-evo-scheduler 는 default ON 이다(코드가 1차출처).** `scheduler_enabled()`가 `os.environ.get("CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED", "1")` 로 미설정 시 `"1"`(ON)을 반환한다(`self_evolution_scheduler.py:36`, 함수 docstring `:35`도 "default ON"). 반면 `bot.py:698` 주석("default OFF")과 `flow/SYSTEM_FLOW_MAP.md` A-1 의 "OFF" 표기는 **stale**(2026-07-02 도리 전환 후 미갱신) — 백서·코드 기준은 ON 이며, WFA 게이트가 mutation 을 방어하므로 ON 이 안전하다. env=`0`으로만 정비용 rollback.
>
> **데몬 표 재현 계약**: 위 표만으로 재기동 스케줄이 재현 가능하다 — 주기·기본활성·env 게이트가 각 행에 있고, 스케줄 상수는 `self_evolution_scheduler.py`(daily=KST 0시 `CRYPTO_SELF_EVO_DAILY_HOUR` `:50`, weekly=월 01시 `..._WEEKLY_WEEKDAY`/`_HOUR` `:54,:58`)에 SSOT. 단 `position-monitor` 주기는 **운영값 5s** 다: `_monitor_loop(interval_seconds: int = 30)` 함수 시그니처 default 는 30s 이나(`loops.py:1239`) production 은 `bot.py:644` 가 `settings.monitor_interval_seconds`(=5, `settings.py:118·556` `MONITOR_INTERVAL_SECONDS` 기본 5)를 인자로 넘겨 호출하므로 함수 default 30 은 미도달 dead default 다 — 표의 5s 가 실운영값.

추가로 WS 인프라 스레드가 있다(§1-7): `BinanceWSClient`(markPrice/aggTrade/kline_1m, testnet), `UserDataStreamClient`(ACCOUNT_UPDATE), WS fast-path runner(depth20, **OFF**). AI Native Orchestrator 는 별도 백그라운드 워커를 띄운다(`bot.py:826`, 기본 ON — 시나리오 5~15분 LLM 분석, position eval worker).

WS/fast-path 및 즉시진입 경로는 전부 **enqueue-only**다: WS scalp(`_ws_kline_consumer`)와 fast-path(`route_fast_path_signal_to_scenario`, `loops.py:574`) 모두 즉시 발주하지 않고 `build_entry_decision → maybe_enqueue_scenario`로 시나리오 큐에 적재만 하며, 실제 발주는 scan-loop 의 scenario watcher 가 가격이 zone 좌표에 도달했을 때 정규 `execute_signal` 경로로 수행한다. 이 두 경로도 kill_switch·grade·orphan·event guard 를 전부 fail-CLOSED 로 통과한다(`loops.py:456-529`, `:630-668`).

### 1-3. 공유 상태와 락 (`bot_app/state.py`)

모든 스레드는 `BotState` 싱글톤 `_state`(`state.py:70`)를 공유한다. 이 dataclass 가 broker·executor·risk_engine·scanner·notifier·bot·trade_logger·position_store·WS 핸들·엔진 싱글톤 등 라이브 컴포넌트 참조를 담는다(`state.py:24-62`). 동시성 제어는 **3개의 전역 락**이다:

| 락(state.py) | 보호 대상 |
|---|---|
| `_state_lock` (`:71`) | `BotState` 필드 read/write(broker·settings·bias verdict 등 참조 교체) |
| `_scan_execution_lock` (`:75`) | `_run_scan_once()` 직렬화 — 데몬 스캔(blocking)과 수동 `/scan`(try-lock, busy 시 skip)이 공유 엔진 풀(HTFSwingFailure 등 stateful)을 동시 evaluate 하는 race + 중복 전체 스캔 낭비 차단 |
| `_last_snapshots_lock` (`:80`) | `_last_snapshots`(dict[symbol→MarketSnapshot]) — REST scan 이 채우고 WS consumer·AI Native·monitor 가 읽는 스냅샷 캐시 |

부가로 WS kline 신선가 캐시(`_ws_latest_close_by_symbol` + `_ws_latest_close_lock`, `:88-89`)와 엔진 파라미터 결정 타임스탬프(`_entry_param_decision_ts_*`)가 있다. 진입 직렬화·브로커 내부는 별도 락을 쓴다(§1-5): executor 의 심볼당 `_ENTRY_LOCKS`와 브로커의 `_position_guard`.

주의: **엔트리락과 브로커락은 별개 임계영역**이다(SYSTEM_FLOW_MAP F8). executor `_ENTRY_LOCKS`(심볼당 진입 직렬화)와 monitor 측 `_position_guard`(브로커 포지션 dict 보호)가 심볼 단위 단일 임계영역이 아니라서, leg2-orphan 방어는 순서 규율(취소 우선 → 체결 확정)로 손수 관리한다. 이 계층 분리는 SL 무차단을 의도한 설계(IMP-353/367)로, 락 통합은 기각됐다(P6, `4a2358e`).

### 1-4. 브로커 추상화 — Broker Protocol, paper vs binance_virtual

브로커 인터페이스는 `engine/execute/execution/base.py`가 정의한다. 두 구현이 있고, `CRYPTO_BROKER` env 로 선택한다(`bot.py:361`):

| 구현 | env | 성격 | 가격 좌표 | 거래소 통신 |
|---|---|---|---|---|
| **PaperBroker** (`paper_broker.py`) | `CRYPTO_BROKER=paper` | 섀도우 브로커 — 인메모리 체결 시뮬 | **mainnet-public**(강제, `bot.py:375`) | 없음(디스크=유일 SSOT) |
| **BinanceFuturesVirtualBroker** (`binance_virtual.py`) | `binance_virtual`(**기본**) | 데모(testnet) 실주문 | testnet WS/REST | Binance Futures **testnet 전용** |

기본값은 `binance_virtual`(현행 라이브 경로). `paper`는 testnet 의 가짜 SL 가격 오염을 제거하려 메인넷-가격으로 PnL 을 계산하는 섀도우 모드로, IMP-353 불변식상 항상 `CRYPTO_PRICE_AUTHORITY=mainnet_public`을 강제한다(`bot.py:373-375`). paper 모드는 testnet 소켓을 일절 열지 않는다(WS·user-stream·fast-path 전부 skip, `bot.py:864·934·989`).

**실거래 절대 차단 불변식**은 `binance_virtual`에 하드코딩돼 있다. 모듈 docstring 이 "mainnet URL 을 자격증명이 있어도 거부"라 선언하고(`binance_virtual.py:3-4`), 클라이언트·브로커 생성자 둘 다 base_url 이 허용 testnet URL(`ALLOWED_BINANCE_VIRTUAL_BASE_URLS`, `config/settings.py:16`)이 아니면 `RuntimeError("Refusing to use a non-testnet Binance futures URL")`를 raise 한다(`binance_virtual.py:122`, `:746`). Settings 검증도 base_url 을 allowlist 로 강제한다(`settings.py:350-353`). **모든 발주는 단일 risk-gated Executor 를 경유**하며, 별도 mainnet 발주 경로는 존재하지 않는다(§1-5).

브로커 계약 표면은 3면(주문·포지션·잔고)이나, loops/scan/monitor 가 Protocol 밖 메서드(resting 계열·`_positions`·`_save_positions_to_disk`·`_position_guard`)를 직접 호출하고 `_mode=="paper"` 문자열 분기를 쓴다(F5 broker Protocol 누수 — P6 트리거-defer). 실제로 monitor 는 `hasattr(broker, "simulate_resting_fills")`·`hasattr(broker, "_save_positions_to_disk")`로 브로커별 능력을 감지해 분기한다(`loops.py:1538·1556`).

### 1-5. 주문 lifecycle — 단일 발주 경로

주문 경로는 **단일 리스크 초크포인트**로 수렴한다(불변식). 정확히 말하면: 모든 발주는 `Broker.submit_order`로만 나가고, **모든 submit 은 예외 없이 `risk_engine.evaluate_order`를 먼저 통과**한다 — 발주 지점 개수가 아니라 리스크 게이트가 진짜 단일 관문이다. 시스템 전체의 `broker.submit_order` 호출자는 3곳(①진입 `executor.py:1034` ②ladder leg2 `risk_submit.py:101` ③이벤트 축소 `event_reduce_executor.py:86`)이다. **정확히**: ①②와 ③의 프로덕션 경로는 `submit_order_with_risk_gate`(`risk_submit.py:78`)를 통해 submit(`:101`) 직전 `evaluate_order`(`:94`)를 거친다(`risk_submit.py:3-4` docstring 이 설계 의도 명시). 다만 **③ `event_reduce_executor.py:86` 그 자체는 `risk_engine is None` 일 때의 fallback 직행 라인**이라 full `evaluate_order` 가 아니라 `should_block_exit`(ALL_BLOCK)만 확인한다(`:76-86` — 미러 스윕 S2 봉합, reduce_only 청산 보존). **프로덕션은 risk_engine 을 주입**하므로 같은 함수의 `if risk_engine is not None:` 분기(`event_reduce_executor.py:62-66`)를 타 `submit_order_with_risk_gate`→`evaluate_order` 를 경유한다(코드 주석 `:69` 이 이 프로덕션 주입 경로를 명시). 즉 "세 발주 모두 리스크 게이트 통과"는 프로덕션 배선상 참이나, ":86 라인이 evaluate_order 를 호출한다"는 아니다(그 라인은 게이트 우회 방지용 ALL_BLOCK carve-out). 진입 발주 경로는 `Executor`에 집약된다(`engine/execute/execution/executor.py`):

**발주 시퀀스 (진입):**

1. **진입점** `execute_signal()`(`executor.py:246`) — scenario fire 가 zone 좌표 도달 시 호출. 심볼당 진입 락을 잡는다: `_entry_lock_for(symbol)`(`executor.py:87-99` — `_ENTRY_LOCKS` dict, 심볼당 `RLock`)로 동일 심볼 중복 발주를 직렬화하고, 락 안에서 `_execute_signal_locked()`(`:461`)을 실행한다.
2. **논리 조립** — thesis 빌드(D2 EV·D3 regime soft·무효화), `classify_grade`(단일 score 관문), 10-factor 사이징(`_compute_combined_mult` — 곱셈 본체 `executor.py:2313` 기준 `ev·seq·kelly·damper·grade·lves·confluence·vol_target·style_regime·trend_phase` → IMP-378 clamp; `:2164` docstring의 "9 factor"는 trend_phase 누락 stale — 상세는 04 §1.10)을 거쳐 수량·SL·TP·레버리지를 확정한다.
3. **⭐발주 seam #1** — `OrderRequest(...)` 조립(`executor.py:960`). strategy_id·fire_mode 가 생성자에 주입되고 leg2 까지 관통한다(P3 `d636e29`). 이 지점이 논리→발주의 유일한 관문이다.
4. **리스크 게이트** — `self._risk_engine.evaluate_order(request, context)`(`executor.py:1016` → `risk_engine.py:249`). `RiskDecision(allowed=not reasons, reasons=...)`을 반환하며(`:520`), 차단 사유를 전수 누적한다. **줄 범위 주의**: `:249-520` 은 `evaluate_order` 본체의 *공통·전단* 게이트(kill·universe·leverage·equity·loss·tier·correlation)까지이고, 여기서 side/reduce_only 에 따라 `_evaluate_entry`(`:623`)·`_evaluate_short_entry`(`:713`)·`_check_abs_notional_cap`(`:545`)·`_check_blended_addon_liq`(`:583`) 등 **dispatch 된 하위 평가자(`:545-742`)** 로 이어지며 아래 후반 게이트(abs notional·mark·per-order/trade·SL·청산버퍼)는 거기 있다. 게이트 항목(줄번호는 실호출 지점):
   - kill switch active / disk kill switch / **ALL_BLOCK 전면차단**(`:253-267`)
   - 심볼 universe 밖(`:276`) · 레버리지 cap 초과(`:281`)
   - equity/qty 유한성(`:289-299`) · risk_state 손상→**fail-closed**(`:306`)
   - daily loss limit(`:320`) · consecutive loss limit(`:322`)
   - tier cap(`:335-382`) · correlation guard(`:407-412`) · abs notional cap(`:578`)
   - blended add-on 청산버퍼(`:583-621`) · reduce-only 금지(`:630`) · max open positions(`:636`)
   - mark price 유효(`:641`) · per-order risk cap(`:650`) · **진입 SL 필수**(`:672`) · SL 방향성(`:677`) · per-trade risk cap(`:688`) · **근사 청산버퍼**(`:693`) · liquidation gate(F1, `:708`)
5. **진입 발주 지점** — `result = self._broker.submit_order(request, market_price=signal.entry_price)`(`executor.py:1034`). `execute_signal` 진입 경로에서 `submit_order` 호출은 이 **한 곳뿐**이며, RiskDecision 이 차단이면(`:1017`) 이 라인에 도달하기 전 blocked ExecutionReport 를 반환한다. binance_virtual 내부의 **raw 거래소 진입 발주도 단일 seam**이다(`self._client.new_order(...)`가 진입주문 emission 은 `binance_virtual.py:1688` 한 곳). ladder leg2 는 별도 risk-gated 자식 주문(`risk_submit.py`)이지 진입 경로의 두 번째 발주가 아니다.
6. **발주 후** — `_execute_signal_locked`(`:1035~`)에서: 실현손익 기록(`record_trade_result`)·trade_logger 진입 후크(`_log_entry_trade`)·ladder leg2 제출(`_submit_ladder_leg2`)·LLM 진입 sanity(fire-and-forget)·journal telemetry. **SL/TP 무장·position_state 갱신은 executor 가 하지 않는다** — SL/TP 는 OrderRequest 로 브로커에 실려 broker 의 `submit_order` 내부에서 무장되고, Position SSOT·SL 은 브로커가 소유한다(base.py `Position.set_stop_loss` 단일 no-retreat SSOT, `base.py:293-350`).

**kill_switch 는 우회 불가**다. `should_block_entry()`(`kill_switch.py:220`)는 디스크 상태 손상 시 **FAIL-CLOSED**(진입 차단)로 흡수하며(`:233-235`, IMP-361 S0), 청산(reduce_only)은 별도 `should_block_exit`가 처리해 포지션이 갇히지 않는다. WS/fast-path 경로의 kill 체크도 예외 발생 시 fail-CLOSED skip 한다(`loops.py:463-472`).

**체결 — PaperBroker (섀도우):**

- `submit_order()`(`paper_broker.py:202`) → `_fill_locked()`(`:224`). MARKET 은 `_apply_slippage(market_price, ...)`로 체결가 산출(`:267`), LIMIT 은 지정가 그대로 체결·슬리피지 0(`:265`). 수수료 = `qty × fill_price × fee_rate`(`:268`). 롱/숏 open·add·reduce·close 를 인메모리 포지션에 반영(`:275-291`).
- SL/TP 는 인메모리 메타로 보유하고, 실제 트리거는 position-monitor 가 매 tick mark 로 판정·집행한다.
- **resting LIMIT(ladder leg2)** 시뮬은 monitor 가 `simulate_resting_fills(mark_prices)`를 호출해 처리한다(`loops.py:1538`). 체결 판정은 P4 Slice-3a 로 등호포함 touch(구 낙관)에서 **penetration(지정가 관통 요구)** 으로 보수화됐다(`paper_broker.py:540-549`, env `CRYPTO_PAPER_RESTING_CONSERVATIVE_FILL` 기본 ON + 관통 delta `CRYPTO_PAPER_RESTING_PENETRATION_BPS` 기본 1bp; =0 시 등호포함 touch 롤백). 체결가 = 지정가(슬리피지 0). resting cross-check 는 `check_and_act` **이후** 실행돼, SL/TP 가 먼저 parent flat 을 반영한 뒤 부모 부재 leg2(고아)를 체결거부한다(`loops.py:1531-1549`).
- 디스크 SSOT: `_save_positions_to_disk()`(본체 `paper_broker.py:707`, positions_path mkdir `:768`)가 `data/ledger/positions_paper.json`에 atomic write, `__init__`에서 `_load_state_from_disk()`로 복원. (`:859`는 별개 — `_record_order` 의 order-log mkdir 이라 포지션 save 본체가 아니다.) 거래소 reconcile 은 없다(디스크가 유일 진실원).

**체결 — BinanceFuturesVirtualBroker (데모):**

- `submit_order()`(`binance_virtual.py:1651`) → testnet 에 실제 시장가/지정가 주문. **coid 멱등**: deterministic clientOrderId 를 심어 응답유실(timeout-after-match / 429·5xx 재시도) 시 double-fill 을 방지하고(`:81`, `:595`), 응답유실 후 `get_order`로 거래소 실체결을 확인해 정산한다(`:1690-1764`).
- **보호주문(STOP/TP) 발주** — `place_protective_orders()`(`binance_virtual.py:2087`). exchange-native protection(`is_exchange_native_protection_enabled()`) ON 시 STOP(clientAlgoId `sl-`, `:2140`)·TP(`tp-`, `:2166`)를 거래소 algo 주문으로 발주하고 그 coid 를 registry 에 보존한다(`:2273`). 별도로 disaster STOP(`dsl-`, `:2348`)이 backstop 으로 존재한다. 발주 실패로 coid=None 이면 skip.
- 포지션 SSOT = 거래소 positionRisk. 디스크(`data/ledger/positions_binance_virtual.json`)는 SL/TP/signal_engine 등 메타 보조. `_save_positions_to_disk()`(`:859`), `_reconcile_with_exchange()`(`:1065`).
- **user-stream reconcile** — `update_reconcile_snapshot_from_user_stream()`(`:1281`)이 ACCOUNT_UPDATE delta(변경 포지션만, `pa=0`→명시 flat 제거)를 raw cache 에 반영. 실 정합은 `reconcile_runtime`(`:1316`)이 수행하며 freshness 가드(`fetch_started_mono < _last_position_mutation_mono` 이면 destructive apply skip, cache TTL 60s)로 stale reconcile 을 차단한다. **ghost-drop 회계**: 거래소 부재 로컬 심볼은 drop-grace(env `CRYPTO_RUNTIME_RECONCILE_DROP_GRACE_SEC` 기본 180s) 밖일 때만 drop 하고, drop 시 orphan algo STOP 취소 + 별도 경로로 cash resync(`resync_cash_balance_with_exchange`, 300s)·실현손익 정산(`fetch_user_trades`)한다.

### 1-6. 상태 영속·재시작 복구 계약 (crash-only)

봇 기동은 정상 시작이든 크래시 후 재기동이든 **동일 경로**로 디스크 상태를 복구한다(별도 recovery 모드 없음 = crash-only 성격). `bot.py main()` 순서(SSOT = `flow/infra/state/plan.md §6`):

1. singleton_guard(`bot.py:334`) — 다중기동 즉시 abort.
2. broker 포지션 복구(`bot.py:435/438`) — paper=`_load_state_from_disk`(디스크=SSOT) / binance_virtual=`_reconcile_with_exchange`(거래소=SSOT, 디스크=메타) + **보호주문 boot 재무장**(§아래).
3. risk_state(`bot.py:442`) — `enable_persistence` → daily_pnl/연속손실 복원(KST 거래일 기준).
4. position_state 메타(`bot.py:479`) — `sync_from_broker`(broker=SSOT 강제, false orphan/mismatch 차단).
5. scenario_queue·cooldown·kill_switch·freq_kill·maker registry — 부팅 일괄 로드 아님. **최초 접근(lazy) 시 디스크에서 읽음**(on-demand SSOT).

**복구되는 상태 (디스크) — 상태별 계약:**

| 상태 | 소유자(file) | 영속 위치 | 복구 규칙 | 유실 허용 |
|---|---|---|---|---|
| scenario_queue | `scenario_queue.py:256 _load` | `data/state/scenario_queue.json` | lazy load, atomic save + fcntl lock. 손상/부재→`[]`(미전이, 안전) | 불가 |
| cooldown | `scenario_queue.py:218` | `data/state/scenario_cooldown.json` | lazy load, atomic save(부분쓰기 시 `{}` 차단) | 불가 |
| pullback_queue | `pullback_queue.py` | `data/state/` | scenario_queue 와 동일(atomic·fcntl) | 불가 |
| kill_switch | `kill_switch.py:220` | `data/state/kill_switch.json` | read-on-check. 부재→False, **손상→FAIL-CLOSED 진입차단**(청산은 안 막힘) | 불가(안전망) |
| freq_kill deque | `kill_switch.py:99` | `data/state/freq_kill_deque.json` | 최초 사용 시 복원, atomic persist. 실패→윈도우 재축적 | 부분(보수적) |
| risk_state(daily_pnl) | `risk_engine.py:93` | `data/state/risk_state.json` | 부팅 로드. **KST 거래일** 경계 리셋. venue mismatch→carry 안함. **손상→fail-closed** | 일 경계 리셋(설계) |
| 포지션(paper) | `paper_broker.py _load_state_from_disk` | `data/ledger/positions_paper.json` | `__init__` 로드, 디스크=유일 SSOT | 불가 |
| 포지션(binance_virtual) | `binance_virtual.py:1065 _reconcile_with_exchange` | 거래소 positionRisk(SSOT) + `positions_binance_virtual.json`(메타) | `__init__` reconcile, fetch 실패→disk-only degraded | 불가 |
| position_state 메타 | `position_state.py sync_from_broker` | `data/state/position_state.json` | 부팅 broker sync(broker=SSOT). atomic write | 불가(재시작 SL/TP 참조) |
| DD peak | `live_drawdown_monitor.py` | `data/state/live_dd_peak.json` | `__init__` disk peak 로드 → 현재 equity 와 max. 손상→재초기화(보수적) | 보수적(재초기화=감쇠 완화) |
| maker registry | `maker_order_registry.py` | 디스크 + `.unhealthy` quarantine | disk-backed, 손상→quarantine. **현재 inert**(leg2 미배선) | (inert) |

**보호주문 boot 재무장 계약** (`binance_virtual.py:2504 _rearm_protective_orders_on_boot`, binance_virtual 전용, `_reconcile_with_exchange` 성공 경로 끝에서만 호출 `:1164`):

- **거래소 통신 성공 경로에서만** 호출(disk-only 폴백 미호출 — verify 기준 부재). env `CRYPTO_BOOT_PROTECTION_REARM_ENABLED`(기본 ON) + `is_exchange_native_protection_enabled()` 둘 다여야 발동.
- 대상 = 복구 포지션 중 `stop_loss>0`. 전체 open algo 1회 조회 후 심볼별 재무장.
- **GAP-B**(거래소 STOP 부재): 디스크 복구 SL(ratchet 반영값)로 STOP 재발주(coid `sl-`).
- **GAP-A**(STOP 존재하나 디스크 SL 이 tighter): 새 tighter STOP **먼저 발주 → 성공 후 구 STOP 취소**(fail-safe 순서 — 취소부터 하면 발주 실패 시 무방비 윈도우).
- disaster STOP(`dsl-`)은 backstop → 건드리지 않음. TP 는 **부재 시에만** 재발주(중복 금지). 모든 거래소 호출 실패 = warning + 계속(부팅 crash 금지).

**유실되는 상태 (in-memory) — 안전 근거:**

| 유실 상태 | 안전 근거 |
|---|---|
| `_last_snapshots` | 첫 REST 스캔 전엔 WS 급변 경로가 좌표 없음 → enqueue 안 함(무해) |
| 엔진 내부 상태(second_entry stop-out·HTF 쿨다운) | 리셋 시 최악 1회 재진입 — 디스크 cooldown·duplicate_guard 백스톱 |
| event dedup | 최악 1회 중복 알림(비-매매) |
| monitor 글리치 카운터 | 리셋=보수적(정상 관리 복귀) |

STOP/TP 재무장은 probe 로 확정됐다(2026-07-07): 재시작 시 재발주 없음 — 거래소 algo 잔존 의존(PERSISTS_ON_EXCHANGE), 봉합 = boot re-arm(위 GAP-A/B). **미확정 잔여(uncertain)**: 데모 testnet 이 algo 주문을 장기간 서버측 만료 없이 유지하는지는 라이브 probe 미완 — 재시작 없이 무중단 장기 가동 중 서버측 만료는 현행 boot-time verify 로는 못 잡고 runtime 관리 틱 verify 에 의존한다(`state/plan.md §6.5`).

### 1-7. WS 파이프 — 5분 폴링과 격리된 push 채널

WS 인프라(`engine/infra/ws/`)는 REST 폴링(scan 30s / monitor 5s)과 격리된 push 기반 실시간 채널이다. 세 갈래:

1. **공개 스트림 + fast-path** (`binance_ws_client` + `fast_path_runner` + `event_dispatcher`) — aggTrade/depth/forceOrder/kline/markPrice 를 받아 Tier1 신호(OBIExtreme/FundingCliff/LiquidationReentry) 평가. **dormant**(`CRYPTO_WS_FAST_PATH_ENABLED` 기본 OFF + paper skip). 발화는 **notify-only signal_callback**(주문 안 함, `bot.py:990`) → `route_fast_path_signal_to_scenario`로 단일 주문경로 합류(enqueue-only). 발주경로 신설이 아니다.
2. **계좌 user-data** (`user_data_stream`) — listenKey 기반 ACCOUNT_UPDATE 실시간 포지션 push → positionRisk REST 폴링을 push 로 업그레이드(ghost 즉시 감지). **testnet 전용·read-only**(주문/SL/청산 0). **LIVE**(`bot.py:936` 배선). 재연결마다 REST baseline 재취득(`_refresh_baseline`) + `is_fresh()` 게이팅으로 stale snapshot 의 destructive reconcile 을 차단한다. base_url 이 mainnet 이면 fail-CLOSED(§2 자기완결 가드).
3. **candle_buffer** — 1m 캔들 링버퍼(closed 봉 전용 SSOT — repaint/lookahead 차단). `_on_kline`(`bot.py:887`)이 forming/closed 모든 이벤트의 close 를 `record_ws_latest_close`로 신선가 캐시에 기록하고, 봉 확정(`k.x=True`)일 때만 버퍼에 push + queue 로 consumer 트리거(`bot.py:900-905`).

WS scalp 소비는 `_ws_kline_consumer`(§1-2)가 담당하며 scan 경로와 동일한 게이트(reversal/SR observe·news/alt/micro/ADX observe·kill·grade·orphan)를 적용한 뒤 enqueue 한다. WS 급변 경로는 REST scan 과 동일 `build_entry_decision`으로 합류한다.

보안: listenKey·token 은 connect URL 에 직접 삽입되므로 `InvalidURI`/`InvalidURL` 예외가 URL 을 str 에 담아 로깅 시 누수한다 — `_redact`(`str(value).replace(secret, "***")`)로 전 로깅 경로 마스킹(WS S2·notify S1, 실증 후 봉합).

### 1-8. 알림·명령 채널 — 텔레그램 (`engine/infra/notify/`)

봇 ↔ 대표님 휴대폰 양방향 채널. `TelegramNotifier`(알림 out)와 `TelegramCommandBot`(명령 in) 두 모듈이다.

**Notifier** (`telegram.py`) — 진입/포지션 업데이트/청산/바이어스/이벤트/소셜쇼크 알림. `configured`(enabled+token+chat_id) 미설정 시 fail-safe no-op(실행 경로서 raise 금지). 외부 문자열은 `html.escape`. **알림 크래시가 매매/모니터 루프로 전파 0**(전 호출부 try/except 격리).

**Command bot** (`telegram_bot.py`) — long-poll 명령 디스패처. 메인 스레드가 `start_polling()`(`:115`)으로 블로킹: `_get_updates`(long-poll 30s, `:195`) → `_dispatch`(`:205`). 인증 게이트는 **chat_id allowlist 단일**이다: `if not self._allowed_chat_id or chat_id != self._allowed_chat_id: return`(`:215`) — 빈 allowlist → **fail-CLOSED**(전부 거부), env 양끝 공백은 strip 저장으로 owner-lockout 방지(`:55`). offset 을 dispatch 전 advance 해 poison-message 무한루프를 차단(`:124`). 명령 처리 예외는 격리 + `_redact`(token 마스킹).

명령 등록(`bot.py:509-532`, handler 는 bot 측): `start/help/bias/scan/positions/status/`**`kill/killoff/killall`**`/stop/stats/ai(_status)/gate_stats/policy_lab/policy_enqueue/diagnose/threshold_advice/review(s)/keyboard`. 고정 버튼판(`_OPS_KEYBOARD`, `bot.py:237`)은 자주 쓰는 명령을 노출하되 `killoff/killall`(안전해제·전면차단)은 fat-finger 방지로 버튼 제외(타이핑 유지), 🚨KILL(안전방향)만 노출.

**명령의 안전 경계**: 어떤 명령도 신규 주문을 발주하지 않는다(status/kill-toggle/close-all/stop/scan 만). `killall`=ALL_BLOCK(보호 SL carve-out 유지 — 포지션 SL 방치 없음), `killoff`=owner-only 토글(single-admin 신뢰모델), `policy_enqueue`=offline backtest queue only, `scan`=단일 risk-gated 경로.

### 1-9. 백테스트 하니스 (`engine/infra/backtest/`, CLI `backtest.py`)

과거 데이터로 전략·파라미터를 검증하는 **lookahead-free event-loop**. CLI = `python3 backtest.py --symbol BTCUSDT --timeframes 15m,1h,4h --years 5`(`backtest.py:146`). 기본값: risk 1.5%(`--risk-pct 0.015`)·leverage 3x·fee 0.04%(taker/side)·min-score 0. `--parallel`은 timeframe 을 multiprocessing.Pool 로 병렬 실행(`backtest.py:257`).

핵심 = `BacktestSimulator`(`simulator.py`). `run(config)`가 bar-by-bar event loop 를 돈다: 매 bar `_build_snapshot(i)`(primary `[:i+1]` 자신 close 까지 + HTF 닫힌-바 `open+tf_duration<=current_ts` + enriched `at_or_before`) → 엔진 평가 → risk gate → 진입 → open 포지션 intrabar SL/TP 체결. net-R = `(pnl − entry_fee − exit_fee)/initial_risk`.

**lookahead 방어**(검증됨): 닫힌-바 필터·`at_or_before`·US 지수 21:00 UTC 종가 게이트·forming-bar drop(`_drop_forming_tail` — 라이브 IMP-250 parity). **낙관 모델링 caveat**(docstring 공개): intrabar TP-first·exact fill(진입=신호가 체결)·fee 0.04% vs 실 0.05%·slippage 0·funding 미반영·Sharpe √252 고정·multiple-testing 보정 없음(deflated-Sharpe/WFE 미적용) → 스윙/고TF **상대비교** 전용, 절대수익 신뢰 금지.

**백테-라이브 parity 갭(F2)**: 현 simulator 는 신호엔진·classify_grade·grade_sizing·leverage_policy 는 라이브 함수를 공유하나 **scenario/thesis/EV 게이트(is_negative_ev)/risk_engine/manage 는 미경유**(별도 근사). P4 로 "one path, two clocks" 최소 패리티(EV+risk SSOT 공유·클록만 교체, `use_scenario_path` 기본 OFF)가 신설됐고, prior 검증은 그때까지 메인넷-가격 페이퍼 라이브 cohort 로만 한다(§2-3).

### 1-10. 운영 도구 — 대시보드·거버넌스·로그·워치독·헬스체크

**대시보드** (`engine/infra/ops/crypto_dashboard_state.py`) — 봇 상태/성과/엔진/진단을 `crypto_dashboard.json` 1개로 atomic export(`_dashboard_export_loop`, 10s). 외부 STOCKBOT_V3(9101) 대시보드가 passthrough. **순수 display**(order-path mutation 0). **net-R SSOT 표시**(gross 둔갑 금지 가드, degraded fallback 만 `avg_r_basis="gross_degraded"` 라벨). secret 누수 방어 회귀 테스트 존재. 봇 자체는 웹서버를 띄우지 않는다(구 V2 9000 autostart 는 DEPRECATED·삭제).

**env 거버넌스** (`crypto_env_governance.py`) — 활성 `.env` 표면을 operator-knob/fixed-runtime/removal-candidate 로 분류하는 **read-only 감사 리포트**(런타임 게이트 아님, bot.py 미배선, 소비처=`scripts/crypto_env_surface_report.py`). `DEFAULT_SYSTEM_ENV_VALUES` 와 실코드 getenv default 드리프트를 검출.

**로깅** (`bot.py:52 _setup_logging`) — stdout line-buffered(`tail -f` 신선도) + env `CRYPTO_LOG_FILE` 설정 시 RotatingFileHandler(10MB×5). 파일 핸들러 실패해도 크래시 안 함(stdout 유지).

**스레드 슈퍼바이저(워치독)** (`loops.py:815 ThreadSupervisor`, F3/P5-1) — 핵심 4데몬(scan-loop·position-monitor·reconcile-bg·safety-monitor)을 팩토리 경유로 등록(`bot.py:598·651·669·842`). 60s 주기 `check_once()`(`loops.py:858`)가 `is_alive()`를 점검 → 사망 시 ①ERROR 로그 ②텔레그램 경보 ③팩토리 재기동. **crash-loop 가드**: 스레드당 롤링 10분 윈도우 내 3회 재기동 초과 시 포기 + 1회 경보(스팸 방지). shutdown 중 재기동 오인 방지(check 초입 shutdown 재확인). ⚠️ 최후 백스톱 없음 — 워치독 자신이 죽으면 heartbeat(1h)만 남는다.

**헬스체크** — CLI `main.py --health`(`main.py:64`)가 mode·symbols·max_leverage·paper_order_log·binance_virtual_base_url·journal_path·telegram_configured 를 JSON 으로 출력하고 종료. `--once`(1회 스캔·관측, B5 이후 즉시진입 폐기 → 진입 불가·스캔 전용)·`--daily-bias`도 제공.

**freq-kill prune·data-rollup·morning-bias**는 §1-2 참조(각각 독립 데몬으로 scan 죽어도 자율 동작).

////

## Part 2 — 진단과 정점 재설계

### 2-1. 진단

**① 단일 프로세스 + 12+2 데몬 스레드 구조의 한계.** 현 구조는 하나의 프로세스 안에서 십수 개 데몬이 각자 `while True: sleep` 루프를 도는 **폴링 다중 스레드** 모델이다. 이 구조의 실측 강점은 명확하다 — flock 단일성·디스크 영속·per-symbol 부분 격리로 장애 복구가 "강"(SYSTEM_FLOW_MAP B-3). 그러나 한계도 뚜렷하다:

- **관측성(observability)의 파편화**: 각 데몬의 생존은 F3 슈퍼바이저가 봉합했지만, "지금 이 스캔이 왜 진입 0건인가"를 한눈에 보는 통합 계측이 없다. funnel 카운터는 후보선정 이전(macro override·shadow filter)을 못 본다(F10 — P5-4 로 6지점 보강됐으나 상류 사각 잔존). 스레드 간 상태는 3개 전역 락 뒤에 있어, 락 경합·지연을 외부에서 관측하는 지표가 없다.
- **락 경계의 손수 관리**: 엔트리락(`_ENTRY_LOCKS`)과 브로커락(`_position_guard`)이 심볼 단위 단일 임계영역이 아니라(F8), leg2-orphan 방어를 "취소 우선 → 체결 확정" 순서 규율 6개소로 손수 유지한다. 이는 동작하지만, 새 관리 액션이 추가될 때마다 순서 불변식을 사람이 재확인해야 하는 latent coupling 이다.
- **거대 함수**: `check_and_act`≈1123줄·`_run_scan_once_impl`≈1227줄·`_execute_signal_locked`≈605줄(F11). 유지보수성 부채로, 터치할 때마다 회귀 위험이 크다.

**② rate governor 부재 (F6 — 가장 확장을 막는 결함).** `binance_live_client.py`의 `_get`이 429 를 URLError 와 동일 처리했다(backoff·Retry-After 없음). P5-2(`330edf7`)로 429/418 공유 쿨다운·Retry-After 가 배선됐으나, **weight budget 기반 능동 governor**(요청 전 예산 확인)는 아직 없다. 4워커가 공유 예산 없이 병렬 fetch 하므로, 심볼 10+ 확장 시 이 결함이 병목이자 IP-ban 위험이 된다. 외부 근거(§2-2)상 이것은 확장의 **선결 조건**이지 선택이 아니다.

**③ 백테-라이브 parity (F2 — 유일한 "약" 등급).** simulator 가 라이브 결정 spine 의 절반(scenario/thesis/EV/risk_engine/manage)을 우회하는 별도 근사라서, EV·승률 prior 를 백테로 검증할 수 없다. P4 로 최소 패리티 spine(`use_scenario_path`)이 신설됐으나 기본 OFF 이고, scenario-path 검증 런은 아직 PF<1(BTC 개선·ETH 열위 혼재) → prior ①승격 보류 상태다. 즉 **검증 인프라가 아직 결정 파라미터를 바꿀 권위를 못 얻었다.**

**④ 관측성 수준 종합.** 대시보드(display)·journal/entry_decisions·funnel·사망 알림은 있으나, 이들은 **사후 조회**형이다. 실시간 시스템 건강(락 경합·큐 적체·API 예산 소진·데몬 지연)을 능동 계측하는 층이 없다.

**자기 비판(REFUTE):** 위 진단이 "그러니 event-driven 으로 전면 재작성하자"로 흐르면 오진이다. 실측상 안전 코어(S0=0)와 단일 발주경로는 클린하고, 골격(10컴포넌트·단일경로)은 외부 합의와 정합한다. 진짜 실패 지점은 **골격이 아니라 ①미봉합 되먹임 루프 ②검증 인프라 부재 ③확장 축 latent 결함**이다. 재작성은 이 3개를 그대로 이식하면서 S0=0 코어를 버리는 행위다 — 아래 재설계는 "완결"이지 "교체"가 아니다.

### 2-2. 자료조사

**A. 트레이딩 시스템 아키텍처 (event-driven vs polling).** 오픈소스 레퍼런스 3축 비교(flow research 흡수):

| 프로젝트 | 파이프라인 | 백테-라이브 통합 | 상태영속·복구 |
|---|---|---|---|
| **NautilusTrader** | event-driven + MessageBus, 단일스레드 결정론 코어 | **최상급 "no code changes"** — 단일 코드경로, 클록 추상화(backtest=데이터 타임스탬프, live=자연시간) | **crash-only**(startup=recovery) + startup venue **reconciliation** |
| **Freqtrade** | loop 폴링(~5s 순차) | 부분 패리티 — 같은 전략코드지만 콜백 빈도 상이(공식 문서가 discrepancy 명시) | SQLite 영속, on-exchange 주문 재탐색 "best-effort" |
| **Hummingbot** | clock-tick(1s) 하이브리드 | V2 "backtestable" 표방 — 완전 패리티 **미검증** | connector in-flight 추적, 재시작 reconciliation 미검증 |

합의: event-driven 의 진짜 이득은 latency 가 아니라 **①백테-라이브 코드 재사용 ②lookahead 원천차단 ③체결 현실성**이다 — 그리고 이 세 이득은 **런타임 스레딩 모델과 직교**한다. NautilusTrader 가 버스와 parity 를 커플링한 것은 처음부터 그렇게 설계됐기 때문이지 parity 가 버스를 *요구*하기 때문이 아니다. 셋 다 결정 스파인을 라이브와 공유하는 패리티(스파인 C: 동일 함수 공유 + 클록 추상)로 얻어지며, 런타임을 버스로 갈아엎을 필요가 없다. "신뢰성 있는 지루한 시스템 > 화려한 시스템."(QuantStart, Nautilus README). **event-bus 전면 전환의 채택 여부 판정은 §2-3(기술 근거 재판정)으로 이관** — 자료조사에서는 "실이득이 아키텍처와 직교한다"는 사실만 확정한다.

**B. Crash-only design.** Candea & Fox(HotOS IX, 2003)의 정의: "stop=crash, start=recover" — 프로그램을 멈추는 유일한 방법은 크래시, 재개하는 유일한 방법은 복구다. 별도 shutdown/startup 코드를 제거해 그 경로에 숨는 버그를 없앤다. **복구 코드가 매 기동마다 실행되므로 자주 검증돼 신뢰도가 오른다**(microreboot 는 컴포넌트 복구를 411~825ms 로 가속). 우리 봇의 `bot.py main()`은 사실상 이 성격이다(정상/크래시 동일 복구 경로) — 남은 일은 **계약의 명문화**(P5-3 ✅ `state/plan.md §6`)와, "복구가 매 기동 실행돼 자주 검증된다"는 이점을 살리기 위한 **부팅 reconcile self-test**다.
출처: [Candea & Fox, Crash-Only Software (HotOS IX)](https://www.usenix.org/legacy/events/hotos03/tech/full_papers/candea/candea.pdf) · [Wikipedia: Crash-only software](https://en.wikipedia.org/wiki/Crash-only_software).

**C. Exchange rate-limit 관리.** Binance Futures 는 IP 기준 weight limit(2,400/분, spot 6,000 과 독립). **429=경고(즉시 전 요청 중단), 418=IP 밴(2분~3일, 재시도하면 밴 연장)**. 429/418 모두 `Retry-After` 헤더(대기 초)를 준다. 처방: ①429 즉시 정지 ②418 재시도 금지 ③WS 스트림 최대 활용(요청 압력 감소) ④서버측 필터로 weight 최소화. → 우리 F6(weight budget governor)의 직접 근거이며, "심볼 확장 전 선결"의 외부 확증.
출처: [Binance USDⓈ-M Futures General Info](https://developers.binance.com/docs/derivatives/usds-margined-futures/general-info) · [Binance REST API Limits](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/limits).

**D. 백테스트 신뢰성.** ①**Lookahead=silent killer**(15m close→open 체결 = 4.2 Sharpe→live 0.3). ②**Overfitting**: >5 free params=curve-fitting, **Deflated Sharpe**(trial count 보정 ≥1.0)로 "50 combos best 1.8→deflated 0.7=noise" 판별. ③**Walk-Forward Efficiency**(IS→OOS 전이율 ≥50% genuine·<30% overfit). ④**fill 모델**: 최대 위험 = touch-fill 낙관(봉 극값 스침=체결) → penetration delta 요구가 표준(VectorBT PRO). ⑤**비용**: taker/maker+funding+slippage 3종을 예상보다 높게 잡는 보수 마진이 관행(perp funding = 월 수% carry).
출처: [Nexural "Backtest Without Fooling Yourself"] · [Freqtrade Backtesting/Lookahead-analysis](https://www.freqtrade.io/en/stable/lookahead-analysis/) · [arXiv 2407.16527](https://arxiv.org/pdf/2407.16527) · [arXiv 2502.18625](https://arxiv.org/pdf/2502.18625). → 우리 forming-bar drop(✅)·penetration fill(✅ P4)·deflated-Sharpe/WFE 게이트(백로그)의 grounding.

### 2-3. 정점 재설계

북극성 = 골격 폐기가 아니라 **런타임 기반을 "가용성·관측성·검증가능성"으로 완결**한다. 불변식(실거래 차단·kill 우회 금지·주문 단일경로·단일 프로세스 flock)은 전부 유지한다.

**런타임 이상형 판정 — event-bus 전면 전환을 할 것인가? (기술 근거 재판정 · 팀 작업력 + 서버 증설 가능 전제)**

작업 주체는 클로드 에이전트 팀이고 서버·하드웨어·AI 구독은 필요 시 증설 가능하다 — 따라서 판정은 **노동·자원 제약("개인 규모")이 아니라 순수 기술 근거**로만 한다. event-driven 재설계 vs 폴링 유지를 네 축으로 평가한다:

- **백테-라이브 parity**: event-driven 의 유일한 진짜 이득(§2-2-A)이나, 이 이득은 **런타임 스레딩 모델과 직교**한다. NautilusTrader 가 버스와 parity 를 커플링한 것은 설계 우연이지 parity 가 버스를 *요구*하기 때문이 아니다. 우리는 결정 스파인(signal→scenario→thesis/EV→risk→manage)을 라이브와 **동일 함수로 공유 + 클록만 교체**(스파인 C)해 parity 를 retrofit 한다 — 버스 없이 실이득의 본질을 얻는다. **이 축은 event-bus 를 정당화하지 않는다**(스파인 C 로 흡수, ⑤).
- **심볼 확장**: 확장의 병목은 스레딩 모델이 아니라 **API weight 예산**(rate governor, F6)과 WS 활용이다. event-bus 는 거래소 weight 소비를 줄이지 않는다 — 같은 심볼 수면 같은 요청량이다. 4워커 공유 토큰버킷 + WS push 가 심볼 확장을 감당하며 이는 폴링 모델 위에서 완결된다. **이 축도 event-bus 를 요구하지 않는다.**
- **저지연**: 연구 합의상 event-driven 의 이득은 *latency 가 아니다*(§2-2-A). 분봉~시간봉 스윙·스캘프 지평에서 intra-bar sub-second 실행은 edge 가 아니며, 반응형 급변 경로는 이미 WS push(enqueue-only)로 존재한다. 초단위 실행이 edge 가 되는 지평(HFT)은 별개 시스템 문제로, 팀·서버가 있어도 본 시스템의 매매 지평(전략의 시간프레임) 자체가 바뀌지 않는 한 해당 없다. **이 축도 해당 없음.**
- **장애 격리**: event-driven 이 기술적으로 이득을 줄 수 있는 **유일한 축**이다 — MessageBus + 격리 핸들러는 크래시 컴포넌트를 공유-프로세스 데몬보다 잘 봉쇄한다. 그러나 (a) 현 시스템은 thread-supervisor + per-symbol 부분격리 + crash-only 복구로 이미 "강" 등급 장애복구를 갖고 있고, (b) 이 격리 이득은 *버스를 요구하지 않는다* — 슈퍼바이저 이중화·외부 프로세스 워치독·컴포넌트 프로세스 분리로 증분 획득 가능하다.

**종합 판정: event-bus 전면 전환 = 기각. 단 근거는 "개인 규모"가 아니라 기술이다:** ① parity(유일한 실이득)는 아키텍처와 직교 → 스파인 C 로 흡수, 버스 불요 ② 전면 버스 재작성은 **검증된 S0=0 안전코어**(단일 발주 seam·kill fail-CLOSED·flock 싱글톤·실거래 3중 게이트·보호주문 boot 재무장)를 새 substrate 에서 전부 재구현·재검증해야 한다 — 8불변식을 byte 단위로 다시 증명하는 오프라인 검증 부담이 얻는 이득에 비해 과대하다. **서버·팀이 있어도 이 계산은 바뀌지 않는다**(제약이 노동·하드웨어가 아니라 안전코어 회귀 위험이므로) ③ 심볼 확장·저지연은 각각 rate governor·WS 로 해결(버스 무관) ④ 장애 격리(유일한 버스 이득 축)는 슈퍼바이저 이중화·외부 워치독으로 버스 없이 획득.

**따라서 채택되는 것 — 팀·서버 전제에서 "개인 규모라 국소적으로" 축소하지 않는다:**

- **스파인 C(백테 parity)**: event-driven 의 실이득을 함수 공유로 retrofit(⑤·§2-4). 도리 B 전면 교체(분기 근사 삭제·플래그 제거).
- **3개 이벤트 큐(WS kline·scenario·pending-maker)의 일급 계측 승격**: 큐 깊이·적체·drop 노출(③). "개인 규모라 국소적으로"가 아니라 관측 결함(§2-1 ④)을 정확히 봉합하는 기술적 조치다.
- **장애 격리 강화 = 슈퍼바이저 이중화 + 외부 프로세스 워치독**(②): 이전엔 "잔여 개선"으로 미뤘으나, 무중단 가동 트레이딩 시스템에 기술적으로 정당하므로 **정식 채택으로 승격**(스케일 축소 근거 제거).

**① 상태 저장 계약 (crash-only 완결).** 현 `state/plan.md §6` 계약을 부팅 self-test 로 강화한다:

```
def boot_reconcile_selftest(broker, risk_engine, position_store) -> ReconcileReport:
    # crash-only 이점("복구가 매 기동 실행돼 검증된다") 실현 — 부팅 시 스스로 검증
    report = ReconcileReport()
    # 1. 브로커 SSOT vs 디스크 메타 정합
    for sym, pos in broker.positions.items():
        meta = position_store.get(sym)
        if meta is None:            report.add("META_MISSING", sym)   # false orphan 후보
        elif meta.qty != pos.qty:   report.add("QTY_DRIFT", sym, meta.qty, pos.qty)
    # 2. 보호주문 재무장 검증(binance_virtual): stop_loss>0 인데 거래소 STOP 부재
    for sym, pos in broker.positions.items():
        if pos.stop_loss and not exchange_has_stop(sym):
            report.add("STOP_MISSING", sym)   # GAP-B → boot re-arm 트리거
    # 3. risk_state 거래일 정합(KST) — venue mismatch carry 차단 재확인
    if risk_engine.state_date != today_kst():  report.add("RISK_DATE_STALE")
    return report   # S0 항목(STOP_MISSING 등) → 텔레그램 경보 + boot re-arm, 나머지 로그
```

이는 새 파일이 아니라 기존 `_reconcile_with_exchange`·`_rearm_protective_orders_on_boot`·`sync_from_broker`를 **하나의 검증 리포트로 묶어** 부팅 시 1회 실행·기록하는 얇은 래퍼다. uncertain(데모 algo TTL)도 이 self-test 에 "last verified" 타임스탬프로 lock 한다.

**② 장애 시나리오별 복구 표.**

| 장애 | 감지 | 복구 | 잔여 위험 |
|---|---|---|---|
| 프로세스 크래시/재시작 | 재기동 자체 | crash-only 동일경로(§1-6) + boot self-test(①) | 데모 algo 서버측 만료(uncertain, self-test last-verified 로 노출) |
| 데몬 스레드 사망 | F3 슈퍼바이저 `is_alive()` 60s | 팩토리 재기동 + 경보, 3회 초과 포기 경보 | 슈퍼바이저 자신 사망 → heartbeat(1h)만. **채택: 슈퍼바이저 이중화 + 외부 프로세스 워치독**(무중단 가동에 기술적으로 정당 — 스케일 무관 정식 채택) |
| 거래소 429/418 | (개선 필요) weight budget governor | Retry-After 준수 + 요청 정지 | 현 governor 는 사후 쿨다운만(F6) → **능동 예산 도입** |
| 거래소 STOP 유실 | boot re-arm(재시작) / runtime verify(무중단) | GAP-B 재발주 / disaster STOP backstop | 무중단 장기가동 중 만료(uncertain) → runtime verify 주기화 |
| WS 끊김 | `is_fresh()` 게이팅 | REST baseline 백스톱(reconcile-bg 90s) | REST 폴백 시 latency↑(무해, 좌표 없으면 enqueue 안 함) |
| 킬스위치 디스크 손상 | read-on-check | **fail-CLOSED**(진입 차단, 청산 허용) | 없음(안전방향) |
| DD 임계 초과 | live-dd-monitor(OFF 기본) | entry-only kill + 사이징 taper | monitor OFF 시 미감지 → **ON 검토(peak 디스크 영속됨)** |

**③ 관측성 완결.** funnel 을 진입 파이프 **전구간**(macro override·shadow filter 상류 포함)으로 확장(F10 잔여) + 3개 큐 깊이·API weight 소진율·락 경합을 대시보드 `crypto_dashboard.json`에 additive 필드로 노출(display-only 불변 유지). additive 필드는 관측 결함을 봉합하는 **기술적 최소 조치**라 충분하다(via-negativa — 스케일 때문이 아니라 정확히 그만큼이 필요). 별도 metrics·alerting 서비스가 장애 격리 요구로 정당화되는 시점엔 서버 증설이 제약이 아니므로 그때 기술 근거로 재판정한다.

**④ rate governor (F6 완결).** 사후 쿨다운(현행)에 **능동 weight budget** 을 추가: 4워커 공유 토큰버킷(분당 예산 = 유효 limit 의 보수 비율), 요청 전 예산 확인·초과 시 대기, 429 수신 시 Retry-After 준수 + 전 워커 정지, 418 은 재시도 절대 금지. 심볼 확장의 선결 조건(§2-2-C). ⚠️ **한계 수치는 하드코딩 금지**: §2-2-C 의 2,400/분은 Binance USDⓈ-M **mainnet** 공식 문서값이며 **testnet 실한계는 상이할 수 있다**(문서 미명시 구간 존재). 예산 상한은 상수 리터럴이 아니라 ①공식 문서 재확인 + ②실측(429/`X-MBX-USED-WEIGHT` 헤더 관측)으로 검증한 유효 limit 을 **env 설정값**으로 노출해야 한다 — 검증 전에는 보수 비율(예 limit 의 50%)로 두되 그 limit 자체를 미검증 하드코딩하지 않는다.

**⑤ 백테 parity (스파인 C — 도리 B 전면 교체).** "one path, two clocks" — simulator 가 라이브 결정 spine(signal→build_zone_scenario→watcher 상태전이→thesis/EV→risk_engine→combined_mult)을 **동일 함수로 호출**하고 클록만 교체한다. 이행 = 도리 B(관측-병행 없이 전면 교체): ①**교체 전 오프라인 검증** — scenario-path 백테 replay 가 라이브 함수와 결과 일치(parity)함을 과거 데이터로 확정(BTC·ETH 다심볼 + 2-lens REFUTE + pytest) ②검증 통과 시 **분기 근사 경로를 삭제하고 scenario-path 를 유일 경로로 교체**(`use_scenario_path` 플래그 제거 — 이중경로·이행 플래그 잔존 0) ③fill 정직화(penetration ✅·funding drag·maker adverse-selection 보수 마진)·deflated-Sharpe/WFE 게이트를 같은 교체 슬라이스에 포함. prior 검증 권위는 교체 완료와 동시에 라이브 cohort → 백테로 이관(라이브 관측-병행 유예 없음).

### 2-4. 이행 경로

기존 대비 갭과 마이그레이션 순서. 골격(단일 프로세스 flock·단일 발주 seam·crash-only·kill fail-CLOSED)은 폐기가 아니라 완결하되, **개별 컴포넌트 교체는 도리 B — 관측-병행(record-only/shadow) 없이, 검증(replay·백테·REFUTE·pytest)은 교체 전 오프라인 완료 후 전면 교체, 이행 플래그·구 로직 잔존 0.** 대부분 P4~P6 로 이미 착수/완료됐고, 잔여는 트리거-게이트 defer:

| 순서 | 항목 | 상태 | 트리거/선결 |
|---|---|---|---|
| 1 | 슈퍼바이저 + 사망 알림(F3) | ✅ P5-1 `5e31c2b` | 완료(슈퍼바이저 이중화는 잔여 개선) |
| 2 | rate governor 쿨다운(F6 1차) | ✅ P5-2 `330edf7` | 완료 · **능동 weight budget = 심볼 확장 선결**(도리 B: 429/418 replay 로 오프라인 검증 → 쿨다운-only 경로를 토큰버킷 governor 로 전면 교체, 사후-쿨다운 잔재 없이) |
| 3 | reconciliation·crash-only 계약 명문화 | ✅ P5-3 `7edc5d1` | 완료 · **boot self-test(①) = 얇은 래퍼로 후속** |
| 4 | funnel 상류 계측(F10) | ✅ P5-4 `fc343fd` 6지점 | 완료 · **전구간 확장 + 큐/weight 계측 = 관측 완결 후속** |
| 5 | kill 과민 완화(F7) | ✅ P5-5 `6bac51a` | 완료(5연속+120s AND) |
| 6 | 백테 parity spine(F2) | ✅ P4 `a07d13c` 최소 패리티 | 도리 B: **교체 전 오프라인 parity replay 통과 → 분기 근사 삭제·scenario-path 유일화(`use_scenario_path` 플래그 제거) → prior 백테 이관**(관측-병행 유예 없음) |
| 7 | broker Protocol 승격(F5) | ⬜ defer | **다거래소 확장 결정 시**(resting/persist/reconcile 표면 명시) |
| 8 | 거대함수 분해(F11) | ⬜ defer | **해당 함수 터치 시 동반**(opportunistic) |
| 9 | 데모 algo TTL uncertain 확정 | ⬜ | 데모 거래소 algo TTL 라이브 관측(runtime verify 주기화) |

핵심 원칙 두 가지. **(1) 골격은 갈아엎지 않는다** — 단일 프로세스 flock·단일 발주 seam·crash-only 복구·kill fail-CLOSED 는 그대로 두고 그 위에 관측·검증·rate 예산·장애격리 층을 얹어 "무엇 위에서 도나"를 가용성·관측성·검증가능성으로 완결한다. **(2) 컴포넌트 교체는 도리 B 전면 교체** — governor·parity·self-test 같은 개별 항목을 바꿀 때는 구 로직을 살려두고 관측하는 record-only/shadow/병행 이행을 쓰지 않는다. 검증은 replay·백테·REFUTE·pytest 로 **교체 전 오프라인** 완료하고, 통과하면 기존 파일을 수정하거나 삭제-후-신규로 **전면 교체**하며, 교체 후 이행용 플래그·구 경로는 남기지 않는다(의존 순서는 유지하되 각 단계 = 교체 슬라이스). 다거래소·능동 governor 같은 확장 항목은 실거래 전환 결정(영구 인간 게이트)과 심볼 확장 트리거에 걸어 defer 하되, 착수 시엔 이 도리 B 방식으로 교체한다. **판정 근거에서 "개인 규모"는 쓰지 않는다**(작업 주체 = 에이전트 팀, 서버 증설 가능 — 기각/축소는 기술 근거로만).
