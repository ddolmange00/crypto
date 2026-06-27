# weapon_weight WFA/OOS 게이트 — 설계문서 (S1 수정)

> 슬라이스: learn/ai_native S1(Codex thread 019eec88). 대표님 결정 = **하이브리드(즉시 비활성 → WFA 게이트 → sign-off 후 재가동)**.
> 영역: learning_loop = §6(Codex+Quant 강제) + order-path 인접(weight→후보선택). design-first-data-last.
> 상태: **① interim 비활성 완료**(.env `CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED=0`) · ② 설계(본 문서) · ③ Codex /codex-quant(설계 비평) · ④ 구현 · ⑤ pytest · ⑥ Codex /codex-quant(구현) · ⑦ 대표님 sign-off → 재가동.

---

> ⚠️ **§3·§4 는 v1(Codex 검수 전). 권위 알고리즘 = §8(v2, Codex thread 019eed8e 반영).** 구현은 §8 을 따른다.

## 0. 진단 (확정 사실, 0-A 검증)

> 아래 표는 **S1 발견 시점** 진단(producer 발견 당시 ARMED). **현재 상태 = interim 비활성 적용됨**(`.env:61 SCHEDULER_ENABLED=0`, `weapon_weights.json` 미생성). 과거진단/현재조치 분리(Codex S3).

| 항목 | 사실 | 근거(file:line) |
|---|---|---|
| producer ARMED | `.env:61=1`(override 로드) → scheduler 가동, `data/self_evolution_scheduler.json`=2026-06-22 daily 실행 | `bot.py:692-718`, `self_evolution_scheduler.py:32-37,109-113` |
| consumer ON | `learned_weights_enabled()` default ON | `weapon_weights_store.py:42-51` |
| **현재 no-op 유일 이유** | `data/weapon_weights.json` 미생성(N<50 → eligible cell 0 → weaponΔ=0) | `self_evolution.py:490-509,680-684` |
| 표본 누적 시 | 자동 effectful(전체 rolling closed cohort 매일 weight 산출 → 미래 후보선택 적용) | `self_evolution.py:622-699` |

**S1 본질**: weight 는 rolling cohort 의 실현 net-R(shrunk LCB)에 *in-sample 적합*. **OOS holdout/purged WFA 부재** → 적합된 weight map 이 일반화되는지 검증 불가(noise-fitting vs signal 구분 불가) + 상향엔진이 더 거래→다음 cohort 지배(self-confirming). strict lookahead S0 는 **아님**(학습입력=close_ts < 적용시점, Codex 확인). 데이터 위생(snooping) 위반 = S1.

**기존 완화(불충분 이유)**: shrinkage k=20·LCB(z=1.645)>0 만 upweight·Δcap 0.05·floor0.3/ceil1.7·IMP-307 watermark = 편향의 **크기·속도**만 제한. 모든 weight 가 여전히 *in-sample* 산출 → 편향의 **방향**(self-confirming 선택)은 미해소.

---

## 1. 이론 종합 (SOTA, research.md ①)

- **López de Prado (purged walk-forward + embargo)**: train/test 시간분할, 경계 overlap 라벨 purge, 경계 직후 embargo 로 serial-correlation 누수 차단. multiple-testing(search-based) overfitting → walk-forward·plan freeze before OOS.
- **PPO alpha weighting (2509.01393)**: "signals formed strictly *prior to* return realization, avoiding look-ahead." weight ∈ bounded.
- **Agentic Trading (2605.19337)**: search-based overfitting → walk-forward, plan freeze.
- **CRYPTO 대조**: bounded·net-R SSOT 는 충족. **OOS holdout/purged WFA 만 부재** → 본 게이트가 메움.

---

## 2. 학습 대상의 정확한 정체 (OOS 검증 설계의 척추)

`derive_weapon_deltas_from_cells`(self_evolution.py:455-550): 엔진 E 의 weight target = `clamp(1 + gain·shrunk(LCB_relcentered), floor, ceil)`. **weight 는 엔진별 net-R expectancy 의 단조변환.** 따라서 weight 가 거는 베팅 = "**엔진 E 의 실현 net-R edge(LCB>0)가 지속된다**".

→ **OOS 검증 질문(정확)**: "train fold 에서 추정한 엔진별 net-R edge 가 OOS fold 에서도 지속되나?"
→ 이건 **counterfactual 선택 replay 없이** 측정 가능(weight = per-engine expectancy 의 단조변환이므로). 후보집합 과거로그 불필요. 검증 단위 = 엔진별 fold 통계(`clean_stats_by_cell` SSOT 재사용).

---

