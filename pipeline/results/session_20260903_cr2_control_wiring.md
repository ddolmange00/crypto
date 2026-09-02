# 세션 결과 — CR-2 shadow 관제 배선 + 큐 #2(stash F-1) 전수 판정 (2026-09-03)

> 지시: 대표님 "CR-2부터 진행" — 큐 SSOT = `session_20260902_cr4_prewiring_majors.md` §다음 세션 큐.
> 관제 원장: `~/orca/control/tasks/crypto.jsonl` CR-2 → done · **CR-6 신설(🔒 대표님 승인 대기)**.

## 1. CR-2 — shadow 기동 커맨드 실측 → control jobs.json 등록 (완료)

### 실측 (전부 실행·출력 확인, 봇 기동 0회)
- `bot status`(read-only): 봇 미가동 · flock 해제(clean stop) · kill_entries=0 · 열린 포지션 0 ·
  마지막 관측 ~22.5일 전(정지 상태와 정합).
- `bot start --dry-run`: 실행 커맨드 확정 = `.venv-win\Scripts\python.exe -m auto_trade.app run
  --data-dir data/auto_trade_runtime` (cwd=프로젝트 루트, 로그 append=`logs/v3_runtime.log`),
  `.env` 40키 소싱·`TELEGRAM_BOT_TOKEN/CHAT_ID configured=True`(알림 활성).
- 중복기동 가드: `.venv-win` psutil **7.2.2 실존** → `find_processes` 소유증명 경로 가동,
  이미 실행 중이면 `start`가 rc=0 no-op(keepalive 잡이 정상 가동 중 "failed" 거짓 신호를 내지 않음).
- **오케스트레이터 상주 실측**: `pythonw -m control.orchestrator.orchestrator` PID 12676,
  runs.jsonl 매시 doctor-sweep done.

### 등록 (발화 불가 staged — 관습해 기각의 이유)
- 관습해(= jobs 배열 직등록)는 상주 오케스트레이터의 다음 cron 매치(10분 내)에 **무승인 자동
  기동**이 되어 정책(봇 기동 = 대표님 명시 승인) 위반 → 기각.
- 채택: `control/registry/jobs.json` **`staged_jobs`** 키에 `crypto-shadow-keepalive` 등록.
  오케스트레이터(`orchestrator.py:106`)·doctor(`doctor.py:167`) 모두 `jobs` 배열만 읽음을
  실코드로 확인 — staged 에 있는 한 구조적으로 실행 불가.
  - 잡 사양: `["python","scripts/ops/crypto_ctl.py","bot","start"]` (project runtime
    `.venv-win/Scripts/python.exe` 해석) · `*/10 * * * *` idempotent keepalive(재부팅·크래시 자동
    복구) · timeout 120s · exclusive-per-project · record-and-continue.
- 검증: 현행 doctor **PASS**(jobs 4건 불변) + **승격 뮤테이션 probe**(staged→jobs 이동 사본,
  `--registry-dir`) doctor **PASS**(jobs 5건) — 활성화 날 doctor FAIL 로 오케스트레이터 전체가
  halt 되는 잠재 결합(§3-J) 사전 봉합.
- **활성화 = CR-6 (🔒)**: 대표님 승인 시 entry 를 `jobs` 배열로 이동(1회 편집). 첫 승격 = 곧
  첫 기동 승인이다. AI 가 직접 못 하는 이유 = 봇 기동은 runtime 시작(정책 불변).

### 기동 전 모델-독립 가산 검수 (큐 권장사항 이행)
- `/indie-review` 로컬 ollama — 기본 7b 대신 **deepseek-r1:14b** 사용. 서버 기본 ctx 4096 초과로
  1차 실패 → 파생 모델 `dsr14-16k`(num_ctx 16384, `ollama create`) 생성 후 재실행.
