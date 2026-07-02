# ⑤ 포지션관리(Position Management) A→A' 재설계 — 설계 SSOT

> 컴포넌트 ⑤(포지션관리) A→A' 캠페인 설계문서. 계층 = manage/manage·monitor. 엔진계획 = flow/manage/manage/plan.md · flow/manage/monitor/plan.md.
> 착수 2026-06-20 (①②③④ 후, 5컴포넌트 마지막). ⚠️ **liquidation/SL/청산 액션 = codex_required 고위험** —
> 본 문서는 *설계*. **구현은 대표님 승인 + Codex 게이트(자율금지).** 방향=setup 불변(veto 금지).
>
> ⚠️ 본문 중 observe-first/cohort n≥30/enforce-후 게이트 문구는 폐기 도리(2026-06-13/23) — ⑤ enforce live 고정 완료(df62ebc). 해당 문구는 historical로 읽을 것.

## 0. ⚠️ 핵심 발견 — ⑤도 ~85-90% 이미 빌드 (①②③④ 동형, 심층조사 2026-06-20)

출구 머신은 **거의 전부 빌드·배선**됨(`position_monitor.check_and_act` 엄격 우선순위, position_monitor.py:214-1202):
MAX_LOSS_R backstop·ALL_BLOCK protective carve-out·triple-barrier 타임스톱·adaptive 타임스톱·vol_state max-hold·
MFE peak·TP downward·BE-R·BTC fast SL·pre-TP profit trail·pre-TP giveback·SL hit(HARD/TRAIL/BE)·dynamic TP2
reanchor·TP2·TIME_STOP·TP1 partial(SL→BE atomic)·SCALP→SWING 승격·불타기·Chandelier 트레일·ghost-drop 회계·
LLM exit sanity. **SL/TP/트레일/타임스톱 placeholder 아님.** 결함 2개: (i) 여러 고가치 출구가 observe 고착
(tp_downward·giveback·trail_defer·would_thesis_exit — cohort 데이터 대기) (ii) **결합/라우팅이 generic**.

→ "무엇 청산하나"는 완성. ⑤ A→A'는 *재구현 아니라* **소비/라우팅 결함**(①②③④ 동형).

## 1. 진짜 A→A' 갭 — 대표님 비전("진입 시나리오→동적 관리")이 *생산자측만* 배선

