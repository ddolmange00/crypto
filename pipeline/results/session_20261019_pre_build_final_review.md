# 2026-10-19 빌드 전 최종 검수 — 엔진 v63 본 트리

정민님 지시(10-19): "빌드 전에 흠 없이 모든 코드 작업, UI/UX 데스크, 매매 논리, 알고리즘 전부 점검 → 최종 검수 → 오류 없으면 컴파일·빌드".

**이 트리는 아직 미컴파일이다.** 아래 수정은 모두 작업 트리에만 반영됐고(커밋 안 함) `v63_slot.sh check` 전이다. 새로 쓴 시험도 실행하지 않았다.

## 범위와 방법

- 범위 = 마지막 배포(v59, `58bb645c`) → HEAD(`61a527b8`): Rust 258파일 +15,039줄, 전략 패키지 74파일, 데스크 7파일, 레지스트리, 스크립트 2. 그중 `f619cc26`(10-14 18:20 이후 작성)은 한 번도 rustc를 거치지 않았다.
- 읽기 전용 검수 7개(영역 분할, 파일 겹침 없음): crypto-map · crypto-scenario+패키지 · 커널 진입/주문 안전(safety-auditor) · 커널 관리/상태 · 캠페인·섀도우 수치(quant-reviewer) · 런타임 나머지+레지스트리 · 데스크/투영.
- lead 직접: `safety_invariant_check.py`(변경 전 범위 전체 · 수정 후 변경 파일) PASS, 추가 줄의 금지 패턴(LIVE·MAINNET·listenKey·order 경로·서명·키) 0건, 레지스트리 참조 패키지 5개 디스크 존재, `node tests/v3/desk_projection.mjs` 11/11 통과(수정 전·후).
- 검수자 지적은 lead가 코드를 직접 읽어 확인한 것만 채택했다.

## 확인된 결함과 조치

| # | 등급 | 위치 | 결함 | 조치 |
|---|---|---|---|---|
| 1 | S1 | `kernel/commitment.rs` `certify_touch_resize` | E-6(승인 수량 안에서 다시 늘리기)이 사이징 쪽만 반영. 인증 단계의 "직전 인증보다 크면 거부"가 남아, 호가가 E 쪽으로 돌아와 수량이 늘면 확인 단계 주문이 `STAGE_SKIPPED:TOUCH_CERTIFY`로 통째 취소 | 증가 거부 조건 제거(상한은 승인 수량 검사·`validate_execution` q·u ≤ 승인이 유지). 주석 2곳 정정 |
| 2 | S1 | `kernel/campaign/effects/orders.rs` `apply_order_ticks` ← `position_resume` `apply_control_inputs` | live 1분 사이 시세 기록 시점(`Quotes` 컷)에 레인 없이 주문 틱을 돌려, 카드를 못 읽은 모든 BUILD 주문이 TTL 경과로 취소되고 가격 추종 주문은 손절가를 시세로 다시 매겨짐. **10-10 `fcf22aed`부터, v59 상주에도 있던 결함** — 재고를 든 동안 다른 진입 주문이 사라짐 | 레인이 없는 컷에서는 청산 취소·킬 주문만 처리하고 나머지는 다음 시장 단계까지 그대로 둠. 체결은 봉으로만 일어나 가짜 체결은 없었음(확인) |
| 3 | S1 | `kernel/campaign/manage/advance.rs` `find_target_beyond` ↔ `crypto-scenario/src/book/change.rs` | 관리 목표 규칙 불일치: 쓰기 쪽은 기준 뷰에 붙은(≤0.25·A_s) blocking 조각을 같은 구조로 보고 건너뜀, 커널은 가장 가까운 blocking을 요청 → 거절. D-85로 조각이 늘어 REPLAN·PROMOTE 거절 반복, T가 지난 레벨에 남음(L-3 증상 재발), 불타기 ① 여지 과소 | `crypto_map::targets::select_next_obstacle` 하나로 묶고 카드(`select_targets`)·커널이 같이 호출. 커널 기준점은 쓰기 쪽처럼 view id로 찾음(고정된 T의 view id, R17이면 카드 기준 뷰). T 띠는 선택 때 고정되고 뷰 띠는 마감마다 ATR로 움직이기 때문. 걷는 도중의 띠는 현재 집합 띠와 정확히 일치. 못 찾을 때만(뷰 소멸) 기존 최근접 blocking |
| 4 | S1(clippy) | `kernel/campaign/manage/advance.rs` `AdvanceInputs::events` | `walk_accepted_chain` 제거 뒤 읽는 곳 없는 필드 → dead_code 경고 → `-D warnings` 실패 | 필드·수명 매개변수·채우는 곳 제거 |
| 5 | S1(clippy) | `crypto-map/src/views.rs` `apply_core_cap` | D-85 반환 타입이 `type_complexity` 한도 초과 예상 | 타입 별칭 `CoreSplit` |
| 6 | S1(시험) | `tests/kernel_funding_source.rs` 4개 | M-7(대체값 대기 11분) 때 4개 시험의 봉 시각을 안 고침 → 실패 예상 | 봉 시각을 대기 뒤로(+11분, 17봉) |
| 7 | S2 | `crypto-scenario/src/book/view.rs` `read_card` | D-80(카드 TTL = 첫 체결부터)이 카드북 만료에만 반영. 진입 층 `ttl_end`·사다리 다리 만료는 생성 기준이라, 카드가 ARMED로 살아 있어도 CONFIRMATION이 `TtlElapsed`로 거절 | 첫 체결 시각을 정책 스위치가 켜졌을 때만 기록하고 `read_card`가 그 값을 기준으로 기한 계산(스위치 꺼진 보관 arm은 생성 기준 그대로) |
| 8 | S2 | `kernel/campaign/manage/changes.rs` R17 | 지난 뷰를 다 건너 목표가 없으면 R17 스냅샷을 다시 찍지 않아 매 1분 R17 재발화·원장 누적 | `Keep("R17_NO_TARGET")`으로 스냅샷 재촬영 |
| 9 | S2 | `crypto-map/src/lsm/{intrabar,close}.rs` G-4 | 가격 안에서 태어난 보조 구간이 떠날 때 접근 방향 `a`를 갱신하지 않아, 반대쪽 재접촉 시 거짓 CLOSE_BREAK·ACCEPT 가능 | 떠난 쪽을 `a`로 설정(사건 없음). `geometry::read_departure_side` 추가 |
| 10 | S2 | `live/recorder/run.rs` | 정각 지연 계측이 원인 후보(커널 결정·원장 기록·readmodel 게시 = `advance`, `reap_ready`)를 감싸지 않음 | 두 경로에 `log_slow_owner_call` 추가(결정 무영향) |
| 11 | S1(화면) | `ui/desk/src/lib/desk.js` `positions()` | 캠페인 축 LAYER·FUNDING 행까지 포지션으로 셈 → 포지션 수 부풀림, 숏 겹이 롱 표시 (v59 이전부터) | `kind === 'SUMMARY'`만 |
| 12 | S2(화면) | `desk.js` 대기 주문·주문 표 | FILL 행·끝난 주문까지 "대기 주문"으로 셈, 체결 행 방향이 항상 롱 | 끝나지 않은 ORDER만 셈, 체결 행 방향은 원 주문(intent_hash)에서 |
| 13 | S3(화면) | `desk.js` `TF_KO` | 15분 레인 이름이 원문 "M15" | `M15: '15분'` |

