---
type: result
status: in-progress
updated: 2026-09-25
tags: [crypto, v3, 30pct, map, producers, views, blocking, t1, I23, I30-a, golden]
---

# session_20260925 · v3 30% 첫 묶음 — 지도 생산자 · sTF 뷰·blocking·T1 · 관리 코드 이관 동결

## 목표
대표님 2026-09-25 "계속 이어나가 권장하는거 진행하"(권장 순서 3번 = 30% 지도) · "섀도우 돌리기 완벽 구현 전까지는 봇 안켜" · "과한 검수 태스트 금지"(개발 단계 = 영향 테스트 + lint + lead diff).
범위: I23 C30-01~03 · I30-a C30-10·11. C30-04~09(오라클·Python parity·revision 재생·perf·밀도·FX-0918-A 03:00)는 둘째 묶음.

## 편성
- lead: 공용 계약 `rust/crypto-map/src/{member.rs, policy.rs, atr.rs, float_sum.rs}`(멤버 앵커 · §12 `map.*` 초기값 · Arm A `wilder_atr_series` 쌍둥이 · CPython 3.12 `sum()`과 같은 Neumaier 합산), 모듈 틀, 폭 상한 결정.
- coding/implementation-worker(opus) 3: M-1 생산자 · M-2 뷰·blocking·T1 · M-3 I30-a(+ research-auditor 지시).

## 결과
- **C30-01 생산자**(`crypto-map/src/producers/*`): 확정 스윙 피벗 클러스터(MO1 제외 — `map.pivot_k`에 값 없음) · VP HVN/POC(세션 D1·W1·MO1 = 1H·4H 봉, 창 1H 168·4H 180, 240 bin — Arm A `_nodes` 이식, 두 fixture에서 Arm A와 히스토그램·POC·HVN 동일) · 기간 레벨 PDH/PDL·PWH/PWL/PWC·PMH/PML/PMC · 일 세션 naked POC · 라운드(맥락 전용 순수 함수). 진입점 `build_pit_facts` → 1층 `LevelZone` revision 사슬 + `decision_at` 시점 `MapMember`. canon ≠ Arm A 7곳은 canon(단일 피벗도 멤버 · ATR 기준 병합 · 폭 = max(코어, member_w×ATR_TF) · HVN = CENTER · held 판정은 확인봉 마감 1회(소급 없음) · naked POC 만료 없음 · MO1 피벗 없음). 정한 규칙(모듈 문서): 1층 합류 = link·core_cap × 짧은 TF ATR, level_id = 창립 멤버 키 SHA-256 앞 8바이트, held_intact = 밴드 밖 종가 2연속이면 false 등. `policy.rs` 추가: `vp_nodes`·`period_width` 0.25·`held_break_closes` 2(출처 주석).
- **C30-02·03 뷰·blocking·T1**(`views.rs`·`blocking.rs`·`targets.rs`): OBS-04 7단계, blocking 판정표·등급(`major_rule`은 OBS-04 "4H 구성원 ≥ 2"), 활성 레벨(방향당 1 → sTF당 ≤ 2, 카드 ≤ 4 산술), T1(가까운 blocking 건너뛰기 0)·접근 기원 극점(SB·RF만)·T1_near·T2/BLUE_SKY·T66 비교, T41(MO1 < 24개월 ∧ D1 ≥ 365 → `map.mo1 = MISSING` 강등). **FX-0918-A 03:00 1H 지도 부분 재현**: 뷰 Zlow [76,565.95, 77,149.8] · Ztop [77,149.8, 77,783.25] · T78315 [78,131.75, 78,314.9] · Z3 [80,227.65, 80,536.1] · 카드표 T1_near 일치(설계 문서값, 시험에서 단언).
- **lead 결정 — 폭 상한**: 6단계 흡수로 폭이 2·A_s를 min_w 미만만큼 넘을 수 있다(반례 A=1: 1.8 + 흡수 0.22 = 2.02; 설계 예시 Zlow도 흡수 뒤 코어 1.37·A). "폭 > 2.0·A_s는 구성상 불가"는 흡수 누락 → 상한 = 2·A_s + min_w(흡수한 장애물을 버리지 않는 보수 쪽). STRATEGY OBS-04 "결과 폭"·"불변" 개정, `views.rs` 불변식·시험 기대값 수정.
- **lead 정정 — ATR 합산**: `atr.rs` 초판의 "좌→우 합산이라 비트 일치" 주장은 틀림(M-1 실측: `.venv-win` Python 3.12 `sum()`은 Neumaier 보정, `sum([0.1]*10) = 1.0` vs 단순 합 0.9999999999999999). 공용 `float_sum::compute_neumaier_sum`으로 ATR 시드·VP 합을 통일.
- **C30-10·11 I30-a**: STRATEGY §14-8 처분표 — Arm A 관리 44 모듈 공개 심볼 434 중 runtime-reachable 396 전부 판정(ADAPT 180 · RETIRE-RESEARCH 88 · DEMOTE-TO-EVIDENCE 87 · PORT-SEMANTICS 41 · KEEP-AS-IS 0), `playbook.py`는 라이브 미주입(Replay Lab 전용), T12·T31·T35 = NEW(레거시가 반대로 동작), T13·T15·T17·T21 = 레거시 원천, T32·T36 = NEW(부분 원천). golden 6종 126행 `tests/v3/golden/primitive/*/cases.jsonl` + `golden_list.json`, `legacy_git_sha = 75116beb8fe6ab5d638705c7f7fea422ee4e874a`, 소비 ID: I27 = leg_lifecycle · I29 = isolated_liquidation_price·venue_qty_filter·add_risk_gate · I30 = stop_no_retreat·net_breakeven_line·add_risk_gate. 정정: 레거시 charter 검증 실패는 fail-closed가 아니라 기본 문턱값(BOOK)으로 관리 지속 → v3에서 PROTECT_ONLY로 강화 기록.