- 대상 = `app/boot.py` 전문(MAJOR-1 reconcile loud-fail 게이트 — 기동 시 첫 실행 경로).
- 결과: **findings 0건**(게이트 정상 판정, 대소문자 정규화·오류 메시지 복구 경로 확인 언급).
  정직 표기: 14b 추론력 한계로 커버리지 보증은 약함 — "no cross-model" 상태는 해제되나
  boot.py 1파일 한정. replay/manage 대형 파일은 60k자/파일 상한으로 미수행(이월 유지).

## 2. 큐 #2 — stash@{0} "F-1 완성" 전수 판정 (전제 자체가 낡은 것으로 실측 확정)

**결론: stash(2026-08-18 kill 시점 snapshot)는 freeze `b67759fe`에 진화형으로 사실상 전부
흡수돼 있었다.** 큐 #2의 "pop 후 완성 필요" 전제는 미확인 기술이었다(§3-N 정정). 12개 파일
전수 대조 결과:

| stash 내용 | HEAD(freeze) 실측 | 판정 |
|---|---|---|
| D4b fundingInfo 캐시(단일 TTL·datetime 기반) | **진화형 실존**: 성공 300s/실패 15s TTL 분리 + `monotonic` 주입 + provenance 헤더 + replay 정적 서빙(`transport.py:450-460`) | 흡수(HEAD 우월) |
| D3 index_price 저장 + `basis_fraction` 컬럼 | index_price 저장·scan 배선(`scan.py:1699`) 실존. basis_fraction 은 부재 | 흡수 / **basis_fraction 기각** — mark·index 두 원값에서 SQL 유도 가능(중복 저장 회피, census 가능) |
| capture 의 topLSR limit=1 요청 제거 | 실존(`test_capture.py:113` green — 요청은 limit=288 divergence 만) | 흡수 — **D4 목표(요청 낭비)는 이미 0** |
| `top_long_short_ratio_field` producer 삭제 | HEAD 는 producer·계약 테스트·replay 서빙 유지 | **기각** — `WEAPON_OWNED_FRESHNESS_FIELDS` 가 이 필드를 무기-소유 필드로 예정(미래 배선 대상, §3-M 구현 기본값). 요청 비용 0 |
| 신규 테스트 6종(캐시 공유·negative cache·single-flight·capture 생략·scan index_price·replay 정적) | 전부 이름째 실존, 176 passed 실행 확인 | 흡수 |
| `test_funding_info_inner_rows_keep_fail_closed_validation` | 소스 검증(중복 행·비정수 interval fail-closed, `binance_rest.py:769-779`)은 실존하나 **회귀 테스트만 부재** | **이식**(유일 미흡수 가치) — HEAD 에 추가, `97 passed` |
| 문서 4종(PLAN/PHASE/plan.md F축 절) | HEAD 가 더 최신(F축 `[x]` 완료 2026-08-18 · 5935 passed · Phase 2-G0) | 흡수 |

- 처분: patch 를 [`session_20260903_stash0_f1_partial.patch`](session_20260903_stash0_f1_partial.patch)
  로 보존 후 `git stash drop`(구 커밋 d4572f81 — reflog 회수 가능 기간 존재). stash 0건.
- 검증: `pytest tests/auto_trade/observe/test_binance_rest.py` **97 passed**(신규 2 케이스 포함),
  F-1 관련 5개 테스트 파일 **176 passed**.

## 3. 검증 결과 종합
- doctor PASS(현행 4잡) + 승격 probe PASS(5잡) — 출력 인용은 세션 로그.
- `pytest` 표적: F-1 관련 5파일 176 passed → 신규 테스트 후 test_binance_rest 97 passed.
- 봇 기동 0회 · 실거래 코드 0 불변 · 타 프로젝트 잡 4개 무변경.

## 3-b. [부록] 대표님 판정 = "1회 수동 기동만" → 실기동 수행 (2026-09-03 00:57 KST)

- 판정: keepalive 잡 활성화는 **보류**(staged 유지), `./ctl bot start` 1회만 승인.
- 수행: `ctl bot start` → PID 10048(lock+cwd 소유증명). **boot reconcile 게이트 통과**
  (reconciling→running — MAJOR-1 게이트의 첫 실기동 통과), 관측 하트비트 11초 전(정상),
  kill_entries=0, 열린 포지션 0.
