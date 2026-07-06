# Stage 1 잔여 살붙이기 — 순차 루프 계획 (2026-06-22)

> 대표님 지시: "루프로 돌면서 계속 순차적으로 진행 — 어차피 전부 해야 함. 앞에서 기반 다지면서
> 뒤에서 꼬이지 않을 순서로 제대로 정확하게." → Stage 1(이론적 완성) 잔여를 **의존성 순서**로 1슬라이스씩.
> 권위 SSOT = `PHASE_STATUS.md`(5컴포넌트 spine). 본 문서 = 이 루프의 *실행 순서 트래커*. 상세 설계/자료조사
> 누적 = 각 `flow/<layer>/<pkg>.md`(새 파일 남발 금지). 완료 시 PHASE_STATUS spine 갱신.

## 순서 근거 (foundation-first, 뒤가 안 꼬이게)
데이터 흐름 `Observe(①✅③) → Scenario(④) → Manage(⑤) → Learn`. 상류가 하류를 먹이므로 상류부터:
③(SR zone) → ④(scenario 가 zone 소비) → ⑤(manage 가 scenario_type 라우팅). 위생(W5/W6)은 기능 의존
대상 아님 → 비충돌 시점에. **W6(거대함수 분할)은 executor 터치 = kelly 병렬세션 충돌 회피로 맨 뒤.**

## 각 슬라이스 절차 (PHASE_STATUS 작업방식 준수)
자료조사(검색스택 최대동원→실코드 0-A 대조, flow/ 누적) → 구현계획(flow/) → 구현(갈아엎기) →
검수(Codex 영역매칭 슬래시 또는 /deep-review +역할에이전트 ≥2 적대렌즈, S0만 즉시차단) → 보완 → 재검수.
완료 = pytest EXIT=0 + 커밋 + flow/·PHASE_STATUS 갱신 + slice-tree 브리핑.

## 슬라이스 순서 (체크박스)
- ✅ **R1 — ③ 지지저항 직교 family** (검증·lock 완료). **핵심 발견: 직교 family core 는 이미 빌드+배선+
  producer-fed+테스트 완료** — `zone_score.py` 가 `deriv`(liq_proximity, R-4)·`vnode`(hvn_score, R-4b)를
  `fam_q`/`_CONF_FAMILY_WEIGHTS` 에 보유 → `n_fam` 최대 5 → `√br_eff_from_groups` 성장(G3 fix). producer
  `engine_profile.py:618-633` 가 `build_liquidation_density_map(c1h)`→`_liq_levels`→ctx 로 실제 주입(1h 캔들
  ≥51 시 활성=라이브 상시). **갭은 회귀 lock 부재뿐**(기존 confluence 테스트가 struct/value/dyn 만 커버,
  deriv/vnode 미커버) → `test_orthogonal_deriv_vnode_families_grow_confluence` + emit lock 추가. pytest EXIT=0.
  **남은 ③ = 전부 Stage-2/데이터·인프라 게이트**(루프 범위 밖): IC-reweight·등급 AUC(봇 ON, R-6 §6) · I-2
  orderbook-wall(WS 필요) · I-5 Deribit GEX(외부소스) · I-4 shrunk-corr·I-3 Bayesian·I-8 PBO/DSR(R-3 label
  후 §6) · I-6 LVN behavior tag(tier-2 refinement). → ③ Stage-1 완료, 다음 R2.
- ✅ **R2 — ④ STEP4 6-named-scenario 종결** (재평가 완료). **6-named-scenario 전부 구현+배선+테스트 활성**
  (`_TIGHT_SCENARIO_TYPES` 4종: breakout_retest_long·sweep_reclaim_L/S·support_breakdown_short → `_route_scenario_type`
  → `_build_meanreversion(tight)`). **7-상태머신 불요 확정(전 type, 0-A 근거)**: 이벤트 검출(돌파/스윕/리클레임)은
  *엔진이 firing 조건으로 이미 수행*(WyckoffUTAD/Spring=reclaim 검증 후 발화, LiqRecover=liq 트리거) → 시나리오 층
  close-based 재검출 중복 → tight-SL retest 기하만 공급 + MR return-to-level 진입이 정답. 테스트 `test_route_scenario_type`
  외 PASS. **유일 잔여 = reclaim/sweep 좌표공식 정밀화 = Stage 2 데이터**(봇 ON). 문서 reconcile(STEP4 top 정정).
