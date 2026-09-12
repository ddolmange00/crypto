# DX00~DX09 실행 — 진행 중

대표님 명시 GOAL(2026-09-11): 중앙 `PLAN.md#desk-exposure-goal`의 DX00~DX09와 이월 작업을 의존성 순서로 구현·검증한다. 전체 완료가 아니다.

- 실행 소유: lead는 공통 모델·scan·관계/위험 통합, Bacon은 S12 읽기 전용 인수 후 공급자 parser/transport, Kierkegaard는 이월 inventory 후 source availability 영속성이다. native 하위 에이전트는 같은 모델 계열의 맥락 독립 역할이며 모델 독립 검수라고 부르지 않는다.
- 기준선: [bundle](session_20260911_desk_exposure_execution_bundle/)에 수정 전 코드·테스트·계획806파일의 SHA256와 ZIP, git dirty 목록, task_packet을 보존했다. DOCX SHA256 `92b533eae43b04127080abaaeb4813f3b19a3d57e95207d16c714b0cbb24f33d` 일치. 기존 사용자 변경과 S12 arm을 보존한다.
- PHASE→CHECKLIST→중앙 DX→모든 소유 DX 계획과 이전 인계를 읽고 bootstrap/task_packet 명령을 실행했다. 운영 위임은 `DESIGN_V2_REBUILD.md` §15.5를 대조했다. 새 키·구독 보유는 질문 pending이며 무료 입력·fixture·구현은 계속한다.
- [S12 인수](session_20260911_desk_exposure_execution_bundle/s12/results.md): 22:04 KST A PID33404 RUNNING·B 대기, 생성시각/command line/CPU·원장 진행 확인. 동결 arm329파일씩 유지, trial4·holdout0. 잠정 현금 대사 오차3.64e-12. 경제 판정 미완료, 중복 기동하지 않았다.
- [이월 코드 지도](session_20260911_desk_exposure_execution_bundle/carryover_inventory.md): S06/S10/S13~S18 실제 producer/consumer·잔여·가용 검증 명령. S16 기존 cron 오프셋과 S17 keepalive는 재구축 대상이 아니며 새 재무정책·M2~M4 판정은 별도 구현 대상이다.

## 구현 및 현재 검증

1. DX01 공통 `SourceMetricIdentity`/`SourceAvailability`/`eligible_for_decision`을 기존 observe/models.py에 추가했다. 시리즈/개정/수신·관측창/모델 대상창·coverage domain·계산 가능성과 신선도 분리. 수신 전 과거 접근·미래 실제 관측·미확인 모델 발행시점 제외, expiry 정각 stale, partial을 연속 차분에 자동 허용하지 않는다.
2. DX02 `MarketEvidenceState`와 순수 build 함수를 기존 observe models/market_view에 추가했다. H4 구조/H1 문맥/M15 setup/M5 trigger, signed ATR slope tanh와 반대 압력·원천 참조를 보존한다. 다수결·확률·새 주문 gate가 아니다. 같은 flow의 delta/CVD/slope를 독립 표본으로 중복 계산하지 않는다.
3. 기존 observation DB에 market_evidence_states를 추가하고 scan→snapshot registry에 동일 상태를 연결했다. 폴링과 frame ID는 새 근거가 아니며 상태변화만 append, CAS ancestry·post-COMMIT seal·cutoff·close/reopen을 검증한다. source store와 Desk/Scenario 후속 배선은 진행 중이다.
4. `.venv/Scripts/python.exe -m pytest -o addopts='' -q tests/auto_trade/observe/test_market_evidence.py tests/auto_trade/observe/test_source_availability_models.py tests/auto_trade/observe/test_market_view.py tests/auto_trade/infra/test_observation_snapshots.py tests/auto_trade/app/test_scan_observation_snapshot.py` → **118 passed in 2.84s**. 첫 실행117pass/1fail은 새 테이블 인덱스까지 기존 observation 인덱스와 같다고 검사한 assertion이었다. 원래 테이블의 index/trigger 보존 assertion 범위를 명시하고 다시 통과했다.

