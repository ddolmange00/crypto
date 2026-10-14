# 데스크 돌파 롱 편중 진단 — 2026-10-08

## 목표와 범위

대표님이 제시한 위치→반응→확인→진입 구조의 타당성과 현행 시스템 원인 가설을 읽기 전용으로 검토했다. Rust 지도·시나리오·진입 소비 코드, 데스크 피드 생산자, 실제 제공 중인 프런트엔드와 GET API를 확인했다. 전략·UI·설정 수정, 봇 기동/중지/재기동, 주문, 설치는 수행하지 않았다. 봇 가동·킬·포지션 상태는 이 진단의 확인 범위가 아니다.

## 결론

위치와 양방향 반응을 먼저 보여주자는 제안은 타당하다. 그러나 반전 시나리오 계층 자체가 없다는 진단은 현행 Rust 코드와 다르다. 화면의 문제는 데스크 자체 후보 생성·여지/거리/방향 필터에서 재현됐다. 현재 엔진 projection을 읽을 수 없어 이 결과를 실제 엔진 카드 판단으로 확대할 수 없다.

## 확인한 생산자→소비자 경로

- `scripts/ops/crypto_desk_feed.py:196`: 장기 구역은 1년 VPVR 및 D1/W1 피벗으로 계산한다. 장기 구역은 최대 1시간 동안 재사용한다(`SLOW_MAX_AGE_S=3600`).
- `scripts/ops/crypto_desk_feed.py:290`: 단기 레벨은 최근 7일 H1의 좌우 3봉 피벗과 3일 M15 프로파일 POC다. M15 스윙 피벗을 이 함수에서 생산하지 않는다. 0.25% 고정 병합 및 현재가 위·아래 5% 범위를 쓰고, 결과는 가격 하나다. 최근 저점은 오른쪽 확인봉을 기다린다.
- `ui/desk/src/lib/data.js:24`: 피드를 `hier.strong/short`로 공급한다. 실제 map/cardbook은 별도로 조회하며 조회 실패를 error와 빈 rows로 받는다(`refreshLive`).
- `ui/desk/src/lib/desk.js:179`: 장기 구역의 양쪽 후보 네 종류를 자체 계산한다. 구역 안에서는 중간값 기준으로 현재 구역을 한쪽에 넣는다.
- `ui/desk/src/lib/desk.js:688`: 단기 지지 반등·저항 거부만 만든다. 단기 숏 T1은 단기 지지 또는 현재가를 포함한 장기 구역 하단에서만 선택한다. 둘 다 없으면 아래 장기 지지가 있어도 null이다. 단기 이탈/리테스트 짝을 이 함수에서 생성하지 않는다.
- `ui/desk/src/lib/desk.js:699`: 방향 점수 반대, R<1.2, 거리 초과를 top에서 제외한다. rank는 `R/(1+abs(distance_pct)) * alignment_factor`. 거리는 이미 고려하므로 거리 순위 자체가 없다는 진단도 부정확하다.
- `ui/desk/src/lib/desk.js:731`: 제외 후보는 나머지 목록으로 숨긴다. 메인 카드에는 실제 WATCH/TESTING/TRIGGERED 판정이 없다. 발화는 상세 설명 문자열이며 candidate 선별은 실제 사건 확인을 읽지 않는다.
- `ui/desk/src/lib/desk.js:746`: 상세 창에는 시안 계산·엔진 지도와 다를 수 있음이 명시돼 있다. 카드의 실제 엔진 기원/연결 상태는 메인에서 더 명확하게 구분할 필요가 있다.

## 실행한 읽기 전용 재현

2026-10-08 00:26:45 KST에 Node 메모리 안에서 저장소의 `loadDesk()`와 원본 `plans/shortPlans/signals/composite/candidates` 함수들을 호출했다. DOM, 타이머, 주문, 런타임 루프는 실행하지 않았다. 입력은 실제 127.0.0.1:9113 GET 응답이다. 피드 시각은 00:23:01 KST, 마지막 M1 종가는 82,917.0이다. 이 가격은 피드 표본이며 현재 체결가라고 주장하지 않는다.