- F-2 라이브 실증: `macro source capabilities: finnhub=configured fred=configured
  yahoo=keyless_available deribit=keyless_available` + Deribit GEX BTC 828 instruments 수집 +
  뉴스 20건 기록. 진입 레인 실동작(XRPUSDT long band_drifted 보류-재시도 판단).
- keepalive 활성화(상시 자동 복구) = 단기 관측 후 대표님 재판정(CR-6 in_progress).

## 3-c. [부록] 실가동 관측 결과 — 결함 2건 발견 (2026-09-03 01:00~01:15 KST 로그 감시)

§3-O⑥(정적 검수가 못 잡는, 환경·시간이 개입해야 드러나는 계열)이 그대로 재현됐다.
CR-4 무결점 검수·스위트 6,037 green 을 통과한 코드가 실가동 15분 만에 2건을 드러냈다.

### 결함 A — 호스트 시계 -2.2초 (실세계·확정)
- 증상: `exchange clock offset -2.2s ... REFUSED (1.0s safety bound)` 반복 — 봇이 offset 채택을
  거부하고 +0.000 유지(설계 정상), 관측 데이터 품질 강등 가능 상태.
- **근본원인 실측: Windows Time(W32Time) 서비스 미가동**(`w32tm` → 0x80070426). NTP 규율 부재로
  22일간 RTC 드리프트(직전 런 -0.255s 채택 → 이번 -2.2s 거부). `Start-Service` 는 관리자 권한
  부족으로 실패 — **대표님 액션**(내가 못 하는 이유 = 관리자 권한 필요):
  관리자 PowerShell 에서 `Start-Service W32Time; w32tm /resync` (+영구화
  `Set-Service W32Time -StartupType Automatic`).

### 결함 B — entry/exit/manage/kill 틱 동기 TimeoutError 간헐 반복 (구조 진단·원인 잡 미확정)
- 증상: 네 레인이 **함께** TimeoutError 로 실패(연속 1~4회) 후 회복을 반복. scan 은 대체로 독립.
  하트비트는 내내 정상(41초 이하) — 봇은 degraded-but-working.
- 구조 진단(실코드): 네 레인의 블로킹 본체는 전부 `_run_reducer` 경유 =
  **`_reducer_executor(max_workers=1)` 단일 스레드 직렬**(`ticks.py:573,592,626,659`·`:286` —
  mutation 단일경로 설계와 정합). 따라서 느린 reducer 잡 1개가 네 레인의 대기 틱을 동시에
  timeout 시킨다 — 관측 시그니처와 정확히 일치.
- 원인 잡은 `미확정`(가설): XRPUSDT 대기 leg 의 band 체크가 ~2초 간격으로 돌고 있어(entry 레인
  로그) 그 안의 공개 GET/저널 write 가 네트워크·디스크 순단에서 수 초를 먹는 것으로 의심.
  reducer 스레드 위에서 네트워크 I/O 가 도는지 여부·잡별 소요 계측이 후속 확인 대상.
- 안전 평가: escalation 은 설계된 fail-closed 다(`worker_group.py:82-89` — 연속 5회 → worker
  death → 재기동 예산 5회/rolling window → GIVEN_UP → **kill trip** + 텔레그램 경보). 무인
  구간 최악 결과 = 진입 차단 래치이지 폭주가 아님. 열린 포지션 0.
- 처분: 실가동 유지(승인된 관측 런) + 격상 신호만 감시(GIVEN_UP·kill trip·Traceback).
  근본수정은 review_priority(entry/manage 레인) 계측→진단 슬라이스로 별도 수행(2렌즈 필수) —
  라이브 중 hot-patch 금지.

## 3-d. [부록] 데스크 앱 기동 실패 근본수정 (대표님 "앱 실행할 때 에러·대시보드 로딩 안 됨")

