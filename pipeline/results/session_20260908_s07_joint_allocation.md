# S07 — 상관 인지 공동 배분 (V2 rebuild 슬라이스 7) 구현 기록

- 일시: 2026-09-08 (KST)
- 브랜치: `feature/v2-rebuild` · 착수 HEAD `8a510ab6` · 세션 중 다른 작업자 커밋으로 HEAD `298ff8dc` 이동(문서 2건만, 코드 충돌 0)
- 계약: `01_flow_V3/DESIGN_V2_REBUILD.md` §7 기회 배분(S07)·§11 S07 행·§15.2 · `01_flow_V3/06_risk/research.md:533-593`(R4 §2-c 전문) · 사전 지도 `research.md:1548-1673`
- **커밋하지 않음**(지시).
- ⚠️ **§⑩ 검수 반영이 이 문서의 최신 상태다.** ①~⑨ 는 검수 **전** 구현의 기록이며, 3렌즈 검수(Codex
  gpt-6-astra dissent S1 5 · opus quant S1 3 · opus safety S1 3 + S2)에서 여러 항목이 **철회·교체**됐다.
  현재 코드와 다른 서술이 남아 있는 절: **⑤ ADD 레인**(결속 + 잔여 자본 상한으로 교체) ·
  **⑥ A/B**(§⑩ 재실행이 최신 수치) · **⑨-A-1 explore**(측정 열 우선으로 순서 교정) ·
  ⑦ 변경 파일(§⑩ 이후 목록은 아래 갱신분). 지운 것이 아니라 **무엇이 왜 바뀌었는지**를 §⑩ 에 남긴다.

---

## ① 사전 지도 "남은 미확인" 3건 판정

| # | 미확인 항목 | 판정 | 근거(실코드) |
|---|---|---|---|
| ① | S05 미완 → S07 선행조건 미충족 | **해소** — S05 는 `8a510ab6` 로 커밋됨(`git log`). 선행 S03·S04·S05 전부 완료 | `git log -5` |
| ② | `learn/watch_disposition.py` 의 defer 코드 저장 경로를 소스로 직접 미확인 | **해소 — 코드 무관(code-agnostic)**. `LegDisposition.code` 는 임의 문자열이고(`watch_disposition.py:57-66` 검증은 "비어 있지 않은 str"만), `stage` 만 `_STAGES` 로 구속된다(`:43`). 따라서 새 사유 코드는 재배선 없이 census 로 그대로 흐른다 — 실제로 하드결합은 **표시 라벨과 리포트의 리터럴 비교** 두 곳뿐이었고 그 둘은 재배선했다(③ 표) | `learn/watch_disposition.py:33-72,111-126` |
| ③ | 리플레이 아카이브(5년 4심볼)로 Σ̂ 추정 시 커버리지·BNB 부재 영향 | **부분 해소 + 잔여**. 리플레이 런은 **자기 run store 의 관측 평면**에서 Σ̂ 를 추정한다(`_ObservationCovarianceSource` 를 `build_runtime` 에 주입 → 리플레이도 같은 경로). 즉 아카이브를 직접 읽지 않으므로 "아카이브 커버리지" 문제는 발생하지 않는다. **다만 BNB 부재는 실재**: `data/replay/datasets` 에 BNBUSDT 데이터셋이 없어 5심볼 공동 Σ̂ 를 리플레이로 재현할 수 없다(라이브는 5심볼 전부 관측하므로 영향 없음). ⑨ 에 잔여로 기재 | `data/replay/datasets` 실측 · `app/bootstrap._ObservationCovarianceSource` |

---

## ② Σ̂ / 배분기 API 와 `1/(1+4ρ)` 실측

**신규 파일 1개**: `00_auto_trade/src/auto_trade/risk/joint_allocation.py` (순수 — 유일한 상태 객체는 발행 seam `AllocationBindingHolder`, `observe/market_view.MarketViewHolder` 와 같은 수법이며 그 예외를 모듈 docstring 에 명시).

### API

| 함수/타입 | 역할 | R4 §2-c 항목 |
|---|---|---|
| `ReturnObservation` · `synchronized_samples` | 공통 시계(`tick_as_of`) 좌표에서만 행을 만든다. 한 심볼이라도 빠진 좌표는 **드롭**(대체값 금지 — 없는 상관을 만들어낸다). 같은 (심볼,좌표) 중복은 평균이 아니라 배선 오류로 raise | 항목 1 |
| `estimate_covariance` | Ledoit-Wolf(2004) 수축(스케일 항등 타깃) → Jacobi 고유값 clipping **PSD 투영**. 수축 강도 δ 는 **데이터에서 유도**(다이얼 아님) | 항목 1 |
| `effective_sample_size` | 등가중 포트 시계열의 lag-1 자기상관으로 AR(1)/Bartlett `n·(1−a)/(1+a)` 할인. 음의 자기상관은 중립 처리(할인을 부풀리지 않음) | R4 §15.4 n_eff |
| `conservative_covariance` | 평시창·스트레스창 중 **등가중 포트 분산이 큰 쪽** 채택 + 어느 창이 이겼는지 `source` 에 기록 | 항목 2 |
| `AllocationOpportunity` | `side`(부호) · `funding_cost_r`(기대 캐리 차감) · `setup_id`(레그 묶기) · `fixed_r`(incumbent) · `explore`(미측정 셀) | 항목 3·4 |
| `solve_allocation` | `max_r μᵀr − ½rᵀMr`, **M = Σ + μμᵀ**(정확한 2차 적률), `D Σ D` 부호변환, 셋업 열 병합, 박스 좌표하강 + 공유자본 KKT 승수 이분법 | 본문 |
| `conditional_mu_adjustment` | 편향·RS → μ 조정항(±1 방향 점수 × `tilt_r`) | 항목 5 |
| `marginal_risk_charge` | 04 arbiter 순차 차감의 상관 결합 = `σ(S∪{i}) − σ(S)` | 사전 지도 §7 |
| `JointAllocationPolicy` / `LegacyMembershipPolicy` | 라이브 정책 / **리플레이 비교 기준 정책 A**(라이브 조립은 절대 생성 안 함) | §7-9② 대응 |
| `AllocationBinding` · `binding_of` · `AllocationBindingHolder` | 승인 결속 2요소 발행 seam | 승인 결속 |

### `1/(1+4ρ)` 실측

파생(테스트 docstring 에 기재): `Σ = s²[(1−ρ)I + ρJ]`, 등가 μ, `M = Σ + μμᵀ` 에서 대칭성으로
`r = μ / (s²(1+4ρ) + 5μ²)`, 단독은 `μ/(s²+μ²)`. 비율은 `μ/s → 0` 에서 `1/(1+4ρ)` 로 수렴한다
(R4 "작은 평균에서는 M ≈ Σ" 영역 — 단위위험 수익 벡터는 스톱아웃 = −1R 이라 `s ≈ 1`, 건당 엣지는 수백분의 1R 이라 실제로 그 영역이다).

실측(μ=0.01, s=1, 5기회):

```
joint weights [0.0023806689712986117, 0.002380668970274018, 0.00238066896642162, 0.0023806689647876754, 0.002380668967288072]
indep 0.009999000099980003
ratio 0.23809070381981223 theory 0.23809523809523808 err 4.534275425849277e-06
```

→ **ρ=0.8 → 0.238091 (이론 0.238095, 오차 4.53e-06 ≤ 1e-3)**. 테스트는 ρ∈{0.0,0.4,0.8,0.95} 파라미터화 + `round(ratio,4)==0.2381` 별도 확인 + **단조성**(ρ↑ ⇒ 배분↓)까지 잠근다.

### 결정성(리플레이 정체 축)

`solve_allocation` 은 기회 열거 순서를 뒤집어도 `payload()` JSON·`allocation_version`·`distribution_digest` 가 **동일**(정렬 정규화 + 선언된 반복 상한 + set 미순회; digest 입력만 12자리 반올림 — 합의 마지막 비트가 열거 순서에 흔들리는 것을 정체가 되지 않게).

---

## ③ 교체된 규칙 2종의 소비자 전수 재배선