## 3. 게이트 알고리즘 (purged walk-forward acceptance gate)

`run_evolution_from_trades`(self_evolution.py:622) 의 effectful mutation 직전에 삽입. **producer-side acceptance gate**(weight MUTATION 영속 여부만 게이트 — order/coord 경로 무변경, coordinate-invariant).

```
입력: positions = filtered CLOSED (r_multiple_net != None), 기존 SSOT(:651-655)

1. positions 를 close_ts 오름차순 정렬.
2. purged split:
   t_cut = close_ts 의 (1 - OOS_FRAC) 분위수            # OOS_FRAC default 0.30
   embargo = EMBARGO_HOURS                               # default 24h (López de Prado)
   train = {p : p.close_ts <= t_cut - embargo}
   oos   = {p : p.close_ts >  t_cut}
3. cells_train = clean_stats_by_cell(train)              # SSOT 재사용
   cells_oos   = clean_stats_by_cell(oos)
4. full_deltas = derive_weapon_deltas_from_cells(cells_full, current)   # 현 동작(영속 후보)
5. per-engine OOS 비모순 게이트:
   for engine, delta in full_deltas:
     o = cells_oos.get(engine)
     n_oos = o.n_net_r if o else 0
     if n_oos < MIN_OOS:  veto(engine)                   # OOS 증거부족 → 보수적 기각
     elif delta > 0 and o.avg_net_r <  0:  veto(engine)  # 상향인데 OOS edge 미지속 → 기각
     elif delta < 0 and o.avg_net_r >  OOS_POS_FLOOR: veto(engine)  # 하향인데 OOS 양호 → 기각(불운 하향 방지)
     else: keep(engine)
6. aggregate overfit guard:
   pf_is  = PF_net(train);  pf_oos = PF_net(oos)         # PF_net = Σ(+netR)/|Σ(-netR)|
   if pf_is > PF_MIN and pf_oos < PF_OOS_MIN and (pf_is - pf_oos) > PF_GAP_MAX:
       drop ALL deltas (cycle skip, log overfit)          # in-sample만 좋고 OOS 붕괴 = 과적합 서명
7. surviving_deltas 만 apply_evolution_update + learned_as_of_ts = max(train.close_ts) 동봉.
   surviving 없으면 mutation skip(정상).
```

**자연스러운 보수성**: 게이트는 train(N≥min_cell) **AND** oos(N≥MIN_OOS) 둘 다 충족해야 mutation → 사실상 더 많은 총표본 누적 전엔 effectful 0. = design-first-data-last 와 정합(데이터 충분 전 무학습).

---

## 4. 열린 설계질문 (→ Codex /codex-quant 비평 대상)

1. **영속 delta 출처**: full-window 산출(최신 OOS 포함, 표준 WFA production) vs train-only 산출(OOS 순수 검증). 제안=full-window+OOS persistence 게이트. Codex 판정 요청.
2. **embargo 필요성**: closed 독립 net-R(라벨 비중첩)에 시간 embargo 가 필요한가, position-independence 로 충분한가? 제안=소량 embargo(24h) 보험. regime serial-corr 누수 관점 검토 요청.
3. **aggregate metric**: PF_net gap vs expectancy gap vs sign-agreement rate — 소표본 robust 한 1차 게이트 + 측정용 보조? 제안=per-engine sign/비모순(하드) + PF gap(소프트 cycle veto). 적합성 판정.
4. **MIN_OOS / OOS_FRAC 기본값**: N≥50 train 가정 시 30% OOS≈15 — 얇음. MIN_OOS 하한 + "둘 다 충족 전 무mutation" 보수성으로 충분한가, 아니면 총 N 하한을 별도로?
5. **consumer-side learned_as_of_ts**: live 는 이미 forward-only(과거 진입에 미적용) → stamp 는 audit/backtest-parity 용. live 게이트 불필요 확인 요청.

---

## 5. 실코드 매핑 (구현 지점)

| 변경 | 위치 | 종류 |
|---|---|---|
| split/gate 헬퍼 추가 | `self_evolution.py` (신규 순수함수 `_walk_forward_gate(positions, full_deltas)`) | 신규 |
| gate 호출 | `self_evolution.py:670-675`(`derive_weapon_deltas_from_cells` 직후, `apply_evolution_update` 직전) | 삽입 |
| `learned_as_of_ts` 영속 | `weapon_weights_store.py:save_weapon_weights`(payload 키 추가) | 확장 |
| env 튜너블 | `OOS_FRAC`/`EMBARGO_HOURS`/`MIN_OOS`/`PF_*`(self_evolution.py getter, 문헌 prior 기본값) | 신규 |
| PF_net 헬퍼 | `position_reconstructor` or self_evolution 순수함수(net-R 리스트→PF) | 신규 |

