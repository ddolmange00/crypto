# S12 maker/taker 포트폴리오 A/B — read-only 계약 조사

2026-09-11 KST. **조사 결과·baseline 제안이며 구현 범위 확정, 실험 승인, 실행 성공 또는 S12 완료 판정이 아닙니다.** 소스·설정·데이터셋 변경, 네트워크, runtime/collector 기동, 운영 DB 접근은 하지 않았습니다. 이 문서만 작성했습니다. 기존 JSON/코드/테스트 assertion을 읽고, AST·달력 산술·소규모 봉 ZIP 순차 읽기만 실행했습니다.

아래 코드 경로는 특별한 표기가 없으면 `00_auto_trade/src/auto_trade/` 기준입니다. 계획 근거는 `01_flow_V3/07_execute/plan.md:279`와 `:301`, 연구 근거는 같은 layer `research.md:307`, `:353`입니다. `replay/{dataset,loader,transport}.py`는 본인 작성분이므로 독립 검수로 주장하지 않습니다.

## 1. 결론과 현재 입력의 한계

**기존 experiment 하니스와 단일 주문 경로는 재사용할 수 있습니다. 현재는 실행 정책만 다른 두 arm이 준비되어 있지 않고, 캡처 런도 정책 비교 지점에 도달하지 않았습니다.** 비교 대상은 “무조건 maker 대 taker”가 아니라 **공통 측정은 유지하는 taker 대조 정책(A) 대 현행 비용 기반 maker 허용 정책(B)**가 적절합니다.

현재 저장된 증거:

| 증거 | 확인된 사실 | 해석 |
| --- | --- | --- |
| `captured_driver_report.json:25`, `:93`, `:101`, `:104`, `:125` | 09-09 19:47:00~19:49:25 UTC, 5초 공통 grid 30틱, 후보 30, materialized 30, risk evaluations 0, entry fills 0 | 입력·후보 경로의 제한 실행입니다. maker/taker 선택이나 체결 결과의 동등성·우위를 측정하지 않았습니다. |
| 같은 파일 `:62` | depth receipt 19:47:39.151502 / 19:49:49.416926, 2개, venue event_time 0개 | 첫 39초에는 아직 수신된 book이 없고, 두 번째 book은 기존 30틱 창 종료 뒤입니다. 두 개 모두 읽힌 성공 런으로 해석하면 안 됩니다. |
| `captured_replay_probe.json:18`, `:21` | 원 측정 1건의 tape 1,100행, 1poll/24poll 상태 동일, maker 수량 0/0.714, residual taker 모델 표본 | 원 입력 재생 증거입니다. production 경로에서 신규 표본 7개를 생산하거나 포트폴리오 A/B를 수행한 증거가 아닙니다. |
| merged manifest / 봉 ZIP 읽기 | Aug02~Sep09 39개 1m partition, 각 1,440행, 총 56,160행. aggTrades는 Sep09만 | 39일은 지표용 역사입니다. 39일의 tape, 호가, MODEL 비용 표본 또는 평가일이 아닙니다. |
| `passive_measurements_snapshot.json` | export 당시 총 measurement 10개, revision 143개; export 후 읽은 사본 | 서로 다른 context/version/visibility를 섞어 “n≥7 충족”으로 쓸 수 없습니다. 과거 당시 revision 집합의 독립 보존 증거도 제한됩니다. |

`captured_driver.log:1`은 최초 receipt 전 depth 404를 기록합니다. 이것만으로 30틱 전체 risk=0의 유일 원인을 확정하지는 않습니다. R1 공통 read-book accessor의 최종 소스/회귀는 lead·Euler 소유이며, 이 조사에서 해당 수정의 성공을 가정하지 않습니다.

통계 범위는 더 좁습니다. `replay/report.py:1359`의 `reconstruct_daily_equity`는 **시작·종료 KST 자정이 모두 포함된 완전한 하루**만 만듭니다. 30틱 창은 자정 0개, Sep09 UTC 하루 전체도 KST 자정 1개라 둘 다 평가일 0개입니다. `learn/paired_block.py:259`는 alpha=0.0125에서 최소 7개의 paired day를 요구하고, 0일은 `no_paired_days/INCONCLUSIVE`입니다. 표본 7개의 비용 추정 하한과 7일의 수익 비교 하한은 별개입니다.

