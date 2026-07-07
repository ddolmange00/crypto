# infra/state — 상태 영속·정합 (완료보고서 · 엔진 대표 소개)

> ⚠️ 라벨 정정(2026-07-05 전면감사 P0-2): 본 파일 = **미러 스윕 완료보고서(감사 아카이브)** — 전향 작업계획(plan)이 아님. 신규 계획은 해당 10컴포넌트 `plan.md` 또는 `flow/SYSTEM_FLOW_MAP.md` Part D(로드맵) 소관.

> 미러 스윕 #17 leaf 완료(2026-06-22). engine 미러 = `engine/infra/state/` (620 LOC, 7 파일).
> 자료조사·감사 = [research.md](research.md).
> **상태: ✅ 감사완료 — S0=0. S1×2: ①singleton TOCTOU(chip task_18fce6db) ②비원자 write(보완 적용=atomic_io 전환).**

---

## 1. 목적

**봇 런타임 상태의 영속·정합 SSOT**(프로세스 단일성 + 포지션/레짐/노출/쿨다운/세션 상태). 핵심:
1. **singleton_guard** — 봇 다중 가동 차단(2026-05-24 더블인스턴스 ledger 중복 사고 영구 차단).
2. **position_state / regime_state** — 재시작 생존 상태 영속(broker SSOT 정합 / regime hysteresis).
3. dormant: cooldown/exposure/session (미배선).

---

## 2. 구조도 (7 파일)

```
engine/infra/state/
├── singleton_guard.py (167)  ★ 봇 다중기동 차단(O_EXCL lock + PID-alive + stale 정리). LIVE(bot.py:328)
│     ⚠️ stale-simultaneous TOCTOU S1 → flock 전환 chip(task_18fce6db)
├── position_state.py (123)   포지션 상태 영속(sync_from_broker=SSOT 정합). LIVE. ★atomic_io 전환(#17)
├── regime_state.py (78)      regime hysteresis 영속(min_duration dwell). LIVE. ★atomic_io 전환(#17)
├── cooldown_state.py (90)    쿨다운 추적 — DORMANT(소비자 0)
├── exposure_state.py (74)    노출 추적(total_notional/risk) — DORMANT
├── session_state.py (68)     세션 상태 — DORMANT
└── __init__.py (20)
```

---

## 3. 핵심 알고리즘

### 3.1 singleton_guard (다중기동 차단)
`acquire_or_exit()`: lock 파일 점검 → PID alive 면 sys.exit(2)(중복차단) / stale(죽은 PID) 면 정리+진행 / O_EXCL create race-loser 면 sys.exit(2). atexit + SIGTERM/SIGINT 정리. ⚠️ stale 정리 경로 TOCTOU(S1, chip).

