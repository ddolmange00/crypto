# 2026-10-12 지지·저항 위계 — 레벨 정지력 연구 · D-45 장애물 = 스윙 군집 · engine v59

목표: 정민님 10-07 지적("엔진 지도에 지지·저항 위계가 없어 봇이 매매를 못 한다", ±3% 안 차단 구역 7~14개·거의 전부 MAJOR)을 해결해, 다른 세션의 상주 작업이 끝나면 바로 연결할 수 있게 엔진 변경을 준비한다. 10-12 지시 "진행하자 … 전략파트 완벽하게 끝내서 바로 연결할 수 있게".

작업 위치: worktree `C:/pt/wt_hier`, 브랜치 `v3/map-hierarchy-v59`(기준 `466d92cf`). 본 트리 변경 0, 상주 봇·데스크 무접촉. 빌드 `CARGO_TARGET_DIR=C:/pt/target_wt`·`CARGO_BUILD_JOBS=2`, stockbot 빌드와 순차.

## 1. v58 기준선 — D-43 뒤에도 장애물이 촘촘하다

`crypto-runtime map dump`(11일 BURNED 2026-08-20~31, 복사 바이너리, 읽기 전용) → `density.py`. 표 = `session_20261012_map_hierarchy_assets/v58_density_baseline.txt`.

| H1 카드 | BTC | ETH | SOL | XRP |
|---|---|---|---|---|
| blocking 뷰(중앙값) | 29 | 26 | 29 | 24 |
| 현재가 ±5% 안 | 8.5 | 8 | 5 | 5 |
| blocking 중 MAJOR | 88% | 86% | 96% | 97% |
| 인접 blocking 간격 p25(A_s) | 0.26 | 0.15 | 0.15 | 0.08 |
| 다음 blocking까지 ≥ 1.2R(근사) | 42% | 42% | 51% | 24% |

D-43 이후 blocking = D1·W1 스윙(180/365일) + 전일·전주·전월 고/저/종가 9개 + D1 세션 HVN. 전일 고/저/종가가 매일 가격 근처에 3개씩 생긴다.

## 2. 레벨 정지력 연구 — 어떤 레벨 특성도 무작위 가격보다 더 막지 않는다

질문: 위계(강한 구간)를 무엇으로 정의하면 실제로 가격을 더 잘 막는가. 이전 데스크 시안(10-07, 1년 4H 매물대 + 일·주봉 스윙 군집, 점수 0.45·0.35·0.2)의 근거를 측정한다.

설계(`hier_study.py`):
- 창 = 원장 RES-V3-01(2021-08-01~2025-09-11)에서 B08(2025-03-27~10-01, STRATEGY D-34 "v3 사용 금지")을 뺀 구간. 2021-08~2022-08은 1년 매물대·lookback 준비, 사건은 **2022-08-01~2025-03-27**. VALIDATION·FINAL_LOCK·B08 봉은 읽지 않는다.
- 탐색 이력: 첫 실행(04:0x 이전)은 사건 끝을 RESEARCH 끝 2025-09-11로 잡아 B08 5.5개월이 들어갔다. 원장 확인 뒤 B08을 빼고 다시 돌린 결과가 아래이며 결론은 같다(첫 실행: 해소 13,130건, 무작위 48.7%, 클래스 lift −3.1~+1.2). 10-07 `level_study.py`(2022-01~2026-01)도 B08과 VAL-V3-01(2025-10~12)에 걸쳐 있었다.
- 레벨(엔진 정의와 같은 PIT): D1 스윙(k=5, 180일)·W1 스윙(k=2, 365일)·전일/전주/전월 고·저·종가(다음 기간 동안)·1년 4H 매물대 노드(D1 마감마다 재계산). 대조군 = 매일 D1 시가 ±3·A_D 균등 무작위 가격 6개.
- 사건: H1 종가가 레벨에서 ≥ 0.5·A_D 떨어져 무장한 뒤 H1 봉이 레벨에 닿으면 접촉. 결과는 1분봉 경로로 접촉 분부터 5일: 반전 쪽 REV·A_D 먼저 = HOLD, 반대쪽 BRK·A_D 먼저 = BREAK. A_D = 직전 D1 마감까지의 Wilder ATR14.
- 특성: 레벨 종류, ±0.3·A_D 안 레벨 종류 수(겹침), 1년 매물대 비중, 같은 가격대(0.4% 버킷) 과거 1년 접촉 이력, D1 EMA50 기준 추세 정렬.
- 대조: 같은 반·같은 방향(지지/저항)·같은 국면의 무작위 가격 HOLD율과의 차(lift). 전반(2022-08~2023-11-27)·후반(2023-11-27~2025-03-27) 분리.

결과(BTC·ETH·SOL·XRP, 해소 접촉 11,144건, 표 전체 = `stopping_power_tables.txt`):

| 레벨 종류(REV = BRK = 1.0·A_D) | n | HOLD | 무작위 대비 |
|---|---|---|---|
| 무작위 | 1,815 | 50.9% | — |
| D1 스윙 | 3,537 | 49.5% | −1.4 |
| W1 스윙 | 971 | 50.8% | −0.1 |
| 1년 매물대 노드 | 1,501 | 49.0% | −1.9 |
| 전일 고/저 | 982 | 49.2% | −1.7 |
| 전주 고/저 | 715 | 46.3% | −4.6 |
| 전월 고/저 | 386 | 45.3% | −5.6 |

(무작위 대비는 전체 평균 차. 무작위 HOLD의 95% 구간 ±2.3%p, 클래스별 ±1.6~5.1%p.)

- 같은 반·방향·국면 대조 lift: 어느 클래스도 두 반에서 모두 양(+)이 아니다. 후반은 대부분 음(D1 스윙 −3.5 ± 2.4, 1년 매물대 −3.9 ± 3.3, 전주 고/저 −7.3 ± 5.1, 전월 고/저 −9.2 ± 7.0).
- 겹침 수 1~4: 전반 −1.5~+1.1, 후반 −1.9~−5.4 — 겹칠수록 더 막는다는 근거 없음(4종 겹침 후반 −5.4 ± 2.4).
- 1년 매물대 비중 4분위: 최상위 분위 −5.5 ± 2.0(1.0·A_D), 0.3·A_D에서는 −0.6 — 매물대가 두꺼울수록 더 막는다는 근거 없음.
- 추세 정렬(지지 + 상승 국면 등): 정렬 +1 쪽 전반 −3.7·후반 −1.7, 역방향 −1 쪽 전반 +4.0·후반 −6.2 — 일관된 효과 없음.
- **과거 지지 이력**: 첫 측정에서 "과반 지지" +4.0 / "과반 이탈" −3.7로 두 반 모두 같은 부호가 나왔으나, 과거 접촉의 결과가 현재 접촉 시각 뒤에 확정되는 경우(같은 에피소드 겹침)를 넣은 **미래 정보 오염**이었다. 결과 확정 시각 < 현재 접촉으로 고친 뒤 효과 없음(과반 지지 전반 +0.3·후반 −4.3, 과반 이탈 −2.4·−2.3).
- 반응 폭 0.3·A_D에서도 같은 결론. 전일 고/저(−4.7 / −6.5)·전월 고/저(−5.7 / −6.3)는 두 반 모두 무작위보다 더 뚫리는 쪽(각 ±4~7) — **방향만, 증명 아님**(손절 사냥과 같은 방향).

