# 세션 결과 — 리플레이 LATTICE 개정 커밋 · 실행 커서 동기화 · 결함 B 수술 (2026-09-03)

> 지시: 대표님 "추천 순서대로 진행해" — 브리핑에서 제시한 ①미커밋 리플레이 개정 커밋
> ②PHASE 커서 동기화 ③결함 B 수술 슬라이스 착수.
> 선행 세션 = [`session_20260903_cr2_control_wiring.md`](session_20260903_cr2_control_wiring.md).

## 0. 착수 시점 실측 (브리핑)

- 봇 **가동 중** PID 45604 · uptime 2h14m · 하트비트 13초 전 · kill_entries=0(epoch 3) ·
  열린 포지션 2(DOGE 롱 47,628@0.081688 · BTC 숏 0.118@77,096.19).
- 성과(`runtime.sqlite3` read-only): 시드 10,000 → 마지막 평가 equity **10,025.24(+0.25%)** ·
  현금 10,040.88 · 누적 실현(수수료 차감 전) +53.64 · 수수료 −12.75 · 펀딩 +0.28 ·
  미실현 −15.64. **오늘(KST) 실현 net +47.38(+0.47%)** = XRP +50.49 / ETH −1.69 / SOL −1.42.
- 워킹트리: 미커밋 11파일(직전 세션 산출, mtime 08:33~08:40) — 리플레이 LATTICE 개정.

## 1. ① 미커밋 리플레이 개정 커밋 — `7260e210`

대표님 (b) 지시 "지금 돌고 있는 봇 그대로를 백테스트로 검증"의 이행분. 커밋 전 전수 검토.

- `driver`: 고정 상수 `REPLAY_MANAGE_MODE`(=PLAYBOOK_ONLY) → **`DEFAULT_REPLAY_MANAGE_MODE`
  (=LATTICE)** 개정 + `manage_mode` 를 `run_replay`/`_run_id`/`_build_report` 런 파라미터로
  승격. note 를 모드별로 분리(`PLAYBOOK_ONLY_`/`LATTICE_MANAGE_MODE_NOTE` +
  `manage_mode_note_for`). `REPORT_VERSION` 4→5.
- `batch`: `BATCH_VERSION` 6→7 + `_existing_report` 3차 방어(같은 판·같은 소스라도
  `manage_mode` 불일치면 재사용 거부 — run_id 소금이 유일 방어가 되지 않게).
- `run_one`: `--manage-mode` 옵션(미지정 = 드라이버 SSOT 해석 — 런처 기본값 리터럴 이원화 차단).
- `desk`: 성적표 행에 `batch_version` 을 실어 **채점 축 분리**(전략 카드·LLM 컨텍스트 정렬 키 +
  `stale_axis`/`axis_note`), 격자 런의 빈 억제 dict 를 "0건"이 아니라 "해당 없음(억제 게이트
  미가동)"으로 정직화, 깔때기 라벨 정정. `_CURRENT_BATCH_VERSION` 상수 복제는 SSOT 드리프트
  잠금 테스트로 봉인.
- 문서: `Goal.md` §1-B 원문 취소선+개정 · `research.md` 설계정정 5 · `HANDOFF_CODEX.md` 성적표
  소비 축(≤4/≤6 = 매뉴얼-only · 5/7 = 모드 명시) 갱신.

### 커밋 전 검증 (실행 출력)
- `tests/auto_trade/replay/{test_driver,test_batch}` **53 passed**
- `tests/test_crypto_desk.py` **64 passed**
- 잔여 `REPLAY_MANAGE_MODE` 참조 **0**(세션결과 1건은 역사 기록) — §3-O① 소비자 전수 grep
- `run_replay` 타 호출부(`scripts/ops/crypto_desk.py:914` · `scripts/replay/kaggle/kernel_bench.py:45`)는
  인자 미전달 = 새 기본값 승계 확인(조용한 축 이원화 없음)
- hook 경고 `desk_data.py:2586/4136 forbidden_execution_endpoint` 대조: 둘 다 **이 diff 밖의
  기존 코드**이고 `api.binance.com/api/v3` **공개 현물 GET**(무인증·무서명·주문 표면 0) —
  정책 §2 허용 범위. S0 아님.