| 후보 | 후보 진입가 | 화면 계산 R | 메인 제외 사유 |
|---|---:|---:|---|
| 장기 지지 반등 롱 | 81,758.7 | 0.4386 | 1.2R 미만 |
| 장기 지지 이탈 숏 | 79,144.3 | 11.6747 | 거리 -4.5500%, 장기 상한 4% 초과 |
| 장기 저항 돌파 롱 | 84,459.5 | 1.2398 | 없음 — 유일하게 top 잔류, 거리 +1.8603% |
| 장기 저항 거부 숏 | 83,136.6 | 0.9031 | 1.2R 미만 |
| 단기 저항 거부 숏 | 83,136.6 | null | T1 없음 |
| 단기 저항 거부 숏 | 83,360.0 | null | T1 없음 |

단기 피드에는 83,136.6 / 83,360.0 / 83,841.9 세 레벨만 있고 모두 `res`였다. 단기 지지는 이 표본에 없었다. 장기 아래 구역은 79,144.3–81,758.7, 위 구역은 82,994.3–84,459.5였다. 방향 점수는 단기 -20.8333, 중기 +6.0606. 이 표본의 직접적인 제외 원인은 R·거리·목표 부재이며 방향 필터는 별도의 구조적 문제다.

배포 중인 `/assets/index-BJqCDu6I.js`에서도 같은 meaningful/rank 필터를 확인했다. 브라우저 DOM/스크린샷 검증은 실행하지 않았다.

실제 `/api/v1/rm/assets`, `/api/v1/rm/map`, `/api/v1/rm/cardbook` GET은 각각 HTTP 503 / `PROJECTION_UNAVAILABLE` / `UNAVAILABLE`을 반환했다. 따라서 엔진 카드가 0개라고 판정하지 않는다. 데스크는 이 실패 뒤에도 피드로 자체 후보를 계산했다.

## Rust에 이미 있는 구조와 현재 설계 경계

- `rust/crypto-map/src/producers/zone.rs:158`: ATR 기반 swing 구역 폭을 생성한다. 단순 선만 쓰는 엔진이 아니다.
- `rust/crypto-map/src/targets.rs:69`: 적격 blocking 뷰 중 현재가 위·아래 활성 구역을 선택한다.
- `rust/crypto-scenario/src/book/create.rs:160`: 이벤트를 받아 접근 방향의 짝을 만들고 활성 구역·목표·여지·패키지 조건을 평가한다. 짝 후보 존재가 매번 두 카드의 생성 성공을 보장하지는 않는다.
- `rust/crypto-scenario/src/pairing.rs:39`: ABOVE → SB/SX, BELOW → RF/RB. HELD/BREAK_FAIL과 ACCEPT 분기를 구분한다.
- `rust/crypto-scenario/src/trigger/scout.rs:149`: 스윕 뒤 첫 종가 복귀를 별도 발화 조건으로 평가한다.
- `rust/crypto-runtime/src/replay/driver/step.rs`: 지도/LSM/추세/증거를 ScenarioBook으로 전달한다. `rust/crypto-runtime/src/kernel/campaign/entry/package.rs`에서 별도 패키지 후보 조건을 소비한다.
- `STRATEGY.md:74` D-43 및 `rust/crypto-map/src/blocking.rs:103`: swing/HVN의 앵커·목표 적격성은 TF ≥ max(sTF,D1)다. H1/H4 구조는 non-blocking으로 남는다. M15/H1 지지를 독립 매매 앵커로 쓰자는 제안은 현재 설계 경계를 바꾸는 일이며 단순한 배선 누락 수정과 구분해야 한다.

