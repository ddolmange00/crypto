# 자가발전 루프 — 데이터 생애주기 SSOT

> 작성 2026-05-30. **학습의 본질 = 데이터가 어떻게 기록되고(record), 어디에 저장되며(store),
> 어떻게 활용되는가(reference).** 본 문서는 그 전체 사슬을 실제 코드 검증 기준으로 못박는다.
> Step 2(학습기)·3(적용)·4(스케줄)는 본 문서의 경로를 SSOT 로 삼는다.
> 추측 금지 — 모든 항목은 grep/read/실행으로 검증함.

---

## 1. 한눈에 보는 사슬

```
[체결] executor._execute_signal_locked (engine/execution/executor.py:480)
   │  signal=engine_name, regime=tag_regime(snapshot,symbol)  ← Step1
   ▼
[기록] trade_logger.log_trade  →  data/trade_log.json   (opener 행에 signal + regime + initial_*)
   │
   ▼
[정화] position_reconstructor.reconstruct_positions(trades)   ← Step0.5
   │  opener+partial+final 1포지션 병합, fee합산, R초기기준 → CleanPosition[]
   │  (signal, regime, net_pnl, pnl_pct, r_multiple, outcome)
   ▼
[집계] clean_stats_by_cell(positions)   ← 학습기 입력 SSOT
   │  → { "engine[|regime]": {n_closed, win_rate, total_net_pnl, avg_r, avg_net_r, ...} }
   ▼
[학습] self_evolution.derive_weapon_deltas_from_cells(cells)   ← ✅ Step2 (IMP-233)
   │  신호 = avg_net_r(fee 반영). 가드: N≥30 · shrinkage(k20) · |Δ|≤0.05 · floor0.3/ceil1.7
   │  → weapon_weight_deltas {engine: ±delta}   (engine 키 = runtime engine_name)
   ▼
[영속] data/weapon_weights.json   ← ✅ Step3 (IMP-234) weapon_weights_store.apply_evolution_update
   │  절대 가중치 = clamp(prev + delta, floor 0.3/ceil 1.7), atomic write
   ▼
[적용] apply_learned_weights_to_candidates (bot.py 훅, runtime engine_name 키, tier 중립)
   │  ← ✅ Step3. default OFF(CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED). no-op 키버그 해소.
   ▼
[선택] 후보 신호 점수 boost → max() 선택   ※ Kelly 와 직교: weight→선택, Kelly→사이즈 (곱 금지, 검증 완료)
```

---

## 2. 저장 위치 (data artifact 카탈로그)

| 파일 | 생산자 | 소비자 | 형식 | 상태 |
|---|---|---|---|---|
| `data/trade_log.json` | `trade_logger.log_trade` (executor:480 opener / position_monitor:681·bot.py:252 closer) | `position_reconstructor`, `daily_self_review`, `trade_logger.get_stats` | JSON list (행=체결) | ✅ 운영. **2026-05-30 regime 키 추가**(opener) |
| `data/regime_state/{SYMBOL}.json` | `regime_cell.tag_regime` (`RegimeStateStore`) | `regime_cell.tag_regime`(히스테리시스 read-back) | JSON {regime: {...}} | ✅ Step1 신설. per-symbol |
| `data/ai_native_actions.jsonl` | `action_executor` (LLM 관리 액션) | `self_evolution`(현 proxy 입력), `daily_self_review` | JSONL | ✅ 운영 |
| `data/evolution_history.jsonl` | `self_evolution._append_evolution_history` | (감사/관측) | JSONL | ⚠️ run_evolution 미호출이라 비어있음 |
| `data/weapon_weights.json` | **Step3 예정** (self_evolution 결과 영속) | `MarketContext.weapon_weights` 로더(Step3 예정) | JSON {engine: float} | ❌ 미존재 |

env 오버라이드: `CRYPTO_AINC_ACTION_JOURNAL`, `CRYPTO_AINC_EVOLUTION_HISTORY` (self_evolution).

---

## 3. regime 어휘 3종 — 혼동 금지 (가장 중요한 디테일)

본 프로젝트엔 이름이 같은 'regime' 이 3개 공존한다. **학습에 쓰는 건 (C) 하나뿐.**

| # | 이름 | 어휘 | 산출 | 용도 | 학습 관련 |
|---|---|---|---|---|---|
| A | `_grade_regime` (executor.py:173) | `on`/`neutral`/`off` | daily-bias verdict 파생 | grade 임계·tier policy 셀 (`resolve_tier_policy` 직접 전달) | ❌ 무관 |
| B | `RegimeReport.regime` (`classify_regime`, regime.py) | `bull`/`range`/`bear` | 1d EMA/ADX | confluence long/short 차단 게이트 | ❌ 무관 |
| C | **학습 셀** (`regime_cell.classify_regime_cell`) | `{up,down,flat}_{trend,chop}` | **1h** EMA20/50 × ADX | **trade_log opener 행 기록 → 학습 셀 키** | ✅ **이것** |

