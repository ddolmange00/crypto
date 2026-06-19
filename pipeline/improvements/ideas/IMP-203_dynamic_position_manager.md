# IMP-203 — DynamicPositionManager (핵심)

> Phase 7-4 (Phase 4, 3주). ⭐ 진입보다 100배 중요한 포지션 관리.
> SSOT 상위: [IMP-200_AI_NATIVE_CORE.md](../IMP-200_AI_NATIVE_CORE.md)

## 책임

진입 후 매 틱/봉 트리거 점수 → 임계 통과 시 **Dual LLM 합의** → 액션 실행.
사람이 못 하는 24/7 정밀 관리.

## 3 Sprint 분할

### Sprint 4-A — TriggerScorer (1주)

`engine/learn/ai_native/trigger_scorer.py`

- 트리거 이벤트 수집기 (변동성/모멘텀/시그널/호가/R-mile/이벤트/시간)
- MarketContext.trigger_weights 동적 가중치 적용
- 임계: 점수 ≥60 → LLM 호출, ≥100 → 즉시발동 (쿨다운 무시)
- 동일 포지션 쿨다운 30초

테스트 30+ — 트리거 케이스별 점수 계산.

### Sprint 4-B — ContextBuilder + LLMReviewer (1주)

`engine/learn/ai_native/context_builder.py`, `llm_reviewer.py`

- `LLMReviewRequest` 구조화 prompt 생성 (YAML in markdown 형태)
- Dual LLM 호출 (qwen2.5:7b + deepseek-r1:7b 병렬)
- 합의 로직:
  - 액션 일치 + confidence 평균 ≥ 0.6 → 실행
  - 불일치 → 보수 액션 (HOLD or TIGHTEN_SL)
  - 둘 다 타임아웃 → 캐시 또는 fallback
- L1~L3 안전망 (schema / sanity / timeout)
- 응답 캐싱 + 히스토리 저장

### Sprint 4-C — ActionExecutor + 통합 (1주)

`engine/learn/ai_native/action_executor.py`

- 10종 액션 → broker/position 매핑
  - HOLD: no-op
  - ADD_PARTIAL: pyramiding 발주
  - TIGHTEN_SL / TRAIL_LOOSE / TRAIL_TIGHT: SL 갱신
  - PARTIAL_EXIT: reduce_only 부분청산
  - FULL_EXIT: 전체청산
  - EXTEND_HORIZON: 페르소나 SWING 승급 + TP 확장
  - DOWNGRADE_HORIZON: 페르소나 SCALP 강등 + 가까운 TP
  - HEDGE_SMALL: 역방향 소량 발주
- position_monitor.py hook 추가 (기존 정적 룰 옆에)
- 활성 시 IMP-061(BE-R) / IMP-088(pyramiding 정적 트리거) hook 무력화 옵션

## 검증

- shadow 1주 (LLM 결정만 로그)
- paper 실행 1주 (소액)
- 지표: 평균 R-multiple / 추매 성공률 / 단타→스윙 전환 효과 / LLM 호출 빈도(시간당 5~15회 적정)
- L4 kill-switch는 항상 위에 둠

---

## 구현 상태

### ✅ Sprint 4-A — TriggerScorer (2026-05-24, default OFF)

**신규 파일**: `engine/learn/ai_native/trigger_scorer.py`

**구성요소**:
- `TriggerEvent(name, detail, intensity)` — frozen dataclass, 이벤트 단위
- `_BASE_WEIGHTS` 16종 — atr_spike(30) / volume_spike(25) / oi_spike(20) / rsi_extreme(15) / ema_cross(15) / macd_divergence(10) / same_dir_signal(25) / opposite_signal(35) / large_liquidation(30) / obi_flip(25) / r_milestone_win(15) / r_milestone_loss(20) / fomc_close(25) / btc_dom_flip(20) / heartbeat_10m(10) / heartbeat_30m(25)
- `compute_score(events, ctx)` — `base × dyn_ctx_weight × intensity` 합산, clamp 0~200. dyn_weight clamp 0~2.0 / intensity clamp 0~2.0
- `TriggerCooldown(cooldown_sec)` — thread-safe (symbol, side) 키 쿨다운. `is_blocked` / `mark_fired` / `reset` / `reset_all`
- `TriggerScorer.evaluate(symbol, side, events, ctx, now, mark_on_fire)` → `TriggerDecision(score, threshold, should_call_llm, immediate, contributing, cooldown_blocked, reason)`
- 즉시발동(≥100) 은 쿨다운 무시. 일반 임계(≥60) 는 쿨다운 체크.
- 발동 시 자동 쿨다운 마킹 (`mark_on_fire=True` default)

