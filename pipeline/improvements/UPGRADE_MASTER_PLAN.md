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
| **①** | **시장분석 (Observe)** ← **1순위** | 🟡 지표·레짐·뉴스·zone-geometry 다 있음(아래 실태 2026-06-19) | CONFLUENCE_ZONE_DESIGN·TF_STYLE_SR(P4)·sr_levels·zone_scenario(라이브) | **stale 정정**: zone geometry는 *이미 존재·라이브*(sr_levels→zone_scenario). 진짜 빈칸=①두 confluence 세계 분단(라이브 confluence.py 수동가산 ↔ 신규 zone 스택 미연결) ②zone_score IC→가중 미구현(raw observe만) ③cross_engine_confluence(상관-aware) observe만 ④WS 실데이터 미투입(청산=heuristic, 오더북=REST) ⑤계산했으나 미사용 데이터(btc_multitf_state·top_LSR·taker) |
| **②** | **차트패턴/방향 (Scenario/Thesis)** | 🟢 방향=setup SSOT 확정, 시그널엔진 34 | DIRECTION_LOGIC_REDESIGN(locked), SIGNAL_ENGINE_REDESIGN, IMP-075(tier) | regime soft-prior 잔여 site, zone 라우팅 |
| **③** | **지지/저항** | 🟢 설계 성숙(P0~P4 라이브 관측) | **TF_STYLE_SR_REDESIGN(authority)**, SR_ALGORITHM, SR_QUALITY | P5 cohort(강도채점)→P6 enforce(TF별 SL) |
| **④** | **진입시그널·발주 (Execution)** | 🟢 6시나리오 S0·S1 검증완료 | STEP4_NAMED_SCENARIOS, ANTICIPATORY_ENTRY, ENTRY_CORE_REBUILD | S1+ 시나리오 구현, maker-entry fill cohort, over_extension_gate |
| **⑤** | **포지션관리 (Manage)** | 🔴 **전용 설계 없음**(DAY 240분 타임캡만) | — (engine/manage/manage/ 코드만 존재) | 청산/트레일/부분익절/회복 오케스트레이션 설계 = 빈칸 |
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

## 3. 문서 정리 — 종류별 폴더 구조 (2026-06-19 정리)

> 대표님 2026-06-19: "보고서 파일 종류마다 폴더로 정리, 겹치는 내용은 하나로, 자료정리마다 새 파일 만들지 말 것."
> `pipeline/improvements/` 를 **종류별 서브폴더**로 정리. 권위/인덱스 + 코드 docstring 참조 문서는 루트 고정
> (참조 깨짐 방지), 그 외는 종류 폴더로. 참조 안전성 검증 = 2026-06-19 reorg 조사(서브에이전트, file:line).

**루트 고정(권위/인덱스 + 런타임/코드 참조 — 이동 시 참조 깨짐):**
PHASE_STATUS·REGISTRY(동결)·PROJECT/PHASE_FILE_INDEX·README·PHASE_GATE_CHECKLISTS(`scripts/phase_gate_checklist.py`
하드코딩)·UPGRADE_MASTER_PLAN·ENV_FLAGS_HISTORY(CLAUDE.md 포인터) / 활성 컴포넌트 설계(code docstring 참조):
TF_STYLE_SR_REDESIGN·MARKET_ANALYSIS_OBSERVE_REDESIGN·DIRECTION_LOGIC_REDESIGN·STEP4_NAMED_SCENARIOS·
CONFLUENCE_ZONE_DESIGN·ENTRY_CORE_REBUILD·ZONE_SCENARIO_OVERHAUL·SR_ALGORITHM_REDESIGN·SELF_EVOLUTION_ARCHITECTURE·
TRADING_BRAIN_ARCHITECTURE·TARGET_ARCHITECTURE·S_TIER_ARCHITECTURE / 전략·실행 SSOT(라이브 참조 — **삭제 금지**):
TRADING_SYSTEM_REDESIGN_BLUEPRINT(전략 SSOT, `ops/`·`phase/` 참조)·SYSTEM_REBUILD_EXECUTION_PLAN(실행순서 SSOT,
`ops/`·`phase/`·MAT 참조) / 비전: BRAIN_ARCHITECTURE_VISION·PIPELINE_15STAGE_FLOWMAP.

**`reports/` (점검·감사·오너브리프 — 코드 docstring 참조는 경로 갱신됨):**
SYSTEM_DIAGNOSIS_REPORT_2026-06-12 · ENGINE_AUDIT_2026-05-30 · IMP-091_OWNER_BRIEF · IMP-223_MAKER_ENTRY_OWNER_BRIEF.

**`superseded/` (흡수·대체됨 — 단독 참조 금지):**
SR_QUALITY_ENGINE_DESIGN(→ ENTRY_CORE_REBUILD §3 에 흡수).

**`ideas/` (IMP-XXX 개별 스펙) · `phase/` (PROGRESS/DONE/DETAIL)** — 기존 유지.

> ⚠️ **이전 §3 stale 정정(2026-06-19)**: 구 버전이 BLUEPRINT·SYSTEM_REBUILD_EXECUTION_PLAN 을 "참조 0 폐기"로
> 분류했으나 **둘 다 `ops/README`·`ops/dashboard`·`phase/*`·MAT 가 라이브 참조** → 보존 확정(루트 고정). 2026-06-16
> 커밋 6531077 이 실제 삭제한 것은 참조 0 인 13개(UNIFIED_IMPLEMENTATION_PLAN·PIPELINE_RESTRUCTURE_PLAN·
> INTEGRATED_ROADMAP_R10·SYSTEM_FLOW·STOCKBOT_PORTING_REPORT 등)뿐 — git 복구 가능.
> **신규 문서는 종류 폴더에 만들고, 같은 종류·소스의 기존 문서가 있으면 거기에 합친다(새 파일 남발 금지).**
