---
type: board
status: active
updated: 2026-09-13
tags: [crypto, flow_v3, plan, checklist, rebuild, aggressive, selectivity]
---
# 01_flow_V3 — V3 세부 실행 계획 (PLAN)

> **2026-09-23 v3 배너:** 이 파일은 **현행 Python V3(Arm A) 계층 계획**이다. 목표·계획 권위는 루트 `STRATEGY.md`(v3 시나리오 우선) → `PLAN.md`(P0~P8) → `plan/scenario_first_v3.md`로 옮겨졌다. 여기 열린 항목은 Arm A 동결 운영 범위(핫픽스·기준선 유지)에서만 유효하며 새 슬라이스를 여기에 추가하지 않는다.

> **코드 도착지:** `00_auto_trade/src/auto_trade/` (번호 폴더는 층 인덱스, 생산 import는 유효한 Python 패키지명 사용)
> **층별 목표:** `01_flow_V3/<NN_*>/Goal.md`
> **V2:** 라이브 코드(`trade/`·`bot_app/`)는 `5dbc104`로 purge(2026-07-20 대표님 지시). `docs/research/2026-08-08-flow-v2-archive/flow_V2/`만 역사 문서로 보존.
> **체크:** `[ ]` 미착수 · `[~]` 진행중 · `[x]` 완료(증거 있을 때만) · `[-]` 보류
> **대표님 지시 수행판:** [`CHECKLIST.md`](CHECKLIST.md) — 한 줄 판정에서 이 문서·layer plan·증거로 이동
> **2026-07-16 변경:** 구 `05_fire` → `**05_entry` 합침**, 이후 번호 한 칸씩 당김 (최종 **00~10**).
> **2026-07-16 방향 (대표님):** **공격형 봇** — 적은 심볼·선별된 고품질 기회를 hard ceiling 안에서 집중한다. 아래 §설계 철학이 캠페인의 상위 계약이다.
> **시나리오 정수·스키마 SSOT:** [`04_scenario/Goal.md`](04_scenario/Goal.md) · 구현 체크 [`04_scenario/plan.md`](04_scenario/plan.md).

---


## ★ V2 rebuild 실행 큐 (2026-09-08 채택 — 설계 근거 = [DESIGN_V2_REBUILD.md](DESIGN_V2_REBUILD.md) §11·§15)

> 대표님 판정(09-08): 채택 · 위임표 발효 · 루프 착수. 대표님이 정한 위험·안전 수치 계약은 구속 해제(실거래 차단만 절대). 브랜치 `feature/v2-rebuild`. 통합 순서 S01→S02→S03→S04→S05, 이후 §11 표. 각 슬라이스 완료 = 회귀 green + 작성자 외 검수 + 세션 결과 증거 링크.

- [x] S01 성과·분모·종결 집계 교정 — sol 구현 · lead 회귀 715 passed · opus REFUTE S2 2건 반영(S3 4건 기록) · [증거](../pipeline/results/session_20260908_s01_aggregation_correction.md)
- [x] S02 데이터 capability·시간·유효성 계약 (+KST/ET 세션 축) — 필드 provenance/availability/reception/coverage/version · 심볼×WS census · forceOrder no-event/feed-gap · depth gap/resync · KST/NY-DST · macro PIT revision seam · TOP_ACCOUNT live leg 제거 · 실제 metrics header coverage · 요청 회귀 1084 passed · 추가 소비자 71 passed · 작성자 외 REFUTE 4건 반영/1건 의도 판정 · [증거](../pipeline/results/session_20260908_s02_data_capability_time_validity.md)
- [x] S03 공통 경제기하·진입 허용영역 — opus 구현 + 교정 5차(3렌즈: safety·quant·Codex R1~R6) · Codex R6 **sign** · 전체 회귀 6619 passed · safety PASS · [증거](../pipeline/results/session_20260908_s03_economic_geometry.md)
- [x] S04 다중 심볼·공유 자본 리플레이 ✅ — `ReplayUniverse`·공통 시간축(교집합 ∪ 이벤트축[실 fundingTime·KST 자정] ∪ 동적 마감축[쿨오프·TTL])·`universe_digest`·REPORT_VERSION 7·BATCH_VERSION 9 · 검수 = opus S2 6건 + Codex astra R1 S1 4건 → 교정 2회차(정산-우선 레인 폐기 → `_LIVE_LANE_ORDER` 단일, 라이브 소스 추출 동등성 테스트) · 3심볼 정/역 byte-identical(lead 실측 `replay-2f02601f025f66c3`) · [증거](../pipeline/results/session_20260908_s04_multi_symbol_replay.md)
- [x] S05 거래 생애·실험 검증 하니스 ✅ — 생애 하니스(진입→부분청산→완전청산→성숙 복기→excursions 손계산 일치, census `pending`) · `reconstruct_daily_equity`(KST 자정 W_d, 마크·체결·펀딩 3평면 PIT = `observed/settlement ≤ 자정 AND available/captured ≤ 자정`, 소급청산 역보정도 자정별 PIT) · `learn/paired_block.py`(circular block, α 0.0125 단측, `min_days=ceil(log2(1/α))`=7, 파산 terminal·`PASS_BY_SURVIVAL` 분리) · trial/holdout 계보(데이터 정체성 = 내용 digest, `open_final_holdout` 원자 결속, 배치·실험 러너 ledger 필수) · acceptance 미생산 13 → INCONCLUSIVE(임의 통과값 0) · A/B 러너(`replay/experiment.py`, A = pre-S03 결정 계층 62파일 + 현 하니스, 1회 INCONCLUSIVE n_days 1/7) · 검수 = Codex astra R1~R4 dissent(S0 3건 포함) → 교정 4회차 → R5 sign, opus quant apply · [증거](../pipeline/results/session_20260908_s05_lifecycle_experiment_harness.md)
- [~] S06 리플레이 가속 — 기존 확정봉 히스토그램 캐시의 생애 동일성 보강. 09-11 ADX 전체 봉 캐시는 비용 근거 부족으로 기각·원복했고, Hurst 로그수익률 캐시는 순수36좌표3교대 CPU 감소·결과 동일을 확인해 채택했다. 관련1,267검증·독립9체크 통과, 전체 재생 가속률·초기 색인·배치 병렬화는 잔여. [기존 증거](../pipeline/results/session_20260909_s06_replay_acceleration.md)·[후속](../pipeline/results/session_20260911_algorithm_continuation.md)
- [~] S11 패밀리④ 자료 계약 — 연결/typed witness·물리 PIT·복구·청산 대표 raw/중복/비례 cap에 이어 펀딩 source cutoff를 grid 선택 전에 적용하고 음수 freshness를 차단했다. **엔진8011 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 원 반례14fail/36pass→관련97pass, 독립 raw-row oracle로 S0 종결. 8시간 펀딩 표본의 의미·패밀리 전체는 잔여다. 대표님 요청으로 이번 세션 종료, 다음 작업은 인계에 유지한다. [최종 증거](../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_funding_causality/results.md)
- [~] S10 RS/lead-lag — 오프라인 구현 인수 후 결측 시간축·양측 오류예산·소표본·coverage·실험 식별자 7항목 보완, 통합 97 passed. 과거 수치는 교정 전 연구 기록이며 실행 계수 `conditional_tilt_r=0.0`, INCONCLUSIVE 유지. [증거](../pipeline/results/session_20260909_s10_rs_vs_leadlag.md)
- [~] S12 총비용 집행 — 09-10 공통 MODEL 표본 생산·고정 지평 markout·raw revision/CAS/PIT 저장·동일 조건 cohort·승인수량 비용 선택 배선. 평가불가 후보 제외 편향·VWAP 비용 곱항·재기동 관측 시계 교정. 최종 통합 회귀 **7479 passed, 1 skipped**(671파일 실행 중 변경0), paper 복구·Desk 실제 화면 검증. 09-11 실제 tape/book 배선, 엔진7669/1skip·소비자177 검증. 제한 pair 이후3,037틱 MODEL tail에서 양쪽 진입·종결 각1건 및 비용 표본 각1개를 확인했다. 과거 maker 선택0·완전한 KST 평가일0 판정은 유지한다. 후속 합성 chronological test는 실제 collector의7개 taker 측정→maker 선택→부분/전체체결 보호를 검증했다(관련427 passed, 당시 전체7740/1skip에 포함). 소비자347 passed·663파일 동일이며 historical 노출·경제 비교는 잔여다. 후속 근거는 [09-11 통합 결과](../pipeline/results/session_20260911_algorithm_continuation.md). [증거](../pipeline/results/session_20260909_s12_total_cost_execution.md) 최신 등록 원자성·통계 원값 보완은 **엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**로 검증했다. [최신 상세](../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_results.md). 자정 순간/좌표 교정과 core5 입력 준비는 **엔진7926 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**로 검증했다. 고정 KST09-03~09 전체 A/B 실행 중, 경제 판정 미완료. [현재 상태](../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_results.md).
- [x] S07~S09 반영 및 후속 의존성 — **S07 ✅ 상관 인지 공동 배분**(R4 §2-c — 3심볼 사전 선별·고정 2R/2R/3R 예산 폐기 → `risk/joint_allocation` 공동 배분: Ledoit-Wolf(2004 원식) 수축+PSD 투영 Σ̂ · 평시/스트레스를 **후보 방향 벡터 `dᵀΣd`** 로 보수 채택 · Σ 를 **R 좌표**로 환산(μ 와 같은 단위) · 미측정 교차항은 독립(0)이 아니라 **최대 위험가산** · 부호·셋업 열 병합(μ 는 intensive) · `1/(1+4ρ)` 수렴 실측 · **배분량 `allocated_r` → 06 min-combine 상한**(승인 수량 불증가) · **후보별 durable 결속**(intent 아웃박스 행 — 전역 `latest()` 아님) · 측정 열 우선 → 잔여 자본에서 explore · 잔여 top-up 재배분 재검 · ADD 레인 결속+잔여 자본 상한 · 예약 cap 은 **구판 unscoped MIN 유지**(배분 스코프 개정은 하드 안전선 완화라 철회, S15 소관) · arbiter heat 차감은 **standalone 유지**(joint L2 증분은 예산 노름과 불일치·완화 방향이라 철회) · 리플레이 정책축 A/B(결과 INCONCLUSIVE, 표본 최소), [증거](../pipeline/results/session_20260908_s07_joint_allocation.md)) · **S08 ✅ 무기 패밀리 정리**(`StrategySpec.family` Enum ①②④ 재분류 19/19 · `variant`·`mechanism`·`evidence_status`(전부 OPERATIONAL) · invariant 9 부팅 fail-closed · 식별자 동결 확정 · RF4/RF6 `_stop_band`·BM2/BM3 flow 병합, Codex S2 다이얼 순서 회귀 교정, [증거](../pipeline/results/session_20260908_s08_weapon_families.md)) · **S09 ✅ 패밀리 ①② 정리**(`0d0de1e2` — C1/C2 미러 detector 5개 공용 헬퍼 병합 등가 196,560/196,560 · `promoted_parameters` AST SSOT + 조립 다이얼 bound fail-closed · invariant 1~9 discovery 전수 · family Enum · 실험 러너 번들 축 `behavior_digest` · L3 5% 완화 A/B INCONCLUSIVE(다이얼 불변) · Codex sign + opus S2 반영, [증거](../pipeline/results/session_20260908_s09_family_1_2.md)) · S10~S11 패밀리 ③~④ · S12 총비용 집행 · S13 패밀리별 관리 · S14 승격 증거 · S15 성장 최적 사이징(§15.2, R4) · S16 Desk v2(**S16-a ✅ 9축 SSOT·`/api/funnel`** · **S16-b ✅ 시간축·결측 규칙** · **S16-c 🟡 4레인 CLI/레지스트리/doctor/수동 픽업 완료, 정기 오케스트레이터 same-minute `exclusive-per-project` 충돌 미실증** · **S16-d ✅ 화면 재편·7모듈 분할** · **S16-e ✅ R4 5라우트·6위젯 자리**, [a 증거](../pipeline/results/session_20260908_s16a_funnel_ssot.md) · [b 증거](../pipeline/results/session_20260908_s16b_time_axis_missing_rule.md) · [c 증거](../pipeline/results/session_20260908_s16c_desk_lane_ownership.md) · [d 증거](../pipeline/results/session_20260908_s16d_screen_restructure.md) · [e 증거](../pipeline/results/session_20260908_s16e_r4_widget_slots.md); S16-c 정기 발화 실증 잔여) · S17 관제 위임·keepalive · S18 M2~M4 평가
- [~] S16 Desk v2 — 설계 `DESIGN_DESK_V2.md` · a 깔때기 SSOT+/api/funnel `2111936b` · b 시간 축·결측 규칙 `62375e2c` · c 레인→control 잡(스레드 receipt 공유 존치) `47a9286f` · d 5화면·7모듈 분할 `a8687d18`+`60a07d3d`(실브라우저 5화면·375px 확인) · e R4 위젯 자리+S03 census `7d5a02aa` — **주요 구현 완료, c 정기 발화 실증 잔여**(후속: 라이트 테마·notifier 잡화·오케스트레이터 정기 픽업 실증·census 캐시 통합)