- ✅ **R3 — ⑤ carry observe P2 (종가 사이드카)** — prior 세션 완료(`c03349b`). `invalidated_by_scenario`
  가 intrabar mark 대신 15m 마감 종가(closed_close, mark 폴백) 기준 → wick 과발화 제거. position_monitor
  #3b observe + bot_loops `_closed_close_by_symbol`. 테스트 `test_p2_closed_close_priority_over_mark`(+wick
  회복 케이스) PASS. → 검증 완료.
- ✅ **R4 — ⑤ carry observe P3 (CVD)** — prior 세션 완료(`4ad7bfc`). `would_manage_route` 에 spot-perp CVD
  flow 컨텍스트(cvd_opposes annotation, record-only). 테스트 test_exit_route_prior PASS. → 검증 완료.
- ✅ **R5 — ⑤ carry observe P4 (좌표/archetype)** — prior 세션 완료(`7335a53`). archetype 출구 라우팅
  observer `would_manage_route`(exit_route_prior.py, record-only). 테스트 test_analyze_would_exit_routes PASS. → 검증 완료.
  > R3~R5 = prior 자율세션 구현 완료+테스트 → 본 루프는 검증 closure. ⑤ 남은 carry observe 갭 없음.
- ✅ **R6 — W5 monitor 네이밍 정리** (완료). 조사: `manage/monitor`(=`preset_safety.py` 전략-건강 STOP
  권고모니터, 테스트 10 PASS·flow 문서화됨)는 **유령 아님 — 정당한 별개 관심사**(전략건강 STOP ≠ `manage/manage`
  포지션 생애주기). 네이밍 유사(monitor↔manage)만 혼동 → `engine/manage/monitor/__init__.py` docstring 에
  경계 명시(W5 해소). **통합(봇 monitor_loop 일일 호출)은 관측-안전 후속**(should_run_daily 패턴, data_rollup_loop
  동형) — 봇 ON 시 가치, 현재 OFF·live-loop 배선이라 보류(아래 §통합 후보). 코드 로직 변경 0(docstring만).
- ✅ **R7 — W6 거대함수 분할** (executor order-path 안전추출 완료 + scan/check_and_act doctrine-defer).
  **executor `_execute_signal_locked` 668→505 LOC** — gate 트리오 extract-method(전부 Codex /codex-review
  행동보존 확인·byte-identical·coverage-pin):
  - ✅ over_extension_gate → `_apply_over_extension_gate` (`86b85c0`)
  - ✅ fee_edge_gate → `_apply_fee_edge_gate` (`585d09c`, 순수게이트)
  - ✅ low_vol_entry_gate → `_apply_low_vol_gate` (`dfcde0f`, 게이트순서 보존)
  - **scan(1273)·check_and_act(1068) = doctrine-defer**: PHASE_STATUS W6 가 명시한 "핵심경로 비차단·
    컴포넌트 작업 中 동반 정리"(opportunistic). 고결합 mega-fn 의 standalone 자율 추출은 회귀위험>이득
    (봇 OFF=기능가치 0) → 향후 해당 함수 터치 시 동반 추출. executor(order-path=최고가치)는 이번에 정리 완료.
- ✅ **R8 — multi_tf shadow base_sig style 일관성** (검증·lock 완료). 조사: `shadow_preset_runtime.select_shadow_signal`
  의 `base_sig=max(contributing_signals, key=analysis_score)` → boosted 신호가 **최고 score 기여신호의 trade_style
  을 결정론적 상속**(`_dc.replace` 가 trade_style 미변경). §7 S3 "우연적 style" = 실제로는 *score-deterministic*
  (강한 신호가 entry geometry/style 주도, 순서 무관) + shadow ledger-only(live 아님) → **갭 아님**. 회귀-lock
  테스트 `test_select_shadow_signal_mtf_boosted_inherits_strongest_style`(style 상속 + 순서무관 결정론) 추가. 코드 변경 0.
