# 진입 게이트 아키텍처 재설계 — 0-fill 근본진단 + score-merge 리팩터

> 대표님 지시(2026-06-26): "진입을 AND 게이트로 위험요소 가중하면 한 건도 매매 못 하는데 그렇게 되어
> 있나? 완화 전에 에이전트 띄워 문제파악 → #3(funnel 카운트 로깅) → 자료조사 → 구조 리팩터 설계 → 구현."
> 본 문서 = **① 문제파악** 산출 SSOT (뼈대별 설계문서 도리). 검증 = 다관점 워크플로(6 map + synth +
> 적대 3-lens, 전 렌즈 map_holds=true). 다음 단계(#3~⑤)는 §로드맵.

## 🎯 핵심 진단 (검증됨) — 곱붕괴 가설은 *무대가 틀렸고*, 즉효원인은 따로 있다

대표님의 "AND-체인 곱붕괴 → 체결0" 직관은 **구조적으로 타당**하나, 적대검증이 위치·라벨·현 지배원인 3가지를 정정했다:

### [정정 1] 며칠 0-fill 의 ★즉효 단일원인 = kill_switch active (곱붕괴 아님)
- `data/kill_switch.json`: `active=true, reason=binance_unstable_consecutive_fails_4, mode=entry_only, ts=2026-06-26T09:59:16`.
- 이 1개가 `risk_engine.py:217`(main) + `bot_loops.py:629`(fastpath) 에서 **양 경로 100% 진입 차단**. 곱이
  아무리 높아도 마지막 단일 hard veto 가 전건 차단.
- **생산자 = `exchange_incident_monitor.py:32` `_CONSECUTIVE_FAIL_WARN=3`** → ping 3연속 실패 시 entry_only
  트립(reason `_4`). **코드 주석(:36) 자체가 "testnet WS 1초 끊김(1011 keepalive)에 과민" 자인.**
  → **학교 네트워크 = testnet WS 빈번 끊김 → kill 과민 트립 → 며칠 0-fill 의 직접원인.**
- 안전 불변(정책3) = **유지 필수**. 단 **트립 임계(3→상향) / auto-recover / testnet WS 끊김 분리**는
  안전경계 내 완화 가능(실주문 누수 무관).

### [정정 2] shadow 88%(OBI 46% + rvol 42%)는 ★fill 무관 DEAD loop 오진
- 내 초기 분석(shadow_trades.jsonl 88% 차단)은 **위치 오진**. `bot_scan.py:758-761` **코드 주석이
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
- **kill_switch** in-memory(`risk_engine.py:214`) + disk(`:217`) + fastpath pre-enqueue(`bot_loops.py:629`) — 정책3. (트립 *임계*만 완화, 게이트 자체는 유지)
- **symbol universe**(`risk_engine.py:237`) — 정책2. **broker submit**(`executor.py:840`, mainnet 차단) — 정책1.
- **주문 단일경로** — main·fastpath 둘 다 `maybe_enqueue_scenario→watcher→fire→executor→risk_engine.evaluate_order` 단일 수렴(`risk_engine.py:211`).
- **좌표/SL 무결성**: coord-invalid(`scenario_fire.py:90-101`)·scenario_min_sl floor(`:108-112`)·enqueue RR<1.0(`zone_scenario.py:330` grade_from_rr==poor)·room_sufficient(`:323`) — 음수공간/-EV 진입 방지.
- **파산방지 바닥**: entry requires SL + SL 방향검증(`risk_engine.py:543-545/611`)·per-trade risk cap(`:555`)·liquidation buffer(`:560`)·leverage cap(`:242`)·daily_loss −3%(`:271`)·consecutive_loss≥3(`:273`)·risk_state corrupt fail-closed(`:257`).
- **위생**: duplicate_position_guard(`executor.py:1474`)·entry_reprice live-mark drift(`:529`, 가짜 0분 TP1 학습오염 방지)·news disaster gate(`bot_scan.py:883`/`pipeline.py:623`).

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
| `bot_loops.py:619/629/641/655` | fastpath pre-enqueue: entry_danger·kill·grade_c·orphan·enqueue_success (main vs fastpath 차집합) | `data/funnel_counts.json` |
| signal 엔진 evaluate None 사유 (18엔진) | **[추가]** 후보 미생성 1차 곱붕괴 측정 — 엔진별 conjunctive None 사유 카운터 | `data/funnel_counts.json` |
| `bot_scan.py:766-895` candidate-loop | **신호공급 진단용**(fill 귀속 아님 — DEAD). non-short-circuit 모드로 게이트별 독립 차단율 | (별도, fill-0 진단에 오용 금지) |

---

## 로드맵 (대표님 지정 순서)

1. ✅ **① 문제파악** (본 문서) — 검증 완료(3-lens map_holds).
2. ⬜ **② #3 funnel 카운트 로깅 구현** — 위 7개 위치 계측. risk_engine kill 카운터로 0-fill 직접원인 즉시 검증. (계측 = 거동 무변 = order-path 무위험, but risk/executor 터치 → Codex `/codex-safety` 가벼운 확인)
3. ⬜ **③ 자료조사(SOTA)** — 진입 게이트 아키텍처: veto-chain vs scoring-ensemble, risk-factor 가중합성, conviction sizing. (검색스택 최대동원 → 실코드 0-A 대조)
4. ⬜ **④ 구조 리팩터 설계** — directional/quality hard veto → score 합류(단일 score_min 관문), 안전4종+RR/SL+risk 만 hard 유지. signal-내부 directional veto 추출.
5. ⬜ **⑤ 구현** — 갈아엎기 + Codex(order-path/risk) + pytest.
6. ⬜ **(병행) kill_switch testnet 과민 완화** — `_CONSECUTIVE_FAIL_WARN` 상향 / auto-recover / WS-끊김 분리. 안전경계 내. 봇 네트워크 복구 시 즉시 효과.

> ⚠️ **완화는 #3 계측 데이터로 "어느 게이트가 실제 최다 차단"을 확인한 뒤** — 측정 없이 임계 박기 금지(대표님 도리, shadow 88% 오진이 정확히 그 함정).

## 검증 메타
- 워크플로 `entry-gate-diagnosis`: 6 map(researcher) + synth(xhigh) + 적대 3-lens(누락/오분류/AND-체인). 전 렌즈 **map_holds=true**.
- 적대검증 정정: signal-내부 veto 누락(S1, 본문 반영) · enqueue RR-poor 게이트 추가(S2, funnel #11후) · micro_score 경로 디렉토리 오기(S3, `engine/observe/market_context/micro_score.py`) · regime_engine_gate 강등 S0-safe 확인.
- 미열람: 실데이터 cohort(곱붕괴는 구조 추정, 게이트별 실측 통과율 아님 → #3 후 확정).
