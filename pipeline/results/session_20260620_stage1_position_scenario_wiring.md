# Session — Stage 1 뼈대: ⑤-S0a (Position.scenario_type carry)

> 2026-06-20 /goal "stage1 뼈대작업 완성 진행". 첫 키스톤 슬라이스 ⑤-S0a 완성(슬라이스 절차: 자료조사→구현계획→구현→검수).

## Priority Snapshot
- ✅ **⑤-S0a 완료** — `scenario_type` 을 진입 시 ZoneScenario→OrderRequest→Position 까지 carry(record-only, observe-safe, 동작 불변). 12사이트.
- ✅ **검수 통과** — pytest 전체 PASS(회귀 0)·py_compile·safety_invariant_check PASS·**Codex xhigh 독립 안전감사 S0/S1/S2/S3 = 0**.
- ✅ **자료조사(검색스택)** — Exa+GitHub 로 시나리오별 출구 라우팅 이론 7출처 확보 → ⑤ 설계 강력 지지 + novelty 5건, flow doc fold.
- ➡️ **다음** = ⑤-S1(scenario_type별 무효화 predicate, 첫 소비자, observe-journal). S3~S5 enforce = 대표님+Codex 게이트(Codex 일몰 ~6/23 전 front-load).

## Work goal
Stage 1 뼈대 — ⑤ 포지션관리(현 코드 0줄, dead-on-arrival)를 단일경로에 연결. 이번 턴 = 키스톤 ⑤-S0a(Position.scenario_type carry 토대, S1~S5 선결).

## 자료조사 (Understand workflow wf_551e9515, 3 에이전트)
- **코드 매핑**: scenario_type 은 이미 producer(ZoneScenario, types.py:54·zone_scenario.py:338)에 존재하나 OrderRequest→Position carry 체인 부재. structural_* 4필드와 동일 9사이트 패턴. engine/manage 소비 0(dead-on-arrival 확정).
- **외부 자료조사(검색스택)**: stop-edge 비대칭(MR/fade vs trend)·setup별 stop·무효화=구조 boundary(시차 EV 30-50% 잠식)·sweep-reclaim 출구·freqtrade enter_tag→custom_exit(우리 carry→소비 작동 레퍼런스)·time-stop=thesis deadline·최적정지 이론. 전부 flow/manage/monitor.md §자료조사 fold. (전부 가설, prior로만.)

## 구현 (⑤-S0a, 12사이트)
- `engine/execute/execution/base.py`: OrderRequest + Position dataclass 에 `scenario_type: str = ""`(scenario_basis 형제).
- `executor.py:945`: `dataclasses.replace(... scenario_type=str(getattr(_scn,"scenario_type","") or ""))`.
- `binance_virtual.py`: Position 첫진입 생성 2곳(2444·2492)·persist(835)·restore 2곳(1066·1131).
- `paper_broker.py`: Position 첫진입 생성 2곳(364·407)·persist(516)·restore(603).
- **제외(의도)**: add-on/pyramid 분기·side-drift rebuild·orphan adopt 사이트(structural_* 와 동일하게 첫 진입만 라벨 carry).
- **observe-safe**: 소비자 0(default ""), 신규 GET/order/sign 경로 0, 동작 불변.

## Changed files
- engine/execute/execution/base.py, executor.py, binance_virtual.py, paper_broker.py (코드)
- flow/manage/monitor.md(§5 완료 + §6 자료조사·아이디어 fold), pipeline/improvements/PHASE_STATUS.md(spine ⑤ 🟡 S0a, W2 일부진행)

## Tests run and result
- `python3 -m pytest tests/ -q` → **PASS (100%, 신규 실패 0)**
- `python3 -m py_compile` 4파일 → OK
- `python3 scripts/safety_invariant_check.py --paths <4파일>` → PASS
- **Codex xhigh /codex-safety (독립 2차 모델, broker_adapter codex_required front-load)** → 5불변식 OK, **accepted S0/S1 = 0**: ①실거래누수 0(testnet 단일 URL, endpoint 변경無) ②observe-safe(engine/manage·engine/risk scenario_type 0건, persist read만) ③carry 사이트 정확(structural_* 동일집합, add-on/rebuild 제외) ④disk 하위호환(persist키=restore키, get default "") ⑤부작용 0(__post_init__ 미접촉, no-retreat diff 밖). Codex 자체 compile+인스턴스 생성('')+legacy restore('') 검증.

## Phase impact
PHASE_STATUS spine ⑤ = 🔴 DOC-ONLY → 🟡 S0a 착수. W2(dead-on-arrival) = carry wired, 소비자 S1 대기. Stage 1 진행 중.

