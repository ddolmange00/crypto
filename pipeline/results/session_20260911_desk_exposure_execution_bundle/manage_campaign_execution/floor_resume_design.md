# Campaign rebalance floor / original ADD resume — read-only design

2026-09-13 · Codex QA. 대상은 원 [REFUTE A5/U1](../manage_campaign_refute.md)의 두 계약입니다. **구현 제안이며 production/test 변경은 0입니다.** 운영 DB 접근, 프로세스 정지, network/runtime/replay/LLM 실행 없이 새 `.tmp/dx-cash-audit/floor-resume-*` SQLite fixture만 사용했습니다. 동일 모델 계열의 맥락 분리 검토이며 모델 독립 검수가 아닙니다.

**후속 채택:** 대표님이 이 설계를 읽고 A5 lot/canonical quantity 구현을 W에게 별도 배정했습니다. U1의 원 intent 재개 의도도 정식 채택되어 아래의 'uncertain 의도'는 종결됐고, 구현은 lead가 소유합니다. 이 문서의 미구현/쓰기 0은 최초 read-only 조사 시점을 뜻합니다. 이후 A5 및 추가 배정된 R1 app 복구 배선은 [별도 구현 증거](a5_implementation.md)에서 추적합니다.

아래 `file:line`은 [보존 소스 ZIP](floor_resume_source.zip) 안의 실제 행입니다. 소스 경로의 기준은 `00_auto_trade/src/auto_trade/`이며 테스트 경로는 repo 기준입니다. [SHA-256 목록](floor_resume_source_sha256.json)은 ZIP 내용의 해시입니다. Lead/K가 작업 중이므로 probe 실행 전체와 ZIP 생성 사이의 소스 불변성을 주장하지 않습니다. ZIP은 검토한 문장을 고정하는 증거이며, frozen-clone 실행 증거가 아닙니다. 초기 실패 출력과 후속 성공 출력을 모두 보존했습니다.

## A5 — scalar floor 전달과 실제 수량 grid 적용을 함께 보완

**판정.** 기존 A5의 lot floor 누락은 **accepted S2, 실제 체결까지 재현**했습니다. scalar floor 전달만으로 충분하다는 해법은 **rejected**입니다. 일반 campaign rebalance에 적용할 별도 비용/turnover 최소 금액 정책은 검사 범위에서 **미확인**입니다. 이미 보완된 ULP roundoff와 다른 문제입니다.

**기존 producer → consumer와 적용 범위**

| 실제 파일:행 | 확인한 계약 / 보완에 주는 제약 |
|---|---|
| `app/bootstrap.py:1420`, `app/venue_bracket.py:286` | bootstrap의 기존 `fetch_venue_quantity_filters` → `ConfigVenueBracketPort`. 새로운 시세/API 호출 경로를 만들 필요가 없습니다. 이번 fixture는 기존 fake transport를 사용했습니다. |
| `app/venue_bracket.py:103`, `:238` | `VenueQuantityFilter`는 step/minQty/minNotional을 보유합니다. parser는 LOT_SIZE와 MARKET_LOT_SIZE의 step/minQty를 보수적으로 합칩니다. 이는 ENTRY/ADD용 공통 필터이며, reduce-only 주문별 적용성까지 증명하는 모델은 아닙니다. PRICE tick과 quantity step도 별개입니다. |
| `app/venue_bracket.py:205`, `:427` | 기존 fallback은 minQty/minNotional에 2배 headroom을 적용하며 step은 키우지 않습니다. `current(symbol, now)`는 version/as_of/expiry/filter를 담은 `VenueBracket`을 반환합니다. 이 as_of는 wrapper 조회 시각으로, 원 exchangeInfo 물리 수신 시각을 새로 증명하지 않습니다. |
| `risk/models.py:723`, `:769`, `:778`, `:800` | bracket의 세 필터는 필수입니다. 기존 `usable`은 symbol/version/유효기간을 검사합니다. `quantize_quantity`는 Decimal 기반 하향 step 정렬과 기존 제한된 부동소수 보정만 수행합니다. `meets_venue_minimums`는 **이미 정렬한** 수량을 검사합니다. |
| `risk/sizing.py:617` | ENTRY/ADD 공통 min-combine의 마지막 단계에서 정렬 후 minimum을 검사하고, 그 수량을 approval/reservation/order가 공유합니다. `:626`은 risk-reducing exit가 이 경로를 사용하지 않는 이유를 명시합니다. 작은 residual의 청산을 막으면 안 됩니다. |
| `risk/models.py:194`, `risk/management.py:477` | `min_add_fraction_of_open=.25`는 ADD 크기 정책입니다. 일반 REDUCE floor로 이식할 근거가 아닙니다. |
| `risk/models.py:209`, `risk/sizing.py:635` | `min_size_fraction_of_intent=.25`는 ENTRY 의도 대비 경제적 크기 정책입니다. 이것도 REDUCE 금액 최소값이 아닙니다. |
| `execution_costs.py:171`, `:181`, `:191` | 기존 entry/exit/roundtrip 비용 함수는 단위 수량당 비용입니다. 비례 수수료율만으로 고정 최소 주문 금액을 유도할 수 없습니다. |
| `manage/payoff.py:594` | `noise_floor_distance`는 mark·roundtrip cost·stop multiplier 및 ATR에 관한 **가격 거리**입니다. 수량/회전 금액 floor가 아닙니다. |
| `infra/trade_campaign_ledger.py:408`, `risk/joint_allocation.py:2113` | 기존 campaign 비용 tail·stop risk·B/L 기반 여력은 허용 위험의 상한입니다. 최소 의미 있는 turnover 정책으로 바꾸면 단위와 목적이 달라집니다. |
| `app/manage_execution.py:1770` → `infra/trade_campaign_ledger.py:1750`, `:1829` → `manage/models.py:435` | 실제 capture 호출이 floor를 생략하고 기본 0을 사용합니다. 제공한 floor는 기존 input JSON/digest/view에 보존됩니다. |
| `manage/lifecycle.py:335`, `:511` → `risk/joint_allocation.py:2070`, `:2104` | hard exit를 먼저 다룹니다. 일반 reconcile은 ULP 허용오차와 scalar notional floor를 별도로 적용하지만, 결과 수량을 step에 정렬하지 않습니다. |
| `manage/intent.py:615` → `app/manage_execution.py:1907`, `:5140` | partial directive의 fraction→quantity 변환 뒤 기존 실제 market reduce/prepare/claim/fill 경로로 갑니다. 이 경로에 위 bracket 수량 정렬이 없습니다. |
| `app/manage_execution.py:1911`, `:3887`; `infra/exposure_targets.py:50` | K의 새 normal demand source는 원 normal reduction의 **절대 desired quantity**를 보존합니다. 이는 실행 quantum과 별개입니다. 옛 fraction-of-residual runner floor 복원이나 이 source의 재구현을 제안하지 않습니다. |