5. DX03 동시 가설을 기존 materializer/scenario store/scan에 연결했다. immutable episode 생성·TTL, continuation/countertrend/reversal/range의 중복 라벨, 독립 근거 그룹 합산과 무확률 weight, 만료/재생/CAS를 검사했다. ThesisPlan에는 동일 저장 market_state/evidence refs를 전달하며 기존 물리 주문 ID·TTL은 보존한다. 가설/물질화/store/scan **252 passed in 7.50s**, 실제 scan→registry→Thesis→durable 동일근거 추가 통합 **1 passed in 1.18s**. 지속 전제·물리 상태 전이 연결은 잔여다.
6. 기존 `/api/observe`의 extras에 `desk_market_decision.v1`을 연결했다. mode=ro·같은 cutoff로 저장 시장 상태/가설/원인 timeline을 조회하고 stale 상태와 현재 근거 일치 여부를 명시한다. 브라우저가 expiry 사건을 만들어 저장하지 않는다. Desk 새 조회+기존 방향/역사계열 **82 passed in 1.98s**. 후속 활성 inline UI 연결은 아래 12번으로 갱신했다.
7. DX04 `TradeCampaignSpec`/`InventoryLayerRef`와 `infra/trade_campaign_ledger.py`를 기존 effect_store의 prepare/fill/visibility transaction에 연결했다. 새 주문은 저장된 원 candidate의 thesis root를 사용하고 구 주문은 자동 소급 귀속하지 않는다. actual ENTRY/ADD는 한 부모를 보존하며 레이어별 체결 share만 추가한다. 부분청산은 실제 부모 평단 손익·비용·위험원금의 비례 귀속이고, 명시 레이어 선택도 실제 평단 회계를 바꾸지 않는다. first budget은 고정되며 새로운 위험 승인/잔여 상한 소비는 DX05에서 연결한다.
8. DX04 실제 scan→entry→ADD→partial close·원자 prepare 실패·중복 부분체결·postcommit 가시성·restart 테스트 **4 passed in 2.31s**; 관련 effect-store/ADD까지 **146 passed in 24.38s**. 선택청산 회계 추가 후 **147 passed in 55.14s**. 이후 DX05 소비자가 요구한 `PositionRisk.position_version`을 portfolio reducer의 실제 position row에서 공급했고 캠페인/management 회귀가 통과했다. 이 숫자는 이전 테스트와 중복이 있으므로 합산하지 않는다.
9. [독립 데이터 인과 검수](session_20260911_desk_exposure_execution_bundle/data_causality_review.md)의 R1: postcommit physical clock 역행이 과거 cutoff 노출을 추가하는 반례를 accepted S0로 수용했다. market/hypothesis/effect 공통 `visibility_clock`의 durable high-water fence로 교정했다. R2~R5(동일 수신 중복 revision, 만료 근거 활성, 구조 미확인 slope 오인, source revision/population 계보 소실)를 보완했다. R6의 원 반례는 수신/opinion ID만 바꿔 독립 setup을 입증하지 못했으므로 그대로 채택하지 않았다. 대신 실제 새 closed setup source identity로 다음 episode를 구분하고 기존 TTL·종료 이력을 보존하는 회귀를 추가했다.
10. `tests/auto_trade/infra/test_decision_causality.py`, `scenario/test_hypothesis_set.py`, `app/test_evidence_expiry.py`, `app/test_scan.py` → **52 tests pass**. 임시 검수 반례를 영구 테스트로 흡수했으며 crash/seal failure·과거 cutoff·restart+전체 수신 실패 중 expiry·동일 사건 중복0을 검증했다. `expire_market_evidence_state`는 새 가격 snapshot을 발명하지 않는다.
11. [provider/native 결과](session_20260911_desk_exposure_execution_bundle/provider_results.md): 공급자 mapper·고정 GET transport438개 및 native sink/catalog/bootstrap191개 fixture 통과 보고. lead는 `BinanceSourceCatalog.availability_for`를 실제 scan frame cutoff에 연결했다. 공용 store의 동일 point/다른 raw receipt 의미상 revision·bounded read 보완은 Bacon 후속 작업 중이다. 실제 유료 권한/수신 coverage는 미확인이다.
12. 활성 `shell.html`에 두 축/근거·반증/동시 가설/저장 timeline, 원천 표·독립 단위4영역·sparse heatmap·명시0/None·모바일 DOM 순서를 연결했다. 실제 캠페인 레이어는 정확한 선택 position_id로 표시한다. `desk_source_evidence.v1`/`desk_trade_campaigns.v1`은 원장을 읽기 전용 조회한다. Desk API/route **31 passed in 11.05s**; 기본 브라우저 탐색은 macro35ms·추가 ops fetch0·chart DOM 유지·중복 GET0·errors0이었다. rich fixture/5페이지×4폭 screenshot 검증은 진행 중이며 아직 통과로 표시하지 않는다.
13. DX05 순수 계약은 Kierkegaard가 작성·검증한223개를 인수했다. `ExposureTargetSet` 심볼/캠페인/부모 보존, 기존 R 환산, None/0 구분, 취소 경합/late fill, B 고정·L 비감소·entry→stop 위험이다. 실제 현금 사건 dedup/B·L persistence·prepare/claim/version/관리 연결은 lead 잔여다. S18 목표별 평가 함수/계보/오류예산 계약은 Kierkegaard가 이어서 구현 중이다.
14. rich fixture 브라우저 최종 run: **5페이지×1440/1920/375/320의20화면**, console/pageerror0·page horizontal overflow0·모바일 판단→가설→차트→반증 DOM 순서·null/0 heatmap 색 구분·키보드 칸 조회·같은 심볼2부모 선택/재조회 보존 통과. macro32ms·ops 추가GET0·chart DOM 유지·중복GET0. [실행 JSON](session_20260911_desk_exposure_execution_bundle/ui/navigation/navigation.json)·[fixture payload](session_20260911_desk_exposure_execution_bundle/ui/navigation/fixture_payloads.json)·[1440 관찰](session_20260911_desk_exposure_execution_bundle/ui/navigation/watch-1440.png)·[320 관찰](session_20260911_desk_exposure_execution_bundle/ui/navigation/watch-320.png). 최초 캡처는 보존된 스크롤 위치로 중간 화면이었으므로 위 실행에서 각 페이지 top을 명시해 교체했다. 참조 이미지·위 실제 PNG를 직접 열었다. fixture 가격 차트의 봉 부재·목표 노출 미연결·200% 및 실제 운영 화면 검증은 잔여다.
15. [실제 공개 probe](session_20260911_desk_exposure_execution_bundle/public_probe/result.json): 23:20:27~28 KST 코어5(BTC/ETH/BNB/SOL/XRP)의 premiumIndex/OI만 총10 GET,1.812초. 원문10+정규화30=40개 별도 receipt, current/usable30·raw unknown/unusable10. 별도 source.sqlite3에 원문/개정/seal을 저장했으며 runtime/S12는 읽거나 바꾸지 않았다. 로컬 wall clock이며 exchange offset sync를 하지 않은 단발 증거다. 장기 coverage·보존 기간·모든 native endpoint 성공으로 확대하지 않는다.
16. 공급 권한 [제한 inventory](session_20260911_desk_exposure_execution_bundle/public_probe/credential_inventory.json): process의 `COINGLASS_API_KEY`/`GLASSNODE_API_KEY`/`CRYPTOQUANT_API_KEY`와 repo `.env`/`00_auto_trade/.env`만 조사했다. 이 범위의 해당 키 값이 없었고 값은 출력/전송하지 않았다. 별칭/외부 secret manager·구독 보유/실제 entitlement는 미확인, 사용자 질문 pending이다. 23:15 자원 재확인 free RAM 약1.9GB/32GB이므로 추가 replay/Ollama를 기동하지 않았다.

