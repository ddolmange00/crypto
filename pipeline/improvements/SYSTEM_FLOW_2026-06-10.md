# CRYPTO_PROJECT — 라이브 매매 시스템 작동 구조도 (2026-06-10)

> 코드 근거 매핑 + 3 독립 적대검증(workflow `map-live-trading-system`, 9 mapper + 3 verifier).
> 검증 결과: 9 스테이지 핸드오프 전부 코드상 실연결, 끊긴/발명 경로 0. 교정 3건 반영(alt_gate
> live 경로·stop_floor default ON·BE-R aggressive ON). CLAUDE.md §3 아키텍처의 현행 갱신판.
> ⚠️ 핵심(2026-06-10 02:25 .env 교차확인 **정정**): **AI Native LLM 동적관리는 .env 상 ON·라이브 작동중**
> (gemini-2.5-flash-lite, 5키 로테이션). 진입파라미터 정책은 실제 적용되나, **포지션 관리액션
> (TIGHTEN_SL)은 최근 184건 100% `exec=False`(`missing_new_sl`)로 무효** — 켜졌으나 관리 가치가
> 미착지. (워크플로 매퍼는 코드 `getenv` default(OFF)를 봤고 실제 `.env` override(ON)를 미반영 →
> 본 문서 최초판 'dormant' 표기는 오류였음.) 시그널·게이트·청산관리 코어는 결정론 룰베이스로 가동.

## 작동 흐름 (entry → 발주 → 보유관리 → 학습 → 관측)

```
┌──────────────────────────────────────────────────────────────────────────┐
│ ① SCAN ORCHESTRATION   bot.py _run_scan_once  (30s 데몬, _scan_execution_lock)│
│    pre-gate: daily_bias STAND_DOWN / session BLOCKED / 미관리 orphan → skip   │
└───────────────┬──────────────────────────────────────────────────────────┘
                │ scanner.scan(symbols)
                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ ② MARKET DATA → MarketSnapshot                                            │
│    Binance 공개 GET klines/mark/funding/OI/LSR/taker  ← mainnet 읽기전용(무서명)│
│    + macro_regime_provider(SSOT, RLock+TTL 300s) + vol_state + forming봉 드롭 │
│    [N1 snapshot.news=OFF · taker_flow_client=미배선]                         │
└───────────────┬──────────────────────────────────────────────────────────┘
                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ ③ SIGNAL ENGINES → TradeSignal  (candidates 중 max analysis_score 선택)     │
│    ACTIVE  : trend_pullback(롱) · breakdown(숏) · multi-TF 1m/3m/5m/15m      │
│             + confluence(grade boost) · support_dip_long · SEQ 4-mode       │
│    ON·dormant: crowd/basis/naked/vwap fade · spot_perp_cvd · max_pain       │
│             (snapshot 데이터 wiring/baseline 대기 → 데이터 None=즉시 skip)    │
│    engine_profile: conviction/key_conditions = 기록·측정만 (sizing OFF)      │
└───────────────┬──────────────────────────────────────────────────────────┘
                │ scan-loop 진입게이트 직렬: cross_engine → alt_gate[IMP-282]
                │   → micro → adx/rsi → news_entry   (실패=continue)
                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ ④ GATES · RISK · SIZING   engine/execution/executor.execute_signal         │
│    ENFORCE   : duplicate_guard · stop_floor(ON) · structural_stop(ON)       │
│               · SEQ 4-mode · setup_quality · grade(C 차단)                   │
│    OBSERVE/off: regime_engine · regime_side · reversal · SR · over_extension │
│               · fee_edge · IMP-282 classify_*(GATE_MODE=legacy→SHADOW 차단)   │
│    SIZING    : Kelly(Half f*×0.5, cap 5%, 음수edge/zero-win→0=no-entry)      │
│               combined_mult = ev×seq×kelly×damper×grade×lves×conf×vol_target │
│  ┌──────────────────────────────────────────────────────────────────────┐ │
│  │ risk_engine.evaluate_order   ◀── 모든 진입의 단일 CHOKEPOINT           │ │
│  │ kill_switch(fail-closed)·일/연속손실(worst-case)·universe·leverage cap·│ │
│  │ correlation ρ≥tier·portfolio heat·notional/single-symbol cap·SL 부호   │ │
│  └──────────────────────────────────────────────────────────────────────┘ │
└───────────────┬──────────────────────────────────────────────────────────┘
                ▼  통과분만
┌──────────────────────────────────────────────────────────────────────────┐
│ ⑤ EXECUTION → BROKER                                                       │
│    PaperBroker(시뮬·디스크 SSOT)  │  BinanceFuturesVirtualBroker(testnet)   │
│    ❌ mainnet 발주 경로 없음   [ladder/maker entry = default OFF → taker]     │
│    → Position 생성 + trade_log opener(decision_id/engine/regime/sl_basis)   │
└───────────────┬──────────────────────────────────────────────────────────┘
                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ ⑥ POSITION MONITOR · EXIT   bot.py _monitor_loop  (30s)                    │
│    ENFORCE : BE-R(aggressive ON) · Chandelier trail · TP1 부분익절+SL→BE ·   │
│      TIME_STOP · adaptive_time_stop RUNNER 연장 · TP2 reanchor ·            │
│      ghost-drop 회계(userTrades SSOT, 외부/native/수동 청산 손익 반영)        │
│    OBSERVE : tp_downward · pre_tp_giveback · pre_tp_trail_defer · mfe_path   │
│    should_block_exit: ALL_BLOCK kill 시에만 auto-close 차단(진입은 entry_only)│
└──────────┬────────────────────────────────────────────┬───────────────────┘
           │ exit fills                                   │ (보유 중, 매 틱)
           ▼                                              ▼
┌───────────────────────────┐          ┌──────────────────────────────────────┐
│ ⑦ AI NATIVE (LLM 동적관리) │          │ ⑧ LEARNING · OBSERVE                  │
│  ✅ .env ON·작동중(gemini)  │          │  LIVE 배선:                            │
│  진입파라미터정책=applied   │          │   trade_logger→reconstructor net-R     │
│  ⚠️ 관리액션 TIGHTEN_SL:    │          │   (SSOT) → Kelly R-history ──┐         │
│   184건 100% exec=False     │          │   data_rollup(일집계)         │feedback │
│   (missing_new_sl)=무효     │          │  cron/offline(미배선):        │  ↓      │
│   history작업기억=배선됨     │          │   attribution·weekly_review·  │ ④사이징 │
│   trend_reversal=observe   │          │   confidence_calibration·     │         │
│   news refresh=observe     │          │   mistake_ledger              │         │
│  (LLM은 informs only —      │          │  self_evolution=scheduler OFF │         │
│   risk/SL 클램프 불가침)    │          │   (weapon_weights dormant)    │         │
└───────────────────────────┘          └───────────────┬──────────────────────┘
                                                        ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ ⑨ DASHBOARD · NOTIFY   (read-only 관측 sink — 주문/정책 무변경)             │
│   crypto_dashboard.json(net-R, atomic) → STOCKBOT_V3(9101) 패스스루         │
│   텔레그램: 진입/관리/청산 알림 · heartbeat                                  │
│   review_queue ready → 🔔 검토타이밍 PUSH(신규 2026-06-10) → 사람 enforce 결정│
└──────────────────────────────────────────────────────────────────────────┘

   ▸ 피드백 루프 (자동):  ⑧ net-R → Kelly R-history → ④ 사이징
   ▸ 관측 루프 (사람):    전 스테이지 → ⑨ 대시보드/검토push → 사람 enforce 승격 → 코드
```

