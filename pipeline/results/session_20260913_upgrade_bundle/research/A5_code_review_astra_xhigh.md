대표님, **U0-b와 F1 모두 `fix-then-apply`입니다.** HEAD `901cf652` 기준으로 S0 두 건을 확인했습니다. 파일은 수정하지 않았습니다.

검증은 `python -B`와 `:memory:` SQLite로 수행했습니다. 기존 측정 테스트 15건은 저장 매체만 메모리로 바꿔 assertion을 실행했고, 평균단가 순수 테스트 6건도 통과했습니다. 전체 replay·운영 저장소·전체 dispatch 경로는 실행하지 않았습니다.

**Findings — S0 우선**

1. **[S0 · accepted · U0-b] 읽기 tolerance가 실제 미래 source까지 허용합니다.**  
   [trade_campaign_ledger.py:1162](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:1162)는 `source_cutoff/as_of`, `written_at`, `visible_at`의 최댓값 전체에 1ms tolerance를 적용합니다.

   실행한 반례:
   ```text
   decision_at=1000.0000
   source_cutoff=1000.0005, written_at=1000.0006, visible_at=1000.0007
   _available_at(...) = True
   ```
   `_dispatch_selection()`이 이 판정을 사용하고, [같은 파일:2736](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:2736)은 호출자의 cutoff를 미래 `snapshot.source_cutoff`로 전진시킵니다. 이후 source·bracket·intent 검사가 전진된 시각을 사용합니다. **실제 미래 기록과 합성 tie-break를 구분하지 못합니다.** Predicate 재현은 실행했고, 전체 dispatch 재현은 미실행입니다.

2. **[S0 · accepted · F1] T2 보충 관계가 walk-forward의 T1 검증에 들어갑니다.**  
   [calibration.py:2915](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:2915)는 T2 supplement를 적용하면서 반환 행의 availability는 원래 T1으로 유지합니다. [같은 파일:2847](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:2847)의 prefix 검증은 이 관계를 T1부터 사용합니다.

   **운영 기본 `minimum_cell_n_eff=100`에서도 재현했습니다.** 독립된 100쌍 각각에 `+90/90=+1R`, `−10/10=−1R`을 기록하고 T2에 쌍별 캠페인 관계를 추가했습니다.
   ```text
   T1: raw=0.0, n_eff=100, walk_forward=False
   T2: raw=0.8, n_eff=100, walk_forward=True
   T2 candidate: eligible=True, proposed_state=armed_tiered
   ```
   T1 직접 조회의 통계·digest·`lookup()`은 보존되지만, **“과거 모든 qualifying cut에서 유지됐다”는 증명이 미래 관계로 다시 쓰입니다.** Prefix마다 당시 관계를 조회해야 합니다.

3. **[S1 · accepted · U0-b] ADD disposition이 보정한 시각을 physical-clock fence에 기록합니다.**  
   [trade_campaign_ledger.py:2567](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:2567)에서 `written=max(raw,binding_floor)`로 바꾼 뒤, `:2577`이 그 값을 `attest_visibility_clock()`에 전달합니다. 복구·seal은 `:2606`에서 raw clock을 전달합니다.

   동일 순서의 메모리 fence probe:
   ```text
   raw=T, binding=T+1µs → durable HWM=T+1µs
   seal raw=T → ValueError: visibility clock regressed behind its durable observation
   ```
   실제 시계가 역행하지 않아도 실패합니다. **Fence에는 보정 전 raw, row에는 보정한 stamp를 사용해야 합니다.**

4. **[S1 · accepted · F1] 캠페인 admission이 pending 부모와 이미 기록된 표본을 완전히 다루지 않습니다.**  
   [calibration.py:1324](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1324), `:1438`은 `fill_ids=[]`를 미해결 부모에서 제외합니다. 하지만 생산자는 [trade_campaign_ledger.py:1123](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:1123)에 `order_coverage_complete`·`pending_order_ids`를 제공하며, calibration은 이를 읽지 않습니다.

   재현: 닫힌 P와 미체결 Q, `order_coverage_complete=False`, `pending_order_ids=["entry-q"]`를 제공해도 **P가 완결 campaign 표본으로 기록됩니다.** 취소 완료와 아직 대기 중인 주문을 구분해야 합니다.

   별도 재현: T1에 기록된 campaign P에 T2에서 열린 형제 또는 중복 소유 관계를 추가하면 신규 기록만 차단됩니다. [calibration.py:1765](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1765)는 기존 행의 현재 eligibility를 바꾸지 않아 **현재 통계에도 `grain=campaign, episode_count=1`이 남았습니다.** 과거 행 보존과 현재 시점 제외를 함께 표현할 admission 이력이 필요합니다.