결론: 이 표본·이 사건 정의에서 레벨은 반응을 예측하지 않는다. 10-07 진입 조사(첫 접촉 지정가·1H 반전봉 확인 = 무작위 승률)와 같은 결론이고, 10-07 알파 구조 조사("수익 원천은 레벨 반응이 아니라 검증된 기회의 순수익")와 맞는다. 따라서 시안의 매물대·점수 위계는 **기각**(측정된 정지력 0인 특성으로 게이트를 만들지 않는다). 1년 매물대 생산자 신설도 하지 않는다(비용 대비 측정 가치 0).

대조군 오염 점검(첫 실행 기준): 실제 레벨이 촘촘해 무작위 가격이 실제 레벨 근처에 떨어질 수 있다. ±0.3·A_D 안에 실제 레벨이 0개인 무작위 가격의 HOLD는 50.3%(n 342), 3종 이상 근처는 47.0% — 실제 레벨과 떨어진 무작위가 오히려 약간 더 막으므로, 대조군 오염이 레벨 효과를 가렸을 가능성은 낮다.

### 2-b. 시나리오 4종의 나머지 두 사건(`scen_study.py`, 표 = `scenario_event_tables.txt`)

같은 레벨·대조군·무장 규칙에서 접촉 뒤 6개 H1 봉 안에 한 사건을 판정한다. 결과는 사건 봉 종가에서 ±1.0·A_D 대칭(무작위 보행 50%).

| 사건(정민님 시나리오) | 정의 | 레벨 성공률 | 무작위 성공률 | 반별 lift |
|---|---|---|---|---|
| 수용(지지이탈·저항돌파) | 반대편으로 ≥ 0.25·A_D 마감 → 같은 방향 1·A_D 먼저 | 53.2% (n 2,700) | 55.4% | 전반 −6.7 · 후반 +2.0 (±2.7) |
| 스윕 후 회복(돌파실패) | 반대편 ≥ 0.25·A_D 찍고 원래 편으로 마감 → 되돌림 1·A_D 먼저 | 47.9% (n 1,776) | 48.2% | 전반 −4.3 · 후반 +1.7 (±3.3) |

- 수용 뒤 지속이 50%보다 약간 높고(+3~5%p, 추세 방향이면 55.5%) 회복 뒤 되돌림이 50%보다 약간 낮은 것은 레벨과 무관한 **움직임 지속**(짧은 모멘텀) 경향이다 — 무작위 가격에서 오히려 더 크다.
- 레벨 종류별 lift는 모두 95% 구간 안(최대 전월 종가 스윕 +22.2 ± 14.9, n 40).
- 결론: 반등·이탈·돌파·돌파실패 네 사건 모두 **레벨 자체의 우위는 측정되지 않는다**. 우위가 있다면 레벨이 아니라 트리거(하위 TF 체결 흐름)·국면·관리(러너 비대칭)에서 와야 한다.

한계: 사건 정의 3종·접촉 기준 H1·결과 기준 고정 ATR 배수. 하위 TF 트리거·관리·러너와 결합한 효과는 재지 않았다.

## 3. D-45 — 장애물은 트레이더가 긋는 구조로 줄인다

레벨이 막는 근거가 아니라면, 25개 blocking 뷰는 가격을 막지 못하면서 room 게이트·T1만 막는다(1.2R 미만 탈락 = v58 11일 ROOM_FAIL 347·BUILD_ZONE_NO_ROOM 2,700). 장애물 집합을 정민님 구조(장기 강한 구간 / 단기 레벨)에 맞춰 줄이는 규칙을 **밀도로** 골랐다(`rule_sim.py`, `map dump --members`, 뷰 판정을 v58 실제 플래그와 89~100% 재현).

| 규칙 | 내용 |
|---|---|
| V58 | 스윙·HVN TF ≥ D1 · 기간 레벨 D1 이상 · 부모 절 |
| R1 | W1 스윙 · 전월 고/저 |
| R2 | R1 + D1 이상 스윙 ≥ 2 |
| R3 | V58 − D1·W1 기간 레벨 − D1 세션 HVN |
| **R4 (채택)** | D1 이상 스윙 ≥ 2 또는 W1 스윙 1 (자기 멤버만) |

| H1 카드 11일 | 규칙 | blocking | ±3% 아래/위 | ±5% 아래/위 | 간격 p25(A_s) | ≥ 1.2R |
|---|---|---|---|---|---|---|
| BTC | V58 | 27 | 2/2 | 4/3 | 0.45 | 49% |
| BTC | R4 | 16 | 1/1 | 1/1 | 2.18 | 100% |
| ETH | V58 | 23 | 2/2 | 3/2 | 0.32 | 49% |
| ETH | R4 | 14 | 1/0 | 1/1 | 1.08 | 90% |
| SOL | V58 | 29 | 2/1 | 2/2 | 0.18 | 51% |
| SOL | R4 | 17 | 0/0 | 1/0 | 1.08 | 83% |
| XRP | V58 | 24 | 2/1 | 2/2 | 0.09 | 24% |
| XRP | R4 | 14 | 0/0 | 0/1 | 1.23 | 84% |

(4H 카드·전체 규칙 = `rule_density_v58_dump.txt`. ≥ 1.2R은 앵커 하단 − 0.1·A 손절·앵커 상단 진입 근사, 엔진의 트리거 극값 손절과 다르다 — 규칙 간 비교용.)

R4 채택 이유: R2와 밀도가 같고(BTC·SOL·XRP 동일), 기간 레벨을 넣지 않는다(정지력 연구에서 기간 고/저는 무작위보다 더 뚫리는 방향). 10-07 데스크 시안의 스윙 군집 절반(D1 가중 1·W1 가중 2, 구역 가중 ≥ 2)과 같은 정의다. 매물대 절반은 연구에서 기각.

구현(`crypto-map`):
- `policy.rs` `map.blocking_rule` = `BlockingRule::SwingCluster { min_htf_swings: 2 }`(D-45 기본) | `TfFloor`(v58 arm). 기본값은 직렬화하지 않아 config hash 불변 — 규칙 변경은 engine v59가 식별.
- `blocking.rs` `is_strong_swing_cluster` + `is_own_blocking` 분기. D-45는 blocking에 부모 절을 쓰지 않는다(부모 1층 구역은 다른 뷰·lookback 밖 멤버를 가져 자기 멤버가 장애물이 아닌 뷰를 다시 막는다). 등급은 부모 절 그대로.
- 기간 레벨·HVN·naked POC·1H/4H 스윙은 비-blocking 뷰로 지도에 남는다(LSM·관리·트리거 구조·데스크 참조선).
- `STRATEGY.md` D-45 행·개정 이력·blocking 판정표(v58 arm 행 포함). 발효 = engine v59, **병합·재기동은 정민님 승인 뒤**.

## 4. 시험

- `cargo test -p crypto-map`: 108 passed / 0 failed. 새 `views_blocking_d45.rs` 3건(단일 D1 = 아님, D1 2개 = 예, W1 = 예, 기간 고·HVN = 아님, blocking 부모 = blocking 아님·등급 MAJOR 유지, `TfFloor` arm = v58 표, H1·H4 군집 계수). FX-0918-A: v58 arm으로 기존 골든 그대로 검사 + D-45에서는 픽스처에 W1 피벗이 없고 D1 피벗 1개뿐이라 blocking 0(뷰·등급·위치 동일)을 명시. T63~T66·T77 목표 기하 시험은 `tf_floor()` 정책으로 고정(기하는 `view.blocking`만 읽는다).
- `cargo clippy -p crypto-map --all-targets -D warnings`: 통과.

