# S12 exposure — 읽기 전용 통합 계약 감사

후속: 이 문서는 최초 읽기 전용 제안의 원문이다. 이후 대표님이 제안을 채택해 단일 테스트 구현을 승인했다. 실제 구현·검수·실행 결과는 [results.md](results.md)에 기록했다.

2026-09-11. 조사 역할: 현재 사용 가능한 기본 모델. Sol/Terra 검수로 표시하지 않는다. 적용 스킬: `investigate` 코드베이스 모드. 출력은 이 파일 하나이며 엔진·테스트·계획 문서는 수정하지 않았다. 새 replay, 테스트 실행, 네트워크, 런타임, 운영 DB 조회는 하지 않았다. 아래 테스트 판정은 **현재 assertion을 읽은 정적 도달 범위**이며 이번 감사에서의 실행 통과 주장이 아니다. S11 typed witness는 lead 소유로 제외했다.

## 판정

**S12 기능 경로는 구현·배선되어 있다.** 공통 MODEL 측정 생산, PIT 저장·cohort 조회, 실제 승인 수량으로 비용 선택, 최종 Risk 재검, passive working order, collector 체결 및 부분체결 보호는 각각 코드와 테스트에 존재한다. 이를 미구현으로 판정하거나 새 실행 경로를 만들 이유는 없다.

그러나 아래 검색·정독 범위에서 **서로 다른 시간창의 승인 후보가 공통 측정 생산자와 collector를 통해 7개 성숙 → 같은 저장소를 다음 진입이 읽음 → maker 선택 → collector 부분체결 → 보호**를 하나의 테스트가 연결하는 assertion은 찾지 못했다. 가장 가까운 테스트는 생산자/collector를 거치지 않고 동일 시간창의 7개 spec을 `store.open/advance`로 직접 만든다. 권고는 기존 `tests/auto_trade/app/test_entry_execution.py`에 이 연결을 검증하는 통합 테스트 **1개**를 추가하는 것이다. **제안만이며 구현 승인을 선행한 것으로 해석하지 않는다.**

## 조사 범위와 부재 판정의 한계

- 권위: `PHASE.md` 현재 커서, `01_flow_V3/CHECKLIST.md`, `01_flow_V3/PLAN.md`, `01_flow_V3/07_execute/plan.md:253` 이후 S12 계약, `pipeline/SESSION_EXECUTION_FLOW.md`.
- 전수 이름/별칭 검색: `tests/auto_trade` 및 `tests`의 Python 파일에서 `PassiveTapeCollector`, `passive_measurement_store`, `measurement`, `sample_cohort`, `passive_entry_execution_samples`, `passive_fill_statistics`, `minimum_passive_sample_count`, `PassiveEntrySample`, `PassiveFillStatistics`, `range(7)` 검색. 생산자도 `00_auto_trade/src/auto_trade`에서 동일 계약·호출 이름으로 검색했다.
- 관련 테스트 전문/함수 구간 정독: app의 `test_entry_execution.py`, `test_entry_service.py`, `test_passive_tape.py`, `test_passive_entry_lifecycle.py`, `test_bootstrap_runtime.py`; infra의 `test_passive_measurement_store.py`; execute의 `test_passive_measurement.py`; entry의 `test_execution_policy.py`; learn의 `test_effective_n.py`; replay의 `test_driver.py:3409` 통합 테스트. `test_passive_conflict_resolution.py`와 legacy `test_passive_order_projection.py`도 등록·별칭 검색 대상으로 포함했다. 이 마지막 두 파일의 모든 무관한 assertion을 정독했다는 주장은 하지 않는다.
- 기존 증거: `../s12_ab/tail_retry1_review.md`, `tail_retry1_metrics.json`, `tail_retry1_pair_execution.json` 및 인접 S12 결과/계획. 종료된 replay DB를 이번 감사에서 다시 열지 않았다.
- `tests/auto_trade/entry/test_service.py`는 최초 경로 확인에서 파일을 찾지 못했고, 실제 서비스 테스트 `tests/auto_trade/app/test_entry_service.py`로 교정해 읽었다. 부분 경로 실패를 기능 부재 근거로 사용하지 않았다.

