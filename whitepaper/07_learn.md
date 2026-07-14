---
type: whitepaper
status: active
updated: 2026-07-10
component: 07_learn
question: 결과에서 무엇을 어떻게 배워 되먹이나 (net-R·attribution·prior 학습)
flow: 10
tags: [crypto, whitepaper, learn, net-r, attribution, prior, ssot]
---

# 07 학습·성과 되먹임 (Learn) — net-R·attribution·prior 학습

> 답하는 질문: **"결과에서 무엇을 어떻게 배워 되먹이나."**
> 체결·청산 기록이 어떻게 수집되고(수집), 어떻게 오염 없이 성과 단위로 복원되며(재구성 = net-R SSOT),
> 무엇이 어떤 축으로 세어지고(집계), 어떤 값이 실제 라이브 결정에 되돌아가는지(되먹임)를 서술한다.
> flow 대응 = `flow_V2/_legacy_from_flow/10_learn/` · 감사 원장 = `flow_V2/SYSTEM_FLOW_MAP.md` [10 Learn]·G6.

## Part 1 — 기존 매매 시스템

### 1.0 전체 조감 — 4단 파이프라인

```
[수집]                     [재구성]                        [집계]                      [되먹임]
trade_log.json      →  reconstruct_positions()      →  clean_stats_by_cell     →  A. weapon_weights (엔진 선택 가중, 라이브)
(BUY-SELL pair SSOT)   = CleanPosition (CLOSED만)      engine_health              B. shrunk_p_win (EV 게이트 승률, 라이브)
entry_decisions.jsonl  · net-R = net/(초기risk×qty)     data_rollup(일일)          C. Kelly R-history (사이징, 라이브)
trade_journal.jsonl    · 오염가드 3축 격리              attribution                D. engine_params override (임계, 소비만 배선)
shadow_trades.jsonl    · 학습 venue = paper 고정        confidence_calibration     E. record-only 군 (리포트·ledger·advisory)
ai_native_actions.jsonl                                                            F. dead 경로 (미배선)
```

4단 전체를 관통하는 두 가지 불변 규율:

1. **net-R SSOT** — 학습·사이징이 소비하는 모든 성과 수치는 `position_reconstructor.reconstruct_positions()`가 복원한 `CleanPosition.r_multiple_net`(수수료 반영, 진입 시점 불변 기준) 하나에서 나온다. 로컬 재계산 금지.
2. **학습 venue = paper 고정** — 학습·사이징 경로는 전부 `ledger_venue.resolve_learning_venue()`(기본 `paper`)를 경유한다. 런타임 venue(binance_virtual)가 무엇이든 학습은 메인넷-가격 페이퍼 성과만 본다(§1.2.4).

---

### 1.1 수집 — 무엇이 기록되는가

#### 1.1.1 trade_log.json — 체결 원장 (paired-trade 진실원)

`engine/learn/review/trade_logger.py`. 경로 SSOT = `Settings.trade_log_path` = `data/ledger/trade_log.json`(`config/settings.py:153`, `ledger_dir=PROJECT_ROOT/data/ledger` `:142`). BUY-SELL pair 매칭 방식의 단일 JSON 배열 원장. 스키마(파일 docstring `trade_logger.py:5-22`): 엔트리마다 `id`(hex8)·`ts`(ISO KST)·`symbol`·`side`(BUY|SELL)·`direction`(LONG|SHORT)·`qty`·`price`·`stop_loss`·`tp1`·`tp2`·`signal`·`mode`·`note`·`pair_id`.

**기록 주체** = `TradeLogger.log_trade()`(`trade_logger.py:912`). 진입(open)과 청산(close)이 같은 함수로 들어오며, close 행은 같은 `symbol`·`direction`·**같은 `mode`(venue)**의 미청산 opener 를 찾아 `pair_id`로 연결한다(`trade_logger.py:974-987` — cross-venue pair 차단). partial close(`note="partial_close"`)는 opener 를 소진하지 않고 `pair_id`만 단다(`trade_logger.py:969,985-987`).

학습에 결정적인 필드들이 **진입 시점에** 함께 영속된다:

| 필드 | 기록 조건 | 용도 | 근거 |
|---|---|---|---|
| `initial_entry_price` / `initial_stop_loss` | open 시 불변 저장 | net-R 분모(초기 리스크) — 이후 SL 이동이 R 을 오염시키지 않음 | `trade_logger.py:1027-1030` |
| `regime` | open 시 | 학습 셀 차원(signal×regime) | `trade_logger.py:1032-1033` |
| `decision_id` | open 시 | entry_decisions ↔ trade_log 조인 키(귀속) | `trade_logger.py:1035-1036` |
| `trade_style` (scalp/day/swing) | open/close | Kelly per-style 셀 분할·승격 반영(close 값 = live position 전달) | `trade_logger.py:1046,1052-1053` |
| `strategy_id` / `source_engine` / `fire_mode` | open 시 | by_strategy 귀속·scenario 단일경로("ZoneScenario")로 붕괴한 발원 엔진 복원 | `trade_logger.py:1054-1064` |
| `build_id` | 전 행 | 코드 버전(epoch) 귀속 | `trade_logger.py:1001` |
| `mode` (`paper` \| `binance_virtual`) | 전 행 | venue 분리(학습=paper 필터의 키) | `trade_logger.py:998` |
| `entry_trigger_price` / `entry_fill_vs_trigger_bps` | open 시(진입 시점 live mainnet mark 보유 시) | 진입 stale 가짜-win 격리 판정 입력 | `trade_logger.py:1021-1025` |
| `trigger_price` / `fill_vs_trigger_bps` | close 시(미지정 시 SSOT 산식 auto-derive) | 청산 fill-artifact 격리 판정 입력 | `trade_logger.py:1011-1016` |
| `mfe_pct` / `mae_pct` | close 행에 삽입 | 보유 중 최대 유리/불리 excursion(재시작 복원 영속 포함) | `trade_logger.py:1078-1096` |
| `fee` | 행별 | net P&L 산출(진입 1회 + 청산 leg 별) | `trade_logger.py:1009-1010` |

trade_log.json 은 **prune 금지 대상**이다 — 자가발전(paired-trade 재구성)의 진실원이라 data_rollup 이 다른 저널을 정리할 때도 보존한다(`data_rollup.py:13-14,463`).

#### 1.1.2 보조 수집원

- **`entry_decisions.jsonl`** — 진입 결정 메타(chosen_engine·bases(근거 다발)·조건강도·conviction·`decision_id`). attribution·confidence_calibration 의 예측측 입력.
- **`trade_journal.jsonl`** — 범용 이벤트 저널(`trade_journal.py:18-27`, `{timestamp, event_type, payload}` append-only). 차단 사유 분포 등 운영 텔레메트리로 rollup 에서 집계.
- **`shadow_trades.jsonl`** — 게이트에 막혔거나 미채택된 가상 신호의 forward MFE/MAE·would_pnl 추적(shadow_runner — ledger-only, 주문 제출 0). MFE/MAE 는 매 refresh 시점의 현재 mark running max/min 으로만 갱신한다(forming-bar/미래 캔들 미사용 — `flow_V2/_legacy_from_flow/10_learn/research.md` §shadow forward sampling).
- **`ai_native_actions.jsonl`** — LLM 동적관리 액션 저널(주 소속 09_manage). 학습층에서는 dead 경로(run_evolution action-proxy)의 입력으로만 남아 있다(§1.4.6).

---

### 1.2 재구성 — net-R SSOT (`position_reconstructor.py`)

#### 1.2.1 reconstruct_positions — 원장 → CleanPosition

`reconstruct_positions(trades, *, venue=None)`(`position_reconstructor.py:340`)이 원본 행(읽기 전용, mutate 없음)을 opener 당 1개의 `CleanPosition`(`position_reconstructor.py:39-92`)으로 병합한다.

- **CLOSED 만** 학습 코호트에 들어간다. 미청산 opener(`pair_id` 미소진)는 제외 — P&L 미확정 상태의 학습 유입 차단. 단 미청산 포지션의 부분익절 실현분은 `open_partials`(대시보드 누적 수익 표시용)로 분리 반환하며 학습 코호트는 불변이다(`position_reconstructor.py:95-126`).
- 손상 데이터는 **격리(quarantine)** 한다: opener 없는 closer(`orphan_closer_no_opener`, `position_reconstructor.py:369-375`), 수량 미달 청산(`under_close_qty_mismatch`, `position_reconstructor.py:470-475`) 등. corrupt row 1개가 전체 재구성을 크래시하지 않도록 NaN/Inf 안전 파싱을 전 필드에 적용한다(`position_reconstructor.py:149-162`).
- venue 지정 시 재구성 **전에** 해당 venue 행만으로 페어링한다(`position_reconstructor.py:353-356`) — opener 와 closer 는 같은 런타임의 산물이라 mode 가 동일하므로 prefilter 가 페어링을 깨지 않는다.

#### 1.2.2 net-R 산식 — 학습 신호의 정의

`position_reconstructor.py:477-518`:

```
gross  = Σ_leg (청산가 − 진입가) × leg수량        (SHORT 은 부호 반전)
fee    = 진입 fee 1회 + Σ 청산 leg fee            (진입 fee 이중차감 차단)
net    = gross − fee
risk   = |initial_entry_price − initial_stop_loss|   ← 진입 시점 불변 기준
r_multiple      = (청산가중평균 − init_entry) / risk          (gross R, 표시·참고용)
r_multiple_net  = net / (risk × opener_qty)                    (fee 반영 R — 학습 신호)
```

핵심 성질 두 가지: ① 분모가 **진입 시점** `initial_*` 라서 이후 트레일링 SL 이동이 R 을 부풀리지 않는다. ② stop 이 없던 포지션은 `r_multiple_net=None` — 0 으로 오염시키지 않고 학습 표본에서 자연 제외된다(`clean_stats` 가 None 을 세지 않음).

`outcome` 은 net 기준 win/loss/breakeven(`position_reconstructor.py:493-498`) — gross 양수·net 음수인 small-win 이 승률을 낙관 오염하지 않는다.

#### 1.2.3 오염 가드 3축 — survivorship 격리

`apply_fill_artifact_guard(positions)`(`position_reconstructor.py:691-708`)가 학습 소비자 공용 진입점으로 세 개의 직교 가드를 체이닝한다. **표시/리포트 경로에는 적용하지 않는다**(표시는 현행 회계 유지 — B+ 설계).

