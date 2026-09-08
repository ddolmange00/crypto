# S08 — 19무기 패밀리·근거·변주 정리 (V2 rebuild 슬라이스 8)

- 브랜치 `feature/v2-rebuild` (착수 시 HEAD `7563521d`, 작업 중 S04 가 `923bebda`·`c677e2f5` 로 착륙 — 무접촉)
- 계약 = `01_flow_V3/DESIGN_V2_REBUILD.md` §6·§11 S08·§12-3 · 사전 지도 = `01_flow_V3/03_strategy/research.md`
- 커밋 없음(지시대로). 무기 동작 변경 = 분류·선언·중복 추출뿐 — 단 **검수 전 판본은 BM2/BM3 강도 다이얼 읽기 순서가 거래량 가드 앞으로 이동해 "동작 변경 0" 이 틀렸다**(Codex S2, 아래 §검수 반영 — lead 가 지연 읽기로 복원).

---

## ① 사전 지도 `Uncertain / 미확인` 4건 판정 (실코드 근거)

| # | 미확인 항목 | 판정 | 근거 |
|---|---|---|---|
| 1 | BM1·L2·L4 가 `structural_target` 을 안 쓰는 이유(설계 vs 누락) | **설계 선택 — 누락 아님** | 셋 다 TP 좌표를 detector 가 만든 micro anchor 에서 뽑는다: BM1 `MEASURED_MOVE`(`weapons/BM1_momentum_burst_scalp/blueprint.py:57,67,75`), L2 `NAKED_POC`(`weapons/L2_naked_poc_magnet_scalp/blueprint.py:42,100`), L4 `BOLLINGER_ENVELOPE` 중심(`weapons/L4_scalp3m_mr_scalp/blueprint.py:55,65,160`). 레벨북 `structural_target` 을 얹으면 TP 소스가 둘이 되어 이원화된다 |
| 2 | `family` 문자열 10종의 소비자 — HTML/JS 미조사 | **소비자 총 2곳. JS 는 서버가 한글로 바꾼 값만 출력** | 라이브 트리 전수 grep(`.py`/`.js`/`.html`/`.json`): ① `app/scan.py:1301` `situation_hint=spec.family` ② `scripts/ops/desk_data.py:5032` `_FAMILY_KR.get(spec.family, spec.family)`. JS 는 `scripts/ops/desk/learning.js:95`·`desk/research.js:130` 에서 값을 **출력만** 한다(맵핑·분기 0) |
| 3 | 8 boot invariant 에 `family`/`style` 검증 없음 + `style` 런타임 소비자 | **둘 다 확인** | 구 invariant 1~8 은 id·앵커·트리거·무효화만 본다(`strategy/manifest.py:130-376` 정독) → S08 의 invariant 9 가 family 를 처음 잠근다. `style` 실소비자 = `risk/edge_policy.py:51` `limits.style_base_r[edge.style]` · `risk/engine.py:135,214` · `risk/management.py:231` · `risk/models.py:372-387`(`tier_mult` 키 일치 강제) · calibration 셀 키 `CellKey(strategy_id, regime, side, style)`(`learn/calibration.py:346`). **`style` 동결이 계보 보존의 필요조건**임을 실코드로 확인 |
| 4 | §1.1 원장 수치(exit_reviews 38건)를 sqlite 로 재확인 안 함 | **여전히 미확인 — 경계 밖** | `data/auto_trade_runtime/**` 는 본 슬라이스 금지 경로. 그래서 19무기 전부 `evidence_status=OPERATIONAL` 로 두고 상향은 근거 파일이 붙을 때로 미룬다(invariant 9 가 근거 없는 상향을 부팅에서 막는다) |

**추가 확인(사전 지도에 없던 사실)**: `family` 는 `_opinion_id` 페이로드에 **없다**
(`strategy/confluence.py:79-82` = strategy_id·blueprint_id·frame_id·side·disposition·evidence·exclusions·organ).
즉 재분류가 opinion 식별자도 바꾸지 않는다.

---

## ② 19무기 family / variant / mechanism / evidence_status

`variant` 는 전부 코드 식별자(detector id·detector 클래스명·blueprint 기하 primitive·strategy_id 스템)에서 땄다 — 창작 0.

### ① `TREND_CONTINUATION_EXPANSION` (9)