부재 검색 범위: `00_auto_trade/src/auto_trade/**/*.py`의 rebalance/turnover/cost-floor 명칭 및 관련 alias를 검색하고, `risk/models.py`, `risk/joint_allocation.py`, `app/opportunity_gate.py`, `execution_costs.py`, `manage/payoff.py`, `infra/config.py`의 근접 생산자/소비자를 읽었습니다. 확인된 stop 거리, ENTRY/ADD 최소 비율, turnover 관련 안전 정책을 제외하면 **일반 ordinary rebalance용 고정 최소 금액을 생산·전달하는 정책은 이 범위에서 찾지 못했습니다.** 저장소 전체의 정책 부재나 실제 거래소 reduce-only 규칙을 단정하지 않습니다.

**실제 반례와 반대 사례**

[실행 출력](floor_resume_probe.txt) / [구조화 결과](floor_resume_probe.json). 네 경우 모두 새 real SQLite fixture의 Q=.078, mark/target valuation=64000, step=.001을 사용했습니다. 기존 transport fallback의 minQty=.002, minNotional=100도 함께 기록했습니다. 수량은 SQL로 만들지 않고 실제 entry와 보호주문을 거쳐 얻었습니다. desired target만 기존 `_declared_target_allocator`로 공급했고 real target publication, journal/controller, effect prepare/claim/fill을 통과했습니다.

| probe case | 입력 | 실제 결과 |
|---|---|---|
| `substep` | Δq=.0005, floor=0 | REDUCE **.0005 실제 체결**, PnL=-.004200049999999464, 경제 행 변경. 기존 quantizer 결과는 0입니다. |
| `substep_with_lot_floor` | 같은 Δq, floor=`step × valuation`=64 | 새 결정/체결 없음, 경제 행 동일. journal에 floor=64 보존. |
| `off_grid_above_floor` | Δq=.0025, floor=64 | **.0025000000000000005 실제 체결**. 기존 quantizer 결과는 .002입니다. scalar floor는 step 정렬을 대신하지 못합니다. |
| `p0_with_large_floor` | 실제 `LIQUIDATION_IMMINENT`, floor=9984 | **FULL_EXIT .078 실제 체결**. 9984는 bypass 확인용 반대 입력이지 제안 임계값이 아닙니다. |

이 fixture의 fee는 0입니다. 따라서 수수료 손실을 측정했다고 주장하지 않으며, 실제 fill/PnL/현금 관련 행 변화로 불필요한 경제 효과를 입증합니다. 이 결과는 live venue 주문 거부나 전체 runtime 성능의 증거도 아닙니다.