| 가드 | 무엇을 잡나 | 판정 | 처리 | env (기본) |
|---|---|---|---|---|
| ① entry-stale 가짜 win (IMP-372) | paper 브로커가 stale 신호가로 체결 → live mark 가 이미 TP1 너머 → 0분 가짜 익절 | PRIMARY: `\|entry_fill_vs_trigger_bps\| > 심볼 임계`. venue-gate: **paper 행만**(testnet 은 live 체결이라 미발생, `position_reconstructor.py:279-283`). multi-leg(addon/ladder) 진입은 미판정. 레거시(entry-side 미측정) paper 행만 proxy 폴백(60초 창 + TP1 + trigger 기하) | occurrence **전량 제외** | `CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED=1` (`:197`) · 창 `CRYPTO_ENTRY_STALE_FAKEWIN_WINDOW_SEC=60` (`:211`) |
| ② 미검증 추정 외부청산 (ghost-drop S1) | userTrades 미검증 외부/native 청산을 추정가로 net 재구성 → favorable mark 면 가짜 win | closer `exit_reason` 에 `EXTERNAL_CLOSE_ESTIMATE` 포함(`position_reconstructor.py:556-559`). 검증된 EXTERNAL_CLOSE(실손익)는 유지 | **occurrence 보존·net_r 학습 제외**(risk_engine 은 별도로 보수 ≤0 반영 — 손실게이트 안전과 학습 무오염 분리) | `CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED=1` (`:204`) |
| ③ 청산 fill-artifact (IMP-337) | testnet 체결가 vs trigger 괴리 과다(왕복 artifact) | `\|worst_fill_vs_trigger_bps\| > 임계` — worst = 청산 leg 중 \|bps\| 최대(부호 보존, `position_reconstructor.py:525-539`). None(미측정 legacy)은 0 이 아니라 "미측정" → 보존 | 제외 | `CRYPTO_FILL_DIVERGENCE_GUARD_ENABLED=1` (`:622`) · 임계 `CRYPTO_FILL_DIVERGENCE_THRESHOLD_BPS=50.0` (32표본 bootstrap, 미보정 — `:632`) |

세 가드 모두 fail-closed 파싱(명시적 false 토큰만 OFF — 오타가 가드를 조용히 끄지 못함)이다.

가드 ①의 v2 이력은 이 층의 설계 감도를 보여준다: v1 proxy(발화시점 trigger_price를 진입 mark 의 proxy 로 사용)는 **정상 빠른 스캘프 TP1 승리를 오격리**했다 — scalp 이 opener 의 49.5%인 상태에서 '빨리 이긴 거래'만 체계적으로 누락 → 엔진 net-R 하향 편향(`position_reconstructor.py:171-178`). v2 는 entry-side 괴리를 직접 측정해 fresh 진입(괴리≈slippage)과 stale 진입(괴리 큼)을 변별하고, venue-gate 로 binance_virtual 의 venue noise 오격리도 차단했다(`:185-194`).

#### 1.2.4 학습 venue 분리 — paper 고정의 이유 (L3-b/T5)

`engine/learn/review/ledger_venue.py`. trade_log.json 은 venue 무구분 단일 원장이고, 행마다 `mode` 태그로 구분된다(무태그 legacy = binance_virtual 간주, `ledger_venue.py:112-128`).

두 개의 venue resolver 가 있고 **용도가 다르다**:

- `resolve_active_venue()`(`ledger_venue.py:70`) — **런타임/표시 전용**(대시보드·status·position 회계). CRYPTO_BROKER 기준 현재 활성 venue.
- `resolve_learning_venue()`(`ledger_venue.py:85`) — **학습·사이징 전용. 기본 = `paper`.** env `CRYPTO_LEARNING_VENUE`: `active`=구 런타임 venue 폴백(롤백) · `paper`/`binance_virtual`=명시 override · 필터 자체 OFF(`CRYPTO_LEDGER_VENUE_FILTER_ENABLED=0`)면 None(전체).

**분리의 이유(IMP-352)**: binance_virtual(테스트넷)의 net-R 은 "가짜 SL" testnet 체결 위에서 만들어진 무효 성과다. 런타임이 binance_virtual 로 돌 때 EV p_win·Kelly W 가 런타임 venue 를 학습하면 무효 데이터를 학습한다 → 2026-07-06 L3-b 진단으로 학습 venue 를 paper(메인넷-가격 유효 성과)로 고정했고, T5 follow-up 으로 **전 학습 경로를 통일**했다: EV p_win(win_prior)·Kelly W(module 함수 `trade_logger.py:688` + 인스턴스 메서드 `trade_logger.py:1496` 둘 다)·self_evolution(`self_evolution.py:763-765,796-802`)·data_rollup(`data_rollup.py:360-361`)·attribution(`attribution.py:282`)·weekly/daily review — 학습소스 이원화 0(`ledger_venue.py:96-100`).

부작용의 정직한 기록: paper 표본이 극빈이라 Kelly 는 fallback·EV 는 prior 폴백으로 동작한다(死나선 없음 — 데이터가 쌓이며 자동 활성). paper 회계의 잔여 편향(touch-fill 상방·funding 무청구, swing 실거래 대비 0.05~0.5R 낙관)은 shrinkage prior 주도가 흡수하는 것이 현 방어이며, 실계좌 전환 전 cohort 보정 재검토가 lock 되어 있다(`win_prior.py:25-29`).

#### 1.2.5 build_learning_positions — 표준 학습 코호트 빌더

`build_learning_positions`(`position_reconstructor.py:759-793`)는 아래 순서를 한 함수로 묶은 표준 빌더다:

```
(venue filter) → reconstruct → (close_ts window) → (require_trade_style) → (fill_artifact guard)
```

**정직한 구분 — 학습 소비자가 이 빌더를 다 경유하지는 않는다. 실코드상 3경로다:**

1. **빌더 경유**(래퍼 직접 호출) — `engine_health.py:71` · Kelly R-history(`trade_logger.py:618`) · `attribution.py:283` · `weekly_review.py:119` · `confidence_calibration`. 셋업별 승률(채널 B)·사이징(채널 C)·귀속이 여기서 나온다.
2. **primitive 직접 조립** — self_evolution(채널 A)은 `apply_fill_artifact_guard(_filter_positions_by_window(reconstruct_positions(..., venue=resolve_learning_venue()).positions))`로 **빌더를 거치지 않고** 동일 primitive(reconstruct + window + guard)를 손수 조립한다(`self_evolution.py:800-804`) — evidence digest 산출에 positions 객체가 필요해 cells-only 래퍼를 못 쓰기 때문(코드 주석 `:788-789`).
3. **reconstruct 직접 + 축별 guard** — data_rollup 은 `reconstruct_positions(..., venue=resolve_learning_venue())`만 직호출(`data_rollup.py:361`) 후 final-close KST day 로 필터하며, fill-artifact guard 는 전역이 아니라 `by_strategy` 축에만 적용한다(§1.3.3).

세 경로 모두 동일 venue(paper)·동일 net-R primitive 를 쓴다는 불변식은 지켜지나, "단일 파이프라인 경유"는 아니다.

- 시간창 필터 `filter_positions_by_close_ts`(`position_reconstructor.py:728`)는 순수 함수(env 미참조)로 단일화되어 있고, 소비자별 env(self_evolution=`CRYPTO_EVOLVE_LOOKBACK_DAYS`/`CRYPTO_EVOLVE_MIN_TS`, Kelly=`CRYPTO_KELLY_RHISTORY_*`)가 파라미터를 주입한다 — window 로직 SSOT 는 하나, env 결합은 소비자별 분리.
- `require_trade_style=True` 는 trade_style 계측 포지션만 남긴다(기본 OFF — 켜면 표본 급감 가능, 소비자 판단).

---

### 1.3 집계 — 무엇이 어떤 축으로 세어지는가

#### 1.3.1 clean_stats / clean_stats_by_cell — 셀 통계 SSOT

`clean_stats(positions)`(`position_reconstructor.py:820-848`): n_closed·win_rate(win/loss 만 분모, **단위=0–100 퍼센트** `×100` `:840`)·profit_factor·avg_r(gross)·**avg_net_r**·**n_net_r**(net-R 보유 표본수)·**std_net_r**(n≥2, LCB 산출용). `clean_stats_by_cell(positions, by_regime)`(`:854-894`): 셀 키 = `signal|regime`(regime 미상은 `_UNKNOWN_` 명시 버킷) 또는 `signal` 단독. 자가발전 학습기의 입력 SSOT.

#### 1.3.2 engine_health — 엔진 건강도 (read-only 권고)

`engine/learn/review/engine_health.py`. `compute_engine_health(venue)`(`engine_health.py:49`)가 `build_learning_positions(apply_fill_guard=True)` 경유 net-R 로 엔진별 `{n, net_r_sum, net_r_mean, win_rate, recommendation}` 산출. 권고 = `suppress`(n≥20 ∧ mean<−0.10) / `watch`(mean<0, 표본부족) / `keep`. env: `CRYPTO_ENGINE_HEALTH_NETR_FLOOR=-0.10`(`:26`)·`CRYPTO_ENGINE_HEALTH_MIN_N=20`(`:34`).

**직접 봇 상태를 바꾸지 않는다** — 운영자(또는 `scripts/engine_health_report.py --apply`)가 engine_lifecycle 에 반영하는 observe→enforce 도리(`engine_health.py:5-7`). 동시에 이 함수의 `win_rate`/`n` 이 **EV 게이트 shrunk_p_win 의 raw 실측 공급원**이다(§1.4.2) — 즉 record-only 권고와 라이브 승률 공급의 이중 역할. ⚠️ **단위 주의**: engine_health 의 `win_rate` 은 **0–1 비율**(`wins/n`, `engine_health.py:101`)이고 `shrunk_p_win` 의 raw 입력도 0–1 을 요구한다(`win_prior.py:156` 이 `0.0≤raw≤1.0` 미충족 시 prior 로 fail-soft 폴백). 반면 clean_stats 의 `win_rate`(§1.3.1)은 **0–100%** — 이 둘을 혼용해 clean_stats 값(예 63.0)을 shrunk_p_win 에 먹이면 `>1` 이라 전량 prior 폴백 = **shrinkage 붕괴**(학습이 조용히 죽는다). EV 경로가 engine_health(0–1)만 소비하는 것은 이 붕괴 회피 설계다.

주의 계약: `trade_logger.get_stats_by_engine()`(`trade_logger.py:762`)는 reconstructor 경유이지만 **gross avg_r 반환** — 정비/학습 결정은 반드시 engine_health 의 net-R 을 쓴다(`engine_health.py:9-11` 주석으로 lock).

#### 1.3.3 data_rollup — 일일 집계·데이터 라이프사이클

`engine/learn/review/data_rollup.py`. 매 KST 일경계(멱등 — `data_rollup_state.json` 게이트, `:437-445`)에 그날 raw 를 **전체 재계산** 집계로 압축(`rollup.v1`, `data/rollups/{day}.json`)하고 오래된 raw 를 gzip 아카이브 후 prune 한다. env: `CRYPTO_DATA_ROLLUP_ENABLED=1` · `CRYPTO_ROLLUP_RETAIN_DAYS=14` · `CRYPTO_ROLLUP_HOUR=0`(`:84-101`).