**불변(안전)**: ① order/coord 경로 무변경(producer mutation 게이트만) ② net-R SSOT(`clean_stats_by_cell`) 재사용(분할만) ③ bounded·watermark·LCB 전부 유지(게이트는 *추가* 보수성) ④ 기본값=문헌 prior(0-A, 추측 하드코딩 금지) ⑤ 게이트 실패=mutation skip(fail-closed, 잘못된 학습보다 무학습).

---

## 6. 테스트 계획

- `tests/test_self_evolution_wfa_gate.py`(신규): split 경계·embargo purge·per-engine veto(상향 OOS음수/하향 OOS양호)·aggregate overfit drop·surviving-only persist·learned_as_of_ts stamp·표본부족 무mutation.
- 회귀: `pytest -q` 전체 0 (기존 self_evolution/scheduler 테스트 불변).
- 검증: gate OFF(`OOS_FRAC=0` 등)=기존 동작 byte-identical(롤백 경로) 확인.

---

## 7. 롤아웃

① 설계(본 문서) → ② Codex /codex-quant(설계 비평, §4 판정) → ③ 구현 → ④ pytest 0 → ⑤ Codex /codex-quant(구현 적대검증) → ⑥ 대표님 sign-off → ⑦ `.env` `SCHEDULER_ENABLED=1` 재가동 + 봇 ON 후 in-sample PF vs OOS PF 격차 *측정*(제일 마지막, 설계결정엔 미사용).

---

## 8. v2 — Codex /codex-quant 검수 반영 (thread 019eed8e, 조건부 yes)

### 8.1 Finding disposition (전부 accepted — 실코드 0-A 대조)

| # | Codex finding | 대조 | 교정 |
|---|---|---|---|
| S0 | close_ts-only split ≠ purged WFA(동시포지션 `max_open_positions=2` settings.py:82 → `[open_ts,close_ts]` overlap) | accepted(CleanPosition.open_ts:43/close_ts:44 실재) | **event-interval purge**(§8.2 step2) |
| S0 | full-window delta vs `learned_as_of_ts=max(train)` 불일치 | accepted | **train-only commit** → stamp=max(train.close_ts) 정합 |
| S1 | pseudo-code 가 train N 미사용(cells_full delta) | accepted | delta=`derive_weapon_deltas_from_cells(cells_train,...)` (train min_cell=50 자동강제) |
| S1 | OOS≈15 raw avg/PF 취약(fat-tail·inf) | accepted(clean_stats PF=inf on zero-loss:697) | OOS **LCB(z=1.645)** 하드게이트, PF=telemetry-only |
| S1 | per-engine net-R = selection 일반화 불충분 | accepted(scoping) | 게이트를 **hygiene gate**로 명시(snooping 차단까지). selection 일반화=counterfactual replay=Stage2 |
| S2 | watermark↔gate 실패 상호작용 | accepted | digest 는 **실제 mutation 시에만** 저장(apply 내부) → gate veto 가 watermark 미오염(deadlock 방지) |
| S2 | `applied=True` while delta=0 오기록 | accepted | EvolutionUpdate 에 `persisted: bool` 추가(실제 영속 여부) |
| S3 | 문서 drift(ARMED vs interim) | accepted | §0 헤더 분리(완료) |

판정 (a)order/coord 불변=맞음 (b)fail-closed=맞음 (c)LCB/shrinkage/Δcap 무상충(단 OOS=raw avg 금지→LCB) (d)nested CV/CPCV/DSR=과함, forward-only stamp 단독=불충분 → v1 현실안="event-interval purge + train eligibility + OOS non-contradiction + 정확 stamp".

### 8.2 권위 알고리즘 (v2 — 구현 기준)

`run_evolution_from_trades`(self_evolution.py:622) 의 `_evidence_digest` watermark *통과 후*, `apply_evolution_update` *직전*에 신규 순수함수 `_walk_forward_gate(positions, current_weights)` 삽입.

> ⚠️ v2.1(Codex-2 thread 019eed8e 재검수 반영): per-engine OOS=LCB 비대칭 검증 → **방향일치**(동일
> 산식 OOS 재적용)로 교체. relative-centering(default)에서 delta 부호=상대순위라 "delta<0⟺avg≤0"
> 가정이 틀려 정당한 상대 하향을 오veto했음. + inverted-interval(open>close) 이중소속 차단.

