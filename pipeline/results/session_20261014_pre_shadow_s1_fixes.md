# 세션 결과 — 섀도우 전 S1 수정 (2026-10-14)

## 목표

- 정민님 지시(10-14): "권고대로 전부 승인, S1부터 수정 착수". 근거 문서는 `session_20261014_pre_shadow_code_review.md`다.
- 승인 범위: S1 6건 → S2 15건 → 결정 D-1(① + 짝 규칙)·D-2(ⓐⓑⓒ)·D-3(ⓐ)·D-4(ⓐⓑ)·D-6(ⓑ)·D-7·D-8(ⓐ) → 엔진·번들 판 올림 → 독립 검수 → 재생 비교. D-5(BNB)는 권고가 없고 되돌릴 수 없는 선택지가 있어 처음엔 보류했고, 10-14 밤 정민님이 매매 제외로 정했다(D-84). D-7은 정민님이 판단을 맡겨 폭 상한 아래 blocking 범위로 정했다(D-85).
- 작업 위치: worktree `C:/pt/wt_hier`(branch `v3/v61-pipeline`, 시작 `6c01e557`). 커밋 `f619cc26`(엔진 v63) → 본 트리 문서 커밋 2건(`1b5f396a`·`58bb645c`)을 합친 `3f74f7bb` → 본 트리(`backtest-v2-5s-checkpoint`) 빨리 감기 병합(10-15 00시, 다른 세션의 미커밋 변경 보존). 상주 기동·배포·재생 실행 없음, 푸시 없음.
- 진행(10-15 00시): S1 6건·S2 15건·결정(STRATEGY D-75~D-85) 코드 작성, 위험 전수 조사 조치, 엔진 v63 판 올림 선언, 본 트리 병합까지 끝냈다. 정민님 지시(10-14 밤)로 컴파일·번들 컴파일·시험·빌드·재생·섀도우는 stockbot 작업이 마무리된 뒤에 한다. **18:20 이후 작성분은 아직 한 번도 컴파일하지 않았다.**

## S1 수정 현황

