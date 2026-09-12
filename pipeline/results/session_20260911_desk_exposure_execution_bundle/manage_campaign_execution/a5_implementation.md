# A5 lot/canonical partial quantity + assigned R1 recovery wiring

W(Codex) exclusive implementation. 2026-09-13 KST. **A5 및 추가 배정 R1 app 배선 구현·bounded 회귀를 마쳤으며 6개 파일 소유권을 lead에 반환합니다.**

범위는 `00_auto_trade/src/auto_trade/app/manage_execution.py`, `manage/models.py`, `manage/lifecycle.py`, `manage/intent.py`, `tests/auto_trade/manage/test_campaign_controller.py`, `tests/auto_trade/app/test_manage_campaign_execution.py` 여섯 파일입니다. 기존 lead source/normal demand/cancel 테스트를 보존했습니다. U1 origin 재개 구현, ledger/effect/exposure store/bootstrap 및 SSOT는 수정하지 않습니다. 사용자 추가 배정 R1에 따라 같은 app 파일의 source recovery callback과 회귀만 추가했습니다.

변경 전 포착: **2026-09-13 01:51:37.757384 KST**, [baseline ZIP](a5_before.zip) / [시각·해시](a5_before.json). 첫 source 수정 파일 mtime은 **01:54:50 KST**, R1 callback 추가 mtime은 **02:00:08 KST**입니다. K REFUTE의 01:44:57 이전 source와 동일한 코드라고 주장하지 않습니다. 최종 app 검증 시작 전 [source/test ZIP](a5_verified_source.zip)과 [해시](a5_verified_source.json), [이 역할의 6개 파일 변경 patch](a5_owned_changes.patch)를 보존했습니다.

선행 [read-only 설계](floor_resume_design.md)의 probe 원문과 source ZIP은 보존합니다. U1 의도의 uncertain은 사용자 채택으로 종결됐으며 이 역할의 구현 범위는 아닙니다. 자체 구현 코드이며 **독립 검수로 self-clear하지 않습니다.**

구현 계약:

- 기존 bootstrap bracket source를 allocation 시점에 읽고 portfolio bracket version/symbol/usable을 검사합니다. source clock은 원 객체를 보존합니다. optional ordinary partial만 기존 `VenueBracket.quantize_quantity`로 정렬합니다. minQty/minNotional/고정 fee floor를 이식하지 않습니다.
- original D/source는 그대로이고 실제 잔량만 D 이상, D+1 step 미만일 수 있습니다. canonical quantity가 campaign plan→ManagementApproval→실제 주문/projection으로 유지됩니다. geometry fraction은 경제 수량의 재계산 권한이 아닙니다.
- 원 bracket digest/version을 partial decision에 결속합니다. dispatch에서 원 유효기간 및 현재 symbol/version/필터를 확인합니다. wrapper의 새 조회 시각으로 원 expiry를 갱신하지 않습니다.
- missing/future/expired/다른 identity는 ordinary partial을 만들지 않습니다. P0/P1·보호와 정상 D=0 full close는 bracket/floor가 차단하지 않습니다.
- R1: optional `campaign_source_recovery`를 저장하고 paired ordinary joint의 source/portfolio read 전에 호출합니다. 성공 뒤 actual knowledge clock을 새로 읽습니다. 누락/실패는 ordinary 경로에서 거부하며 이미 실행된 urgent/protection outcome은 유지합니다. unpaired 기존 direct 조립은 그대로입니다.

lead에 전달하고 배선된 ledger API: `capture(..., rebalance_bracket: VenueBracket | None = None)` → input JSON + `TradeCampaignView.rebalance_bracket`, typed datetime codec 보존. optional `CampaignActionPlan.rebalance_bracket_digest`/`rebalance_bracket_version`은 문자열입니다. ledger 구현과 bootstrap의 `recover_managed_sources()` 주입은 lead 소유이며 이번 real integration에서 함께 사용했습니다. bootstrap 변경이나 별도 callback 대역으로 우회하지 않았고, 테스트 `_pipeline`은 실제 runtime callback을 복사합니다.

실제 변경 위치(반환 시점 repo 기준):

| 파일:행 | 변경 |
|---|---|
| `00_auto_trade/src/auto_trade/app/manage_execution.py:1079`, `:1709` | optional recovery 주입/저장, ordinary source 조회 전 호출, 이후 knowledge clock 조회. |
| 같은 파일 `:1746`, `:1879`, `:1888` | 기존 bracket source 수집, usable/version 검사, original bracket과 current 필터의 dispatch 재검증. |
| `00_auto_trade/src/auto_trade/manage/models.py:311`, `:443`, `:513` | paired digest/version, optional typed bracket view, timestamp 포함 original bracket digest. |
| `00_auto_trade/src/auto_trade/manage/lifecycle.py:511`, `:533` | D=0 terminal close floor 면제와 optional partial의 기존 step quantizer 적용. 원 D/source와 ADD의 기존 06 계약 유지. |
| `00_auto_trade/src/auto_trade/manage/intent.py:648` | campaign partial의 exact requested quantity를 approval에 사용. parent/version 및 geometry 일치 검사. |
| `tests/auto_trade/manage/test_campaign_controller.py:668` | long/short below/exact/off-grid·실제 fraction 오차(.005/.078×.078≠.005)·missing/future/expired·P0/P1/보호/full·원 D·digest 변경 회귀. |
| `tests/auto_trade/app/test_manage_campaign_execution.py:925`, `:980`, `:1002`, `:1029` | real target/journal/order/projection/fill 수량 동일, 재시작 경제 불변, 실제 source metadata 보존, current version/step 및 original expiry drift 거부, 큰 floor/missing bracket에서 full-close. |
| 같은 파일 `:1063`, `:1107`, `:1127`, `:1155`, `:1179` | target commit→seal 실패 후 HOLD 복구, 누락/실패 전 source 조회 금지, advancing recovery clock, 실제 보호·urgent full-close 선행 결과 보존. |

기존 source quantity 테스트는 원 D equality·origin·stop·재호출 경제 불변을 유지했습니다. 새 격자 계약으로 physical 잔량이 원 D와 꼭 같지 않으므로 `before − quantize(before−D)`와 `[D,D+step)`을 함께 검사합니다. 기존 literal D나 승인량을 15 같은 상수로 치환하지 않았습니다. Lead의 normal source/cancel/terminal 테스트도 전체 app 실행에 포함됐습니다.

실행 증거(서로 다른 실행이며 합친 단일 full-suite 결과로 주장하지 않음):

