# 섀도우 뼈대 완성도 코드 감사 — 2026-10-08

## 1. 결론과 확인 범위

**현재의 `map → scenario → campaign 승인 → shadow` 큰 흐름을 폐기할 근거는 없다. 다만 “전략 패키지만 나중에 잘 만들면 된다”고 마감하기에는 판단 전달·관측 정합성에 실제 결함이 있고, 패키지가 바꿀 수 있는 전략 범위도 더 명확히 정해야 한다.**

특히 다음을 구분해야 한다.

1. **지금 고쳐야 할 연결 결함:** 데스크가 엔진 카드 대신 자체 시나리오·미진입 이유를 계산한다. 하트비트와 판단 시각을 혼동한다. 여러 세대의 조회 결과가 섞이거나 잘릴 수 있다. 지도 뷰의 의미가 화면 전달 중 바뀐다.
2. **뼈대에서 확정해야 할 지원 계약:** 관측 구역과 거래 앵커의 구분, 패키지 간 선택 시점, 거절 후보의 재평가 조건, 패키지가 소유할 관리 정책, 데이터가 각 판단 단계에서 소비되는 범위.
3. **전략 연구로 남길 내용:** 어떤 지지·저항이 돈이 되는지, confluence 가중치, 반전 확인 수치, 익절 비율의 최적값, 승률·경제성. 이를 뼈대 완료의 선행 연구로 확대하지 않는다.

“봇은 정확하고 화면만 틀렸다”는 결론도 성립하지 않는다. 이 감사에서 확인한 것은 특정 화면 오류, 현재 코드의 지원 범위, 아래 시각의 관측 상태다. 봇의 경제성이나 모든 상황의 판단 정확성을 입증하지 않았다.

### 감사 기준