## 2. ② 실행 커서 동기화

- `PHASE.md`: `updated` 08-18→09-03 · Active Phase 에 "2026-09-03 현재 실행선은 실가동 관제·
  라이브 결함 수술로 옮겨가 있다(promotion-grade 큐는 그대로 열린 이월)" 명시 ·
  Immediate next task 를 **결함 B 수술** 로 교체(그 뒤 P2-D0/I10a→O6→M7→D1 순서는 보존) ·
  9월 진행분 실측 문단 신설(관제 큐 SSOT = `~/orca/control/tasks/crypto.jsonl`, 복제 금지).
- 정직 표기: promotion-grade 큐 항목(P2-D0/I10a·O6·M7·D1)은 PLAN 에서 여전히 `[~]`/`[ ]` —
  **08-18 이후 진척 0**이다. 커서가 틀렸던 게 아니라 실행선이 옮겨간 사실이 문서에 없었다.
- `CHECKLIST.md`: 현재 작업·최신 완료 증거 행 갱신 + 대표님 (b) 지시 행 신설.

## 3. ③ 결함 B — 비용 귀속 계측 (수술 1단계)

### 3-a. 실측으로 좁힌 것 (가설 2개를 자체 기각)

선행 세션의 진단은 "reducer 직렬 병목"이었으나 **계측이 그 절반을 기각**했다.

| 구간 | 실측 | 판정 |
|---|---|---|
| 큐 대기(직렬 reducer 경합) | slow-op 로그 29건 전부 **queue-wait 0.00~0.06s** | **기각** — 직렬화는 병목이 아니다 |
| 순수 판정 `run_manage_tick` | **50.0 ms**/건 (n=6 — 저장된 `decision_contexts` 실입력을 `replay_payload_value` 로 복원해 재생) | 기각 |
| semantic replay 인코딩 | **38.2 ms**/건 (n=5, 동일 방법) | 기각 |
| effect/scenario store 읽기 | 0~5 ms (라이브 사본 probe — `read_open_protective_positions` 5ms · `read_incomplete_funding_windows` ×6 = 0ms) | 기각 |
| **나머지 `run_once` 구간** | 4포지션 기준 위 합계 ≈0.36s vs 라이브 관측 **2~5s** → **90% 미귀속** | **미확정 — 라이브 국면 계측으로만 좁혀진다**(§3-O⑥) |

또한 **틱 예산이 실측 비용보다 좁다**: manage/entry = interval 5.0s · timeout **4.0s**
(`app/types.py`), 관측된 본체 2~5s. scan 레인은 같은 병을 2026-08-08 에 이미 겪고 예산을
45/40 으로 올린 선례가 있다(`types.py` 주석). **다만 예산 조정은 이번 슬라이스에서 하지
않는다** — 비용이 정당한지 모르는 채 임계를 올리면 band-aid 다(§3-C).

### 3-b. 배선 (관측 전용 · 판정 무변경)

1. **런타임 로그에 시각 축 신설** — `logging.basicConfig(level=INFO)` 는 `LEVEL:logger:message`
   라 **줄마다 시각이 없었다**. `2026-09-03T00:49:51.986Z WARNING auto_trade.app.x: msg`
   (UTC·ms)로 교체. 지연·순서 진단의 전제 도구이며, 직전 세션의 "봇 종료 요청자·시각 무기록"도
   같은 뿌리다.
2. **레인 국면 스톱워치** `app/types.PhaseStopwatch` — 순차 마크로 틱을 국면으로 분할,
   **벽시계와 스레드 CPU 를 함께** 재고(대기 vs 계산 구분), **라벨별 통과 횟수**를 센다.
   느린 틱(≥ `SLOW_REDUCER_RUN_SECONDS` = 2.0s)에만 WARN 1줄.
3. **manage 21국면 + entry 7국면** 배선. 발화는 `run_once` 의 `finally` 가 소유한다.
4. 임계 SSOT = `app/types.SLOW_REDUCER_RUN_SECONDS` — 레인 계측(`app/ticks.py`)과 공유.

### 3-c. 2렌즈 REFUTE 채택분 (검수가 계측을 고쳤다)