| 무기 | variant | mechanism | 근거 |
|---|---|---|---|
| B_breakout_day | `breakout_acceptance` | 레벨을 넘어선 뒤 그 위에서 수용된 돌파는 리테스트에서 같은 방향 확장을 이어간다 | detector id `breakout_acceptance` |
| A5_htf_day_pullback | `htf_day_pullback` | 1h EMA20/50 정렬 추세에서 15m EMA20 되돌림이 끝나는 종가 돌파 | `HtfDayPullbackStructureDetector` |
| A6_breakdown_short_swing | `breakdown_short_structure` | 1h 추세 방향으로 15m EMA 가 거부된 뒤의 종가 이탈 = 추세 재개(부호대칭) | `BreakdownShortStructureDetector` |
| A_pullback_swing | `pullback_structure` | 추세 안의 눌림이 구조 품질을 유지한 채 끝나면 추세가 지속된다 | detector id `pullback_structure` |
| L3_trendline_bounce_day | `trendline_bounce` | 투영 추세선 밴드 거부 + 볼륨이면 그 추세선 방향 이동이 재개된다 | `TrendlineBounceDetector` |
| BM1_momentum_burst_scalp | `momentum_burst_flow` | 봉 형상 밴드 안의 절제된 15m 임펄스가 흐름을 받으면 확장이 이어진다 | `MomentumBurstFlowDetector` |
| BM2_vol_contraction_scalp | `vol_contraction_flow` | 볼린저 스퀴즈가 상위TF 정렬 방향으로 종가 돌파 + 볼륨 확장 | `VolatilityContractionFlowDetector` |
| BM3_day5m_transition_day | `supertrend_flip_flow` | 5m 슈퍼트렌드 전환 + 1h EMA 정렬 + 볼륨 확장 = 새 확장 구간 | `SupertrendFlipVolumeDetector` |
| C2_bear_continuation_swing | `continuation_pattern_retest` | 플래그·삼각수렴 지속 패턴의 이탈 후 리테스트 = 직전 추세 재개의 패턴 어휘 | detector 4종 + blueprint `pattern_retest` |

### ② `STRUCTURE_RECLAIM_FAILED_BREAK` (6)

| 무기 | variant | mechanism | 근거 |
|---|---|---|---|
| L1_fvg_reclaim_day | `fvg_reclaim` | 미소진 FVG 이탈 후 종가 되찾기 = 그 이탈이 실패였다는 뜻 | detector id `fvg_reclaim_structure` |
| S_sweep_reversal_swing | `liquidity_sweep_reclaim` | 레인지 엣지 유동성 스윕의 즉시 리클레임 = 실패한 돌파, 레인지 회귀 | blueprint 트리거 키 `liquidity_sweep_reclaim` |
| L2_naked_poc_magnet_scalp | `naked_poc_magnet` | 미방문 세션 POC 는 자석이라 이탈한 가격이 반전봉과 함께 회귀 | `NakedPocMagnetDetector` |
| L4_scalp3m_mr_scalp | `scalp3m_band_rejection` | 3m 외곽 밴드 이탈의 종가 거부 = 확장 실패, 중심 회귀 | detector id `scalp3m_closed_band_rejection` |
| RF1_band_fade_scalp | `keltner_vwap_band_fade` | 켈트너/VWAP ±2σ 밖 확장 소진 후 밴드 재진입 = 기준가 회귀 | `KeltnerRsiBandReentryDetector`·`VwapSigmaBandReversionDetector` |
| C1_topping_reversal_swing | `reversal_pattern_retest` | 쌍봉·H&S·웻지 넥라인 이탈 후 리테스트 = 지속 실패의 패턴 어휘 | detector 6종 + blueprint `pattern_retest` |

### ③ `CROSS_SYMBOL_RELATIVE` — **무기 0** · (연구가설) `EXECUTION_RESEARCH` — **무기 0**

RS·시장관은 `observe/market_view.py`(기회 배분)에만 있고 weapon detector 는 없다(`weapons/**` 전수 grep 0건). S10·S12 소유.

### ④ `POSITIONING_FUNDING_IMBALANCE` (4)