재현 지점은 `tests/auto_trade/app/test_manage_campaign_execution.py:79`의 `campaign` fixture, `:89`의 `_pending`, `:124`의 `_joint`, `:137`의 `_economics`, `:392`의 `_declared_target_allocator`입니다. 각 독립 fixture에서 `with_add=False`로 `target_quantity=Q−Δq`를 공급하고, floor 대조군은 기존 journal `capture`의 인수만 위 표처럼 전달합니다. 전후 `_economics`, journal input의 floor, 실제 fill quantity를 비교합니다. P0 대조군만 firing fact를 실제 `LIQUIDATION_IMMINENT`로 바꿉니다. 관찰 assertion 성공은 **결함 재현 성공**이며 수정 완료가 아닙니다.

**최소 보완안 — 제안이며 아직 구현하지 않음**

1. **기존 bracket을 입력으로 연결합니다.** `_execute_joint_campaign_plans`의 현재 portfolio/target과 같은 symbol/version에 대응하는 기존 `VenueBracket`을 capture에 전달합니다. 제안 인수는 `rebalance_bracket: VenueBracket`입니다. journal input과 `TradeCampaignView`에 필터값/version/as_of/expiry 및 적용 범위를 보존합니다. 조회 때 과거 수신 시각을 새로 만들지 않습니다. 현재 producer가 증명하지 못하는 물리 원본 provenance는 미확인으로 남깁니다.
2. **ordinary campaign partial의 승인 전 수량을 정렬합니다.** 기존 pending/cancel/ULP 판단을 통과한 후, 현재 재고 Q·절대 목표 T·pending reduce R에 대해 `raw_q = min(Q, max(Q − T − R, 0))`, `legal_q = bracket.quantize_quantity(raw_q)`를 사용합니다. 기존 quantizer를 재사용하며, 그 제한된 float 보정이 실제 Q/목표 경계를 넘기지 않는지도 확인합니다. `legal_q=0`이면 경제 효과를 만들지 않습니다. `step × target.valuation_price`는 lot 금액을 설명하는 값이지 단독 해법이 아닙니다. 이를 scalar prefilter로 먼저 비교하면 exact-step의 뺄셈 오차를 기존 quantizer가 보정하기 전에 잘라낼 수 있습니다. **최소안은 typed grid를 직접 적용**하는 것입니다. scalar에도 전달하려면 정렬 이후 비교 또는 기존 quantizer와 일치하는 boundary 처리가 추가로 필요하며, exact-step oracle로 증명해야 합니다.
3. **정렬된 수량을 끝까지 동일하게 유지합니다.** `CampaignActionPlan.requested_quantity` → directive/approval → order/projection이 같은 수량을 사용해야 합니다. q→fraction→q 재계산으로 grid를 다시 벗어나지 않도록 campaign partial builder가 canonical requested quantity를 직접 사용합니다. 승인 후 order quantity를 바꾸거나, 최소값을 맞추려고 수량을 올리거나, 작은 partial을 full close로 승격하지 않습니다. 원 absolute desired target과 K의 normal demand lineage도 변경하지 않습니다.
4. **minimum 적용 범위를 분리합니다.** 현 minQty/minNotional producer는 risk-increasing 공통 필터입니다. 모든 청산에 `max(minNotional, price×minQty, price×step)`를 적용하는 것은 근거가 부족합니다. ENTRY/ADD는 기존 06의 minimum 검사를 그대로 통과합니다. ordinary rebalance에도 두 minimum을 적용하려면 주문 종류/reduce-only 적용성 또는 명시적 ordinary 정책을 먼저 typed 계약으로 확정해야 합니다. 당장 근거 있는 최소 변경은 optional partial의 step 정렬입니다. P0/P1 hard exit, 보호 복구, 기존 residual full-close에 신규 rebalance floor를 걸지 않습니다.
5. **새 비용 임계값을 발명하지 않습니다.** 비례 fee만으로 최소 notional을 계산하지 않고, 알려진 lot 제약과 아직 없는 일반 비용 floor 정책을 구분해 기록합니다. 0을 '측정상 비용 없음'으로 설명하지 않습니다. 비용 정책 미확인을 이유로 긴급 보호/청산을 차단하지 않습니다.

최소 수정 후보는 `app/manage_execution.py`(기존 bracket 전달), `infra/trade_campaign_ledger.py`(capture/codec/digest), `manage/models.py`(typed 입력), `manage/lifecycle.py`(ordinary partial 정렬), `manage/intent.py`(정렬 수량 보존)입니다. `risk/models.py`의 quantizer, `venue_bracket.py`의 생산자, 기존 06 sizing을 재사용합니다. reduce-only minimum 적용성 확장이 필요할 때만 producer 모델 변경이 추가됩니다. `risk/joint_allocation.py`의 scalar 비교 자체를 새 비용 정책으로 바꿀 필요는 없습니다.