## 다음 슬라이스 (순서)
1. **⑤-S1** scenario_type별 무효화 predicate — position_monitor.py:415-445 #3b would_thesis_exit 확장(첫 소비자, observe-journal). position_thesis.py:36 invalidated_by_mss 옆 신규 함수. **자율 가능**(observe).
2. **⑤-S2** LLM PositionSnapshot 주입 — schemas.py:104 + orchestrator.py:980(populate), context_builder 자동 렌더. /codex-review.
3. **⑤-S3/S4/S5** TP/무효화/SL enforce — codex_required 최고위험 = **대표님+Codex 게이트**(Codex 일몰 전 front-load 권장).
4. 병행 Stage 1: W1(WS-scalp fire 재배선, order_execution), W3(entry_params dead-link), W5/W6(위생).

## 커밋
- `f5cc16d feat(manage): ⑤-S0a — scenario_type carry`
- `bba361e docs: skeleton-first 워크플로 전면 재정렬 + 자료조사/검수 스택 + /goal 보강`
- (⑤-S1) feat(manage): ⑤-S1 — scenario_type별 무효화 predicate (아래)

---

## ⑤-S1 — scenario_type별 무효화 predicate (첫 소비자, observe-journal)

**구현**: `engine/observe/analysis/position_thesis.py` 신규 `invalidated_by_scenario(side, scenario_type, mark, structural_invalidation, mss_4h)` — (a)4H MSS flip(invalidated_by_mss SSOT 재사용) + (b)mark 가 structural_invalidation(ZoneScenario.structural_sl, S0a carry) 너머 = `structural_boundary_lost` + scenario 라벨. `engine/manage/manage/position_monitor.py` #3b 가 Position.scenario_type(**S0a carry 첫 소비자**)+structural_invalidation 소비해 would_thesis_exit journal 기록. **observe-only(실청산 0, _close_full 미호출)**.

**검증**: pytest 전체 EXIT=0 · 신규 6 단위테스트(tests/test_position_thesis.py) · py_compile · safety_invariant_check PASS · **Codex xhigh S0=0**(observe-safe·lookahead 없음·부호 정확·MSS SSOT 보존). **보완 3건 반영**(검수→보완→검수): ①docstring 계약 명확화 ②dedup 주석 정확화(사유 시그니처당 1회) ③journal safe-float(corrupt struct_inval robustness).

**Changed**: position_thesis.py·position_monitor.py·tests/test_position_thesis.py(코드) + flow/manage/monitor.md·PHASE_STATUS.md(docs).

**Phase**: W2(dead-on-arrival) = 🟢 봉합 시작(시나리오가 Position 에서 더 이상 죽지 않음). ⑤ spine = S0a+S1.

**다음**: ⑤-S2(LLM PositionSnapshot 주입, schemas.py:104+orchestrator.py:980, /codex-review) → S3~S5 enforce(대표님+Codex 게이트, Codex 일몰 전 front-load). 병행 W1(WS-scalp fire)·W3(entry_params).

⚠️ structural_boundary 는 mark 기준 observe(intrabar) → enforce(S4)는 종가확인 필요.

---

## ⑤-S2 — LLM PositionSnapshot 에 시나리오 주입

**구현**: `engine/learn/ai_native/schemas.py` PositionSnapshot(frozen)에 `scenario_type`/`structural_exit_target`/`structural_invalidation` 신규 필드(전부 default → 기존 6 생성처 하위호환). `orchestrator.py:980` populate(getattr(position,…) = **S0a carry 소비**). 렌더 = `context_builder._serialize_dataclass(req.position)`→POSITION 블록 자동(full+compact). LLM 동적관리가 진입 시나리오 보고 추론. **신규 액션경로 0**(enum/sanitize/ActionExecutor/risk gate 불변).

**검증**: pytest 전체 EXIT=0·신규 2테스트(기본값 하위호환 + 렌더)·py_compile·safety_invariant PASS. **Codex xhigh S0/S1=0**. **보완 1건**: 빈 `scenario_type=""`이 YAML null 로 렌더 → `_scalar` 빈문자열 `""` 보존(공유 직렬화 SSOT, 전체 회귀 무파급) + roundtrip 테스트.

**Changed**: schemas.py·orchestrator.py·context_builder.py(코드) + tests/test_imp200_schemas.py·test_context_builder_scalar.py(테스트) + flow/manage/monitor.md·PHASE_STATUS.md(docs).