17. DX05 확대 회귀 최초10실패/523통과에서 실제 부모 version을 누락한9개 fixture를 보완하고, effect 가시성 seal에서 새 사실이 없으면 clock high-water를 쓰지 않도록 수정했다. 새 seal은 동일 write fence 안에서 시계 역행 검증 후에만 commit된다. 같은 검증 명령 재실행 **533 passed in 91.27s**. [최초 실패](session_20260911_desk_exposure_execution_bundle/verification/risk_campaign_regression.txt)·[보완 결과](session_20260911_desk_exposure_execution_bundle/verification/risk_campaign_regression_after.txt).
18. DX05 캠페인 cash 사건을 기존 물리 fill 및 세 funding write transaction에 연결했다. 고유 cash event 순서로 `N=realized-fee+signed_funding`, `L=max(previousL,0,-N)`를 보존한다. 학습용 allocated fee/funding은 다시 더하지 않는다. 원천 지연·동일 정산 retry·수익 회복 후 L 유지·PIT·close/reopen 및 기존 funding/cash/clock 회귀 **46 passed in 8.34s**. [실행](session_20260911_desk_exposure_execution_bundle/verification/campaign_cash.txt). B/L 기반 승인 min-combine와 prepare/claim 통합은 아직 진행 중이다. Wegener가 cash/시계 독립 맥락 REFUTE를 수행한다.
19. S18 목표별 평가기를 기존 acceptance/replay 보고에 구현했다. 봉인 이전 loader 호출 금지·저장 시계·재개 직렬화·정확한20% 경계를 포함 **275개 검증**, AST오류0. [인수 문서](session_20260911_desk_exposure_execution_bundle/s18_evaluation.md). 전역 look 순번·다른 데이터 해시의 물리 평가창 중첩 검증 및 실제 경제평가는 잔여이며 최종 INCONCLUSIVE다. Kierkegaard는 DX05 공동 배분 목표의 실제 생산/영속 연결로 이동했다.

사용 스킬: agent-reach(Exa 검색·공식 API 재대조), impeccable(context 실행·기존 Desk/참조 이미지 적용·렌더 검수). source schema는 기존 계획의 필드를 재사용했고 임의 기능 OFF env를 추가하지 않았다. 전체 회귀·모델 독립 검수·운영 반영은 미완료다. `ollama list`에서 deepseek-r1:7b 설치는 확인했으나 기존 S12와 당시 낮은 가용 RAM을 고려해 아직 모델 검수를 실행하지 않았다. 설치 확인을 검수 수행으로 기록하지 않는다.

## 추가 검증과 열린 결함

- 공급자 semantic-equivalence/개정/원문 receipt 및 bounded history/native 조립 통합 **458 passed in 15.93s**. [실행](session_20260911_desk_exposure_execution_bundle/verification/source_integration_final.txt). Desk history는 최근361개 관측 그룹만 읽고360개 표시·truncation 여부를 보존한다.
- Desk 5화면×4폭 및 CSS200% 확대5화면, 실제 캔들 fixture48개·원천 모델2종·불규칙 시간/가격 gap·같은 심볼8부모/캠페인 선택을 추가했다. API **62 passed in22.58s**([실행](session_20260911_desk_exposure_execution_bundle/verification/desk_api_cash_after.txt)). 최초 명령은 존재하지 않는 test_desk_routes.py 때문에 수집0이었으며 실제 test_desk_route_contract.py/test_desk_journal_route.py로 바로잡았다. browser page error0·중복GET0·가로 overflow0·확대시 전체 kill/position 상태 유지, PNG 직접 확인. CSS 확대를 실제 브라우저 UI zoom 검증으로 확대하지 않는다.
- Wegener의 [독립 맥락 cash/시계 검수](session_20260911_desk_exposure_execution_bundle/cash_causality_review.md)는 C1 S0 실제 source-write clock 앞섬→seal 역행→후속사건 조기노출, C2 S1 늦은 전량청산의 펀딩 reversal 누락을 재현했다. lead가 effect 원천 시각 attestation 및 실제 cash correction을 적용했다. C2 양부호 반례 포함45개 통과, 기존 probe4실패는 market/hyp C1 보완 중2건·새 조기역행거부/실제 source clock 보존에 맞지 않는 probe2건이며 **C1 재검수 전 미종결**이다. [첫 보완 실행](session_20260911_desk_exposure_execution_bundle/verification/cash_causality_fix.txt). Wegener가 observation/scenario의 C1을 보완한다.
- 캠페인 실제 부모·잔여 원가→stop·EXIT-only 비용 reader는7개 검증([실행](session_20260911_desk_exposure_execution_bundle/verification/campaign_capacity_reader.txt)). 현재 순수 reader이며 prepare/claim 승인 통합 완료로 세지 않는다. Bacon은 같은 비용 helper/min-combine 연결, Kierkegaard는 공동 목표의 생산/저장/주문 결속을 구현 중이다.
- S12 23:47 KST 재확인: A PID33404 command/creation 일치, B 대기·완료파일 없음. 안정 복사본4개 quick_check ok, 원본 SQLite 연결0. 잠정 순현금9243.1240000978 USDT, 원천 cash 산식 잔차1.82e-12. 최종성과 PENDING/INCONCLUSIVE. [refresh 증거](session_20260911_desk_exposure_execution_bundle/s12/refresh_status_20260911_2347.json). 동결 실행은 수정·재시작하지 않았다.
- S06 가속 sidecar 추가 스폰은 환경의 agent thread limit으로 시작되지 않았다. 기존 3역할을 재사용해 이어갈 대상이며 작업 완료로 세지 않는다.

## 외부 근거

### 09-12 00시 이후 통합 중간 증거

