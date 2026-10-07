# 2026-10-07 매매 0회 설계 감사 — 지도·카드 생성·정렬·트리거

목표: v56 + MAJOR_REJECTION 1.0.9 CORE5 11일 기본 백테스트(`session_20261006_resident_completion_assets/major_core5_basic_backtest_v56_1_0_9_11d.json`)의 주문 0건이 전략 문제인지 설계·구현 문제인지 판정한다. 읽기 전용(코드 수정·커밋·기동 0). 검증 = 결과 JSON 집계, `crypto-runtime map dump`/`lsm dump`(BTC H1 2026-08-20~22, 복사본 바이너리), 코드·STRATEGY.md 대조(4개 read-only 감사).

## 퍼널 (11일 전수)
2597(이벤트×카드종류, 이벤트 1개 = 짝 2종) → NOT_ACTIVE 1478 · NOT_READY 74 · PACKAGE_INELIGIBLE 958 · ROOM_FAIL 54 · COST_FAIL 24 · PACKAGE_ROOM_FAIL 6 · DUP 1 → 카드 2. trigger 단계 PACKAGE_REVIEW_BLOCKED 1500은 카드 2장의 1분 반복 집계.

## 지도 실측 (BTC H1, 48 마감)
뷰 중앙값 30개, 현재가 ±5% 안 8개, 인접 간격 중앙값 1.03·A_s(A_s = H1 ATR ≈ 0.92%), 폭 중앙값 0.5·A_s, MAJOR 81%. 가격이 뷰 안에 있는 마감 22/49. map_bias DOWN · flow UP 48/48.

## 원인 (영향 순)
| # | 내용 | 구분 | 근거 |
|---|---|---|---|
| 1 | 패키지 1.0.7부터 `alignment = WITH`(또는 근거)를 regime·create·SCOUT·CONFIRMATION·build·pyramid 6곳에서 사실상 필수. 1.0.6은 `always = true` + grade MAJOR | 패키지가 스펙(STATE-01 `STRATEGY.md:498`, STATE-04 정렬 = 다이얼) 위반 | `MAJOR_REJECTION/1.0.9/bundle.toml:33,36,52,56,66,69`; 표본 regime 통과 38 = WITH TRUE 38 |
| 2 | WITH = 카드 방향 = map_bias(D1, 없으면 W1) ∧ 4H 같은 방향/RANGE. 방향 = EMA·기울기·스윙 3중 만장일치, 히스테리시스 없음 | 스펙 정의상 희소 + 스펙 요구 히스테리시스 미구현 | `crypto-map/src/alignment.rs:94-107`, `trend/mod.rs:185-216`, `STRATEGY.md:511` |
| 3 | 지도가 sTF 척도로 촘촘(1H 피벗 7일도 앵커 적격, 상위TF 레벨도 0.5·A_1H로 재작도) + 활성 = 최근접 blocking 1개 + T1 = 건너뛰기 금지 최근접 blocking | 스펙 자체(OBS-03/04 D-29, SC-CORE ①·T1) | `crypto-map/src/targets.rs:51-75,325-342`, `views.rs:304-311` |
| 4 | 손절 u = 구역폭 + 0.9·A(+스윕), 목표 = 최근접 다음 레벨(≈1·A), 기준가 = cap(hi+0.15·A) → 1.2R 구조적 불가 | 스펙 산식 + 구현의 cap 기준 선택 | `risk_geometry.rs:202-271`, `room_gate.rs:10-15,115` |
| 5 | 패키지 리뷰가 `net_room_r < min_room_r`면 카드 전체 entry 차단(TTL까지 좀비). 스펙은 단계 SKIPPED + 지정가 ≤ min(cap,p*) | 코드가 스펙 위반 | `book/package_review.rs:122-124`; `revise.rs:11-13` 주석과도 모순; `STRATEGY.md:632,716,763` |
| 6 | TRIGGERED 전이가 `stages`에서 SCOUT를 빼지 않아 `find_next_stage`가 계속 SCOUT 선택 → CONFIRMATION 미평가 | 코드 결함(이번 런 미발현) | `book/lifecycle.rs:224-238`, `kernel/campaign/entry/trigger.rs:161-198`; `STRATEGY.md:654,703` |
| 7 | 생성이 발생 시점 `event.view_id`로 활성 판정, 마감 시 재키잉된 뷰와 불일치 → NOT_ACTIVE 증가 | 코드 결함 | `book/create.rs:206-207` vs `revise.rs:38-42` |
| 8 | 스테이블코인 유효 48h < 공개 지연 30h + 주기 24h → 매일 6h STALE; optional 근거 Unknown이 any 안에서 False와 동일하게 거부 | 정책 불일치 / 술어층 불투명 | `liquidity_ctx.rs:45`, `python/src/crypto_etl/stablecoin_liquidity.py:47`, `bundle/program.rs:26-35` |
| 9 | room 검사 6회·문턱 2종(공통 0.8/1.0/1.2, 패키지 1.2), 진입까지 관문 약 24개, PACKAGE_INELIGIBLE·NO_GEOMETRY 라벨이 여러 원인 혼합 | 과설계 | 감사 4 표 |