5. **[S1 · accepted · F1] migration이 최신 DEMOTED 대신 늦게 삽입된 과거 ARMED를 선택합니다.**  
   [calibration.py:954](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:954)는 transition을 `ORDER BY id`로 읽고, `:1044`가 마지막 행을 최신으로 취급합니다. 정상 조회는 `observed_at DESC, id DESC`입니다.

   실행한 반례:
   ```text
   삽입순: ARMED@10:00 → DEMOTED@10:01 → 과거 ARMED@10:00:30
   migration 전 실제 최신: DEMOTED@10:01
   migration 후 선택: ARMED@10:00:30
   ```
   **재승인 없이 강등 상태를 되살립니다.** Migration의 최신 판정도 정상 reader와 같아야 합니다.

6. **[S1 · accepted: 과거 조회 의미 변경 / rejected: 원문 덮어쓰기 · F1] 재판정 시각이 과거 결정 시각으로 저장됩니다.**  
   [calibration.py:1083](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1083)은 v2 transition에 v1의 `observed_at`을 복사합니다. Migration receipt의 `migrated_at`은 reader의 visibility 조건에 연결되지 않습니다.

   재현: v1 `ARMED@10:00`을 12:00에 재판정하면 v2 `DEMOTED@10:00`이 추가되고, **10:01 조회가 그 DEMOTED를 반환합니다.** v1 원문은 보존됩니다. 현재 시점의 보수적 강등은 타당하지만, **재판정 사건과 과거 실제 결정은 별도 시각·계보로 조회돼야 합니다.**

7. **[S2 · accepted · U0-b] legacy receipt 첫 실패를 재시도하지 않습니다.**  
   [manage_execution.py:1733](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:1733)이 성공 전에 `_legacy_uncampaigned_logged`에 등록합니다. 기록 실패는 `:1751`에서 로그만 남기고, 이후 틱은 영수증 작성을 건너뜁니다. 첫 write만 실패시키면 재시작 전까지 durable disposition이 없습니다. 정적 확인이며 실패 주입은 미실행입니다.

   또한 `legacy_parents()`의 검사 범위 내 소비자는 테스트뿐입니다. Desk에 receipt가 표시된다는 보장은 없습니다.

8. **[S2 · accepted · F1] 동일 v2 proof의 payload 재기록이 중복과 stale 큐 선택을 만듭니다.**  
   `63404ec3^`도 이미 `calibration-model-v2`였습니다. [graduation_proposals.py:161](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/graduation_proposals.py:161)의 전체 payload hash에 두 필드가 추가되므로 digest namespace가 이를 분리해 주지 않습니다.

   실제 구 JSON의 hash로 저장한 뒤 동일 proof를 `record()`한 결과 **`True`, 저장 행 2개**였습니다. UI는 [desk_data.py:7612](C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:7612)에서 셀당 하나만 표시합니다. 그러나 reader의 [기록시각순 정렬](C:/Users/ddolm/orca/crypto/dashboard/crypto_reader.py:1872) 때문에 `A@T1 → B@T2 → 새 payload의 A를 T3에 재기록`하면 **과거 A가 B를 가립니다.**

   중복 촉발은 F1, 기록시각 우선 선택은 기존 동작입니다. **승인 우회는 rejected:** 현재 proof 재계산·digest 불일치 거절은 유지됩니다.

9. **[S2 · accepted · U0-b] 새 quantization oracle이 production의 경계 보정을 빠뜨렸습니다.**  
   [test_driver.py:2661](C:/Users/ddolm/orca/crypto/tests/auto_trade/replay/test_driver.py:2661)은 순수 Decimal floor입니다. [risk/models.py:794](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py:794)는 `1e-9 step` 이내의 부동소수점 오차를 복구합니다.

   실행 결과:
   ```text
   quantity=.0029999999999999996, step=.001
   새 oracle=.002 / production=.003
   ```
   새 `fill <= declared_quantity` assertion도 이 계약과 충돌합니다. `:2109`의 부족량 assertion은 step 상한을 독립 검증하지 않고 같은 oracle을 다시 참조합니다.

**질문별 나머지 판정**