## 5. 통합(v58 절차 그대로)

- `KERNEL_ENGINE_VERSION` v58 → **v59**(`replay/kernel_run.rs` 주석에 D-45·목표 대체 수정), `bundle_cli` 보관 허용에 v58 추가.
- 번들: `MAJOR_REJECTION`·`MAJOR_ACCEPTANCE` 1.0.12, `REFERENCE_A`·`REFERENCE_B` 0.50.0(직전 버전에서 `version`과 `engine_versions`·프리미티브 엔진 문자열만 바꾼 소스) → `bundle compile`이 새 4개만 written, 재실행 unchanged, `bundle verify` 전부 match(기존 번들 바이트 불변). `ScenarioPolicy`는 바뀌지 않아 `before_v59` 같은 정책 분기는 필요 없다.
- `config/v3/strategy_registry.major_draft.v1.toml` → 1.0.12 content/ir hash.
- 시험 고정 버전: `package_binding.rs`·`package_programs/{mod,limits}.rs`의 REFERENCE 0.49.0 → 0.50.0(현재 엔진 번들을 묶는 시험).
- 기준 동등성: 같은 코드에서 `blocking_rule = TfFloor`·엔진 문자열 v58로 만든 기준 바이너리의 `map dump`(BTC·XRP H1, ETH H4 11일)가 v58 바이너리와 **마감 줄 전부 동일**(요약 줄의 실행 시간 필드만 다름). 11일 백테스트도 10-07 v58 결과(카드 51·주문 11·체결 11·캠페인 4·순손익 +$64.88, 퍼널 전부)를 그대로 재현.
- 실제 v59 `map dump` 밀도 = §3 R4 시뮬레이션과 일치(예: BTC H1 blocking 16·간격 p25 2.18·≥ 1.2R 100%, ETH H1 14·1.08·90%).

## 6. 11일 백테스트(BURNED 2026-08-20~31, CORE5, `perf replay --single`)

| | v58 | v59(D-45, 목표 수정 전) |
|---|---|---|
| 카드 | 51 | 97 |
| 주문 의도 / 체결 | 11 / 11 | 17 / 7 |
| 캠페인 | 4 | 3 |
| 순손익 | +$64.88 | −$72.89 |
| ROOM_FAIL / BUILD_ZONE_NO_ROOM | 347 / 2,700 | 111 / 0 |
| NOT_ACTIVE | 1,561 | 2,030 |
| LevelEvent | 3,217 | 3,217 |

- 막힘(room·건설 구역)은 풀리고 카드가 거의 두 배. 앵커가 줄어 NOT_ACTIVE는 늘었다. LSM 사건 수 동일(LSM은 blocking과 무관하게 모든 뷰 추적).
- `trigger:NO_GEOMETRY` 6,114 → 53,608은 오류가 아니다 — 접근 단계 카드가 아직 TOUCH 전이라 동결 기하가 없을 때 매분 세는 사유(`CardContext::from_book`). 지정가 17건 중 11건은 미체결 만료.
- 캠페인 3~4개라 손익은 판정 불가(INCONCLUSIVE).

## 7. 발견·수정한 결함 — 임시 T1 캠페인의 익절이 앵커 가격에 걸림

v59 1개월 시험 실행(RESEARCH 2025-06, CORE4)에서 ETH H4 RF 숏이 2,685.89에 진입하고 2분 뒤 `TACTICAL_TP`로 2,734.64(진입가 위)에 되사 −$8.53을 기록했다.

원인: `entry/sizing.rs::build_target_pin`은 T1이 뷰일 때만 관리 목표 핀을 만든다. SB·RF 카드의 T1이 접근 기원 극점(임시 구역, OBS-04)이면 핀이 없고, `manage/input.rs::build_target_facts`·`advance.rs::target_zone`·`facts.rs::target_near`가 **진입 앵커 구역**(`c.geometry`)을 목표로 대신 썼다. 반등형 카드의 앵커는 손절 쪽에 있으므로, 첫 체결의 `RestTactical`이 앵커 근처 가장자리에 post-only 익절을 걸었고 섀도우 체결 모형(`protection.rs::apply_tactical_fills`, 지정가 관통 = 지정가 체결)이 즉시 손실 체결했다. 같은 대체값이 피라미드 여지·R12 `t_near`·열화 여지 재검사에도 들어갔다. v58에도 있던 경로이나, D-45로 막는 뷰가 줄면 임시 T1이 이기는 경우가 늘어 드러났다.

수정(`manage/facts.rs::read_target_band`): 핀이 없으면 카드의 T1 — 접근 기원 구역, 그 외에는 `T1_near` 한 점 — 을 목표로 쓰고 앵커는 쓰지 않는다. 세 곳이 이 헬퍼 하나를 읽는다. 스냅샷 스키마 불변. 회귀 시험 `package_programs/take_profit.rs::provisional_t1_tactical_take_profit_rests_at_t1_not_at_the_entry_anchor`(SB 카드, 목표 핀 없음 + T1 = 임시 구역 [110, 111] → TACTICAL 110.1·체결·러너 보호가 뷰 목표와 동일).

남는 위험(미수정): 섀도우 체결 모형은 시장가보다 불리한 쪽에 놓인 post-only TACTICAL을 거부하지 않고 지정가로 체결한다(실거래 post-only는 거부). 목표 수정 뒤에도 진입 체결 전에 가격이 T1을 이미 지나간 경우에 남는다. 체결 모형 소유 계약(§8)이라 이번 범위에서 고치지 않고 기록한다.

## 8. 백테스트 가능 구간(정민님 질문 "5년 이상 돌리지?")

잠금을 바꾸지 않는 한 5년은 불가다.
- 레이크 바이낸스 선물 1분봉 시작 = 2021-08-01(4심볼 공통). 그 이전 ETH·SOL·XRP perp는 FINAL_LOCK(HF1-PERP), BNB는 2026-03-28까지 FINAL_LOCK.
- 지도 준비: D1 365봉 → 2022-08부터, MO1 24봉 → 2023-08 이전은 MAJOR 등급 한 단계 강등(`map.mo1 = MISSING`).
- VAL-V3-01(2025-10-01~2026-05-14) = 성과 산출 실행 금지. B08(2025-03-27~10-01) = D-34 v3 사용 금지.
- 쓸 수 있는 구간 = **2022-08-01~2025-03-27(약 2.65년)** + 노출된 최근 BURNED **2026-05-15~2026-10-10(약 5개월)**, CORE4(BNB는 D1 이력 부족으로 NOT_READY). 장기 A/B는 이 두 구간을 같은 3개월 구간으로 나눠 기준(v58 규칙 + 목표 수정)·v59를 메모리 상한 2.5GB로 하나씩 돌린다(`long_ab.sh`·`aggregate_long.py`). 25개월 단일 실행은 프로세스 메모리가 10분 만에 4~5GB로 커져 중단했다(03:47~03:51, 호스트 가용 87MB까지 하락 — stockbot 작업 피해 없음 확인).

## 9. 정민님 결정 사항(초안)