`safety-auditor` + `quant-reviewer` 병렬. **S0·S1 채택 0**(차단 사유 없음). 아래는 전부
"계측이 **거짓 숫자**를 낼 구조"로 지적된 것이고, 실코드 대조 후 **같은 커밋에서 수정**했다.

| 렌즈·등급 | 지적 | 조치 |
|---|---|---|
| quant S1-1 | 예외로 끝난 틱은 국면 로그 0줄 — 실측 실패모드가 "수 초 블록 후 `database is locked`" 라 **가장 필요한 표본이 체계적으로 누락** | `run_once` 를 얇은 래퍼로 분리해 `finally` 가 발화 소유 |
| quant S1-2/3/4 | 라벨-내용 불일치: `apply` 가 최대 10초 공개 depth GET·ADD 06→07 재승인을, `position_frame` 이 포지션당 비풀링 sqlite 재연결(`timeout=10`)을, `group_evidence` 가 durable read 3건을 삼킴 → **다음 수술이 엉뚱한 곳을 판다** | 21국면으로 분해(`kill_authority`·`frame_gate`·`position_marks`·`frame_assemble`·`macro_context`·`add_inputs`·`execute_plan`·`kill_estimate`·`add_lane`·`signal_arrivals` 분리) |
| quant S2-1 | `positions=N` 은 국면 실행 횟수가 아니다(조기반환 4경로) → 1건당 비용 오독 유도 | 라벨별 통과 횟수 계측·표기(`level_book=1.80s/cpu0.30(3)`) |
| quant S2-2 | 벽시계만으로는 "내가 느림"과 "남의 락 대기"를 구분 못 함 — 오프라인 3종 기준선과 **모순 귀속** 가능 | `thread_time` CPU 축 병기 |
| quant S2-4 | 커버리지 테스트가 **항진명제**(텔레스코핑이라 마크를 빼도 합=전체) — 거짓 위안 | 테스트·docstring 정정(합=전체는 항등식임을 명시), 실제 잠금은 **라벨 계약**으로 이전 |
| quant S3-3/S3-7 | 이중 호출 시 epilogue 자기누적 · "예외 안 던짐" 계약 미강제 | 1회 발화 래치 + `try/except` fail-soft |
| safety S2 | **로그 포맷 변경이 소비자를 파괴**(§3-O①): `dashboard/crypto_reader.py:3397` 이 `line.startswith("WARNING:")` 라 신 포맷을 전부 탈락 → 데스크 "경고+/오류만" 화면이 **오류가 쏟아지는 중에도 빈 채로 정상처럼** 보임 | 레벨 판정을 포맷 무관 정규식(`_log_line_level`)으로 교체 — **구·신 포맷 공존**(append 로그) 지원 |
| safety S2 | 그 소비자를 지키는 계약 테스트가 **구 포맷을 하드코딩**해 영원히 초록 | 픽스처를 `_LOG_FORMAT` 으로 실제 포맷해 생성 + 구 포맷 줄 공존 케이스 추가. **뮤테이션 검증**: 필터를 구 판정으로 되돌리면 red 확인 |
| safety S3 (§3-K) | manage 만 계측 = 예시 하나만 고친 것. entry 도 라이브 2.70s·4.09s 실측 | entry 레인 동형 배선(7국면) + 계약 테스트 |
| safety S3 | 데스크에 표출되는 "로그에 타임스탬프 없음" 문구 4곳이 거짓이 됨 | 전 인스턴스 정정(구 포맷 줄 한정으로) |
| safety S3 | 테스트 상대경로 cwd 의존 | `Path(__file__).resolve().parents[3]` |

기각·이월: quant S3-1(`>=0.005` 필터의 침묵 왜곡 — 라벨 13종 유계라 최대 은닉 65ms = 임계의
3.3%, 구조적 불가) · quant S2-3 잔여(`_reducer_guard` 획득 대기는 여전히 어느 계측에도 안 잡힌다
— ticks 레인 계측 확장 필요, **이월**) · safety uncertain(`logging.Formatter.converter` 전역
변경 — 현재 `main()` 을 in-process 로 부르는 코드 0건이라 무해, 배선 생기면 재검토).