**구현 후 의미 있는 oracle**

- 실제 fixture에서 below-step은 cash/fill/position/reservation 경제 행 불변, exact-step은 정확한 1 step, above-floor/off-grid는 하향 정렬된 수량만 approval/projection/fill에 존재해야 합니다. long/short와 부동소수 경계도 포함합니다.
- 동일 절대 목표 재호출·재시작에서 추가 경제 효과가 없어야 하며, 부분 book fill 뒤에는 실제 잔량과 보호량을 검사합니다. 더 작은 후속 절대 목표는 정상 감소할 수 있어야 합니다.
- ENTRY/ADD의 minQty/minNotional exact boundary와 현재 budget ceiling을 유지합니다. REDUCE minimum 적용성을 확정한다면 적용/면제 사례를 별도 assertion으로 둡니다.
- 누락·불일치·만료 bracket의 ordinary 경로와 P0/P1 실제 full-close/보호 연속성을 같은 통합 fixture에서 반대 검사합니다. unknown cost와 measured cost를 구분하고 기존 비용의 이중 차감을 금지합니다.

## U1 — 새 근거의 ADD 허락과 이미 봉인한 원 intent의 재개를 분리

**판정.** journal 이후 미실행 ADD가 joint 재시작에서 재개되지 않는 **행동은 실제 기존 테스트와 추가 probe로 확인**했습니다. 원 보고의 U1은 정책이 이 소실을 의도했는지에 관한 **uncertain 계약 항목**으로 유지합니다. 아래는 원 intent 재개를 지원하기로 할 때의 구체적인 최소 보완안입니다. 중복 체결/예산 초기화 결함을 현재 재현했다고 주장하지 않습니다. `last_evidence_digest` 제거, old journal receipt의 무조건 재실행, 새 attempt마다 TTL 재시작은 모두 rejected 해법입니다.

**기존 durable 자료와 호출 연결**

| 실제 파일:행 | 기존 계약 |
|---|---|
| `manage/intent.py:193`, `:319`, `:367` | frozen `ManageIntent`에 원 created/expires, decision, digest/idempotency, parent/version/rung/band/cell/max quantity가 있습니다. canonical ID/digest는 frame·created/expires를 포함하지 않습니다. 같은 ID로 시간을 새로 발급해도 identity가 이를 막아주지 않으므로 원 full intent 보존이 필요합니다. |
| `manage/service.py:2491`; `risk/management.py:205` | ADD intent의 TTL은 생산 시 정해지며 risk gate는 원 created/expires를 검사합니다. 이번 fixture의 TTL=300초를 전역 정책으로 일반화하지 않습니다. |
| `risk/management.py:513`, `:517` | reservation ID는 physical attempt/intent와 payload/portfolio에 결속됩니다. reservation expiry는 원 intent expiry, edge/feasibility/bracket expiry, `now+5초`의 최소입니다. 짧은 reservation 수명과 원 ADD 허락 수명은 다릅니다. |
| `infra/trade_campaign_ledger.py:1034`, `:1085`, `:1829` | `CampaignParentPlan`이 실제 typed intent를 검증하고 전체 plans를 journal input JSON에 저장합니다. full origin의 원본은 이미 있습니다. `CampaignManagementReceipt` 자체에는 이 full intent가 직접 노출되지 않습니다. |
| `infra/trade_campaign_ledger.py:1838`, `:1877`, `:1947` | 정확히 같은 input JSON일 때만 recorded decisions를 재사용합니다. 새 available_at/target revision은 입력을 바꿉니다. commit은 fill 여부와 무관하게 현재 evidence digest를 마지막 근거로 기록합니다. |
| `infra/trade_campaign_ledger.py:1973`, `:1998` | `recover`는 기존 committed row를 실제 recovery 시각에 seal하며 현재 권한을 재평가하지 않습니다. `latest`는 cutoff로 봉인된 receipt를 읽습니다. 누락/이미 봉인된 recover는 clock/write가 없습니다. 조회가 과거 intent를 새로 생산하지 않습니다. |
| `manage/lifecycle.py:532` | 새 ADD는 evidence≠last evidence, 현재 보호/예산/미소비 rung 등으로 제한됩니다. 미실행 원결정 재개와 새 허락을 구분하는 별도 입력은 조사 경로에 없습니다. |
| `app/manage_execution.py:1311`, `:1703`, `:1766`, `:1893` | frame latch는 transient입니다. joint는 새 normal plan의 ADD intent로 요청을 만들고, recover 반환 결정을 직접 dispatch하지 않고 fresh capture합니다. dispatcher도 현재 plan의 matching intent와 exact batch binding을 요구합니다. 원 normal producer가 다시 ADD를 내지 않는 경우까지 재개 계약이 필요합니다. |
| `app/manage_execution.py:6746`, `:6776`, `:6817` | `_execute_add`는 기존 physical attempt resolver를 호출합니다. 새 attempt만 실제 fresh 06/admission을 통과합니다. `requested_quantity_cap`은 승인량이 초과하면 **거부**하는 guard이며, 승인을 임의로 줄여 주는 API가 아닙니다. |
| `app/manage_execution.py:6919`, `:6926`, `:6933` | READY/PREPARED는 claim clock을 재구성하지 않고 기다립니다. CLAIMED/PREPARED zero-fill은 기존 `resume_entry_or_abandon`을 통과해야 fill합니다. positive partial/full은 보호만 재구동하며 같은 rung을 다시 채우지 않습니다. |
| `infra/effect_store.py:8499`, `:8287` | 논리 coid 아래 physical `:attempt-N`을 관리합니다. DENIED+PREPARED+zero-fill만 다음 attempt 대상이며, expired READY reservation 해제와 다음 ID 선택은 같은 tx입니다. 살아 있는 CLAIMED/filled/missing-expiry는 새 ID가 아닙니다. positive fill이 durable rung을 소비합니다. |
| `infra/effect_store.py:5166`, `:4408` | 기존 resume는 실제 kill/lease/예약/expiry/target/budget을 확인합니다. known invalid zero-fill은 deny+release를 원자적으로 수행합니다. prepare도 실제 target/reservation/campaign 비용을 같은 tx에서 결속합니다. |
| `infra/exposure_targets.py:582`, `:663`, `:861`, `:891` | 현재 sealed target·intent allocation·parent·Q에 승인/주문이 결속됩니다. 숫자가 같아도 target revision이 바뀌면 과거 binding은 거부됩니다. old receipt를 그대로 fill하는 우회는 올바른 재개가 아닙니다. |
| `infra/exposure_targets.py:50` | K의 `ExposureDemandSource`는 elected normal reduction 원본입니다. ADD permission 저장소로 재사용하거나 그 desired-target 구현을 복제하지 않습니다. |