| 항목 | 범위 |
|---|---|
| 요청 | 뼈대 완성 전에 더 구체적으로 완성할 사항을 코드 근거·대안·인수 조건과 함께 문서화 |
| 코드 기준 | `850c1c1631cea92d9fdb7a69b58b739c3af26ad8`의 작업 트리. 시작 2026-10-08 00:58 KST, 본문 근거 수집 01:11 KST까지 |
| 엔진 선언 | `crypto-runtime.kernel.v58` — [kernel_run.rs:107](../../rust/crypto-runtime/src/replay/kernel_run.rs#L107). 실행 중 바이너리의 빌드 동일성을 별도로 증명한 것은 아님 |
| 읽은 경로 | Rust map/scenario/bundle/registry/entry/manage/checkpoint/projection/surface, Desk 데이터·시나리오·상태 표시, 관련 테스트와 권위 문서 |
| 실행한 확인 | 원본 JS 함수의 격리 메모리 재현 5건, 기존 로컬 surface의 GET 표본 6개 경로, 코드·경로 검토 |
| 변경 | 이 결과 문서만 작성. 전략·런타임·UI·설정은 수정하지 않음 |
| 실행하지 않은 것 | Rust 빌드·회귀 테스트, 재생 러너, 봇 기동/중지/재기동, kill 변경, 주문, 설치, 커밋·배포, 브라우저 DOM 검수 |

기존 수정 `config/v3/resident.toml`, `research/lab/backtest/target_playbooks_v1/integration/timeframes.py` 및 다른 작업의 미추적 파일은 보존했다. 종료 점검 중 live recorder의 publication/recovery 관련 파일 4개에도 다른 작업의 수정이 관측됐으며 건드리지 않았다. 따라서 저장소 전체가 감사 내내 동결됐다고 주장하지 않는다. 운영 상태도 계속 변할 수 있으므로 아래 실측은 해당 시각의 표본으로만 읽는다.

권위는 [STRATEGY D-39·D-40·D-43](../../STRATEGY.md#L70), [ARCHITECTURE §2-1](../../ARCHITECTURE.md#L170), [PLAN의 기존 실행 항목](../../PLAN.md#L144)이다. 이 문서의 F 번호는 **감사 결과 식별자**이며 새 실행 큐나 승인된 설계 변경이 아니다. 이전 화면 현상 재현은 [별도 진단 결과](session_20261008_scenario_desk_diagnosis.md)에 있다.

## 2. 이미 있는 구조 — 다시 만들 필요가 없는 부분

| 기능 | 확인한 생산자 → 소비자 | 이번 판정 |
|---|---|---|
| 구역 기반 지도 | [zone.rs:158](../../rust/crypto-map/src/producers/zone.rs#L158)의 ATR 기반 swing band → views → [targets.rs:69](../../rust/crypto-map/src/targets.rs#L69)의 위·아래 적격 구역 선택 | 단일 가격선만 탐지하는 엔진이 아님 |
| 양방향 가설 | [pairing.rs:36](../../rust/crypto-scenario/src/pairing.rs#L36)의 `SB↔SX`, `RF↔RB` → [book/create.rs:188](../../rust/crypto-scenario/src/book/create.rs#L188)에서 종류별 생성 평가 | 반등·붕괴 및 저항 반락·돌파의 짝이 이미 있음. 각각 거절될 수 있으므로 항상 두 카드가 생성되는 것은 아님 |
| 반전·발화 구분 | `LEVEL_HELD/BREAK_FAIL`과 `ACCEPT`의 분기 → lifecycle 전이. `BREAK_FAIL`은 SB-S/RF-U 변형으로 연결 | “반전 계층 자체가 전혀 없다”는 진단은 코드와 다름. [pairing.rs:45](../../rust/crypto-scenario/src/pairing.rs#L45) |
| 패키지 조건의 실제 소비 | 선언 → typed IR → registry 생성 판정 → entry 후보 평가 → management 판정 | 이름만 등록한 플러그인은 아님. [cards.rs:116](../../rust/crypto-runtime/src/strategy_registry/cards.rs#L116), [entry/package.rs:145](../../rust/crypto-runtime/src/kernel/campaign/entry/package.rs#L145), [manage/package.rs:204](../../rust/crypto-runtime/src/kernel/campaign/manage/package.rs#L204) |
| 미확인·만료 근거 차단 | `available_at/valid_until` → 3값 논리 → pinned review·entry 평가 | `Unknown`을 자동 참으로 만드는 구조가 아님. 기존 카드의 invalidate가 Unknown이면 신규 진입을 보류하며, False 근거가 다시 확보되면 회복 가능. [program.rs](../../rust/crypto-scenario/src/bundle/program.rs), [package_review.rs:95](../../rust/crypto-scenario/src/book/package_review.rs#L95) |
| 교체와 복구 신원 | registry 세대·내용/IR hash → original pin 조회 → checkpoint의 config/source/ledger 결속 검증 | 기존 캠페인에 새 패키지를 몰래 덮어쓰지 않는 경계가 있음. [snapshot/binding.rs](../../rust/crypto-runtime/src/kernel/snapshot/binding.rs), [snapshot/restore.rs:42](../../rust/crypto-runtime/src/kernel/snapshot/restore.rs#L42) |
| 지연 입력의 신규 진입 금지 | late minute 판정 → `LATE_BARS_NO_ENTRY`; 그 앞에서 기존 캠페인 관리 수행 | 지연 이력을 현재 신호로 진입시키지 않는 장치를 보존해야 함. [campaign/mod.rs:160](../../rust/crypto-runtime/src/kernel/campaign/mod.rs#L160) |

관련 테스트 코드도 존재한다. 예를 들어 [패키지 교체·기존 pin 복구](../../rust/crypto-runtime/tests/strategy_registry.rs#L116), [Unknown invalidation 회복 및 체결 카드 보존](../../rust/crypto-runtime/tests/package_programs/lifecycle.rs#L99), [실제 관리 사건 소비](../../rust/crypto-runtime/tests/package_programs/management_axes.rs#L109), [원장 suffix 복구](../../rust/crypto-runtime/tests/kernel_checkpoint_recovery.rs#L117)다. **이번에 재실행하지 않았으므로 현재 통과 증거로 표기하지 않는다.**

## 3. 우선순위와 기존 작업 소유

| ID | 발견·완성할 계약 | 성격 | 처리 시점 / 기존 소유 |
|---|---|---|---|
| F01 | 엔진 카드·이유와 데스크 자체 계산의 분리 | 확인된 연결 결함 | 뼈대 마감 전 · I35/I45 |
| F02 | 생존·판단 진행·시세 신선도·진입 권한의 독립 표시 | 코드 및 실제 응답에서 확인 | 뼈대 마감 전 · I34-b/I35 |
| F03 | 페이지·축의 동일 판단 묶음 보장, 잘림 명시 | JS 재현 / 축 간 문제는 코드상 위험 | 뼈대 마감 전 · I34-b/I35 |
| F04 | 구역 identity·TF·blocking·내부 가격 위치 보존 | JS 재현 및 projection 누락 확인 | 뼈대 마감 전 · I35 |
| F05 | 카드가 없어도 실제 평가·거절·입력 결손을 설명 | 원장→projection→UI 전달 부족 | 뼈대 마감 전 · I42/I43/I35 |
| F06 | 관측 구역·앵커·목표·트리거의 적격 범위 분리 | D-43의 의도된 정책 및 패키지 표현 제한 | 지원 계약을 뼈대에서 확정 · I40/I42/I48 |
| F07 | 패키지 우선순위를 적용하는 단계와 독점성 | 현재 동작 확인, 정책 선택 필요 | 다중 패키지 인수 전 · I41/I42/I45 |
| F08 | 거절 후보의 회복·재평가 기회와 중복 방지 | 이벤트 기반 수명 계약의 제한 | 수명 인수에서 명시 · I42/I44/I45 |
| F09 | 공통 안전 규칙과 패키지별 경제적 관리 정책 | 현 지원 범위 제한 | 전체 패키지 완료 판정 전 · I40/I43/I45 |
| F10 | 데이터 수집·선택·평가·실제 사용의 지원 계약 | 일부 데이터/술어 지원 제한 및 표시 부족 | 뼈대 계약·대표 소비 인수 · I40/I42/I43/I48 |

F01~F05는 전략 수치 연구로 미룰 이유가 없다. F06~F10은 모든 전략을 지금 구현하라는 뜻이 아니다. **지원할 선택지와 지원하지 않을 선택지를 확정하고, 허용한다고 선언한 선택지가 실제로 작동하는 데까지** 뼈대가 책임져야 한다.

## 4. 확인된 연결 결함

### F01. 엔진 계획서와 미진입 이유를 데스크가 다시 만든다

**경로와 근거**

- Rust의 [projection/cards.rs:7](../../rust/crypto-runtime/src/kernel/projection/cards.rs#L7)는 실제 카드의 `card_id/revision/package pin/lifecycle/entry/SL/T1/T2/net_room/creation_source/trigger_source/review`를 이미 만든다.
- [data.js:69](../../ui/desk/src/lib/data.js#L69)는 `cardbook`을 가져온다. 그러나 [desk.js:40](../../ui/desk/src/lib/desk.js#L40)의 `scenarios()`와 [179](../../ui/desk/src/lib/desk.js#L179)의 `plans()`는 별도 ATR·가격·구역으로 진입/손절/목표/R을 계산한다. [699](../../ui/desk/src/lib/desk.js#L699)의 `candidates()`도 자체 방향·거리·R 필터를 적용한다.
- 이때 화면의 R은 `abs(target-entry)/abs(entry-stop)`다. 실제 카드의 비용을 반영한 `net_room` 및 단계별 여지 판정과 동일한 값이 아니므로, 같은 R 표기로 봇의 적격/탈락을 대신 판단해서는 안 된다.
- [desk.js:773](../../ui/desk/src/lib/desk.js#L773)의 미진입 표는 실제 패키지 평가 대신 `scenarios(s).list.find(x => x.best)`로 사유를 만든다. “가격이 구역 밖”, “트리거 대기” 등이 실제 봇의 최종 거절 사유라는 보장이 없다.
- [815](../../ui/desk/src/lib/desk.js#L815)는 활성 패키지와 카드 수를 붙이고 “이 패키지 진입 규칙으로 계산”이라고 표시하지만, 위 JS 함수는 봉인 IR을 실행한 결과가 아니다. `cardbook`은 이 경로에서 주로 개수로 소비된다.
- [ARCHITECTURE:208](../../ARCHITECTURE.md#L208)은 surface/desk가 projection을 읽고 판단을 재계산하지 않는다고 정한다.

**영향:** 화면에 보이는 LONG의 상태·R·목표와 실제 봇의 입장 사이에 인과 관계가 끊긴다. UI의 전략 점수만 고쳐도 같은 오해가 다시 생긴다. 화면이 명령을 직접 실행한다는 뜻은 아니다.

**완성 방법:** 기본 시나리오 카드와 미진입 사유는 Rust의 실제 판단을 표시한다. 관찰용 분석을 유지한다면 이름·출처·시각·선택 근거가 독립된 화면 자료임을 표시하고, 봇의 진입 가능 여부를 대신 설명하지 않는다. 실제 카드가 없는 경우 카드 0·평가 보류·미지원·조회 실패를 각각 표시한다.

**인수 조건:** 동일 cut에서 engine card의 ID·pin·revision·가격·상태·사유가 API와 Desk까지 보존된다. UI에 강제로 다른 과거 피드 가격을 넣어도 봇 카드의 진입/손절/목표가 달라지지 않는다. `cardbook=EMPTY`이면 자체 계산을 실제 봇 카드로 대체하지 않는다.

### F02. heartbeat·판단 시각·시장 입력 시각을 혼동한다

**코드 근거:** [projection.rs:93](../../rust/crypto-runtime/src/projection.rs#L93)는 같은 판단 cut에서도 health heartbeat만 갱신하며, [166](../../rust/crypto-runtime/src/projection.rs#L166)의 `stamp_heartbeat()`가 `heartbeat_us`를 기록한다. 원래 `as_of/ledger_ref`를 바꾸지 않는 것은 올바르다. 반면 [surface/routes.rs:178](../../rust/crypto-surface/src/routes.rs#L178)는 `now - snapshot.as_of`를 `heartbeat_age_s`로 내보내고 `runtime_live`를 결정한다.

또한 `autotrade_on = authority_mode == CLEAR`이며 입력 준비·판단 지연과 독립적이다. [desk.js:267](../../ui/desk/src/lib/desk.js#L267)은 이를 “자동매매 켜짐”, “봇 실시간”으로 표현한다. CLEAR는 허가 상태이지 지금 전략이 진입 가능하다는 증거가 아니다.

**실제 GET 표본 — 2026-10-08 01:08:10 KST, `127.0.0.1:9113`**

| 관측 | 값 | 해석 |
|---|---|---|
| health metadata `as_of` | 00:40:41 KST | 마지막 게시된 판단 cut |
| runtime `heartbeat_us` | 01:07:59 KST | 관측 약 11초 전 heartbeat |
| `/control.heartbeat_age_s` | 1,648초 | 실제로는 위 판단 cut의 나이 |
| `/control.runtime_live` | false | 신선한 heartbeat와 어긋남 |
| assets BTC `price_basis` | `LAST_1M_CLOSE` | 최신 거래 체결가가 아닌 봉 종가 |
| BTC `price_as_of/last_close` | 00:39:00 KST, 약 1,750초 전 | BTC 표본의 가격 입력도 오래됨 |
| `cardbook` | `EMPTY`, total 0 | 해당 projection에는 카드 행이 없음 |
| 활성 package | MAJOR_ACCEPTANCE / MAJOR_REJECTION 1.0.11 | 등록 상태. 매매 적격·경제성 보증 아님 |
| authority | `Entries`, reason `genesis` | [authority.rs](../../rust/crypto-domain/src/authority.rs)의 신규 위험 차단 상태 |
| whynot | `trigger:LATE_BARS_NO_ENTRY`, 11,895 | 누적 평가 횟수. 11,895건의 매매 기회를 놓쳤다는 뜻이 아님 |

자산은 첫 페이지의 BTC summary만 사용했다. 다른 심볼의 최신성을 이 표본으로 일반화하지 않는다. 프로세스 생존 여부 자체를 `ctl status`로 다시 판정하지 않았고, 원천 지연의 원인은 이번 감사에서 확정하지 않았다.

`health.state=READY`도 전체 거래 준비를 뜻하지 않는다. [kernel/projection.rs:278](../../rust/crypto-runtime/src/kernel/projection.rs#L278)의 runtime 상태는 ledger queue 저하 여부를 중심으로 만들며, [212](../../rust/crypto-runtime/src/kernel/projection.rs#L212)의 자산 READY는 데이터 존재 여부에 가깝다. 현재 UI에서 의미를 넓혀 읽으면 안 된다.

**완성 방법:** 다음 시각/상태를 owner가 별도로 제공하고 표시한다: 프로세스 heartbeat, 마지막 확정 판단 cut, 심볼별 마지막 확정 봉/체결 및 수신 시각, catchup 진행, 패키지별 필수 입력 준비, authority. 데이터 지연은 실제 feed 정책을 기준으로 판단하며 UI에 임의 임계값을 추가하지 않는다. 기존 late/gap 차단은 완화하지 않는다.

**인수 조건:** heartbeat만 진행하고 봉이 멎으면 “프로세스 응답 있음 / 판단 정체 / 시장 입력 지연 / 신규 진입 제한”을 구분한다. 정상 최신 cut에서도 kill=Entries면 차단을 표시한다. 오래된 CLEAR snapshot은 현재 진입 허가로 오인되지 않게 한다. catchup 종료 후 현재 봉으로 정상 평가가 이어지는지는 기존 상주 인수에서 증명한다.

### F03. 페이지를 읽는 동안 세대가 바뀌거나 행이 잘려도 정상 성공으로 반환한다

**경로:** [surface/routes.rs:240](../../rust/crypto-surface/src/routes.rs#L240)의 PageQuery는 page/size만 받는다. 각 요청이 reader의 최신 snapshot을 다시 읽는다. [data.js:12](../../ui/desk/src/lib/data.js#L12)는 첫 페이지의 gen만 보존하고 뒤 페이지의 일치 여부를 검사하지 않는다. 최대 40×200=8,000행 뒤에도 완료 여부 없이 반환한다. Rust projection의 축별 행 상한은 50,000이다.

**원본 JS 메모리 재현 결과:**

| 입력 | 실제 반환 |
|---|---|
| page 0: gen 11, key 0~199 / page 1: gen 12, key 199 / total 201 | gen 11로 보고, rows 201, 고유 key 200, 두 cut 혼합 |
| total 8,001, 페이지마다 200행 | 40회 조회 후 rows 8,000, state READY, 오류 없음 |
| 응답에 `ledger_ref/reason_codes` 포함 | `axis()` 반환에서 두 필드가 보존되지 않음 |

축 간에도 [projection.rs:156](../../rust/crypto-runtime/src/projection.rs#L156)가 각각 publish하고 Desk가 병렬 조회한다. 중간 갱신/부분 게시 중 서로 다른 cut을 읽을 수 있다. 이번에 그 부분 게시 장애를 주입하지 않았으므로 **축 간 혼합은 코드상 위험으로 분류**한다.

주의: health는 heartbeat만으로 세대가 증가한다. 실제 표본도 health gen 2414, 나머지 gen 2382지만 `as_of`는 같았다. **모든 축의 gen 숫자를 같게 요구하는 수정은 잘못이다.** 동일 판단 cut/원장 참조/정책 신원과, 독립된 관측 heartbeat를 구분해야 한다.

**완성 방법:** 서버가 generation을 고정한 페이지 토큰 또는 immutable snapshot 조회를 제공한다. UI는 같은 축의 세대·중복 key·총행 수를 검증하고, 상한 도달 시 `INCOMPLETE`를 명시한다. 여러 축은 공통 decision/ledger cut에 결속시키거나 불일치를 노출한다. 기존 Arrow snapshot/reader를 재사용하며 UI polling마다 원장 전체를 읽지 않는다.

**인수 조건:** 페이지 사이 publish, 삭제/추가로 순서 변화, 8,000행 초과, 한 축 publish 실패에서도 섞인 자료를 현재 완전한 결과로 표시하지 않는다. heartbeat-only 새 health는 이전 판단 cut과 정상적으로 함께 표시된다.

### F04. 지도 뷰를 합치는 과정에서 의미를 바꾸고, 가격이 구역 안에 들어오면 후보가 사라진다

**생산자:** [kernel/projection.rs:226](../../rust/crypto-runtime/src/kernel/projection.rs#L226)의 map 행은 view ID·TF·폭·phase·source를 제공한다. 원래 뷰의 blocking/grade/근거 구성/앵커·목표 적격성은 이 행에 없다.

**소비자:** [data.js:40](../../ui/desk/src/lib/data.js#L40)는 같은 `level_id`를 묶고 `lo=min, hi=max`, TF=`H1+H4`, phase=먼저 읽은 값으로 바꾼다. 빠진 blocking은 `true`로 채운다. 이 값은 [desk.js:35](../../ui/desk/src/lib/desk.js#L35)의 `near()`가 다시 시나리오 기준으로 사용한다.

**재현 1:** 같은 level의 H1 `[90,92]`, phase Testing과 H4 `[96,98]`, phase Idle 두 행을 원본 `refreshLive()`에 넣으면 `[90,98]`, phase Testing, blocking=true 한 구역이 됐다. 두 뷰 사이 빈 가격대가 구역에 포함되고 서로 다른 phase가 사라진다. 모든 실제 level이 이렇게 갈라진다는 주장이 아니라 이 변환의 허용 입력 반례다.

**재현 2:** 원본 `scenarios()`에 현재가 100, 구역 `[90,110]` 하나를 넣으면 `inside.length=1`, 시나리오 수 0이었다. 함수가 `inside`를 계산하고도 `below[0]/above[0]`만 후보로 쓰기 때문이다. 반면 Rust [targets.rs:69](../../rust/crypto-map/src/targets.rs#L69)는 가격을 포함하는 적격 뷰를 양쪽 활성 후보로 다룰 수 있다.

**완성 방법:** 원래 view identity·revision·TF별 band·phase·blocking/grade를 전달한다. UI의 시각적 그룹은 허용하되 원래 행을 잃지 않고 판단에 합친 폭을 재사용하지 않는다. 관측 지지/저항과 패키지가 쓰는 앵커를 구분하고, 구역 내부를 독립적인 가격 위치로 표시한다.

**인수 조건:** D-43의 H1/H4 non-blocking 뷰가 Desk에서 blocking으로 승격되지 않는다. 같은 parent의 서로 다른 subview/phase를 보존한다. 구역에 도달한 순간 관찰 정보가 사라지지 않는다. 1H/4H 신호를 합칠 경우 합성이라는 표시와 원본 참조를 유지한다.

### F05. 실제 거절 근거는 원장에 있지만 “지금 왜 없는가”까지 전달되지 않는다

**이미 있는 증거 경로:** [book/package_create.rs:64](../../rust/crypto-scenario/src/book/package_create.rs#L64)는 카드가 생기지 않아도 패키지별 평가를 만든다. [kernel/symbol.rs:506](../../rust/crypto-runtime/src/kernel/symbol.rs#L506)가 `PackageEvaluated` 전이로 기록한다. [entry/package.rs:171](../../rust/crypto-runtime/src/kernel/campaign/entry/package.rs#L171)는 recipe별 탈락·선택을 기록하고, [entry/readiness.rs:104](../../rust/crypto-runtime/src/kernel/campaign/entry/readiness.rs#L104)는 readiness를 flush한다. 따라서 “거절 사유를 아예 기록하지 않는다”는 주장은 틀리다.

**단절 지점:** 현재 [projection/cards.rs](../../rust/crypto-runtime/src/kernel/projection/cards.rs)는 열린 카드의 pinned invalidate review/atoms와 집계 funnel을 보여준다. 생성 당시 탈락 패키지·recipe 비교·최종 approval 사유를 심볼별 현재 판단 내역으로 모두 투영하는 경로는 이 projection에서 확인되지 않았다. [retained_entry.rs](../../rust/crypto-runtime/src/kernel/projection/retained_entry.rs)는 보존된 원래 카드와 evidence를 내보내지만, stage anchor·원래 trigger·review atoms 미보존을 스스로 reason에 명시한다. 그 부분을 현재 카드로 메우지 않는 것은 올바르다.

또한 [data.js:71](../../ui/desk/src/lib/data.js#L71)는 축 조회 실패를 `{error, rows:[]}`로 받는다. 에러 자체는 남지만 주 시나리오/거래 화면은 빈 rows로 계속 진행한다. 모든 RM을 503으로 만든 격리 재현에서도 `liveAt`이 갱신되고 피드 가격이 남았다. 시스템 화면에서 에러를 따로 보여줄 수 있다는 사실이 주 화면의 출처 혼동을 해소하지는 않는다.

**완성 방법:** 기존 append-only 평가 기록에서 제한된 최신 판단 projection을 만든다. 최소 신원은 `symbol/cut/level·track/kind/package pin/recipe/stage/결정 단계/결과·사유/available_at/valid_until/evidence_ref`다. 거래되지 않은 후보도 보여주되 저장량·보존 기간·writer를 정한다. 누적 카운터는 단위를 명시하고 현재 최종 거절과 분리한다. 5개 readiness 축도 ACTIVE 표시와 분리한다.

**인수 조건:** 카드 0인 경우에도 아래를 구별한다: 관련 이벤트 없음, 비적격 앵커, 패키지 국면 False, 필수 입력 Unknown, package floor 실패, 우선순위 탈락, 단계 trigger 대기, 위험/kill 차단, 조회 실패. 화면 이유가 원장 원본으로 이어지고, 집계 횟수를 거래 건수로 부르지 않는다.

## 5. 뼈대에서 지원 범위를 확정해야 하는 부분

### F06. 관측 지지와 거래 앵커가 같은 개념으로 묶여 있다

**현재 동작:** [blocking.rs:107](../../rust/crypto-map/src/blocking.rs#L107)는 swing/HVN에 `tf >= max(sTF,D1)`를 적용한다. [targets.rs:56](../../rust/crypto-map/src/targets.rs#L56)의 앵커 적격성은 blocking과 같다. [book/create.rs:206](../../rust/crypto-scenario/src/book/create.rs#L206)는 이 전역 활성 구역 밖의 후보를 패키지 선택 전에 `NotActive`로 보낸다. [bundle/source.rs](../../rust/crypto-scenario/src/bundle/source.rs)의 패키지에는 이를 선택하는 anchor/target 정책 필드가 없고, [recipe/package.rs:108](../../rust/crypto-scenario/src/recipe/package.rs#L108)의 scenario TF도 H1/H4다.

이는 **D-43에 따른 의도된 현재 거래 정책**이다. 단기 구조가 수집되지 않는다거나, 단기 구조가 모든 소비 경로에서 배제된다는 뜻은 아니다. M1/M5/M15 trigger 입력과 H1/H4 LSM·관리 소비는 별도 경로다. provisional도 [targets.rs:95](../../rust/crypto-map/src/targets.rs#L95)에 접근 기원 극값이 있으나 SB/RF 목표용이며 일반적인 최신 저점 앵커와 같지 않다.

**사용자 요구와의 차이:** “가장 가까운 15m/1H 지지 반응을 관찰”은 필요해도, 현 패키지 TOML만 바꾸어 그 지지를 새 거래 앵커로 쓰거나 15m 시나리오를 선언할 수는 없다. 이 차이를 숨긴 채 “나중에 패키지로 하면 됨”이라고 하면 재작업이 생긴다.

**완성 방법:** 관측 구역, 패키지가 선택한 앵커, 목표 후보, 진입 확인 구조의 역할을 계약과 projection에서 구분한다. 현재 D-43를 기본 지원 범위로 유지한다. 이후 단기 앵커를 지원하려면 지원 TF·source·confirmed/provisional·수명·PIT·dedupe까지 포함한 제한된 정책 선택지를 추가하고 버전/해시로 봉인한다. 먼저 단기 관찰만 제공하는 것도 가능하며, 이를 거래 적격으로 표기하지 않는다.

**인수 조건:** 가까운 관측 지지와 멀리 있는 거래 적격 지지를 동시에 설명한다. 관측 지지의 탈락은 명시 사유가 된다. provisional을 도입하면 당시 알려진 시각 이후에만 쓰고, 나중에 확정된 pivot을 과거 시각에 소급하지 않는다. 기존 D-43 패키지의 동작은 새 선택지 때문에 변하지 않는다.

### F07. 높은 우선순위 패키지가 실제 계획을 만들 수 없어도 다음 패키지로 넘어가지 않는다

**현재 순서:** [strategy_registry/cards.rs:116](../../rust/crypto-runtime/src/strategy_registry/cards.rs#L116)에서 국면/create·readiness·recipe scope가 맞는 첫 패키지를 하나 선택하고, 나머지 적격 패키지를 `PACKAGE_PRIORITY_RANKED_OUT`으로 기록한다. 이후 [book/create.rs:288](../../rust/crypto-scenario/src/book/create.rs#L288)에서 목표·가격·공통 room·패키지 room floor·단계 계획을 계산한다. 이 단계에서 탈락해도 selector를 다시 호출하지 않는다.

**구체적 반례 설계:** 같은 kind/TF/범위의 A와 B가 모두 생성 조건 True이고 공통 게이트를 통과한다고 하자. 생성된 net room이 1.5R, A의 floor가 3R, B가 1.2R이면 A가 먼저 선택된 뒤 `PackageRoomFail`이 되고 B는 시도되지 않는다. 숫자는 측정값이나 권장 임계값이 아닌 제어 흐름 설명용이다. 이번에 Rust fixture로 실행하지 않았다.

이는 명시 우선순위를 가진 **독점 전략 슬롯**이라면 합리적일 수 있다. 여러 독립 패키지를 동시에 평가해서 실행 가능한 계획 중 선택하려는 플랫폼이라면 필요한 동작과 다르다. [기존 선택 테스트](../../rust/crypto-runtime/tests/strategy_registry.rs#L459)는 우선순위·동률·모든 패키지 평가를 다루고, [room 테스트](../../rust/crypto-runtime/tests/package_programs/limits.rs#L163)는 floor 소비를 다룬다. 위 조합의 정책 인수는 별도로 명확히 해야 한다.

**완성 방법:** `독점 선택 후 거절 유지` 또는 `계획 적격 평가 후 중재` 중 의미를 확정한다. 후자를 지원한다면 공통 기하 계산은 공유하고 후보별 제한·단계 계획을 평가한 뒤 단일 campaign 승인으로 보낸다. 손상된 본문·PIT 오류·공통 안전 실패를 다른 패키지로 우회해서는 안 된다. 다중 intent 생성과 자본 배분은 별도 제한으로 묶는다.

**인수 조건:** 위 A/B 반례의 기대 결과·탈락 사유가 명시돼야 한다. registry 순서와 재기동이 결과를 바꾸지 않고, 동일 기회의 중복 주문·서로 다른 pin 혼합이 없어야 한다.

### F08. 카드 생성에 실패한 후보와 이미 열린 카드의 회복 계약이 다르다

**현재 경로:** [book/lifecycle.rs:128](../../rust/crypto-scenario/src/book/lifecycle.rs#L128)는 Touch/LevelApproach에서 생성한다. [create.rs:180](../../rust/crypto-scenario/src/book/create.rs#L180)는 readiness·패키지 적격성 판정보다 먼저 consume key를 기록한다. [package_review.rs:95](../../rust/crypto-scenario/src/book/package_review.rs#L95)의 후속 review는 이미 열린 카드만 대상으로 한다.

따라서 `접근 발생 → 필수 입력 결손으로 생성 실패 → 새 접근/터치 없이 입력 회복`에서는 그 회복만으로 생성 경로가 다시 호출된다고 볼 수 없다. 이벤트 발생 모델에 따라 다음 접근/터치가 생길 수 있으므로 “영구적으로 놓친다”는 주장은 하지 않는다. 활성 패키지 교체나 국면 변화도 같은 구분이 필요하다.

**왜 뼈대 문제인가:** 전략 조건을 바꾸어도 평가 기회가 오지 않으면 사용할 수 없다. 반대로 아무 봉에서나 과거 trigger를 재사용하면 lookahead·중복 진입·이미 끝난 기회 진입이 된다.

**완성 방법:** 새 시도의 자격을 수명 계약으로 정한다. 예: 같은 살아 있는 interaction에서 입력 세대/패키지 활성 세대가 바뀔 때 현재 사실로 재평가하는 제한된 pending candidate, 또는 다음 새 Touch만 허용한다는 명시 규칙. 전자를 택하면 TTL·상한·재평가 키·checkpoint 상태를 기존 book 소유로 두고, 과거 trigger의 소비 권한을 되살리지 않는다. 모든 minute마다 전체 시장을 무제한 재탐색하는 루프는 필요 없다.

**인수 조건:** 결손 회복, 활성 교체, 새 Touch, 구역 이탈, TTL 만료, checkpoint 복원 각각에서 재평가 여부가 일정하다. 앞선 생성 실패와 새 시도가 증거로 연결되고, 이미 소비한 trigger/이미 체결한 단계가 다시 실행되지 않는다. 현재 열린 카드의 Unknown→False 회복과 구분해서 검증한다.

### F09. 관리 섹션은 실제 연결돼 있지만 경제적 선택의 상당 부분은 공통 정책이다

**근거:** [bundle/source.rs:76](../../rust/crypto-scenario/src/bundle/source.rs#L76)의 management binding은 build/pyramid/promote/replan 조건이다. [support.rs:99](../../rust/crypto-scenario/src/bundle/support.rs#L99)는 공통 rank·취소·만료·재진입·risk·management enum을 강제한다. [290](../../rust/crypto-scenario/src/bundle/support.rs#L290)는 hard invalidation predicate 집합과 TakeProfitEvent 집합을 공통 계약과 정확히 맞추도록 한다. 임의 청산 규칙은 허용하지 않는다.

[campaign/manage/policy.rs:84](../../rust/crypto-campaign/src/manage/policy.rs#L84)의 runner 규칙·trail TF·익절 오프셋 등은 공통 실행 설정이다. 레시피가 선택할 수 있는 폭도 [bundle/stages.rs:28](../../rust/crypto-scenario/src/bundle/stages.rs#L28)처럼 공통 CONVICTION 폭을 강화하는 방향이다. 이것은 관리가 미배선이라는 의미가 아니라 **실행되는 전략 계열의 표현 범위**다.

**완성 방법:** 다음 두 계약을 문서·타입에서 분리한다.

- 모든 패키지에 강제할 안전: kill·심볼 제한·공유 자본·중복 방지·precision·SL no-retreat·reduce-only·불완전 보호 처리·단일 shadow 경로.
- 패키지 연구 대상인 정책: 지지/저항 선택, 확인 방식, 익절/runner 운영, 경제적 무효화의 추가 조건. 지금 제공하는 공통 방식만 지원한다면 그 범위를 명시한다. 여러 방식을 지원한다면 검증된 bounded descriptor를 추가해 실제 소비까지 연결한다.

후자를 패키지화해도 공통 안전을 느슨하게 하거나 별도 executor를 만들 이유는 없다. 원래 관리 pin과 경제적 파라미터의 hash를 보존하고, 기존 포지션에 새 버전을 자동 적용하지 않는다.

**인수 조건:** “전략 A/B가 관리까지 다르다”는 주장을 하려면 같은 가격 이력에서 선언한 차이 때문에 관리 결과가 달라지는 사례가 있어야 한다. 현재 지원 범위 밖 선언은 compile/admission에서 명시 거부한다. 같은 동작을 하는 서로 다른 이름 두 개만으로 전체 관리 확장성을 증명하지 않는다.

### F10. 데이터가 있다는 것과 그 데이터를 전략에 쓸 수 있다는 것이 다르다

**확인한 경로:** [bundle/expression.rs](../../rust/crypto-scenario/src/bundle/expression.rs)의 Fact는 Direction/Health/Maturity/Alignment/Grade/LevelPhase/LevelEvent/Variant/Capability/Evidence 등의 닫힌 집합이다. [facts.rs:41](../../rust/crypto-scenario/src/bundle/facts.rs#L41)가 실제 관측을 제공하고, [support.rs:66](../../rust/crypto-scenario/src/bundle/support.rs#L66)는 required capability를 OHLCV1m/BookTicker/Funding으로 제한한다. 다른 데이터가 producer나 context에 존재할 수 있어도 일반 필수 capability로 동일하게 선언할 수는 없다.

선택된 context provider는 [support.rs](../../rust/crypto-scenario/src/bundle/support.rs)의 선택 집계와 [facts.rs](../../rust/crypto-scenario/src/bundle/facts.rs)의 Evidence 판독을 통해 실제 평가될 수 있다. 따라서 “옵션·파생·거시가 전부 표시용”이라고 단정해서도 안 된다. 반대로 `CVD 기울기 < x`, `OI 둔화`, 임의 anchored VWAP 같은 수치식을 일반 Fact로 그대로 넣는 인터페이스는 확인한 선언 범위에 없다. 레시피별 기존 predicate 지원 여부까지 확인해야 한다.

**완성 방법:** 지원 목록을 실제 compiler/provider/consumer에서 검증 가능한 계약으로 정리한다. 각 항목에 source·단위·시간대·available_at·TTL·품질/결손·사용 가능한 단계·읽는 typed predicate·정책 버전·중복 근거 계열을 연결한다. 수집됨/판단에 선택됨/해당 cut에서 평가됨/결정에 사용됨을 구별한다. `required`와 `optional` 및 Unknown의 행동도 분명히 한다. 모든 provider를 필수 AND 게이트로 묶지 않는다.

**인수 조건:** 하나의 선택된 데이터가 국면/create/entry/manage 중 선언한 단계의 원본 평가에 나타나야 한다. 아직 안 온 데이터·만료·RecordOnly는 지지 근거로 둔갑하지 않는다. 사용하지 않는 provider의 추가 수집이 기존 결정을 바꾸지 않는다. 상관된 OI·펀딩·청산 해석을 독립 확률처럼 중복 가산하지 않는다.

## 6. 패키지 표현 범위 요약

| 항목 | 현재 확인한 범위 | 뼈대에서 필요한 결정 |
|---|---|---|
| 시나리오 종류 | SB/SX/RF/RB와 정해진 변형·짝·분기 | 사용자 용어와 기존 종류/trigger를 매핑. 이름이 다르다는 이유로 중복 엔진을 만들지 않음 |
| 시나리오 TF | H1/H4 | M15 관찰/trigger와 M15 카드 지원을 구별 |
| 앵커·목표 | 공통 blocking 정책, D-43, 제한된 접근 기원 목표 | 관측/앵커/목표 적격성의 책임과 확장 범위 |
| 국면·생성·무효화 | typed boolean/3값 Fact와 조건 프로그램 | 필요한 새로운 fact의 생산자·PIT·소비자를 한 계약으로 확장 |
| room·TTL | 공통 상한/하한을 강화하는 패키지 제한 | 공통 안전과 경제적 가설의 경계 유지 |
| 순위 | CommonTotalOrder 및 공통 rank 함수 | 화면 주목도, 카드 생성 선택, 자본 배분 순위를 혼동하지 않음 |
| 패키지 간 선택 | priority/key 순으로 한 binding, 다른 후보도 평가 기록 | 독점 슬롯인지 계획 적격 뒤 중재인지 명시 |
| 진입 | 지원 레시피의 단계·조건·구역, 공통 qualification | 새 전략의 필요한 확인 방식을 현재 primitive로 표현할 수 있는지 검증 |
| 관리 | 공통 matrix + 패키지별 허용/거절 조건·지원 축 | 패키지별 경제적 관리 차이를 어디까지 지원할지 확정 |
| 표시 | 풍부한 native card projection이 있으나 주 화면이 자체 계산 | native 결과·상태·출처를 기본 화면까지 보존 |

## 7. “뼈대 완성”을 구체적으로 인수하는 방법

새 거대 테스트 체계를 만들기보다 기존 fixture·원장·checkpoint·projection 테스트에 **실제 경계 반례**를 연결한다. 아래는 이번 실행 결과가 아니라 필요한 인수 사례다. 이미 증거가 있는 부분은 해당 버전·설정에서 재사용한다.

| 사례 | 입력/상황 | 관측 가능한 합격 결과 |
|---|---|---|
| 지지 반응/붕괴 짝 | 적격 support 접근, 이후 hold/reclaim 또는 acceptance | 두 가설의 생성/거절 원인, 한쪽 발화, 반대쪽 처리, 실제 trigger 대기/충족이 같은 cut·level로 연결 |
| 가까운 관측·먼 거래 앵커 | 가까운 단기 관측 지지와 먼 D1 앵커 | 가까운 관측은 보이되 현재 정책의 거래 적격과 구분. 근거 없이 먼 LONG을 “현재 진입”으로 표시하지 않음 |
| 불충분 입력 회복 | 접근 때 Unknown, 이후 준비 완료 | F08에서 정한 재평가 계약대로 움직이고 과거 trigger 소급 소비 없음 |
| 패키지 경쟁 | A/B 모두 생성 적격, A만 package room 실패 | F07에서 정한 독점/재선택 규칙·사유·단일 승인 일치 |
| 발화 후 거래 불가 | trigger True, kill 또는 비용/자본/precision 게이트 거절 | WATCH/trigger 충족과 주문 승인·체결을 구별. 실제 거절 사유가 Desk에 보임 |
| 부분체결 중 교체 | A로 일부 체결, B 활성/ A 비활성 | 대기 증가 정합, 기존 A pin·SL·감축 경로 유지. 새 B로 기존 캠페인을 재해석하지 않음 |
| 정상 진행과 복구 비교 | 같은 확정 입력, 중간 checkpoint+동일 suffix | 결정·수량·현금/비용·pin·증거가 같고 효과 중복 0. UI heartbeat 차이는 경제적 결과와 분리 |
| 입력 정체 | heartbeat만 최신, 봉/판단 정체 | 생존·입력 지연·평가 보류가 구별되고 과거 봉으로 신규 진입하지 않음 |
| 조회 중 갱신/장애 | 페이지 사이 세대 변경, 한 축 실패, 8,000행 초과 | 일관 snapshot 또는 명시적인 불완전/실패. 가짜 빈 결과·가짜 현재 계획으로 대체하지 않음 |
| 관리 차이 | 지원 범위 안에서 서로 다른 관리 선언 | 기대한 경제적 동작 차이와 공통 안전 불변을 모두 증명 |

수익이 나야 위 기술 인수가 통과하는 것은 아니다. 반대로 위 인수가 통과했다고 수익 전략으로 승격할 수도 없다. D-40의 두 판정을 유지한다.

### 권장 처리 순서

1. **판단과 시각의 기준부터 고정:** F02/F03. 데이터가 같은 시점의 무엇인지 확정해야 이후 화면 비교가 의미 있다.
2. **엔진 결과를 화면에 연결:** F01/F04/F05. 이미 있는 카드·근거 projection을 활용하고 부족한 역할·사유만 원 소유자에서 추가한다.
3. **전략 패키지의 지원 범위 확정:** F06~F10. D-43 및 공통 안전을 유지하면서 허용할 정책 선택지만 정한다. 새 정책은 버전/해시·호환성·원래 pin 보존까지 함께 설계한다.
4. **서로 다른 참조 패키지의 실제 경로 연결 인수:** 기존 I45/I46/I44/I34-b에서 생성→진입→관리→교체/복구→Desk의 같은 증거를 확인한다. 부분 검증 결과를 운영 완료로 확대하지 않는다.
5. **그 이후 전략 연구:** support/sweep/retest의 수치·confluence 가중치·runner 운영의 경제성을 R12에서 비교한다.

필수 보완을 “전략을 일단 전부 구현”으로 확대할 필요는 없다. 지금 단계의 완료선은 **지원하기로 한 전략이 선언되고, 실제 입력으로 평가되고, 공통 안전을 거쳐 실행되고, 교체·복구 후에도 같은 의미를 유지하며, 데스크가 그 사실을 정확하게 설명하는 것**이다.

## 8. 최초 제안에서 유지할 것과 조정할 것

- `위치 → 반응 → 확인 → 진입`의 설명 순서는 적절하다. 실제 order 승인·체결을 trigger 상태와 구분하는 단계도 필요하다.
- 화면에 최소 3개의 거래 가능 시나리오를 매번 강제하지 않는다. 유효 앵커/목표/여지/입력 조건이 없으면 0개가 정답일 수 있다. 그때 관찰 가설·탈락 사유를 보여줘야 한다.
- `WATCH`는 아직 주문 가능한 카드가 아니어도 표현할 수 있다. 이를 추가하려고 기존 `Created/Armed/Triggered` enum을 임의로 개명하거나 가짜 카드를 만드는 것보다 관측 후보 상태와 실제 lifecycle의 매핑을 먼저 정한다.
- 지지·저항 가중치와 “92 relevance”, “확률”은 검증된 수치가 아니다. 뼈대는 거리·구역 품질·사건 상태·근거 신원을 보존하고, 점수의 산식·단위·검증 상태를 분리해야 한다. 화면 우선순위가 곧 실행 우선순위가 되지는 않는다.
- 확인 전 pivot을 지원한다면 provisional 사실로만 보존하고 실제 알려진 시각을 지킨다. 미래 우측 봉으로 확정한 값을 당시 알려진 지지로 표시하는 방식은 허용하지 않는다.
- 지금 당장 VWAP·gamma·CVD 등 모든 데이터와 전략을 추가하는 것은 이 감사의 권고가 아니다. 필요한 primitive부터 실제 소비까지 완결하고 확장 가능 범위를 명확히 한다.

## 9. 실행 증거와 한계

### 이번에 실행한 격리 재현

Node에서 실제 `ui/desk/src/lib/data.js`를 import하고 `fetch`를 메모리 fixture로 바꿨다. UI DOM·타이머·운영 저장소는 실행하지 않았다. `desk.js`의 구역 내부 사례는 원본 `atr/near/scenarios` 함수 범위를 VM에 읽어 실행했다. 구현을 새로 흉내 낸 함수가 아니다.

```text
cross_generation_paging: requests=2, reported_gen=11, rows=201,
  unique_keys=200, cuts=[100,200], ledger_ref_retained=false,
  reason_codes_retained=false
page_limit: requests=40, reported_total=8001, rows=8000,
  state=READY, error=null
all_rm_unavailable: card_rows=0, card_error=HTTP503,
  liveAt_set=true, feed_price_still_present=101
level_view_collapse: input_views=2, output_levels=1,
  band=[90,98], tf=H1+H4, phase=Testing, blocking=true,
  engine_summary_price=105, desk_last_m1_price=101
price_inside_engine_zone: price=100, zone=[90,110],
  inside_zones=1, desk_scenarios=0
```

두 Node 명령은 모두 exit 0이며 기재한 assertion을 충족했다. 이는 **현행의 문제 동작을 확인했다**는 뜻이며 수정 완료를 뜻하지 않는다.

### 실행 범위의 한계

Rust의 다중 패키지 room 반례·실패 후보 회복·부분 publish 장애는 이번에 새로 동적 재현하지 않았다. 해당 코드의 분기와 기존 테스트 범위에서 도출한 계약상 논점으로 기록했다. 자금 유출·실주문·안전 게이트 우회를 이번에 발견했다고 주장하지 않는다. 전체 저장소의 안전 감사 완료도 아니다.

로컬 surface의 GET은 관측만 수행했으며 제어 POST나 runtime runner를 실행하지 않았다. Rust build/test를 실행하지 않아 의존성 다운로드·빌드 캐시·테스트용 원장 사본은 발생하지 않았다.

### 문서 검증과 원본 식별

01:20 KST 점검에서 본문의 로컬 근거 링크 74개의 대상 파일 존재와 `#L` 행 범위를 확인했다(오류 0). 주요 원본의 SHA-256은 아래와 같다. 이후 다른 세션이 변경했을 때 이 감사의 기준과 구별하기 위한 값이다.

```text
ui/desk/src/lib/data.js
  d515606d39dfadcff8ed0ef266ba54a36dd5a1d5a1362b469feaceda17288b02
ui/desk/src/lib/desk.js
  446b691e6849648677c94d8167e59b8e715a3998292c495740c9d472745cec15
rust/crypto-runtime/src/strategy_registry/cards.rs
  df067594f2e74dac0413f185c213eefa9f08aa78000aeebe7f78633817754ce7
rust/crypto-scenario/src/book/create.rs
  3a2b0546bde7836cd2b902273cb149490b879adb8d9962a14bfbcc02847405df
rust/crypto-surface/src/routes.rs
  115e69b60e7ab208113e3de85e8f9ac197185ba3b5f1984a9da1b973e0106889
```

### 성과물과 정리

성과물은 이 파일 1건이다. 구현 변경·커밋·배포·가동 변경은 없다. Node 진단은 표준입력과 메모리만 사용해 임시 파일·worktree·다운로드를 만들지 않았다. 정리 대상 0건, 확보 용량 0 B. 다른 세션의 기존 임시물·빌드 영역·데이터는 건드리지 않았다.
