# S11 v4 — in-flight bounded quant review

대표님, **고정한 모델 사본에서 새 S0/S1 산술 결함을 확인하지 못했습니다.** 정확한 원합계, 순열 불변 경제값, 활성 규모의 우세 방향, 주변 Decimal context 독립성, v3 witness identity가 아래 순수 probe 범위에서 유지되었습니다. 극소량 float underflow는 **표현 한계이며 accepted trading bug가 아닙니다.** 새 floor나 guard를 제안하지 않습니다.

이 판정은 작성 중인 `observe/models.py`에서 보존한 **`f14785ae48821d4c90df4de601f953c286e5da05e1ab875ee40c569cc3cbc3e1`** 사본에 한정됩니다. 최종 source freeze, collector 검수, 전체 회귀 통과 판정이 아닙니다. 최초 읽은 SHA는 `2a74e7177389f4db92af3a6ce78628e81df04943c48326d921cd8abc962deced`였고, 이후 주 소스의 `2ea416c3…` 변경도 관측했습니다. 후속 canonical 수정은 이 사본에 소급 포함되지 않습니다.

## 실제 결과와 해석 정정

최초 [probe JSON](quant_v4_probe_20260911.json)의 `projections[].classifier_side='long'`은 **`long >= short` 표현식만 적용한 가상 결과**입니다. 실제 `classify_liquidation_cascade`를 실행한 결과가 아닙니다. 그 JSON의 초기 `S2_BOUNDED_BELOW_CASCADE_FLOOR` 표기를 trading defect 채택으로 해석하지 않습니다. 원출력은 보존하고 본 보고서와 [별도 classifier 출력](quant_v4_classifier_boundary_20260911.json)으로 disposition을 정정합니다.

| 입력 / 실제 실행 | 출력 | 최종 판정 |
|---|---|---|
| SELL `l=1e-300, ap=1e-300`; BUY `l=2e-300, ap=1e-300` | 원합계 `(1e-600, 2e-600)` 보존, 투영 `(0.0, 0.0)` | double 표현 범위 아래에서 우세 정보가 float에 남지 않음 |
| 위 witness를 실제 classifier 함수 본문에 전달, 유효한 동일 분 candle/ATR 제공 | `active=False`, `cascade_side=None`, `reason=below_notional_floor` | 우세 비교까지 도달하지 않음. 활성 방향 오류 없음 |
| 원합계 `(25000000, 25000000.00000000000000000000000000001)` 및 short reversal candle | `active=True`, `cascade_side=short_liquidation`, `reason=cascade_measured` | cap 근처 float tie 보완이 활성 경로에서도 short 우세 유지 |

모델 사본 `:216–225`는 float 변환과 tie 보완을 수행합니다. `nextafter(0,0)`은 0이므로 모든 양의 Decimal에서 float 우세 보존을 주장할 수는 없습니다. 그러나 현재 소비자는 `observe/cascade.py:141–152`에서 5M floor를 먼저 적용하고 `:163`에서 우세를 비교합니다. 위 극소량 사례를 잘못된 거래 방향으로 기술하면 이 실행 순서를 누락한 결론입니다.

classifier 검증은 실제 source의 `_read_metadata`, `_abstain`, `classify_liquidation_cascade` AST만 실행했습니다. collector 모듈은 import/생성하지 않았고, floor 상수는 source AST의 literal을 읽었습니다. classifier SHA는 `965456b8c5c87e4c4864daa068c31077b8990d2ca0bd4c4b5c49e7ae97275629`입니다.

## 독립 산술 및 witness 검증

| 검증 | 실제 결과 / 범위 |
|---|---|
| 원문 성분 곱 5개, Fraction 정확 oracle | 긴 소수, float 범위 초과 곱 `1e616`, subnormal 성분의 곱까지 정확히 일치. 성분은 유한 양수여도 곱은 float 범위 밖일 수 있으며, Decimal 원값은 보존됨 |
| `_exact_proxy_add` 6순열 | `1e616`, `1e-646`, 긴 소수의 원합계가 Fraction과 정확히 같고 최종 Decimal 문자열도 같음 |
| 독립 2048자리 Decimal oracle, 874개 projection 벡터 | oracle 합계는 Fraction과 대조. 모든 결과 finite/nonnegative, Python float 합계는 50M 이하, side 교환 대칭 유지. **원합계 5M 이상에서 우세 불일치 0건** |
| float 표현 오차 | 시험 벡터에서 성분별 oracle float 대비 최대 1 ULP. 비례 투영의 실수 수식과 저장 float를 엄밀히 같은 값이라고 주장하지 않음 |
| typed snapshot 4개의 24순열 | 원합계와 projected 경제값 동일. raw 문자열, payload 왕복, 각 witness 자체의 identity 보존 |
| 주변 Decimal context 3종 | precision 2/3/80, ROUND_DOWN/UP, 작은 Emax/Emin, Inexact/Rounded traps 하에서 동일 결과. ambient flags/설정 변경 없음. 전역 DefaultContext 재정의까지 시험한 것은 아님 |
| v3 사본과 UTC/KST × 0/123.125, 4경우 | read payload/evidence SHA 및 nested LiquidationCascadeFact 직렬화 bytes 동일 |
| 잘못된 typed witness 7경우 | 원합계 불일치·숫자 타입·NaN·projection 불일치·mutable snapshots·duplicate identity·receipt 불일치 거절. 마지막 사례는 bucket receipt coherence에서 거절되므로 독립적인 모든 PIT 경로 검증으로 확대하지 않음 |