| 교체 대상 | 폐기된 생산자 | 새 생산자 | 재배선한 소비자 |
|---|---|---|---|
| **BTC/RS 사전 3심볼 배제** | `observe/market_view.py` 의 `long_symbols`·`short_symbols`·`selection_active`·`allows()` + `build_market_view` 선별표 **삭제** | `MarketView` = 편향·`rs_rank`·`rs_inputs`·`inputs_active`(개명) READING 만 | ① 게이트 `app/opportunity_gate.py`(멤버십 `continue` 제거 → 전 후보 pricing) ② 발행 로그 `app/scan.py:1024-1031` ③ 원장 컬럼 주석 `infra/observation_snapshots.py:142` ④ Desk `scripts/ops/desk_data.py` `market_view_payload`/`market_view_for_symbol` ⑤ Desk JS `opportunity.js`(유니버스 칩 3곳) ⑥ 일일 리포트 `daily_self_review.py` 섹션·규칙·한글 렌더 ⑦ 테스트 6파일 |
| **고정 2R/2R/3R 예산** | `SideExposure`·`side_exposure`·`exposure_budget_breach`·`DEFAULT_MAX_{SIDE,GROSS}_R` **삭제**, 다이얼 `market_view.max_side_r`/`max_gross_r` **등록 해제** | `risk/joint_allocation.solve_allocation` (자본·깊이 제약) | ① 게이트 예산 분기 제거 ② `app/bootstrap.py` 주입 제거 ③ `infra/config.py` 키·bounds 제거 + 새 키 등록 ④ Desk `exposure_from_claims`(상한 인자·`breached`·headroom 3종 제거) ⑤ Desk `exposure_budget_payload`(`DEFAULT_MAX_*` import 제거 — 이게 request 시점 `ImportError` 1순위였다) ⑥ Desk JS `portfolio.js` `budgetBar` **삭제** ⑦ `shell.html` `.budget*` CSS 10줄 삭제(죽은 CSS) ⑧ `config/runtime_tuning.example.json` ⑨ 테스트 |

**defer 사유 코드 교체**: `market_view:not_selected` / `market_view:exposure_budget` → `allocation:zero_weight` / `allocation:capital_exhausted` / `allocation:no_headroom`.

**죽은 참조 grep 0 검증** — 남은 hit 은 전부 (a) "S07 이 폐기함"을 명시한 역사 주석이거나 (b) 의도된 비교 기준 정책 `LegacyMembershipPolicy` 내부다:

```
$ grep -rn "market_view:not_selected|market_view:exposure_budget|selection_active|long_symbols|short_symbols|max_side_r|max_gross_r" \
    scripts/ 00_auto_trade/src/ --include=*.py --include=*.js | grep -v "S07|폐기|retired|LEGACY_|Legacy"
scripts/ops/desk_data.py:192           ← 새 라벨 주석이 "무엇을 대체했는지" 적은 줄
app/bootstrap.py:1107, app/watch.py:91 ← 2026-09-06 실사고 서술(그 사고의 코드가 실제로 그것이었음)
app/opportunity_gate.py:86-87          ← 새 코드 정의가 "무엇을 대체했는지" 적은 줄
learn/watch_disposition.py:5           ← 같은 실사고 서술
observe/market_view.py:301,315,556     ← "다시 만들지 말 것"을 명시한 개명 주석
risk/joint_allocation.py:702,1397+     ← 비교 기준 정책 본체
```

라이브 경로에서 옛 필드를 **읽는** 코드는 0건이다.

---

## ④ 승인 결속 필드 · 부분체결 테스트

R4 §2-c 5요소 대비:

| R4 요소 | 이전 | 지금 |
|---|---|---|
| portfolio version | 있음 | 그대로 |
| **allocation version** | **없음(grep 0)** | `RiskApproval.allocation_version` → `ApprovedOrder` → payload digest → durable `execution_order_facts.allocation_version` |
| **distribution digest** | 기하 지문만 | `RiskApproval.distribution_digest`(μ 벡터 + 수축 Σ̂ + 창 + 수축량의 digest) → 같은 경로 |
| quantity vector | 레그 1개 스칼라 | 스칼라 유지 + **셋업 열 병합**으로 "한 논지 = 한 열" 보장(수량 벡터의 실질) |
| partial-fill conditions | 잔량 전이만 | **재배분 재검** `entry_fill_reallocation_required` |

- digest 편입은 **비어 있지 않을 때만**(`execution_route` 와 같은 조건부 키 수법) → 관리·위험감소 주문과 기존 저장 digest 전부 byte-identical.
- **예약 cap 재적용 개정**(`infra/effect_store.prepare`): 구판은 살아 있는 **전** 예약의 `MIN(cap)` 을 재적용하는 **래칫**이라, 신 배분이 이미 incumbent 로 계산한 옛 예약의 낡은 cap 이 영구히 다시 조였다(이중 계상). 개정 = **같은 allocation_version 안에서만 최솟값**, 다른 배분끼리는 신 배분의 cap 이 권위. allocation 기록이 없는 행(legacy·관리 경로)은 **구판 그대로**(보수 규칙 유지). 3축(group·portfolio+margin·cluster) 전부 동일 스코프.

**부분체결 테스트 6건**(`tests/auto_trade/app/test_entry_execution.py`, 요구 3건 초과):

1. `test_a_partial_fill_under_a_replaced_allocation_is_abandoned` — R4 본 케이스
2. `test_a_partial_fill_under_the_same_allocation_still_fills` — 과차단 방지(같은 배분 안의 부분체결은 통과)
3. `test_a_full_fill_is_never_re_checked_even_when_the_allocation_moved_on` — 전량 체결은 벡터가 푼 상태 그 자체
4. `test_a_partial_fill_with_no_recorded_binding_is_not_treated_as_stale` — "기록 없음 ≠ 낡음"
5. `test_a_partial_fill_with_no_live_allocation_is_abandoned_not_assumed_current` — **짝 한쪽만 체결/취소** 축(현 배분 부재를 "동의"로 읽지 않는다)
6. `test_the_approval_binding_reaches_the_durable_order_facts` — 결속이 durable 행까지 도달(crash-resume 후에도 비교 가능)

---

## ⑤ ADD 레인 판정 — **적용한다**

`app/manage_execution.py` 의 ADD 승인에 `allocation_binding=SHARED_ALLOCATION_BINDING_HOLDER.latest()` 를 결속했다(`risk/management.evaluate_management_intent` 에 파라미터 추가 → approval·reservation 에 stamp).

**적용 근거**: R4 §2-c 항목 4 가 ADD 를 부모 포지션과 **같은 셋업 열**에 놓는다("동일 셋업·ADD·부분체결을 새로운 독립 표본으로 세지 않습니다"). ADD 가 배분이 준 적 없는 용량을 따로 주장할 수 있으면 그 계약이 깨진다. 사전 지도 §1 비대칭 ①(구 규칙이 ENTRY 레인에만 걸림)의 해소이기도 하다.

**실효 3가지**: ①예약 cap 재적용이 그 배분으로 스코프 ②부분 ADD 체결 뒤 배분 교체 시 잔여 자동승인 차단 ③체결된 ADD 리스크가 다음 04 배분에서 incumbent 열로 들어가 같은 심볼 후속 후보를 상관만큼 축소.

**아직 아닌 것(침묵하지 않고 기록)**: manage tick 에서 후보 벡터를 재조립해 **ADD 크기 자체**를 공동 해로 푸는 것은 S07 범위 밖이다. ADD 사이징은 06 min-combine + blended 청산버퍼 + heat 가 계속 소유하고, 성장최적 공동 사이징은 S15(R4 §2·§3) 소관 — 코드 주석에도 같은 문장으로 남겼다.

---

## ⑥ 리플레이 정책축 A/B 1회

**seam**: `run_replay(allocation_policy=...)` → `build_runtime(allocation_policy=...)` → 04 게이트.
정책은 조립에서 통째로 치환되며 판정 안에 플래그가 없다. 정책 정체는 `run_id` 에 들어가므로 두 정책의
store 는 섞일 수 없다(`manage_mode`·성숙지평과 같은 수법). 라이브 정책은 빈 문자열이라 **기존 런의
`run_id` 는 바뀌지 않는다**.

**런 조건**: BTC+ETH+SOL 교집합 창, `step=1h`, `warmup_ticks=300`, `max_ticks=300`, 시드 10,000,
출력 `%TEMP%/s07_ab` 격리.

### 경제 결과

| | 정책 A (구 3심볼 + 2R/2R/3R) | 정책 B (공동 배분) |
|---|---|---|
| run_id | `replay-19b980df27c0b99c` | `replay-8532781b66154dca` |
| 트레이드 | 2 (BTCUSDT 만) | 3 (BTCUSDT + **ETHUSDT**) |
| 승/패 | 0승 2패 | 0승 3패 |
| 실현 net | −123.91 USDT (−1.239%) | −177.61 USDT (−1.776%) |
| 06 진입 판정 | 3 (허용 2 / 거부 1) | 4 (허용 3 / 거부 1) |
| 최대 동시 포지션 | 1 | 1 |
| 최대 총 약정위험 | 89.43 USDT (시드의 0.894%) | 89.98 USDT (시드의 0.900%) |
| gate defer census | **`market_view:not_selected` 1건** | **없음** |
| 배분 버전 수 | 2 | 3 |

**읽는 법**: 구 규칙은 이 창에서 실제로 시나리오 **하나를 삭제하고 있었다**(census 1건, ETHUSDT).
공동 배분은 그 후보를 가격 매겨 경제성으로 판정했고 배분을 줬다. 총 약정위험은 두 정책이 사실상 같다
(0.894% vs 0.900%) — B 가 단순히 "더 걸었다"가 아니라 **같은 위험을 다르게 나눴다**.

### 순서 불변성 (A+ 기준 1)

| 정책 | 런 | forward | reverse | 동일 |
|---|---|---|---|---|
| A | 1차(소스 동결됨) | `c3f9d87e0dbeb1fc` | `c3f9d87e0dbeb1fc` | **True** |
| B | **재측정(소스 동결)** | `724f1b513d9692d5` | `724f1b513d9692d5` | **True** |