## 현재 생산자 → 소비자

이 절의 소스 경로는 모두 `00_auto_trade/src/auto_trade/` 기준이다.

| 경계 | 실제 코드와 계약 | 판정 |
|---|---|---|
| 운영 조립 | `app/bootstrap.py:961` 측정 저장소 생성, `:1397` entry 주입, `:1663` collector에 같은 저장소와 book source 주입 | implemented/wired. 별도 통계 주입 경로를 추가할 필요 없음 |
| 승인 수량 → 비용 → 최종 Risk | `app/entry_execution.py:1112` prepare에 수량 resolver 전달. `app/entry_service.py:286` preview sizing, `:304` 승인 수량으로 resolver, `:311` 같은 입력으로 전체 Risk 재검, `:317` 수량 불변 검사 | implemented/wired. preview 승인을 최종 승인으로 간주하면 안 됨 |
| 공통 측정 birth | `app/entry_execution.py:1166` maker/taker 분기 전에 PREPARED만 측정. `:2605` `_open_passive_measurement`: 원 승인 client ID/수량, 실제 decision book, `max(now, book.as_of, knowledge_clock)` accepted time, 원 지평·요율·MODEL 정체성 고정 | implemented/wired. taker도 후보가 있으면 생산. AGGRESSIVE_REQUIRED는 비교 후보 없음 |
| context | `app/entry_execution.py:2586`: model/symbol/side/trigger 3항/beyond-band/horizon/요율/latency/cancellation credit/minimum spread를 canonical JSON으로 결속 | strategy 이름은 context 분리키가 아님. 다른 심볼/side/trigger로 만든 7개는 합칠 수 없음 |
| 원자료 수집 | `app/passive_tape.py:149` working orders 먼저, pending measurements 다음. `:350` `_drive_measurement`, `:438` 첫 `start_time=accepted_at`, 이후 `from_id=cursor+1`, `:371` 실제 저장소 advance/CAS | implemented/wired. 각 원장 cursor가 따로 같은 공개 tape를 읽음 |
| 지평/잔량 평가 | `app/passive_tape.py:398` 필요하면 첫 postdeadline depth 보존, `:418` 원 지평 tape 완료 후 불필요한 미래 tape 없음. `infra/passive_measurement_store.py:479` 순수 advance, `:484` sample 계산, `:491` revision append | full MODEL fill도 원 markout 지평까지 관측. revision 수와 독립 root 수는 다름 |
| PIT cohort | `infra/passive_measurement_store.py:516`: context/model 일치, available/written/visible/as_of의 모든 선행 revision cutoff, 원 deadline 성숙, root당 최신 visible revision. missing/pending/failed/thin 멤버도 성숙하면 명시 반환 | 구현됨. 성공한 7개만 필터하면 안 됨 |
| 비용 통계 | `app/entry_execution.py:2554` cohort 조회, missing 있으면 통계 없음; `:2561` `passive_fill_statistics`. `learn/effective_n.py:122` 현행 7건 하한, `:133` 수량 가중 fill/adverse/wait | 7은 기능상의 기존 건수 하한. 독립성·정밀도·7 KST 평가일 보장이 아님 |
| 비용 선택 | `app/entry_execution.py:2482` 실제 sized quantity로 depth walk; `entry/execution_policy.py:226` 공통 candidate, `:231` 비용 비교, `:241` ADAPTIVE strict cheaper / PASSIVE_PREFERRED not-worse, `:260` passive 반환 | 구현됨. 통계가 성숙해도 maker가 더 비싸면 taker가 정상 |
| working order | `app/entry_execution.py:1171` durable claim gate; `:1903` accept 시점 post-only 검사, `:1951` passive order 수락, `:1983` NEW 기록 | 구현됨. maker 선택만으로 체결·보호 성공을 주장하지 않음 |
| tape → delta fill → 보호 | `app/passive_tape.py:527` 기존 queue reducer, `:593` durable passive advance. `app/entry_execution.py:2276` delta maker fee, `:2374` interim protection, `:2862` generation protection | 구현됨. MODEL measurement fill은 이 경제 체결과 별개 |
| tick 호출 | `app/ticks.py:754` entry lane, `:916` passive tape lane | 현재 조립·호출 존재. 이번 감사에서 운영 tick은 실행하지 않음 |