- Wegener의 C1/C2 보완 재검수: 교정 probe15개·관련 effect162개 통과. observation/scenario301개 통과와 기존 startup clock-call assertion 1개 조정이 남았으며 해당 역할이 마무리한다. 새로운 prepare/claim 통합은 그 검수의 범위 밖이다. 원 반례와 실패 출력은 보존했다.
- `read_campaign_risk_capacity`는 실제 authority version·원천 visibility·물리 cash/stop·취소 대기 예약을 확인한다. 기존 ENTRY/ADD min-combine 연결과 `prepare→claim→resume→passive accept/reverify→taker fill`의 비용/목표 재검사를 구현 중이다. 승인 때 비용 계약을 고정하고, 실제 접수된 maker의 늦은 체결은 사실 기록 경로로 유지한다.
- 신규 원자 비용/예산/재시도 및 실제 maker 부분체결 테스트 **5 passed**([출력](session_20260911_desk_exposure_execution_bundle/verification/campaign_budget_atomic.txt)). 기존 직접 fixture의 두 번 taker 체결은 첫 부분체결에서 예약을 소비하는 실제 계약에 맞지 않아, 정식 LIMIT/접수/maker fee·지연 수신 fixture로 수정했다. 위험 원장에 이미 소비된 예약은 후속 taker 증가 권한을 주지 않는다.
- 첫 목표/캠페인 통합은 **101 passed, 3 failed**([출력](session_20260911_desk_exposure_execution_bundle/verification/exposure_campaign_integration_first.txt)). 하나는 읽기 fixture가 실제 portfolio version 대신 1을 넘긴 것으로 교정했고, 두 ADD 경로는 새 관리 intent의 공동 목표 배분 생산·결속 작업을 계속한다. 최신 전역 배분을 임의로 붙여 테스트만 통과시키지 않는다.
- Desk 목표 배분은 같은 읽기 전용 DB transaction에서 캠페인 cash와 함께 조회하며, 기록 당시 심볼/캠페인/정확한 부모별 보유·대기·희망·배분·총액/순액을 표시한다. 관련 API/회계 **71 passed, 2 deselected**([출력](session_20260911_desk_exposure_execution_bundle/verification/desk_target_cash.txt)); 제외2건은 위 ADD 통합이다. 새 ladder 포함 브라우저 회귀 통과, 오류0·중복GET0·부모별 배분 분리·25화면 유지([결과](session_20260911_desk_exposure_execution_bundle/ui/navigation/navigation.json)). 최종 CSS200% 운영 PNG도 직접 확인했다.
- S06은 새 스폰 대신 Wegener를 재사용해 초기색인/배치 가속 작업에 착수했다. 동결 S12와 자원 제약은 유지한다. 전체 DX/이월 완료 선언은 아직 하지 않는다.