### 3-d. 검증
- `tests/auto_trade/app/test_lane_phase_instrumentation.py` **11 passed**(신설)
- 데스크 로그 소비자 뮤테이션 검증: 필터를 구 판정으로 되돌리면 `test_logs_tail_...` **red**
- 로그 라인 실물 확인: `2026-09-03T00:49:51.986Z WARNING auto_trade.app.manage_execution: ...`

### 3-d-2. 자가유발 결함 1건 (기록)

CPU 축 테스트를 **벽시계 대비 비율**로 단정했다가(`cpu > wall/2`) 전체 스위트를 다른 pytest 와
병렬로 돌리는 순간 red 를 봤다 — 부하가 걸리면 바쁜 구간도 선점당해 벽시계가 CPU 를 앞선다.
같은 병(§3-G: 측정 환경 ≠ 실제 조건)이라 **CPU 로 목표를 채우는 방식**(`thread_time` 목표까지
루프 + 벽시계 상한)으로 교체해 부하 무관하게 결정적이 되도록 고쳤다. 원인 = 내가 만든 부하
(동시 pytest 3개)였고, 라이브 봇도 같은 기기에서 돌고 있었다.

### 3-e. 남은 위험 · 다음 한 걸음
1. **계측은 재기동해야 발효된다** — 봇은 디스크 코드를 프로세스 시작 시 읽는다. 재기동 =
   runtime 시작이라 **대표님 명시 승인**이 필요하다(내가 못 하는 이유 = 정책 불변).
   승인 시 `./ctl bot restart` 후 느린 틱 1건이면 90% 미귀속 구간이 이름으로 지목된다.
2. 그 로그를 보기 전에는 **타임아웃 예산(4.0s)을 건드리지 않는다** — 비용이 정당하면 예산
   재산정(scan 45/40 선례)이고, 정당하지 않으면 그 국면 수술이다. 지금 올리면 band-aid.
3. `_reducer_guard` 획득 대기 미계측(quant S2-3 잔여) — 역방향(scan/kill 이 오래 잡아 manage 가
   늦음)이면 아직 숫자가 안 나온다.
4. 별건 티켓: `decision_contexts` 무제한 증식 — 건당 366KB(htf_candles 181KB + level_book 63KB
   + candles 50KB), **시간당 39.9MB**(가동 5시간 555건 199.6MB), 4포지션 국면은 시간당 53~79MB
   → 24h 환산 1.3~1.9GB. 인코딩 비용은 38ms 라 틱 지연의 주범은 아니고 **디스크·원장 위생**이다.

---

## 4. 학습원장 `decision_contexts` 무제한 증식 봉합 (대표님 티켓)

### 4-a. 문제 실측
- `learning.sqlite3` 618행 **222.5MB**, 건당 340~371KB(전 행 균일). 그중
  `semantic_replay_input_json` 이 95%이고 내부는 `htf_candles` 181.5KB + `level_book` 62.9KB +
  `candles` 49.9KB.
- 증가율 **시간당 39.9MB**(가동 5시간 555건 199.6MB). 4포지션 국면은 시간당 53~79MB.
- 생산 지점 = `manage/service.py` 의 `replay_payload_json({...})` — 포지션마다·틱마다 무조건.

### 4-b. 해법 판정 (측정으로 갈림)
| 후보 | 실측 | 판정 |
|---|---|---|
| zlib 압축만 | 220.3MB → 31.8MB (**6.9x**) | **기각(관습해)** — 5초마다 같은 봉을 다시 쓰는 결함은 그대로, 증상만 축소 |
| 내용주소화 dedupe | `htf_candles` 112.7MB가 **고유본 19개**(32.2x) · `candles` 3.4x · `macro_context` 5.1x · `level_book`/`frame` 1.0x | **근본** |
| **채택 = 둘의 합성(저장층 전용)** | 라이브 사본 종단 **238.4MB → 19.6MB (12.1x)**, 635행 27.8초 | 상위 계약 무변경 |

**상위 계약은 한 글자도 바꾸지 않는다**: 저장 직전 4KB 이상 값을 sha256 내용주소 blob(zlib)으로
빼고 읽기 직후 원문을 복원한다. `DecisionContextSnapshotV1`·`context_digest`·재생·귀인은 불변.