## 기존 테스트가 실제로 잠근 범위

경로는 `tests/auto_trade/` 기준이다. 아래는 테스트 이름의 인상이 아니라 읽은 assertion 기준이다.

| 테스트 위치 | 도달·assertion | 전체 연결과의 차이 |
|---|---|---|
| `app/test_bootstrap_runtime.py:121` `test_build_runtime_assembles_every_port` | `:139`~`:143`: entry와 collector가 같은 측정 store 인스턴스, legacy statistics source는 None | 배선 검증. 7표본/선택/체결을 실행하지 않음 |
| `app/test_entry_execution.py:3471` `test_unmeasured_taker_still_opens_same_approved_maker_measurement` | 실제 `run_once`, taker fill, passive order 없음, MODEL pending root의 승인 수량/book/limit/accepted/deadline 일치, 당시 samples 없음, 재호출 revision 중복 없음 | birth는 production. collector 성숙·다음 후보는 없음 |
| 같은 파일 `:3500`, `:3523` | trigger/side/요율/지평 context 분리와 strategy 공유; birth 저장 오류에도 fill/protection 유지 | 이미 구현된 경계. 새 독립 모듈 제안 근거가 아님 |
| 같은 파일 `:3540` `test_common_completed_measurements_feed_real_resolver_and_incremental_fallback_budget` | 7개 실제 store sample, commit cutoff 직전 제외, 다른 context 제외, `run_once.resting==1`, MODEL/version/sample-count=7 durable basis, 재개 후 frozen fallback budget | **가장 가까움.** `:3548` 하나의 start/deadline, `:3551`~`:3564` 7 spec 직접 open/advance. 승인 birth/collector 미경유. 이후 부분체결/보호 없음 |
| 같은 파일 `:3611` `test_run_once_prices_and_captures_the_final_risk_quantity` | long/short × qty1/2 실제 prepare/risk/effect, market/limit 선택, 비용 bps, 최종 수량과 MODEL spec 일치 | `:3634` 12 sample 생성, `:3646` sample_cohort monkeypatch. 생산·성숙 증거가 아님 |
| 같은 파일 `:3697` `test_real_incomplete_measurement_cohort_reaches_taker_order_reason` | completed7 + unmeasured7 전체 cohort → statistics None → actual market order에 incomplete=7/unmeasured 사유 | 실패 멤버 누락 방지 통합은 이미 있음. source spec/advance 직접 구성 |
| `app/test_entry_service.py:88` | preview 수량으로 resolver를 호출할 때 effect 없음; limit100 통과·수량 일치, limit1000 final Risk deny·effect 없음 | final gate를 실제 검증하지만 비용 resolver 입력은 명시 fixture |
| 같은 파일 `:303` | preview deny/final deny/resolver exception/wrong-type가 승인·예약·order fact를 남기지 않음; durable 최종 DENY만 기록 | final Risk 실패 경계는 이미 구현·검증 항목 존재 |
| `app/test_passive_tape.py:462` | working effects 없이 collector가 taker 후보 MODEL root를 완료, 실제 initial/fallback 값과 요청 start_time 검사 | `:420` helper로 spec 직접 open. 다음 cost consumer 없음 |
| 같은 파일 `:482` | MODEL full fill 이후에도 원 지평 pending, 계속 raw tape 관측, 마지막 markout/고정 deadline/cursor 검사, 완료 후 재poll 없음 | collector/horizon 연결은 이미 존재. 7 roots→다음 승인 없음 |
| 같은 파일 `:528`, `:563`, `:684`, `:740` | backlog/재시작 원 book 유지, inclusive deadline tail, CAS 중복 방지, 실제 주문 취소 뒤에도 원 측정 지평 유지 | 필요한 collector 방어는 재작성 대상 아님 |
| `infra/test_passive_measurement_store.py:119`, `:143`, `:342`, `:500` | 유리한 completed subset 금지, 원 지평 전에 missing 멤버 제외, 각 terminal clock의 cutoff, context/model 일치 | 저장/PIT 개별 검증. 생산 collector→비용 consumer 전체 없음 |
| `learn/test_effective_n.py:90`, `:97`, `:103`, `:115` | 기존 floor7, 6개 미측정, full/partial 수량 가중 통계 | 직접 sample fixture. 성과/통계적 독립성 검증 아님 |
| `app/test_passive_entry_lifecycle.py:92`, `:111`, `:279`, `:347`, `:699` | NEW/예약/READY 유지; maker partial fee·잔여 예약·같은 틱 generation STOP; 다음 partial의 STOP 교체; full fill·예약 consumed·READY 제거; 재시작 중복 없음 | `_accept:65`가 `_build` 기본 통계를 사용. `app/test_entry_execution.py:547`, `:607` 이미 측정됐다는 statistics lambda 주입. tape는 `advance_passive_order` 직접 호출 |
| `replay/test_driver.py:3409` `test_archive_tape_driver_projects_partial_and_full_fills_with_same_tick_protection` | archive codec→REST parser→real collector→entry/economics, tape-before-entry 3ticks, `[0.4,0.4,Q]`, 모든 tick protected==filled, 최종 working false | **collector→부분체결→보호는 이미 통합 구현.** `_accept`로 주문을 선행 수락했고 `:3482` measurement store None. common cohort→maker 선택은 안 검증 |