- [A5 pure first](a5_pure_first.txt): **179 passed / 0.67s**.
- [A5 controller + intent](a5_pure_intent.txt): **231 passed / 0.62s**. `python -m pytest -o addopts= -q --tb=short -p no:cacheprovider tests/auto_trade/manage/test_campaign_controller.py tests/auto_trade/manage/test_intent.py`
- [R1 recovery boundary](a5_recovery_boundary.txt): **3 passed / 3.75s**. missing/실패 시 ordinary reader 미호출 및 실제 urgent full-close 선행.
- [첫 app 통합](a5_runtime_first.txt): **47 passed / 1 failed, 81.19s**. R1 `_seal` fault가 새 target뿐 아니라 시작 복구의 이미 sealed entry row까지 먼저 가로챘습니다. 원 출력은 보존했습니다. fault를 실제 unsealed row에만 한정했고 false visibility/원 D/원 시각/경제 oracle은 완화하지 않았습니다.
- [수정된 R1 seal 반례](a5_recovery_seal_after.txt): **1 passed / 3.54s**. 실제 target 미봉인→pipeline 재구성→HOLD 축소/보호 성공, source 원본과 written_at 불변.
- [최종 app 전체 파일](a5_runtime_final.txt): **48 passed / 69.67s**. 아래 명령을 단일 pytest 프로세스로 실행했습니다.

```powershell
python -m pytest -o addopts= -q --tb=short -p no:cacheprovider --basetemp=.tmp/dx-cash-audit/a5-runtime-final tests/auto_trade/app/test_manage_campaign_execution.py
```

**검증 시점과 한계.** 첫 app 통합 실행에서는 [관찰한 source 9개](a5_runtime_before.json)가 동일했습니다. 최종 실행 후 **02:11:13.547606 KST**의 [12개 파일 대조](a5_after_verification.json)에서는 소유 6개 파일을 포함한 11개가 동일하고, `infra/trade_campaign_ledger.py`만 달랐습니다. [차이 원문](a5_concurrent_ledger.patch)은 lead/B의 `CampaignDispatchRef` import와 R2/U1 validator 함수 추가입니다. A5 capture/codec 부분 변경은 이 diff에 없습니다. 따라서 **48개 실제 통과는 유효한 실행 receipt지만 전체 source가 frozen인 실행 또는 후속 R2/U1 provenance 배선 통과로 주장하지 않습니다.** 추가 R2/U1 통합과 이 역할이 작성한 코드의 독립 REFUTE는 lead/B/K가 소유합니다. 작성자가 독립 검수 완료로 self-clear하지 않습니다.

새 일반 cost/turnover 금액 정책, 수익률 개선, 운영 프로세스 반영은 이 변경의 결과가 아닙니다. A5는 요청한 lot/canonical quantity 계약을 구현했고 U1 원 origin 재개는 lead에 남아 있습니다.

운영 DB 접근·프로세스 정지·runtime/replay/network/LLM 실행 없음. RAM 제약 때문에 bounded pytest를 순차 실행합니다. 테스트 SQLite는 새 임시 fixture만 사용합니다.

## DX08 actual campaign economics — W pure consumer handoff

2026-09-13 **02:21:01–02:38:07 KST** source capture/verification. A5/R1 인수 후 새 배정 범위입니다. **`learn/attribution.py`와 새 `tests/auto_trade/learn/test_trade_campaign_attribution.py` 두 파일만 구현했습니다.** 기존 attribution 테스트, app/manage, ledger/effect, bootstrap, calibration/exit-review, 운영 스크립트와 계획 SSOT는 수정하지 않았습니다. 이 절은 실행 증거이며 새 계획이 아닙니다.

결과: 실제 campaign 현금 / 고유 ENTRY·ADD fill 초기위험을 계산하는 pure API와 회귀 **43개**를 추가했습니다. 기존 attribution/isolation **30개**와 함께 **73 passed / 3.70s**입니다. **현재 projection과 호환되지만, 미제공 coverage는 미확인이고 런타임·일일복기 연결은 아직 하지 않았습니다.** 이 역할의 코드를 독립 검수로 self-clear하지 않습니다. lead의 배선·독립 REFUTE 범위가 남습니다.

### 확인한 실제 producer → consumer

| 실제 파일:행 | 계약/관찰 |
|---|---|
| `01_flow_V3/09_learn/plan.md:305` | DX08 소유 절. campaign deployed risk와 closed-slice allocated risk 분리, rung을 독립 승률 표본으로 세지 않음. |
| `00_auto_trade/src/auto_trade/learn/attribution.py:468`, `:825` | 기존 `aggregate_realized_economics` / `attribute_position`. 포지션 net-R·calibration 산식은 그대로 보존. |
| `00_auto_trade/src/auto_trade/infra/effect_store.py:8888` → `infra/trade_campaign_ledger.py:901` | 실제 public `read_trade_campaigns(as_of=...)`가 `campaign_projection`을 호출. 조사 범위에 ledger `read_trade_campaigns`/`read_campaign_views`라는 별도 producer는 없음. |
| `infra/trade_campaign_ledger.py:803`, `:944`, `:961` | 실제 fill→layer share와 ENTRY/ADD funded risk / exit allocated risk, 물리 parent의 평균 원가·남은 위험 배분. 선택 layer의 `funded=allocated+remaining`은 일반 불변식이 아니며 **parent 합계**가 대사 단위. |
| `infra/trade_campaign_ledger.py:955`, `:957`, `:992` | layer `net_pnl`은 NULL exit를 건너뛰어 합산함. 반면 `cumulative_net_cash`는 봉인된 실제 cash event의 현재 PIT 잔액. 전자를 캠페인 현금이나 완전성 증명으로 사용하지 않음. |
| `infra/effect_store.py:8897` | `read_shadow_fills(as_of=...)`가 같은 cutoff에서 봉인된 economics revision을 선택. 반환 `available_at`은 원 physical fill receipt이며 revision receipt 자체는 반환하지 않음. |
| `scripts/ops/desk_data.py:720`, `:736` | 기존 Desk read model은 같은 `campaign_projection` 직접 사용. 신규 reducer를 호출하도록 변경하지 않음. |
| `learn/exit_review.py:1380`, `:1466`, `:1504`; `learn/calibration.py:963`, `:1033` | 현재 position fill reader/aggregation 소비자. 유지했으며 신규 campaign 결과를 predictor/calibration에 보내지 않음. |

검색 범위는 `00_auto_trade/`, `scripts/`, `dashboard/`, `tests/auto_trade/learn/`입니다. 이 범위의 신규 reducer 호출은 새 테스트에서 확인됐고 생산 경로 호출은 아직 확인되지 않았습니다. 함수를 만들었다는 이유로 runtime/daily-review 배선 완료를 주장하지 않습니다.

### 제공 API와 경제 계약

```python
aggregate_trade_campaign_economics(
    position_attributions: Sequence[PositionAttribution],
    layer_allocations: Sequence[Mapping],
    *,
    campaign: Mapping,
    fills: Sequence[ShadowFillRecord],
    as_of: datetime,
) -> TradeCampaignAttribution
```

`campaign`은 실제 projection 한 행, `layer_allocations`는 그 행의 **전체** `layers`, `fills`는 그 행에 기록된 정확한 physical parent ID들로만 고른 같은 `as_of`의 physical fills입니다. 빈 prepared parent도 position attribution의 빈 fill 묶음으로 포함합니다. symbol/scenario 문자열 유사성으로 묶지 않습니다. 연결 구현 예시는 새 테스트 `_read_actual` (`:293`)이며 SQLite 접근은 호출자만 수행합니다. 같은 campaign의 여러 cutoff 결과를 독립 표본처럼 누적하지 말고 campaign identity로 최신 snapshot을 대체해야 합니다.