## 2. 기존 구현·배선 지도

| 지점 | 상태 / 정확한 seam | 생산자 → 소비자 / 제약 |
| --- | --- | --- |
| Observe와 thesis | **구현·배선**: `app/ticks.py:588`, `app/scan.py:1314`, `entry/idempotency.py:115` | scan → scenario materialization → `ScenarioCandidate.thesis_plan` → `EntryIntent.thesis_id`, trigger, execution_preference. 별도 실험용 thesis나 주문 생성기가 필요하지 않습니다. |
| 실행 의미 선언 | **구현·배선**: `entry/idempotency.py:132`, `entry/execution_policy.py:151` | leg의 execution_preference를 intent digest에 결속하고 순수 resolver가 해석합니다. `AGGRESSIVE_REQUIRED`는 `:198`에서 즉시 taker입니다. |
| 실제 수량으로 비용 비교 | **구현·배선**: `app/entry_execution.py:2482` | sized quantity의 동일 depth book walk → `_entry_cost_inputs` → `resolve_entry_execution`. feasibility 최대 capacity를 주문량으로 대신 쓰지 않습니다. |
| 최종 위험 재검 | **구현·배선**: `app/entry_service.py:286`, `:304`, `:311` | 06 sizing preview → resolver(quantity) → 같은 위험 입력으로 full 06 재검 → 수량 불변 확인 → 승인/예약/주문 조립(`:390`). A/B 선택은 반드시 이 재검 **전**에 끝나야 합니다. |
| 공통 MODEL 측정 | **구현·배선**: `app/entry_execution.py:1166`, `:2605`; `app/bootstrap.py:961`, `:1397` | PREPARED 승인 후보를 maker/taker 분기 전 기록합니다. `passive_candidate`가 없으면 측정은 열리지 않습니다. 미측정 taker도 eligible candidate가 있으면 동일 측정 생산에 참여합니다. |
| 측정 소비 | **구현·배선**: `app/entry_execution.py:2532`, `:2586`; `infra/passive_measurement_store.py:516` | exact context + v2 + cutoff로 읽고, 기한이 지난 미측정/실패 후보가 있으면 completed만 골라 쓰지 않습니다. |
| 과거 통계 주입 callable | **존재하지만 현재 bootstrap의 대조축 아님**: `app/entry_execution.py:445`, `:2567` | 생성자 `passive_statistics_source`는 measurement store가 없을 때의 fallback입니다. bootstrap은 store를 항상 주입합니다. 이를 이용해 좋은 숫자 7개를 넣는 방식은 현재 production baseline이 아닙니다. |
| 동일 승인 집행·관리 | **구현·배선**: `app/entry_execution.py:824`, `:2691`, `:2862`; `app/ticks.py:754`, `:799` | 같은 entry pipeline의 taker / passive-then-taker입니다. residual fallback은 기존 client ID·reservation과 fresh authority/무효화/fill-time/budget 재검을 유지합니다. 부분체결 보호·Manage·Learn도 그대로입니다. |
| 공유 clock/account | **구현·배선**: `replay/driver.py:646`, `:900`, `:936` | 한 arm 안의 전체 symbol이 하나의 VirtualClock/runtime/effect store/reservation/kill을 공유합니다. 현재 ETH만 있으므로 단일 자산·다전략 포트폴리오이고, 다심볼 자본 경쟁 실증은 아닙니다. |
| 외생 grid / 동적 deadline | **구현·배선**: `replay/driver.py:834`, `:1121`, `:1154` | tape 입력이 있으면 양 arm 모두 min(entry 5초, passive poll 10초)=5초 grid. tape→entry→보호, 주문/측정 deadline 및 inclusive tail 뒤 좌표를 같은 함수로 처리합니다. |
| A/B 하니스 | **구현·배선**: `replay/experiment.py:185`, `:281`, `:490` | arm별 subprocess → 각 source tree의 run_replay → quant report → KST 일별 평가자산 로그수익 차. 거래 매칭이나 심볼별 독립 성과 합산이 아닙니다. |