## 최소 추가 테스트의 정확한 범위 — lead 검토용

제안 위치: **기존 `tests/auto_trade/app/test_entry_execution.py`**, `test_common_completed_measurements_feed_real_resolver_and_incremental_fallback_budget` 인접. 제안 이름(아직 없음): `test_chronological_collector_measurements_select_maker_and_protect_partial_fill`.

재사용: 이 파일 `_build:504`, `_deep_book:396`, `_quote:385`, `_seed_scenario_handoff:449`, `_measurable_intent:3458`의 trigger 사실 계약. `tests/auto_trade/entry/test_models_idempotency.py:27` `_scenario`, `:73` `_evidence`, `:82` `_cell_key`의 형상을 읽고 `build_entry_intent`로 distinct ID를 생성한다. collector 입력의 최소 fake 형상은 `app/test_passive_tape.py:65` `_FakeSource`, `:443` `_DepthSource`다. **고정 NOW가 다른 helper를 그대로 섞으면 잘못된 PIT fixture가 된다.**

1. `tmp_path` 아래 공통 `SqlitePassiveMeasurementStore` **하나**, 이동 가능한 UTC knowledge clock 하나를 사용한다. 7개의 겹치지 않는 120초 측정 창과 8번째 진입 창을 명시한다. 예: `t_i = risk fixture NOW + i*130s`, i=0..7. 이는 wall sleep나 historical replay 없이 호출 시각을 옮기는 기능 fixture다.
2. 각 창의 scenario/input/frame/decision ID를 구분하고 scenario·evidence 시각을 함께 이동해 새 intent를 `build_entry_intent`로 만든다. preference ADAPTIVE, 동일 symbol/side/trigger/fees/horizon/model을 유지한다. evidence facts에는 `_measurable_intent`가 넣는 trigger 3항을 넣고 정상 digest를 생성한다. payload ID만 바꾸거나 같은 시각의 root를 복제하지 않는다.
3. 최소 fixture 구도는 **각 창 별 기존 `_build`의 임시 execution ledger + 공통 measurement ledger**다. 각 창을 fresh portfolio의 독립 기능 사례로 명시해 이전 taker 포지션의 동일심볼 중복진입 가드와 섞지 않는다. 가드를 끄거나 기존 포지션을 SQL로 지우지 않는다. 이 구도는 연속 계좌 운용/공유자본 검증이 아니다. 같은 execution ledger의 연속 거래까지 원하면 정상 청산 lifecycle을 추가해야 하며 이번 최소 계약의 필수 범위로 부풀리지 않는다.
4. `_build(..., seed_intent=False, passive_statistics=None, passive_measurement_store=common_store, portfolio=_portfolio(as_of=t_i), edge=_edge(scenario_id=...))`를 사용하고 `_seed_scenario_handoff`에 **그 창의 실제 candidate/intent**를 넘긴다. `_build(seed_via_scenario=True)`는 내부에서 고정 `_scenario()`를 다시 만들므로 distinct scenario와 그대로 조합하지 않는다. book `received_at`, quote `event_time`, pipeline `_knowledge_clock`, store/collector knowledge clock을 같은 이동 시계로 맞춘다. production Risk, cost callback, sample_cohort는 교체하지 않는다.
5. 각 i=0..6의 `pipeline.run_once(t_i)`가 이전 성숙 표본 i개만 읽고 taker로 진입하며 같은 approved ID/quantity의 pending MODEL root를 생산하는지 확인한다. `store.open/advance` 또는 `_open_passive_measurement`를 테스트가 직접 부르지 않는다. `passive_cost_samples`는 하한 미달 시 통계가 None이므로 **0**으로 기록된다(`entry_execution.py:2518`); 1..6을 출력한다고 잘못 assert하지 않는다. raw cohort root 수와 `statistics is None`을 따로 확인한다.
6. 실제 `PassiveTapeCollector.collect_once`로 해당 root를 성숙시킨다. 원 book의 실제 queue ahead를 읽고 그보다 큰 normal aggregate volume을 입력하여 MODEL fill이 발생하게 하되, fill량은 승인 Q에서 유도한다. 다른 창과 aggregate ID/event/availability를 구분하고 같은 창 내 cursor를 연속시킨다. 첫 `t_i+5s`에는 full MODEL fill이어도 pending 및 원 deadline 유지; `t_i+120s`에는 원 지평까지 coverage가 확인되어 completed여야 한다. 이 collector 단계 전후 경제 fill/position/protection은 그대로여야 한다. MODEL fill을 새 경제 체결로 기록하면 실패다.
7. 7번째 root 완료 직전 cohort는 6개(7번째 full fill이더라도 원 지평 전), 완료·seal 이후 정확히 distinct7개이며 unmeasured tuple은 비어야 한다. accepted/deadline의 엄격한 시간순, root ID 고유성, root당 visible sample 1개, 같은 context, original quantity/book/model을 검사한다. 각 root의 여러 revision을 sample 수로 세지 않는다. 공통 store를 닫았다 다시 열어 동일 cohort를 읽은 후 다음 진입에 전달하면 in-memory 주입 착시도 차단한다.
8. 8번째 진입에서 real `run_once`가 **strictly cheaper한 MODEL 비용**으로 ADAPTIVE passive를 선택해야 한다. 기본 fixture bid99.9/ask100.1 및 요율을 유지하고 유리한 raw tape fixture로 이를 설계하되 예상 bps는 실행 전 계산·확인한다. floor/fee/선택 함수를 maker가 나오도록 바꾸지 않는다. durable order kind=limit, MODEL/version/sample-count7/context basis, final 승인 Q==order Q==new measurement Q, working true, NEW/예약/READY 유지, 아직 경제 fill0을 확인한다.
9. 8번째 창은 같은 collector에 working order와 공통 measurement store를 모두 준다. ordered raw trades로 `queue+0.4`부터 부분체결시킨 뒤 `collector.collect_once(t+5s)` → `pipeline.run_once(t+5s)`를 호출한다. Q가 0.4보다 크다는 전제도 assert한다. 실제 partial maker fill, maker 요율 비용, `partially_consumed` 예약, `protected_quantity==cumulative_filled_quantity`, generation STOP을 검사한다. 이어 잔량 raw tape → collector → entry로 full fill·full protection·예약 consumed·READY 제거를 확인한다. 이때도 8번째 **MODEL root는 원 지평 전이면 pending**이어야 한다. 다음 동일 tick/재구성 재호출은 체결·수수료 중복0이어야 한다.
10. 입력 fake는 now cutoff와 요청 `start_time/from_id`를 존중하는 작은 테스트 전용 source로 만든다. 마지막 창에는 working와 measurement의 **두 독립 cursor가 같은 tape를 요청**하므로 단순 전역 FIFO가 첫 소비자에게만 tape를 주면 안 된다. 기존 `_FakeSource`의 호출 기록 형상을 재사용하되 원 immutable tape를 요청별로 조회하거나 두 요청에 동일 페이지를 명시한다. 원문에서 확인한 collector 순서(order-first)로 호출을 assert한다. production source/queue/store/statistics/final gate를 mock하지 않는다.