관련 모델 근거: `_exact_proxy_add` `:202–208`, projection `:211–226`, 성분별 검증과 독립 곱 context `:287–303`, typed/rawsum 재계산 `:428–517`, v3 payload에서 v4 필드 제외 `:519–528`, nested observation payload 사용 `:614–618`. 정확한 함수/클래스 원문과 line은 [첫 JSON의 source_excerpts](quant_v4_probe_20260911.json)에 보존했습니다.

두 표현 경계를 명시합니다.

- 순열 불변 계약은 **같은 eligible snapshot 집합의 경제값**에 대한 것입니다. raw evidence 배열 순서까지 다른 witness의 SHA가 같아야 한다고 주장하지 않습니다. 각 순서의 raw 원문과 왕복 identity를 보존했습니다.
- 일부 float 쌍을 Fraction으로 다시 해석하면 정확한 실수 합은 50M을 미세하게 넘지만, 현재 소비자가 사용하는 float 덧셈은 50M 이하였습니다. 예를 들어 `(25000000, 50000000)` 투영은 `(16666666.666666666, 33333333.333333336)`입니다. 이것은 binary-float 근사와 정확한 실수 등식의 구분이며, 현 소비자 cap 위반이나 거래 결함으로 채택하지 않습니다. 정확한 원합계는 별도 Decimal 문자열에 남습니다.

v3 대조 원본은 immutable S12 B의 `observe/models.py`, SHA `ed820ee7ed3ffba2771acc936b62e8debeaf2df7fa80989456271699424d08a3`입니다. 새 모델의 기본값과 legacy payload 제거 분기가 기존 evidence bytes를 보존하는지 직접 비교했습니다. 4개 사례의 개별 SHA는 첫 JSON에 있습니다. 과거 witness 전체에 대한 전수 검증 주장은 아닙니다.

현재 `test_cascade.py`에서 순열 cap, float tie, 정확한 5M floor, raw 숫자 정밀도/초대형 곱 assertion을 읽었습니다. 작성 중인 테스트이며 이 sidecar가 실행한 collector regression으로 집계하지 않습니다. E/e optional 및 JSON 숫자 canonical 동치 문제는 lead/author 소유 범위로 두었습니다.

## 재현과 보존

다음 명령은 실제 exit 0으로 완료했습니다. 출력 JSON이 있으면 재실행을 거절하는 보존 계약이므로, 추가 실행 시 새 허용 prefix 파일명을 사용해야 합니다.

```powershell
python -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/quant_v4_probe_20260911.py
python -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/quant_v4_oracle_20260911.py
python -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/quant_v4_classifier_boundary_20260911.py
```

첫 probe의 초기 실행은 작성 중 추가된 bucket receipt 필수 메타데이터를 fixture가 빠뜨려 정상 거절되었습니다. evidence probe에 메타데이터를 보완한 뒤 위 결과를 얻었습니다. 제품 결함으로 집계하지 않았습니다.

| 보존 증거 | SHA256 |
|---|---|
| [모델 전체 사본](quant_v4_models_snapshot_20260911.py) | `f14785ae48821d4c90df4de601f953c286e5da05e1ab875ee40c569cc3cbc3e1` |
| [기초 산술·v3·typed 출력](quant_v4_probe_20260911.json) | `537b250f290880f379d79c63525315ff6a44859f306805023051257624c73040` |
| [고정밀 oracle·24순열 출력](quant_v4_oracle_20260911.json) | `db316b8a0cf5d6a6d02fb3465d4270c0a35dff2bd9ce02dccedcc6069611185b` |
| [실제 classifier 출력·disposition 정정](quant_v4_classifier_boundary_20260911.json) | `24d4b53527a2ed50200a1e06f344ca74b912309d215e984868e2c6facdc57c9b` |

쓰기 범위는 이 디렉터리의 `quant_v4_*`만입니다. source/tests/plans, 기존 quant 보고서와 S12 frozen arms를 수정하지 않았습니다. 기존 `quant_contract_refute_20260911.md`는 SHA `2593351384bf9475422d007c4db485373bdec449d47460752b4c5aedc7055321` 그대로입니다. `safe-probe` 원칙에 따라 audit hook으로 DB/ZIP 접근·network·subprocess와 허용 prefix 밖 쓰기를 거절하고 bytecode 생성을 끈 순수 모델 검증만 수행했습니다.

**최종 disposition:** 원합계/투영/v3 identity의 bounded 검증은 통과했습니다. 극소량은 원값이 보존되는 float 표현 한계로 기록합니다. 최종 source freeze 또는 collector 검수 완료로 승격하지 않습니다. 본 in-flight quant 증거 작성은 종료합니다.