```
입력: positions = filtered CLOSED, fill-guarded (기존 SSOT). 학습표본 = r_multiple_net != None.

1. 각 p: odt=_parse_ts(open_ts), cdt=_parse_ts(close_ts). None 또는 cdt<odt(inverted=손상) → dropped(제외).
2. event-interval purged split(상호배타):
     closes = sorted(cdt);  t_cut = closes[floor((1-OOS_FRAC)*len)]      # OOS_FRAC=0.30
     embargo = EMBARGO_HOURS(=24h);  oos_start = t_cut + embargo
     train = {p : cdt <= t_cut}                                          # 학습
     oos   = {p : odt > oos_start AND cdt > t_cut}                       # 검증(interval purge + 배타 봉인)
     purged = |rows| - |train| - |oos|  (boundary-crossing);  dropped 별도(rationale 기록)
     빈 fold → ({}, None) 반환(무mutation, fail-closed).
3. cells_train/cells_oos = clean_stats_by_cell(·, by_regime=False)
4. train_deltas = derive_weapon_deltas_from_cells(cells_train, current)            # 영속 후보(min_cell·LCB·상대중심)
   oos_deltas   = derive_weapon_deltas_from_cells(cells_oos, current, min_cell_override=MIN_OOS=10)
5. 방향일치(하드, mode-agnostic):
     for engine, delta in train_deltas:
       od = oos_deltas.get(engine)
       keep ⟺ od is not None AND sign(od)==sign(delta)    # train·OOS 가 같은 신호로 같은 방향
       else veto                                           # OOS 신호 없음(표본부족/약함) = 보수적 기각
     (상향 LCB>0·상대중심화는 derive 내부서 양 fold 자동강제 — 동일 산식이라 일관)
6. PF telemetry(soft, veto 아님): pf_train/pf_oos(clean_stats) → rationale 기록만(fat-tail robust).
7. surviving = kept deltas; learned_as_of_ts = max(train.close_ts).
   apply_evolution_update(surviving, evidence_digest=digest, learned_as_of_ts=…) ⟺ surviving 비어있지 않음.
   persisted = bool(surviving and not dry).  watermark digest = surviving 시에만 저장(gate veto 미오염).
```

### 8.3 신규 env 튜너블 (문헌 prior 기본값 — 0-A, 데이터 튜닝은 제일 마지막)
- `CRYPTO_EVOLVE_WFA_OOS_FRAC`=0.30 (최신 close_ts 분위수 holdout. **0=OOS 없음→무mutation=안전 비활성**, 구식 snooping 경로로 복귀 아님)
- `CRYPTO_EVOLVE_WFA_MIN_OOS`=10 (per-engine OOS 검증 최소 net-R 표본. train min_cell 50 과 합쳐 엔진당 ~60+ 거래 후 mutation 가능. CLT 대략 하한; fat-tail 보수 시 상향)
- `CRYPTO_EVOLVE_WFA_EMBARGO_HOURS`=24 (overlap 누수 purge. 동시포지션 max_open=2)
- z=`evolve_lcb_z()` 재사용(1.645) — in-sample LCB 가드와 동일 SSOT(정렬).

### 8.4-bis v2.1 — Codex 2차 구현검수 반영 (sign-off no → 수정)

| # | Codex-2 finding | 교정 |
|---|---|---|
| S0 | inverted-interval(open>close) 이중소속 | rows 에서 `cdt<odt` drop(dropped) + oos 에 `cdt>t_cut` 배타 봉인 |
| S1 | relative-centering delta=상대순위인데 OOS=avg≤0 비대칭 → 정당 상대 하향 오veto | **방향일치**(OOS 동일 산식 재적용, `min_cell_override=MIN_OOS`) — `sign(oos_delta)==sign(train_delta)` |
| S2 | purge count 가 parse-fail 미반영 | `dropped` 별도 카운트(rationale) |
| S3 | bot_app/scan.py:690 주석 stale(.env=1 표기) | 현재(.env=0 interim + WFA 구현) 반영 |

회귀 테스트 추가: `test_gate_relative_downweight_persists_kept`(상대 하향 OOS 지속→keep, 구 로직 오veto 잠금)·`test_gate_inverted_interval_dropped`. pytest 5638 passed.

### 8.4 불변 재확인
order/coord 무변경(producer mutation 영속 여부만) · net-R SSOT(clean_stats_by_cell) 분할만 · bounded/watermark/LCB/shrinkage 전부 유지(게이트=추가 보수성) · fail-closed(빈 fold/증거부족→무mutation) · 기본값=문헌 prior. **WFA on/off 토글 없음**(구식 snooping 경로 재노출 금지; OOS_FRAC=0 은 무mutation=안전정지지 구식복귀 아님).