롱/숏 부호·T1 방향 오류는 확인 범위(pairing·targets·room_gate·risk_geometry·intent)에서 없음.

## 미확인
카드 2장의 room 하락 원인(RevisionCause), NOT_ACTIVE 1478의 분해(비-blocking·가려짐·view_id), PACKAGE_INELIGIBLE 958의 범위 밖/등급/정렬 비중, 다른 심볼·시점 지도 밀도, 백테스트 활성 패키지 목록.

## 다음
설계 결정(앵커 = 상위TF 레벨인가, T1 건너뛰기, 손절 위치, 정렬 = 문인가 다이얼인가)은 대표님과 하나씩 확정. 5·6·7·8은 스펙과 무관한 결함이라 수정 대상이며, 현재 Codex가 같은 트리를 수정 중이므로 조율 후 진행.

# 2차 — 결함 수정(격리 worktree)·실험군 백테스트·레벨 조사 (02:15 KST)

대표님 지시 "고칠 거 고치고 자체 조사해서 결정사항 들고 와라". Codex가 같은 트리를 가동 중이라 작업 트리 전체를 임시 인덱스로 스냅샷(`46e719ac`, 미병합 전용)해 `C:/pt/wt_zero`에서 수정했다. 본 트리 변경 0. 패치 = `session_20261007_zero_trade_design_audit_assets/kernel_fixes.patch`(5파일 +31/−12, 02:15 기준 본 트리에 `git apply --check` 통과, 미적용).

## 수정 4건
1. `book/package_review.rs`: 리뷰 `entry_allowed`에서 `net_room_r ≥ min_room_r` 제거(무효화만 남김). room은 단계 게시가에서 p*·패키지 하한으로 재검사되고 실패 시 SKIPPED(STRATEGY.md:632·716·763).
2. `intent.rs`: p*가 논지선 I를 넘는 지정가는 SKIPPED(RoomGate) — 1번으로 p*가 실제로 쓰이게 되면서 필요한 하한.
3. `kernel/campaign/entry/trigger.rs`: TRIGGERED 카드는 미체결 SCOUT를 다음 단계로 고르지 않음(T68 취소와 정합, STRATEGY.md:654·703).
4. `book/create.rs`: 생성의 활성 판정·T1·중복키·카드 view_id를 트랙의 현재(재키잉 후) view_id로. 퍼널 기록은 원래 event.view_id 유지.
5. `liquidity_ctx.rs`: 스테이블코인 max_age 48h→54h(공개 지연 30h + 주기 24h 근거 주석).

엔진 버전 bump·114 번들 재컴파일·golden 갱신은 하지 않았다(통합 시 필요). 단위 시험: `cargo test -p crypto-scenario` 210 PASS/8 FAIL — 8건(bundle_candidates 2, recipe_packages 6)은 수정 전 스냅샷에서도 동일 실패(기존). 새 계약 전용 시험은 미작성.