- `TradeCampaignLayerAttribution` (`attribution.py:918`) / `TradeCampaignAttribution` (`:934`) / reducer (`:977`)를 export합니다. 실제 cash, gross P&L, paid fees, signed funding, slippage, deployed/allocated/remaining risk, 남은 quantity/cost, ID/count/state/coverage를 구분합니다.
- `net_cash = campaign.cumulative_net_cash`; `campaign_net_r = net_cash / sum(unique ENTRY+ADD fill.initial_risk_cash)`. 계획 budget, 남은 risk 또는 닫힌 risk를 분모에 다시 더하지 않습니다. 같은 주문의 여러 physical 부분 fill은 각각 자기 위험을 한 번씩 기여합니다.
- `closed_slice_net_pnl = sum(actual exit.net_pnl)`은 모든 해당 exit의 funding_complete가 True이고 net이 알려진 경우에만 제공합니다. `closed_slice_net_r`의 분모는 exit allocated risk입니다. open/partial의 cash를 exit net 합으로 대체하지 않습니다. 미실현 MTM은 이 결과에 포함하지 않습니다.
- actual paid fee는 고유 fill의 own fee만 한 번 합칩니다. allocated entry fee를 다시 비용으로 빼지 않습니다. 실제 signed funding 금액을 받으면 gross−paid fee+funding과 cash를 대사합니다. fee rebate와 long/short signed execution slippage를 보존하며 slippage를 cash에서 다시 빼지 않습니다. benchmark가 없는 slippage는 None입니다.
- exact duplicate fill delivery는 idempotent입니다. conflicting duplicate, 다른 parent/campaign, 여러 origin에 중복된 entry fill, layer 일부만 선택한 입력, 다른 position attribution vintage, 미래 cutoff/receipt는 ValueError로 거부합니다. 원 source를 수정하지 않습니다.
- 배분 share가 있으면 physical event별 share 합=1, 각 layer의 signed qty·funded/allocated risk·gross/fee를 검증합니다. 선택 layer 출구도 실제 parent 평균 원가로 계산된 fill의 손익을 사용합니다.
- cash/초기위험/receipt/funding/order/layer completeness가 모자라면 None 또는 이유를 남깁니다. 알려진 실제 cash는 보존하되 settled win을 만들어내지 않습니다. 남은 위험이 양수면 기존 position quantity tolerance 안의 작은 residual도 campaign closed 표본이 되지 않습니다. 기존 position tolerance 자체는 바꾸지 않았습니다.
- `state`는 unfunded/failed_birth/open/partial/closed입니다. explicit order coverage가 있어야 실패 birth와 진행 중인 미체결을 구분합니다. 현재 producer의 취소된 미체결 사례는 **unfunded + order_coverage_unknown**으로 보존됩니다. 현재 API로 cancelled subtype을 증명하지 않습니다. `sample_count`는 완전히 닫히고 coverage가 확인된 캠페인에만 1이며 layer/position/partial fill에 별도 win을 부여하지 않습니다.

### lead/Bacon에 전달한 read-only metadata 계약 — 아직 source 미제공

아래는 현재 reducer가 **optional extension**으로 읽는 정확한 키입니다. 실제 ledger에는 아직 없으며, synthetic fixture가 명시 제공한 형상을 생산 source가 이미 제공한다고 주장하지 않습니다. ledger/effect 소유자에게 전달했고 이 역할은 해당 파일을 수정하지 않았습니다.

| 위치/필드 | 요청 의미 / 미제공 동작 |
|---|---|
| `layers[*].fill_allocations: [{event_id, share, signed_quantity}]` | 이미 저장된 layer attribution 행을 같은 PIT로 노출. share를 qty나 price로 역추정하지 않음. 미제공이면 `layer_allocation_complete=False`, layer closed net=None. |
| `campaign.signed_funding_cash: float | None` | eligible 실제 campaign cash events의 signed funding 합. exit allocated funding을 open의 전체 funding으로 간주하지 않음. 미제공이면 None + `actual_funding_cash_unknown`. |
| `campaign.funding_complete: bool | None` | 해당 cutoff의 모든 관련 physical parent funding coverage에 대한 증명. exit가 없다는 빈 all()이나 funding 현금=0만으로 True를 만들면 안 됨. 미제공이면 None + `campaign_funding_coverage_unknown`. |
| `campaign.order_coverage_complete: bool`, `pending_order_ids: sequence[str]` | 같은 cutoff에 relevant orders/reservations/terminal transitions를 완전히 읽었다는 증명과 실제 미완료 목록. 미제공이면 `order_coverage_unknown`; pending이 있으면 `orders_pending`. |

**시점 한계:** pure reducer는 source row/원 fill receipt가 cutoff 이후이면 거부하지만, naked `ShadowFillRecord`의 economics revision 시각 자체를 독립 증명할 수는 없습니다. 따라서 caller가 반드시 두 실제 reader에 동일한 as_of를 넘겨야 합니다. 임의/혼합 revision 입력까지 self-contained attestation을 요구한다면 source 소유자가 revision ID·digest·available/written/visible receipt를 read-only로 노출하는 계약이 추가로 필요합니다. 이 구현은 원 fill eventtime을 revision의 실제 receipt로 위장하지 않습니다. late funding의 과거 보존은 실제 reader 통합으로 검증했습니다.

### 실행된 검증과 보존 증거

```powershell
python -m pytest -o addopts= -q --tb=short -p no:cacheprovider --basetemp=.tmp/dx-cash-audit/dx08-final tests/auto_trade/learn/test_trade_campaign_attribution.py tests/auto_trade/learn/test_attribution.py tests/auto_trade/learn/test_attribution_isolation.py
```

[최종 receipt](dx08_final.txt): **73 passed in 3.70s**. 새 파일 43 cases + 기존 attribution/isolation 30 cases. 기존 calibration byte-parity 및 decision/predictor import 차단 테스트를 포함합니다. 전체 learn/app suite나 운영 데이터 검증 결과로 확대하지 않습니다.

| 회귀의 실제 oracle | 새 테스트 위치 |
|---|---|
| alias-a/alias-b의 실제 현금 12−6=6, 고유 entry risk 10+30=40 → .15; 별도 rung R 평균/합이 아님; 입력 불변·중복 fill | `:70` |
| open/partial cash 35.6 vs exit-slice net 39.2, deployed 20 vs allocated 8; paid fee 중복 없음 | `:88` |
| 같은 physical exit가 두 layer에 배분됨: exit count=1, fee/risk 한 번; sibling 재배분은 parent 총합이 맞아도 거부 | `:123`, `:136` |
| 한 주문의 두 physical entry fill, long/short rebate/slippage, 작은 양수 residual risk, NULL risk/source receipt | `:144`, `:156`, `:172`, `:182`, `:192` |
| crossparent/campaign/중복/stale/부분선택/future/unknown/실패 birth | `:205`, `:223`, `:249`, `:264` |
| **실제 임시 SQLite** entry funding −3, duplicate no-op, read_only 재개 후 동일 cash와 risk | `:306` |
| **실제 임시 SQLite** 늦은 zero-cash funding 완료 revision: 현재 slice net만 알려짐; 과거 cutoff·cash·risk·원 fill ID 그대로; read_only 재개 | `:337` |
| **실제 임시 SQLite** ±3 funding 수령 뒤 backdated close의 실제 funding reversal: 현금 한 번, 과거 source 유지, close retry 무변화 | `:363` |
| **실제 임시 SQLite** prepared→cancelled 미체결 campaign이 삭제되지 않음. funding/주문 coverage를 창작하지 않음 | `:384` |
| **실제 임시 SQLite** ENTRY+ADD 후 scout 선택 청산: P&L=qty×(exit−parent average), 잔여 sibling 원가=parent average, account 실제 cash 대사 | `:404` |