| ID | 결함 | 수정 | 파일 | 시험 |
|---|---|---|---|---|
| M-1·E-1 | 반대 방향 대기 주문이 살아 있다가 체결돼 반대 재고가 생기고, `opposite_holds`가 영구히 남아 심볼이 동결됨 | ① 대기 증가 주문의 상위 취소 사유에 "반대 방향 재고 있음"(`UpstreamCancel::OppositeInventory`) 추가 ② 분봉 체결 단계에서 반대 재고가 이미 있으면 취소 요청 전 주문은 체결하지 않음(같은 분 경합 차단) ③ 원인(양쪽 재고)이 사라진 심볼은 보류 해제(`OPPOSITE_HOLD_RELEASED`). 서로 상쇄된 재고가 남는 경우는 기존대로 보류 | `crypto-shadow/src/limit_policy.rs` · `kernel/campaign/effects/orders.rs` · `kernel/protection.rs` · `kernel/takeover.rs` | 새 커널 시험 2개(반대 대기 주문 미체결·취소 / 원인 소멸 시 보류 해제) 통과 |
| E-2 | L16 재접촉·L15·L03, 그리고 접근 카드가 사라진 뒤 L02 터치에서 새로 생긴 카드는 셋업의 `LEVEL_APPROACH`가 카드 수명 밖이라 진입 불가 | 셋업 순서에서 접근 사건이 없으면 같은 에피소드의 TOUCH를 접근 근거로 인정(지도도 IDLE에서 바로 닿은 L02에 접근·터치를 함께 낸다). L16 행을 TESTING 국면으로 매핑 | `crypto-scenario/src/bundle/conditions.rs` | 새 시험(L16 카드 셋업 충족·접근 사건 우선) 통과. 기존 시험 1개는 "터치만 있으면 셋업 미충족" 전제를 국면 불일치(L03) 사례로 바꿈 |
| E-3 | 전환 뒤 첫 카드(SB-F·RF-F)가 패키지 부적격으로 거절되면 기록이 남지 않아 그 트랙의 거부형 카드가 끝까지 0 | 코드: F 카드가 패키지 부적격이면 "전환 뒤 첫 카드" 기회를 소진 처리(`last_created` 기록) → 다음 카드는 R. **번들 범위(거부형 번들·레시피가 SB-F·RF-F를 받게)는 판 올림 때 함께 한다(미완)** | `crypto-scenario/src/book/create.rs` | 새 시험 통과. 수정을 되돌리면 실패함을 확인 |
| G-1 | 구역이 사라진 트랙(L19)의 결과 전이와 만료가 같은 마감에 나와, 카드북이 만료를 먼저 처리(T11)하고 트랙도 사라져 HELD 확인 진입이 소실 | 지도: L19 트랙이 분기 판정(HELD·BREAK_FAIL·ACCEPT)을 낸 마감에는 트랙을 유지하고 다음 마감에 LEVEL_EXPIRE(`expire_next_close`). 그 사이 범위 행 없음, 식별 드리프트 재결합도 한 마감 뒤. TEST_TIMEOUT·LEAVE 뒤 만료는 기존대로 같은 마감. 카드북의 T11 순서는 그대로 | `crypto-map/src/lsm/{mod,work,close,intrabar,drift}.rs` | 지도 시험 갱신·추가(유예 만료, TEST_TIMEOUT 즉시 만료 유지, 드리프트 2건) 통과 |
| L-3 (1부) | T 수용 뒤 너머에 blocking이 없으면(BLUE_SKY) 불타기 ① 여지 판정이 이미 지난 T로 대체돼 항상 실패 | 불타기 ①(평가·주문 양쪽)을 MGMT-04 가상 목표(수용한 T의 먼 경계 ± 직전 확정 sTF 레그 높이, 카드와 같은 규칙)로 판정. 확정 레그가 없으면 기존대로 불가 | `crypto-map/src/targets.rs` · `kernel/campaign/manage/{facts,advance}.rs` · `kernel/campaign/entry/pyramid.rs` · `replay/inputs.rs` | 불타기 시험 3개·메이저 구조 시험 5개 통과. 전용 커널 시험 없음(T 수용 + 확정 레그 픽스처 필요) |
| L-3 (2부) | BLUE_SKY에서 관리 목표가 지난 T에 남아 가상 목표 TACTICAL·불타기 ② 불가. 지난 T의 이후 사건(리테스트 접근·LEAVE)이 T 사건으로 읽혀 TACTICAL이 시장가 아래에 걸리고 shadow가 그 나쁜 가격에 maker로 기장할 수 있었다 | T ACCEPT 재계획에서 너머 blocking이 없으면 캠페인 T := 가상 목표(`BlueSkyTarget`, 쓰기 요청 없음 — REPLAN 계약은 목표 뷰 필요). 다음 평가에서 APPROACH 한 번으로 TACTICAL을 건다(이미 닿았으면 안 건다). PROMOTE 응답에도 같은 처리. 불타기 ②·PROVISIONAL·R17 스냅샷·데스크 목표 표시가 가상 목표를 읽는다. 연계 결함 수정: R17이 고른 새 T가 현재 T이거나 mark 뒤면 T 유지·스냅샷만 갱신(쓰기 쪽 "건너뛰기 없음" 규칙 때문에 지난 레벨로 T가 되돌아가던 경로) | `kernel/state.rs` · `state/snapshot/{management,validate}.rs` · `manage/{changes,mod,input,facts,advance}.rs` · `projection/campaigns.rs` | 커널 시험(레벨 13 제거 픽스처: ACCEPT 6h → 가상 목표 > 106, 요청 0, TACTICAL ≥ 가상 목표, 이후 T 사건 = APPROACH 1개)·스냅샷 왕복·거부 시험 작성, 미실행(컴파일 단계) |
| M-2 | 체결 전 카드가 새 TOUCH로 재바인딩되면 논지 기하 ≠ 사이징 기하라 관리 축이 캠페인 끝까지 Unknown | 관리 축 프레임은 소유 식별(캠페인·카드 종류·트랙·sTF)만 확인. 논지 기하와 자기 트랙의 일치는 스냅샷 검증이 계속 본다 | `kernel/campaign/manage/package_axes.rs` | 새 시험(재바인딩 기하에서도 축 TRUE) 통과 |

## S2 수정 현황(15건, 정책 변경 없음)