### 3.2 position_state (broker SSOT 정합)
`sync_from_broker(broker.positions)` — broker(거래소 SSOT)와 add/update/remove 동기화(false orphan/mismatch 차단). 실청산은 broker/userTrades 직접 — position_state 는 재시작 SL/TP 참조. **atomic write(#17)**.

### 3.3 regime_state (hysteresis)
`propose(name, reason)`: 다른 regime 이고 dwell < min_duration(15분) 이면 기존 유지(flip-flop 차단). started_at 보존. wall-clock(lookahead 0). **atomic write(#17)**.

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa singleton lock SOTA("Nobody does pidfiles right"=flock) + atomic write → research.md.
- [x] ② 구조매핑 — 7파일 LIVE/DORMANT(본 §2).
- [x] ③ 정밀감사 — 리드 직접 read(singleton·position·regime) + researcher 1렌즈(전 7파일).
- [x] ④⑥ 검수 — Codex MCP(019eecc7): atomic_io 전환 ①~④ PASS·singleton TOCTOU real S1 확정.
- [x] ⑤ 보완 — position/regime atomic_io 전환(byte-identical) + atomic_io trailing_newline param. pytest 121 PASS.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #17.

---

## 5. 감사보고서 (S0~S3 · 리드+researcher+Codex)

**결론: S0=0.** singleton 정상경로 robust·regime lookahead 0·position broker SSOT 정합.

### ⭐ S1 × 2
- **#1 singleton stale-lock TOCTOU(chip task_18fce6db)**: 두 봇 동시기동+stale → unlink-recreate race → 더블인스턴스. flock 전환 권고(Codex 확정 real S1·flock 타당·chip 적절). 안전 인프라 = dedicated 슬라이스.
- **#2 비원자 write(보완 적용)**: position/regime non-atomic write_text → atomic_io 전환(SSOT 정합, byte-identical). Codex PASS·커밋가능.

### 기타 backlog
- dormant 3모듈(cooldown/exposure/session) 배선 vs 제거 = 대표님 결정 + SYSTEM_ARCHITECTURE.md:575-583 doc-drift(active 로 오기) 정정 · state 헬퍼 common 통합(S3) · position_state SSOT drift 빈도(봇ON).

---

## 6. reconciliation·crash-only 재시작 계약 (P5-3 · SYSTEM_FLOW_MAP A-3 정식화)

> 신설 2026-07-07. SYSTEM_FLOW_MAP D-③(스파인 D 운영-④) "현 구현을 Nautilus 계약 형태로 lock" 이행. A-3 표를 상태별 **계약(소유자·영속 위치·복구 규칙·유실 허용)** 으로 정식화한다. A-3 표는 요약으로 유지 — 상세는 본 절이 SSOT. 전 서술 = 실코드 검증(0-A, file:line 인용).

### 6.1 시작=복구 동일경로 (crash-only 성격)

봇 기동 = 정상 시작이든 크래시 후 재기동이든 **동일 경로**로 디스크 상태를 복구한다(별도 recovery 모드 없음 = crash-only). `bot.py main()` 순서:

1. **singleton_guard** — `bot.py:334` `acquire_or_exit()`(O_EXCL lock + PID-alive + stale 정리). 다중기동 즉시 abort(`sys.exit(2)`). ⚠️ stale 정리 경로 TOCTOU(§5 S1, flock 전환 chip).
2. **broker 포지션 복구** — `bot.py:435/438` 브로커 생성 시점:
   - paper → `paper_broker.py:151` `_load_state_from_disk()`(디스크=유일 SSOT, 거래소 reconcile 부재).
   - binance_virtual → `binance_virtual.py:804` `_reconcile_with_exchange(disk_meta)`(거래소 positionRisk=SSOT, 디스크=SL/TP/signal_engine 등 메타 보조) → `_reconcile_cash_balance_with_exchange` → `_save_positions_to_disk`(유령 제거 반영) → orphan advisory.
   - **보호주문 재무장**(binance_virtual 전용, §6.3) = `_reconcile_with_exchange` 성공 경로 끝 `binance_virtual.py:1160` `_rearm_protective_orders_on_boot()`.
3. **risk_state** — `bot.py:442` `risk_engine.enable_persistence(risk_state_path, mode)` → `risk_engine.py:93` `_load_persisted_state()`(daily_pnl/연속손실, KST 거래일 기준).
4. **position_state 메타** — `bot.py:479` `position_store.sync_from_broker(broker.positions)`(broker=SSOT 강제, false orphan/mismatch 차단).
5. **scenario_queue·cooldown·kill_switch·freq_kill·maker registry** — 부팅 시 일괄 로드 아님. **최초 접근(lazy) 시 디스크에서 읽음**(on-demand SSOT) — 재시작 후 첫 enqueue/evaluate/should_block_entry 호출 시점에 복구.

### 6.2 상태별 계약 (복구됨 — 디스크)

| 상태 | 소유자(file) | 영속 위치 | 복구 규칙 | 유실 허용 |
|---|---|---|---|---|
| scenario_queue | `scenario_queue.py:256 _load` | `data/state/scenario_queue.json` | lazy load(atomic save `:266`, fcntl cross-proc lock). 손상/부재→`[]`(미전이, 안전) | 불가(진행 시나리오) |
| cooldown | `scenario_queue.py:218 _cooldown_load` | `data/state/scenario_cooldown.json` | lazy load, atomic save(`:229` — 부분쓰기 시 `{}`로 cooldown 풀리는 것 차단, Codex S2) | 불가(중복진입 방지) |
| pullback_queue | `pullback_queue.py`(동일 패턴) | `data/state/` | scenario_queue 와 동일 계약(atomic·fcntl 원형) | 불가 |
| kill_switch | `kill_switch.py:220 should_block_entry` | `data/kill_switch.json` | read-on-check. 부재→False(정상 미발동)·**손상→FAIL-CLOSED 진입차단**(IMP-361 S0, `:230-239`). 청산(reduce_only)은 read 실패로 안 막힘(포지션 갇힘 방지) | 불가(안전망) |
| freq_kill deque | `kill_switch.py:99 _load_freq_deque` | `data/cache/freq_kill_deque.json` | 최초 사용 시 복원, atomic persist(`:86`). 실패→debug 무시(윈도우 재축적) | 부분(윈도우 리셋 보수적) |
| risk_state(daily_pnl) | `risk_engine.py:93 _load_persisted_state` | `settings.risk_state_path` | 부팅 로드. **KST 거래일**(`today_kst`) stored_date≠today→당일카운터 리셋(`:116-119`). venue mismatch→carry 안함(`:111`). **손상→fail-closed 진입차단**(`:104-108`) | 일 경계 리셋(설계) |
| 포지션(paper) | `paper_broker.py:744 _load_state_from_disk` | `data/positions_paper.json` | `__init__` 로드, 디스크=유일 SSOT(거래소 reconcile 부재) | 불가 |
| 포지션(binance_virtual) | `binance_virtual.py:1061 _reconcile_with_exchange` | 거래소 positionRisk(SSOT) + `data/positions_binance_virtual.json`(메타) | `__init__` reconcile, 거래소=권위. fetch 실패→`_restore_from_disk_only`(degraded, `:1077`) | 불가 |
| position_state 메타 | `position_state.py sync_from_broker` | `settings.state_dir/position_state.json` | 부팅 broker sync(broker=SSOT). atomic write(#17) | 불가(재시작 SL/TP 참조) |
| maker registry | `maker_order_registry.py:376` | 디스크 + `.unhealthy` quarantine marker | disk-backed, 손상→quarantine+marker(수동 clear). **현재 inert**(leg2/maker 실주문 미배선, `bot.py:673-674`) | (inert) |

### 6.3 보호주문 재무장 계약 (2026-07-07 신설 — 최신)

`binance_virtual.py:2496 _rearm_protective_orders_on_boot` — **거래소 통신 성공 경로에서만** 호출(`:1160`; disk-only 폴백 미호출 — verify 기준 부재, `:1158-1160`·`:693`). env `CRYPTO_BOOT_PROTECTION_REARM_ENABLED`(default ON, `:689-697`) + `is_exchange_native_protection_enabled()` 둘 다여야 발동(`:2513-2517`).

- **대상**: 복구 포지션 중 `stop_loss>0` 만(`:2519-2523`). 전체 open algo 1회 조회(`list_open_algo_orders`, `:2528`), 심볼별 `_rearm_symbol_protection`.
- **GAP-B**(거래소 STOP 부재): 디스크 복구 SL(ratchet 반영값)로 STOP 재발주(`:2579-2586`, coid `sl-`).
- **GAP-A**(STOP 존재하나 디스크 SL 이 1틱↑ tighter·보호방향): 새 tighter STOP **먼저 발주 → 성공 후 구 protective STOP 전부 취소**(fail-safe 순서 — 취소부터 하면 발주 실패 시 무방비 윈도우, `:2607-2619`). 동가/이미 타이트/트리거 불명→no-op.
- **제외**: disaster STOP(coid `dsl-`)은 backstop → 건드리지 않음(`:2568-2569`). TP 는 **부재 시에만** 재발주(중복 금지, `:2620-2622`).
- **실패 정책**: 모든 거래소 호출 실패 = warning + 계속(부팅 crash 금지, soft 폴링 겹 잔존 — `:2506-2507`·`:2539-2543`). 부팅 init 단일 스레드라 `_position_guard` 불요.

### 6.4 유실 목록 (in-memory) + 안전 근거

A-3 우측 열 = 재시작 시 유실되나 **소비처 부재 또는 보수적 재축적**이라 안전:

| 유실 상태 | 안전 근거 |
|---|---|
| `_last_snapshots` | 첫 REST 스캔 전엔 WS 급변 경로가 좌표 없음 → enqueue 안 함(무해, 첫 스캔 후 채워짐) |
| 엔진 내부 상태(second_entry stop-out·HTF 쿨다운) | 리셋 시 최악 1회 재진입 — 디스크 cooldown·duplicate_guard 가 백스톱 |
| ~~**DD peak**~~ (해소 2026-07-07) | **디스크 영속됨**(P3-⑤ / 스파인 B-⑤ 배선 완료). 소유자 `live_drawdown_monitor.py`(`LiveDrawdownMonitor` peak), 영속 위치 `settings.live_dd_peak_path`(`data/state/live_dd_peak.json`), 복구 규칙 = `__init__` 시 disk peak 로드 → 현재 equity 와 max 채택(atomic write, 손상→fail-safe 재초기화), 유실 허용 = 보수적(재초기화=낮은 peak=감쇠 완화, 사이즈 상향 아님). 소비처 = drawdown↑→사이징 taper(`drawdown_damper.get_dd_factor`, executor damper 사슬 min 결합). |
| event dedup | 최악 1회 중복 알림/이벤트(비-매매) |
| monitor 글리치 카운터 | 리셋=보수적(누적 초기화, 정상 관리로 복귀) |

### 6.5 미확정 잔여 (uncertain — 정직 표기)

- **demo-fapi algo 주문 서버측 만료 여부**: B-2 uncertain(e) probe(2026-07-07)로 **재시작창 내 잔존=PERSISTS_ON_EXCHANGE 확정**(재시작 재발주 없음, 거래소 algo 잔존 의존). 그러나 데모 테스트넷이 algo(STOP/TP) 주문을 **장기간 서버측 만료 없이** 유지하는지는 **라이브 probe 미완 → uncertain**. GAP-B 재무장(§6.3)이 이 잔여를 부분 커버(재시작 시 STOP 부재 감지→재발주)하나, **재시작 없이 봇 무중단 장기 가동 중 서버측 만료**는 현행 boot-time verify 로는 못 잡음(runtime 관리 틱 `place_protective_orders` verify 에 의존). 확정 = 데모 거래소 algo TTL 라이브 관측 후.

---

> **인프라 2/7** — 다음 policy·ops·notify·ws·backtest(5 leaf).