실제 store 회귀는 기존 fixtures의 정상 prepare/claim/record_execution/funding/cancel API를 재사용했습니다. 실제 경제량/terminal 상태를 SQL 가짜 행으로 넣지 않았고 bundle ZIP을 source producer로 import하지 않았습니다. synthetic projection fixture는 배분 metadata/known-complete 계약을 검증하기 위한 것으로 명시 구분했습니다. multi-parent 통합은 pure fixture이며 실제 SQLite 다중 parent root 구성까지 증명한 결과는 아닙니다.

실패 원문도 보존했습니다. [첫 실행](dx08_first.txt)은 **20 passed / 1 failed, 3.57s**이며 테스트가 지원되지 않는 SqliteEffectStore context manager를 쓴 원인이었습니다. explicit try/finally close로 고쳤습니다. [둘째 실행](dx08_second.txt)은 **33 passed / 2 failed, 7.43s**이며 테스트의 Side import 경로 오류를 원 정의 `strategy.models`로 고쳤습니다. [중간 기존식 포함 실행](dx08_existing.txt)은 **65 passed / 6.89s**입니다. 실패를 숨기거나 경제 assertion을 완화하지 않았습니다.

최종 검증 뒤 별도 순서 반례도 시도했습니다. [.1/.2/.3/.4 fee 합 순서 probe](dx08_order_roundoff_first.txt)는 **1 failed / 0.84s**였지만 reducer까지 도달하지 않았습니다. 현재 Python에서 양방향 sum이 모두 1.0이어서 “합이 다르다”는 제보 전제가 재현되지 않았습니다. 이 vector를 source finding으로 채택하지 않고 임시 추가 테스트를 제거했습니다. 그 뒤 소유 두 파일 해시가 아래 **73-pass source snapshot과 정확히 같음**을 다시 확인했습니다. 이 실패를 경제 회귀 실패나 수정 성공으로 집계하지 않습니다.

[변경 전 source](dx08_before.zip) / [시각·해시](dx08_before.json), [소유 두 파일 patch](dx08_owned_changes.patch), [검증 직전 source/test ZIP](dx08_verified_source.zip) / [14개 해시](dx08_verified_source.json), [검증 후 비교](dx08_after_verification.json)를 저장했습니다. 02:37:36 capture→02:38:07 확인에서 관찰한 **14개 파일 모두 변경 없음**입니다. 전체 repo가 frozen이었다고 주장하지 않습니다. [기존 모듈 AST 보존 검사](dx08_preservation.json)는 세 새 API 정의·export 외 기존 모듈이 동일함을 확인합니다. dirty baseline의 앞선 attribution 변경을 이 역할의 변경으로 섞지 않았습니다.

**분류/반환:** 실제 cash와 closed-slice net 차이, NULL-skipping net source의 불완전성은 accepted 소비자 경계로 반영했습니다. layer R 합/평균·budget 분모·entry fee 재차감·allocated funding을 전체 funding으로 대체하는 안은 rejected입니다. 현재 source의 settled coverage 및 arbitrary caller revision provenance, 런타임/일일복기 배선은 미확인/후속 소유 범위로 남습니다. 완성한 pure 두 파일을 lead에 반환합니다. 외부 모델 독립 검수·운영 반영·수익률 개선은 주장하지 않습니다.

운영 DB 접근, S12 원본 접근/변경/재시작, 추가 replay/LLM/browser/network, 프로세스 정지 없음. 단일 bounded pytest와 새 임시 fixture만 사용했습니다. 새 경제 store·predictor feedback·dependency·plan 파일은 만들지 않았습니다.

## DX08 existing daily report consumer — W wiring handoff

2026-09-13 KST. Pure attribution 인수 후 새 배정으로 **`scripts/analysis/daily_self_review.py`와 `tests/test_daily_self_review.py`만 수정**했습니다. 착수 baseline **02:50:12**, 최종 검증 후 파일 비교 **03:06:53**입니다. 기존 daily JSON 및 Korean 요약에 actual campaign attribution을 연결했습니다. **76 passed / 18.16s**이며 운영 script 기본값 실행·배포·job 시작은 하지 않았습니다. 두 소유 파일을 lead에 반환합니다.

`learn/exit_review.py`는 호출 체인과 전체 관련 함수를 읽었으며 **수정하지 않았습니다**. 인수된 attribution source/new test도 변경하지 않았습니다. [검증 후 비교](dx08_daily_after_verification.json)는 이 세 파일이 착수 baseline과 같고, 최종 테스트 전후 관찰한 16개 파일 모두 같음을 확인합니다. 작성자의 구현·검증이며 독립 REFUTE 완료로 self-clear하지 않습니다.

### 기존 경로와 정확한 변경

| 파일:행 | 확인/구현 |
|---|---|
| `scripts/ops/daily_retro_notify.py:105`, `:115` | 기존 `compose()` → daily `build_report()`. 새 발신 경로나 job을 만들지 않았고 이 파일은 읽기만 했습니다. |
| `00_auto_trade/src/auto_trade/app/bootstrap.py:1152` → `app/ticks.py:1173` | 기존 `SqliteExitReviewStore` 조립 → `_run_exit_review_sync()` → `review_matured_positions()`. 이 경로는 immutable closed-position verdict를 쓰며 daily 읽기에서 호출하지 않습니다. |
| `learn/exit_review.py:1357`, `:1448`, `:1504`, `:1533` | 기존 position attribution으로 종결 복기를 만든 뒤 일부 결과를 `ExitReviewRecord`에 저장합니다. open/partial 및 늦은 funding revision의 전체 PositionAttribution 객체를 daily에 제공하는 인터페이스는 이 경로에 없습니다. |
| `scripts/analysis/daily_self_review.py:339` | 신규 `trade_campaigns_section(runtime_db, *, as_of)` 한 절. 기존 두 canonical reducer와 실제 effect reader를 재사용합니다. |
| 같은 파일 `:384` | `SqliteEffectStore(..., initialize=False, read_only=True)`에서 `read_trade_campaigns(as_of=as_of)`와 `read_shadow_fills(as_of=as_of)`, finally close. |
| 같은 파일 `:427`, `:437` | 기록된 physical parent마다 기존 `attribute_position(..., records=(), fills=...)`를 한 번 호출하고 campaign reducer에 연결. 별도 position 산식·저장소·가짜 과거 verdict를 만들지 않습니다. |
| 같은 파일 `:2663`, `:2778` | 기존 `build_report()`의 `generated_at`/actual now를 그대로 전달해 `trade_campaigns` JSON 절 추가. 기존 Korean 요약에 생애 누적 현금/R·닫힌 slice R·coverage/표본을 구분해 표시. |
| `infra/effect_store.py:949`, `:984`, `:6239`, `:8888`, `:8897`; `infra/sqlite_conn.py:343` | initialize=False는 schema 작업을 안 하고 pool URI는 mode=ro입니다. read-only seal guard는 clock/attestation 이전에 반환합니다. 실제 campaign producer 이름은 현재 `infra/trade_campaign_ledger.py:910`의 `campaign_projection`입니다. 이 infra 파일들은 수정하지 않았습니다. |