| ID | 결함 | 수정 | 파일 | 시험 |
|---|---|---|---|---|
| E-4 | D-58 거절이 트리거 소비·SCOUT 무장 뒤 승인 단계에서 나 같은 에피소드 SCOUT·확인을 다시 못 씀 | 새 캠페인 카드는 트리거를 소비하기 전에 D-58 판정(`level_ban::assess_new_campaign`)을 먼저 본다 | `kernel/campaign/mod.rs` | 미실행(컴파일 단계) |
| E-6 | D-57 ② 확인 주문 매분 재페그에서 수량이 줄기만 함 | 재조정 목표 = 승인 수량 이하에서 늘고 줄 수 있음(`resize_target`, 상한 = 원 승인 수량) | `crypto-shadow/src/limit_policy.rs` · `crypto-campaign/src/sizing/mod.rs` · `effects/orders.rs` · `kernel/commitment.rs` | 새 shadow 시험(양방향 재조정·상한) 미실행 |
| E-7 | 깨진 레벨 금지가 어느 레인의 LEVEL_EXPIRE로도 풀림 | 금지에 sTF를 기록하고 그 레인의 만료로만 해제 | `kernel/level_ban.rs` | 단위 시험 통과 |
| G-3 | hazard CONFIRMED 도달 불가(`opposite_accept: false` 고정), rank 1행이 `== High`만 봄 | 방어 구간 역할 이력에서 스윙 뒤 반대 ACCEPT를 읽음 · rank 1행 `hazard ≥ High`, TRANSITION·TURN | `dump/lsm/lines.rs` · `crypto-scenario/src/rank.rs` | rank 시험 통과 |
| G-4 | 가격 안에서 태어난 보조 구간이 접근 없이 다음 1분봉에 TOUCH | 보조 구간 트랙이 가격 안에서 생기면 한 번 떠난 뒤에만 사건(`awaiting_departure`) | `crypto-map/src/lsm/{mod,intrabar,close,snapshot}.rs` | 지도 시험 2건 추가, 미실행 |
| G-5 | 0.25·A_s 조각 건너뛰기가 보조 구간 앵커에도 적용돼 실제 D1 blocking을 건너뜀 | 보조 구간 앵커는 연속 간격 0 | `crypto-map/src/targets.rs` | 시험 없음 |
| M-3 | 체결 직후~첫 sTF 마감 전 Unknown이 `UNKNOWN_UNSUPPORTED`로 증가 차단 · TACTICAL 미체결 TOUCH도 "—" 칸 | 첫 sTF 마감 전은 `AWAITING_OBSERVATION`, TOUCH 미체결 = `AwaitingTactical`(정상 대기) | `crypto-campaign/src/manage/{decision,matrix,cells,input,rows}.rs` · `manage/{package,facts}.rs` | 미실행 |
| M-4 | 시나리오 변경 거절 한 번이 이후 BUILD·PYRAMID를 끝까지 막음 | 거절 표시는 다음 카드 sTF 마감에서 풀림 | `manage/mod.rs` | 기존 시험 갱신 통과 |
| M-5 | 라이브 현재가 경로 손절 슬리피지 1틱 vs 재생 모형 | 재생과 같은 `compute_exit_slip` | `crypto-shadow/src/protection/eval.rs` · `kernel/position_resume.rs` | 미실행 |
| M-6 | T1_NEAR_REJECT 매도가가 호가를 읽지 않아 시장보다 0.25·A_pin 나쁜 가격 | 감축 maker는 최우선 반대 호가(없으면 1분 종가 ± 1틱)와 바닥 중 유리한 값 | `manage/input.rs` | 미실행 |
| M-7 | 펀딩 관측이 +2분 유예 안에 없으면 대체값이 먼저 기장되고 늦은 관측 무시 | 대체 대기 11분(`FALLBACK_WAIT`) | `kernel/funding.rs` | 펀딩 시험 3개 갱신, 미실행 |
| S-2 | 점수 거부가 트리거를 소비하지 않아 같은 트리거가 매분 재채점 | 점수 거부도 트리거 소비 | `entry/{package,trigger}.rs` | 미실행 |
| S-3 | 1분봉 결손 하나가 15분 트리거 계열 6일치를 지워 점수 다일 특성이 꺼짐 | 점수용 15분 이력을 별도 보관(스냅샷 포함, 비어 있으면 15분 계열에서 복원) | `kernel/feed.rs` · `kernel/feed/snapshot.rs` · `entry/package.rs` | 미실행 |
| S-7 | 등급 R이 카드 기준가 기준이라 최우선 호가 진입에서 등급이 부풀려짐 | 호가 가격 단계의 여지·등급은 최우선 호가에서 계산 | `entry/package.rs` | 미실행 |
| L-4 | PYRAMID ① 여지 게이트가 현재 mark 기준(실제 주문가는 리테스트 띠) | 여지 = 계획 리테스트 가격 `min(mark, T.hi + k·A_pin)` 기준 | `manage/advance.rs` · `entry/pyramid.rs` | 미실행 |
## 결정 반영(정민님 승인 = 검수 권고안) → STRATEGY D-75~D-83