### 새로 쓴 시험(미실행)

- `tests/event_window_kernel.rs` `a_control_only_position_cut_leaves_a_resting_build_order_working` — #2 회귀.
- `tests/package_programs/scenario_changes.rs` `a_contiguous_split_piece_beyond_the_accepted_target_is_not_the_next_target` — #3 회귀(12에 간격 0으로 붙은 조각 16 → 다음 T = 13). 주입 구간이 경계를 공유(16.lo = 12.hi)해도 픽스처가 받는지는 컴파일·실행으로 확인 필요.
- `crypto-map/tests/lsm_transitions.rs` G-4 표 행 — 생성 때 `a`를 반대로 둬, 떠난 뒤 `a`가 바로잡혀야 표의 `a` 검사가 통과.
- `crypto-scenario/tests/scenario_book.rs` T59 — `read_card` 기한이 D-80 기준(첫 체결이면 26시, 아니면 25시).

## 채택하지 않은 지적

- 커널 진입 영역 S2-1(펀딩 보류 중 반대 재고 가드), S3 다수(퍼널 부풀림 E-4, level_ban 잔존, D-2 ⓐ 스위치 공유, 숏 추종 증가 증거금) — 빈도 낮음·영향 작음. 섀도우 관찰 목록으로.
- 수치 영역 3번(같은 step의 SCOUT 이월 손실) — 같은 step 동시 발생 미확인, 섀도우 관찰.
- 지도 S3(D-85 전용 시험 없음·arm View 설정 경로 없음, LEVEL_EXPIRE touch_id, 재연결 플래그) — 동작 영향 없음 또는 시험 보강 항목.
- 런타임 5번("이 트리로 띄우면 v62가 아니라 시작 실패") — 번들 컴파일 전 상태의 서술 차이, 번들 단계에서 해소.
- 정적 검수자들은 셸이 없어 diff 대신 HEAD 전체를 읽었다. 컴파일 오류는 정적으로 다 잡을 수 없다 — `check`가 최종 판정.

## 정민님 결정이 필요한 것