동일 as_of를 두 실제 API에 전달합니다. 두 API의 pool checkout/읽기 단위가 별도이므로 이 보고서를 모든 DB에 걸친 단일 atomic snapshot이라고 설명하지 않습니다. physical receipt cutoff와 기존 reducer의 exact ID/경제 대사를 사용하며, 읽기·관계 오류는 unavailable로 반환합니다. source를 복구·봉인해서 숫자를 만드는 동작은 없습니다.

### 결과 JSON 계약

기존 `daily_self_review.v2`에 `trade_campaigns` 절을 추가했고 절 schema는 `trade_campaign_attribution_report.v1`입니다. `scope=campaign_lifetime_as_of_report_generation`, `day_filtered=False`, `as_of`를 명시합니다. 보고일 하루의 체결/position outcomes는 기존 정의로 남고 campaign의 전날 진입 위험·수수료·현재까지 funding을 버리지 않습니다.

`campaigns`는 **trade_campaign_id → 이번 cutoff 결과** mapping입니다. 같은 ID의 동일 source 중복 전달은 한 번만 취급하고, 서로 다른 source가 같은 ID로 겹치면 그 행을 unavailable로 남깁니다. 이전 report 행을 더하거나 별도 경제 store에 append하지 않습니다. 기존 JSON 저장 경로가 이번 결과를 쓰며 새 parallel report product 파일을 만들지 않았습니다.

각 campaign에 canonical `net_cash`, `campaign_net_r`, deployed/allocated/remaining risk, `closed_slice_net_pnl/r`, paid fees/funding/slippage, physical parent/layer/fill IDs·count·state·coverage가 포함됩니다. 서로 다른 quote 자산 가능성과 결측을 숨기는 캠페인간 현금/R 총합은 만들지 않았습니다. `campaign_count`/`attributed_campaign_count`/`unavailable_campaign_count`, state/coverage census, `settled_sample_count`, wins/win_rate는 별도입니다. 적격 표본 0이면 wins와 win_rate는 None입니다. 판독 불능 campaign이나 unbound physical fills가 있으면 전체 settled_sample_count도 None입니다.

legacy campaign schema 부재는 `available=False`, `coverage=unavailable`, count/sample=None과 missing table 사유입니다. 완전한 현재 schema에서 실제 visible campaign/fill이 없는 경우에만 알려진 빈 결과 count=0을 제공합니다. 부모가 둘 이상의 campaign에 속하거나 layer/fill 연결이 어긋나면 경제 행을 unavailable로 보존합니다. 관계가 없는 physical fills는 `unattributed_position_ids`/`unattributed_fill_ids`에 남겨 조용히 누락하지 않습니다.

**B/lead producer 보완은 대기:** `campaign.signed_funding_cash`, `campaign.funding_complete`, `campaign.order_coverage_complete`, `campaign.pending_order_ids`, `layers[*].fill_allocations({event_id,share,signed_quantity})`가 현재 source에 없습니다. 이 exact 목록은 실제 nonempty report의 `missing_producer_fields`에도 담깁니다. 위 pure handoff의 증명 의미를 그대로 따르며 빈 all()/현금=0/exit allocated funding을 대체 증명으로 만들지 않습니다. source coverage 보강 전 결과는 부분 가용이며 fake completed win은 없습니다. arbitrary naked fill의 economics revision receipt를 독립 증명할 수 없다는 pure handoff 한계도 그대로입니다.

### 실제 fixture 출력과 회귀

[기존 build_report의 실제 JSON 및 Korean 출력](dx08_daily_output.json)은 새 임시 SQLite의 정상 scenario→실제 intent/risk 승인→prepare/claim→record_execution/funding 경로로 만들었습니다. 이는 운영 데이터·수익률 증거가 아닙니다.

| 실제 출력 | 확인된 값 |
|---|---|
| 전날 entry + 보고일 partial | 하루 entries=0, campaign lifetime entry_fill_count=1. deployed risk=90, exit allocated risk=22.5. 생애 분모를 하루 slice로 바꾸지 않음. |
| 늦은 실제 funding −3 | cash **6.549375 → 3.549375**, deployed risk **90 → 90**, paid fee 그대로. 동일 campaign ID의 현재 결과 대체, 이전 cutoff 결과 그대로. |
| 늦은 zero-cash funding 완료 | cash **−31.5** 그대로, deployed/allocated risk=90/90. closed_slice_net_r **None → −0.35**. 현재 전체 campaign coverage가 아직 partial이므로 settled_sample_count=0. |

실행 명령:

```powershell
python -m pytest -o addopts= -q --tb=short -p no:cacheprovider --basetemp=.tmp/dx-cash-audit/dx08-daily-final tests/test_daily_self_review.py
```

[최종 receipt](dx08_daily_final.txt): **76 passed in 18.16s** = 신규 campaign 12 cases + 기존 daily 64 cases. 새 회귀는 다음 actual 경계에 도달합니다.

- `tests/test_daily_self_review.py:1573`: 모든 report sqlite 연결이 해당 **임시 디렉터리의 mode=ro**인지 감시. 실제 reader 옵션 검증, source knowledge-clock 호출 금지, same-as_of API 호출 둘 확인. 전날 위험/fees 유지, partial 이전 cutoff에 미래 exit 없음, report source dump 불변, 반복/다른 보고일의 campaign 절 동일.
- `:1636`, `:1665`: 실제 late funding/zero-cash 완료, 새 snapshot과 과거 PIT 보존. fee·risk reset/중복 없음. source dump 불변.
- `:1686`: 없는 파일/legacy schema/실제 initialized empty source 구분. 없는 파일을 생성하지 않음.
- `:1708`: 실제 source reader 반환값에 제한한 명시 fault injection으로 duplicate/no crossparent/two campaign owners/conflicting snapshot/unbound fill 검증. 숫자를 SQL 가짜 경제 행으로 넣지 않음.
- `:1755`: **실제 단일 임시 DB의 BTC/ETH 두 campaign**. 각각 독립 source를 실제 기존 intent/risk/order fixture로 생성. BTC partial의 양수 cash와 ETH open의 음수 entry-fee cash가 자기 parent에만 귀속됨. 서로 다른 ID와 물리 fill 집합 유지.