두 정책 모두 `run_id` 까지 동일하다(A `replay-19b980df27c0b99c`, B `replay-8532781b66154dca`).
sha 는 스크립트가 `ReplayReport.as_document()` JSON 에 대해 잰 값이고, 파일 바이트로도 같다
(A `5b5e311bbde3bcd3…`, B `90ce208989fafdd1…`).

**1차 B 측정은 무효였고 그 사실을 기록한다.** 첫 A/B 에서 B 는 `identical=False` 로 나왔다. 원인은 배분
결정성이 아니라 **내가 두 B 런 사이에 런타임 소스를 편집한 것**이다(단위 라벨 교정 A-3 + 주석). 근거:
네 런의 `config_digest` 가 전부 `de270e6ce1f6` 로 동일한데(심볼 순서 정규화 작동) B 쌍만
`runtime_source_digest` 가 달랐다(`11d967eb…` vs `5c3abb03…`). 확인 2중:

1. **교차 확인** — 소스 동결 후 돌린 B forward 가 앞선 B reverse(같은 소스 digest)와 `run_id`·**파일 바이트까지
   완전히 동일**(`90ce208989fafdd1`).
2. **통제 재측정** — 소스를 동결한 채 B forward·reverse 를 **한 쌍으로 다시** 돌려 `identical=True`.

`runtime_source_digest` 는 `auto_trade` 패키지만 digest 하므로(`driver.py:250-266`) 그 사이의 테스트 파일
편집은 이 축을 오염시키지 않는다(재측정 전 확인).

### 판정: **INCONCLUSIVE**

n = 2 vs 3, 양쪽 승률 0, 창 하나. **어느 정책이 낫다고 말하지 않는다.** 이 런이 보여준 것은 성과가 아니라
**메커니즘**이다 — 구 규칙이 후보를 삭제하고 있었다는 사실과, 공동 배분이 그것을 경제성 판정으로 바꿨다는 사실.
B 가 추가로 잡은 그 한 건이 손실이었다는 것도 표본 1이며 정책 근거가 아니다.

---

## ⑦ 변경 파일

**신규 2** (허용된 1 + 그 테스트)
- `00_auto_trade/src/auto_trade/risk/joint_allocation.py`
- `tests/auto_trade/risk/test_joint_allocation.py`

**§⑩ 검수 반영에서 추가로 손댄 파일(신규 0)**
라이브 4: `infra/scenario_store.py`(intent 스탬프 3열 + `read_allocation_stamp`) ·
`risk/sizing.py`(`max_risk_cash` → `allocation_cap` 후보) · `app/watch.py`(스탬프를 CAS 트랜잭션에) ·
`scenario/arbiter.py`(상관 결합 철회 — HEAD 대비 docstring 외 diff 0).
테스트 4: `tests/auto_trade/infra/test_effect_store.py` · `tests/auto_trade/risk/test_management_intent.py` ·
`tests/test_desk_route_contract.py` · (기존 S07 테스트 4종 갱신).
그 외는 위 목록과 동일한 파일들의 추가 수정이다.

**수정 — 라이브 18**
`app/{bootstrap,entry_execution,entry_service,manage_execution,opportunity_gate,scan,watch}.py` ·
`execute/models.py` · `infra/{config,effect_store,observation_snapshots}.py` · `observe/market_view.py` ·
`replay/{driver,report}.py` · `risk/{engine,management,models}.py` · `scenario/arbiter.py`

**수정 — 소비자/테스트/설정 9**
`scripts/ops/desk_data.py` · `scripts/ops/desk/{portfolio,opportunity}.js` · `scripts/ops/desk/shell.html` ·
`scripts/analysis/daily_self_review.py` · `config/runtime_tuning.example.json` ·
`tests/auto_trade/observe/test_market_view.py` · `tests/auto_trade/scenario/test_arbiter_universe.py` ·
`tests/auto_trade/app/{test_opportunity_gate,test_entry_execution}.py` ·
`tests/auto_trade/scenario/{test_arbiter_universe,test_edge_arbiter}.py` · `tests/auto_trade/replay/test_report.py` ·
`tests/{test_crypto_desk,test_daily_self_review}.py`

**문서 5**: `01_flow_V3/06_risk/Goal.md` · `01_flow_V3/01_observe/Goal.md` ·
`01_flow_V3/06_risk/research.md`(사전 지도 미확인 3건 판정 append) · `01_flow_V3/PLAN.md`·`CHECKLIST.md`(S07 상태) · 본 파일

**같은 워킹트리의 다른 작업자 파일은 한 줄도 건드리지 않았다**: `app/composition.py` ·
`strategy/{spec,registry,manifest,pattern_primitives,promoted_parameters}.py` ·
`weapons/C{1,2}_*/detectors.py` · `replay/experiment.py` 와 그 테스트들은 S09 소유다.
**커밋 시 `git add -A` 금지** — 두 슬라이스가 한 커밋에 섞인다.

**경계 준수**: `P/execute/**`(shadow·protection·lifecycle·queue_model) 무수정 — `execute/models.py` 는 승인 payload 계약이라 결속 필드 추가만. `P/infra/kill.py` · `P/observe/sources/**` · `P/replay/{transport,clock}.py` 무수정. 신규 주문 경로 0 · 심볼 5 고정 · mutation 단일경로 · 승인 수량 불증가 · PIT 규약 불변(`marks_by_tick` 은 `tick_as_of`·`captured_at` **둘 다** `until` 로 절단).

---

## ⑧ 검증

### 지정 명령(프롬프트 §검증)

```
$ & .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider     tests/auto_trade/observe tests/auto_trade/app tests/auto_trade/scenario tests/auto_trade/risk     tests/auto_trade/replay tests/test_crypto_desk.py tests/test_daily_self_review.py tests/test_desk_route_contract.py
1 failed, 2986 passed in 741.52s (0:12:21)
```

### 전체 `tests/auto_trade`

1차:

```
$ & .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
3 failed, 6812 passed, 1 skipped in 781.22s (0:13:01)
```

그 3건 중 **2건은 내 결함**이었고 고쳤다(아래 ⑨-A 말미: 전역 발행 seam 교차 오염 → autouse 격리 fixture).
교정 후 해당 디렉터리:

```
$ ... -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade/app
1033 passed in 369.09s (0:06:09)
```

**최종 전체 재실행**(그 뒤 추가한 arbiter 결합 테스트 5건·리포트 단위 라벨 테스트 1건 포함):

```
$ & .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
1 failed, 6819 passed, 1 skipped in 563.99s (0:09:23)
```

남은 `1 failed` 는 S09 작업자 것이며 내 트리 밖 원인이다 — 아래 귀속 근거 참조.

추가 검증:

```
$ ... scripts/diagnostics/prompt_drift_audit.py
prompt drift audit: PASS
```

### safety

```
$ & .\.venv-win\Scripts\python.exe scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS
```

### 아키텍처 축

`tests/auto_trade/observe/test_architecture.py` green — 01 은 06 을 import 하지 않는다. 역방향도 지켰다:
`risk/joint_allocation.py` 는 `auto_trade` 를 **한 줄도 import 하지 않는다**(grep `^from auto_trade` = 0). 편향 문자열
(`BIAS_UP/DOWN/NEUTRAL`)은 01 에서 가져오지 않고 06 이 재선언하며, **두 선언이 같다는 것을 테스트가 단언**한다
(`test_the_bias_constants_agree_with_the_producer`) — 재선언이 조용히 갈라지는 것을 막는 대가.

### 내 것이 아닌 실패 1건 (S09 동시 작업자)

```
FAILED tests/auto_trade/replay/test_driver.py::test_an_out_of_domain_override_refuses_to_score_instead_of_writing_a_clean_report
  ReplayRefused: bundle bundle-1 carries parameter_overrides that the weapon refuses:
  A5_htf_day_pullback:invariant_2:parameter override outside the detector bound: ...
```

**귀속 근거(추정 아님)**: ①`git worktree` 로 clean HEAD 를 뽑아 같은 테스트를 돌리면 **PASS**(`1 passed in 4.67s`)
②실패를 내는 코드는 `app/composition._apply_parameter_overrides` 의 **새 4번째 fail-closed 규칙**
(`from auto_trade.strategy.promoted_parameters import parameter_bound_violations`)이고, 그 파일과
`strategy/{spec,registry,manifest,pattern_primitives}.py`·`weapons/C{1,2}/detectors.py`·`replay/experiment.py` 는
**내가 한 줄도 건드리지 않은 미커밋 편집**이다(신규 파일 `strategy/promoted_parameters.py` + `pipeline/results/session_20260908_s09_family_1_2.md` 동반).
그 규칙은 조립 시점에 거절하는데 이 테스트는 런이 끝난 뒤 드라이버 사후 게이트가 잡기를 기대한다 —
**S09 쪽 테스트 갱신 미착륙**이다. 그쪽 작업이므로 손대지 않았다.

---

## ⑨ 미해결 · 잔여 위험