| 무기 | variant | mechanism | 근거 |
|---|---|---|---|
| RF3_crowd_fade_scalp | `crowd_top_divergence_fade` | 군중↔스마트머니 robust-z 극단 + 테이커 flip → 과밀측이 밀린다 | detector id `rf3_crowd_top_divergence_fade` |
| RF4_funding_fade_scalp | `funding_contrarian` | 펀딩 극단인데 1h 추세가 약하면 그 비용은 과밀 포지션의 대가다 | `FundingContrarianFadeDetector` |
| RF6_lsr_flat_funding_scalp | `lsr_flat_funding` | LSR 극단인데 펀딩 평탄 = 비용으로 정산 안 된 군중 편향 | `LsrFlatFundingFadeDetector` |
| R_gex_reversal_scalp | `gex_expiry_pin_fade` | 만기 근처 옵션 포지셔닝(max-pain)이 비패닉 변위를 핀으로 되돌린다 | detector id `r_gex_expiry_pin_fade` |

**`evidence_status` = 19/19 `OPERATIONAL`, `evidence_ref` = 19/19 빈칸.** §1.1 원장은 무기당 n≤6(체결 0 이 8무기)이라
연구채택 이상의 근거가 없다. 소표본은 INCONCLUSIVE 이지 승격 사유도 삭제 사유도 아니다(§12-3). 상향 금지 준수.

**DESIGN §6 정정**: 초안이 A6 를 ①과 ④에 동시 배치 → **① 단독**으로 정정. 사유 = A6 `required_evidence` 가
`STRUCTURE` 하나뿐이고(`weapons/A6_breakdown_short_swing/manifest.py:68`), 판정 커널은 1h EMA20 추세 + 15m EMA 거부 +
종가 이탈(`detectors.py:105,228-240`)이며, 유일하게 읽는 포지셔닝 값 `funding_rate` 는 **차단이 아니라 기록 전용**으로
강등돼 있다(`detectors.py:200-227` — "a recorded fact, not a filter", 양측 blocking 0). ④ 의 네 번째 자리는 R 이 채운다.

---

## ③ invariant 9 — violation 코드와 테스트

`strategy/manifest.py`. 무기 단위 2 + 무기고 단위 1.

| 조건 | violation `item` | 위치 |
|---|---|---|
| 도메인 밖 `family` | `family is outside the declared domain: <값>` | `_collect_weapon_violations` (`manifest.py:379-385`) |
| `evidence_status` 가 `EvidenceStatus` 가 아님 | `evidence_status must be an EvidenceStatus` | 같은 함수 (`:386-389`) |
| `RESEARCH_ADOPTED`/`PERFORMANCE_PROMOTED` 인데 `evidence_ref` 없음 | `evidence status <값> requires an evidence_ref` | 같은 함수 (`:390-397`) |
| 같은 패밀리 안 `variant` 중복 | `duplicate family variant: <family>/<variant>` | `validate_arsenal` (`manifest.py:461-470`) — 관련 무기 **전부**에 violation |

테스트(`tests/auto_trade/strategy/test_weapon_manifest.py`):

- `test_invariant_9_rejects_a_family_outside_the_declared_domain` — 구 문자열 `momentum_burst`·`fixture` 둘 다 거부
- `test_invariant_9_requires_an_evidence_ref_above_operational` — 상향 2종 거부 + 근거 달면 통과 + `OPERATIONAL` 빈칸 통과
- `test_invariant_9_rejects_a_duplicate_variant_inside_one_family` — 중복 시 두 무기 모두 violation, **패밀리가 다르면 통과**
- `test_the_arsenal_family_assignment_is_exactly_the_declared_table` — 19무기 배정 스냅샷 + (family, variant) 유일성 + ③·연구가설 0개
- `test_every_weapon_declares_a_mechanism_and_claims_only_operational_evidence` — 상향 0 잠금

부팅 fail-closed 를 constructor 가 아니라 boot 에 둔 이유: `StrategySpec` 은 무기 아닌 픽스처에도 쓰이고,
"두 무기가 같은 변주명" 은 무기고를 조립해야 보이기 때문이다.

---

## ④ `family` 소비자 전수 grep + 재배선 (죽은 참조 0)

라이브 트리 grep(`.py`/`.js`/`.html`/`.json`, `00_auto_trade`·`tests`·`scripts`·`config`) 결과 소비자는 4종:

| 소비자 | 조치 |
|---|---|
| `app/scan.py:1301` `situation_hint=spec.family` | **무수정** — `situation_hint` 은 `_opinion_id` 페이로드 밖이고(`confluence.py:79-82`), src 어디서도 읽히지 않는 관측 라벨이다(전수 grep: 생성 3곳뿐) |
| `scripts/ops/desk_data.py:4842 _FAMILY_KR` → `:5032` | **재배선** — 구 10키 → `StrategyFamily` 5키 한글 라벨. `.get(spec.family, spec.family)` 폴백이 영어 원값을 흘리지 않도록 `tests/test_crypto_desk.py::test_every_strategy_family_has_a_korean_desk_label` 로 전수 잠금 |
| `scripts/ops/desk/learning.js:95`·`research.js:130` | **무수정** — 서버가 이미 한글로 바꾼 값을 출력만 한다(맵핑·분기 0) |
| `strategy/manifest.py`·`registry.py` | 신설(invariant 9 · `specs_in_family`) |

**죽은 참조 0 증명**: 구 10종 문자열(breakout / momentum / momentum_burst / trend_pullback / trend_breakdown /
chart_pattern / level / positioning_fade / options_positioning / liquidity_reversal) 전수 grep →
라이브 트리 잔존 **0건**(히트는 전부 `.claude/worktrees/**` = 타 작업자 격리 워크트리, 무접촉).
단 테스트 픽스처의 임의 family 문자열(`pilot`·`level`·`A_trend` 등)은 남겼다 — 무기가 아니어서 invariant 9 를
지지 않으며, 그 사실 자체가 "family 도메인은 무기고 계약"임을 보여준다.

---

## ⑤ 구조 중복 병합 5(a)(b) — 동작 불변 근거

**(a) RF4/RF6 `_stop_band` → `primitives.close_referenced_stop_band`** — 채택.

- 두 복제본은 주석의 legacy 파일명(`funding_contrarian_signal.py` vs `long_short_ratio_signal.py`)만 다른 완전 동일본.
- 등가 probe 실행: 원본 재구현 vs 신 함수, 70 grid point(close 5 × buffer 7 × side 2) **전부 일치**
  (LONG 경계 ≤0 → `None` 포함). 출력 = `close_referenced_stop_band == legacy on 70 grid points`.
- RF1(`detectors.py:85`)·RF3(`:162`)의 `_stop_band` 는 밴드 엣지·윅을 함께 보는 **다른 위험거리**라 병합 대상 아님 — 무접촉.
- `tests/auto_trade/strategy/test_rf4_funding_fade.py`·`test_rf6_lsr_flat_funding.py` 무수정 green.

**(b) BM2 `VolatilityContractionFlowDetector` ≡ BM3 `SupertrendFlipVolumeDetector` → `primitives.volume_expansion_flow`** — 채택.

- 동결한 것(호출부가 인자로 넘김): `detector_id` · 다이얼 접두 `bm2_`/`bm3_` · `vol_mult` 1.5/1.2 ·
  facts `event` · `reason` 문구 · `invalidation_hint`. 가드 코드명(`volume_baseline_unavailable`·
  `volume_expansion_below_min`)과 margin 식은 공용 함수 안에 리터럴로 고정 — census 계보 유지.
- **AST 인구조사 보호**: `test_promoted_parameters.py::_accessor_defaults` 는 **무기 파일만** 스캔한다.
  `parameter(context, "bm2_flow_strength_base", 0.55, ...)` 를 primitives 로 옮겼다면 테스트는 초록인 채
  드리프트 커버리지가 **조용히** 줄었을 것이다(거짓 안심). 그래서 다이얼 **읽기는 무기 파일에 남기고**
  해석된 숫자만 넘긴다. `test_promoted_parameters.py` 무수정 green.
- `test_bm2_vol_contraction.py`(facts `rvol`·`volume_baseline_excludes_trigger`·가드 코드) ·
  `test_bm3_day5m_transition.py`(facts + margin 손계산 2케이스) 무수정 green.
- 되돌림 없음.

**이번 슬라이스 제외(기록만)**: `B_breakout_day::BreakoutFlowQualityDetector` 는 같은 볼륨확장 계열(후보) — 무접촉.
C1/C2 가격축 미러 detector 병합은 **S09 소유** — C1 `DoubleBottomStructureDetector`(`detectors.py:791`)·
`InverseHeadShouldersStructureDetector`(`:897`)·`FallingWedgeStructureDetector`(`:1030`),
C2 `BullFlagStructureDetector`(`:729`)·`AscendingTriangleStructureDetector`(`:854`).
RF3/RF4/RF6/A6 에 복제된 `_gated_field_value`·`_body_band` 도 후보로만 기록(이번 지시 범위 밖).