## 백테스트 4개 군 (BURNED 2026-08-20..31, CORE5, `--single`, 요약 `backtest_arms_summary.json`)
| 군 | 카드 | 주문 의도/섀도우 주문 | 체결 | 캠페인 | 순손익 | 주요 탈락 |
|---|---|---|---|---|---|---|
| 수정 전 · 1.0.9(WITH 필수) | 2 | 0/0 | 0 | 0 | 0 | REVIEW_BLOCKED 1500 |
| 수정 후 · 1.0.9 | 2 | 1/1(취소) | 0 | 0 | 0 | trigger Expired 1318 |
| 수정 전 · 1.0.10(정렬 = 다이얼, 1.0.6 술어) | 26 | 4/4 | 2 | 1 | −$17.35 | REVIEW_BLOCKED 16142, PhaseNotEligible 2640, ROOM_FAIL 348 |
| 수정 후 · 1.0.10 | 26 | 6/6 | 2 | 1 | −$17.35 | Expired 24152, PhaseNotEligible 60, ROOM_FAIL 348 |

1.0.10은 worktree 안에서만 만든 실험 패키지(REJECTION·ACCEPTANCE)다. 수정 전 군은 기존 v56 결과(카드 2·REVIEW_BLOCKED 1500)를 재현했다. 체결 2건·캠페인 1개라 손익은 판단 불가(INCONCLUSIVE).

## 레벨 조사 (BURNED 2022-01..2025-12, BTC·ETH·SOL·XRP 1m, `level_study.py`·`confirm_study.py`)
- 첫 접촉 지정가 진입(`level_touch_study.txt`, HTF n=18,405 / 1H 포함 MIXED n=54,659): 1.5R 40%·2R 33%·3R 25% 승률 = 랜덤워크 1/(1+R). 모든 손절·목표 조합 순기대값 −0.03~−0.31R(수수료만큼 음수).
- 1H 반전봉 확인 진입(`level_confirm_study.txt`): HTF 1.5R 39.2%·MIXED 39.3%·무작위 40.8%. 레벨 + 반전봉만으로는 우위 0.
- 다음 레벨까지 거리(확인 진입 손절 기준): HTF 중앙값 1.65R(≥1.2R 61%), MIXED 0.45R(≥1.2R 17%). 지도 밀도가 room 실패의 직접 원인.
- 지도 덤프(11일): 레벨 간격은 TF와 무관하게 ≈1.0~1.2·A_sTF(BTC H1 0.87%, H4 1.77%). H4 MAJOR 92~97%.

## 2차 남은 결함·한계
- CONFIRMATION 시간상자(1 sTF봉)가 지나면 `trigger/mod.rs:219`가 매분 Expired를 내고, 그 단계를 은퇴시키는 경로가 없어 CONVICTION이 평가되지 않는다(SCOUT 고착과 같은 유형). Expired 24,152건은 카드 26장의 분 단위 반복. 미수정 — 시간상자 정책 결정과 함께.
- 1.0.10의 `PACKAGE_ENTRY_UNKNOWN` 540~600: SCOUT `when` 레시피 조건이 Unknown → 3값 논리상 차단.
- 수정 검증 수준: 리뷰 차단 제거 = 실행 확인(1500→0, 첫 OrderIntent), SCOUT 고착 = 부분 확인(PhaseNotEligible 2640→60), view_id = NOT_ACTIVE 14건 이동, 스테이블코인 = perf에서 축 OFF라 미실행.
- 레벨 조사 범위: 진입 정의 2종(첫 접촉 지정가, 1H 종가 반전 확인)만, 레벨 집합은 Python 재구성(HVN/POC 없음·피벗 k 상이), 보유 3일, 확인 진입은 실제로는 taker라 결과가 약간 더 음수. "레벨 매매 무의미"가 아니라 "이 두 진입 정의에는 정보가 없음"이다. 명세가 기대는 하위TF 트리거 구조·추세 맥락·관리/러너는 시험하지 않았다.
- 정리: worktree 4,168MB·바이너리 104MB·scratch 97MB 삭제. 공용 `C:/pt/target_wt` 12G→13G(유지). 스냅샷 커밋 `46e719ac`은 참조 없음(GC 대상, 패치는 자체 완결).

# 3차 — Codex 커밋 정리·engine v57 통합 (2026-10-07 오후)

대표님 "코덱스 작업 끝, 커밋 및 작업 끝까지". 결정 1~5는 "오케이"를 승인으로 읽고 진행한다. v57 = 커널 결함 4건 + 결정 5(CONFIRMATION 만료 은퇴) + 결정 4(정렬 = 다이얼, MAJOR_REJECTION/ACCEPTANCE 1.0.10 = 1.0.6 술어). 결정 1~3(지도 앵커·T1·손절)은 v58로 분리.