[첫 campaign 묶음](dx08_daily_first.txt)은 **11 passed / 4.86s**입니다. [첫 전체 daily 실행](dx08_daily_all_first.txt)은 **74 passed / 1 failed, 14.37s**였으며 기존 observation fixture가 durable clock=end 뒤 end−1초로 쓰던 C1 위반을 드러냈습니다. 소유 test `:353`의 기록 순서를 단조롭게 조정했습니다. written=end와 written=end−1/sealed=end를 모두 보존하고 **strict cutoff 3행 / 다음 cutoff 7행 / 미봉인 제외 assertion은 변경하지 않았습니다**. [해당 재검증](dx08_daily_clock_after.txt)은 **1 passed / 0.86s**입니다.

[두 parent 첫 fixture 실패](dx08_daily_two_parent.txt)는 기본 승인 fixture가 BTC/ETH에 같은 thesis root를 재사용한 것을 실제 root guard가 거부한 결과입니다. guard를 완화하지 않고 독립 후보/root를 원 intent/risk producer에 공급했습니다. [수정 후](dx08_daily_two_parent_after.txt) **1 passed / 2.76s**, 이후 최종 76개에 포함됐습니다. source 결함으로 오판하지 않았고 실패 원문을 보존했습니다.

[착수 source ZIP](dx08_daily_before.zip) / [시각·해시](dx08_daily_before.json), [소유 두 파일 patch](dx08_daily_owned_changes.patch), [최종 검증 직전 16개 source/test ZIP](dx08_daily_verified_source.zip) / [해시](dx08_daily_verified_source.json), [기존 함수 변경 범위 AST 검사](dx08_daily_preservation.json), [검증 후 비교](dx08_daily_after_verification.json)를 보존했습니다. 기존 production 함수 변경은 `build_report`와 `_blocks`뿐이며 새 section 함수·import/doc이 추가됐습니다. 기존 test 함수 변경은 위 clock fixture 하나뿐입니다. 전체 repository frozen 또는 운영 source 반영 결과로 확대하지 않습니다.

**반환/잔여:** existing daily consumer 배선은 구현·검증했습니다. ledger/effect metadata 보강은 B 반환 후 lead 범위이며 이 역할은 기다리는 동안 source를 수정하지 않았습니다. runtime exit-review writer, calibration/predictor, dashboard/UI, notifier, SSOT·계획·dependency는 변경하지 않았습니다. 운영 DB·S12 원본 접근, 운영 script 기본값 실행, job/replay/LLM/network 시작 및 프로세스 정지 모두 없습니다. 기존 notifier 테스트는 mocked transport만 사용했습니다.


## DX08 join-closure read-only REFUTE and daily consumer seam — 2026-09-13 03:24 KST

**Role/scope:** W read-only review of lead's `learn/join_closure.py`, the actual `effect_store.read_execution_traces` producer, B's typed `CampaignManagementJournal.records_with_inputs`, normal manage producer/test fixtures, and the existing daily consumer seam. Two lenses: (1) causal identity/publication/normal refinement, (2) funded residual protection and sample-count conservation. This is a context-separated review of lead code, **not model independence**. W authored the prior attribution/daily implementation; inspecting those files here is consumer mapping/author verification, **not independent clearance**. Lead's independent review of those changes remains necessary.

Production files, permanent tests, SSOT, runtime/S12 databases and processes: **no writes/access/start/stop by this review**. Only this existing artifact, bounded evidence files and fresh temporary fixture databases were written. Actual test fixture producers use the repository's in-process fake public transport; no network/runtime/replay/LLM was started. No broad suite was run during lead's tests.

### Source versions and executed evidence

- Initial inspected source: [streamed source ZIP](dx08_join_review_20260912T181838Z.zip), [hashes/time](dx08_join_review_20260912T181838Z.json). The lead was actively implementing; early tentative observations are not final-source findings.
- Probe source: [ZIP](dx08_join_probe_source.zip), [hashes/time](dx08_join_probe_source.json). [After comparison](dx08_join_review_after.json), 2026-09-12 18:23:54 UTC, confirms **join, ledger, effect and both actual fixture/test sources unchanged** from this probe snapshot. Join SHA256 `e36211c12d6ae287636e8e5f7c6e939721fed250f01a5037e1b576e49fb06c65`. File:line citations below refer to this inspected version unless explicitly marked later.
- [Bounded reviewer probes](test_dx08_join_refute_readonly.py): actual normal campaign reduction/ADD/commit-before-dispatch-crash in fresh SQLite, then read-return-only fault injection. No fabricated SQL quantity/economic producer.
- [First original receipt](dx08_join_refute_first.txt): **1 failed, 1 passed in 3.29s**. Failure is the desired protection oracle, retained without loosening. [Read-only/no-order follow-up](dx08_join_readonly.txt): **1 passed, 2 deselected in 3.25s**. These counts are separate runs, not a broad or production clearance.

```powershell
python -m pytest -o addopts= -q -s --tb=short -p no:cacheprovider --basetemp=.tmp/dx-cash-audit/dx08-join-refute-first pipeline/results/session_20260911_desk_exposure_execution_bundle/manage_campaign_execution/test_dx08_join_refute_readonly.py
python -m pytest -o addopts= -q -s --tb=short -p no:cacheprovider --basetemp=.tmp/dx-cash-audit/dx08-join-readonly pipeline/results/session_20260911_desk_exposure_execution_bundle/manage_campaign_execution/test_dx08_join_refute_readonly.py -k readonly_clock_cutoff
```

### Accepted findings / concrete source opposition

**J1 — S1, accepted: child-derived topology does not prove funded residual protection.** `00_auto_trade/src/auto_trade/learn/join_closure.py:977` selects residual protection checks for a filled, still-open, completed campaign reduction. At `:980` it enumerates funded ENTRY/ADD traces, at `:985` flattens their `active_protection_quantities`, and at `:987` validates the children against that topology. However `00_auto_trade/src/auto_trade/infra/effect_store.py:11481` explicitly derives this topology from the same active STOP child facts; `:11495` copies `child.requested_quantity`. It is not independent residual inventory evidence. The exact-ID/topology validator at `join_closure.py:521`–`:581` catches one-sided corruption, wrong owner/child/state/quantity, but not a mutually consistent under-sized child and its echo.

Actual original output:

```json
{"actual_remaining_quantity":0.047,"actual_protected_quantity":0.047,"fault_protected_quantity":0.0235,"protection_edge":"present","reason":"count=1;quantity=0.0235","status":"position_open"}
```

The actual temporary position was correctly protected before injection. The probe halves the returned child quantity and its derived parent topology together, precisely following the reader's derivation. Join still attests PRESENT. This demonstrates a false learning/provenance completeness claim, **not** that the actual execution path created an underprotected position. The same circular expectation also exists in the older risk-root branch at `join_closure.py:809`; the new campaign branch inherits that class. With multiple historical parents, an empty topology for one parent can disappear from the flattening; a fully consumed historical rung can also legitimately have no active child, so blindly requiring a stop for every historical ENTRY/ADD would be incorrect.

