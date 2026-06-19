# Session Result — 자가발전 루프 토대 + 출혈 보호 + 매매방식 정렬 (2026-05-30)

> 인계용. 다음 세션은 `PHASE_STATUS.md`(Activation Board) → `REGISTRY.md`(IMP-219~229) → 본 파일 순으로 읽고 이어간다.
> 전체 테스트: **2272 passed, 0 failed** (`python3 -m pytest tests/ -q`).
> Git: 이 프로젝트는 git repo 아님(.env 시크릿 포함). 인계는 본 파일 + REGISTRY + PHASE_STATUS 로.

## 이번 세션 한 일 (IMP-219 ~ 229)

### A. 출혈 3축 + 정합성 보호 (전부 default ON, 라이브 반영·재시작 완료)
- **IMP-219** 런타임 reconcile — 유령 포지션 청산 재발사 무한루프(거부 4,944건) 차단. `binance_virtual.reconcile_runtime()` + monitor 호출. default ON.
- **IMP-220** Fee 손익분기 게이트 — `p*=(risk+cost)/(reward+risk)>0.45` 차단. `engine/risk/risk/fee_edge_gate.py`. **default ON**.
- **IMP-221** 최소 스탑 플로어 — 저TF scalp 자살스탑(0.06%) → 0.35% floor + TP RR보존. `engine/risk/risk/stop_floor.py`. **default ON**.
- **IMP-225** leverage-독립 절대 notional 캡 — `max_abs_notional_pct=0.50`. 사이징 꼬리 차단. **default ON**.
- **IMP-226** WS 1m 스캘프 이벤트 가드 — FOMC/CPI session BLOCKED·STAND_DOWN 차단(REST 일관). `engine/risk/risk/entry_danger_guard.py`. **default ON**. (전문가 4인 토론 결정: 발표순간 자동스캘프 EV음수.)
- **IMP-227** 스캘프→스윙 승격에 추세전환 조건 — `style_manager.check_promotion(trend=)` + `technical.trend_direction_from_candles`. **`.env` CRYPTO_PROMOTION_REQUIRE_TREND_FLIP=1 활성·재시작 완료**.

### B. 자가발전 루프 토대 (Step 0 / 0.5 — 이번 세션 핵심)
- **IMP-228** Step 0 — R-multiple 초기기준 불변화. `initial_entry_price`/`initial_stop_loss` 개시 기록, addon/BE 가 덮어써도 R 은 초기기준. (R 은 Kelly 입력이라 사이징도 정화.) 무플래그 default.
- **IMP-229** Step 0.5 — **Data Integrity Engine** `engine/learn/review/position_reconstructor.py`. 원본 불변 → partial+final 1포지션 결정적 병합(이중집계 차단), fee 정확합산, R 초기기준, 과청산/orphan 격리 + audit. `clean_stats()` SSOT.
  - 실데이터: 원본 이중집계 77 → 정화 71 포지션. **깨끗한 통계 승률 14.1%/PF 0.18** (오염 stats 가 실제성과를 한참 좋게 보이던 것 확인 — fix 이전 기간 데이터).

### C. 정책·기억
- **Activation Board** 신설(`PHASE_STATUS.md`) — OFF 플래그 추적, "OFF 후 망각" 안티패턴 차단.
- 메모리 `feedback_steady_returns.md` — 공격적+파산선 사수, V1 목표 일일 +3~5%, **default-OFF 반사 금지** 교정.
- 3개 알고리즘 감사(귀속/학습/regime) 완료 — 결함 목록은 아래 "미해결".

## 다음 할 일 (자가발전 루프 — 우선순위 순)

