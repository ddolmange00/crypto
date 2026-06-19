# CRYPTO_PROJECT — 컴포넌트 업그레이드 마스터 (SSOT)

> 작성 2026-06-19. **목적 = 흩어진 계획·설계 문서 20+를 하나로 통합한 업그레이드 캠페인 SSOT.**
> 대표님 지시(2026-06-19): "계획만 세워둔 파일이 너무 많으니 하나로 모으고 지저분한 파일 삭제."
> 전제: P1~P8+P7 **7계층 뼈대 정리 완료**(`docs/architecture/ARCHITECTURE_MAP_2026-06-17.md`), 봇 OFF(06-17 fresh start).
> 다음 = 깨끗한 뼈대 위에서 **각 컴포넌트를 하나씩 자료조사+보완설계+구현**으로 업그레이드.
>
> **권위 관계**: 현황 SSOT=`PHASE_STATUS.md`(활성 Phase) · 뼈대 SSOT=`ARCHITECTURE_MAP_2026-06-17.md` ·
> 본 문서=업그레이드 *순서·컴포넌트별 재사용 설계 매핑*. 충돌 시 PHASE_STATUS 우선.

---

## 0. 왜 업그레이드인가 (통합 진단 — 흡수된 net-R 근거)

과거 시스템 −18.5R·34h 무체결의 근본(여러 진단보고서 통합):
1. **끝물 FOMO 진입** — 1m momentum=움직임 *끝*에서 추격(taker 43% edge), follow-through 부재(median MFE 0.31R).
2. **fee drag + 미검증 파라미터** — 거의 모든 엔진 net-R 음수(SL/EMA/RSI 내부값 백테 미튜닝).
3. **TF-blind S/R + 조기청산** — 병합 S/R(1h-centric)로 swing SL 1.2% 과타이트 → 승자 조기절단.
4. **방향 hard-veto** — regime이 진입 방향을 막아 setup 무력화(현재 제거됨, [[DIRECTION_LOGIC_REDESIGN]]).

