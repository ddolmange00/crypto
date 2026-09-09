# 2026-09-10 — 진입 근거 보존과 거래별 Desk

## 결과와 범위

대표님 요청: GPT Web 이미지·아이디어를 활용한 전5화면 개편, DantaRang 쇼츠 이론의 기존 엔진 대조,
그리고 왜 진입·관리·청산했는지 남는 기록. 실행 브랜치는 `feature/v2-rebuild`다.
공통 주문 경로·paper-shadow·공개 데이터 제약을 유지했다. `.env` 값·stock·기존 운영 이력을 편집하지 않았다.
사용자 선행 dirty `observe/builder.py`는 diff0 상태 그대로 보존했다.

- `infra/scenario_store.py`: 새로운 intent CAS와 같은 트랜잭션에 원래 candidate/intent를 보존한다.
  별도 잠금의 postcommit seal은 현재 시계로만 확정하며 실패해도 성공한 source CAS를 실패로 보고하지 않는다.
  schema v1·불변 trigger·독립 RO validator/helper, 기존 intent 사후 백필 없음.
- `dashboard/trade_journal.py` → `CryptoReader` → `/api/trade`·`/api/trade/journal` → `desk/ops.js`:
  거래 ID별 최초 논지/트리거/무효화/승인, 당시 관리 입력, 체결·청산과 사후 복기를 연결한다.
  현재 보호선과 최초 보호선은 구분하며 결측·오류는 명시한다. 읽기는 SQLite `mode=ro`만 사용한다.
- `desk/shell.html`: 공통 차콜·한국어 sans·간격·표·모바일을 하나의 CSS로 개편했다.
  운영은 거래 목록/선택 근거가 상단, 성과/운영 진단은 하단이다. 기존 5화면·제어·폴링은 유지한다.
- `scenario/arbiter.py`: 후보 순위와 graduated admission이 같은 승인 R로 환산한 집행 비용을 소비한다.
  원천의 0.4R(분모10)이 승인 분모20에서 0.2R인데도 0.4R로 판정하던 부호 역전을 교정했다.

## 원천 조사·시각 협업

[DantaRang intake](../material_intake/dantarang_shorts.md)에 60편 metadata, 한국어 자동자막을 읽은10편과
제목만 확인한50편을 구분했다. 추세/확정 구조, 자리/무효화/비용 목표, 계획 ADD, 청산 맥락을
기존 producer→consumer와 대조했다. 채널 전용 주문 경로나 새 매매 임계는 도입하지 않았다.
영상 수익률의 재현성은 검증하지 않았다. 채택은 원본 보존과 비용 단위 일관성 두 공통 계약이다.