| 검수 ID | 채택 | STRATEGY | 구현 | 시험 |
|---|---|---|---|---|
| D-1 | ① + 짝 규칙 | D-76 | `trend.bias_turn`: W1 폴백인데 D1 EMA 배열·기울기가 둘 다 W1 반대면 NEUTRAL·출처 TURN. 짝 규칙(점수 `turn_plain`): TURN이면 국면 배수 1.0, 4H 반대 진입 과열 0. rank 1행 TURN = TRANSITION. 관리의 정렬 판독도 같은 프레임 | 점수 시험 1개 추가, 미실행 |
| D-2 | ⓐⓑⓒ | D-77 | ⓐ 만료된 SCOUT 몫·SCOUT 없이 여는 CONFIRMATION에 SCOUT 몫 1회 이월 ⓑ 깊은 사다리 다리 상자·만료 = 카드 TTL ⓒ SECONDARY 크기 0.7 → 1.0 | 사다리 시험 갱신, 미실행 |
| D-3 | ⓐ | D-78 | 기준 odds = 비용 전 거리비, 기대R = p·(R_net + 1) − 1 | 점수 시험 1개 추가, 미실행 |
| D-4 | ⓐⓑ | D-79 | CounterTrend 국면 배수 없음, 두 번째 조건 trend 0 | 점수 시험 1개 추가, 미실행 |
| D-5 | 매매 제외(10-14 밤 정민님) | D-84 | 상주 레지스트리 5개 항목의 매매 심볼에서 BNB 제외, 수집은 유지 | 미실행 |
| D-6 | ⓑ | D-80 | `card.scout_ttl_from_fill`: 체결 있는 미TRIGGERED 카드 TTL = 첫 체결부터(카드 스냅샷에 첫 체결 시각) | T59 시험 두 arm · 스냅샷 시험 갱신, 미실행 |
| D-7 | 판단 위임(10-14 밤) → blocking 범위 = 잘린 core 부분 | D-85 | `map.blocking_scope = CorePart`(아래 위험 표). 폭 상한 자체를 올리는 안은 진입 구간이 두꺼워져 기각 | 미실행 |
| D-8 | ⓐ | D-81 | 배분 키 앞에 기대R 내림차순 | 배분 시험 1개 추가, 미실행 |
| E-3 번들 범위 | 권고 | D-82 | MJR_REJECTION 1.0.2 변형에 SB-F·RF-F, MAJOR_REJECTION 1.0.16 · SHORT_REJECTION 1.0.3이 사용 | 레시피·번들 컴파일은 컴파일 단계 |
| L-3 2부 + R17 | 권고(S1) + 연계 결함 | D-83 | 관리 BLUE_SKY 가상 목표 + R17 후퇴 방지 + 종가가 완전히 지난 뷰 건너가기(아래 위험 표) | 커널 시험 1개 · 스냅샷 시험 1개 작성, 미실행 |
## 엔진 v63 판 올림(선언 완료, 컴파일 단계 남음)

- 엔진 문자열 `crypto-runtime.kernel.v63`(`replay/kernel_run.rs`, 변경 요약 주석), 보관 목록에 v62 추가(`bundle_cli.rs`).
- 새 선언(LF): 레시피 MJR_REJECTION 1.0.2(변형 + SB-F·RF-F) · 번들 MAJOR_REJECTION 1.0.16 · MAJOR_ACCEPTANCE 1.0.16 · SHORT_REJECTION 1.0.3 · SHORT_ACCEPTANCE 1.0.3 · REFERENCE_A/B 0.54.0 · IND_PULLBACK 1.0.1(엔진 문자열만, 거부형 둘은 변형·레시피 키).
- 버전을 고정한 시험 갱신: `major_structure.rs` · `package_binding.rs` · `package_programs/{limits,mod}.rs` · `strategy_registry.rs`.
- **남은 것(컴파일 단계)**: 레시피 컴파일 → 두 거부형 번들의 `content_hash`(지금 0으로 채운 자리) 기입 → 번들 컴파일 → 상주 레지스트리(`config/v3/strategy_registry.major_draft.v1.toml`) 키·해시 갱신 → `i47_identity` 정책 해시(트렌드·시나리오·점수 정책이 바뀜) 갱신.

## 독립 검수