## ACTIVE vs WIRED-BUT-OFF (정직한 현행 상태)

| 레이어 | 현재 라이브 구동 | 배선됐으나 OFF/observe |
|---|---|---|
| 시그널 | trend_pullback·breakdown·multi-TF·support_dip·SEQ | fade 4종·spot_perp_cvd·max_pain (데이터 대기 dormant) |
| 진입게이트 | duplicate·stop_floor·structural_stop·SEQ·correlation·kill_switch | regime/reversal/SR/over_extension/fee_edge/IMP-282(전부 observe·shadow) |
| 사이징 | Kelly(net-R R-history) | conviction sizing(OFF, 변별≈0 관측중) |
| 청산관리 | BE-R·Chandelier·TIME_STOP·adaptive_RUNNER·TP1·ghost회계 | tp_downward·pre_tp_giveback·pre_tp_trail_defer(observe) |
| **LLM 동적관리** | **.env ON·작동중**: 진입파라미터 정책 applied | **관리액션 inert** — TIGHTEN_SL 184건 100% `missing_new_sl` 거부(action_executor.py:462). LLM이 new_sl 미전달 → 관리가치 미착지(차기 최우선 결함) |
| 학습 | trade_log·reconstructor·data_rollup·Kelly feedback | attribution·weekly·calibration·mistake_ledger(cron/offline)·self_evolution(OFF) |

## 안전경계 (검증됨)
- **실거래 차단**: broker = paper/binance_virtual 전용. mainnet은 **공개 GET 마켓데이터 읽기만**(klines/funding/OI/LSR/ticker, 무서명). `/order`·account·HMAC 발주 경로 없음.
- **단일 chokepoint**: 모든 진입은 `risk_engine.evaluate_order` 통과 필수. kill_switch는 entry fail-CLOSED.
- **fail 방향**: SEQ/regime_side/session = fail-CLOSED(버그 시 차단), reversal/SR/over_extension = fail-OPEN(additive 보호).
- **observe→enforce 2단**: 신규 전략은 전부 observe(기록만) 배포 → n≥30 + Codex + 대표님 승인 후에만 enforce.

## 검증 잔여(med/low, 본 문서엔 교정 반영됨)
- alt_gate: executor 아닌 **bot.py scan 루프(:2591-2632)에서 IMP-282 enforce** (매핑 note 오도 교정).
- stop_floor: default **ON**(stop_floor.py:46='1') — 1 mapper note의 'OFF' 오류 교정.
- BE-R: 코드 default OFF이나 **aggressive 프리셋 ON 오버라이드**(라이브 활성).
- 환각성 함수/파일/배선 주장 0. 9 스테이지 핸드오프 코드 실연결 확인.