커밋 정리: 4e3302c3 지침 · 02ba37c1 커널/패키지/설정(Codex /goal 누적) · e74ba3af 데스크 · 871cc6f8 문서/세션. 제외(미커밋 보존): research/lab 캐시·연구 빌드 산출물(약 7.9GB), pipeline/scratch, 9월 결과물, GPTfeedback/, SCENARIO_FIRST_MASTER_SPEC.md, research/lab timeframes.py(09-29 별개 수정). `git config core.safecrlf false`를 실수로 설정했다가 즉시 `--unset`(이전 값 미확인, 기본값으로 복귀).

v57 변경: 결함 패치 5파일 + `trigger.rs` CONFIRMATION 시간상자(+1 sTF봉) 경과 시 단계 은퇴 → CONVICTION 평가, `book/snapshot/validate.rs` 복원 검증식에서 room 제거(리뷰 허가식과 일치), KERNEL_ENGINE_VERSION v57, bundle_cli 허용 v56, REFERENCE_A/B 0.48.0, MAJOR_* 1.0.10, draft 레지스트리 1.0.10, `shared_economics` 축 보호 시험을 축 선택 v57 임시 패키지로 고정.

검증: 11일 BURNED CORE5 `--single`(`v57_backtest_summary.json`) = 카드 26·주문 의도 7·체결 2·캠페인 1·순손익 −$17.35(INCONCLUSIVE). CONFIRMATION 만료 반복 24,152→1,250, CONVICTION 평가 시작(NoQualifyingEvent 20,351·BUILD_ZONE_NO_ROOM 3,061). `cargo test -p crypto-scenario -p crypto-runtime --no-fail-fast` = 585 PASS/48 FAIL → 같은 묶음을 커밋 HEAD(v56) worktree에서 실행해 대조: 새 실패 2건(위 두 수정으로 해소, 재실행 PASS), 나머지 46건은 v56에서도 실패(`v57_preexisting_red_tests.txt`; golden 2건은 refreeze가 v8에서 멈춤). 기준선 worktree는 data/ 부재로 lake 의존 시험이 추가 실패해 "v57이 고친 것" 목록은 무의미.

# 4차 — engine v58(결정 1~3)·상주 첫 실시간 도달·데스크 교체 (2026-10-07 오후)

## v57 상주 기동 (12:29~12:45 KST)
v56 상주 상태(원장·CP·Tape·readmodel 601MB)는 엔진 불일치로 복원 불가라 `data/runtime_v3_archive/v56_20261007/`로 이동(삭제 0). `--features live` 빌드 뒤 ctl native 24h 기동 PID 20688: fresh genesis(KILL_ENTRIES), BTC·ETH·SOL·XRP Ready, BNB D1 190<365 NOT_READY. 과거 27h를 따라잡아 1,664 cut·CP 6회·DECISION 단계(실시간) 도달 후 12:45 `malformed frame: confirmed bar correction requires reconstruction`로 종료(lifecycle `resident-665cbad1…json`), ctl stop으로 의사 해제.
원인 측정: 공개 `fapi/v1/klines` 직전 1분봉을 경계 +0.3~45 s에 10회×2심볼 표본 — 종가·거래량·체결 수가 +6 s까지 바뀌고 +7 s 이후 0회. REST 행을 수신 시각 ≥ open+60 s로 확정 처리해 미완 값이 먼저 들어가고 최종 값이 "정정"으로 판정됨. 교정: `live/normalize/rest.rs` 확정 여유 10 s(측정 최대 6 s + 4 s). 정정 거부 보호선은 유지.