**Phase**: ⑤ spine = S0a+S1+S2. **W2(dead-on-arrival) = 🟢 봉합**(시나리오가 진입→관리[observe #3b + LLM 입력] 흐름). 남음 = S3~S5 enforce(실청산, 대표님+Codex 게이트).

---

## ⑤-S3 — TP enforce (첫 enforce, 대표님 승인)

**구현**: 기존 `apply_dynamic_tp2_reanchor`(IMP-301, dynamic_tp_reanchor.py)에 `structural_exit_target`(ZoneScenario.tp, S0a carry) 통합 — ATR offset candidate 보다 구조목표가 더 바깥이면 그 구조목표까지 TP2 확장. **이중구현 회피**(새 TP 경로 0, 기존 reanchor 게이트·ratchet-only 불변식 전부 재사용). SL 무관(TP2 만 mutate), 구조목표 너머 안 감, give-back=Chandelier(required gate).

**검증**: pytest 전체 EXIT=0·신규 6테스트·py_compile·safety_invariant PASS. **Codex xhigh S0/S1=0**(ratchet-only·SL 무관·lookahead 없음·게이트 무손상·누수 0 — 첫 enforce 안전 확인). **보완 2건**: structural `math.isfinite()&>0` 가드(inf→TP2 방어), 문구 정정.

**Changed**: engine/manage/manage/dynamic_tp_reanchor.py(코드) + tests/test_dynamic_tp_reanchor.py + flow/manage/monitor.md·PHASE_STATUS.md(docs).

**Phase**: ⑤ spine = S0a+S1+S2+**S3(TP enforce)**. observe→enforce 첫 전환. 남음 = S4(무효화 청산, liquidation_logic)·S5(구조 SL, stop_loss_logic) = 대표님+Codex 게이트(최고위험).

---

## W3 — entry_params dead-link: 조사 결과 = 미배선 유지(설계결정 필요)

대표님 선택(W1/W3/W6)에 따라 W3 착수 → **Codex front-load 검수가 S1 적발 → revert**.

**발견(실코드 검증)**: `link_entry_params_to_trade`(entry_parameter_policy.py:470)는 호출부 0(dead). 재배선 시도 중 *더 깊은 사실* 확정 —
- enqueue 는 `build_entry_decision`(bot_scan.py:690)에서 LLM entry_params 적용(bot_scan.py:1293)보다 **먼저** 일어남.
- fire signal 은 `scenario_fire.py:84` 가 **zone 구조좌표(sl/tp)로 새로 생성** → LLM 조정 SL/TP 미사용.
- ∴ **LLM entry_params 는 B5 fire 경로에서 architecturally dead**(조정값이 실 체결에 안 쓰임). 링크하면 *안 쓰인 결정을 체결에 오귀속* = learning_loop **S1**(attribution 오염, Codex xhigh 적발).

**조치**: W3 링크 wiring revert(pipeline.py·test 원복, diff 0). bot_scan.py:1311 주석을 발견 기록으로 갱신. **게이트 준수: 채택 S1 → 미배선 유지**(오염 커밋 회피 — Codex front-load 가치 입증).

**부활 = 설계결정(대표님 게이트)**: ①LLM entry_params 조정을 enqueue *전* 적용 + ZoneScenario 에 carry(조정 SL/TP 가 fire 에 반영) → 그 후 링크 의미 생김. 또는 ②zone-scenario 구조 SL/TP 로 대체 확정하고 entry_params LLM 기능 은퇴. **둘 다 order-path 설계 변경이라 대표님 결정 필요.**

**Changed**: bot_scan.py(주석=발견 기록)·PHASE_STATUS.md(W3 행)·세션결과. (pipeline.py·test=원복.)

---

## W1 — WS-scalp fire 재배선 (단일경로 합류)

**구현**: bot_loops.py `_ws_kline_consumer` 의 dead-end(`continue`)를 REST scan(bot_scan.py:688-707)과 동일한 `build_entry_decision(signal, mtf_sigs, ws_snap, regime=tag_regime)`(내부 maybe_enqueue_scenario) + decision_id 전파로 교체. scalp 이 scenario_queue 에 적재 → scenario watcher 가 zone 좌표 fire(즉시진입 폐기 유지). ws_snap=full 스냅샷(REST snap+최신 1m)이라 zone 빌드 가능.

**검증**: pytest 전체 EXIT=0·신규 1 contract 테스트·py_compile·safety_invariant PASS. **Codex xhigh S0/S1=0**(즉시발주/누수 0·risk gate·kill_switch 통과·duplicate_guard 중복차단·blocking 게이트 enqueue 전 continue). **보완 1건(Codex S2)**: ws_snap.mark_price 가 REST stale → 최신 1m close 로 갱신(build_zone_scenario S/R·born_pct 가 WS 시점 기준).

**Changed**: bot_loops.py(코드) + tests/test_p8_bot_loops_contract.py + PHASE_STATUS.md·세션결과.

**Phase**: W1 봉합 → **Stage 1 단일경로 배선 완성**(⑤ S0a~S3 + W1 scalp 합류 + W2 봉합 + W3 resolved). 잔여 = W6(거대함수 위생·자율)·③ family 정교화(데이터 Stage 2)·⑤ S4/S5 enforce(봇 ON 게이트). **scalp-via-zone 발화율은 봇 ON 후 관측**(Stage 2).