1. **수익 원천 방향**: 측정상 레벨 자체는 반응을 예측하지 않는다(§2). 지도는 장애물·목표·손절 위치를 정하는 좌표로 쓰고, 우위는 하위 TF 트리거·국면·관리(러너 비대칭)에서 찾아야 한다 — 10-07 알파 구조 조사 결론과 같다. 다음 연구 축을 무엇으로 할지.
2. **room 게이트·T1 의미(SC-CORE)**: "다음 장애물까지 1.2R"과 "T1 = 가장 가까운 blocking"은 막지 않는 레벨에 대한 제약이었다. D-45로 완화됐지만 스펙 문장은 그대로다. 목표를 레벨 대신 측정 이동·러너로 둘지 — 제안만, 이번에 바꾸지 않음.
3. **blocking 규칙**: R4(D-45) 채택 여부. 대안 R1·R2·R3 밀도표는 §3.
4. **기간 고/저**: 무작위보다 더 뚫리는 방향(손절 사냥과 같은 방향, 증명 아님). 앵커가 아니라 스윕 트리거 맥락으로 쓸지 — 방향만.
5. **임시 T1 캠페인 관리 범위**: D-45에서는 뷰 T1이 멀어 SB·RF 카드는 접근 기원 구역이 T1이 되는 경우가 많을 것으로 본다(미측정). 그런 캠페인은 LSM T 사건(REJECT·ACCEPT)이 없어 PROMOTE·PYRAMID ①이 열리지 않고, TACTICAL 익절과 손절·트레일로만 관리된다. 목표 핀이 없으니 `REPLAN`(`manage/changes.rs`, `target.view_id` 필요)도 일어나지 않아, 진입 뒤 임시 구역 사이에 새 blocking 뷰가 생기면 카드는 REVISED되지만 열린 캠페인은 계속 접근 기원 구역을 목표로 관리한다. 연결 전에 알고 계셔야 할 관리 범위 변화(이번에 바꾸지 않음).
6. **섀도우 체결 모형의 post-only 처리**(§7 남는 위험): 이미 교차한 post-only TACTICAL을 지정가로 체결한다. 소유 = crypto-shadow. 고칠지.
7. **연결 순서**: worktree `C:/pt/wt_hier` 브랜치 `v3/map-hierarchy-v59`(미커밋) → 커밋 → 본 트리 병합 → 상주 재기동(engine v59라 새 genesis). 다른 세션의 상주 작업(Tape 원본 삭제 확인·기존 실패 시험 정리)과 순서 조율 필요.

범위 밖(이번에 하지 않음): 추세 방향 히스테리시스(STRATEGY:511, 상태·새 임계값이 필요해 별도 조각), 1년 매물대 생산자(측정 가치 0), 알파 구조 조사(10-07)의 자본 배치 설계.

## 10. 목표 수정을 넣은 재빌드의 11일 A/B

기준'(v58 규칙 + 목표 수정, 엔진 문자열 v58)·v59(D-45 + 목표 수정)를 같은 코드에서 다시 빌드해 11일 BURNED CORE5를 돌렸다(각 49초, 최고 0.99GB). 두 결과 모두 수정 전과 **바이트 단위로 같다**(결정 해시 `17a632a3…` / `15472c2f…`) — 이 구간에는 임시 T1 캠페인이 없어 수정이 닿지 않았다. 수정의 효과는 §7 회귀 시험과 장기 A/B의 "손실로 끝난 TACTICAL_TP" 건수로 확인한다.

## 11. 남은 일과 재개 방법(호스트 일정 때문에 미실행)

stockbot 일정(c2 빌드 ~06:15 → 배포 게이트 ~06:20~08:30 → 설치 ~09:00 → **PC 재부팅, 정민님 결정**) 때문에 무거운 작업은 재부팅 뒤로 미뤘다. stockbot PM(stockbot-v3-97)과 빌드·재생 순서를 메시지로 조율했다.