위 한 테스트의 6→7 경계와 8번째 원 지평 assertion이 새 연결의 핵심이다. 실패 멤버 필터링, stale/future clocks, context mismatch, final-risk denial, partial protection restart는 표의 기존 테스트를 함께 실행해 회귀 확인한다. 처음부터 그것들을 전부 같은 새 테스트에 재구현하지 않는다.

실행 제안(이번 감사에서는 **미실행**): repo venv로 `python -B -m pytest -o addopts= -q --tb=short -p no:cacheprovider`에 새 node ID를 먼저 지정하고, 이후 `tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_entry_service.py tests/auto_trade/app/test_passive_tape.py tests/auto_trade/app/test_passive_entry_lifecycle.py tests/auto_trade/infra/test_passive_measurement_store.py tests/auto_trade/execute/test_passive_measurement.py tests/auto_trade/learn/test_effective_n.py tests/auto_trade/entry/test_execution_policy.py`를 실행한다. basetemp는 명시한 OS 임시 경로, JUnit은 lead가 승인한 evidence 경로로 둔다. 기존 archive-driver 통합 node는 추가 실행 시 별도 명시하며 이 sidecar는 새 replay를 요청하지 않는다.

## 동결 tail 증거와 기능/성과 구분

`../s12_ab/tail_retry1_pair_execution.json`은 `HARNESS_COMPLETED`, exit0이다. `tail_retry1_metrics.json`은 **INCONCLUSIVE_NO_PASSIVE_SELECTION**이다. retained review에 따르면 A/B 각 3,036외생틱+1동적틱, 경제 진입1/종결 포지션1, 6개 taker 체결, passive projection0/maker0이다. 각 arm의 measurement root는 **1개**, revision29개(pending28+completed1)이며 최초 결정 당시 prior count0이다. 7개 성숙 cohort나 treatment 분기에 도달했다는 증거가 아니다. 서로 같은 root를 두 arm에서 관측한 것을 2개 독립 표본으로 합치지 않는다.