핵심 기존 테스트의 assertion도 읽었습니다: `tests/auto_trade/app/test_entry_execution.py:3473`(미측정 taker의 공통 측정), `:3492`(aggressive 선언은 측정 없음), `:3535`(동일 context의 7개 완료 모델 표본 → 실제 resolver/resting). 마지막 테스트의 7개는 명시적으로 만든 fixture입니다. 실자료 표본 수나 독립성 증거로 이전하지 않습니다. 이번 조사는 해당 테스트를 실행하지 않았습니다.

## 3. 제안 baseline: source 차이는 선택 한 지점만

### A / B 정의 — 미구현 제안

공통 기준은 **R1/H1 등 통합 후 동일한 frozen source**입니다. 과거 pre-S12 커밋이나 현재 dirty tree의 일부 파일을 옛 판으로 되돌린 혼합 A를 만들면 nq/receipt/측정/위험 입력까지 달라집니다.

- **A: 공통 측정 유지 taker 대조군.** 현행 `entry/execution_policy.py:260`의 passive 선택 반환 지점에서만 기존 `_taker(:121)` 형상을 반환하도록 한 source 변형을 제안합니다. `comparison`, `passive_candidate`를 보존하고 대조 정책 reason을 남깁니다. 조건·비용 계산·context·통계 조회는 그대로이고, 새 env나 parallel order path는 필요하지 않습니다.
- **B: 현행 비용 기반 정책.** 선언·quote·TTL·post-only 조건을 통과하고 모델 항이 평가 가능할 때에만 `passive_is_cheaper`로 passive를 선택합니다. `PASSIVE_PREFERRED`의 동률 계약도 그대로입니다. B를 “항상 maker”라고 부르지 않습니다.
- 양쪽 모두 **번들 없음**을 기본으로 제안합니다. 전체 로스터·시나리오·관리·공유자본 경로를 유지합니다. 한 전략 번들이 필요하다면 두 arm에 같은 번들을 넣고 별도 “단일 전략 조건부 비교”로 표시합니다.
- `AGGRESSIVE_REQUIRED`로 선언을 바꾸거나 `passive_min_spread`/wait/fee를 비정상 값으로 만들어 A를 구성하지 않습니다. 전자는 측정 후보를 없애고, 후자는 비용/context/TTL 등 여러 축을 동시에 바꿉니다.

이 seam은 `EntryService.prepare`의 최종 06 재검 전에 소비됩니다. 승인·claim·effect 기록 뒤에 route를 바꾸거나, B에 테스트용 intent/fill을 직접 넣는 방식은 제안하지 않습니다. B의 최종 위험 재검이 A와 다른 결론을 내리는 것은 선택된 계획의 정상적인 정책 효과이며, 강제로 같은 주문을 승인시키지 않습니다.

### 고정할 축

| 축 | pair 내부 계약 |
| --- | --- |
| 데이터 | 동일 manifest/content digest, 동일 tape bytes/ID 범위, 동일 book/funding attachments, 동일 원 receipt와 event-time 가정. |
| 시간 | 동일 시작·끝, step, warmup, max_ticks, 공통 외생 grid, funding/KST 경계, 동일 deadline 생성 규칙. |
| 자본 | arm마다 독립된 **동일 초기 상태**의 로컬 저장소. 현재 default seed 10,000. 두 arm이 하나의 계좌를 같이 소비하지 않습니다. arm 내부의 공유자본은 유지합니다. |
| 정책 | 동일 RuntimeConfig·로스터·Thesis·위험 한도·배분·LATTICE Manage·ADD·청산·kill. route 선택만 treatment. |
| 비용 | `app/fees.py:57`의 현재 기본 taker 0.0005, maker 0.0002, latency 1bp; wait 120초와 cancellation credit 0도 공통. 실제 청구 역할에 따른 비용 차이는 결과입니다. |
| 측정 | 동일 v2/context 산식, 초기 빈 측정 저장소, 동일 birth/coverage/visibility 규칙. 각 arm에서 자연히 생산하고 갱신하며 결과가 좋았던 표본만 이전하지 않습니다. |
| 소스 정체 | 두 frozen tree의 전체 파일 diff는 제안된 resolver hunk뿐인지 확인. 측정/하니스/수신 경로는 byte-identical. `runtime_source_content_digest`는 경로·bytes를 포함합니다(`replay/driver.py:257`). |