- opencode muse(`muse-spark-1.3-contributor-free`, xhigh, 읽기 전용 plan 에이전트)에 Rust diff 213KB와 브리프를 주고 실행(20:21~20:28). 처음 두 번은 입력 파일 경로 문제로 실패(작업 폴더 밖 읽기 거부) → 워크트리의 무시 경로 `rust/target/muse_review/`에 입력을 두고 재실행. 결과 반영은 S0~S2만.
- 결과: **S0·S1 0건.** 확인 항목(킬·리스크·reduce-only·no-retreat·이중 기장 없음, 룩어헤드 없음, `R_filled ≤ R0_plan`, G-1 스냅샷 불변식, serde 하위 호환, E-3·E-4·S-2·M-3·M-4 경계)은 문제없음으로 보고.
- **S2 1건 반영**: T ACCEPT 재계획도 새 T가 가격 뒤일 수 있다. 한 봉으로 두 레벨을 뚫으면 두 레벨이 같은 마감에 ACCEPT되고, 다음 레벨 V가 T가 된 뒤 V의 ACCEPT를 다음 step이 못 봐 T가 가격 뒤에 고정된다. 수정: 커널은 같은 마감에 ACCEPT되고 sTF 종가가 이미 지난 다음 blocking 뷰를 건너 다음 T를 찾는다(`walk_accepted_chain`, 재계획·PYRAMID ① 판정·게시 공통), 쓰기 쪽 "건너뛰기 없음" 검증도 같은 마감 ACCEPT 뷰는 통과(`crypto-scenario/src/book/change.rs`). muse 제안(가격 뒤면 BLUE_SKY로)은 앞에 실제 blocking이 있으면 무시하게 돼 채택하지 않았다. 커널 시험 1개 추가(레벨 12·15 동시 돌파 → T = 13). **이 연쇄 수용 규칙(`walk_accepted_chain`)은 위험 조사 단계에서 "종가가 완전히 지난 뷰는 ACCEPT 사건 없이도 건너간다"(`walk_passed_views`, 쓰기 쪽 같은 규칙)로 대체했다(아래 위험 표 'R17 앞 장애물').**
- **S3 1건 반영**: 첫 체결 기준 TTL일 때 만료 시각 계산도 같은 기준으로(`book/lifecycle.rs`, 현재 동작 영향 없음).
- 내부 재검토(컴파일 전) 반영: ① BLUE_SKY 인공 APPROACH가 R11의 "구축 중 T 사건이면 대기 증가 회수" 조항에 걸려 ACCEPT 때 게시한 PYRAMID ①을 1분 뒤 취소하던 경로 → `TargetFacts::synthetic_approach`로 그 조항만 제외 ② 이후 CancelIncreases로 TACTICAL이 지워지면 다시 걸 기회가 없던 문제 → 미도달·TACTICAL 없음이면 카드 sTF 마감마다 한 번 다시 APPROACH ③ clippy `large_enum_variant` 대비 큰 변형 Box ④ `major_structure` 시험이 레시피 1.0.0을 넣고 1.0.16 번들을 컴파일하던 고정 → 1.0.2 ⑤ **번들 컴파일이 v58~v62 보관 번들을 현재 `ScenarioPolicy`로 재컴파일·대조**하는데 이번에 정책 직렬화(SECONDARY 0.7→1.0, TTL 첫 체결 기준)가 바뀌어 "불변 산출물 다름"으로 전체 거부될 경로 → `ScenarioPolicy::before_v63()`(v58~v62)·v57 이하는 그 값 + 비상 0.5로 `for_engine` 분리(`before_v58()` 시험 픽스처는 그대로).
- muse 2차(검수 뒤 바꾼 관리 목표 코드만, 21:00): S0 1건 — 감축 maker 호가 대체값(1분 종가 ± 1틱)이 `available_at` 필터 없이 마지막 봉을 읽음 → 커널 1분 피드는 매 step 그 시각까지의 봉만 받아 실제 미래 봉은 없지만, 펀딩 판독과 같은 인과 필터를 넣음. S1 1건 — 한 봉 다중 관통(MGMT-02) 때 ACCEPT 보호선 바닥이 가장 먼 수용 구역 기준이어야 하는데 커널이 `also_accepted`를 늘 비워 보냄(기존 공백) → 연쇄 수용 목록으로 채움(`read_accepted_chain`). S2 3건 — 쓰기 쪽 연쇄 확인에 "종가가 지났는가"가 없음 → 추가(커널과 대칭) · `read_trend_frame`이 판독 줄의 편향을 그대로 쓰는 것은 D-76(편향이 어디서나 같은 프레임) 의도라 유지 · 확정 레그가 없어 BLUE_SKY를 못 만든 경우 T가 지난 레벨에 남고 다시 시도하지 않음 → 드묾(1,500봉 이력), 남는 위험으로 기록.