### 4-c. 안전 장치
- **왕복 바이트 동일 검증**이 쓰기 경로에 내장 — 복원이 원문과 다르면 압축을 포기하고 원문 저장
  (라이브 618행 전수 **100% 동일**, 포기 0건). 어떤 예외도 원문 폴백으로 흡수(관측 WARN).
- 읽기 경로: blob 은 **자기 digest로 자가검증**, 복원 텍스트를 `context_digest` 와 **바이트 대조**,
  모르는 인코딩·손상 압축은 `DecisionJournalCorruption`(조용한 폴백 금지).
- 구 plain 행은 재작성 없이 그대로 읽힌다. 마이그레이션 전 백업본을 read_only 로 열어도 읽힌다.
- 백필은 rowid 페이징·행 단위 예외 격리·배치 간 양보, 그리고 **런타임 락이 잡혀 있으면 거부**
  (`--force` 로만 감수). 삭제 0.

### 4-d. 최중검수 (review_stack §5) — 검수가 설계 결함 1건을 잡았다

**`/deep-review` 하니스는 미실행**(정직 표기): 프로젝트 사본이 승인 다이얼로그 검증에서 거부되고
(스크립트 제어문자), 사용자 스코프 사본은 읽기 허용 경로 밖이었다. 대체 = 2렌즈 + 모델-독립.

| 채널 | 결과 |
|---|---|
| quant-reviewer REFUTE | S0 0 · **S1 1건(F1) 채택** · S2 4건 채택 |
| safety-auditor REFUTE | S0 0 · S1 1건(A1) 채택 · S2 7건 채택 |
| `/indie-review` (로컬 `dsr14-16k`, 모델-독립) | S0 없음(14b 한계로 커버리지 보증 약함) |

**F1 (S1) — 저장층 codec 을 `manage/` 에 둔 것만으로 기존 코퍼스의 재생이 전부 거부된다.**
`manage_semantic_code_digest()` 는 `manage/*.py` **전체를 원시 바이트로** 해시하고,
`learn/semantic_replay.py` 는 digest 불일치 시 재생을 거부한다. 실측 확정:

```
편집 전(HEAD·CRLF 정규화) 00d43f19ab50708c   = 저장된 618행의 digest
편집 후(codec in manage/) 82bb7cb143bb539f   → 전량 semantic_code_digest_mismatch
codec 을 infra/ 로 이동   00d43f19ab50708c   ✅ 복구
```
(첫 확인 시도는 `git show`(LF) 와 워킹트리(CRLF) 를 섞어 오판했다 — 줄바꿈 정규화 후 재측정.)
조치 = codec 을 `infra/decision_journal.py` 로 이동. 계층상으로도 저장 표현은 판정 의미가 아니고,
이후 저장포맷 변경이 코퍼스를 재전멸시키지 않는다.

**그 밖에 같은 커밋에서 수정한 채택분**: 백필의 런타임 락 가드(A1 — 경고문이 아니라 거부) ·
읽기 경로 바이트 대조 부재(F2) · 모르는 인코딩의 조용한 강등(A8) · compact 예외 시 폴백 미보장(A3) ·
역함수 가드 비대칭(A3) · 백필의 poison-row 영구 정지(A4) · 영구 plain 행에 의한 페이징 정지(A5) ·
새 store 스키마 이원화(A6) · 마이그레이션 전 read_only 백업본 읽기 실패(A7) · 고아 blob(A10) ·
docstring 사실오류(A10) · 압축 행 변조 테스트 부재(A11).

**측정 후 축소한 주장(§3-N)**: safety A2("읽기 경로 지연")는 실측 결과 **라이브 공통 경로에서
+0.55ms**(신규 결정 miss 3.54→4.09ms)다. 같은 결정 재틱(hit)만 20.2→28.9ms(웜) / 18.6→64.6ms
(압축 직후 콜드)로 갈렸다 — hit 은 크래시-재개·동일프레임 재틱에서만 발생한다. 이월로 기록.

**자가유발 결함 1건**: rowid 페이징 종료 조건을 "커서==0"으로 둬 **무한 루프**를 만들었다(테스트
hang 으로 발각). 커서 `None` = 스캔 종료로 계약을 바꾸고 루프 방어 테스트를 추가했다.