**같은 clock의 정확한 범위:** 외생 grid는 공통이지만 정책 결과로 생기는 주문·측정 deadline 좌표는 두 arm에서 달라질 수 있습니다. 기존 하니스는 window/planned_total을 비교하며(`experiment.py:704`, `:710`), 전체 동적 좌표 목록이나 hash까지 같다고 검증하지는 않습니다. 따라서 “모든 내부 tick이 동일”로 보고하면 안 됩니다. 엄격한 전체 좌표 일치를 별도로 요구한다면 현재 하니스 밖의 추가 계약이 필요합니다. 이 조사에서 그런 구현을 승인·제안 완료로 처리하지 않습니다.

## 4. RuntimeConfig·bundle·experiment에서 되는 것과 안 되는 것

- `StrategyBundle`의 축은 단일 strategy_id, numeric parameter_overrides, playbook, force_state입니다(`replay/bundle.py:41`, `:116`). `execution_policy`나 `execution_preference` 필드는 없습니다. `force_state=ACTIVE`는 로스터 축이며 maker 선택 스위치가 아닙니다. 임의 bundle 키는 오류이고, numeric overrides는 해당 무기 SPEC 키만 허용합니다(`replay/driver.py:1328`).
- `RuntimeConfig`에는 등록된 passive wait/spread/poll/cancellation 숫자가 있지만 route policy selector는 검사한 스키마에 없습니다(`infra/config.py:67`, `:534`). `expected_strategy_ids`는 조립 필터도 아닙니다(`:537`).
- `run_replay`에는 common config/date/book_model/manage_mode 등 인자가 있으나 `run_experiment`와 `_arm_script`는 datasets/bundle/step/warmup/max만 전달합니다(`experiment.py:185`, `:490`). 커스텀 RuntimeConfig나 start/end를 CLI에 상상해서 넣으면 안 됩니다. 기본 mark interval은 실제 코드상 **1m**입니다(`driver.py:143`).
- experiment는 default SHADOW config를 부모에서 계산하고 양 arm의 실제 config digest와 대조합니다(`:563`, `:689`, `:695`). 다른 config로 A/B를 만드는 것은 현행 계약에서 거절됩니다. 커스텀 공통 config가 필요해지면 공통 전달·계보 결속을 별도 검토해야 합니다.
- 같은 source + 이름만 다른 bundle은 비교로 수용되지 않습니다. behavior digest가 같으면 거절됩니다(`experiment.py:589`, `bundle.py:91`). 제안한 한 hunk source 대조는 기존 source 축을 활용합니다.
- assembly와 scan_errors 검사는 있지만 source 차이가 오직 정책 한 축인지 하니스가 대신 증명하지는 않습니다. 전체 source diff·전후 정체 확인을 함께 제출해야 합니다.

## 5. cold-start와 표본 선택 편향

`learn/effective_n.py:122`, `:160`의 기본 하한은 7개입니다. **7개의 서로 다른 eligible measurement root가 같은 context에서 완료·가시화되어야 한다는 운영상 하한**이며 신뢰도·독립 표본 7개·수익성 증명이 아닙니다.

context는 symbol/side/trigger(event, confirmation, timeframe)/beyond_band/horizon/model/fees/latency/cancellation credit/min spread입니다(`app/entry_execution.py:2586`). 전략 이름은 context에 없지만 실행 의미가 다른 표본을 임의로 합칠 수는 없습니다. `infra/passive_measurement_store.py:516`는 deadline, coverage/evaluation, birth/write/visibility와 revision을 검사합니다. 기한이 지난 incomplete/failed 후보가 있으면 `app/entry_execution.py:2555`가 비용 비교를 unavailable로 둡니다.