**실행한 기존 테스트와 최초 실패 보존**

[최초 출력](floor_resume_existing.txt)은 **2 failed / 6 passed, 12.56초**입니다. 두 campaign 테스트는 원하는 crash seam보다 먼저 concurrent source의 `_campaign_target_requests` AttributeError로 실패했습니다. 이 실패를 즉시 보고했고, helper가 반영된 후 [후속 출력](floor_resume_current.txt)은 **3 passed, 4.79초**입니다. 아래 9개 서로 다른 기존 테스트가 각 실행에서 성공했습니다. 전체 suite 통과나 frozen source 통과로 합산하지 않습니다.

| 기존 node ID (`tests/auto_trade/` 기준) | 이번 확인 내용 |
|---|---|
| `app/test_manage_campaign_execution.py::test_new_receipt_same_market_content_cannot_renew_unfilled_campaign_add` | 실제 journal commit 뒤 crash, 동일 시장 근거 새 receipt/reopen에서 ADD 없음. 실제 mark 변경에는 ADD 가능. 현재 소실 행동을 기대하는 기존 oracle입니다. |
| `app/test_manage_campaign_execution.py::test_filled_campaign_add_duplicate_and_reopened_dispatcher_do_not_repeat_cash` | 실제 filled ADD는 duplicate/reopen 시 경제 효과를 반복하지 않음. |
| `app/test_manage_add_execution.py::test_zero_fill_add_rung_stays_reavailable_partial_is_consumed` | zero-fill과 positive partial의 rung 소비 구분. |
| `app/test_manage_add_execution.py::test_add_execution_fill_below_target_fee_floor_is_atomically_abandoned` | 실제 fill 경제성 거부와 원자적 정리. |
| `app/test_manage_add_execution.py::test_add_book_after_reservation_expiry_is_atomically_abandoned` | book 수신이 reservation expiry 뒤이면 실제 ADD 거부/정리. |
| `infra/test_effect_store.py::test_resolving_expired_ready_add_atomically_releases_old_reservation` | 기존 expired READY attempt의 원자적 reservation 해제/ID 처리. |
| `infra/test_effect_store.py::test_ready_add_with_missing_expiry_never_mints_a_retry` | unknown expiry를 새 attempt로 해석하지 않음. |
| `infra/test_effect_store.py::test_claimed_and_filled_add_attempts_never_advance_retry_identity` | 살아 있는 claimed/positive fill의 attempt ID 유지. |
| `risk/test_exposure_target.py::test_deadband_preserves_reason_and_emergency_bypasses_it` | A5 scalar floor와 emergency bypass의 기존 순수 계약. |