- **Clock stamp:** `stamp_after_cutoff()`는 floor 함수가 아니라 Boolean 비교 함수입니다. 실제 `max(raw,evidence)` 쓰기는 stamp를 raw보다 앞당기지 않습니다. 문제는 finding 1처럼 **읽기가 실제 생성 전 시점에도 행을 허용한다는 것**입니다.
- **동일 stamp 충돌 — rejected:** 검사한 exposure/journal/runtime receipt의 UNIQUE는 identity·revision·digest 기준입니다. 동일 timestamp 자체가 UNIQUE 충돌을 만들지는 않습니다. 다만 정지된 raw clock에서 `+1µs` 누적 횟수에는 1ms 상한이 없습니다.
- **Legacy 재시작 중복 — rejected:** [exposure_targets.py:475](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/exposure_targets.py:475)의 부모 PK와 `:721`의 `ON CONFLICT DO NOTHING`으로 성공한 receipt 재기록은 no-op입니다.
- **Legacy ordinary reduction:** `manage_execution.py:2642`에서 직접 실행을 미루고 `:1754`에서 campaign plan을 제거하므로 **캠페인 관계가 없는 동안 영구 스킵이며 실행 예정인 deferred가 아닙니다.** Receipt 성공 시 부모 단위 기록은 있지만, 개별 reduction의 실행·재개 disposition은 아닙니다.
- **보호 lane 누락 — rejected:** P0/P1 긴급 실행과 보호 directive는 campaign skip 전에 실행됩니다(`manage_execution.py:2639`).
- **Legacy 위험 누락 — rejected, 정적 추적:** target allocation에서는 legacy owner를 제외하지만 실제 portfolio positions는 유지됩니다. [project_heat():69](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/heat.py:69)는 모든 positions와 활성 reservations를 합산합니다. Target gross/net을 전체 inventory로 해석하면 안 되지만, 검사한 sizing/risk 경로가 legacy를 0으로 취급하지는 않습니다.
- **Replay 변경 설명:** 30%·40% partial 두 oracle의 수량 변경은 optional partial의 venue-grid 정렬로 설명됩니다. **세 번째 post-exit oracle은 변경되지 않았습니다.** `playbook:`→`manage:`는 campaign 재수화 경로로 설명되며 `policy_version`·`source_decision` 계보는 보존됩니다. 검사한 `learn/`·분석 소비자에서 prefix 기반 09 splitter 오염은 확인하지 못했습니다. **라벨만으로 provenance 회귀 S2 확정은 uncertain**입니다.
- **Calibration T1 직접 조회 — rejected:** 정상 T2 relation backfill 후 `_statistics`, `_data_digest`, `lookup()` 모두 T1과 동일했습니다. 2개·100개 부모 분할의 episode 통계도 동일했습니다. 최초 fold에서 충돌 부모·열린 형제를 제공하면 전체 campaign 제외가 작동합니다. 이후 관계 변경은 finding 4의 예외입니다.
- **Supplement가 자기 row보다 이른 시각 — accepted:** 공개 fold를 역순 호출하면 생성할 수 있습니다(`calibration.py:1657`). 다만 base row 자체의 availability 필터 때문에 **base가 아직 없는 cut에서 supplement만 소비되는 가설은 rejected**입니다.
- **Exit review — rejected:** LONG basis `115`, mark `115`의 MFE/MAE=`0/0`을 확인했습니다. SHORT `4@200→reduce2→add2@260→protect1→add1@270`은 basis `[200,230,240]`이었습니다. basis 230·risk-price 10에서 mark 220은 `MFE=1, MAE=0`, mark 240은 `MFE=-1, MAE=1`입니다. Over-exit 후 ADD는 basis 130으로 정상 재시작합니다.
- **테스트 공백:** 기존 SHORT 테스트는 마지막 감소 후 ADD가 없어 마지막 차감 누락을 잡지 못합니다. Legacy proposal 테스트도 새 key를 유지한 채 필드만 삭제하므로 실제 구 key 재기록을 검증하지 않습니다.
- **Silent fallback/None:** 두 diff에서 새 `except: pass`는 확인하지 못했습니다. 새 legacy receipt 예외는 경고를 남기지만 재시도 문제가 있습니다. 검사한 소유자·campaign mapping에서는 `None` key 충돌을 확정하지 못했습니다.

잔존 엄격 시각 비교는 아래와 같습니다. `>`뿐 아니라 역방향 `<`와 SQL의 엄격 cutoff도 포함했습니다. **실제 미래 증거를 차단하는 경계가 많으므로 일괄 tolerance 확대 대상이 아닙니다.** 경로 기준은 `00_auto_trade/src/auto_trade/`입니다.