- 증상(01:17 KST 실측 타임라인): 1차 ensure "desk did not come up within 10s" → 2차 ensure
  "port 9103 occupied by a NON-desk process" 거부 → 앱 에러. 그러나 1차가 띄운 데스크는
  orphan 으로 계속 부팅해 이후 완전 정상 서빙 중(서명 헤더 4ms 응답 실측 — PID 48200).
- 근본원인: **"부팅 중인 우리 데스크" 상태가 두 판정 모두에서 오판됨.** ①readiness 하드
  데드라인 10s < 부하 하 실측 콜드부트 17s+ ②소켓은 바인드됐지만 HTTP 스레드가 아직
  응답 전인 창에서 한 발짜리 3s 서명 probe 실패 = foreign 판정. 머신 부하 배경 = LoL
  게임 + 데스크 LLM(qwen2.5:14b, 11GB GPU 상주) + 봇 + (세션 중 돌린 dsr14-16k) —
  같은 시간대 봇의 SSL 핸드셰이크 타임아웃·reducer 틱 타임아웃과 동근.
- 수정(`116c3667`): readiness 10s→50s(`_DESK_READY_TIMEOUT_SECONDS`) + 무서명 리스너에
  20s 서명 grace 루프(`_FOREIGN_PORT_GRACE_SECONDS` — 서명되면 제시·해제되면 fresh 기동·
  끝까지 무서명이면 종전과 동일 거부 = 스푸핑 방어 불변). 셸 하드 타임아웃 75s 안에
  최악 복합 70s. 신규 테스트 2건 + 기존 27/60 green. EXE 는 레포 스크립트를 직접
  실행하므로 재빌드 불요 — 다음 앱 실행부터 적용.
- 봇 관련 후속 실측: scan 레인이 SSL 핸드셰이크 타임아웃(3회)으로 연속 5회 예산을 소진해
  **worker death→supervisor 재기동이 3회 발생 후 정상 복귀**(scan:15까지 진행, 하트비트
  정상) — escalation 설계가 실제로 자가 회복함을 확인. 결함 B 의 원인 축은 reducer 직렬
  + 네트워크/시스템 부하 복합으로 좁혀짐(계측 슬라이스는 유지).

## 3-e. [부록] 데스크 모바일 보강 (대표님: 배율·KST·실시간 표시·모바일 짤림) — `72d7a781`

- 배율: `/api/trade` 정규화가 리더의 `leverage` 를 떨어뜨리던 소비자 배선 단절(§3-O①) 봉합 →
  포지션 표 "배율" 열(라이브 실측 XRP/DOGE 2x). KST: 공용 포맷터 KST 화 + 상단 현재 KST
  초시계·데이터 신선도(실시간≤20s/지연≤60s/두절 — 폴링 7s 근거). 모바일: ≤36rem 에서 넓은
  표 자기 스크롤(`.content overflow:clip` 짤림의 뿌리) 외 재배열 — headless 실측 가로
  오버플로 0·데스크탑 조성 불변. **부수 발견 결함 봉합**: psutil 없는 시스템 파이썬 데스크가
  프로세스 열거 불가를 "봇 0개"로 위장해 가동 중 봇을 '정지'로 방송(§3-O② 조용한 폴백) →
  열거 불가 정직 보고 + flock 점유(lock_held) 1.5순위. 테스트 182 passed. 구 orphan 데스크
  교체 재기동으로 발효(서명·마커·API 실측).
- 봇 종료 관측(01:5x KST): scan:40 까지 가동 후 `stopping → failed` — 트리거는 자동매매 OFF
  상태의 앱 수명주기 결합(앱 종료 = 봇 종료, 설계 거동)으로 추정(`미확정` — 종료 요청 주체
  로그 무기록), **종료 정리 중 failed 상태 + 직전 manage 저널 DIVERGENCE 1건은 이월 티켓**
  (포지션 2건은 durable — 다음 부팅 reconcile 복귀 대상). 재기동 = 대표님 판단.

## 3-f. [부록] 봇-앱 수명 완전 분리 (대표님 계약 2026-09-03) — `29a4f031`

