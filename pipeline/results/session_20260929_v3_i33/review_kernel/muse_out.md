검수 완료. 파일 수정 없음(읽기 전용). 범위: `fcf8b893~1..816dd40e` 중 브리프 지정 경로 + 판단에 필요한 인접 계약(`crypto-campaign` 펀딩/예약/관리 행, `crypto-shadow` limit_policy, STRATEGY 정본). 테스트는 실행하지 않고 코드 판독으로만 판정 — 동적 수치(1,769회 등)의 원인 귀속은 추정으로 표시.

# Finding

**S3** · `rust/crypto-runtime/src/kernel/campaign/mod.rs:131-137` · funnel drop `MANAGE_INCREASE_BLOCKED`에 어떤 증가차단 사유(R7/R9/R10/R18/Kill)가 발화했는지 기록되지 않아 1,769회를 과차단 판정에 쓸 수 없음.
실패 시나리오: BTC 2024에서 해당 drop 1,769회 집계 → 사유별 분해 불가 → R7 래치 고착인지 DATA_GAP 장기 결손인지 EVENT_WINDOW인지 구분 불가 → 과차단 여부 판정 불가.
근거: `self.bump_drop("trigger", "MANAGE_INCREASE_BLOCKED")` 고정 문자열이며, 같은 스텝의 `decision.increase_blocks: BTreeSet<IncreaseBlock>` 내용은 drop에 포함되지 않음(`manage/mod.rs:212-214`는 `blocked_cards`에만 card_id를 넣음). `memo.pyramid_blocks`는 PYRAMID 경로별 사유를 기록하는데 BUILD 쪽은 없음. `ManageIntent` 전이(`manage/mod.rs:322-340`, rule+reason 기록)와 조인하면 추정 가능하나 funnel 라인 단독으로는 불가.

**S3** · `rust/crypto-runtime/src/kernel/funding.rs:29-31,122-138` · 뒤늦게 admitted된 `funding_1m` 행의 정산이 정산 시점 보유량이 아니라 승인 장벽 시점 보유량에 부과됨(문서화된 근사이나 반대급부 오기입 가능).
실패 시나리오: 08:00 정산 행이 12:00 장벽에 admitted → 10:00 개설 캠페인이 08:00에 보유량 0이었음에도 정산 부과 → 숏 수취(rate>0)인 경우 미보유 구간 펀딩이 수익으로 가산.
근거: `collect_due`는 `point.admitted_at > at`만으로 필터하고 `book_settlement`은 호출 시점 `state`의 보유량(`c.inventory()`)에 부과. `record_funding`(`rust/crypto-campaign/src/accounting/mod.rs:387-427`)은 수량 이력 없이 현 보유량으로 정산. 영향 규모는 펀딩 스케일(0.01%/8h급)상 미미 — 추정.

**S3** · `rust/crypto-runtime/src/kernel/campaign/effects/orders.rs:325-330` + `entry/pyramid.rs:143-153` · PYRAMID 주문의 T97 스윕 재계산이 진입 카드가 북을 떠난 뒤에는 재계산 대신 취소(`SweepGateFailed`)로 귀결됨(안전 방향이나 ①② 주문의 비대칭 소멸).
실패 시나리오: T ACCEPT→REPLAN 후 진입 카드가 북 이탈 → PYRAMID ① working 중 더 깊은 스윕 → `compute_sweep_replan`의 `lane.book().read_card(c.card_id).ok()??`가 None → `replace_on_sweep` None → `Cancel(SweepGateFailed)` → ① 소멸(재시도도 같은 이유로 불가한 동안). BUILD는 TTL 취소와 일치하나 PYRAMID는 `read_upstream_cancel`에서 TTL 면제(`orders.rs:325-330` `return None`)를 받는 것과 비대칭.
근거: `compute_sweep_replan:259-263` 카드 의존 vs `build_pyramid_candidate:123`의 스냅샷(`c.card`) 기반 설계. 증가 취소는 위험 감소 방향이라 S0/S1 아님.

# 결함 미발견 항목(확인 범위 한 줄)