**환경변수**:
- `CRYPTO_AINC_TRIGGER_THRESHOLD` (default 60)
- `CRYPTO_AINC_TRIGGER_IMMEDIATE` (default 100)
- `CRYPTO_AINC_TRIGGER_COOLDOWN_SEC` (default 30)

**테스트** (`tests/test_imp203_trigger_scorer.py`) — **30 PASS**:
- env 토글(3) / base_weight 알려진+모름(2) / compute_score 0개/단일/합산/intensity clamp/ctx 가중치 boost+dampen+clamp/unknown skip/max clamp 200 (11) / TriggerCooldown 미발동/발동/5초/31초/symbol 분리/reset/reset_all (6) / Scorer evaluate 미달/통과/즉시발동/쿨다운/마킹/no-mark/ctx 가중치/contributing list/side 분리/zero (10)

**통합**: 미통합 — Sprint 4-B 의 LLMReviewer 가 이걸 입력으로 받을 예정. 현재는 모듈 단독.

### ✅ Sprint 4-B — ContextBuilder + LLMReviewer Dual 합의 (2026-05-24, default OFF)

**신규 파일**

- `engine/learn/ai_native/context_builder.py` — `LLMReviewRequest` → 구조화 prompt(YAML-style 본문 + JSON 응답 스키마 강제) + `parse_response(json, meta)` → `LLMReviewResponse` (action ∈ ACTIONS 검증, confidence/next_review clamp, NaN/inf 거부, params dict 보장).
- `engine/learn/ai_native/llm_reviewer.py` — Dual LLM 합의 모듈.
  - `dual_review(req)` — qwen2.5:7b + llama3.1:8b 병렬 호출(threading) → `_consensus_from_pair`.
  - 합의 매트릭스:
    | 케이스 | 처리 |
    |---|---|
    | 둘 다 응답 + 액션 일치 + avg(confidence) ≥ MIN_AGREE_CONF (0.6) | `_pick_safer_params` 적용 후 실행 (fallback=False) |
    | 둘 다 응답 + 불일치 | HOLD fallback (단, env `CRYPTO_AINC_DISAGREE_ACTION=TIGHTEN_SL` 시 한쪽 TIGHTEN_SL 있으면 채택) |
    | 한쪽만 응답 | 그 모델 단독 진행, fallback=True 마킹 |
    | 둘 다 실패 | HOLD fallback (`llm_dual_fail` 플래그) |
  - `_pick_safer_params(a, b)`: ADD_PARTIAL→작은 ratio / PARTIAL_EXIT→큰 ratio / HEDGE_SMALL→작은 ratio
  - `sanitize_response(resp, position, constraints)` — **L2 sanity 안전망**:
    - LONG: `new_sl < position.sl` → 후퇴 거부, TIGHTEN_SL이면 HOLD로 강등
    - SHORT: `new_sl > position.sl` → 동일
    - `max_sl_pct` 초과 SL 거리 거부
    - ADD_PARTIAL `addon_qty_ratio` 누적 cap (`max_addon_qty_mult × initial_qty`) — 초과분 자동 절단 또는 HOLD
    - PARTIAL_EXIT `exit_ratio` 0~1 clamp, 0 → HOLD
    - HEDGE_SMALL `hedge_qty_ratio` 0~0.5 cap
    - `new_tp1/new_tp2` `max_tp_distance_pct` 거리 cap

**환경변수**

- `CRYPTO_AINC_MIN_AGREE_CONF` (default 0.6)
- `CRYPTO_AINC_DISAGREE_ACTION` (default HOLD / TIGHTEN_SL 등 ACTIONS 중)

**테스트** (`tests/test_imp203_llm_reviewer.py`) — **36 PASS**:
- env 토글 / parse_response (5 — unknown action / confidence clamp / NaN+inf / next_review clamp / params type) / build_prompt 섹션·triggers·actions(3) / sanitize SL retreat LONG/SHORT/distance/valid(4) / addon cap capped+full block(2) / exit clamp+zero(2) / hedge cap(1) / TP distance(1) / consensus agree+disagree+low conf+a only+b only+both fail+TIGHTEN_SL safer(7) / pick_safer addon+exit+hedge(3) / dual_review threading mock agree+one-fail+both-fail(3)