대표님 비전: "진입 순간 시나리오 생성 → 그 시나리오 베이스로 동적 포지션관리." 심층조사 결과:
- **생산자측 PARTIAL**: ZoneScenario 좌표가 진입 시 Position에 populate + persist(executor.py:929-945 "유일 populate
  사이트", 주석 "어떤 SL/TP/주문/리스크 경로도 안 읽음=순수 기록"). 복사 필드 = `structural_exit_target`(=scenario.tp)·
  `structural_invalidation`(=structural_sl)·`exit_target_density`·`scenario_basis` **4개뿐**. 양 broker persist.
  ⚠️ **`scenario_type`은 Position/OrderRequest에 미존재**(base.py grep 0건, 검증 2026-06-20). ZoneScenario는
  보유(zone_scenario.py:338)하나 executor replace가 4필드만 복사 → **scenario_type carry는 S1/S4 선결조건**
  (⑤-S0a, observe-safe 1줄 producer 패치 — 누구도 안 읽으므로 byte-identical).
- **소비자측 MISSING(확정)**: `engine/manage` 전 트리서 `structural_exit_target|structural_invalidation|
  scenario_basis|exit_target_density|scenario_type` grep = **No matches**. 관리는 engine-agnostic generic:
  SL=entry stop→BE→Chandelier(ATR×3) / TP=신호 고정 TP1/TP2 / 타임스톱=per-engine clock / 무효화=단일 하드코딩
  4H-MSS flip(position_thesis.invalidated_by_mss, scenario_type 안 읽음).
- **LLM 동적매니저도 시나리오 못 봄**: PositionSnapshot(schemas.py:88-104)에 scenario_type/structural 필드 없음.
  orchestrator "scenario"는 *macro* MarketScenarioAnalyzer(다른 객체).

**즉 시나리오가 Position 객체에 도착해 거기서 죽음.** 대표님 비전의 핵심(시나리오 기반 동적관리)이 통째 미배선.

## 2. A→A' 설계 (소비/라우팅 층 — ④ thesis_type 라우팅과 평행, 신규 출구수학 0)

- **A(현재)**: generic 고정 출구. SL=ATR-Chandelier / TP=신호 고정 RR / 타임스톱=engine clock / 무효화=단일 4H-MSS.
  rich 진입맥락(scenario_type·structural_target/invalidation·of_state·approach·C-slice·MFE/MAE) **기록만, 미소비**.
- **A'(목표)**: 시나리오/증거 기반 출구. 출구 target=시나리오 구조 target(다음 반대 zone) / 출구 SL=시나리오 구조
  무효화선 / 무효화 트리거=**scenario_type별**(breakout-retest=retest 실패 / MR-bounce=지지 상실 / sweep-reclaim=
  reclaim 실패) / 타임스톱·트레일=시나리오 archetype별. = 기존 출구 primitive를 `Position.scenario_type/structural_*`
  로 *라우팅*(④의 thesis_type 진입 라우팅과 평행). **신규 출구수학 아님 = 소비/라우팅 층.**

**방향=setup 불변**: 출구 라우팅은 품질/구조 기반, 방향 veto 아님. observe-first(enforce는 데이터+Codex).

## 3. 불변식 (liquidation/SL 최고위험 — 보존 필수)

- **S1 SL retreat/widening**: `structural_invalidation` SL이 라이브 Chandelier/BE SL보다 *넓을* 수 있음. 모든
  enforce는 `Position.set_stop_loss()` + `sl_mutation_lock_enabled()`(no-retreat SSOT, position_monitor.py:1012)
  경유 — **ratcheted SL 절대 안 넓힘**. _addon/_protective_sl_write_allowed(action_executor.py:73) 패턴 준수.
- **S0/S1 disaster-stop/MAX_LOSS_R bypass**: 절대 backstop(:310-327)·ALL_BLOCK protective carve-out(:330-353)는
  시나리오 로직 *위*에 유지 — 넓은 구조 SL이 파산 R-cap 무력화 금지(시나리오 SL은 MAX_LOSS_R로 클램프).
- **S0 kill-switch**: 시나리오 청산도 submit_order_with_risk_gate + should_block_exit() 경유(직접 broker 금지).
- **S1 reduce-only**: 시나리오 partial/full close 도 reduce_only=True(_close_full:1253).
- **S0 lookahead/학습오염**: divergence observer 는 closed-bar/현 snapshot 좌표만 + _freeze(testnet 괴리) skip.
- **observe-first**: S0/S1/S2 기록만(출구 액션 불변, byte-identical). enforce(S3-S5)는 데이터+Codex.

## 4. 빌드 슬라이스 (S-slice, 안전등급 — 대표님 정정: 데이터검증 제일 마지막)

| 슬라이스 | 내용 | 안전등급 |
|---|---|---|
| **⑤-S0a** | **(선결) `scenario_type` producer carry** — executor.py:939-945 replace에 `scenario_type=_scn.scenario_type` 1필드 추가 + Position/OrderRequest dataclass field(default ""). S1/S4가 읽을 대상 확보. 누구도 안 읽음=byte-identical. | **observe-safe**(1줄 producer, 소비자 0) |
| **⑤-S0** | **scenario-exit divergence observer** — 매 사이클 시나리오-driven SL/TP/무효화가 *무엇일지* `Position.structural_*`/scenario_type 서 산출, generic 실액션과 나란히 journal(기록만). would_thesis_exit/trail_defer observe 패턴 동형. | **observe-safe**(record-only, deep-review 측정무결성) |
| **⑤-S1** | **scenario_type별 무효화 predicate** — position_thesis.py 단일 4H-MSS → per-scenario_type 무효화(retest-fail/지지상실/reclaim-fail), observe journal. *S0a 선결*(scenario_type 도착 후). | **observe-safe** |
| **⑤-S2** | **LLM PositionSnapshot에 scenario_type/structural_* 주입** — LLM 동적매니저가 시나리오로 추론(대표님 비전의 "동적 시나리오 베이스 관리" 적임 organ, 제안은 이미 risk-gauntlet). | **observe-safe + /codex-review**(context 정합, 신규 액션경로 0) |
| **⑤-S3** | enforce: 시나리오 구조 TP target(structural_exit_target) > 고정 신호 TP. TP 양방향=SL-retreat 무. | **codex_required + 데이터게이트**(가장 낮은위험 enforce) |
| **⑤-S4** | enforce: scenario_type 무효화 → 실제 청산(#3c). | **codex_required + 데이터게이트** |
| **⑤-S5** | enforce: 시나리오 구조 SL — **no-retreat lock 경유만, ratcheted SL 절대 안 넓힘**. | **codex_required 최고위험 + 데이터게이트**(GPT-web 수동검수 권장) |

**자율 가능**: ⑤-S0a/S0/S1/S2(observe-safe). **자율 금지**: ⑤-S3/S4/S5(codex_required 출구액션, 대표님+Codex).
순서: S0a(producer carry) → observe(S0-S2) cohort 축적 → enforce TP→무효화→SL(SL-retreat 위험 증가순, R2 sample gate n≥30 후).

## 5. 안전 게이트
- 각 슬라이스: 회귀0 + observe-safe 증명(출구액션/SL no-retreat/disaster-stop 불변 grep) + codex_required면 Codex/deep-review S0/S1=0.
- enforce(S3-S5)는 forward net-R cohort(n≥30, 현 max~21)+placeholder 임계 교체 + /codex-safety+/codex-quant 후(봇 ON=제일 마지막).
- S5(시나리오 SL)는 최고위험 단일파일 → GPT-web 수동검수. 방향=setup 불변. 수치=문헌 prior(0-A).

## 6. 자료조사·아이디어 누적 = flow/manage/monitor/research.md (2026-06-22 폴더 이전 — 구 flat flow/manage/monitor.md). 새 파일 금지.