Rust는 정적 경로 확인이며 이번에 Rust 테스트나 엔진 재생을 실행하지 않았다. 코드 존재/배선 확인을 실제 운영 발화나 경제성 입증으로 대체하지 않는다.

## 판단과 남은 문제

관찰 구역과 매매 허용 조건을 분리하는 것이 우선이다. 가까운 지지의 반응/붕괴 가설은 R 부족이나 역추세라는 이유로 관찰 목록에서 사라지지 않고, 매매 보류 이유를 함께 보여주는 편이 목적에 맞다. 현재 1.2R 실행 기준을 낮추자는 결론은 아니다.

임시 지지는 확정 피벗과 출처·available_at·취소/승격 이력을 분리해야 한다. 확인되지 않은 82.xK 지지를 화면 수를 맞추기 위해 만들어서는 안 된다. 원시 거리×미보정 확률×관련성이나 임의 합산점수를 성과 근거로 쓰지 않고, 위치/접촉 사건/증거 신뢰도와 실제 진입 게이트를 분리하는 것이 타당하다. CVD/OI 등 보조 근거를 모두 필수 AND로 묶을지는 별도 검증 사항이다.

추가 구현·실시간 엔진 인수는 요청 범위 밖으로 수행하지 않았다.

## 변경 파일과 정리

변경 파일은 이 진단 기록 1개뿐이다. 기존 미커밋 변경을 보존했다. 임시 파일·다운로드·빌드·테스트 사본 생성 0, 정리 대상 0, 확보 용량 0 bytes. 커밋·배포 없음.

## 후속 질문: 화면이 실제 봇 후보인가, 봇은 전부 평가하는가

2026-10-08 00:38~00:41 KST 추가 읽기 전용 확인. 앞선 00:26의 projection 불가를 현재 상태로 재사용하지 않았다.

- `./ctl bot status --backend native --log-lines 0`: native resident PID 28628 실행, ledger lease 점유 확인. CLI의 durable authority 비교는 미확인으로 종료했으므로 그 결과를 정상 운영/진입 허용으로 해석하지 않았다.
- `./ctl bot status --backend arm-a --log-lines 0`: Arm A 미가동. native와 구분한다.
- native 로그의 마지막 `crypto_ctl start`는 00:24:49 KST. 확인한 tail에서 이 마커 이후 결과 로그는 없었다. 앞선 실행의 오류를 이번 실행 오류로 옮기지 않았다.
- 00:39:54 KST 실제 GET: health/assets/map은 200 READY로 전환됐다. cardbook은 200 EMPTY, total=0. 앞선 503과 시간에 따른 상태 변화다.
- health에는 `MAJOR_REJECTION 1.0.11`, `MAJOR_ACCEPTANCE 1.0.11`이 ACTIVE로 게시됐다. 파일 선언 및 registry 소비 경로와 대조하면 CORE5/H1·H4의 지지 반등·저항 거부·저항 돌파·지지 이탈을 대상으로 한다. 코드의 모든 변형/모든 단기 레벨이 자동으로 활성 평가 대상이 되는 것은 아니다.
- 같은 health의 runtime 권한은 `Entries`, reason=`genesis`, kill_epoch=1로 게시됐다. domain `KillMode::Entries`는 신규 위험 증가를 차단한다(`rust/crypto-domain/src/authority.rs:16`). 이것은 현재 읽기모델 관측이며 CLI의 과거 AuthorityChanged 원장 조회 성공으로 서술하지 않는다.
- whynot에는 `trigger / LATE_BARS_NO_ENTRY` 누적 11,440이 게시됐다. 이 카운터는 지연봉을 가진 심볼 step에서 카드 순회 전 증가하므로 11,440개 시나리오/거래 기회 거절로 세지 않는다(`rust/crypto-runtime/src/kernel/campaign/mod.rs:160`).
- 00:40:30 KST assets 재조회: BTC last_close/price_as_of는 10월 7일 23:46 KST, 나머지 CORE5는 23:47~23:48 KST. 각 open_cards=0. publication/heartbeat가 새로워도 판단 입력 봉은 약 52~54분 뒤처져 있었다. catch-up 성격과 부합하며 실시간 분석 정상 인수로 확대하지 않는다.