## 위험 전수 조사와 조치 (10-14 밤, 정민님 "지금 해결 가능한 건 지금, 섀도우에서 볼 건 섀도우에서")

정민님 지시: BNB 제외, 남은 위험을 코드로 조사해 지금 고칠 수 있는 건 고치고 섀도우에서 볼 건 섀도우로, D-7은 판단해서 진행, 워크트리를 main 트리에 병합. 컴파일·빌드·시험·섀도우는 stockbot 마무리 뒤.

| 항목 | 조사 결과 | 조치 | 시점 |
|---|---|---|---|
| D-5 BNB | 2026-03-28 이전 이력이 FINAL 검증 셀이라 지도 2027-03까지 0 | 상주 레지스트리 매매 심볼에서 BNB 제외, 수집 유지(STRATEGY D-84) | 지금 ✅ |
| D-7 폭 상한과 blocking | D-48 폭 상한 분할이 D-45 군집을 쪼개 조각마다 스윙 1개 → blocking 소실 | `map.blocking_scope = CorePart`: 폭 상한 조각의 blocking은 잘려 나온 core_cap 부분(= D-45가 보정된 v59 뷰) 기준. 분할 결과는 그대로(두 단계 분할 = 같은 분할). 폭 자체 상향은 진입 구간이 두꺼워져 기각(D-85) | 지금 ✅, 효과는 재생·섀도우 |
| 반대 방향 같은 분 체결 | 체결은 루프 안에서 즉시 재고 반영 → 같은 분 두 번째는 막힘(양쪽 보유 없음). 어느 쪽이 먼저인지가 의도 해시 순서(임의) | 봉 경로 관례로 평가 순서: 양봉 = 매수 지정가 먼저, 음봉 = 매도 먼저 | 지금 ✅ |
| 커널·쓰기 쪽 인접 뷰 | 커널 `lo > hi`, 쓰기 쪽 `lo >= hi` → 맞닿은 blocking 뷰가 있으면 재계획 거절 | 커널을 `>=`로 | 지금 ✅ |
| R17 앞 장애물 | 진입 띠에 가까운 옛 레벨이 가격 뒤에 있으면 새 장애물로 T를 못 옮김(후퇴만 막던 상태) | "종가가 완전히 지난 뷰는 건너간다"를 T 수용·R17 재계획 공통 규칙으로(커널 `walk_passed_views`, 쓰기 쪽 같은 규칙). 연쇄 수용 규칙을 대체. 함께 ACCEPT된 구역 목록(보호선 바닥)은 유지 | 지금 ✅ |
| O-1 정각 1분봉 지연 | 결손 = 장벽(+12 s)까지 1분봉 미도착. 재생 step은 H1 마감도 수 ms(p99 약 20 ms)라 커널 계산은 원인 아님. 원장 WAL 체크포인트는 busy_timeout 0이라 원인 아님. 봉인은 별도 블로킹 스레드. 실가동 전용 경로(원장 기록·readmodel·deskfeed·롤업) 중 하나가 정각에 dequeue 소유자를 붙잡는 것으로 추정 | dequeue 소유자 호출이 2초 넘으면 시각·백로그와 함께 로그(`recorder slow owner call=…`) | 계측 지금 ✅, 원인 확정·수정은 섀도우 |
| O-4 deskfeed 권한 오류 | 데스크가 읽는 순간 Windows가 `os.replace`를 거부(WinError 5) → 예외가 스트림을 끊고 재연결 | 그 프레임만 건너뛰고 스트림 유지(`crypto_book_relay.py`) | 지금 ✅ |
| O-4 relay 2중 실행·surface debug 빌드·봉인 압박 | 프로세스·빌드 상태 | 배포 때 정리(프로세스 조작은 승인 사항) | 배포 |
| 체크포인트 36MB | 저장 정책 경보 8MB/개(경보만), 하드 상한 768MiB → 기록 실패 위험 없음 | 경보 기준 재검토 | 섀도우 |
| O-2 원장 회전 | 정책상 "30일 실측 성장 × 365 ≥ 1GB"면 월 회전 구현 의무, 상한 도달은 경보만 | 섀도우 30일 실측 뒤 구현 | 섀도우 |
| BLUE_SKY 확정 레그 없음 | 1,500봉 이력이라 사실상 도달 불가 | 퍼널 `manage:BLUE_SKY_NO_LEG`로 관찰 | 섀도우 |
| G-1 드리프트 재결합 한 마감 지연 | 보류 만료 설계의 대가 | 관찰 | 섀도우 |
| D-67 진입 빈도 | v60 하루 약 6건 | 재생·섀도우로 측정(4심볼 합산) | 재생·섀도우 |
| O-5 커널 시험 v59 arm 고정 | v60~v63 기본값 통합 시험 없음 | 시험 단계에서 | 시험 |
| 3.1년 재생 | 메모리 하한 | stockbot 마무리 뒤(정민님 지시) | 나중 |