Minimal fix direction (lead source ownership): retain PIT child identities/lineage, and separately prove current residual exposure from unique physical fills. The reader already computes visible per-order quantities at `effect_store.py:11361`, signed per-position remaining at `:11365`, and exposes `cumulative_filled_quantity` at `:11472`. Use this actual inventory proof (or an exact typed residual read seam) and active stop remaining quantity `requested - cumulative filled`; reject duplicate/mismatched physical fill ownership rather than double-sum it. If authoritative residual proof is missing, retain GAP/legacy/unknown. Do not read current mutable parent projections at a historical cut. A total quantity comparison detects this counterexample; exact per-parent remaining-allocation proof must remain unknown if not supplied. Required oracles: both child+echo undercoverage, missing one active parent, fully consumed historical parent, already-partially-filled stop, and original valid partial/closed positions. This finding was sent to lead immediately; no fix/self-clear is claimed here.

**J2 — S2, accepted existing adapter limitation: missing risk root is not classified as an unsettled cross-WAL cut.** This is not a new campaign regression. `join_closure.py:1058` emits missing `decision_or_risk_root` for an actual ADD whose risk record was not supplied. `:1175` has no plane mapping for this edge, so `capture_proves` at `:1195` returns True on the empty required set. The adapter returns final GAP even without a capture manifest, while `:1222` documents pending classification until cross-WAL settlement is proved. The actual ADD probe produced `valid=POSITION_OPEN`, missing-risk pure join `GAP`, and missing-risk/no-capture adapter `GAP`. Its campaign provenance remained PRESENT and the physical fill occurred exactly once.

This does **not** forge an allowed risk root or a completed trade. It affects report interpretation: GAP alone does not prove capture settled. Minimal fix direction: retain the expected root plane for execution orphans (ENTRY/ADD -> RISK_DECISION; ordinary management -> MANAGE_DECISION), and make source/capture availability explicit. Campaign selection/target/origin edges are also absent from `edge_planes`; `infra/capture_receipts.py:28` has no dedicated campaign plane. Do not equate an unrelated EFFECT receipt with proof of the campaign journal's capture. Until a corresponding receipt contract exists, expose capture coverage as unknown rather than invent a settled campaign capture.

### Rejected concerns on the latest inspected source

- **Unexecuted sealed selection silently disappears — rejected on latest source.** The early inspected source lacked enumeration, but `join_closure.py:1083`–`:1105` now preserves unreferenced executable selections as `campaign_selection/PENDING_EXECUTION`, without an order ID or fills. Actual commit-before-dispatch crash + reopening the read-only journal produced this status. Unsealed/future selections are excluded; absent historical selection digest produces LEGACY_UNVERIFIED. The three read connections were `mode=ro`, source clock calls **0**, and full temporary SQL dump remained equal.
- **Normal decision ID alone can erase a conflicting normal root — rejected for the stated content fields.** `_normal_decision_matches` at `join_closure.py:303` compares decision/position/frame/version/situation/action/route/suppressed situations; the refinement branch at `:851` uses it. Lead's actual test at `tests/auto_trade/learn/test_join_closure.py:70` checks valid source refinement and changed frame -> GAP. A normal source root can correctly be COMPLETE_NO_EFFECT while a separate campaign selection remains pending; report counters must preserve both meanings. Arbitrary source geometry/content not represented in these compared fields is outside this specific assertion.
- **Campaign lineage replaces 06 risk approval or creates a second ADD sample — rejected by the actual reviewer ADD probe.** `join_closure.py:1071` decorates the existing risk/orphan root; it does not create another filled campaign root. Removing all supplied risk records retains an execution orphan/GAP; exact ADD fill occurrence remains **1**. A selection-only manifest has no fill/sample.
- **Historical ADD is invalidated merely because today's cutoff exceeds original TTL — rejected by source.** `join_closure.py:289` uses actual `trace.prepared_at` against the original `created_at/expires_at`; it does not compare current report time with that expiry. Original/resume identity is checked at `:263`, `:281`, `:292`. Lead actual tests `test_join_closure.py:131` include later-cut semantic-digest equality and missing original -> GAP; this review read their assertions and does not count lead's run as a reviewer rerun.

### Uncertain / limits requiring explicit report coverage

1. A closure status is physical/provenance state, not an economic settlement verdict. `_execution_edges` at `join_closure.py:378` and `:408` can retain pending outcome/review edges, then return POSITION_CLOSED at `:455`. That must never increase daily `settled_sample_count`, wins, calibration samples or net-R. Existing campaign reducer coverage remains the economic authority.
2. Source-reader validity is a boundary, not self-proved by the pure join. `_campaign_index` checks outer tuple identity and three receipt clocks; B's `_verified_management_record` at `trade_campaign_ledger.py:1319` verifies original input/view/selection hashes and typed plan binding. Arbitrary hand-built records bypassing that reader are not certified source receipts. Unknown legacy fields must stay unknown; GET must not recover/reseal/backfill them.
3. Pending CANCEL selections, later terminal disposition of an unexecuted ADD, full campaign root lifecycle/conditional release and performance under long history are not fully audited here. In particular, a no-order selection left PENDING_EXECUTION is a censoring observation, not proof that it is still executable today. K/B/lead own those foundations.
4. Same `as_of` uses each source's durable clocks; it does not establish atomic snapshot across runtime/learning/risk WAL files. Report must state capture availability. No operational dataset or timing/resource scaling was measured.

### Exact existing daily consumer seam and minimal proposed JSON

This is an interface proposal, **no daily implementation in this review**. Keep the current single report path. `scripts/analysis/daily_self_review.py:2651` creates `moment`, and `:2663` passes it into `trade_campaigns_section(runtime.sqlite3, as_of=moment)`. At `:384`–`:389`, that section owns a read-only effect store, calls actual lifetime `read_trade_campaigns` / `read_shadow_fills`, and closes it. This is the exact location to share the existing effect reader with an optional provenance read before close, or accept a precomputed provenance summary from `build_report` using the same `moment`. `learning.sqlite3` supplies `SqliteDecisionJournal(read_only=True)` (`infra/decision_journal.py:238`, `:947`); campaign journal lives in the same runtime SQLite (`trade_campaign_ledger.py:1882`, `:2355`). `read_join_closure_manifests` at `join_closure.py:1109` is the existing union-root adapter to reuse. Do not implement a second position attribution or recompute campaign economics from manifests.

During review, lead added `SqliteRiskDecisionStore(..., read_only=True)` at `learn/risk_decisions.py:410`: skips initialization, requires existing file, rejects capture writer, uses mode=ro at `:434`. This source change supersedes the earlier missing-reader observation; it was read here but its new permanent tests were not rerun by W. Default constructor still writes/migrates and must not be used by reporting. `SqliteCaptureCompletenessManifest` constructor at `learn/capture_completeness.py:266` still initializes/pools writes; do not instantiate it for this read-only report without an explicit read seam. Optional capture unavailable is a valid honest result.

Proposed shape under **existing** `report['trade_campaigns']['provenance']` (illustrative shape, not actual new output):

```json
{
  "available": true,
  "as_of": "same exact report moment",
  "scope": "campaign_related_join_roots_lifetime",
  "coverage": "partial",
  "source_availability": {"campaign_journal": true, "risk": true, "manage": true, "effects": true, "capture": false},
  "root_count": 3,
  "closure_counts": {"risk": {"position_open": 1}, "manage": {"complete_no_effect": 1}, "campaign_selection": {"pending_execution": 1}},
  "incomplete_edge_counts": {"calibration_outcome": 1},
  "unresolved_root_ids": ["actual unresolved root ID"],
  "capture_coverage": "unknown"
}
```