이 proof는 S11/S06 이후 현재 main을 재검증한 결과가 아니라 **S11 이전 329파일/arm 동결 source**에서의 A/B다. book/execution은 MODEL, aggregate tape는 archive event-time assumption, full KST/paired evaluation day는0이다. 관측된 양쪽 순현금 증가 약3.45792053568을 adaptive 개선이나 일반 수익률로 승격하지 않는다.

| 질문 | 현재 증거 | 제안 테스트 후에도 남는 것 |
|---|---|---|
| 기능상 7개의 common measurement가 다음 maker 선택·보호로 이어질 수 있는가 | 각 경계는 implemented/wired; 전체 chronological 연결 assertion은 inspected scope에서 찾지 못함 | 제안 테스트가 실제 통과해야 이 연결의 기능 증거가 됨 |
| 동결 historical window에서 자연히 maker 정책이 노출됐는가 | tail은 prior0/root1, passive0 → 미노출 | 기능 fixture가 통과해도 historical 미노출 판정 유지 |
| 최소 7 KST paired day 및 maker A/B 경제 효과가 입증됐는가 | full/paired days0, INCONCLUSIVE | 자연 입력 coverage·사전 선언 A/B·공유자본·완전 평가일 등 별도 S12 증거 필요 |

최종 disposition: **테스트 연결 보완 후보를 lead에 전달; production 결함 판정 없음; S12 전체 완료 아님.**