trade_log 집계(`aggregate_trade_log_positions`, `data_rollup.py:236-314`)는 row 가 아니라 **CleanPosition 입력**이다(구 row-level 방식은 partial 이중카운트 + cross-day 분할이라 폐기). venue = `resolve_learning_venue`(`:360-361`), 날짜 배정 = final-close KST day. 두 축:

- `by_signal_direction` — 역사적 미격리 코호트 그대로(byte-identical, 기존 소비자 무영향).
- **`by_strategy`** (P3-2, 2026-07-07 신설) — 키 = `strategy_id|src_or_signal|direction`. ①미태깅은 `"untagged"` 버킷 격리(실전략 키 병합 금지, `:303-305`) ②signal 차원은 `source_engine or signal`(scenario 단일경로로 "ZoneScenario" 붕괴한 발원 엔진 복원, `:306-309`) ③**guarded cohort** — `apply_fill_artifact_guard` 를 축 자체에 적용(전략 성과 되먹임용 clean cohort, `:295-300`). 값 = count·win_rate_pct·sum/mean_net_r·n_net_r.

prune 규율: trade_log.json 만 prune 금지(진실원), entry_decisions/shadow/journal/response_log 등은 gzip 아카이브 후 재작성(데이터 손실 0, `:463-499`).

#### 1.3.4 attribution — 결정↔결과 귀속 (L3)

`engine/learn/review/attribution.py`. 진입 기록(entry_decisions)을 실현 결과(CleanPosition)에 **보수적으로** 링크한 뒤 ①conviction→승률 검증 ②패배 2분류를 낸다.

- **링크 2-pass**(`link_decisions_to_outcomes`, `attribution.py:131-191`): pass1 = EXACT(opener_id→`decision_id` 권위키; 권위키 보유 opener 는 EXACT 실패 시 fuzzy 로 *다른* decision 에 오배정하지 않고 미링크). pass2 = FUZZY(레거시만; symbol·engine·side·price±0.3%·인과창 유니크 매칭 + 1:1 소비). 모호(0개/2개+)는 **미링크** — 추측 귀속 금지(0-A).
- **인과창 lookahead 가드**: `signed = open_ts − decision_ts` 가 `−2.0s ≤ signed ≤ 900s`(`_TS_FUTURE_GRACE_SEC=2.0`, `attribution.py:126-128,107-111`) — 체결 **후** 로깅된 decision 을 미래 매칭하는 측정 lookahead 차단(구 120s grace 의 누설을 2.0s clock-skew 단일 상수로 봉합, confidence_calibration 과 값 공유). outcome(net_r)은 매칭 **후**에만 읽는다.
- **패배 2분류**(`attribute_loss`, `attribution.py:67-87`): chosen 근거 강도 ≥0.55 → `calc_error`(조건은 맞았는데 짐 = SL/TP/사이즈 세부 문제) / 미만 → `wrong_match`(조건↔유형 매칭 문제). 검증 프로필 미보유 엔진은 `unprofiled_default` 분리(generic 조건 강도로 2분류하면 오염).
- 진입점 `run_attribution()`(`attribution.py:245-287`)은 학습 SSOT 규율 완비: `resolve_learning_venue` + `build_learning_positions(apply_fill_guard=True)`.

#### 1.3.5 confidence_calibration — 메타인지 진단 (offline observe-only)

`engine/learn/review/confidence_calibration.py`(docstring `:1-26`). "확신(conviction)이 높으면 실제로 더 이겼는가"를 AUC(discrimination)·Spearman(conviction, net_r)·reliability table 로 측정. conviction 은 확률이 아니므로(max>2.4 관측) 가정-최소 지표만 사용. 조인은 attribution 과 동일한 EXACT+인과창 fuzzy. **런타임 매매로직 무변경**(offline 진단 전용).

---

### 1.4 되먹임 — 무엇이 라이브로 돌아가고, 무엇이 기록에 그치나

**전체 지도** (라이브 소비 = 이 값이 바뀌면 다음 주문·선택·사이즈가 실제로 바뀐다):

| 채널 | 학습값 | 생산자 | 라이브 소비 지점 | 상태 |
|---|---|---|---|---|
| A | weapon_weights (엔진 선택 가중) | self_evolution Loop A(일일) + WFA 게이트 | `bot_app/scan.py:763-765` 후보 점수 boost → `max()` 선택 | **라이브 배선 완료 — 현재 실질 no-op**(표본 미달로 파일 미생성, 아래) |
| B | shrunk_p_win (셋업별 승률) | engine_health(net-R) + win_prior shrinkage | EV 게이트 3점: enqueue `engine/observe/analysis/zone_scenario.py:369` · fire `engine/decide/thesis/thesis_builder.py:248` · seq `engine/risk/risk/seq_quality.py:498` | **라이브 — 단 임시 un-gate 로 prior 지배**(아래) |
| C | Kelly R-history (net-R 리스트) | build_learning_positions 경유 | `decide/scenario/pipeline.py:73-75` → `kelly_sizing.compute_kelly_size` | **라이브 — 표본 미달 시 중립 fallback** |
| D | engine_params (임계 override) | R10-3 param_optimizer `persist_accepted`(holdout 채택) | `threshold_resolver.py:352-356` (env > 전략 > **학습** > YAML/baseline) | **소비 배선 완료 · 생산 스케줄 미배선**(파일 부재 = no-op) |
| E | 리포트·ledger·advisory 군 | attribution·calibration·mistake_ledger·daily/weekly review·threshold_advisor·improvement_proposer·shadow 계열·engine_health 권고 | 없음(사람/문서) | **record-only** |
| F | action-proxy 학습·.env 자동수정 | run_evolution·derive_*_deltas·threshold_auto_apply | 없음 | **dead(미배선)** |

#### 1.4.1 채널 A — weapon_weights: 엔진 선택 가중 자동학습 (Loop A)

**학습 파이프라인** (`self_evolution.run_evolution_from_trades`, `self_evolution.py:771-862`):

```
trade_log → reconstruct(venue=resolve_learning_venue) → 시간창 필터 → fill guard   (self_evolution.py:800-804)
  → clean_stats_by_cell(by_regime=False)                                            (:805)
  → evidence digest(SHA-256, net-R 보유 포지션만) — 동일 데이터 재학습(compounding) 차단 watermark  (:725-751, :808-814)
  → _walk_forward_gate(positions, current_weights)   ← WFA 게이트 (아래)             (:824-826)
  → 통과 delta 만 apply_evolution_update: weight = clamp(prev+Δ, floor, ceil) 누적·atomic 영속
    + evidence_digest + learned_as_of_ts stamp                                       (:830-837, weapon_weights_store.py:151-181)
```

**delta 산식**(`derive_weapon_deltas_from_cells`, `self_evolution.py:501-602`) — 견고성 스택 전체:

1. 적격 셀 = 학습가능 엔진(`ADOPTED*` 및 exclude 목록 제외 — 합성 키는 적용단 lookup 과 매칭 안 되는 유령 가중이라 사전 제외, `:183-190`) ∧ **n_net_r ≥ 50**(`CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES=50`, `:108` — fat-tail R 에 30은 얇다는 권고로 상향).
2. 셀별 **LCB = avg_net_r − 1.645·std/√n**(`CRYPTO_AINC_EVOLVE_LCB_Z=1.645`≈95% 단측, `:118`). std 부재/표본 1개면 LCB=None=upweight 금지.
3. **absolute-EV floor + losing-regime rule**(`:563-597`): upweight(1.0 초과)는 **LCB>0 엔진만**. LCB>0 이 1개 이상이면 그들끼리 상대중심화(pos_ref=median(LCB+)), 비양성 엔진은 target≤1.0 + delta≤0(downweight-only). 전 엔진 비양성이면 **누구도 올리지 않고** worst 만 하향(적자국면 least-bad 상향 정책은 폐기 — net-loser 선택압 차단). 상대중심화 default ON(`CRYPTO_EVOLVE_RELATIVE`, `:170-180` — 적자국면 전엔진 무차별 하향→floor 고착→진입↓ 나선 방지).
4. **shrinkage**: signal → `(n·signal)/(n+20)`(`CRYPTO_AINC_EVOLVE_SHRINKAGE_K=20`, `:130`).
5. target = `1 + 0.5×shrunk`(`CRYPTO_AINC_EVOLVE_EXPECTANCY_GAIN=0.5`, `:162`), **clamp [0.3, 1.7]**(floor `:146`/ceil `:154` — 부진 엔진도 0으로 죽이지 않음·단일 엔진 과증폭 방지), 단일 갱신 **|Δ|≤0.05**(`CRYPTO_AINC_EVOLVE_WEIGHT_DELTA_CAP=0.05`, `:138`).

**WFA(purged walk-forward) 게이트**(`_walk_forward_gate`, `self_evolution.py:605-699`) — Codex 적발 S1(in-sample snooping: rolling cohort 실현 net-R 에 in-sample 적합 + self-confirming 선택)의 봉합:

- split: `t_cut` = close_ts 의 (1−0.30) 분위수(`CRYPTO_EVOLVE_WFA_OOS_FRAC=0.30`, `:211`), **event-interval purge** — train={close≤t_cut}, oos={open>t_cut+24h(embargo, `CRYPTO_EVOLVE_WFA_EMBARGO_HOURS=24`, `:234`) ∧ close>t_cut}. 동시포지션(max_open=2)의 `[open,close]` overlap 누수와 boundary-crossing·inverted-interval(손상) 을 양쪽 fold 에서 제외(`:630-658`).
- 검증 = **train-only commit + OOS 방향일치**: train fold delta 를 OOS fold 에 *동일 산식*(min_cell→`CRYPTO_EVOLVE_WFA_MIN_OOS=10`, `:223`) 재적용해 부호 일치하는 delta 만 통과. OOS 신호 없음(표본부족)=보수적 기각(`:677-685`). train 50 + OOS 10 → 엔진당 ~60거래 이상이어야 mutation 가능.
- **fail-closed**: OOS_FRAC=0·빈 fold·증거부족 → 무mutation(구식 snooping 경로 복귀가 아니라 학습 정지, `:643-661`). WFA on/off 토글 자체가 없다(구식 경로 재노출 금지). watermark digest 는 실제 mutation 시에만 저장(gate veto 가 같은 evidence 를 영구 skip 시키는 deadlock 방지, `:828-830`). `learned_as_of_ts` = max(train close_ts) stamp(감사·백테 패리티용, `weapon_weights_store.py:103-116`). PF(train vs OOS)는 관측 telemetry 만(veto 아님 — zero-loss inf 취약, `:692-694`).