1. **D-74 진입 점수·D-70 보조 구간·D-71 anchor_line 데스크 표시** — 엔진·원장에는 있으나 readmodel 열과 화면에 없다. 명세상 "데스크 병합 때"로 미뤘지만, 10-14 기록은 D-74를 "섀도우 판정을 눈으로 하려면 먼저"로 적었다. 열 추가 = surface 먼저(배포 절차 변경).
2. **15분 레인 구간 표시** — SHORT_*·IND_PULLBACK이 15분을 쓰는데 데스크 엔진 레이어는 4H·1H만 그린다. `members_m15` 열도 readmodel에 없다(1과 같은 열 추가 묶음).
3. **TACTICAL 익절 지정가 시장가 교차** — 지난 T에 걸린 익절이 시장가 아래면 섀도우는 지정가 메이커로 기장(비관 왜곡, 실거래면 post-only 거부). 드문 경로(BLUE_SKY 확정 레그 없음). 지금 막을지 섀도우 관찰할지.
4. **D-67 일일 진입 빈도 라이브 연결** — 일별 집계는 재생 보고에만 나가고 라이브 데스크·보고로 안 나간다. 목표 15건/일도 5심볼 기준(BNB 제외 후 4심볼).
5. 데스크 성과표·노출 행이 capital 축에 없는 열을 읽어 항상 빈 상태(기존 결함) — 데스크 작업 묶음에서 처리할지.

## 2부 — 결정 5건 반영 · 데스크 정리(정민님 10-19 "화면표시 허용 … 전부 승인", "다 때려박은 느낌 → 깔끔하게")

### 엔진(작업자 위임, lead 확인 · 미컴파일)
| 결정 | 변경 | 파일 |
|---|---|---|
| D-74·D-71 데스크 표시 | cardbook SUMMARY 열 `anchor_line`·`score_playbook`·`score_regime`·`score_grade`·`score_stage`·`score_p_e8`·`score_expected_r_e8`·`score_features`·`score_enter`·`score_at_us`(53→63열). 점수 = 열린 카드의 마지막 판독(거절 포함), 투영 전용 커널 필드 `card_scores`(스냅샷 밖 → 재기동 뒤 다음 판독까지 null, 결정 해시 무영향) | `crypto-domain/src/readmodel.rs` · `kernel/mod.rs` · `kernel/campaign/{mod,entry/package}.rs` · `projection/cards.rs` |
| 15분 구간 표시 | map `members_m15`(35→36열). 15분 레인 VIEW·TREND 행은 이미 투영 중(레지스트리 M15 선언) | `readmodel.rs` |
| TACTICAL 교차 | 익절 지정가 = `compute_uncrossed_reduce_price`(롱 max(가격, ask) · 숏 min(가격, bid), 호가 없으면 1분 종가 ±1틱) — T1_NEAR_REJECT와 같은 함수 | `crypto-campaign/src/manage/{matrix,cells,mod}.rs` |
| D-67 라이브 연결 | whynot `DAILY_ENTRY`(최근 31일)·`DAILY_ENTRY_SUMMARY`(45→52열). 목표 15 → 12(4심볼 = 15×4/5), STRATEGY D-67 개정 | `funnel.rs` · `projection/cards.rs` · `STRATEGY.md` |
| 성과·노출 | capital `PERFORMANCE`(전체·패키지별: 거래·승·패·승률·PF·기대값·총이익/손실) · `EXPOSURE`(롱·숏·순·총, 가격 없으면 `MARK_MISSING`)(28→41열). 닫힌 캠페인은 상태에 남아 있어 새 집계 상태 없음 | `projection/performance.rs`(신규) · `projection.rs` |
| 공통 | 스키마 JSON 재생성(`scripts/ops/generate_readmodel_schema.py`) · `readmodel.generated.ts` 재생성 · surface 구세대 허용(map 35 · cardbook 53 · whynot 45 · capital 28 — v59 상주와 함께 뜨게, 배포 순서 = surface 먼저) | `crypto-surface/src/readmodel_reader.rs` |

새 시험(미실행): `crypto-surface/tests/readmodel.rs` 구세대 열 null·부분 업그레이드 거부 · `package_programs/take_profit.rs` T를 지난 익절 지정가가 시장가를 넘지 않음 · `kernel_audit_snapshot.rs` 목표 12. 컴파일 위험 지점: `kernel/mod.rs` step의 필드 단위 차용, `use super::*` 연쇄 import.