- 지시 원문: "앱 끄면 봇도 꺼지는거 설계한적 없을텐데 봇돌아가는거랑 앱 끄는거랑
  분리시켜놔줘. 앱을 꺼도 자동매매 켜져있으면 자동매매는 돌아가야지."
- 새 계약(구 08-04 "앱 끄면 꺼지게"·08-10 토글-OFF-teardown-정지 계약의 봇-절반 대체):
  **앱 종료 teardown 은 데스크만 정리하고 봇은 어떤 경우에도 건드리지 않는다.** 봇 정지
  경로 = 자동매매 OFF 토글(그 자리에서 즉시)·kill·ctl 뿐. ON+사망 시 앱 기동 복원은 유지.
- 이행: teardown 봇-정지 가지 제거 + 수명주기 문구 전 인스턴스 갱신(버튼·confirm·주석·help)
  + 테스트 반전·lease 직렬화 랑데부 이전(89 passed). teardown 은 앱이 새 프로세스로 디스크
  코드를 실행하므로 즉시 발효, UI 문구는 데스크 교체 재기동으로 발효.
- 원상복구(지시 취지 이행): 자동매매 ON 설정 + 봇 재기동 — **열린 포지션 2건(XRP·DOGE 롱)
  reconcile 첫 실통과**, 하트비트 6초 정상, 데스크 `bot_alive=true`(psutil 폴백 수정 실증)·
  `autotrade_enabled=true`. 이제 앱을 꺼도 봇은 계속 돈다.

## 3-g. [부록] 결함 A 종결 + recovery kill 자가 회복 아크 실증 (2026-09-03 아침)

- **결함 A(호스트 시계) 종결**: 대표님이 관리자 PS 로 `W32Time Automatic+Start+resync` 수행.
  실측 로컬-바이낸스 offset **-0.084s**(종전 -2.2→-2.7s 드리프트 진행 중이었음). 봇 로그의
  분당 REFUSED 가 재동기화 시점 이후 **0건**(마지막 REFUSED 라인 뒤 476줄 무재발).
- **recovery kill 자가 회복 아크(설계 검증)**: 재기동 직후 `recovery:protective_only` kill
  latch(epoch=1) — 원인 = 4h45m 정지 outage 로 XRP 의 exit-eval 워터마크 gap → 재무장 gap
  guard 가 supersede 를 defer(구 STOP 유지 = 안전 방향) → 보호부채 3틱 지속 판정. 이후
  XRP 가 **정상 경로로 익절 종결**(부분익절 21:47/21:48 net_r +1.04/+1.02 + 보호스톱 22:09
  net_r +0.65 = **+50.49 USDT 실현**) → 부채 소멸 → healthy 3샘플 → **kill 자동 해제** →
  신규 진입 재개(BTC·ETH 숏, 해제 이후 순서 로그로 확인 — 래치 중 진입 0). fail-closed
  보호·자동 해제·재개가 전부 사람 개입 없이 완주.
- **신규 계측 첫 수확(결함 B)**: slow-op WARN 이 원인 잡을 실명으로 지목 —
  `manage on reducer pool run 2.09~3.17s`·`entry run 2.70s` (경고 근거 임계 2.0s). 결함 B
  수술 슬라이스의 입력 확보.
- 신규 이월: ①비정상 종료가 남긴 `mng-reduce` 효과 2건 `claimed` 잔존(청산은 정상 완결 —
  stale artifact, boot reconcile 의 claimed-expiry 검토 대상 S2) ②`manage rearm deferred`
  동일 INFO 가 틱마다 반복(수백 줄 로그 홍수 — 상태 변화시만 기록으로 S3) ③이전 종료의
  phase→failed + 저널 DIVERGENCE 는 기존 이월 유지.

## 4. 잔여 위험 · 이월
1. **CR-6 (🔒)**: staged 잡 활성화 = 첫 기동 — 대표님 승인 대기. 승인 시 `jobs.json` 의
   entry 를 `staged_jobs`→`jobs` 로 이동만 하면 됨(뮤테이션 probe 로 doctor PASS 사전 확인됨).