**스케줄러**(생산 트리거): bot 데몬 스레드(`bot.py:699-725`, 60s tick)가 `self_evolution_scheduler.tick()` 호출 → 매일 KST 0시 이후 1회 `run_evolution_from_trades(dry_run=False)`(`self_evolution_scheduler.py:111-115`) + 주 1회(월 01시) Loop C 주간리뷰. 멱등 = 디스크 영속 날짜/주 라벨 + 부등식 게이트(`:73-83`). `CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED` **default ON**(`:34-39`, 2026-07-02 도리 — WFA 게이트가 mutation 을 방어). 모듈 자체 default 는 dry-run(`CRYPTO_AINC_EVOLVE_DRY_RUN=1`, `self_evolution.py:67`)이나 스케줄러가 명시 `dry_run=False` 로 호출한다. 전 사이클이 `evolution_history.jsonl` 에 append 된다(`:919-938`, `persisted` 필드로 실영속 여부 구분).

**적용**(소비): `bot_app/scan.py:762-765` 가 후보 시그널에 `apply_learned_weights_to_candidates()` 적용 → `weighted_aggregator.compute_boosted_score` 로 `score × clamp(weapon_w × tier_w, 0, 2.0)`(`CRYPTO_AINC_MAX_BOOST=2.0`, `weighted_aggregator.py:51-57,90-96`) → `max(candidates)` 선택(`scan.py:771`). tier 중립 컨텍스트(tier_multipliers={})로 순수 weapon_weight 만 반영(`weapon_weights_store.py:187-199`). 소비 게이트 `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED` **default ON**(`weapon_weights_store.py:43-52` — 파일 없으면 no-op 이라 ON 이 안전). backtest 는 동일 산식 코어 `boost_signals_with_weights`(env 게이트 없음)로 live 선택을 재현한다(`weapon_weights_store.py:210-220`, `simulator.py:1706-1709`).

**현재 실측 상태(정직한 기록)**: 스케줄러는 매일 실행되나 **WFA kept=0 + cell N<50 미달로 weapon_weights.json 이 미생성 = 적용 훅 no-op**(2026-07-02 실측, `bot_app/scan.py:755-761` 주석). 즉 채널 A 는 배선·가드 완비 상태로 표본 축적을 대기 중이며, 이는 실패가 아니라 fail-closed 설계의 의도된 거동이다. 재가동(유의미 mutation 개시)은 대표님 sign-off 계약(`flow_V2/_legacy_from_flow/10_learn/plan.md` §개편 슬라이스 3).

#### 1.4.2 채널 B — shrunk_p_win: EV 게이트 승률 prior (Stage-2)

`engine/decide/grade/win_prior.py`. 진입 EV = `p_win×RR − (1−p_win)×1R` 의 p_win 을 셋업 유형별로 차등 추정해 **매 진입 후보의 -EV 차단 판정에 주입**한다 — 학습층이 라이브 진입 결정에 넣는 가장 직접적인 값.

- **산식**: `p_win = prior + (raw − prior)·n/(n+k)`(`shrunk_p_win`, `win_prior.py:141-158`) — Bühlmann credibility `Z=n/(n+k)` 동형(내부 `effective_breadth.shrunk_ic` 와도 동형, SSOT 수렴). raw 부재/n≤0 → 이론 prior.
- **raw 공급 = engine_health**(`resolve_entry_p_win`, `win_prior.py:198-205`): `compute_engine_health(venue=resolve_learning_venue())` 의 win_rate/n 을 TTL 캐시(`CRYPTO_EV_PWIN_CACHE_TTL_SEC=300`, `:167`)로 로드 — **Kelly W 와 동일 소스·동일 venue**(이원화 방지, `:161-195`). 실패 시 setup prior 폴백(fail-soft).
- **셋업 분류**: 추세추종 = `regime_side_gate._TREND_FOLLOWING`(polarity SSOT, 손-재정의 금지) ∪ `_EV_TREND_EXTRA`(EV 전용 추가 — TrendInitiation·AlBrooks2ndEntry·MTFConfluenceSwing, `:80-99`). SSOT 조회 실패 = trend prior 폴백(fail-strict — 완화 방향 아님, `:102-114`).
- **소비 3점**(P2 배선 완료): enqueue(`engine/observe/analysis/zone_scenario.py:369`의 `is_negative_ev(_entry_rr, p_win)`, p_win 주입 `:367-368`) · fire(`engine/decide/thesis/thesis_builder.py:248`의 `is_negative_ev`) · seq quality(`engine/risk/risk/seq_quality.py:498`의 `is_negative_ev(rr, p_win)` — `:472,:476`은 docstring, 실호출은 `:498`. 레거시 `engine/decide/signal/seq_quality.py`는 이 모듈을 re-export 하는 wrapper라 실판정 코드가 아니다). enqueue 와 fire 가 동일 p_win 소스 — 이중 기준 없음.
- **⚠️ 임시 baseline(대표님 2026-07-05)**: 추세 스캘핑 알고리즘 미완성 상태의 낮은 paper raw(≈0.36)로 조기 차단하지 않기 위해 default 를 **PRIOR_TREND=0.505·k=5000**(scalp 도 5000)으로 상향(un-gate) — 문헌 정박값(PRIOR_TREND 0.40·k swing150/scalp70)은 docstring 에 보존, env(`CRYPTO_EV_PRIOR_TREND`·`CRYPTO_EV_SHRINK_K[_SCALP]`)로 즉시 복귀 가능(`win_prior.py:63-72,122-138`). 회귀형 prior 0.55 는 불변(`:75-77`). k 이론 정박용 진단기 `estimate_shrink_k_epv_vhm`(EPV/VHM 비가중 근사)은 구현되어 있으나 **미배선**(계산-only, `:208-233`).

#### 1.4.3 채널 C — Kelly R-history: 사이징 되먹임

- 이력 공급 = `get_pnl_r_history_by_signal(signal, limit=200, symbol, trade_style)`(module `trade_logger.py:688-707` + 동명 인스턴스 메서드 `:1496-1519` — 둘 다 `resolve_learning_venue` 경유, 2-lens T1 봉합으로 이원화 제거). 포지션 단위(partial+full 병합) **net-R**, hygiene ON(가드 3축 + 시간창 `CRYPTO_KELLY_RHISTORY_*`). `trade_style` 지정 시 (signal, style) 셀 분할 — 셀 표본 미달이면 engine-pool 폴백(starve 회피).
- 소비 = `decide/scenario/pipeline.py:73-75` → `kelly_sizing.compute_kelly_size`(`kelly_sizing.py:142`): half-Kelly(기본), `kelly_min_sample` 미달·음수 edge·zero-win 은 **중립 base(fallback_pct)** floor(`:221-224` — 0-fill 死나선 방지, 대표님 2026-07-08 확정). 관측성 API `get_pnl_r_history_status_by_signal`(`trade_logger.py:710-759`)이 정화 단계별 표본 감소를 가시화(silent fallback 방지).

#### 1.4.4 채널 D — engine_params override: 임계 학습값 (반쪽 배선)

- **소비(배선 완료)**: `threshold_resolver._override_from_env`(`threshold_resolver.py:321-357`)의 우선순위 = env `CRYPTO_TH__<KEY>` > 전략 gate_overrides(S4) > **학습 engine_params.json(R10-4)** > YAML cell > baseline. `engine_params_store.get_override`(`engine_params_store.py:99-106`)가 mtime 캐시로 실소비. `CRYPTO_ENGINE_PARAMS_ENABLED` default ON(`:41-46`).
- **생산(미배선)**: 생산자는 R10-3 param_optimizer 의 walk-forward holdout **채택(accept)** 결과를 `persist_accepted[_combo]`(`engine_params_store.py:117-135`)로 영속하는 설계이나, 이 생산 경로의 정기 실행 배선은 확인되지 않는다 — `engine_params_enabled` docstring 자체가 "파일 부재 시 no-op — 생산 배선은 P3"(`:43`)로 명시. 즉 **소비만 살아있는 반쪽 폐회로**(구 "죽은 store" 오진은 G6 에서 교정 — `flow_V2/SYSTEM_FLOW_MAP.md:69`).

#### 1.4.5 채널 E — record-only 군 (라이브 미소비, 사람/문서 대상)

| 자산 | 산출 | 거버넌스 |
|---|---|---|
| attribution 리포트(§1.3.4) | conviction 검증 + 패배 2분류 | Loop C/D 입력, 자동 반영 없음 |
| confidence_calibration(§1.3.5) | AUC·Spearman·reliability | offline 진단 전용 |
| mistake_ledger | 회고 교훈의 cross-day 반복 추적(pack.json 구조화 필드만) | **observe/advisory·record-only — 파라미터/리스크/주문/weapon_weights write 절대 없음**(`mistake_ledger.py:7-10`), `CRYPTO_MISTAKE_LEDGER_ENABLED` |
| daily_self_review / weekly_review(Loop C) | 소견 문서 + 사람 승인 체크리스트(스케줄러 주간 사이클이 생성 저장) | read-only·human gate |
| threshold_advisor | 로컬 LLM(qwen) 임계 조정 제안 — evidence 필드 강제 | **자동 적용 X** — 텔레그램 `/threshold_advice` 수동 조회(`threshold_advisor.py:10`) |
| improvement_proposer · small_alt_promotion | 제안·승격 후보 | observe-only |
| shadow 계열(shadow_runner·maker_shadow·mfe_path_observer·reversal_bypass_shadow) | 가상신호 forward 성과 | ledger-only(제출 0), rollup 집계만 — **학습 되먹임에는 미소비** |
| engine_health suppress 권고(§1.3.2) | suppress/watch/keep | 운영자 적용 게이트(자동 kill 금지) |
| epoch_metrics·growth_metrics·ci_stats·feature_ic | build_id epoch 귀속·성장지표·bootstrap CI·feature IC | 진단 |

#### 1.4.6 채널 F — dead 경로 (코드 존재·runtime 미호출)

- `run_evolution()`(action-proxy 학습)과 그 전용 `derive_weapon_deltas/derive_trigger_deltas/derive_persona_deltas` — **runtime 미호출**. live Loop A 는 `run_evolution_from_trades` 만(`self_evolution.py:878-882,405-407` 주석으로 명시). Stage-2 재평가 or 제거 대상.
- `threshold_auto_apply`(.env 자동 수정 + 화이트리스트 + rollback) — **소비자 0, runtime dead**(`threshold_auto_apply.py:3-4`).

### 1.5 안전장치 종합 + env 기본값 총표