권장 조사 결론은 **동일한 빈 상태에서 시작하는 online 정책 비교**입니다. `warmup_ticks`는 과거 봉만 제공하고 실제 tick은 건너뛰므로 측정 표본·계좌 상태를 생성하지 않습니다(`driver.py:686`). 이 때문에 39일 warmup으로 n=7을 채웠다고 할 수 없습니다. 초기 A와 B가 모두 taker인 구간도 전체 정책 경로의 일부입니다.

구조상 비교가 작동했는지 보려면 다음을 순서대로 세야 합니다: eligible/approved adaptive 후보 → measurement birth → context별 deadline 도달·완료·불가 사유 → PIT에서 ≥7 사용 → B의 passive 선택 또는 충분한 비용 증거에 따른 taker 유지 → 실제 경제 체결·보호·잔여 fallback. 후보 30건이나 scan frame 30개를 표본 수로 대체하지 않습니다.

기존 snapshot의 v1 표본을 v2로 이름만 바꾸거나, 한 입력을 7개 ID로 복제하거나, 완료 표본만 뽑아 선행 주입하지 않습니다. 별도 warm-start/import seam은 검사한 run_replay API에 없습니다. 표본 부족이면 **treatment 미노출/효과 미측정**으로 보고하고 하한을 낮추지 않습니다.

## 6. 캡처와 모델북 비교의 가능한 범위

| 입력 종류 | 가능한 범위 | 불가능하거나 미확인인 주장 |
| --- | --- | --- |
| 현재 원 captured manifest | 원 receipt/PIT·gap·parser·측정 재생, 제한된 production 후보 경로. R1 이후 entry 소비 지점이 열리는지 제한 확인 가능 | 캡처 2개를 연속 book으로 간주, 전체 하루 또는 39일의 실제 depth 재현, 실제 체결/queue 우선순위 또는 maker 우위 주장 |
| Sep09 실제 tape + **별도 명시된 모델북 입력** | 같은 modeled spread/depth를 양 arm에 적용한 경로·비용 가정 비교. 신규 ≥7 조건과 B 선택에 실제 도달한 경우에만 정책 노출 검증 | 실제 order book/EXACT 체결로 승격. 현재 tape 하루만으로 기존 일별 Δlog 성과 통계 생성 |
| 모델북 + 봉만, aggTrades 없음 | 기존 taker 모델 재생 | maker tape를 봉에서 발명. tape lane/측정 coverage가 없으므로 S12 maker A/B 증거로 사용 불가 |

현재 captured manifest에 단순히 `book_model=ModeledBook()`을 넣어도 captured symbol에는 fallback하지 않습니다(`replay/transport.py:561`). 모델북 비교를 택한다면 lead가 **원본을 보존한 별도 입력 identity에서 captured_depth 첨부를 명시적으로 제외**하고, 같은 Sep09 agg/funding/봉을 양 arm에 주는 자료를 준비해야 합니다. 이 파생 입력은 아직 만들지 않았습니다. source/manifest에 MODELED 선택을 명시하고 원 captured 성공처럼 쓰지 않습니다.

모델북 기본은 spread 1bp, level step 1bp, 10 levels, level당 50,000 quote입니다(`replay/book_model.py:65`). 이는 과거 BTC 관측에 기초한 고정 가정이며 Sep09 ETH의 실측 book이 아닙니다. 특히 넓은 spread가 taker 비용을 높인다는 이유만으로 **maker 대 taker 차이까지 보수적**이라고 할 수 없습니다. 넓은 spread는 maker의 상대 절감도 키울 수 있습니다. 민감도 비교가 필요하면 각 pair 안의 book 가정은 같게 유지하고 별도 사전 명시된 실험으로 다룹니다.