[GPT Web 실제 시안·비평](https://chatgpt.com/c/6aa18d09-56d8-83ee-8055-ce82a84c0afe): 목적·사용 장면·
실제 필드·예시 표시·모바일·과장 장식 배제를 담은 프롬프트로 이미지 생성 성공 후 전체 이미지를 확인했다.
60:40 목록/근거 구도와 제한된 강조색을 구현 참고로 썼다. 가상 이미지 숫자나 차트를 실제 데이터로
넣지 않았다. 후속 비평의 거래 ID/시각, 최초/현재 분리, 연속 HOLD 펼침, 보호청산 인과 구분도 반영했다.
시안에는 `시안·예시 데이터`가 표시된다. 생성물은 브라우저가 제공한 로컬 asset과 해당 대화에 보존했다.
중간 stale browser binding은 실제 AX 탭을 다시 선택해 교정했으며 미전송 요청을 성공으로 세지 않았다.

사용 스킬: impeccable·agent-reach·investigate·safe-probe. 로컬 지식/계획을 먼저 읽고 UI catalog 두 참조의
현재 열람 실패(403/도구 차단)를 기록했다. 못 본 참조를 사용했다고 주장하지 않는다. W3C disclosure의
키보드 계약과 실제 생성 시안/실브라우저 검수가 디자인 증거다. 상세 계약은 `DESIGN_DESK_V2.md §9`다.

## 역할과 검수 처분

| 역할 | 범위·산출 | 처분 |
|---|---|---|
| Lovelace | 10편 원천/일반 계약 매핑, birth store+matching tests | 채택. 소스 동결 뒤 lead 통합 |
| Popper | 기존 근거의 읽기 전용 경로 매핑 | 채택. 구현은 Banach로 이관 |
| Banach | RO 거래 projection+reader+tests | 채택. lead가 실제 API·프런트 계약을 통합 |
| Pasteur | 공통 shell 개편, 이후 lead 프런트의 RO 검수 | 채택. source와 review 역할 분리 |
| Curie | 비용 R 단위 교정의 독립 정적 반증 | 추가 finding0. 독립 테스트 실행 아님 |
| archive 독립 검수 | 불변성·CAS·보존·PIT, logging handler 예외 | 반영. erased legacy ID 한계 별도 공개 |

사용자가 재전달한 정확한 RO3건은 모두 accepted이며 fixture 5개 실패를 재현한 뒤 수정했다.

1. **출생 포착 시계**: archive recorded가 선택한 최초 ENTRY receipt보다 늦으면 최초 근거로 인정하지 않는다.
   recorded≤fill인데 seal만 늦으면 원본 포착은 유지하고 늦은 저장 확정을 별도로 알린다.
2. **모든 체결 식별자**: ADD/REDUCE/PROTECT도 ENTRY의 scenario/symbol/position-side와 일치해야 한다.
   다른 ADD leg는 허용한다. 불일치한 stop/source decision을 해당 거래의 근거로 인용하지 않는다.
3. **누락의 의미**: 원본 부재는 `historical_scenario_or_intent_missing`이다. 삭제됐다고 추정하지 않는다.
   기존 corrupt/future/unsealed archive가 있으면 legacy fallback을 열지 않는 계약은 유지한다.

프런트 RO2건도 accepted: 배경 갱신 시 선택 컨트롤 포커스 유실, 모바일 목록 복귀 후 늦은 응답의
포커스 탈취를 실제 브라우저에서 각각 재현했다. 동일 컨트롤/펼침 포커스를 복원하고 복귀 후 상세
포커스 의도를 취소했다. 변경된 하니스에서 red2→green을 확인했다.

실원장 통합에서 lead가 추가로 포착한 수량 문제: 최초 목록은 open12/closed28/unknown10이었지만
현재 계좌 보유는0이었다. 열린12건의 잔량은1e-17~2e-13이다. 실제 SOL
`87.94−44.5506480234959−43.389351976504095`는 source float에서0, Decimal 재합산에서5e-15다.
`effect_store._record_shadow_fill`의 삽입 순서·float 산술·감소 시1e-12 종결·PROTECT 일치 규칙을
조회기에 동일하게 적용했다. 작은 ENTRY만 있으면 닫지 않으며 초과청산/누락 이력은 unknown이다.
실제 RO 재조회는 open0/closed50/unknown0으로 계좌와 일치했다. 원장을 고친 것이 아니라 조회를 고쳤다.
동일 event time에서도 문자 ID로 체결 순서를 뒤집지 않는다. 대표 반례2실패→수정 및 실제 SOL/작은
진입/부분 잔량/초과청산/PROTECT/동시각 테스트를 추가했다.

## 실행한 검증

- 엔진 전체 `tests/auto_trade`: **7298 passed,1 skipped in699.72s**.
  `PYTHONDONTWRITEBYTECODE=1`, `-B -X utf8 -m pytest -o addopts='' -q --tb=short -p no:cacheprovider`,
  basetemp `%TEMP%/decision-evidence-engine-20260910`, 동명 `.log`. birth/arbiter 동결 뒤 실행했다.
- Desk/일일복기 8파일: `test_crypto_desk`, `test_desk_direction_axes`, `test_desk_route_contract`,
  `test_desk_time_axis`, `test_desk_active_plans`, `test_desk_journal_route`, `test_desk_trade_journal`,
  `test_daily_self_review`: **287 passed in36.82s**, 최종 동결본.
  `%TEMP%/decision-desk-final-20260910d.log`, basetemp는 같은 이름 폴더다. 엔진 실행과 테스트 파일이
  겹치지 않아 두 실행의 고유 합계는7585passed/1skip이며, 단일7585-run이라고 표현하지 않는다.
- 비용 회귀3파일80passed, 작성자 외 정적 검수0finding. 최초 유효 반례는4실패→수정 후통과다.
- `node tests/desk_chart_harness.mjs`:56/56passed. `node tests/desk_journal_harness.cjs`:
  선택/늦은 응답/폴링/탭/누락/오류/XSS/모바일/포커스,5화면×5폭25조합, pageerror0/overflow0.
  `%TEMP%/desk-journal-20260910-final/journal-browser.json` 및 PNG. 모든 요청을 메모리 fixture로 처리했다.
- safety invariant PASS, prompt drift audit PASS,6개 Python source를 OS-temp pyc로 컴파일 PASS,
  `node --check ops.js` PASS, `git diff --check` PASS(CRLF notice만).
- 실제 RO reader probe는 모든 SQLite connect에 `uri + mode=ro`를 강제해115연결을 확인했다.
  초기 runtime/learning/risk 주 DB3개 mtime·크기 불변. 실행 중 봇이 있으므로 전체 WAL 불변은 주장하지 않는다.
  증거 `%TEMP%/desk-journal-live-ro-20260910`의 proof/listing/detail. 조회원본은 거래 식별자·경제정보를
  담으므로 공개 업로드하지 않는다.

Lovelace의 중간305케이스는304pass+1fail 후 해당1건만 rerun1pass였다. 306 또는 단일305-green으로
세지 않는다. 위 lead 전체 엔진 실행이 최종 통합 근거이며 겹치는 테스트 수는 더하지 않는다.

## 남은 계약과 한계

- 과거 저장되지 않은 논지는 복구·창작하지 않는다. 신규 원본은 새 intent가 발생할 때부터 기록한다.
- archive와 legacy outbox를 모두 잃은 역사 ID가 새 CAS로 다시 방출되면 schema v1은 신규 삽입과
  구별할 수 없다. 현재 시계로 보존하고 선택 ENTRY receipt보다 늦으면 최초 근거에서 제외한다.
- candidate의 `scenario_digest`는 원래 upstream input digest다. raw 전체 JSON의 암호학적 해시가 아니다.
- 조회상한: position50(최대100), 체결2000, 관리200, context20. 상한·미로딩은 표시한다.
  보호청산의 원인이 되는 정확한 decision reference가 없으면 시간상 이웃을 원인으로 만들지 않는다.
- 라이트 테마·과거 OHLC 재생·S16-c 정기 발화, S12 실제 archive/captured book/tape 재생과 maker A/B,
  S06·S10 잔여와 S11/S13~S18은 중앙 PLAN의 열린 작업이다. 이번 작업을 전체 봇 완성/수익 입증으로 세지 않는다.
- 디스크 여유는 실측 약222GiB로 확보됐다. RAM/리플레이 자원 조건은 별도 확인 대상이다.

## 배포 검증

구현 `935c3085`를 origin/feature/v2-rebuild에 push한 뒤 §15.5에 따라 `ctl.ps1 bot restart --grace 40`을
실행했다. 구 PID47544는 graceful 종료했고 실제 새 runtime PID19632가 cwd+lock을 단독 소유한다.
PID37588은 Windows venv launcher 부모이며 두 개의 봇이 아니다. 재기동 전후 보유0·kill_entries0/
epoch43 및 `.env`/자동매매 의사 파일 hash가 동일하다. 새 archive schema10열이 운영 DB에 생성됐고
행0은 아직 신규 intent가 발생하지 않았음을 뜻한다. 과거 행 백필 또는 운영 테스트 체결은 만들지 않았다.
재기동 이후 첫 로그 구간 ERROR/Traceback0, 관측 heartbeat7초·5심볼 depth 동기화를 확인했다.

Desk의 소유 확인된 PID42800을 기존 `--teardown`으로 종료하고 `--ensure`로 갱신했다.
새 실제 Desk PID51480(부모 launcher28568), 봇 PID19632와 수명 분리. `/api/status`·`/api/trade` 및
선택 거래 `/api/trade/journal`은 HTTP200, server 서명1이다. 새 목록schema1, open0/closed50,
선택 거래closed·이벤트114·원본missing·errors0을 확인했다.
실제 HTTP GET으로5화면×1440/375 총10조합을 렌더해pageerror0·가로overflow0을 확인하고 PNG를 읽었다.
non-GET·외부 chart CDN은 차단했으므로 이번 검증은 외부 차트가 실제 장착됐다는 증거는 아니다.
증거 `%TEMP%/decision-desk-deploy-20260910`의 pre/post-restart·log·HTTP·live-ui.json/PNG다.

실제 화면에서는50행과114이벤트의 기본 펼침이 운영 페이지를17,433px로 늘리는 문제가 보였다.
목록은10건씩 더 보기, 이전 이벤트는 펼침+최근12건 기본 표시, 같은 심볼에서 고유한 ID 앞부분과
줄바꿈으로 개선했다. 원본 기록을 삭제하거나 API 조회 상한을 줄이지 않았다. 새 bulk25행/22이벤트의
더 보기·이전 기록 접근, 기존 포커스·모바일25조합을 재검증했다(pageerror0/overflow0).
관련127tests passed in25.23s. 기존287회귀에 겹치는 수치이므로 더하지 않는다.
최종 브라우저 fixture 증거 `%TEMP%/desk-journal-20260910-final3`.

밀도 보완 `55e06d39`도 origin에 push하고 Desk만 두 번째 갱신했다. 최종 실제 Desk PID36932
(launcher2308), 봇 PID19632는 유지했다. 실제 GET에서10→20 더 보기·선택 상세를 확인하고 운영
1440/375를 재검수했다(pageerror0/overflow0). 데스크톱 운영 전체 높이는17,433→6,936px로 줄었고
보존된 이전 기록은 펼쳐 읽을 수 있다. 초기10조합 결과는 `live-ui-before-density.json`, 최종2폭은
`live-ui.json`/`live-ops-*.png`에 보존했다. 실제 PNG를 직접 확인했다.
02:46 KST 최종 RO 확인: 보유0, kill_entries0/epoch43, 설정 hash 동일, 신규 로그 ERROR/Traceback0,
archive0(새 intent 아직 없음). 테스트 수·백필·실거래 성과·외부 차트 검증을 과장하지 않는다.
