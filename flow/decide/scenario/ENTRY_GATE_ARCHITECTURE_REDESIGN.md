# 진입 게이트 아키텍처 재설계 — 0-fill 근본진단 + score-merge 리팩터

> 대표님 지시(2026-06-26): "진입을 AND 게이트로 위험요소 가중하면 한 건도 매매 못 하는데 그렇게 되어
> 있나? 완화 전에 에이전트 띄워 문제파악 → #3(funnel 카운트 로깅) → 자료조사 → 구조 리팩터 설계 → 구현."
> 본 문서 = **① 문제파악** 산출 SSOT (뼈대별 설계문서 도리). 검증 = 다관점 워크플로(6 map + synth +
> 적대 3-lens, 전 렌즈 map_holds=true). 다음 단계(#3~⑤)는 §로드맵.

## 🎯 핵심 진단 (검증됨) — 곱붕괴 가설은 *무대가 틀렸고*, 즉효원인은 따로 있다

대표님의 "AND-체인 곱붕괴 → 체결0" 직관은 **구조적으로 타당**하나, 적대검증이 위치·라벨·현 지배원인 3가지를 정정했다:

### [정정 1] 며칠 0-fill 의 ★즉효 단일원인 = kill_switch active (곱붕괴 아님)
- `data/kill_switch.json`: `active=true, reason=binance_unstable_consecutive_fails_4, mode=entry_only, ts=2026-06-26T09:59:16`.
- 이 1개가 `risk_engine.py:217`(main) + `bot_app/loops.py:629`(fastpath) 에서 **양 경로 100% 진입 차단**. 곱이
  아무리 높아도 마지막 단일 hard veto 가 전건 차단.
- **생산자 = `exchange_incident_monitor.py:32` `_CONSECUTIVE_FAIL_WARN=3`** → ping 3연속 실패 시 entry_only
  트립(reason `_4`). **코드 주석(:36) 자체가 "testnet WS 1초 끊김(1011 keepalive)에 과민" 자인.**
  → **학교 네트워크 = testnet WS 빈번 끊김 → kill 과민 트립 → 며칠 0-fill 의 직접원인.**
- 안전 불변(정책3) = **유지 필수**. 단 **트립 임계(3→상향) / auto-recover / testnet WS 끊김 분리**는
  안전경계 내 완화 가능(실주문 누수 무관).

### [정정 2] shadow 88%(OBI 46% + rvol 42%)는 ★fill 무관 DEAD loop 오진
- 내 초기 분석(shadow_trades.jsonl 88% 차단)은 **위치 오진**. `bot_app/scan.py:758-761` **코드 주석이
  "candidate 루프는 fill 기준 DEAD(enqueue 가 게이트보다 앞, 실제 fill=scenario watcher)" 명시.**
- 즉 candidate-loop 의 alt_gate(rvol)·micro(OBI)·adx·news 게이트는 `blocked_opportunity` 를 **기록만**
  하고 `continue` 로 끝나 **실제 체결을 막지 않는다**(enqueue 는 이미 `build_entry_decision` 내부
  `engine_profile.py:1421` 에서 선행). → 88% 분포로 곱붕괴를 계산하면 오진.

### [정정 3] 진짜 fill AND-체인의 무대 = enqueue → watcher → fire → executor → risk (~67단)
- 실제 hard_veto 직렬 깊이 **main ≈ 42 / fastpath ≈ 41**(soft/score/dormant 제외). early-return(executor/
  precheck) + reason-누적(risk) 혼합. 구조적 곱붕괴는 **타당**하나 dormant(over_extension OFF)·carve-out
  (counter-trend adx 면제, GATE_EXECUTE marginal fall-through, swing timing_w=0 bypass)·fail-OPEN
  (vol_of_vol/regime/reversal/sr) 다수가 유효 깊이를 낮춘다.
- **[추가 발견, 완성도 렌즈 S1]** funnel 은 enqueue 부터인데 그 *상류*에 **signal 엔진 자체 veto** 가 있다:
  18개 엔진이 각각 다수 conjunctive `return None`(trend_pullback 단독 15×)으로 후보를 죽이고, **방향=setup
  도리 위반 directional hard veto 가 엔진 내부에 매립**(`analyze_snapshot.block_long/short` ←
  REGIME_BEAR/MTF/market_bias, `direction_block.py:3-6`, `trend_pullback.py:107`). = 곱붕괴의 **첫 무대**.

> **결론:** ① 즉효 = kill_switch 네트워크 과민(완화 = 트립 임계/auto-recover). ② 만성 저빈도 =
> enqueue(born_pct/room/RR) + fire(D2-RR, TP RE-ANCHOR→room축소) + executor(SEQ/fee_edge/setup_quality) +
> signal-내부 directional veto 의 ~40단 직렬 곱. ③ 빈도 귀속(어느 게이트가 실제 최다 fill-block)은
> **first-block-wins 로깅 때문에 불가시 → #3 계측이 선결**(완화 전 측정).

---

## 안전 불변식 (hard 유지 필수 — 절대 강등 불가, 적대검증 S0 통과)

리팩터(score-merge) 시 아래는 **별도 chokepoint 로 hard 보존** → 강등해도 S0(실거래누수/kill우회/lookahead) 회귀 없음 확인:
- **kill_switch** in-memory(`risk_engine.py:214`) + disk(`:217`) + fastpath pre-enqueue(`bot_app/loops.py:629`) — 정책3. (트립 *임계*만 완화, 게이트 자체는 유지)
- **symbol universe**(`risk_engine.py:237`) — 정책2. **broker submit**(`executor.py:840`, mainnet 차단) — 정책1.
- **주문 단일경로** — main·fastpath 둘 다 `maybe_enqueue_scenario→watcher→fire→executor→risk_engine.evaluate_order` 단일 수렴(`risk_engine.py:211`).
- **좌표/SL 무결성**: coord-invalid(`scenario_fire.py:90-101`)·scenario_min_sl floor(`:108-112`)·enqueue RR<1.0(`zone_scenario.py:330` grade_from_rr==poor)·room_sufficient(`:323`) — 음수공간/-EV 진입 방지.
- **파산방지 바닥**: entry requires SL + SL 방향검증(`risk_engine.py:543-545/611`)·per-trade risk cap(`:555`)·liquidation buffer(`:560`)·leverage cap(`:242`)·daily_loss −3%(`:271`)·consecutive_loss≥3(`:273`)·risk_state corrupt fail-closed(`:257`).
- **위생**: duplicate_position_guard(`executor.py:1474`)·entry_reprice live-mark drift(`:529`, 가짜 0분 TP1 학습오염 방지)·news disaster gate(`bot_app/scan.py:883`/`pipeline.py:623`).

---

## score-merge 후보 (과차단 → score 가중 강등, S0 안전 확인됨)

> 강등 = veto 삭제가 아니라 **conviction/score 감점으로 전환**(약신호 단독이 전체를 죽이지 않게). 우선순위 순.

| # | 게이트 | file:line | 강등 근거 | fill 영향 |
|---|---|---|---|---|
| 1 | **signal-내부 directional veto** `block_long/short` | `direction_block.py:3-6`, `trend_pullback.py:107` | REGIME_BEAR/MTF/market_bias 출처 = **방향=setup 도리 정면위반**, 엔진 내부 매립. 곱붕괴 첫 무대 | ★실제 enforce(후보 미생성) |
| 2 | **fire경로 zone_aux rvol_low** | `zone_entry_quality.py:80-93` (`_ALT_QUALITY_KINDS`) | rvol QUALITY-kind 실 enforce. short rvol = IMP-269 주석서 "EV 변별력 0" 자체 반증 | ★실제 fill 차단 |
| 3 | **regime_engine_gate** suppress | `executor.py:1370` | R9서 observe→enforce 승격. engine-fit(trend엔진+range hard suppress) = 방향도리상 soft여야 | 실 enforce(fail-open) |
| 4 | micro OBI/펀딩 역방향 | `micro_score.py:150-197` | directional veto. 단 fire경로 zone_aux 는 **observe-only**(`zone_entry_quality.py:99-111` 도리#1 주석), candidate-loop 은 DEAD → 현 fill 영향 ≈0, 미래 enforce 위험 차단용 | 현재 ≈0 |
| 5 | adx-btc<18 하드블록 | `tier_entry_filter.py:199` (`_ADX_BTC_HARD_BLOCK=18`) | 추세강도≠방향, 횡보 차단. shadow 승률 57%(승자 막음). 단 fire경로는 trend-follow 엔진만(counter-trend 면제) | DEAD(scan) / 부분(fire) |
| 6 | major_alt_btc_misalign | `alt_gate.py:556-572` | BTC 15m 2봉 정렬 강제 = directional. 이미 score-conditional(threshold) → 순수 score 전환 | DEAD |
| 7 | correlation same-dir cap=1 | `risk_engine.py:285` + `config/settings.py:83` | 동방향 2번째부터 전건 차단 = 공격적 다종목과 충돌. **max_open=2 ↔ max_concurrent=5 불일치(실효 cap 2)** | 첫 체결 후 빈도억제 |

---

## #3 계측 계획 (완화 전 측정 — first-block-wins 로깅 갭 메우기)

> 현 로깅은 첫 차단만 기록 → 뒤 게이트 통과율 불가시. 아래 카운터로 "어느 게이트가 실제 최다 fill-block" 귀속.

| 위치 | 계측 | 출력 |
|---|---|---|
| `risk_engine.py:451` (reasons 반환 직전) | ★**최우선·즉시검증**: reasons 리스트는 early-return 아니라 전부 누적 → dict 집계. **현재 `disk_kill_block` 100% 찍힐 것 확인** = 0-fill 직접원인 즉시 입증 | `data/funnel_counts.json` |
| `zone_scenario.py:222/249/323/330` (enqueue None 직전) | ★**fill 최상류**: born_pct_block · room_insufficient · RR_poor · enqueue 성공 카운터. enqueue 안 되면 하류 전부 무의미 | `data/state/enqueue_funnel.jsonl` |
| `pipeline.py:317-324` + `thesis_builder.py:202` disq | ★**fire reason 갭**: 현 scenario_fire 로그 status-only(reason 없음 = "→ blocked"). disq(eqs_poor/panic/over_ext) + TP RE-ANCHOR margin 동반 기록 | `scenario_transitions.jsonl` |
| `executor.py` 각 blocked return 직전(`420/454/529/1648/1796/1867/679/750`) | per-layer 카운터 + funnel 진입수 + broker submit 통과수 → "14 layer 중 어디서 죽나" | `data/funnel_counts.json` |
| `scenario_queue.py:421-434/161-190` | watcher: enter1_never_touched(끝물=mark 미회귀)·runaway·ttl·3연속-block-ABORT | `scenario_transitions.jsonl` |
| `bot_app/loops.py:619/629/641/655` | fastpath pre-enqueue: entry_danger·kill·grade_c·orphan·enqueue_success (main vs fastpath 차집합) | `data/funnel_counts.json` |
| signal 엔진 evaluate None 사유 (18엔진) | **[추가]** 후보 미생성 1차 곱붕괴 측정 — 엔진별 conjunctive None 사유 카운터 | `data/funnel_counts.json` |
| `bot_app/scan.py:766-895` candidate-loop | **신호공급 진단용**(fill 귀속 아님 — DEAD). non-short-circuit 모드로 게이트별 독립 차단율 | (별도, fill-0 진단에 오용 금지) |

---

## 로드맵 (대표님 지정 순서)

1. ✅ **① 문제파악** (본 문서) — 검증 완료(3-lens map_holds).
2. 🔶 **② #3 funnel 카운트 로깅 — ★최우선 2곳 완료(`915e695`, 2026-06-28)**:
   - ✅ **risk_engine.evaluate_order 귀속**: 진입(비-reduce_only)만 reasons *전수* → `record_funnel(gate,"block",path="risk_gate")`/허용="pass". first-block-wins 아닌 전수 귀속 = "어느 risk 게이트가 최다 fill-block" 가시화(disk_kill_block 등). decision 불변·fail-soft.
   - ✅ **enqueue 최상류**: `maybe_enqueue_scenario` pass(scenario 생성)/block(None). zone_scenario 순수성 보존 위해 호출부 배치.
   - safety-reviewer REFUTE S0/S1=0(decision 불변·격리·순수성). 신규 3 테스트 + pytest 5695. 출력=`funnel_events.jsonl`(score_funnel), 분석=`aggregate_funnel`.
   - ⬜ **잔여(follow-up)**: executor per-layer(420/454/529…)·fastpath(loops.py)·scenario_queue watcher·signal-engine evaluate None·enqueue per-reason(born_pct/room/RR — zone_scenario 순수위반 회피로 signature/sink 설계 후). 봇 ON 후 위 2곳 데이터로 우선순위 재평가.
3. ⬜ **③ 자료조사(SOTA)** — 진입 게이트 아키텍처: veto-chain vs scoring-ensemble, risk-factor 가중합성, conviction sizing. (검색스택 최대동원 → 실코드 0-A 대조)
4. ⬜ **④ 구조 리팩터 설계** — directional/quality hard veto → score 합류(단일 score_min 관문), 안전4종+RR/SL+risk 만 hard 유지. signal-내부 directional veto 추출.
5. ⬜ **⑤ 구현** — 갈아엎기 + Codex(order-path/risk) + pytest.
6. ✅ **(병행) kill_switch testnet 과민 완화 완료(`d162c83`, 2026-06-28)** — ★즉효 단일원인 해소:
   헬스 ping 을 **거래 venue(testnet demo-fapi)에 정렬**(`_ping_url()`). 구코드는 mainnet ping →
   제한망이 mainnet 만 막으면 testnet 거래 가능해도 false 트립 + auto-recover(3 OK mainnet ping)
   영영 불가. 이제 헬스=실제 거래가능성 반영. auto-recover(IMP-291)·threshold env override 는 기존 존재.
   safety-reviewer REFUTE S0/S1=0(게이트/임계 무변경, 헬스 정확도만·주문경로 무관). 4 테스트 + pytest 5690.

> ⚠️ **완화는 #3 계측 데이터로 "어느 게이트가 실제 최다 차단"을 확인한 뒤** — 측정 없이 임계 박기 금지(대표님 도리, shadow 88% 오진이 정확히 그 함정).

## 검증 메타
- 워크플로 `entry-gate-diagnosis`: 6 map(researcher) + synth(xhigh) + 적대 3-lens(누락/오분류/AND-체인). 전 렌즈 **map_holds=true**.
- 적대검증 정정: signal-내부 veto 누락(S1, 본문 반영) · enqueue RR-poor 게이트 추가(S2, funnel #11후) · micro_score 경로 디렉토리 오기(S3, `engine/observe/market_context/micro_score.py`) · regime_engine_gate 강등 S0-safe 확인.
- 미열람: 실데이터 cohort(곱붕괴는 구조 추정, 게이트별 실측 통과율 아님 → #3 후 확정).

---

# 갈아엎기 설계 (S3) — veto-chain → score-ensemble (단일 score_min 관문)

> 자료조사 SSOT = 워크플로 `gate-architecture-research`(5-lens 웹조사 + synth + 비평). 5 렌즈 강수렴 +
> 비평이 코드사실 3건 정정. 아래 설계는 **실코드 직접검증(0-A) 완료**.

## ★ 핵심 발견 — 신규 개발 아닌 *배선*이다 (작업범위 대폭 축소)
SOTA 결합기·단일관문이 **이미 구현돼 있다**(코드 직접확인):
- **단일 score 관문 존재**: [grade.py:37](../../engine/decide/grade/grade.py:37) `classify_grade(analysis_score, …, entry_score_min)` →
  `analysis_score < cutoff → GRADE_C(block)`. cutoff = [tier_policy_resolver.py:159](../../engine/infra/policy/tier_policy_resolver.py:159)
  `_entry_score_min(symbol, style, regime, tier, vol_state)` = 이미 style/regime/tier-aware.
- **SOTA 결합기 존재**: [effective_breadth.py](../../engine/observe/analysis/effective_breadth.py) `br_eff = N/(1+(N−1)ρ̄)`(Buckle 2004) +
  `shrunk_ic = IC·n/(n+k)`(Stein) + `ic_weight`(|IC|<0.02→0) + `conviction = |Score|·√BR_eff·mean_IC`(Grinold IR=IC·√BR).
- **conviction 부분배선**(비평 정정): [thesis_builder.py:92](../../engine/decide/thesis/thesis_builder.py:92) `_compute_confidence(conviction,…)` =
  confidence 순위신호로 소비 中. 단 D5(conviction veto)·sizing = OFF(AUC 0.49). entry_evidence = record-only.

→ **갈아엎기 = 흩어진 directional/quality hard-veto(`return False`/`return None`)들을 `analysis_score` 로
합류시켜 단일 `classify_grade` 관문이 판정하게 배선.** 신규 결합기 개발 0.

## 목표 아키텍처
```
[현재] 신호 → veto1(return) → veto2(return) → … → veto40(return) → broker
        (각 독립 hard, Π통과확률 → 0, TC 파괴)
[목표] 신호 → analysis_score 누적(directional/quality penalty 합류, IC가중)
            → 단일 classify_grade(score < entry_score_min → block)
            → 안전 hard cascade(kill/심볼/mainnet/RR<1/SL/risk-cap) → broker
        (한 차원 약세를 다른 차원이 보상; 안전만 직렬 hard)
```

## 설계 원리 (자료조사 — 출처근거)
1. **곱붕괴 해소**(원리1·5): k 독립 AND = Πp_i → 0. score 합류 = 곱→합. *단 정직성(비평 B1): 게이트는
   강양상관(같은 misalign 을 OBI·TFI·spread 동시트립)이라 N_eff≪40 → 실 통과확률은 0.8^40 보다 높으나 여전히 낮음.*
2. **TC 회복**(원리2, Clarke-de Silva-Thorley 2002): IR=TC·IC·√BR. binary veto가 신호→베팅 전이를 0/1 절단해
   TC→0. score 관문화 = TC→1 회복.
3. **Meta-labeling 동형**(López de Prado): side=setup(M1), regime/MTF/quality=confidence(M2). CRYPTO 도리
   "방향=setup 주도, regime=soft prior" 와 1:1. *full-ML 2차모델은 lookahead(S0) → Stage2; 1차는 결정적 weighted-score.*
4. **안전만 hard**(Soft Rule Ensembles, neuro-symbolic 'safety before ML'): 방향/품질만 soft, 안전·리스크는 hard cascade.
5. **N_eff = 독립 자유도**(Grinold FLAM): 음IC 제거 + 상관 그룹보정이 정교 가중보다 선행.
6. **1차는 단순 robust 가중**(Numin/ICAIF): equal/IC-sign. 복잡 최적가중 = 과적합. Ledoit-Wolf shrinkage 후에만 직교화.
7. **OBI = soft score**(Cont-Kukanov-Stoikov 2014): 유효 horizon 수초 → 보유 horizon 초과 = 방향 veto 무효. concave 포화 변환.
8. **regime = 연속 틸트**(AQR sin-a-little): ADX 20~25 dead-zone = binary 아닌 연속 soft-membership.
9. **측정 우선 + 과적합 회계**(PBO/DSR, HLZ t>3.0): 데이터검증(hard 복귀 판정)은 fill 확보 후 *제일 마지막*(Stage2).

## hard 유지 vs score 강등 경계 (검증완료)
**HARD 유지(score화 절대금지 — S0/S1):** ①mainnet 실주문 차단 ②kill_switch ③심볼제한 ④주문 단일경로
⑤RR<1(`scenario_fire.py` coord/min_sl·enqueue grade_from_rr) ⑥SL 부재/부호 ⑦risk-cap(레버·heat·일손실·max_concurrent·single_symbol). 직렬 hard cascade 가 옳다(누수 1건 비용 ≫ fill 손실).

**SCORE 강등(→ analysis_score penalty, 단일 관문 합류):**
| 대상 | file:line | 강등 방식 | 비평 정정 |
|---|---|---|---|
| alt_gate phase_2d (rvol/orderflow/OBI/spread/btc_misalign) **10× return False** | [alt_gate.py:355-475](../../engine/decide/signal/alt_gate.py:355) | 각 `return False` → `score -= penalty`(IC가중) | 연구 7 과소, 실제 10 |
| thesis D3(regime)/D6(approach)/D7(over_ext) | [thesis_builder.py:204-251](../../engine/decide/thesis/thesis_builder.py:204) | disqualifier → score 컴포넌트 (D2 RR·D-coord 는 hard 유지) | D3 이미 soft, D7 dormant |
| micro OBI | [micro_score.py:150](../../engine/observe/market_context/micro_score.py:150) | enforce 영구금지 + base_delta 선형→concave(tanh/√) | 라이브는 이미 observe — 최소변경 |
| regime_engine_gate | [regime_engine_gate.py:113](../../engine/risk/risk/regime_engine_gate.py:113) | should_block → engine×regime 적합 score, ADX soft-membership | **quality 게이트(side 미사용), directional 아님**(비평) |
| funding (micro_score) | micro_score.py score_micro_by_tier | **dead-code(계산 후 버림) 활성화** | 연구 "방향버그"는 환각 — dead-code 가 진실 |

## 구현 슬라이스 (S4 — 의존성 순서. Codex 일몰 → 검수=/deep-review focus=order-path)
- ✅ **S4a 토대(scaffolding, byte-identical, `40bee4a`)**: `engine/decide/signal/score_funnel.py` —
  `ScorePenaltyLedger`(감점 누적, 음수/비유한 no-op) + `record_funnel`(append-only JSONL #3, fail-soft) +
  `aggregate_funnel`. 9 테스트 PASS. 미배선=거동무변.
- ✅ **S4b zone_aux 품질/adx → penalty (`200c07d`)**. ⚠️ **설계 정정**: 원안의 "alt_gate phase_2d 10× return False"는
  진단상 **candidate-loop=DEAD(fill 무관)** → 실제 fill-path veto 인 **fire-time `zone_entry_quality.evaluate_zone_aux_gates`**
  (alt 품질 rvol_low/liquidity/score_low/grade_c + adx 하드블록)를 타겟. binary `block=True` 폐기 → `score_penalty`
  (ScorePenaltyLedger) → pipeline precheck carry → executor `_run_initial_entry_gates` gate_score 차감 → 단일
  classify_grade. penalty default 10(env, 문헌 prior). 방향종류·micro=penalty 0(도리#1). **/deep-review S0/S1=0**,
  보완(seam 커버리지 3 + footgun/무한성장/텔레메트리위생 S3). IC-sign 가중은 forward-IC 측정 후(Stage 2).
  ⏭ 잔여: 안전 hard cascade(coord/min_sl/thesis D2 RR/risk) 불변 확인됨.
- ✅ **S4c thesis hard/soft (`9794ba5`)**: SOFT(approach_panic)만 score 강등, HARD(eqs_poor=RR<1·coord·**미지 토큰 fail-closed**)는 binary. over_ext(D7)는 thesis 제거→executor SSOT(deep-review S2 이중평가 해소). /deep-review S0/S1=0.
- ✅ **S4d regime_engine → penalty (`2f976f1`)**: executor `_apply_regime_engine_gate` binary suppress → score_penalty(내부 `InitialEntryGateState.gate_penalty` 누적 → 외부+내부 합산 차감 → classify_grade). **micro OBI = S4b 후 이미 observe-only(fill veto 없음)라 미변환**(concave shaping=Stage-2). /deep-review S0/S1=0. 보완: funnel 리포트 이벤트명(`regime_engine_penalty`) 매핑 회귀수정(signal_block_funnel.py+ACTIVATION.md) + 실클로저 e2e 테스트.
  - ⚠️ **known overlap(deep-review S2)**: zone_aux adx penalty + regime_engine penalty 가 BTC trend 엔진 저-ADX 에서 ADX 조건 이중감점(-20). 두 게이트는 별개(추세강도 vs engine-fit)나 ADX 상관 → **S4e effective_breadth 상관할인(br_eff=N/(1+(N-1)ρ̄))이 정확한 dedup**(Stage-2 IC보정). 현재는 보수적 중첩(허용).
- 🔶 **S4e conviction 관문 승격 = Stage-2 (데이터 게이트)**. ★현황 검증(2026-06-26): conviction 은 이미 ±5 tilt
  로 `analysis_score` 배선됨(`entry_evidence.apply_evidence_tilt`, fire/grade 결정값 반영). "관문 주축 승격"(더 큰
  가중) + sizing enforce 는 **conviction AUC=0.49(무변별, project_conviction_uninformative)라 금지** — AUC>0.55
  forward 검증(봇 ON) 후 활성. ADX 이중감점 dedup(effective_breadth 상관할인)도 측정 상관 필요=Stage-2. **Stage-1
  안전 작업은 ±5 tilt 로 이미 완료**(더 키우면 노이즈 주입). learning_loop=/deep-review learning-loop + /codex-quant.
- ✅ **signal-내부 directional veto = 비-이슈 확인(2026-06-26, 0-A)**: 진단 적대렌즈가 trend_pullback.py:107
  `if analysis.block_long: return None` 을 regime-directional veto 로 추정했으나, **confluence.py:388 `block_long
  = block_short = hard_block`(안전전용: volatility/event/stand_down, 2026-06-15 방향재설계 도리#1로 symmetric화)**
  = 방향 veto 아님(롱/숏 대칭 안전 hard). 이미 도리#1 준수 → 변환 대상 아님(over-flag 기각).
- ✅ **S5 closure**: 전 슬라이스(S4a-d) 회귀 EXIT=0 + /deep-review order-path S0/S1=0 ×3. **Stage-1 score-ensemble
  구조 완성** — 활성 fill-path 동전던지기 veto(zone_aux 품질/adx·thesis soft·regime_engine)가 전부 단일 classify_grade
  로 합류(곱붕괴 해소). PBO/DSR 과적합 회계 + conviction 승격 + dedup = Stage-2(봇 ON 데이터 후).

## 🏁 Stage-1 갈아엎기 완료 (2026-06-26)
veto-chain → score-ensemble: 활성 fill-path directional/quality hard-veto 를 단일 score_min 관문(classify_grade)
penalty 로 합류. **S4a**(토대 ScorePenaltyLedger+funnel) → **S4b**(zone_aux 품질/adx) → **S4c**(thesis soft, fail-closed)
→ **S4d**(regime_engine). 안전 불변식(kill·심볼·mainnet·RR<1·SL·coord·risk-cap)은 hard cascade 유지. 전 슬라이스
/deep-review order-path S0/S1=0. **남은 건 전부 Stage-2(봇 ON 데이터)**: conviction 관문승격·ADX dedup·penalty IC보정·PBO/DSR.

## 수치 PRIOR (문헌근거 — 직관 하드코딩 금지, 0-A)
IC prior 0.03(범위 0.02~0.05 중앙) · IC 노이즈컷 |IC|<0.02→0 · ρ̄ intra 0.8/cross 0.1 · N_eff=N/(1+(N−1)ρ̄) ·
conviction=|Score|·√BR_eff·mean_IC · shrunk_ic=IC·n/(n+k) · ADX 20/25(Wilder) · 신규팩터 haircut t>3.0(HLZ 2016).
**전부 effective_breadth.py 에 이미 채택됨.** 측정 전 등가중(1/N) 경로 = 문헌 prior.

## 기각(hype) — 채택 안 함
거래수↓=성과↑(과적합) · soft-voting 8~15%↑(ML벤치 OOS 아님) · Aronson 2~3변수 상수(N_eff로 대체) · 외부블로그 정량값
(백테 재현불가) · 복잡 최적가중 즉시(과적합) · full-ML meta-label 즉시(lookahead S0) · conviction sizing 즉시(AUC 0.49).