---

## ⑥ 변경 파일 (43개, 커밋 없음)

**코어 4** — `strategy/spec.py`(`StrategyFamily`·`EvidenceStatus` Enum + 4필드 + `_required` 등록) ·
`strategy/manifest.py`(invariant 9) · `strategy/registry.py`(`specs_in_family`) ·
`strategy/primitives.py`(`close_referenced_stop_band`·`volume_expansion_flow`).

**무기 23** — manifest 19(family/variant/mechanism/evidence_status 선언) + detectors 4(BM2·BM3·RF4·RF6 병합).

**Desk 1** — `scripts/ops/desk_data.py`(`_FAMILY_KR` 재배선).

**문서 3** — `01_flow_V3/DESIGN_V2_REBUILD.md` §6 정정 · `01_flow_V3/03_strategy/Goal.md` §2.1·§2.4 ·
`01_flow_V3/03_strategy/research.md` "S08 확정" 절.

**테스트 12** — `test_weapon_manifest.py`(invariant 9 3케이스 + 배정 스냅샷 + 근거 상향 0) ·
`test_registry.py`(패밀리 조회 2케이스) · `tests/test_crypto_desk.py`(라벨 전수) ·
`test_r_gex_reversal.py`(family 단언 갱신) · 픽스처 8(`scan_fixtures.py`·`test_anchor_contract.py`·
`test_confluence.py`·`test_evaluator.py`·`test_naked_poc.py`·`test_requirements.py`·`test_scalp3m_mean_reversion.py`)
— 픽스처는 새 필수 필드(`variant`/`mechanism`) 선언만 추가.

`tests/auto_trade/strategy/test_passive_observe_roster.py` **무수정 green**(id·상태 불변의 증거).

---

## ⑦ 검증 결과 (요약행 인용)

지정 3범위 — `tests/test_desk_data.py` 는 **존재하지 않아**(실측) 실제 데스크 테스트 `tests/test_crypto_desk.py` 로 대체:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade/strategy tests/auto_trade/weapons tests/test_crypto_desk.py
841 passed in 22.46s
```

전체 회귀:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
6652 passed, 1 skipped in 531.48s (0:08:51)
```

부팅 스모크 + AST 인구조사 + 로스터
(`test_weapon_manifest.py::test_discovered_arsenal_validates_every_observed_weapon_and_reports_exact_disabled_set`
+ `test_promoted_parameters.py` + `test_passive_observe_roster.py`):

```
99 passed in 1.50s
```