- 🔶 **R9 — observe/enforce 토글 잔재 sweep** (대표님 도리 2026-06-23: observe 없음, 검증된 방식 다 씀). S4/S5
  외 ~16개 게이트가 observe/enforce 3-state 토글(observe-first 폐기 前 잔재): manage(triple_barrier·adaptive_time_stop·
  pre_tp_trail_defer·tp_downward·pre_tp_giveback·chandelier_stop·partial_exit) · decide/signal(confluence_boost·
  vol_of_vol_gate·trend_reversal) · execute(low_vol_entry_gate·over_extension_gate·zone_entry_quality) · risk(vol_target_sizing·
  regime_engine_gate). **각 게이트 분류 후 정리**: ① 검증설계 → enforce **live 고정**(observe 제거) / ② 진짜 독립무기 →
  단순 on/off(observe 중간상태 제거) / ③ 미검증·placeholder 임계 → 0-A 임계 확정 후 live, 또는 삭제. **게이트별 증분**
  (각: 분류근거 file:line → observe 제거 → 회귀0 + order-path 면 Codex /codex-safety). ⚠️ placeholder 임계 게이트
  (low_vol 등)는 0-A 임계 먼저(직관 박기 금지). ✅ S4/S5 가 이 패턴의 첫 정리(df62ebc).
  - **R9 진행**: ✅confluence_boost(`4f97bf6`, size_mult observe→live) · ✅zone_entry_quality(이미 도리#6 폐기 확인=compliant,
    observe key=directional journal 도리#1) · ✅adaptive_time_stop(observe 제거→enabled live, Codex S0=0, default 거동 보존) ·
    ✅vol_target_sizing(observe→`CRYPTO_VOL_TARGET_SIZING_ENABLED` default ON=live **downside-only**, size-up 별도 opt-in 유지=Q1 안전.
    실제 default 는 observe 였음=의도된 거동변경. Codex xhigh S0/S1=0. confluence 중첩=의도된 보수레이어 수용①) ·
    ✅vol_of_vol_gate(observe→`CRYPTO_VOL_OF_VOL_FREEZE_ENABLED` default ON=live 진입동결, off=rollback.
    실제 default observe(무차단)→ON=의도된 거동변경. 진입전용·exit무관·fail-open. Codex xhigh S0/S1=0,
    S2 보완 3건: signal_block_funnel block_layer 분기·ACTIVATION.md·conftest ENGINES 격리. allowlist 완전성=cohort defer) ·
    ✅regime_engine_gate(observe→`CRYPTO_REGIME_ENGINE_GATE_ENABLED` default ON=live 억제, off=rollback.
    ADX×vol_state, side 미사용=품질게이트 enforce 적합. ADX 20/25=Wilder 0-A. legacy wrapper(decide)+executor+
    funnel stage_order 정합. Codex xhigh S0/S1=0, S2 보완: ACTIVATION.md·funnel·귀속편향문서(trend셋 vol_of_vol 중첩=first-block-wins, 이중차단 아님). _GATES 전부 졸업) ·
    ✅tp_downward(observe→`CRYPTO_TP_DOWNWARD_ENABLED` default ON=live TP하향, off=rollback. EXHAUSTION 조기익절,
    RUNNER 보호+SL-이익측 가드=검증설계. TP만 수정(SL불변·no-retreat무관·주문아님). pure fn 불변, 동적 wrapper 자동.
    governance 키 없음. conftest 격리. Codex xhigh /codex-safety S0/S1=0, S2 보완: _env_float finite 가드+stale docstring) ·
    ✅pre_tp_giveback(이중플래그 is_enabled+mode → MODE 폐기, `CRYPTO_PRE_TP_MFE_GIVEBACK_ENABLED` default ON=live SL-ratchet 익절잠금.
    독립무기(b). 임계=0-A 합의 디폴트(half-MFE-lock·50%되돌림·fee floor), cohort=Stage2. no-retreat+crossed-stop+fee 가드 불변.
    pure fn is_enabled 의존이라 conftest 격리 없음(monitor 미트리거). Codex xhigh /codex-safety S0/S1=0, S2/S3 보완: placeholder→0-A 주석+stale docstring) ·
    ✅pre_tp_trail_defer(mode→`CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED` default ON. **단순토글 아닌 SL경로 재배선**:
    enforce 미배선이었음 → defer 를 트레일 前으로 이동, RUNNER 면 ATR-트레일 tighten skip(러너 room). defer=tighten 생략이지
    SL 후퇴 아님(no-retreat 무관). 임계=ATS 동일 0-A. Codex xhigh /codex-safety S0=0, **S1 accepted**: giveback(R9-7)와
    0.3~0.5R 중첩=의도된 계층보호(trail skip+profit lock, 둘 다 no-retreat SL↑=안전증가) 문서화, cohort 검증=Stage2) ·
    ✅over_extension_gate(**특이=데이터-반증**: enforce 가 net-R cohort 로 반증됨[block=least-bad·ext↑→net-R↑].
    검증설계 아님 → 도리대로 mode 폐기 + is_enabled **default OFF(반증 비활성무기 opt-in)**, 삭제 아님(2-factor 레짐-의존 보존).
    executor/thesis D7 둘 다 is_enabled 게이팅(default dormant=veto 없음, 기존 observe와 동일). journal observe→over_extension.
    analyzer 신규+레거시 호환. Codex xhigh /codex-safety S0/S1=0, S2/S3 보완: analyzer action키+docstring) ·
    ✅low_vol_entry_gate(IMP-357, mode→`CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED` default ON=live block/size_down.
    저변동 fee-drag=확인된 손실원(over_ext 반대=검증설계). 임계 cost_r 0.35/0.22=fee-economics 0-A(비용 1R의 35%↑=현실 WR/RR 대부분 -EV).
    진입전용·exit무관. conftest 전역격리(test_imp357 자체 ON). Codex xhigh /codex-safety S0/S1=0, S2/S3 보완: "WR무관" 과장 정정+stale주석) ·
    ✅trend_reversal(orchestrator AI-native: 이중플래그 enabled+MODE → MODE 폐기, `CRYPTO_TREND_REVERSAL_ENABLED` default ON 에
    분류+journal+트리거 emit 통합. trend_reversal.py=순수 결정론 분류기(토글 없음·lookahead-guard) 무변경. 트리거=LLM 리뷰 유발이지
    강제청산 아님(safety clamp). 대표님 /goal "단기전환 단타주의"=설계의도. Codex xhigh /codex-safety S0/S1=0(직접주문X·lookahead X·
    kill우회X·학습오염X), S3 보완: min_emit_sec 0-clamp) ·
    ✅triple_barrier/partial_exit/chandelier_stop — 메인 게이트(is_enabled)는 이미 on/off clean. R9 잔재=AB-0027 D6
    exit_vol 적응 3종(chandelier mult/partial pct/max_hold)의 mode 토글. **방향 미검증**(elevated 평균회귀 vs noise-stop
    상충, panic 연장 치명) → 검증설계 아님 → mode 폐기 + `CRYPTO_EXIT_VOL_*_ENABLED` **default OFF(비활성무기 opt-in)**.
    off/observe 둘 다 base 였으므로 default OFF=거동 byte-identical. 하드클램프([1,4]/[0.1,0.99]/panic≤1.0)·no-retreat·
    downside-only 2층 불변. governance/activation/conftest/테스트4 정합. Codex xhigh /codex-safety S0/S1=0.

    ### ✅ R9 전체 완료 (2026-06-23) — observe/enforce 토글 13개 게이트 sweep 종료
    검증설계 live(confluence·zone_entry·adaptive_time_stop·vol_target·vol_of_vol·regime_engine·tp_downward·
    pre_tp_giveback·pre_tp_trail_defer·low_vol·trend_reversal) + 데이터-반증/미검증 비활성무기(over_extension·D6 exit_vol 3종).
    전 게이트 Codex xhigh /codex-safety|quant S0/S1=0. observe 중간상태 전면 제거(대표님 도리). 성능 cohort=Stage 2(봇 ON).

## GATED (대표님 승인 영역 — 2026-06-23 "각각 최고 진행법 브리핑+진행" 지시)
- ✅ **W3 entry_params — 설계결정 종결: RETIRE**(대표님 게이트 승인). entry 좌표 SSOT = zone-scenario
  구조좌표. LLM entry-override 부활 안 함(B5 FOMO-치료 재유입·fire-coord S0·오귀속 회피). LLM=진입후 관리만.
  bot_app/scan.py:1338 에 결정 명문화(dead 호출은 무해·telemetry 가시화로 잔존). 코드 로직 변경 0.
- 🔶 **⑤ enforce — S3 완료·S4/S5 잔여**: S3(구조 TP target enforce)=이미 live(dynamic_tp_reanchor.py:162,
  structural_exit_target ratchet). **S4(thesis 무효화→실청산)·S5(구조 SL enforce)=observe-only(#3b)·미enforce.**
  ⚠️ 실청산 order-path + [[feedback_early_exit_opportunity_cost]](조기컷=봇 #1 실패모드) → 보수적 진행:
  - ✅ **S4 완료 `3ccafc1`→`df62ebc`**: thesis 무효화 → reduce_only 전량청산. **observe 토글 제거 → 검증설계=live
    고정(df62ebc, 대표님 도리 교정).** Codex /codex-safety xhigh S0=0. ⭐ enforce 는 **종가확인(closed_close) 필수**
    (require_closed_close, mark/wick 단발 청산 차단=조기컷 방지). MSS flip 무효화는 가격독립 유지. _close_full=
    reduce_only+risk gate+kill_switch 경유(주문 단일경로 불변). THESIS_INVALIDATED taxonomy 추가.
  - ✅ **S5 완료 `5985036`→`df62ebc`**(GPT+Codex 교차검수): 구조 SL backstop = structural_invalidation ∓ buffer×ATR →
    set_stop_loss(no-retreat) 경유. S4 직후·SL-hit 前. **observe 토글 제거 → live 고정(df62ebc).** buffer 0.5×ATR
    (env 키=Stage2 cohort 0.5/0.75/1.0 튜닝용). GPT 독립검수(S4 보완 catastrophe·buffer 너머·no-retreat) + Codex
    /codex-safety xhigh S0=0(S2 2건 수정). 설계 SSOT=S5_STRUCTURAL_SL_ENFORCE_SPEC.md.
  > ⚠️ **observe 토글 제거(df62ebc, 대표님 도리)**: observe/enforce mode = 매매방식 두 시스템 공존 = observe-first
  > 위반. 검증설계는 live 고정(observe 없음, 검증된 방식은 다 씀). 근본원인=GPT 검수 'observe 기본' 권고 휩쓸림
  > → GPT=알고리즘 아이디어만, 프로세스는 우리 도리로 거름([[feedback_observe_first_abolished]] 재발사례 2026-06-23).

## 진행 로그
- 2026-06-22: 계획 수립. style-separation 캠페인 완료(S1~S5, kelly 는 병렬세션). 다음 = R1.
- 2026-06-23: **R1~R8 전부 완료(비-GATED Stage-1 잔여 소진).** R1 ③직교family(검증+lock)·R2 ④STEP4
  종결(상태머신 불요 확정)·R3~R5 ⑤carry observe(prior 세션 검증closure)·R6 W5 네이밍·R7 W6 executor
  정리(668→505)+scan/check_and_act doctrine-defer·R8 multi_tf shadow(검증+lock). 다수 "이미 구현됨→정직
  검증+lock+문서화"로 닫음(R7 만 실 리팩터 3추출). **남은 건 GATED 2건뿐**(⑤ S4/S5 실청산 enforce·W3
  entry_params) → 대표님 승인 대기. 루프 종료.