### 4-e. 검증
- 컨텍스트 계약 테스트 **25 passed**(신설 12건 — 왕복 바이트 동일·적대 페이로드·dedupe 1행·구 행
  무손상·blob 유실 loud·blob 변조 탐지·모르는 인코딩 loud·페이징 비정지·무손실 백필·멱등)
- 뮤테이션 검증 2건: 압축 배선 무력화 → dedupe·loud-corruption red
- 라이브 사본 종단 12.1x + 표본 의미 동일 · 마이그레이션 전 백업본 read_only 읽기 OK
- 재생 코퍼스 digest 복구 실측(위 4-d)

### 4-f. 남은 위험 · 이월
1. **백필은 봇 정지 후 실행**해야 한다(코드가 거부한다). 대표님 승인 사항이라 이 세션은 라이브
   store 를 건드리지 않았다 — 회수 실측은 전부 사본에서 했다.
2. 압축은 **상한이 아니라 상수배 완화**다. `level_book`(63KB/행)은 중복이 없어 압축만 걸린다 —
   보존/아카이브 정책은 별건이다(safety U2 · quant S2 uncertain).
3. 내용주소화는 **blast radius 를 32배로 키운다**: blob 1행 손상 = 그 봉을 공유한 ~32개 컨텍스트가
   읽기 불가(loud). 백필 전 사본+`PRAGMA integrity_check` 권장.
4. 라이브 manage 경로의 컨텍스트 사전 읽기 실패는 여전히 `except Exception` 으로 WARNING 강등된다 —
   `DecisionJournalCorruption` 만 별도 승격하는 것은 review_priority 변경이라 별건 이월.

### 4-g. [부록] 라이브 백필 실행 — 대표님 승인 후 (2026-09-03 13:52~14:00 KST)

지시: "봇 정지하고 백필 돌린 다음 재기동해". 절차·실측 전량:

| 단계 | 결과 |
|---|---|
| 정지 전 | 봇 07:05:39 가동 · 하트비트 12초 · kill 0 · **열린 포지션 1** · 원장 **342.4MB**(4시간 전 238MB → 시간당 ~40MB 실증) |
| `bot stop` | graceful 종료. 포지션은 durable store 잔존(재기동 boot reconcile 복귀 예정) |
| 백업 | `data/backups/learning_pre_compaction_20260903_135617.sqlite3` 342.4MB · `integrity_check ok` · 912행 (git-ignored) |
| 백필 | **912행 전량 재인코딩**, 5배치(200×4+112), 총 ~71초. plain 잔여 0 |
| VACUUM | 2.1초 · **342.5MB → 28.3MB (12.1x)** |
| 검증 | `integrity_check ok` · 무작위 표본 **12건 전부 백업과 의미 동일**(`read_context` 비교) · blob 1382행 |
| `bot start` | PID 기동 · boot `reconciling→running` · 하트비트 정상 · kill 0 · 열린 포지션 1 복귀 |
| 재기동 후 | 새 결정도 `blob-zlib-v1` 로 저장(913행) — **쓰기 경로 라이브 검증** · 압축/blob 오류 **0건** |

**부수 확인**: 새 로그 시각 축이 실물로 발효됐다(`2026-09-03T04:57:24.045Z INFO auto_trade.app: ...`)
— 결함 B 계측 커밋(`cce1b284`)도 이 재기동으로 함께 발효됐다.

**재기동 직후 저널 DIVERGENCE 1건(BNBUSDT)** — 압축과 **무관**으로 판정한다: ①로그 전체 112건 중
대부분이 시각 축 신설 **이전**(구 포맷 줄)에 이미 발생한 상시 현상 ②축이 다르다(record payload
digest vs 이번에 바꾼 context **저장 표현**) ③compaction/blob 오류 0건 ④해당 record 는 05:00:14
seq 913 으로 정상 기록됐고 7초 뒤 같은 decision_id 에 다른 payload 가 온 동일-프레임 재틱 패턴.
핸들러는 fail-soft 설계다. (인과 부재를 증명한 것은 아니므로 재발 감시 대상으로 남긴다.)

**남은 것**: 백업 342MB 는 다음 정기 점검까지 보존한다(blast radius 32배 — blob 1행 손상 시 그
봉을 공유한 컨텍스트가 함께 읽기 불가). 원장이 다시 커지면 같은 커맨드로 회수하면 된다.