| 파일·경로 | HEAD 위치 |
|---|---|
| `infra/exposure_targets.py` | 315, 511–512, 570, 574, 591, 778, 918, 1399–1400 |
| `infra/trade_campaign_ledger.py` 관계·위험 원천 | 184/190/194, 245/253/265/286/315/328/343/369/402, 483–488/494–495/534–535/581/583 |
| 같은 파일 projection | 923/943/952/959/993, 1008–1009/1015/1025/1034–1035/1046/1048–1049/1097–1098/1114 |
| 같은 파일 management source | 1499/1517/1600/1630/1650/1683/1690/1764/1773/1866/1909 |
| 같은 파일 journal/cancellation | 2044/2072/2170, 2192/2195/2200/**2219/2226/2231**, 2480/2501–2502, **2874/2881/2903** |
| `infra/scenario_store.py` | 읽기 914/994/1161/1241; stamp 순서 967/974/1104/1114; write/seal **2145/2456/2526** |
| `infra/effect_store.py` 관련 PIT 소비자 | 2574/2582, 6194–6195, 7169, 7249/7275–7280, 8958/8972, 11344–11345/11353–11354/11396 |
| `app/opportunity_gate.py` | 증거시각 819/888/935/938; 853/955에는 보정 경로 존재 |
| `infra/visibility_clock.py` | 33: raw HWM 역행 거절 |

특히 `scenario_store.py:1314`는 보정한 write 대신 raw observation을 반환하고 `:2456`은 runtime event보다 이르면 거절합니다. **새 intent와 `event=T+1µs, raw=T` 조합의 잔존 실패 후보**입니다. 전체 `apply_leg_event` 재현은 미실행입니다.

Migration은 [bootstrap.py:1370](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/bootstrap.py:1370)의 store 생성 중 자동 실행됩니다. 각 proof의 **최상위 `data_as_of` 선택은 올바르지만 finding 2의 내부 walk-forward 문제는 별도**입니다. 메모리에서 derived row 작성 후 receipt 직전에 예외를 주입하자 **v1 metadata 유지·v2 proof 0·receipt 0**으로 롤백됐고, 성공 후 재오픈해도 receipt는 1개였습니다. 이는 논리적 원자성 검증이며 전원 차단 검증은 아닙니다.

146MB 운영 DB는 열지 않았습니다. 동일 셀·서로 다른 availability의 양수 표본, proof 1개·transition 1개에서 migration은 **250행 0.127초 / 500행 0.535초 / 1,000행 3.321초**였습니다. Prefix 통계 재계산 때문에 대략 이차적으로 증가하며 proof마다 반복됩니다. **10,000행/다수 proof면 분~시간대 가능성이 있는 추정**입니다. 파일 크기만으로 실제 비용을 산정할 수 없고, committed evidence가 0이면 재파생 loop는 건너뜁니다.

**Verify first — 10개**

1. 실제 source/write/seal이 cutoff보다 각각 +500/+600/+700µs인 journal의 dispatch/ref 소비를 거절합니다.
2. ADD disposition의 `raw=T, binding=T+1µs`에서 write→seal→재시작을 성공시키고 raw HWM을 보존합니다.
3. 신규 intent의 `runtime=T+1µs, raw=T`를 `apply_leg_event` 전체 경로로 검증합니다.
4. T2 relation backfill 전후 T1 조회 세 결과와 모든 walk-forward prefix의 PIT 결과를 함께 비교합니다.
5. 운영 floor 100에서 100쌍 반례가 미래 관계로 `False→True` 승격되지 않도록 검증합니다.
6. 취소 완료 미체결 부모와 pending 미체결 부모를 구분하고, 늦은 open/conflict의 현재 eligibility를 검증합니다.
7. Migration에 시각순과 삽입순이 다른 ARMED/DEMOTED 이력을 넣어 재승인 없는 부활을 차단합니다.
8. Migration 과거 상태 조회·중단 롤백·재오픈 receipt 멱등성과 실제 146MB 복제본 비용을 검증합니다.
9. Legacy receipt 첫 실패→다음 틱 재시도, 재시작 중복 방지, ordinary skip 표시·보호 실행·heat 포함을 검증합니다.
10. 구 proposal hash 재기록·stale 큐 선택, venue snap 경계, 마지막 SHORT 감소 후 ADD를 독립 oracle로 검증합니다.

**판정:** U0-b **fix-then-apply** — 미래 읽기와 ADD fence를 우선 수정해야 합니다. F1 **fix-then-apply** — walk-forward PIT·campaign admission·migration 최신 상태 선택을 먼저 수정해야 합니다. 평균단가 수정 자체는 **apply-now**입니다.