- [x] 09-10 Desk 재요청: **브리핑·자동매매·관측·백테스트·자가발전**으로 재구성, 고정 박스 스크롤·10행 좌우 페이지·성과/최근종결 분리·거절 사후 결과·실제 백테스트 날짜 배선. **401회귀·watch65·실제16화면조합 검증·Desk 배포 완료**. §9 이전 화면 계약을 [§10](DESIGN_DESK_V2.md#10-09-10-재요청--과업별-다섯-화면과-고정-작업-영역)으로 대체. [검증·배포 증거](../pipeline/results/session_20260910_task_workbench.md).
- [ ] S13·S15 후속: 실제 체결 손익 비대칭과 비용/위험 단위의 공동 진단. 최근30종결(09-10 03:11 KST cut)에서 평균 순익+15.60/평균 순손실−29.94USDT, 수수료/승인위험 중앙값0.221R. bootstrap 근단 순보상 허용·부분축소 후 잔여손실을 기존 경제기하→risk→manage→복기 공통 계약으로 검토한다. 정책 결함·새 임계의 수익 개선은 아직 입증하지 않았다. S12 선행 및 중앙 의존성 순서를 유지한다. [원장 대조](../pipeline/results/session_20260910_task_workbench.md#거래-손익-구조의-제한된-실측).

<a id="upgrade-campaign-20260913"></a>
## 09-13 업그레이드 캠페인 — 코덱스 인수 후 데이터·차트·파이프라인·자가발전 (lead = Claude, 대표님 04:1x 지시)

**상태: 실행 중.** 인수 실측·목표 계약·검수 반영 = [세션 결과](../pipeline/results/session_20260913_0400_upgrade_takeover.md).
DX00~DX09(아래 절)는 이 캠페인의 **하위 큐**로 흡수한다 — 별도 master plan 을 만들지 않고, 각 슬라이스가 해당 DX 체크박스를 닫는다.
리서치 = GPT(luna+웹) R1/R2, 계획 검수 = codex astra xhigh(A1, accepted 13건) — 순서는 A1 채택안:
**receipt·사건 식별·현금/표본 단위 → 관리·노출 통합 → 파생 특징·추정 모형 → 성과 평가 → 최종 UI.**

| # | 슬라이스 | 완료 결과 | 소유 파일(배타) | 검증 |
|---|---|---|---|---|
| U0 | 코덱스 트리 green 커밋 + 봇 재기동 | 4샤드+소비자 회귀 0 실패, 커밋, 재기동 후 `cash path observation failed` 0, 42h 결측 캠페인 목록·적격성 null 기록 | infra/scenario_store·effect_store, app/*, replay/*, tests | 샤드 4 + `pytest tests --ignore=tests/auto_trade` + `./ctl bot status` + 로그 grep |
| U1 | Desk 차트: 롱/숏·레이어·R 마커, 빗각(회귀선)+스윙 추세선(confirmed_at 보존), 봉 확대(요청 TF 만 대용량), cutoff 캡션 | `_fill_markers` 확장, `drawings` 빌더, `_CHART_TFS` 분리 | scripts/ops/desk_data.py, desk/shell.html, tests/desk_* | chart harness + desk pytest + 실브라우저 |
| U2 | 측정 계약(A1 S0): 캠페인 단위 집계(분할 불변)·현금경로 포획률 기존 계약 유지·펀딩 포함 캠페인 BE·가격경로 MFE/MAE 소비자 연결·실험 분모/계보 | `calibration.py` 캠페인 합산, `attribution.py:340` 재사용, `payoff.py` BE, `exit_review.py:1516` 경로 입력 | learn/*, manage/payoff.py, tests/auto_trade/research/learn | 반례: 승리 캠페인 100분할 불변, ENTRY→ADD→부분청산→re-add→funding→종결 손계산 대사 |
| **U9** (대표님 09-13 09:3x 지시 — U3 앞으로 승격) | **TF 시간지평 정책 SSOT + 캔들 이력 저장소(수백~수천 봉) + 하드코딩 봉수 전수 교정** — "빗각이 TF 별로 14봉 하드코딩 = 최종 아님. 빗각 의미 조사해 TF 별 봉 수 책정, 그딴 식으로 하드코딩된 로직 전수조사해 뜯어고쳐라, 봉 수집 수백·수천 개" | ① 전수 인벤토리(클래스 H 시간지평 / P 지표 관례 기간 / S 표본수 / F 수집·보존 한도 / K 기하 상수) ② `observe/horizons.py` 정책 SSOT — H 클래스 전부를 **초 단위 지평**으로 선언하고 `bars = horizon // tf` 로 파생(빗각 = 단기/중기/장기 3지평, TF 역할별) ③ 내구 캔들 이력 저장소 + 증분 REST 동기화(페이지 1000 × N, PIT·revision) → 엔진·Desk 공통 원천 ④ fetch map·LevelBook suffix·warm-up 계약을 정책에서 파생 ⑤ 계산창 revision ↔ 새 종결봉 사건 ID 분리(A1-9) 후 엔진 창 확대 ⑥ 차트 빗각 라벨 = 지평(예: `4h 회귀 빗각 · 30일/180봉`) | observe/*, levels/*, app/scan.py, capture.py, weapons manifests, replay/dataset.py, desk_data.py | 인벤토리 전 행 처리 증적 · 지평 정책 단위 테스트 · 이력 저장소 PIT/증분/gap 테스트 · 회귀 · 실화면 |
| U3 | 전제 재검증 전체 경로 + READY 청구 통일 + 목표 노출 증분 min-combine | birth/persistent/trigger 전제·validated_through·semantic revision → intent→예약→submit→pending 결속(`watcher.py:234`); `opportunity_gate.py:512/885` 통일; target=증분 상한 1회 min-combine; `joint_allocation.py:2131` deadband 전 취소 교정 | entry/*, scenario/*, app/opportunity_gate.py, risk/joint_allocation.py | trigger→pending→partial→재시작 반례 · filled+READY+예약+pending 경합 불변식 |
| **U12** (대표님 09-13 23:3x SOL 추격숏 지시) | **진입 위치 × 구조 정합 단일 게이트 + 단기 다중-터치 수평선 + 무기별 location_rule** — "지지구간 여러번 리테스트하고 반등 나올 때 롱 자리에서 왜 숏을 쳤나, 모든 전략의 지지·저항 판단 로직 전수 점검" | ① 19 무기 × 6 항목 감사 ② `levels/swing.py` 단기 다중-터치 레벨(정책 S 지평 파생, PIT) ③ `scenario/structure_location.py` — degenerate stop / runway(손익분기 거리 유도) / held counter structure / location_rule(AT_STRUCTURE) — `materialize_scenario` 단일 관문 ④ S/A 롱 셋업 트리거 보강 ⑤ 회고 102건 사후 적용(정직 표기: t=−1.42, 유의 아님) | levels/*, scenario/{blueprint,materializer,structure_location}.py, weapons/*/blueprint.py | SOL 13:30Z 사례 `structure_conflict` 거절 · 롱 셋업 발화 · 뮤테이션 · astra 검수(전략 도메인) |
| **U13** (T1 진단 §3-1/3-3, 09-14) | **구조 스탑 + 추격 금지 단일 관문(geometry primitives)** — 스탑은 트리거 TF 직전 확정 스윙 너머+버퍼(`farther_of(무기 제안, 구조 스탑)`), 도달 한계 초과=DEFER(추격 금지), 노이즈 바닥, 시장가/수용 진입 이격 한계(초과=리테스트 지정가) — 19 무기 전부 통과, 무기는 제안만 | ① 80건 사후 측정(ATR 정규화 스탑·premature 35 필요 폭·진입 이격) ② `single_leg/ladder/geometry` 관문 ③ 회고 재판정 + U12 room 게이트 상호작용 ④ replay 부분집합 1회 | scenario/geometry_primitives/*, scenario/geometry.py, weapons/*/blueprint.py, levels/swing.py(재사용) | 관문 단위·전 무기 grep 게이트·SOL/ETH-L1 사례·뮤테이션 2 · astra 검수 |
| **U15** (T1 진단 §2-c/3-5, 09-14) | **포지션 관리: 시장이 준 것을 챙긴다** — give-back 패자 18건(+0.5R 후 풀스탑)·승자 실현률 1/3 의 원장 추적으로 사유 확정 → 잠금 스탑 버퍼를 초기 리스크 단위와 정합, 첫 반대 구조 부분 익절+BE, 진입 앵커 되잃음 조기 청산, 진전 없음 시간 정리, ADD 는 증명 뒤에만(기존 lattice 확장, 병렬 경로 0) | ① `manage_decisions` 원장 추적표 ② 채택/기각 판정 후 구현 ③ 사후 재판정(잠겼을 R) | manage/**, tests/auto_trade/position/** | no-retreat·kill-exit·단일경로 불변 테스트 · astra 검수 |
| U4 | 관측 kinetics 층(level/velocity/acceleration, 실제 Δt 미분, 버킷/revision dedup, σ=0·공백 명시) + 청산 프린트 원장(가격/시간/side/notional PIT 테이블) + `openInterestHist` 봇 생산자 + 계산창 revision/종결봉 사건 ID 분리(그 후 엔진 봉 확대) | observe/kinetics.py(신규 organ), `flow_observations` 열/테이블, `source_catalog`, scan/bootstrap 배선, Desk 노출 | observe/*, infra/flow_observations.py, app/scan.py, app/bootstrap.py(배선 지점만), desk_data.py(U1 후) | 불규칙 45/90s ramp·상수·중복·공백 반례, PIT close/reopen, 회귀 |
| U5 | 추정 청산 분포 v1(가정별 조건부: 계약 ΔOI 수량 + 방향 prior + 레버리지 tier + **가상 유지증거금 가정(공개 표·출처·효력시점)**; decay·통과 소진; 예측 봉인 후 "스트림 관측 사건" 기준 사후 평가) → Desk 히트맵 패널(기존 `drawSourceHeatmap` 계약) | `provider="auto_trade"`, `evidence_kind="estimate"` identity 로 `SourceAvailabilityStore` 등록(ESTIMATE 라벨, 결정 비적격) | observe/liquidation_estimate.py(신규), source_catalog, desk_data | OI 고정+가격 변화 반례, ΔOI 양측 보존, 이중 소진 금지, 봉인 후 미래 평가 |
| U6 | 시나리오 log-odds(새 정보만·계보 dedup·경과시간 감쇠·TTL>hysteresis) + 가족별 관리 정책 분리 | scenario/*, manage/* | 반복 polling·과거 봉 추가가 확신·episode 안 늘림 |
| U7 | 섀도우 매매 분석 체계 + 자가발전 페이지(드리프트·실패원인·실험 후보·승격 receipt·할 일 보드; 평가모형 자동 변경 금지 목록 고정) | learn/*, desk_data, shell.html(자가발전) | 승리 100분할·평가모형 변경·holdout 재사용 주입 → 봉인 거부 |
| U8 | 5페이지 impeccable 재정돈(판단→근거→원천) | shell.html, desk_data | 1440/375 실브라우저·하니스 |

A1 최소 검증 세트 10개는 U0~U8 의 완료 조건에 분배한다(원문 = 세션 번들 `research/A1_plan_review_astra_xhigh.md`).

**진행 상태(09-13 12:0x KST, lead 실측 — 상세·증거 = [세션 결과](../pipeline/results/session_20260913_0400_upgrade_takeover.md) §4.x):**
U0 ✅ `77c8f00c`(코덱스 트리 green·재기동) · U1 ✅(차트 마커/작도, `77c8f00c`) · U2 ✅(측정 계약, `77c8f00c`; A2 후속 F1 🟡 진행) · U7 ✅ `192153a9` + F2 ✅ `52b48ce7`(A2 5/6/7/12/13/14/15 — 캠페인 단위·PIT·읽기전용 승격큐·표본 게이트·펀딩 부호) ·
U6 ✅ `c42d33c5`(A2 11/16/17/18 후속 F4 🟡 진행) · U9-a ✅ `143bafd1`(`observe/horizons.py` 시간지평 SSOT + `observe/regression.py` timestamp 회귀 + Desk S/M/L 빗각) ·
U4 ✅ `27eb52f3`(kinetics 층·청산 프린트 원장·openInterestHist) · **U9-b 🟡 진행**(b1 캔들 이력 저장소 + 증분 동기화 + 엔진/데스크 동일 저장소 · b2 엔진 소비자 정책 이관·창 크기 정책 파생·replay 버전·grep 게이트·census 처분표) ·
U0-b ✅ `79a747a5`(replay 궤적 3건 green · `visibility_clock` 1ms 타이브레이크 SSOT · 레거시 부모 durable 영수증) · F1 ✅ `63404ec3`(A2 1/2/3/10 + 승격 후보 grain 왕복) · F2b ✅ `bcffada0`(A3 1/9) · F4 ✅ `93e15fe2`(A2 11/16/17/18 + S2 4건 + reaper 배선) · U5 ✅ `120775de`(추정 청산 분포 ESTIMATE + 봉인 사후평가 + Desk 히트맵; 라이브 5심볼 추정 기록 시작, 평가는 지평 도래 후) · **U5b ✅**(astra A6 결함 8건 — 유입=ΔOI 수량 우선·소진/감쇠 배선·평가 큐 µs 경계·wall 예산·저장 PIT·정책 identity·ATR·Hurst 513 도달성; 세션 결과 §4.39) · U4b ✅ `ccb16939` · F1b ✅ `2d818241` · F4b ✅ `280efbc9` · U0-c ✅ `7a55af47` · **U9-b1 ✅ `005f17f7`**(캔들 이력 저장소 — 재기동 후 6분 만에 전 TF 백필 완료, 데스크 15m L 3주/2016봉 빗각 렌더) · **U9-b2 ✅ `0bea3831`**(엔진 소비자 정책 이관 — 재기동 #2 16:27 KST 후 전 TF S/M/L 라이브) · **U9-c ✅ `687871e6`**(무기 19종·blueprint·TTL·organ lookback 초 선언(값 불변, 봉 파생) · 다이얼 2종 초 단위 · Hurst 창 512 + null sigma 재측정 · replay VirtualClock lane 전진) · **U8 ✅ `2cd2b671`**(impeccable 5페이지 + kinetics/추정 청산/S/M/L 표/캔들 출처/자가발전 표면) · 데스크 캐시 `6910f12a` · U3 🟡(`C:/pt/U3.patch` 산출·lead 재실행 1277 passed → **astra A7: S0 1(전제 취소 룩어헤드)·S1 2(pending 취소 오분류·READY 이중 청구)·S2 2 → 착륙 보류, 워커 재작업 `U3b.patch` 대기**; 세션 결과 §4.32) · **U10 ✅ `cd00521a`**(raw 응답 보존 다이얼 7일+영수증·U5 격자 요약 series·데스크 read model 상한(콜드 110.8s 전체 스캔 제거, observe payload 4.0→0.34 MB)·`/api/status` 무대기·추정 store read-only 어댑터·스냅샷 writer busy 5s+재시도+유실 카운터·macro 프레임 캐시+색인·FRED 주말 SESSION_CLOSED; §4.42~4.43) · **U5c ✅ `856c75d0`**(A6b: 시간순 소진·remaining 채점·append-only PIT 실패 영수증·예산 선검사; §4.43) · **U12 ✅ `ff2dc023`**(대표님 09-13 23:3x SOL 추격숏 지시 → 19 무기 감사 + 근거리 다중-터치 레벨 + `structure_location` 단일 게이트 + location_rule; 회고 n=102 in-sample t=−1.42 효과 주장 없음; 재기동 #9 03:5x 라이브; astra A8 → **U12b ✅ `de48b6b4`**(polarity·held_direction/intact(2봉 수용)·레그별·최소스톱 스톱측 끝·목표 제외 id/mid·runway m — lead m=0.0·피벗 캐시·대표님 롱 셋업 = A_pullback 근거리 경로 TREND/TRANSITION/RANGE, lead 가 로스터 ACTIVE; `1273 passed`); DEFER→기존 진입 철회 = U3e; §4.49~4.56) · **T1 트레이더 진단 ✅**(`research/T1_trader_diagnosis_20260914.md`, 80건 부검 — 스탑 폭·추격·관리 give-back·비용; 세션 §4.48) · **U15 ✅ `de48b6b4`**(원장 추적: give-back 18건 중 16건은 보호 하한(비용 절반 0.36% > R)으로 본절 도달 불가 + 유령 ADD rung 인질 77% → R1 구조 앵커 BE 바닥·R2 하한은 본절까지·R3 rung 은퇴; 재판정 BE 도달 2→9/18, 승자 24→29/29; `843 passed`; 재기동 #10~12 라이브) · **U13 ✅ `de48b6b4`**(geometry primitives 단일 관문: backing 구조 너머+0.25 ATR·0.5 ATR 바닥·도달 한계 K — lead 가 전 스타일 3.0 가드로(초안 1.5/2.0/2.5 는 42/80 거절·거절 쪽이 더 나음); premature 35 중 29 생존 재판정; `20+344+60 passed`) · **U14 ✅ `e4042eeb`**(levels_json near_levels ≤8·리더 3상태·데스크 차트 근거리 선분·structure_conflict 표·campaign_reason 통과) · **HF10 ✅**(회귀 D 1건 = 테스트 픽스처 WAL 핸들 누수, 테스트 전용; §4.55) · **HF11b ✅ `e4042eeb`**(레인 예산 0.4 s/0 재시도·백그라운드 5 s/1·카탈로그 상태락·보존 50행 청크·reseal 스윕·카운터 분리 `source_writes(retried lost_queue lost_db)`; 재기동 #12 3분 0/0/0) · **U3d → U3e 🟡**(A7d: S1 2 PREPARED/TTL 복구 사유 소실 · S2 3 → HEAD 기반 U3e = 수정 + U12 구조 충돌의 premise 축(`premise_invalidated:structure:*`, held_counter/no_room 만); 착륙은 합성 트리 replay 1회 후 재기동; §4.52~4.54) · **HF10 🟡**(회귀 #4 D 1건 `test_report_reads_the_store_read_only` — 리포트 저장소 open 쓰기, opus 워커). **우선순위 개정(대표님 09-14 02:2x)**: ①전략·시나리오·포지션관리 ②과정 최적화 ③테스트 적당히 — astra 는 전략 도메인 검수에만, 핫픽스는 opus. 봇·데스크 재기동 15:31 → #2 16:27 → **#4 19:16 KST**(핫픽스 5, kill-clear 19:19).
라이브 핫픽스(전부 착륙·재기동 검증): 1 `56dcc53d` 레거시 부모 노출 발행 거부 해제 · 2 `76e67baf` 레거시 owner 인벤토리 전용/ADD 잔량/미래 seal 거부 · 3 `888e6a10` 레거시 플랜 사전 스킵(manage 4.5~8.9s→2.1s) · 4 `b47fd203` 가설 세트 CAS 스키마 드리프트(BNBUSDT 10:45~ 동결 해제). · **5 `f3a36f95` 관측 틱 패널 covering index**(manage 레인 사망 2회의 근본 원인 — `marks_by_tick` `SELECT *` 창 함수 3~4s CPU/틱 → ~50 ms; 세션 결과 §4.30). · **6 reducer 레인 상한 4→10s**(`app/types.py`; 단일 reducer 줄서기 + 호스트 디스크 과점유에서 exit 레인까지 죽던 연쇄 — §4.35~4.36; 구조 해결 = U10 읽기량·U11 레인 격리). · **7 `52c2afa6` 데스크·브리프 잡 자기 강등 + 7b `8fb9dadd` 봇 기동 우선순위 명시·yield 무예외**(데스크는 orca 제어면이 재기동하고 부팅마다 2 GB 브리프 읽기 — §4.38·4.41). · **8 `bdf5d3d5` source_availability WAL 전환 + 보존 lane 탐색을 쓰기 락 밖으로**(U10 첫 pass 가 수집 영수증 19건 유실 — §4.46).


<a id="desk-exposure-goal"></a>
## 09-11 다음 GOAL — 실데이터 Desk와 시나리오·익스포저·캠페인 통합

**상태: 대표님 명시 GOAL로 09-11 구현 착수.** 공통 원천/근거 타입·scan·이력118회귀, S12 A RUNNING 인수. 공급자·엔진·Desk·이월 통합은 진행 중이며 [실행 증거](../pipeline/results/session_20260911_desk_exposure_execution.md)가 최신 상태를 소유한다. 이전 계획 요청은 제공 이미지와
`CryptoTrader_Desk_데이터기반_시나리오_익스포저_자동매매_아키텍처.docx`를 읽고 다음 세션에서
전부 실행할 계획을 저장하는 것이었으며, 이번 명시 GOAL로 아래 구현 순서를 실행한다.
이 절은 S11~S18에 새 요구를 흡수하는 실행 인덱스이며, 아래 기존 S01~S18 상태를 덮어쓰지 않는다.
세부 구현 권위는 각 소유 layer `plan.md`, UI 계약은 `DESIGN_DESK_V2.md` §23이다.

**Goal:** 원천별 접근·시점·coverage가 확인된 데이터를 근거와 반증, 동시 시나리오, 목표/현재 노출,
거래 캠페인과 레이어, 위험·비용·복기로 연결하고 이미지의 읽기 순서로 5페이지에 표시한다.
기존 S06/S10/S11/S12/S13~S18 미완료 계약도 같은 GOAL의 이월 큐로 끝까지 처리한다.
**Architecture:** 기존 `Observe → StrategyOpinion → Scenario → Entry → Risk → Execute → Manage → Learn`
한 경로를 확장한다. Campaign은 관계·계획·귀속이고 주문 어댑터가 아니다. 저장된 근거를 엔진과 Desk가
공유하며 브라우저의 계산값을 거래 입력으로 역주입하지 않는다.
**Tech stack:** 기존 Python/dataclass/SQLite, Desk의 HTML·JS·Lightweight Charts, pytest와 기존 Node/브라우저 하니스.

### 다음 세션에 그대로 입력할 GOAL

```text
GOAL: PHASE.md → 01_flow_V3/CHECKLIST.md → 01_flow_V3/PLAN.md#desk-exposure-goal → 각 DX 소유 plan을 읽고,
09-11 DOCX·참조 이미지 기반 DX00~DX09와 이월 S06/S10/S11/S12/S13~S18의 미완료 항목을 의존성 순서로 수행한다.
lead가 지휘·통합하고 가용 서브에이전트를 난이도·파일 소유권별로 배정한다.
기존 S12 A/B의 상태·동일성부터 확인하되, 실행 중이면 중복 기동하거나 끝날 때까지 독립 작업을 멈추지 않는다.
공급자 실제 접근·PIT·coverage, 5페이지 실화면, 목표 노출→예약→부분체결→관리→현금/복기까지 검증한다.
유료 구독·새 자격증명은 기존 승인/보유 여부를 확인하고 미충족 의존성을 명시한다. 접근 불가를 0이나 가짜 데이터로 대체하지 않는다.
기존 위임이 유효한 작업은 재승인 질문 없이 진행한다. 실거래·주문/서명·계정 조작 capability는 추가하지 않는다.
문서만/테스트만/일부 기능만 끝내고 전체 완료라고 하지 말고, 결과·남은 의존성·미검증 성능을 분리 보고한다.
```

### Global Constraints

- `paper-shadow @ mainnet public data (주문·서명 코드 0)`.
- `Do not add account/order/signing or testnet/demo execution adapters or fallbacks.`
- `Do not bypass risk gate, kill switch, duplicate guard, or deterministic clamps.`
- `Do not edit .env values, API keys, credentials, or private tokens.` 이 계획 작성 세션에 적용한다.
  다음 실행의 기존 위임 범위는 `DESIGN_V2_REBUILD.md` §15.5와 최신 대표님 지시를 대조한다.
  상시 위임된 paper 재기동·수치 정책·무료 의존성을 새 승인 대기로 되돌리지 않는다.
  유료 구매·수동 키 발급·외부 계정 생성은 승인된 것으로 추정하지 않는다.
- `Keep stock-side files out of scope unless 대표님 explicitly names them.`
- 기존 dirty worktree·운영 원장·과거 trial·S12 고정 arm을 보존한다. 전체 reset/checkout/일괄 커밋 금지.
- 숫자 점수는 확률이 아니다. 확률 보정 전에는 `evidence_share`/`scenario_weight`로 표시하고,
  미측정 ECV·RS 계수·confidence를 만들거나 연속 점수를 새 진입 hard gate로 사용하지 않는다.
- 실제 청산 snapshot, 추정 청산 heatmap, 호가 유동성 heatmap은 별도 데이터다.
  선물 상위 계정, Hyperliquid 표본 지갑, 온체인 고래, 거래소 입출금도 혼용하지 않는다.
- 실패·미지원·권한 없음·stale·빈 관측·진짜 0을 구분한다. 임시 DB/고정 fixture로 검사하고 운영 probe는 `safe-probe` 적용.
- 검증된 공통 경로를 기능 OFF 토글로 감싸지 않는다. 데이터 권한 부재는 기능 롤백 토글이 아닌 입력 상태다.

### 실행 순서와 소유권

| 작업 | 의존 | 완료 결과 | 소유 계획 | 기존 큐 흡수 |
|---|---|---|---|---|
| DX00 | 없음 | 이전 인계·실행 소스·S12 상태·공급 권한 inventory 고정 | [00 app](00_app/plan.md#dx00) | S12 인수 |
| DX01 | DX00 | 파생·청산·온체인·고래 원천 계약, 저장, 가시 시점·coverage | [01 observe](01_observe/plan.md#dx01) | S11 |
| DX02 | DX01의 공통 schema | 방향/반증/추세·전환/MTF/이벤트의 원인 이력 | [01 observe](01_observe/plan.md#dx02) | S06·S11 입력 |
| DX03 | DX02 | 동시 시나리오·무효화·TTL·전략 의견 연결 | [04 scenario](04_scenario/plan.md#dx03) | 지속 FVG·S13 전제 |
| DX04 | DX03; 관계 schema 선행, 실행 통합은 DX05 후 | TradeCampaign·레이어·체결/부분청산 귀속의 영속 관계 | [04 scenario](04_scenario/plan.md#dx04), [05 entry](05_entry/plan.md#dx04-entry), [07 execute](07_execute/plan.md#dx04-execute) | S12·S13 |
| DX05 | DX04 관계 schema, 기존 S07 | 심볼→캠페인/부모 목표·증가/축소 대기·예약·gross/net·비용/위험 | [06 risk](06_risk/plan.md#dx05) | S15 |
| DX06 | DX04·DX05 | add/reduce/re-add/전환/hedge 계획·관리·재시작 | [08 manage](08_manage/plan.md#dx06) | S13·S17 |
| DX07 | DX01~DX06 계약별 점진 연결 | 이미지 기반 5화면·heatmap·근거·Exposure Ladder·Campaign Card | [Desk §23](DESIGN_DESK_V2.md#desk-image-20260911), [00 app](00_app/plan.md#dx07) | S16 |
| DX08 | DX03~DX06 | 원천 정확성→캠페인 replay→비용/보정/OOS/MC 검증·복기 | [09 learn](09_learn/plan.md#dx08-learn), [11 replay](11_replay/plan.md#dx08-replay) | S10·S12·S14·S18 |
| DX09 | DX00~DX08 및 아래 이월 | 통합·복구·운영 반영·최종 evidence/coverage 대사 | [00 app](00_app/plan.md#dx09), [10 infra](10_infra/plan.md#dx09-infra) | S16 정기 발화·S17·S18 |

- [~] DX00 인수·baseline·권한/공급 범위 고정 — baseline806파일·원문해시·S12 running 인수, 공급권한 inventory 진행
- [~] DX01 원천별 수집·영속성·열람 계약 — 공통 타입/시점 반례 구현, parser/store/공급 배선 진행
- [~] DX02 Evidence·Counter-Evidence·Trend/Reversal·Change Timeline — 두 축·scan·영속 이력 및 관련118회귀, 소비자 통합 진행
- [~] DX03 동시 시나리오·MTF 역할·공통 전략 경로 — scan/store 연결·원 TTL/새 closed setup episode·source silence/restart 회귀, 지속 전제 후속
- [~] DX04 TradeCampaign/Inventory/Layer와 실제 체결 귀속 — 기존 prepare/fill transaction·actual ENTRY/ADD/선택 부분청산 대사, DX05 소비 연결 후속
- [~] DX05 목표 노출·잔량·예약·공동 위험·ECV 단위 — 순수 보존식/취소 경합/예산223검증·정확 부모/version, 실제 목표·예산 승인 통합 후속
- [~] DX06 캠페인 관리·리밸런싱·hedge·재시작 — 원본 ADD 재개·긴급 실제Q·작은 절대잔량 보완 후 앱/관리/공동배분2104검증, 맥락독립25검증+TTL경합1. 목표 해제/re-add 구현 중이며 hedge·Learn·전체 통합 후속
- [~] DX07 다크 Desk 5페이지 실데이터·실화면 — 활성 inline 관찰/원천/캠페인·read-only API31검증, 다중 화면 시각검수 진행
- [~] DX08 검증 도구·실제 평가·복기·증거 수준 — 캠페인 현금/분모 귀속73·기존 daily 연결76검증. 결정→체결 join·producer coverage·S18 실제 평가 후속
- [ ] DX09 이월 항목 포함 통합·인계·필요한 운영 반영

유료 원천이 막혀도 DX02~DX09의 무료 원천·fixture·계약·UI·엔진 작업은 진행한다.
다만 heatmap/온체인 실제 연결은 `blocked_external`로 남기고 전체 DX 완료에 포함하지 않는다.
백테스트 평가창/표본 부족은 `INCONCLUSIVE`로 보존한다. 수익성·실제 데이터 접근을 약속하는 일정표가 아니다.

### 이미 열린 작업의 합류 위치

| 기존 항목 | 다음 GOAL에서 처리할 잔여 | 합류 |
|---|---|---|
| S12 | 고정 7일 A/B의 실제 산출·현금·분모·maker 노출·trial 대사; 반복 실행으로 좋은 창 선택 금지 | DX00→DX08 |
| S11 | 8h 펀딩 grid 표본 의미·coverage 및 패밀리④; 이번 청산 raw/PIT/funding S0를 다시 만들지 않음 | DX01·DX02 |
| S06 | 초기 색인·배치 병렬화·전체 replay 가속률; 국소 Hurst 결과를 전체 가속으로 확대 금지 | DX08 선행 성능 작업 |
| S10 | RS/lead-lag OOS/coverage·계수0·INCONCLUSIVE 계약; 성능 증거가 없으면 0 유지 | DX08 |
| 지속 FVG·전 전략 전제 | 기존 L1/L2 등 지속 전제·무효화 재평가를 공통 시나리오에 흡수 | DX03·DX06 |
| S13 | 패밀리별 관리·순손익 비대칭·현금 포획·layer/re-add 정책 | DX06·DX08 |
| S14 | 셀별 승격·보정·family 분리·표본 계보·운영/연구 증거 구분 | DX08 |
| S15 | 기존 R4 성장 최적 사이징·상관/증거금/꼬리 위험; 새 목표 노출을 별도 사이징으로 만들지 않음 | DX05·DX08 |
| S16 | 새 화면 + 이미 열린 정기 발화 실증/조회 캐시 계약 | DX07·DX09 |
| S17 | control/keepalive·복구·재무 정책의 기존 계약 | DX09 |
| S18 | M2~M4 전체 평가·최종 검증; UI 성공/표적 테스트로 대체 금지 | DX08·DX09 |

### 위임·검수·완료 판정

lead는 공통 schema·위험 의미·통합·PHASE 변경을 소유한다. DX01의 공급자 mapper, DX07의 순수 렌더,
DX08의 독립 oracle은 공통 계약 고정 뒤 배타 파일로 병렬화한다. 같은 `models.py`·`effect_store.py`·
활성 `shell.html`에 작성자 둘을 넣지 않는다. 어려운 DX04~DX06은 높은 추론 수준,
정형 inventory/링크/fixture는 낮은 난이도로 배정한다. Sol/Terra/Luna는 실제 도구에 노출됐을 때만 사용하며
없는 모델명을 역할 이름으로 가장하지 않는다. 현 조사에서는 native Newton·Boole를 사용했다.
검수는 작성자와 다른 데이터 인과성/포지션·현금 두 렌즈, review-priority는 기존 deep-review와
indie-review 규약을 적용하고 가용하지 않은 채널은 수행했다고 쓰지 않는다.

완료는 source→store→engine/Desk의 실제 배선, 관련 반례, 전체 회귀, 5페이지 렌더, source hash,
비용·현금 대사로 증명한다. 미래 새 테스트의 개수나 수익 결과를 미리 정하지 않는다.
계획 검증 증거와 문서 전량 coverage는 [인계](../pipeline/results/session_20260911_desk_scenario_exposure.md),
[원문/이미지/조사 bundle](../pipeline/results/session_20260911_desk_scenario_exposure_bundle/README.md)에 보존한다.

## 🎯 최종 목표 · 큰 그림 (기준점 — 2026-07-16)

### 09-09 추가 실행 지시

- [x] 09-10 대표님 추가: DantaRang 쇼츠10편 원문을 검증해 전략/매매 스타일의 일반 계약에 대조하고,
  진입·관리·청산 당시 근거의 기록/조회/표시를 연결한다. GPT Web 이미지·설계 아이디어를 적극 활용해
  Desk5화면을 전면 개편한다. **소스 구현·엔진7298passed/1skip·RO3반례·브라우저25조합 검증 반영**,
  **Desk/복기287통과·후속UI127통과·배포된5화면10조합 및 최종운영2폭 확인 완료**.
  기존 S12·후속 슬라이스 범위는 유지한다. 디스크 약222GiB 확보.
  [화면 계약](DESIGN_DESK_V2.md#9-09-10-사용자-지시--거래-근거-중심-전면-개편)
  · [원천 intake](../pipeline/material_intake/dantarang_shorts.md)
  · [검증 결과](../pipeline/results/session_20260910_decision_evidence_desk.md).

- [~] S12 표본 생산·고정 측정 지평·maker 재생/A·B를 일반 계약으로 완성하고 나머지 슬라이스를 의존성 순서대로 수행한다. 전체 목표를 표적 테스트 통과로 축소하지 않는다.
- [x] Desk 위젯 밀도·상태·반응형 재검수(09-10): GPT Web 이미지 실제 생성·화면 확인. 25라우트×폭 조합 page error/overflow0, 상태60/60·차트56/56, 관련197테스트 통과. funnel740→463px·ops 성능 섹션 y2085→826, KST 자정 fixture 반례도 교정. 당시 backend import 오류는 후속 재기동으로 교정·실제API 확인됐으며 외부 차트 장착 검증은 별도다. [초기 증거](../pipeline/results/session_20260908_s16d_screen_restructure.md) · [후속 배포](../pipeline/results/session_20260910_decision_evidence_desk.md).

> **이 절이 설계·자료조사의 북극성이자 경계다.** 아래 상세(§설계 철학·§파이프라인·§Phase)와 각 층 `plan.md`은 이 그림을 구체화한 것일 뿐이다. **이 그림 안에서는 자유롭게·풍부하게·창의적으로 발산하라** — 넘지 못하는 선(§8 anti-idea·안전 불변식·env 정책)만 밖이다. 좁은 문자 구현이 아니라 폭넓은 조사와 발산이 기본값이다.

### 1. 무엇을 만드는가 (북극성 = 돈을 번다)

코인선물 자동매매 봇 — **공격형 고수익 알파.** 적은 심볼(코어 6)·큰 진입·큰 레버리지로 **고품질 진입을 반복해 큰 수익**을 낸다. make-money가 궁극 목표이고, 안전은 목표가 아니라 못 넘는 제약이다.

**시스템의 정체 (골격 8단):**
`observe`(시점·출처·품질 있는 관측) → `strategy`(탐지기 조합 → 등급 의견) → `scenario`(전략 1:1 도면 · SL/TP 창의적 산출) → `entry`(정밀 자리 1·2차) → `risk`(공격 티어 + 하드 안전선) → `execute`(**paper 섀도우 @ mainnet 실환경** — 실발주만 차단) → `manage`(payoff 심화 · winner 크게) → `learn`(복기 · 티어 보정). **엔진 = 탐지기로 강등**(독립 발주권 회수) · **전략을 폴더에 넣으면 자연히 발화**(플러그인, env=전략층 on/off만).

**★ 구조 확정 5건 (2026-07-17 — 각 층 설계가 이를 따른다):**
1. **2축 구조 = organ × weapon.** 11층 = 공유 장기(organ: 계약·기하검증·게이트·워처·브로커). 전략 = **`weapons/<strategy_id>/` 수직 플러그인 1폴더**(spec + detectors + blueprint + trigger/invalidation 선언 = `WeaponManifest` 1개 export). app이 discovery→레지스트리 조립→**완전성 boot fail-closed**(하나라도 미해결 = 기동 실패). *근거: R1(blueprint 5/8 사망) = 전략이 4곳(families·blueprints·trigger registry·watcher)에 발려 있던 스미어링의 구조적 필연 — 콜로케이션으로 원천 봉쇄. "폴더에 넣으면 발화"의 literal 구현.*
2. **mutation 단일경로 재정의.** 모든 포지션 mutation = 07 경유. **리스크-증가**(진입·불타기) = `(05|08)→06 승인 필수→07`. **리스크-감소**(청산·SL 타이트닝) = `08→07 보호경로 — kill도 차단 불가`(kill=진입 차단이지 탈출 차단 아님). 보호주문 생애: **07이 체결과 원자 배치 → 08 tighten-only 수정 → 06은 증가만 게이트** (R3 소유권 확정).
3. **edge 게이트 부트스트랩.** 페이퍼 학습기 = 스타일 base_R 고정(grade 배율 1.0×)·edge **기록**, 셀(전략×regime×side×style)별 `n_eff≥임계` 졸업 시 **그 셀부터** edge 게이트+티어 배율 arm(단조 검증 후). liquidity·event는 Stage 4 검증/보고 축이며 졸업 PK가 아니다. *근거: "net_lcb>0 통과 뒤"는 n=0에서 충족 불가 → 설계된 매매0(V2 병 재발). 셀별 명시 졸업 기준 = anti-idea "record-only 무기한 shadow"와 구분.*
4. **venue = paper 섀도우 @ mainnet 실환경, 단일 (대표님 2026-07-17 — testnet 완전 제거).** testnet 호가창은 얇아 검증 무효(2026-06-29 기판정 — codex 설계가 재도입한 것 교정). **mainnet 실거래 환경과 똑같이 구현하되(mainnet 공개 데이터·실호가·실체결 스트림 기반 fill/보호주문 시뮬), 매매 기록 = 섀도우, 실거래 발주만 구조적 차단.** 결과: 외부 주문 어댑터 = **0**(testnet 포함 — 유일 executor는 섀도우 시뮬레이터), `RuntimeMode.BINANCE_VIRTUAL`·`EffectEndpoint(demo-fapi)`·X8 testnet adapter = **삭제 처분**, testnet API 키 = **.env에서 삭제 완료**. mainnet 실발주 차단 불변식은 "주문/서명 코드 부재 + arch test(S2-9)"로 강제 — 하위 문서의 testnet/binance_virtual 문구는 이 확정이 override하며 Stage 2 착수 시 각 문서 정정.
5. **진입 차단 권한 = 무효화 조건만, 점수는 차단 금지 (대표님 2026-07-17).** 진입을 차단할 수 있는 것은 **binary·검증가능한 사유 둘뿐**: ①**하드 안전선**(kill·청산버퍼·heat/margin cap·mainnet) ②**구조적 무효화/결격**(무효화 가격 이탈 · 전략 선언 required evidence 부재/상충 · anchor 부재 · geometry 불가(target≤entry, gross RR<1) · 구조<노이즈(atr_floor) · TTL 만료 · 데이터 stale/gap). **연속 점수(strength·confluence·conviction·grade)로는 진입을 차단하지 않는다** — 점수의 권한 = 기록·귀속·(셀 졸업 후) 사이징 티어 입력뿐. *근거: 점수 기준이 캘리브레이션되기 전의 점수-임계 하드게이트 = 검열(censoring) — 차단된 진입의 결과가 안 남아 그 점수가 진짜 나쁜지 영원히 검증 불가(기준을 잡을 데이터가 안 쌓이는 순환 = V2 매매0 변형).* **구분선**: 탐지기의 정의적 발화 조건(예: RSI<35에서만 탐지 — 탐지의 정체성)은 허용, **발화된 CANDIDATE를 후단에서 점수로 죽이는 필터는 금지.** 철학의 "저품질=진입 0"에서 저품질 = **구조적 결격**이지 낮은 점수가 아니다. **모든 차단(deny)은 사유와 함께 09 원장 기록**(BindingTelemetry) — 졸업 후 edge 게이트 deny도 기록해 사후 검증 가능(검열 방지). 졸업 후 LCB 게이트는 실측 기반이라 예외가 아니라 이 원칙의 적용례(실측 n_eff가 쌓인 셀에서만·deny 기록 유지).

**"다 됐다"의 정의 (검증 가능):** 페이퍼에서 (전략 × 상황)별 net-R·payoff가 목표를 넘고 · 저품질 = 진입 0 / 고품질 = 크게 · 안전 불변식(mainnet 차단·kill·SL no-retreat·청산버퍼)이 코드에 실재 · 각 전략이 자기 최적 시나리오·관리와 1:1로 묶여 발화.

### 2. 왜 처음부터 다시 짓는가 (V2의 병)

V2는 **작게 넣어도 안정적으로 손실이 누적되어 사망**했다. 근본은 사이즈가 아니라 ①진입 좌표 단일공장(no_target_zone → 매매 0) ②엔진 병렬 발주 ③payoff &lt; 1 드래그 ④계약의 소비자만 있고 생산자가 없음. **안정성 = 작은 사이즈가 아니라 진입 선별력** — 그래서 부분 수술이 아니라 전면 교체(관측-병행 이행 금지, cutover 전까지 V2 무손상 유지).

### 3. 이것을 위해 뭘 했나 (2026-07-20 현재)

- **설계·승인:** 00~10 Goal/plan/research와 횡단 계약 확정, 대표님 구현 착수 승인 완료.
- **기초 구현:** R1~R7 주요 계약, 18 ACTIVE weapon, public-data observe, shadow execution·보호·원장 구현.
- **단일 파이프라인:** I-1~I-5와 run_forever 조립, crash/fault smoke 완료.
- **관리 심화:** 42a~42h·42i(a~h)·42j(a~d) 완결 — 슬라이스 42 전체(`1bb4e22`, 2209). 상세 커밋·테스트는 §2 표와 session result가 소유한다.
- **학습 귀인:** M9-a/b/c 완결(durable 결정 저널·09 원장·attribution/replay — `87d3df6`, grok 최중검수 S0 lookahead=0).
- **Phase 1 완료·cutover:** Phase 1(V3 이론적 완성) 게이트 7/7 통과(2026-07-20) → 같은 날 05:04 V3 단독 운영 cutover(대표님 지시, V2 봇 중단). 이후 대표님 지시로 V2 코드가 `5dbc104`로 전면 purge됨. 최신 저장된 전체 회귀 증거는 F축 완료 세션의 **5935 passed, 1 skipped**(2026-08-18)다.

### 4. 뭐부터 하나 (작업 순서)

> **🔴 2026-08-18 대표님 방향 전환:** 5년 Replay 캠페인은 중단하고 완료 런·데이터셋·Replay Lab은
> 재개 가능한 증거로 보존한다. 전면 감사 `DESIGN_FLESH_AND_SKIN.md`의 F축은 같은 날 완료했다.
>
> 1. [x] **F-1 D4+D3:** parameterless `fundingInfo`를 source 공용 singleflight/cache로 수렴하고
>    replay static-default provenance를 복원한다. 소비 0인 top-LSR `limit=1`을 제거하고 이미 수집되는
>    `index_price`를 append-only observation plane에 저장한다.
> 2. [x] **F-2 N5:** keyless 공급자 결박 해체 + `MarketContext → MacroAlignmentFact →
>    MacroRequirement → DetectionContext` Route-A, persisted macro/crypto rolling relation fact와
>    passive detector, allocation seam까지 완료. 예측력 검증 전 active weapon 편입은 하지 않는다.
> 3. [x] **F-3 D6+N4:** unbiased OBI census와 typed organ requirement/demand/fingerprint 계약을 배선하고,
>    기존과 같은 의미의 weapon EMA 계산을 공통 trend organ으로 수렴했다. CVD/GK 신규 hard gate는
>    active 의미변경이라 F축에서 넣지 않았다.
> 4. [x] **F-4 N6:** C1/C2/A6를 같은 strategy ID 아래 LONG/SHORT 구조 대칭으로 확장하고
>    side-parametric geometry·mirror/no-lookahead 계약을 잠갔다.
> 5. [x] **F-5 D8+#8:** per-field freshness, ticks/collector quiescence, funding small-window PIT,
>    blueprint rebuild, fingerprint 2-slot, typed suppressed action, runtime source digest, SRI를 봉합했다.
> 6. [x] **F-6 desk QA:** 대표님 승인 후 읽기 전용 단발 Desk 서버를 실제 Chrome으로 열어 5면
>    navigation·공개 데이터·TradingView 차트·A6 변주 다이얼을 확인했다. SRI/CORS 실 DOM과 CDN
>    SHA-384가 일치했고 console warning/error 0, POST 405, 종료 후 bot/collector 0이다.
>    증거=[세션 결과](../pipeline/results/session_20260818_f_axis_completion.md) ·
>    [홈 screenshot](../pipeline/results/f6_desk_home_20260818.png) ·
>    [관찰 screenshot](../pipeline/results/f6_desk_observe_20260818.png).
> 7. [x] **F-7 Desk briefing data plane/UI 1차:** Atlas 데이터 계획의 crypto Task 10~12와
>    Task 13의 격리 통합 검증을 적용했다. 전용 WAL/PIT macro·verified-public 원장, BLS 실제값·공식
>    일정 대조, 원천별 cadence/Retry-After/health, `today/macro/people/whales/flow` 렌즈와 실제값 기반
>    해석·반응 결측을 :9103 Desk에 배선했다. 기존 hazard 일정은 불일치가 있어도 덮지 않는다.
>    201 targeted tests·compile·격리 Chrome smoke·S0=0으로 검증했다. 실제 source collector 기동은
>    runtime 승인 게이트, cross-asset reaction/model producer와 decision bundle(Task 18~20)은 현행
>    paper-shadow 안전/Phase 순서 밖이라 이 완료 범위에 포함하지 않는다.
>    증거=[세션 결과](../pipeline/results/session_20260821_crypto_desk_data_update.md).
> 8. [x] **F-8 Atlas Desk UI 전면 개편:** :8768 Atlas의 실제 Chrome DOM/computed style을 기준으로
>    :9103 Desk의 허브·공통 shell·5개 operational page를 무라운드/무그림자 evidence surface,
>    10.5rem rail, 고밀도 표·pane, 56rem 단일 반응형 계약으로 교체했다. 기존 API·loader·DOM ID와
>    watch/trade/backtest 실동작은 보존하고 canonical hash/deep-link·Back/Forward·키보드 가드와
>    사용자/원천 문자열의 innerHTML escaping을 함께 잠갔다. 격리 Edge에서 433/844/896/897/1360px
>    overflow 0·라우팅/키보드/XSS를 검증했고 관련 204 tests가 통과했다. 실제 bot/collector는 기동하지
>    않았으며 주문·서명·authority 경로 변경은 0이다.
>    증거=[세션 결과](../pipeline/results/session_20260821_atlas_desk_ui_redesign.md).
> 9. [x] **F-9 Crypto-first AI 브리핑 + 전 operational page UX 보강:** AI desk producer가 미장
>    스칼라만 읽던 I/O 계약을 `crypto_briefing_evidence.v1`로 교체해 코어 6 breadth, BTC live/24h 위치,
>    구조 지지·저항·volume node, bar flow/trend, pending scenario, news/macro/public post, verified-wallet
>    관측을 함께 읽는다. 지지와 24h 저점의 실거리·저항/매물대 gap을 deterministic fact로 싣고,
>    closed-candle reaction 부재는 `UNCONFIRMED`로 고정해 반등·retest·fake-bounce 확정을 지어내지 못하게
>    했다. 출력은 엄격한 v2 schema/evidence ID/numeric grounding/no-imperative 검증 뒤 append-only
>    success/attempt receipt에 남고 UI가 stored model·근거시각·생성시각·STALE·last error와 함께 표시한다.
>    브리핑·관찰·자동매매·백테스트·자가발전에는 Atlas식 읽기 순서 bar와 page-specific split을 추가하되
>    기존 DOM host/API/control은 보존했다. 관련 210 tests·py_compile·diff-check PASS, 격리 정적 Browser에서
>    5면 route/surface/overflow를 확인했다. 실행 중 :9103은 HTML을 메모리에 보관하므로 최신 UI 발효는
>    대표님이 앱을 다음에 재시작할 때이며, 이번 세션은 runtime/collector/POST를 기동하지 않았다.
>    증거=[세션 결과](../pipeline/results/session_20260821_crypto_first_brief_and_operational_ux.md).
> 10. [x] **F-10 Windows Desk 재시작/CP949 부팅 회귀:** close→immediate-reopen에서 old Desk가
>    TCP 확인과 HTTP 서명 probe 사이에 포트를 놓으면 이미 free인 9103을 `NON-desk`로 오판하던 TOCTOU를
>    포트 재확인으로 수렴시켰다. 서명 없는 listener는 여전히 거부하고 종료하지 않는다. 그 1차 오류의
>    em dash를 frozen `cp949` stderr에 쓰며 `UnicodeEncodeError`가 원인을 덮던 2차 결함은 UTF-8 durable
>    log + legacy-codepage-safe diagnostics로 봉합했다. 재현 tests 2건 포함 관련 212 tests PASS,
>    PyInstaller EXE rebuild 및 built EXE self-test(`webview=true`, `qwen2.5:14b`, `ok=true`) PASS.
>    증거=[세션 결과](../pipeline/results/session_20260821_windows_desktop_cp949_reopen_fix.md).
> 11. [x] **F-11 관찰탭 실시간 구조 plane + Atlas watch composition:** 자동매매 OFF에서 bot scan과
>    함께 멈춰 9.7일 전 snapshot level을 현재 공개 mark와 섞던 수명주기 결합을 제거했다. Desk가
>    `1m/3m/5m/15m/1h/4h` 공개 확정봉을 병렬 수집해 기존 `LevelBook`으로 fresh structural/micro zone과
>    provenance를 매 12초 계산하고, 저장된 봇 snapshot은 `historical_context_only` 감사 문맥으로 강등한다.
>    앱 boot는 bot을 켜지 않고 BTC/15m public 관찰을 1회 예열하며 15초가 지나면 예열본을 폐기한다.
>    15분 확정봉만으로 support reaction/reclaim→retest/fake-bounce risk/rejection/breakdown을 판정하며
>    다음 확인·무효화 조건을 함께 낸다. Watch는 현재 구간 지도→핵심 방향 14축→실시간 차트·수급→
>    구조 band→접힌 TV/AI/source/bot archive 순으로 재구성했다. 관련 197+29 tests, chart harness 44/44,
>    safety invariant PASS; 실제 public-read API와 Chromium 1360/844/433 overflow 0을 확인하고 격리 서버를
>    종료했다. 주문·서명·봇 runtime 기동은 0이다.
>    증거=[Atlas Desk 세션 결과](../pipeline/results/session_20260821_atlas_desk_ui_redesign.md#watch-live-structure-follow-up---2026-08-21).
> 12. [x] **F-12 상승장 장기 저항 기억:** Desk가 H1 500/H4 180봉을 받아도 `LevelBook`이 의도적으로
>    H1 269/H4 155 suffix만 소비하므로 단순 fetch 증량은 구조 결과를 바꾸지 않는 원인을 실증했다.
>    봇 geometry는 그대로 두고, 기존 allowlisted `BinancePublicRestSource.klines_range`를 재사용해
>    USD-M 상장 이전 경계부터 1d 확정봉 전체를 fail-closed pagination한다. 6시간 single-flight cache,
>    실패 60초 재시도, 일봉 close 15분 guard를 적용하고 기존 confirmed-swing producer로 2회 이상 확인된
>    역사 지지·저항만 현재 zone에 합친다. venue-complete 이력의 확정 고점 위에서만
>    `VENUE_PRICE_DISCOVERY`이며 임의 저항은 만들지 않는다. 같은 evidence는 crypto-first briefing에도
>    배선했고 TradingView widget은 외부 검산 도구로만 명시했다. 실측 BTC=2,539 D1 bars,
>    nearest historical resistance 76,007 부근(+1.10%, 3 touches), 203 desk/API tests + range 7 tests +
>    chart 44/44 PASS, public-read only/order capability 0.
>    증거=[Atlas Desk 세션 결과](../pipeline/results/session_20260821_atlas_desk_ui_redesign.md#watch-listing-history-resistance-follow-up---2026-08-21).
>
> 13. [~] **C-1 "+30%/일" 캠페인 1차 수술 (2026-09-03, 대표님 지시 "매매 파이프라인·전략-시나리오·포지션관리 부족한 부분 싹 매꿔라"):**
>    실측 병목 4렌즈 감사(성과 법의학·데스크·관리·사이징) 뒤 코어 28파일+데스크 4파일 수술. 사이징 =
>    레그당 증거금 발자국 `risk.per_leg_margin_fraction`(레버리지 솔버가 총 예산의 50~100%를 삼켜 1포지션
>    봇이 되던 병) · 먼지 하한 `risk.min_size_fraction_of_intent` · 06 사이징 좌표 = 밴드 far-edge ∨ 승인
>    시점 adverse top-of-book · `margin_capacity_exhausted` 정직 라벨. 관리 = `manage.trail_proof_r`(0.2R
>    trail 전용) · TARGET_ZONE_REACHED P3 부분청산(정책 v4) · ADD 확인봉 윈도 `manage.add_confirm_window_seconds`(U9-c: 구 `add_confirm_window_bars` 봉수 다이얼을 초로 전환, 540s 등가)
>    · secondary `pullback_room_ok`+근접 핀 · INVALIDATION_ZONE_APPROACHED 리스크-증가 차단 · 사유 5분리.
>    진입 = band_drift N회 후 은퇴 `entry.band_drift_max_holds` + 심볼 점유 해제 + 체결 시점 호가 원장.
>    신호 = 확정봉 age 기준 admission bound(stale 셀 13% 중 ≥49.5% 해제 증명) · 워터마크 같은날 역행 흡수.
>    데스크 = 포지션 R/MFE/MAE/SL·TP 거리·비용 축·deny 전기간 census·깔때기·전략 payoff 위젯 + 브리핑
>    crypto-first 재배치 + 렌더(관찰탭 TypeError·차트 재생성·17곳 diff 가드·hidden 폴링). 검수 =
>    safety-auditor + quant-reviewer 2렌즈 REFUTE(S0 0, accepted S2 반영) + 로컬 deepseek 14b(구체 findings 0).
>    **[~] 이유 = 재기동 전 라이브 무효 + 효과 미측정.** 기각·되돌림: INVALIDATION_ZONE 부분청산 승격(근거로
>    기각), 블렌디드 스톱 R-재투영(해석적 no-op 증명 후 코드 전량 복원). 미착수 = 공격 티어 다이얼·
>    `max_daily_loss_fraction`(대표님 판정) · maker/passive 실행·depth 분할 · 셀 졸업 coarse 재정의 ·
>    watch 레인 reducer 시계 순서 결함 · per-tier venue bracket. 증거 =
>    [세션 결과](../pipeline/results/session_20260903_thirty_percent_campaign.md).
> 14. [~] **C-1 2차·3차 — 뉴욕 세션 공급 봉합(09-04) → "매매 개판" 부검·갈아엎기(09-05) → 2렌즈 검수 교정(09-05):**
>    09-04 = regime 합의 교정(중립/기권 축 defer·Hurst 실질 침묵)·B 돌파 종가-수용 진입·기권 계측 정직화·
>    6심볼 관측 집중(`93f4c0a3`). 09-05 부검(09-04 재기동 후 equity −6.0%, 12포지션 중 이익 1) 근본 = 시장관 층
>    부재·regime lag 위 풀백 롱 6/6 손실·진입 추격+레그당 발자국 다이얼 미활성(→ `runtime_tuning.json` 0.10)·
>    관리 홀드 93%·11.3h 정지. 전수 감사(무기 19·데이터·관리) 횡단 결함 C1~C4 → 배치 1~3 실구현(`31d21e4c`·
>    `4f99699b`·`dcc70b08`): 06 RR 하드 게이트 · `observe/market_view.py` 시장관(BTC bias·변동성 정규화 RS·
>    BTC 고정+롱/숏 선별·노출 예산) · `StrategyState.PASSIVE_OBSERVE` ACTIVE 7/PASSIVE 12 · A6/BM2/RF3/B/S/L1
>    수정 · OBI 500·LSR 중복 제거·tickSize·계정/계정 divergence · 공개 WS 평면(`binance_streams.py`) ·
>    `learn/excursion_stats.py`+charter shrinkage 점화(정책 v5) · 일일 자가복기 00:05 KST · ctl `bot keepalive`
>    (수동 stop = 부활 금지) · DOGE 제외. 재기동 07:38 KST(시장관 첫 틱 활성). WS 실측 = 이 호스트에서
>    markPrice/kline 프레임 0(bookTicker/depth 만) → 무배달 스트림 격리 + `live_quote_mid`(`_arm_stop` 가드만 —
>    프레임 mark 교체는 09 원장 lookahead 라 보류). **2렌즈 REFUTE(safety+quant) S0 0 · accepted 전건 교정**:
>    노출 예산 단위(R=기준 트레이드 배수, 첫 판은 자본비율 vs 2.0 으로 발화 불가)+넷→gross 3R · RR 게이트 두 다리
>    불리한 진입가 앵커+tail 무장 스톱 환산 · ADD 레인 RR · 시장관 stale=설정 주기×3 · B 최신봉 재판정 ·
>    재동기화 `CooldownRequired` · 04 강등무기 deny-list · RS 전 호라이즌 · charter 곱 클램프. **라이브 사고 1건
>    (09-05 08:19~08:43)**: 로컬 호가북이 diff 프레임마다 전체 북을 정렬·객체화해 수집 스레드 CPU 91% → manage
>    워커 사망 → kill 래치. py-spy 로 확정, 교차 검사 O(1) 로 수정(`ad4f210e`), 재기동 후 최고 스레드 8%.
>    **[~] 이유 = 효과 미측정(2주 표본 전 단정 금지) + 미완: κ 정규화 분모·giveback 자체 k·RS 초과수익 분모·
>    공급 축소 census·keepalive 활성(control 레지스트리, 타 세션)·OBI 1000/tickSize 소비·maker resting.**
>    **09-05 오후 분석 알고리즘 전수 감사(3렌즈 → 측정 → 코더 5)**: 레벨북 교차-TF 동종 병합(`levels/book.py`) ·
>    04 목표 하한 = 06 자(`StructuralTargetPolicy.min_reward_to_risk`/`stop_fraction_by_style`, 13무기+pattern_retest+R_gex) ·
>    day/swing TP H1+ 필터 · 레짐 리플레이 ADX 단독(Hurst 21→1/프레임) · 앵커 bias 흐름 = `bar_delta_ratio` ·
>    RSI 무변동 None · H4 공급 바닥 · `cost_r_tail` q90 · edge_sizing 실행 tail 배선 · 데스크 차트 = zones. 측정으로 기각 =
>    Hurst→VR(VR z* decisive 0%)·ER 축(선행 0~1봉)·θ 프로미넌스 게이트(22→20). 판정 대기 = swing k 2→3(1h 선 22→13)·
>    bootstrap_mult·monotonicity 히스테리시스. 신설 측정기 = `scripts/analysis/regime_axis_census.py`·`score_calibration.py`.
>    증거 = [부검](../pipeline/results/session_20260905_trading_postmortem_and_redesign.md) ·
>    [감사·수술·검수](../pipeline/results/session_20260905_full_audit_and_surgery_plan.md).
> 15. [~] **C-1 4차 — 라이브 결정 프레임 + HTF 구조 반전 disqualifier (09-05 저녁, 대표님 `/goal` "일일 50% 이상 ·
>    데이터 수집 반영 · 실시간 진입 · 진입 중 필요 데이터 계속 호출해 포지션관리에 참고"):** 착수 실측 = 재기동(13:23) 후
>    6.4h 06 도달 0건 · 당일 인텐트 2건 전부 `band_drift_expired`(45s mark 트리거 → 5s 뒤 live mid 밴드 밖). 문제 클래스 =
>    **판정 시계가 45s REST 스냅샷에 묶임**(watch·manage 가 같은 mark 를 9번 재판정). 반영: (S1) `observe/live_frame.py`
>    `overlay_live_quote` — 스트림 호가 mid 를 `mark` 로 덧씌운 **파생 코히런트 스냅샷**(captured_at/coherent_watermark 를 호가
>    시각으로 전진, `frame_id~live:<ms>`, 캔들 불변) → 09 저널 `available_at`=`observed_at` 계약이 lookahead 없이 유지;
>    `app/ticks._live_frames`(watch, 기저 프레임 신선도 게이트 뒤) · `app/manage_execution._live_snapshot`(frame-age 게이트 뒤,
>    틱당 심볼 1회) · `ManageFrame.mark_basis` + 저널 sparse `mark_basis` · ADD latch/stop-no-effect/lifecycle prior = scan
>    frame 단위(`base_frame_id`) · 라이브 무지시 판정 창당 1회 저널 · kill-exit 추정/ADD 체결 기준가 = 스캔 mark(측정 정의 보존)
>    · 기저 라벨·frame id 헬퍼 SSOT = `observe/source_fields.py`(리프). (S2) `manage/disqualifiers` — A5/BM1(H1)·A6(H4) 선언
>    `*_bias_flipped`/`trend_alignment_ended` 를 `market_view.held_structure_direction`(EMA20/50 순서∧기울기∧prior 봉 hold)으로
>    평가, A5 는 분리 ≥ `htf_flip_min_separation_atr`(=A5 다이얼 1.0) 추가 → P1 FULL_EXIT · `disqualifier.v3` ·
>    `pullback_lost_ema20` 드리프트락 구멍 봉합. **2렌즈 REFUTE(safety+quant, opus) S0 0 · accepted 전건 반영**(§3-b) ·
>    deep-review 하니스는 Workflow 권한 핸들러 스키마 오류로 호출 불가(환경) · indie-review(gemma4:12b) finding 0.
>    **전체 회귀 `tests/auto_trade` = 6417 passed, 1 skipped(EXIT 0)** · ruff 22파일 clean · 신규 테스트 함수 57(삭제 0).
>    마감 probe 가 드러낸 **관제 CLI 결함 수정**: `./ctl` 래퍼가 psutil 없는 시스템 python3 로 실행돼 가동 중인 봇을
>    "❌ 미가동"으로 찍고 `restart` 가 lock 충돌로 불가능했음 → 래퍼 venv 우선 + `ProcessEnumerationUnavailable`
>    (열람 불가 = 판정 보류 rc 2, 상태 변경 전 검사) + 테스트 3 · `tests/test_crypto_ctl_lock.py` 등 3파일 144 passed.
>    **재기동 완료(대표님 직접, 09-05 22:05·23:51 KST) — 첫 3.5h 실측**: watch 심볼-틱 **99.7%**(12,578/12,620) 가 스트림 호가로
>    판정, quote-vs-mark median 1.06 bps · 04 물질화 109(전부 A6 XRP long, 런타임 레그 1 armed) · 05 `quarter-boundary cooloff`
>    hold 4회(봉경계 첫 10초) → **인텐트 0 · 06 도달 0**(세션 결과 §6). **[~] 이유 = 효과 미측정(2주 표본) + 공급 병목이 05 트리거×
>    쿨오프 상호작용으로 이동(원인 미확인 — 다음 수술 1순위, 트리거 assessment census 먼저).** 미착수 = C-4 라이브 북 소비(분포
>    측정 먼저) · C-5 이벤트 구동 스캔 · C-6 B measured-move 목표(기하 정책급) · MFE peak 출처 컬럼 · excursion 밀도 층화.
>    증거 = [세션 결과](../pipeline/results/session_20260905_2000_live_decision_frame.md).
> 16. [~] **C-1 4차-b — 05 공급 병목 원인 확정 + watch 레인 보류 census (09-06 01:35~, `/loop` 1회차):** 원인 = 쿨오프가
>    아니라 opportunity gate 의 **`market_view:not_selected`**(대표님 09-05 채택 V-3 유니버스: neutral → long=[BTC, RS 1위], short=[BTC,
>    RS 최하]) — 유일한 armed 레그(A6 XRP long)가 3.5h 동안 매 5s 틱 보류됐는데 **로그 0줄·원장 0행**(gate 분기가 조립 전 `continue`,
>    watch 요약은 쿨오프만 로그, durable 원장 부재 — `daily_self_review` 가 "미기록"으로 명시한 구멍). 교정(관측 클래스 전수, 규칙 불변):
>    `learn/watch_disposition.py`(신규 원장 `watch_dispositions.sqlite3`, 레그×단계×코드×시간버킷 upsert) · `WatchTickReport.leg_defers` ·
>    `ticks._record_watch_dispositions`(durable + 60s gate census 로그, fail-soft) · gate `not_selected` E-5 래치 로그 · bootstrap 배선 ·
>    일일 리포트 `candidate_defer_counts` 실건수 + "not_selected>0 ∧ 06 진입 0 → 대표님 판정" 규칙. 표적 109 passed · ruff clean.
>    **[~] 이유 = 재기동 전(census 는 신 코드 가동 후 쌓임) + 유니버스 규칙 ⓐ유지/ⓑ확대/ⓒ소프트 = 대표님 판정 대기(추천 ⓐ + 다음 수술
>    = 선별 심볼 위 03/04 공급: abstain `missing_required_evidence`·`regime_not_allowed`).** 증거 = 세션 결과 §7.
> 17. [x] **종료 경로 잔여 해소 — 텔레그램 데스크 stop 타임아웃 (09-06 02:45~, `/loop` 1회차):** 원인 = 데스크 `getUpdates` 롱폴
>    보류 25s/HTTP 35s vs 워커 그룹 종료 예산 15s(잔여분 상속, `stop()` 은 loud raise) → 조용한 채팅에서 재기동마다 구조적으로
>    `RuntimeCleanupError`(09-05 23:51 실측 stopping→failed 15.0s). 해결 = `telegram_desk.poll_timeouts_for_shutdown_budget`(HTTP =
>    예산−3s, 보류 = HTTP−4s → 8/12s) · 기본값 교체 · bootstrap 이 `worker_group.SHUTDOWN_DEADLINE_SECONDS`(공개 별칭)를 빌더에 주입 ·
>    `request > poll` 검증. 테스트 +5(유도·드리프트락·env 상속·거부·진행 중 폴 풀림 실행 + 09-05 실패 재현) → 표적 47 passed. 로그 위생
>    판정: DGS10 DEAD = FRED `HTTP 500` 외부 장애(VIXCLS 도 간헐) 변경 0 · portfolio_reducer 역행 WARNING = 설계된 허용 변경 0. 증거 = 세션 결과 §8.
> 18. [~] **3차 이월 ①② — κ 정규화 분모 + giveback 자체 k (09-06 03:15~, `/loop` 1회차):** `manage/charter.kappa_scale_for` 단일 정의 →
>    exit-review 가 저널 출생 `charter_kappa` 로 excursion 행에 `kappa_scale` 기록 → 계수 = κ-정규화 give-back q75 / book(`peak_giveback_norm_q75_r`),
>    k 는 정규화 give-back 위에서 측정(net_r 프록시 제거, 레거시 행 제외), 계수 identity 에 각 행 κ + 전역 k 결속, `record()` κ 백필/충돌, 스키마
>    제자리 마이그레이션. **2렌즈 REFUTE S0 0·S1 2 반영**: give-back k 붕괴(픽스처 0.082 → 두세 표본으로 cap 클램프 끝) → 소비자 k 하한 =
>    calibration 문서화 하한 150(`coefficient_evidence`, 승격 전 계약 — 라이브 가중 변경 전과 동일) · n 을 정규화 코호트 `normalized_n_eff` 로.
>    잔차 정직화: 노이즈 하한 지배 코호트(κ<0.625, 71%)는 1/κ 잔차(정확 분모 = 포지션 자신의 `giveback_cap_r/book` — 저널 미탑재, 후속). 표적
>    384 passed. **[~] 이유 = ⓐ 정확 분모(저널 `charter_giveback_cap_r`)·절단 보정 후속 ⓑ 하한 해제(승격) = 대표님 판정 ⓒ 라이브 census 1행·계수
>    0행이라 실측 k 미확정.** 증거 = 세션 결과 §9.
> 19. [~] **3차 이월 ③ RS 초과수익 분모 — 측정 먼저 (09-06 04:10~, `/loop` 1회차):** 원장 `market_view_json` 8,062행은 `rs_rank`
>    만 담아 대안 서열(초과수익 변동성 분모)을 오프라인에서 계산할 수 없었음(실측) → `MarketView.rs_inputs`(앵커·심볼별 수익률·gk_vol·
>    `h1_close_time`, 제외 심볼 포함, 추출만) 를 payload 에 내구 기록. 규칙·선별 불변, 소비자(데스크·리포트) `.get` 기반 무영향. 테스트 +2 ·
>    표적 180 passed. **[~] 이유 = 데이터 축적 후 두 서열 비교(순서 상관·상/하위 일치율) → 교체 판정.** 증거 = 세션 결과 §10.
> 20. [x] **검수 보류분 ③ 무효화 mark-폴백 census (09-06 04:22~, `/loop` 1회차):** 라이브 프레임 뒤 `closed_confirmed:None`(확정봉 미가용 →
>    mark 폴백) 판정은 5s mid 표본이라 민감도 9× — `decision_contexts.firing_facts[].evidence_refs` 가 그 기저를 내구 보유(라이브 400행 실측).
>    일일 리포트 `_policy_version_cohort` 같은 패스에서 `manage.policy_versions.invalidation_basis`(발화 사실 수·기저별·mark_fallback_rate, 0/0=None)
>    산출. 봇 코드 무변경(리포트만) · 테스트 +2 · report+desk 124 passed. 나머지 보류분(MFE peak 출처 컬럼·excursion 밀도 층화)은 effect store
>    스키마/임계 판정이 필요해 후속. 증거 = 세션 결과 §11.
> 21. [x] **05 공급 깔때기 census — watch 레인 EVENT/NOOP 단계 (09-06 09:40~, 재기동 후):** #16 의 보류(gate/watch) census 만으로는
>    "물질화 → approached → armed → intent 중 어디서 멈추나" 가 안 보였음(시나리오 행은 reap). `learn/watch_disposition` stage 에 `event`/`noop`
>    추가(동일 upsert 키) · `app/watch` 가 레그 생애 이벤트(`leg_approached`/`leg_armed`/`intent_emitted`…)와 대기 NOOP 을
>    `WatchTickReport.leg_dispositions` 로 보고 · `ticks` 가 전부 기록 · 일일 리포트 `events`/`watch_noops`/`funnel_by_cell`(심볼×전략).
>    전체 회귀 6603 passed · 커밋 `f3d2e6c8`. 증거 = 세션 결과 §13.
> 22. [x] **manage 저널 DIVERGENCE 클래스 원천 제거 + 라이브 프레임 "결정 시각 읽기" (09-06 10:00~, 재기동 후 실측):** ① 스캔 프레임 재틱은
>    decision_id 가 같지만 레코드는 같지 않음(`conviction_delta`/`signal_opposite_expected`/`outlook_conformance` 가 스트림 평면에서 틱마다
>    드리프트) → 같은 id 두 번째 쓰기 = `DecisionJournalConflict` ERROR 5s 마다 + 가짜 `manage.decision_divergence` 이벤트(09-06 01:01:33~48Z
>    BNB ×4; 클래스는 09-02~09-04 에 이미 50건). 라이브 프레임용 hold 메모를 두 프레임 종류 공통 `(창, basis, version, situation, action, reason)`
>    **집합** 메모로 일반화(`_hold_window_memo` — 창당 scan 1 + live 1 레코드 밀도 유지, scan→live→scan 플리커에도 재충돌 없음). ② 같은
>    분에 watch 레인은 60/60 심볼-틱 live 인데 manage 레인 BNB 는 scan 22 / live 15 — 룩어헤드 가드가 호가 venue 시각을 틱 시작 `now` 와
>    비교하는데 포지션·펀딩 sqlite 읽기와 앞 포지션 판정(실측 ETH→BNB 112ms) 뒤에 읽으니 최신 호가가 "결정 시각의 미래"(호스트 시계 +18ms·
>    편도 ~35–55ms·73~440 호가/s) → 45s 스냅샷 mark 로 폴백. `_run_once` 가 `now` 직후 전 심볼 라이브 프레임을 먼저 해소(`_live_tick_cache`
>    선채움). bookTicker 갭 실측(공개 WS 60s): 5심볼 전부 max gap ≤0.75s → 1.0s 신선도 캡은 원인 아님(변경 0). 테스트 +3(실패-먼저 확인).
>    증거 = 세션 결과 §14.
> 23. [x] **03 근접-실패(near-miss) census — "어느 가드에서 멈췄나"를 원장에 (09-06 13:xx~, 대표님 일괄 승인 후):** 24h census 에서
>    14/19 무기가 후보 0 인데 코드(`missing_required_evidence`≈`no_usable_detection`)는 "보고 못 찾음"만 말하고 어느 가드인지 없어
>    임계 수술 근거가 부재. `DetectionTrace`(detector 별 첫 실패 가드 1개) · `primitives.abstain`(한 줄 가드 유지) · 공용 `usable`/`candles`
>    사유(19무기 공통) · evaluator → `StrategyOpinion.detector_abstentions`(읽기 전용·정체성 불변) → `ScanDispositionRecord.near_miss` →
>    `scan_dispositions.near_miss_json`(run 확장 시 {detector:{reason:frames}} 합산·레거시 NULL=미계측·detector 당 16개 초과 `_other`) →
>    일일 리포트 무기별 `near_miss`(frames·uninstrumented·top 8). 패턴 가드 명명 이식 = **ACTIVE 7/7**(L1 4분류·A6·B·A5 + BM2·RF3·S `accb6b1a`) + **PASSIVE 12/12**(`a721e103`: 264 개 `return None` 중
>    184 곳 명명·78 곳 공통/헬퍼 경로 bare, 헬퍼 4개 context 인자, 가드 순서·임계 불변, 도달가능성 테스트 +13) = **19/19 계측**. 테스트 +22+13 함수 · ruff 신규 0.
>    ✅ 4차 재기동(14:47 KST, PID 37760)으로 census 가동(첫 2스캔 96행) · ✅ 6차 재기동(09-07 00:09 KST, PID 36000)으로 19무기 실사유 착륙(`uninstrumented` 0). 증거 = 세션 결과 §15·§16.
>    ✅ 잔여 위험 전부 해소(`f440e75d`, 7차 재기동 09-07 01:07 KST): 복합 코드 19곳 → 조건부 단일 코드(§3-K 클래스 전수) · 리포트 `frames` = detector 별 최대(4× 부풀림 제거,
>    `frames_by_detector`) · "`atr_unavailable` 영구 0" 주장 기각(무변동 창에서 None) · push. **census 예비 판독(50분·115 run, 세션 §16-b 표)**: 임계 가드 단일 병목 = RF3 `rf3_z_threshold`
>    2.0(100%) · RF4 `rf4_funding_overheated` 0.0005(100%) · RF6 `rf6_lsr_*_extreme`(100%) · RF1 `rf1_vwap_adx_max` 20(94%) · BM1 봉 형상 밴드(92%) · L3 `trendline_volume_ratio` 1.2(62%) ·
>    B `breakout_volume_ratio` 1.5(44%). 판정: 문턱 완화는 진입 정책급(0-A) — census 는 첫 실패 가드만 있고 **마진 분포**가 없으므로 다음 슬라이스 = 임계 가드 마진 계측(#24) → 09-08 리포트로 순위 확정.
>    같은 턴의 승인 이행: 3차 재기동(PID 27036) · push(53 커밋) · `deepseek-r1:7b` 설치 · 사이즈 하한 = 변경 없음(09-03/04 증거금 포화 한정) ·
>    유니버스 ⓐ 확정 · 계수 승격 보류.
> 24. [x] **03 임계 가드 마진 census — "문턱을 x% 완화하면 몇 프레임이 통과하나"를 원장에 (09-07 01:2x~02:2x, 대표님 "남은 위험 해결하고 다음 작업"; 커밋 `af8a4b0d`, 8차 재기동 02:10 KST 로 착륙 — 첫 스캔 102행 중 58행 마진 보유·`>1.00` 0):** #23 census 는
>    첫 실패 가드의 **이름**만 있고 문턱 대비 **거리**가 없어 완화 근거(0-A: 직관 하드코딩 금지)가 성립하지 않는다. 계약: `primitives.abstain(context, code, margin=)`
>    (measured/threshold, above_max 는 역수 — 1.0 = 문턱, 가드가 비교한 값으로만·분모 양수일 때만) → `DetectionTrace.margin_for`(첫 사유에만 동반) →
>    `StrategyOpinion.detector_abstention_margins`(정체성 제외) → `ScanDispositionRecord.near_miss_margin` → `scan_dispositions.near_miss_margin_json`
>    `{detector:{reason:{bin:frames}}}`(고정 5빈 `<0.50 / 0.50-0.80 / 0.80-0.95 / 0.95-1.00 / >1.00`, run 확장 합산·레거시 NULL=미계측) → 일일 리포트 `margin_bins` +
>    `relax_admits`(5%/20%/50% 완화 시 통과 프레임 하한). 코드 키는 그대로(분리 채널). 무기 이식 = 19무기 임계 가드 전수(§3-K). 판정 규칙: 완화는 **마진 분포 + PASSIVE 통과분의
>    가상 결과(도면 MFE/MAE) 채점** 후에만 — 이 슬라이스는 계측까지. 19무기 79 마진 사이트(L1·L2 임계 가드 없음) · 테스트 +14 코어 + 무기별 정확값 · 전체 회귀 7078 passed.
>    증거 = 세션 §16-c. 다음 = 09-08 00:05 리포트 `relax_admits` 판독 → 후보 순위 확정 → PASSIVE 통과분 가상 결과 채점 경로 설계.
> 25. [x] **Replay Lab 로 완화 다이얼·PASSIVE 무기 채점 (09-07 02:2x~03:4x, `1a1a6da4`):** 저장 프레임 재실행은 불가(스냅샷 직렬화 없음, 요약 3일 보존)이고 PASSIVE 는 04 에서
>    `passive_observe` 거절이라 라이브 원장으로는 가상 결과가 없다 → 리플레이(공개 아카이브 5년·`parameter_overrides`·LATTICE)가 유일 경로. 구현: `StrategyBundle.force_state` → `assemble_weapons(force_state=)`
>    (fail-closed 좁힘·state→parameters) · 드라이버 `exit_review` lane(MFE/MAE 평면) · `quant_report.excursions`. 파일럿(ETH, 틱당 ~0.07s → 30일 ≈ 10분): RF3 z 2.0→1.6 = 마진 빈 예측대로 후보 +0(**기각**,
>    병목 = 레짐 게이트 72%) · BM1 강제-ACTIVE 30일 = 시나리오 3·트리거 0, 형상 20% 완화 = 후보 +0(다음 가드로 이동, **기각**). 교훈: 창 ≥ H1 워밍업 6일 + 관측 2주. 증거 = 세션 §16-e/f.
>    다음 = 라이브 `relax_admits` 에 `0.95-1.00` 빈이 실린 셀(RF6 lsr·A6 ema_touch 등)을 같은 절차로 · 체결 무기 A6 런으로 excursions 실증 · desk_data 번들 생성기에 force_state 노출.
>
> **현행 큐(2026-08-18):** P2-D0/I10a 증거 결속·복구 → O6 단일 revision → M7 operational
> proposal → D1 promotion baseline → 보존 Replay/WFA·holdout → promotion-grade paper-shadow 검증.
> 자동 reverse와 `drawdown:` kill은 대표님 후속 판정으로 철거·은퇴했으므로 이 큐에서 복구하지 않는다.

> **🔴 2026-08-01 대표님 방향 전환 (아래 구 큐를 override):** "전략은 일단 다 없애버리고 아예 그냥
> 백테스팅 프로그램 개발하고 거기서 백테스트 돌리면서 전략 하나하나 수립하는거로 하자."
> → **현행 실행 큐 = [`11_replay/plan.md`](11_replay/plan.md)** (R0 조사 → R1 Replay Lab 뼈대 →
> R2 전략 재수립 루프 → R3 코덱스 findings 해소 + A-트랙 앱 네이티브화·최적화 병행).
> **Replay 실행은 2026-08-18 대표님 지시로 중단·보존 상태다.** 봇 정지 상태(2026-08-01, 포지션 0) ·
> 장기 데이터셋과 완료 런은 D1 이후 WFA/holdout 캠페인에서 재사용한다.

#### Phase 2-G0 promotion-grade evidence 큐 (2026-08-18 현행 재분류)

1. **Phase 2 승격용 데이터 준비:** 아래 단일 큐 P2-D0/I10a→O6→M7→D1을 구현·재생 검증한다.
   M10 manage-core·M6 SAME-side secondary·KX daily_loss/counterfactual은 완료됐고, 자동 reverse와
   `drawdown:` 신규 trip은 대표님 후속 판정으로 철거·은퇴했으므로 다시 만들지 않는다.
2. **promotion-grade 데이터 누적:** D1 통과시각을 기준선으로 기록한다. 기존 누적분은 결정론적 manager
   진단용 provisional 데이터로 보존한다.
3. **후속 알림 슬라이스:** core 준비 큐 뒤 V3 일일 다이제스트·풍부화 알림을 진행한다.
4. **Stage 4:** 충분한 표본 뒤 nested WFA·untouched holdout·net-R 수익 게이트를 실행한다.

### Phase 2 승격용 데이터 준비 큐 (2026-07-26)

> 상세 감사: [`session_20260726_0730_deferred_contract_shadow_readiness_audit.md`](../pipeline/results/session_20260726_0730_deferred_contract_shadow_readiness_audit.md).
> **캠페인 게이트 SSOT(대표님 승인 07-26)**: 이 큐는 [`DESIGN_PROFIT_BREAKTHROUGH.md`](DESIGN_PROFIT_BREAKTHROUGH.md)
> G0~G5의 G0에 해당한다. G3 사이징은 G1 실측 뒤 점화 승인, `daily_loss:` 처분은 적용 완료,
> M7 외부 LLM 제품 결정은 승인됐다. 07-26 `drawdown:` 승인은 08-04 영구잠금 제거 지시로 supersede됐다.
> P2-D0-a(스캔 분모)는 `8c2a16d2`로 배포·수집 개시.
> 구조·생산자·journal·replay·검증기는 데이터 전에 완성한다. 데이터 뒤로 미루는 것은 임계 튜닝, 실제
> LLM 신뢰 가중과 최종 성능 판정뿐이다. `drawdown:` flatten은 08-04 은퇴 계약으로 승격 대상이 아니다.

1. [~] **P2-D0 evidence capture + I10a recovery:** scan 분모(candidate/abstain/defer/reject/error), decision-time feature·
   missingness·threshold margin, 06 deny, actual fill, counterfactual, capture-completeness를 append-only 보존.
   **DC1+Capture/Join [~] (2026-08-09):** manage flow 원자료·표본/기준선·PIT availability, 전 producer의 exact
   versioned 3상태 배치, firing/elected/suppressed lattice, resolved config/input/code cohort를 기존 decision journal의
   원자적 1:1 child로 배선했다. 저장 입력만 쓰는 classifier→resolver→playbook full replay와 read-only journal audit,
   scan/manage/risk/effect/fill/funding/outcome/exit-review/counterfactual capture receipt, append-only effect transition,
   revision-aware fee·funding·slippage·book economics, calibration/exit-review content-bound source join까지 착지했다.
   전체 P2-D0는 exact multi-parent protection expectation, capture root/content digest 완전 결속, suppressed/reversal
   counterfactual, disk-full·backup/restore recovery matrix가 남아 계속 열린다.
   소유=[09 plan](09_learn/plan.md#phase-2-선행-p2-d0--승격용-evidence-capture-계약-2026-07-26)+
   [10 plan](10_infra/plan.md#i10a-phase-2-evidence-durability--recovery-matrix-2026-07-26).
2. [~] **P2-O6 EVENT_WINDOW:** credential-free 일정 producer와 versioned `EventWindowFact`는 구현됐다.
   typed fact를
   snapshot→scenario→risk→manage→journal의 한 revision으로 연결. 소유=[01 plan](01_observe/plan.md#o6-현행-감사와-구현-계약-2026-07-26).
3. [x] **P2-M10 manage-core:** pending lifecycle 영속화·journal·새
   handle 전 상태 restart·실 CAS·NaN/inf·statement crash). 2026-08-06에는 watcher closed-bar 생산과
   entry claim/accept/fill terminal TOCTOU·restart도 추가 잠금했다. evidence-plane 장애 증명은 item 1 I10a가 소유한다.
   [08-06 증거](../pipeline/results/session_20260806_0558_watcher_entry_terminal_fsm.md).
4. [-] **P2-M6:** SAME/OPPOSITE/CORRELATED 분류와 SAME-side secondary ADD는 완료. 자동 reverse는
   2026-07-29 대표님 판정으로 전면 철거했으며, 손절 뒤 새 03→06→07 판단만 허용한다.
5. [x] **P2-KX:** 실행가능 book·fee·impact·slippage·net-R would-flatten outcome join과 `daily_loss:`
   처분은 완료. `drawdown:` 신규 trip은 2026-08-04 은퇴했으며 재활성하지 않는다.
6. [ ] **P2-M7 LLM proposal:** durable outbox/trace, strict parser, deterministic fallback, 기존 manage
   lane 재주입; 노출증가는 06→07, risk-reduce는 기존 protective lane. 소유=[08 plan](08_manage/plan.md#phase-2-이월-계약-실행-슬라이스-2026-07-26)·[06 plan](06_risk/plan.md#m7-llm-proposal-consumer-계약-2026-07-26).
7. [ ] **P2-D1 data-ready E2E:** scan→manage→risk→effect→journal→outcome→restart semantic replay,
   PIT 위반 0·조용한 sink gap 0·필수 join closure를 증명한 뒤 promotion-grade 누적 기준시각을 기록.

### 5. 이 문서를 어떻게 쓰나 (기준점 + 발산)

- **읽는 순서**: 이 절(북극성·경계) → §설계 철학(상위 계약) → §파이프라인·§Phase(상세) → 각 층 `plan.md`(슬라이스).
- **발산은 권장이다**: 매 슬라이스마다 idea-research 1회(생성적 렌즈) · SOTA/문헌 재조사 → 1:1 비교 → 실보완 · **예시는 포인터일 뿐 문자 구현 금지.** "1을 시키면 10" — 좁게 구현하지 말고 폭넓게 조사해 풍부하게.
- **넘지 못하는 선(밖)**: §8 anti-idea 원장(기각된 것 되살리기 금지) · 안전 불변식(mainnet·kill·SL·청산버퍼) · env 정책(파이프라인 토글 신설 금지, 전략층만 on/off).

---

## ★ 설계 철학 — 공격성 × 선별 (대표님 2026-07-16, 캠페인 상위 계약)

> 이 절이 PLAN·전 층 Goal 위에 얹히는 **북극성 계약**이다. 각 층 설계가 이 철학과 충돌하면 이 절이 이긴다.

### 북극성

**적은 심볼(코어 6) · 큰 진입 · 큰 레버리지 · 고품질 진입 다회 → 큰 수익.**
이 봇을 만드는 이유 자체가 "좋은 자리를, 크게, 반복해서" 잡기 위함이다. 소극적 분산·소액 연습이 아니다.

### 모순 해소 — 안정성은 "작은 사이즈"가 아니라 "진입 선별"에서 온다

지난 실패의 정체: 전략·관리가 부실한 상태에서 시드 10%·1배로 들어가도 **안정적으로 손실이 누적되어 사망**했다.
작게 넣는 것은 사망 *속도*만 늦출 뿐 *방향*을 못 바꾼다.

- **작은 사이즈는 리스크 관리가 아니다.** 부실한 엣지를 작게 반복 = 안정적 마이너스 = 결국 사망.
- **진짜 리스크 관리 = 진입 선별력.** 어차피 잃을 자리(불나방)엔 **아예 안 들어간다.** 저품질 신호 = 진입 0. 작게도 안 넣는다. **단 "저품질"의 정의 = 구조적 결격(무효화 조건·required evidence 부재·geometry 불가 — §최종목표 구조확정 5)이지 낮은 점수가 아니다** — 점수-임계로 진입을 차단하면 그 점수가 진짜 나쁜지 검증할 데이터가 영원히 안 쌓인다(검열). 점수는 차단 권한 없음, 무효화 조건이 차단한다.
- 공격적이라고 이상한 신호에 매매하지 않는다. 공격성 ≠ 남발.

### 공격성의 자리 = 검증된 순비용 edge를 하드 상한 안에서 활용

- 공격성은 `EdgeEstimate.net_lcb_after_cost > 0`과 `ExecutionFeasibility`를 통과한 뒤 적용한다. 신호 grade는 설명·귀속용이며 경제적 edge나 사이즈의 대리변수가 아니다. **단 콜드스타트(페이퍼 학습기)는 §최종목표 구조확정 3(부트스트랩)을 따른다** — edge 게이트는 셀별 n_eff 졸업 후 arm, 그 전엔 base_R 고정 + 기록(게이트가 n=0에서 매매0을 만드는 순환 차단).
- 최종 허용량은 `min(edge_budget, depth_capacity, margin_cap, trade_risk_cap, liquidation_cap)`이다. Kelly와 grade는 이 하드 상한을 올릴 수 없다.
- 큰 레버리지 = 큰 notional을 제한 증거금으로 감당하는 **수단**. **실제 트레이드 리스크 = notional × SL 거리(R).** 따라서 레버가 클수록 **SL 규율 + 청산버퍼**가 *더* 중요하다. 공격성은 이 하드 안전선 **안**에서만 커진다.

### 골격 최우선 — 좋은 전략이 빛나려면 마찰 0의 뼈대

신호를 부드럽고 정교하게 **관측·포착·조합**하는 골격이 먼저다. 골격이 정교해야 제대로 된 전략이 빛난다.

```text
observe    신호 수집  — 기존 신호 엔진 = 탐지기(detector)로 강등, 독립 "발주" 권한 회수
   ▼
strategy   전략별 detector 실행 → 구조화 의견  — 단일 엔진 발주 불가, 전략별 필수 증거 계약
   ▼
scenario   그 진입신호 기준 매매 도면 1장 — SL/TP 창의적 산출·1·2차·불타기
   ▼
manage     시나리오 기준 포지션 관리 심화 — winner를 크게(payoff 소유), SL no-retreat
```

**엔진 개혁의 핵심:** 지난 "전략 개판"의 정체 = 엔진들이 각자 독립 발주하거나 서로 다른 주문 경로를
가진 구조다. V3는 엔진을 **의견 생산자**로 제한하고 주문 권한을 05→06→07에 집중한다. 전략별로 필요한
evidence와 disqualifier를 명시하되 보편적인 탐지 개수 K-of-N은 두지 않는다. 강한 standalone 전략도 자기
AcceptanceSpec과 비용후 edge를 통과할 수 있고, 약한 탐지를 여러 개 모았다는 이유만으로 통과할 수 없다.

### 진짜 알파가 사는 곳 (창의·딥)

전략 조합 규칙 · 시나리오 설계 · **SL/TP 산출** · 관리 심화 — 여기가 깊고 창의적이어야 한다.
수익은 사이징 공식이 아니라 **이 품질**에서 나온다. 사이즈/레버는 그 품질을 증폭할 뿐이다.

### 불변 (공격성이 못 넘는 하드 안전선)

mainnet 차단 · kill 우회 금지 · **mutation 단일경로(모든 mutation=07 경유; 리스크-증가=(05|08)→06 필수, 리스크-감소=08→07 보호경로·kill 불차단 — §최종목표 구조확정 2)** · SL no-retreat · **청산버퍼(큰 레버리지의 생명선)**.
공격성은 사이즈/레버 노브이지, 이 하드 안전선을 여는 열쇠가 아니다.

### ★★ env 정책 — 하나의 시스템, 전략층만 on/off (대표님 최우선 원칙)

> **이게 제일 중요하다.** 파이프라인은 기능 모음이 아니라 **하나의 매매 시스템**이다.

- **파이프라인 각 층(01·02·04·05·06·07·08·09·10·00)은 시스템의 필수 장기(organ)다** — 켜고 끄는 선택 기능(feature toggle)이 아니다. observe·levels·scenario·entry·risk·execute·manage·learn·infra·app 은 **항상 있는 뼈대+살**이지, `*_ENABLED`로 끌 수 있는 옵션이 아니다.
- `***_ENABLED` 방식 토글 신설 금지** (파이프라인 전체). 구식→신식 개편은 토글이 아니라 **교체**(구 코드 삭제, 되돌림=git revert). *(구 live의 ~60개 `CRYPTO_*_ENABLED` 방식 플래그를 V3로 이식하지 않는다 — 대부분 항상-ON 시스템으로 흡수하거나 삭제.)*
- **on/off가 허용되는 유일한 곳 = 전략층(03)** — 개별 전략/무기를 로스터 `state`(ACTIVE/DISABLED)로 활성·비활성. 그게 "무기 선택". 이것만 켜고 끄는 대상.
- **env에 들어가는 것 = 세부 튜닝 수치값만** (theta·k·weights·buffer·fraction·threshold·밴드). 이건 섀도우로 돌리는 **다이얼**이지 기능 **스위치**가 아니다. "하드코딩 금지 진의 = 직관 magic number 금지이지 튜닝 수치 env 노출 금지가 아님."
- 안전 clamp([0,1] 등)·runtime 상태(kill 활성/포지션 상태)는 토글도 튜닝도 아니다 — 시스템 불변 장치.

### 수익 게이트 (배관검증 ≠ 수익검증)

각 층 완성조건의 "스모크 통과"는 골격이 도는 증거일 뿐, 돈 버는 증거가 아니다.
**cutover 전, 페이퍼에서 (전략×상황)별 net-R·payoff가 목표를 넘겨야 한다**(§3 Phase 6 · §4 횡단). 큰 레버리지는 엣지를 증폭하므로, 엣지가 음수면 증폭도 음수다 — 수익 게이트는 공격형에서 더 중요하다.

---

## 0. 구축 방법론 (전체 시스템)

```text
① 최종 구현 형태 (각 층 Goal.md)     ← 상위 철학 반영 완료
② 세부 구현 계획 (층별 plan / 슬라이스)
③ 슬라이스마다 자료조사 → 구체화 → 구현 → 검수 → 계약·안전·회귀 확인
```

- **Goal = "다 됐을 때 시스템이 무엇인가"** — 입출력·경계·불변·완성조건 + **이 층이 수익 4레버(빈도·payoff·승률·비용) 중 무엇을 움직이나**.
- **Plan = Goal을 체크리스트·순서로 쪼갠 것** — Goal과 충돌 시 Goal 우선 개정.
- **코드 = Plan 슬라이스 단위** — 라이브 V2(`trade/`·`bot_app/`)는 `5dbc104`로 purge됨(이관 완료). 성능 방향 변경은 전체 파이프라인과 shadow 체결 모델이 닫힌 뒤 AcceptanceSpec으로만 한다.
- 순서 감각: 형태 확정(전 층 Goal) → **골격 마찰 제거(01·03 신호 파이프)** → 중심(04·03) → 벽(06·07) → 진입(05) → 관리 심화(08) → app 조립.

### 층별 Goal 최종형태 상태


| #   | 층        | Goal 최종형태      | 비고                                 |
| --- | -------- | -------------- | ---------------------------------- |
| 00  | app      | [x] 2026-07-16 | 오케스트레이션 only                       |
| 01  | observe  | [x] 2026-07-16 | 시점·출처·품질이 있는 사실만                   |
| 02  | levels   | [x] 2026-07-16 | VPVR major SSOT (SL/TP 앵커)         |
| 03  | strategy | [x] 2026-07-16 | detector 실행 → 구조화 전략 의견            |
| 04  | scenario | [x] 2026-07-16 | ★사건·자본·불타기·SL/TP 정수                |
| 05  | entry    | [x] 2026-07-16 | Fire + leg 요청 (정밀 자리)              |
| 06  | risk     | [x] 2026-07-16 | edge/capacity min-combine + 하드 안전선 |
| 07  | execute  | [x] 2026-07-16 | paper 섀도우 @ mainnet only (구조확정 4) |
| 08  | manage   | [x] 2026-07-16 | **관리 심화 · payoff 소유**              |
| 09  | learn    | [x] 2026-07-16 | point-in-time 원장 + AcceptanceSpec  |
| 10  | infra    | [x] 2026-07-16 | env·state·ws (코어 6)                |


**다음 단계:** 전체 작업 순서·방향·목표 = **§2 작업 순서 (마스터 로드맵)**. 현 위치 = Stage 0(설계·조사 완성). 세부 슬라이스 설계는 그 순서를 따른다.

---

## 1. 파이프라인 맵 (번호 SSOT)

```text
00_app        루프 조립만 (마지막)
01_observe    시장·거시 + 순수 심볼 관측 사실
02_levels     큰 S/R · VPVR (SL/TP·앵커 좌표)
03_strategy   전략 detector 실행 → 구조화 의견     ★골격 품질
04_scenario   전략 1:1 시나리오 · 도면 SSOT       ★중심 (SL/TP 산출)
05_entry      Fire(존·무효) + 1·2차 진입 함수 (정밀 자리)
06_risk       edge/capacity 기반 sizing + 하드 안전선 ★공격성의 자리
07_execute    섀도우 executor (paper @ mainnet 데이터 — 실발주 차단, 구조확정 4)
08_manage     동적 21 상황 → 액션 · winner 극대화   ★payoff
09_learn      불변 사건·귀속 + anti-overfit 검증
10_infra      env 코어6 · state · ws
```


| #   | Goal                                       | 코드                                  |
| --- | ------------------------------------------ | ----------------------------------- |
| 00  | [00_app/Goal.md](00_app/Goal.md)           | `00_auto_trade/src/auto_trade/app/` |
| 01  | [01_observe/Goal.md](01_observe/Goal.md)   | `…/observe/`                        |
| 02  | [02_levels/Goal.md](02_levels/Goal.md)     | `…/levels/`                         |
| 03  | [03_strategy/Goal.md](03_strategy/Goal.md) | `…/strategy/`                       |
| 04  | [04_scenario/Goal.md](04_scenario/Goal.md) | `…/scenario/`                       |
| 05  | [05_entry/Goal.md](05_entry/Goal.md)       | `…/entry/`                          |
| 06  | [06_risk/Goal.md](06_risk/Goal.md)         | `…/risk/`                           |
| 07  | [07_execute/Goal.md](07_execute/Goal.md)   | `…/execute/`                        |
| 08  | [08_manage/Goal.md](08_manage/Goal.md)     | `…/manage/`                         |
| 09  | [09_learn/Goal.md](09_learn/Goal.md)       | `…/learn/`                          |
| 10  | [10_infra/Goal.md](10_infra/Goal.md)       | `…/infra/`                          |


**mutation 단일경로:** 모든 mutation = `07` 경유 — 리스크-증가 `(05|08)→06→07` · 리스크-감소 `08→07`(보호경로, kill 불차단). (§최종목표 구조확정 2)
**신호 흐름:** `01 시장 사실 → 03 detector 실행·조합·등급 → 04 도면 → 05 fire`.
**무기 축(직교):** `…/weapons/<strategy_id>/` = spec+detectors+blueprint+trigger/invalidation 선언 1폴더 → app이 조립·완전성 boot fail-closed. 층은 organ(공유), 전략은 weapon(수직 플러그인). (§최종목표 구조확정 1)

---

## 2. 작업 순서 (마스터 로드맵 — 현 위치 → cutover)

> **이 절이 전체 작업 순서·방향·목표의 SSOT다.** 세부 슬라이스 설계는 이 순서를 따라 각 층 `plan.md`에서 진행한다(로드맵 확립 → 세부 설계, 역순 금지).
> **현 위치**: Stage 0~3 완료. **Phase 1(V3 이론적 완성) 게이트 7/7 통과(2026-07-20)** → 같은 날
> 05:04 V3 단독 운영 cutover(대표님 지시). 현재 = **Phase 2 paper-shadow 검증·수익 게이트 데이터
> 누적**. 최신 완료 증거 = 슬라이스 42 전체 완결(`1bb4e22`, 2209)·M9 학습 귀인(`87d3df6`)·슬라이스 43
> TP/SL 판단구역과 ADD retry 원자성 봉합 뒤 F축까지 완료했다. 최신 저장된 전체 회귀는
> `5935 passed, 1 skipped`(2026-08-18)다. 전체 제품 단계는 루트
> [`PHASE.md`](../PHASE.md)가 소유한다.
> *(원래 층 빌드순서 Phase 0-6 = 코어 구축 순서, 완료분은 §3 체크리스트에 보존.)*

### Stage 0 — 전 11층 설계·조사 완성 ✅ 완료 2026-07-17 (증거 = `pipeline/results/session_20260717_stage0_design_complete.md`)
- **방향**: 구현 전 **00~10 열한 개 층 전부**의 설계(plan 슬라이스=구현가능)·조사(research)를 완성한다. 횡단 설계(엔진분배·사이징·SL/TP)와 검수 findings(R1~R8)는 **해당 층에 녹여넣는다**(별도 트랙 아님). 발산·문헌조사 무겁게(§최종목표 5).
- **목표(done-when)**: **00~10 각 층** `plan.md` 슬라이스 = 구현가능 + `research.md` 완성 + R1~R8·횡단설계 반영. → Stage 1 단일 승인.
- **★ 각 층 설계 = 3-part (대표님 2026-07-16 — 기존 구현 검토 포함):** 각 층은 세 가지를 반드시 통과한다.
  1. **기존 구현 검토** — codex가 방향 확정 **전에** 만든 `00_auto_trade/<layer>` 코드가 **현 방향(북극성·설계결정·엔진분배·사이징·SL/TP)과 맞는지** file:line 대조. (4채널 검수의 R1~R8은 안전/정확성 축 — 여기선 **방향-정합** 축.)
  2. **보완 발굴** — 재조사 → SOTA/현 설계 1:1 비교 → **더 나은 아이디어·빠진 것**(생성적 렌즈, §최종목표 5).
  3. **설계 완성** — ①②+findings 반영해 plan 슬라이스를 구현가능 상태로. 기존 코드 처분 = 유지/수정/교체/폐기 명시.
  > 기존 코드는 출발점이지 정답이 아니다. Stage 2 구현 = 검토된 코드의 최소수정/교체(§9 재설계 도리), scratch 재작성 아님.
- **실행 순서 (설계 의존 웨이브 — 전 층 커버. 중간 "뭐부터" 확인 없음):** 각 층은 그 층 담당 채널이 위 3-part로 설계 완성. `[x]`=완료, `[~]`=진행, `[ ]`=대기.

  **Wave 1 — 기초층 + 횡단 조사 (병렬):**
  | 대상 | 설계 산출 | 채널 | 상태 |
  |---|---|---|---|
  | **01 observe** | 관측사실 계약 + **R6 lookahead 봉합** + split-9 수용(O7) | Claude | [x] 07-17 3-part |
  | **02 levels** | 좌표 계약(VPVR·SL/TP 앵커) + L6a LVN회피 쿼리·L6b uncertainty | Claude | [x] 07-17 3-part |
  | **10 infra** | durable store/outbox/env 코어6 + **R8 outbox·4축 AuthorityStore** | Claude+Codex | [x] 07-17 3-part |
  | 횡단→03 **엔진분배** | 57=전부 detector·observe-fact 0 확정 + split 9 | researcher | [x] A1 |
  | 횡단→06 **R4 사이징** | LCB=게이트·티어·shrinkage | Grok+Fable | [~] A2 이론 |
  | 횡단→04 **SL/TP** | 3자소유·VPVR·산출 알고 | Grok | [x] A3 |
  | 횡단→전층 **구조확정 3건** | weapons 플러그인·mutation 경로·부트스트랩 (§최종목표) | Fable(lead) | [x] 2026-07-17 |

  **Wave 2 — 신호·리스크·집행 (◄Wave1):**
  | 대상 | 설계 산출 | 채널 | 상태 |
  |---|---|---|---|
  | **03 strategy** | S9 weapons 콜로케이션(declared_trigger_keys·boot 불변식7)+S10 하베스트 H1~H4 | Codex+Claude | [x] 07-17 3-part |
  | **06 risk** | 티어 R4-a~e(calibration_band 채택)·부트스트랩 분기·R4'/R4'' 관리경로 | Fable+Claude | [x] 07-17 3-part |
  | **07 execute** | X5b 보호경로(closePosition·debt exact 0)·X5c kill 불차단 레인·X2b 양자화·X4b stop/TP 시뮬 | Codex+Claude | [x] 07-17 3-part |

  **Wave 3 — 시나리오·관리·학습 (◄Wave2):**
  | 대상 | 설계 산출 | 채널 | 상태 |
  |---|---|---|---|
  | **04 scenario** | G1~G10: geometry fail-closed·gross-RR 바닥(S2-2 처방교정)·sl_tp.py·사다리 LVN-skip·fee 2분할·G8=A안 | Claude+Fable | [x] 07-17 3-part |
  | **08 manage** ★ | payoff 실체화: conviction soft-band·구조트레일·조건부 2차·06/07 라우팅(MF1~5) | Fable | [x] 07-17 3-part |
  | **09 learn** | L4b 셀원장·졸업(arm)≠캠페인(promote)·CalibrationStore(CellKey) | Claude | [x] 07-17 3-part |

  **Wave 4 — 진입·조립 (◄Wave3):**
  | 대상 | 설계 산출 | 채널 | 상태 |
  |---|---|---|---|
  | **05 entry** | E3b 불변식⑧(invalidation 대칭)·E4b watcher 재배치·E5b dedup=intent_id·E5c CellKey resolve | Claude+Codex | [x] 07-17 3-part |
  | **00 app** | Task4.6~4.10: weapons discovery(불변식7)·RecoveryDecision·escalation 단일화·PortfolioSnapshotPort | Claude | [x] 07-17 3-part |

  > 횡단 조사(엔진분배·R4·SL/TP)는 Wave 1에서 완료돼 해당 층(03·06·04) 설계와 session result에 흡수됐다.

### Stage 1 — 대표님 설계 승인 (게이트)
- Stage 0 **전체 설계 완성 → 단일 승인**(대표님 2026-07-16: 조각별 승인 아님). 설계파일 검토 → 승인. **승인 전 구현 착수 금지.**

### Stage 2 — 구현 (bot off · 순서 중요) — ✅ 대표님 착수 승인 2026-07-17

> **★ 슬라이스 진행 현황 (SSOT — 매 슬라이스 완료 시 이 표 즉시 갱신. 상세 증거 = pipeline/results/session_*)**
>
> | # | 슬라이스 | 상태 | 커밋 | 테스트 |
> |---|---|---|---|---|
> | 1 | R6 lookahead 봉합 (field watermark gate) | ✅ 07-17 | 0f45bd9 | — |
> | 2 | R7 kill CAS + R2 store (AuthorityVersionStore 4축) | ✅ 07-17 | 6819fd5 | 416 |
> | 3 | R2 kill 생산자 (KillPolicy·5사유·recovery 브리지) | ✅ 07-17 | 02533b9 | 439 |
> | 4 | R3 보호주문 substrate (X5b 빌더·X5c 보호레인) | ✅ 07-17 | 22b64cc | 455 |
> | 5 | X5b-b 관리 prepare 레인 (reservation-free·cap 불소비) | ✅ 07-17 | 515e3fa | 467 |
> | 6 | R1a WeaponManifest + boot 불변식 8종 | ✅ 07-17 | d863b17 | 496 |
> | 7 | R1b-1 weapons/ 콜로케이션 + discovery + defaults 해체 | ✅ 07-17 | d4dcf9b | 508 |
> | 8 | R1b-2 → 0-A STOP (죽은 5종 blocker 확정, 승격 0) | ✅ 07-17 | dba5471 | 509 |
> | 9 | 트리거 계약 확장(E-TC) + 4종 승격 → 7/8 ACTIVE | ✅ 07-17 | e10dc6a | 522 |
> | 10 | R4 사이징 티어 + EdgeEstimate 부트스트랩 | ✅ 07-17 | 6a05f5f | 550 |
> | 11 | 섀도우 계좌 원장 + PortfolioSnapshot reducer (R2 종결) | ✅ 07-17 | ac69842 | 569 |
> | 12 | X4b 보호 stop/TP 체결 시뮬 (부트스트랩 순환 차단) | ✅ 07-17 | 33f23f3 | 614 |
> | 13 | E5c CellKey + CalibrationStore 졸업 생산자 | ✅ 07-18 | 89fb55f | 634 |
> | 14 | I3b-a reservation lifecycle (prepare-crash cap 봉합) | ✅ 07-18 | 0805711 | 651 |
> | 15 | S10-H1 설계 패스 (C1/C2 — 판정 10+2건) | ✅ 07-18 | (설계) | — |
> | 16 | S10-H1 구현 (C1/C2 무기, 로스터 9 ACTIVE) | ✅ 07-18 | 5292cc9 | 685 |
> | 17 | H2 gap 정정 (RF4/RF6/RF3 = O2 생산자 선행 확정) | ✅ 07-18 | 1da3341 | — |
> | 18 | H2a RF1_band_fade (로스터 10 ACTIVE — 역할배분 v2 첫 완주) | ✅ 07-18 | 4d49742 | 707 |
> | 19 | O2 코어필드 생산자 (5 필드 Observed — H2b/H4 언블록) | ✅ 07-18 | c0f04e2 | 754 |
> | 20 | H2b RF4·RF6 (첫 field-based 무기 — 로스터 12 ACTIVE, 2렌즈 S0=0) | ✅ 07-18 | 0822998 | 809 |
> | 21 | H3a A5·BM2 + organ 2종 (로스터 14 ACTIVE·H3 분할·BM7 보류 판정) | ✅ 07-18 | a49a4d6 | 843 |
> | 22 | H3b BM3 SuperTrend + M5 최초 선언 (로스터 15 ACTIVE·H1 절단 버그 봉합) | ✅ 07-18 | 5ed32a3 | 863 |
> | 23 | H3c A6 설계 패스 (스코프 컷 판정 10건 — score/D1/div/strong_buy 제외·H4 최초·organ 2종 확정) | ✅ 07-18 | e523f00 | (설계) |
> | 24 | H3c A6 구현 (로스터 16 ACTIVE·SL 앵커 번역·H4 최초 — **H3 완주**, BM7 보류) | ✅ 07-18 | (직전) | 898 |
> | 25 | L2 evaluator 2종+선터치 3구간 불변식 (**로스터 17 ACTIVE 전 가동·DISABLED 0**) | ✅ 07-18 | (직전) | 916 |
> | 26 | X7 passive maker 큐 시뮬 (worst-adverse markout·X9 배선 차단항 3건 이관) | ✅ 07-18 | (직전) | 955 |
> | 27 | H2c RF3 판정 = READY (rolling-z=bounded-window 재유도·observe 파생 스칼라 소유) | ✅ 07-18 | 849a216 | (판정) |
> | 28 | H2c RF3 구현 (**로스터 18 ACTIVE — 전략층 하베스트 완주**·SL wick floor·min-clock) | ✅ 07-18 | (직전) | 1010 |
> | 29 | Stage 3 착수 판정 (이관 원장 → I-1~I-5 의존 순 확정 — §Stage 3 착수 판정 SSOT) | ✅ 07-18 | (직전) | (판정) |
> | 30 | I-1a REST transport+klines 변환기 (V3 최초 네트워크 seam·LSR 미등록 규약 lock) | ✅ 07-18 | (직전) | 1091 |
> | 31 | O5 MarketConditionSet 생산자 (regime 2축+overlay 2종·observe/indicators 신설 — I-2 STOP 해소) | ✅ 07-18 | (직전) | 1137 |
> | 32 | I-2 ScanPipeline 조립 (**첫 회로 통전** — capture·scan·ScanReport·arsenal-유도 limits·per-weapon 격리) | ✅ 07-18 | (직전) | 1173 |
> | 33 | I-3a 배선-전 계약 수정 6건 (deny-마스킹 봉합·fee flow-through·as_of 가드·freshness 게이트) | ✅ 07-18 | (직전) | 1193 |
> | 34 | I-3b ScenarioStore+watch tick (durable lane·CAS·per-leg 격리 — intent 증폭=I-3c 1급 판정 이관) | ✅ 07-18 | (직전) | 1216 |
> | 35 | I-3c 설계 패스 (판정 4건: 06 symbol_position_exists·feasibility 부트스트랩·intent outbox·entry-fill-v1) | ✅ 07-18 | (직전) | (판정) |
> | 36 | I-3c-1 계약·생산자 (symbol_position_exists dedup·feasibility·intent outbox — 2렌즈 S0=0) | ✅ 07-18 | (직전) | 1256 |
> | 37 | I-3c-2 오케스트레이터 (**X9 완성** — 첫 완전 주문 체인·kill resume 차단·crash 멱등) | ✅ 07-18 | (직전) | 1277 |
> | 38 | I-4a concrete 5건 (snapshot SSOT·ReservationReader·bracket·health·fee — 2렌즈 S0=0) | ✅ 07-18 | (직전) | 1316 |
> | 39 | I-4b run_forever 프로세스화 + **codex/grok S0 봉합 통합**(kill TOCTOU·timestamp·partial 검열·boot fresh — 4채널 S0=0) | ✅ 07-19 | (직전) | 1341 |
> | 40 | I-5 스모크+X10 10종 (**🏁 Stage 3 완주** — 한 바퀴 회계 닫힘·crash 복원·src 결함 0) | ✅ 07-19 | (직전) | 1353 |
> | 41 | 08 manage/exit tick + TP bracket (exit_execution 신설 — 닫힘 사이클 완성·SL-only 손실편향 봉합·calibration 자동 유입. 2렌즈 S0=0·보완 5건) | ✅ 07-19 | (직전) | 1360 |
> | 42 | **08 manage 판정 전체** — 42a~42h ✅, 42i 설계 ✅, 42i-a~c ✅(R/MFE 원장·position_version·TP1 멱등·time budget·conviction 4그룹·실 LevelBook, `3379de9`, 1740), **42i-d ✅**(soft fact 5종+REGIME_TRANSITION 라이브 점화·3채널 봉합 8건, `13b4798`, 1781 — [결과](../pipeline/results/session_20260719_slice42id_soft_facts.md)), **42i-e ✅**(THESIS_DISQUALIFIER P1 registry·평가5/unevaluable26 정직 이관·만료 시나리오 join 갭 봉합·grok S1 3건 봉합, `a30e00f`, 1809 — [결과](../pipeline/results/session_20260719_slice42ie_disqualifiers.md)), **42i-f ✅**(ADD 전제 조립 — P5 생산자 2종·이중 ADD 잠금(가용상태 SSOT+rung-stable digest)·원-R 분모 확정·≤P2 생산 억제, `c55d8bd`, 1847 — [결과](../pipeline/results/session_20260719_slice42if_add_assembly.md)), **42i-g ✅**(ADD 실행 닫힌 경로 + ENTRY/ADD 다중-parent 보호 완결 — 증강 레인·keystone e2e·크래시 회귀 3종·grok probe S1 2건 봉합, `a172f09`, 1859 — [결과](../pipeline/results/session_20260719_slice42ig_add_execution.md)), **42i-h ✅(detector/seam)**(kill_exit allowlist·REVERSAL 3-합류·ADVERSE flow 2-합류, `8564cf9`, 1905 — [결과](../pipeline/results/session_20260719_slice42ih_killexit_flow.md); **현행=flow 실배선·manual/daily_loss flatten 활성, drawdown 신규 trip 은퇴**). **batch-3 ✅**(grok 델타 MAJOR 2건+blended reduce 사이징 결함, `60e91e5`, 1909), **42j-a+b ✅**(MF6 231쌍 전수 property-lock(feasible 169)·carve-out 2쌍(TP1∩BE graft·LADDER 우선)·CANCEL_RESTING companion 레인(#22 SCALE_IN_INVALIDATED·rung CAS 은퇴)·grok S1 봉합, `4598041`, 2182 — [결과](../pipeline/results/session_20260720_slice42jab_conflict_matrix.md)). **42j-c/d ✅**(F3-stale pure-layer 억제(경계 byte-동일 probe)·add-후-EXH 원-R 불변 lock·§4.4 P0/P1 예외 정밀화·kill 셀 2(DEBT∩KILL=KILL 승 carve-out·DEGRADED∩KILL=유예 유지), `1bb4e22`, 2209 — **🏁 슬라이스 42 전체(a~j) 완결**) | [x] 07-20 | 1bb4e22 | 2209 |
>
> | 43 | **TP/SL 구조좌표 판단구역** — 좌표 도달=P4 판단 개시, 기존 signal/structure/add가 HOLD·부분익절·2차진입 선출, hard SL/P0/P1 불변. 구조 목표 runtime fee/durable precommit·ADD retry/crash-resume·expired READY 원자 release까지 봉합 | ✅ 07-26 | `44a0c7e5` | **3515** · [결과](../pipeline/results/session_20260726_tp_sl_judgment_zone_and_cost_floor.md) |
> | 44 | **X7 maker 프로덕션 배선 A~E + coverage conflict 운영 종결** — aggTrades typed tape·durable cursor·04→05→06→07 선언/승인/accept·delta maker fill·generation STOP·partial reservation·terminal/taker fallback. E-7 REFUTE 봉합 뒤 explicit RECOVER/ABANDON request·raw aggregate proof 재검증·fenced economic convergence·durable audit·pending cancel/supersede CLI까지 완결 | ✅ 08-05 | `bf19b080` + 후속 | 전체 pytest EXIT=0 · [E 결과](../pipeline/results/session_20260805_maker_campaign_slice_e.md) · [운영 종결](../pipeline/results/session_20260805_passive_conflict_resolution.md) |
>
> **현행 대기열:** Phase 2 승격용 데이터 준비(P2-D0/I10a→O6→M7→D1) → Replay WFA/holdout → promotion-grade 데이터 누적 → Stage 4 수익 게이트.
> 세부 계약과 이관 원장은 [`08_manage/plan.md`](08_manage/plan.md) §4가 소유한다.
- **방향**: 기초(안전·계약) 먼저 → 전략 → 잔여. 슬라이스마다 TDD(RED→GREEN) + 4채널 검수(writer ≠ reviewer).
- **목표**: 슬라이스 TDD GREEN + S0=0 + `pytest tests/auto_trade` PASS.
- **★ 구현 도리 (대표님 2026-07-17 — "20년차 전문 트레이더"):**
  1. **매매 상황 전수 대처.** 단순 퀀트가 아니라 노련한 트레이더의 상황 판단을 구현한다 — 불타기/2차진입은 선 터치 즉시가 아니라 **눌림-재개 확인** 후, add×TP1 겹침 같은 **액션 충돌은 해소 규칙을 사전 설계**, 일어날 수 있는 매매 상황을 전략별 워크스루로 **전수 발굴·대처**. **21상황 = 하한이지 상한 아님**(발굴된 신규 상황은 lattice에 추가). 상세 = 08 plan §MF6.
  2. **구현 루프 = 조사→문서→구현 반복.** 각 알고리즘 구현 시 자료조사 선행 + 해당 층 `Goal/plan/research` 갱신(더 풍부·창의·정교·고수익·노련하게) 후 구현. 문서가 코드를 못 따라가는 상태 금지.
  3. **역량 자가확장.** 스킬/CLI/플러그인 제약에 막히면 설치·업그레이드하며 진행 — 후보 발굴→**`건의사항.md`에 기록→대표님 승인 후 설치**(보안민감 필수 경유). 발전을 막는 구식 지침 발견 시에도 같은 채널로 건의.
  4. **건의 채널 = `/Users/ljm/CRYPTO_PROJECT/건의사항.md`.** 외부 API·터미널 설치·지침 개선·스킬 업그레이드 등 대표님 액션 필요 항목을 루프마다 기록, 대표님이 승인/거절/다운완료 코멘트 → 매 루프 시작 시 확인·실행.
- **작업 (의존 순)**:
  1. **기초 봉합** — R6 lookahead → R2+R7 kill → R3 protection(보호경로=구조확정 2) → **R1 = `weapons/` 콜로케이션 재배치 + boot fail-closed 조립**(레지스트리 패치 아님 — 구조확정 1). (소비자만 있고 생산자 없는 구멍 = 생산자 구축, 배선 전 필수)
  2. **사이징·edge** — R4 + EdgeEstimate.
  3. **엔진 분배 실행 + 로스터 24 하베스트** — observe/strategy 이관.
  4. **잔여 R5/R8** — units/heat 이원화 · holdout 영속 · 상태전이 · 복구.

### Stage 3 — 통합 (single pipeline)
- **방향**: `01→…→07` 섀도우 한 바퀴 + `fill→08→06→07` 단일 mutation.
- **목표**: 모든 결정 09 원장 기록 · stale/restart에서 위험 증가 0.
- **★ 착수 판정 (2026-07-18 슬라이스 29 — Stage 2 이관 원장 의존 순 정리, SSOT):**
  1. **I-1 transport·producer 실공급**: klines bootstrap/WS 라이브 transport + M5(BM3)·H4(A6) 캔들 + topLSR·파생 2필드(RF3 — +2콜/심볼 예산 1000req/5min 내 스케줄) + **LSR 600s 다이얼×watermark frame 정책 동시 재설계**(슬라이스 20 이관 — required-field 등록 시 usable 180s가 600s를 사문화하는 충돌).
  2. **I-2 ScanPipeline 조립**: `build_level_book`·`DetectionContext`·materializer·watcher의 생산 호출자 신설(현재 테스트만 — 전 무기 공통 dead-path 해소). noise_buffer 소비자 의미 확정 포함.
  3. **I-3 X9 실행 통합**: 05 EntryIntent→06→07 + **차단항 3건 선해소**(markout↔X6 slippage 부호 단일화 · ShadowBook watermark/coherence 가드(lookahead-class, X6 공유) · maker fee flow-through(effect_store 단일 rate)) + X9 수렴(zero-fill RELEASED·requery) + G2 gross-RR 바닥(04 공유) + TIGHTEN 경로 분리 + protection_lost 배선.
  4. **I-4 루프 배선**: run_kill_producers app tick(R2 잔여) · registry 실소비 · PortfolioRiskSnapshot reducer 소비 · calibration refresh↔proof cadence(REFUTE 재실행 lock).
  5. **I-5 섀도우 한 바퀴 스모크 + X10 crash/fault** → Stage 4 진입.
  - 규율: 각 I-슬라이스 = 기존 슬라이스 규율 동일(브리프→opus 구현→2렌즈→커밋). I-3 차단항은 배선 **전** 해소(quant blocking-at-wiring 판정 채택).

### Stage 4 — 검증·수익 게이트
- **방향**: nested walk-forward + untouched holdout + AcceptanceSpec + (전략×상황) net-R/payoff.
- **목표**: 페이퍼에서 수익 게이트 통과 (배관검증 ≠ 수익검증, §최종목표 "다 됐다").

### Stage 5 — cutover (2026-07-20 완료 이력)
- **완료**: V2 freeze·중단 → V3 paper-shadow(mainnet 공개 데이터) entrypoint 전환 → V2 코드 purge.
- **불변**: 이중 submit 0 · 어떤 결과도 mainnet/live 주문 승격 근거가 아님.

### 의존

```text
01 Observe (시점·출처·품질이 있는 시장 사실)
     │
     ▼
03 Strategy (탐지기 조합 → 등급 진입신호)   ◄── 02 Levels
     │
     ▼
04 Scenario (전략 1:1 도면 · SL/TP) ◄── 02 Levels
     │
     ▼
05 Entry(Fire+집행요청) ─► 06 Risk(공격 티어+안전선) ─► 07 Exec
                                   ▲
08 Manage(심화·payoff) ◄── Position · 04 상속       │
09 Learn(point-in-time 원장 + AcceptanceSpec) ───────┘ (allowlisted numeric proposal)
00 App    ◄── 01~10 시그니처 확정 후
10 Infra  ── 배관 (코어6 env 조기 가능)
```

---

## 3. 구현 체크리스트

세부 상태와 잔여 작업의 SSOT는 각 층 `plan.md`다. 여기서는 횡단 완성도만 기록한다.

### Phase 0 - 문서·계약 기반

- [x] 00~10 모든 층 `Goal.md`, `research.md`, `plan.md` 존재
- [x] 생산 package를 `00_auto_trade/src/auto_trade/`로 고정
- [x] 01 facts / 03 detector ownership / 04 coordinate ownership 경계 확정
- [x] 전략 ID와 ScenarioBlueprint의 exact 1:1 registry 계약
- [x] `TradeabilityState`, `EdgeEstimate`, `ExecutionFeasibility`, `OpportunityArbiter` 계약
- [x] 명시적 risk 단위, approval source binding, 21상황 관리 우선순위, AcceptanceSpec 설계

### Phase 1 - 순수 도메인 코어

- [x] 01 immutable snapshot·freshness·health·order-book sequence·coherent deterministic builder core
- [x] 02 immutable LevelBook·profile/build/query core
- [x] 03 detector/spec/roster/exact runner/side별 opinion·abstention/confluence core;

  보편 hard K-of-N 없음
- [x] 04 blueprint registry·geometry·PIT/current-tail edge·capacity·cluster-aware arbiter core; 기본 3 blueprint
- [x] 05 trigger registry·leg lifecycle·quantity-free idempotent EntryIntent core
- [x] 06 explicit-unit sizing·allocation/group budget·portfolio/cluster heat·stale/protection-debt·

  transaction-level shared portfolio/cluster/margin reservation caps·same-intent duplicate deny·
  single-bracket planned-stop MM+buffer·hard-cap approval core

- [~] 08 exact 21 situations·one-action lattice·SL no-retreat·bounded LLM proposal core; M7 operational routing 잔여
- [~] 09 point-in-time event/correction ledger·frozen AcceptanceSpec·trial/holdout core; 통계 엔진 잔여

### Phase 2 - 효과·내구성·복구 (아래 초기 스냅샷은 이력; 현행 큐는 §4)

- [x] 07 proof-bound payload, one-use CAS, durable outbox, UNKNOWN/late/partial fill,
protection projection과 concrete paper-shadow adapter 완료(X9/X10 포함; 외부 testnet adapter 없음)
- [~] 10 typed mode/core6/endpoints, health/recovery, atomic effect store, monotonic fencing·process
flock/startup/market adapter는 완료. I10a content binding·disk-full·backup/restore fault matrix가 잔여
- [x] 00 readiness-aware lifecycle controller·non-overlapping cadence·bounded TaskSupervisor·typed
05→06→07 prepare service·full composition/watchdog 완료
- [x] reservation+approval+effect outbox+shared group/portfolio/cluster/margin caps+execution/protection projection·position/accounting projection 완료
- [x] aggregate owner lease·fencing token·stable-inode process flock·crash rollback·boot adapter/migration 완료

### Phase 3 - 전략·시나리오 완성 (초기 하베스트 이력; 현행 roster는 18 ACTIVE)

- [x] 파일럿 3전략의 6개 closed-bar detector와 long/short mirror, exact strategy-owned registry
- [x] 파일럿 StrategyOpinion anchor를 3개 전용 Blueprint가 정확히 소비하고 nearest fallback을 거부
- [x] breakout Blueprint가 exact anchor의 방향별 실제 돌파를 재검증하고 미돌파 long/short를 typed reject
- [x] legacy 33 strategy/57 engine 전수 inventory 및 pure/coordinate/execution/data/duplicate 분류
- [x] 33/57 disposition manifest와 typed field/candle requirement, causal micro-anchor,

  mandatory/alternative anchor 선행 계약
- [x] L1 FVG reclaim을 첫 원자 이관: `FVGSignal` predicate 재작성, exact micro-anchor Blueprint,

  long/short causal·freshness·geometry 반례
- [x] L3 trendline bounce 원자 이관: trigger-excluded constrained log fit, replayable dynamic anchor,

  bounded touch/deep-penetration reject, next-index retest Blueprint와 long/short/self-reference 반례
- [x] L2 naked POC 원자 이관: UTC daily completed profile identity, POC-bin touch lifecycle,

  closed M15 reversal evidence, exact target/reversal/invalidation Blueprint
- [x] L4 native 3m MR 원자 이관: trigger-excluded frozen BB, RSI/ATR closed evidence,

  band-walk/overlay/cadence fail-close, finite two-leg S7 Blueprint, exact 05 watcher evaluator
- [x] BM1 momentum burst 원자 이관: closed H1/M15 slow-momentum confirmation, trigger-excluded

  median RVOL, controlled impulse anchors, bounded S6 retrace와 exact new-M15 watcher evaluator
- [x] 구 33전략 disposition을 정리하고 현행 18 ACTIVE roster의 detector/manifest parity 완료
- [x] production scan composition에서 01→03→04 단일 호출경로 배선

- [x] 확정 18 ACTIVE strategy roster와 각 전략의 exact blueprint 구현
- [x] 현행 strategy의 상태·long/short 지원 범위와 unsupported-side fail-closed 계약 구현
- [x] blueprint 구조 SL, target/add, expiry/invalidation 테스트
- [~] 비용·market impact·queue/fill 분포의 state/size-conditioned calibration은 D1 이후 성능 검증에서 재판정

### Phase 4 - 단일 파이프라인 조립

- [x] public mainnet read-only collector -&gt; 01 coherent snapshot (Stage 3 I-1~I-2)
- [x] 01 -&gt; 02 -&gt; 03 -&gt; 04 -&gt; 05 -&gt; 06 -&gt; 07 shadow effect 한 바퀴 (Stage 3 I-5 스모크)
- [x] fill/position -&gt; 08 -&gt; 06 -&gt; 07 단일 mutation path (42h~42i-g — 게이트 감사 2026-07-20 PASS)
- [x] 모든 결정을 09 raw event에 point-in-time 기록 (M9-b durable 원장+bootstrap 완결, `87d3df6`)
- [x] stale/UNKNOWN/protection debt/restart에서 신규 위험 증가 0 (게이트 5 회귀 테스트 전수 매핑 PASS)

### Phase 5 - 검증·cutover

- [ ] nested purged walk-forward + untouched holdout + fixed AcceptanceSpec
- [ ] regime×side×liquidity×event cell별 n_eff·net-R LCB·PF LCB·tail/capacity/cost stress
- [~] shadow fill realism과 paper-shadow lifecycle 검증(D1/Replay campaign 잔여; Binance virtual/testnet은 은퇴)
- [x] V2 scan freeze·state drain·owner transfer·이중 submit 0
- [x] 대표님 지시 후 V3 paper-shadow(mainnet 공개 데이터) entrypoint 전환(2026-07-20)
- [x] 어떤 결과도 mainnet/live/real/prod 주문 승격 근거가 되지 않음

---

## 4. 횡단 체크 (매 Phase)

- [ ] 상위 철학(공격성×선별) 준수 — 저품질 진입 0, 공격성은 사이즈/레버로만
- [ ] **env 정책 준수** — 파이프라인 `*_ENABLED` 방식 토글 신설 0 (on/off는 전략층 로스터만), env=튜닝 수치만
- [ ] Goal 범위 준수 · 주문 단일경로 (05→06→07)
- [ ] mainnet/LIVE 신설 0 · 시크릿 로그 0
- [ ] 하드 안전선(SL no-retreat·청산버퍼) 불변
- [ ] 테스트/스모크 증거 + 계약·안전·회귀 확인 (성능 판정은 최종 AcceptanceSpec)
- [ ] 대표님 감시 슬라이스면 브리핑

---

## 5. OPEN 이슈


| ID     | 이슈                                                                           | 층           | 상태                  |
| ------ | ---------------------------------------------------------------------------- | ----------- | ------------------- |
| O1     | 승인된 strategy roster와 strategy별 blueprint 연구·구현                                | 03/04       | **CLOSED — 18 ACTIVE, Stage 2 하베스트 완료** |
| O2     | Stage 2에서만 확정할 numeric risk/cost/fill calibration                            | 04/06/07/09 | DEFERRED            |
| O3     | durable transactional store/outbox/ownership fencing                         | 07/10       | **CLOSED — I3b/I3c/I4/I5** |
| O4     | concrete public-data/shadow adapters (binance_virtual=구조확정 4 삭제)       | 01/07/10    | **CLOSED — I1/I2/X6/X7/I5** |
| O5     | 08 LLMManagementProposal의 schema/clamp/risk routing                          | 08          | OPEN                |
| O6-legacy | V2 open-state migration과 V3 composition root                              | 00/10       | **CLOSED — cutover/purge 완료** |
| **R1** | WeaponManifest·weapons 콜로케이션·trigger 계약·L2 lifecycle·production scan composition까지 슬라이스 6~9·25·32에서 구현·배선. | 05/04/03/00 | **CLOSED** |
| **R2** | kill 생산자 → **✅ 완전 종결 2026-07-17**(Stage2 슬라이스3+11): KillPolicy/Producer(5사유)+durable 섀도우 계좌 원장(회계 손계산 검증·crash 원자성)+PortfolioRiskSnapshot reducer(KillFacts 실조립·kill 필드 AuthorityStore 기원·debt=open 기준) — 2렌즈 S0=0. 잔여=app tick 배선(Stage 3, run_kill_producers 단일 진입점) | 06/07/10 | **CLOSED(배선=Stage3)** |
| **R3** | 보호주문 구성 불가 → **substrate+prepare 레인 완결 2026-07-17**(Stage2 슬라이스4·5): X5b 빌더/생산자(debt exact 0)+X5c 보호레인(kill 불차단)+X5b-b 관리 prepare 레인(reservation-free·cap 불소비·브래킷/재arm 충돌 해소·단일경로 가드·구스키마 migration) — 슬라이스별 2렌즈+2R 검수 S0=0. **잔여=배선**: 데드맨·protection_lost·adapter 계약·⚠️X4b debt 합산에서 보호 projection 제외(07 plan §X5b) | 07 | **PARTIAL→배선만** |
| **R4** | edge_risk_slope 과민 → **✅ 봉합 2026-07-17**(Stage2 slices10+13): style×calibration_band 티어+부트스트랩 분기+HeatBudget 단일소스에 이어 digest-bound 4축 CellKey, PIT CalibrationStore, per-cell graduation/전이원장까지 배선. 잔여는 부트스트랩 기아 여부의 Stage4 실측뿐 | 06·09 | **CLOSED** |
| R5     | 생산자·계약 미강제 패턴 → **부분 해소 07-17~18**: units/heat 이원화=R4′ 해소(슬라이스10)·PIT=E5c 배선(13)·fee=원장 회계(11). 잔여=holdout영속·geometry fail-hard·RR바닥(층 plan §검수반영) | 03~09 | **PARTIAL** |
| **R6** | 미래 필드 lookahead → **✅ 봉합 2026-07-17** (Stage2 슬라이스1 — skew 공유 경계·HEALTHY 불변식·2렌즈 2라운드 검수) | 01          | **CLOSED** |
| **R7** | kill claim TOCTOU → **✅ 봉합 2026-07-17**(Stage2 슬라이스2): claim BEGIN IMMEDIATE 내 4축 durable CAS + 레거시 context-gate 삭제 + 단일 DB 소유(split-brain 차단). 2렌즈(grok+codex) REFUTE S0=0 | 07 | **CLOSED** |
| R8     | 상태전이·동시성·복구 묶음 → intent후 closed-bar invalidation, claim/passive-accept/taker-fill terminal CAS, cancel-pending partial sticky, restart parity, 동시 watcher identity·tick 예외 전달 완료. 잔여 복구 증명은 I10a가 소유 | 05/07/09/10 | **PARTIAL — I10a** |

> **R6~R8 = codex 4번째 채널(모델-독립) 재검수 발견** — Grok·Claude가 공유한 맹점. 상세·lead 검증 = [`pipeline/results/session_20260716_codex_4th_channel_review.md`](../pipeline/results/session_20260716_codex_4th_channel_review.md). **R6(lookahead)은 quant/Grok이 candle만 확인하고 field 우회를 놓친 것** — 4채널 프로토콜의 순가치 실증.


> **R1~R5 = 3채널 REFUTE 검수(9ef201d, 2026-07-16) findings.** 상세·file:line = 각 층 `plan.md §검수 결과 반영`. lead 실코드 재대조 완료. **공통 진단: 소비자 게이트는 정교하나 생산자·계약 강제가 통째로 빠짐**(테스트 391 전통과가 못 잡는 클래스 — 단일모델 자기리뷰 사각). R1~R3 = 배선 전 필수 해소, R4 = 조사+shrinkage 설계결정.

---

## 6. 현재 스냅샷 (2026-08-18)


| 항목       | 상태                                                             |
| -------- | -------------------------------------------------------------- |
| 문서 00~10 | 각 층 Goal/research/plan 존재                                      |
| 생산 코드    | `src/auto_trade` 11 package + 단일 app composition + durable shadow effect/position 원장 + learning 플레인(결정 저널·09 원장·attribution) |
| 자동 검증    | F축 완료 저장 증거 `5935 passed, 1 skipped`(EXIT=0, 2026-08-18); 이후 변경은 표적+최종 전체 회귀로 재검증 |
| 현재 운영 코드 | V3 paper-shadow runtime 단일 진입점 + Desk :9103. 현재 bot/collector는 OFF; V2 코드·구 Dashboard는 삭제 완료 |


### 다음 1칸 (2026-08-18)

**Phase 1(V3 이론적 완성) 완료 → V3 단독 cutover 완료.** 슬라이스 42 전체(a~j)·M9-a/b/c 학습
귀인 닫힘, 게이트 7/7 통과. 현재는 **Phase 2 = 승격용 데이터 준비 → 데이터 누적 → 수익 게이트**로 간다.
현행 잔여는 §Phase 2 큐의 P2-D0/I10a→O6→M7→D1이다. M10·M6 SAME-side secondary·KX와 F축은
완료됐고, 자동 reverse와 `drawdown:` 신규 trip은 의도적으로 복구하지 않는다.
과거 완료 큐를 이 절에 재기재하지 않는다.
*(Stage 0 ✅·Stage 1 승인 ✅·Stage 2 ✅·Stage 3 I-1~I-5 ✅·Phase 1 게이트 ✅·cutover ✅.)*

---

## 7. 갱신 규칙

1. 완료 시 체크 `[x]` + 날짜.
2. 상세는 Goal 또는 층 plan/result.
3. 라이브 `trade` 와 V3 이관 섞지 않음.
4. cutover = 대표님 지시 후에만 Phase 6.
5. **철학 절(§설계 철학)이 각 층 Goal 위에 얹힌다** — 충돌 시 철학 절 우선, Goal 개정.

---

## 8. 캠페인 anti-idea 원장 (flow_V2 하베스트 — 되살리지 말 것)

> 구 flow_V2가 실측·적대검증으로 **기각한** 것들. V3 구현 중 "좋아 보여서" 다시 넣지 않는다(각 층 Goal §하베스트에 상세).


| 기각 대상                       | 이유                         | 대체                                                    |
| --------------------------- | -------------------------- | ----------------------------------------------------- |
| 11인자 곱연쇄 사이징                | 사이즈 0 붕괴(반-공격성)            | 단일 Kelly + min-combine (06)                           |
| 고정 등급배수(1.20/…/0.25) 하드코딩   | 비단조(4.8× 역전)               | 실측 WR 단조성 검증 후 티어 (06·09)                             |
| **무조건** stop-entry 돌파 추격    | 제네릭 추격 −EV(phantom fill)   | retest-limit 기본 + **강한 돌파는 강도게이트 추격**(섀도우 학습, 04 S1ⓑ) |
| 제네릭 k×ATR SL / 고립 SL 확대     | RR 붕괴→진입 역감소               | 구조 무효화 + 버퍼, holistic set (04·05)                     |
| born_pct·engine-name 라우팅    | breakout 굶김·byte-identical | situation_archetype (04)                              |
| 단일 엔진 독립 발주                 | 노이즈·평행 주문경로                | 구조화 StrategyOpinion→공통 04→05→06→07 (03)               |
| 하드 AND 관리 게이트               | 0발화                        | 단일 conviction 연속 soft-band (08)                       |
| min_sl floor 상향             | 패자 2/3=방향오류, 순손실           | 진입 selectivity + maker (04·08)                        |
| 피보/엘리엇 **진입** 좌표            | 반증(익절 참조만 유효)              | 수평 S/R·VPVR (03)                                      |
| event-bus 전면전환·ML meta·grid | 재작성 리스크&gt;이득·E=0          | loop 오케스트레이터 (00)                                     |
| record-only 무기한 shadow 검증   | n&lt;50→1년+ 불가             | 오프라인 replay(상대순위) (09)                                |
| 방식 env 토글(dual-path)        | 이원화                        | 구식 삭제, 되돌림=git revert (전층)                            |


> 단, **세부 튜닝 수치(theta/k/weights)의 env 노출은 유지**(하드코딩 금지 진의=직관 magic number 금지이지 튜닝 노출 금지 아님).


### 2026-09-10 최신 UI 지시 — 개편 전으로 복원

- [x] 운영·기회 개편 이전(`ed18c25b`) 화면만 복원. 이후 엔진·API·거래근거·리플레이·해석 코드는 보존. UI312/차트47/격리브라우저24조합 통과, 현 서버 shell 응답 일치. 위 09-10 화면 개편 완료 항목은 과거 이력이며 현재 화면 기준은 DESIGN_DESK_V2 §12. 엔진 실행 큐와 Phase 순서는 변경하지 않는다. [증거](../pipeline/results/session_20260910_ui_only_restore.md).


### 2026-09-10 브리핑 정보구조 재개 구현 계획

목표: DESIGN_DESK_V2 §13 기능명세/AC를 현재 인라인 화면에 구현한다. 스택은 기존 HTML/CSS/JS, 서버API·엔진·데이터·의존성 무변경.

- [x] A. 5페이지 위젯·조작·예외·API 목록을 §13에 전수 흡수.
- [x] B. shell sidebar 접기/선호/모바일과 ATLAS 텍스트 제거, 가용폭·표·깔때기 숫자 설명 분리.
- [x] C. loadBrief의 기존 카드/렌즈/데이터를 읽기순서 그리드로 재배치; AI 자세히·다가오는 일정·주의/원천 상태 제공. 포지션 가용성/응답시각 의미 유지.
- [x] D. 실제 활성 shell을 대상으로 browser fixture 검증, 5페이지·5폭·접힘/재갱신/오류·출처/결측·긴 콘텐츠. 기존 차트 및 관련 backend 회귀. 작성자 외 read-only QA 검수 후 보완.
- [x] E. 문서 inventory 근거·적용/제안 구분, checklist와 세션 결과 동기화.

검증: 활성 UI/API407·차트47·Chrome55조합 통과. 실제 :9103 연결은 거부되어 실행 앱 최종 확인은 미확인. [세션 결과](../pipeline/results/session_20260910_briefing_layout.md).


### 2026-09-10 후속 브리핑 통합·해석
- [x] DESIGN_DESK_V2 §14 시장통합/위젯이동/각진스타일/흐름통합.
- [x] 표시용 CPI 전체 역사·고래 관측 이력, 종류/단위/PIT 계약 보존. 스톡봇의 지표 선택→차트/상세 구조 참고.
- [x] 뉴스/인물/고래 콘텐츠별 기존 Ollama 해석 배선 + 목록/상세. 실제 모델 생성은 미실행.
- [x] tempDB/fakeLLM/browser fixture 검증·독립검수·결과/체크리스트 동기화. Python465·차트47·브라우저40조합. [증거](../pipeline/results/session_20260910_briefing_editorial.md).

후속 성능 개선 후보: 고래 이력 GET에 자산/기간/커서와 coverage 계약을 추가하여 전체 원장을 보존하면서 전송량을 제한한다. 현재는 기간 선택을 클라이언트에서 처리하므로 장기 기록 증가에 따라 응답 크기도 증가한다. 자동매매 엔진 Phase 변경 없음.

### 2026-09-10 새 관점 UI 검수
- [x] DESIGN_DESK_V2 §15: 브리핑 중첩 경계/반복 요약·공통 숫자 잘림·호가 결측 수정 및 격리검증. UI/API130·활성차트47·브라우저40상태16검사 통과. [증거](../pipeline/results/session_20260910_ui_hierarchy_review.md).
- [x] 지표 모바일 계좌 접기 → 포지션 금액/상태/필드 정렬 → 백테스트 실행 먼저 → 성과 빈 차트 축소. 표시기준 보완은 DESIGN_DESK_V2 §16. 검증은 아래 세션에 기록.
- [ ] 관찰/자가발전 빈 상태·시장 길이 차이 검수. MTM 펀딩/마크 coverage 계산 정합성은 기존 생산자 계약을 읽고 별도 판단(이번에는 표시 한계 명시).

### 2026-09-10 표시 디테일
- [x] 기존 포지션 손익/ROE 노출 + qty/마크 시각 API 보존, 실패와0건 구분, 실현/평가/ROE 단위·분모 분리.
- [x] 최종 확장 browser21검사/40상태·시각 QA5상태·Python134·활성차트47, 증거 동기화. [세션](../pipeline/results/session_20260910_ui_information_details.md).

### 2026-09-10 관찰·운영 밀도
- [x] DESIGN_DESK_V2 §17 구조구간 압축/240px 스크롤, 관찰차트 바로 아래 TradingView 기본 펼침, 운영 카드 전체2열/340px 스크롤·위치 보존 구현.
- [x] 최종 회귀25검사/40상태·Python134/최종표적2·활성차트47 및 시각검수 증거 동기화. [세션](../pipeline/results/session_20260910_watch_trade_density.md).

### 2026-09-10 관찰3열·브리핑 해석과 운영/분석 설계
- [x] 관찰 구조/단기/RSI 3열 동일높이·차트 확대/TV전체폭, 달력 상시표시와 브라우저27검사/40상태 검증.
- [x] 매크로 정확한 월 계산·시간당수집/일별역사·추세/경제적의미/예상/반응분리, 인물 근거/시간초과/재시도정체 수정. Python290, 실제 공개자료와 실패원문1건 TEMP모델생성 검증. 운영반영은 별도. [증거](../pipeline/results/session_20260910_briefing_algorithms_and_watch.md).
- [ ] **09-11 승인·구현 중:** 자동매매 `운영 / 분석 / 전략`. 운영6슬롯+선택상세는 DESIGN_DESK_V2 §22의 최신 배치로 구현·검증한다.

### 2026-09-10 페이지/탭 전환 성능
- [x] 느린 API 격리 재현 → 브리핑 부분수신/기존자료 즉시표시·탭별필요요청·중복진행GET공유·관찰차트유지. TradingView는 최신 대표님 캡처의 왼쪽 차트 아래 빈 공간에 배치(직전 전체폭 지시 대체).
- [x] 동일archive읽기재사용·불필요RSS·독립시장조회 직렬 대기 수정. 브리핑전환1846→41ms, 잠금동일자료3건3.58→0.018s(TEMP). Python248·브라우저27/40·차트47 및 늦은응답/관찰503보존회귀. [증거](../pipeline/results/session_20260910_navigation_performance.md). 운영재시작은 하지 않음.

### 2026-09-10 지표 예측·LLM 해석 운영 반영(대표님 재시작 승인)
- [x] CPI다음발표일 선택교정·공식과거6종5,306개월·설문/연은나우캐스트/통계예측·오차범위 구분. 실제결측 보간위장 금지. Python145·UI30/40·실제데스크톱/모바일 확인. [증거](../pipeline/results/session_20260910_macro_forecast_live_interpretation.md).
- [x] 인물/고래 입력·근거·대기열 보완·현재 BTC/ETH 실제모델/화면 검증. 최신 주요자료 우선·콘텐츠5분/전체30분 동일직렬실행. 전체 대기열은 순차처리하며 개별 실패는 정상 해석에 노출하지 않는다. [증거](../pipeline/results/session_20260910_macro_forecast_live_interpretation.md).
- [x] 승인된 Desk재시작 후 API/화면 실반영검증(봇수명·매매설정 불변), 최종Python333·UI30/40·실제1920/375. 자동매매 구성은 §18의 구체안으로 논의하며 착수승인은 별도 대기.

### 2026-09-11 운영 포지션 선택 상세
- [x] 승인된 운영/분석/전략 이동, 상단손익·왼쪽6슬롯/우측진입근거, 원장계획밴드 API 보존. 한국어 원장 해석·선택/실패복구/빈칸/동일심볼/모바일 검증. Python168·브라우저33/40·차트47·실제1920/375, JS/로컬HTTP오류0. §18의 승인대기는 최신 §22 승인으로 대체. [증거](../pipeline/results/session_20260911_trade_master_detail.md).

### 2026-09-11 전략·시나리오·관리 논리 연구
- [x] 읽기 전용 코드·문헌·원장 범위 감사 및 논문형 보고서 작성. 포획률 R단위·시나리오 지속 전제·관측 극값·비용 범위·데이터 소비 권한 검토. 기존16+215테스트 및 순수 반례 확인. [연구 결과](../pipeline/results/session_20260911_algorithm_research.md).
- [~] 후속 구현: 09-11 대표님 지휘·서브에이전트 병렬 개선 지시. 1차7435/1skip·172(655파일), 진입·현금·재생7669/1skip·177(659파일), S11/S12 기능7740/1skip·347(663파일)을 당시 증거로 보존한다. 이번 원 episode 최초 철회→CAS/prepare/claim/accept/taker-fill 및 accepted maker 복구·부분대사·보호·cutoff 잔여는 **엔진7830/1skip·소비자347, 663파일 각 실행 전후·실행 간 동일**로 검증했고 R2 두 S1을 종결했다. 초기 새 토큰·카운터 제안은 기존 identity와 최초 철회 계약으로 대체했으며 ADD는 유지한다. S11 패밀리·S12 historical maker0/경제 미측정·지속 FVG·S06/S10·S13~S18은 잔여다. 운영 재시작 미실시. [실행 선언 검증](../pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/results.md) · [전체 후속·잔여](../pipeline/results/session_20260911_algorithm_continuation.md).


### 2026-09-11 연구 보강 반영

기존 `pipeline/results/session_20260911_algorithm_research.md` 보강: 계좌 대사·경제 단위, intent 이후 의미 계약, 기존 취소/재시작/OCO 및 maker MODEL 구현 대조, 데이터별 coverage·공식 문헌 정정, 발견별 증거 단계와 재현 bundle. 기존 방어 부재·maker 영구 무표본 주장은 기각. 운영/측정/연구 우선순위를 분리했으며 알고리즘 구현 상태는 변경하지 않음. root 기존 계약 테스트 276 passed.


- [x] 09-11 S12 측정 등록·통계 원값 보완: 승인 transaction의 immutable enrollment→기존 cost cohort 대사, failed birth 분모 보존·context/미래/offset 결속. **엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 소비자 첫 socket 실패는 원 로그와 같은 소스 단독/전체 재검사를 보존했다. [검증](../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_results.md).
- [~] S12 historical 경제 비교: core5 동일 7개 KST일(UTC09-02 15:00~09-09 15:00), warmup58499/1m·planned120972(5초격자120961+격자밖funding11)로 고정. 봉1127520행·tape22852554행·funding/원문해시 검증. 수정 소스 A/B각329파일·12순수벡터/arm, 자원확인36좌표 pair 완료(2시험 기록·완전일0). 전체 pair를 같은 원장·정책으로 실행 중이며 maker 노출·7일 경제 결과는 미확정이다. [증거](../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_results.md).


- [x] 09-11 S12 일별 자산 시간 경계: report의 instant→midnight-1ms 좌표 변환 교정, 첫날 손익/파산·부분일·µs 경계와 PIT 유지. **엔진7926 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. [구현·검수](../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_results.md).