첫 실행은 표의 앞 8개, 후속 실행은 첫 2개와 마지막 1개 node를 선택했습니다. 별도 pytest worker/process 병렬화를 사용하지 않았습니다. 후속 실행 명령은 다음과 같습니다.

```powershell
python -m pytest -o addopts= -q --tb=short --basetemp=.tmp/dx-cash-audit/floor-resume-current tests/auto_trade/app/test_manage_campaign_execution.py::test_new_receipt_same_market_content_cannot_renew_unfilled_campaign_add tests/auto_trade/app/test_manage_campaign_execution.py::test_filled_campaign_add_duplicate_and_reopened_dispatcher_do_not_repeat_cash tests/auto_trade/risk/test_exposure_target.py::test_deadband_preserves_reason_and_emergency_bypasses_it
```

**추가 CLAIMED crash probe — 기존 재개 primitive와 joint 누락을 구분**

[실행 출력](floor_resume_claimed_probe.txt) / [구조화 원문](floor_resume_claimed_probe.json). 위 real `campaign` fixture에서 `_fill_add`만 예외로 중단하여 실제 journal/prepare/claim을 남겼습니다. journal input의 **원 full ManageIntent**를 읽고, 1초 후 pipeline/journal을 다시 만들어 같은 evidence로 joint를 호출했습니다. 그 다음 비교군에서만 원 intent를 기존 `_execute_add`에 직접 전달했습니다. 논리 coid는 `mng-add:mngi-ed30ed187dfb3969ddd42c0c`입니다.

| 순서 | 실제 관찰 |
|---|---|
| 최초 crash | CLAIMED/PREPARED zero-fill, RESERVED risk=172.50000000000003. 원 created=12:06:00Z, 원 expires=12:11:00Z, reservation expires=12:06:05Z, journal quantity cap=.19993853007192205. |
| 12:06:01Z joint restart | `added=0`; claimed/예약 그대로, ADD fill 없음. |
| 원 intent 직접 재호출 1 | `False`; **exposure target revision changed** 검출, old attempt DENIED와 reservation RELEASED를 함께 기록. |
| 같은 원 intent 직접 재호출 2 | `True`; 기존 resolver의 `:attempt-1`, 실제 fresh 06/admission 뒤 ADD fill **.069 한 번**. 원 intent의 created/expires/ID/digest를 다시 발급하지 않음. |

직접 호출 대조군은 **기존 primitive가 도달 가능하다는 증거**입니다. joint 재개가 배선되었거나 현재 plural batch authorization을 대체해도 된다는 증거가 아닙니다. probe의 직접 재호출은 기존 개별 admission을 사용했고, 아래 제안은 반드시 현재 plural binding을 유지합니다. 이 probe가 모든 alias/root B/L 보존까지 검증한 것도 아닙니다.

**구체적 재개 계약 — 원 허락은 고정, 현재 dispatch 권한은 재검증**