실제 archive는 nq 미제공이라 q-only queue 가정이고 `ARCHIVE_EVENT_TIME_ASSUMED`입니다. captured levels도 원 HTTP wire가 아닌 projection입니다. 모델/캡처 어느 경우에도 체결 등급은 MODELED입니다. captured funding의 원 receipt는 Sep10이고 역사 replay availability는 event-time 가정입니다. required September missing은 원 manifest window coverage로만 통과해야 합니다(`driver.py:1382`, `loader.py:580`).

## 7. 최소 실행 제안 — 현재 미실행, 준비·판정 후에만 사용

### 기존 하니스로 제한된 pair를 호출하는 형상

아래의 두 frozen source 경로는 **미준비 placeholder**입니다. A에는 §3의 한 hunk만, B에는 같은 기준 원본이 있어야 합니다. source가 같으면 하니스가 거절하는 것이 정상입니다. 현재 코드나 운영 설정에 env toggle을 추가하지 않습니다.

experiment에 date 인자가 없으므로 실제 39개 1m partition을 확인한 offset을 사용합니다. 첫 38일 54,720봉 + Sep09 앞 1,186봉 = **55,906**을 건너뛰면 19:47:00 UTC부터 시작합니다. 36개 5초 좌표의 계획 끝은 19:49:55로 두 번째 receipt를 지난 시각까지 포함합니다. 이는 30틱 입력 창의 확장 확인일 뿐, 체결·표본 7개 도달을 보장하지 않습니다. 날짜·interval·입력이 바뀌면 이 상수를 재사용하지 않습니다.

PowerShell / 저장소 루트. **아래 명령은 실행하지 않았습니다.** 이후 실행 시 생성물은 전부 새로운 OS TEMP 경로입니다.

```powershell
@'
from pathlib import Path
import sys, tempfile

a = Path(r"<A_FROZEN_SRC>").resolve()
b = Path(r"<B_FROZEN_SRC>").resolve()
assert (a / "auto_trade/entry/execution_policy.py").is_file()
assert (b / "auto_trade/entry/execution_policy.py").is_file()
sys.path.insert(0, str(b))
from auto_trade.replay.experiment import main

data = Path("pipeline/results/session_20260911_algorithm_continuation_bundle/datasets/"
            "ETHUSDT_2026-08-02_2026-09-09_captured_evidence").resolve()
out = Path(tempfile.mkdtemp(prefix="s12-ab-local-"))
print("OUTPUT:", out, flush=True)
raise SystemExit(main([
    "--datasets", str(data), "--arm-a-source", str(a), "--arm-b-source", str(b),
    "--runs-root", str(out / "runs"), "--trial-ledger", str(out / "trials.sqlite3"),
    "--out", str(out / "experiment.json"), "--campaign", out.name,
    "--hypothesis", "Common-measurement taker versus measured adaptive execution; plumbing only",
    "--step", "1m", "--warmup-ticks", "55906", "--max-ticks", "36",
    "--timeout-seconds", "180",
]))
'@ | .venv-win/Scripts/python.exe -B -
```

예상 결과는 손익 PASS가 아니라 정상 조립·동일 입력/계보 확인 또는 사유 있는 제한입니다. 일별 통계는 `no_paired_days/INCONCLUSIVE`가 예상됩니다. timeout은 half-run 실패이며 성적이 아닙니다. 기존 하니스는 CLI가 campaign과 두 research trial을 기록합니다(`experiment.py:779`); 외부 발행이나 최종 holdout 개방은 아닙니다.

모델북 경로를 선택했다면 위 `data`는 §6의 **아직 준비하지 않은** 명시적 파생 입력으로 바꿔야 합니다. 전체 Sep09 입력 범위를 조사할 때의 offset은 54,720이며, max_ticks 변경은 별도 trial/window로 남깁니다. 그 범위도 완전한 KST 일별 표본은 0일입니다. 이 문서는 전체 일 실행을 승인하지 않습니다.

### 실행 의미 판정 기준