2. keepalive 잡은 **kill 래치를 감지하지 않는다** — 프로세스 생존만 보장. kill 래치 ON 채로
   "가동 중" 이 되는 상태는 `bot status` 종합 판정/데스크가 커버(기존 표면). 관제 화면에
   하트비트·kill 상태를 올리는 것은 별도 슬라이스.
3. 모델-독립 검수는 boot.py 1파일 한정(14b·16k ctx). manage/service.py 등 대형 파일 검수 이월
   (전 세션 문서 §잔여 위험 8 항 후속).
4. **큐 #3·#4 델타 대조 결과(본 세션 판정): 잔여 델타 0 — freeze 가 이미 완료 상태를 담고 있다.**
   PLAN.md §4 는 F-2(keyless 결박 해체+Route-A+passive detector+allocation seam, active 편입
   안 함)·F-3(N4 organ 수렴)·F-4(N6 LONG/SHORT 대칭)·F-5(D8 freshness) 전부 `[x]`(2026-08-18,
   5935 passed)로 기록하고, 스팟 검증도 일치: `MacroAlignmentFact`(`macro_alignment.py:110`)·
   `DetectionContext` 체인 실존, `deribit_endpoints.py` 키 파라미터 0(무키), macro/gamma 테스트
   26 passed. 워킹트리 clean·stash 0 이라 미커밋 델타는 물리적으로 없음. 09-02 큐 #3·#4 는
   낡은 서술이었다(§3-N 정정 — 09-02 세션이 freeze 내용을 전수 대조하지 않고 큐를 승계).
5. 실행 가능한 잔여 = 큐 #5 검수 이월 티켓(전부 "배선 후 무방" — cluster heat-패턴 통일
   [reducer 대수술·별도 슬라이스] / playbook overlay 억제 기록 보존 [manage 2렌즈 필수] /
   U1·U2·tolerance 1e-12 실측 probe / boot 게이트 실 store e2e / suppressed_action 타입 컬럼 /
   데스크 실브라우저 QA·SRI [🔒 앱 기동 승인 시]) + 큐 #6 백테스트 재개(🔒).

## 5. [부록] 관측 런 종료 — 런타임 phase `failed` (2026-09-03 01:4X KST, CR-2 세션 기록)

- 타임라인(로그 실측): manage 저널 **DIVERGENCE** 1건(DOGE leg, `manage-7f737134ddfcb73d3e493fb4`,
  digest 불일치 — 핸들러는 fail-soft 설계라 사인 아님, `manage_execution.py:2522-2545` 실확인 +
  PIT `manage.decision_divergence` 이벤트 기록) → 직후 `phase -> stopping` → **`phase -> failed`**.
- **stop 요청자·cleanup 실패 사유는 로그 무기록**(grep stop_reason/graceful/cleanup 0건) — `미확인`.
  후보(미검증): 데스크 앱 수명주기 결합의 teardown / 병렬 세션의 조작 / cleanup 타임아웃.
  stop-initiator·cleanup-failure 로깅 부재 자체를 관측성 결함으로 이월.
- 종료 시점 상태: shadow 포지션 2(XRPUSDT·DOGEUSDT long) durable store 잔존 — 재기동 시 boot
  reconcile 복귀 대상(두 심볼 모두 config 내라 MAJOR-1 게이트 통과 예정). kill 0. 실자금 0.
- 이 런의 수확: boot 게이트 실통과 · F-2 매크로 라이브 실증 · scan worker death→supervisor
  자가회복 3회 실증(병렬 세션 §3-d) · 결함 A(W32Time)·B(reducer 직렬 병목) · DIVERGENCE 실샘플
  1건 · stop 관측성 공백. **본 세션(CR-2)은 여기서 봇 조작 종료** — 재기동은 대표님 판정,
  결함 B 후속은 병렬 세션이 `ticks.py` 수정 진행 중이라 그쪽 소유로 넘긴다(충돌 방지).