### A. 이 세션에서 내가 만들고 고친 결함 3건(숨기지 않고 기록)

| # | 결함 | 어떻게 드러났나 | 교정 |
|---|---|---|---|
| A-1 | **미측정 셀 전멸**. μ 로 엣지 LCB 를 쓰면 미졸업 셀(현 라이브 로스터 전부)의 LCB 가 음수라 배분이 전부 0 → e2e 스모크 등 261 테스트 실패 | `tests/auto_trade/app` 전체 실행에서 `allocation:zero_weight` 로그와 함께 | `AllocationOpportunity.explore` 신설 — 미측정 셀은 μ 최적화 대상이 아니라 **자기 청구를 유지**(공유 자본 초과 시 pro-rata 배급)하고, 측정된 컬럼의 gradient 에는 들어간다. R4 §15.4 가 명시한 "미측정 ≠ 측정된 음의 엣지"를 코드로 만든 것 |
| A-2 | **fail-closed 블록 안에서 로그 전용 속성 읽기**. `str(items[0].intent.strategy_id)` 를 조립 try 안에 두어, 관측용 속성 하나가 없으면 **완전히 가격이 매겨진 살아 있는 후보가 삭제**됐다 | 게이트 단위 테스트 | `getattr(..., "?")` 로 total 하게 — 조립 가드가 공급 중단으로 바뀌지 않게 |
| A-3 | **거짓 단위 라벨**. 리포트 노출 곡선 필드를 `long_r`/`peak_gross_r` 로 이름 붙였는데 담긴 값은 **quote 현금**이었다(89.43 을 "89R" 로 읽게 된다). 리포트는 그 시점 R 분모를 싣지 않아 R 로 환산 불가 | A/B 실측에서 `peak_gross_r 89.43` 이 나와서 | `*_risk_cash` 로 개명 + 무차원 비교축 `peak_gross_fraction_of_seed` 추가 + **되살아나지 않게 하는 테스트**(`test_the_allocation_census_labels_cash_as_cash_not_as_r`) |

추가로, 전체 회귀에서만 실패한 내 테스트 2건은 **프로세스 전역 발행 seam 의 교차 오염**이었다(단독 실행은 통과).
`SHARED_ALLOCATION_BINDING_HOLDER` 는 `market_view` 의 전역 홀더와 같은 모양·같은 위험이라, 그 모듈에
autouse 격리 fixture 를 두어 "배분 기록 없음"을 단언하는 테스트가 **테스트 순서가 아니라 코드**를 재게 했다.

### B. 미해결 · 잔여 위험

| # | 항목 | 왜 지금 안 했나 |
|---|---|---|
| B-1 | **조건부 tilt 계수 미측정** — `allocation.conditional_tilt_r` 기본 0.0. 방향 점수(±1)는 측정치지만 그 **스케일**은 아무도 재지 않았다 | 여기서 값을 지어내면 사이징 경로에 직관 하드코딩(0-A). 측정은 **S10**(패밀리 ③ RS vs lead-lag) 소관. 그때까지 편향·RS 는 배분에 **아무 영향이 없다** — 구 규칙(계수 ∞ 의 멤버십)보다 정보 보존적이지만, "지금 RS 가 배분을 움직인다"고 말하면 거짓 |
| B-2 | **스트레스 창 길이 6h 는 선언값** | R4 는 두 regime 을 따로 보라고만 하고 경계를 말하지 않는다. 다이얼로 만들지 않은 것은 의도적 — 다이얼은 "누가 잰 값"을 함의한다. 다음 단계는 **창 길이 스윕 실측**이지 감으로 조정이 아니다. 어느 쪽이든 보수적인 창이 이기므로 이 선택은 공동 움직임 **탐지 예민도**만 바꾸고 보수 방향 자체는 못 바꾼다(코드 주석에 동일 문장) |
| B-3 | **측정된 cluster 맵 여전히 부재** — `app/bootstrap.py:323` 전 심볼 단일 상수 `crypto-majors` | S07 의 Σ̂ 는 **심볼쌍 축**에서 실측하므로 상관 인지 자체는 산다. 그러나 arbiter 의 *cluster* heat 캡은 여전히 포트 전체 캡이다. 사전 지도 §1 비대칭 ②의 잔여이며 별도 슬라이스 |
| B-4 | **ADD 크기 자체의 공동 해 미구현** | ⑤ 참조. 결속·incumbent·부분체결 재검은 적용, **사이징**은 S15(R4 §2·§3) |
| B-5 | **리플레이로 5심볼 공동 Σ̂ 재현 불가** — BNBUSDT 데이터셋 부재 | 데이터 확보 문제. 라이브는 5심볼 전부 관측하므로 영향 없음 |
| B-6 | **보수성 이중 계상(설계 선택, 기록)** | outstanding intent·포지션·예약은 (a) heat 예산에서 차감되고 (b) incumbent 열로도 들어간다. 두 축(자본 상한 vs 상관 gradient)이 다르고 방향이 fail-closed 라 그대로 뒀지만, **한 위험이 두 번 세어지는 것은 사실**이다. S15 성장최적 사이징에서 자본 상한과 gradient 를 한 목적함수로 합치면 자연히 해소된다 |
| B-7 | **live 비용 증가(구조적, 크기 미측정)** | 구 규칙은 비선별 심볼의 조립을 건너뛰어 심볼당 공개 GET 2회를 아꼈다. 지금은 **모든 후보를 가격 매긴다** — 가격 없는 후보는 배분 벡터에 들어갈 수 없으므로 설계상 불가피하다. **정정 기록**: 초안에 "B 런이 A 의 2배 이상 걸렸다"고 적었으나 그것은 런 사이 벽시계 간격(데이터셋 로드 + 내가 동시에 돌린 pytest 와의 경합)을 드라이브 시간으로 **오독**한 것이다. run dir 생성 → report.json 기록 실측은 **A 6.2·8.0분 / B 8.0·8.1·7.9분** 으로 사실상 차이가 없다(동시 부하 환경이라 깨끗한 벤치도 아니다). 남는 것은 **구조적 비용**: live watch 틱당 호가/깊이 읽기가 늘어난다 — 크기는 **미측정**이며 라이브에서 재야 한다 |
| B-8 | **S09 동시 작업자 미커밋 편집이 같은 워킹트리에 있다** | ⑧ 참조. 내 것이 아니므로 손대지 않았고, 그쪽 테스트 갱신이 착륙하면 그 1건은 해소된다. **커밋 시 `git add -A` 금지** — 두 슬라이스가 섞인다 |

### C. 성과에 대한 판정

**A/B 결과로 어느 정책이 낫다고 말하지 않는다.** n = 2 vs 3 트레이드, 양쪽 다 승률 0, 창 하나, 워밍업 300틱 뒤 300틱.
관측된 것은 **메커니즘**이다: 구 규칙이 실제로 시나리오 하나를 삭제하고 있었고(census `market_view:not_selected` 1건),
공동 배분은 그 시나리오를 경제성으로 판정해 받아들였다. 그 한 건이 손실이었다는 사실은 **표본 1**이며 정책 판정 근거가 아니다.

---

## ⑩ 검수 반영 (3렌즈 합본 — Codex gpt-6-astra dissent S1 5 · opus quant S1 3 · opus safety S1 3 + S2)

**작업 방식**: 항목마다 **실패 테스트로 먼저 재현**하고 그 다음 고쳤다. 아래 "재현" 열은 그 테스트 이름이고,
"재현 근거"는 **고치기 전에 실제로 관측한 값**이다(추정 아님 — 재현이 실측 불가한 항목은 그렇게 적었다).
발명 상수 0: 필요한 값은 기존 SSOT(S03 R 분모 · `EdgeEstimate.funding_r` · `exposure_unit_r_fraction` ·
`app.scan_interval_seconds` · Ledoit-Wolf 2004)에서 가져왔고, 못 가져온 것은 **미생산**으로 명시했다.

### S1 (차단 최소 집합)