- `OrderRequest.regime` (base.py:57) 은 (A) 를 담지만 **전역 소비처 0건 = vestigial**(검증: risk_submit/risk_engine `.regime` 읽기 없음). threshold cell 은 executor 가 `resolve_tier_policy(_grade_regime)` 로 직접 처리하지 이 필드 경유가 아님. base.py 에 명시 주석 부착. 필드 제거는 별도 cleanup 트랙.
- (B)→confluence 에 `RegimeStateStore` 히스테리시스 배선(매크로 regime 양자화 점프 완화)은 **학습 데이터 경로와 무관한 별도 품질 트랙** — 미착수, 백로그.

---

## 4. 현재 단절(break)과 처리 상태

| 단절 | 위치 | 처리 |
|---|---|---|
| trade_log 에 regime 미기록 | log_trade 인자 부재 | ✅ **해소** (Step1 IMP-231: `regime` 인자 + executor 계산) |
| CleanPosition.regime → daily_self_review 미전파 | `_pair_closed_trades_for_date` | ✅ **해소** (본 라운드: closed_trades 에 `regime` 전파) |
| 학습기 입력 집계 부재 (engine×regime) | clean_stats 는 전체 1덩이 | ✅ **해소** (본 라운드: `clean_stats_by_cell` 신설) |
| self_evolution 입력 = action proxy | `derive_weapon_deltas` | ✅ **해소 (Step2 IMP-233)**: `derive_weapon_deltas_from_cells` 신설 — `clean_stats_by_cell` 의 **net R**(`avg_net_r`) 소비. 기존 proxy 함수 보존 |
| 🔴 engine_name 키 불일치 | `_KNOWN_ENGINES`("...Signal") vs runtime("TrendPullback") 교집합 0 | ✅ **완전 해소**: 학습 경로(IMP-234) runtime 키 적용 + LLM 경로(IMP-235) `_KNOWN_ENGINES` 31종 runtime 정합 + drift 방지 테스트. baseline 키 ∩ trade_log 엔진 0→6/6 |
| weapon_weights 영속 부재 | self_evolution 은 delta 반환만 | ✅ **해소 (Step3)**: `weapon_weights_store.apply_evolution_update` → `data/weapon_weights.json`(atomic, clamp). `run_evolution_from_trades` applied 시 자동 |
| 학습 weapon_weights → 후보 적용 미연결 | 현 출처=LLM scenario_analyzer | ✅ **해소 (Step3)**: `apply_learned_weights_to_candidates`(bot.py 훅, tier 중립, default OFF). LLM 경로와 독립 |
| run_evolution(_from_trades) 미호출 | 스케줄러 없음 | ⏳ **Step4**: daily 스케줄 (`run_evolution_from_trades` 호출) |

---

## 5. Step2 계약 (✅ 구현 완료 — IMP-233)

- **입력**: `clean_stats_by_cell(reconstruct_positions(trades).positions, by_regime=...)` →
  `{ "engine[|regime]": {n_closed, n_wins, n_losses, win_rate, total_net_pnl, total_pnl_pct, avg_r, avg_net_r, signal, regime} }`.
  Step2 v1 은 `by_regime=False`(engine 단위 풀링)로 소비 → weapon_weights 가 engine 키(=apply 단 구조)와 일치. regime-조건부 가중은 셀 성숙 후 향후 증분(apply 단 regime lookup 필요).
- **학습 신호 = `avg_net_r`** (gross `avg_r` 아님). 이유: 왕복수수료 0.08%·스탑 ~0.35% → fee drag 가 R 단위로 큼(실측: Scalp1m gross +0.26 → **net −1.82**, drag 2.08R). gross 로 학습하면 최악 엔진을 상향하는 역효과.
- **함수**: `derive_weapon_deltas_from_cells(engine_cells, current_weights)` → `{engine: Δ}`. 오케스트레이션 `run_evolution_from_trades(...)` → `EvolutionUpdate`.
- **regime 미상 처리**: 재시작 전 데이터는 전부 `_UNKNOWN_`(실측 71 포지션). `by_regime=False` 풀링이라 자연히 글로벌 풀로 흡수. append-only → 재시작 후 실 regime 셀 누적.
- **견고 가드 (✅ 구현)**: 셀당 N≥30 / shrinkage `(n·r)/(n+k)` k=20 toward 0 / target=1+0.5×shrunk / clamp[floor 0.3, ceil 1.7] / 단일 |Δ|≤0.05(EMA와 분리) / floor>0 death 방지.
- **키**: weapon_weights 키 = trade_log signal = **runtime engine_name** → aggregator `ctx.weapon_weights.get(engine_name)` lookup 과 일치. ⚠️ `_KNOWN_ENGINES`("...Signal")는 불일치(no-op 잠재버그) → Step3 에서 정합화.
- **직교 원칙**: weapon_weight → 엔진 *선택*(점수 boost), Kelly → *사이즈*. 둘을 곱하지 않는다.