**lookahead 3중 차단**: ①귀속 인과창(decision 은 체결 이전 ±2.0s grace 만 매칭, outcome 은 매칭 후 읽음 — §1.3.4) ②WFA event-interval purge + 24h embargo + train-only commit(§1.4.1) ③shadow MFE/MAE 는 refresh 시점 mark running 값만(§1.1.2). **survivorship 격리**: 가드 3축(§1.2.3) + closed-only + venue=paper(§1.2.4). **폭주 방지**: clamp[0.3,1.7]·Δcap 0.05·boost cap 2.0·LCB>0 upweight-only·watermark·fail-closed·중립 Kelly floor. **실거래 차단·kill_switch** 는 본 컴포넌트 무관 영역(학습층은 주문 경로에 손대지 않음 — 05_risk·08_infra 관할)이며, 학습층 자체의 red line 은 "학습 오류는 파라미터 오염을 거쳐 전 엔진으로 번진다 → lookahead=S0 불가침"(`flow_V2/_legacy_from_flow/10_learn/structure.md` §1).

| env | 기본 | 의미 |
|---|---|---|
| `CRYPTO_LEDGER_VENUE_FILTER_ENABLED` | 1 | venue 필터(0=전체, 롤백) |
| `CRYPTO_LEARNING_VENUE` | (미설정)=paper | 학습 venue — `active`=런타임 폴백 |
| `CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED` / `..._FAKEWIN_WINDOW_SEC` | 1 / 60 | 가드① |
| `CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED` | 1 | 가드② |
| `CRYPTO_FILL_DIVERGENCE_GUARD_ENABLED` / `..._THRESHOLD_BPS` / `..._RECALIB_MIN` | 1 / 50.0 / 100 | 가드③ |
| `CRYPTO_ENGINE_HEALTH_NETR_FLOOR` / `..._MIN_N` | −0.10 / 20 | suppress 권고 임계 |
| `CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES` / `..._LCB_Z` / `..._SHRINKAGE_K` / `..._WEIGHT_DELTA_CAP` / `..._WEIGHT_FLOOR` / `..._WEIGHT_CEIL` / `..._EXPECTANCY_GAIN` | 50 / 1.645 / 20 / 0.05 / 0.3 / 1.7 / 0.5 | weapon 학습기 |
| `CRYPTO_EVOLVE_RELATIVE` / `..._LOOKBACK_DAYS` / `..._MIN_TS` / `..._EXCLUDE_ENGINES` | ON / 0 / "" / "" | 상대중심화·시간창·제외 |
| `CRYPTO_EVOLVE_WFA_OOS_FRAC` / `..._MIN_OOS` / `..._EMBARGO_HOURS` | 0.30 / 10 / 24 | WFA 게이트(0=학습 정지, 토글 없음) |
| `CRYPTO_AINC_EVOLVE_DRY_RUN` | 1(스케줄러는 명시 False) | 모듈 기본 dry |
| `CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED` / `CRYPTO_SELF_EVO_DAILY_HOUR` / `..._WEEKLY_WEEKDAY` / `..._WEEKLY_HOUR` | 1 / 0 / 0(월) / 1 | Loop A/C 스케줄 |
| `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED` / `CRYPTO_AINC_MAX_BOOST` | 1 / 2.0 | 적용 훅 |
| `CRYPTO_EV_PRIOR_TREND` / `..._PRIOR_REVERT` / `..._SHRINK_K` / `..._SHRINK_K_SCALP` / `..._PWIN_CACHE_TTL_SEC` | 0.505(임시; 문헌 0.40) / 0.55 / 5000(임시; 문헌 150) / 5000(문헌 70) / 300 | EV prior |
| `CRYPTO_ENGINE_PARAMS_ENABLED` | 1 | 임계 학습값 소비(파일 부재=no-op) |
| `CRYPTO_DATA_ROLLUP_ENABLED` / `CRYPTO_ROLLUP_RETAIN_DAYS` / `CRYPTO_ROLLUP_HOUR` | 1 / 14 / 0 | 일일 rollup |
| `CRYPTO_KELLY_RHISTORY_*`(hygiene·lookback·min_ts·require_style) | hygiene ON 계열 | Kelly 코호트 창(`trade_logger.py:560-580`) |

미확인 사항의 정직한 명기: `CRYPTO_KELLY_RHISTORY_*` 개별 기본값과 R10-3 param_optimizer 의 스케줄 존재 여부는 본 장 집필 범위에서 개별 함수 본문까지 확인하지 않았다(전자는 `trade_logger.py:560-580` 함수명만, 후자는 `engine_params_store.py:43` 의 "생산 배선은 P3" 주석 근거) — "미확인"으로 남긴다.

////

## Part 2 — 진단과 정점 재설계

### 2-1 진단

#### D1. 폐회로가 "안전하게 정지"해 있다 — 학습 없는 학습층

가장 중요한 사실: 현재 4개 라이브 채널 중 **실질적으로 학습값이 결정을 바꾸는 채널이 0개다.**

- 채널 A(weapon_weights): WFA kept=0 + cell N<50 미달 → 파일 미생성 → no-op(§1.4.1 실측).
- 채널 B(shrunk_p_win): k=5000 임시 un-gate → n≪5000 에서 `Z=n/(n+k)≈0` → p_win≈prior 상수. EV 게이트가 사실상 Stage-1 중립으로 되돌아간 상태(의도된 임시 조치이나, "학습이 돌고 있다"는 인상과 실제가 다름).
- 채널 C(Kelly): paper 표본 극빈 → min_sample 미달 → 중립 fallback.
- 채널 D(engine_params): 생산자 미배선 → 파일 부재 → no-op.

이것은 전부 fail-closed 설계의 **올바른** 거동이고(무효 데이터로 배우느니 안 배운다), 각 정지에는 명시적 해제 조건(sign-off·문헌값 복귀·표본 축적)이 걸려 있다. 그러나 구조적으로 보면 "정교한 학습기 + 배울 데이터 없음"의 결합이며, 시스템의 병목이 학습 알고리즘이 아니라 **유효 표본의 생산 속도**임을 뜻한다. 재설계는 알고리즘 추가보다 표본당 정보량을 늘리는 방향(→ D2, 2-3 R2)이 우선이어야 한다.

#### D2. 체결된 거래만 배운다 — 선택 편향의 구조적 잔존

학습 코호트 = 실제 진입한 포지션뿐이다. 게이트에 막힌 후보·점수 경쟁에서 진 후보의 반사실적 성과는 shadow_trades 로 **수집은 되지만 어떤 학습기에도 입력되지 않는다**(rollup 집계·리포트 뿐 — §1.4.5). 결과:

- weapon_weights 는 "선택된 엔진의 실현 성과"로 "선택 정책 자체"를 갱신한다 — 상향된 엔진이 더 자주 거래되어 다음 코호트를 지배하는 self-confirming 구조. WFA 방향일치는 snooping(데이터 위생)을 막지만 **selection 일반화(counterfactual replay)는 명시적으로 범위 밖**이다(`self_evolution.py:620-622` 주석 스스로 인정).
- 하루 수천 건의 entry_decisions·shadow 표본이 있는데 학습은 하루 몇 건의 체결에서만 이뤄진다 — D1 의 표본 기근을 스스로 악화시키는 배치.

#### D3. by_strategy 성적표 — 집계는 닫혔고 소비가 열려 있다 (S5 반쪽 폐회로)

과제 정의 시점(G6)의 "by_strategy rollup 부재"는 2026-07-07 에 해소됐다 — `data_rollup.aggregate_trade_log_positions` 의 `by_strategy` 축(guarded cohort·untagged 격리·source_engine 복원, §1.3.3)이 실코드로 존재한다. 그러나 **이 성적표를 읽는 소비자가 없다**: 전략 risk budget(P3-④)·전략 lifecycle(S6) 배선 전까지 by_strategy 는 record-only 다. 채널 D 와 동형의 "반쪽 폐회로" 패턴 — 생산·소비 중 한쪽만 배선된 채널이 2개(D 는 소비만, S5 는 생산만)라는 것 자체가 이 시스템의 반복 실패 모드다. 상류 무결성 전제(TrendInitiation roster 등재)는 봉합 완료로 기록되어 있으나(`flow_V2/SYSTEM_FLOW_MAP.md` P3-②), 귀속 오염은 roster 변경 때마다 재발 가능한 계약이므로 성적표에 무결성 지표(untagged 비율·roster 커버리지)가 동봉되어야 한다.

#### D4. 소표본 학습의 함정 — 임계 자체는 건전하나 근거가 절충적

min_cell 50 + MIN_OOS 10 은 "fat-tail R 에 30은 얇다"는 정성 권고 기반이지 표본 크기 산정(power analysis) 기반이 아니다. net-R 분포의 실측 분산으로 역산하면: 엔진 간 유의미한 edge 차이가 0.1R 수준이고 std(net-R)≈1.5R 이라면 z=1.645 단측에서 n≈(1.645×1.5/0.1)²≈600 — 즉 **현재 임계로 통과하는 mutation 도 여전히 노이즈일 수 있고, LCB·shrinkage·Δcap 이 그 피해를 "작게" 만들 뿐 "없게" 만들지 않는다.** 이는 완화 스택의 원 감사 결론("편향의 크기·속도만 제한, 방향은 미해소", `flow_V2/_legacy_from_flow/10_learn/research.md`)과 정합한다. 또 k(shrinkage) 값 3종(weapon k=20, EV k=5000, 문헌 150/70)이 채널마다 다른 근거로 흩어져 있다 — 동일한 credibility 문제에 세 개의 임의 상수(→ 2-3 R1 의 EPV/VHM 통일).

#### D5. 과적합 방어의 현재 한계 — 단일 분할·부호 검증·다중검정 미보정

WFA 게이트는 잘 만든 **1회 purged split** 이다. 한계 셋:

1. **단일 경로**: t_cut 하나의 train/OOS 분할 — OOS 성과가 그 특정 구간의 우연에 결합. CPCV(조합적 다경로)가 표준 해법(2-2 §3).
2. **부호만 검증**: train Δ와 OOS Δ의 방향일치는 크기 무관 — OOS 에서 +0.001 이어도 통과. effect-size 하한이 없다.
3. **다중검정 미보정**: 매일 재학습이 반복되며 여러 엔진×여러 날의 시도 중 통과분만 누적된다 — 시도 횟수 N 에 대한 보정(DSR)이나 선택 자체의 과적합 확률(PBO) 측정이 없다. evidence-digest watermark 가 "같은 데이터 재시도"는 막지만 "новых 데이터 한 조각 추가 후 재시도"는 정당 시도로 세므로, 장기적으로는 selection bias 가 누적될 수 있다.

#### D6. 측정 대비 소비의 불균형 — record-only·dead 자산 과다

record-only 자산 10여 종(§1.4.5) + dead 경로 2종(§1.4.6) + gross avg_r 잔존 API(`get_stats_by_engine` — net-R SSOT 옆의 함정 API, 주석 lock 만으로 방어) + threshold_auto_apply(화이트리스트까지 갖춘 미배선 코드). 측정의 폭은 넓은데 소비의 폭이 좁다. 이것은 관측 우선(observe→enforce) 도리의 산물이라 방향 자체는 옳지만, **소비 계획이 없는 측정은 위생 부채**다 — 특히 dead 경로는 "존재하지만 안 도는 코드"라 미래 독자가 라이브로 오인할 위험이 문서 주석에만 의존한다.