## 실행한 시험과 결과

공용 호스트 규약대로 `C:/pt/hier_ab/cargo_guard.ps1`(-j1, 낮은 우선순위, 별도 target)로만 실행했다. stockbot 리드가 crypto 세션에 18:20까지 슬롯을 주었고, 요청에 따라 메모리 정지선을 512MB에서 1.5GB로 올렸다(`cargo_guard.ps1` 기본값, `cargo_slot` = `2026-10-14 18:20`).

| 대상 | 결과 | 비고 |
|---|---|---|
| crypto-map 전체 | 127 통과 · 0 실패 | G-1·L-3 반영 뒤 |
| crypto-scenario 전체 | 240 통과 · 6 실패 | 6건 = `recipe_packages` 워크트리 CRLF(기존, `cf435d68` 기록과 같은 원인) |
| crypto-shadow · crypto-campaign 전체 | 51 · 146 통과, 실패 0 | |
| crypto-runtime `terminal_order_source` | 15 통과 · 1 실패 | 실패 = `orphan_takeover…` `RegistryError`(04:04 실행에도 같은 오류) |
| crypto-runtime 앞 24개 바이너리 | 160 통과 · 10 실패 | 10건 모두 워크트리에 데이터 레이크·입력 매니페스트가 없어 나는 환경 실패 |
| crypto-runtime `kernel_pyramid` · `major_structure` | 3 · 5 통과 | L-3 1부·M-2 컴파일 포함 |
| crypto-runtime 나머지 가벼운 67개 대상 | 165 통과 · 38 실패 | 37건 = 레이크·매크로 달력·입력 매니페스트 부재(환경), 레지스트리 호환·`margin source` 등 04:04에도 있던 실패. 1건(`major_kernel` `authored_packages…`)은 시험 픽스처가 v62에 없는 번들 1.0.8을 찾는 HEAD 문제(제 수정과 무관한 카탈로그 조회 오류) |
| G-1 회귀 발견·수정 | `kernel_first_trade`가 "live inactive phase carries pending expiry"로 실패 → 지도 스냅샷 규칙이 유예 만료 표시가 있는 IDLE 트랙을 허용하도록 고치고, 유예는 보류 만료와 함께만 있도록 규칙 추가, 드리프트 유예도 보류 만료로 표시 | 수정 뒤 `kernel_first_trade` 실패는 기준선과 같은 "pending stage"로 돌아옴, 지도 127 통과 |
| M-2 새 시험 포함 `package_binding` 관리 축 | 3 통과 | |
| 무거운 대상 | 미실행 | `kernel_book_partial`은 메모리 정지선에 걸려 중단. `kernel_order`·`kernel_stream_campaign`·`kernel_market_timing`·`kernel_core5_capital`은 슬롯 종료로 미실행 |

## 남은 일과 위험

**본 트리 상태(10-15 00시)**: 코드는 최신 선언이지만 **빌드 전**이다. 18:20 이후 작성분은 컴파일하지 않았고, 거부형 번들 2개(MAJOR_REJECTION 1.0.16·SHORT_REJECTION 1.0.3)의 `content_hash`는 0 자리, 상주 레지스트리는 v62 번들 키에서 BNB만 뺀 상태다. **이 트리로 상주를 재기동·배포하면 안 된다**(번들 검증에서 거부되거나 v62 번들로 뜬다). 로컬 `main`도 이 문서 커밋으로 빨리 감았다(이전 `6c025451`, 푸시 안 함).