질문에 대한 판정: 현재 화면의 자체 계산 돌파 롱은 실제 봇이 보유한 카드가 아니다. 봇은 활성 패키지·적격 구역·데이터 readiness·카드 생성 gate를 통과한 범위만 평가하며, 진입은 다시 실제 trigger와 공통 승인을 거친다. 현재 표본은 실제 카드 0, 지연 입력, 읽기모델상 신규 진입 차단으로 관측됐다. 화면에 양방향 설명을 추가하는 것만으로 이 실행 경계를 해결할 수 없다. 운영 변경이나 해제는 수행하지 않았다.

## 후속 질문: 섀도우 뼈대와 전략 패키지 작업의 경계

코드·정본 추가 대조에 따른 범위 판단이며 구현 승인 또는 정본 변경이 아니다.

- 목표 계약: STRATEGY D-39는 국면·시나리오·진입·관리 전체 패키지의 실제 소비를 요구하고, D-40은 플랫폼 기술 인수와 경제성 평가를 분리한다. ARCHITECTURE §2-1 표는 map의 사실 산출과 scenario의 패키지별 평가를 구분한다.
- 구체적인 공통부 제한: `crypto-map::blocking::is_member_blocking`이 swing/HVN에 D1 하한을 고정한다. `targets::is_anchor_eligible`은 그 blocking을 앵커 적격성과 동일시한다. `ScenarioBook::apply_creation`은 활성 구역 여부를 검사해 NotActive이면 패키지 선택/카드 생성 호출에 진입하지 않는다. 이는 D-43의 의도된 현재 정책이며 우연한 배선 버그로 보지 않는다.
- 확인한 bundle 계약의 선택 범위: `bundle/source.rs`의 ScenarioSection은 create/invalidate 식, CommonTotalOrder ranking, min_room_r/max_ttl_bars를 선언한다. 독립적인 앵커 TF/적격 구역 선택 선언은 이 계약에서 미발견이다. `recipe/package.rs::ScenarioTf`는 H1/H4다. 따라서 가까운 H1 지지를 독립 앵커로 쓰는 패키지는 현재 TOML의 조건/가중치 수정만으로 표현할 수 없다.
- 지금 뼈대 범위: 최신 판단 입력과 복구/지연 상태의 정직한 표시, 실제 엔진 카드/거부 사유의 desk 투영, 패키지 정책이 공통부에서 차단되거나 무시되지 않는 지원 범위·선택 계약과 실제 소비 경로. 관찰 후보와 실행 카드/진입 허용을 구분하되 실행 안전 게이트를 완화하지 않는다.
- 전략 패키지 단계 범위: 어떤 지지를 채택할지, confluence 가중치, sweep/reclaim/structure-shift 조건 조합, 주/부 가설 우선순위, 전략별 손절·목표·관리 제안과 경제성 평가. 새 관측 primitive가 필요하면 그때 해당 공통 기능을 추가하는 것이며 지금 모든 데이터 생산자/전략을 선제 구현할 근거는 없다.
- 설계 판단: 지도→시나리오→발화→campaign 승인→shadow의 큰 파이프라인을 폐기할 근거는 없다. 그러나 여러 전체 전략패키지를 받으려는 목표에 비해 일부 전략적 선택이 공통부에 고정된 표현 범위의 제약은 있다. 기존 D-43 패키지 의미/안전선을 보존하면서 필요한 정책 선택 경계를 정리하는 작업은 플랫폼 범위다. 나중에 패키지 내용만 바꾸면 해결된다고 인계해서는 안 된다.

이번 후속에서는 정적 대조와 이 기록 갱신만 수행했다. 새로운 테스트·빌드·운영 상태 조회/변경·임시물 생성은 없다.