#### D7. 잔여 편향의 정직한 잔고

paper 회계의 touch-fill 상방·funding 무청구(0.05~0.5R 낙관, `win_prior.py:25-29` lock)·fill-divergence 임계 50bps 의 미보정(32표본 bootstrap) — 전부 문서화된 채로 남아 있으며 shrinkage prior 주도가 유일한 방어다. 실계좌 전환 전 보정이 계약으로 걸려 있으나, 보정 방법(비용 모델 차감인지 cohort 하향인지)은 미정.

**자기 비판(이 진단 자체의 한계)**: 위 진단은 코드 정독 기반이며 라이브 로그 실측(예: 최근 evolution_history 의 wfa rationale 분포, engine_health 실제 n 분포)을 수반하지 않았다. D1 의 "실질 no-op" 판정은 2026-07-02 실측 주석과 fail-closed 구조에서 추론한 것으로, 이후 표본 축적으로 상태가 달라졌을 수 있다 — 재설계 착수 전 `evolution_history.jsonl`·`data/weapon_weights.json` 존재 여부의 실측 probe 가 선행되어야 한다(§7-8④).

### 2-2 자료조사

flow/10_learn/research.md 의 기존 조사(흡수)와 신규 웹 조사(2026-07-10, 보강)를 병기한다.

#### (흡수) 기존 research 스택의 합의

- **3대 백테 거짓**(Tessera): survivorship·look-ahead·overfitting — 셋 다 수익 과대, 하나만 있어도 라이브 대비 2배 부풀림. 수정 = 전 데이터 as-of timestamp.
- **purged WFA**(López de Prado): rolling train→forward + purge gap + fail 게이트. path-dependent 전략은 naïve split 이 낙관편향.
- **텍스트 lookahead**(Agentic Trading, 2605.19337): news timestamp=발행시각≠가용시각 → ingestion-lag/embargo 강제. search-based overfitting → plan freeze before OOS.
- **PPO alpha weighting**(2509.01393): 가중 학습 시 weight bounded + "signals formed strictly prior to return realization".
- **미검증 백테 붕괴 실증**(Profit Mirage 류): LLM 트레이딩 실증 19편 중 time-consistent split 2편·독립재현 0편, cutoff 이후 Sharpe 51~62% 붕괴 — in-sample 수치를 load-bearing 하게 쓰지 않는 현 규율의 외부 근거.

#### (신규 ①) 온라인 학습·bandit 기반 전략 가중

- **구조**: 전략/엔진 = bandit arm, 라이브 성과로 배분을 온라인 갱신. **Thompson sampling** = arm 별 보상 posterior 에서 표집해 argmax(확률매칭); **LinUCB** = `argmax xᵀθ̂ + α√(xᵀA⁻¹x)`, regret Õ(√(dT)) (Li, Chu, Langford & Schapire 2010, WWW; arXiv:1003.0146); **EXP3** = 지수가중, 적대적(비정상) 보상 가정에서 regret O(√(2TK lnK)) (Auer, Cesa-Bianchi, Freund & Schapire 2002, SIAM J. Comput.) — 비정상 시장에는 i.i.d. 가정의 stochastic bandit 보다 EXP3/할인형이 적합.
- **금융 적용**: Huo & Fu(2019, arXiv:1911.05309) — 자산/전략을 arm, 보상≈Sharpe 로 Thompson sampling 배분(risk-aware 변형 포함).
- **함정**: regret 보증은 정상성(또는 유계 적대성) 가정 — 레짐 의존 전략에 붕괴 직전 과배분 가능. **할인(discounting)/sliding window 없는 posterior 는 쇠퇴 arm 을 늦게 버린다.** 현 시스템의 weapon_weight(LCB 점추정+clamp)와 비교하면: bandit 은 탐색을 *명시적으로* 배분한다는 점이 다르고(현 구조는 탐색이 floor 0.3 의 부산물), 이것이 D2(선택 편향)의 원리적 해법이다.

#### (신규 ②) Deflated Sharpe Ratio · PBO — 다중검정 보정

- **DSR**(Bailey & López de Prado 2014, *Journal of Portfolio Management*): 관측 SR 을 0 이 아니라 "N 회 시도 후 우연히 얻을 수 있는 **기대 최대 SR₀**" 와 비교하는 Probabilistic SR. SR₀ 는 시도 수 N 과 시도 SR 분산의 함수로 증가(대표 항: `SR₀ ∝ √V[{SR̂ₙ}]·Z⁻¹(1−1/N)` — 정확한 2항식 계수는 원 논문 Eq. 재확인 필요, 본 조사의 fetch 는 단순화형까지만 원문 확인). 비정규(왜도·첨도) 보정 포함. **관례: DSR > 0.95 만 채택.**
- **PBO/CSCV**(Bailey, Borwein, López de Prado & Zhu 2017, *Journal of Computational Finance*): 성과 행렬을 S 개 블록으로 나눠 C(S,S/2) 개의 대칭 train/test 조합마다 "IS 최적 구성의 OOS 순위"를 기록 — **PBO = IS 1등이 OOS 중앙값 미만으로 떨어질 확률. PBO > 0.5 = 과적합 신호.** 모델-free·비모수.
- **함정**: N(시도 수)은 실무에서 거의 항상 과소집계된다(파라미터 미세조정 하나하나가 시도) → DSR 은 N 을 정직하게 세지 않으면 낙관. CSCV 는 블록 IID 근사 가정 — overlapping label 에는 purged 블록을 먹여야 한다(③과 결합).

#### (신규 ③) CPCV — 조합적 purged 교차검증과 embargo 산정

- **원리**(López de Prado 2018, *Advances in Financial Machine Learning*, Ch.7·12): 금융 라벨은 미래 구간 [t, t+h] 에서 결정(triple-barrier)되므로 naïve k-fold 는 라벨 구간 겹침으로 train/test 누수 → **purging**(테스트 구간과 라벨 구간이 겹치는 train 관측 제거) + **embargo**(테스트 블록 직후 train 버퍼 제거 — 피처 직렬상관 누수 차단). **CPCV** = T 를 N 그룹으로 나눠 C(N,k) 조합 전부를 테스트 — 백테 경로 `k·C(N,k)/N` 개를 얻어 OOS Sharpe 의 **분포**를 만든다(단일 경로의 운 제거).
- **embargo 크기**: 경험칙 ≈ 0.01·T(관측치의 1%), 라벨 horizon·피처 lookback 에 비례 상향. 현 시스템의 24h 고정 embargo 는 swing 보유기간(수일)에 대해 과소일 수 있다 — 라벨 span(보유기간 분포 상위 분위수) 기준 산정이 정본.
- **함정**: 누수는 잡아도 비정상성은 못 잡는다(CPCV 통과 후 레짐 전환 실패 가능). 계산량 C(N,k)배.

#### (신규 ④) Credibility·shrinkage — k 의 이론 정박