The numbers above describe the shape only; they are not observed economics. Use root identity `(root_kind, root_id, client_order_id)` and its `semantic_digest` (`join_closure.py:88`) to replace identical repeated results and expose conflicting duplicates, never add previous report rows. Filter/map campaign-related roots by actual `campaign_dispatch_ref` and verified selection/origin/normal-parent identities; symbol or physical position alone must not infer a campaign. An unresolved/unbound root remains visible in coverage, not silently dropped. Keep count by root kind because a normal source, risk root, campaign selection and protection child are different provenance objects. No `wins`, R, cash, fills sample count or second attribution list belongs in this summary. Existing campaign-ID economic mapping remains unchanged. Per-campaign counts can be added to existing rows only when the exact binding is proved; do not replicate each manifest as a new trade.

For bounded reading, reuse each typed decoder and caller cutoff; use existing `decision_journal.records(as_of=...)` where adapter compatibility allows, and consider a compatible optional `risk.records(as_of=...)` predicate rather than loading future rows. Never use a day filter or silent LIMIT for a lifetime closure census. A hard resource bound must mark the summary unavailable/incomplete; page only with a stable source snapshot and identity-preserving fold, since ADD origin may live in an older revision. Current reads use fetchall in some planes; full historical memory/latency is **unmeasured**. No separate summary store/cache/report file is proposed.

Required consumer oracles after lead join corrections: all constructors/read connections readonly and source clock/write calls zero; missing files not created; same exact cutoff across planes; pending/legacy/gap and capture-unavailable preserved; repeated report replaces same roots/campaigns; ADD/normal-refinement/protection roots do not alter economic sample count; earlier-day entry and late funding still retain lifetime deployed-risk denominator; reader exceptions affect provenance availability without discarding known cash attribution. `_blocks` at `daily_self_review.py:2778` may show one short provenance/coverage count line; no extra per-fill/rung results.

**Handoff:** J1 remains a reproduced open S1 at the recorded hash. J2 is an existing settlement-classification limitation. Latest no-order/refinement/ADD-root fixes were source-reviewed, and the bounded actual read-only/ADD oracles passed as described. No broad pass, production deployment or independent clearance of W's attribution/daily is claimed. Initial failure and source snapshots remain preserved for lead correction and permanent regression promotion.


### Final bounded handoff supplement — current lead daily wiring

The immediately preceding daily *proposal* is superseded by lead's actual `campaign_lineage_section(runtime_db, learning_db, risk_db, *, as_of)` at `scripts/analysis/daily_self_review.py:486`, called by `build_report` at `:2719` with the same report `moment`. It reuses `build_join_closure_manifests` at `:520`, real typed journal input/receipt pairs, read-only effect/normal/risk readers, and explicitly scopes the census to recorded campaign parents. It writes a sibling `campaign_lineage` section in the **existing report JSON**, not a parallel report file. `:529` currently includes full manifests (including physical fill identity references); these are provenance records and not new attribution/trade samples. `_blocks` at `:2849` states that counts are provenance counts. No economic reducer or count formula is modified by this section. Full-manifest history size remains unmeasured; the compact-summary proposal above is optional refinement, not a missing wiring claim.

The new source uses the pure builder rather than the cross-WAL adapter, so it does not claim capture settlement. J2 remains an existing adapter limitation and a reason not to interpret a daily GAP as a proven settled source omission. `source_status` reports manage/risk unavailability, while explicit capture coverage is still not supplied. Journal parent scope is stated; campaigns with no visible management receipt are outside this lineage census, not a proof that all campaigns have no decisions.

**Exception review (source only):** lead correctly identified `ApprovalConflict` as a `RuntimeError` (`execute/approval.py:9`), outside `_query`'s existing sqlite/ValueError tuple (`daily_self_review.py:188`). The new exact catch at `:481` preserves campaign economic unavailability and the original reason; lineage catches it at `:531`. The economic reader is closed by `finally` at `:393` and lineage's reader at `:503`. Normal journal conflicts are caught separately at `:511`. These are compatible with independent section failure reporting; no broad RuntimeError swallowing was added. The missing catch was in W-authored earlier daily code and is **accepted as an author defect found by lead**, not a W-independent finding. W did not rerun lead's newly added exception regression; its runtime result remains pending here. Lead reports daily 78 / read-only risk 23 passes; these are lead evidence, not reviewer-run totals.

[Final source hashes/time](dx08_join_handoff_source.json) record this handoff. Review stops at the requested boundary: no scenario receipt implementation or further review expansion. **Final findings: J1 accepted open S1 with preserved failing oracle; J2 accepted existing S2 classification limitation; latest no-order loss, ID-only normal refinement, fake risk/sample duplication and current-time TTL concerns rejected as detailed above; per-parent residual allocation, capture settlement, later no-order disposition and long-history resource behavior remain uncertain.** No new production/permanent test changes. Return ownership to lead for correction, permanent regression and final rerun. W's prior attribution/daily still requires lead review, not self-clearance.

Final hash delta checked: current join differs from the probe source only at ADD decoration (:1080), making CONFLICT dominate GAP when campaign provenance conflicts. J1 protection and J2 capture mapping source are unchanged; their findings still apply. The new precedence change was source-read, not rerun by W.


## DX03/U1 scenario leg runtime physical receipt foundation — implementation contract

W exclusive source: `infra/scenario_store.py` and existing related scenario tests only. Lead owns SSOT and B owns consuming origin retirement. Contract before implementation: append-only `scenario_leg_runtime_receipts_v1`, exact `(scenario_id, leg_id, revision)` key, original serialized runtime + SHA256, physical written/visible microsecond clocks. INSERT with the original winning runtime CAS transaction; event time <= actual clock; attest the same runtime-receipt HWM on source writes and post-commit seals. No-op/CAS losers and validation-only writes do not call this clock or create a revision. Seal errors after committed source preserve success and leave an explicit unsealed receipt; startup seals only existing pending receipts at current actual time, never backfills legacy runtime.

Public same-connection API: `read_leg_runtime_receipt(connection, scenario_id, leg_id, *, as_of) -> ScenarioLegRuntimeReceiptV1`; fields runtime/revision/runtime_json/runtime_digest/written_at/visible_at. Requires exact current runtime row revision + raw payload match and an already sealed receipt visible at cutoff; no older-revision fallback. `LegRuntimeReceiptUnavailable(reason)` distinguishes unavailable cases (legacy/missing/unsealed/future/identity/hash). Reader owns no connection/transaction, clock or recovery. All four writer families: candidate birth, apply_leg_event including no-intent, resolve_intent runtime change, reap_intents expiry runtime change. Validation-only, consumed-only/quarantine-only paths do not manufacture runtime events. Preserve pruning/archives, protected roots, entry-evidence and declaration behavior. Initial source/tests are preserved in scenario_leg_receipts_before.zip/json. Verification uses fresh temporary SQLite, permanent cases appended to existing scenario tests, plus relevant store/evidence/causality regressions; no operational DB/replay/LLM/dependency/other source changes.
