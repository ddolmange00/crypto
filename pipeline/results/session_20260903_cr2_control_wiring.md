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