## v58
- D-43 `crypto-map/src/blocking.rs`: 스윙·HVN blocking = TF ≥ max(sTF, D1), 부모 blocking도 D1 하한. 1H·4H 구조는 비-blocking 뷰로 지도에 남음.
- 접근 기원 극점(`targets.rs`): 확정 피벗이 blocking 뷰일 때만 정식 구역이 대체 — sTF 피벗 확정으로 거부형 T1이 사라지지 않게.
- D-44 `cards/policy.rs` emergency_m 0.5→0.1. 공통 정책 해시가 모든 번들에 들어가므로 `ScenarioPolicy::before_v58()`(0.5)로 v57 이하 번들을 검증 → 기존 118개 번들 바이트 불변, 신규 REFERENCE_A/B 0.49.0·MAJOR_* 1.0.11 컴파일.
- STRATEGY.md D-43·D-44·개정 이력·blocking 표·E 식·§12 행 갱신. draft 레지스트리 1.0.11.
- 지도 시험: FX-0918-A golden을 새 규칙으로 재고정(blocking 뷰 104·121·124·129, 이전 인접 T1 간격 0 → 1,308.225), T63~T66·T77·T41 D1 픽스처 + 1H 비-blocking 확인. `cargo test -p crypto-map` 전부 PASS.

11일 BURNED CORE5 `--single`(`v58_backtest_summary.json`): 카드 51·주문 의도 11·체결 11·캠페인 4(전부 청산)·실현 +$69.10·수수료 $4.97·순손익 +$64.88(원금 $10,000 기준 +0.65%). 표본 4캠페인이라 경제성 INCONCLUSIVE.

## 데스크 교체
`scripts/ops/crypto_surface.py --ensure/--teardown/--status`(repo crypto-surface.exe + :9113 listener만 소유로 인정, BELOW_NORMAL). Tailscale `:8446 → 127.0.0.1:9113`(tailnet 전용) — HTTP 200·WS 101 확인. orca/control 레지스트리(projects crypto 항목 health·dashboard 서비스·패널 readmodel 3종, surfaces, keepalive job)·DASHBOARDS.md 갱신, 커맨더 `/api/project?id=crypto` health ok. control 저장소에는 다른 작업의 미커밋 변경이 섞여 있어 커밋하지 않음. 구 Arm A 자동매매 토글·kill 버튼(9103)은 퇴역 대기(native kill/clear는 승인 사항).

## v58 시험
`cargo test -p crypto-map` 전부 PASS. `-p crypto-scenario -p crypto-runtime` 572 PASS/61 FAIL → v57 대비 새 실패 13건 중 9건 교정 후 PASS(지도 픽스처는 D1 멤버로, 설계 예제·book 픽스처는 `ScenarioPolicy::before_v58()`로 고정, 비상선 식 시험은 새 E=965, 동결 번들 재검증·레지스트리 복원·terminal 픽스처는 `ScenarioPolicy::for_engine`, i47 지문은 scenario 해시 1개만 명시 재기준). 남은 새 실패 4건(`v58_known_red_tests.txt` 포함 50건 목록):
- `r07a_grid` 2건: 09-30 사전 등록 격자·가설의 config hash가 v57 정책 기준. 등록일을 유지한 채 덮어쓰면 등록 위조라 고치지 않음 — 다음 연구 실행 때 EVID-00대로 새로 등록.
- `kernel_core5_capital` 2건: 원래 창의 BTC A SCOUT가 v58 기하(E 0.1·A)에서 QUEUE 부분 체결 대신 전량 체결(캠페인 열림·닫힘)되어 I46 부분 해제 회귀의 시나리오 자체가 사라짐. 정책 해시 때문에 시험만 0.5로 되돌릴 수 없음 — 새 창으로 픽스처 이전이 후속 과제.
ablation 배선 없는 `map.anchor_tf_floor` 정책 값은 추가했다가 제거(미배선 분기 금지, v57 규칙은 git 이력).

## v58 상주 실가동·데스크 연결 확인 (14:20 KST)
v57 상태(568MB)는 `data/runtime_v3_archive/v57_20261007/`로 이동 후 v58 fresh genesis 기동(ctl native, PID 25012, 13:52 KST, 24h). 과거 구간 따라잡기 뒤 14:07경 실시간 도달, 14:20까지 정상(readmodel as_of 지연 약 30~45 s, 12축 중 READY 8·EMPTY 3(카드·주문·캠페인)·UNSUPPORTED 1(replay 미게시)). v57이 실시간 직후 멈춘 봉 정정 오류는 재발하지 않음. 디버그 빌드라 CPU 약 1코어 상시 사용.
데스크(crypto-surface PID 39328, BELOW_NORMAL)는 Tailscale `https://node.tail9d635c.ts.net:8446`에서 실데이터 표시 확인(가격 5종·거시 지표·권한 `Entries e1`). 자동화 브라우저 탭은 hidden 상태라 앱이 의도적으로 그리기를 멈춰 첫 확인에서 LOADING으로 보였음(가시 탭에서는 정상).
신규 genesis 권한 = KILL_ENTRIES(epoch 1): 섀도우 신규 진입 0. 해제(kill-clear)는 대표님 승인 사항이라 하지 않음.