1. ~~**daily_self_review/get_stats 를 `position_reconstructor` SSOT 소비로 배선**~~ ✅ **완료 (IMP-230, 2026-05-30)** — `_pair_closed_trades_for_date` 가 `reconstruct_positions` SSOT 소비(병합·fee·R초기기준), `_compute_pnl_pct` 제거, `collect_day_metrics` 에 `avg_r`/`total_net_pnl` 추가. 실데이터 2026-05-24 net win_rate 10.53%. 전체 2273 PASS. 봇 재시작 불필요(CLI/배치). 상세 REGISTRY IMP-230.
2. ~~**Step 1 — regime 저장 + 히스테리시스**~~ ✅ **완료 (IMP-231, 2026-05-30)** — 신규 `engine/observe/analysis/regime_cell.py`(학습키 {trend(1h:EMA20/50)}×{vol(ADX≥20)} + `RegimeStateStore` 히스테리시스 per-symbol), `executor.py:480` opener 기록 지점에서 `tag_regime` 계산 → `log_trade`(module+class) `regime` 인자 추가 → opener 행 기록. 행동 무관(default ON). 전체 2287 PASS. **봇 재시작 시 라이브 태깅 시작.** 상세 REGISTRY IMP-231.
   - 주의: 원 설계의 "`action_executor.py:472,555` regime='neutral' 하드코딩 제거"는 그 필드가 학습 셀이 아니라 `OrderRequest.regime`{on/neutral/off}(broker 미기록·vestigial)임을 확인하여 보류. "`RegimeStateStore`→`classify_regime`/confluence 차단게이트 배선"(매크로 regime 양자화 점프 완화)은 별도 sub-item 으로 미착수(REGISTRY IMP-231 후속에 명시).
3. ~~**Step 2 — 학습기**~~ ✅ **완료 (IMP-233, 2026-05-30)** — `derive_weapon_deltas_from_cells` 신설: action proxy → trade_log **net R**(`avg_net_r`, fee 반영) engine 셀. 견고 가드(N≥30·shrinkage k20·δcap0.05·floor0.3/ceil1.7·death방지) 전부 구현. `run_evolution_from_trades` 오케스트레이션. reconstructor 에 net R 추가. **검증**: gross R 로는 Scalp1m +0.26 이지만 net −1.82(fee drag 2.08R) — net R 이 필수임을 실증. 현 데이터 전 엔진 N<30 → 학습 0(보수성). 🔴 발견: runtime engine_name ↔ `_KNOWN_ENGINES` 교집합 0 (weapon_weights no-op 잠재버그) → Step3 에서 키 정합 동시 해결. 전체 2305 PASS. 상세 REGISTRY IMP-233 / DATAFLOW §5.
4. ~~**Step 3 — 적용**~~ ✅ **완료 (IMP-234, 2026-05-30)** — 신규 `weapon_weights_store.py`: 영속(`apply_evolution_update`, atomic, clamp[0.3,1.7]) + 적용(`apply_learned_weights_to_candidates`, bot.py 훅, **runtime engine_name 키 → no-op 버그 해소**, tier 중립, default OFF). `run_evolution_from_trades` applied 시 자동 persist. **직교성 코드 검증**(Kelly 입력에 score 없음). end-to-end 실증(학습 +0.05→영속 1.05→후보 50→52). 전체 2318 PASS. 🔴 **발견**: `_KNOWN_ENGINES`("...Signal") vs runtime 키 불일치로 기존 weapon_weights 가 항상 1.0 no-op 이던 것 — 학습 weights(올바른 키)로 해소. 상세 REGISTRY IMP-234 / DATAFLOW.
5. **Step 4 — daily 스케줄** (매일 1~3 자동 → 다음날 반영).

## 미해결 / 감사 발견 (백로그)
- 진입 급감 원인(분석 완료): alt_gate RVOL<1.20x(저거래량) + Grade C 저점수. 게이트 과함 vs 시장조용함은 시간대별 분석 필요(미수행).
- regime NEUTRAL 고착 (VIX≤16 AND SPX+0.5% 너무 타이트, `macro_bias.py:54`). doc/code 불일치(VIX 16 vs 20).
- regime score 양자화 점프(추세중 range 오분류), 1d 해상도 단타 부적합.
- Kelly 소표본에서 5% cap 고착(min_sample 20→40 검토).
- 활성화 대기 큐(PHASE_STATUS): #2 reverse-exit, #3 breakeven-R, #4 pyramiding.
- flaky 테스트 4건(env 오염 순서의존) — spawn task 분리됨.

## 운영 상태
- 봇 가동 중(PID 재시작 05:51 KST, binance_virtual, execute=True, 에러0). IMP-219~227 라이브.
- 실거래 차단 정책 유지. 다음 세션도 paper/testnet 한정.