공식 [Binance 시장 데이터](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data), [CoinGlass pair heatmap model1](https://docs.coinglass.com/reference/liquidation-heatmap), [Glassnode PIT](https://docs.glassnode.com/data/point-in-time-metrics)를 다시 열었다. CoinGlass sparse cells는 가격·시간 좌표의 모델 결과이며 실제 청산 체결로 합치지 않는다. 문서 접근은 실제 구독·API 응답 성공의 증거가 아니다.

## 2026-09-13 관리 통합 진행과 보완 검증

이 절은 위 중간 수치·미배선 상태를 아래 범위에서 갱신한다. DX00~DX09 및 이월 전체는 진행 중이다. 운영 배포·완전한 hedge 실행·전체 경제 평가 완료를 뜻하지 않는다.

- **루트·승인:** 동일 소유자의 scenario/thesis 별칭은 최초 B/L을 유지한다. 새로운 실제 closed setup은 이전 leg·주문·예약·현금이 완전히 종결된 시각 이후에만 다음 root를 연다. candidate의 실제 INSERT receipt와 COMMIT seal, legacy 별칭 누락, 주문 포기/예약 해제 시간을 보완했다. [별도 맥락 검수](session_20260911_desk_exposure_execution_bundle/root_causality_review.md)의 R1 S0·R2/R3 S1을 채택·보완했고 영구18+보존10 반례 **28 passed**다. 최초 실패·소스 ZIP을 유지한다. 현금 변동 없는 늦은 funding 확정의 root 순서는 추가 검증 중이다.
- **실제 통합:** 캠페인 ENTRY/ADD/원장·entry_service·관리 예산·opportunity gate·목표 저장·bootstrap 8개 suite **249 passed in 196.44s**([출력](session_20260911_desk_exposure_execution_bundle/verification/root_app_final_integration.txt)). 종전 ADD fixture 미정합은 해결했다. 기존554통과는 위 인과 수정 이전 결과이므로 최종 증거로 합산하지 않는다.
- **DX06 순수 판단:** Bacon의 기존 manage/models/lifecycle 확장과 Copernicus fixture155개, Fermat 보호/우선순위 REFUTE 보완 후 manage 전체 **1939 passed in 5.62s**([역할·API·출력](session_20260911_desk_exposure_execution_bundle/manage_campaign_results.md)). Q/I/R·취소 대기·동일 source·부모 합계·unknown·P0/P1·P2/P3를 포함한다. 주문 실행 없는 순수 계약이며 app 연결은 아직 진행 중이다.
- **기존 실행 개선:** `_evaluate_add_inputs`를 기존 최종 위험 평가가 직접 소비하도록 추출했다(90 passed). 여러 포지션의 정상 계획을 수집하되 기존 보호·청산·rung 취소를 먼저 끝내고 ADD를 실행한다. 실제 manage/ADD/캠페인 예산 suite **203 passed in 262.44s**([출력](session_20260911_desk_exposure_execution_bundle/verification/manage_protection_first.txt)). 이 결과는 공동 배분·영속 journal 후속 조립 전체를 검증한 수치가 아니다.
- **공동 배분 소비:** 최종 `_evaluate_add`/`_execute_add`는 캠페인 batch의 정확한 binding을 받아 새 개별 solve로 덮어쓰지 않는다. 실제 입력·잔여 예산·원 후보를 다시 검증하며 원 intent ID/digest를 수정하지 않는다. controller 요청 수량을 넘는 최종 승인도 prepare 전에 거부한다. **42 passed in 1.18s**([출력](session_20260911_desk_exposure_execution_bundle/verification/manage_batch_binding_after.txt)). 최초 새 fixture의 0.05R은 기존 최소 ADD 단위 미달이었으며, 검증을 완화하지 않고 유효한 2R fixture 및 실제 거부 사유 assertion으로 수정했다.
- **취소 시점:** `cancel_passive_order`의 최초 대기 latch도 기존 effect transition transaction에 source/visible receipt를 쓴다. `passive_cancel`의 첫 상태는 NULL→requested이며 기존 실행 trace의 ancestry를 보존한다. 취소 요청은 잔량·예약 해제가 아니다. 이후 기존 entry lane이 cancel_reason을 읽고 실제 tape/늦은 fill 보호/잔여 정산을 수행한다. 가시성·복구·clock 역행 rollback·변경 없는 재시도와 기존 cash clock 회귀 **56 passed in 8.31s**([출력](session_20260911_desk_exposure_execution_bundle/verification/cancel_request_visibility_after.txt)). 새 복구 fixture는 생성자만으로 seal된다고 가정했던 부분을 실제 writable recovery read로 교정했다.
- **S06:** 소스/테스트695파일을 고정한 임시 사본에서 native spawn과 실제 ENTRY/CLOSE·관리·현금 행을 포함한 구/신 동일성 **2 passed in 141.32s**. 실행 전후 파일 동일([고정 결과](session_20260911_desk_exposure_execution_bundle/s06_acceleration/frozen_oracle_result.json)). 최초 shared checkout 실행의 run_id 불일치는 동시 소스 변경 때문이었으며 assertion을 줄이지 않았다. 전체 역사 replay 가속률은 아직 미측정이다.
- **S16/DX07:** portfolio/risk-policy 두 GET은 동일 5초 census cache와 SQLite 읽기 transaction을 공유하며 응답은 deep copy다. 동시8조회1생산·경로 간 공유·응답 변이 격리·TTL 후 갱신 및 기존 route/jobs **57 passed in 15.81s**([출력](session_20260911_desk_exposure_execution_bundle/verification/s16_census_routes.txt)). latest trade-ops 1440/320 PNG를 직접 확인했다. CSS zoom200%는 실제 브라우저 메뉴 zoom 검증으로 확대하지 않는다.

역할은 lead=실행/루트/시점 통합, Bacon=순수 관리→영속 관리 journal, Kierkegaard=정확한 목표/공동 관리 batch, Wegener=인과 REFUTE·영구 반례→S12/S16 읽기 전용 증거다. 원래 S12 A/runner 네 process는 09-13 00:00 KST에도 같은 command/생성시각으로 실행 중이었다. 재기동·중복 실행하지 않았다. 현재 메모리 여유 약1.1GB/32GB로 추가 대형 replay·로컬 LLM은 시작하지 않았으며 모델 독립 승인으로 표현하지 않는다. 스킬은 이전에 읽은 agent-reach·impeccable을 유지했고 새 dependency·credential·외부 전송은 없다.

추가 소비자 검증에서 passive lifecycle/conflict 96개 중72개가 최초 acceptance 이전에 실패했다. actual probe는 `campaign_risk_unavailable`, candidate receipt1789226204초와 평가 cutoff1784203320초의 혼용을 확인했다([원문](session_20260911_desk_exposure_execution_bundle/verification/cancel_consumer_clock_probe.txt)). 공용 테스트 `_build`의 scenario/effect 가상 시계를 명시한 뒤 최초17건이 통과했고 다음 반례는 기존15.0 고정 승인 수량 가정이었다. campaign 비용 상한을 실제 소비하면 수량이 달라지므로 의미를 유지한 fixture 정합과 전체 소비자 재검증을 Wegener가 진행한다. 위56개 clock 회귀를 이 소비자 전체 통과로 확대하지 않는다. probe 종료 때 열려 있던 임시 SQLite의 자동 정리 실패도 원문에 남아 있다.

S16 [실제 정기 실행 감사](session_20260911_desk_exposure_execution_bundle/s16_control/results.md)는 최근24h crypto start/done/failed와 원천별 receipt를 대사했다. 정기 pickup은 확인했고 일부 생산 실패는 남았다. lead는 OI가 최신 가격보다1~2구간 늦은 상태에서 서로 다른 시간창을 비교하는 코드 반례를 고쳤다. 기존 freshness bound를 그대로 쓰며 모든 OI 시각에 대응하는 확정봉이 유일해야 한다. 방향 축53 passed/2.65s, 최종 상한 재사용 후3 passed/0.99s([최종](session_20260911_desk_exposure_execution_bundle/verification/s16_oi_alignment_final.txt)). 원 예약 ValueError의 직접 원인 및 배포 후 회복은 아직 미확인이다.

### 09-13 공동 관리 실제 조립

위 추가 검증 중이던 passive 소비자는 Wegener가 공용 가상 clock 및 실제 승인 수량 기준 fixture로 보완했다. 가격·부분체결·drift 경계 assertion은 유지했다. passive **96 passed/16.21s**, entry **113 passed/30.76s**이며 초기 실패와 전후 파일 해시는 [인수 증거](session_20260911_desk_exposure_execution_bundle/cancel_consumer_regression/results.md)에 보존했다.

현금 변동 없는 늦은 funding 완료도 root 종료 receipt에 포함했다. 완료 T+6보다 앞선 setup T+3 및 동시각 T+6은 기존 B/L, T+7만 새 root다. 신규14+기존18 **32 passed/9.49s**이며 당시 현금 행은 동일하다. journal 생성/원천 CAS/두 단계 공개/동일 입력 retry/실제 book 변경 뒤 recover까지 [역할 증거](session_20260911_desk_exposure_execution_bundle/manage_campaign_results.md)에 있다. lead 재실행 journal+root **85 passed/16.53s**([출력](session_20260911_desk_exposure_execution_bundle/verification/manage_journal_integration.txt)).

Kierkegaard의 공동 gate는 관리 요청별 selection key와 정확한 binding을 보존한다. 같은 scenario의 두 부모를 scenario ID 하나로 혼동하지 않는다. 기존 경제 순위·상관/heat/집중 제한은 유지하며 **192 passed/15.16s**([인수](session_20260911_desk_exposure_execution_bundle/exposure_targets_results.md)).

lead는 production bootstrap에 plural allocator와 같은 DB의 journal을 함께 주입했다. 모든 부모의 기존 보호 실행 후 정상 ADD 입력을 공동 배분하고, 모든 root의 판단을 먼저 저장한 뒤 취소/축소→ADD 순으로 기존 소비자에 전달한다. ADD는 실제 후보·부모/version·비용·예산을 다시 읽고 exact binding 및 요청 수량 상한을 확인한다. 취소 요청은 기존 maker coverage/late-fill 소비자에게 전달하며 예약을 임의 해제하지 않는다. 일반 캠페인 부분청산은 절대 Q/I/R 목표이므로 fraction-of-residual episode floor를 다시 적용하지 않는다. 현재 신규 통합 반례는 별도 QA가 작성·실행 중이다.

기존 관리/ADD **161 passed/309.85s**([출력](session_20260911_desk_exposure_execution_bundle/verification/manage_joint_wiring_after2.txt)), bootstrap **31 passed/51.53s**([출력](session_20260911_desk_exposure_execution_bundle/verification/manage_joint_bootstrap.txt)), pending/restart **41 passed/4.13s**([출력](session_20260911_desk_exposure_execution_bundle/verification/manage_cancel_exit_regression.txt)). 초기 조립 NameError와 기존 SimpleNamespace fixture의 optional field 접근 오류는 보완했다. 테스트 도중 다른 부분의 소스 수정도 있었으므로 이 수치를 최종 동결 전체 엔진 검증으로 표현하지 않는다.

새 목표가 이전 native 캠페인 부분청산을 취소할 때는 기존 fenced abandon transaction 안에서 최신 sealed journal의 정확한 취소 pair·target·parent/version·이전 일반 캠페인 decision provenance를 검증하도록 확장했다. 기존 PREPARED/zero-fill/READY|CLAIMED/close_position 제외 가드는 유지한다. 신규 성공·실패 반례는 아직 검증 중이다.

app/bootstrap AST 2파일 critical0/warning0이다. journal 포함 검사에는 future annotations 및 TYPE_CHECKING을 runtime load/중복 import로 해석한 critical3/warning16이 보고됐다. 원문 시그니처·지역 import와 `from __future__ import annotations`를 대조해 runtime import-after-use 오류 주장은 기각했다. 검사 출력을 숨기거나 코드 미관을 위해 import를 변경하지 않았다.

남은 직접 의존성: 실제 일반 T<Q producer와 목표 유지/철회 계약, 마지막 부모 청산 후 FLAT 상태 기록, 신규 취소/다부모/재시작 반례, hedge 관계, 학습 소비자 연결과 전체 DX/이월 평가. S12 원 실행은 변경하지 않았다. 현재 RAM 여유 약3.3GB로 대형 replay/로컬 7B 모델을 추가 시작하지 않았으며 모델 독립 검수는 미실행이다.

### 09-13 일반 축소 source·물리 종료 연결과 실행 반례

위 후속 중 일반 T<Q 생산/유지와 물리 FLAT은 실제 호출 경로까지 연결했다. 모든 DX/이월의 완료 선언은 아니다.

- **A1/A2/A6 보완:** [원 REFUTE](session_20260911_desk_exposure_execution_bundle/manage_campaign_refute.md)의 보호 directive 뒤 P1 차단을 제거했다. DENIED/TERMINAL projection을 executable I/R에서 제외하고 settled taker partial은 기존 pending schema의 in_flight=False를 따르되 maker/unknown은 유지한다. 취소는 주문 ID 단건 owner/action 조회를 사용하며 전체 체결 이력 읽기·source seal을 하지 않는다. SQLite authorizer로 fill 이력 읽기를 금지한 실제 조회·future/unsealed/no-write와 기존 pending/restart **44 passed/10.93s**([출력](session_20260911_desk_exposure_execution_bundle/verification/campaign_identity_pending.txt)).
- **실제 ULP 결함:** 0.078→0.0468 체결 후 같은 target이 7.105427357601002e-18 추가 청산을 만들던 [원 증거](session_20260911_desk_exposure_execution_bundle/manage_campaign_execution/dust-reduce-first.json)를 보존했다. 정상 Q/I/R 산술만 4 ULP로 정규화하고 긴급 잔량·실질적 16 ULP 차이는 남겼다. risk/controller **229 passed/0.69s**([출력](session_20260911_desk_exposure_execution_bundle/verification/campaign_roundoff.txt)). 경제 lot/비용 floor를 이 수치 보정으로 구현했다고 주장하지 않는다.
- **QA 실제 경로:** Wegener의 실제 임시 bootstrap ENTRY/보호·gate/06·journal·fill·취소·재개 검증 **21 passed/38.20s**, 실제 P0 fixture 교정 후 해당1 passed/2.77s. 최초 오류·현금 assertion·source 해시는 [전체 인수](session_20260911_desk_exposure_execution_bundle/manage_campaign_execution/results.md)에 보존했다. synthetic normal/market 입력과 실제 물리 writer를 구분했다. lead 후속 source 변경 이전 검증이다.
- **risk→store→gate:** Kierkegaard의 원본 ParentExposureDemand/ManageDecision 보존, 만료 T=None, source supersession/CAS/후봉인, 두 부모 중 첫 실제 ADD fill 뒤 두 번째 prepare, maker/taker pending 반례 **215 passed/24.71s**([인수](session_20260911_desk_exposure_execution_bundle/exposure_targets_results.md)). 기존 floor scalar가 없다는 최초 부재 주장은 원문 재독 후 철회·교정했다. 기존 source를 새 ADD로 해제하는 contract는 아직 미구현이며 자동 삭제하지 않는다.
- **원 판단 보존:** lead의 controller는 target에 보존된 원 reduction의 situation/priority/policy/잔여 stop을 유지하고 현재 parent/version/frame의 실제 delta를 제안한다. T=min(D,Q+I)×price를 벗어난 원승인 초과 축소를 거부한다. expired source·HOLD·자체 fill·P0/P1 우선권·원본 pair 반례 포함 **164 passed/0.86s**([출력](session_20260911_desk_exposure_execution_bundle/verification/campaign_desired_controller_after.txt)).
- **앱 실제 source 배선:** 기존 capped directive의 residual을 같은 read transaction의 실제 Q/I/원 source와 연결한다. P0/P1 및 보호 실행은 즉시, 일반 축소는 공동 target/journal 이후 기존 effect로 간다. 일반 partial D는 기존 runner-floor fill marker에 기록하여 fresh market에서도 재차 residual fraction으로 소모하지 않는다. SIGNAL_DECAY의 기존 절대 ratchet은 별도로 유지한다. 실제 정상 축소/강한 signal source/target commit→journal crash→HOLD 재개 **3 passed/5.09s**([출력](session_20260911_desk_exposure_execution_bundle/verification/campaign_desired_source_second.txt)). 첫2실패는 journal parent source 배선 전 protected skip이었으며 [원문](session_20260911_desk_exposure_execution_bundle/verification/campaign_desired_source_first.txt)을 보존했다.
- **순서·FLAT:** synthetic 정상 선출을 넣은 실제 run_once가 목표 공개 전 Q를 그대로 유지하고 공개 후 감소하는 **1 passed/2.04s**([출력](session_20260911_desk_exposure_execution_bundle/verification/campaign_normal_run_once_first.txt)). 마지막 실제 청산 뒤 빈 run_once·pipeline 재구성에서 FLAT 관측1건, outbox/target/cash 추가 변경0인 **1 passed/2.11s**([출력](session_20260911_desk_exposure_execution_bundle/verification/campaign_flat_app_first.txt)). physical FLAT은 별도 journal 관측이며 funding/root succession 권한을 만들지 않는다. pending/late-fill/봉인 경계의 journal 검수는 Bacon이 진행 중이다.

지정한 lead 변경파일의 `git diff --check`는 exit0(CRLF 안내만)이다. 위 통과 수치는 서로 중첩되므로 합산하지 않으며, 병렬 변경을 포함한 최종 소스 동결 전체 검증은 아직 미수행이다. 신규 선행 스킬/외부 dependency는 사용·설치하지 않았다. 역할=lead 통합/회귀, Bacon journal/물리 종료/취소 provenance, Kierkegaard source/gate→lead 변경 REFUTE, Wegener 실제 QA→lot·미실행 ADD 재개 계약 조사이며 동일 모델 계열이다.

S12 **01:37 KST 원 프로세스 조회**([출력](session_20260911_desk_exposure_execution_bundle/s12/process_status_20260913_0140.json)): 41884/17256 runner, 44228/33404 A와 원 생성시각을 유지한다. B/execution.json/experiment.json은 검사 범위에서 아직 생성되지 않았다. DB connection0, 중지/재시작0이며 RAM 여유 약2.6GB·disk139.4GB다. 경제 대사는 앞선00:13 사본 결과이며 이번 프로세스 확인으로 최신 경제 완료를 주장하지 않는다.

남은 직접 보완: lot/비용 floor 및 quantity grid, 미실행 ADD의 원 intent 재개, 새 ADD/leg의 명시적 축소 source 해제, 일반 source pending 취소 provenance, 상태 전이·hedge·Learn 연결과 전체 이월 평가. 발견은 중앙/소유 layer 계획에 흡수하며 새 master plan을 만들지 않는다.

### 09-13 수량 단위·공개 복구와 실행 권한 보완

Wegener의 A5는 기존 VenueBracket.quantize_quantity로 일반 부분축소만 하향 정렬하고, 그 canonical 수량을
plan→approval→order/projection까지 보존한다. 원 D는 불변이며 실제 잔량은 D 이상 D+1 step 미만이다.
P0/P1·보호·정상 full-close는 해당 floor 때문에 막지 않는다. 고정 수수료/회전 비용 문턱을 새로 만들지 않았다.
controller+intent **231 passed/0.62s**, 실제 앱 파일 **48 passed/69.67s**와 최초 fixture 실패·수정 증거는
[인계](session_20260911_desk_exposure_execution_bundle/manage_campaign_execution/a5_implementation.md)에 있다.
마지막 앱 검사 동안 ledger의 후속 R2 validator가 추가됐으므로 전체 소스 동결 검사로 표현하지 않는다.

Kierkegaard의 [REFUTE](session_20260911_desk_exposure_execution_bundle/manage_desired_refute.md)는 accepted S1 두 건이다.
R1은 target commit 후 seal 전 중단 시 strict source reader가 복구를 호출하지 않는 문제다. 기존 recover_latest를
gate capture와 app의 urgent/protection 이후 ordinary read 전에 연결했다. 원 D/available_at/expiry/written_at을
갱신하지 않고 실제 복구 시점에 공개한다. gate 관련 **53 passed/6.45s**
([출력](session_20260911_desk_exposure_execution_bundle/verification/gate_source_recovery.txt)), bootstrap
**31 passed/47.76s**([출력](session_20260911_desk_exposure_execution_bundle/verification/bootstrap_campaign_source_recovery.txt)).
bootstrap/gate AST 검사 scanned2, critical0/warning0이다. 실제 미봉인 source→재구성→HOLD 복구와 보호 선행은 위48개에 포함된다.

R2는 parent Q/version이 같아도 새로운 target/source 또는 exact WINDOW expiry 후 이전 일반 축소가 체결되는
실행 권한 경합이다. Bacon은 기존 order facts의 typed CampaignDispatchRef와 prepare/claim/resume/미실행 fill
트랜잭션 검증을 보완 중이며 lead는 동일 참조를 app의 기존 reduce/ADD prepare로 전달했다. PROTECT와 이미
accepted인 maker late fill은 새 일반 판단으로 재승인하지 않는다. 이 연결의 새 앱 회귀는 실행 중이며 아직 통과로
표시하지 않는다. 원 ADD intent 재개·명시적 source 해제·Learn 소비자와 이어서 검증한다.

후속 R2 앱 전체 **54 passed/119.32s**
([출력](session_20260911_desk_exposure_execution_bundle/verification/campaign_dispatch_app_after.txt)).
원 source successor/WINDOW exact expiry를 commit·prepare·fill 직전에 각각 삽입하고 실제 경제 행 불변을
검사한 8건은 **8 passed/10.86s**로 별도 확인했다. 최초 앱47/1 실패는 새 journal 이후 옛 미실행 taker를
체결시켜 parent 변경을 만들던 기존 fixture가 앞선 권한 검사에서 거부된 결과다. 이를 별도 반례로 분리해
거부된 fill의 현금/수량 불변과 이후 정당한 취소를 모두 확인했다. 새 반례의 최초3실패는 재획득 lease가
기존 fencing token을 바꾼 fixture와 단일 record 대신 실제 batch seam을 가로채야 했던 fixture 오류였고,
원 출력과 수정 후 출력은 verification/campaign_dispatch_races_*.txt에 보존했다. gate/app AST 오류·경고0,
지정 변경파일 diff check exit0(CRLF 안내만)이다.

K의 source-release 조사에서 미선택/배분0 부모의 기존 source가 다른 선택 부모까지 차단하는 경계를 재현했다.
source가 있는 탈락 열은 증분 projection에서 제외하고 기존 incumbent source 행으로 유지한다. 양의 선택 열의
명시적 source 해제 가드는 그대로다. 같은 solve/배분 identity·원 D/expiry·다른 부모 cap 보존 4반례와 기존 gate
3파일 **82 passed/6.69s**
([출력](session_20260911_desk_exposure_execution_bundle/verification/withheld_source_gate_final.txt)).
초기4실패는 실제 원 guard 재현, 변경 후 첫4실패는 테스트에서 별도 intent_bindings_json 열을 payload 내부라고
잘못 읽은 오류였으며 binding/source assertion을 유지해 수정했다. 명시적 재추가 해제 자체는 아직 구현 중이다.

S12 **02:30 KST** 원 프로세스4개의 생성시각과 실행을 다시 확인했다
([출력](session_20260911_desk_exposure_execution_bundle/s12/process_status_20260912_173022Z.json)).
A의 CPU 누적량은 증가했고 검사한 원 run 디렉터리에 execution.json/experiment.json은 아직 없다.
원 DB 접속·프로세스 중지0, RAM 여유 약4.4GiB·disk139.1GB다. 이 조회를 경제 평가 완료로 주장하지 않는다.

### 09-13 원본 ADD 재개·긴급 수량·캠페인 귀속 후속

U1은 full original intent·최초 cap/TTL·원 journal PK를 최신 행에 carry하고, HOLD에서도 미실행 원본만
같은 공동 승인에 다시 넣는다. 유효 CLAIMED는 새 publication 전에 동일 attempt로 재개하며,
stale CLAIMED는 기존 원자적 거절/예약 해제 후 다음 tick의 공동 승인을 사용한다. READY 만료는
기존 resolver가 예약을 해제하고 READY 이력을 보존한다. positive partial/full은 원 rung을 소비하며
동일 근거 새 허락·TTL 갱신·top-up을 만들지 않는다. 최종 06 거절은 동일 DB 선택 disposition에 기록하고
seal 실패 후 원 written_at을 보존해 실제 receipt를 복구한다.

관련 순수 관리·실제 앱·공동 배분을 한 명령으로 실행해 **2104 passed / 250.60s**였다.
([원문](session_20260911_desk_exposure_execution_bundle/verification/campaign_origin_lead_combined.txt)).
명령은 `.venv/Scripts/python.exe -m pytest tests/auto_trade/app/test_manage_campaign_execution.py
tests/auto_trade/manage tests/auto_trade/app/test_management_allocation_batch.py -q -o addopts= --tb=short`이다.
추가 READY 검증의 최초1실패는 예약 해제와 outbox DENIED를 혼동한 예상값이었다. 실제 resolver 계약을
확인해 원 READY/해제된 예약/다음 attempt를 assertion했고 **4 passed / 17.90s**로 재검증했다.

K의 accepted F3은 pending R을 미리 뺀 hard FULL cap과 실제 전체 청산 Q의 불일치였다.
urgent proposal은 실제 Q를 사용하고 기존 claim/fill 검사로 직렬화한다. F4는 양수 절대 D를 가진 canonical
partial이 legacy 비율 dust 규칙에 걸린 경계였으며 canonical에 양수 잔량 조건을 적용하고 legacy 규칙은 보존했다.
F5 typed origins를 SQL Row로 덮던 B 작성 중 충돌은 source_scenarios 분리로 수정했다.
K는 수정 후 **독립 25 tests + TTL 경합 probe 1**을 실행했다.
([원 반례·최신 판정](session_20260911_desk_exposure_execution_bundle/manage_desired_refute.md)).
이 역할은 같은 모델의 별도 맥락 검수이며 모델 독립 검수로 표현하지 않는다.

W는 기존 `learn/attribution.py`에 생애 실제 증가 fill의 deployed risk와 실제 현금 분자를 쓰는 캠페인 귀속을
추가해 **73 passed**를 확인했다. 기존 `daily_self_review.py` JSON/한글 절 연결은 **76 passed / 18.16s**였다.
전날 진입 분모·늦은 funding·과거 cutoff·실제 두 campaign의 부모 분리를 임시 SQLite에서 검증했다.
([소스·실제 출력·해시](session_20260911_desk_exposure_execution_bundle/manage_campaign_execution/a5_implementation.md)).
funding/order 완결 coverage와 fill별 배분 metadata는 producer 보완 전까지 미확인이며 완결 승률을 만들지 않는다.
Lead의 원 normal 결정→캠페인 선택→실제 체결 join은 구현 중이고 기존 25개 join 회귀만 통과한 상태다.
K는 명시적 source release를 기존 risk/gate/store에서 구현 중이다. DX06/DX08 전체·실제 경제 평가 완료 주장은 없다.