## v58 상주 2차 정지와 실시간 타이밍 교정 (15:01 KST)
v58 상주는 실시간 약 54분 뒤 15:01 `rollup sink: bar history: map replay: stream decision time must advance`로 정지(lifecycle `resident-b1812fae…json`, 1,800 cut). 원인은 오전 교정(REST 봉 확정 여유 10 s)이 기존 실시간 타이밍(REST 1분 폴링 +1 s, 컷 장벽 +3 s)과 충돌한 것: +1 s에 받은 직전 봉이 미확정으로 버려지고 다음 폴링은 1분 뒤라 모든 봉이 컷 뒤 LATE로 도착 → 실시간 첫 1시간 마감(15:00)에서 같은 마감이 두 번 처리됨. 교정: 확정 판정은 원래대로(+60 s), 대신 폴링을 +8 s(실측 최대 +6 s 변동 + 1 s)로 늦춰 첫 수신 값이 이미 최종이 되게 하고, 상주 전용 장벽 `LIVE_BARRIER` 12 s(재생 정체성의 `BarrierPolicy::INITIAL` 3 s는 불변). 남은 잠재 결함: sTF 마감 직전 봉이 LATE로 오면 같은 마감을 두 번 읽어 정지 — REST 장애 시 재현 가능, 후속 과제.
시험: `--features live` lib `live::` 66 PASS, live 통합 5묶음 중 `live_decision_session` 2건 실패는 HEAD에서도 동일(기존).

## 커맨더센터 제어 연결
`crypto-surface`에 읽기 전용 `/api/v1/control`(+ `/control/{bot|live|autotrade|kill}` 200/503) — 의사 파일 존재와 health 투영의 권한 모드만 읽음(아키텍처 순수성 시험 PASS). `scripts/ops/crypto_operator.py` = ctl 호출 후 적용 확인 대기: 봇 켜기/끄기(의사 ON/OFF), 자동매매 켜기/끄기(CLEAR / KILL_ENTRIES — 보유 포지션 보호·관리는 유지), 킬스위치 켜기/끄기(KILL_FLATTEN / 해제 시 CLEAR→ENTRIES 연속 기록으로 자동매매 꺼진 상태 복귀; 두 기록 사이에 컷이 끼면 한 컷 동안 CLEAR가 될 수 있음 — paper-shadow 영향). 킬스위치가 켜져 있으면 자동매매 켜기는 거부.
- 16:00 실시간 1시간 마감 통과 확인(16:03 PID 27692 생존, heartbeat 2 s). 커맨더센터(orca/control 미커밋): crypto 서비스 = 데스크·봇·자동매매·킬 4줄(`crypto_operator.py`), 구 kill(desk_api 9103) 제거, Arm A 수집 job 5개 퇴역, `crypto-native-keepalive` 추가, `crypto/dashboard` 보류 해제. 커맨더 `/api/project?id=crypto`에서 4줄 상태 확인(데스크 켜짐·봇 켜짐·자동매매 꺼짐·킬 꺼짐). 조작 경로는 `--dry-run`으로만 검증(대표님 조작 사항이라 실제 kill/clear 기록 0).
- 데스크 UI 재설계: 대표님 지적("데이터 나열·색감·눈 아픔") → 6화면 전체 목업 아티팩트 https://claude.ai/artifact/JtwoMyoLTpns1XDzzquRf1 (시작 화면 스크램블·레일 접힘 260 ms·화면 전환·시세 번쩍임·카운트업, 포지션 = 심볼·롱/숏·격리 레버리지·평단·현재가·수량/명목·ROE·손익·RR(현재/계획)·손절/목표·청산가). 승인 뒤 ui/desk에 구현.