- **장기 A/B**: `C:/pt/hier_ab/long_ab.sh`(기준'·v59 바이너리, CORE4 레지스트리 사본, 2.5GB 상한, 구간별 재개 — 이미 있는 `long/<arm>_<from>.json`은 건너뜀) → `aggregate_long.py`. 13구간 × 2 = 26회, 회당 약 3~4분 예상(1개월 78초 실측 기준).
- **표적 시험**(debug 빌드): `cargo test --locked -p crypto-runtime --test package_binding --test map_replay --test scenario_replay --test lsm_dump --test producer_stream_snapshot --test i47_identity --test context_layer --test kernel_core5_capital --test kernel_reuse --test major_kernel --test major_structure --test kernel_first_trade --test kernel_pyramid --test kernel_manage_facts --test strategy_registry --test bundle_cli --no-fail-fast`(`CARGO_TARGET_DIR=C:/pt/target_wt`·`CARGO_BUILD_JOBS=2`). 새 실패만 원인과 함께 적고, 10-07 `v58_known_red_tests.txt`·10-10 기존 실패(funnel 2·golden_decision_tape 2·maintain_plan 4)는 다른 세션 소관으로 둔다. crypto-scenario 시험은 픽스처가 blocking을 직접 지정해 D-45 영향이 없다.
- 시험한 것: `cargo test -p crypto-map` 108 통과·clippy 통과, `bundle compile/verify`, rustfmt(바꾼 파일). crypto-runtime 라이브러리는 release 빌드 2회로 컴파일 확인, `cargo check -p crypto-runtime --test package_binding`(05:03) 통과. crypto-runtime 표적 시험은 §12(재부팅 전 빈 창에서 실행). 시험 안 한 것: crypto-runtime clippy, 장기 A/B.

## 12. crypto-runtime 표적 시험(08:2x~09:xx, stockbot PM 승인, BelowNormal·-j2)

1차(19개 대상): 89 통과 / 23 실패. 실패 중 18건은 10-07 기존 실패 목록(`v57_preexisting_red_tests.txt`·`v58_known_red_tests.txt`)에 있다. 목록에 없던 5건은 원인을 확인했다.
- `kernel_manage_facts::hold_checkpoint_fires_at_the_horizon_and_reduces_to_the_runner_fraction_once`·`package_programs::management_events::b_actual_break_void_blocks_when_without_suppressing_checkpoint_exit`: 시험 주석이 "room_now 음수(T가 현재가 아래)"를 전제했는데 그 T가 §7의 **앵커 대체값**이었다(롱인데 목표 [98, 99] < 현재가). 수정 뒤에는 픽스처 문서대로 T1 = entry+10이 쓰여 전제가 깨졌다. 시험 의도(이미 지난 목표에서 R12)를 지키도록 `kernel_fixture::pin_passed_target`으로 그 목표를 핀으로 명시했다.
- `kernel_order::t127_genesis_kill_entries_opens_nothing_until_an_operator_clear_row`·`kernel_order::t93_t27_recovery_rebuilds_from_checkpoint_and_ledger_refuses_lineage_breaks_and_never_enters_retroactively`·`kernel_stream_campaign::retained_native_map_keeps_partial_pin_and_full_checkpoint_continuation`: 첫 거래 합성 픽스처(F-1)는 일봉 스윙 하나로 앵커가 생기게 만든 이력이라 D-45에서는 주문이 나오지 않는다. 같은 코드에서 `blocking_rule = TfFloor`로만 바꿔 돌리면 3건 모두 통과(원인 확정). 이 시험들의 대상(kill 래치·복구·부분체결)은 지도 규칙과 무관하므로 `first_trade_fixture::config`가 v58 arm을 고정한다. D-45 자체는 crypto-map `views_blocking_d45.rs`가 검사하고, D-45에서 실제 체결이 나오는 증거는 실데이터 11일 재생(체결 7)이다 — 이 합성 픽스처로는 D-45의 첫 거래를 검사하지 못한다는 한계를 남긴다.
- 새 회귀 시험 `provisional_t1_tactical_take_profit_rests_at_t1_not_at_the_entry_anchor` 통과.

2차(수정 뒤, 바뀐 픽스처를 쓰는 12개 대상): 70 통과 / 6 실패 — 5건은 기존 목록, 1건(`native_owner_snapshot::checkpoint_reduction_stays_consumed_after_campaign_restore`)은 같은 앵커 대체값 전제(평평한 100.2 + 핀 없는 롱 → REDUCE 후 EXIT)라 `pin_passed_target`으로 고친 뒤 대상 전체 3/3 통과. 위 5건 모두 통과.
3차(같은 고정 캠페인을 쓰는 펀딩·인계 5개 대상): 40 통과 / 2 실패(둘 다 기존 목록).

정리: 돌린 대상 약 30개에서 남은 실패는 전부 10-07 기존 실패 목록에 있다(다른 세션 소관, 손대지 않음). 원인 미상 실패 0.
- 실행 안 함: `context_layer`(운영 레이크 필요 + 기존 실패), crypto-runtime clippy, 나머지 crypto-runtime 시험 대상(golden·live·maintain 등 D-45·목표 수정과 무관한 묶음).

## 13. 후보 패키지 사전 등록(2026-10-12 10:5x, 결과 보기 전)

정민님 지시: stockbot 작업 동안 무거운 일 없이 전략·셋업·진입·관리 맞춤 패키지를 여러 개 만들어 두고, 끝나면 백테스트. 새 지표는 패키지 언어로 표현할 수 없다(사실 = TF별 direction·health·maturity, alignment, grade, 레벨 상태·사건, 변형, 데이터 증거 4종 + 기존 레시피 조건). 그래서 후보 = **기존 레시피 × 국면 조건 조합**이다. 근거 = §2(레벨 자체 우위 0, 수용 뒤 짧은 모멘텀 +3~5%p, 추세 정렬 시 55.5%, 스윕 회복 반전 < 50%).

| ID | 가설(기제) | 국면 조건 | 변형·레시피 | 예상 방향 | 1차 지표 | 기각 조건 |
|---|---|---|---|---|---|---|
| TRB | 일봉 추세 방향으로의 돌파 수용은 짧은 모멘텀을 탄다 | RB-R ⇔ D1 UP, SX-A ⇔ D1 DOWN, 4H health ≠ BROKEN | RB-R·SX-A / B | 기준 MAJOR_ACCEPTANCE보다 캠페인당 평균 R ↑ | 캠페인 수·캠페인당 평균 R·청산 구성 | 평균 R ≤ 기준 또는 캠페인 < 20 |
| TRB-M | TRB + 성숙도 제한: 늦은 추세(LATE·EXHAUSTED)의 돌파는 실패가 잦다 | TRB ∧ D1 maturity ∉ {LATE, EXHAUSTED} | 동일 | TRB보다 평균 R ↑(건수 ↓) | 동일 | 평균 R ≤ TRB |
| VCB | 수축 뒤 돌파(BM2)를 추세 방향으로만 | RB-R ⇔ D1 UP | RB-R / BM2 | 기준보다 평균 R ↑ | 동일 | 평균 R ≤ 기준 또는 캠페인 < 20 |
| TPB | 추세 안 눌림 반등(추세 방향 거부형) | SB-R ⇔ D1 UP, RF-R ⇔ D1 DOWN | SB-R·RF-R / MJR_REJECTION | 기준 MAJOR_REJECTION보다 평균 R ↑ | 동일 | 평균 R ≤ 기준 |
| CTR(대조) | 역추세 거부형 — 레벨에 우위가 없으니 나빠야 한다 | SB-R ⇔ D1 DOWN, RF-R ⇔ D1 UP | 동일 | TPB보다 평균 R ↓ | 동일 | CTR ≥ TPB면 추세 가설 기각 |

| TRB_G (추가, 결과 전) | 정민님 경험(2026-10-12): 추세로만 매매하면 단기 추세 전환 때 손절이 몰린다 → 전환 방어가 그 손실을 줄인다 | TRB ∧ 4H 방향이 카드 반대·TRANSITION 아님 ∧ D1·4H health ∉ {WEAKENING, BROKEN} ∧ D1 maturity ∉ {LATE, EXHAUSTED} | RB-R·SX-A / B | TRB보다 손절 청산 비율 ↓·평균 R ↑(건수 ↓) | 동일 + 손절(EMERGENCY) 청산 비율 | 평균 R ≤ TRB면 방어 무효 |
| TPB_G (추가, 결과 전) | 같은 전환 방어를 추세 눌림에 | TPB ∧ 위 방어 | SB-R·RF-R / MJR_REJECTION | TPB보다 손절 비율 ↓·평균 R ↑ | 동일 | 평균 R ≤ TPB면 방어 무효 |

| TRB_G4·TPB_G4 (추가 2, 결과 전) | 단기 추세 전환만 막기 — crypto-2d 추세 로직 점검(`session_20261012_trend_logic_review.md`): health ER 기준이 방향 봉의 약 70%를 WEAKENING, D1 maturity LATE 46~66%로 만들어 TRB_G·TPB_G는 카드가 거의 없을 수 있다 | TRB/TPB ∧ 4H 방향이 카드 반대·TRANSITION 아님(건강도·성숙도 조건 없음) | 각 기준 레시피 | TRB/TPB보다 손절 비율 ↓·평균 R ↑ | 동일 | 평균 R ≤ TRB/TPB면 방어 무효 |

- 해석 주의(위 보고서 §1-5, 직접 재확인): 레이크 XRP 1분 결손 1개(2023-11-30 12:35, 기대 1,920,960분 중 1,920,959) 때문에 XRP D1 방향이 2023-12-01~2024-04-28 UNKNOWN → 방향 조건 후보는 그 기간 XRP 카드 0, 무조건 기준선은 카드 있음. 심볼별 결과를 따로 본다. W1 방향은 재생에서 2024-06-17 전 미준비.
- 전환 방어에 쓴 사실 = STATE-01 ①③④·STATE-02 `continuation_weakened`(health WEAKENING). ⑤ 전환 위험(hazard)·`opposite_structure_confirmed`는 패키지 사실 목록에 없어 국면 조건으로 쓸 수 없다 — 진입 뒤에는 공통 관리 R7(상위 TF 반대 구조 확정 → THESIS_DEGRADE: 증액 취소·러너 0)이 같은 역할을 한다.
- 기준선 = MAJOR_REJECTION·MAJOR_ACCEPTANCE 1.0.12(국면 조건 없음). 모든 후보는 기준선과 같은 `min_room_r` 1.2·`max_ttl_bars` 24(`# unverified initial`), 같은 공통 관리 행렬.
- 판정 창 = §8의 가능 구간(2022-08-01~2025-03-27 3개월 11구간 + 2026-05-15~2026-10-10), CORE4, 같은 구간 경계. 평가는 섀도우 후보 선별(D-42 ①~⑦)이지 M1 판정이 아니다. 숫자를 결과 보고 고치지 않는다(EVID-00); 고치면 새 ID로 다시 등록.
- 손익(순 $)은 2차 지표. 표본이 캠페인 20개 미만이면 INCONCLUSIVE.
- 추가 1차 지표(문헌 조사 반영, 결과 보기 전 10:5x 추가): 평균 이익/평균 손실 비, 상위 10% 캠페인이 순익에서 차지하는 비중, 러너 청산 비율 — 추세 추종의 우위는 적중률이 아니라 손익 비대칭에서 나온다(Liu·Tsyvinski 2021, Zarattini·Pagani·Barbon 2025 등, 조사 결과 = 이 문서 §14).
- 패키지 언어로 표현 못 하는 것: N일 종가 채널 돌파(레벨은 스윙 기반), 채널 중간값 트레일링 청산, 변동성 목표 사이징, 시각·요일, 코인 간 순위. 이 축의 시험은 엔진 기능 추가가 필요하다(별도 결정).

## 14. 문헌 조사 요약(researcher 에이전트, 2026-10-12 오전, 읽기 전용)

- **근거가 가장 강한 것 = 일~주 단위 시계열 모멘텀**: Liu·Tsyvinski(RFS 2021, BTC 주간 상위 5분위 다음 주 +11.2% vs 하위 +2.6%, 표본 내·비용 없음), Zarattini·Pagani·Barbon(2025, N일 종가 신고가 돌파 + 채널 중간값 트레일링, 비용 차감 Sharpe > 1.5, 업체 성격 섞임), Man AHL(2024, 업체), Detzel 외(FM 2021, 가격/이평 비율 예측). 반례: Hudson·Urquhart(AOR 2021) — 규칙 1.5만 개 중 BTC는 표본 외 예측력 소멸. **우위는 적중률이 아니라 손익 비대칭(큰 추세를 끝까지 보유)** — 우리 측정(수용 뒤 1·A_D 지속 53~55%)이 적중률만 봐서 거의 드러나지 않는 것과 모순되지 않는다.
- **장중 역추세 평균회귀**: Kitron·Wengrowicz(2026, 바이낸스 15분봉 183쌍) — 신호는 유의하나 거래당 약 1.3bp로 왕복 비용 5bp 미만 → 비용 후 소멸. 우리 스윕 회복 48%와 정합.
- **변동성 수축 뒤 돌파**: 방향 예측 동료심사 근거 없음, 변동성 확대만 예측 가능 → 스톱·사이징 입력.
- **펀딩·OI·공포탐욕**: 방향 선행 근거 없음 — 펀딩은 가격을 뒤따름(He·Manela·Ross·von Wachter 2022), ΔFGI는 수익률을 Granger-인과하지 않음(Finance Research Open 2026). 높은 캐리 → 이후 폭락(BIS WP1087, 지평·크기 미확인).
- **달력 효과**: 요일 혼재, 시각 효과는 업체 1건 — 견고하지 않음, 패키지 언어로 표현 불가.
- 조사 제안(미실행): D1 N일 종가 돌파 + 채널 중간값 트레일링을 무작위 진입과 기대 R·꼬리 분포로 비교 — 현재 엔진 레벨·관리 체계로는 표현 불가.

## 15. 로직·알고리즘 점검 메모(수정 없음, 발견만)

1. 추세 방향 히스테리시스 미구현 — `crypto-map/src/trend/mod.rs:183` `evaluate_direction`은 매 결정 상태 없이 3중 만장일치(EMA 순서·기울기·스윙)만 본다. STRATEGY STATE-02 "전이 히스테리시스" 미이행 → 방향 깜빡임이 국면 조건(§13 후보 전부)을 흔든다. 브리프 03에서 측정.
2. room 게이트·T1 = "다음 blocking까지 거리" — 레벨이 가격을 막지 않으므로(§2) 목표의 의미가 약하다. D-45로 완화됐으나 스펙 개념은 그대로(§9-2).
3. 임시 T1 캠페인은 목표 핀이 없어 T 사건·PROMOTE·PYRAMID ①·REPLAN이 없다(§9-5).
4. 섀도우 체결 모형이 이미 교차한 post-only TACTICAL을 지정가로 체결(§7 남는 위험, `kernel/protection.rs::apply_tactical_fills`).
5. D-45에서 T2 = BLUE_SKY(측정 이동) 비율이 커질 것 — 뷰 T2가 멀거나 없음. 장기 A/B에서 청산 구성으로 확인.
6. 데스크 종합 패널(별도 메모 `C:/pt/hier_ab/briefs/00_desk_trend_review.md`): 엔진 추세와 다른 정의, EMA 시드·미확정 봉, 변동성 미정규화, 펀딩 이중 계산, 추세·역발상 평균, 기각된 강한 구간 신호, 차트 가격축 침범(원인 = 겹침 배치).

## 16. 독립 안전 감사(safety-auditor, 코드 판독, 2026-10-12 오전)

S0 없음(실자금·kill·심볼 제한 우회·미래 정보 누설), 위험 게이트 우회 경로 없음. TACTICAL이 손절 쪽에 놓일 수 없음을 코드로 입증(카드 room 게이트가 T1_near를 진입보다 수익 쪽으로 강제, `c.card` 첫 승인 때 고정). 발견:
- **S2-1** 수정 전에는 앵커가 T라 `room_recheck_failed`가 항상 참 → 핀 없는 캠페인은 매 sTF 종가 THESIS_DEGRADE로 증액(R14·R15·BUILD)이 상시 막혀 있었다. 수정으로 이 의도치 않은 차단이 풀려 **증액 경로가 새로 열렸다**(공통 게이트는 그대로). (i) 핀 없음 = `target_provisional` 거짓이라 MGMT-03 "T 비PROVISIONAL"을 어길 수 있었다 → **고침**(`advance.rs`: 핀 없고 T1이 접근 기원이면 PROVISIONAL). (ii) 새로 열린 증액 동작을 검사하는 시험이 없다(남은 일).
- **S2-2** `view.blocking`은 추세 위치(`near_major`·room)에도 쓰여 D-45가 성숙도 EXHAUSTED·카드 랭크(사이즈·SCOUT 자격)·피라미드 소진 차단까지 바꾼다. 주석 보강(`policy.rs`). STATE-01 ②는 "가장 가까운 MAJOR 구역"이라 적혀 있어 blocking 대신 MAJOR만 볼지 **정민님 결정 사항**.
- **S2-3** 새 회귀 시험은 롱(SB)만 — 실제 사고는 RF 숏. 숏 대칭은 코드 판독으로만 입증(시험 픽스처가 롱 전용, 남은 일).
- S3: 핀 없는 캠페인은 `target_reached`가 영원히 거짓 → T1을 지나면 room 재검사 실패로 열화·R12 감축(위험 축소 쪽, 기존 동작, 러너를 일찍 자를 수 있음) · `tp_offset_a` 음수 미검증(기존) · R17도 blocking 뷰만 셈 · v59는 v58 스냅샷 복원 거부(새 genesis) · F-1 픽스처 계약이 D-45 기본값에서 미실행.
- 위 `advance.rs` 수정과 주석은 아직 컴파일·시험 전(호스트 공유, stockbot 작업 끝나면 시험 묶음과 함께).

## 17. 독립 코드 검수(code-reviewer, 정적 판독, 2026-10-12 오전)

S0·S1 없음. D-45 뷰 규칙 = 스펙 문장 일치(결정론·입력 순서 무관), `read_target_band` 방향·수식 정확, 점 구역(lo == hi) 하류 계산 안전, `pin_passed_target` 3건은 원래 의도 유지, 목표로 `c.geometry`를 쓰는 곳 0 확인. 발견과 처리:
- **F1(S2) 고침**: 핀 없는 캠페인은 T 사건이 없어 T1을 지나도 `target_reached`가 켜지지 않았다 → 러너가 R12에서 REDUCE·EXIT, sTF 마감마다 room 재검사 실패로 열화, M15 러너 트레일 미작동(기존 결함, D-45로 빈도 증가). `manage/input.rs`: 핀이 없으면 현재가가 카드 T1 근접 가장자리에 닿거나 TACTICAL이 체결되면 도달(핀 있는 뷰의 TOUCH와 같은 뜻).
- **F2(S2) 문서화**: D-45에서 절제 ⑭(`MajorOnly`)는 판정을 바꾸지 못한다(군집은 늘 MAJOR) → 블로킹 표·`blocking.rs` 주석에 "TfFloor에서만 의미" 명시. R07-a 격자의 arm14 행은 v59에서 기준과 같은 결과가 나온다(등록 격자는 손대지 않음).
- **F3(S2) 기록**: MAJOR_* 1.0.12 `[verification].fixtures`(major_kernel·major_structure)가 F-1 픽스처의 `TfFloor` 고정 위에서 돈다 → 번들 검증 수준에서 D-45 지도 규칙을 거치지 않는다(D-45 체결 증거는 실데이터 11일 재생).
- **F4(S3)**: "config hash 불변"은 재생 manifest·커널 신원 지문에만 맞다 — 체크포인트 결합 digest(`kernel/snapshot/binding.rs:37`, `Debug` 문자열)는 바뀐다(새 genesis라 의도대로). 기본 동작을 바꾸는 필드를 직렬화 예외로 둔 것은 D-43 선례와 같고, 결과 줄 식별은 엔진 버전에 의존한다. §12 행의 격자 칸은 런타임 다이얼이 없어 "—(코드 정책값)"으로 고침.
- **F5(S3)**: D-45 → `near_major` → 성숙도·승격·피라미드 사실 경로 — §16 S2-2와 같음.
- **F6(S3) 고침/기록**: `blocking.rs`·`members.rs` 주석, 데스크 라벨 "초안(메이저 1.0.12)", STRATEGY T63·T77에 TfFloor 한정 주석. 남음: 데스크 투영(`projection/campaigns.rs:38`)·`terminal_source/origin.rs:57`은 `c.target`만 읽어 임시 T1 캠페인의 목표가 화면에 null — 봇은 그 T1에 익절을 걸어 둔다(UI 세션 소관으로 넘김).
- **F7(S3) 남음**: 회귀 시험이 SB 롱만 — RF 숏, `View` + 핀 없음(점 구역), F1의 가격 도달 분기, §16 S2-1의 새 증액 경로 시험이 없다. 롱 전용 픽스처라 숏 픽스처 추가가 필요.
- §16·§17 수정(`advance.rs` PROVISIONAL, `input.rs` 도달)은 **아직 컴파일·시험 전** — stockbot 작업이 끝나면 crypto-runtime 표적 시험 묶음과 함께 돌린다.

## 18. 병렬 세션 결과와 후보 해석에 주는 의미(2026-10-12)

- **crypto-a6 신호 예측력**(`session_20261012_signal_predictiveness.md`, 2021-08~2025-03-27, 블록 부트스트랩·전후반·심볼 4/4 사전 기준): 데스크 방향대로 맞는 신호 0개 통과. 통과한 것은 모두 **부호 반대** — 4시간 모멘텀 IC −0.051(4h, 되돌림, 크기 약 8bp/σ < 왕복 10bp), **엔진 D1 direction·map_bias 1d −0.043·3d −0.074**(본 창 매 연도 음수, 2022-01~07 약세장에서는 양수 → 국면 의존), 정렬 태그 WITH−AGAINST 1d −7bp [−63, +50]. 소매 롱숏비 역발상만 데스크 방향으로 기울기(CI가 0 포함).
- **crypto-2d 추세 로직**(`session_20261012_trend_logic_review.md`): 방향 상태 적중률 0.47~0.50, 히스테리시스 HYS_N2 제안, health ER 기준이 방향 봉 약 70%를 WEAKENING으로 만듦, XRP 결손 1분 → D1 UNKNOWN 149일, W1 방향 150주 준비.
- **후보(§13)에 주는 의미 — 등록은 바꾸지 않는다**: 이 창에서 일봉 추세 방향은 1~3일 수익과 반대로 움직였다. 정민님 경험("추세로만 매매하면 단기 전환 때 손절이 몰린다")과 같은 방향의 측정이다. 추세 방향 후보(TRB·TPB 계열)가 기준선보다 나쁘고 역추세 대조군(CTR)이 낫게 나올 수 있다 — 그러면 §13 기각 조건대로 추세 가설을 기각한다. 단 IC는 적중률·무조건부 수익이고, 패키지 우위는 손익 비대칭(러너)에서 올 수 있어 재생 A/B의 평균 R로 판정한다.

## 19. 추세 제안 검토·반영(D-46, 정민님 "전부 승인, 제안도 검토해서 타당하면 반영", 2026-10-12)

crypto-2d 추세 로직 점검 §4 결정 6건 검토:
- **반영 — 결손 1봉 이어 읽기**(`TrendPolicy.max_bridged_gap_bars` 1, `trend/mod.rs::compute_tail_start`): 빠진 봉 1개 구멍은 EMA·기울기·ER 꼬리를 끊지 않는다(봉 합성 없음, 스윙 피벗은 구멍을 넘어 확정 안 함). XRP 1분 결손 → D1 방향 149일 UNKNOWN 결함 제거.
- **반영 — W1 워밍업 1배**(`TrendPolicy.w1_ema_warmup_factor` 1): 150주 → 50주, `map.min_history` W1 52와 정합.
- **보류 — HYS_N2 히스테리시스·ER 건강도 기준**: 수익 근거 없음(2d·a6 모두 방향 상태 적중률 0.47~0.50), 둘이 PRIMARY 가능 시간에 맞물림(HYS만 넣으면 36% → 25%) → 같은 재생 A/B로 함께 판정할 다음 조각. 구현 비용(봉별 투표 재계산·캐시)도 큼.
- **보류 — 1H 기울기 창·RANGE 의미**: 작성자 스스로 "추가 측정 뒤".
- **안전 감사 S2-2 결정 — near_major = MAJOR ∧ blocking 유지**: D-45 뒤 비-blocking MAJOR는 촘촘해 near_major가 거의 늘 참이 되므로 장애물 집합만 센다. STATE-01 ② 문장·`location.rs` 주석을 맞춤.
- 시험: crypto-map 110/110 통과(새 2건: 결손 1봉 → UP 유지·이어 읽기 끄면 UNKNOWN·2봉 구멍 → UNKNOWN, W1 110주 → UP·3배면 UNKNOWN), clippy 통과. 정책 필드 2개는 직렬화되어 config hash가 바뀐다(엔진 버전과 함께 새 genesis).
- 같은 엔진 v59에 넣었다(상주 새 genesis 1회).

## 20. 배포 기록(v59 → 상주, 정민님 "반영해서 올려놔"·"필요하면 해제해도 좋다", 2026-10-12)

- **브랜치**: `v3/map-hierarchy-v59` = 4ca982bd(엔진) · a13f5ce6(후보 9종) · e4b443c1·2e8d163d(9f 커밋 병합, 2959ff9c까지) · 6c564c2d(i47 지문: trend 해시만 의도 변경, map 해시는 v47 캡처와 바이트 동일 = D-45 기본값 비직렬화 확인).
- **사전 시험(16:38~16:48)**: check 통과, crypto-map·crypto-scenario, runtime 4개 대상까지 진행. 16:46 `kernel_book_partial`이 시험 5건을 병렬로 돌려 5.7 GB를 써 호스트 여유가 385 MB로 떨어졌다(stockbot Shadow 실가동 중). 그 프로세스와 실행 전체를 중단했다. 남은 대상은 `C:/pt/hier_ab/v59_tests_serial.ps1`(--test-threads=1, 2.5 GB 미만이면 시험 프로세스 중단)로 공동 큐 ③ 차례에 돈다.
- **호스트 공동 큐(stockbot-v3-46 조율)**: ① stockbot SB-11 → ② stockbot 러너 측정 → ③ 이 세션 남은 시험 → ④ stockbot → ⑤ 이 세션 release 빌드(-j2) → ⑥·⑦ stockbot. 22:00~23:00은 비운다. 각 차례 전 여유 ≥4 GB를 확인하고 시작·끝을 한 줄로 알린다.
- **Tape 원본 첫 삭제(05:07) 확인과의 관계**: 10-12 05:07 `maintain --once`는 `source_removals=0`이었다. 현 계보 Tape job 11건이 `NATIVE_TAPE_RETIREMENT_PROOF_REQUIRED`로 거절됐다. 이 거절은 `crypto-store/src/retention/removal.rs` `require_generic_removal_authority`가 store h 원본 Tape를 **무조건** 막는 설계다(02ba37c1, 10-07부터; "future native retirement API" 미구현). 이 증명을 만드는 코드가 없으므로 10-13 05:07도 v58·v59, 보관 이동 여부와 무관하게 같은 거절이 예상된다. 따라서 v59 새 genesis가 그 확인을 망가뜨리지 않는다. Tape 원본 삭제는 native retirement API 구현이 선행 조건이다(별도 작업, 이 배포 범위 밖).
- **배포 절차(⑤ 뒤)**: release `--features live` 빌드(C:/pt/target_wt) → `./ctl bot stop --backend native` → `rust/target/release/crypto-runtime.exe` 백업 → `data/runtime_v3/{ledger.sqlite3*, checkpoints, tape, readmodel}`을 `data/runtime_v3_archive/v58_20261012a/`로 이동(삭제 0, README) → 새 exe → `./ctl bot start --backend native` → seed 2026-10-06부터 실시간까지 따라잡기 확인(마지막 start 마커 뒤 로그만) → `./ctl bot kill-clear --backend native --reason ...`(genesis부터 KILL_ENTRIES였음).
- **사전 시험 결과(18:57~19:53, 한 번에 시험 1건·-j2·3.5 GB 감시)**: runtime 대상 28개 + crypto-map·crypto-scenario 전부 실행. runtime 실패 18건은 모두 기존 실패 목록(`C:/pt/hier_ab/known_red.txt`, v57·v58 기준)에 있다. crypto-map·crypto-scenario는 321 통과·8 실패. 2건(`bundle_candidates`)은 기존 실패 목록에 있다. 6건(`recipe_packages`: default_disabled_no_retest·a_stage_can_only_be_fed·every_stage_is_fed·card_owned_fields·policy_deltas_only_tighten·freezing_hashes)은 worktree 체크아웃이 `strategies/packages/S/1.0.0/strategy.toml`을 CRLF로 바꾼 탓이다(`core.autocrlf=true`, 본 트리 사본은 LF). 시험이 LF 여러 줄 조각을 `contains`로 찾다 실패한 것이다. v59 브랜치는 그 파일과 crypto-scenario를 바꾸지 않았다(2959ff9c 대비 diff 0). → **v59 때문에 생긴 새 실패 0건**. `i47_identity` 4/4(지문 재기준 뒤), `package_binding` 44/44(관리·익절 시험 포함), `kernel_book_partial` 5/5. `kernel_first_trade` 1건 실패(`normal_history_new_trade_keeps_owner_across_swap_and_closes_one_ledger`, "pending stage", 기존 실패). 중간에 대상 3개가 두 번 끊겼다. 원인은 다른 세션(terdien-web-28)의 Blender 렌더(6.3 GB)였다. 그 세션이 렌더 없는 창(19:32~19:55)을 줘서 그 안에서 마쳤다.
- **배포 실행(20:07~20:46)**:
  - release `--features live` 빌드 12.1분(C:/pt/target_wt, sha256 `3fae49c06fe2…`, 엔진 문자열 `crypto-runtime.kernel.v59`). v58 exe는 `rust/target/release/crypto-runtime.exe.bak-20261012b-v58`로 백업.
  - 20:20 `./ctl bot stop`(정상 종료) → 본 트리 `backtest-v2-5s-checkpoint`를 v59 브랜치로 fast-forward(`git -c core.autocrlf=false`: 새 번들·레지스트리가 LF 그대로) → 상태 보관 이동.
  - **첫 기동 실패(20:20:36)**: fresh-kernel 단계에서 "empty ledger has an existing Tape; authenticated origin adoption required". v58 계보의 봉인 Tape(`data/lake/tape`, `data/archive/RAW_ROLLING/h` + `_manifest/h.json`)를 함께 옮기지 않은 탓이다. 10-10 recovery_apply §29·§45에 이미 기록된 절차였다.
  - 조치: 의사 OFF(`ctl bot stop`, keepalive 재시도 차단) → 실패 기동이 만든 파일은 `runtime_v3_archive/v59_20261012_failed_start/`로, 봉인 Tape는 `v58_20261012a/lake_tape`·`archive_tier/`로 이동. 삭제 0, README 둘 다 작성.
  - **둘째 기동(20:23:15, PID 35248)**: bootstrap 전 단계 통과 → public-market-loop → seed 10-06부터 따라잡기를 마치고 실시간 진입. 원장 FundingSettled·AccountingBoundary는 20:25:56까지, LevelEvent·MapRevision은 실시간으로 이어짐. ORDERBOOK_L2 MISSING/RECOVERING 반복은 v58에도 있던 현상(1,095행/45시간).
  - **킬 해제**: 20:44:53 `./ctl bot kill-clear --backend native`(inbox seq 1) → 20:44:57 원장 `AuthorityChanged` mode=CLEAR, kill_epoch 2로 **적용 확인**.
  - **데스크**: surface가 `GENERATION_REGRESSION`(캐시 gen 146099 > 새 계보 gen)으로 전 축 UNAVAILABLE → `crypto_surface.py --teardown`·`--ensure` → 전 축 READY(cardbook EMPTY = 카드 아직 없음). `ui/desk` 빌드로 "초안(메이저 1.0.12)" 반영.
- **남은 것**: 장기 A/B(v58 vs v59, 후보 11개 arm, 2022-08~2025-03-27 + 2026-05-15~10-10, CORE4)는 호스트 공동 큐 슬롯을 받아 별도 실행. v59 상주의 첫 카드·체결은 섀도우 관찰로 확인.