1. **컴파일 단계(stockbot 마무리 뒤, 정민님 지시)**: `bash C:/pt/hier_ab/v63_slot.sh check`(crypto-py 검사 + 크레이트별 clippy `-D warnings`) → 컴파일 오류 수정 → `bundle`(레시피 컴파일 → 거부형 번들 content_hash 기입 → 번들 컴파일 → 상주·재생 레지스트리 키·해시 기입, `v63_fill.py`) → `tests`(크레이트 전체 + 런타임 표적) → `release` → `replay`(8월 11일 기능 확인, `v63_accept.py`로 v60 대비). 실행 위치는 스크립트 기준인 worktree `C:/pt/wt_hier`이고, 고친 것은 본 트리로 빨리 감기 병합한다. 공용 호스트 규약(`cargo_guard.ps1`: -j1·낮은 우선순위·별도 target·시작 3GB·정지선 1.5GB·18:25~23:00 금지)은 그대로다. 만료된 `cargo_slot`은 10-15 00시에 지웠다.
2. 번들 컴파일 뒤 `git status strategies/`에 새 8개 경로 외 변경이 있으면 멈춘다(보관 번들 불변). `i47_identity`는 트렌드(`bias_turn`)·시나리오(`rank_mult_secondary`·`scout_ttl_from_fill`)·점수(V63) 정책 해시가 바뀌어 실패할 것이고, v62 선례처럼 바뀐 항목을 명시해 갱신한다.
3. **섀도우에서 볼 것**(위험 표 '섀도우' 행): O-1 정각 1분봉 지연 원인(계측 `recorder slow owner call` 로그로 확정 → 수정) · O-2 원장 회전(30일 실측 성장) · 체크포인트 경보 기준 · `manage:BLUE_SKY_NO_LEG` 빈도 · G-1 드리프트 재결합 한 마감 지연 · D-67 진입 빈도(4심볼) · D-85 blocking 효과.
4. **배포 때 할 것**(프로세스 조작은 정민님 승인): relay 2중 실행 정리 · surface release 빌드 · 봉인 압박 확인 · 새 genesis 절차(봉인 Tape 포함 보관 이동).
5. **시험 단계**: O-5 커널 시험 픽스처가 v59 arm 고정 → v63 기본값 통합 시험 추가.
6. **나중**: 3.1년 재생(성과 판정 근거, D-68)은 stockbot 작업이 안정적으로 끝난 뒤(정민님 지시). 10-13에 호스트 메모리 하한으로 5회 중단된 이력(O-3)이 있어 그때도 메모리 여유를 먼저 본다.
7. **남는 위험(코드, 알고 둔 것)**: M-1 같은 분 양방향 체결 순서는 봉 경로 관례(양봉 = 저가 먼저 → 매수 먼저)로 정했다. 실제 경로가 반대인 봉에서는 다른 쪽이 체결됐을 수 있다(1분봉 한계이고, 양쪽 동시 보유는 계속 막힌다) · G-1 드리프트 재결합은 한 마감 뒤, 그 사이 단계는 NO_TRACK · G-5 전용 시험 없음 · BLUE_SKY 확정 레그 없음(1,500봉 이력이라 드묾)이면 T가 지난 레벨에 남고 다시 시도하지 않는다.

### 병합하지 않은 브랜치·worktree (10-15 확인)

> **10-15 정리로 처리됨**(정민님 "미커밋 전부 커밋하거나 정리"): `4ec3e04a`는 병합(`85af5c84`), 나머지 worktree·브랜치는 삭제(백업 `data/backups/cleanup_20261015/`). 상세 = `session_20261015_worktree_cleanup.md`. 아래 표는 그 전 판정 기록이다.

| 대상 | 내용 | 판정 |
|---|---|---|
| `data/kraken-ingest-20260916` · `feature/lab-r6-validation`(`4ec3e04a`) | 09-16 LAB Kraken 재표본 수정(입력 순서·빈 버킷, manifest 재생성 + 무결성 시험) | **본 트리에 없음.** worktree가 아니라 별도 연구 브랜치이고, LAB 코드 변경은 정민님 결정 사항(AGENTS §11). 병합하면 무결성 시험을 다시 돌려야 해 시험 단계에서 결정 |
| worktree `C:/pt/wt_i43f`·`C:/pt/wt_i43f2`(임시 커밋 `5bf69b4f`, 미커밋 33·28파일) | 10-05 I43 F 작업 중 사본 | `02ba37c1`(I43 F~I46)로 본선에 들어감(`has_terminal_source_pending`·`assess_readiness`·`compute_exit_slip` 본 트리 존재 확인). 대체됨, 손대지 않음 |
| `gpt/live-ui-polish-20260922` · `gpt/current-desk-ui-polish` | 09-22 Codex 데스크 | 데스크 v8(`650dc2ac`)로 대체 |
| `claude/bold-hertz-b3d503` | 08-17 Arm A 엔진 MANIFEST 해시 | 지금 트리와 맞지 않는 옛 해시 |
| wt_ladder · wt_m15 · wt_ui_vnext · crypto-baseline-ab · crypto-scenario-v1 | 커밋은 모두 본 트리에 포함 | 미커밋 파일은 각 작업 소유라 그대로 둠. wt_ladder·wt_m15는 깨끗해서 정리 가능(승인 사항) |