## 실행한 검증
- `cargo test --locked -p crypto-map`(lead, 리팩터·폭 상한 뒤) → producers `4 passed` · producers_levels `4 passed` · views_targets `5 passed` · views_targets_t1 `5 passed`
- `cargo clippy --locked -p crypto-map --all-targets -D warnings` → 경고 0 · `rustfmt --check` 통과 · `arch_deps` `18 passed` · `arch_kernel_purity` `15 passed`(작업자 실행)
- `.venv-win/Scripts/python.exe scripts/research/manage_disposition_audit.py` → `i30a_disposition legacy_git_sha=75116beb… scope_modules=44 public_symbols=434 runtime_reachable=396 disposed=396 undisposed=0 unreachable_undisposed=0 unknown_refs=0 bad_verdicts=0 t_sources_missing=0 golden_missing=0 sha_mismatch=0` · `golden_export_harness.py --list` → `golden_list primitives=6 total_rows=126 consumers[I27=1 I29=3 I30=3]`

## 남은 일(둘째 묶음)
- **`collect_members` 누락**: 카드별 생산자 목록(1H 카드 = 1H·4H·D1·W1 피벗 · 기간 레벨 · VP HVN(1H 창·D1 세션) · naked POC / 4H 카드 = 4H·D1·W1 피벗 · 기간 레벨 · VP HVN(4H 창·W1 세션))과 `map.lookback` 필터가 어느 쪽에도 없음(두 작업자가 서로 상대 몫으로 가정).
- **GAPPED 봉**: 생산자가 구멍 있는 시리즈를 통째로 거부 → XRP 2023-11-30(결함 제외 1분)의 D1 GAPPED가 긴 기간 지도를 막음. 그 봉에 의존하는 산출물만 만들지 않게(피벗 확인 창·기간 레벨·VP 창 단위) 바꾼다.
- C30-04 오라클(Binance 원본 1d·1w·1M 봉은 로컬에 없음 → 공개 GET 소량, 원본 1h·4h는 로컬에 있음) · C30-05 Python parity(swing·VP) · C30-06 revision 재생 = 일괄 · C30-07 perf · C30-08 밀도 · C30-09 FX-0918-A 03:00 보고.
- 기록(뒤 눈금): 극점 T1의 domain 표현(`scenario::Targets.t1_view: ViewId`로 불가 → 50%) · churn ε(`lsm.eps_k`, 40%) · 단일 상위 TF 피벗 arm의 1층 blocking 규칙(절제 ⑭, 기본 Strict에선 무관) · `sub_index` revision 간 안정성(40% LSM 매칭) · 1층 합류가 view 파라미터(link·core_cap)를 재사용 → 절제 때 정체성도 움직임 · 전 이력 재계산(증분 builder = C30-07 뒤) · 다른 세션의 미커밋 `scenario_store.py`가 커밋되면 "동결 뒤 Arm A 변경 금지"와 충돌(golden 입력 파일은 아님).