1. **입력/조립 유효:** frozen code 차이 한 축, 공통 config/manifest/window/planned grid, scan/source/tape/measurement 오류 census, funding guard 유지. stale/future/gap을 정상 측정으로 숨기지 않습니다. 현재 risk=0은 이 단계 이후 진행 증거가 없습니다.
2. **선택 검증 유효:** 같은 기준에서 출발한 eligible adaptive 후보와 v2 common 측정이 실제로 생성되어야 합니다. B의 각 선택에 context·사용 표본·비용 항·unavailable 사유를 `execution_order_facts.execution_cost_basis` 및 측정 원장으로 추적합니다(`app/entry_execution.py:2523`, `infra/effect_store.py:11143`). 신규 birth 실패는 로그도 확인하며 성공 표본만 집계하지 않습니다.
3. **treatment 노출:** B가 적어도 한 번 실제 passive를 승인/수락해야 maker 경로 차이를 실행했다고 할 수 있습니다. B가 끝까지 taker이면, n 미달·coverage 실패·geometry/TTL·충분한 비용 비교 후 taker 선택을 구분합니다. “양쪽 0체결/동일손익”을 정책 동등성으로 결론내리지 않습니다.
4. **경제 검증 유효:** maker 부분체결/잔여 taker, role별 fee, funding, 같은 tick 보호, 최종 위험 재검과 공유 reservation/kill의 결과를 포함합니다. 가능한 대응 거래만 추려 비교하지 않고 전체 arm 자산 경로를 봅니다. 후보/포지션 집합의 사후 분기는 정책 효과에 포함됩니다.
5. **성과 비교 유효:** 원장 fills/settlements/mark로 만든 완전한 KST 일별 평가자산과 모든 무거래·실패·결측일을 보존합니다. 최소 paired-day 요건과 자료 범위를 충족해야 기존 Δlog 통계가 의미를 갖습니다. 현재 자료로는 이 단계에 도달할 수 없습니다. MODEL 체결 결과를 실체결 성과로 승격하지 않습니다.

## 8. 이번 조사에서 실제 확인한 것

- AST로 `run_experiment`/`run_replay` 인자를 대조했습니다. 전자는 config/date/book_model 인자가 없고 후자는 있습니다.
- 1m ZIP 39개를 행 단위로 순차 읽어 각 1,440행·총 56,160행과 offset 산술을 확인했습니다. 전체 agg archive 재적재·replay 실행은 하지 않았습니다.
- KST 자정 산술: captured30=0개, Sep09 UTC 하루=1개, 두 창 모두 완전한 KST 일=0개입니다.
- 기존 증거 JSON 읽기 시 SHA256: `captured_driver_report.json` = `c25a4c9a34feb2209ac1c670139c7d02b12c6f0392fa7a91f473d700233dd4a9`; `captured_replay_probe.json` = `5a17aea229a6cf511f9314c4e9b908255b6d6133fb4d2214cf8c1ce238e208bc`.
- source seam과 테스트 assertion을 정적으로 확인했습니다. 두 arm 생성·신규 테스트·대량 실행·새로운 실험 산출은 수행하지 않았습니다. lead가 이 조사 결과를 07 plan에 흡수해 다음 범위를 결정할 수 있습니다.

## 9. 추가 독립 읽기 — exchangeInfo snapshot 시차 방향 수정

**정적 대조 및 실제 JSON 산술에서 수정 의도와 일치, 새 finding 없음.** `replay/driver.py:1722`는 snapshot−실제 window_end 차이를 계산하고, `:1725`는 절댓값의 정수 일수, `:1726`은 음수일 때 `before`, 그 외 `after`를 선택합니다. `:1771`에서 그 방향을 note에 사용하므로 과거 snapshot을 `0 days after`로 잘못 표시하던 clamp가 제거됐습니다. 하루 미만은 정수 일수 0과 방향으로 표시하며 정확한 시간 간격을 주장하지 않습니다.

실제 보존 JSON만 읽은 산술 결과:

```json
{"snapshot_at":"2026-09-06T08:21:33.096000+00:00","window_end":"2026-09-09T19:49:25+00:00","signed_seconds":-300471.904,"days":3,"direction":"before"}
```

