---
type: result
status: awaiting-owner-ok
updated: 2026-09-25
tags: [crypto, v3, 30pct, map, producers, views, blocking, t1, I23, I30-a, golden]
---

# session_20260925 · v3 30% — 지도 생산자 · sTF 뷰·blocking·T1 · 관리 코드 이관 동결 · 오라클·parity·밀도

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

## 둘째 묶음(W2-A Rust · W2-B Python, 03:0x~04:4x KST)
- **W2-A**: `crypto-map/src/members.rs` `collect_members`(카드별 생산자 목록 + `map.lookback`; lookback은 피벗·naked POC에만, VP HVN은 살아 있는 창·세션, 비-naked POC는 카드 표에 없어 제외) · GAPPED 봉 국소화(구멍 봉에 의존하는 피벗·기간 레벨·VP 창·ATR만 빠짐, 채우지 않음) · `crypto-data` 집계기 보존(`apply_retention`: D1·W1·MO1이 모두 FINALIZED로 닫힌 UTC 일 봉인, 봉인 구간 정정은 `BarError::Sealed`로 거부, GAPPED 구간은 보존) · `crypto-runtime bars dump`·`map dump`(JSONL, LakeReader + holdout 원장 가드, 월 단위 스트리밍, 잠금·미수집 구간 = 오류 줄) · C30-06 테스트(증분 = 일괄, JSON 줄 동일). `atr.rs`에 구멍 인식 추가(연속 입력은 결과 동일).
- **W2-B**: Binance 원본 1d·1w·1mo 1,509건 861,060 B(CHECKSUM 일치, BNB 잠금 창 2,239일은 받지 않음, 원본 1w·1mo는 2024-01 이후 파일 없음 → 1d 합으로 대체 비교) · `scripts/research/oracle_parity_bars.py` · `golden_export_map.py` + `rust/crypto-map/tests/pycompat.rs` · `python/src/crypto_research/{dumps,oracle_parity,density}.py` · `scripts/research/fx_0918a_map_view.py`.
- **lead 실행(release 바이너리 재빌드 뒤)**:
  - **C30-04 오라클**: `bars dump` D1·W1·MO1 × 5심볼(각 3~4.5 s) + 4H 표본 `map dump --members`(매월 1·15일 00:00, 4심볼 × 100) → `oracle_parity_bars.py`: 기간 레벨 32 시리즈 **mismatch 0**(DuckDB SQL 대조) · 봉 OHLC 전 구간 불일치 0 · 거래량만 106건 차이(중앙값 0.013%, 최대 3.2%) — 같은 12일에 전 심볼 공통 → **Binance 원천 주기별 아카이브 불일치**: BTC 2023-08-16 Σ1m 280,543.089 = 레이크 D1, Σ1h = Σ4h 280,542.952, 1d 파일 272,023.138. 우리 집계 결함 아님(원천 불일치로 분류) · XRP 2023-11-30 D1·W1·MO1 GAPPED 1개씩(결함 제외 1분) · 오라클 파일 없는 날 12건 제외 · BNB 잠금 창 57 오류 줄.
  - **C30-05 Python parity**: W2-A 반영 뒤 재실행 `pycompat profile rows=12 checks=23 mismatch=0` · `pycompat swing rows=30 checks=30 mismatch=0`(비트 단위, 허용 오차 없음).
  - **C30-06**: `map_replay` 증분 = 일괄 통과.
  - **C30-07 perf**: release `map dump` close당 p50 1.94 s · p99 1.97 s(36개월 전 이력 재계산 구조) → 라이브·전 이력 dump에는 증분 builder 필수(80% 전 과제). 표본 1회 호출 = 약 4.6 s(36개월 레이크 읽기 포함).
  - **C30-08 밀도(표본)**: 1H 매월 15일·4H 매월 1·15일 00:00, 2022-08~2026-09, BTC·ETH·SOL·XRP(BNB는 잠금으로 D1 1년 이력 불가) — blocking 인접 간격 중앙값 0.56~0.81 A_s · 간격 0(붙은 뷰) 15~21% · 월 카드 하한(D-32, 월 1장) 미달 = BTC·ETH·SOL 0, XRP 1개월(AGAINST). 여지 실패 비율은 proxy(slip·거래소 tick·극점·정렬 제외)라 하한. `session_20260925_v3_30pct_slice1/c30_08.md`.
  - **C30-09 FX-0918-A 03:00(보고)**: 레이크 실데이터 A_s 366.28(설계 366.3) · 설계 뷰 10개 중 MATCH 5 · SHIFTED 5 · MISSING 0 · EXTRA 1. 이동 원인: 설계 조건은 VP·W1 피벗 제외인데 커널은 1H 카드 표대로 W1 피벗 포함(Z3가 W1 저점 80,600까지 확장) · 4H 단일 고점 구역 2곳(78,314.9 · 81,270.5)이 설계 MINOR ↔ 커널 MAJOR(1층 병합의 부모 MAJOR 전파 — 40% 전 점검 항목) · Zlow/Ztop 경계 77,149.8 ↔ 77,130.34(겹침 정리 강도 순서). `c30_09.md`.
- **lead 결함 1건(수정)**: 75116beb에서 카탈로그 경로를 세대 방식으로 바꾸며 `maintain_plan` 테스트의 옛 경로(`data/lake/_catalog.duckdb`)를 고치지 않았고, 그 회귀는 변경 전에 돌렸다 → 테스트 경로 수정 뒤 `19 passed`.

## ⑦ 회귀 1회(09-25 04:3x KST, 30% 마일스톤·공유 계약 변경)
- `cargo fmt --check` exit 0 · `cargo clippy --locked --all-targets -D warnings` exit 0 · `cargo test --locked` 46개 묶음 합계 `249 passed, 0 failed` · `pytest python/tests` `114 passed in 10.49s`. Arm A 회귀는 Arm A 코드 변경 0이라 실행 안 함.

## 남은 위험·다음
- 30% `완료`는 대표님 OK 필요. 밀도는 월 표본·proxy 기반 — 전 이력 밀도는 증분 builder 뒤 재측정.
- 1층 병합 부모 MAJOR 전파(FX 2곳) · `sub_index`·level_id의 달 경계 안정성 · 극점 T1 domain 표현(50%) · churn ε(40%) · 단일 상위 TF 피벗 arm 1층 규칙(절제) · retention: GAPPED 월 영구 보존·W1/MO1이 분봉에서 접혀 분봉 약 5주 보존.
- 다른 세션의 미커밋 `scenario_store.py`가 커밋되면 "동결 뒤 Arm A 변경 금지"와 충돌(golden 입력 아님).
- 오라클 원본 캐시(`data/lake/_staging/_download/`)는 정비가 3일 뒤 회수(재취득 가능, `crypto_etl.sources.binance_oracle plan` → `lake download`).