- 룩어헤드/펀딩 시각: `funding.rs:87-119` due 규칙(admitted 장벽 이후만, grace 내 중복 제거, fallback 유지) + `symbol.rs:216-228` `read_mark_close_at(due.at)`가 정산 시점 이전 mark만 읽음 — 확인 범위: funding.rs 전역·symbol.rs mark 경로·step 호출순(`kernel/mod.rs:351-362` marks→펀딩→체결), 결함 미발견. grace는 `ContextPolicy::INITIAL` 단일 원천(컨텍스트 `step.rs:169,189` 동일)이라 이중 잣대 없음.
- KST 자정 평가mark: `kernel_stage/account.rs:235-249,330-364` 최종 확정 1m 종가(`available_at`=종가≤장벽)만 사용, 창시작 자정 0스텝 라인 포함 — 결함 미발견.
- 월 스트리밍 동등성: 단일 커널 연속 stepping(`kernel_stage/mod.rs:345-378`), KILL_CLEAR 단일 귀속(`mod.rs:198-211`), 해시 체인 연결(`kernel_run.rs:232-275`) — 한 번 실행과 동일 구조이며 `tests/kernel_stage.rs:130-188`이 Monthly==Whole==one-shot을 주장함(미실행, 코드 확인만) — 결함 미발견.
- 단일 위험증가 경로: PYRAMID는 `campaign/mod.rs:145-165`에서 BUILD와 같은 `candidates`→`approve_entries`(allocate→`reserve_pyramid`→`approve_risk_increase`, `approve.rs:151-207`)→`post_increase` 단일 경로, `reduce_only:false`는 증가만·감축은 `effects/mod.rs:95-118` 별도 무승인 reduce-only 경로 — 두 번째 주문 경로 없음, 결함 미발견.
- kill/감축 분리: kill 거부는 승인 시점 authority + working 증가 tick 취소(`limit_policy.rs:294-300`)에만, EXIT/REDUCE/TACTICAL effect·보호에는 kill 검사 없음 — 증가 차단이 감축을 막지 않음, 결함 미발견.
- SL no-retreat·reduce-only: 첫 체결 E_rt 유지·이후 체결 미반영(`booking.rs:7-11` 문서대로 구현), PROMOTE/S_close 상향만 ratchet 통과(`manage/mod.rs:343-387`), 보호 `reduce_only:true`(`booking.rs:227`) — 결함 미발견.
- 회계: 부호(롱 지불, fallback 양측 지불)·ceil/floor(`accounting/mod.rs:401-417` + `§5-2` 문서 일치), Wallet/Equity 항등식(`account.rs:148-153`·`campaign/mod.rs:58-98` sizing 스냅샷 `min(0,unrealized)` 차등은 문서화된 의도), κ는 지불분만(`funding.rs:155-160` `amount>0` 필터 + 체결 수수료) 이중차감 없음, fallback 조건(스위치 off·무커버리지·grid 미수신) — 결함 미발견.
- 정본 수치선: 층 한도 `add_risk_r 0.5×R_filled×0.5^(n-1)`·`max_adds 2`(`reservation/mod.rs:79-87`, `pyramid_limit.rs:132-144`, reserve 재검사 `152-169`), PYRAMID time box ①3/②1 sTF(`pyramid/mod.rs:82-94` 기본값→`pyramid.rs:253`→`WorkingOrder` 만료), NEUTRAL PROMOTE 전 PYRAMID 0(`pyramid_limit.rs:96-99` + reserve 재검사), R17 스냅샷/REPLAN(진입띠 기준·ACCEPT 뒤 T 기준·BLUE_SKY 무동작, `advance.rs:364-409`), ① flipped_zone REPLAN 이전 판독(`manage/mod.rs:272-282`) — 결함 미발견.
- 과차단 판정: `blocked_cards`는 당 스텝 결정의 `increase_blocks≠∅`인 카드에만·당 스텝에만 적용되고 PYRAMID 적격 탈락은 BUILD를 막지 않으며(분리된 `PyramidBlocksRead`), 차단 사유 집합(R7/R9/R10/R18…)은 정본의 증가차단 조건과 일치 — 코드상 과차단 아님. 1,769회는 분모(개설 캠페인 스텝 수)·사유 분해 없이 판정 불가 — 추정으로는 R7 래치 고착·이벤트윈도우·DATA_GAP 같은 지속성 차단의 누적 카운트일 가능성이 큼(위 S3의 사유 미기록 때문에 확정 불가).
- ladder 통계: ℓ_d 일자정(midnight 정확 일치 아니면 에러)·무거래일 포함·파산 −∞ 종료·풀 −∞ 전파(`ladder_daily.py:213-265,490-507`), PW2004+PPW2009 블록식(`291-336`, `D_SB=2ĝ(0)²`)·stationary 부트스트랩(`339-357`)·α 0.0125 하측 분위(`360-363`, B=7999·(B+1)α=100)·HAC-t 교차검증(`366-380`) — 결함 미발견.
- 결정성: 동일 입력→동일 `decision_hash` 구조(BTreeMap 순서·테이프 파생 ID·벽시계 미체인; `replay_determinism.rs`·`kernel_stage.rs`가 주장, 미실행) — 결함 미발견.

검수 중 해소된 오판 후보 1건: `orders.rs:233` `next.sweep_extreme = order.sweep_extreme`는 겉보기 no-op이나, `WorkingOrder::replace_on_sweep`이 내부 `sweep_basis`를 발화 스윕값으로 갱신(`limit_policy.rs:363-365`)하고 커널 필드는 발화값 그대로이므로 새 basis와 일치 — 버그 아님(바 업데이트는 `protection.rs:167-170`이 담당).