따라서 해당 입력의 새 note는 **3 day(s) before the window end**가 맞습니다. 기존 `captured_driver_report.json`은 수정 전 `0 day(s) after`를 담은 역사 산출이며, 그 파일을 고쳐 새 실행 결과처럼 만들지 않았습니다. A/B 실행 시 두 arm에 이 metadata 수정도 동일하게 포함해야 합니다.

`tests/auto_trade/replay/test_driver.py:1155`의 기존 양수 after assertion과 `:1184`의 신규 음수 before / after 부재 assertion을 읽었습니다. lead가 보고한 테스트 통과와 별개로, 이 추가 검토에서는 테스트나 replay를 재실행하지 않았습니다.

## 10. 후속 승인 범위의 실제 실행 — 2026-09-11 KST

위 절의 “미실행/미준비”는 조사 당시 상태입니다. 이후 대표님 승인으로 **bundle/s12_ab 안에서만** 현행 소스 복사·한 축 A 변경·순수 검증·캡처 36틱 쌍을 수행했고, lead의 추가 지시로 **동일 창 MODEL36 쌍**까지 실행했습니다. 자세한 결과와 실행 명령은 [s12_ab/results.md](s12_ab/results.md), 기계 검증 증거는 [s12_ab/arm_metrics.json](s12_ab/arm_metrics.json)에 저장했습니다. main engine/tests/config/env/운영 파일은 수정하지 않았습니다.

329개 package Python 파일을 현행 `source_before.json`과 대조해 두 팔에 복사했습니다. 차이는 `entry/execution_policy.py` 최종 passive return 한 곳이며 나머지 바이트는 동일합니다. `_taker("ab_common_measurement_taker", comparison=comparison, passive_candidate=candidate)`만 A에 적용했습니다. LONG/SHORT 포함 순수 벡터 12개씩 통과했고, 최소 표본 7·측정 후보·비교값·최종 risk/cap 경로는 보존했습니다. 실제 관측을 주입하거나 복제하지 않았습니다. Euler에 소스 freeze와 diff/hash/vector 경로를 검수용으로 공지했습니다.

기존 experiment 하니스/default config/19개 full roster/팔당 공유 자본 10,000으로 두 입력 모두 `warmup=55906,max_ticks=36,step=1m,timeout=180s/arm`을 사용했습니다. 캡처 쌍 36.328초, MODEL 쌍 41.735초에 정상 종료했고 main source/test 659개 해시는 각 실행 전후 동일합니다. 캡처 원본 보고서는 보존했으며 MODEL 입력·runs·trial ledger는 별도입니다. MODEL manifest에서 캡처 depth 첨부만 제외하고 원문은 provenance에 보존했습니다.

**판정은 양쪽 모두 `INCONCLUSIVE / no_paired_days`, 실제 정책 노출 0입니다.** 입력·시계·config·자본·등급 보존을 실행으로 확인했지만, 위험평가와 체결에 도달하지 않았습니다. 네 실행 모두 후보 36회는 고유 RF3 시나리오 한 개로 귀결됐고, 그 short 진입 밴드 `[2470.42,2481.52]`보다 세 mark `2469.93 / 2470.38335605 / 2470.30985271`가 모두 낮았습니다. `entry/trigger.py:116` → `entry/watcher.py:332` → `app/watch.py:362`에서 **waiting_for_approach 36회**, leg waiting/revision0, intent/outbox/risk/주문/측정 모두 0으로 확인했습니다. MODEL에서는 depth 404가 사라져도 동일하므로 404를 risk0의 주원인으로 돌릴 근거가 없습니다.

캡처 팔마다 receipt 이전 depth failure 로그 8회, 모든 팔에서 indexPrice 결측 drop 36회입니다. tape conflict 로그는 없지만 주문·pending measurement도 없으므로 tape coverage나 nq queue 실행 검증으로 해석하지 않습니다. 두 receipt 포함·event T 없음·CAPTURED_BOOK_LEVELS/ABSENT 및 execution MODELED, archive/funding event-time 가정도 결과에 명시됐습니다. 새 metadata는 snapshot **3 days before**를 정확히 출력합니다. 더 긴 창이나 성과 창 탐색은 실행하지 않았습니다.