### 데스크(lead)
- 시안 A(정돈)·B(요약 우선)를 개발 서버 미리보기로 보여 B 선택 → 기본 반영, 분기 제거. 내용 = `ui/desk/SCREENS.md` 2026-10-19 절.
- 새 열 연결: 카드 점수 줄·지표 눌림 이름·15분/지표 구간 겹쳐 보기·성과·하루 진입·퍼널 한국어·노출. 모의 행(CDP 가로채기)으로 화면 확인, 이때 엔진 층 이름표의 변수 누락(`Wb`) 1건을 찾아 고침.
- 확인: `node tests/v3/desk_projection.mjs` 11/11, 7화면 캡처 오류 0. **dist 빌드 안 함**(:9113 운영 화면은 그대로) — 엔진 v63 배포 때 surface와 함께.
- 디자인 원장: `~/orca/database/domains/create/web/design-feedback.md` §3 맨 위 1행.

## 3부 — 늦은 봉(LATE_BARS_NO_ENTRY 46,981) 원인 추적(정민님 "늦은 봉 원인도 지금 같이 파봐")

근거 = v59 상주 Tape(`data/runtime_v3/tape/2026101{2,3}/*.arrows`, 읽기 전용, 10-12 20:23 ~ 10-13 22:38 KST) + 원장·로그·코드.

| 확인 | 결과 |
|---|---|
| 늦은 1분봉 수 | Tape 결정 컷의 M1 BAR 54,485개 중 `late=true` **46,981** = 퍼널 계수와 정확히 일치 |
| 그중 재기동 따라잡기 | **46,765(99.6%)**: genesis 10-06 09:00 → 상주 시작 10-12 20:23 사이 약 6.5일치를 시작 때 백필한 봉(10분 넘게 지난 봉). 소급 진입 금지(`inputs.rs` `close < boundary` · 재기동 울타리)라 정상 동작 |
| 실가동 중 | **211** 심볼·분. 봉 분 기준 :00 = 76, :01 = 15, 나머지 산발 |
| :00 봉이 늦는 경로 | REST 1분봉은 매분 +8.2 s(p50)에 도착, 결정 장벽은 +12 s. 평소엔 큐 대기 0.12 s(p50)·0.31 s(p90). **매시 :01분에는 큐 대기 p90 13.2 s·최대 19 s** — 루프가 멈춘 게 아니라 한 바퀴가 ~1.4 s로 느려져(QUOTES 컷 간격 p90 1.49 s) 바퀴마다 한 심볼의 kline 묶음만 들어온다. 예: 10-13 01:01 — 5심볼 kline 01:01:08.05~.26 수신, 장벽 01:01:12.6 컷에는 BTC만, ETH·SOL·XRP·BNB는 01:02 컷에 늦은 봉 |
| :01 봉이 늦는 경로 | **매시 :02:00 Tape 시간 봉인 시작**(TAPE_SEAL_GRACE 2분) — 23시간 전부, 그 직후 결정 컷 없는 구간 6~17 s, 봉인 parquet가 :02:12~:02:36에 기록. 같은 분 kline 수신 자체가 p90 +12.4 s로 밀림 |
| :01분 느려짐의 호출 | 미확정. :00분 컷에 상위 TF 봉·mark·청산 본문이 4~9배 몰리고(:00 BAR 1,015 vs :30 115), :01분 컷 수가 시간당 ~8개 적다(약 8 s 점유). 한 호출 2 s 이상이 아니라 v63의 2 s 계측으로는 안 잡힘 |

조치(미컴파일, 오늘 23:02 검사에 포함):
- `crypto-store/src/tape/sealed.rs` `TAPE_SEAL_GRACE` 2 m → 2 m 20 s: 봉인이 :02 분의 kline(+8 s)·장벽(+12 s) 뒤에 시작해 다음 분 kline 전에 끝난다(관측 소요 12~26 s). 근거 주석·`# unverified initial`. 시험은 상수를 써서 그대로.
- `crypto-runtime/src/live/recorder/run.rs`: 결정 루프 호출 시간을 분마다 라벨별(합계·횟수·최장)로 모아, 한 분 점유가 15 s 이상이면 `recorder busy owner minute_us=… calls=…` 로그 — 섀도우 첫 시간에 :01분 원인 호출을 이름으로 확정한다. 관측 전용.
- 남은 일: crypto-store는 `v63_slot.sh check`의 clippy 목록에 없어 lead가 따로 clippy. :01분 원인이 확정되면 그 호출을 장벽 밖으로 옮기거나 kline 입력을 먼저 소비하게 고친다.

## 다음

- 컴파일: 23:02 이후 자동 시작(본 트리 미커밋 `rust/` 변경을 `C:/pt/wt_hier`에 옮겨 `v63_slot.sh check` + `crypto-surface` clippy, 로그 `C:/pt/hier_ab/v63_slot.log`) → bundle → tests → release → replay.
- 데스크 수정은 `ui/desk` build 때 반영(지금 :9113 화면은 수정 전).
- 정리: 이번 작업이 만든 임시물 없음(검수는 읽기 전용, 시험 실행 없음).