| # | 지적 | 재현(실패 테스트) | 재현 근거(고치기 전 실측) | 반영 |
|---|---|---|---|---|
| 1 | **배분량이 승인에 배선되지 않음** (Codex ① · quant #5 · safety F4) | `tests/auto_trade/app/test_entry_execution.py::test_the_allocated_r_is_the_approved_sizes_ceiling` | 사이징 소비자를 끈 채로 돌리면 배분을 **절반**으로 줄여도 승인 명목가는 `1515.0` 그대로(기대 `757.5`) — Codex 의 "weight 1→1e-9 로 바꿔도 수량 동일"과 같은 사실 | `AllocationBinding.allocated_r` 신설 → `risk/sizing.resolve_leg_sizing` 의 **min-combine 후보 `allocation_cap`**. 승인 수량 = min(기존 사이징, 배분 R 환산). **상한이라 수량을 줄이기만 한다**(불증가 불변식 유지). ADD 레인도 같은 상한(그 레인의 R = 배치 결속의 **미사용 잔여 자본**; ADD 는 벡터의 자유 열이 아니라 부모와 같은 셋업 열이므로 자기 해가 없다 — 그 사실을 코드 주석에 명시) |
| 2 | **결속이 후보별이 아니라 전역 `latest()`** (Codex ② · safety F7·F8·F11) | `test_the_approval_binding_reaches_the_durable_order_facts`(E2E, SQL 주입 아님) · `test_the_single_shot_fill_path_is_not_armed_by_the_reallocation_recheck` · `tests/auto_trade/risk/test_management_intent.py::test_the_add_lane_is_bounded_by_the_allocation_it_binds_to` | 구판 E2E 는 결속이 **항상 비어 있었다**(`read_allocation_binding(...) is None` 을 단언하고 있었다) — 라이브 경로가 non-empty 결속을 만든 적이 없다는 뜻 | ① `intents` 아웃박스에 `(allocation_version, distribution_digest, allocated_r)` 3열 추가 — 04 게이트가 admit 한 **그 후보**의 스탬프를 **레그 CAS 와 같은 트랜잭션**에 쓴다(`apply_leg_event(allocation=...)`). ② 진입 레인이 `read_allocation_stamp(intent_id)` 로 읽어 06 에 주입 — 프로세스 전역 `latest()` 참조 제거. ③ `SHARED_ALLOCATION_BINDING_HOLDER` **모듈 전역 삭제** → composition root 가 런타임당 1개 생성해 게이트(publish)·진입/관리(read)에 주입(리플레이 런 간 오염 차단, `AllocationBindingHolder.reset()` 제공). ④ 잔여 전량 체결 구멍: 재검 완결성을 **주문 단위**(누적 체결 vs 최초 요청)로 판정 — 구판은 이번 시도(=잔여)만 봐서 잔여를 다 채우면 "전량 체결"로 통과했다 |
| 3 | **분포 좌표 불일치** (Codex ③ · quant #2·#9) | `tests/auto_trade/risk/test_joint_allocation.py::test_unit_risk_rescaling_puts_sigma_and_mu_in_the_same_coordinates` · `::test_unit_risk_rescaling_makes_the_correlation_bind_the_solution` · `::test_the_wealth_unit_keeps_the_solution_in_trade_sized_r` | 가격좌표 Σ(3e-7)로 풀면 ρ=0 → ρ=0.8 배분비가 **0.9 이상**(= ρ 의존 소멸). μμᵀ(≈2.5e-3)가 Σ 를 3자리 압도 | `to_unit_risk_scale()` — 심볼 수익을 그 후보의 위험단위(S03 `|사이징 좌표 − 무장 스톱|/가격`)로 나누는 변환. 그 좌표에서 대각은 **선언 단위**(스톱에서 −1R)라 남는 측정치는 상관이고, 이것이 지평 불일치까지 함께 없앤다. + 목적함수의 **wealth unit**(`exposure_unit_r_fraction`) 배선 — `r^T X` 는 자산 수익률이므로 R 카운트로 풀면 해가 `~mu`(먼지)가 된다. 실측: 재환산 후 ρ 비가 `1/(1+4·0.8)` 을 2% 이내로 재현(합성 Σ 아님 — `_equicorrelated` 는 생산자 출력과 같은 형태의 가격좌표 Σ 를 넣고 변환기를 태운다). **동기화**: 생산자(`bootstrap._ObservationCovarianceSource`)가 이제 **공통 패널**(모든 심볼이 읽힌 좌표)에서 차분하고, 한 주기(`app.scan_interval_seconds`)를 넘는 간격(=틱 결측)은 **버린다** |
| 4 | **explore 일괄 우선 지급** (Codex ④ · quant #6·#8 · safety F3·F13·F14) | `::test_a_measured_positive_edge_is_never_pushed_out_by_an_exploration_claim` · `::test_capital_exhausted_by_the_measured_solve_is_named_as_such` | 구판은 미졸업 열이 **자기 cap 전액을 먼저** 받아 측정 열이 0 을 받는 배치가 존재 | 3-pass 로 재작성: ①측정 열이 **전체 자본**에 대해 먼저 푼다 ②탐색은 그 잔여에서 pro-rata ③받은 탐색량을 `fixed_r` 에 넣고 측정 열을 재해(상관 할인 유지, 탐색은 재확대 없음 → 순환 없음). 자본 고갈 사유는 `allocation:capital_exhausted` 로 정정(구판은 `zero_weight` 오라벨). **EVSI 크기는 미생산**: R4 §2-d 의 EVSI 는 **남은 운용기간 h** 와 미래 운용가치 `V_h` 를 요구하는데 이 트리에 `h` 생산자가 없다(`research.md` 텍스트에만 존재; `learn/calibration` 은 사후 n·Bühlmann k 만 준다). 절반만 있는 식을 지어내는 것도, 계산 불가를 전부 0 으로 두어 미졸업 로스터를 통째로 지우는 것도 하지 않았다 — **순서만 고치고 크기는 S15 로 남긴다**(코드 주석에 동일 기록) |
| 5 | **보수적 창 선택이 방향 무시** (Codex ⑤ · quant #13) | `::test_the_conservative_window_is_judged_on_the_books_own_directions` | 분산 1·상관 ∓0.9 두 창에서 등가중 롱 비교는 롱/숏 책이 **더 위험한** 창(−0.9, dᵀΣd=3.8)을 "평온"으로 판정 | `CovarianceEstimate.mean_variance` 폐기 → `directional_variance(directions)`. 창 선택은 `conservative_covariance(..., directions=…)` 로 후보 방향 벡터에서 판정한다. 생산자는 창 **둘 다** 반환(`CovarianceWindows`)하고 배분이 자기 다리 부호로 화해 — 생산자는 후보를 모르기 때문 |
| 6 | **예약 cap 래칫 스코프 축소 = 하드 안전선 완화** (quant #3·#4 · safety F5·F9) | `tests/auto_trade/infra/test_effect_store.py::test_a_newer_allocation_does_not_release_a_live_reservations_tighter_cap` | 초안 SQL 로 돌리면 `DID NOT RAISE ApprovalConflict` — 새 배분 하나를 발행하는 것만으로 살아있는 예약의 더 타이트한 캡이 비교에서 빠진다 | `effect_store.prepare` 를 **구판 unscoped MIN 으로 되돌렸다**. `risk_reservations.allocation_version` 컬럼은 **기록만** 하고 판정에 닿지 않는다(SQL·주석·모델 docstring 3곳의 반대 방향 서술도 제거) |
| 7 | **marginal charge 부호·단위** (quant #7 · safety F6) | `tests/auto_trade/scenario/test_edge_arbiter.py::test_the_heat_deduction_stays_in_the_budgets_own_unit` | 구판은 예산이 1건분(×1.5)뿐인데 **2건을 입장**시켰다(측정 상관 0 → joint 증분이 자기 현금보다 작아서) | **결합 자체를 제거**했다(via-negativa). 근거: `HeatBudget` 은 위험액의 **합** 노름이고 joint 증분은 L2 노름이라 부등식 양변의 자가 다르며, |ρ|≤1 에서 L2 증분은 **항상** 자기 현금 이하라 이 결합은 구조적으로 예산을 **푸는 방향으로만** 작동한다. 게다가 요청받은 대로 부호를 넣으면 반대 방향 다리가 사실상 **공짜**가 되어 R4 가 경고한 "한쪽만 체결된 헤지"를 조장한다 — 더 위험한 방향이다. 소비자 0 이 된 `marginal_risk_charge` 도 삭제(dead code 금지). 상관 규율은 **배분 캡**(항목 1)이 소유하며, 그쪽은 수량을 줄이기만 해서 노름 충돌이 없다. `arbiter.decide` 는 HEAD 대비 **docstring 외 diff 0** |

### S2

| # | 지적 | 반영 |
|---|---|---|
| 8 | 같은 셋업 분할로 배분 ~2배 · ρ=.9999 KKT 잔차 · LW 수축량 불일치 | ① `group_mu` 를 **합 → cap 가중 평균**으로(μ 는 unit-risk 당 값이라 intensive; cap 만 extensive). 테스트 `test_legs_of_one_setup_share_a_single_allocation_column` 을 "2분할·4분할이 통짜와 동일"로 재작성 ② 수렴 기준을 상수 주석에 **명시**(ρ→1 에서 sweep 예산 소진 시 잔차 ~1e-6 R = 거래소 수량 격자보다 3자리 아래라 승인 수량을 못 움직인다 — "수렴"과 "sweep 소진"은 다른 사실이라 적는다) ③ **Ledoit-Wolf 2004 원식**으로 정합: 최대우도(1/n) 표본공분산 위에서 β·δ 를 계산. 반례 표본 `(±1,0),(0,±2)` 실측 — 구판 `0.5902777…` → 신 `0.9444444…`(참조 구현 값과 일치, `::test_the_shrinkage_matches_the_reference_ledoit_wolf_implementation`) |
| 9 | `funding_cost_r` 생산자 0 | **필드 삭제**. `EdgeEstimate.funding_r` 이 `net_lcb_after_execution_cost` 안에서 이미 빠지고 게이트는 그 수를 `mu_r` 로 넘긴다 — 배선했다면 같은 캐리를 **두 번** 물렸을 자리다. 소유자를 하나로 두는 것이 원천 제거(`::test_the_carry_has_exactly_one_owner_and_it_is_the_edge_estimate`) |
| 10 | 노출 리포트 제외 · 구 fixture 키 · `selection_active` 호환 | ① 노출 곡선을 **체결 원장에서 직접** 세운다(`initial_risk_cash` 는 fill 행에 실려 있다) — `net_pnl/net_r` 역산을 버려 **net-R=0** 과 **미청산** 포지션이 곡선에 들어온다(창 끝까지 열려 있던 포지션이야말로 그 창의 최대 동시 노출을 만든다) ② `tests/test_daily_self_review.py` 의 `long_symbols`/`short_symbols` → `anchor_symbol`/`rs_rank`, `tests/test_desk_route_contract.py` 의 `max_side_r`/`max_gross_r` 제거 ③ `daily_self_review.market_view_section` 이 `inputs_active` **또는** 구키 `selection_active` 를 읽는다(컷오버를 걸친 창이 자기 게이트 바닥 아래로 떨어지던 측정 아티팩트 제거) |
| 11 | 부분체결 재검 폐기율 · 결속 없는 승인 면제 계측 | ① **재검을 잔여 top-up 경로로 한정**했다. `allocation_version` 은 5s 게이트 tick 마다 다시 풀리므로 "승인 이후 배분이 바뀌었다"가 거의 항상 참인데, X6 단발 경로에서 이 재검이 걸리면 잔여가 방면되는 게 아니라 **체결 전체가 폐기**되고 그 다리는 이후 아무도 채우지 않는다 — 얇은 호가 부분체결이 사실상 전멸한다. R4 가 요구하는 것은 **잔여의 승인**을 옛 배분으로 자동 처리하지 말라는 것이고, 잔여를 실제로 주는 경로는 passive→taker top-up 하나다. 그 경로에서만 무장한다(`::test_the_single_shot_fill_path_is_not_armed_by_the_reallocation_recheck`). **폐기율 실측은 미생산** — 현 로스터 전 무기가 `AGGRESSIVE_REQUIRED` 라 top-up 경로가 구조적으로 도달 불가라 리플레이에서 표본 0이다(라이브 passive 도입 시 재야 한다) ② `allocation_binding_missing` / `allocation_binding_orders` 를 리플레이 리포트 `covariance_summary` 에 durable 계측 — 면제가 예외인지 상시인지는 세어야 알 수 있다 |
| 12 | fail-open 3중 | **부분 반영 + 1건 의도적 이견(정직 표기)**. incumbent 판독 실패 → `allocation:book_unreadable` **defer**(빈 책 배분은 살아있는 포지션의 상관 할인을 전부 지운다 — 2026-09-04 실패의 에러 경로 재입장), solver 예외 → `allocation:solver_failed` **defer**, R 단위 판독 실패 → `allocation:unit_unreadable` defer. **공분산 부재는 defer 하지 않았다** — 프롬프트는 `covariance_warmup` defer 를 지시했으나, 그것은 부팅 워밍업·관측 레인 딸꾹질을 "아무것도 안 함"으로 바꾸고 단위 스코프까지 막는다. 대신 **미측정 교차항을 최대 위험가산으로** 채웠다(측정 범위의 극단이지 범위 밖 발명이 아니며, 롱/숏 조합으로 우회 불가). 결과: 측정이 없으면 배분이 **더 좁아지고** 공급은 유지된다 — safety F9 의 실체(부재가 게이트를 조용히 완화)는 해소되고 공급 중단은 만들지 않는다(`::test_an_unmeasured_pair_is_charged_as_maximally_risk_adding`, `::test_every_degraded_covariance_path_still_supplies`) |
| 13 | 세션 결과·PLAN 문구 정직화 + A/B 재실행 | 아래 §A/B 재실행. PLAN 30행의 "예약 cap 배분 스코프 개정"·"arbiter 상관 결합" 문구는 **철회 사실로 교체**했고, 배분량 배선·후보별 결속·미측정 보수화를 추가했다 |

### 기각 · 미생산 (침묵하지 않고 기록)

| 항목 | 판정 |
|---|---|
| 항목 7 "부호 적용 + 단위 통일" | **다른 방법으로 이행**. 부호를 넣은 joint 증분은 반대 방향 다리를 공짜로 만들어 **더 위험**해진다. 단위 통일을 예산의 자(standalone 합)로 맞추는 방향으로 이행했고, 그 결과 결합 자체가 사라졌다 |
| 항목 5 "창 비교를 후보 방향 벡터로" | **그대로 이행**. 다만 생산자→배분 seam 을 `CovarianceWindows` 로 바꿔야 했다(생산자는 후보를 모른다) |
| 항목 3 "지평은 후보 style 보유지평에 맞춰 겹침창 합산" | **미생산**. 스타일별 **보유지평** SSOT 가 이 트리에 없다(`exit_review.markout_horizon_bars` 는 청산 **후** 관측창이지 보유기간이 아니고, `limits.style_base_r` 에는 시간이 없다). 대신 좌표를 **선언 단위**(스톱에서 −1R)로 옮겨 지평 불일치 자체를 제거했다 — 상관은 시간 스케일에 불변이므로 배분이 실제로 읽는 값은 손실 없다 |
| 항목 4 "EVSI 원문대로 구현" | **미생산**. 남은 운용기간 `h` 와 `V_h` 생산자 부재(위 표 4행). 순서(측정 우선)만 고쳤다 |
| 항목 12 "공분산 부재 = defer" | **이견 + 대안 이행**(위 표 12행) |
| 항목 11 "폐기율 기재" | **미측정**. top-up 경로가 현 로스터에서 도달 불가(표본 0) |
| working maker 잔여 취소 | **미생산**. 배분이 교체됐을 때 *아직 걸려 있는* maker 잔여를 취소하는 결정 seam 이 없다. 현 로스터 전 무기 `AGGRESSIVE_REQUIRED` 라 라이브 도달 불가이며, passive 도입 슬라이스에서 함께 설계해야 한다 |

### A/B 재실행 (검수 반영 후, 같은 조건)

**조건**: BTC+ETH+SOL 교집합 창, `step=1h`, `warmup_ticks=300`, `max_ticks=300`, 시드 10,000,
`%TEMP%` 격리 runs_root. 정책은 `run_replay(allocation_policy=...)` 로 통째 치환(판정 안 플래그 0).

| | 정책 A (구 3심볼 + 2R/2R/3R) | 정책 B (공동 배분, 검수 반영 후) |
|---|---|---|
| run_id | `replay-8732b8642d9f4d35` | `replay-907e0a29dca67bdf` |
| 청산 트레이드 | 2 | 3 |
| 승/패 | 0승 2패 | 0승 3패 |
| 실현 손익 | −104.46 USDT | −146.31 USDT |
| 창 수익률 | **−1.2391%** | **−1.7761%** |
| 최대 동시 포지션 | 1 | 1 |
| 최대 총 약정위험 | 89.43 USDT (시드 0.894%) | 89.98 USDT (시드 0.900%) |
| gate defer census | `market_view:not_selected` 1건 | 없음 |
| 배분 버전 수 | 2 | 3 |
| **결속 없는 진입 주문** | **0 / 2** | **0 / 3** |

**읽는 법 — 세 가지 사실만 말한다.**

1. **경제 결과는 검수 전 기록과 동일하다**(A −1.2391% · B −1.7761%, 최대 총 약정위험 89.43/89.98).
   즉 이 창에서는 **배분 캡이 구속하지 않았다** — 다른 캡(후보 자기 청구·heat·증거금)이 먼저 물렸다.
   "고쳤으니 좋아졌다"고 말할 근거가 이 런에는 없다. 캡이 실제로 무는지는 단위 축에서 실증했다
   (`test_the_allocated_r_is_the_approved_sizes_ceiling`: 배분 절반 → 승인 명목가 정확히 절반,
   먼지 → 미승인).
2. **결속이 실제 경로로 durable 하게 도달했다**: 두 정책 모두 진입 주문의 `allocation_version` 결측
   **0건**(A 0/2 · B 0/3). 검수 전에는 이 경로가 non-empty 결속을 만든 적이 없었다(그때의 E2E 테스트가
   `read_allocation_binding(...) is None` 을 단언하고 있었던 것이 증거다). quant #12 가 우려한
   "결속 없는 승인의 영구 면제"는 이 창에서 **상시가 아니라 0건**이다.
3. **메커니즘은 그대로다**: 구 규칙은 이 창에서 시나리오 하나를 실제로 삭제했고
   (census `market_view:not_selected` 1건), 공동 배분은 그 후보를 가격 매겨 경제성으로 판정했다.

**판정: 여전히 INCONCLUSIVE.** 표본 2 vs 3, 양쪽 승률 0, 창 하나. 어느 정책이 낫다고 말하지 않는다.

### 검수 반영 후 검증 (요약행 인용)

지정 명령(프롬프트 §검증 — `tests/auto_trade/{risk,app,observe,scenario,infra}` +
`replay/test_report.py` + `replay/test_driver.py` + `tests/test_{crypto_desk,daily_self_review,desk_route_contract}.py`):

```
3572 passed, 1 skipped in 470.02s (0:07:50)
```

`tests/auto_trade` 전체:

```
6832 passed, 1 skipped in 489.22s (0:08:09)
```

안전 불변식 · 계획 드리프트:

```
safety invariant check: PASS
prompt drift audit: PASS
```

경계 준수(재확인): `execute/shadow.py` · `infra/kill.py` · `replay/{transport,clock}.py` **diff 0**.
`scenario/arbiter.py` 는 HEAD 대비 **docstring 9줄 추가만**(상관 결합 철회로 로직 복원).
신규 주문 경로 0 · 심볼 고정 · mutation 단일경로 · **승인 수량 불증가**(배분은 min-combine 상한이라
줄이기만 한다) · PIT 규약 불변. **커밋하지 않았다.** S09 소유 파일(`strategy/**` · `weapons/C{1,2}` ·
`app/composition.py` · `replay/{experiment,bundle}.py` 와 그 테스트)은 **한 줄도 건드리지 않았다**.
### R2 반영 (Codex gpt-6-astra 2차 dissent S1 4건 — 전부 실패 테스트로 재현 후 수정)

2차 검수는 1차 반영본을 다시 반증해 **S1 4건**을 남겼다. 네 건 모두 먼저 **실패하는 테스트로
재현**하고(아래 "재현" 열이 그 테스트다) 그 다음 고쳤다. 발명 상수 0 · 신규 파일 0.

| # | 결함 | 재현 테스트(먼저 red) | 수정 |
|---|---|---|---|
| 1 | Σ̂ 를 R 좌표로 옮길 때 **자기 표준편차**로 나눠 대각을 1 로 고정 → 가격분산 4e-4·손절폭 1% 에서 R 분산이 4 인데 1 (자기위험 4배 과소, 배분 과대) | `test_the_risk_unit_denominator_is_the_geometry_stop_distance` · `test_a_risk_unit_wider_than_the_tape_never_falls_below_the_declared_unit` | `to_unit_risk_scale(estimate, *, risk_units)` — 분모를 **S03 경제기하의 R 분모**(`sizing_risk_per_unit`/`sizing_coordinate`, 후보·outstanding intent) · **포지션의 armed stop 거리**(`\|mark−stop\|/mark`) · **예약 행의 `risk_cash/notional`** 로 받아 `Σ_R[i][j]=Σ[i][j]/(d_i d_j)`. 분모는 `min(d_i, √Σ[i][i])` — 측정창이 한 스캔 주기라 선언 단위(스톱에서 −1R = 분산 1) **아래로는 내려가지 않는다**(짧은 주기 국면에서 구 상관행렬과 정확히 일치 = 승인 수량 불증가). 열이 자기 분모를 실어 나르도록 `AllocationOpportunity.risk_unit_fraction` 추가(솔버는 읽지 않는다) |
| 2 | pass 3(탐색 위험을 gradient 에 얹은 재해)이 **측정 열을 축출** — μ=0.002 단독 0.20R → 탐색 추가 후 0R, 탐색 0.80R (공분산 부재·ρ=0.8 모두) | `test_a_thin_measured_edge_survives_the_post_exploration_resolve[covariance0/1]` | 측정 열의 **1차 해를 하한으로 고정**(`lower[position] = solution[position]` 후 재해). 하한은 구조상 실현 가능하다 — 탐색은 `capital − Σ(1차 해)` 에서만 배급되므로 하한+탐색 ≤ 자본. 상쇄 방향 탐색은 여전히 그 열을 **키운다**(실측 0.0099 → 2.86) = gradient 결합은 살아 있고 하한만 생겼다. 구 계약을 담던 `test_exploration_claims_still_shrink_the_measured_columns_around_them` 은 그 사실을 그대로 담아 `test_an_exploration_claim_enters_the_gradient_but_never_evicts_a_measured_column` 으로 교체 |
| 3 | 스탬프 **판독 실패 → `None` → 상한 해제** → 승인 명목 757.5 → **1515.0**(승인 수량 증가) | `test_an_unreadable_allocation_stamp_defers_instead_of_lifting_the_ceiling`(1515.0 실측 재현) · `test_an_intent_with_no_allocation_stamp_is_deferred_not_sized_without_a_ceiling` | `_allocation_stamp` → `(binding, defer reason)`. 판독 예외 = `allocation_stamp_unreadable`, 스탬프 부재 = `allocation_binding_missing`, **둘 다 `EntryExecutionOutcome.DEFERRED`**(비소비 — 다음 틱에 재경쟁, 죽음은 reaper 소유). 근거: 라이브 READY outbox 행은 전부 04 게이트의 `apply_leg_event` 가 자기 배분 스탬프와 **한 트랜잭션**으로 쓴다 — 스탬프 없는 행은 그 배분에 들어간 적이 없는 후보다 |
| 4 | 잔여 top-up 에서 기존 0.4 + 잔여 0.6 을 합산해 "주문 완결"로 읽고 **재검 면제** → 배분이 바뀌어도 결속 조회 없이 통과 | `test_a_topped_up_order_is_re_checked_even_when_the_residual_completes_it` · (과차단 반대편) `test_a_topped_up_order_under_the_same_allocation_still_completes` | `_reallocation_reason` 의 완결 면제(`filled >= requested − tol → None`) **삭제**. 재검이 무장되는 경로는 passive→taker top-up 하나뿐이고 그 주문은 정의상 이미 부분체결이라, 잔여가 주문을 완결시킨다는 사실이 "그 벡터대로 채워졌다"를 뜻하지 않는다. 구 계약을 담던 `test_a_full_fill_is_never_re_checked_even_when_the_allocation_moved_on` 삭제 |

**변경 파일(R2, 신규 0)**

- `00_auto_trade/src/auto_trade/risk/joint_allocation.py` — ①`to_unit_risk_scale` 분모 계약 + `CovarianceWindows.in_unit_risk_scale(risk_units)` · ①`AllocationOpportunity.risk_unit_fraction` · ②pass 3 하한
- `00_auto_trade/src/auto_trade/app/opportunity_gate.py` — ①`_intent_risk_unit_fraction`(경제기하 SSOT 재사용) + 후보·포지션·예약·outstanding intent 4개 생산 지점 + 심볼별 `min` 지도
- `00_auto_trade/src/auto_trade/app/entry_execution.py` — ③`_allocation_stamp` fail-closed 2사유 + `_prepare_and_claim` 보류 · ④완결 면제 삭제
- 테스트 4: `tests/auto_trade/risk/test_joint_allocation.py` · `tests/auto_trade/app/test_entry_execution.py` · `tests/auto_trade/app/test_opportunity_gate.py` · `tests/auto_trade/scenario/test_arbiter_universe.py`

**하네스 정합(③ 때문에 필요했던 것, 숨기지 않고 기록)**: 진입 레인 픽스처는 READY 행을 스탬프 없이
심고 있었다 — 라이브에서는 불가능한 모양이다(게이트가 항상 찍는다). `_seed_ready_intent` ·
`_seed_scenario_handoff` · `_build` 의 기본값을 **비구속 스탬프**(`allocated_r=1e9` — 기존 테스트가
이미 "1e9 는 상한을 걸지 않는다"를 단언한다)로 바꿔 라이브 모양과 맞췄고, `_build` 는 그 스탬프를
현재 배분으로도 읽히게 했다(= 입장 직후 틱의 라이브 모양). 게이트·arbiter 픽스처의 SimpleNamespace
대역에는 **선언 기하 2좌표**와 포지션 `mark/stop` · 예약 `notional` 을 실었다 — 그 값들이 없으면
`_allocate` 가 배치를 보류하기 때문이며, 그 보류 자체는 fail-closed 로 옳다.

**검증(요약행 인용 — 이 세션에서 직접 실행)**

지정 명령(프롬프트 §검증 — `tests/auto_trade/risk` + `app/test_opportunity_gate.py` +
`app/test_entry_execution.py` + `tests/auto_trade/scenario` + `infra/test_effect_store.py`):

```
683 passed in 14.70s
```

`tests/auto_trade` 전체:

```
6839 passed, 1 skipped in 454.12s (0:07:34)
```

안전 불변식:

```
safety invariant check: PASS
```

**경계(R2 재확인)**: `execute/shadow.py` · `infra/kill.py` · `replay/{transport,clock}.py` **무수정**.
신규 주문 경로 0 · 심볼 고정 · mutation 단일경로 · PIT 불변. **승인 수량 불증가**: ①은 분모 하한
때문에 R 분산을 **키우기만** 하고(=배분은 줄기만 한다), ③은 상한 해제를 **보류**로 바꾸며, ④는 통과를
**재검**으로 바꾼다. ②만 측정 열의 배분을 (탐색에 뺏겼던 만큼) 되돌리는 방향이지만 그 값은 자기 1차
해와 자기 `max_r` 을 넘지 않고 총합은 공유 자본 안이다. **커밋하지 않았다.** S09 소유 파일
(`strategy/**` · `weapons/C{1,2}` · `app/composition.py` · `replay/{experiment,bundle}.py` 와 그 테스트)은
**한 줄도 건드리지 않았다**.

**R2 잔여 위험**

1. **구 durable 행의 일시 보류**(③의 대가): 이 변경 전에 발행돼 스탬프가 없는 READY outbox 행은
   이제 진입되지 않고 TTL/reaper 로 죽는다. 라이브 재기동 시 그 행 수만큼 한 번의 공급 공백이 생길 수
   있다 — 셋업은 04 가 다시 materialize 하므로 신호 손실은 아니지만, **재기동 직후 defer 사유
   `allocation_binding_missing` 이 몇 건 찍히는지**는 실측으로 확인해야 한다(미측정).
2. **①의 분산 수준은 여전히 미생산**: 한 스캔 주기의 가격분산을 거래 한 건의 R 분산으로 환산할
   horizon SSOT 가 이 저장소에 없다. 지금은 "측정치가 선언 단위를 넘으면 측정치, 아니면 선언 단위"라는
   보수적 절충이며, 실제 보유기간이 한 주기보다 길면 **여전히 과소계상**이다(방향은 알지만 크기는 미측정).
3. **②의 하한은 상관 규율을 한 방향으로 포기한다**: 같은 방향 탐색이 요구하는 축소를 측정 열이
   받지 않고 탐색이 받는다. 총 위험은 공유 자본 안이라 안전선은 불변이지만, "탐색과 측정이 함께
   과대해지는" 국면이 이론적으로 남는다 — 탐색 청구의 EVSI 사이징(S15, horizon `h` 필요)이 들어오면
   재판정 대상이다.
4. **④의 과차단 여부는 표본 0**: 라이브 top-up 자체가 아직 관측된 적이 없다(로스터 전 무기가
   `AGGRESSIVE_REQUIRED` 라 passive 경로 미도달). 완결 면제를 없앤 효과도, 그 부작용도 **측정 전이다**.


---

## lead 통합 — 검수 원문·판정 (Codex astra R1~R3 · opus quant-reviewer · opus safety-auditor)

3렌즈 R1 = S1 11건(Codex 5·quant 3·safety 3) → 교정 1회차(13항목) → Codex R2 dissent S1 4건 → 교정 2회차 → **Codex R3 sign**. S0 = 0(실거래 표면·kill·lookahead 전 렌즈 rejected). opus quant/safety 원문은 본 세션 결과 §⑩ 의 항목별 반영표에 흡수(원문 요지: quant #1 노출 상한 완화 미보상·#2 Σ̂/μ 단위·#3 예약 cap 완화(S15 소관) / safety F3~F5 explore·해 벡터 미소비·ADD 래칫).

### Codex R1
> S1 accepted ① **배분량 미배선**: weight를 `1→1e-9`로 바꿔도 입장·intent 비율이 동일하며, 승인은 기존 수량 15·위험액 90입니다. `P/app/opportunity_gate.py:496`, `P/risk/engine.py:357`.
> S1 accepted ② **승인 결속 불완전**: 후보별 배분 대신 전역 `latest()`를 기록합니다. 구 배분의 잔여 6을 전량 체결하면 재검이 `None`으로 통과하며, 빈 결속·ADD·working maker에도 구멍이 있습니다. `P/app/entry_service.py:294`, `P/app/entry_execution.py:1317`, `P/app/manage_execution.py:7046`.
> S1 accepted ③ **분포 좌표 불일치**: 스캔 가격수익률 Σ·거래별 net-R μ·기준위험단위 r를 변환 없이 결합합니다. 누락 틱에서는 서로 다른 시작점의 수익률까지 같은 표본으로 합칩니다. `P/app/bootstrap.py:694`, `P/app/bootstrap.py:703`, `P/app/opportunity_gate.py:828`.
> S1 accepted ④ **explore 일괄 우선 지급**: 미졸업 5기회는 ρ=0·0.8 모두 각 1R이며, 탐색 수요가 자본을 소진하면 양의 측정 엣지가 밀립니다. EVSI 근거 없이 상관 최적화를 우회합니다. `P/risk/joint_allocation.py:887`, `01_flow_V3/DESIGN_V2_REBUILD.md:352`.
> S1 accepted ⑤ **보수적 창 선택 반례**: 분산 1·상관 ±0.9의 롱/숏 조합에서 선택된 해는 각 0.0998, 다른 창의 해는 0.005263입니다. 등가중 롱 분산 비교는 실제 방향별 위험을 보수적으로 제한하지 않습니다. `P/risk/joint_allocation.py:528`.
> S2 accepted — **수학 반례 3건**: 동일 셋업 분할로 배분 약 2배(`joint_allocation.py:825`); ρ=.9999에서 500회 후 KKT 잔차 약 9e-7(`:899`); 표본 `(±1,0),(0,±2)`의 수축량 .590278은 [표준 구현](https://github.com/scikit-learn/scikit-learn/blob/cc50648cc/sklearn/covariance/_shrunk_covariance.py)의 .944444와 불일치합니다(`:454`,`:479`).
> S2 accepted — 노출 보고는 미청산·net-R=0 거래를 제외하며, 구 선별·예산 키도 테스트 fixture에 남습니다. `P/replay/report.py:735`, `P/replay/report.py:2367`, `tests/test_daily_self_review.py:361`, `tests/test_desk_route_contract.py:649`.
> rejected — 조회 경로의 미래 capture 유입(`P/infra/observation_snapshots.py:455`), PSD 대각 훼손·AR(1) 부호 오류. shadow.py diff=0·5심볼 유지. 지정 테스트 **303 passed, 임시경로 쓰기 제한으로 1 error**입니다.
> PM-B S07: dissent — 차단 최소 집합: ①배분량 승인 배선 ②후보별 영속 결속·잔여/ADD/maker 재검 ③분포 단위·구간 정합 ④explore 근거 ⑤방향별 스트레스 평가
> END_OF_PMB_S07

### Codex R2
> 대표님, 지정 pytest는 **493 passed·110 setup errors**입니다. 임시폴더 쓰기 금지로 영속성·리플레이 E2E는 미검증입니다.  
> 정상 상한은 진입 명목 1515→757.5, ADD 수량 3→1.5로 감소하고 0이면 거부됐습니다([sizing.py:502](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:502)).  
> **S1 — 단위 불일치 잔존:** S03 손절 분모를 사용하지 않고 분산을 1로 고정합니다. 가격분산 0.0004·손절폭 1%이면 R분산은 4인데 결과는 1입니다([joint_allocation.py:630](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/joint_allocation.py:630)).  
> **S1 — explore 우선권 잔존:** μ=0.002 측정 후보가 단독 0.20R→탐색 추가 후 0R, 탐색은 0.80R입니다. 공분산 부재·ρ=0.8 모두 재현됐습니다([joint_allocation.py:1158](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/joint_allocation.py:1158)).  
> **S1 — 스탬프 판독 실패 시 상한 해제:** 읽기 예외→`None`으로 승인 명목이 757.5→1515로 증가했습니다([entry_execution.py:1307](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1307)).  
> **S1 — 잔여 전량 체결 재검 우회:** 기존 0.4+잔여 0.6을 합산하여 넘기므로 배분이 바뀌어도 결속 조회 없이 통과합니다([호출:2483](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:2483), [면제:1365](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1365)).  
> PM-B S07 R2: dissent — 차단 최소 집합: R분모·분포 단위 정합, explore의 측정 후보 축출, 스탬프 판독 실패 시 상한 해제, 잔여 전량 체결 재검 우회  
> END_OF_PMB_S07_R2

### Codex R3 — sign
> 대표님, 신규 S1 이상 미발견입니다. 지정 테스트: **497 passed·113 환경 오류**(임시경로 쓰기 금지로 해당 테스트 미검증).
> R 분산은 d=4%에서 0.25→1로 **4배 과대계상**하며, 하한·자본 330개 probe의 최대 초과는 3.3e-10R입니다([변환:642](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/joint_allocation.py:642), [하한:1181](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/joint_allocation.py:1181)).
> 스탬프 오류·부재는 승인 전 보류하며, 메모리 DB에서 TTL 정각 제거를 확인했습니다([보류:1098](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1098), [만료:1696](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/scenario_store.py:1696)).
> 잔여 완결은 동일 배분이면 통과하고 변경 배분이면 거부됨을 메모리 probe로 확인했습니다([비교:1418](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1418)).
> PM-B S07 R3: sign
> END_OF_PMB_S07_R3

lead 주: Codex 세션의 환경 오류(임시경로 쓰기 금지)는 코드 결함 근거로 채택하지 않음. R3 의 "d=4% 에서 R 분산 4배 과대계상" 은 `min(d_i, √Σ_ii)` 규칙의 보수 방향(승인 수량 불증가) 결과로 기록 — 지평 SSOT(S15) 도입 시 재판정.

### lead 전체 회귀 (교정 2회차 트리)
`7004 passed, 1 skipped in 660.35s (0:11:00)` · `safety invariant check: PASS` · `prompt drift audit: PASS`