1. **새 허락 소비 규칙을 유지합니다.** 새로운 E로 ADD를 journal commit할 때 근거를 소비하는 현재 규칙을 제거하지 않습니다. 별도로 원 결정의 `root/parent/version/rung`, full `ManageIntent`, evidence digest, 최초 journal revision/decision ID, 최초 requested quantity cap, original created/expires를 불변 원본으로 묶습니다. `last_evidence=None` 초기화나 fill까지 소비를 미루는 변경은 dispatch 전 중복 허락을 만듭니다.
2. **기존 journal에 미완료 origin 참조를 이어 저장합니다.** 제안 타입은 `CampaignAddOriginRef(root_id, origin_revision, origin_decision_id)`입니다. full intent는 이미 있는 원 snapshot의 input JSON에서 읽고 복제 outbox를 만들지 않습니다. 최신 journal snapshot에 unresolved 참조를 carry하여 이후 empty HOLD/새 target/reopen이 원본을 잊지 않게 합니다. canonical physical parent+rung당 미완료 origin은 하나이며 새 evidence도 그 origin과 병행한 같은 rung 허락을 만들지 않습니다. bounded 참조→기존 PK 조회를 사용하고 전체 journal JSON history를 매 tick 스캔하지 않습니다.
3. **읽기와 재승인을 분리합니다.** 제안 `journal.pending_add_origins(root_id, *, as_of)`는 sealed 원본/참조와 cutoff를 검증하는 read-only API입니다. 읽기에서 clock/receipt/TTL을 만들지 않습니다. typed 원본이 없는 legacy 상태는 unavailable입니다. 실제 effect attempt 상태는 기존 effect/binding reader로 판정하며 unknown은 미완료로 보존합니다. 최신 snapshot carry 변경은 기존 journal CAS/원 write clock/seal tx 규칙을 따릅니다.
4. **joint 배치 입력 전에 원 intent와 물리 상태를 복원합니다.** 현재 보호를 먼저 수행한 뒤, 원 normal producer가 이번 tick에 ADD를 내지 않아도 유효 origin을 현재 physical parent/frame과 연결합니다. `_PendingCampaignPlan`/`CampaignActionPlan`에 제안 optional origin reference와 dispatch 종류를 전달합니다. effect가 없는 원본 또는 알려진 zero-fill 해제 후 새 attempt는 원 intent를 **현재 plural allocation/06**에 넣습니다. 반면 이미 살아 있는 READY/CLAIMED attempt는 **기존 예약의 재개**입니다. 그 수량은 이미 I에 있으므로 추가 allocation/예약을 요구하거나 `delta.increase>0`를 재개 조건으로 삼으면 안 됩니다. 기존 `:526`의 fresh-increase 분기 및 dispatcher `:1897`의 positive binding 조건을 resume 경로와 구분해야 합니다. old evidence는 exact origin을 계속 실행할 때만 허용하며, 원본이 없는 same-E ADD는 계속 HOLD입니다. 현재 hard invalidation, parent/version drift, rung 소비는 우선합니다.
5. **현재 수량 상한을 다시 검사하되 원 허락을 키우지 않습니다.** 신규 주문은 최초 journal cap, 원 intent max quantity가 있으면 그 값, 현재 Q/I/R 여력, 현재 real 06/budget/cost 상한을 모두 만족해야 합니다. 원 intent payload를 수정해 새 ID를 만들지 않습니다. 현 `_execute_add` cap은 초과 승인에 대한 거부 guard이므로 그대로 fail-closed할 수 있습니다. 더 작은 재승인을 지원하려면 동일 fresh sizing 입력에서 상한을 반영해야 하며 승인 후 잘라서는 안 됩니다. 유효 origin 보존은 체결 보장이 아닙니다.
6. **현재 승인과 원 origin을 effect tx에서 결속합니다.** 제안 `campaign_dispatch_ref`는 origin reference와 현재 sealed campaign decision을 가리킵니다. 새로운 prepare는 `_execute_add`→기존 `prepare`→기존 target binding에서 원 root/parent/rung/intent digest/original cap·expiry와 current decision/target/**새 batch binding**을 **actual prepare tx 안에서** 검증합니다. 이미 준비된 attempt의 재개는 같은 provenance를 기존 `resume_entry_or_abandon` tx에서 확인하고, **원 order/reservation/target binding**의 현재 유효성을 검사합니다. 새 allocation을 중복 예약하거나 과거 order를 새 target으로 덮어쓰지 않습니다. 매 tick target revision이 바뀌는 현재 조건에서는 기존 target guard가 먼저 deny+release하고 이후 fresh attempt가 필요한 것이 정상입니다. 기존 order target binding에 참조를 보존하면 별도 예약/체결 journal이 필요 없습니다. 기존 normal `source_decision_id` attribution을 덮어쓰지 않으며, app의 사전 확인만으로 권한을 주장하지 않습니다.
7. **원 TTL과 완료 의미를 고정합니다.** 재개 때 created/expires를 갱신하지 않습니다. capture는 현재 intent의 `expires_at <= target.as_of`를 거부하고 risk는 `now > expires_at`를 거부하므로, 재개 허락 경계는 더 엄격한 기존 capture 쪽을 따르고 equality/+1μs를 검증합니다. 실제 positive partial/full fill은 rung/origin을 소비합니다. 남은 원 cap을 재충전하거나 같은 rung을 top-up하지 않고 보호만 복구합니다. root/parent/version의 실질 교체나 원 만료는 origin의 명시적 retired/expired 사유이며, 새 receipt만으로 되살리지 않습니다. B/L/cash/alias/root succession은 기존 physical source를 그대로 사용합니다.

**physical attempt별 처리 — 기존 수명 관리 재사용**

| 실제 상태 | 원 origin을 유지하는 처리 |
|---|---|
| effect 없음, 원본 유효 | 현재 plural target/binding+fresh 06을 통과한 뒤 원 논리 coid로 첫 prepare. journal origin은 추가 발급하지 않음. |
| READY/PREPARED, live reservation | 기존 attempt/예약 유지. unreproducible claim clock을 만들어 claim하지 않음. 기존 expiry/reaper 정책으로 정리한 뒤에만 다음 attempt 판단. 원 TTL 연장 없음. |
| CLAIMED/PREPARED zero-fill, 현재 target도 유효 | 기존 `resume_entry_or_abandon`의 live 권한 검사를 통과할 때 같은 attempt 재개. |
| CLAIMED/PREPARED zero-fill, 새 target revision으로 old binding 무효 | 기존 atomic deny+release. 이후 **다음 bounded tick**에 원 origin+fresh plural/06 승인으로 `:attempt-N`. old order의 target을 덮어쓰지 않음. |
| DENIED+PREPARED zero-fill, 해제 확인, 원본 아직 유효 | 기존 deterministic resolver 사용. DENIED라는 이름만 보고 모든 terminal projection을 retryable로 해석하지 않음. |
| positive partial/full fill | durable consumed rung 확인, 보호 복구만. 새 evidence/receipt/restart도 같은 rung 두 번째 fill을 허용하지 않음. |
| accepted passive/UNKNOWN, missing expiry, unsealed/future 원본 | 기존 reconciliation 또는 unavailable 유지. 추측으로 release/new attempt/new origin을 만들지 않음. |
| 원 intent 만료·무효화·parent/root 변경 | 원본 retired/expired 기록. 기존 물리 주문 정리는 effect lifecycle이 소유. 새 evidence가 필요하더라도 기존 rung/root 규칙을 우회하지 않음. |

최소 수정 후보는 `infra/trade_campaign_ledger.py`(origin 참조 carry/typed decode/read와 exact validator), `manage/models.py`·`manage/lifecycle.py`(fresh와 resume의 구분), `app/manage_execution.py`(joint 입력 복원/current binding/dispatch ref 전달), `infra/effect_store.py`·`infra/exposure_targets.py`(기존 prepare/resume/target-binding tx에 provenance 검사·보존)입니다. `manage/intent.py`의 identity/TTL 생성, risk reservation/attempt 알고리즘, 별도 ADD budget/outbox를 새로 만들 필요는 없습니다. 마지막 두 파일은 lead/K 소유 경계이므로 구현 시 공동 인터페이스를 먼저 고정해야 합니다. 이번 검토는 어느 파일도 수정하지 않았습니다.

**구현 후 의미 있는 oracle**

- 기존 `test_new_receipt_same_market_content_cannot_renew_unfilled_campaign_add`를 단순히 added=1로 바꾸지 않습니다. **유효 미실행 원본의 exactly-once resume**, **원본 없음/만료/retired에서 same-E 새 허락 금지**, **실제 새 E의 적법한 신규 허락**을 별도 fixture로 나눕니다. 첫 경우가 fill했다면 그 rung의 새 E positive control은 더 이상 유효하지 않습니다.
- crash 위치를 journal commit→prepare 전, prepare→claim 전, claim→fill 전, fill→보호 arm 전으로 나눕니다. 재시작과 두 writer 경합에서도 origin 1개, logical ID 1개, physical attempts의 단조 증가, positive fill 1회, 실제 보호량을 검사합니다. all-root commit-before-dispatch와 ADD-last 순서를 유지합니다.
- 새 receipt/frame/own quantity/target revision, empty HOLD, producer가 ADD를 다시 내지 않는 tick을 지나도 원 full intent·origin cap·TTL은 동일해야 합니다. 반대로 parent/version drift, hard exit, 원 만료/미봉인/future 원본은 current ADD를 허용하면 안 됩니다.
- 이미 I가 목표 차이를 채워 `delta.increase=0`인 CLAIMED 원본도 현재 target이 유효하면 같은 attempt를 재개할 수 있어야 합니다. 이때 새 allocation/예약은 없어야 합니다. target 변경 시 old attempt denial와 reservation release를 같은 tx에서 확인하고, 현재 승인 없이 새 attempt를 만들지 않습니다. 취소 요청/unknown 상태에서 위험 예약을 조기 반환하지 않으며, retry 중 두 예약을 겹쳐 쓰지 않습니다. TTL equality/+1μs와 missing-expiry를 포함합니다.
- real gate/06/effect/journal을 사용하여 root B/L·alias 소유·누적 fee/funding/PnL이 재개 자체로 초기화되지 않음을 확인합니다. partial fill은 소비 완료이며 잔여 cap top-up 금지입니다. 실제 경제 행 비교로 duplicate/rollback을 검증하고 SQL 가짜 수량이나 pure controller 결과만으로 성공을 선언하지 않습니다.
- source/commit/seal fault injection에서 원 committed source clock을 보존하고 false visibility를 금지합니다. 단순 reader, 이미 봉인된 recover, exact no-op retry의 clock/write 0을 검사합니다. 재개를 위해 과거 written_at을 현재 시각으로 바꾸지 않습니다.

두 보완안 모두 **미구현**입니다. 위 실행은 기존 행동과 재사용 가능한 primitive의 범위를 확인한 bounded 증거이며, 제안 코드의 독립 검수·전체 통합 검증을 대신하지 않습니다.