safety:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS
```

착수 baseline(변경 전, strategy+weapons 2범위) = `724 passed in 6.13s`.

---

## ⑧ 미해결 / 남은 위험

1. **`evidence_status` 상향 근거는 여전히 미측정.** 19무기 전부 `OPERATIONAL`. 원장 실측(`exit_reviews`)은
   본 슬라이스 경계(`data/auto_trade_runtime/**` 금지) 밖이라 확인하지 못했다 — §1.1 수치는 **문서 인용**이며
   본인이 sqlite 로 재확인하지 않았다. 상향은 S09·S14 의 실측이 붙을 때.
2. **`situation_hint` = `spec.family` 는 이제 4패밀리 값만 흐른다.** src 소비자 0이라 런타임 무영향이지만,
   나중에 이 힌트로 04 템플릿을 고르는 배선이 생기면 해상도가 10종 → 4종으로 낮아진 것이 문제가 될 수 있다
   (그때는 `variant` 를 넘기는 것이 맞다). 지금은 무해하나 미래 결합 후보로 기록(S2 latent coupling).
3. **`01_flow_V3/CHECKLIST.md` 미갱신** — 지시가 무접촉 대상으로 지정했다(S04 가 편집 중이었고 그 뒤 커밋됨).
   0-DOC 기록 한 줄은 lead 가 넣어야 한다(제가 못 하는 이유 = 무접촉 지시).
4. **워킹트리 공유 — 타 작업자 in-flight 실패 1건(제 변경 무관, 확인 완료).** 산출 직후 다른 작업자(S05)의
   미커밋 편집이 `replay/{driver,batch,universe}.py`·`learn/{__init__,acceptance,paired_block}.py`·
   `app/bootstrap.py`·`tests/auto_trade/learn/test_paired_block.py` 에 나타났고, 그 상태에서
   `tests/test_crypto_desk.py::test_desk_batch_axis_version_tracks_replay_ssot` 가
   `NameError: name 'DEFAULT_MARKOUT_HORIZON_BARS' is not defined`(`replay/driver.py:559`)로 깨진다.
   **원인 증명**: 그 심볼을 참조하는 줄은 `git diff -- replay/driver.py` 의 `+` 라인이고,
   `git show HEAD:...driver.py | grep -c DEFAULT_MARKOUT_HORIZON_BARS` = **0** — 즉 정의가 아직 안 들어온
   반쯤 쓰인 상태다. 제 43파일에 `replay/**` 는 없다(무접촉 지시 준수). 그 편집이 나타난 뒤 제 범위만 재실행:
   `732 passed in 3.81s`(strategy + weapons + 데스크 패밀리 라벨 테스트). 위 전체 회귀 6652 는 그 편집이
   나타나기 **전**에 끝난 실행이다.
5. **미병합 중복 잔존(의도)** — B 볼륨확장 detector, C1/C2 미러 5종(S09), `_gated_field_value`/`_body_band` 복제.

---

## 검수 반영 (lead, 격리 워크트리 `wt_s08` = `c677e2f5` + S08 diff)

**회귀(검수 전 판본)**: `6762 passed, 1 skipped in 349.52s` · `safety invariant check: PASS`.

### Codex astra (모델-독립 REFUTE) — dissent → 반영 후 재확인
> S2 accepted — 다이얼 평가 순서가 변경됐습니다. 정상 setup·baseline=100·trigger.volume=110·`bm{2,3}_flow_strength_base=0`에서 HEAD는 abstain+margin(0.7333/0.9167), S08은 `DetectorConfigurationError`입니다. baseline=0도 동일 회귀입니다(`P/weapons/BM2_vol_contraction_scalp/detectors.py:534`, `P/weapons/BM3_day5m_transition_day/detectors.py:447`, `P/strategy/evaluator.py:82`).  
> S1 rejected — diff·AST 대조상 기존 식별자·style·다이얼 키·가드 코드명·migration_manifest 변경은 없습니다. 가드 중복만 병합됐습니다(`P/strategy/primitives.py:247`, `P/strategy/primitives.py:252`).  
> S1 rejected — invariant 9는 실제 discovery→조립 경로에서 발화합니다. 도메인 밖 family·근거 없는 승격·variant 중복을 주입해 `WeaponAssemblyError`를 확인했습니다(`P/app/composition.py:400`, `P/app/composition.py:416`).  
> S2 rejected — `P/**`·`scripts/**` 검색상 situation_hint는 전달·저장만 하고 판단 소비자는 없습니다. opinion 식별자에도 포함되지 않습니다(`P/app/scan.py:1301`, `P/strategy/confluence.py:79`, `P/strategy/confluence.py:235`).  
> S3 uncertain(설계 의견) — S11이 ④만 조회하면 A6의 펀딩별 조건부 효과 연구를 놓칠 수 있습니다. ① 재분류는 타당하며 교차패밀리 연구 대상으로 보존하면 됩니다(`P/weapons/A6_breakdown_short_swing/detectors.py:211`, `01_flow_V3/DESIGN_V2_REBUILD.md:270`).  
> 검증 — BM2/BM3 정상·경계·overlay 등 176건 출력 일치, RF4/RF6 양측·비양수 경계 140건 일치(`P/strategy/primitives.py:191`). 지정 pytest에 `--capture=sys` 추가: 730 passed, 임시경로 제한으로 1 setup error(`tests/auto_trade/strategy/test_r_gex_reversal.py:459`).  
> PM-B S08: dissent — 차단 최소 집합: BM2/BM3 강도 다이얼 읽기를 거래량 가드 이후로 복원하고 위 반례 회귀검증
> END_OF_PMB_S08

**반영**: `P/strategy/primitives.py::volume_expansion_flow` 의 `strength_base`/`strength_span` 을 **0-인자 callable** 로 바꿔 거래량 가드 **뒤**에서 읽는다(HEAD 순서 복원). BM2/BM3 호출부는 `lambda: parameter(context, "bm{2,3}_flow_strength_base", ...)` — 다이얼 읽기는 무기 파일에 남아 AST 인구조사 가시성 유지(`test_promoted_parameters` green). 반례 회귀 테스트 = `test_bm2_volume_gate_is_judged_before_the_strength_dials_are_read` · `test_bm3_...`(다이얼 0.0 + 가드 미달 → `volume_expansion_below_min` abstain + margin 110/150, 가드 통과 시엔 `DetectorConfigurationError`). **뮤테이션 확인**: 같은 두 테스트를 검수 전 판본 워크트리에서 돌리면 `2 failed`(예외 발생), 교정 후 `136 passed`(bm2·bm3·promoted_parameters).

### opus code-reviewer (Claude 계열, 읽기 전용) — apply now, S0/S1 없음
| # | Sev | 분류 | 처리 |
|---|---|---|---|
| 1 | S2 | accepted | Codex S2 와 동일 뿌리(다이얼 평가 순서) — 위와 같이 반영. 부수 지적 "조립 `_apply_parameter_overrides` 는 detector bound 미검증(`composition.py:296-306`)" 은 pre-S08 구조라 **S09 입력**으로 이관 |
| 2 | S2 | accepted(latent) | `situation_hint` 해상도 10→4(`app/scan.py:1301`, `strategy/models.py:215`) — 소비자·durable 저장 0(Codex 도 동일 확인). 04 템플릿 배선 시 재검 항목으로 기록 |
| 3 | S3 | accepted(defer) | invariant 9 는 `validate_arsenal` 에 넘어온 manifest(= `runs_detectors` 무기)만 본다 — `DISABLED_MAINTENANCE` 무기 spec 은 미검증으로 레지스트리 진입. invariant 1~8 과 같은 기존 범위(현재 disabled 0) — S09 에서 discovery 전수로 확장 |
| 4 | S3 | accepted(defer) | `StrategySpec.family`/`variant` 타입이 `str`(도메인은 부팅에서만 강제) — Enum 타입 강제는 19 SPEC 일괄이라 S09 로 |
| 5 | S3 | accepted | 보고 §① "family 소비자 2곳" 은 부정확 — `desk_data.py:7825`·`crypto_desk.py:1746` 도 읽는다(둘 다 한글 매핑된 roster row 소비, 결함 아님). 본 절로 정정 |
| 6 | S3 | accepted(기록) | `reason_template.format` 은 리터럴 중괄호에 취약 — 현 2호출부 안전 |
| 7~10 | — | rejected | BM1 세 번째 복제본 아님 · invariant 1 이 non-spec 선차단 · 필드 순서 불변(keyword 전용) · 테스트 거짓위안 아님 |
| 11 | — | uncertain → lead 확정 | 리뷰어 Bash 비활성으로 diff 미열람 → lead 실행: `git diff HEAD -- P/weapons P/strategy/migration_manifest.py` 의 `strategy_id|blueprint_id|detector_id|style=|abstain(` 변경 라인 = 이동된 abstain 2줄(primitive 로 이전)과 주석뿐 → **식별자 동결 확정** |

**교정 후 회귀(메인 트리, S05 동시 편집 경로 제외)**: `843 passed in 29.30s`(strategy·weapons·test_crypto_desk). 커밋 트리 전체 회귀는 아래 §커밋 절.

### Codex astra R2 확인 검수 (커밋 `2b177f52` 격리 워크트리) — sign

> 대표님, `2b177f52`에서 가드 뒤 지연 호출·무기별 다이얼 유지 확인했습니다(`P/strategy/primitives.py:269`, BM2 `detectors.py:536`, BM3 `detectors.py:449`).
> 지정 pytest **136 passed**(AST 포함); 메모리상 조기평가 변이에서 회귀 테스트 2건 모두 실패했습니다(`tests/auto_trade/strategy/test_bm2_vol_contraction.py:455`, `test_bm3_day5m_transition.py:508`).
> R1 원본 그리드 BM2/BM3 **176/176**, RF4/RF6 **140/140** 출력 일치; 추가 경계 16건도 일치했습니다. 검수 범위 내 신규 S1 이상 없습니다(`P/strategy/primitives.py:191`, `:251`).
> PM-B S08 R2: sign
> END_OF_PMB_S08_R2

### 커밋 트리 전체 회귀 (lead, `2b177f52` 격리 워크트리)
`6764 passed, 1 skipped in 513.48s` · `safety invariant check: PASS`