**통합**: 미통합 — Sprint 4-C(ActionExecutor + position_monitor) 에서 본 모듈 활용 예정.

### ✅ Sprint 4-C — ActionExecutor (2026-05-24, default OFF)

**신규 파일**: `engine/learn/ai_native/action_executor.py`

**핵심 구성**:
- `ActionExecutor(broker, counter, notifier, kill_switch_check)` — LLM 결정 → broker 매핑
- `execute(response, position)` 진입점 — kill_switch 사전 체크 → dry_run 분기 → dispatch
- `_dispatch` 10종 액션 분기:
  - **non-broker**: HOLD(no-op), TIGHTEN_SL(position.stop_loss 수정), TRAIL_LOOSE/TIGHT(trail_atr_mult attr), EXTEND_HORIZON(tp2 + trade_style=swing), DOWNGRADE_HORIZON(tp1 + scalp)
  - **broker 발주**: ADD_PARTIAL(BUY/SELL × addon_qty_ratio × initial_qty) / PARTIAL_EXIT(reduce_only, exit_ratio × qty) / FULL_EXIT(reduce_only, full qty) / HEDGE_SMALL(opposite side, hedge_qty_ratio × qty, reduce_only=False)
- `ActionCounter` — 액션별 누적 카운트, thread-safe (텔레그램 `/ai_status` 출력용)
- `append_journal(entry)` — `data/ai_native_actions.jsonl` 라인 append (자가진화 데이터원)
- `ActionResult` 반환 → 다음 LLMReviewRequest.history 입력 (피드백 루프)

**안전망**:
- **L4 kill-switch 사전 체크** — ADD/HEDGE → `should_block_entry`, PARTIAL_EXIT/FULL_EXIT → `should_block_exit`. HOLD/TIGHTEN_SL/TRAIL 등은 무관.
- **dry_run 모드** — `CRYPTO_AINC_DRY_RUN=1` 시 broker 호출 X, journal+counter만 — shadow 운영 필수.
- **broker 예외 fail-soft** — 예외 전파 X, ActionResult.success=False + reason 로그
- **journal 쓰기 실패** fail-soft — 거래 멈춤 X

**환경변수**:
- `CRYPTO_AINC_DRY_RUN` (default 0)
- `CRYPTO_AINC_ACTION_JOURNAL` (default `data/ai_native_actions.jsonl`)
- (통합 시점) `CRYPTO_AINC_POSITION_MGR_HOOK` (default 0, stub 자리표시 활성용)

**테스트** (`tests/test_imp203_action_executor.py`) — **26 PASS**:
- env(3) / Counter inc executed+skipped+reset(3) / HOLD noop(1) / TIGHTEN_SL update+missing(2) / EXTEND+DOWNGRADE horizon(2) / TRAIL(1) / ADD_PARTIAL LONG+SHORT+zero(3) / PARTIAL_EXIT(1) / FULL_EXIT(1) / HEDGE_SMALL(1) / dry_run(1) / kill_switch blocks entry+allows hold(2) / broker reject+raises(2) / journal records+fail soft(2) / fallback journaled(1)

**position_monitor.py stub**: `check_and_act()` 진입 부분에 자리표시 hook 만 추가됨 (env `CRYPTO_AI_NATIVE_ENABLED && CRYPTO_AINC_POSITION_MGR_HOOK=1` 시 debug 로그만 출력, 실 호출 X). 본격 통합은 [IMP-208](./IMP-208_bot_orchestrator_integration.md) 에서 진행.

### 다음 단계 분배 (Sprint 4-C 진행 중 발생)

| 아이디어 | 분배 |
|---|---|
| bot.py orchestrator 본격 통합 (5분 worker / 트리거 매 봉 / Dual 호출) | **IMP-208** (신규) |
| `/ai_status` 텔레그램 노출 | **IMP-207** |
| 액션별 expectancy 학습 → trigger/weapon weight 자가진화 | **IMP-205** |
| Nightly LLM 액션 vs 정적 룰 백테스트 | **IMP-096** (Phase 6-F) |
| WS 이벤트 즉시 트리거 발동 (millisecond 반응) | **IMP-070** 흡수 |