- **Bühlmann**(1967, *ASTIN Bulletin*): `Z = n/(n+k)`, **`k = EPV/VHM`** — EPV(집단 내 과정분산 기대값)/VHM(집단 간 가설평균 분산). 전략들이 서로 비슷(VHM↓)하고 개별 노이즈가 크면(EPV↑) k↑=강한 수축; 전략 간 실제 차이가 크면 k↓=실측 신뢰.
- **Beta-Binomial 등가형**: prior Beta(a,b) → posterior mean `(a+w)/(a+b+n)` = 정확히 `Z=n/(n+k)`, `k=a+b`(prior 의사표본수).
- **왜 raw 를 이기나**: 소표본 승률은 분산이 지배(7/10 은 70% edge 가 아님) — 수축은 작은 편향의 대가로 분산을 크게 줄여 OOS MSE 에서 우월(Stein's paradox: 3개 이상 평균의 동시 추정에서 pooling 이 총 MSE 항상 우월).
- **함정**: prior 자체가 틀리면 전 소표본 추정을 같은 방향으로 오염. **k=EPV/VHM 추정에는 전략 패널이 필요**(단일 전략은 VHM 추정 불가 → 가정 k 강제). — 현 시스템은 이 추정기(`estimate_shrink_k_epv_vhm`)를 이미 구현해 두고 미배선 상태(§1.4.2)라, 외부 이론과 내부 primitive 가 이미 수렴해 있다.

### 2-3 정점 재설계 — 학습 폐회로의 이상형

#### R0. 설계 원칙: "무엇을 측정하고, 무엇만 자동 반영하며, 무엇은 사람 승인인가"의 권한 계층

현 시스템의 auto-apply 경계(Loop A 완전자동/Loop B backtest+WFA/Loop C human — `flow_V2/_legacy_from_flow/10_learn/structure.md` §3)를 계승하되, "채널별 관례"가 아니라 **반영 대상의 성질**로 계층을 정의한다:

| 계층 | 대상 | 반영 권한 | 필수 가드 (전부 충족 시에만) |
|---|---|---|---|
| **T0 측정** | 모든 것 (net-R·귀속·calibration·shadow·rollup) | 자동 (기록만) | 인과창·venue·가드 3축 — 측정 자체의 무결성만 |
| **T1 유계 선택 가중** | weapon_weights·bandit posterior 등 "**무엇을 고를까**"의 연속 가중. 방향 hard-veto 불가·clamp 존재·개별 주문에 유계 영향 | **완전 자동** | 최소표본(power 기반) + CPCV 방향·크기 일치 + clamp/Δcap + watermark + `learned_as_of_ts` + fail-closed |
| **T2 파라미터 override** | 임계·SL/TP geometry·k·prior 등 "**어떻게 계산할까**"의 스칼라. 주문 형태 자체를 바꿈 | **자동 제안 → 사람 승인 → 자동 적용**(승인 후 파일 영속은 자동) | T1 가드 전부 + PBO<0.5 + DSR>0.95(시도 수 N 정직 집계) + 롤백 원클릭 |
| **T3 구조 변경** | 전략 채택/폐기·엔진 roster·학습 알고리즘 자체·venue 정책 | **사람 전용** (시스템은 evidence pack 만 생성) | 없음(사람이 게이트) |

원칙: **자동화 수준은 "영향의 유계성"이 결정한다.** T1 이 완전 자동일 수 있는 이유는 clamp[0.3,1.7]×boost cap 2.0 이 최악의 학습 오류조차 "약간 나쁜 선택"으로 유계하기 때문이고, T2 가 사람을 끼우는 이유는 임계 하나가 진입 분포 전체를 바꿔 유계가 불가능하기 때문이다. 불변식(실거래 차단·kill_switch 우회 금지·lookahead 금지·클램프/최소표본 필수)은 전 계층 위에 있다.

#### R1. 추정기 통일 — 단일 shrinkage SSOT (Bühlmann, k 자동 정박)

현 3종 k(20/5000/문헌150) 산재를 하나의 credibility 모듈로 통일한다:

```
def credibility_estimate(raw, n, prior, k):        # 전 채널 공용 (이미 shrunk_p_win 과 동형)
    return prior + (raw - prior) * n / (n + k)

def estimate_k(cells):                              # 주기 재추정 (일일 rollup 시)
    # cells = [(추정치_i, n_i)] 전략/엔진 패널 — 기존 estimate_shrink_k_epv_vhm 재사용·배선
    EPV = mean over cells of within-variance
    VHM = between-variance - mean(within/n)
    return None if VHM <= eps else EPV / VHM        # None → 문헌 정박값 폴백 (fail-closed)
```

- **p_win 용 k**: engine_health 패널(엔진별 win_rate, n)에서 EPV/VHM 추정 → 추정 불가(동질 셀)면 문헌 정박값(trend 150/scalp 70) 폴백. 임시 5000 은 "추세 알고리즘 완성 + 실측" 시점에 이 자동 추정으로 대체 — 사람이 상수를 다시 고르는 단계 자체를 제거한다.
- **net-R expectancy 용 k**: 동일 패널의 avg_net_r 셀로 별도 추정(승률과 expectancy 는 분산 구조가 다름).
- prior 는 셋업 base-rate(문헌: 추세 low-WR 30–45%/회귀 high-WR 55–70%)를 유지하되, **prior 자체의 갱신은 T2**(사람 승인) — 2-2 ④의 "잘못된 prior 는 전 소표본을 같은 방향으로 오염" 때문.

근거: 2-2 ④(Bühlmann k=EPV/VHM·Stein). 파라미터 근거가 "문헌 상수"에서 "패널 실측 + 문헌 폴백"으로 승격된다.

#### R2. 코호트 확장 — counterfactual(shadow) 통합으로 표본 기근 해소

D1·D2 의 근본 해법. 학습 입력을 2계층으로 재정의한다:

- **실현 코호트**(현행): CleanPosition net-R — 유일한 진실이지만 느리다.
- **반사실 코호트**(신설): 게이트 차단·점수 경쟁 탈락 후보의 shadow would_net_pnl(비용 차감) — 이미 수집 중(§1.1.2)이며 lookahead-clean(refresh 시점 mark 만).

용도 분리가 핵심이다: 반사실 코호트는 **절대 성과(사이징·EV)에는 쓰지 않고**(체결 불확실성·큐잉 미반영 — 낙관 편향), **상대 선택(T1 weapon 가중)의 보조 증거로만** 쓴다. 구체적으로: 엔진 i 의 posterior 갱신에 실현 net-R 은 가중 1.0, shadow net 은 가중 `λ`(초기 상한 0.3)로 혼입. **한계 명시**: shadow would_net_pnl 은 ①**체결 불확실성**(가상 신호가 실제로 그 가격에 체결됐을지 미확인) ②**큐잉/부분체결 미반영**(maker 대기·큐 우선순위·슬리피지 무모델) 때문에 절대 성과로는 낙관 편향이다 — 그래서 사이징·EV(절대) 금지, 상대 선택의 보조 증거로만. **λ 는 T2 파라미터(사람 승인 — 도리 B 오프라인 검증)**: 초기 λ 의 문헌 근거가 없음을 인정하고, **과거 데이터에서** paper 실현 vs shadow 동일신호 쌍의 실측 괴리로 λ 를 오프라인 산정·CPCV 검증한 뒤 사람 승인(T2)으로 라이브 혼입한다 — 검증·승인 전까지 shadow 는 학습 입력에서 제외하고, 승인 시 shadow 를 입력에 **전면 혼입 교체**한다(라이브 dry-run/record-only 병행 관측 단계 없음). 이로써 "선택된 엔진만 배운다"의 self-confirming 고리가 끊기고 표본이 결정 수 단위(일 수천)로 확장된다.

#### R3. T1 선택 가중의 정점 — 할인 Thompson sampling (bounded), LCB+WFA 를 승격 전 baseline 으로

```
# 엔진별 net-R posterior (정규 근사, 할인형)
state[i] = {mu, tau(정밀도), n_eff}                 # n_eff = Σ γ^age, γ=0.99/일 (할인 — 비정상성 대응)
update(i, r, w):                                    # r = net-R (실현 w=1.0 / shadow w=λ)
    state[i] ← 할인 후 conjugate 갱신 (w 가중)

daily_allocation():
    for i in engines: θ_i ~ posterior_i             # Thompson 표집
    weight_i = clamp(1 + gain·shrunk(θ_i − median(θ)), 0.3, 1.7)   # 기존 clamp·상대중심화 유지
    commit 는 CPCV 게이트 통과 시에만 (R4)
```

- 왜 Thompson 인가: 탐색이 posterior 불확실성에 **비례**해 자동 배분된다 — 표본 적은 엔진이 floor 에 눌려 영원히 표본을 못 얻는 현 구조(탐색=floor 의 부산물)의 원리적 해소. 할인 γ 는 EXP3 계열의 비정상성 교훈(2-2 ①)의 보수적 이식이다.
- 왜 baseline 을 버리지 않나: bandit 의 이득은 표본이 있어야 실증된다. **승격 조건 명시(도리 B — 오프라인 실증 후 전면 교체)** — paper 실현 코호트(엔진당 n≥100)로 할인 Thompson posterior vs LCB+WFA 를 **CPCV 백테로 오프라인 비교**해 누적 net-R 우위를 실증하기 전까지는 현 LCB+WFA 가 유일 commit 경로다. 실증 통과 시 commit 경로를 **전면 교체**한다(LCB 경로 삭제·이행 플래그 없음 — 라이브 병행 운전 유예 없음).

#### R4. 검증 게이트의 정점 — WFA 단일분할 → CPCV + 크기 + 다중검정 3중

T1 commit 게이트를 다음으로 승격:

1. **CPCV**: N=6 그룹, k=2 테스트 → 15개 분할·5개 경로(2-2 ③ 공식). 각 분할에 event-interval purge + embargo. **embargo = max(24h, 보유기간 분포 p95)** — 고정 24h 를 라벨 span 기반으로 정박(스윙 수일 보유가 24h 를 넘는 갭 봉합).
2. **방향 + 크기**: 전 경로의 OOS Δ 부호 일치 ∧ `median(OOS Δ) ≥ 0.3 × train Δ`(효과 크기 하한 — 부호만 맞는 +ε 통과 차단; 계수 0.3 은 초기 보수값으로 T2 재보정 대상임을 명시).
3. **다중검정 장부**: 모든 게이트 시도(통과·기각 포함)를 `trials ledger` 에 영속. ⚠️ **PBO/CSCV 는 일일 mutation 의 인라인 veto 가 아니다** — PBO/CSCV 는 성과 행렬 전체를 블록 조합으로 재배열해 "전략 *선택 절차*의 과적합 확률"을 재는 **오프라인·다표본 진단**이라, 하루치 소표본 weapon mutation 에 직결하면 소표본 노이즈로 정상 학습을 false-stop 시킨다. 따라서 PBO 는 **주기적(주간) 오프라인 감사 게이트**로 배치한다: 주간 배치가 trials ledger 성과 행렬로 PBO(CSCV)·시도 수 N 반영 DSR 을 산출해 **PBO>0.5 or DSR<0.95 면 해당 채널을 T3(사람) 에스컬레이션 + 다음 감사까지 mutation 보수화 플래그**(자동 영구 정지 아님). 일일 fail-closed veto 는 CPCV 방향·크기(R4-1·2)가 담당하고, PBO/DSR 은 그 위의 주간 감사층이다. — D5 의 3개 한계를 각각 1:1 봉합하되, 봉합 주기를 한계 성질(일일 vs 주간)에 맞춘다.

#### R5. 반쪽 폐회로 2개의 완결

두 반쪽 폐회로는 **관측 유예 없이 "배선 or 종결"을 즉시 확정**한다(도리 B — 검증은 과거 데이터 오프라인, 이후 전면 교체):

- **S5 → 전략 risk budget**(생산→소비 배선): 일일 rollup 의 by_strategy `mean_net_r`·`n_net_r` 을 R1 shrinkage 로 수축한 전략 스코어 → **전략별 Kelly fraction 배수 `clamp(budget_mult, 0.5, 1.5)`**. 매핑을 과거 by_strategy 성적표로 오프라인 검증 → T2(사람 승인) → 사이저 소비에 **배선 교체**(사이징은 유계 선택이 아니라 파라미터라 T2). 성적표에 무결성 지표(untagged 비율 >20% 시 제안 정지, roster 커버리지) 동봉(D3). record-only 제안 limbo 로 방치하지 않는다.
- **engine_params**(생산 배선 or 종결 — 즉시 결정): param_optimizer holdout 채택 경로를 주간 스케줄(Loop B)로 배선하고 R4 게이트(CPCV+PBO)를 공유하거나, 배선하지 않을 거면 **소비 store 코드까지 삭제**(dead 방치 금지, R6 와 일관). "코드가 있는데 안 도는" 상태의 방치가 D6 부채의 원형이므로 둘 중 하나를 지금 명시 결정한다 — **제안: 배선**(R10-4 소비가 이미 검증돼 있어 한계효용이 크다).

#### R6. 위생의 정점 — 빼기

- dead 경로 제거: `run_evolution`(action-proxy)·`derive_weapon/trigger/persona_deltas`·`threshold_auto_apply` — Stage-2 재평가 유예 없이 삭제(git 이 보존한다). T2 자동 적용이 필요해지는 시점에 R0 계층 규약 위에서 재작성하는 것이 낫다.
- `get_stats_by_engine`(gross avg_r)는 표시 전용임을 함수명으로 강제(`get_display_stats_by_engine` rename)하거나 net-R 필드를 병기 — 주석 lock 은 방어가 아니다.
- record-only 자산은 "소비자(사람 포함)와 주기"를 각 파일 docstring 에 명시 — 소비자를 못 쓰는 자산은 제거 후보.

#### R7. 재설계 후 전체 그림

```
[T0 측정]  실현 코호트(net-R SSOT, 현행 유지) + 반사실 코호트(shadow, λ-가중)  + trials ledger
                │                                        │
[T1 자동]  할인 Thompson posterior (승격 전: LCB+shrinkage) ── CPCV·크기·PBO 3중 게이트 ──→ weapon_weights (clamp 불변)
                │
[T2 승인]  통일 credibility(k=EPV/VHM 자동) → p_win prior·k 갱신 제안 / 전략 risk budget 제안 / engine_params(Loop B)
                │                                                    → 사람 승인 → atomic 영속 → resolver/사이저 소비
[T3 사람]  전략 채택·roster·알고리즘 변경 — evidence pack(attribution·calibration·PBO/DSR 보고) 기반
```

불변식 재확인: 실거래 절대 차단·kill_switch 우회 금지 — 학습층은 재설계 후에도 주문 경로에 손대지 않는다(선택 가중·파라미터 제안까지만). lookahead 금지 — 인과창·purge·embargo·shadow running-mark 전부 유지·강화. 학습→라이브 반영 = 클램프·최소표본·fail-closed 게이트 필수 — T1/T2 정의 자체에 내장.

### 2-4 이행 경로 (기존→정점 · 도리 B: 교체 전 오프라인 검증 → 전면 교체)

> 권한 계층 T0~T3(R0)은 유지한다 — 자동화 범위 설계이지 관측-병행 이행이 아니다. 단 각 항목의 **도입 자체는 전면 교체**로 배선한다: 검증(과거 데이터 CPCV·백테·replay·pytest·REFUTE)은 **교체 전 오프라인** 완료하고, 통과하면 기존 파일 수정 or 삭제-후-신규로 교체하며, 교체 후 dry-run/record-only/병행-shadow 관측 단계·이행 플래그·구 로직은 남기지 않는다. T2 항목의 사람 승인은 도리 B 위반이 아니다(승인은 관측-병행이 아니라 권한 게이트).

| 단계 | 내용 | 거동 영향 | 선결 |
|---|---|---|---|
| M0 | **실측 probe**: evolution_history rationale 분포·weapon_weights.json 존재·engine_health n 분포 확인(D1 판정 확정) | 없음(읽기) | — |
| M1 | **위생(R6)**: dead 3종 제거·gross API rename·record-only 소비자 명시 | 없음(dead/표시) | M0 |
| M2 | **k 자동 정박(R1)**: 과거 패널로 estimate_shrink_k_epv_vhm vs 현행 상수 오프라인 검증 → T2 승인 → 상수 리터럴을 자동 추정으로 **전면 교체**(현행 k 상수 제거) | 교체(T2) | M0 |
| M3 | **trials ledger + PBO/DSR 감사 게이트(R4-3)**: 게이트 시도 전수 영속 + 주간 오프라인 PBO/DSR 산출 → PBO>0.5·DSR<0.95 시 T3 에스컬레이션(실효 게이트 — 관측-only 아님) | 오프라인 감사 | — |
| M4 | **CPCV 게이트 승격(R4-1·2)**: _walk_forward_gate 를 다분할·크기 하한으로 **전면 교체**(단일분할 삭제) — 통과 조건이 엄격해지는 방향만(완화 없음, fail-closed 유지) | 있음(더 보수) — 교체 전 오프라인 백테+2-lens REFUTE | M3 |
| M5 | **counterfactual 코호트(R2)**: 과거 paper 실현 vs shadow 페어로 λ 오프라인 산정·CPCV 검증 → T2 승인 → shadow 를 학습 입력에 **혼입 교체**(dry-run/병행 플래그 없음) | 교체(T2) | M0·λ 오프라인 검증 |
| M6 | **S5 배선 or 종결(R5)**: 과거 by_strategy 성적표로 risk budget 매핑 오프라인 검증 → T2 승인 → Kelly 배수 소비 **배선 교체**(무결성 게이트 포함); 미배선 결정 시 축 명시 종결 | 교체(T2) | 표본 축적 |
| M7 | **engine_params Loop B 배선(R5)**: param_optimizer 주간 스케줄 배선 + R4 게이트 공유 — 소비 store 는 이미 검증됨, 생산만 교체 배선 | 있음 — sign-off | M4 |
| M8 | **Thompson 승격(R3)**: 과거 코호트 CPCV 백테로 LCB+WFA 대비 우위 오프라인 실증 → commit 경로 **전면 교체**(LCB 경로 삭제) | 교체 — sign-off | M4·M5·n≥100 |

순서 원리(도리 B): 각 항목이 **교체 전 오프라인 검증 → 전면 교체**를 독립적으로 밟는다. M0~M3 은 후속 교체의 검증 인프라(probe·위생·k 검증·주간 감사 게이트)를 세우고, M4~M8 은 게이트·코호트·commit 경로의 실제 교체 슬라이스다 — 어느 단계도 라이브 관측-병행(record-only/shadow/dry-run)으로 배선을 유예하지 않는다. 롤백은 git/파일 단위(이행용 env 플래그를 남기지 않는다). WFA sign-off 대기·EV 문헌값 복귀 등 기존 lock 은 해당 단계의 **오프라인 검증**에 흡수된다. 의존 순서는 유지한다.

---

## 정오표 (Wave 4 실측, 2026-07-12)

> 본문(Part 1·Part 2)은 집필 스냅샷 그대로 **무수정**(고정 스냅샷 원칙, E8-b 패턴). 아래는 trade/ 이주 캠페인 Wave 4(L-B~L-H)의 구현·실측이 갱신한 사실만 append 기록한다. 판정 SSOT = `flow_V2/07_learn/{research,plan}.md`(판정 요약 전재, 재해석 없음) + 각 커밋 메시지.

| # | 구 서술(백서 위치) | 실측 판정 | 근거 |
|---|---|---|---|
| 1 | §1.4.3 채널 C "Kelly R-history: 사이징 되먹임" — `get_pnl_r_history_by_signal`(`trade_logger.py:688-707`/`:1496-1519`)로 이력 net-R 리스트를 공급해 `kelly_sizing.compute_kelly_size`(b=avg_win/avg_loss)가 소비 | **무효(경로 자체 삭제).** E6(커밋 `14c3215`)가 payoff-Kelly `compute_kelly_size`(b=이력 avg_win/avg_loss)를 삭제하고 **계획 RR 기반 단일 Kelly `kelly_fraction_from_rr(rr, p_win)`**(b=계획 RR, p=shrunk win_prior)로 전면 교체 → 이력 R-history 를 사이징에 먹이지 않는다. 후속 L-C(커밋 `64bf09a`)가 소비자 잃은 `get_pnl_r_history_by_signal` **orphan 스택을 via-negativa 삭제**(module+instance 양쪽) — 함수·`compute_kelly_size` 모두 코드에 부재. §1.4.3 은 이 시점부터 역사 기록(사이징=RR×p̂ 단일 사상). `CRYPTO_KELLY_RHISTORY_*` env 도 무참조. | `trade/entry/kelly_sizing.py:1-17`("구 payoff-Kelly 삭제 → 계획 RR 기반") · 커밋 `14c3215`(E6) · `64bf09a`(L-C orphan 삭제) |
| 2 | §1.4.2 채널 B "`engine/decide/grade/win_prior.py`" (+ §1.4.3·§7 등 win_prior 경로 인용 전부) | **경로 이주(byte/AST-identical).** win_prior 는 E1(커밋 `a85ec6e`, Wave 3)로 `trade/entry/win_prior.py` 로 수렴(진입 위성 10모듈 이주). 현행 위치 = `trade/entry/win_prior.py`, 산식·raw 공급(engine_health)·TTL 캐시·임시 baseline(§1.4.2 서술)은 불변. `engine/decide/grade/win_prior.py` 는 부재. | `ls trade/entry/win_prior.py`(존재)·`engine/decide/grade/win_prior.py`(부재) · 커밋 `a85ec6e`(E1) |
| 3 | Part 2 R3 "`n_eff = Σ γ^age, γ=0.99/일`"(할인 Thompson, line 435·445) | **γ=0.99 = 문헌 정박 없음 확정 + L 실측 전 배선 금지.** flow_V2 조사 §C-2: 할인 TS 최적 γ 는 상수가 아니라 변화율 함수 = **1−√(B_T/T)**(Qi&Wang 2023 arXiv:2305.10718 Cor.1 원문 확인), 할인창 ∝ √(정상구간 길이)(Garivier&Moulines 2011). γ=0.99/일 = 유효창 100(half-life 69)·정상구간 ~4,800기간 가정과 등가 = 과도히 긴 기억 개연. 권고 = **정상구간 L 실측 → γ≈1−1/√L**(L=100거래 → γ≈0.90), 단위(일/거래) 명시 필수. 승률 전용 half-life 문헌 = 부재 → R3 Thompson 은 M8(n≥100 실증) 전까지 미배선(백서 본문도 "보수적 이식"으로 자인). | flow_V2/07_learn/research.md §C-2("⭐γ=0.99 반증") |
| 4 | §1.3.2·§1.4.2 "engine_health 의 `win_rate`/`n` 이 shrunk_p_win raw 실측 공급원 — 엔진별 자동 반영"(구 G20 '자동 분리' 전제) | **정정(keying 붕괴 → L-D 봉합).** L-D(커밋 `d56676e`) 실측: producer `engine_health` 가 **signal 단독 keying** 이라 시나리오 단일경로(S8) 발화 실측 41건이 `"ZoneScenario"` 버킷에 갇혀 발원 엔진 p̂ 에 영구 미반영 + 억제층 엔진 특정 불가 = 구 "자동 분리(엔진별 raw 자동 반영)" 주석은 **거짓**이었다. 봉합 = 소비자·data_rollup 동형으로 **`source_engine or signal` 키잉 통일**(stamped→원엔진/orphan→signal 폴백/direct 3분기) → 9개 차트패턴 엔진 실측 신규 획득. 안전 이관 검증 = k=5000 현행 Δp̂≤0.0005·EV flip 0. orphan 95건(source 미보존 레거시)=signal 폴백 잔존(무해). | 커밋 `d56676e`(L-D) · flow_V2/07_learn/research.md §B① · `trade/learn/engine_health.py` |
| 5 | §5 진단3·Part 2 R4 "다중검정 미보정(DSR/PBO 측정 없음)" — DSR/PBO 를 설계 목표로만 서술 | **1차 리포트 신설(관측 전용·자동 OFF 미배선).** L-G(커밋 `c761ec3`) = `scripts/ops/suppression_report.py` 실장: **DSR 근사**(E[maxSR|H0], 유효 N=ρ̂ corr map 할인) **1차 + 단측 t BH/FDR 상보**(scipy 미의존 자체 t-CDF, 6자리 대조) + 3분류(suppress/watch/keep)+insufficient(n<30) + `trials_ledger`(HLZ 배수 2.0 명시). **`--apply` 경로 없음(docstring lock)** — 자동 OFF 배선은 페이퍼 성적 축적 후 별도 판정(research §C-3 소표본 경고 동봉). CLI 실측: 유효 N 126→8(ρ̂ prior 0.8 지배 caveat), suppress 후보 = ZoneScenario orphan(n=95) 1개. PBO/CSCV 는 M3 주간 감사층(미배선) 유지. | 커밋 `c761ec3`(L-G) · `scripts/ops/suppression_report.py`(--apply 부재) |