업그레이드 원칙(통합):
- **하드–소프트–하드 샌드위치**: 안전 하드블록(volatility/event/kill) → 소프트 품질가중(방향veto 아님) → 킬스위치.
- **데이터 먼저**: 진입이 확립돼 체결이 쌓이기 전 데이터는 쓰레기([[feedback_redesign_doctrine]] 도리#2). observe→근거→enforce.
- **연구 합의로 수치 결정**(추측 하드코딩 금지, 0-A): 박사패널/백테/IC 근거 → 구현 → 섀도우 관측 → 보정.

---

## 1. 7계층 × 5컴포넌트 업그레이드 보드

> 5컴포넌트(대표님 멘탈모델) = ①시장분석 ②차트패턴 ③지지/저항 ④진입시그널·발주 ⑤포지션관리.
> 7계층(코드 뼈대) = Observe→Scenario→Thesis→Risk→Execution→Manage→Learning.

| # | 컴포넌트 / 계층 | 현황 | 재사용 설계(권위) | 빈칸·다음 |
|---|---|---|---|---|
| **①** | **시장분석 (Observe)** ← **1순위** | 🟡 지표·레짐·뉴스 수집 OK. **zone geometry 엔진 0** | CONFLUENCE_ZONE_DESIGN(비전), TF_STYLE_SR(P4 per-TF observe) | multi-source/multi-TF 합류 zone 엔진 신설(코드 없음) + IC 기반 신호 결합 |
| **②** | **차트패턴/방향 (Scenario/Thesis)** | 🟢 방향=setup SSOT 확정, 시그널엔진 34 | DIRECTION_LOGIC_REDESIGN(locked), SIGNAL_ENGINE_REDESIGN, IMP-075(tier) | regime soft-prior 잔여 site, zone 라우팅 |
| **③** | **지지/저항** | 🟢 설계 성숙(P0~P4 라이브 관측) | **TF_STYLE_SR_REDESIGN(authority)**, SR_ALGORITHM, SR_QUALITY | P5 cohort(강도채점)→P6 enforce(TF별 SL) |
| **④** | **진입시그널·발주 (Execution)** | 🟢 6시나리오 S0·S1 검증완료 | STEP4_NAMED_SCENARIOS, ANTICIPATORY_ENTRY, ENTRY_CORE_REBUILD | S1+ 시나리오 구현, maker-entry fill cohort, over_extension_gate |
| **⑤** | **포지션관리 (Manage)** | 🔴 **전용 설계 없음**(DAY 240분 타임캡만) | — (engine/manage/ 코드만 존재) | 청산/트레일/부분익절/회복 오케스트레이션 설계 = 빈칸 |
| **⑦** | **학습 (Learning)** | 🟡 Loop A 라이브, B/C 미가동 | SELF_EVOLUTION_ARCHITECTURE | Loop B(파라미터 그리드+walk-forward) 운영화 |

**우선순위(대표님 결정 2026-06-19): ① 시장분석(Observe)부터.** 상류가 깨끗해야 하류(②③④⑤)가 그 위에 얹힘.

---

## 2. 업그레이드 표준 루프 (각 컴포넌트 공통)

각 컴포넌트마다 동일 규율(P1~P8 정리에서 입증된 방식 + 대표님 [[feedback_activate_now_and_rigorous_loop]]):
1. **목표·범위 파악** — 해당 계층 file:line 실코드 지도(추측 금지 0-A).
2. **자료조사** — 기존 설계문서(위 표) 재사용 + 외부 리서치(논문/퀀트/시장구조) + 역할패널(경제/퀀트/차트/리서쳐).
3. **보완설계** — 수치·알고리즘을 *근거*로 결정(IC/백테/합의). observe feature 먼저.
4. **구현** — behavior-preserving 또는 신규=교체(구식 삭제, env엔 엔진/게이트/키만 — 도리#6).
5. **검증** — 회귀0 + Codex/deep-review(codex_required 영역) S0/S1=0 + 섀도우 관측.
6. **점화·기록** — 봇 재시작 관측, session_result 기록.

---

## 3. 문서 정리 (이 통합으로 폐기/보존)

> 본 마스터가 메타-로드맵/비전 문서들을 **흡수**(핵심은 §0~§1에 통합). 상세 컴포넌트 설계는 **보존**(본 표가 가리킴).

**보존(권위·현행 설계 — 업그레이드가 직접 재사용):**
PHASE_STATUS·REGISTRY(동결)·ARCHITECTURE_MAP·PROJECT/PHASE_FILE_INDEX(권위/인덱스) /
TF_STYLE_SR_REDESIGN·DIRECTION_LOGIC_REDESIGN·STEP4_NAMED_SCENARIOS·ANTICIPATORY_ENTRY·
CONFLUENCE_ZONE_DESIGN·SELF_EVOLUTION_ARCHITECTURE·ENTRY_CORE_REBUILD·ZONE_SCENARIO_OVERHAUL·
SR_ALGORITHM_REDESIGN(현행 컴포넌트 설계).

**폐기(참조 0 확인 — 코드·권위문서 인용 없음, 핵심은 본 마스터 §0~§2로 흡수, git 복구가능):**
중복 메타-로드맵/비전: `TRADING_SYSTEM_REDESIGN_BLUEPRINT`·`SYSTEM_REBUILD_EXECUTION_PLAN`·
`UNIFIED_IMPLEMENTATION_PLAN`·`PIPELINE_RESTRUCTURE_PLAN`(P1~P8로 이미 실행됨)·`INTEGRATED_ROADMAP_R10`·
`SYSTEM_FLOW_2026-06-10`. stale 리포트/스윕: `STOCKBOT_PORTING_REPORT`·`SELF_EVOLUTION_DATAFLOW`·
`SCENARIO_VETTING_PROGRAM`·`METACOGNITION_CALIBRATION_2026-06-07`·`LOOKAHEAD_SWEEP_2026-06-07`·
`EXCEPT_MASKING_SWEEP_2026-06-07`·`ALGORITHM_CANDIDATES`·`IDEA_AUDIT_IMPL_PLAN_2026-06-07`·
`IMPLEMENTATION_PLAN_2026-06-08` (총 15개).
> ⚠️ **코드/문서가 인용하는 것은 보존**: TARGET_ARCHITECTURE·S_TIER_ARCHITECTURE·SYSTEM_DIAGNOSIS_REPORT·
> ZONE_SCENARIO_OVERHAUL·TRADING_BRAIN_ARCHITECTURE·BRAIN_ARCHITECTURE_VISION·PIPELINE_15STAGE_FLOWMAP·
> STRATEGY_EDGE_REPORT·ENGINE_AUDIT·PHASE_GATE_CHECKLISTS (engine docstring/env-flag 주석이 참조 → 고아화 방지).
> 삭제분은 본 통합 직전 커밋에서 git 복구 가능.
