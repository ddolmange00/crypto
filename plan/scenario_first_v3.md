# plan/scenario_first_v3 — v3.1 체크포인트 게이트·작업 ID 상세

> 루트 [`PLAN.md`](../PLAN.md) §1(10눈금)·§2(ID)를 여기서 풀어 쓴다(규격 = PROJECT_LAYOUT §2). 목표 = [`STRATEGY.md`](../STRATEGY.md) v3.1 · 구조 = [`ARCHITECTURE.md`](../ARCHITECTURE.md) · 설계 원문 = `docs/research/2026-09-23-scenario-first-v3/06~12`(근거이지 권위가 아님). 2026-09-23 v3.1 설계 동결판.
> 명령은 **제안 형태**이며 대부분 아직 저장소에 없다. 2026-09-24 현재 있는 것: `./ctl bot status` · `crypto-runtime maintain --plan|archive seal|archive verify` · 구조 검사 테스트 3종(`no_private_capability`·`arch_deps`·`arch_kernel_purity`) · `scripts/viz/build_cryptoplan.py --check|--json`(D08-b) · `crypto_etl`(holdout·legacy export, 10% 작업 중). cargo 명령은 `--manifest-path rust/Cargo.toml --locked`를 생략해 적는다. `✓ok` = `^test result: ok\. \d+ passed; 0 failed`. 수치는 근거가 없으면 `# unverified initial`이다. T 뒤 `c` = contract 층, `′` = 변형, 표시 없음 = 그 눈금에서 E2E로 끝남.

## §0. 진행률 산정 규칙

### §0-1 세 배지 (하나의 완료율로 합치지 않는다)
| 배지 | 내용 | 표기 |
|---|---|---|
| 설계 | 0% 시작점 check C00-01~12 | `설계 PASS` 또는 `설계 g/12` |
| **플랫폼(막대)** | PLAN §1 10행. 100% = `PLATFORM_SHADOW_COMPLETE` | 현행 생성기 = `NN%`. D08-b 뒤 = `NN% (다음 눈금 g/n)` |
| 경제성 | M0·M1·M2·M3 각각의 상태(§7) | 막대와 섞지 않는다 |

### §0-2 수용 check
- 필드: `check_id`(C<눈금>-<nn>) · 소유 ID · 명령 · 기대 출력(요약 줄 정규식) · 증거 파일 · 반례 T · 층(contract/E2E).
- check 표는 이 문서 §2의 각 ID 아래에만 둔다(새 backlog 파일 금지, AGENTS §6).
- 테스트 이름 앞에 T 번호를 붙인다(예: `t30_pair_cards_armed`). `cargo test -- --list`로 T별 존재를 센다.
- **green 조건(모두 충족)**
  1. 명령을 실제로 실행했고 exit 0이며 출력이 기대 정규식과 맞는다.
  2. 증거 파일 경로(`pipeline/results/session_*.md` 또는 run 산출)가 check 칸에 있다.
  3. 증거에 git sha가 있고 그 커밋 뒤 소유 경로가 바뀌지 않았다. 바뀌었으면 `STALE` = green 아님.
  4. mock·stub이 아니다. T check는 소유 crate의 공개 API를 호출한다. 테스트 안에서 만든 가짜 구현으로는 green이 될 수 없다.

### §0-3 식
- 플랫폼 % = `완료` 행 수 × 10(PLAN §1). 생성기는 상태 칸이 정확히 `완료`인 행만 센다.
- 세부 표시(D08-b, 2026-09-24): g/n은 %에 **더하지 않고** `0% (다음 눈금 g/n)`처럼 따로 보인다(대표님 요청 0·10·…·100 눈금과 PLAN §1 식을 따름). 아래 k 정의는 '다음 눈금'을 고르는 데만 쓴다. 옛 식 `P = 10·k + ⌊10·g/n⌋`은 폐기.
  - k = 자기 check와 그 아래 모든 눈금 check가 green인 가장 높은 눈금(눈금 PASS = check 전량 green ∧ 해당 커밋·눈금의 검증 증거 green ∧ lead 판정 ∧ 대표님 OK).
  - g/n = 눈금 k+10의 green check 수 ÷ 전체 check 수.
- **n은 0% 시작점에서 동결한다.** 바꾸려면 재승인.

  | 눈금 | 10 | 20 | 30 | 40 | 50 | 60 | 70 | 80 | 90 | 100 |
  |---|---|---|---|---|---|---|---|---|---|---|
  | n | 18 | 14 | 12 | 12 | 14 | 11 | 11 | 13 | 27 | 16 |
- 90% n 13 → 23: 대표님 2026-09-27 "저대로 플랜에 넣고 일단 권장대로 가자"(컨텍스트 층 I38-a·b·c·d·e·f, C90-14~23) = 재승인.
- 2026-10-01 대표님 3영역·전체 패키지·② 우선 지시(D-39·D-40): 연구 C90-01~08을 플랫폼 인수에서 분리하고 신규 C90-24~35 추가(90 n=27). 비게이트 I36 C100-04·05를 연구로 분리하고 C100-13~18 추가(100 n=16). 기존 연구 계약/증거는 삭제하지 않고 아래 해당 ID에 보존한다. 이번 계획 갱신은 새 check green이 아니다.
- 위 눈금 check를 먼저 끝내면 %에 넣지 않고 `선행 green n건`으로 따로 보인다.
- 회귀로 check가 red가 되면 k가 자동으로 내려간다. 내려간 이력은 `aibrain/state/STATUS.md`에 한 줄.

### §0-4 %를 올리지 않는 것
증거 경로 없는 `완료` · 문서·계획·테스트 파일이 있기만 한 것 · `cargo check`만 통과한 것 · 재실행하지 않은 세션 기록 · 경제성 PASS.

### §0-5 판정 절차
1. lead가 check 표와 해당 검증 근거를 인용해 판정한다.
2. 검수 채널 = AGENTS §11(전략 구역 astra · S0 구역 astra + safety-auditor · 인프라 opus code-reviewer). accepted S0·S1·S2 0건.
3. 대표님 OK → PLAN §1 해당 행 상태 = `완료`.
4. 눈금 안 세부 진행률은 lead가 ⑥ 커밋마다 갱신한다. 대표님 OK는 눈금 통과 때만.

## §1. 체크포인트 게이트

### §1-0 0% 시작점 — 설계 동결 (D08)
0%는 행이 아니라 출발선이다. 이번 설계 동결 커밋이 0%를 연다.

| check | 내용 | 소유 |
|---|---|---|
| C00-01 | D-13~D-22 대표님 OK를 STRATEGY §0에 기록 | D08 |
| C00-02 | D-23~D-32 = v3.1 결론 5 표 권장값 일괄 채택 기록(대안 = 절제 arm) | D08 |
| C00-03 | D-33~D-38 · T22 → R08 · BNB MMR 0.010 · holdout 원장 위치 · 레이크 writer 규칙 기록 | D08 |
| C00-04 | accepted finding 146건 반영표 + 부록 S-01~S-19 해소안 반영 | D08 |
| C00-05 | M1 사양 1벌: D-1식(KST 일 로그수익 단측 α 0.0125 하한 > 0, 체결 arm ③ 비관). DSR·PBO는 동결 적격 조건(A) | D08 |
| C00-06 | 반례 T01~T137 전수. T마다 contract/E2E 소유 ID. 눈금 출구 = 소속 ID T의 합집합 | D08 |
| C00-07 | PLAN §1 10행 표 · §2 새 ID · I20 🟡 · I36 재정의 · I33 순서 재배치 | D08 |
| C00-08 | ARCH §1 의존 재배치 · §2 AuthorityState·CoreSymbol · §3 저장 계약표·커널 입력 레지스트리 · §5 · §6 AuthorityChanged | D08 |
| C00-09 | 생성기 `--check`(파싱 실패·증거 없는 `완료`·문서 간 상태 불일치 → exit 1) | **D08-b(열린 항목, OWN-H)** |
| C00-10 | 정본·plan·rust 골격 커밋(이번 작업 파일만 명시 add, `rust/target` 제외) | D08 |
| C00-11 | AGENTS 최소 수정(lead)과 대표님 지시 기록 | D08 |
| C00-12 | 최종 반증 S0·S1 accepted 0 | D08 |

- 수용 명령: `git status --porcelain -- STRATEGY.md ARCHITECTURE.md PLAN.md AGENTS.md PHASE.md plan/ aibrain/state/STATUS.md rust/` → 빈 출력. D08-b 뒤 `.venv-win/Scripts/python.exe scripts/viz/build_cryptoplan.py --check` → exit 0, `parse_failures=0 evidence_missing=0 state_mismatch=0`.
- D08-b는 0%의 열린 항목이다. 10% 행을 `완료`로 적기 전에 닫는다.
- 롤백: 정본 권위 충돌(S0/S1)을 다시 찾으면 0%를 닫지 않은 것으로 본다.

### §1-1 10% — 기준선 봉인·저장 계약·데이터 감축·자동 압축 보관·도구체인·holdout 잠금
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 0% 커밋 ∧ 대표님 OK(OWN-E) ∧ `./ctl bot status` 미가동 |
| 포함 ID · check | I20(C10-01~03·14) · I20-b(C10-04~06) · I20-c(C10-07~10·12) · I20-d(C10-15·16) · I20-f(C10-17·18) · I21-a(C10-11) · 공통 C10-13(회귀 검증 증거). n = 18 |
| 수용 명령 → 기대 출력 | ① `./ctl bot status` → `미가동` ∧ 자동매매 의사 OFF(`data/auto_trade_runtime/autotrade_enabled` 없음 = 데스크·keepalive 자동 기동 불가) ∧ `T_stop_final` 뒤 `logs/v3_runtime.log`의 `crypto_ctl start` 마커 0 ∧ 두 실측 사이 `data/auto_trade_runtime/*.sqlite3*` 크기 합 변화 0B. **봇은 섀도우 완전 구현 전까지 켜지 않는다(대표님 2026-09-25) — 봇이 꺼진 동안 용량 변화 창을 기다리지 않는다**<br>② 봉인 매니페스트의 sha256·행수·PK 최소/최대 = 원본 읽기 전용 조회값<br>③ `crypto-runtime maintain --plan` → `unbounded=0 unowned=0 no_consumer=0 arch_mismatch=0`(뒤따르는 `overrides=<n> unattributed_bytes=<n>`은 정보 — 레거시 §3-9 바이트는 LG7까지 unattributed)<br>④ C: 여유 ≥ 115GB 실측. runway ≥ 30일은 크립토가 쓰는 동안에만 측정 가능 → 80% 기록기 24h bytes/day(C80-10·11)·정비 census 빠른 누수 규칙으로 이관(대표님 2026-09-25 "봇을 안켤건데 용량변화를 어캐보냐")<br>⑤ I20-d 단계마다 `du -sb` 전후 값 + `crypto-runtime archive verify` → `rows_equal=true logical_hash_equal=true sha256_equal=true`<br>⑥ `cargo test -p crypto-store --test retention` → ✓ok<br>⑦ `uv run --project python python -c "import duckdb,pyarrow,polars,scipy;print('ok')"` → `ok`<br>⑧ `cargo clippy --all-targets -- -D warnings` → exit 0<br>⑨ `cargo test -p crypto-shadow --test no_private_capability` · `cargo test -p crypto-runtime --test arch_deps --test arch_kernel_purity` → ✓ok<br>⑩ `crypto_etl holdout verify` → `chain=ok final_locked>=1` |
| 반례 T | T112c(정비 멱등) · T113c(크래시 수렴) · T137(arch_deps) |
| 대표님 확인(필수) | 봇 정지 유지 · COLD 매체(OWN-G) · 설치·의존(OWN-F) · 감축 단계별 삭제·이동(OWN-I·OWN-J) · OS 예약 작업(OWN-L) · LAB prereg v2(OWN-M) · kill 배선 S0 검수 |
| 하지 않는 것 | 봇 기동·재기동 · Arm A 로스터·다이얼·정책 변경 · 거래 증거 행 수정·삭제(압축 보관만) · 해시 대사 전 원본 제거 · 보존표 밖 자동 삭제 · stockbot의 C:/pt 몫 · `.venv-win` 변경 · 레이크 적재(20%) |
| 롤백 | 봉인본 해시 불일치 → 재봉인(원본 무변경) · holdout chain 불일치 → 원인 보고 뒤 시드 재작성 · 압축 보관 해시 불일치 → 원본 유지·그 단계 중지·보고 · 봉인 뒤 봇 재기동 → 10%로 되돌리지 않고 경보만, B05 끝 연장, C100-10 red · 디스크 게이트 FAIL → 20% 착수 금지(I20-d로 해소) |

### §1-2 20% — H1 레이크 + domain·수치·시간·봉 SSOT
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 10% `완료`. 예외: I22의 domain·수치·시간 부분은 0% 뒤 착수 가능, 과거 로더는 C20-02 뒤 |
| 포함 ID · check | I21(C20-01~06) · I22(C20-07~12) · I20-e(C20-13) · 공통 C20-14. n = 14 |
| 수용 명령 → 기대 출력 | `crypto-runtime lake verify --manifest data/lake/_manifests/binance_um.json` → `integrity=PASS`(매니페스트 위치 = ARCH §3-2 f행 `data/lake/_manifests/<venue>.json`, 형식 = `rust/crypto-domain/schemas/lake/manifest.v1.json`) · 같은 명령 2회 → `seal content_hash=` 값 동일 · `cargo test -p crypto-domain -p crypto-data -p crypto-store` → ✓ok · Python ↔ Rust 수치·시간·정준 해시 교차 golden → 바이트 차이 0 · `crypto-runtime archive verify --store arm_a` → `rows_equal=true` |
| 반례 T | T01(초↔ms 포함) T02 T04 T05 T27′(잠금 창 로더 거부) T38′(봉 해시) T45 T105 T111 T114 T115 T123 T124 T134 |
| 대표님 확인 | 공개 GET 다운로드(용량 보고 뒤) · COLD 이동(I20-e) |
| 하지 않는 것 | Python·DuckDB의 레이크 쓰기(staging까지만) · DataFusion 결정 경로 · 잠금 창(VALIDATION·FINAL) 로드 · Kraken 자료를 판단 입력으로 사용(교차검증 리포트만, FINAL 셀은 잠금) · 매매 판단 코드 |
| 롤백 | 매니페스트 무결 FAIL → 그 파티션 재적재 · content_hash 변동 → 원인 귀속 전 30% 착수 금지 |

### §1-3 30% — 지도 생산자 + 이관 동결
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 20% `완료`. I30-a는 0% ∧ I20-c 뒤 병렬 가능 |
| 포함 ID · check | I23(C30-01~07) · I23-d(C30-08·09) · I30-a(C30-10·11) · 공통 C30-12. n = 12 |
| 수용 명령 → 기대 출력 | `cargo test -p crypto-map` → ✓ok · 오라클 parity 리포트 → `mismatch=0` · `crypto-runtime perf map --release` 리포트 · `scripts/research/golden_export_map.py` → `cases.jsonl` + `legacy_git_sha` · I30-a 처분표 → `undisposed=0` |
| 반례 T | T41 T49 T62 T63c T64c T65 T66c T77 T78 |
| 대표님 확인 | 밀도가 하한 미달이면 D-32 결정 |
| 하지 않는 것 | 옛 19무기 Rust 1:1 parity · fixture 통과용 파라미터 변경(SAF-14) · `export_golden_rust.py`를 형식으로 재사용(NEW-07) · `pycompat.rs`를 운영 커널에 사용 · I30-a에서 쓰기(`.venv-win` 읽기 전용) |
| 롤백 | parity 불일치 → 그 생산자 수정(20% 계약 불변) · 처분 누락 → I30-a 미완, I27·I29 golden 착수 금지 |

### §1-4 40% — 레벨 상태기계·추세·rank
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 30% `완료` |
| 포함 ID · check | I24(C40-01~06·10) · I25(C40-07~09·11) · 공통 C40-12. n = 12 |
| 수용 명령 → 기대 출력 | `cargo test -p crypto-map --test lsm_transitions --test trend_states` · `cargo test -p crypto-data --test barrier_order` · `cargo test -p crypto-scenario --test rank_total` → ✓ok · `crypto-runtime perf step --stage map` 리포트 · FX-0918-A LevelEvent 시각표 보고 |
| 반례 T | T09 T29b T30c T33c T34 T50~T58 T61 T74~T76 T92c T94 T95 T107 T108c T109 |
| 대표님 확인 | 보고만 |
| 하지 않는 것 | 카드 생성(50%) · 고정 N봉 구조 단축 · 현재가 위치만으로 역할 변경(ROLE_FLIP은 ACCEPT에서만) |
| 롤백 | 전이표 반례 red → 그 행 수정, 30% 생산자 불변 확인 |

### §1-5 50% — 카드북 + 트리거·레시피 + 조기 경제성
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 40% `완료` ∧ C30-10·11 green(I27이 I30-a golden을 씀) |
| 포함 ID · check | I26(C50-01~05·14) · I27(C50-06~12) · 공통 C50-13. n = 14 |
| 수용 명령 → 기대 출력 | `cargo test -p crypto-scenario` → ✓ok · FX-0918-A 카드 결정표 1회(사전 등록 config_hash, 비게이트) · `crypto-runtime replay --stage scenario --run-manifest <m>` → `python/src/crypto_research/early_edge.py` 리포트(C50-14) · `crypto-runtime perf step --stage scenario` 리포트 |
| 반례 T | T06 T08c T10 T11 T18 T29a T30 T33 T37c T40c T42c T59 T60 T63 T64 T66 T67~T72 T97c T100(보고) |
| 대표님 확인 | C50-14 계속 조건 미달이면 D-24·D-32 결정. 그동안 막대는 50%에 멈춘다 |
| 하지 않는 것 | 새 카드 종류 · 옛 detector 수치를 권위값으로 사용(전부 `# unverified initial`) · 09-18 fixture 통과용 튜닝(SAF-14) · C50-14에서 VALIDATION·FINAL 창 사용 · 조기 경제성 결과로 동결 설정 변경 |
| 롤백 | 카드·트리거 반례 red → 그 모듈 · C50-14 미달 → 60% 착수 보류(되돌림 없음) |

### §1-6 60% — 미세구조 + 자본·리스크
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 50% `완료` ∧ C50-14 계속 조건 충족(또는 D-24·D-32 결정). I28과 I29는 I26 뒤 서로 병렬 |
| 포함 ID · check | I28(C60-01·02) · I29(C60-03~10) · 공통 C60-11. n = 11 |
| 수용 명령 → 기대 출력 | `cargo test -p crypto-scenario --test microstructure` · `cargo test -p crypto-campaign --test capital --test primitive_golden` → ✓ok · `crypto-runtime perf step --stage campaign` 리포트 |
| 반례 T | T03c T08 T14 T16 T19c T23 T36c T37 T40 T42 T43c T44c T46 T73 T83 T84 T96 T98 T102 T126 T127c T131 T132 T136 |
| 대표님 확인 | 보고만 |
| 하지 않는 것 | 헤지·양방향(R08) · 청산 거리 k=3 옛 식 · 미체결 예산 이월 · 거래소 stepSize 대신 generic `round()` · 미실현 이익으로 R0_plan 증액 |
| 롤백 | 사이징·feasibility 반례 red → 그 모듈. 수량 반올림 방향 오류는 S1로 즉시 수정 |

### §1-7 70% — 관리 문법·회계·절제 arm
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 60% `완료` ∧ C30-10·11 green |
| 포함 ID · check | I30(C70-01~10) · 공통 C70-11. n = 11 |
| 수용 명령 → 기대 출력 | `cargo test -p crypto-campaign --test manage_grammar --test accounting_identity --test ablation_arms` → ✓ok · 절제 arm ①~⑱ 각 config 변형이 NUMERIC 경계를 통과하고 기본값과 다른 decision hash를 냄 |
| 반례 T | T07 T12 T13 T15 T17 T21c T24c T31 T32 T35 T36 T79~T81 T85~T87 T88c T89~T91 T99 T103 T106 T108 T133 |
| 대표님 확인 | 보고. 검수 = astra 필수(AGENTS §11 전략 구역) |
| 하지 않는 것 | 자동 반전·물타기 · R7(상위 TF 반대 구조)로 EXIT(D-38: THESIS_DEGRADE 강등만) · 절제 arm 코드 분기(config 변형만) · stop 후퇴 |
| 롤백 | 관리 반례·항등식 red → 그 모듈 |

### §1-8 80% — 섀도우·재생·공개 ingest 기록기
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 70% `완료`. I34-a는 20% 뒤 착수 가능(기동은 승인) |
| 포함 ID · check | I31(C80-01~04) · I32(C80-05~08·12) · I32-p(C80-09) · I34-a(C80-10·11) · 공통 C80-13. n = 13 |
| 수용 명령 → 기대 출력 | `cargo test -p crypto-shadow` · `cargo test -p crypto-runtime --test golden_decision_tape --test replay_determinism --test quarantine` → ✓ok, `--release`도 같은 DecisionHash · `pytest python/tests/test_crypto_py_smoke.py` → `passed` · 기록기 24h 리포트(bytes/day, census) · `crypto-runtime perf replay` 리포트 |
| 반례 T | T19 T20 T21 T24 T27 T38 T47 T82 T92 T93 T97 T101 T104 T116 T117 T118 T129c T130 |
| 대표님 확인(필수) | 기록기 기동(OWN-L) |
| 하지 않는 것 | 실제 주문 경로·private endpoint · L2 diff·bookTicker 원시 저장 · Kraken·Deribit 라이브 어댑터 · 기록기의 결정(capture-only) · 원장 update-in-place |
| 롤백 | T38 hash 불일치 → 원인 귀속 전 90% 착수 금지 · census 기대값 불일치 → I34-a 수정 |

### §1-9 90% — 전체 패키지 배선 + 24/7 shadow 코어
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 기존 80% primitive 완료 이력을 바탕으로 I39부터 확장 계약 검증. I34-b 구현은 I39·I42·I43·I44 뒤. 기동 전 해당 기술 측정·안전·복구·저장 검증과 기동 권한 필수. M1 선행 없음(D-40) |
| 포함 ID · check | I38-a(C90-14·15) · I38-b(C90-16·17) · I38-c(C90-18·19) · I38-f(C90-23) · I38-d(C90-20·21) · I38-e(C90-22) · I34-b(C90-09~12) · 공통 C90-13 · I39(C90-24·25) · I40(C90-26·27) · I41(C90-28·29) · I42(C90-30·31) · I43(C90-32·33) · I44(C90-34·35). n = 27 |
| 수용 명령 → 기대 출력 | 각 ID의 격리 fixture 계약 검증·현재 소스로 빌드한 대상 크레이트 검사 → hash/PIT/패키지 핀/조건/관리/revision/복구 일치. 운영 저장소 사용 0. recovery·supervisor·authority inbox·storage watermark 계약 검사. 실행한 명령·결과만 세션에 기록하며 과거 바이너리 통과로 새 배선을 완료 처리하지 않는다 |
| 반례 T | T26 T39 T43 T44 T88 T112 T113 T119 T120 T121 T125 T127 T128 T135 |
| 대표님 확인(필수) | 24/7 기동 권한·kill 입력 경로(AGENTS §1·§13). 이번 계획 작성은 기동 명령 실행이 아니다 |
| 하지 않는 것 | 미측정을 PASS로 표기 · 결과를 본 뒤 격자 변경 · historical FINAL 재개봉 · M1 INCONCLUSIVE·SAMPLE_INSUFFICIENT에서 튜닝 · full-tier 정책이 H1 mask의 M1 PASS를 승계 |
| 롤백 | §1-12 |

### §1-10 100% — 데스크·패키지 교체·soak·인수
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 90% `완료` |
| 포함 ID · check | I35(C100-01~03) · I37(C100-06~12) · I45(C100-13~15) · I46(C100-16~18). n = 16 |
| 수용 명령 → 기대 출력 | `cargo test --manifest-path rust/Cargo.toml --locked`(default-members) + `pytest python/tests` → 전부 green · `pnpm --dir ui/desk build` → exit 0 · failure matrix 26/26 · soak 5일 리포트 · 백업·복원 훈련 리포트 · `build_cryptoplan.py --check` → exit 0 |
| 반례 T | T19~T27 E2E · T25 · T110 · T122 |
| 대표님 확인(필수) | Node·pnpm 도구체인(OWN-F) · legacy 이동·레거시 처분 · 최종 OK |
| 하지 않는 것 | Python 화면 서버 · 화면에서 재계산 · Arm A 라이브 dual-run·Arm A forward 재생(D-36) · dual-run 결과로 우위/열위 판정 · 기준선 창 결과를 M1 증거로 사용(BURNED) |
| 롤백 | soak divergence → soak 5일만 다시(% 유지) · failure matrix red → 그 항목 소유 눈금 |

### §1-11 의존 그래프

**2026-10-01 현재 실행 순서(D-39·D-40)**. 아래 기존 그래프의 90% 연구→상주 선행은 이 그래프로 대체한다. 기존 20~80 작업·성과 이력은 유지한다.

```text
기존 domain/data/map/scenario/campaign/shadow/store/replay primitive
  → I39 식별·PIT·측정 → I40 전체 패키지 계약 → I41 registry·핀
  → I42 국면·시나리오·진입 → I43 관리·revision
  → I44 전체 상태 복구 → I34-b 상주 입력/커널/효과/저장
  → I35 surface·desk ＋ I45 참조 A/B 교체 인수
  → I46 오류·공유 자본·명령 인수 → I37 soak·복원·② 완료
  → R10 동일 커널 연구 환경 → R11 비용/통계/진단·① 완료
  → I33/R05/R07-a/I33-p 및 R12/R06/R07/R08/R09·여러 ③ 생성
```

I35의 readmodel·API 계약과 I45 fixture 설계는 I41부터 진행 가능하다. 최종 화면 연결은 실제 projection과 검증한다. I44 checkpoint 스키마 설계는 I41 뒤 가능하되 전체 상태 검증은 I43 뒤다. 태스크 독립성이 성립할 때만 병행하며 별도 상주 루프·빌드 사본을 늘리지 않는다. 달력 소요시간은 신규 IR·복구 구현량과 실제 처리율을 확인하기 전 미확정이다.

**아래 그래프/줄기 표는 v3.1 구현 이력 설명이며 현재 실행 우선순위가 아니다.**
```
[0 D08 커밋]──(열린 항목 D08-b: 10% 완료 전)
 ├─►[10 I20 봉인 · I20-b 계약 → I20-f 압축 보관 → I20-d 감축 · I20-c · I21-a]
 │        └─►[20 I21 H1 레이크 → I22 과거 로더 · I20-e Arm A 원장 COLD]
 │           [20 I22 domain·수치·시간 (0만 선행)]
 ├─►[30 I30-a 이관 동결 (0 ∧ I20-c)]────── golden 공급 ──────────┐
 │        [30 I23 지도 · I23-d 밀도] ◄── 20                        │
 │                 ▼                                               │
 │        [40 I24 LSM] + [40 I25 추세·rank]                        │
 │                 ▼                                               │
 │        [50 I26 카드북·C50-14] ─► [50 I27 트리거·레시피] ◄────────┤
 │             ├─►[60 I28 미세구조]                                 │
 │             └─►[60 I29 자본·리스크] ◄────────────────────────────┤
 │                 ▼                                               │
 │        [70 I30 관리·회계·절제 arm] ◄──────────────────────────────┘
 │                 ▼
 │        [80 I31 섀도우 → I32 재생 · I32-p]   [80 I34-a 기록기 (20 이후 착수)]
 │                 ▼
 │        [90 I33: ①② → ③ → R07-a·R05 → ④~⑦ → 동결 적격 → I33-p → ⑧ 판정 기록]
 │                 ▼  M0 PASS ∧ M1 ≠ FAIL (D-33)
 │        [90 I34-b 24/7 shadow · 복구 · inbox · 저장 정비(I20-f 트리거 이관)]
 │                 ▼
 │        [100 I35 · I36(비게이트) · I37]
 └─► 경제 배지: forward 창 [T_f, T_f+n*) 달력 진행 (막대 밖, §7)
     연구: R06·R08·R09 (I32 뒤 병렬) · R07 잔여(M1 뒤)
```

| 줄기 | 경로 | 비고 |
|---|---|---|
| A 커널 | 20 → 30 → … → 80 | 주 경로 |
| B 데이터·저장 | I20-b → I20-f → I20-d → I21 → I20-e → I34-a → I34-b 정비 → I37 plateau | 디스크 게이트에 묶임 |
| C 이관 감사 | I30-a(0 ∧ I20-c 뒤) → golden을 I27·I29·I30에 공급 | Python 읽기 전용 |
| D 오프라인 Python | I20-c → golden export → crypto_research(30 밀도, 50 조기 경제성, 90 사다리) | 레이크 쓰기 0 |
| E 연구 | R06·R08·R09(I32 뒤) | 막대 밖 |

### §1-12 되돌림 규칙
| 판정 | 귀속 축 | 되돌아가는 눈금 | holdout·forward | 코드·파라미터 |
|---|---|---|---|---|
| M0 FAIL | data/PIT | 20 | 미개봉 유지 | 결함 수정 허용 |
| M0 FAIL | 재생 결정론 | 80 | 미개봉 유지 | 허용 |
| M1 FAIL | data/PIT | 20 | historical FINAL 소모. 재시험은 새 동결 뒤 새 forward 창에서만 | 허용, fingerprint bump |
| M1 FAIL | map 생산자·뷰 | 30 | 〃 | 〃 |
| M1 FAIL | LSM·추세·rank | 40 | 〃 | 〃 |
| M1 FAIL | 카드·트리거·레시피 | 50 | 〃 | 〃 |
| M1 FAIL | 사이징·feasibility | 60 | 〃 | 〃 |
| M1 FAIL | 관리·회계 | 70 | 〃 | 〃 |
| M1 FAIL | execution/cost(체결 모형) | 80 | 〃 | 〃 |
| M1 FAIL | economic edge(결함 없음) | 플랫폼 완료율 되돌리지 않음·I34-b 구현 가능(D-40) | 경제 배지 FAIL, 해당 패키지 승격 불가. 새 정책 = 연구→새 동결→새 창 | 연구 트랙에서만 |
| M1 INCONCLUSIVE | 결함 없음 | 되돌리지 않음. I34-b 진행(D-33) | forward 연장 | **금지**(발화를 늘리는 문턱 완화 차단) |
| M1 SAMPLE_INSUFFICIENT | — | 되돌리지 않음 | PENDING_FORWARD, 연장 | 금지 |
| DATA_UNAVAILABLE | 자료 | 20(I21) | 동결 전이면 창 재선언 | 자료만 |

- 귀속은 divergence axis·퍼널·역사실 증거로 한다. 한 번에 소유 축 하나만 되돌린다.
- 되돌리면 그 눈금 check가 red가 되어 P가 자동으로 내려간다. 위 눈금 green은 `선행 green`으로 남기고, fingerprint가 바뀌므로 Golden Decision Tape는 C80-06을 다시 거친다.
- historical FINAL은 1회만 쓴다. 같은 창 재개봉 금지.
- 비경제 실패: 봉인 뒤 봇 재기동 → 경보만, C100-10 red · soak divergence → soak만 재시작 · failure matrix red → 그 항목 소유 눈금.

### §1-13 현재 위치 (2026-09-23 실측, lead 결정 시트 기준)
| 항목 | 상태 |
|---|---|
| 진행률 | 0% 시작점(이번 설계 동결 커밋). 설계 배지는 C00-09(D08-b)가 열린 항목 |
| 봇 | 2026-09-23 14:24:01 KST 정지(14:24~14:51 `./ctl bot status` 미가동, 자동매매 토글 OFF). kill 래치 ON(manual:telegram:/kill, epoch 103), 포지션 0 |
| 재기동 원인 | 07:49·13:15 재가동 = 데스크 자동기동 `_ensure_observe_mode_bot`이 kill 래치를 이유로 `ctl bot start`를 불러 토글을 ON으로 덮어쓴 결함 → 커밋 `b70d00fa`로 제거(자동기동은 토글 ON일 때 `ctl bot keepalive`만). 효과는 C10-03에서 24h start 마커 0으로 판정 |
| 디스크 | C: 2026-09-23 12:40 여유 160GB. 09:45에는 17GB였고 다른 세션의 C:/pt 정리로 회복(주체 미확인). 디스크 게이트는 불안정 판정으로 FAIL |
| 코드 | `rust/` workspace 골격(crate 10, 본문 70줄), 의존 등록만. `python/`·`ui/desk`·`strategies/` 없음 |
| 검수 | 7렌즈 finding 147건(accepted 146·disputed 1·rejected 0, S0 0·S1 34·S2 91·S3 22), 비평 gap 21 → 부록 S-01~S-19로 해소 |

### §1-14 세 영역의 실행 순서·완료 기준 (2026-10-01 현재 코드 재확인)

최우선은 **② 전체 패키지가 실제로 돌아가는 paper-shadow 실행 환경과 데스크**다. 이 환경을 검증할 참조 A/B는 먼저 사용하고, 다수 전략 탐색·튜닝·경제성 승격은 ① 연구 환경 인수 뒤에 진행한다. 아래는 기존 ID의 실행 순서이며 새 backlog나 별도 완료율을 만들지 않는다. 현재 사실은 코드 정적 확인과 기존 세션의 실행 증거를 구분한다.

| 순서·기존 ID | 현재 부족점 | 구현할 것 | 다음 묶음으로 넘길 증거 |
|---|---|---|---|
| 1 · I41 | full pin 전달·명시 후보 선택·교체 cancel handshake는 구현/격리 증거가 있음. 실제 복수 제안·체결 있는 교체·재기동 인수는 남음 | 기존 pin 경로를 재사용하고 복수 제안 중재·비활성화 시 대기 증가 주문/예약 정합을 실제 진입부터 검증 | 활성 집합이 비면 신규 위험 증가 0. A→B 뒤 신규 판단은 B, 기존 A 본문/관리 핀 유지. 중복 명령·우선순위·kill·부분체결 기대 결과 일치(C90-28·29) |
| 2 · I42 | 국면/create·수명/재가격·recipe 셋업/조건/단계 부분 소비와 단계 생략/build zone의 card/qualification/intent/budget 연결 격리 검증. 지원 근거/복수 실제 후보·정상 생산자→전체 Tape 인수 남음 | 공통 지도/사건 사실에 패키지 조건 프로그램 적용. 남은 근거와 후보 중재를 실제 신규 진입/관리 인수로 연결 | 같은 Tape에서 A/B 선언 차이가 예상한 카드/진입 차이를 만들고 조건·입력·package hash로 설명됨. PIT/중복/심볼/kill 계약 유지(C90-30·31) |
| 3 · I43 | 공통 관리 primitive·원래 owner의 when/axes·STF 확인/수명·PYRAMID 제한·actual RETEST·first-fill TOUCH/CLOSE_BREAK/L14는 부분 연결/격리 증거가 있음. HELD/보존 결손·필수 선언 지원 범위·TP/runner 및 request→revision/late fill·정상 신규 거래 인수 남음 | 기존 핀의 선언 소비를 실제 수량/effect까지 연결하고 revision writer·취소 중 체결/잔량/예약/보호 정합을 닫음 | 실제 관리 차이와 revision 원인 전량 추적. SL no-retreat·reduce-only·R0/회계·kill 뒤 감축/보호 유지(C90-32·33), 전체 readiness는 정상 신규 거래/교체 인수 뒤 |
| 4 · I44 | 현재 checkpoint는 summary+confirmed ledger owner 검증과 genesis Tape 재실행. 회계/예약/재고·멱등/debt·보호/선/hysteresis·retained BarAggregator의 checked owner snapshot과 실제 Kernel owner roundtrip을 확인(2026-10-05 `session_20261005_checkpoint_owners.md`); 전체 복구 인수 아님 | registry/핀·지도/카드/revision·포지션/layer·주문/예약·보호·authority·멱등/정산 cursor를 일관된 full-state checkpoint로 봉인하고 suffix 복구 | 전체 재생과 checkpoint+suffix의 hash/상태/회계/보호 일치. 손상·비호환·효과 전후 중단에도 중복 효과 0, 정합 전 신규 0(C90-34·35) |
| 5 · I34-b | 공개 ingest/커널 부품과 상주 실행 통합 사이 연결·실측이 남음 | 입력→동일 커널→shadow→durable ledger→projection 상주 연결. supervisor/inbox·실제 capability 열화·저장/정비·bounded command index 연결 | 운영 권한을 받은 뒤 기존 지연/메모리/저장 예산 실측. 끊김·지연·디스크 부족에서 증가 차단과 보호 지속. replay와 동일 입력/명령 결과 일치(C90-09~12) |
| 6 · I35/I45/I46/I37 | surface는 skeleton, desk는 mockup/preview. 체결 있는 교체·장애·최종 인수 미완 | 실제 read-model snapshot/WS delta·재연결·거부 사유·패키지/핀/authority 표시 및 감사되는 명령 ingress. A/B 교체 E2E, 5심볼 공유 자본, 정산/mark/gap 계약, failure matrix·복원·정본 5일 soak | package→entry→fill→manage→exit/회계→desk 전량 연결. 부분체결 교체/롤백·재부팅·공유 자본·장애 기대 결과, 저장 plateau/복원/legacy authority zero. 이때만 ② 완료 |
| 7 · R10/R11/I33/R05/R07-a/I33-p/R12 | 연구 부품/옛 결과는 있지만 전체 패키지 연구·정합/통계·승격 워크플로 미완 | 같은 커널의 manifest/재개·사유 진단·사건/revision/pin join·공유 계좌/비용/통계·holdout 사다리 연결. 템플릿→선언→컴파일→비교→검증→승격→registry 연결 | ① 재현/분석 환경 인수와 패키지별 경제성 판정 분리. 이후 여러 ③ 패키지를 kernel/desk 수정 없이 생성·등록·비교할 수 있음 |

**현재 실행 단위(2026-10-02).** 최신 구현/증거와 다음 계획은 §1-14-7의 최신 커서를 따른다. 04:47 v32/참조 A·B0.24.0은 당시 revision 인수 이력이다. 다음 v30 설명은 직전 통과한 계약의 이력이다. first-fill·actual RETEST·STF 확인/수명·owner PYRAMID 제한과 native6일 경계에 이어 TP 선언의 공통 계약 소비·실제 TACTICAL/runner 보호를 격리 인수했다. A/B26조건의 정적 경로와 필수 선언 전체 지원/입력 적격은 구분한다. 다음은 필수 선언 적격·durable revision/late fill→정상 생산자/복수 package 중재·명시 readiness/첫 신규 거래다. 기존 핀·공통 승인/shadow 효과 경로를 재사용하며 전체 교체/복구·상주/desk 인수는 뒤 큐다. operating lake golden 재동결은 미실행이다. 근거=`pipeline/results/session_20261002_i43_take_profit_contract.md`.

**병행 및 제외:** I39의 golden/debug-release 결정론은 관련 판단 변경에 맞춰 검증하고 상주 자원 실측은 I34-b에서 한다. Desk 계약·표시 설계는 앞서 진행할 수 있으나 실제 통합 인수는 상주 경로 뒤다. 확인된 분류 CLI 배열/동시 멱등·kernel-stage 출력 계약 결함은 해당 소비자 연결 전에 수정·검증한다. 과거 격자 재실행·무차별 튜닝·경제성 입증을 ② 완성의 선행으로 두지 않는다. 운영 기동/정지·의존 변경·운영 데이터 삭제·FINAL 개봉 권한은 계획 승인과 구분한다.

**현재 측정 한계:** startup의 Ohlcv1m READY는 replay의 선언된 tier이지 실제 모든 분의 coverage 증명이 아니다. 실제 입력 적격/열화 연결은 I42/I34-b에서 확인한다. registry 초기 활성 집합은 비어 있으며 신규 카드는 명시 selector만 소비한다. 기술 활성 패키지라도 조건/관리 프로그램 미연결은 PACKAGE_PROGRAMS_UNBOUND로 신규 증가를 거부한다. 이 차단을 패키지 실행 완료로 읽지 않는다. 70%는 기존 체크포인트 기록이며 전체 패키지 환경 완료율이 아니다. 고정 종료일·개선 성능 수치는 실측 전 제시하지 않는다.

#### §1-14-1 현재 부족점의 근거와 착수 경계

2026-10-01 08:20:33 KST 계획 검수는 정적 확인이었다. 아래는 후속 I42 구현·격리 시험 결과를 반영하며 당시 계획 작업과 실행 증거를 구분한다. 운영 상태 조회·운영 시장 데이터 재생 없음. 후속 증거 = `pipeline/results/session_20261001_i42_card_programs.md`, `pipeline/results/session_20261001_i42_card_lifecycle.md`.

| 구분 | 현재 근거 | 착수할 때 해결할 것 |
|---|---|---|
| 조건 평가기 | 초안 index 결함 수정. registry→book 국면/create 및 수명 소비에 이어 `entry/package.rs`가 common hit의 setup/조건/stage 평가와 P2 receipt를 호출함. `conditions.rs`는 current hit의 WithCard/BAR와 일부 LevelEvent를 지원하고 다른 근거는 Unsupported/Unknown | schema/IR가 허용한 조건의 생산자·시각·앵커·방향·가격 기준별 지원표를 확정하고 부족한 소비 연결을 완료. 단계 생략/예산·더 좁은 build zone·복수 후보·실제 전체 진입은 별도 인수 |
| 패키지 선택 | actual regime/create·pinned invalidate·생성/재가격 room·TTL 적용과 평가 trace 전달 검증. `require_entry_programs`는 명시 거부 유지 | recipe/entry/manage와 복수 제안 중재·전체 kernel→store 증거. 통합 전 증가 차단 유지 |
| 상위 시간봉 사실 | lane별 확정 trend cache/next-close expiry 연결. 실제 빈/gapped driver의 H4 유지/교체 시험 통과 | 정상 history 생산자→H1/H4→전체 Tape 인수와 실제 capability coverage. 없는 lane의 관측을 만들어내지 않음 |
| 관리 revision | `kernel/campaign/manage/mod.rs`는 ScenarioChangeRequest→ScenarioRevision 다리를 남은 작업으로 명시 | request 검증→북 revision→campaign 현재 revision→원장→projection 연결 |
| 복구 | `recovery.rs`의 CheckpointBody는 DecisionSummary. recover_kernel은 genesis부터 Tape 재실행 | full-state 봉인·복원·suffix replay·효과/보호 정합 |
| 실제 desk | `crypto-surface/src/lib.rs`는 intentionally empty skeleton. `ui/desk/package.json`은 Vite mockup/preview 스크립트 | Rust projection→snapshot/delta API→Svelte 실제 화면. 기존 Python 데스크와 구분 |
| 정산·TEXT 잔여 | `kernel/funding.rs`는 정산행 admission 때 inventory 사용을 명시. TEXT CLI는 배열 분기 전 `.get`, outbox 중복 판정은 append 밖 | 정산 시각 inventory 계약은 I46 인수 전 해결. TEXT 배열/원자적 멱등은 I34-b 입력 연결 전에 보완 |

#### §1-14-2 바로 진행할 I42/I43 작업 단위

아래는 기존 ID의 하위 실행 묶음이다. 새 check/합격선을 추가하지 않으며 각 산출은 §2 C90-30~33에 귀속한다.

| 순서 | 수정·연결 범위 | 구체 입력과 기대 결과 | 넘길 산출 |
|---|---|---|---|
| 1. 평가기·사실 공급 | scenario `bundle/{program,facts}` · map 생산자 · runtime `replay/driver`/book input | 알려진 true/false와 unknown을 구분. NOT unknown=unknown. future·expiry·중복 TF·GAP·잘못된 condition owner/index·stack를 거부. H4 close 이전 H1 판단에는 그 이전 확정 H4만 사용 | 컴파일 가능한 순수 평가기, 실제 생산자 사실 frame, 근거 ref/시각이 있는 평가 trace. 이름만 맞는 condition 통과 금지 |
| 2. 카드 생성·수명 | registry selector · scenario `book/{create,revise,lifecycle}` · `cards` | 같은 Tape/같은 범위에서 국면/create가 다른 A/B는 정해 둔 카드 차이. 생성 뒤 invalidate/TTL이 달라지면 정확한 revision/만료 차이. package room/TTL 제한은 공통 안전선을 완화하지 않음 | 허용과 거부 모두 package hash·program·입력 ref·사유가 추적되는 카드/revision 증거 |
| 3. 단계 진입 | scenario recipe condition/trigger/intent · runtime `kernel/campaign/entry` | 사건 종류뿐 아니라 TF·anchor·direction·price basis·confirmation·available_at·선행 사건·reset/consume 계약 확인. 공통 문법 qualification과 package stage program을 함께 충족해야 intent 생성 | package pin을 유지하는 단계별 진입/why-not. kill·중복·심볼/비용/여지/공유 자본 거부 반례 |
| 4. 진입 후 관리 | pinned bundle management · campaign 관리/승격/ratchet · runtime manage/effects | 동일 체결 prefix에서 A/B의 선언한 관리 차이. 익절/러너/보호/종료는 기존 action과 clamp 안에서 평가. PROMOTE/REPLAN은 실제 scenario revision으로 연결 | 원래 pin과 entry 기하/E/R0 보존, request→revision→campaign→ledger 전량 추적 |
| 5. 체결·교체 통합 | registry 명령 · entry/manage · shadow 예약/체결/보호 · kernel event | 실제 신규 entry→부분체결→A 비활성/B 활성→대기 증가 취소→잔량/예약 정합→A 감축/보호 지속→새 B entry. 취소 요청과 terminal 확인 사이 예약 유지; late fill 회계 누락/중복 0 | 진입/관리 소비 구현→명시 readiness 검증→격리 신규 거래 시험→인수 순서. 복원 prefix만 사용하는 pin 시험을 넘어 실제 entry부터 시작한 참조 A/B 통합 증거. 시험용 bypass나 무조건 허용으로 guard를 대체하지 않음 |

판단 의미가 바뀌는 작업은 engine/primitive·package immutable version·manifest·golden을 함께 정합시킨다. 기존 v9/0.1.0과 v10/0.2.0 자산을 덮어쓰지 않는다. shared `rust/target` 하나와 기존 dependency를 사용하고, 운영 lake 전체 복사나 새 executor를 만들지 않는다.

#### §1-14-3 실행 환경 후반 작업과 인수 순서

| 묶음 | 선행·소유 | 실행할 작업 | 완료 판정 |
|---|---|---|---|
| 전체 상태 복구 | I44 · I43의 실제 상태/효과 계약 뒤 | checkpoint에 registry/artifact refs·지도/LSM·북/revision·campaign/layers·working orders/예약·protection·authority·consume/정산 cursor 저장. 일관된 seq 봉인 후 suffix 적용 | 무중단 전체 replay와 복원+suffix의 상태/hash/회계/보호 동일. 효과 전후 중단·손상·비호환 반례에서 정합 전 신규 0/중복 효과 0 |
| 상주 실행 조립 | I34-b · I39/I42/I43/I44 뒤 | 기존 공개 ingest→barrier/capability→동일 Kernel→shadow ledger→projection. boot reconciliation·supervisor·inbox/kill 단일화·TEXT 선행 결함 보완 | 입력 지연/끊김·mark 결손·inbox 불가·writer 실패에서 정의된 보호전용/재연결. replay와 같은 입력/명령의 결과 일치. 실제 기동은 유효한 기동 권한 확인 뒤 |
| 저장·성능 | I34-b · ARCH §3/§6 예산 | writer/활성 기간/GB 상한/워터마크를 실제 consumer와 연결. 자동 봉인·압축 보관·WAL/정비·bounded command index. ingest/step/commit/복구/RSS/bytes-day 측정 | 기존 상한·잠금 예산을 충족. 거래 증거 삭제 0. 저장 누적과 retention debt 설명 가능. 정해지지 않은 성능 값은 측정 뒤 잠금 |
| 데스크 데이터 연결 | I35 · 계약 작업은 I41 뒤, 최종 연결은 I34-b 뒤 | 12축 readmodel과 pin/세대/authority/capability/사유/ledger ref → projection writer → Axum snapshot/WS delta → Svelte 화면. why-not와 관리 이력·데이터 신선도 표시 | 화면 재계산 0. snapshot/delta 세대 정합·out-of-order 거부·연결 복구 후 실제 커널 상태 일치. 브라우저 검수/빌드·기존 응답 예산 확인 |
| 명령·회계·전체 교체 | I45/I46 · 실제 package/desk 연결 뒤 | 감사되는 명령 ingress(직접 executor 호출 없음)·중복/거부/stale 세대·부분체결 있는 A↔B 교체/롤백·5심볼 공유 자본. 펀딩 정산 시각 재고/mark/gap/terminal 및 비용 항등식 | 실제 package→국면→카드→entry→fill→manage→exit/회계→desk E2E. 신규 B와 기존 A 관리 공존, 중복 효과 0, 청산/gap 등 미정의 거래 상태 미해결 0 |
| 최종 환경 인수 | I37 · I35/I45/I46 뒤 | 기존 failure matrix 26항목+패키지 반례 · 통합 회귀 · 백업/복원 · 정본 5일 soak · legacy authority zero 및 승인된 처분 | 미해결 divergence 0·protection debt/저장 plateau/retention debt/성능 예산 충족. 결과 문서로 ② 인수. 기동/정지·데이터 처분은 해당 권한과 별도 실행 경계 유지 |

Desk 계약/fixture 설계와 복구 스키마는 앞서 작업 가능하다. 전체 관리 상태가 정해지기 전에 checkpoint 인수를 끝내거나 실제 readmodel 없이 화면 연결 완료로 처리하지 않는다. 분류 정확도 향상·새 데이터 확대·무차별 튜닝은 이 critical path를 대체하지 않는다.

#### §1-14-4 ① 연구 환경과 ③ 패키지 생산의 인계

② 인수 산출은 kernel/primitive/schema 버전·A/B 전체 pin/artifacts·실행/복구/원장/명령/desk 계약·정확한 capability 범위·실행 증거다. R10은 이 계약과 같은 커널을 사용한다.

1. **R10 실행·재개·원인 진단:** manifest에 engine/코드/package/정책/데이터 revision/capability/비용/계좌/기간/실험 ID를 고정한다. 동일 신원만 resume하고 변경 결과 재사용을 거부한다. card 생성·trigger·revision·campaign·exit 관측 창과 사건/pin join을 정합시켜 왜 진입/거절/관리했는지 재현한다. I39의 기존 봉인/실패 전파를 재사용한다.
2. **R11 분석·비교:** 5심볼 공유 계좌·체결/수수료/펀딩 스트레스·국면/시나리오/진입/관리 cohort·절제·보정 provenance·표본 부족을 동일 manifest에 연결한다. Parquet/열 계산·일괄 처리로 수행한다. 실행 실패, 데이터 미지원, 표본 부족, 경제성 미달을 각각 보고한다.
3. **① 완료:** 동일 입력/핀/계좌의 결과 재현, 재개/실패 상태 분리, 사건/판본 조인과 비용/회계/분석 보고서의 정합을 인수한다. 특정 패키지 수익성이 양수인지는 별도 연구 판정이다.
4. **R12 및 기존 I33/R05~R09/I33-p:** 템플릿→전체 선언→compile→기술 호환→RESEARCH→VALIDATION→동결/holdout 또는 forward→승격 상태→활성 명령을 연결한다. 여러 패키지는 동일 비교 기준·불변 버전·탐색 계보를 유지하며 생성한다. FINAL/holdout 잠금과 기존 경제성 기준은 그대로다.
5. **③ 반복 생성의 완료 기준:** 지원 primitive로 새로운 국면/시나리오/진입/관리 조합을 선언하면 kernel/runtime/desk 수정 없이 compile·등록·비교·선택이 가능하다. 새로운 primitive가 필요할 때만 명시 호환 확장·회귀를 수행한다.

매 작업 보고는 기존 ID·반영 파일·동작/거부 계약·실행한 검증·미해결/미실행·다음 인계로 남긴다. 고정 종료일은 구현량/처리율 측정 전 미확정이며, 정본 5일 soak 기간과 구현 소요를 구분한다. 이번 상세화는 인수 green이나 경제성 승격이 아니다.

#### §1-14-5 현재 커서에서의 실행 작업과 마감 조건

2026-10-01 10:44:49 KST 소스 재확인 기준이다. 이번 계획 갱신은 코드 정적 대조이며 새 Rust 회귀·운영 상태·경제성 측정을 실행한 결과가 아니다. 앞의 부분 구현 증거를 재사용하되 아직 남은 소비 경로와 인수를 아래 순서로 닫는다. 지원 범위는 승인된 schema/IR와 공통 primitive 계약으로 정한다. 패키지 작성 때마다 runtime에 전략별 분기를 추가하는 방식으로 완료하지 않는다.

| 순서·귀속 | 실제 작업과 범위 | 입력 사례·기대 동작 | 이 작업의 마감 조건 |
|---|---|---|---|
| 1 · I42 단계 선택·구역 | `entry/trigger.rs`의 `find_next_stage`와 intent 가격 산출에 pinned recipe의 skipped 단계·단계 예산·build_zones 제한 연결. card/recipe/package 중 서로 다른 단계를 읽는 경로 정합 | SCOUT 생략 패키지는 정의된 다음 단계로 진행. 더 좁은 CONVICTION 구역 밖 가격은 거부. 공통 비용/여지/리스크 조건은 함께 유지 | 조건을 계산한 것뿐 아니라 실제 선택 단계·intent 가격/수량·예약이 선언과 일치. 생략 단계 대기 때문에 영구 정체하거나 다른 레시피로 대체되는 경우 0 |
| 2 · I42 조건 근거 완성 | `bundle/conditions.rs`·recipe IR를 기준으로 조건별 생산자→저장/retained history→소비자 표를 기존 ID 증거에 기록. TF·앵커·방향·BAR/mark 등 가격 기준·확정·phase/보호/검증된 관리 근거를 허용 명세 범위에서 연결 | 현재 hit 외의 선행 근거·다른 anchor/방향도 실제 참조를 읽음. 미래/만료/누락/중복 충돌은 알려진 참으로 만들지 않음. raw evidence의 기록 전용 금지는 유지 | 허용된 각 조건에 실제 입력 ref/시각과 기대 결과가 있음. 미지원 항목은 구체 사유로 거부하며 전체 지원 완료와 구분. reset마다 의도한 재평가, 동일 사건 소비/중복 효과 방지 |
| 3 · I41/I42 복수 후보·정상 입력 | `strategy_registry/selection`→book→entry의 후보 전체 중재 연결. 충분한 정상 history를 갖춘 격리 공개 형식 Tape에서 지도→추세/LSM→카드→trigger를 공급 | 선언 우선순위가 다른 두 패키지/복수 recipe가 같은 사건에 경합해도 결정론 유지. H4 미확정·coverage GAP·필수 capability 열화는 올바른 보류/거부 | 디렉터리 순서와 무관한 선택·PIT·왜 탈락했는지 전량 추적. D1 365봉 등 정상 warm-up 기준을 낮추지 않음. 주입 카드/복원된 포지션만으로 정상 신규 진입 인수를 대체하지 않음 |
| 4 · I43 핀 관리 프로그램 | pinned `BundleIr.management`→공통 ManageInput/결정 목록→deterministic clamp→기존 effects 연결. BUILD/ADD·PYRAMID·익절·러너·SL·종료의 선언을 실제 소비 | 같은 체결 prefix에서 A/B의 관리 선언 차이가 기대 action/보호/수량 차이를 만듦. kill은 증가 차단, 감축/SL tightening은 유지 | 관리 사유·조건·pin·입력 ref 기록. SL no-retreat·reduce-only·부분체결·비용/자본 승인 유지. 관리 조건 Unknown/LLM 오류에서도 공통 안전 관리 유지 |
| 5 · I43 revision·주문 정합 | PROMOTE/REPLAN request→scenario reducer→durable revision→campaign 현재 관리 revision→projection 연결. entry pin/E/R0는 보존 | target/revision 변경 중 부분체결·취소 요청 뒤 late fill·대기 증가 주문·예약이 함께 존재 | 실제 revision 변경을 원장에서 추적. 취소 terminal 전 예약 해제/late fill 누락/보호 수량 불일치/새 정책의 몰래 적용 0 |
| 6 · I42/I43/I45 첫 전체 거래 인수 | 실제 pinned A/B로 국면→카드→진입→부분/완전 체결→관리→종료의 격리 커널 경로 완성. 소비 구현 후 `PACKAGE_PROGRAMS_UNBOUND`를 본문/호환/지원 조건/관리 배선의 명시 readiness 검증으로 대체. P2 작은 기록과 16KiB 초과 CAS 기록도 기존 writer/read 계약으로 검증 | A 기존 캠페인을 가진 상태에서 B 활성, A 비활성·대기 증가 취소, 새 B 진입. A는 원래 관리 pin 사용. 소비 미완/비호환 패키지는 readiness 거부 | 실제 신규 진입부터의 전량 증거와 회계/핀/보호 정합. readiness 구현→격리 E2E 실행→인수 순서이며 코드 존재만으로 인수하지 않음. 시험용 bypass·단순 guard 제거 금지 |
| 7 · I44 전체 복구 | map/LSM·book/revision·registry/artifact·campaign/layer·order/예약·protection·authority·조건 소비·정산 cursor를 일관된 checkpoint로 봉인, suffix replay 연결 | 승인 전후/체결 전후/보호 재무장 중 강제 중단, artifact 누락·schema 비호환·snapshot 손상 | 전체 replay와 복원+suffix의 DecisionHash/계좌/상태/보호 일치. 이미 확정된 effect 재실행 0, 정합 전 신규 위험 0. 복구 시간/RSS/WAL을 기존 예산으로 확인 |
| 8 · I34-b 상주·저장 | 기존 public recorder/barrier→Tape WAL→같은 Kernel→shadow/ledger→projection/checkpoint 조립. inbox/authority·supervisor·TEXT 입력 결함·실제 capability/freshness·W1~W5 정비 연결 | 연결 단절·입력 지연/중복·inbox 판독 불가·writer 실패·디스크 고갈과 복구 | 동일 입력의 replay/상주 결과 일치. 중복 기동 방지·보호전용 전환·정합 뒤 복귀. 경로마다 writer/보존 기간/GB 상한/워터마크, 거래 증거 삭제 0. 실제 기동은 해당 권한 범위 확인 후 |
| 9 · I35 실제 데스크 | projection의 12축 schema/TS→crypto-surface snapshot/WS delta→Svelte 화면. pin/세대·국면/시나리오·진입 why-not·관리·포지션·회계·authority/capability·저장/건강 표시와 감사 명령 ingress | 화면 연결 끊김·역순 delta·누락 seq→snapshot resync. 활성 명령 성공/거부/중복과 runtime receipt 일치 | mockup이 아닌 실제 원장/projection과 화면 상태 일치. 화면 매매 재계산/직접 executor 호출 0. 핵심 거래·패키지·시스템 화면 인수 후 나머지 승인 화면/텔레그램까지 완료 |
| 10 · I46 공유 계좌·실패 | 5 CORE_SYMBOLS/복수 패키지의 단일 계좌 예약/한도/보호 검증. 펀딩의 정산 시각 재고, mark 적격, gap/청산 terminal 계약 보완. 기존 26항목+패키지 실패 matrix | 5심볼 동시 진입·자본 소진·동일 intent·정산 직전/직후 fill·late funding·mark 결손·교체/복구/명령 실패 | wallet/수수료/펀딩/손익 항등식·한도·중복/보호 정합. 독립 계좌 합산을 공유 자본 검증으로 대체하지 않음. 미정의 거래 상태/미해결 실패 공개 |
| 11 · I37 ② 최종 인수 | 운영 권한 경계 안에서 백업/복원·정본 5일 soak·지연/RSS/저장 plateau/retention debt·failure matrix·legacy authority zero 확인 | 거래/교체/입력 단절/복구를 포함한 승인된 인수 창 | C100 인수 증거와 남은 실패를 대조. 미해결 divergence 0 및 기존 안전·복구·저장/성능 기준 충족 때만 PLATFORM_SHADOW_COMPLETE. 기술 인수와 경제성 판정 별도 |
| 12 · R10/R11→R12 ①·③ | 같은 커널 연구 manifest/실행·재개·사건/revision/pin join→비용/통계/cohort/공유 계좌→패키지 템플릿·비교·검증/승격·라이브러리 | 같은 manifest 재현, 변경 manifest 재사용 거부, 새 패키지 후보를 동일 데이터/비용/계좌로 비교 | ① 실행/원인 분석의 재현 인수 뒤 ③ 반복 제작. 불변 버전·탐색 이력·holdout/FINAL 잠금·경제성 기준 유지. 지원 primitive 조합의 새 패키지는 kernel/runtime/desk 변경 없이 등록/평가/교체 가능 |

**작업 착수와 순서 조정.** 단계 1과 단계 3의 pinned recipe 후보 부분 검증을 재사용한다. 바로 다음은 단계 2의 조건 근거 → 단계 3의 정상 history/여러 패키지 중재 통합 → 4→5→6이다. 앞 recipe의 trigger/조건 탈락 뒤 다음 후보를 평가하는 경로는 v15 후속에서 연결했다. 복구 schema와 desk readmodel 설계는 상태 계약을 보며 앞서 진행할 수 있고, 펀딩 시각 결함은 해당 상태/정산 경로를 만질 때 먼저 보완한다. 최종 복구 인수는 관리/revision 상태가 정해진 뒤, 실제 화면 인수는 projection이 연결된 뒤 수행한다. 관련 계약이 먼저 확보되면 서로 독립인 작업 순서는 조정 가능하며 불필요하게 모든 작업을 직렬화하지 않는다.

**보고할 완료 경계.** 단계 6 = 패키지의 한 거래 수명 전체가 격리 커널에서 작동, 단계 11 = 데스크를 포함한 ② 상주 실행 환경 인수, 단계 12 전반 = ① 연구 환경 인수, 이후 = ③ 여러 패키지 생산/검증. 앞 경계의 통과를 뒤 경계 완료나 수익성으로 표시하지 않는다. 기간 추정은 실제 구현 처리율과 빌드/입력량 측정 뒤 갱신하며, 정본 5일 soak는 별도 필수 인수 기간이다.

**11:24:30 후속 커서.** 단계 1의 pinned 단계/구역을 실제 카드 생성·TOUCH 재가격·qualification/intent cap·production BUILD 예산에 연결하고 새 순수 5건·registry→book/budget 1건·선택 14 target 및 private capability 7건·clippy·12 bundle compile/verify를 통과했다. 첫 batch의 미참조 condition fixture 거부는 조건 참조를 정합시킨 유효 입력으로 수정했으며 compiler 계약은 유지했다. 이 시험은 실제 커널 신규 주문→체결/관리 전체 인수가 아니다. 다음은 단계 2/3의 지원 근거와 복수 실제 후보, 단계 4/5의 핀 관리/revision이다. 전체 I42/C90-30·31 완료나 눈금/경제성 인수로 올리지 않는다. 증거 = `pipeline/results/session_20261001_i42_stage_plan.md`.

#### §1-14-6 패키지 교체 틀의 경계와 현재 우선 작업

**12:13:29 후속 커서.** I42 pinned recipe의 실제 선언 순서 후보 평가를 연결했다. False/Unknown·좁은 구역 미발화 뒤 다음 후보, 첫 적격에서 정지, 잘못된 버전/future feed 거부, 기존 recipe-independent consume key에 의한 Post/Skipped 중복 방지의 새 4건 및 qualified/미발화 P2 원장 roundtrip·선택 17 target·clippy·14 bundle compile/verify가 통과했다. engine v15/참조 A·B 0.7.0, 과거 12버전 36파일 byte/hash 변경 0. 초기 시험의 recipe별 키 가정은 실제 공통 키에 반해 실패했고 생산 키를 확인해 신규 중복 ledger 구현을 제거했다. 다음은 남은 조건 근거·정상 history/여러 패키지 중재와 I43 핀 관리/revision이다. 아래 우선 표는 계획 당시 순서이며 첫 행의 전체 거래 인수는 아직 남는다. C90-30·31/전체 환경/경제성 인수로 올리지 않는다. 증거 = `pipeline/results/session_20261001_i42_candidates.md`.

2026-10-01 11:34:15 KST 읽기 전용 소스 대조 기준. `selection.rs`→`entry/trigger.rs`→`entry/package.rs`, `bundle/conditions.rs`, runtime manage/recovery/funding, surface 및 desk package manifest를 확인했다. 기존 시험 결과는 각 세션 기록의 증거이며 이번 계획 작업에서 새 Rust 시험을 실행한 결과가 아니다.

**패키지와 환경의 책임.** 패키지는 적용 국면·시나리오 생성/무효화·recipe/단계 진입·진입 후 관리/종료를 하나의 불변 버전으로 선언한다. 환경은 공통 사실 공급·평가·후보 중재·안전/자본 승인·shadow 체결·회계·복구·원장·데스크를 소유한다. 지원 primitive의 새 조합은 패키지 선언/산출물/활성 설정만 바꾼다. 새 사건이나 관리 primitive가 필요하면 schema/engine 호환 확장으로 별도 검증한다.

**교체의 의미.** 등록은 실행과 다르며 활성 명령은 신규 판단의 대상 집합을 바꾼다. 비활성화는 새 위험 증가를 막고 대기 증가 주문을 취소/정합시킨다. 이미 체결된 캠페인은 원래 package pin으로 관리·보호·감축한다. 해당 불변 본문은 참조 중 보존한다. rollback도 이전 버전의 명시 활성 명령이며 과거 본문/원장을 덮어쓰지 않는다. 기존 포지션 정책 migration은 자동 교체 범위 밖이다.

| 우선순위·기존 ID | 바로 할 작업 | 완료를 판별할 입력/결과 |
|---|---|---|
| 부분 검증 재사용 · I42 후보 평가 | v15의 `bundle/candidates`→`entry/package.rs`가 pinned recipe의 선언 순서 qualification/program을 평가한다. 이미 통과한 부분은 보존하고 실제 전체 커널 인수에 사용 | False/Unknown·미발화 뒤 다음 후보, 첫 적격에서 정지, 기존 recipe-independent consume key를 재사용한 중복 방지는 격리 증거가 있다. event window/kill/공유 예산 및 전체 신규 거래 인수는 함께 확인 |
| 최우선 · I42 사실·정상 입력 | 조건을 진입용과 관리용으로 분류하고 아래 생산자/시각 표에 따라 실제 소비를 연결. 충분한 warm-up의 격리 Tape와 복수 패키지 제안 중재를 카드 생성부터 검증 | 미래·만료·누락·충돌은 Unknown/거부. 실제 map/LSM→card→trigger→package 평가가 연결되고 후보별 입력 ref로 이유를 재현. 관리 전용 조건을 진입 feed에 억지로 추가하지 않음 |
| 다음 · I43 관리·revision | v17의 실제 entry_recipe owner와 네 management when/declared PYRAMID 소비를 재사용. 남은 5개 관리 근거 축·구역/익절/러너를 common action/clamp/effects에 연결하고 북 revision을 durable 전이로 연결 | 동일 체결에서 A/B 관리 차이, 원래 pin/E/R0 보존. 선택 관리 행동의 발생 경로를 전수 대조(R11 포함). package Unknown이 공통 보호/감축을 차단하지 않음. revision·late fill·취소/예약·보호 수량 정합 |
| 첫 통합 이정표 · I42/I43/I45 | 정상 신규 진입→체결→관리→종료 및 부분체결 상태의 A→B 교체를 실제 kernel/writer에서 인수 | 새 B 판단과 기존 A 관리 공존. readiness는 전체 소비/안전 증거로 판정. `PACKAGE_PROGRAMS_UNBOUND` 삭제만으로 통과하지 않음 |
| ② 인수 · I44/I34-b/I35/I46/I37 | full-state/suffix 복구→상주/저장→실제 desk→공유 계좌/장애→복원·5일 soak | 원장/projection/화면 일치, 명령 receipt·거부 사유 추적, 기존 성능/저장/복구 계약 충족. 정산 시각 재고·mark/gap 제한 해결 |
| ① 이후 ③ · R10/R11/R12 | 같은 kernel 연구 실행·재개·원인/비용/통계 보고→템플릿/패키지 비교/승격 | 같은 manifest 재현 및 비용/회계 정합. 지원 primitive 조합의 새 패키지가 runtime/desk 수정 없이 등록·평가·교체됨. 패키지 경제성은 별도 판정 |

**현재 완료와 남은 인수.** v14/참조 A·B 0.6.0의 단계 생략·구역과 v15/0.7.0의 recipe 후보 부분 검증을 다시 미구현으로 계획하지 않는다. 신규 증가 readiness는 현재 명시 거부다. recovery는 summary 대조와 genesis 재생이며 full-state/suffix는 남는다. 확인한 `crypto-surface`는 빈 skeleton, desk manifest는 mockup/preview다. 펀딩은 행 admission 때 재고를 사용하는 제한이 있다. 이 소스 범위의 사실을 저장소 전체 부재·운영 상태·경제성으로 확대하지 않는다.

**2026-10-01 12:22:46 KST 계획 재대조 — 조건 소비의 책임 분류.** 이번 확인은 `recipe/validate/{mod,management}.rs`→`bundle/{recipe_ir,conditions}.rs`→runtime entry/manage의 정적 추적이다. 새 테스트 결과가 아니며 아래는 기존 I42/I43의 구현 순서와 인수 사례를 구체화한 것이다.

| 근거·귀속 | 생산자에서 소비자까지 연결할 것 | 구체 인수 사례 |
|---|---|---|
| 진입 feed·I42 | common trigger/LSM 사건→카드의 exact recipe/단계→EntryConditionFrame→setup/feed/when→기존 intent·승인. 허용 feed는 WithCard와 stage anchor를 지킴 | 같은 사건이라도 TF·앵커·확정·가격 기준·available_at이 다르면 통과하지 않음. gap/future/만료/충돌은 명시 보류·거부 |
| 선행 사건·I42/I43 | retained track/episode/touch 사건→required_sequence/reset epoch→각 진입/관리 평가 frame→기존 consume ledger | 다른 episode의 과거 사건·미래 사건으로 sequence를 채우지 않음. 원장 복원 뒤 같은 사건을 다시 소비해 새 효과를 만들지 않음 |
| 논지 무효화·I43 | 원래 pinned geometry의 sTF LSM/thesis 사건→AgainstCard/PinnedZone hard invalidation→공통 관리 rule·효과 | 새 지도 구역으로 기존 논지를 몰래 교체하지 않음. 논지 무효화의 감축/종료와 진입 차단을 실제 원장으로 구분 |
| 비상 보호·I43 | 1m mark와 현재 보호선 E_rt→Protection(ERtBreach)→공통 보호 판정/effects | BAR를 mark로 대체하지 않음. mark 결손/시각 불일치에서는 정의된 보호 정책 적용. package/LLM Unknown이 공통 보호를 차단하지 않음 |
| 열화·지속 근거·I43 | 적격 evidence reading·sTF 사건·확정 swing→soft/add blocker/continuation axes→ManageInput·공통 clamp | 약화 근거만으로 비상 종료를 만들거나 새 ADD를 승인하지 않음. 기록 전용 raw evidence의 권한을 확대하지 않고 continuation proof와 증가 승인을 따로 확인 |

**즉시 작업 산출.** 먼저 기존 지원 조건과 Unsupported 조건을 위 책임별로 전수 대조하고 실제 source ref/available_at/expiry/소비자를 남긴다. 진입에 필요한 부족분은 I42에서, 관리 전용 부족분은 I43에서 닫는다. 정상 warm-history와 실제 두 패키지 경합의 입력을 구성하고, 원래 owner의 관리 및 revision/취소·late fill 정합을 완성한다. 소비 구현→명시 readiness 검증→첫 신규 거래 원장/E2E 증거→인수 순서다. 무조건 거부를 둔 채 성공 신규 거래 증거를 먼저 요구하는 순환 선행은 피하고, 환경 플래그나 시험 우회로 성공시키지 않는다. 복구·상주·실제 데스크·공유 자본·soak 및 연구 인계는 위 순서를 유지한다. 구현 종료일이나 전체 완료율은 새로 산정하지 않는다.

**13:17 후속 계획 대조.** 현재 v16/0.8.0의 선택 recipe→주문→캠페인 owner/원장 연결은 기존 구현 증거를 재사용한다. 이 작업은 관리 판단의 선행 신원이며 관리 본문 소비 완료가 아니다. 다음 I43 작업은 hard/emergency invalidation·soft disqualifier·add blocker·continuation proof 각각의 조건 frame과 공통 관리 의미를 연결하고, 네 가지 management when과 recipe의 구역/익절/러너 선언을 실제 행동에 적용한다. 공통 R11에서도 PYRAMID/PROMOTE/REPLAN이 발생하므로 R14~R17만 검사하는 구현은 부족하다. 모든 선택 행동의 발생 경로를 확인하되 의무 보호·감축 우선순위는 유지한다. 실제 수정/검증은 후속 구현에 귀속한다. 이번은 소스와 정본을 대조한 계획 갱신이며 새 Rust 시험·운영 가동·경제성 측정이 아니다.

**14:06 현재 계획 대조 — 바로 다음 작업의 분할.** 이번은 현재 소스의 정적 추적이다. v17 네 관리 프로그램의 이전 실행 증거를 재사용하며 새 시험 결과로 기록하지 않는다. `manage/package.rs`는 실제 확정 cache/확인봉으로 네 when을 평가하지만 `management_conditions.rs`의 지원은 STF/BAR pullback proof에 한정된다. `recipe_ir.rs`의 5개 axes 선언 보존과 실제 관리 소비는 구분한다. I42의 후보 순차 평가를 새 구현으로 반복하지 않고 남은 근거/정상 입력 인수에 사용한다.

| 다음 작업·기존 ID | 생산자→소비자·산출 | 합격 사례와 실패 사례 |
|---|---|---|
| 관리 논지·I43 | 원래 pinned geometry의 LSM/thesis 사건과 선행 CloseBreak 참조→hard invalidation 평가→기존 공통 종료/감축. track/episode·방향·sTF·시각·reset 계약을 함께 보존 | 실제 ACCEPT/RETEST_REJECT는 해당 원래 논지에만 적용. 다른 episode·미래/만료 사건·순서 역전으로 무효화를 만들지 않음. 새 지도 구역으로 entry 기하를 교체하지 않음 |
| 비상 보호·I43 | 적격 1m mark와 해당 시각에 유효한 E_rt 보호선→emergency 평가·공통 protection/effect. 이미 보호 체결된 경우 중복 종료 효과를 만들지 않음 | mark breach와 BAR touch를 구분. 늦은 mark·누락·보호선 변경 전후를 검증. package 오류/Unknown에도 공통 보호 지속 |
| 열화/추가 차단/지속·I43 | 실제 anchor risk·확정 swing/pullback·적격 evidence ref→soft/add/continuation frame→ManageInput·clamp·평가 근거 기록 | 기록 전용 RF 근거를 매매 권한으로 승격하지 않음. 선택적 evidence 누락과 필수 조건 결손을 구분. 지속 근거만으로 ADD 승인하지 않고 기존 자본/비용/kill 승인도 필요 |
| 구역/익절/러너·I43 | 원래 recipe의 declared band·TP 사건·runner 정책→공통 zone/목표/잔량 판단→기존 관리 intent/effect | 동일 체결 prefix에서 A/B 선언 차이가 예상 수량/보호/관리 차이를 만듦. 수량 정밀도·잔량·SL no-retreat·reduce-only 및 R0 항등식 유지 |
| revision/대기 주문·I43 | PROMOTE/REPLAN request→scenario reducer→durable revision→campaign 관리 revision→projection. 취소/late fill·예약·보호 수량 정합 | entry pin/E/R0 유지. 취소 terminal 전에 예약을 해제하지 않음. late fill을 누락/중복하지 않고 실제 체결량에 맞는 보호 유지 |
| 남은 진입 근거/정상 경합·I42/I41 | 허용 조건 지원표·시점/ref/sequence/reset/consume 연결→충분한 warm-history map/LSM→card→trigger→복수 package/recipe 중재 | 미확정 H4/GAP/future/다른 owner 거부. 후보 순서·명시 priority와 사유가 결정론적으로 재현. 주입 카드/복원 포지션만으로 정상 신규 진입 인수하지 않음 |
| 첫 전체 거래·I42/I43/I45 | 소비 구현 뒤 명시 readiness→격리 정상 신규 진입/체결/관리/종료→원장·작은 P2/큰 CAS→체결 있는 A→B 교체 | 지원 미완은 readiness 거부. 새 B 판단과 기존 A 핀 관리 공존. guard 삭제/시험 bypass로 통과시키지 않음. 회계/보호/중복/핀/원장 전량 정합 |

첫 다섯 행은 현재 I43 관리 소비를 닫는 묶음이며 I42의 남은 사실 공급·정상 입력은 같은 생산자 계약을 보며 진행한다. 전체 신규 거래가 통과하면 §1-14-3의 I44 복구→I34-b 상주/저장→I35 실제 데스크·I45/I46 교체/공유 자본/장애→I37 복원/5일 soak로 넘긴다. 축을 기록한 것, 의도한 행동이 나온 것, 효과/원장까지 맞는 것을 각각 구분한다. 같은 분에 동일 평가 snapshot을 반복 누적하지 않으며 증거 크기/보존/상한은 기존 저장 계약으로 인수한다.

**v18 후속 연결의 인계.** 원래 owner의 5개 축 평가와 실제 pinned thesis/공통 보호/확정 swing·pullback/RF 생산 참조를 부분 연결했다. 격리 커널에서 실제 CloseBreak→Accept→공통 종료, 체결 봉 없는 다음 분의 death 근거/증가 차단 유지, owner 결손에도 공통 보호 체결, H1/H4 근거 보존을 확인했다. 복원한 기존 캠페인 입력의 증거이며 정상 신규 거래 인수를 대체하지 않는다. 다음 I43은 (1) 일반 management when의 허용 condition adapter와 B BreakVoid의 선행/reset·target ACCEPT/RETEST·카드별 hard union 적용 범위, (2) 원래 owner의 build/pyramid zone·TP 사건·runner 선언, (3) PROMOTE/REPLAN→durable revision 및 취소/late fill·예약/보호 정합이다. 각각 기존 생산자를 추적해 Unknown/Unsupported와 명시 거부를 남기고 공통 관리/리스크 승인 경로에 연결한다. I42 정상 history/여러 패키지 경합과 첫 전체 거래는 위 연결 뒤 readiness를 명시 검증해 인수한다. PACKAGE_PROGRAMS_UNBOUND는 유지하며 I43/C90-32·33 전체 완료로 표시하지 않는다. 실행 범위/최종 회귀 = `pipeline/results/session_20261001_i43_management_axes.md`.

**16:01 현재 부족점과 착수 순서.** 대표님 상세 계획 요청에 따라 현재 소스와 기존 증거를 대조했다. v19 조건 연결의 대상 2 test는 `--no-run` 빌드 exit 0이며 동작 시험 통과를 뜻하지 않는다. v18의 격리 관리 증거와 정상 신규 거래·운영 인수를 구분한다. 아래는 기존 I42/I43의 남은 작업을 구체화한 것이며 새 backlog/합격선을 만들지 않는다.

| 우선·귀속 | 현재 부족점과 실행할 작업 | 구체 마감 증거 |
|---|---|---|
| 즉시 1 · I43 조건 연결 마감 | 일반 when과 5개 관리 축이 같은 실제 source ref를 읽도록 지원 범위 정합. BreakVoid의 CloseBreak 선행·episode reset, L14 BreakFail의 새 episode/동일 Touch, target CloseBreak→Accept→Retest의 방향·확정 시각을 대조. 현재 `manage/package_target.rs`는 target 관측 결손 때 캐시 전체를 지우므로, 같은 명시 target/track의 선행 근거 보존과 현재 관측 Unknown을 분리. target/track 교체에는 이전 근거 이식 금지 | 실제 LSM 사건의 허용/거부 및 GAP→회복 사례에서 미래 참조 0, 선행 근거 손실/다른 pin 이식 0. 일반 when/axis 판단 일치. 새 동작 시험, 불변 자산 compile/verify 및 과거 본문 해시 보존, 관련 회귀·안전 검사. 모두 통과 전 구현 마감으로 기록하지 않음 |
| 즉시 2 · I42/I43 선언 소비 범위 | schema/recipe IR의 각 선언을 producer→retained/store→frame→program→common action/effect에 대응. 진입 feed와 관리 전용 근거 구분. TF/anchor/방향/가격 기준/available_at/sequence/reset/consume의 지원과 거부 사유 기록 | 참조 A/B가 요구하는 모든 선언은 실제 소비되거나 구체 비호환 사유로 거부. optional RF 누락은 필수 source 결손과 구분. raw evidence의 기록 전용 권한 유지. 지원표는 해당 세션 증거에 기록 |
| 다음 1 · I43 구역·익절·러너 | 원래 owner의 build/pyramid 구역·TP 사건·runner 선언을 실제 가격/수량/잔량/보호 관리에 적용. 선택 행동이 발생하는 공통 R11 및 R14~R17 경로 대조 | 같은 체결 prefix의 A/B 선언 차이가 기대 intent/effect·원장 차이를 만들고 수량 정밀도·SL no-retreat·reduce-only·R0/회계 유지. package Unknown에도 공통 보호/감축 지속 |
| 다음 2 · I43 revision·주문 정합 | PROMOTE/REPLAN request→scenario reducer→durable revision→campaign→projection 연결. 취소 요청부터 terminal/late fill까지 예약·잔량·보호 수량 정합 | 원래 entry pin/E/R0 보존. 취소 중 추가 체결 누락/중복 0, terminal 전 예약 조기 해제 0. revision 원인/버전이 원장까지 추적 |
| 첫 통합 · I41/I42/I43/I45 | 정상 warm-history의 실제 map/LSM→국면/카드→복수 후보 중재→진입/체결/관리/종료. 완성된 소비 계약에 따라 명시 readiness 구현 후 격리 실행. 현재 `PACKAGE_PROGRAMS_UNBOUND`의 무조건 거부를 단순 삭제하거나 우회하지 않음 | 실제 첫 신규 거래의 package/recipe/입력 ref·승인·체결·보호·회계 전량 정합. 부분체결 A→B 교체 시 신규 B와 기존 A 관리 공존. 주입 카드/복원 캠페인 시험만으로 전체 인수하지 않음 |

이후 의존 순서는 **I44 full-state/suffix 복구 → I34-b 상주·저장·입력/명령 연결 → I35 실제 surface/desk + I45/I46 공유 계좌·교체·장애 → I37 복원·5일 soak → R10/R11 연구 환경 → R12 반복 패키지 생성**이다. Desk read-model 계약/화면 및 복구 스키마 설계는 앞서 진행할 수 있다. 최종 인수는 실제 kernel/ledger/projection과 연결된 뒤 한다. 펀딩 정산 시각 재고·mark 적격·gap/terminal 회계는 I46 인수 전에 닫는다. 후반 각 묶음의 입력·범위·완료 판정은 §1-14-3~4와 해당 ID/C90·C100 계약을 그대로 사용한다.

**v19 조건 연결의 인계(17:09).** 위 16:01 표는 당시 착수 계획이다. 이후 실제 pinned/target 사건을 일반 when과 축에 부분 연결했고 L14 episode/Touch lineage, gapped predecessor 거부, CampaignClose/NewEpisode 유지, target Accept→분봉 Touch의 선행 snapshot 보존·한 분 GAP→회복과 과거 Accept 만료를 검증했다. 관측 결손만으로 같은 target의 prior를 지우지 않는다. BreakVoid 입력의 공통 Checkpoint Exit, target retouch의 공통 T1RejectRunner를 억제하지 않는 별도 실제 사례를 확인했다. 최종 17 target/clippy/safety·22 bundle verify와 이전 60파일 byte/hash 대사 통과. 다음 I43은 전체 허용 조건/분 사이 STF swing·pullback 유효 기간 및 first-fill 선행 공급 대조→build/pyramid 구역·TP/runner 선언→durable revision/late fill이다. target RETEST의 단위 조건 시험과 실제 target ACCEPT/Touch 생산자 시험을 구분하며 실제 RETEST 전체 거래 인수는 남는다. I42 정상 history/복수 패키지→명시 readiness/첫 신규 거래와 뒤 ②/①/③ 순서는 유지한다. 근거 = `pipeline/results/session_20261001_i43_management_conditions.md`.

**일정·관리 기준.** 구현 종료일은 처리율 근거가 없어 미확정이다. 단계 6의 첫 전체 거래, 단계 11의 ② 환경 인수, 단계 12의 ① 연구/③ 반복 생산을 구분하여 보고한다. 매 작업은 기존 ID·수정 범위·구체 동작/거부 사례·실행 증거·다음 인계를 남기고 관련 계약이 바뀔 때 해당 검증을 수행한다. 계획 수립으로 가동·설치·운영 데이터 삭제·FINAL 개봉 권한이 생기지 않는다.

#### §1-14-7 현재 커서의 실행 계획 — ②→①→여러 ③(2026-10-01)

**2026-10-06 대표님 후속 범위.** 연구환경 구축은 생략한다. 자체 전략패키지는 기존 백테스트로 간단 검증하고 실시간에서만 검증 가능한 축은 paper-shadow로 확인한다. Live Context PIT·re-checkpoint·원본 seed/auxiliary와 실제 resident caller source 연결은 진행 중이며 최신 통합 결과는 `pipeline/results/session_20261006_resident_completion.md`를 따른다. 실제 I34-b 저장/자원 인수·Desk/I45/I46·I37 5일 soak/백업·레거시 전환과 전략 경제성은 남는다. 아래 과거 계획·부분 인수 기록은 보존하며 연구환경을 다시 선행으로 요구하지 않는다.

**2026-10-05 F 분할(F-1/F-2, lead 결정·대표님 일괄 승인 범위).** F 인수 조건의 신규 주문 부분체결은 현재 Kernel 입력 계약(`kernel/event.rs` EventPayload = Operator/PackageActivation/Capability/Bar/Mark)과 봉 기반 체결(`crypto-shadow/src/fills.rs` 관통·유효 queue 없음 → 전량)로는 만들 수 없다. 인수 기준을 지우지 않고 옮긴다. **F-1** = 다섯 판정 readiness(판정별 사유)·전 적격 pin 평가/탈락 사유·봉 입력만의 주입/복원 없는 첫 정상 거래(전량 체결·대기 stage·A→B 교체·원래 A 관리·종료 회계/원장). **F-2**(F-1 직후, I44 앞) = Kernel 호가(BookFact)/개별 체결(TradeFact) 입력 계약(PIT·source 신원 dedup·capability)→기존 queue/print 모델→신규 주문 실제 부분체결·부분체결 중 A→B 교체·E 확정 경계 재시작. 근거: 섀도우가 주 검증 경로이고 이 호스트의 실시간 배달은 bookTicker·depth뿐이며 개별 체결은 공개 REST aggTrades(수집기는 I34-b). 호가 잔량 감소를 체결로 바꾸는 새 모델은 쓰지 않는다. F 전체 인수 표시는 F-2 착륙 뒤.

**2026-10-04 C/D retained-closed 부분 인수(v40·참조 A/B 0.32.0).** 아래 10-03 설명의 미마감 항목을 닫았다: 같은 캡처 재전달 = 무효과 / 보관보다 오래된 다른 캡처 = 거부(`restore.rs`), 최신 참조 패키지 시험 고정값 0.32.0, release `terminal_order_source` 9·`package_binding` 39·`kernel_reuse` 5·`strategy_registry` 6 등 통과, clippy exit 0, `bundle verify` 64 match·compile 불변. 남음 = C 기정산 funding 보정 → D orphan 보호전용 → E 단일 원장 → F 필수 선언·첫 정상 거래(운영 lake `kernel_order` t93·t127을 F 인수 조건으로 포함). 증거 = `pipeline/results/session_20261003_i43_closed_native.md` 마감 절.

**2026-10-03 10:56 KST C/D retained-closed 연결 구현·검증 중.** 종료된 원장·보호 state/book이 남아 있는 campaign의 checked native suffix는 원래 종료/핀·최초 release/누적 settlement를 유지하며 동일 consumer에서 기장/최신 archive 후 제거한다. 선택 전략/카드/예약은 재개하지 않고 actual inventory를 공통 보호·mandatory reduce·closed 비용/실현 delta·계좌 mark/공유 노출에 연결했다. 이전에 filled된 보호 version의 rearm은 현재 분 평가 뒤 다음 분부터 적용한다. 초기 check8461/9498f3은 통과했으며 현재 actual6target18384는 빌드 중이다. fresh CLI25903/12faa4 exit0 뒤 전체 compile은 직전 v39 archive 지원 누락으로 exit1이다. 새 v40/참조 A/B0.32.0 IR/불변 자산·실제 동작/clippy/safety 마감 전이므로 부분 인수로 올리지 않는다. 기존186파일 보존, 기정산 funding guard·orphan 명시 거부·full-state/상주 source 전달·② 전체는 유지한다. 이번 인수 후 남은 orphan/역사 정합·funding delta/단일 원장→readiness/정상 거래→후반②→①→여러③ 순서를 이어간다. 증거=`pipeline/results/session_20261003_i43_closed_native.md`.

**2026-10-02 14:18 KST 현재 부족점과 상세 실행 계획 — 아래 과거 커서보다 우선.** 목적은 전체 패키지를 넣고 빼며 공통 paper-shadow 파이프라인과 실제 데스크에서 운용하는 ②다. 전략의 수익성 개선은 같은 커널의 ① 연구 환경을 인수한 뒤 여러 ③에서 반복한다. 참조 A/B는 틀 검증에 필요한 최소 기술 패키지이며 경제성 승격은 아니다. 이미 인수한 신원/IR·핀·부분 프로그램 소비·사건 보존·TP/runner·revision·최초 정산 근거를 다시 구현하지 않는다. 아래 표는 파일 존재가 아닌 실제 연결과 인수 경계 기준이다.

**현재 B2 부분 인수.** v39/참조 A·B0.31.0의 종료 원본 보존/reader·native 인계와 공통 CAS/hash를 검증했다. 보존4target99409 통과, 넓은 회귀6target 통과 뒤 예정 보호선 경계 실패를 보완하고 후속10target82760/431f66 exit0(build6m02s)로 실제 native16사례·package_binding39·terminal6 및 scenario/shadow 회귀를 마감했다. 6lib/19target clippydce0eb exit0·source22 safety57d9db PASS(env-key lint 제외)·33Rust fmt029e0b·fresh CLI62unchanged/62match 통과. source 보존/순수 인계이며 terminal 경제 기장/closed 보호·full-state/정상 신규 거래/② 인수는 아니다. 다음 착수는 표1의 원본 소비다. 증거=`pipeline/results/session_20261002_i43_terminal_source.md`.

**2026-10-02 15:10 KST B2 복구 조립 부분 인수.** `TerminalOrderSource.restore_recorded_stage_order`와 `DecisionState.restore_terminal_native_order`는 committed original source/정확한 current campaign·card/view·누적 layer/최초 release를 대조하여 아직 미소비인 terminal native prefix를 같은 정규 Kernel 소비로 전달한다. producer 전체 상태의 다른 변경·미확정 knowledge barrier·현재 주문 충돌은 거부한다. 보강6target1186e0·최종2target89090d exit0, source8시험에서 실제3+5 기장/비용/보호·SQL chain·원래 release/pin, 최신 source no-op/stale 거부·다음 step 추가 증가0 및 older pinned/kill/optional frozen/writer 실패5사례·음성12형을 확인했다. clippy35c3ad·safety02f6a8(env-key lint 제외)·fmt a832a6·fresh CLI62unchanged/62match·186파일 불변을 마감했다. 현재 retained campaign 복구 조립 API/fixture 범위다. genesis recover_kernel의 자동 전달/full-state·상주 source 전달은 미인수, closed/orphan는 명시 거부이며 C/D/E의 보호전용/기정산 보정은 유지한다. 원본을 같은 RunKey의 시장 Tape 입력으로 만들어 신원 자기참조를 만들지 않는다. 증거=`pipeline/results/session_20261002_i43_terminal_restore.md`.

| 순서·기존 ID | 현재 확보/부족한 경계 | 진행할 일·소유 경로 | 완료 기준·다음 인계 |
|---|---|---|---|
| 1 · I43 B2 소비 | 종료 원본 보존/reader와 retained campaign 복구 조립→정규 Kernel의3+5 실제 기장/보호를 격리 인수. 자동 source/full-state 전달·closed/orphan 회계 연결은 남음 | 원래 승인·최초 release·pin/card/view·layer/u·소비 prefix를 검증한 원본만 기존 `native_fills`→`campaign/booking`에 전달. 제거된 주문을 새 승인/전략 재개로 복원하지 않음. 최신 committed archive와 확정 barrier를 I44에 인계 | 원래 target8 중3+5 정확히1회·다음 step 증가0, 음성12형 상태 불변·writer 실패 미확정 기장/소비0을 확인. closed/orphan는 현재 명시 거부이며 C/D/E에서 원래 실제 재고의 보호전용 상태와 funding 정합을 완성 |
| 2 · I43 C/D/E | 최초 funding 선택과 시간별 재고/과거 보호는 확보. 기정산 이전 새 native fill은 아직 guard로 거부, closed campaign 신규 기장도 거부 | `campaign/accounting`·runtime `funding/protection/booking/ledger`: 원래 정산 조건으로 경제 시각별 노출 재구성→전액 차이 append→실제 잔여 보호전용 인계. cursor/비용/효과/chain을 동일 확정 경계에 연결 | 지급 올림/수취 내림 후 전액 차이, 정산 전/동시/후 fill·늦은 stop·부분 감축·노출0→양수·closed 합계 일치. kill/교체/frozen에서도 reduce-only·SL no-retreat. writer 실패 뒤 확정 P0 보존/미확정 상태 전진0 |
| 3 · I42/I43 F 선언 적격 | 국면/create·수명·조건/단계·owner 관리의 부분 소비는 확보. `require_entry_programs`는 무조건 PACKAGE_PROGRAMS_UNBOUND | package 선언→생산자→retained facts→평가기→행동/원장 대응표 마감. setup/stage/zone/when/limits/policy_delta/TP의 실제 미지원만 보완하고 호환·기술 지원·결정별 입력 적격·안전/자본·연구 상태를 분리 판정 | 지원 선언은 같은 공통 경로로 실행, 미지원/Missing/Unknown/future/GAP은 사유 있는 증가 거부. 단순 등록/활성/필드 복사를 실행 인수로 쓰지 않음. 무조건 guard 삭제 없이 명시 readiness 구현 |
| 4 · I41/I42/I43/I45 첫 정상 거래 | 기존 시험은 synthetic history/지도·국면 주입 또는 승인 주문/포지션 복원 범위 | 정상 warm-history→actual 지도/LSM→국면/카드/trigger→복수 후보 중재→공통 승인→native fill→관리→exit/회계·P1/P2/CAS 연결 | 주입 카드/복원 주문 없이 신규 거래 한 사이클. A/B 선언 차이·탈락 사유·부분체결 교체의 원래 A 관리/새 B 판단·잔량/보호/회계/중복0. 기능 연결 관문이며 ② 전체 완료는 아님 |
| 5 · I44 full-state 복구 | 현재 `recovery.rs`는 summary checkpoint 검증+genesis Tape 재생 | registry/artifact·지도/LSM·book/revision·campaign/layer·order/예약·protection·authority·소비/정산 cursor·durable seq를 일관된 checkpoint로 봉인하고 suffix 복구 | full replay와 checkpoint+suffix의 DecisionHash/상태/계좌/보호 동일. 승인/체결/보호 전후 장애·손상/비호환/자료 결손 검출. 확정 효과 재실행0, 기존 시간/RSS/WAL 예산 실측 |
| 6 · I34-b 상주/저장 | 공개 `live` 기록기는 capture-only. L2 소비 cut Tape→동일 Kernel과 owned history/MapStream의 정상 371일 seed+32시간 신규 M1→지도/LevelEvent/전이 hash 동치를 격리 인수. history 오류 latch·MapStream 실패 RAM 해제·pagination cursor 원자 반영 검증. 실제 상주 seed/full-state 복구·장기 rebase·context/authority·R9·desk는 남음 | 공개 ingest/barrier→Tape WAL→동일 Kernel/shadow→단일 원장/checkpoint/projection 조립. supervisor/inbox·freshness/capability·boot reconciliation·봉인/압축 정비 연결 | 같은 입력/명령의 replay와 상주 결과 동일. 끊김/지연/중복·disk watermark·writer/inbox 장애에서 증가 차단/보호 지속·복귀 정합. writer/기간/GB 상한/자동 보관과 실제 지연/RSS/bytes-day 확인 |
| 7 · I35 실제 데스크 | `crypto-surface/src/lib.rs`는 빈 골격, `ui/desk/package.json`은 mockup/preview | Rust projection→Axum snapshot/WS→Svelte 화면. 패키지/활성 세대·원래 pin·국면/시나리오·why-not·포지션/관리·계좌/비용·capability/저장/건강과 감사 명령 receipt 연결 | 화면과 실제 projection/원장 일치. delta 역순/누락·끊김→snapshot resync, 명령 성공/거부/중복 표시 일치. 화면의 매매 재계산/직접 executor 호출0. 브라우저 동작 인수 |
| 8 · I45/I46 교체/공유 자본 | 개별 핀/교체 경계 시험은 존재. 정상 전체 거래·실제 desk·단일 공유 계좌 인수는 남음 | 5 CORE_SYMBOLS·복수 패키지 단일 계좌, A→B→비활성→롤백·부분체결·대기 주문/예약·재부팅. 기존26행+패키지 failure matrix 실행 | 기존 A 재고는 A pin, 신규 B는 B pin. 동시 자본 경합/동일 intent·stale 명령/본문 결손·정산/가격 gap/보호·desk 장애에서 정의된 상태·항등식·증거 유지. 독립 계좌 평균으로 대체하지 않음 |
| 9 · I37 ② 최종 인수 | 전체 환경 인수 미완. 기존70%는 과거 체크포인트 기록 | 백업/복원·legacy authority zero·정본5일 soak·복구/저장 plateau/지연/RSS 검증 | 정본 안전/패키지/복구/저장/성능·교체/desk 전량 충족 때만 PLATFORM_SHADOW_COMPLETE. 경제성 M1 판정은 별도. 단일 거래 성공/테스트 개수로 ② 완료 선언하지 않음 |
| 10 · R10/R11 ① 연구 환경 | Rust replay·Python 통계/진단·Parquet·holdout 부품 존재. pooled는 standalone_equal_weight | ②의 같은 커널에 manifest/재현/재개·정확한 사건/revision/pin join·단일 공유 계좌/비용·cohort/절제·통계/탐색 이력/holdout 사다리 연결 | 동일 manifest 동일 hash/회계, 변경 신원 재사용 거부, 중단/실패 구분·join 충돌/미매칭 공개. 실행 신원에 연결된 재현 보고서. 기존 FINAL 잠금·경제성 기준 유지 |
| 11 · R12 여러 ③ | 전체 패키지 선언/compile/불변 catalog는 존재. 반복 연구·제작/승격 워크플로 인수는 남음 | template→가설/국면/시나리오/진입/관리→compile→기술 검증→동일 조건 비교→VALIDATION/동결/경제성→승격 상태→명시 활성/롤백 라이브러리 | 지원 primitive 조합의 새 패키지마다 kernel/runtime/desk 수정 없이 제작·평가·등록·교체. 새 primitive는 명시 계약 확장. 기존 버전/탐색 등록 덮어쓰기0, FAIL/미측정 승격0 |

**첫 묶음의 실제 실행 단위.** B2 원본/예정 보호선·CAS/hash와 retained campaign의 committed source→복구 조립→정규 native 소비, 원래 grant/current settlement·prefix/소비 cursor 대사는 위 부분 인수로 닫았다. 자동 source 전달/full-state 조립은 I44 인계에 남긴다. 다음 (a) 이미 닫힌 campaign 또는 미진입 orphan의 경제 정합/실제 잔여 보호전용 상태 명시; (b) B1 원래 요율/가격으로 기정산 전액 차이·지급 비용/closed 합계를 append; (c) source/소비 cursor/효과/회계의 중복·역순·writer 부분 commit 확인. 이 연결을 닫은 뒤 표3~4의 readiness/첫 정상 거래로 간다. guard를 먼저 제거하거나 임의 receipt/전략별 executor를 추가하지 않는다.

**작업 인계와 일정.** 각 기존 ID에는 소유 경로·구체 입력/기대 결과·실행 결과·미해결 경계·다음 소비자의 자료를 남긴다. 상태 계약이 확정된 복구/read-model 설계는 앞서 가능하나 동작 인수는 실제 생산자/원장 연결 뒤다. 정본5일 soak 외 일수·완료일·전체 완료율은 미측정이므로 산정하지 않는다. 실제 기동/정지·설치·데이터 처분·FINAL 개봉 권한은 각 작업의 명시 승인 범위를 유지한다. 이번 계획은 새 수익 전략 탐색을 ② 완료의 선행으로 넣지 않는다.

**2026-10-02 13:19 KST B2 구현·검증 중.** v39의 `TerminalOrderSource`는 원래 순수 native producer/승인/최초 reservation release·campaign full pin/card/기하·stage cursor를 finalize와 campaign-close 제거 전에 기존 P1 원장에 보존한다. seq1행/verified CAS reader로 원본 인계 경로를 만들며 매 틱 전체 종료 이력 scan/무제한 terminal map은 없다. 실제96994/601000에서 source actual0/expected1을 재현했고 check62233/eaedd1은 통과했다. actual4target80144·fresh CLI/새 A/B0.31.0 IR·불변180자산/회귀 마감은 남는다. original native state와 campaign-close tombstone을 구분한다. terminal 실제 소비/closed·orphan 보호전용 정합/기정산 보정은 다음 C/D/E이며 source 보존을 full-state/정상 거래/② 인수로 바꾸어 읽지 않는다. PACKAGE_PROGRAMS_UNBOUND·I43/② 미완. 증거=`pipeline/results/session_20261002_i43_terminal_source.md`.

**2026-10-02 12:32 KST B1 최초 선택 부분 인수.** v38/참조 A·B0.30.0의 FundingSource/FundingSettled는 노출0·가격 결손을 포함한 최초 선택과 original campaign pin/당시 노출/현금 기장을 공통 P1 원장에 보존한다. actual13target86035/2da773 exit0(build11m51s), 새 fixture unwrap을 명시 오류 반환으로 고친2target1391/96482c exit0(build1m22s), 6lib/17target clippy3cbdd9 exit0·production12경로 safety91148b PASS(env-key lint 제외)·24경로 fmt 통과다. 실제2정산 뒤 최신 source1개/과거 SQL 원본2개·genesis checkpoint 복구, 공식 receipt/미래 거부·가정 불변·노출0 결손/양수 결손 거부·원래 pin/금액·writer failure latch를 확인했다. 60 compile/verify·기존174/current180자산 불변이며 정상 신규 거래/terminal/correction/full-state/② 인수가 아니다. B1을 다음 착수점으로 되돌리지 않고 B2 원래 종료 주문/승인/native prefix 보존→C/D/E 보정·보호·원장→F readiness/정상 거래→후반②→①→여러③을 이어간다. 신규 증가/기정산 원본 guard 유지. 증거=`pipeline/results/session_20261002_i43_funding_source.md`.

**2026-10-02 11:47 KST 계획 재대조·착수 단위 확정.** 현재 source와 기존 인수 기록을 대조한 계획 작업이며 새 매매 시험/운영 측정이 아니다. v37 과거 가격 경계는 아래11:30의 기존 인수로 보존한다. 아래10:58 표의 재현 전/마감 대기 표현은 당시 기록이다. 현재 착수점은 B이며 다음처럼 나눠 각 소비 경계까지 닫는다.

| 즉시 작업·소유 | 구체 산출 | 실행 인수·다음 인계 |
|---|---|---|
| B1 최초 정산 근거 · domain/campaign/runtime/store | 최초 선택 요율·관측/가정·가격 원천·정산/선택/도착 시각·신원을 같은 append-only 원장에 남긴다. 캠페인별 당시 노출/금액을 연결하고 노출0도 선택 근거를 보존한다. 빠른 경로는 bounded 최신 projection, 과거 원본은 기존 영속 저장 계약에 귀속 | 노출0/양수·관측/가정·가격 결손·늦은 관측·동일 정산 반복을 실제 Kernel/원장 읽기로 확인. 원래 선택 불변, 결손을 사후 최신 가격으로 채우지 않음. 과거 원본·신원·검증 reader를 C의 보정 입력으로 인계 |
| B2 종료 주문 원본 · shadow/runtime/store | finalize/cancel/orphan 제거 전 원래 승인·full pin·예약/최초 해제·layer/u·native prefix/소비 cursor를 보존한다. active/terminal의 검증된 원본은 같은 consumer로 전달 | cancel 전3+후5 총8 정확히1회, foreign/변조/목표 초과/future/승인 결손 거부. 매 틱 전체 종료 이력 순회/복사0. 영속 원본·소비 신원·실제 잔여를 C/D에 인계 |
| C/D/E 보정·보호·단일 원장 · campaign/runtime | B1/B2의 원본으로 경제 시각별 노출을 정합하고 funding 전액 차이만 append한다. closed/orphan의 실제 잔여는 원래 pin의 공통 보호/감축에 인계한다. source/cursor/회계/효과를 동일 확정 경계에 연결 | 지급 올림/수취 내림 후 전액 차이·지급 비용/closed 합계 일치. 원래 정산/종료/release 수정0. kill/교체/frozen에서도 reduce-only·SL no-retreat 유지. 중복/역순/충돌/writer 장애 뒤 효과0 또는 정의된 보류. I44에 필요한 상태/확정 seq를 인계 |
| F 필수 선언·readiness·정상 거래 · scenario/runtime | 선언별 생산자→retained facts→평가기→행동/원장 대응표를 마감한다. 정상 warm-history의 지도/LSM→국면/카드→복수 후보 중재→승인→체결→관리→종료를 연결 | 복원 주문/주입 캠페인 없이 신규 거래 전체 수명, A/B 선언 차이·탈락 사유·부분체결·원래 A 관리/새 B 판단 확인. guard 삭제/시험 우회로 합격시키지 않음. 첫 거래는 기능 연결 관문이며② 전체 인수가 아님 |

**readiness의 다섯 판정.** (1) 불변 본문/engine/schema 호환, (2) 필수 국면·시나리오·진입·관리 프로그램의 기술 지원/배선, (3) 결정 시점의 PIT·coverage·필수 capability 적격, (4) kill/리스크/공유 자본 승인, (5) 연구 승격 상태를 구분한다. DRAFT 기술 참조를 수익성 승격으로 표시하지 않고, 등록/활성을 실행 가능으로 바꾸어 읽지 않는다. 기술 적격을 구현한 뒤 격리 신규 거래를 인수하며 무조건 거부를 둔 채 성공을 요구하는 순환 선행도 피한다.

**후반 작업의 인계 자료.** I44는 registry/artifact·지도/LSM·book/revision·campaign/layer·order/예약·protection·authority·consume/정산 상태의 일관된 full-state checkpoint와 suffix 동치 증거를 받는다. I34-b는 이를 공개 ingest/barrier→동일 Kernel/shadow→원장/projection에 연결하고 boot reconciliation/supervisor/inbox·저장 정비를 완성한다. 지연/RSS/복구/bytes-day 및 저장 상한은 정본 예산으로 실측한다. I35는 실제12축 projection/snapshot/WS와 명령 receipt를 받아 화면 재계산 없이 why-not·pin·관리·포지션/회계·capability/저장 상태를 보여 준다. snapshot 재동기화/역순 delta와 실제 브라우저 인수를 포함한다. I45/I46은5심볼/복수 패키지의 단일 공유 계좌·교체/롤백·중복/거부/stale 명령·실패 matrix를 확인한다. I37은 백업/복원·legacy authority zero·정본5일 soak까지 충족했을 때만② 완료로 판정한다.

**①/③ 인계와 완료 정의.** R10/R11은②의 같은 Rust 커널과 불변 신원으로 manifest/실행/재개·사건/revision/pin 원인 분석·비용/공유 계좌·통계/cohort·탐색/holdout 보고를 연결한다. 기존 standalone_equal_weight는 독립 계좌 평균으로 유지하며 공유 자본 성과로 표시하지 않는다. R12는 템플릿→전체 선언→불변 compile/등록→같은 조건 비교→검증/승격→활성/롤백의 반복 제작 흐름을 완성한다. 지원 primitive 조합의 새 패키지는 kernel/runtime/desk 수정 없이 제작·평가·교체 가능해야 한다. 새 primitive는 별도 호환 계약 확장이다. 기존 재고는 교체 뒤에도 원래 pin으로 관리하고 해당 본문을 보존한다.

**진행 관리.** 첫 묶음=B1→B2→C/D/E, 다음=F, 환경 마감=I44→I34-b→I35/I45/I46→I37, 이후=R10/R11→R12다. 상태 계약이 고정된 복구/readmodel 설계는 선행 가능하나 동작 인수는 실제 생산자 연결 뒤다. 각 작업은 소유 코드·구체 입력/기대 결과·실행 증거·남은 경계·다음 인계로 보고한다. 기존 검증 기능을 다시 미구현으로 돌리거나 새 전략 탐색을② 완료의 선행으로 넣지 않는다. 고정 종료일/전체 완료율은 실측 없이 제시하지 않으며5일 soak는 별도 필수 기간이다. 실제 기동/정지·설치·데이터 처분·FINAL 개봉은 각각 명시 권한 범위에서 수행한다.

**2026-10-02 11:30 KST 현재 인수 커서.** v37/참조 A·B0.29.0의 과거 가격 경계를 actual9target63229/eb8a53와 보강4target81231/0843c7·3lib/12target clippyc7f90a로 마감했다. 원래200/expected100 실패를 재현·보완, 실제 mark 원천을 채웠다가 보존 제거한 뒤 과거 confirmed100 폴백/GAP 결손None과 실제 Kernel 정산100.2를 확인했다. source3 safety PASS·58 compile/verify·과거168/current174파일 SHA256/크기 변경0이다. 아래 A의 가격 경계와 v36 마감은 닫고 B의 최초 정산 선택/0노출 근거·terminal 원래 승인/pin/prefix를 기존 원장에 보존하는 구현으로 넘어간다. 기정산 correction·closed/지급 비용·보호전용 인계·단일 원장→F/readiness/정상 신규 거래→후반②→①→여러③는 미완이다. 신규 증가 guard를 유지한다. 증거=`pipeline/results/session_20261002_i43_funding_source.md`.

**2026-10-02 11:23 KST 현재 인수 커서.** v37 과거 가격 보완의 fresh CLI78626/866598 exit0(build5m17s), compile100b71은56unchanged/2written·verify42fabf는58match, 과거168파일 변경0/현재174파일을 확인했다. source3경로 manual safety14572/5ad3ad PASS·Rust13경로 fmt59ffdb exit0. 실제 runtime/shadow9target63229는 빌드 중이며 동작/clippy는 아직 수거 전이다. 가격 조회 회귀의 실제 mark 보존 제거 사례는 원천을 채운 뒤 제거를 확인하는 입력까지 마감한다. A 인수 뒤 B~F와②→①→여러③ 순서를 이어간다. 종료 source는 현재 OrderClosedPayload의5필드(symbol/campaign/intent/cause/booked)만으로 원래 승인/prefix를 복원했다고 주장하지 않으며, 기존 ledger writer의 큰 payload→digest 경로 및 read-only paged reader를 활용하되 매 틱 전체 원장 순회는 하지 않는다. PACKAGE_PROGRAMS_UNBOUND·전체I43/② 미완. 증거=`pipeline/results/session_20261002_i43_funding_source.md`.

**2026-10-02 11:11 KST 구현 커서.** v36 시간별 재고 작업은 최종7target·CLI56 compile unchanged/verify match·기존162/current168파일 SHA256/크기 변경0으로 부분 인수 마감했다. 아래 A의 가격 경계는 actual30007/1a337d exit1로 expected100/actual200을 재현했고 v37/참조 A·B0.29.0에서 mark 마감과 fallback confirmed close의 경제 시각을 제한하도록 보완했다. lib/bin/5target check91ab84 exit0, fresh CLI78626 진행 중이며 새 실제 동작/IR·자산 검증은 아직 수거 전이다. 아래10:58의 정적 확인/재현 전과 v36 CLI 대기 상태는 당시 기록으로만 읽는다. 현재 실제 인수 후 B~F/후반②→①→여러③의 전체 순서를 이어간다. PACKAGE_PROGRAMS_UNBOUND·I43/② 미완 유지. 증거=`pipeline/results/session_20261002_i43_funding_source.md`.

**2026-10-02 10:58 KST 최신 계획 — 아래 과거 커서보다 우선.** 보존 배분 보완 뒤 최종 accounting/Kernel7target55548/173e27 exit0(build12m59s)를 수거했다. identity10·inventory6(수량2종×보존3경계×scope3종의18사례 포함)·reservation11·funding4·reuse5·native1(16사례)·package_binding39 통과다. 이번 계획 검토는 현재 source와 그 실행 출력의 대조이며 새 매매 시험·운영 실측이 아니다. v36 최신 CLI/자산 불변 마감은 별도 남고 I43/② 전체는 미완이다. 아래 기존12행의 목표·소유 경계·인수 기준을 유지하고, 즉시 순서를 현재 확인된 의존관계로 보완한다.

| 현재 부족점·확인한 경계 | 계획에 반영할 조치 |
|---|---|
| `symbol.rs::read_mark_close_at`는 mark 조회 뒤 최신 확정 봉으로 폴백하지만 그 봉의 마감이 요청 시각 이하인지 검사하지 않는다. 과거 정산의 미래 가격 사용 가능성은 정적 확인이며 실행 재현 전 | 먼저 짧은 synthetic 과거100/이후200 봉으로 과거 조회·최초 봉 이전·정각·중간 시각을 재현한다. 실제 실패가 확인되면 경제 시각과 해당 결정의 available_at에 맞는 확정 원천만 선택하도록 보완한다. 미래 가격을 비용/원장에 섞는 상태로 인수를 진행하지 않는다 |
| `funding.rs`는 정산 watermark를 보존하지만 최초 선택한 요율/mark의 원천 신원을 별도 보존하지 않는다. 노출0이면 mark 조회 전 반환한다. `FundingEntry`는 at/notional/rate/amount/basis이며 원래 노출/mark/원천 신원은 없다 | 원래 정산의 선택 시각·원천·관측/가정 구분·가격/요율·노출 및 보정 연결 신원을 기존 원장/store 계약에 귀속시킨다. 노출0도 정산 선택 근거를 보존한다. 당시 mark 미확보는 명시 결손이며 사후 최신 가격으로 채우지 않는다. fallback 뒤 늦게 온 관측 요율로 원래 가정을 자동 교체하지 않는다 |
| `native_fills.rs`는 active order의 미소비 원본만 읽는다. finalize는 active order를 제거하고 미진입 orphan campaign도 제거하며 `book_stage_fill`은 closed campaign을 거부한다 | terminal 제거 전에 원래 주문/승인/예약·entry pin·layer/u·소비 cursor를 보존하고 검증된 native 원본만 같은 consumer로 전달한다. 미확인 재고는 원래 신원으로 회계 정합하고 보호/감축 대상으로 연결한다. 새 승인·전략 재개·별도 executor를 만들지 않는다 |
| 기정산 시각 이전 native fill/과거 stop은 explicit 거부다. 보존 floor 이전 재고는 현재 projection만으로 복원할 수 없다 | 최초 정산 근거와 필요한 재고 원본을 확보한 뒤 append-only delta로 보정한다. floor 이전은 영속 원본으로 제한 구간 재구성하거나 명시 정합 보류한다. guard를 먼저 지워 합격시키지 않고 보호전용 인계의 실패 조건도 인수한다 |
| `require_entry_programs`는 무조건 PACKAGE_PROGRAMS_UNBOUND, 복구는 summary+genesis, 공개 recorder는 capture-only, surface는 빈 골격, desk는 mockup/preview | 각각 실행 적격/정상 거래·full-state/suffix·상주 조립·실제 projection/명령 receipt로 별도 인수한다. 부품 존재와 활성 상태를 해당 경로의 완료 근거로 쓰지 않는다 |
| 연구의 `ladder_daily.py` pooled 결과는 standalone_equal_weight이며 독립 계좌 평균이라고 명시한다 | ② 인수 뒤 R10/R11에서 같은 Rust 커널의 단일 공유 계좌·동시 예약/한도·전체 비용을 평가한다. 기존 통계 부품은 재사용하며 그 평균을 공유 자본 성과로 바꾸어 부르지 않는다 |

**바로 실행할 I43 묶음과 인계.** v36의 최신 패키지 compile/verify·과거 자산 불변/소유 재료 마감을 먼저 수거한다. 아래는 새 primitive나 수익 전략 탐색을 앞당기지 않고 현재 경로를 닫는 구현 큐다.

| 순서·소유 | 작업 | 구체 입력·기대 결과/마감 |
|---|---|---|
| A · symbol/funding의 과거 원천 | 위 mark 시점 경계를 재현하고 적격 원천 조회를 보완한다. 기존 official/last 우선순위와 결손의 명시 거부를 유지한다 | 과거100·이후200일 때 과거 정산은100, 최초 적격 봉 이전은None. 미래/미도착 mark는 사용0. 현재 시각 조회와 기존 funding 회귀 보존. 이 신규 경계는 기존 funding4 통과로 대신하지 않음 |
| B · terminal/정산 원본 보존 | 주문/캠페인 제거 전 원래 승인·full pin·예약·native prefix/cursor를 보존한다. 같은 원장에 최초 정산 선택/0노출 근거와 correction lineage를 연결한다 | cancel 전3+후5의 원본은 총8 정확히1회. active/terminal/orphan/closed에서 foreign·변조·목표 초과·future 거부. 동일 원본 재전달은 효과0. 저장은 기존 writer/활성 보존/GB 상한/워터마크 안에서 bounded hot projection+영속 원본; 매 틱 전체 종료 이력 순회/복제0 |
| C · 회계/funding 보정 | 검증된 새 원본으로 경제 시각별 노출을 보완하고 최초 정산 조건의 전체 금액을 다시 계산해 이미 기장한 금액과의 차이만 append한다 | 지급 올림/수취 내림을 적용한 보정 후 전액−원래 전액이 delta이며 delta 수량을 독립 반올림하지 않음. long/short·정산 전/동시/후 fill·늦은 stop·부분 감축·노출0→양수·closed 사례 확인. 지급 비용 budget도 실제 지급 차이만 정합하고 수취를 임의 비용 credit으로 쓰지 않음. 원래 funding/종료/release 행 변경0·closed 전체 재합산/중복0 |
| D · 보호전용 정합/공통 gate | terminal/closed에서 뒤늦게 확인된 재고는 전략 재개 없이 실제 잔여의 protection debt/공통 감축으로 넘긴다. 원본/과거 자료 결손 시 신규 증가와 회계 확정을 보류하되 알려진 현재 재고 보호의 안전한 인계 경계를 정의한다 | kill/비활성/A→B 교체/optional frozen/기정산 보정 거부에서 원래 pin·R0 보존, 실제 잔여만 reduce-only 정리. 미래 수량/보호선의 과거 사용0, SL retreat0, 중복 감축0. 보호 takeover는 명시된 상태/효과 계약으로 구현하며 오류를 삼키는 catch-all 폴백0 |
| E · 단일 원장/장애·복구 인계 | 원본 선택·소비 cursor·회계 delta·보호 효과·registry 신원을 DecisionHash/원장에 함께 연결한다. 영속 전후의 확정/미확정 구간과 I44에 필요한 상태를 명시한다 | 중복/역순/충돌·writer lag/hard failure·부분 commit에 상태/chain/비용 일치. 기존 확정 효과 재실행0. 격리 원장 roundtrip과 genesis 재생을 먼저 인수하고 full-state/suffix는 I44에서 별도 대조 |
| F · readiness/첫 정상 거래 | A~E 및 참조 A/B 필수 선언의 실제 소비를 닫은 범위에 명시 기술 적격을 구현한다. 정상 warm-history의 지도/LSM→국면/카드/trigger→복수 후보 중재→승인→체결→관리→종료를 연결한다 | 선언/호환 적격, 결정별 PIT/입력 적격, 안전/공유 자본 승인, 연구 승격 상태를 구분. guard를 무조건 삭제하지 않음. 복원 주문/주입 캠페인 없이 새 거래 생성, 부분체결·A→B 교체·원래 A 관리·새 B 판단·최종 회계/원장 인수. 완료는 기능 연결 관문이며 ② 전체 인수가 아님 |

**후반 실행 순서와 완료 범위.** F 뒤 I44(full-state checkpoint+suffix 동치)→I34-b(공개 ingest→같은 Kernel/shadow·supervisor/inbox·bounded 저장)→I35(실제 snapshot/WS/명령 receipt의 desk)→I45/I46(패키지 교체·5 CORE_SYMBOLS 공유 계좌·실패 matrix)→I37(백업/복원·legacy authority zero·기존5일 soak)로 ②를 인수한다. 상태 계약이 고정된 read-model/복구 형식 설계는 앞서 진행할 수 있지만 동작 인수는 실제 생산자/원장 연결 뒤다. ①=R10 재현 실행/재개/원인 join+R11 비용/공유 계좌·통계/탐색 이력/holdout, 이후 R12에서 여러③을 반복 제작·비교·승격/교체한다. 지원 primitive 조합의 새 패키지마다 kernel/runtime/desk 수정이 필요하면 교체 틀은 미완이다. 새 primitive는 명시 계약 확장으로 다룬다.

**일정과 진행 관리.** 날짜를 임의 산정하지 않고 A~F와 후반 ID마다 실제 인계 결과로 순서를 갱신한다. 필수5일 soak 외 소요는 실제 구현/빌드/입력 처리량 확인 뒤 산정한다. 보고는 현재 ID·닫힌 계약·남은 경계·다음 인수 입력이며 기존70%를 이 전체 틀의 완료율로 사용하지 않는다. 이번 계획은 실행 중인 봇/킬/포지션 상태, 새 수익성 결과, 운영 기동·설치·FINAL 개봉·commit/push 권한을 주장하지 않는다.

2026-10-02 10:38 KST 시간별 재고·보호 사건 부분 인수, 보존 배분 보완 검증 중: v36/참조 A·B0.28.0의 시간별 재고·과거 보호·step 내림/dust·frozen 감축·지연 funding/closed delta는18target66222/14760b에서 통과했다. 과거97 사건을 현재98로 기록하던 결함72276/190ca1은 당시 판정 가격/version을 기록하도록 수정하고 실제 Kernel4target58852/a88e08로 현재98 보호 보존까지 인수했다. 이어 prefix 접기 후 cohort 감축 배분이 달라지는 결함62101/2cb61b(folded1/reference0)을 재현해 레이어 내부 누적 비례 감축의 올림/인접 prefix 차이로 보완했다. 기존 레이어 간 pro-rata/평균 원가·actual 수량은 보존한다. 최초 accounting3target89116/64107c 통과, 수량2종×보존3경계×scope3종·반복 감축/새 진입18사례로 강화했다. 최신4lib/18target clippy64984/f92b4a exit0, 최종 accounting/Kernel7target55548 빌드 중이다. 다음=기정산 funding 보정/보호전용 takeover→terminal 원본/도착·orphan/closed 증가→단일 원장/복구→전체 readiness/정상 신규 거래→상주/실제 desk/②→①→여러③. PACKAGE_PROGRAMS_UNBOUND 유지, I43/② 미완. 증거=`pipeline/results/session_20261002_i43_inventory_history.md`.
2026-10-02 09:03 KST 부분 인수·회귀1건 미해결: v35/참조 A·B0.27.0의 retained active native 원본→공통 booking/cursor→원래 승인/해제 grant 정산·actual 재고 보호를 연결했다. 56860/625927의 native 기장은 frozen 장애·열린/해제 예약·중복0·거부 step 불변을 통과했으나 package_binding38통과/1실패(activation_at_bar_close_keeps_fills_that_happened_before_the_command_boundary)다. 보호 시작분의 자료가 없는 복원 재고에 다음 분봉 새 체결을 합칠 때 inventory-history-required로 거부된다. 시간별 재고/과거 보호·funding을 다음 최우선으로 올렸으며 guard/기존 시험을 완화하지 않았다. 나머지7target1109dc 통과, 4lib/15target clippy e5ce17·production12경로 safety32055/38ecb0 PASS·54 compile unchanged/verify match·기존156파일 불변. test-only 명시 오류 수정 후 native41375/05a577 exit0(build1m03s). 그 뒤 종료 원본/도착·orphan/closed·단일 원장→전체 readiness/정상 신규 거래→I44/상주/실제 desk/②→①→여러③. I43/② 미완·PACKAGE_PROGRAMS_UNBOUND 유지. 증거=`pipeline/results/session_20261002_i43_native_booking.md`.

**2026-10-02 07:44 KST 계획 대조.** 목표와 기존 ID 순서는 유지한다. 이번은 현재 source와 기존 실행 증거의 읽기 전용 대조 및 계획 보완이다. 신규 거래·복구·상주 시험이나 운영 상태 실측이 아니다. `strategy_registry/selection.rs::require_entry_programs`는 현재도 무조건 거부하고, `recovery.rs`는 summary 검증+genesis 재생, `crypto-surface/src/lib.rs`는 골격, `ui/desk/package.json`은 mockup/preview 범위다. v34의 순수 늦은 체결 정산 인수를 runtime 연결 완료로 올리지 않는다. 즉시 구현 단위와 마감 조건은 아래 공통 기장 연결표를 따른다.

**07:44 당시 I43 구현 경계 — 이후 변경은 위 최신 커서 우선.** 당시 생산 경로는 `crypto-shadow::fills::evaluate_order_bar → kernel/protection.rs::apply_order_bars → campaign/booking.rs::book_stage_fill`이었다. 열린 예약의 `record_fill`을 호출하고 closed campaign을 거부하며, `effects/orders.rs::finalize_order`와 `booking.rs::cancel_campaign_orders`는 active order를 제거한다. finalize는 미진입 orphan campaign도 제거한다. 당시 runtime의 released 정산 호출 미발견은 v35의 공통 native consumer→booking 연결로 갱신됐다. terminal archive/도착·orphan/closed 처리는 여전히 아래 연결 대상이다. 새 raw receipt 입력이 임의 체결을 만들거나 원래 승인 없이 위험을 늘릴 수 있는 설계를 채택하지 않는다.

| 순서·기존 소유 경계 | 구현할 내용 | 해당 단위의 마감 조건 |
|---|---|---|
| 1 · shadow 생산자/runtime 원본 보존 | 기존 native fill 원본과 원래 주문·예약·campaign/package/recipe pin·layer/u(P)·발생/도착/available_at을 연결한다. 정상 체결과 지연 전달은 같은 검증·기장 소비자를 쓴다. 주문 제거 전에 원래 승인과 소비 prefix를 보존한다 | 실제 native 생산 원본만 채택. 다른 intent/owner·변조·목표 초과·future·없는 승인 거부. 동일 경제 payload 재전달은 상태와 무관하게 효과0. 발생 시각과 도착 시각을 섞지 않음 |
| 2 · booking/예약/ledger | 정상 경로는 기존 열린 예약 정산을 유지하고, 해제된 예약의 검증된 cumulative prefix는 기존 released-grant 정산에 연결한다. 제거된 orphan과 이미 closed campaign은 원래 신원을 기준으로 회계 정합한다 | ledger 재고·layer risk·budget·수수료가 일치. 원래 해제와 종료 사유 유지, 신규 승인·예약 재개0. closed 합산 손익/비용은 새 delta만 반영하고 재종료·전체 합계 중복0 |
| 3 · 보호/공통 effect gate | 새로 확인된 실제 재고를 protection debt와 기존 보호·감축 경로에 연결한다. terminal/closed 정합 재고는 전략의 새 진입으로 다루지 않는다 | 실제 재고만큼 보호·reduce-only 정리, kill/비활성/교체에서도 공통 감축 유지. SL no-retreat·중복 guard 보존. 늦게 확인한 수량이나 이후 보호선을 이전 시각의 판단에 사용하지 않음 |
| 4 · 단일 원장·재생/장애 | 원본 신원·소비 cursor·기장·보호/감축 효과를 같은 DecisionHash/원장에 연결한다. 쓰기 실패/미확정 queue와 이미 commit된 효과를 분리하고 I44 checkpoint 계약으로 인계한다 | source native3+5가 cancel 전/후·orphan·closed 경계에서 총8을 정확히1회 기장. 반복/역순/충돌·writer 실패·kill·A→B 교체를 격리 Kernel step과 원장으로 확인. 복원 fixture의 연결 인수와 정상 신규 승인·full-state/suffix 복구를 구분 |
| 5 · 저장/성능 인계 | 소비 대기 상태만 빠른 경로에서 조회하고 전체 종료 이력을 매 틱 순회·복제하지 않는다. 보존 자료는 기존 writer/store 계약에 귀속하며 활성 보존·GB 상한·워터마크·봉인/압축 정책을 명시한다 | 별도 executor/백그라운드 loop/틱별 전체 snapshot append0. 거래 증거 삭제0. I34-b에서 원본 전달·보관과 정상 지연/RSS/저장 상한을 실제 측정하고 아직 미인수인 부분을 공개 |

이 연결 뒤 필수 선언별 지원/호환/소비 근거와 결정별 PIT/필수 입력 적격을 분리한 readiness를 구현한다. 그다음 정상 warm-history의 실제 지도/LSM에서 신규 승인→체결→관리→종료/회계 전량 경로를 인수한다. 지원 primitive로 만든 패키지를 넣을 때 공통 kernel/runtime/desk를 다시 고쳐야 하는 경로가 남으면 교체 틀을 완료로 판정하지 않는다. 이미 닫은 계약을 반복 검수하는 데 머무르지 않고 다음 소비 경계와 인계 증거를 만든다.

**v35에서 확인한 다음 최우선 알고리즘 작업 — 시간별 재고와 종료 원본.** `ProtectionInput.inventory`는 미확정 과거 분봉을 판정할 때도 현재 수량 하나를 읽는다. `Kernel::step`은 funding을 native 기장보다 먼저 처리한다. 따라서 서로 다른 시각의 부분체결·과거 S3·이미 정산된 funding을 현재 재고만으로 합치지 않는다. 현재 history-required 거부는 오염 방지 경계이며 정상 연속 부분체결을 지원하는 완성 구현이 아니다. 이 거부로 전체 step이 멈출 수 있으므로 보호전용 takeover도 별도 인수한다.

| I43 다음 단위 | 구현·연결 대상 | 구체 인수와 인계 |
|---|---|---|
| 경제 시각별 재고 | 원래 승인 native 증가와 실제 reduce 체결을 경제 시각/도착 시각으로 구분해 누계·미확정 구간에 연결한다. 감축 요청은 재고를 바꾸지 않는다 | 시각 t1의3단위와 t2의5단위는 해당 시각부터만 존재. 현재 재고=증가 체결−실제 감축, 원본 반복은0. pin/승인/cursor 및 비용·예산 대사 유지 |
| 보호의 과거 수량·선 | 기존 stop line history와 함께 해당 분봉의 재고를 사용한다. S3 지연 판정·새 stop version·이미 감축된 잔여를 공통 보호 소비자에서 정합한다 | t2 수량/보호선을 t1 판정에 사용하지 않음. 현재 inventory보다 큰 감축0, 버전별 중복0, kill·frozen에서도 실제 잔여 보호. history-required를 제거하는 조건은 이 계약의 실제 통과 |
| 펀딩·종료 합계 | 정산 시각의 노출을 읽고 늦은 증거는 같은 원장에 delta로 반영한다. 기존 종료 집계는 새 변화분만 보정 | 펀딩 전/동시/후 체결의 정본 순서와 비용 일치, 같은 evidence 재전달 비용0. 최초 종료 사유·R0·해제 근거 유지, closed 재합산 중복0 |
| terminal 원본 전달 | finalize/cancel/orphan 제거 전에 원래 승인·order·package/recipe pin·소비 prefix를 기존 소유 store에 보존한다. 검증된 native 원본을 같은 consumer로 전달한다 | active/cancel/terminal/orphan/closed에서 총3+5 정확히8을 한 번 기장. 없는 승인·foreign·변조·초과 거부. closed 정합 재고는 전략 재개 없이 공통 보호·감축 |
| 실패·복구·자원 | 원본·재고 이력·보호/펀딩 delta·cursor를 DecisionHash/단일 원장과 I44 full-state에 연결한다. 조회는 미소비/미확정 범위로 제한한다 | 오류 step의 상태/chain 불변, writer 실패 뒤 미확정 효과 재사용0. checkpoint+suffix가 genesis와 같음. 원장 증거 보존·저장 상한/워터마크·지연/RSS는 I34-b에서 측정 |

이 단위들의 경계 시험은 운영 저장소 복사/기동 없이 격리 native producer와 Kernel로 먼저 인수한다. 종료 원본의 보존 형식·보존 기간·상한은 기존 저장 계약에 귀속시키고 별도 raw executor/상주 loop를 만들지 않는다. 정상 신규 승인과 실제 상주·데스크 인수는 뒤 관문으로 유지한다.

**현재 늦은 체결 정산 인수(2026-10-02 07:16 KST).** v34/참조 A·B0.26.0의 native receipt3+5단위가 취소 terminal 뒤 정확히1회 채택되고, 동일 receipt/late annotation/과거 receipt의 FILLED 뒤 재전달은 no-op, 신원 충돌/foreign은 명시 거부임을 인수했다. 기존 예약 신원은 원래 intent/target 수량·체결 누계·최초 release를 보존한다. closed grant cumulative 정산은 새 risk만 반영하고 닫힌 stage/최초 release/R0/미사용 budget을 다시 열지 않는다. budget/debt 및 실제 CampaignLedger의 늦은 체결 뒤 BuildRiskFilled 대사 실패→새 정산 뒤 항등식 일치·반복 정산0을 확인했다. 최종 runtime6/campaign3/shadow4/scenario3의16target1335/69d70c exit0(build10m18s/package_binding39·31.59s), 4lib/16target clippy16682/523d3f exit0(10.57s), 추가 accounting_identity93973/ed29cb exit0·해당 clippy5cf4c7 exit0. production7경로 safety51435/598f97 PASS·소유21Rust fmt 통과. fresh CLI64159/45b103·compile4819e7 50unchanged/2written·verifyd29ee8 52match·과거150파일 SHA256/크기 변경0. 순수 producer/reducer/budget/debt/ledger 계약 인수이며 runtime 전달·실제 포지션 보호/원장·복구 인수가 아니다. 다음은 원본/원래 order·pin·발생/도착 시각·u(P) 보존→terminal/orphan/closed 캠페인의 실제 기장/보호/정리→단일 원장·중복/재생/장애 정합이다. 그 뒤 전체 readiness→정상 첫 거래→I44/상주/desk/②→①→여러③. PACKAGE_PROGRAMS_UNBOUND와 I43/②/목표 미완 유지. 증거=`pipeline/results/session_20261002_i43_late_settlement.md`.

**늦은 체결 정산 구현·최종 검증 중(2026-10-02 06:56 KST).** native producer의 실제3단위 receipt 반복이6단위로 증가하고 FILLED 뒤 재전달이 AlreadyFilled로 실패하는 결함을47571/ba27cd exit1로 재현했다. 원래 주문/봉 마감 신원의 동일 receipt는 late annotation과 terminal 상태에 관계없이 no-op, 내용 변경/foreign은 명시 거부하도록 보완했다. CampaignBudget은 기존 예약 신원당 원래 승인 intent/수량·체결 누계·최초 release를 보존하고 검증된 cumulative prefix의 새 risk만 정산한다. 닫힌 stage·최초 release·R0·outstanding/미사용 예산은 재개하지 않는다. shadow4target60269 및 budget/native/debt79223의1차 인수는 통과했다. native fixture의 u(P)/E를 원래 주문과 맞춘 최종 입력 및 v34/참조 A·B0.26.0·선택 회귀/불변 자산 검증은 진행 중이다. 현재는 순수 reducer/정산 인수이며 runtime receipt 전달·실제 캠페인 회계/보호·원장/복구 인수가 아니다. 다음=내부 원본/원래 pin·발생/도착 시각 보존→terminal/orphan/closed 정합→기존 booking/보호·단일 원장·재생→필수 선언 readiness→정상 첫 거래. PACKAGE_PROGRAMS_UNBOUND와 I43/②/전체 목표 미완 유지. 증거=`pipeline/results/session_20261002_i43_late_settlement.md`.

**최종 인수 갱신(2026-10-02 06:28 KST).** 아래 06:11 인수 뒤 thin restore의 상태·chain·미commit queue 손실 경계를 추가 보완했다. hard failure 인스턴스는 복원 입력을 반영하지 않으며 verified recovery의 새 Kernel이 필요하다. 빈 주문/캠페인·genesis chain·None 시각을 전달해 기존 state/committed chain/queue report와 실패 latch 보존을 검증했다. 최종 runtime6target29769/88562f exit0(build11m58s/package_binding39·28.69s), clippy9b7602 exit0(6.81s), production4+새시험 safety41933/d14039 PASS·fmt15경로 ea534f exit0. scenario3target24820/ebad66·clippy2cb6e1 이후 해당 source 변경0. fresh CLI ce3141 exit0·compile f11176 50unchanged·verify878cbc 50match, 과거144파일 및 새6파일 크기/SHA256 변경0. 아래 작업2는 실제 finalize_order/booking 경계를 바탕으로 원래 주문·예약 정산/제거된 campaign·내부 체결 원본 보존을 구체화했다. 정상 신규 승인·지연 중 신규 위험·full-state/suffix·상주 takeover·post-terminal 새 체결은 미인수다. 다음 순서와 PACKAGE_PROGRAMS_UNBOUND/I43·② 미완을 유지한다. 증거=`pipeline/results/session_20261002_i43_ledger_failure.md`.

**현재 원장 실패 경계 인수(2026-10-02 06:11 KST).** v32 실제 H6 revision write failure 뒤 sink만 바꾸자8개 기록을 반환하고 관리 revision2에 남는 결함을 actual66971/420baf exit1로 재현했다. v33/참조 A·B0.25.0은 hard writer failure를 instance에 고정하고 next step/submit/checkpoint와 sink 교체/thin restore 재사용을 차단한다. partial commit/미commit queue를 보존하고 report를 갱신하며 verified recovery의 새 Kernel을 사용한다. 최종 runtime6target34954/54d50e exit0(build7m15s/package_binding39·29.04s), scenario3target24820/ebad66 exit0(build1m33s), 각 clippy0199c4/2cb6e1 exit0·production3+새시험 safety33778/2ff4db PASS·fmt14경로 exit0. 실제 revision failure·실제 checkpoint pointer failure의 state/chain/원래 예약 보존, 일시P2 지연 중 보호/예약 유지→단일 revision/취소 flush를 인수했다. fresh CLI48074/3db2f3 exit0·50 bundle match·과거144파일 크기/SHA256 변경0. 정상 신규 승인/지연 중 신규 위험·full-state/suffix/상주 보호전용 takeover·post-terminal 새 체결은 별도 인수다. 다음=post-terminal 새 체결 내부 정합·revision 결정/지연 중 신규 적격 잔여→전체 선언 readiness→정상 첫 거래→I44/상주/desk/전체②→①→여러③. PACKAGE_PROGRAMS_UNBOUND와 I43/② 미완 유지. 증거=`pipeline/results/session_20261002_i43_ledger_failure.md`.

**현재 취소 경계 인수(2026-10-02 05:34 KST).** 기존 actual revision 시험에 H6 직전 승인 CONVICTION 주문을 복원해 REPLAN의 미체결0.1BTC와 PROMOTE+REPLAN의 부분체결0.04/목표0.1BTC를 인수했다. H6의 CANCEL_PENDING 동안 정확한 예약·booked/target·원래 pin·재고·R_filled·보호 debt를 유지하고 H6+1m terminal에서 잔여 예약만 해제한다. 기존 체결분 재기장0·terminal 기록1회, 실제 SQLite의 revision P2/취소 P1 roundtrip을 확인했다. 최종 actual20059/0c6239 exit0(build2m43s·19.37s), clippy2c9b32 exit0(2.42s), 변경 시험 safety79104/5a3a33 PASS·fmt check exit0, v32의48버전144파일 크기/SHA256 변경0. 부분체결분은 복원 상태이며 취소 후 새로 도착한 체결 인수가 아니다. 다음은 원장 hard failure/지연과 확정 경계→사후 늦은 체결의 내부 shadow 생산·보존·합류/보호→필수 선언 readiness→정상 첫 거래다. 전체 I43/②는 미완이고 PACKAGE_PROGRAMS_UNBOUND 유지.

**검증 마감·계획 보완(2026-10-02 05:15 KST).** 아래 v32 실제 revision 연결 인수 뒤 관련 runtime/scenario/campaign/shadow 회귀와 clippy를 마감했다. writer의 expect를 명시 오류 반환으로 바꾼 최종 source에서 book_changes68343/5fbbb5 exit0(2계약), actual PROMOTE/REPLAN62632/fae2d3 exit0(세 입력·21.08s), fresh CLI c2e2a1 exit0 및48 bundle compile/verify exit0을 재확인했다. 생산18경로 safety16048/99d781 PASS·소유 Rust21경로 fmt check exit0. 첫 실행 묶음과 단계별 인계는 아래를 따른다. 취소 중 체결/원장 실패 통합, 필수 선언 readiness, 정상 신규 거래·I43/② 전체는 열린 상태다. 모든 실행 결과·검증 범위는 기존 revision 세션 결과에 보존한다.

**현재 revision 연결 인수(2026-10-02 04:47 KST).** v32/참조 A·B0.24.0 actual23982/f96a17 exit0(build7m00s·동작19.47s). 정상 T1/T2의 REPLAN, native D1/H4 정렬에 따른 PROMOTE+REPLAN 한 요청/한 revision, campaign 현재 관리 revision, 원래 entry pin·기하·E/R0 보존과 P2 기록을 확인했다. BLUE_SKY 확정 leg 결손은 명시 거부·기존 목표 유지·증가 차단/보호 지속으로 인수했다. PROMOTE 요청의 ε 시점을 ACCEPT current view로 맞추고 strict writer/no-retreat를 유지했다. 합성 이력·주입 지도/진입 정렬·승인 주문 복원 범위이며 정상 신규 승인 증거가 아니다. fresh CLI5896b3 exit0·compile c67062 exit0·verify afdda8 48match·과거138파일 byte/SHA256 변경0(99f3cb). 관련 회귀/clippy의 최종 결과는 세션 기록을 따른다. 다음은 취소 중 부분/late fill·예약/보호·원장 실패→필수 선언 전체 적격/readiness→정상 생산자/중재·첫 전체 거래다. I43/② 전체는 미완이며 PACKAGE_PROGRAMS_UNBOUND 유지. 증거=`pipeline/results/session_20261002_i43_scenario_revision.md`.

**직전 실패 커서(2026-10-02 04:03 KST 이력).** v31/참조 A·B0.23.0에 기존 공통 PROMOTE/REPLAN 요청 API→ScenarioBook 단일 writer→campaign의 별도 관리 revision→원장 payload 경로를 반영했다. fresh CLI 빌드·46 bundle match·과거132파일 크기/SHA256 불변을 확인했다. 그러나 실제 커널 REPLAN 시험83285/47d9c1은 exit1이다. `receipts=[] refusals=[]`로 요청 생성에 도달하지 않았으며 원인은 아직 확정하지 않았다. 단일 writer의 이전 순수 동작 통과와 실제 커널 연결 인수를 구분한다. 현재 변경은 인수 전이고 I43/②는 미완, PACKAGE_PROGRAMS_UNBOUND는 유지한다. 아래 03:09의 직접 변경/미연결 설명은 수정 전 이력이다. 최신 실행 증거=`pipeline/results/session_20261002_i43_scenario_revision.md`.

**바로 진행할 순서와 마감 조건.** 기존 표의 revision 1~5와 전체 실행 큐를 아래 현재 상태에 맞춰 수행한다. 정상 신규 거래가 없는 상태에서 복구·상주·화면을 먼저 완료로 올리지 않는다.

**대표님 요청에 따른 실행 묶음 구체화(2026-10-02).** 최우선 산출물은 전략 교체가 가능한 ② 환경이다. 참조 A/B는 이 환경의 인수 재료로 사용한다. 현재 지원 primitive를 조합한 새 패키지는 kernel/runtime/desk 수정 없이 넣고 뺄 수 있어야 하며, 새 primitive는 명시적인 계약 확장으로 다룬다. 패키지가 국면·시나리오·진입·진입 후 관리의 의미를 소유하고 공통 커널은 안전·계좌·집행·복구를 소유한다.

먼저 다음 세 묶음을 순서대로 닫는다. 첫째, 실제 revision 변경과 증가 주문 취소를 연결해 `cancel 요청 → 부분체결/late fill → terminal`을 재현한다. 각 시점의 원래 주문 pin, 체결 ID/수량, 미체결 잔량, 예약, 실제 재고, 보호 수량을 같은 원장으로 대사한다. 원장 쓰기 실패와 중복 입력도 포함하며, 확정되지 않은 변경으로 신규 위험을 늘리지 않는지 확인한다. 둘째, 참조 A/B의 필수 선언마다 생산자·보존·판단 소비·효과를 확인하고 지원/호환/필수 입력/시점 적격을 분리한 readiness를 만든다. `require_entry_programs`의 무조건 거부를 임의 삭제하지 않고 완전한 소비 근거로 대체한다. 셋째, 정상 이력의 실제 map/LSM에서 신규 카드와 주문을 생성해 진입 승인부터 청산까지 한 거래 전체를 인수한다. 여러 package/recipe의 선택과 탈락 사유를 함께 기록한다.

이 세 묶음의 마감 재료는 기존 세션 결과에 남기는 선언별 적격표, 시간순 주문/예약/보호 대사, 정상 거래 전량 원장과 선택·거부 사유다. 주문 복원·지도 주입 시험은 그 범위로 유지한다. 이 마감 뒤 full-state 복구, 상주/저장, 실제 desk, 교체/공유 계좌/장애, 5일 인수를 이어가며 각 단계의 입력·기대 결과·다음 단계 인계는 아래 표를 따른다. ① 연구와 여러 ③ 제작의 완료 조건도 같은 표에 유지한다.

| 우선·기존 ID | 현재 부족점과 구체 작업 | 다음 단계로 넘길 증거 |
|---|---|---|
| 1 · I43 revision 연결 마감 | actual REPLAN/PROMOTE+REPLAN 및 관리 revision/P2·취소 인수에 이어 v33 hard writer/checkpoint failure의 재사용 차단과 일시 지연의 단일 flush를 닫았다. 다음은 결정 재평가 순서, 다른 마감/뷰 변경·거부 후 정합과 지연 중 신규 위험 적격을 주문 상태와 함께 인수한다 | 확정 기록 전 신규 위험0, 반복 적용/무한 재평가0. hard failure는 sink 교체/thin restore로 풀지 않음. 원래 entry pin·기하·E/R0와 strict writer/no-retreat 보존. 복원 주문 증거와 정상 신규 승인/전체 복구를 구분 |
| 2 · I43 취소·늦은 체결 | actual revision 이후 미체결/부분체결 복원 주문의 CANCEL_PENDING→terminal·예약/재고/보호·P1/P2 및 v34 native reducer/해제 grant·debt·ledger 대사의 순수 인수는 닫았다. 다음은 내부 shadow가 만든 체결 원본의 발생/도착 시각·불변 신원·중복 cursor를 보존하고 terminal 이후 기존 booking/보호로 합류시킨다. 현재 finalize_order는 주문 제거·예약 해제와 미진입 orphan campaign 제거를 수행하므로 원래 order/pin·예약 정산 근거의 보존부터 연결한다. 기존 record_late_fill은 shadow 순수 함수이며 runtime source에서 호출이 확인되지 않았다. 결정 중 취소 경쟁도 인수한다. 외부 주문/서명 adapter를 추가하지 않는다 | terminal 전 예약 유지, post-terminal 새 체결은 원래 pin·수량 상한으로 정확히1회 기장하며 해제된 예약/제거된 campaign도 정합. 실제 fill 누락/중복0·재고와 보호 수량 일치, 반복 도착/복구 뒤 중복 효과0. 취소 기록과 체결 원본을 덮어쓰지 않음. 복원 snapshot 인수를 새 체결 인수로 전용하지 않음. revision/ledger 실패 시 확정 전 신규 위험0, 요청 거부에도 공통 보호·감축 유지 |
| 3 · I42/I43 적격 명세 | 조건뿐 아니라 setup/feed/stage/zone/when/axes/limit/policy delta/TP 등 참조 패키지의 필수 선언을 producer→retained/store→frame→program→common action/effect까지 대조한다. 미지원·입력 결손·Unknown을 구체 사유로 구분한다 | 각 필수 선언의 실제 source ref/available_at/expiry/sequence/reset/consume와 허용·거부 사례. 원래 owner 소비·필수 입력·호환 검증을 바탕으로 명시 readiness 구현. 무조건 차단을 삭제하는 것으로 대체하지 않음 |
| 4 · I41/I42/I43/I45 첫 거래·중재 | 충분한 정상 warm-history와 실제 지도/추세/LSM에서 A/B·복수 recipe 경합을 만든다. 적격 패키지의 신규 승인부터 관리·청산까지 연결한다 | 국면→카드→trigger→risk→신규 주문→fill→manage→exit/회계의 전량 원장, 선택·탈락 사유 결정론. 복원 주문/주입 지도 시험을 정상 신규 승인으로 대체하지 않음 |
| 5 · I44 복구 | 위에서 확정한 registry/pin·지도/LSM/book/revision·campaign/layers·주문/예약·보호·authority·멱등/정산 cursor를 일관된 full-state checkpoint로 봉인한다 | 전체 재생과 checkpoint+suffix의 상태/hash/회계/보호 일치. 효과 전후 중단·손상·비호환에서 중복 효과0·정합 전 신규0 |
| 6 · I34-b 상주·저장 | 공개 입력→barrier/capability→같은 Kernel→shadow ledger→projection을 연결한다. boot reconciliation·supervisor/inbox·지연/끊김·저장 워터마크·봉인/압축·command index를 연결한다 | replay와 동일 입력/명령 결과, 기존 지연/RSS/저장 상한 실측. 입력·디스크·writer 장애에서 증가 차단/보호 지속. 실제 상주 기동은 별도 명시 권한 아래 실행 |
| 7 · I35/I45/I46 실제 데스크·교체 | 실제 readmodel snapshot/WS delta와 Svelte 화면·감사되는 명령 ingress 연결. A 비활성/B 활성·롤백 중 기존 A 관리, 부분체결, 5심볼 공유 자본·펀딩/mark/gap/장애 인수 | 화면과 원장/projection 일치·재연결 정합·명령 성공/거부/중복 receipt. 별도 전략 executor0, 계좌/비용/보호 항등식·교체/장애 기대 결과 충족 |
| 8 · I37 ② 완료 | 기존 failure matrix·백업 복원·정본5일 soak·저장 plateau/retention debt·legacy authority zero를 통합 인수한다 | package→전체 거래 수명→복구→실제 desk 전량 연결 및 기존 안전/성능/저장 기준 충족 시에만 PLATFORM_SHADOW_COMPLETE |
| 9 · R10/R11 ① 완료 | 같은 Rust 커널의 manifest/실행/재개/실패·사유 진단과 비용/공유 계좌/통계/cohort/절제 분석을 연결한다. Parquet 열 계산·일괄 처리 사용 | 동일 신원 재현·변경 신원 재사용 거부·사건/pin/revision join·비용/회계/분석 정합. 경제성 미달과 연구 환경 결함을 구분 |
| 10 · R12 여러③ | 전체 패키지 템플릿→선언→compile→기술 검증→연구/validation→동결/holdout·경제성→승격/registry 활성의 제작 흐름을 연결한다 | 지원 primitive 조합의 새 패키지를 kernel/runtime/desk 수정 없이 제작·등록·비교·교체. 불변 버전·탐색 계보·holdout 잠금 보존 |

복구 스키마와 desk 계약 설계는 앞선 상태 계약을 읽으며 준비할 수 있다. 최종 인수는 위 선행 증거 뒤다. 고정 종료일/전체 완료율은 실제 구현량·처리율 확인 전 미확정이며 필수5일 soak와 구분한다. 이미 인수한 first-fill·사건 보존·TP/runner 계약은 재작성하지 않고 관련 변경에 필요한 회귀만 수행한다.

**직전 통과한 TP 선언 관리 소비 인수(2026-10-02 02:48 KST).** v30/참조 A·B0.22.0에서 원래 entry owner의 take_profit_events를 관리 평가에 연결했다. 공통 의무 TOUCH·T1_NEAR_REJECT·REJECT·BREAK_FAIL의 누락 및 ACCEPT 추가는 구체 비호환 사유와 선택 행동 DENIED로 기록하며 공통 보호·감축은 계속한다. 관리 receipt v3는 exact owner와 TP 사건을 보존한다. 실제 A/B 각각 WITH/NEUTRAL/AGAINST의 0.2BTC 재고→0.08/0.12/0.2BTC TACTICAL 체결·잔량·손익/비용·reduce-only·중복0·P2 roundtrip과 비호환5형/A·B의 의무 감축을 확인했다. 연속 보호 입력에서는 남은 runner의 실제 보호 체결·단일 종료·원래 pin 보존도 인수했다. 선택11target42250 exit0(build8m12s/package_binding35건·75.35s), 후속 강화actual2시험49180 exit0(build2m34s/0.27s), clippy86654 exit0(14.00s)·production6경로 manual safety PASS. fresh CLI compile42 unchanged/2 written·verify44 match, 과거126파일 byte/SHA256 변경0. 보호 시작분이 빠진 추가 fixture는 backlog가 대기하는 계약을 확인해 입력을 정정했고 생산 코드는 바꾸지 않았다. 복원된 보호 재고의 공통 TP 계약 인수이며 정상 신규 거래·필수 선언 전체 적격·durable revision/late fill·readiness·② 전체 인수는 아니다. PACKAGE_PROGRAMS_UNBOUND 유지. 증거=`pipeline/results/session_20261002_i43_take_profit_contract.md`.

**수정 전 revision 작업의 경계(2026-10-02 03:09 KST 정적 확인 이력).** 현재 `manage/advance.rs::apply_promote`는 alignment와 promotions를 변경하며 from/to revision이 같고, `apply_replan`은 campaign target을 직접 변경한다. 같은 파일의 domain Campaign 구성도 current_management_scenario_revision에 원래 entry pin revision을 넣는다. `kernel/mod.rs`의 ⑧에는 요청 입력/재실행 소비가 아직 없다고 기록되어 있다. domain에 있는 ScenarioChangeRequest·ScenarioRevision·current_management_scenario_revision 계약을 실제 producer→scenario writer→원장→campaign 소비로 연결한다. 기존 entry pin·E/R0를 덮어쓰지 않으며 취소/late fill·terminal 예약 해제·보호 수량과 함께 인수한다. 필수 선언 전체 지원/입력 적격과 정상 생산자 인수도 열린 큐로 유지한다.

| I43 revision 세부 순서 | 변경할 소유 경계 | 구체 완료 조건 |
|---|---|---|
| 1 · 제안과 현재 revision 분리 | campaign 관리가 기존 닫힌 action/PolicyDelta로 요청을 만들고 runtime이 전달. entry_card_pin은 고정하고 관리 revision은 실제 확정 기록으로만 변경 | PROMOTE/REPLAN의 적격·거부 입력에서 요청/사유/현재 revision을 확인. 관리가 독자적으로 ScenarioRevision을 생성하거나 원래 E/R0·entry recipe/package pin을 수정하지 않음 |
| 2 · scenario 단일 writer | ScenarioBook의 실제 카드·revision·지도/사건 시각을 검증하고 확정 revision을 산출. target 변경 때 카드 target·gate·target_plan의 정합 확인 | 정상 카드에서 from→to의 단일 증가·원인 추적. 다른 owner/카드·stale revision·future·중복·결손 요청은 구체 사유로 거부. 원래 진입 기하 보존 |
| 3 · 한 결정의 순서와 내구성 | kernel ⑧/⑨의 요청 생성·최대 1회 재평가·관리/신규 증가 적용 순서를 정본에 맞게 확정. revision과 캠페인 반영을 ledger/DecisionHash에 연결 | PROMOTE와 REPLAN이 같은 결정에 필요한 경우의 결과를 명시. 중복 적용·무한 재평가 없음, 모호한 순서는 기존 ORDER_AMBIGUOUS. 원장 기록 실패 후 확정되지 않은 revision으로 신규 증가하지 않음 |
| 4 · 취소 중 체결/예약/보호 | 영향받는 증가 주문은 기존 cancel handshake를 사용. 실제 fill은 원래 주문/핀으로 회계에 반영하고 terminal에서 예약 해제 | cancel 요청→partial fill→late fill→terminal을 재현. 체결 누락/중복·예약 조기 해제 0, 실제 재고와 보호 수량 일치. 선택 행동 거부 중에도 공통 보호·감축 지속 |
| 5 · 실제 소비 증거 | 실제 book 생산 카드에서 요청→확정 revision→campaign current revision→효과/원장까지 연결. projection 스키마에 원래 entry와 관리 revision을 구분 | 주입 카드/복원 재고 시험은 해당 범위로 표기. 실제 desk 표시는 I35, full-state/suffix 복구는 I44에서 별도 인수. helper/API 존재나 필드 복사만으로 I43 완료하지 않음 |

**현재 실제 사건 보존 경계 인수(2026-10-02 01:37 KST).** v29/참조 A·B0.21.0에서 다른 track의 새 사건 수에 따라 6일 경계를 지난 TOUCH가 계속 조회되는 실제 결함을 보완했다. private 논리 시작 index와 기존 일괄 물리 정리로 reader 경계를 분리한다. actual 경계 직전/정각 유지·직후 제외, 빈 입력 만료·같은 track의 아직 유효한 사건·회복 입력의 새 사건/old 부활0을 확인했다. 선택11target의 실행 결과를 분리 수거했다: arch/CLI·kernel_reuse 및 기존 package_binding32 회귀 통과, 시험 기대 보정 뒤 actual native2(40695) exit0(build3m46s/11.00s), 나머지6target95117 exit0(build6.04s). clippy3791 exit0(11.75s)·production3경로 manual safety PASS. fresh CLI compile40 unchanged/2 written·verify42 match, 과거120파일 byte/SHA256 변경0. synthetic warm-history/지도·국면 fixture의 실제 native producer→retained→reader 인수이며, first-fill 소비의 전체 결손/정상 신규 거래·full-state 복구·상주/desk 인수는 아니다. 다음은 필수 선언 소비/적격표→TP/runner→revision/late fill→정상 신규 거래/readiness. PACKAGE_PROGRAMS_UNBOUND 유지. 증거=`pipeline/results/session_20261002_i43_event_retention.md`.

**직전 first-fill HELD 인수(2026-10-02 00:49 KST).** v28/참조 A·B0.20.0에서 actual H2 TESTING RB 카드→승인 SCOUT 복원→H3 HELD first-fill의 dead=false/Hard UNKNOWN 실패를 보완했다. 확정 same-close L06·정확한 pin/track/view/STF/episode/Touch·actual 봉/available_at·native band·정본 pinned HELD shape를 검증해 기존 SC-CORE reader와 common R4→R5를 재사용한다. 실제 Hard TRUE·원래 핀/Touch·보호 재무장→전량 reduce-only THESIS{PAIR_HELD} 요청→단일 종료/재고·대기0을 확인했다. 최종11target actual Cargo57651 exit0(build0.89s/package_binding31건·12.52s), clippy19444 exit0(13.68s)·production5경로 safety33690 PASS. 준비45064 exit0(10m07s)는 동작 증거로 세지 않았다. fresh CLI compile38 unchanged/2 written·verify40 match, 과거114파일 byte/SHA256 변경0. A/B 조건26행의 producer→retained/frame→consumer 정적 대응표를 기록했다. same-close HELD의 required TOUCH 결손은 pure Missing/Unknown으로 유지하며 이를 실제6일 retention 인수로 표시하지 않는다. synthetic history·지도/국면 주입·승인 주문 복원 범위이며 정상 신규 승인 인수는 아니다. 실제 보존 구간 결손/필수 선언 적격표·TP/runner·revision/late fill·정상 신규 거래/readiness 및 전체 I43/②는 남는다. PACKAGE_PROGRAMS_UNBOUND 유지. 증거=`pipeline/results/session_20261002_i43_first_fill_held.md`.

**v20 STF 수명 연결의 인계.** 분 사이 STF 근거를 actual close에서만 생성하는 캠페인별 bounded cache와 NextStfClose validity에 연결했다. 공통/패키지는 한 pullback producer 결과를 재사용하고 M15와 STF를 구분한다. engine v20·A/B 0.12.0의 최종 관련 10 target 회귀/clippy/safety·fresh CLI 24 bundle 검증·이전 66자산 불변 대사 통과. actual 높은 저점 swing/pullback의 다음 분 유지·다음 마감/누락 만료도 확인했다. 전체 I43 인수 green이 아니다. 다음 source 지원표에서는 FINALIZED 목록의 hole을 건너뛴 k_trail 확인 창과 실제 first-fill 공급/RETEST를 대조한다. 구역 작업은 원래 owner의 PYRAMID 폭을 common offset/cap과 min으로 적용하고 max_pyramid_adds 소비를 닫는다. 별도 가격/승인/effect 경로를 만들지 않는다. 구체 입력/범위 = `pipeline/results/session_20261001_i43_stf_proof_lifetime.md`. 이후 TP/runner·revision·정상 신규 거래 및 ②→①→여러 ③ 전체 순서를 유지한다.

**목표.** ②는 전체 전략패키지를 교체하며 paper-shadow 거래 수명을 실행·관측·복구하는 환경과 실제 데스크다. ①은 같은 커널로 패키지를 연구하는 환경, ③은 국면·시나리오·진입·진입 후 관리를 묶은 불변 버전 패키지다. ②를 먼저 인수하고 ①을 완성한 뒤 여러 ③을 만든다. 플랫폼 검증용 A/B는 지금 사용하되 다수 전략 탐색을 선행 작업으로 만들지 않는다. 아래는 기존 ID의 현재 실행 큐이며 새 backlog/합격선이 아니다. 이전 시각의 계획은 이력이다.

**직전 사실·검증 경계(22:28).** v26/참조 A·B0.18.0에서 실제 첫 체결과 CLOSE_BREAK가 같은 마감인 초기 위험의 UNKNOWN 실패를 보완했다. 일반 post-fill swing/hard/pullback 시점 제한과 Hard UNKNOWN은 유지한다. 관련10target clippy/manual safety 통과, scenario65054 관리12건 exit0(build54.63s), 나머지9target23612 exit0(build1.56s/package_binding29건·25.63s). actual 초기 위험 Add TRUE/추가 거부·reduce-only 보호·보유/exit0 및 기존 TOUCH/RETEST/runner·L14/BreakVoid·STF/GAP·owner/교체 회귀를 확인했다. fresh CLI36 bundle/과거102파일 불변 통과. L14/보존 결손의 first-fill·필수 선언 지원표·TP/runner·revision/late fill·정상 신규 거래/readiness·전체 I43/②는 남는다. PACKAGE_PROGRAMS_UNBOUND 유지. 증거=`pipeline/results/session_20261001_i43_first_fill_risk.md`. full-state/suffix·상주/실제 desk/공유 계좌/soak와 연구·여러 패키지 제작은 뒤 인수다.

**교체 가능한 틀의 소유 경계.** 패키지는 적용 국면·시나리오 생성/무효화·진입 단계/조건·진입 후 추가/익절/러너/보호/승격/재계획 조건을 한 버전으로 소유한다. 공통 커널은 입력 시점·조건 평가·중재·안전/자본 승인·shadow 효과·회계·복구를 소유하고 데스크는 기록된 상태와 사유를 표시한다. 지원 primitive 조합 안의 새 패키지는 runtime/desk 코드 수정 없이 등록·비교·교체되어야 한다. 새 primitive는 명시적인 커널 호환 확장이다. 패키지 교체의 기본 동작은 새 판단부터 적용하고 기존 캠페인은 원래 핀을 유지하는 것이다. 비활성/교체 때 증가 대기 주문과 예약은 terminal까지 정합시키며 기존 재고의 보호·감축은 계속한다.

**2026-10-02 01:06 KST 계획 재검수 — 현재 부족점과 완료 경계.** 이번 요청은 계획 수립이다. 현재 소스와 이전 구현 세션의 실행 기록을 대조했으며 이번에 새 매매 테스트·운영 실측을 수행한 것은 아니다. 아래 부족점은 확인한 경로에 한정한다. v28의 first-fill 보완을 다시 미완으로 돌리지 않고, 격리 부품 인수와 전체 정상 거래 인수를 구분한다.

| 영역·근거 | 현재 확보한 것 | 부족점과 계획상 처리 |
|---|---|---|
| 패키지 신원·등록 · `strategy_registry/{admission,selection}.rs`, `bundle/` | 내용/IR·engine/primitive/common policy 호환 검사, 활성 priority·generation, 원래 package pin 조회 | `require_entry_programs`는 아직 무조건 PACKAGE_PROGRAMS_UNBOUND를 반환한다. 등록 가능과 실행 적격은 별개다. 필수 선언의 실제 소비/입력 적격을 검증하는 판정으로 교체하고 미지원·결손·비호환 사유를 기록해야 한다 |
| 진입·관리 · `kernel/campaign/{entry/package,manage/package,manage/thesis}.rs`와 v28 결과 | 국면/카드/조건/단계/owner 및 관리 축의 부분 소비, 실제 same-close first-fill TOUCH/CLOSE_BREAK/L14/HELD 격리 인수 | 정상 warm-history의 생산자가 만든 카드에서 신규 승인→체결→관리→종료까지의 전체 인수가 남는다. 주입 지도/국면이나 승인 주문 복원은 이 증거를 대신하지 않는다 |
| 사건 보존 · `kernel/{symbol,feed}.rs`, `bundle/conditions.rs` | v29에서6일 논리 만료/일괄 물리 정리를 분리하고 actual 경계·공백/회복·동일 track 유효 사건 보존을 인수 | native producer→retained→reader 보존 경계는 닫았다. first-fill/복구 소비의 필수 선행 결손과 나머지 선언 적격은 각 소비 계약으로 대조한다. 기존 campaign의 검증된 근거 보존과 신규 seed 조회를 섞지 않는다 |
| 익절·러너 · `recipe/package.rs`→`bundle/recipe_ir.rs`→`bundle/take_profit.rs`→runtime/campaign 관리 | v30에서 exact owner의 공통 TP 계약 소비/비호환 거부를 관리 평가·receipt v3에 연결. A/B의 세 정렬 실제 TACTICAL·잔량·비용/손익·P2와 잔여 runner 보호 종료를 격리 인수 | 복원 inventory 범위다. 공통 runner_fraction 소유는 유지하며 임의 TP 변형/전체 신규 거래 인수로 표시하지 않는다. 필수 선언 전체 적격·revision/late fill·정상 producer/명시 readiness는 남는다 |
| revision·주문 정합 · I43 | 요청·카드/주문/캠페인 pin 관련 기존 경계 | PROMOTE/REPLAN의 durable revision과 취소 중 부분체결/late fill, 예약 해제·보호 재무장의 전체 연결 인수는 남는다. terminal 이전 예약 조기 해제와 실제 체결 누락/중복이 없어야 한다 |
| 복구 · `recovery.rs` | 원장 해시/신원 검사와 summary 체크포인트, genesis Tape 재실행 복구 | full-state checkpoint에서 suffix만 재생하는 I44를 완성해야 한다. 기존 genesis 재생을 증분 복구 완료로 재표시하지 않는다 |
| 상주·실제 데스크 · `live/`, `crypto-surface/src/lib.rs`, `ui/desk/package.json` | 공개 ingest/기록 부품, surface 골격, Vite mockup/계획·저장 미리보기 | I34-b의 상주 Kernel/shadow·supervisor/inbox·저장 인수와 I35의 실제 projection/snapshot/WS/Svelte 화면이 남는다. 미리보기 파일은 거래 데스크 인수 증거가 아니다 |
| 연구·패키지 제작 · `python/src/crypto_research/`, R10~R12 | 재생·통계·진단의 기존 부품 | 실행 manifest/재개/사건 join·공유 계좌 비용 평가·탐색 이력/holdout·패키지 제작/승격을 한 워크플로로 인수해야 한다. 기존 독립 계좌 equal-weight 통계를 공유 자본 검증으로 사용하지 않는다 |

**첫 작업 묶음의 현재 착수/마감 순서.** v29의 native 사건 보존과 v30의 TP/runner 격리 인수를 출발점으로 삼는다. ① 참조 A/B의 필수 선언을 setup/stage/zone/when/limits/policy_delta/TP까지 대조하고 source/consumer·지원 버전·필수 입력·결손/거부 사유를 확정한다. 이미 닫은 소비는 재구현하지 않고 실제 미지원만 보완한다. ② 위 revision 5단위와 cancel/late fill/예약/보호 정합을 닫는다. ③ 정상 warm-history의 actual map/LSM·복수 후보 중재를 연결한다. ④ `require_entry_programs`의 무조건 차단을 검증된 지원/호환성 판정으로 교체하고, 매 결정의 데이터 시점/입력 적격과 안전/자본 승인을 별도로 확인한다. ⑤ 첫 신규 거래 수명과 A→B 교체를 인수한다. 기존 first-fill·STF/GAP·PYRAMID 폭/실제 adds_filled·보존·TP/runner 인수는 관련 회귀로 보존한다. 정상 거래 실패가 근거를 드러내면 해당 소비 경계로 돌아가며 guard 삭제/시험 우회로 통과시키지 않는다.

**readiness의 완료 재료.** 불변 package/engine/primitive/common-policy 호환, 필수 선언별 실제 소비, 해당 결정에서 필요한 입력의 PIT/available_at·유효기간을 구분해 기록한다. 등록/활성 상태가 실행 적격을 대신하지 않는다. 입력 Missing/Unknown·미지원·stale generation·내용 결손의 증가 거부 사유와 정상 지원 선언의 승인 경로를 함께 확인한다. runtime/desk 재수정 없이 지원 primitive로 만든 새 패키지가 이 판정과 같은 단일 실행 경로를 사용해야 한다.

**각 묶음의 인계 자료.** 선언 또는 상태 계약, 소유 source/consumer 경로, 정상·거부/결손·경계 입력의 기대 결과, 실제 실행 기록, 판단→주문/효과→원장 연결, 남은 미지원 범위를 함께 남긴다. 의미 변경 시 immutable engine/package/manifest를 맞추고 기존 자산 불변을 확인한다. readiness는 컴파일 성공·등록 성공·활성 상태만으로 부여하지 않는다. 조건 Unknown은 신규 증가를 거부하되 공통 의무 보호/감축을 막지 않는다.

**진행 판정 세 관문.** (가) 첫 전체 거래 = ②의 기능 연결 마감. (나) full-state/suffix 복구·상주/저장·실제 데스크·공유 계좌/교체·장애·백업/복원·기존 5일 soak = ② 전체 인수. (다) 동일 커널 재현/원인 분석·비용/통계/탐색 이력/holdout 보고 = ① 인수. 이후 R12에서 지원 primitive 조합의 여러 ③을 kernel/runtime/desk 수정 없이 반복 제작·비교·등록·교체한다. 연구용 참조 A/B는 앞선 ② 인수에 필요한 최소 패키지이며, 수익 전략 다수 탐색을 지금 선행시키지 않는다.

| 순서·귀속 | 구현 범위와 산출 | 실제 인수 입력·기대 결과 | 마감/다음 연결 |
|---|---|---|---|
| 1 · I42/I43 조건 지원·시점 | schema/recipe IR→producer→retained/store→frame→program→common action/effect 지원표. actual STF swing/pullback은 campaign별 bounded 확정 근거와 available_at/valid_until/reset을 연결. first-fill 선행 공급·실제 target RETEST도 대조 | 확정 STF close→다음 분→다음 STF close 및 GAP/회복. 선언된 reset까지 유지·경계에서 교체/만료, future/다른 pin/다른 episode 거부. M15 runner swing을 STF로 대체하지 않음. 관측 결손과 관측된 false 구분. 실제 RETEST는 actual 선행 Accept 필요 | 지원된 조건은 실제 source/ref/시각으로 설명되고 미지원은 구체 비호환 거부. 일반 when/axis 정합. 공통 의무 보호/감축 유지. 참조 A/B 필수 선언의 미지원 0인 범위만 readiness 후보 |
| 2 · I43 구역·익절·러너 | 원래 entry owner의 BUILD/PYRAMID band·TP 사건·runner 선언→공통 zone/목표/잔량 판단→기존 intent/승인/shadow effect/원장 | 동일 체결 prefix에 A/B 선언 차이를 적용하여 예상 구역·추가 수량·분할 익절·잔량·보호/종료 차이 확인. 거부/Unknown에도 공통 보호/감축 작동 | 선언 소비와 실제 수량/effect 차이 추적. tick/step/min-notional·SL no-retreat·reduce-only·R0/회계 항등식 유지. 선언별 허용과 거부를 기록 |
| 3 · I43 revision·주문 | PROMOTE/REPLAN request→scenario reducer 검증→durable revision→campaign current revision→projection. revision에 영향을 받는 주문/예약/보호 수량 연결 | 승격/재계획 및 취소 요청→부분체결/late fill→terminal. 원래 entry package/recipe pin·E/R0 보존. terminal 전 예약 조기 해제 0, 체결 누락/중복 0, 실제 재고만큼 보호 | request·revision·주문·effect·회계가 같은 결정/원장 순서로 추적. 새 지도나 패키지로 기존 entry 근거를 덮어쓰지 않음 |
| 4 · I41/I42/I43/I45 첫 전체 거래 | 정상 warm-history의 actual map/LSM→국면/카드→trigger→복수 package/recipe 중재→승인→fill→manage→exit. 소비/호환 범위에 따른 명시 readiness 구현 | 실제 새 거래를 처음부터 생성. 빈 활성 집합/미지원 거부, 여러 제안의 priority/중복/공유 예약 정합. 부분체결 A→B 교체에서 기존 A 관리와 새 B 판단 공존 | 첫 거래 수명·원장/작은 P2/큰 CAS·회계/보호 인수. 복원 캠페인/주입 카드 시험을 정상 신규 진입 증거로 대체하지 않음. 무조건 guard 삭제·시험 bypass 금지 |
| 5 · I44 전체 상태 복구 | registry/artifact refs·map/LSM·book/revision·campaign/layers·orders/예약·protection·authority·consume/정산 cursor와 durable seq를 일관된 full-state checkpoint로 봉인, suffix 복구 | 승인/체결/effect/보호 재무장 전후 중단, artifact 결손·손상·비호환. full replay와 checkpoint+suffix의 상태/DecisionHash/계좌/보호 일치 | 이미 확정된 효과 재실행 0, 정합 전 신규 증가 0. 시간/RSS/WAL은 기존 예산 실측. genesis 재생 성공을 suffix 복구 완료로 포장하지 않음 |
| 6 · I34-b 상주 실행·저장 | 기존 공개 ingest/barrier→Tape WAL→동일 Kernel→shadow ledger→checkpoint/projection. supervisor/inbox·capability/freshness·bounded 명령 멱등·TEXT 배열/원자적 중복 처리 연결 | 입력 지연/끊김/중복·writer/inbox 실패·disk watermark. replay와 상주 어댑터에 동일 입력/명령을 넣어 결과 대조. 증가 차단·보호 지속·복귀 정합 | 상주 기술 예산, 모든 저장 경로의 writer/기간/GB 상한/워터마크와 자동 봉인·압축 계약. 거래 증거 삭제 0. 실제 운영 기동은 별도 명시 권한 안에서만 |
| 7 · I35 실제 데스크 | Rust projection→snapshot/WS delta→Svelte 화면. 패키지/활성 세대·원래 pin·국면/시나리오·why-not·포지션/관리·계좌/비용·authority/capability·건강/저장 표시. 운영 명령은 감사 ingress/receipt 연결 | snapshot→delta, 역순/누락 seq·연결 단절→resync. 활성/비활성/교체 명령의 성공·거부·중복이 runtime receipt와 일치. 승인된 화면/텔레그램 범위 인수 | 실제 원장/projection과 화면 일치. 데스크의 별도 매매 판단/직접 executor 호출 0. mockup·계획 HTML을 실제 데스크 완료로 표시하지 않음 |
| 8 · I45/I46 교체·공유 계좌·장애 | 5 CORE_SYMBOLS·복수 패키지의 단일 계좌·예약/한도·교체/롤백 E2E. 펀딩 정산 시각 재고·mark 적격·gap/청산 terminal. 기존 26행+패키지 failure matrix | 동시 진입/자본 소진/동일 intent·정산 직전후 fill/late funding·부분체결 교체·missing artifact/stale generation·복구/desk 장애. 회계/보호/멱등 기대 결과 대조 | 독립 계좌 손익 합산으로 대체하지 않음. 수수료/펀딩/손익/재고 항등식, 미해결 divergence/미정의 상태 공개. 기술 적격과 경제성 상태 분리 |
| 9 · I37 ② 최종 인수 | 백업/복원·정본 5일 soak·지연/RSS·저장 plateau/retention debt·legacy authority zero | 승인된 인수 창에 정상 거래/교체/입력 장애/재기동 복구 포함. 기존 C100 안전/저장/복구/성능 계약 대조 | 전체 경로와 필수 계약 통과 때만 PLATFORM_SHADOW_COMPLETE. 단일 정상 거래·테스트 통과·부품 존재로 ② 완료 선언하지 않음 |
| 10 · R10 ① 연구 실행 | 같은 Rust 커널의 manifest/등록·실행·재개·실패 상태·사유 진단. code/engine/package/policy/data revision/capability/비용/계좌/창/실험 ID 고정 | 동일 manifest 재현, 변경 신원 재사용 거부, 중단/완료 구분. card/trigger/revision/campaign/exit를 exact 사건/핀으로 join | 두 번째 매매 엔진 없이 재현/원인 분석 연결. join 충돌/미매칭·창 불일치 검출. 과거 결과를 현재 엔진 성과로 재표시하지 않음 |
| 11 · R11/R05/I33/R07-a/I33-p ① 평가 | 공유 계좌/비용·펀딩/체결 스트레스·cohort·절제·보정 provenance·통계/검정력·탐색 이력·holdout 사다리 연결. Parquet 열 계산/일괄 처리 | 국면/방향/시나리오/entry/manage별 결과와 실패 비용/수익 반납 비교. 실행 실패·데이터 미지원·표본 부족·경제성 미달 구분 | 신원 연결된 재현 보고서까지 ① 인수. holdout/FINAL 잠금·DSR/PBO·기존 경제성 기준 유지. 수익성 합격은 환경 완성과 별도 판정 |
| 12 · R12 여러 ③ 제작 | template→국면/시나리오/진입/관리 선언→compile→기술 검증→RESEARCH/VALIDATION→동결/경제성 판정→승격 상태→명시 registry 활성. immutable 버전/계보 라이브러리 | 새 패키지를 같은 데이터/비용/계좌로 비교·구성요소 절제·기존 campaign 호환 확인. 검증 실패는 승격 거부 | 지원 primitive 조합의 새 패키지는 kernel/runtime/desk 수정 없이 제작·등록·비교·교체. 새 primitive 필요 시 명시 호환 확장. 결과를 본 뒤 기존 버전/탐색 등록 덮어쓰기 금지 |

**바로 다음 작업의 구체 순서.** 아래는 표의 1~4를 닫는 세부 실행 단위다. 선언 검증·실제 판단 소비·효과/원장 인수를 구분한다.

| 순서·기존 ID | 작업과 사용할 경계 | 인수 입력·기대 결과 및 완료 재료 |
|---|---|---|
| ① I43 · 현재 수정 검증 | v25 TOUCH·v26 초기 위험·v27 L14·v28 HELD same-close first-fill 인수는 닫음. 최종11target actual/clippy/safety·40 bundle/과거114파일 불변 통과. native producer/조회6일 경계는 v29에서 추가 인수. 다음은 ②의 필수 선언 소비/적격표 | HELD 실제 Hard TRUE/원래 pin·Touch/보호 재무장→전량 THESIS{PAIR_HELD} 요청→단일 종료/재고·대기0. 기존 TOUCH/초기 위험/L14·RETEST/runner·STF/GAP·owner/교체 회귀 유지. synthetic history/지도·국면 주입·승인 주문 복원 범위이며 정상 신규 승인/readiness는 별도 |
| ② I42/I43 · 조건·첫 체결 | A/B26조건의 producer→retained/store→frame→program→common action/effect 정적 대응표를 기록했다. TOUCH/CLOSE_BREAK/L14/HELD는 actual first-fill 경계를 인수. v29 actual 보존 경계/공백·회복 인수는 producer/reader 범위다. 다음은 first-fill/복구 소비의 필수 선행 결손과 setup/stage/zone/when/limit/policy_delta/TP 등 필수 선언의 지원/적격 | 정확한 실제 계보만 소비하고 다른 track/view/episode·future·gap·재소비 거부. 선행 결손은 package Unknown/증가 거부를 유지하며 실제 current 사건으로 검증된 common 의무 청산/보호를 veto하지 않음. 임의 PairFired/선행 사건 생성0. source/ref/시각·expiry/reset/consume·미지원/적격 사유를 남김. pure 결손 시험을 actual6일 retention으로, 승인 주문 복원 시험을 정상 신규 승인으로 대체하지 않음 |
| ③ I43 · PYRAMID 구역·횟수 | 원래 owner/event의 zone use/base/width와 policy_delta를 기존 common pricing·budget·approval 경로에 적용. retest offset=min(common offset, owner width), pullback cap=min(common cap, owner width), offset≤cap. max_pyramid_adds는 실제 adds_filled로 제한 | long/short 같은 체결 prefix에서 더 좁은 폭이 실제 후보 가격/적격 결과를 바꿈. max=1이면 첫 추가에 일부라도 체결된 뒤 둘째 추가 거부, 미체결 요청을 체결 횟수로 세지 않음. common 한도·open-order 중복·continuation 소비·kill·보호·R0 제한 유지. 단순 필드 복사 확인으로 완료하지 않음 |
| ④ I43 · TP/runner | v30의 bind_take_profit_contract가 원래 entry owner의 TOUCH·T1_NEAR_REJECT·REJECT·BREAK_FAIL 선언을 관리 평가/receipt v3에 전달한다. 의무 사건 누락/ACCEPT 추가는 구체 비호환→선택 행동 DENIED이며 common 감축/보호는 유지한다. 공통 runner_fraction은 ScenarioPolicy→campaign/input/matrix 소유이고 A/B TP 선언은 동일하다 | A/B의 실제 세 정렬 qty/잔량·회계·P2와 비호환5형의 의무 TACTICAL/runner 보호 체결을 격리 인수. 임의 TP 변형/정상 신규 거래 완료가 아니다. 같은 선언 축의 A/B 차이를 강제하지 않음. 다음은 필수 선언 전체 적격 및⑤ revision/주문 정합 |
| ⑤ I43 · revision·주문 | PROMOTE/REPLAN request→scenario reducer→durable revision→campaign→projection. 영향받는 증가 주문의 cancel handshake·예약·잔량·보호 연결 | 취소 요청 뒤 부분체결/late fill→terminal까지 추적. terminal 전 예약 조기 해제 0, 실제 fill 누락/중복 0, 실제 재고만큼 보호. entry package/recipe pin·E/R0 불변. revision 원인이 원장/화면까지 설명됨 |
| ⑥ I41/I42 · 정상 입력·중재 | 충분한 warm-history의 actual map/LSM→국면/카드/trigger, 복수 package/recipe의 priority·선언 순서·공유 예약 연결 | 적격/거부 후보가 공존하는 입력에서 선택과 why-not 결정론적 재현. 빈 활성 집합·미확정 H4·GAP·중복 intent·다른 owner/future 참조 거부. 주입 카드/복원 포지션을 정상 첫 진입 증거로 대체하지 않음 |
| ⑦ I41/I42/I43/I45 · 첫 전체 거래 | 소비 계약을 닫은 범위에 대해 지원/호환/필수 입력으로 명시 readiness 판정 후 격리 신규 거래와 교체 실행 | 국면→카드→진입 승인→fill→관리→exit/회계가 실제 원장에 연결. 부분체결 A→B 교체에서 기존 A 관리와 새 B 판단 공존. 작은 P2/큰 CAS·보호·중복·회계 인수. 무조건 guard 삭제/환경 플래그/시험 우회 금지. 이 마감은 표의 4이며 ② 전체 완료는 표의 9 |
**순서와 병행.** 위 ①~⑦로 표의 1~4를 닫는다. 복구 스키마와 desk read-model/화면 설계는 상태 계약을 보며 앞서 진행 가능하되, 복구 동작 인수는 revision/주문 상태 정합 뒤, 실제 데스크 인수는 projection 연결 뒤다. 정산 시각 결함은 관련 회계 경로를 만질 때 보완하며 늦어도 8 전에 닫는다. 별도 워커/다른 프로젝트 변경은 이 계획에서 요구하지 않는다.

**작업별 마감 재료.** 해당 기존 ID 상태·변경 파일·실행한 구체 입력/기대 결과·실제 결과·남은 미지원/위험을 세션 결과 1건에 기록한다. 판단 의미 변경은 engine/primitive/package immutable 버전·manifest를 맞추고 과거 자산 해시를 보존한다. 관련 격리 검증·안전 검사·필요한 golden 대조만 수행하고 운영 데이터 복사/새 빌드 사본을 만들지 않는다. 소유 임시물 정리와 확보 용량을 기록한다. 계획 통과를 인수 green으로 올리지 않는다.

**일정 산정과 완료 경계.** 고정 종료일·전체 완료율은 측정 없이 제시하지 않는다. 4 = 한 거래 수명의 기술 인수, 9 = ② 전체 환경/데스크 인수, 10~11 = ① 연구 환경 인수, 12 = 여러 ③ 반복 제작. 기존 5일 soak는 필수 기간이며 나머지는 실제 구현 범위/처리율·빌드/입력량 확인 뒤 갱신한다. 실거래·의존 변경·운영 기동·킬 변경·데이터 삭제·FINAL 개봉·commit/push 권한은 이 계획 작업에서 새로 생기지 않는다.

## §2. ID 상세

### D08 · v3.1 설계 동결 (0%)
- 산출: `STRATEGY.md` v3.1 · `ARCHITECTURE.md` · `PLAN.md` · 이 문서 · `AGENTS.md` 최소 수정(lead) · `PHASE.md` · `aibrain/state/STATUS.md` · `docs/research/2026-09-23-scenario-first-v3/06~12`(설계 원문 보존).
- check = §1-0의 C00-01~08·10~12.
- 결정 기록 대상(2026-09-23 채택): D-13~D-22 · D-23~D-32(v3.1 결론 5 권장값 일괄) · D-33 P6 진입 = M0 PASS ∧ M1 ≠ FAIL · D-34 2025-04-01~09-30 = LAB Phase-2 소비, v3는 BURNED · D-35 (a) Kraken 2018~2019 BTC/ETH/XRP H1 + 미노출 perp 셀 · D-36 (a) Arm A 라이브 영구 정지, I36 = 봉인 원장·재생 비교 · D-37 PB04 주 카드 유지(가설, 절제 ⑱) · D-38 R7 = THESIS_DEGRADE 강등(HOLD·러너 0·증가 0, EXIT는 절제 ⑰) · BNB MMR 0.010(provenance C) · T22 → R08 · holdout 원장 = `config/v3/holdout_ledger.jsonl` · 레이크 writer = crypto-store 단독.
- 대기: COLD 매체(OWN-G).

### D08-b · 생성기 v3 (0% 열린 항목)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C00-09 | `--check` 추가: 파싱 실패·증거 없는 `완료`·문서 간 상태 불일치 중 하나라도 있으면 exit 1(현재는 항상 0) | `scripts/viz/build_cryptoplan.py` |
| C00-09 | 진행률 3배지 + 눈금 세부 g/n(§0-3). 현재 식 = `완료` 행 ÷ 전체 행(:671) | 〃 |
| C00-09 | T 링크를 T100~T137까지 확장(현재 두 자리만) · ID 링크 정규식 `(?:-a)?`(:1494)를 `-b/-c/-d/-e/-f/-p` 접미까지 · 하드코딩된 "반례 28" 제거 · v3 crate 노드 | 〃 |
- 수용: `.venv-win/Scripts/python.exe scripts/viz/build_cryptoplan.py --check` → exit 0, `parse_failures=0 evidence_missing=0 state_mismatch=0`.
- 승인: OWN-H. 이번 설계 동결 커밋에서는 코드를 고치지 않는다.

### I20 · Arm A 기준선 봉인·영구 정지 (10%)
- 대표님 지시(2026-09-23): "현행 봇 관리 워커는 일단 정지시켜두고 새로운 환경으로 시스템 업글 … 그전까지는 굳이 자동매매는 돌릴 필요가 없다". D-36 (a): Arm A 라이브는 영구 정지한다. 관리 워커 영구정지 결함은 현행 코드에 핫픽스하지 않고 v3 supervisor(I34-b, T39)로 해소한다.
- **두 창(세 정본에 같은 문장)**
  - 기준선 창(비교 증거, 닫힘) = 2026-09-18T08:07Z ~ 2026-09-22T22:40:29Z.
  - Arm A 노출 창(BURNED B05, 열림) = B05 시작 ~ `T_stop_final`. `T_stop_final` 후보 = 2026-09-23T05:24:01Z(= 14:24:01 KST). 확정 조건 = `./ctl bot status` 미가동 실측 ∧ 그때부터 24h `crypto_ctl start` 마커 0. 확정 가능한 가장 이른 시각 = 2026-09-24T05:24:16Z. 확정 전에는 측정 때마다 "~ 측정 시각(KST 병기)"으로 연장한다.
  - 22:40:29Z ~ `T_stop_final` = "기준선 밖·BURNED 안".

| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C10-01 | 기준선 봉인: runtime·scan_dispositions·watch_dispositions·calibration·learning의 창 행을 읽기 전용 ATTACH로 사본화, sha256·행수·PK 최소/최대 기록 | `pipeline/results/session_<d>_arm_a_baseline_seal.md` | 매니페스트 |
| C10-02 | 정지 실측 + 자동매매 의사 OFF + `T_stop_final` 뒤 start 마커 0 ∧ 두 실측 사이 `data/auto_trade_runtime/*.sqlite3*` 크기 합 변화 0B(24h 대기 없음 — 봇이 꺼진 동안 용량 변화는 관측 대상이 아님, 대표님 2026-09-25). 데스크 부속 수집기가 이 경로에 쓰면 red(원인 보고) | `./ctl bot status`, `logs/v3_runtime.log` | 로그 인용 |
| C10-03 | 재기동 원인 수정(`b70d00fa`) 효과 확인 = C10-02와 같은 실측(자동 기동 경로가 자동매매 의사 OFF에서 기동하지 않음) | 세션 결과 | — |
| C10-14 | kill 입력 단일화 배선: `operator_command(mode ∈ {KILL_ENTRIES, KILL_FLATTEN, KILL_CLEAR}, reason, source)`를 `storage.kill.trip_manual`·`clear_manual` 두 병목에만 연결(Arm A 저장소에 먼저 기록한 뒤 호출), `kill-manual --entries-only` 추가, 기록 실패 = CLI exit ≠ 0·텔레그램 실패 회신. C30-11(`legacy_git_sha`) 전에 커밋 | `python/src/crypto_contracts/operator_inbox.py`, `rust/crypto-domain/schemas/control/operator_command.v1.json`, `python/tests/test_operator_inbox_single_writer.py` | S0 구역: astra + safety-auditor |
- 수용: C10-01·02·03·14 green. 봉인 뒤 Arm A 원장은 읽기 전용이다.

### I20-b · 저장 계약·예산·워터마크 (10%)
- **86GB 근본 원인(09-23 6그룹 조사, 반증 포함)**: 틱마다 '영구 증거'로 쌓으면서 크기 상한·보존 기한·정리 주체를 어느 저장 경로에도 두지 않은 설계. 루프 실패(09-20~23)로 증가율이 90~97% 줄었던 것은 보호 장치가 아니라 장애 증상이다.
- **계약**: 저장 경로 한 행 = 경로 · 보존 클래스 · 활성 보존 기간 · GB 상한 · writer 1개 · 소비자(읽는 매매 판단 함수) · 보관 계층 · 워터마크 동작. 소비자가 0이면 저장하지 않는다. 한 칸이라도 비면 그 경로는 저장 금지(설계 미완).
- 정본 = ARCHITECTURE §3 저장 계약표(S-04 a~k)와 커널 입력 레지스트리(S-05 R1~R11). 기계 판독본 = `config/v3/storage_policy.toml`. 둘이 다르면 `crypto-runtime maintain --plan`이 exit 1.
- 계약에 개발 산출 경로도 넣는다: `C:/pt/<고정 이름>`(ARCH §3-2 w행이 정본 = BUILD_ARTIFACT, 직전 실행 1회분, 5GB 경보 — 2026-09-24 이 줄의 옛 값 'EPHEMERAL·TTL 1일·10GB'를 정본에 맞춤) · `rust/target`(8GB 계획 기준; 대표님 2026-10-05 지시로 실제 여유·재사용 여부를 보고 판단) · `logs/`(크기 회전 + zstd) · `data/replay_v3/runs`(LRU 20GB, golden·보고서 인용 run 제외) · `data/research_v3/studies`(5GB/개). 수치 `# unverified initial`.

**예산 B_v3 (S-05, `# unverified initial`)**
| 구역 | 상한 |
|---|---|
| 레이크 H1 봉 · 롤업 · mark · funding · OI · 거시 | 10GB |
| 라이브 Tape 30일 롤링(일 300MB 가정) | 9GB |
| soak Tape 5일 보류분 | 1.5GB |
| 사건 슬라이스(연 상한, 1년 초과 비체결분 COLD) | 3GB |
| 원장 · 체크포인트 · inbox | 3GB |
| readmodel · 로그 · trace | 2GB |
| 정비 스테이징 헤드룸 | 5GB |
| ballast | 2GB |
| 재생 run LRU | 20GB |
| 연구 study 2개 | 10GB |
| rust/target | 8GB 계획 기준; 재사용 캐시 보존·실제 여유로 판단(2026-10-05) |
| python/.venv + uv cache | 3GB |
| **합계** | **76.5GB** |

**디스크 게이트(유일값)**: 착수 = C: 여유 ≥ ⌈1.5 × 76.5⌉ = 115GB ∧ runway ≥ 30일. runway = 여유 ÷ 일 감소량, 일 감소량 = 48h 이상 간격 `df` 3회의 (첫 값 − 끝 값) ÷ 경과일. 연속 두 측정 차 > 20GB = 불안정 = FAIL. 작업별 preflight = 여유 ≥ max(10GB, 1.5 × 예정 쓰기량)(cargo build = 12GB).

**워터마크**
| 단계 | 조건 | 동작 |
|---|---|---|
| W1 | < 50GB ∨ runway < 14일 | 경보 |
| W2 | < 30GB ∨ runway < 7일 | 비체결 사건 슬라이스·trace 상세 중지 |
| W3 | < 20GB | 사건 슬라이스 전부 중지 + SCOUT 금지 |
| W4 | < 10GB | 신규 위험 0 |
| W5 | ENOSPC | ballast 해제 → P0 commit |

| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C10-04 | 디스크 게이트 판정: C: 여유 ≥ 115GB 실측(runway는 80% 기록기 실측으로 이관) | 세션 결과 | 측정 1줄 |
| C10-05 | 저장 계약표 동결(ARCH §3) + `config/v3/storage_policy.toml` + 레지스트리 R1~R11 | `ARCHITECTURE.md` §3, `config/v3/` | `maintain --plan` → `unbounded=0 unowned=0 no_consumer=0 arch_mismatch=0` |
| C10-06 | COLD 매체 결정(OWN-G) + 보관 계층 경로 확정(WARM `data/archive/` → COLD) | 세션 결과 | 대표님 결정 |

### I20-c · v3 도구체인 (10%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C10-07 | `python/pyproject.toml`(`==3.12.*`) + `uv.lock`, 설치 승인 기록, import 스모크. `.venv-win`은 건드리지 않음 | `python/` | `ok` |
| C10-08 | `rust/Cargo.toml` lints·profile(overflow-checks, `[profile.dev] debug="line-tables-only"`, `[profile.dev.package."*"] debug=false`), 의존 재배치(data IO 0, datafusion은 `sql` optional 기본 off, rand 제거), arrow/parquet feature 통일 | `rust/Cargo.toml`, crate `Cargo.toml` | clippy exit 0 |
| C10-09 | `no_private_capability.rs` 확장(범위·토큰, 파일 읽기 실패 = FAIL) | `rust/crypto-shadow/tests/` | ✓ok |
| C10-10 | `arch_deps.rs`(의존 그래프가 `domain←data←map←scenario←campaign←shadow`의 부분그래프, scenario→campaign 0) · `arch_kernel_purity.rs` | `rust/crypto-runtime/tests/` | T137 |
| C10-12 | AGENTS §10에 Rust 검증 도구 참조와 짧은 basetemp 규약을 제공(모델·검수 횟수·고정 실행 순서 강제 없음) | `AGENTS.md` — 2026-09-23 반영(대표님 "문서들 전부 업데이트" 지시) | 지침 diff ✅ |

### I20-d · 레거시 데이터 감축 (10%)
- 목표(`# unverified initial`): 저장소 `data/` 약 86GB → 10% 끝 ≤ 15GB → 20% 끝(I20-e COLD 이동 뒤) 로컬 레거시 ≤ 5GB. 저장소 기타(.git·Kraken zip·rust/target·research) 약 19GB → ≤ 10GB. `C:/pt` 크립토 몫 → 상한 10GB 유지(I20-b).
- 방법: 소비자가 있는 거래 증거는 I20-f 압축 보관(삭제 0). GARBAGE는 요약·식별자만 보존하고 제거. **삭제·이동 실행은 단계별 대표님 승인**(OWN-I·OWN-J).
- 크기는 2026-09-23 조사 실측, 절감은 추정이다.

| 단계 | 대상(크기) | 원인 | 조치 | 예상 절감 | 선행·승인 |
|---|---|---|---|---|---|
| D1 | `C:/pt` 70.0GB(stockbot 약 9GB 포함) | 실행마다 고유 basetemp, 정리 주체 없음 | 진행 중 워커 0 확인 → 크립토 basetemp·미사용 worktree 삭제. 09-23 회복분이 있으므로 **재측정 뒤 잔량만** | 최대 약 55GB | OWN-J |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9` 22.65GB | 5년 5m 재생이 29% 지점에서 외부 kill, 정리 로직 없음 | 매매 테이블(fills·effects·funding·scenarios, 1MB 미만)과 run 식별자만 Parquet 추출 → run 제거 | 약 22.6GB | OWN-I |
| D3 | `data/replay_archive/…/replay-bed7a25c0e862959` 6.48GB · 나머지 run store 0.66GB · desk bundle 중복 복사 0.37GB | 예외 120,510회 루프에도 중단 장치 없음 · 성적표 대신 store 통째 보존 | execution·declaration·요약(약 20KB)·report.json만 보존 | 약 7.4GB | OWN-I |
| D4 | `runtime.sqlite3` 23.23GB(빈 페이지 16.4GB, 70.7%) · `observation_snapshots.sqlite3` 1.93GB(빈 페이지 1.33GB) | hypothesis_sets 전체 스냅샷(2.6~3.7MB/스캔) · 시간 기준 보존 · auto_vacuum=0 | C10-01·02 뒤 `VACUUM INTO` 새 파일 → 행수·해시 대사 → 교체 | 약 17.7GB | I20 봉인 뒤, OWN-I |
| D5 | `source_availability.sqlite3` 12.46GB · `capture_completeness.sqlite3` 2.80GB | 모든 REST 응답을 틱마다 영구 증거로(메타 3중) · 시도마다 새 행(97.4% 무의미). 매매 소비자 0 | I20-f 압축 보관(일 파티션) → 해시 대사 → 원본 제거 | 약 14GB | OWN-I |
| D6 | `ollama_desk_brief.sqlite3` 8.32GB | 화면 응답 전문을 폴링마다 저장, 09-15 `1df94d47` 뒤 reader·writer 0 | 압축 보관 1회(약 0.15~0.3GB) 뒤 원본 제거 | 약 8.0~8.3GB | OWN-I |
| D7 | `liquidation_estimates.sqlite3` 3.44GB | 보존 함수 호출자 0 | 48h 초과 행 압축 보관 → 새 파일 | 약 3.4GB | OWN-I |
| D8 | `research/lab/Kraken_OHLCVT.zip` 7.89GB | 전 거래소 아카이브를 작업트리에 보관, 사용 7% 미만 | 코어 페어 추출(Parquet 약 0.6~0.7GB, I21 입력) → zip + SHA256 매니페스트를 COLD로 이동 | 약 7.2GB | OWN-G·OWN-I |
| D9 | `.git` 4.51GB | 작업트리 스냅샷 도구의 대용량 커밋, 4GiB 절단 손상 blob | `refs/codex/turn-diffs` 삭제 + `gc --prune=now` | 약 4.3GB | OWN-J(Codex 세션 영향 확인) |
| D10 | `rust/target` 6.2GB | 미사용 datafusion 2.49GB · arrow 3중 빌드 약 1.39GB · full debuginfo | C10-08 뒤 `cargo clean` 1회, 이후 상한 8GB | 약 3.9GB | OWN-F |
| D11 | scan_dispositions 0.77 · learning 0.58 · calibration 0.54 · hyperliquid 0.55 · backups 0.34 · direction_feed 0.11 · logs 0.34 · pipeline stderr 0.49 · research cache 0.42(GB) | 보존 정책 없음 · 로그 회전 없음 | 압축 보관 · 로그 zstd · cache TTL | 약 3~3.5GB | OWN-I |

| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C10-15 | 처분 매니페스트: 경로·바이트·분류·소비자·처분·예상 절감·승인 칸(삭제 0 상태로 작성) | `pipeline/results/session_<d>_legacy_reduction.md` | 매니페스트 |
| C10-16 | 승인 단계 실행: 단계마다 `du -sb` 전후, 압축 보관분은 `archive verify` 3중 일치, 결과 기록. **SQLite 원본 삭제 근거는 `archive verify`만으로 부족하다**(검수 2026-09-24: verify는 Parquet = staging `.arrows`만 증명). SQLite → `.arrows` 내보내기에서 원본 행 수·정준 논리 해시(같은 `crypto.v3.archive.rows` 인코딩)를 따로 계산해 사본과 대사한 뒤에만 원본 파일 제거를 요청한다 | 같은 세션 결과 | `rows_equal=true` 등 |

### I20-f · 자동 압축 보관 (10%)
- 대표님 지시(2026-09-23): "일정 기간 지난 것들은 자동 압축해서 보관되도록". 사람 수동 정리가 아니라 정비 함수가 자동으로 실행한다.
- **단계**
  1. 활성 보존 경과 판정(`storage_policy.toml` 클래스별).
  2. 봉인: 쓰기 종료 표식 + 행수·논리 해시 기록.
  3. Parquet + ZSTD 변환(일 또는 월 파티션).
  4. 보관 계층 이동: WARM `data/archive/<store>/<yyyy>/<mm>/` → COLD 매체(OWN-G).
  5. 해시 검증: 행수·논리 해시·파일 sha256 3중 일치.
  6. 원본 제거: 5가 일치할 때만. 불일치 = 원본 유지 + 경보 + 단계 중지.
  7. `RetentionApplied{path, bytes_before, bytes_after, logical_hash, policy_id, tier}` 기록. 10%~80% = `data/archive/retention_log.jsonl`(append-only, `prev_sha256` 체인). 80%에 원장 writer가 생기면 원장 사건으로 옮기고 이 파일은 봉인.
- **클래스별 동작**(값 `# unverified initial`, I20-b 표에서 확정)

| 클래스 | 예 | 활성 보존 뒤 동작 |
|---|---|---|
| 거래 증거 | 원장·체결·결정·holdout·Arm A 봉인 원장 | 압축 보관만, 삭제 0 |
| 진단 | scan_dispositions·availability·로그 | 압축 보관 → 보관 기한 뒤 요약 1행만 |
| 재계산 가능 | 파생 봉·청산 추정·readmodel | 삭제(재생성 가능) |
| 임시 | `C:/pt/crypto-*`·staging·실패 run | TTL 뒤 삭제(실패 run은 요약·식별자만 보존) |
- **실행 주체(자동)**
  1. 쓰기 주체 preflight: 모든 v3 쓰기 명령(`crypto-runtime replay|lake|holdout`, `crypto_etl`)은 쓰기 전에 StorageBudget 확인과 자기 경로 정비 1회를 먼저 한다.
  2. 일 1회 OS 예약 작업 `crypto-runtime maintain --once`(등록은 대표님 승인, OWN-L · AGENTS §8).
  3. 90%부터 I34-b 정비 태스크가 같은 함수를 부르고 2는 해제한다.
  - 보존표 밖 경로는 `crypto-runtime gc --dry-run` → 대표님이 승인한 plan만 `--apply`.
- 구현 위치: `rust/crypto-store/src/retention/`(policy·archive·verify) + `crypto-runtime maintain|archive` 서브명령. Parquet writer는 crypto-store 하나(레이크 writer 규칙과 같음). I20-d·I20-e는 이 기능만 쓴다(별도 구현 금지).

| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C10-17 | 압축 보관 1~7단계 + 시험: 같은 정책 2회 적용 → 두 번째 바이트 변화 0(T112c), 3~6 사이 강제 종료 → 재실행 시 원본 유지 또는 완결·부분 상태 0(T113c), 해시 불일치 주입 → 원본 유지 | `rust/crypto-store/src/retention/`, `tests/retention.rs` | T112c T113c |
| C10-18 | 자동 트리거 배선(preflight + OS 예약 등록) → 48h 관찰: `RetentionApplied` 행 ≥ 1 ∧ 해시 불일치 원본 제거 0 | `crypto-runtime maintain`, 예약 작업 | 로그·jsonl 인용 |

### I21-a · holdout 선잠금 (10%)
- BURNED는 venue와 무관하게 (심볼, 시간창) 단위로 잠근다. 세션 기록으로 열람 여부를 확정할 수 없는 (심볼, 창)은 BURNED로 둔다.

| id | 심볼 | 창 | 근거 |
|---|---|---|---|
| B01 | BTC | 2020-01-01~2024-12-31 | `session_20260916T154512Z_lab_5y_actual.md` Kraken XBTUSD 15m |
| B02 | BTC·ETH·SOL | support_bounce 1h 5년(날짜 미확인, B03에 포함되는 것으로 보수 처리) | v3.1 §H-0 |
| B03-01~14 | BTC·ETH·SOL·XRP | Arm A replay 노출 데이터셋 14개(2021-06-02~2026-07-30 외 ETH 2026-08 단기 3개). manifest 없는 4개는 디렉터리 트리 sha256 | 부록 S-08 표 |
| B04 | BTC·ETH·SOL·XRP | 2026-08-12T17:00Z~2026-09-16T04:45Z(04:30Z는 마지막 봉의 시작 — 봉 끝까지, 원장 2026-09-24) | LAB Phase-1 frozen manifest |
| B05 | 5심볼 | min(Arm A 저장소 최초 행, 로그 최초 start 2026-08-08T06:30:07Z, 세션 기록 최초일 2026-05-25T00:00Z) ~ `T_stop_final`(열림). 측정 전 기본 시작 = 2026-05-25T00:00Z → **원장 시작 2026-05-14T15:00Z**(더 이른 기록 `git show d63ba67a:docs/architecture/SYSTEM_ARCHITECTURE.md` 1277행 "2026-05-15 구조 감사", 보수 채택 2026-09-24) | 저장소 최초 행은 인덱스 MIN 조회(전체 스캔 금지) |
| B06 | BTC | 2026-09-18 fixture(B05 안) | v3.1 |
| B07 | BTC | 2025-08-06~2026-07-31(확정 2026-09-24) | CORE_BO50 `v51_out.json` `splits.TEST` |
| B08 | 4심볼 | 2025-04-01~09-30 LAB FINAL · 2025-03-27~31 격리 | D-34 |
- 추가 시드: zoo EXPOSED · trials 계보 import.
- **historical FINAL(D-35 a)**: Kraken 2018-01-01~2019-12-31 BTC/ETH/XRP(현물 USD, H1 tier) + 미노출 Binance perp 셀(BNB, 2021-06-02 이전 ETH/SOL/XRP — 노출 여부는 grep으로 확정)을 한 번의 개봉에 묶어 잠근다. 조건: 셀 안 지도·체결 모의는 같은 venue 시리즈 · 4H는 Kraken 1h native에서 결정적 리샘플 · 1H 결측률 > 5%인 (심볼, 연)은 `DATA_UNAVAILABLE` · 1m 결측은 봉 단위 5m 폴백 태그 · 비용 = Binance 선물 fee · 펀딩 0.01%/8h 지불 가정 · mark = last 1m(B_RECONSTRUCTED). 선행 = LAB prereg v2(ERA-A 축소, OWN-M).
- 원장: `config/v3/holdout_ledger.jsonl`(git 추적, 행마다 `prev_sha256`). 시드 = `crypto_etl holdout seed` 1회. 이후 쓰기 = `crypto-runtime holdout {open,freeze,declare-forward}` 단일 writer.

| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C10-11 | 시드: BURNED B01~B08 · zoo · trials · FINAL 잠금 행(시간창 [t0,t1), venue 무관) · 체인 | `python/src/crypto_etl/holdout.py`, `config/v3/holdout_ledger.jsonl` | `chain=ok final_locked>=1` · T134(로더 거부는 C20-11) |

### I21 · H1 레이크 (20%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C20-01 | H1 정본 = Binance USDT-M perp 1m. 기존 `data/replay/datasets` 인벤토리, BNB 전 구간과 2026-07-31 이후 공백만 공개 GET(승인·예산 확인 뒤) | `python/src/crypto_etl/sources/binance_vision.py` | 다운로드 매니페스트 |
| C20-02 | Python staging(`data/lake/_staging/<job_id>/*.arrows`) → `crypto-runtime lake ingest` → Parquet + `data/lake/_manifests/<venue>.json`(인계 형식 `schemas/lake/staging_job.v1.json`) | `crypto-store/lake/*` | `integrity=PASS` |
| C20-03 | coverage matrix(심볼×TF×연도×tier, 시작·끝·결측률). '5년' 대신 '공통 coverage 시작일 ~ 잠금 경계' | `capability_matrix.py` | 리포트 |
| C20-04 | 레이크 무결 반례 | I21 | T04 T05 |
| C20-05 | 09-18 fixture tape 별도 매니페스트. 1m이 없으면 T42 강등을 기대값에 명시 | I21 | 매니페스트 |
| C20-06 | Kraken 교차검증 리포트(판단 입력 금지) + D8 코어 페어 추출분 적재(FINAL 셀은 잠금) | `kraken_ohlcvt.py` | 리포트 |

### I22 · domain·수치·시간·봉 SSOT + store (20%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C20-07 | domain 계약 전부 + `enum Symbol` + `AuthorityState` + `FORBIDDEN_CONFIG_PREFIXES` + `stream_registry.rs`(R1~R11) | `crypto-domain/src/*` | T45 T105 |
| C20-08 | 수치·시간·정준 해시 교차 golden(Python ↔ Rust 바이트 동일) | `num.rs time.rs canon.rs`, `crypto_contracts` | diff 0 |
| C20-09 | lake reader(Int64 시각 거부, tz 정규화) + content_hash seal + arrow_compat golden + DuckDB 읽기 전용 | `crypto-store/lake/*` | T114 T124 |
| C20-10 | bars·PIT: 봉 시리즈 해시 2회 동일, PIT revision | `crypto-data/bars/*`, `pit.rs` | T01 T02 T38′ T115 |
| C20-11 | 잠금 창을 open 사건 없이 읽으면 에러 | `crypto-store/holdout.rs` | T27′ T123 T134 |
| C20-12 | `StorageBudget` preflight(여유 ≥ max(10GB, 1.5 × 예정량)) + 레지스트리 밖 스트림 핸들 생성 불가 | `crypto-store/retention/` | T111 |

### I20-e · Arm A 봉인 원장 COLD (20%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C20-13 | Arm A 봉인 원장을 I20-f 기능으로 Parquet ZSTD export → 행수·해시 대사 → COLD 이동(원본 삭제는 별도 승인) | `crypto-runtime archive` | `archive verify` |

### I23 · 지도 생산자·구역 (30%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C30-01 | 생산자 5종 + PIT available_at | `crypto-map/{pivots,cluster,profile,period_levels,naked_poc,round_levels}.rs` | T49 |
| C30-02 | sTF 뷰 7단계, blocking 판정표, 등급, T1 선택 | `views.rs blocking.rs zone.rs` | T62 T63c T64c T65 T66c T77 T78 |
| C30-03 | 대상을 'MO1 < 24개월 ∧ D1 ≥ 365' 한 경우로 줄인 T41 | 〃 | T41 |
| C30-04 | 독립 오라클 parity: W1·MO1·D1 = Binance 1w/1M/1d 원본 봉, 기간 레벨 = DuckDB SQL(UTC) | 리포트 | mismatch 0 |
| C30-05 | Python 참조 parity: 기존 생산자(swing·VP)만 | `pycompat.rs`, `scripts/research/golden_export_map.py` | mismatch 0 |
| C30-06 | revision 시계열 재생 = 일괄 계산 결과 | 〃 | — |
| C30-07 | `perf map` release 측정 | — | 리포트 |

### I23-d · 지도 밀도 보고 (30%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C30-08 | 5심볼 × 1H/4H × 전 이력: blocking 간격/ATR 분포, 예비 ROOM_FAIL | `python/src/crypto_research/density.py` | 리포트(하한 미달 = D-32) |
| C30-09 | FX-0918-A 03:00 지도 뷰 재현(보고) | — | 리포트 |

### I30-a · 기존 관리 코드 이관 감사·동결 (30%)
- 원천은 문서가 아니라 실제 runtime 코드: `00_auto_trade/src/auto_trade/position/*.py` 29파일 + risk/management + execution/protection + entry/{lifecycle,premise,invalidation} + setup/geometry_primitives + structure/swing + kill.py flatten 정책 + manage_execution kill-exit.
- 판정 5등급: KEEP-AS-IS / PORT-SEMANTICS / ADAPT / DEMOTE-TO-EVIDENCE / RETIRE-RESEARCH. 각 심볼에 `legacy symbol → v3 owner → semantic delta → golden vector → 제거 조건`을 STRATEGY §14 처분표에 기록.
- 필수 점검: no-retreat+position revision/CAS · proof-preserving add 수량 상한 · add 합산 청산/feasibility · protection debt · partial/runner · profit barrier rejection · structural/thesis invalidation · secondary same-direction add · charter/policy pin · boot reconcile fail-closed · exactly-once/accounting/recovery.
- 문서에만 있고 live 미주입인 `playbook.py` 같은 항목은 가동자산으로 승격하지 않는다. 실제 importer·composition·테스트로 확인한다.

| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C30-10 | 처분표: runtime-reachable 관리 심볼 누락 0. T12 T13 T15 T17 T21 T31 T32 T35 T36마다 legacy source 또는 `NEW` | STRATEGY §14 | `undisposed=0` |
| C30-11 | 소비 ID별 golden vector 목록 동결 + `legacy_git_sha` 고정(C10-14 뒤) + `cases.jsonl` | `tests/v3/golden/primitive/*` | 목록 |
- **I30은 이 freeze 전에 시작하지 않는다.**

### I24 · 레벨 상태기계 (40%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C40-01 | LSM 21행 | `crypto-map/lsm.rs` | T50~T58 |
| C40-02 | 역할·히스테리시스 반례 | 〃 | T61 T107 T108c |
| C40-03 | 결손·갭, 가격 원천 표 | 〃 | T94 T95 |
| C40-04 | APPROACH 사건, PROVISIONAL, 역할 전환 이력 | 〃 | T30c T33c T34 |
| C40-05 | 전이 키 멱등, 에피소드 기하 동결 | 〃 | — |
| C40-06 | barrier·전순서 키: 셔플해도 같은 해시 | `crypto-data/barrier.rs` | T92c |
| C40-10 | FX-0918-A LevelEvent 시각표 재현(보고) | — | 리포트 |

### I25 · 추세·정렬·rank (40%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C40-07 | 추세 5상태·성숙도, T09(v3 문구) | `trend.rs` | T09 T76 |
| C40-08 | 정렬·BTC 컨텍스트·rank 전함수·TRANSITION | `alignment.rs`, `crypto-scenario/rank.rs` | T74 T75 T109 |
| C40-09 | EXHAUSTED 태그 | `trend.rs` | T29b |
| C40-11 | `perf step --stage map` | — | 리포트 |

### I26 · ScenarioBook (50%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C50-01 | 카드 4종·짝·주/부·TTL·revision | `crypto-scenario/{book,cards,pairing,ttl}.rs` | T30 T59 T60 |
| C50-02 | 여지 게이트 | `room_gate.rs risk_geometry.rs` | T29a T40c T63 T64 T66 |
| C50-03 | stages[]는 실구조 앵커가 있을 때만, 목표·러너 | `cards.rs` | T08c T37c |
| C50-04 | 중복 가드·심볼 중재·5심볼 배분 | `arbitrate.rs` | T70 T71 T72 |
| C50-05 | 능력 결손 태그 | `tags.rs` | T42c |
| C50-14 | 조기 경제성 보고(아래) | `crypto-runtime replay --stage scenario`, `python/src/crypto_research/early_edge.py` | 리포트 |
- **C50-14(조기 경제성)**: map·scenario만 돌린다(캠페인·섀도우 0). 범위 = 5심볼 × {1H, 4H}, 창 = BURNED ∪ RESEARCH만(VALIDATION·FINAL은 로더 거부, T27′·T134).
  - 카드별 산출: 생성 시각 · 정렬 · rank · 생성 시 net_room_r · T1_near · E · TRIGGERED 시각 · TRIGGERED 뒤 1m 봉에서 먼저 닿은 쪽(T1_near / E / horizon_bars 안 미도달 TIMEOUT). 같은 1m 봉에 둘 다 닿으면 E 선도달(보수).
  - 리포트: (심볼, sTF, 정렬)별 n · T1 선도달률 p̂(Wilson 95%) · E 선도달률 · TIMEOUT률 · 중앙 net_room_r W̃ · 월당 카드 수.
  - 계속 조건(사전 등록): WITH ∧ PRIMARY 카드를 합쳐 `n ≥ 30 ∧ p̂ ≥ 1/(1 + W̃) − 0.05`. n < 30 → D-32 결정 요청. p̂ 미달 → 60% 착수 전 D-24·D-32 결정 요청, 막대는 50%에 멈춤.
  - 한계: 체결·러너·비용 경로를 뺀 필요조건 선별이며 M 판정이 아니다. 결과로 R07-a를 설계하는 것은 RESEARCH 창에 한한다.

### I27 · 트리거·레시피 (50%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C50-06 | 트리거 13 사건(ε·소비 키·유효시간·ORDER_AMBIGUOUS) | `trigger/*` | T06 T10 T11 T18 |
| C50-07 | 추격 금지·intent | `intent.rs` | T33 T67 T68 T69 T97c |
| C50-08 | 패키지 스키마·컴파일러(TOML → 검증 → 동결 → fingerprint → `.spkg`)·레시피 9종(A·A5·A6·C2·B·BM2·C1·L1·S) | `recipe/*`, `strategies/schema/strategy_package.v1.json`, `strategies/packages/` | — |
| C50-09 | 증거 제공자 3(RF3·RF4·RF6) + I30-a 목록 중 I27 golden 전부 PASS | `evidence.rs` | golden PASS |
| C50-10 | Tier A 패키지를 추가해도 코어 수정 0 | — | diff |
| C50-11 | FX-0918-A 카드 결정표 1회(T100, 비게이트, 사전 등록 config_hash). 예상 = 1H·4H 카드 0건. FX-0918-B 주입 벡터는 T101(80%) | — | 리포트 |
| C50-12 | `perf step --stage scenario` | — | 리포트 |
- Recipe는 Campaign 공통정책을 조일 수만 있고 완화할 수 없다. 옛 detector 수치는 `# unverified initial`.

### I28 · 미세구조·SCOUT (60%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C60-01 | 미세구조 6종(CVD·OFI·테이커·흡수·재적재·1m 스윕). OFI = 1m 롤업, 원시 저장 0 | `crypto-scenario/micro.rs` | T03c |
| C60-02 | SCOUT 타이밍 + 결손 강등: BOOK만 결손 → 1m SWEEP_RECLAIM SCOUT 허용·경계 고정가, 1m·BOOK 모두 결손 → 5m SCOUT, 두 경우 CONVICTION 25% 정상 | 〃 | T42 T136 |

### I29 · 자본·리스크 (60%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C60-03 | u(P) 분모, R0_plan/R_filled. 미실현 이익은 R0_plan을 늘리지 않고 미실현 손실은 줄임. 수량 = 거래소 stepSize 양자화 교차 golden | `crypto-campaign/sizing.rs` | T36c T96 T102 T126 T132 |
| C60-04 | p* 정확 선형식 | `sizing.rs` | T98 |
| C60-05 | feasibility: E 기준 청산, `risk.max_leverage`·ISOLATED, L*(E-먼저 조건을 만족하는 최고값, L* < 1 → DENY), MMR = 버전된 정적 config(BNB 0.010, provenance C) | `feasibility.rs`, `config/v3/` | T14 T84 T131 |
| C60-06 | BUILD 예약·PYRAMID 한도·미체결 예산 이월 금지 | `reservation.rs` | T16 T83 T37 T40 T08 T73 |
| C60-07 | 승인 비공개 생성자·kill epoch, protection debt, genesis AuthorityState = KILL_ENTRIES | `approval.rs protection_debt.rs` | T43c T44c T19c T23 T127c |
| C60-08 | 손실 ≤ R0 계획 | — | T46 |
| C60-09 | I29 golden 전부 PASS | `tests/primitive_golden.rs` | golden PASS |
| C60-10 | `perf step --stage campaign` | — | 리포트 |

### I30 · 관리 문법·회계 (70%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C70-01 | thesis-health 4층 + 결정 목록 R0~R19 전함수 | `manage.rs thesis_health.rs` | — |
| C70-02 | T 사건×정렬 매트릭스. R7(상위 TF 반대 구조 확정, 구역 유지) = THESIS_DEGRADE(EXIT 0·runner 0·PYRAMID 0, 이후 짝 발화 때만 EXIT) | `manage.rs` | T79~T81 T17 T35 T90 T91 T133 |
| C70-03 | 보호 2선·ratchet·no-retreat CAS | `ratchet.rs` | T31 T32 T103 |
| C70-04 | PYRAMID 식·BUILD/PYRAMID 분리 | `pyramid.rs` | T12 T13 T15 T36 |
| C70-05 | HOLD_CHECKPOINT, 이벤트 창, kill 2종, fingerprint 2등급 | `checkpoint.rs` | T87 T85 T86 T88c T89 |
| C70-06 | entry_card_pin ≠ current, 승격 | `promotion.rs` | T07 T99 T106 |
| C70-07 | 부분체결·체결 PnL 회계 | `accounting.rs` | T21c T24c |
| C70-08 | 회계 항등식(Money e16 exact) | 〃 | — |
| C70-09 | I30 golden 전부 PASS | — | golden PASS |
| C70-10 | 절제 arm ①~⑱을 config 변형으로(⑰ R7 EXIT · ⑱ PB04 부 카드 포함). 코드 분기 0 | `config/v3/ablation/` | T108 |

### I31 · 섀도우 집행 (80%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C80-01 | post-only·페그·시간 상자·cancel/replace | `crypto-shadow/limit_policy.rs` | T97 |
| C80-02 | 3-arm·부분체결 | `arms.rs fills.rs` | T19 T20 T21 |
| C80-03 | 보호 판정기 = 상주 stop 모형 + purity + mark 폴백 사슬(4원천 결손 중 E 관통 → 먼저 복구된 원천으로 소급 체결, 재체결 0) | `protection.rs` | T47 T82 T129c |
| C80-04 | 비용·펀딩·역사실 | `costs.rs counterfactual.rs` | T24 |

### I32 · 원장·재생 (80%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C80-05 | 원장 writer: `data/runtime_v3/ledger.sqlite3` 단일 파일 순수 append, lockfile + `BEGIN EXCLUSIVE`, 행 ≤ 16KB, P0 레인, 체크포인트는 원장 밖, 회전은 조건부(I34-b) | `crypto-store/ledger/*` | T116 T117 |
| C80-06 | 재생·DecisionHash 체인·Golden Decision Tape(2회, 스레드 수, debug vs release) | `crypto-runtime/{replay,chain}.rs` | T38 |
| C80-07 | 커널 순서·복구 반례. 같은 1m 경계에서 E_rt 관통과 R6 동시 → 보호 먼저, R6 no-op | `kernel.rs recovery.rs` | T92 T93 T104 T27 T130 |
| C80-08 | 퍼널 항등식(관측 적격 = Σ 탈락 + 종결 + 진행 중) + FX-0918-B 재현 | `funnel.rs` | T101 |
| C80-12 | `perf replay` | — | 리포트 |
- 재생 run은 시작 전 preflight(I20-f)로 자기 LRU 20GB를 정리하고, 연속 실패 N틱이면 중단하며 실패 run은 요약·식별자만 남긴다.

### I32-p · crypto-py (80%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C80-09 | crypto-py 바인딩·휠 스모크 | `rust/crypto-py`, `python/tests/test_crypto_py_smoke.py` | `passed` |

### I34-a · 공개 ingest·기록기 (80%, 20% 뒤 착수 가능)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C80-10 | `live` 공개 ingest + capability census가 호스트 실측과 일치(bookTicker·depth READY, markPrice·kline·aggTrade WS MISSING → REST) + 능력 진동 반례 | `live/*` | T118 |
| C80-11 | capture-only 기록기 24h(기동 승인). bytes/day 실측으로 B_v3 가정값 교체 | 데이터 플레인 | 리포트 |

### I38-a · 컨텍스트 층 ① 기존 v3 부품 연결 (90%, I33 선행)
- 대표님 2026-09-27: 목표 = 실제 트레이더의 탑다운(상위 구조 → 거시·일정 → 포지셔닝·청산맵·옵션 → 뉴스 → 시나리오 → 실시간 진입), 외부 유료·2차 가공 정보는 무료 원천을 모아 직접 가공. 컨텍스트는 시나리오 생성·순위·강도 입력이며 주문을 직접 내지 않는다. 각 항목은 I33 절제 on/off로 존치를 정한다.

| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C90-14 | 무료 아카이브(펀딩·metrics 5m·aggTrades → 1m) 적재, 원본 삭제, PIT `open + 1m + publish_lag` | `python/src/crypto_etl/lake_context_*`, `crypto-store/src/lake/context_rows.rs` | `tests/context_layer.rs` |
| C90-15 | 실제 펀딩·RF3/4/6 증거·체결 흐름 미세구조·ATR 5m를 커널 입력으로 + 절제 ⑳㉑㉒ + golden 재동결 | `crypto-runtime/src/replay/context/` | `session_20260927_v3_i38a.md` |

### I38-b · 컨텍스트 층 ② 포지셔닝·자체 청산맵 (90%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C90-16 | 포지셔닝 라이브 수집(바이낸스 롱숏 3종·OI 이력·테이커 비율·펀딩) + Hyperliquid 공개 포지션 | `live/*`, `crypto_etl` | PIT·결정성 |
| C90-17 | 자체 청산맵(Rust) = 지도 생산자 7(강도 보정자, 레벨 생성 없음), 유료 히트맵 대체 | `crypto-map` | 절제 on/off |

### I38-c · 컨텍스트 층 ③ 거시 (90%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C90-18 | 달력 → `macro_windows` 생산자(D-30) + 발표 전 컨센서스 저장(§18 서프라이즈 z, vintage) | runtime·`crypto_etl` | T85 · T48 |
| C90-19 | 거시 레짐(규칙, Rust: 주가지수·달러·VIX·10년물) → 카드 증거 `MACRO_REGIME`(순위 미사용, §21-2 컨텍스트 축) | `crypto-scenario` | 절제 on/off |

### I38-f · 컨텍스트 층 ③ 보완: 거시 서프라이즈 (90%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C90-23 | Kalshi 예측시장 내재 기대치(`MARKET_IMPLIED`, 발표 − 1h 이전 마지막 시간봉) + FRED 초판 실제값(발표일 vintage) → z(엄격히 이전 이벤트만으로 σ, 최소 표본 미달 ABSTAIN) → 카드 증거 `MACRO_SURPRISE`(발표 뒤 24h, 기록 전용) · 절제 ㉖ | `crypto_etl/macro_{expectation,actual,surprise}*`, `sources/kalshi.py`, `crypto-scenario/src/macro_ctx/surprise.rs` | PIT·가드 시험 |

### I38-d · 컨텍스트 층 ④ 뉴스·공시 (90%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C90-20 | Ollaya 상주 분류(§19 enum+확률, 텍스트 도착 시만) + Ollama 유휴 시간 배치(인용·근거) → `EVENT_IMPACT` 태그, 출력 원장 저장(재생 재호출 0) | §19 경로 | 분류 정확도·폴백률·지연 p95 |
| C90-21 | 숫자 브리핑(위험·미장·BTC 상황) = 규칙 계산 + 템플릿 자연어(LLM 없음) | surface | 리포트 |

### I38-e · 컨텍스트 층 ⑤ 옵션·여러 거래소 (90%)
| check | 작업 | 파일·모듈 | T·증거 |
|---|---|---|---|
| C90-22 | Deribit DVOL·감마 벽 · Bybit·OKX OI·펀딩 합산 · 코인베이스 프리미엄 | `live/*`, `crypto_etl`, `crypto-map` | 절제 on/off |

### I33 · 검증 사다리 (연구, 경제성 게이트)

2026-10-01: ② 완료 뒤 R10에서 실행 신원/진단을 정합시킨 후 정식 사다리를 이어간다. 아래 C90-01~08은 **기존 연구 check ID를 보존한 것**이며 현재 90% 플랫폼 check 집합에는 포함하지 않는다. 기존 단독/가설/격자 결과는 존재하지만 현행 커널의 최종 성과·동결 적격·M1 판정으로 전용하지 않는다.
- **FINAL 개봉 전 확인(2026-09-24 holdout 시드 때 발견)**: 2026-08-21 데스크가 BTC 일봉 전체 이력(2019-09-08~)을 레벨 계산 문맥으로 읽은 기록(`pipeline/results/session_20260821_atlas_desk_ui_redesign.md:183`)이 HF1-KRAKEN FINAL(BTC 2018-01-01~2020-01-01)과 일봉 단위로 겹친다. 성과 열람이 아니라 노출로 보지 않았으나(B05 정의), 개봉 전에 astra 채널로 판정을 받는다. 다른 심볼 열람 여부는 미확인.
| check | 작업(순서 고정) | T·증거 |
|---|---|---|
| C90-01 | ① 자료 무결, ② 지도 parity 재확인 | 리포트 |
| C90-02 | ③ H1 5심볼 standalone(RESEARCH 창, 잠금 창 제외) | 리포트 |
| C90-04 | ④ 절제 6+10축, ⑤ 레짐, ⑥ 비용 스트레스(arm ③), ⑦ 공유 자본(가용 심볼 시간 가변 가중), capability tier별 활성 레그 표 | 리포트 |
| C90-05 | 동결 적격(A): DSR > 0.95(N = trial 행 수), PBO < 0.5 → 동결 사건(fingerprint·config_hash·recipe_set_hash·calibration) | 원장 `FreezeEvent` |
| C90-07 | M0 판정 = PASS | 리포트 |
| C90-08 | ⑧ historical FINAL 1회 개봉 또는 forward 창 [T_f, T_f+n\*) 선언. M1 상태와 귀속 축 기록 | 원장 행 |
- BTC 2026-09-18은 `CONTRACT_REGRESSION_FIXTURE`로만 쓴다. 복기 문서의 27.7R/35R 가정은 M1·튜닝·holdout 성과에서 제외한다.
- DSR·PBO 불합격이면 동결 사건을 쓸 수 없고 격자도 바꿀 수 없다. 새 사전 등록이 필요하다.

### R05 · 보정 (연구)
- evidence_score 버킷별 실현 · 강도 튜플 vs 반응 · 접근 성격 가설 재검증(표본 3일 → 5년) → calibrated_probability 셀 승격 기준. check = C90-03(R07-a와 공유, walk-forward artifact).

### R07-a · 사전 등록 격자 (연구)
- 선택 가능한 설정 = DSR의 N = **38개**. 기준 설정에서 1요인씩 바꾸고 상호작용 모서리 4개만 예외. 축: 기준 1 · room_min_r 3 · mgmt.emergency_m 2 · 러너 ⑦ 3 · ⑧ 1 · ⑨ 1 · map.core_cap 2 · map.fatigue_tau_max 2 · ⑭ 1 · map.link 2 · 페그 ⑩ 3 · mgmt.k_trail 2 · horizon 2 · κ 2 · ⑰ R7 EXIT 1 · ⑫ 1 · 모서리 4 · lsm.eps_k 2 · lsm.n_arm 2 · ⑱ 1. 값 = STRATEGY §12.
- 선택 기준(사전 등록): RESEARCH 창 D-1식 일 로그수익 하한(arm ③)의 DSR 조정값 최대, 동률이면 바뀐 파라미터가 적은 쪽. VALIDATION에서는 선택안 vs 기준 1회만.
- 나머지 파라미터는 `# unverified initial`로 고정하고 R07 잔여(M1 뒤)로 둔다.

| check | 작업 | T·증거 |
|---|---|---|
| C90-03 | 격자 38개 사전 등록(결과를 본 뒤 변경 금지) + R05 walk-forward artifact. 목록 밖 config_hash 재생 요청 → 거부 | T135 |

### I33-p · 동결 사건·검정력·forward 선언 (연구)
- M1 판정 대상 = `policy_fingerprint`(SemanticFingerprint에서 `latency_model_version`을 뺀 해시; latency는 Tape 속성) 중 capability mask = **H1 tier**{BOOK: MISSING, aggTrades 수신시각: MISSING, TEXT: MISSING, mark: A_OFFICIAL 아카이브 또는 B_RECONSTRUCTED}. full-tier 정책은 H1의 M1 PASS를 승계하지 않고 해당 경제성 평가 전에 자기 동결/forward 창을 선언한다. I34-b 구현의 선행이 아니다(D-40).

| check | 작업 | T·증거 |
|---|---|---|
| C90-06 | 검정력 등록: σ̂_ℓ, VIF, n\*, MDE_FINAL을 holdout 원장에 기록 + H1 mask fingerprint 등록 | 원장 `PowerRegistration` |

### I34-b · 24/7 shadow 코어 (90%)
- **2026-10-09 종료 지시 후 마감:** owned 복원 직후 기존 revision 정리를 적용했고 관련 통합 확인·release 빌드는 통과했다. 새 release의 00:23 재개는 원래 상태 복원 후 53.074초에 저장 용량 상한으로 실패했다. 원장seq1520·chain1475·DecisionHash는 보존됐고 새 판단/저장0이다. 최종 ctl은 미가동·lease 해제다. 대표님 지시대로 현재 변경을 커밋하고 작업을 종료한다. 뼈대 완료가 아니며 저장 여유 확보·실제 최신 판단/봉인/정상 재개·장기 인수는 남는다. 상세=`pipeline/results/session_20261008_framework_recovery.md`.
- **장기 보존의 실측/정적 경계(2026-10-08 21:31):** 원본 CP의 CORE5 지도 owner는 원천 봉147,315개(JSON40,644,900B), 구역14,385개 중 해체12,303·활성2,082, 현재 swing reaction22,601/touch18,657개를 보유했다. 미충족 naked watch는 인증된 구성원 대사상107개다. 축약 전후 현재 facts/재복원과 원본 SHA는 동일했다. `OwnedSeries`의 vector 인덱스·Wilder recurrence·pivot/held 참조는 절대 offset/연속 계산 상태/원본 prefix 인증과 함께 다뤄야 한다. 해체 구역은 배열/색인/마지막 revision에 남지만 현재 카드 reader는 살아 있는 구성원의 부모를 읽으므로 종결 기록 축약과 활성 pin/발급 ID 보호를 함께 검증한다. 스윙 구성원/반응의 임의 TTL로 매매 의미를 바꾸지 않는다. 한 점의 component 수치이며 장기 증가 정지/RSS/물리 CP plateau는 미인수다. 구체 표·코드 경로·명령은 동일 복구 결과 문서를 따른다.
- **2026-10-08 19:54 원본 파일 계측:** 실제seq1519 CP 읽기에5,000ms 측정용 중단을 걸어5,001ms에 후보를 반환하지 않고 종료했다(단일 표본). 원본 CP/DB/WAL/config SHA가 같았다. 전체 test target compile·선택 clippy/safety 및 최종 catchup6건을 마감했다. 중단 보강 release 빌드 중, 전체 동기 구간/운영120초 인수는 별개다.
- **2026-10-08 19:47 복구 중단 후속:** 공유5초 stop-file probe를 직접/참조/packed artifact·basis 색인·심볼/owner 복원·Tape/WAL 경계에 연결했다. 중단 후보 폐기와 완료 cut의 원본 재복구/중복0, 마지막 CP 쓰기 보존을 격리 확인했다(복구100 PASS/36개월 원본 fixture1건 제외, 저장20 PASS, bootstrap2 PASS).19:13 release에는 지도/분봉 보존까지만 포함된다. 모든 동기 구간의120초 종료·운영 배포/재개 인수는 계속 열린 상태다. 승인14개/grace·장기 owner/전체 RSS 경계는바꾸지 않았다.
- **2026-10-08 18:50 분봉 owner 후속:** 진입/비용 소비자만 같은SSOT의M5/M15 집계 범위를 사용하고 필요한6일 feed/64개 비용 봉은 유지한다. 원본10개 집계기 DTO12,554,278→61,844B·분봉30,590→140개 및 재복구 동일을 확인했다.72일 출력/늦은 gap 비교·19일 실제 파일 복원과 보존 상한·부분 체결 전체 CP/6,200cut 동일을 검증했다. default full 집계/v1 계약과 운영 원본은 유지한다. 운영 배포와 전체 owner plateau 인수는 남는다.
- **2026-10-08 18:12 지도 후속:** 초기 seed와 이후 cut의 원래 생산 batch마다 현재 revision을 보존한다. 첫 장기 seed 용량 실패를 같은 cap 안에서 수정했고, 1,120일 BTC/ETH·6,200cut의 자연 발생 부분 체결에서 물리 CP→owner 폐기→인증 복원→후속 package swap/보호/관리와 전체 DecisionHash·원장 chain 동일을 확인했다. 기존32MiB 시험 text 상한을 유지했다. 소스/격리 인수이며 운영 배포·봉/ATR/cursor 및 다른 owner의 장기 경계·전체 RSS plateau는 아직 아니다.
- **2026-10-08 복구/저장 후속:** 같은 genesis의 실제 재개→현재 cut→21,879ms 정상 정지까지 확인했다. 이후 catalog·P3 감사 소비/생산자·원본 대체 CLI·WAL 포함 COLD inventory를 소스/격리 검증했다. 대표님은 검증된14개 CP 원본만24h grace 종료(10/9 13:50:07.911 KST) 뒤 재검증하여 제거하도록 승인했다. 현재 원본 제거0B이며 해당 처리·운영 P3 ACK·새 binary의 재개/봉인과 COLD 전체 복구는 남는다. 아래10/5의 미배선 문구는 초기 이력이다. 최신 코드/운영 근거=`pipeline/results/session_20261008_framework_recovery.md`.
- **owner 메모리의 다음 인수 경계:** native `DriverHistory::prepare`의 기존 facts 해제 뒤 현재 revision을 보존하는 정리를 구현했다(2026-10-08). 번호를 마지막 절대 revision의 checked successor로 바꿨으며 누적 encoding2/연속 suffix encoding3을 구분하고 borrowed replay의 축약 이력 수입을 거부한다. 371일 seed+32시간 전체 전이/DecisionHash 비교와 원래 운영 CP의 CORE5 현재 facts/축약 재복구를 확인했다. 해당 stream DTO 직렬화887,468,214→75,818,053B는 운영 RSS·물리 CP 감소율/장기 plateau가 아니다. `MapStream::OwnedSeries` bar/ATR/run은 누적되고 pivot 반응/held cursor와 복원 인증은 원래 봉 인덱스를 참조한다. 보존 밖 source의 압축 보관/참조, Wilder recurrence carry·gap·절대 cursor, 현재/활성 pin의 revision closure와 살아 있는 zone/member를 함께 다뤄야 한다. 정리 경계 전후·CP→cold restore·장기 캠페인 관리를 같은 판단/효과와 대조하고, 충분한 반복 경계 뒤 owner별 bytes/RSS/CP 증가 정지를 실측한다. 초기 seed/복구 peak·배포와 전체 owner rebase는 아직 완료하지 않았다. 원본 삭제나 상한 상향으로 대체하지 않는다.
- **2026-10-05 판단 세션 부분 인수:** `execute_decision_recorder`가 기존 수신 루프의 sequencer·capture sink를 재사용하여 `DecisionSession`의 CORE5 확정봉/마크 barrier를 같은 owned Kernel로 전달한다. caller 실제 관측 시각으로 닫힌 cut을 원래 receipt/순번과 함께 저장하며, 동일 TapeWriter의 atomic append 뒤에만 커널을 호출한다. 큰 cut은 bounded chunk+전체 내용 seal, 혼합 capture Tape는 전체 기대 순번을 확인한 뒤 exact cut만 복원한다. 무수신 S1/S2 timer 완성·S3 독립 readiness·늦은 R3의 S4 보존(v47)을 포함한다. 실제 임시 Tape/SQLite 재생 행/hash 일치와 실패 latch를 확인했다. CLI seed/고정 resident 신원/full-state+suffix 복구, context/authority·supervisor·R9·projection은 아직 열린 경계다. `record --run`은 capture-only이며 실제 기동/성능/경제성 인수로 표시하지 않는다. 증거 = `pipeline/results/session_20261005_live_decision_session.md`.
- **2026-10-05 입력 경계 부분 인수:** `crypto-data::orderbook`의 bounded snapshot/diff 복원과 `live::books`의 epoch/request/census·소비 revision을 연결했다. 기존 recorder의 단일 dequeue에서 공개 snapshot을 요청하며 원시 depth 저장은 0이다. `RecorderCore::execute_decision_cut`는 정확한 barrier/typed payload/top-20을 Tape에 먼저 append하고 공통 Kernel을 호출한다. 실제 격리 Tape/SQLite→재생 전이 일치, 기록 실패 시 kernel 미변경·후속 호출 거부를 확인했다. `record --run`은 아직 capture-only다. 다음 = 정상 bar/authority barrier와 full-state recovery를 소유하는 상주 caller, R9 개별 체결의 공개 호가와 일치하는 수량 계약, projection/desk. 전체 C90-09~12 완료나 외부 전달/경제성 증거로 전용하지 않는다. 증거 = `pipeline/results/session_20261005_live_depth.md`.
- 선행 = I39·I42·I43·I44의 기술 측정·안전·패키지·복구 계약. M1 선행 없음(D-40). 참조 패키지 capability mask를 명시적으로 핀하고, H1과 full-tier 성과를 섞지 않는다.
- 기존 capture-only recorder를 데이터 수집 경로로 재사용하여 공개 수신→입력 시점/순번→Tape WAL→Kernel::step→원장/effect→projection→checkpoint를 하나의 상주 경로로 연결한다. collector가 살아 있다는 사실을 자동매매 환경 가동 증거로 쓰지 않는다.
- live census→실제 STORAGE/capability·freshness 입력을 커널에 전달하고 supervisor 장애 시 신규 위험 차단·기존 보호/청산 유지, 중복 시작/종료·inbox 재처리·AuthorityState 대사를 검증한다.
- semantic outbox 보존/상한/월별 봉인·호가/Tape·projection 저장 상한·W1~W5를 runtime 정비에 연결한다. compaction orphan은 소유/manifest/hash를 확인하여 보고하고 승인 없이 삭제하지 않는다. 디스크 고갈 시 증거 없는 효과를 만들지 않는다.
- ctl 진단은 Arm A 상태와 새 Rust authority를 구분하고 불일치/판정 불가를 표시한다. 로그 tail은 전체 330MB 파일 로드와 `[-0:]` 동작을 수정한다. 봇 기동·중지 권한 및 단일 진입점은 유지한다.

| check | 작업 | T·증거 |
|---|---|---|
| C90-09 | checkpoint·recovery, supervisor 보호전용. 정합 전 신규 0 | T26 T39 |
| C90-10 | 운영자 inbox → AuthorityChanged, kill 원천 1개(`operator_command`), 첫 부팅·inbox 판독 불가 반례. **착수 조건(C10-14 safety 검수 2026-09-24 defer 3건)**: ① `./ctl bot status`가 Arm A epoch와 v3 AuthorityState를 나란히 보이고 불일치면 경보 ② trip/clear의 Arm A 기록과 inbox 기록을 직렬화(Arm A `BEGIN IMMEDIATE`를 쥔 채 inbox 기록, inbox 실패여도 Arm A 커밋) — 동시 명령에서 순서 역전 방지 ③ reducer가 FLATTEN 뒤 CLEAR 없는 ENTRIES를 받아도 FLATTEN 유지(STRATEGY RISK-06) 시험 | T43 T44 T88 T127 T128 |
| C90-11 | 저장 정비 태스크: I20-f 함수를 정비 태스크로 이관(OS 예약 해제) · 봉인 · compaction · TTL · 원장 회전(조건부) · 워터마크 W1~W5 · ballast | T112 T113 T119 T120 T121 T125 |
| C90-12 | 성능 예산 잠금값 기록 | 리포트 |

### I35 · crypto-surface + 데스크 + 텔레그램 (100%)
- 스택: Rust `crypto-surface`(Axum read model · WS 델타 · `ui/desk` 정적 dist 서빙 · 명령 경계) + **Svelte 5 + Vite + TS(pnpm)** `ui/desk`. Python 화면 서버 0. 화면 구성·기능 = §6.
- 참고(읽기만): 스톡봇 대시보드 구현 · rewampui(글자 모션·로딩창·앱 실행창·위젯 박스·팝업).
- 초기 조사의 빈 Surface/preview-only 상태는 과거 이력이다. 10/8에는 실제 Surface/Desk 배포와 native projection 후보 평가/why-not 연결·브라우저 검증을 진행했다(`session_20261008_framework_recovery.md`). 새 native 후속의 실제 재개·명령 ACK/권한 대사·운영 F05/I45/I46 인수는 여전히 필요하며 화면 존재만으로 I35 전체 완료를 판정하지 않는다.
- 구현 순서: I41부터 package pin/registry generation·국면/시나리오/조건/관리 사유·authority/capability·ledger ref가 담긴 readmodel 계약 → crypto-store projection writer → Axum snapshot/API/WS delta → Svelte 셸 및 §6 기존 12축 → why-not/캠페인 관리/패키지 registry 화면 → operator command 감사/거부/중복/재연결.
- 화면에는 현재 활성 패키지와 열린 캠페인 핀 버전, 기술 적격과 경제성 상태, 패키지 전환 시 새 판단/기존 캠페인 적용 범위를 각각 표시한다. 모든 사유는 커널이 기록한 증거를 읽으며 화면에서 신호·포지션·손익을 재계산하지 않는다.
- telegram은 기존 승인 범위/비밀 경계를 유지한 알림 이관이다. 임의 수신자 발송이나 새로운 credential 설정은 이번 계획 작업에서 수행하지 않는다.

| check | 작업 | T·증거 |
|---|---|---|
| C100-01 | readmodel 세대 파일(`data/runtime_v3/readmodel/<axis>/gen-<n>.arrow`, 최근 2세대 ≤ 50MB) + Axum + Svelte 12축(Node·pnpm 승인) | `pnpm --dir ui/desk build` exit 0 |
| C100-02 | LLM 격리, 화면 재계산 0, why-not 응답에 사유 코드 포함 + p95 응답시간 측정 | T25 |
| C100-03 | 텔레그램 알림 이관(읽기 전용, kill은 `operator_command`) | — |

### I36 · dual-run 진단 (연구, 비게이트)
| check | 작업 | T·증거 |
|---|---|---|
| C100-04 | 기준선 창 입력으로 v3를 재생한 결과 vs 봉인한 Arm A 원장(같은 기준선 창) divergence census. Arm A 후보 ↔ v3 카드 상태 교차표, fixture 창 제외, BURNED이므로 M1 증거 아님 | 리포트 |
| C100-05 | v3 동결 정책 vs 비교 arm(⑥ 3m 관리 변형, fixed-R BE)을 같은 forward 창에서 비교. '우위/열위' 판정 문구 없음 | 리포트 |
- Arm A 라이브와 Arm A forward 재생은 하지 않는다(D-36).

### I37 · 소크·인수 (100%)
| check | 작업 | T·증거 |
|---|---|---|
| C100-06 | failure matrix 26/26 | 리포트 |
| C100-07 | T19~T27 E2E | T19~T27 |
| C100-08 | 5일 soak: 잠금 예산 이내 ∧ unreconciled divergence 0 ∧ protection debt 지속 < 잠금값 ∧ 저장 plateau(retention_debt ≤ 1일) | T110 |
| C100-09 | 백업·복원 훈련 | T122 |
| C100-10 | legacy authority zero: 봉인 해시 대조, `00_auto_trade` → `legacy/`, legacy 쓰기 0 | 해시 |
| C100-11 | 승인받은 레거시 처분 실행, 문서·화면 재생성, `--check` exit 0 | exit 0 |
| C100-12 | 최종 통합·전체 회귀 검증 | 실행 증거 |

### R06 · R07 · R08 · R09 (연구, 막대 밖)
- R06 레시피 연구: 추세선(L3)·밴드 회귀(RF1)·naked POC 자석(L2)·옵션 만기(R_gex)·이벤트(PB06) 부품을 Tier A 패키지 후보로. 착수 조건 = T48, 표준 사다리 통과 시만.
- R07 잔여 튜닝: R07-a 밖 파라미터, M1 뒤, 사전 등록 실험. 미측정 = INCONCLUSIVE.
- R08 양방향·헤지: 격리 simulator, 무손절 원안 R00 vs 제한안 R01, T22(헤지, D-27 심볼당 one-way에 따라 이관)·T28.
- R09 포지셔닝·펀딩·이벤트·상대강도. 옵션·forceOrder 원시는 승인 시 `data/research_v3/lake_optional/` 별도 예산.

### I39 · 식별·PIT·측정 신뢰 차단점 (90%)

**부족한 점과 근거.** `crypto-runtime/src/replay/kernel_run.rs`의 엔진 v8이 판단 의미 변경 뒤에도 같아 이전/이후 RunKey가 같은 사례를 확인했다. `scripts/research/r07a_grid_run.sh`는 summary 존재만으로 재사용한다. `crypto-map/src/liquidation/interval.rs`의 시작 OI 조회는 종료 조회와 달리 admitted_at 필터가 없다. 현재 데이터에서 실제 누출 발생은 미확인이나 수정 데이터에서 미래정보를 읽을 수 있는 경로를 닫아야 한다. 상세 추적 = 10-01 감사 세션.

- 수정 범위: 엔진/primitive 의미 버전·전체 패키지 content hash·데이터 manifest/capability·정책 fingerprint가 실행 신원에 포함되는 계약을 확인하고 보완한다. 배포 빌드 ID만 바뀐 경우와 판단 의미 변경을 구분한다.
- 구 결과는 덮어쓰지 않고 기존 엔진/오염 가능성/사용 가능한 증거 범위를 기록한다. 새 신원 결과만 별도 생성하고, 미완료/실패 출력은 재사용 완료로 읽지 않는다. 프로세스 exit code를 보존한다.
- OI·관측·모델·수정 레코드의 available/admitted_at을 같은 decision_at 계약으로 검사한다. HOLDOUT 잠금은 유지하며 운영 데이터 재생/개봉은 이번 작업에 포함하지 않는다.
- 대규모 fresh build 전 공유 target과 실제 여유·메모리를 실측한다. 감사 때 12.9GB였다. 대표님 2026-10-05 지시로 8GB 초과만을 이유로 작업을 멈추거나 곧 재생성할 debug/증분 캐시를 지우지 않는다. 당장 재사용하지 않을 소유 산출물만 선별 정리하며 새 target 사본을 만들지 않는다.

| check | 구현·판정 |
|---|---|
| C90-24 | 같은 의미·입력은 같은 신원/DecisionHash, 패키지 내용·정책 의미·엔진 의미가 달라지면 다른 신원. 구 summary를 새 실행 성공으로 오인하지 않는 fixture |
| C90-25 | 초기/종료 OI·late/corrected row가 decision_at 뒤면 배제. 동일 커널의 유한 격리 Tape 결정론·기존 안전/PIT 계약을 현재 소스로 검사 |

**구현 진행(2026-10-01, I39 🟡).** v9 신원·파싱 MMR 조건·venue seal/history 지문·source 로딩 전후 대조를 추가했다. 시작 OI admission 필터를 종료 OI와 맞췄다. kernel-stage는 기존 출력 덮어쓰기 대신 completion 봉인과 현재 기대 header 일치를 확인한 `--resume`만 허용하며, runner는 child 실패를 보존한다. 실제 커널의 유한 격리 lake fixture에서 동일 출력/DecisionHash·패키지 관리 파라미터/정책/MMR/warm-up 변경 거부·로딩 중 source 변경 거부를 검사했다. 전체 패키지 평가/활성화 완료로 해석하지 않는다. 기존 운영 lake golden 재동결·debug/release 비교·상주 성능 예산은 이번 범위에서 미실행이며 최종 플랫폼 인수에 남긴다. 실행한 시험과 제한의 정본 = `pipeline/results/session_20261001_i39_identity_pit.md`. 눈금/경제성 상태 변화 없음.

### I40 · 전체 패키지 계약·컴파일 IR (90%)

**부족한 점.** 현재 RecipePackage 스키마/컴파일러는 트리거 중심이고 국면·시나리오·진입 후 관리 전체를 런타임에 공급하는 계약이 아니다. 기존 9 레시피·조건 enum·stage·관리 primitive를 재사용한다.

- 범위: `strategies/schema/`, `strategies/packages/`, domain 식별/IR 계약, scenario 컴파일러. 새 full-package schema와 레시피 어댑터의 호환표를 확정한다. 기존 경로·레시피 자산을 조용히 삭제하거나 같은 버전에 다른 의미를 넣지 않는다.
- manifest에 식별/내용 hash/schema/engine 호환/필수 capability/심볼·TF/국면/시나리오/진입/관리/검증 계보를 포함한다. 정책과 데이터 artifact의 버전/시점/출처를 묶는다.
- 기존 predicate/primitive를 조합하는 형식 있는 조건/상태전이 IR를 컴파일한다. 미지원 표현·누락 섹션·잘못된 임계값·비호환 primitive는 구체 사유로 실패한다. 빠진 조건을 공통 기본값으로 몰래 바꿔 통과시키지 않는다.
- 숫자는 manifest/계층 설정에 두고 근거 또는 unverified initial 표기를 유지한다. 패키지에서 공통 kill/symbol/approval 보호를 바꾸는 선언은 거부한다. 새 런타임 언어·의존성 설치는 계획만으로 하지 않는다.

| check | 구현·판정 |
|---|---|
| C90-26 | A/B fixture의 동일 선언이 정준 IR/hash로 재현되고, 국면·시나리오·entry·management 모든 섹션이 검증·보존됨 |
| C90-27 | 누락/비호환/범위 밖/금지 권한/중복 ID-version 내용 변경 거부. 기존 레시피 어댑터 의미 일치 |

**구현 진행(2026-10-01, I40 🟡).** `strategy_bundle.v1` → `strategy_bundle_ir.v1` 계약/컴파일, 7 primitive 호환표, 참조 레시피 전체 본문·관리 축/단계 인덱스, All/Any/Not 프로그램, 내용/공통 정책/IR hash, 불변 catalog와 봉인 파일 로더를 구현했다. DRAFT·UNMEASURED A/B 참조 선언과 산출물은 기술 인수용이며 현재 매매 결정 경로에 활성화하지 않는다. 모든 섹션 누락·비호환·범위/권한·미선언 capability·조건 phase/소유 위반·동일 버전 덮어쓰기·변조 IR는 거부한다. C90-26·27에 대한 격리 compiler/CLI fixture 증거를 기록하며 눈금 완료·경제성 승격을 선언하지 않는다. JSON schema는 계약 mirror/root 정합을 검사했고 별도 표준 validator 설치/전수 검증은 하지 않았다. 실제 등록/핀·평가/관리·E2E는 I41~I45에 남는다. 근거 = `pipeline/results/session_20261001_i40_full_bundle_ir.md`.

### I41 · 레지스트리·선택·활성화·핀 (90%)

**부족한 점.** 기존 첫 recipe 경로를 명시 registry selector와 full pin 전달로 전환 중이다. 조건/관리 IR 프로그램 소비가 남아 있어 신규 위험 증가는 명시 거부한다. 복수 실제 제안 arbitration, 체결 있는 전체 교체와 durable 재기동 인수는 남는다.

- registry는 컴파일된 전체 IR와 immutable package handle을 보관한다. 단순 ID 목록만 커널에 전달하지 않는다. 시작 시 명시적 활성 집합을 읽고 schema/engine·필수 입력·심볼·TF·lifecycle을 검사한다.
- 활성 집합 변경은 command ID/nonce·요청 세대·검증 결과를 기록하고 step 경계에서 새 generation을 적용한다. 동일 명령 재전송은 동일 결과이고 유효하지 않은 집합은 부분 적용하지 않는다.
- 복수 패키지/카드가 같은 심볼/방향/사건을 제안할 때 명시적 우선순위·기존 arbitration·intent 멱등·공유 자본 승인을 적용한다. 디렉터리 이름·파일 열거 순서를 의사결정으로 쓰지 않는다.
- 신규 카드/intent/주문/campaign의 전체 pin을 영속화한다. deactivate는 신규 위험 제안 차단 및 대기 증가 intent 정합, 기존 캠페인은 핀 평가기로 관리한다. 참조되지 않는 버전의 정리는 소유/보존 계약을 충족한 별도 작업이다.

| check | 구현·판정 |
|---|---|
| C90-28 | 디렉터리 순서와 무관한 선택·적격성 거부·충돌 arbitration·활성 명령 중복/부분 적용 방지 |
| C90-29 | A→B 교체 후 신규 판단 B, 기존 A 캠페인/부분체결/대기 intent 핀 유지·정합. 재기동해도 동일 |

**구현 진행(2026-10-01, I41 🟡).** bounded registry·활성 명령·startup 신원에 full PackagePin을 카드/intent/campaign/order 및 durable revision/order/campaign payload로 연결했다. 선택은 priority/key와 entry 선언 순서이며 catch-up 카드에 미래 세대 명령을 적용하지 않는다. deactivate된 본문/원래 캠페인 pin은 보존한다. 대기 증가 주문은 기존 cancel handshake를 통해 취소하며 이미 체결된 수량과 보호를 유지한다. engine v10·참조 A/B 0.2.0을 추가하고 v9/0.1.0은 읽기 가능한 과거 자산으로 보존한다. 기존 primitive/과거 기록의 pin None은 decode하되 신규 runtime 증가는 허용하지 않는다. standalone diagnostic ScenarioDriver는 NoPackages로 카드 생성 권한이 없으며 R10은 registry를 명시 조립해야 한다.

I41 인수 당시 국면·시나리오·진입 및 관리 프로그램은 실제 평가하지 않았다. 후속 I42에서 국면/create·생성 room/TTL 및 pinned 무효화·재가격 floor를 소비했으며 단계 진입·관리는 남는다. I42/I43 통합 인수 전에는 기술 활성에도 PACKAGE_PROGRAMS_UNBOUND로 BUILD/PYRAMID 신규 증가를 거부하며 공통 정책으로 대신 실행하지 않는다. 기존 캠페인의 보호/위험 감소는 기존 결정적 경로이며 핀 관리 프로그램의 완료 증거가 아니다. source identity/startup 및 격리 pin/교체 시험의 상세 결과와 제한 = `pipeline/results/session_20261001_i41_card_order_pins.md`. C90-28·29 전량 완료, 실제 판단 차이, full-state checkpoint/suffix 복구 또는 경제성 승격을 선언하지 않는다. 기존 명령 경계 증거 = `pipeline/results/session_20261001_i41_registry_boundary.md`.

### I42 · 국면·시나리오·진입 실제 평가 (90%)

**부족한 점.** current hit의 pinned recipe setup/조건/stage 평가와 P2 receipt에 이어 단계 생략·구역을 카드 생성/재가격·runtime 선택·qualification/intent/budget에 연결했다. v15 후속은 선언 순서의 복수 recipe 후보를 평가하고 False/Unknown/미발화 뒤 다음 후보를 검사한다. 조건 어댑터의 남은 근거·여러 패키지 경합·정상 생산자부터의 전체 진입 인수는 남는다. `require_entry_programs`는 관리 등 통합 미완료로 명시 거부를 유지한다.

- `crypto-map`의 관측/구조/LSM/추세 사실을 그대로 공급하고, `crypto-scenario`에서 패키지 국면 해석·카드 생성/우선순위·무효화·TTL을 평가한다. 패키지별 미래 관측·별도 collector는 없다.
- 카드가 허용한 패키지 pin으로 조건과 stage를 평가하고, 관찰→후보→발화→무효/만료→EntryIntent로 전달한다. `qualify_stage`·기하·가격/비용/여지·동일 사건 consume primitive를 재사용한다.
- 현행 `bundle/expression.rs`의 postfix Program을 순수 평가하고 사실은 참/거짓/미확인으로 구분한다. 미확인의 NOT도 미확인이며 신규 위험 허용으로 바꾸지 않는다. `max_stack`/operand/condition index/소유 검증을 유지한다. direction/health/maturity의 TF별 확인 시각, LSM/level event, alignment/grade/variant, capability는 실제 생산 경로의 `available_at ≤ decision_at` 사실만 읽는다. H1 판단에서 H4가 닫히지 않은 시점도 최신 확인 H4와 결손/열화 상태를 명시적으로 공급하고, 미래·결측·다른 recipe condition을 공통 기본값으로 대신하지 않는다.
- selector의 scope/recipe metadata 적격을 국면/시나리오 조건 통과로 쓰지 않는다. 실제 program 결과와 참조 사실/거부 사유를 기록하고, 패키지별 조건/단계/관리 파라미터가 결정에 영향 주는 것을 동일 유한 Tape의 기대 결과로 검사한다. I42/I43 통합 인수 전 `PACKAGE_PROGRAMS_UNBOUND` 차단을 유지한다.
- 첫 참조 A는 기존 시나리오 우선 의미를 옮겨 parity를 확인한다. 참조 B는 한 국면/시나리오/진입 정책을 명시적으로 달리하여 같은 Tape에서 기대 판단 차이를 증명한다. 이름/metadata 차이만으로 교체를 증명하지 않는다.
- 예외·저신뢰·입력 결측은 declared capability와 공통 안전 규칙에 따라 관망/보호전용으로 닫고 reason/evidence ref를 projection에 남긴다.

| check | 구현·판정 |
|---|---|
| C90-30 | 패키지 선언 변경 → 국면/카드/조건/단계/진입 결정의 기대 변화. 원인이 package hash·조건·입력 ref로 추적됨 |
| C90-31 | 무효화·만료·미지원 capability·kill·중복·5심볼 제한에서도 단일 campaign 승인 경로 유지, 결정론/PIT PASS |

**I42 구현 진행(2026-10-01, 🟡).** 순수 three-valued/PIT 평가기→실제 registry→ScenarioBook 국면/create와 생성 room/TTL을 연결했다. lane별 확정 trend 관측·결손/만료 시각을 공급하며 허용/거부 PackageDecisionRecord를 P2 PackageEvaluated로 전달하는 코드를 추가했다. 동일 유한 book 입력의 선언 차이, 실제 빈/gapped driver cache, 순수 평가기 및 기존 계약 16개 target 격리 실행 통과. engine v11·참조 A/B 0.3.0 compile/verify 통과, 과거 자산 보존. 후속 수명 구현(v12/A·B 0.4.0)은 참→미체결 Invalidated, 미확인→entry 보류, 체결 카드의 핀/I/E/기하·단계 보존과 invalidate latch를 연결했다. 다음 close/관측 expiry까지의 평가만 인정하며 digest로 revision 원인을 연결한다. common floor와 package floor의 max를 재가격·nearer T1·stage limit·sweep 계산에 적용했다. 새 수명/재가격 6건 및 선택 16 target 격리 실행·clippy·8개 version compile/verify 통과. recipe/entry·실제 coverage/정상 생산자→진입·kernel→store 평가 기록 E2E·큰 trace의 16KB/CAS 계약·I43 관리는 남는다. C90-30·31 전량 완료나 전체 Tape 진입/경제성 인수가 아니다. 근거 = `pipeline/results/session_20261001_i42_card_programs.md`, `pipeline/results/session_20261001_i42_card_lifecycle.md`.

I42 후속 단계 평가(v13/A·B 0.5.0)는 실제 common hit의 TF·앵커·방향·가격 기준·확정 방식·시각·선행 사건과 recipe setup을 대조하고 stage any_of AND bundle when를 평가한다. reset epoch별 조건 소비 키와 이전 ledger decode를 연결했으며 runtime은 intent 소비 전에 PackageEntryRecord를 P2로 전달한다. 현재 alignment 사실은 실제 trend 관측/BTC context에서 읽고 expiry를 유지한다. 단계/부정·이력 결손·소비·CONFIRMATION/CONVICTION 6건과 pinned IR→격리 실제 writer roundtrip 1건·선택 14 target 회귀 및 10개 불변 버전 compile/verify 통과. 현재 common hit 외의 근거, phase/보호/증거/다른 앵커·방향, package skipped 단계/더 좁은 build zone, 실제 coverage/정상 생산자→kernel 신규 진입·체결·관리 E2E는 남는다. D1 최소 365봉 등 warm-up 계약을 짧은 fixture로 완화하지 않는다. PACKAGE_PROGRAMS_UNBOUND 유지, C90-30·31 전량 완료 아님. 증거 = `pipeline/results/session_20261001_i42_entry_programs.md`.

I42 후속 단계 계획(v14/A·B 0.6.0)은 feeds/skipped와 exact recipe version·자기 build zone의 tighten-only 폭을 카드 생성/재가격과 runtime 후보 선택·qualification/intent cap으로 전달한다. book.stage_plan과 campaign BUILD 예산/계획이 같은 card.stages를 읽고 미사용 위험은 재배분하지 않는다. 새 순수 5·registry→TOUCH reprice→production budget 1과 선택 14 target/private 7·clippy·12 version compile/verify 통과. 과거 30파일 byte/hash 변경 0. 실제 전체 신규 주문/체결/관리와 복수 실제 후보 전체 평가는 남는다. 증거 = `pipeline/results/session_20261001_i42_stage_plan.md`.

### I43 · 진입 후 관리·revision·주문 정합 (90%)

**소유 신원 선행 연결(2026-10-01).** 관리 본문 소비 전 실제 선택 recipe의 손실을 보완했다. v16/참조 A·B 0.8.0은 winner를 exact version으로 PostedStage/EntryCandidate·승인 주문에 전달하고 CampaignPin.entry_recipe를 첫 승인에서 고정한다. 후속 BUILD의 선택은 자기 주문에 기록하되 원래 owner를 덮어쓰지 않는다. PYRAMID는 원래 owner를 읽는다. 기존 캠페인과 단계/버전/허용 집합 정합을 예약 전 및 effect 경계에서 검사한다. None/추측/버전 변경은 신규 증가의 관리 신원으로 쓸 수 없다. 1차 선택 회귀·archive 검증과 최종 보완 회귀를 구분하며 actual axes/program·revision·정상 신규 거래 인수는 남긴다. 증거 = `pipeline/results/session_20261001_i43_recipe_owner.md`. I42의 남은 조건/정상 history 작업을 완료로 올리거나 I43 전체 선행을 충족했다는 뜻이 아니다.

**선택 관리 프로그램 부분 소비(2026-10-01 13:54).** v17/참조 A·B 0.9.0은 원래 entry owner의 네 management when과 declared PYRAMID event를 실제 runtime ManageInput에 전달한다. R11 ACCEPT와 전용 행의 BUILD/PYRAMID/PROMOTE/REPLAN을 함께 제한하며 공통 보호·취소·감축·재무장·ratchet/비상 종료는 계속한다. 실제 확인봉/선행 swing의 STF/BAR pullback condition과 확정 cache 사실을 읽고 다른 관리 조건은 Unsupported다. 관리 owner 오류 시 DENIED/R10 UNKNOWN_UNSUPPORTED, P2 신원/평가 근거·동일 분 trace 미누적을 격리 kernel/writer에서 확인했다. 초기 감축 fixture의 대기 수량 0/감축 기대를 실제 대기 수량으로 정합한 뒤 선택 15 target·clippy/safety·18 bundle verify 통과, 과거 48파일 byte/hash 변경 0. 정상 첫 신규 진입→체결 관리 인수가 아니며 PACKAGE_PROGRAMS_UNBOUND 유지. 증거 = `pipeline/results/session_20261001_i43_management_programs.md`.

**현재 부족한 점(v19 기준).** 네 선택 관리 프로그램과 5개 축의 실제 근거 일부는 연결했다. 축 전체를 미구현으로 취급하지 않는다. 남은 것은 허용 조건/속성의 지원 범위·분 사이 STF swing/pullback 유효 기간·first-fill 선행 공급·실제 target RETEST, BUILD/PYRAMID 구역·익절/러너 선언 소비, PROMOTE/REPLAN의 ScenarioChangeRequest→ScenarioRevision 및 주문 정합, 정상 신규 거래 전체 인수다. 부분 소비와 해당 상태전이 전체 배선을 구분한다. 최신 증거 = `pipeline/results/session_20261001_i43_management_conditions.md`.

- 패키지 pin의 BUILD/추가·PYRAMID·익절·러너·SL·승격·재계획·종료 조건을 평가하고 기존 닫힌 action enum의 ManageIntent로 출력한다. 공통 deterministic clamp·위험/자본 승인·SL no-retreat·reduce-only를 최종 적용한다.
- PROMOTE/REPLAN: request 생성→scenario reducer 검사→revision durable 기록→campaign current revision 반영→projection까지 같은 결정 순서로 연결한다. entry card pin·E/R0 불변은 유지한다.
- 카드/관리 revision 변경 시 미체결·예약·취소중 체결·부분체결 잔량·보호 수량을 정합시킨다. 거래 원장 update/delete로 교정하지 않는다.
- LLM 출력이 있더라도 schema·시점·confidence·clamp 계약을 적용하고 실패 시 기존 정적 안전 관리로 간다. 경제성 미입증이라는 이유로 별도 위험 승인 우회나 새 action을 만들지 않는다.

| check | 구현·판정 |
|---|---|
| C90-32 | 같은 체결 뒤 A/B 관리 차이, PROMOTE/REPLAN의 request→revision→campaign→ledger→desk 원인 추적 |
| C90-33 | ADD/부분체결/late fill·kill 이후 감축·보호·SL no-retreat·reduce-only·예약/잔량·R0/회계 항등식 |

### I44 · 전체 상태 checkpoint·복구 (90%)

**부족한 점.** 기존 recovery는 checkpoint/ledger를 검증한 뒤 genesis부터 Tape를 재생한다. checkpoint summary를 전체 커널 상태 복원으로 읽을 수 없다. 기존 chain 검증은 보존한다.

**2026-10-06 owner 구성·파일 압축 진행.** 회계/예약/grant/release·보호 takeover·Campaign/DecisionState·registry artifact/세대/receipt·지도/LSM/시나리오·추세·trigger feed/집계·market 입력/소비·BTC·격리/funnel·owned BarBook/MapStream과 borrowed MapReplay·auxiliary owner를 동일 완료 cut에 구성했다. 카드/package pin·주문 소비 prefix·trigger/spent·authority/inbox·정산 hold/fence·실패 latch와 정확한 float bits를 보존한다. 모든 심볼 준비 후 적용하고 뒤쪽 owner 손상은 앞쪽 변경도 거부한다. 원래 seed의 미마감 M1·보존 봉/미수집 구간·context 행/coverage/미래 입력·정책을 bounded chunk 식별값으로 결합하며 선적재 미래 입력의 PIT 커서는 cut까지 닫힌 prefix로 확인한다. 임의 decoded DTO는 복원 handle을 만들 수 없다. 전체 native 파일은 bounded typed Arrow IPC/ZSTD로 직접 저장·fsync·content-addressed 게시하고 decode 전후 전체 hash와 원본 physical checkpoint pointer를 인증한다. revision lineage v2는 공통 prefix+tail로 정확한 float bits·축소·재정렬을 lossless 보존하며, 중첩 용량 상한은 압축 wire가 아닌 전체 native 확장 이력을 계속 합산한다. 같은 1,120일 BTC/ETH rich fixture에서 원래 DTO/Kernel 해제 후 인증 full-file 복원·1,399개 native per-cut hash·최종 상태·기존 lifecycle/원장 검증을 통과했다. 파일은 396,603,648bytes로 이전 439,141,232bytes보다 42,537,584bytes(9.6865%) 작다. debug/shared host 쓰기 82.5549402s·읽기 158.1497455s·전체 396.95s(이전 93.6108719s·178.3207944s·430.28s)는 관측이며 runtime 자원 인수가 아니다. 단일 TapeWriter 실제 receipt/global prefix는 모든 capture·decision 행과 reopen scan을 추적하며 기존 hash wire를 유지한다. 불확실한/torn 쓰기는 reopen까지 정상 ack를 거부하고 미래 append cap은 과거 행을 소급 거부하지 않는다. core는 enriched cut의 Kernel 성공 뒤, session은 input commit 성공 뒤 위치를 공개한다. streaming 원본 physical seq/전체 prefix 검증과 full_state durable suffix 대사는 저우선순위 미확정 queue를 보존하며 writer를 연결하지 않는다. 작은 owned 350-cut suffix·P0 부분 커밋 뒤 대기 펀딩 단일 flush 및 native/store/live/architecture 표적 검증은 통과했다. full_state는 원본 Tape physical 1부터 확인하며 기존 recovery는 genesis 재생이다. record --run은 capture-only이며 resident 신원 조립의 후속 경계는 아래와 같다. 증거=`pipeline/results/session_20261005_campaign_checkpoint.md`, `pipeline/results/session_20261005_decision_checkpoint.md`, `pipeline/results/session_20261005_books_checkpoint.md`, `pipeline/results/session_20261005_input_checkpoint.md`, `pipeline/results/session_20261005_producer_checkpoint.md`, `pipeline/results/session_20261005_aux_checkpoint.md`, `pipeline/results/session_20261005_kernel_sections.md`, `pipeline/results/session_20261006_checkpoint_artifact.md`, `pipeline/results/session_20261006_checkpoint_compaction.md`.

**2026-10-06 resident genesis 조립 검증.** 기존 replay `RunKey::derive` 공식과 결과는 유지한다. resident는 별도 `crypto.v3.ResidentRunIdentity.v1` domain에서 고정 seed/M1 cut·CORE5 exact history/context·전체 정책·실제 로딩한 global auxiliary/registry/MMR·최종 fingerprint를 결합한다. 동일 기존 Kernel/ledger를 사용하며 pinned 입력 변경과 nonempty ledger의 fresh 생성은 거부한다. fresh authority는 KILL_ENTRIES이고 복구는 sinkless다. 실제 TempDir Tape/SQLite/full artifact의 3개 cut과 다음 cut 일치, seed 이후 lake append 및 늦은 revision-zero 행의 PIT/identity 유지, FINAL_LOCK 읽기 거부를 검증했다. resident bootstrap/seed loading·기존 kernel reuse·architecture/identity 표적 시험, live clippy와 safety 검사도 통과했다. descriptor는 신원 검증과 파일 게시 API이며 원래 운영 artifact의 영속 확보를 증명하지 않는다. `record --run`은 capture-only다. original artifacts availability·checked input/session/core cursor 복원·WAL 대사·writer lease/authority·live context/R9·archived prefix·Desk·상주 자원 인수는 남는다. 증거=`pipeline/results/session_20261006_resident_genesis.md`.

**2026-10-06 live 공동 파일 복원 후속.** input/core/session checked DTO와 기존 loop 주입에 이어 세 owner를 native Kernel과 같은 typed artifact로 봉인했다. 실제 SQLite pointer·파일에서 원래 kernel/core/session을 모두 폐기 후 복원한 후속 Tape/physical position·hash·summary·owner 상태가 무중단 twin과 일치한다. 늦은 empty poll이 과거 시각을 덮어써도 core v2의 receipt/timer 최댓값을 낮추지 않으며, 같은 ledger cut의 다른 immutable kernel binding을 거부한다. 파일 budget 실패 전 pointer 미발행/정상 retry, 파일 성공 후 pointer 실패의 양 owner latch, 변조·절단·정책/예산 거부를 검증했다. generic companion suffix 경로도 동일 Kernel 알고리즘으로 3 cut 및 다음 cut 일치를 확인했고 기존 partial P0/P1 이후 queue 보존 시험을 유지했다. 같은 인증 파일과 단일 Tape 순회에서 checkpoint pending의 순번·receipt·body를 실제 cut과 대사하는 cold coordinator를 연결했다. 실제 native 적용 cut과 미적용 WAL을 구분하여 pending 소비를 기록하고, 부분 funding/accounting commit과 미확정 queue를 함께 보존한다. 원래 owner 폐기 후 전체 Kernel 상태 일치, WAL-only pending 유지, 정책/예산 및 유효 codec으로 재인코딩한 누락·변조·중복 거부를 검증했다. 반환은 시장 정합 대기인 읽기 전용 owner이며 writer/실행 session을 연결하지 않는다. 기존 loop startup에 session/core 원자적 준비와 input v2의 backfill fence를 연결했다. 과거 봉이 순차 boundary와 같을 때 late=false가 되던 경로를 고쳐 소급 working increase fill을 막고 보호 감축을 유지한다. 실제 decoded REST/Kernel/SQLite의 비교군 추가 체결·수정군 체결 차단과 보호 종료, 미래 fresh 봉·snapshot/cold recovery·필수 LATE 제거 거부를 확인했다. 표적 시험·clippy·safety 통과. 다음은 원본 seed 영속 확보, native disconnect/gap/partial 규칙에 따른 시장 recurrence·수신 순번의 재동기화, writer lease/authority·live context/R9·Desk·상주 자원 인수다. 원시 L2 보관·tick마다 snapshot·무조건 core reset으로 대체하지 않는다. C90-34·35 전체 인수는 미완료이며 CLI는 capture-only다. 후속으로 첫 timer 이전 CORE5 mark/OI/premium/HL 열린 집계를 정확한 restart fence로 중단하고, 실제 trade ID·열린 거래량은 보존한 채 cutoff까지 연속 처리 전 timer 마감을 보류한다. 아직 수신하지 않은 심볼도 같은 경계를 적용한다. 확정 selector/mark·pending receipt/sequence·positioning half/cursor는 보존하며 작은 owner map의 준비를 모두 마친 뒤 적용한다. 즉시 JSON 복원·첫 timer 미발행·새 샘플/연속 ID의 실제 출력 및 기존 소급 증가 차단/보호 감축 시험을 통과했다. R9 후속은 실제 HTTP page의 fromId/ID·행수·요청/수신 시각과 포화 여부를 원래 frame에 대사한다. terminal short/empty query의 시작이 close+기존 grace에 도달해야 timer 마감을 허용하며, 늦은 receipt·페이지 예산 소진·만료 ID의 빈 응답은 완료로 읽지 않는다. Trade snapshot v3가 조회 증거와 실제 마지막 체결 시각을 보존한다. 실제 decoded backlog/지연/retention 경계·기존 경제 효과 시험이 통과했다. cold coordinator는 원래 checkpoint session binder를 소비하고 durable cut에 실제 사용된 pending만 제거한다. WAL scan cursor와 durable cursor를 분리해 WAL-only 입력의 순번·수신 시각·raw body를 보존하고, native commit과 같은 보존 경계만 전진시킨다. 부분 P1 commit의 미확정 queue는 그대로다. 서로 다른 suffix cut의 순번 재사용은 bounded interval 집합으로 거부하며 과거 미사용 번호는 허용한다. 실제 mixed durable/WAL·빈 suffix·부분 commit과 재인코딩한 중복 순번 시험을 통과했다. 이 pending snapshot은 시장 정합 대기인 진단 자료이며 실행 session이나 완전한 수신 high-water를 증명하지 않는다. 이어서 단일 TapeWriter의 기존 continuity/prefix scan에 영속 수신 순번 예약을 연결했다. raw 미저장 frame과 파생 mark/book/capability는 사용 전 같은 allocator에서 번호를 받는다. 범위 내 발급은 추가 쓰기 없이 진행하고 reopen은 예약 끝으로 이동해 미사용 번호를 재사용하지 않는다. 예약 실패·불확실한 쓰기는 할당/입력 적용을 차단한다. 0부터 연속 예약한 범위와 typed R11 metadata를 검증하며 decoder는 이를 완료 cut 사이에서만 허용하고 원래 global prefix에 포함한다. 실제 파일의 raw 미저장 입력→JSON core 복원→Store reopen→native cut, 미사용 범위 폐기 및 Arrow 쓰기 실패 검증이 통과했다. 후속으로 cold pass가 원본 WAL position을 bounded proof로 보존하고, 동일 Tape lock·전체 EOF prefix와 writer의 run/physical ledger tail/checkpoint pointer를 대사한 뒤 기존 WAL만 순차 적용한다. 재append·새 수신 순번 발급 없이 original cut을 정확히 비교하고 native step 성공 뒤 pending을 소비한다. 이미 적용된 partial cut은 반복하지 않으며 기존 queue는 다음 cut의 lane scheduling으로 정산한다. 오류는 객체를 소비해 fresh cold recovery를 요구하고, 성공 뒤 writer를 해제한 읽기 전용 시장 정합 대기를 유지한다. 실제 WAL-only/mixed/partial 파일의 전체 native 상태 일치·funding 중복 0·원본 Tape 보존·writer 변경/실패 거부와 재복구 검증을 통과했다. 후속으로 실제 적용한 cut의 봉·마크 identity를 입력 owner에 정합했다. Bar LATE는 원시 dedup에서만 정규화하고 동일 재전송·변경 충돌을 구분한다. Mark의 불변 슬롯·원래 receipt를 보존하며 raw sample 이력은 만들지 않고 별도 bounded closed proof를 snapshot v3에 봉인한다(v2 빈 proof 호환). 겹치는 열린 prefix는 기존 interruption으로 폐기하며 snapshot 복원에서도 그 겹침을 거부한다. 실제 durable/WAL 파일의 반영 시점·native retained identity 일치·원본 Tape 보존, 재전송 멱등·receipt 무갱신·malformed 복원 거부가 검증됐고 lib43/session37/input2·clippy·safety가 통과했다. Core/selector/R9와 실제 lake·staging 게시 identity 대사는 별도 후속이며 실행 session은 아직 반환하지 않는다. 후속으로 실제 lake·completed staging의 원본 게시 proof를 같은 StoreRollupSink의 buffer 이전에 연결했다. part는 같은 열린 handle의 bytes/SHA 및 bounded batch의 전체 logical hash·row 계약으로 인증하고 staging도 기존 digest/EOF/row 검증을 재사용한다. 요청 및 실제 decode extent의 홀드아웃 guard와 행/파일/job/byte budget을 적용한다. 수신 시각만 달라진 동일 봉·선택 마크·체결 집계는 원본을 보존하며 추가 저장을 생략하고, 값/출처/ID 충돌·원본 미확보는 Core latch로 observer 이전에 차단한다. cutoff는 원본 row availability이며 과거 게시 완료 시각의 증거가 아니다. 실제 Store reopen에서 동일3출력·추가job0·파일bytes 보존과 native REST conflict latch를 확인했고 store59/census25/session37·clippy·safety가 통과했다. 후속으로 원본 게시가 확인된 selector pending만 개별 정리하고 미확인 minute와 scalar cursor는 보존했다. MarkRowSelector v2는 sparse proof·원래 source/receipt·Official 창·통합 예산을 검사하며 빈 proof의 v1을 지원한다. 동일 lake의 fresh sink 연결 성공 뒤에만 Core 변경을 적용한다. trade는 checkpoint ID·열린 누적 상태를 유지해 실제 REST로 따라잡고, 원본 분봉 각각이 native emit과 sink guard에서 일치해야 acknowledgment를 제거한다. 완료 확인에는 원본 전부 일치·새 gap0·CORE5 실제 terminal query coverage·native timer/cursor가 필요하다. gap 이후 query 정상화만으로 완료되지 않으며 새 실행 권한은 부여하지 않는다. 실제 Store/JSON/REST의 정상·gap 분기, sparse mark·wrong-root/entry/text 예산 원자성·추가job0·원본 bytes 보존과 lib47/rollup3/core13/session37·최종census27, clippy·safety를 확인했다. 후속으로 미게시 Store의 아홉 native row-family와 원래 window/receipt/source·canonical roots·Tape prefix/counters를 bounded typed section으로 공동 artifact v2에 결합했다. 일반 capture는 실제 마지막 decision append receipt를 사용하고 reopen은 원본 Tape를 streaming 검증한다. 기존 owner-only/v1은 buffer 연속성 증거가 없으며 cold owner도 인증된 opaque buffer를 보존한다. 복원은 같은 fresh sink의 경로/정책/source/Tape를 확인하고 아홉 family의 현재 lake·staging과 원래 receipt까지 full equality로 대사한 뒤 준비한 buffer만 원자적으로 적용한다. 이미 게시된 원본은 제외하며 나머지는 기존 window cadence를 유지하고 현재 watermark/cap을 덮어쓰지 않는다. 실제 CORE5 REST→Store→native cut→artifact→owner 폐기 시험에서 미게시5행은 단일 게시, checkpoint 뒤 기게시5행은 추가job0·원래 bytes/receipt 보존을 확인했다. 물리 Tape suffix·reopen 재capture·cold 보존과 source mismatch 원자성, 아홉 nonempty family의 Arrow/ZSTD 및 1<<100 i128 roundtrip이 통과했다. store60/lib49/census27/session38·clippy·safety 통과. 후속으로 WAL 적용 여부·경제 chain/tail·전체 Tape EOF를 확인한 cold owner가 buffer/selector/pending/transport 준비를 같은 fresh Store에 원자적으로 결합하는 RecorderMarketRecovery를 구현했다. 확인 전 과거·새 window 체결 출력은 함께 bounded quarantine에 보관하고 CORE5 실제 query/ID/timer 증명 후 시간순으로 저장한다. 원래 held mark는 단일 소비하며 private native selector 경로에서만 마감 내 source 승격을 허용한다. 실제 owner 폐기·파일 복원, 세 trade 원본과 Official mark 재조회, 조기 확인/변경 EOF/legacy/오류 latch를 확인했다. lib53/census27/session40·clippy·safety 통과. 후속으로 실제 원래 checkpoint pointer·전체 physical ledger tail·마지막 Tape cut을 확인한 writer에 원래 pending/cutcount/currentsequence를 결합하는 동기식 decision handoff를 구현했다. 같은 native DecisionSession 실행 경로에 O(1) move로 위임하며 cp-only와 durable suffix 후 남은 ETH/SOL 입력의 단일 소비, native 비교군 전체 Kernel sections 일치, same-chain 새 pointer의 거부를 확인했다. 여섯 context 출력의 재게시도 원본과 대사해 중복/변조를 차단하며 실제 REST OI/ratio/funding 파일 보존과 observer 이전 거부가 통과했다. lib53/census28/session41 및 최종 handoff 표적·clippy·safety 통과. 후속으로 같은 receiver/tasks의 내부 driver에서 복구 대기→기존 decision 실행을 연결했다. CORE5 원본/query/timer 대기는 재시도하며 ID gap·native 불일치는 실패로 고정한다. 원래 Core/Store/pending/현재 순번·epoch를 이동하고 transport를 재준비하지 않는다. 기존 route seed의 단일 사용과 equal-epoch 연결 관측·누락 lane·시각 경계를 검사한다. 실제 cold 파일의 대기 중 원장 보존→pending 단일 소비, 실패 latch, preset-stop owner/Tape/원장 보존과 lib56/census28/session43·clippy·safety를 확인했다. 운영 live-loop 전환 실행은 하지 않았다. 고정 seed ContextSeries의 live PIT 소비, guard를 유지한 재-checkpoint·장기 pending 처리는 후속이다. 전체 상주 복구·Desk·자원 인수는 미완이다. 기존 미예약/봉인 origin의 인증 이관, 시장 정합 및 cold transport/session 실행 권한 조립은 남는다. 증거=`pipeline/results/session_20261006_live_input_resume.md`, `pipeline/results/session_20261006_live_core_resume.md`, `pipeline/results/session_20261006_joint_checkpoint.md`, `pipeline/results/session_20261006_pending_recovery.md`, `pipeline/results/session_20261006_restart_backfill.md`, `pipeline/results/session_20261006_market_interruption.md`, `pipeline/results/session_20261006_trade_poll_coverage.md`, `pipeline/results/session_20261006_pending_adoption.md`, `pipeline/results/session_20261006_sequence_lease.md`, `pipeline/results/session_20261006_wal_adoption.md`, `pipeline/results/session_20261006_source_identity.md`, `pipeline/results/session_20261006_publication_guard.md`, `pipeline/results/session_20261006_publication_replay.md`, `pipeline/results/session_20261006_sink_checkpoint.md`, `pipeline/results/session_20261006_market_recovery.md`, `pipeline/results/session_20261006_decision_resume.md`, `pipeline/results/session_20261006_recovery_loop.md`.

- full-state checkpoint에 map/LSM episode·scenario book/revision·registry/패키지 artifact refs·campaign/layer·order/fill/예약·protection·authority epoch·consume/idempotency·정산 cursor와 durable sequence를 담는다. 중복 데이터 전체를 틱마다 append하지 않는다.
- 일관된 checkpoint 봉인 후 suffix Tape/원장 대사로 복구한다. 효과가 확정된 seq와 아직 확정되지 않은 제안을 구분하여 shadow effect 정확히 1회를 유지한다.
- schema/engine/패키지 artifact 불일치·손상·raw 누락을 검출하고 복구 검증 전 신규 0, 기존 protection은 승인된 정합 정책으로 유지한다. genesis 재생은 명시적 진단 경로로 남기되 성공을 가장하는 silent fallback은 없다.
- 시간·메모리·WAL 증가량을 실제 측정하여 ARCH 예산을 충족한다. 새 임의 성능 합격선을 만들지 않는다. 모든 store 작업은 격리 fixture 대상이다.

| check | 구현·판정 |
|---|---|
| C90-34 | full replay와 checkpoint+suffix의 DecisionHash/상태/계좌/보호 일치, package pin/authority/중복 cursor 보존 |
| C90-35 | 승인 전후·체결/응답 유실·보호 재무장·snapshot 손상/비호환·disk-full 장애 주입의 정합/보호전용·기존 예산 |

### I45 · 참조 전체 패키지 A/B와 교체 E2E (100%)

- A = 현재 시나리오 우선 기준 정책을 전체 패키지로 묶은 참조 버전. B = 국면/시나리오·진입·관리 중 기대 차이를 fixture에 명시한 참조 버전. 시장 수익을 주장하는 새 전략 개발은 아니다.
- 두 버전은 실제 compiled IR·공통 kernel·shadow·projection을 통과한다. 테스트용 별도 executor/대체 kernel은 만들지 않는다. fixture는 격리된 공개 형식 Tape이며 FINAL/운영 store를 읽지 않는다.
- 운영자 활성 집합 A→B→비활성/롤백을 command 경계로 검증한다. 열려 있는 A 캠페인은 A로 유지, 새 B 캠페인은 B로 생성, 대기 위험 증가 취소/정합과 감축·보호는 독립 확인한다.

| check | 구현·판정 |
|---|---|
| C100-13 | package→국면→카드→발화→entry→fill→management→exit/회계→desk의 참조 A/B E2E |
| C100-14 | 부분체결/대기 주문/기존 캠페인이 있는 교체·비활성·재부팅·롤백에서 핀·멱등·증거 유지 |
| C100-15 | 동일 활성 사건·Tape로 replay와 상주 입력 어댑터 결과 일치, 기술 적격/경제성 상태 분리 표시 |

### I46 · 패키지 실패·공유 자본·명령 인수 (100%)

- 확인된 회계/시점 제한도 인수 전에 처리한다. 펀딩 이벤트의 정확한 정산 시각 재고를 기준으로 비용을 한 번만 기록하고, 정산 직전/직후 체결·부분체결·late arrival를 검증한다. LAST_1M과 실제 mark를 동일 입력으로 취급하지 않으며 필요한 mark가 없으면 capability/평가 적격을 명시한다. margin feasibility와 별도로 청산/가격 gap/보호 사건의 회계·terminal 계약을 점검하고, 미지원 경로는 정의된 정합 대기/보호전용으로 닫는다. 거래 상태나 손익이 정의되지 않는 경로가 남으면 플랫폼 완료로 처리하지 않는다.
- 기존 failure matrix 26항목을 보존하고 패키지 계층의 구체 실패를 추가한다. 금지 schema/권한·hash 위조·missing pinned artifact·활성 command stale generation·중복 command·복수 패키지 동일 intent·교체 중 partial fill·checkpoint 호환 실패·필수 capability 이탈을 포함한다. 고정 모델/검수 횟수를 추가하지 않는다.
- CORE_SYMBOLS 5개와 여러 패키지 후보가 하나의 계좌에서 경합하는 유한 fixture를 사용한다. 독립 계좌 4개 손익 합산을 공유 자본 인수로 쓰지 않는다.
- desk 연결 끊김·out-of-order delta·snapshot resync·명령 거부/중복·inbox 장애 시 표시와 authority 정합을 검사한다. 화면은 신호/포지션을 재계산하거나 execution을 직접 호출하지 않는다.

| check | 구현·판정 |
|---|---|
| C100-16 | 기존+패키지 failure matrix 기대 결과·실측 증거·미해결 red 기록. 실패를 fallback/숨김으로 통과시키지 않음 |
| C100-17 | 5심볼·공유 자본·복수 패키지 예약·중복·부분체결·보호·정산 시점 재고·mark 적격·청산/gap terminal·손익/펀딩/수수료 항등식 |
| C100-18 | surface/desk snapshot+delta·authority/활성 명령 경계·거부 사유·재연결 일치 |

### R10 · 연구 실행기·재현·원인 진단 (연구)

**② I37 인수 뒤 ①의 주 작업.** 기본 replay/PIT/결정론 검증(I39)은 먼저 해야 한다. 기존 Python 연구·Rust replay·Parquet 레이크·holdout 원장을 재사용하며 두 번째 매매 엔진을 만들지 않는다.

- 실행 manifest: 코드/engine/primitive·package bundle·입력 manifest/수정판·capability·정책/비용·기간·초기 계좌·실험 등록을 묶는다. 동일 신원의 완료/실패/중단을 분리하고 resume는 검증한 동일 신원에만 적용한다.
- I39에서 반영한 `r07a_grid_run.sh`의 Rust `--resume` 위임·exit code 실패 전파와 완료 출력 봉인을 재사용한다. 이를 다시 미구현으로 처리하지 않는다. 연구 소비자가 summary 뒤 funnel/봉인 구조를 올바르게 읽는지, 분석기의 glob 기반 최신 revision 접근이 정확한 manifest/PIT 신원으로 연결되는지 검증한다. manifest PIT reader가 승인한 데이터만 소비한다.
- `entry_diag.py`의 진입/종료/TTL/outcome 관측 창을 공통 card creation·trigger·revision·campaign event로 정렬한다. card_id 단독 join 대신 정확한 사건/판본/핀 기준으로 연결하고 미매칭/상충을 명시적으로 집계한다.
- 후보→관망/탈락→진입→구축→관리→종료의 사유를 연결해 왜 진입했고 왜 안 했는지, 어느 관리가 결과를 바꿨는지 비교한다. large row 처리는 Parquet/열 계산·일괄 집계를 쓴다.
- 완료: 같은 manifest 재생 동일 hash/회계·변경 manifest 재사용 거부·중단/재개 정합·연결 안 된 이벤트 검출·분석 창 불일치 0 또는 명시적 제외 사유. 구 연구 수치를 새 엔진의 성과로 재표시하지 않는다.

### R11 · 연구 통계·체결/펀딩·cohort 평가 (연구)

- standalone은 심볼별 격리 진단으로 유지하고 공유 5심볼 계좌 평가를 별도로 완성한다. 비용/체결 arm·펀딩 정산 시각의 실제 보유 수량·mark/청산 모형의 가용 데이터/오차를 명시한다. margin feasibility 구현을 전체 청산 사건 모형 완료로 세지 않는다.
- 회계/정산 모형 결함은 경제성 결과 해석 전에 해결한다. 공통 execution·정산·보호 구현이 바뀌면 관련 I39/I43/I46 계약을 다시 검증하며 연구 영역에 우회 모형을 만들지 않는다.
- 레짐/방향/시나리오/entry/manage 단계별 cohort·실패 비용·수익 반납·반사실 비교를 정의한다. 지금 관측된 음의 총손익만으로 선택 편향을 원인이라고 단정하지 않는다.
- R05 보정 artifact·70건 텍스트 human-label 평가·ablation은 라벨/훈련/평가 창을 분리하고 시점/holdout 적격을 검증한다. 미측정은 미측정이며 TEXT 결측 시 결정적 안전 경로를 유지한다.
- 탐색 이력·38격자 등록·DSR/PBO·검정력·M1 대상 fingerprint·FINAL 1회·새 forward 창을 유지한다. 누적 연구 실패와 정식 M1 FAIL을 구분한다. 새 후보는 새 연구 ID로 등록한다.
- 완료: 실행 신원에 연결된 통계/원인/비용/공유 계좌 보고서·artifact provenance·부재 데이터/표본 부족 상태가 재현되며 경제성 승인 기준을 완화하지 않는다.

### R12 · 패키지 생성·비교·검증·승격 (연구)

**2026-10-05 직접 구현 커서.** 대표님이 CORE5 롱·숏 전략·정교한 단계 구축/익절/승자 확대 구현을 우선 지시했다. 기존 primitive로 `MAJOR_REJECTION`(SB-R/RF-R, 거부·스윕→HELD→확정 swing, fresh PULLBACK_RESUME)과 `MAJOR_ACCEPTANCE`(RB-R/SX-A, 이탈→리테스트→ACCEPT, 목표 수용 후 RETEST) 1.0.0을 작성했다. 패키지 관리 허용 뒤 기존 공통 위험/킬/회계/보호/실행 승인이 계속 필요하다. CORE5 닫힌 봉 진입·관리와 불변 compile/verify, 정상 6,200봉의 거부/BTC 롱·수용/ETH 숏 공통 승인→native 체결→핀 관리·감축을 확인했다. DRAFT·UNMEASURED이며 새 패키지의 영속 복구·경제성·운영 활성은 별도 인수다. 이전의 연구 환경 순서는 이 직접 구현을 미루는 근거로 쓰지 않으며 holdout/승격 계약을 완화하지 않는다. 증거 = `pipeline/results/session_20261005_major_structure.md`.

- 연구 template→가설/국면/시나리오/진입/관리 선언→full-package compile→기술 호환→RESEARCH 비교→VALIDATION→동결/holdout 경제성→승격 상태→명시 활성 명령을 같은 registry 계약으로 연결한다.
- 패키지끼리 공통 기준선·동일 데이터/비용/계좌로 비교하고 각 구성요소 절제와 사유 변화·리스크/회계·기존 캠페인 호환성을 기록한다. 평가 결과를 본 뒤 기존 prereg/버전을 덮어쓰지 않는다.
- 패키지 라이브러리는 immutable 버전·실험 계보·기술 적격·경제성 상태를 표시한다. 기술 참조/연구 FAIL을 성과 검증 패키지로 승격하지 않는다. 반복 생성은 매번 kernel/runtime/desk를 수정하지 않아도 되어야 한다.
- 기존 R06/R07/R08/R09는 이 환경을 소비하는 개별 연구 주제로 유지한다. 새로운 primitive가 필요하면 호환 버전·증거·회귀가 있는 명시 확장으로 처리한다.

### I47 · 데이터 축 확장: 무료 원천 수집 + 자체 가공 (연구)

대표님 2026-10-03 지시. 원칙 = PLAN "데이터 자산·진행 순서". 새 원천마다 소유 writer·보존·GB 상한·워터마크(ARCH §3), 출처 등급(`A_OBSERVED`/`B_RECONSTRUCTED`/`C_MODELLED`/`D_ESTIMATED`), `available_at ≤ 결정 시각`(I1) 시험을 갖춘다. **완료 = 커널 증거 항목이 실제로 읽음**(AGENTS §5). 백필 불가 원천은 축적 수집 없이 I34-b 실시간 입력으로만 쓰고 재생에서는 MISSING. 확인 표기: ✔ = 2026-10-03 원문/목록 직접 확인, ? = 미확인(착수 전 확인).

**A. 백필 가능 — 우선 (이미 쓰는 Binance 아카이브 = klines·aggTrades·fundingRate·markPriceKlines·metrics)**

| # | 원천 | 확인 | 만들 지표(축) |
|---|---|---|---|
| A1 | data.binance.vision `futures/um` `premiumIndexKlines`·`indexPriceKlines` (BTCUSDT 1h 월별 2020-01~2026-09) | ✔ | 프리미엄·perp 베이시스·연율 캐리(거래소 간·베이시스) |
| A2 | data.binance.vision `futures/um/daily/bookDepth` (BTCUSDT 2023-01-01~, ±% 깊이 스냅샷; 필드 ?) | ✔ 시작일 | 호가 깊이 비대칭·유동성 얇음(미세구조, 2023 이후만) |
| A3 | data.binance.vision `bookTicker`·`trades` | ✔ 존재 / 기간 ? | 스프레드·미시가격 이력(미세구조) |
| A4 | data.binance.vision `option/daily/EOHSummary`(BTCUSDT 2023-05-18~, 끝 ?)·`BVOLIndex`(BTC·ETH) | ✔ 시작일 | Binance 옵션 IV·그릭스 이력 → skew·기간구조 부분 백필(옵션) |
| A5 | DefiLlama `stablecoins.llama.fi/stablecoincharts/all` (키 없음, 2017-11-29~, `totalCirculatingUSD`) | ✔ (이용약관 ?) | 스테이블코인 공급 증감 = 유동성 레짐(거시·유동성) |
| A6 | 자체 OHLCV로 계산: BTC 도미넌스 근사·ETH/BTC·5심볼 상대강도·주도/상관·분산 | 원천 보유 | 상대강도·주도 축(구 R09 RS) |
| A7 | CFTC COT Socrata `publicreporting.cftc.gov/resource` TFF-Combined `yw9f-hn96` (주간, 화요일 기준·금요일 공개) | ✔ 데이터셋 / CME BTC·ETH 코드 ? · **구현(5b4ffdb0) = TFF Futures Only `gpe5-46if`**(옵션 포함 Combined는 별도 산출물로 추가 가능) | CME 참가자별 포지셔닝(자금흐름, 느린 레짐) |
| A8 | alternative.me `api.alternative.me/fng/?limit=0` (전체 일별 이력, 상업 이용 시 표시 옆 출처 표기 의무) | ✔ | 공포탐욕(심리, 느린 맥락) |
| A9 | Bybit `public.bybit.com` (`trading`·`premium_index`) · OKX historical-data | 디렉터리 ✔ / 기간·필드 ? | 거래소 간 체결·CVD 이력 |
| A10 | ETF 흐름: 운용사 공개 발행주식수·NAV(순가치 추정, 가격 효과 분리) · SoSoValue(?) | ? | 현물 ETF 순유입(자금흐름) |

**B. 이미 받는 자료로 자체 가공 (원천 추가 없음)**
- B1 거래소 합산 OI: Bybit(현재 코인 수량 저장)·OKX(USD 저장)·Binance를 같은 단위·시각·집계 기준으로 통일, 누락 거래소 ≠ 0, 수량 변화와 가격 효과 분리(현재 `cross_venue.py`는 단위가 서로 다름).
- B2 가중 펀딩·거래소 간 펀딩 편차(정산 간격 환산, 예상/확정 분리).
- B3 옵션: Deribit `public/get_book_summary_by_currency`(✔ 공개, `mark_iv`·`open_interest`·`underlying_price`)로 25Δ 리스크리버설·기간구조·풋콜 OI·맥스페인. 스냅샷은 실시간만(백필 = A4 부분).
- B4 실현 변동성: Parkinson(1980)·Garman-Klass(1980)·Yang-Zhang(2000) 범위 추정 + HAR-RV(Corsi 2009).
- B5 미세구조: OFI(Cont·Kukanov·Stoikov 2014, 기존 OFI 정의 대조) · microprice(Stoikov 2018) · Kyle λ·Amihud 비유동성. VPIN(Easley·López de Prado·O'Hara 2012)은 Andersen·Bondarenko 비판이 있어 보조로만.
- B6 구조 정의 참고: smart-money-concepts(joshyattridge, MIT ✔: FVG·스윙·BOS/CHoCH·오더블록·유동성·세션)·LuxAlgo 공개 지표의 정의를 읽고 Rust PIT 생산자로 재구현한다(E표 E1). 외부 코드를 판단 경로에 직접 넣지 않는 이유는 라이선스가 아니라 이중 계산·리페인트·PIT 위반 위험이다.

**C. 백필 불가 — 섀도우 실시간 입력으로만 (I34-b, 축적 수집 없음)**
- C1 실현 청산: Bybit `allLiquidation.{symbol}`(✔ 500ms, 전 청산) · Binance `forceOrder`(1초 최신 1건 스냅샷, 과소 집계) — 자체 청산맵의 사후 대조용. 이 호스트 WS 수신 여부 먼저 확인(2026-09-05 bookTicker·depth 외 프레임 0 기록).
- C2 Deribit 옵션 체인 스냅샷 · Binance 호가 원시(depth) 히트맵.

**D. 검증 도구 후보(채택 전 대표님 승인, OWN-F 범위 확인)**
- hftbacktest(MIT ✔, Rust/Python, L2/L3·큐 위치·지연 모델) — 지정가 체결 가정 대조용. nautilus_trader·barter-rs·cryptofeed·ccxt는 커널과 중복이라 도입하지 않음.
- 업체 공개 오픈소스(2026-10-03 조사, 라이선스는 GitHub 표시 기준·원문 LICENSE 미열람 = ?): TradingView `lightweight-charts`(Apache-2.0, 플러그인 = 사용자 시리즈·primitive, I35 기본 차트) + `fancy-canvas`(MIT) · LuxAlgo `Vela`(Apache-2.0, 워터마크는 같은 화면에 동등한 'Vela™' 표기가 있을 때만 끌 수 있음 ✔, 프레임워크 무관 DOM 마운트) · LuxAlgo `edge-stats`(MIT ✔: 표본 수 없는 % 출력 금지·n<30 경고·n<10 추정 금지·Wilson 95%·전후반 안정성 분할 — 데스크 적중률 표시 규칙의 참고) · `polars_ta_extension`(MIT, TA-Lib 201종 Polars 식, 오프라인 지표 기준선) · `ta-lib-rs`/crate `polars-ta`(MIT, Rust TA-Lib 158종 포팅, PIT 대조 뒤 커널 후보, 개인 프로젝트) · Nixtla `statsforecast`·`coreforecast`(Apache-2.0, 오프라인) · `databento/dbn`(Apache-2.0)·tardis-dev 클라이언트(MPL-2.0) = 틱·호가·청산 정규화 스키마 참고 · `binance-sbe-rust-sample-app`(MIT, Binance SBE 바이너리 시세 디코더). 서명·주문 코드가 든 거래소 SDK·LuxAlgo `broker-sdk`/`trade-relay`는 금지(AGENTS §1~§2).
- 라이선스(대표님 2026-10-03): 개인 전용·비상업·비배포 프로젝트라 비상업(NC)·AGPL·GPL·Commons Clause 제약은 사용 판단에 쓰지 않는다. 외부 공개·배포·서비스화할 때만 재검토. 제외는 안전선 기준만: 서명·주문·계좌 코드(LuxAlgo `broker-sdk`/`trade-relay`, 거래소 SDK 서명 경로) 금지(AGENTS §1~§2).

**E. 오픈소스 활용 계획 (대표님 2026-10-03 "아이디어 따와서 우리 쪽에 맞게 가공")**

공통 규칙: ① 매매 판단은 Rust 커널만 한다. 외부 코드는 아이디어 재구현·오프라인 연구·화면 부품으로만 쓴다. ② 재구현 지표는 확정봉만·`available_at ≤ 결정 시각`·리페인트 0 시험과 기준 구현(TA-Lib 등) 수치 대조를 통과해야 커널 증거가 된다. ③ 의존 추가는 OWN-F 승인 범위(uv·pnpm·Rust 재배치)에서 하되 커널 크레이트에는 새 의존을 넣지 않고 재구현을 기본으로 한다. ④ 단계 ⓐ~ⓓ = PLAN "데이터 자산·진행 순서".

| # | 원천 | 따올 것 | 우리 쪽 형태 | 단계 | 귀속 |
|---|---|---|---|---|---|
| E1 | LuxAlgo 공개 지표(SMC·S/R·유동성·추세선) · smart-money-concepts | 스윙·BOS/CHoCH·FVG·오더블록·유동성 스윕·이전 고저·세션 정의 | Rust PIT 구조 생산자 → 레벨 강도 수정자·카드 증거 후보(기존 지도 생산자와 같은 원자료면 1로 셈) | ⓐ 가공 → ⓑ 연결 | I47 · I48 · crypto-map |
| E2 | PineTS · pinets-cli · Vela-pinets | 공개 Pine 지표를 우리 레이크 OHLCV로 돌려 빠른 아이디어 스크리닝(`request.security` lookahead 끔·확정봉만) | 오프라인 연구 도구(`scripts/research/`·python 레인). 결과는 연구 기록, 유망하면 E1처럼 Rust 재구현 | ⓓ | R12 · R09 |
| E3 | polars_ta_extension(TA-Lib 201종) · ta-lib-rs(158종) · Vela 70+ studies | 지표 정의·수치 기준값 | 오프라인 지표 계산 + Rust 재구현의 수치 대조 기준(oracle). 커널 지표는 필요한 것만 재구현 | ⓐ | I47 |
| E4 | Flowsurface · gregorian-09/orderflow | 풋프린트·델타·호가 히트맵 집계·화면 구성 | 섀도우 실시간 호가·체결로 풋프린트/히트맵 집계(백필 불가 축) + 데스크 하단 패널 | ⓐ 실시간 → ⓒ 화면 | I34-b · I35 |
| E5 | TradingView lightweight-charts 플러그인 · fancy-canvas · Vela | 사용자 시리즈·primitive(구역·히트맵·볼륨프로파일·이벤트 마커) | 데스크 차트: 레벨/진입 구역·1/2/3차·손절 2선·T1/T2·청산 구역·거시 이벤트 마커를 같은 시간축에. LWC 기본, Vela는 같은 화면 렌더 성능 측정 뒤 선택 | ⓒ | I35 |
| E6 | LuxAlgo edge-stats | n 없는 % 금지·n<30 경고·n<10 미표시·Wilson 95%·전후반 안정성·최근 구간 비교 | 데스크·연구 통계 표시 규칙(레벨 적중·카드 결과 표시 계약) | ⓒ·ⓓ | I35 · R11 |
| E7 | LuxAlgo whale-options | 흐름 점수를 구성요소로 분해해 설명하는 방식 | Deribit 옵션·파생 증거의 '왜 지지/반대인가' 설명 필드(점수를 크기에 쓰지 않음, I14) | ⓑ·ⓒ | I48 · I35 |
| E8 | hftbacktest | 지정가 큐 위치·지연 모델 | 섀도우 체결 가정(arm ③ TRADE_THROUGH 비관)과의 오프라인 대조 실험 | ⓓ | R11 |
| E9 | Freqtrade(`adjust_trade_position`·ROI 표·트레일링) · Hummingbot controllers · Lean 지표·관리 | 계획된 분할 진입·익절 사다리·트레일링·포지션 조정 패턴 | 패키지 관리 선언(I40 IR)의 후보 primitive 목록 → 새 primitive는 계약 확장으로만 | ⓓ | R12 · I43 이후 |
| E10 | vectorbt · Nixtla statsforecast/coreforecast | 대량 파라미터 스크리닝·변동성/레짐 통계 모델 | 오프라인 1차 스크리닝·피처 연구. 최종 판정은 동일 커널 재생 | ⓓ | R10 · R11 |
| E11 | databento/dbn · tardis-dev 정규화 스키마 | 체결·호가·청산·파생 티커 정규화 필드 | I47 신규 원천 저장 스키마·출처 등급 설계 참고 | ⓐ | I47 |
| E12 | binance-sbe-rust-sample-app | Binance SBE 바이너리 시세 디코딩 | 실시간 입력 지연·대역폭 개선 후보. 이 호스트 수신 여부 확인 뒤(공개 시세만, 서명 코드 제거) | ⓐ | I34-b |

착수 순서: I43 종료 뒤 E11→E3→E1(가공 기반) → E12·E4(실시간 입력, I34-b와 함께) → E7·E1 연결(I48) → E5·E6·E4 화면(I35) → E2·E8·E9·E10(연구). 각 항목 완료 = 우리 코드가 실제로 읽거나 화면에 표시함(외부 저장소 내려받기·설치만으로 완료 아님).

### I48 · 데이터 자산 → 국면·시나리오·진입·관리 연결 설계 (연구)

대표님 2026-10-03 지시.

- 축마다 소비 지점을 표로 고정한다: 국면(map_bias·레짐) · 시나리오 생성/순위(rank·강도 수정자) · 진입 조건(레시피 선택 절) · 관리(짧게/길게 목표 선택, `thesis_I`/`emergency_E` 대기, 계획된 BUILD, PYRAMID 자격, 감축). 소비는 전부 패키지 선언(I40 IR)으로 하며 kernel/runtime 분기 신설 금지.
- 증거는 `지지/반대/해당 없음/모름(사유)`으로 카드에 기록하고 AND 게이트로 쓰지 않는다. 크기·확률 사용은 기존 I14·EVID-04 그대로.
- 축 계열 태그로 같은 원자료 중복 집계를 1로 제한한다. 뉴스·텍스트 계열은 기록 전용(PLAN 원칙).
- 산출: 축→소비 지점 표, 데스크(I35) 카드 = 계획서 화면 필드 목록(자리·조건·손절 2선·1/2/3차·T1/T2·근거·모름 사유), R12 연구 조합 등록 단위(축 계열 묶음).

## §3. 산출물 위치
| 종류 | 위치 |
|---|---|
| Rust 커널 | `rust/<crate>/` · crate `tests/` + `tests/v3/`(교차 계약·golden·holdout) |
| 전략 패키지 | `strategies/schema/` · `strategies/packages/<ID>/<VERSION>/` |
| Python 오프라인 | `python/src/crypto_{etl,research,models,semantic,contracts}/` · `python/tests/` |
| 데스크 | `ui/desk/`(Svelte 5·Vite·TS) |
| 설정 | `config/v3/`(정책 TOML · `storage_policy.toml` · `holdout_ledger.jsonl` · ablation) |
| 레이크 | `data/lake/<venue>/<symbol>/<stream>/…`(Parquet ZSTD) + `data/lake/_manifests/<venue>.json` · staging `data/lake/_staging/` |
| 런타임 | `data/runtime_v3/{ledger.sqlite3, checkpoints/, readmodel/, tape/, control_inbox.sqlite3}` |
| 재생·연구 | `data/replay_v3/runs/<runkey16>/` · `data/research_v3/{studies,artifacts}/` |
| 보관 | WARM `data/archive/<store>/<yyyy>/<mm>/` + `retention_log.jsonl` → COLD(OWN-G) |
| 증거 | `pipeline/results/session_<date>_<topic>.md` |
| 설계 원문 | `docs/research/2026-09-23-scenario-first-v3/06~12` |

`data/` 아래는 모두 gitignore. `config/v3/holdout_ledger.jsonl`만 git 추적.

## §4. 옛 ID 이관표
| 옛 | 내용 | v3.1 |
|---|---|---|
| P0 | 정본·기준선·레이크 | 0% · 10% · 20% |
| P1 | 지도 커널 | 20%(I22) · 30% · 40% |
| P2 | 시나리오 커널 | 50% · 60%(I28) |
| P3 | 캠페인 커널 | 30%(I30-a) · 60%(I29) · 70% |
| P4 | 섀도우·재생 | 80% |
| P5 | 검증 게이트 | 90%(판정 기록) |
| P6 | 24/7·데스크·dual-run | 80%(I34-a) · 90%(I34-b) · 100% |
| P7 | soak·인수 | 100% |
| P8 | 지속 연구 | 연구(막대 밖) |
| I21(holdout 부분) | holdout 선잠금 | I21-a |
| I34 | 데이터 플레인·복구 | I34-a(80) · I34-b(90) |
| D01–D07 | 정답지 v1/v2 대조 | 완료 → D08이 흡수 |
| I01 | 실시간 기록·retention | I20-b · I20-f · I34-a · I34-b |
| I02 | 프레임·이력·상태 계약 | I22 · I25 |
| I03 | 구조 앵커·시나리오 영속화 | I23 · I24 · I26 |
| I04 | 트리거 상태기계·캠페인 코어 | I27 |
| I05 | PB01 수직 경로 | I30 (+ I33 fixture) |
| I06·I07 | PB02~05 연결 | I27 · I30 |
| I08 | 공동 사이징·예약 | I29 |
| I09 | 집행·부분체결·보호 재무장 | I31 |
| I10 | 양방향 장부 | R08 |
| I11 | 회계 대사 | I30 · I31 |
| I12 | 재생 성능 | I32 |
| I13·I14 | 지표 생산자·동결 정책 비교 | I33 · I36 |
| I15 | 관제·LLM 근거 | I35 |
| I16 | 장애·복구 시험 | I34-b · I37 |
| I17 | 인수·구판 제거 | I37 |
| R01 | 양방향 무손절 | R08 |
| R02·R03 | 포지셔닝·RS | R09 (R06 일부) |
| R04 | 장기 평가 | I37 · R07 |

## §5. 하지 않는 것 (v3 범위 밖)
- 실제 주문·서명·private endpoint · 전략별 별도 executor · LLM의 방향·수량·주문 결정.
- 유료 자료 코어 의존 · Kraken·Deribit 라이브 어댑터.
- 옛 19무기 Rust 1:1 parity · whole-strategy policy parity · disposition parity · Python으로 새 매매 규칙 재구현 · pycompat 운영 커널.
- 고정 N봉 구조 단축 · 보정 없는 확률 표기 · fixture 통과용 파라미터 변경.
- DataFusion 결정 경로 · rand/ChaCha · Python·DuckDB 레이크 쓰기 · Kafka/Redis/NATS(병목 증거 전까지).
- **상한·보존·writer·소비자 없는 저장 경로** · 화면 응답 아카이브 · 변화 없는 행을 틱마다 append · L2 diff·bookTicker 원시 저장 · 실패 run 방치(연속 실패 중단·요약만 보존) · 회전 없는 로그 · 해시 대사 전 원본 제거 · 거래 증거 삭제.
- Arm A 라이브 dual-run · Arm A 로스터·정책 변경 · Python 화면 서버.

## §6. UI 화면구성 기능명세서 — v3 데스크 (I35 상세)

> 대표님 지시(2026-09-23): "러스트만으로는 모션이 이쁘게 안 나온다, 스톡봇 대시보드 구현 참고, rewampui(글자 모션·로딩창·앱 실행창·위젯 박스·팝업) 참고".
> 해석: 서버·계산은 Rust `crypto-surface`, 화면·모션은 Svelte 5 `ui/desk`로 나눈다. 셸·모션·상태 위젯은 `stockbot-v3/ui/desk` 구현을 승계한다.
> 이 절은 I35의 세부 명세다. 판단 의미론의 정본은 STRATEGY(v3.1)이고, 구조·데이터 계층의 정본은 ARCHITECTURE §3·§4다. 이 절은 **무엇을 어떻게 보여 줄지**만 정한다. 수치 중 근거 줄이 없는 것은 전부 `# unverified initial`이다.

### §6-1. 목표·원칙

**목표** — STRATEGY OPS-01 "30초 안에 답할 화면"을 그대로 수용 기준으로 쓴다. 각 캠페인과 각 심볼에서 다음 6가지 질문에 같은 as_of 기준으로 답할 수 있어야 한다.

| # | 질문 | 답이 있는 화면 |
|---|---|---|
| Q1 | 왜 들어왔나 / **왜 안 들어왔나** | SCR-02 관찰(이 심볼 카드·why-not) → SCR-03 포지션 팝업 |
| Q2 | 지금 어떤 상태인가 | SCR-01 브리핑 → SCR-02 관찰(차트·LSM) |
| Q3 | 무엇을 기다리나 | SCR-02 카드(TRIGGERED 조건) · SCR-03 포지션 팝업(다음 T 사건) |
| Q4 | 추가와 보호는 어디인가 | SCR-03 포지션 팝업 사다리(BUILD·PYRAMID 구역, S_close·E_rt) · SCR-02 차트 캠페인 선 |
| Q5 | 무엇이 깨지면 나가나 | SCR-03 포지션 팝업 논지·결정(짝 발화·보호 2선) |
| Q6 | 비용 후 얼마인가 | SCR-03 포지션 팝업·자본 탭(net_room_r, 수수료·펀딩 차감 손익) |

**원칙**

| ID | 원칙 | 강제 방법 |
|---|---|---|
| U-1 | **화면 재계산 0.** 이동평균·R·가격대·진행률을 화면에서 다시 계산하지 않는다. 화면은 read model 값을 서식만 입혀 보여 준다 | 계약 대조 시험(§6-4 공통 수용 A-1). `ui/desk/src`에서 산술 헬퍼는 `format.ts`(자릿수·단위)만 허용 |
| U-2 | **mutation 권한 0.** 데스크 HTTP·WS에는 쓰기 라우트가 없다. 프로세스 기동·정지·토글 경로도 0이다. 현행 Python 데스크의 자동기동(`_ensure_observe_mode_bot`)이 토글을 덮어써 봇을 되살린 결함(원인 제거 커밋 `b70d00fa`)을 v3에서는 구조로 막는다 | `crypto-surface` 라우트 표에 GET·WS 구독만 둔다. arch 시험 `arch_deps`(surface → store·campaign·shadow·runtime 의존 금지, rust_python §2-3) |
| U-3 | **명령은 승인 경로로만.** KILL_ENTRIES·KILL_FLATTEN·KILL_CLEAR는 `operator_command` 호출자 허용목록 {kill.py 2곳, v3 surface 텔레그램, P7 CLI}(부록 S-11)으로만 들어간다. 웹 데스크는 명령을 실행하지 않고, 해당 CLI 문구와 텔레그램 명령을 **복사용으로 보여 주기만** 한다. KILL_CLEAR는 대표님 승인 사항이다 | `python/tests/test_operator_inbox_single_writer.py`(S-11). 웹 데스크는 허용목록에 없다 |
| U-4 | **한 화면 = 한 as_of.** 모든 섹션 머리 오른쪽에 as_of 시각을 두고, hover·키보드 포커스로 출처 전체(as_of · gen · policy_fingerprint · scenario_revision · read model 경로)를 연다(r3 — 하단 출처 줄은 화면을 무겁게 해 뺐다). 같은 화면에서 as_of가 다른 섹션은 STALE 칩으로 구분한다 | 섹션 프레임(§6-5 W-00) |
| U-5 | **빈칸은 숨기지 않는다.** 빈 상태는 사유 코드와 함께 표시한다. "없음" 라벨이나 0으로 채우기, 접어 두기를 하지 않는다(PRINCIPLES §4) | 상태 위젯 6종(§6-4 공통 상태) |
| U-6 | **데스크는 디스크에 쓰지 않는다.** 폴링 응답을 파일로 남기지 않는다. `ollama_desk_brief` 8.3GB(화면 응답 전문을 폴링마다 저장한 것, 86GB 근본 원인 조사)의 재발을 막는다 | surface 쓰기 경로 = 회전 로그뿐(7일 × 100MB, data_lifecycle §4 로그 행) |
| U-7 | **LLM 산출은 결정이 아니다.** 해석 위젯은 §19 semantic outbox의 enum 결과만 보여 주고, 모델·프롬프트 버전·만료를 함께 표시한다(OPS-02, T25) | T25 |

### §6-2. 스택·데이터 경로·계약 버전

| 층 | 선택 | 경계 |
|---|---|---|
| 서버 | Rust `crypto-surface`(Axum). 모듈 `readmodel_reader.rs` · `routes.rs` · `ws.rs` · `bin/crypto-surface.rs`(rust_python §2-2) | 의존 = domain + arrow(IPC 읽기) + axum + tokio + serde. store·campaign·shadow·runtime에 의존하지 않는다. ledger 경로를 열지 않는다(SAF-16) |
| 입력 파일 | `data/runtime_v3/readmodel/<axis>/gen-<n>.arrow`. writer는 `runtime::projection` 하나다. 새 이름으로만 생성하고 덮어쓰지 않는다. 최근 2세대, 합계 ≤ 50MB(부록 S-04 c행) | surface는 축마다 가장 큰 `<n>`만 읽는다 |
| 정적 서빙 | surface가 `ui/desk/dist`를 같은 포트에서 서빙한다. Python 화면 서버는 0이다 | 포트 = `config/v3/ops/surface.toml`. 초기값 9113 `# unverified initial`. Arm A 데스크 :9103과 겹치지 않게 한다 |
| 프런트 | Svelte 5 + Vite + TypeScript, 패키지 관리자 pnpm | Node 도구체인은 100% 눈금에서 대표님 확인 항목이다(진행률 §2). 버전은 그때 `ui/desk/pnpm-lock.yaml`로 고정한다 |
| 초기 적재 | REST 스냅샷 `GET /api/v1/rm/<axis>` → JSON 본문 + 헤더 `x-rm-schema: readmodel.<axis>.v<N>` · `x-rm-gen` · `x-rm-as-of` | 축별 1요청. 목록형 축(주문·체결·trace)은 `?page=&size=` 페이지 단위(OPS-01 "거래 목록은 페이지 단위") |
| 실시간 | WS `/api/v1/ws` 1개 연결, 구독 메시지 `{sub:[axis…]}`. 서버 → `{axis, gen, base_gen, as_of, ops[]}` 델타 또는 `{axis, gen, replace:true}` | 클라이언트 gen ≠ base_gen이면 해당 축 스냅샷을 다시 받는다(resync). 서버 heartbeat 15초, 30초 무응답이면 재연결 `# unverified initial` |
| 파싱 | Web Worker 1개(`desk.worker.ts`)가 JSON 파싱·델타 병합·축 상태를 소유한다. 메인 스레드는 축별 불변 뷰만 받아 그린다 | 병합 결과 게시는 축당 animation frame 1회 이하 |
| 계약 버전 | 스키마 SSOT = `rust/crypto-domain/schemas/readmodel/<axis>.v<N>.json`(rust_python §5-1). TS 타입은 이 스키마에서 생성하고 수기 타입은 두지 않는다(생성 도구 추가 = 의존 승인 항목) | 클라이언트는 축별로 지원 major를 선언한다. major가 다르면 그 위젯만 UNSUPPORTED 상태로 둔다. 화면 전체를 멈추지 않는다 |

**read model 축 (ARCHITECTURE §4 12축과 1:1, 축 id는 제안)**

| # | ARCH §4 축 | 축 id | 주 소비 화면 |
|---|---|---|---|
| 1 | 5자산 요약 | `rm.assets` | SCR-01 · SCR-02 · 시장 테이프 |
| 2 | 다중 TF 지도 | `rm.map` | SCR-02 |
| 3 | 파생/옵션/미세구조 | `rm.derivs` | SCR-02(호가·청산 맵·옵션·파생) |
| 4 | 해석 | `rm.interpretation` | SCR-01(방향성·뉴스·미장·달력·포지셔닝) |
| 5 | 카드북 | `rm.cardbook` | SCR-02(이 심볼) · SCR-03(대기 카드) |
| 6 | 레시피 why-not | `rm.whynot` | SCR-02 · SCR-03 |
| 7 | 자본/리스크/예약 | `rm.capital` | SCR-03 자본 탭 |
| 8 | 섀도우 주문 | `rm.orders` | SCR-03 주문 탭 · 포지션 팝업 |
| 9 | 캠페인 타임라인 | `rm.campaigns` | SCR-03 포지션 팝업 · SCR-02 차트 캠페인 선 |
| 10 | 재생/귀속 | `rm.replay` | SCR-04 |
| 11 | 능력/품질 | `rm.capability` | SCR-07 · SCR-01 원천 상태 |
| 12 | 런타임 건강 | `rm.health`(하위 `storage` 포함, data_lifecycle §6-3) | SCR-07 · SCR-06 · Annunciator · TopBar |
| 축 밖 | 진행률 | 생성기(D08-b) 산출 정적 파일 `docs/progress.v1.json`(경로 `# unverified initial`, D08-b에서 확정) | SCR-05 · TopBar 미니 |

진행률은 런타임 데이터가 아니므로 축에 넣지 않는다. surface는 이 파일을 읽어 그대로 전달한다.

### §6-3. 셸

> **v2 개정(2026-09-23 대표님 피드백)**: "사이드바는 닫을 수 있어야 함 … 디자인 사이트(rewampui)에서 볼 수 있을 거야" · "미국지수도 위에 테이프로 띄워서 미장 상황, 비트코인 상황 관련 뉴스, 시장 요약과 방향성 예측" · "카드북의 각 카드는 관찰 탭에서 심볼 데이터와 함께" · "차트 왼쪽, 그 옆에 레벨 사다리(차트와 높이 맞춤) 또는 차트 옆 호가북 + 레벨 사다리를 차트 안 토글" · "청산맵·옵션 데이터 화면" · "타임라인은 자동매매 페이지의 보유 포지션을 누르면 팝업으로" · "현행 크립토 데스크의 페이지·내용·데이터를 보고 참고". 현행 데스크(`scripts/ops/desk/shell.html`, :9103) 실화면 7장(브리핑·관찰·자동매매 운영/분석/전략·백테스트·자가발전)을 직접 보고 반영했다.

> **r3 개정(2026-09-23 대표님 2차 피드백)**: "공탐지수 표현하는 그거도 있으면 좋을 것 같고" · "위에 테이프 이동속도가 너무 빠르다" · "미국지수는 사이즈 좀 줄여서 시장요약, 전망에 넣으면 좋을 것 같고 굳이 박스를 다 칠 필요도 없을 것 같아 UIUX 스킬 참고해봐" · "경제지표 달력과 다가오는 발표 여기서 달력을 왼쪽에 두고 다가오는 지표발표를 오른쪽에 두고 누르면 세부적으로 그 지표 과거부터 현재 수치값과 앞으로 나올 발표에서 예상치, 그리고 그로 인한 시장 예상 분석" · "청산맵, 옵션 … 너무 큰 것 같아 … 부자연스럽게 크다" · "파생 시계열도 수치만 나오는 게 아니라 그 해석이 … 긍정수치인지 부정수치인지" · "자동매매 페이지에서는 호가압력이 굳이 안 들어가도 될 것 같고" · "검증 귀속보다는 그냥 백테스트라고" · "사이드바 열고닫는 버튼이 너무 아래에 있고 … 열고닫는 모션도 없고 … 버튼 위치를 어떻게 좀 잘 녹여봐". 박스 규칙은 impeccable 스킬 `layout.md` Box gate를 따른다(§6-5 W-00).

> **r4 개정(2026-09-23 대표님 3차 피드백)**: "파생지표와 해석, 근거이력이 두 행으로 나눠져 있을 필요가 없어" · "청산맵 저렇게 되어 있으면 알아보기가 힘들 것 같아. 어디가 찐하게 강하게 끌어당기는 곳인지 파악이 안 된다" · "메인 홈에 왜 eth가 들어가냐 btc 정보가 들어가야지" · "굳이 페이지 설명이 들어갈 이유가 없지. 그냥 그 페이지 제목과 소제목 뭐 그런 핵심 내용이 제목에 들어가야지".

**3-1 앱 실행창(Splash) 부팅 시퀀스** — 스톡봇 `Splash.svelte` 시퀀스를 승계한다(lead 확인 수치).

| 구간 | 내용 | 실패·예외 |
|---|---|---|
| 0 ms | 바탕색 `--splash-bg`. 부팅 요청(점검 4건)은 `main.ts`에서 병렬로 이미 시작한다 | — |
| 0–1,600 ms | 워드마크 "CRYPTO" 입자 수렴(육각 격자 샘플, 스프링 k 0.03·감쇠 0.9/frame → 1% 정착 ≈ 88 frame ≈ 1.5 s) | — |
| 800 ms | 부제 "v3 paper-shadow desk"에 글자 스크램블 1회(§6-6) | — |
| 1,500–2,800 ms | 실제 점검 4줄을 320 ms 간격으로 표시한다(줄마다 읽히는 시간 확보). ① surface 연결 `GET /api/v1/health` ② 축 스키마 major 대조 ③ runtime heartbeat 나이 ④ kill 래치·워터마크 단계 | 실패·지연은 호박색(`--warn`) 줄로 표시하고 진행은 막지 않는다. 결과는 Annunciator로 넘긴다 |
| 3,100–4,000 ms | 2겹 시차 커튼이 걷히며 본 화면 공개(520 ms + 시차 120 ms) | — |
| 예외 | **r5(대표님 2026-09-24 "앱 실행화면이 너무 짧다")로 전체 2.2 s → 4.0 s, 같은 날 재실행 0.4 s → 약 2.0 s(정적 워드마크 + 점검 줄 110 ms 간격 + 커튼)**. 같은 날 재실행 = 짧은 시퀀스. 아무 키·클릭 = 즉시 커튼. 모션 줄이기 = 정적 문구 + 점검 줄 뒤 150 ms 크로스페이드. **종료 보장**: 애니메이션 종료 신호와 별개로 타이머로 숨기고, 기동 6초 뒤에는 무조건 본 화면(시안 v1에서 종료 신호 미수신으로 실행창이 남은 결함의 재발 방지). 실행창 DOM은 `hidden`으로 시작해 스크립트가 띄운다 | "같은 날" 기록은 `localStorage`(try/catch, 실패하면 전체 시퀀스) |

**3-2 셸 구성요소**

| 요소 | 내용 | 원천 | 동작 |
|---|---|---|---|
| TopBar (52 px) | ☰ 사이드바 토글 · 브랜드 · `PAPER-SHADOW` 배지 · 봇 상태 · **kill 래치 배지**(CLEAR / KILL_ENTRIES / KILL_FLATTEN + epoch) · 워터마크 배지 W0~W5 · 플랫폼 진행률 미니(NN%) · 세션 시계(UTC·KST, 다음 1H·4H 마감 카운트다운) | `rm.health.authority` · `rm.health.storage.watermark` · 진행률 파일 | kill 배지 클릭 → 팝오버(사유·tripped_at·epoch·명령 안내). 래치 ON이면 배지는 `--crit` 상시 |
| **시장 테이프 (32 px)** | 흐르는 테이프(rewampui Velocity Marquee 방식). 항목 = 미 지수 S&P 500·나스닥·다우(장외면 선물 값 + `장외` 태그) · DXY · 미 10년물 · VIX · 금 · 크립토 BTC·ETH·SOL·XRP·BNB · BTC 도미넌스 · 전체 시총 24h | `rm.assets` · `rm.interpretation.macro`(§18 입력, 매매 판단 컨텍스트) | **초당 32 px** 흐름(3벌 연결, 한 벌 폭만큼 흐르면 되감아 끊김 없음; r3 — 이전 2 %/s ≈ 190 px/s가 너무 빨랐다) `# unverified initial`, 마우스를 올리면 멈춤, 항목 클릭 → 크립토는 SCR-02 해당 심볼·지수는 SCR-01. 값 변경 = 즉시 교체 + 600 ms 틴트(스크램블 금지). 모션 줄이기 = 정지 + 가로 스크롤 |
| Annunciator (30 px 띠) | 우선순위 순 경보: 원장·재고 불일치(R0) > KILL_FLATTEN > inbox 판독 불가 > 보호 PENDING·DEGRADED > 워터마크 ≥ W1 > 능력 DEGRADED > 축 STALE | `rm.health.alerts[]`(서버 정렬, 화면 재정렬 0) | 항목 클릭 → 원인 드로어. 정상이면 한 줄 "정상 · as_of". `aria-live=polite`는 이 띠에만 |
| **사이드바** | rewampui `Sidebar` 방식 **아이콘 레일 64 px**: 버튼 44 px, 활성 = 스프링 알약 배경 + 왼쪽 막대(강성 420·감쇠 32), hover = 아이콘 미세 모션 450 ms + 말풍선(이름·단축키 `Alt+1~8`, 레일 모드에서만). **펼침 모드 208 px**(이름 표시)와 **완전 닫힘**(폭 0) 3상태 | `nav.ts` 정적 목록 | **열고 닫기 = TopBar 맨 왼쪽 ☰(패널 아이콘)** 또는 `[` 키 — 아이콘 안쪽 패널이 열림/닫힘에 따라 접히는 모양 변화(260 ms). **레일 ↔ 펼침 = 레일 맨 위 화살표 버튼**(펼침에서는 "접기 ‹") 또는 `Shift+[`. 아래쪽 버튼·reopen 탭은 두지 않는다(r3). 닫았다 열면 마지막 열린 모드(레일·펼침)로 복귀. 전환 = 폭 모션(아래 §6-6 예외) + 이름 라벨 페이드·슬라이드. 말풍선은 `position:fixed`로 띄워 레일이 잘라도 보인다. 상태는 `localStorage`(per-viewer). 폰(≤ 760 px) = 하단 탭바(브리핑·관찰·자동매매·백테스트·더보기) |
| CommandPalette | `/` · `Ctrl K`. 결과 묶음: 화면 · 심볼 · card_id · campaign_id · 최근 · **명령 안내**(KILL_* CLI 문구 복사, 실행 0) | 목록형 축의 id 색인(Worker 보유) | ↑↓ 이동, Enter 열기 |
| 오버레이 호스트 | 드로어·모달·팝오버·토스트를 한 곳에서 관리 | `overlay.svelte.ts` 승계 | 동시에 열리는 오버레이 1개 + 토스트 ≤ 3. Esc 닫기, 포커스 가두기·복귀 |

**3-3 오버레이 사용 규칙**

| 종류 | 쓰는 곳 | 금지 |
|---|---|---|
| **포지션 팝업(대형 모달, 폭 min(1100 px, 92vw))** | 자동매매 보유 포지션 클릭 → 캠페인 전체(타임라인·사다리·논지·체결) | 팝업 안에서 또 팝업 |
| 드로어(오른쪽, 폰은 아래 시트) | 상세: 카드·레벨·주문·경보 원인·뉴스 해석 | 드로어 안에서 또 드로어 |
| 모달 | 명령 안내(kill), 계약 불일치 설명 | 데이터 입력 폼 |
| 팝오버 | 칩 설명(사유 코드·정렬 태그·LSM phase·방향성 근거), kill 배지 | 표 전체 |
| 토스트 | 캠페인 OPEN·EXIT, WS 재연결, resync 완료 | 가격 변동 알림 |

### §6-4. 화면 목록 (v2 — 8 페이지)

**격자** — 12열 격자, 열 간격 32 px. 섹션은 무테(§6-5 W-00)이고 **높이는 내용이 정한다**(고정 행 높이를 두면 무테 섹션 사이에 빈 띠가 생긴다, r3). 표기 `c×r` = 열 수 × 높이 안내(행 ≈ 88 px). 폰(≤ 760 px)에서는 1열로 쌓는다.

**페이지 머리** — 제목 = 페이지 이름 + 핵심 소제목 한 줄(예: 브리핑 `BTC · 2026-09-23 (수)` · 관찰 `BTC · 시나리오 1H` · 자동매매 `보유 n · 대기 카드 n · kill 상태` · 백테스트 `run n · 읽기 전용`). 화면 질문·설명 문장과 사용 안내 문구는 화면에 쓰지 않는다. 아래 각 화면 제목 옆 따옴표 질문은 설계용이며 출력하지 않는다(r4). 안전 표기("확률 아님·결정 아님", "매매 판단 입력 아님", `D_ESTIMATED`)는 설명 문구가 아니므로 유지한다.

**페이지 재편(v1 → v2)** — 현행 데스크의 5페이지(브리핑·관찰·자동매매·백테스트·자가발전) 흐름을 승계하고 v3 축을 붙인다.

| v2 | 페이지 | v1에서 흡수 | 현행 데스크 대응 |
|---|---|---|---|
| SCR-01 | 브리핑 | 개요(v1 SCR-01) + **시장 요약·방향성·뉴스·미장** | 브리핑(오늘·지표 해석·인물 레이더·고래) |
| SCR-02 | 관찰 | 심볼 지도(v1 SCR-02) + **카드북(v1 SCR-03)** + 파생 + **청산 맵·옵션** + 호가북 | 관찰 |
| SCR-03 | 자동매매 | 캠페인(v1 SCR-04, **포지션 팝업**) + 주문·체결(v1 SCR-05) + 자본·리스크(v1 SCR-06) + why-not | 자동매매(운영·분석·전략) |
| SCR-04 | 백테스트 | 재생·귀속·dual-run(v1 SCR-09) | 백테스트 |
| SCR-05 | 진행률 0~100 | v1 SCR-07 | — |
| SCR-06 | 데이터 용량 | v1 SCR-08 | — |
| SCR-07 | 시스템 | 능력·품질(v1 SCR-10) + 런타임 건강(v1 SCR-11) | 자가발전의 이상 후보 일부 |
| SCR-08 | 설정 | v1 SCR-12 | — |

**공통 상태 (모든 위젯, 스톡봇 `widgets/state/*` 승계)**

| 상태 | 판정 | 표시 |
|---|---|---|
| LOADING | 첫 스냅샷 수신 전 | Skeleton. 150 ms 지연 뒤에만 표시(깜박임 방지) |
| EMPTY | 축은 정상인데 항목 0 | Blank + **사유 코드**(예: `NO_OPEN_CAMPAIGN`, `NO_ARMED_CARD`)와 다음 확인 시각 |
| STALE | 축 as_of 나이 > 축별 한계 | 값은 흐리게 유지하고 호박 칩 "STALE · as-of HH:MM (N분 전)". 0이나 빈칸으로 바꾸지 않는다 |
| ERROR | REST 실패·WS 끊김·파싱 실패 | ErrorState(오류 코드·마지막 정상 gen 유지·재시도 버튼 = 재조회만) |
| UNSUPPORTED | 스키마 major 불일치 · 해당 심볼에 시장 없음(예: XRP 옵션) | ContractGap(기대 major ↔ 받은 major) 또는 사유 코드 `NO_OPTIONS_MARKET` |
| NOT_READY | 해당 능력 `CapabilityDegraded` | 위젯 머리에 능력 태그(예: `STORAGE_DEGRADED`, `B_RECONSTRUCTED`, `D_ESTIMATED`) |

**공통 수용 기준**

| ID | 기준 | 시험 |
|---|---|---|
| A-1 | 화면 표시값 = read model 값(서식만 다름) | 고정 read model fixture → 렌더 → DOM 텍스트와 fixture 필드 대조(vitest) |
| A-2 | 쓰기 요청 0 | surface 라우트 표 = GET·WS뿐, 데스크 번들에서 `POST|PUT|PATCH|DELETE` 호출 0(정적 스캔) |
| A-3 | REST p95 응답시간 측정(C100-02) | soak 계측 |
| A-4 | OPS-01 30초 | 대표님이 임의 심볼·시점을 골라 Q1~Q6을 30초 안에 답할 수 있는지 확인(C100-02) |

---

#### SCR-01 브리핑 — "지금 시장은 어떤가, 어디로 가나"

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 시장 요약·방향성 전망 | 8×4 | **맨 위 미 지수 한 줄**(작은 글씨: S&P 500·나스닥·다우·DXY·미 10년물·VIX, 장외면 선물 값 + 마감 시각 — r3에서 별도 위젯을 없애고 여기로 옮김) + 기간별(4H·1D·1W) 편향 + 근거 목록(지도 `map_bias` · 흐름 · 파생 쏠림(펀딩×OI 4사분면) · 매크로 · **심리(공포·탐욕)** · 뉴스 enum) + 요약 3줄. **고정 표기**: "방향 = 근거 요약이며 확률이 아니다(EVID-04 보정 전) · 매매 결정이 아니다(§19)". 근거 칩 클릭 → 팝오버(값·시각·출처) | `rm.interpretation.outlook`(커널 `map_bias`/`flow` + §18 결정식 + §19 enum) · `rm.interpretation.macro` |
| **공포·탐욕 지수** | 4×4 | 크립토 공포·탐욕 반원 게이지(0 극공포 ~ 100 극탐욕, 5구간 색, 값 위치 표식 — 바늘 없음) + 값·등급 + 어제·지난주·지난달 + 30일 추이 스파크라인 + 미 증시 공포·탐욕(CNN) 한 줄. "컨텍스트 — 매매 판단 입력 아님"(커널 입력 레지스트리 밖) | `rm.interpretation.sentiment`. 크립토 = alternative.me(현행 데스크 `scripts/ops/desk_data.py` `_fng_axis` 승계, 일 1회). CNN = **원천 미연결**(확인 범위: 저장소 py·rs·ts·js·json 미발견) — 선택 항목, 수집 추가는 데이터 예산(ARCH §3) 승인 후. 미연결이면 그 줄은 UNSUPPORTED `SOURCE_NOT_CONNECTED` |
| 크립토 시장 | 7×3 | 5종 표: 가격·24h·대금·호가 매수/매도 비율 막대·상대강도·추세 5상태·정렬 태그 + BTC 도미넌스·전체 시총 24h | `rm.assets[]` |
| 뉴스·해석 | 5×3 | 뉴스 목록(출처·시각·심볼 태그·영향 enum 칩, 페이지 단위). 행 클릭 → 해석 드로어(§19 enum, 모델·프롬프트 버전·만료, 원문 링크). 번역·요약은 요청 시에만 | `rm.interpretation.news` |
| **경제지표 달력**(왼쪽) | 6×3 | 이번 주부터 6주 격자(지난 날 흐림, 오늘 테두리, 월 경계 `10/1` 표기), 발표일 표식(PCE·NFP·CPI·FOMC …). 표식 클릭 → 지표 상세 | `rm.interpretation.calendar` |
| **다가오는 지표 발표**(오른쪽) | 6×3 | 가까운 순 목록: 지표명·발표 시각(KST)·남은 시간·예상(컨센서스)·이전. `EVENT_WINDOW` 태그 연결(STATE-05). 행 클릭 → 지표 상세 | `rm.interpretation.calendar` |
| 고래·포지셔닝 | 6×2 | 공개 지갑(Hyperliquid) 순포지션·롱/숏 비중·추이. 홈은 **BTC 고정**(다른 심볼은 SCR-02 관찰, r4). **"컨텍스트 — 매매 판단 입력 아님"**(커널 입력 레지스트리 밖, ARCH §3). 보존 = 요약 시계열만(상한은 데이터 설계) | `rm.interpretation.positioning` |
| 원천 상태 | 6×2 | 원천별 OK·STALE·ERROR + 마지막 성공 시각 | `rm.capability.sources` |

**지표 상세 드로어**(달력 표식·발표 행 클릭, 폭 760 px)

| 영역 | 내용 | 원천 |
|---|---|---|
| 머리 띠 | 예상(컨센서스)·이전·남은 시간, 다음 발표 시각, 원천(실제 = 발표 기관 · 예상 = FAIRECONOMY) | `rm.interpretation.calendar.indicator` |
| 과거 발표 차트 | 최근 12회: 막대 = 실제(상회 빨강·하회 파랑·부합 회색), 점 = 당시 예상, 점선 막대 = 다음 예상 | 같음(서버가 발표 이력 보관, 요약 시계열 예산 안) |
| 최근 발표 표 | 발표 월·실제·예상·서프라이즈(실제 − 예상) | 같음 |
| 시장 예상 분석 | 서프라이즈 구간(상회·부합·하회)별 **과거 평균 반응**: 표본 수·BTC 1h 평균·달러·미 금리·해석 1줄 + 이번 발표 관전 포인트 2~3줄. 고정 표기 "통계 요약·가설 — 매매 결정 아님. 발표 창의 행동은 §18 규칙(EVENT_WINDOW)만 따른다" | §18-2 근거 표 + 서버 집계(표본 수 < 5면 `LOW_N` 칩) |


- 수용: 첫 화면에서 방향성 요약·미 지수·공포·탐욕·BTC 관련 뉴스를 스크롤 없이 본다(1440×900). 방향성·지표 분석에 "확률 아님·결정 아님" 표기가 항상 있다. 해석이 만료되면 흐리게 + `EXPIRED` 칩. 달력 표식과 발표 행은 같은 지표 상세를 연다.
- STALE 한계: `rm.assets` 10초, 나머지 2~5분 `# unverified initial`.

#### SCR-02 관찰 — "이 심볼은 어디에 있고 무엇을 기다리나"

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 심볼·TF 선택 | 12×1 | 심볼 탭 BTC·ETH·SOL·XRP·BNB · 시나리오 TF(1H·4H) · 차트 TF(1m~1D) | 정적 |
| 요약 띠 | 12×1 | 가격·24h 고저·대금·펀딩(8h)·OI·basis·추세 5상태·정렬·가장 가까운 활성 레벨(ATR 배수) | `rm.assets` · `rm.derivs` |
| **차트** | 8×6 | 확정봉(재계산 0) + **겹쳐 보기 토글 6개**: [구역·레벨] [LevelEvent 표식] [캠페인 선 = 진입 띠·BUILD 구역·T1·S_close·E_rt] [청산 히트맵] [옵션 벽·max pain] [추세선]. 토글 상태 `localStorage`. 구역 클릭 → 레벨 드로어 | `rm.map.bars` · `rm.map.zones` · `rm.map.events` · `rm.campaigns.detail.ladder` · `rm.derivs.liq_map` · `rm.derivs.options` |
| **오른쪽 열** | 4×6 | 탭 3개: **[호가북 ±10bp]** 가격·수량·누적 명목 + 매수/매도 비율 막대 + 스프레드 · **[레벨 사다리]** 차트와 **같은 높이·같은 가격축**(y 스케일 공유)의 구역·blocking·T1·현재가 · **[체결 흐름]** 최근 체결·테이커 비율 | `rm.derivs.book` · `rm.map.zones` · `rm.derivs.trades` |
| **이 심볼의 시나리오 카드** | 8×3 | 카드 4종(SC-SB·SX·RB·RF) 칩: 수명 상태·주/부·정렬·net_room_r·TTL·TRIGGERED 조건 한 줄 + 짝 연결(SB↔SX, RB↔RF) + 이 심볼 why-not 최근 5건(사유 코드·수치). 카드 클릭 → 카드 드로어 | `rm.cardbook.cards[symbol]` · `rm.whynot.rows[symbol]` |
| LSM 상태 | 4×3 | 구역별 phase·a·episode·accept_count·dwell·retest | `rm.map.lsm[]` |
| **청산 맵** | 6×4 | 가격(세로) × 시간(가로) 추정 청산 밀도. **강도 4단계 색**(약 보라 → 강 노랑, 범례 표시)으로 칸을 칠해 가장 강한 곳이 한눈에 보이게 한다(연속 농도 히트맵 금지 — r4 대표님 "어디가 찐하게 끌어당기는지 파악이 안 된다"). **끌림 상위 3곳**은 가로 점선 + 라벨(순위·가격·숏/롱·추정 규모·현재가 대비 %)을 그림 위에 직접 표시하고, 오른쪽 가격대 합계 막대(현재가 위 = 숏 청산, 아래 = 롱 청산, 3·4단계만)와 현재가 선을 둔다. 그림 아래 상위 3곳 표(순위·가격·쪽·규모·거리). 태그 `D_ESTIMATED`(추정, 관측 사실 아님, OBS-06). 높이 260 px, 실제 칸 폭으로 그림(viewBox 확대 금지). 강도 단계 경계(0.15·0.35·0.55·0.75 × 최대) `# unverified initial` | `rm.derivs.liq_map`(서버 격자, 화면 계산 0) |
| **옵션** | 6×3 | BTC·ETH만(Deribit). 그래프 높이 200 px, 실제 칸 폭으로 그림(r3). 행사가별 GEX 막대(콜 +, 풋 −) + gamma flip·max pain·콜/풋 벽 선 + 만기별 IV·기대 변동폭 표. 그 밖 심볼 = UNSUPPORTED `NO_OPTIONS_MARKET` | `rm.derivs.options` |
| **파생 지표와 해석** | 7×3 | 행마다 지표(펀딩·OI·basis·CVD·테이커 매수비율)·현재값·스파크라인(서버 다운샘플)·**해석 1줄**·**판정 칩(긍정·약한 긍정·중립·약한 부정·부정, 롱 기준)** + 맨 아래 종합 한 줄(펀딩×OI 4사분면 위치). 판정은 §18-2 근거 표의 결정식으로 서버가 계산한다(LLM 아님, 가설 등급 표기). **맥락 지표 — 단독 매매 신호 아님**(§18-2 "펀딩 단독 거래 금지") | `rm.derivs.series` · `rm.derivs.read`(판정·사유 코드) |
| 근거 이력 | 5×3 | 원천 근거 변경·시나리오 수명·캠페인 사건 시간 역순(페이지). 파생 지표와 같은 행(r4) | `rm.map.events` · `rm.cardbook.events` |

- 상호작용: 차트 hover ↔ 레벨 사다리 hover 동기화(같은 가격). 청산·옵션 위젯의 가격 hover → 차트에 가로선 표시.
- 상태: kill 중이면 카드 영역 상단에 "KILL_ENTRIES — 카드 계산만" 띠. 1m 결손 구간은 능력 태그.
- 수용: 차트와 레벨 사다리의 가격축이 일치한다(같은 가격이 같은 높이). 토글 6개가 각각 켜고 꺼진다. 청산 맵·옵션이 스크롤 1회 안에 보이고 글자 크기가 본문 표와 같은 단계다. 파생 지표 5개 모두 판정 칩과 해석이 있다. "왜 안 들어왔나"를 이 페이지 안에서 사유 코드 + 수치로 답한다(3클릭).
- STALE 한계: 호가 5초, 봉 sTF 마감 + 2분, 청산·옵션 5분 `# unverified initial`.

#### SCR-03 자동매매 — "무엇을 들고 있고 무엇을 기다리나"

탭 4개: **운영 · 성과 · 자본·리스크 · 주문·체결**.

**운영 탭**

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| KPI 띠 | 12×1 | 오늘 순실현 · 미실현 · 누적 순실현(초기 시드 %) · 봇·kill 상태 · 오늘 게이트·체결·관리 건수 | `rm.capital.today` · `rm.health.authority` |
| **보유 포지션** | 8×4 | 캠페인 카드 목록: 심볼·방향·카드 종류·빌드 상태(SCOUT_ONLY·BUILDING·BUILT·PYRAMIDED(n))·평단·현재가·R_E·S_close/E_rt까지 거리·T1까지 거리. **카드 클릭 → 포지션 팝업** | `rm.campaigns.list` |
| 대기 카드(5심볼) | 4×4 | ARMED·TRIGGERED 카드 요약 + 5심볼 배분 순위(D-4 키 순서, `CAPACITY_RANKED_OUT`) | `rm.cardbook.cards` · `rm.cardbook.allocation` |
| why-not 퍼널 | 6×3 | 단계별 탈락 수와 사유 코드(`ROOM_FAIL`·`COST_FAIL`·`OPPOSITE_CAMPAIGN_OPEN`·`CAPACITY_RANKED_OUT`·`LIQ_BEFORE_EMERGENCY`·KILL_ENTRIES·이벤트 창·NOT_READY·`STORAGE_DEGRADED`) | `rm.whynot.funnel` |
| 오늘 판단 기록 | 6×3 | 오늘 진입·보류·미생성·체결 판단 시간 역순: 시각·심볼·한 줄(사유 코드 칩 + 수치). 호가 압력은 두지 않는다(r3 — 호가는 SCR-02 오른쪽 열이 소유) | `rm.campaigns.events` · `rm.whynot.rows` |

**포지션 팝업** (대형 모달) — 한 캠페인의 Q3~Q6을 한 화면에:

| 영역 | 내용 | 원천 |
|---|---|---|
| 머리 | campaign_id·심볼·방향·entry_card_pin·빌드 상태·R_E·실현/미실현(수수료·펀딩 차감) | `rm.campaigns.detail` |
| 타임라인 | 가로 시간축: 체결 단계(SCOUT·TACTICAL·BUILD·PYRAMID)·ratchet·T 사건·체크포인트·익절·EXIT(F-11 사유). 서버 순서 = 원장 seq | `rm.campaigns.detail.timeline` |
| 캠페인 사다리 | 진입 띠·BUILD 구역·T1(T_k)·**S_close·E_rt 두 선**(no-retreat 이력 점)·평단·청산가 | `rm.campaigns.detail.ladder` |
| 논지·결정 | thesis health 4층, 마지막 결정 행(R0~R19)과 reason, 논지 사망 조건(짝 발화, 핀 기하), R 분모 `|P−E|+slip+수수료`, net_room_r. R7 상위 TF 반대 구조 = THESIS_DEGRADE 강등 표시(EXIT 아님) | `rm.campaigns.detail.thesis` |
| 체결 | 이 캠페인의 주문·체결·취소 | `rm.orders.*[campaign]` |

- 수용: 보유 포지션 1건 클릭 → 팝업 하나로 Q3~Q6에 답한다. S_close·E_rt 표시값이 후퇴하면(롱 기준 이전 값보다 낮으면) 계약 대조 시험 실패.

**성과 탭** — 현행 데스크 분석 탭 승계(값은 서버 계산): KST 달력일별 실현 손익 막대(무거래일 포함) · 평가액 곡선(펀딩 제외 표기) · BTC 대비 성장 · 언더워터 · 최근 청산 표(심볼·방향·net-R·복기 판정·사유·시각) · 비용 축(수수료·펀딩 누계).

**자본·리스크 탭**

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 자본 타일 | 3×2 ×2 | Equity_snapshot(init + Σ실현 + min(0, Σ미실현)) · 사용 증거금 | `rm.capital.equity` |
| 심볼별 노출 | 6×3 | 심볼·방향·수량·레버리지 L*·청산가·E_rt까지 거리·isolated margin | `rm.capital.positions[]` |
| 예약·feasibility | 6×3 | 공동 feasibility 잔여, 예약 중 CapitalRequest | `rm.capital.reservations` |
| 합산 비상선 손실 | 6×2 | Σq·|avg−E_rt|(R 단위, 측정만 D-8) | `rm.capital.emergency_loss` |
| MMR 표 버전 | 6×2 | 심볼별 MMR·provenance(BNB 0.010 provenance C, 결정 A4)·config 버전 | `rm.capital.mmr` |

- 측정 전용 지표(daily_loss·heat·cluster)는 "측정만" 칩. 모든 금액 USDT·자릿수 고정, 계산 0.

**주문·체결 탭**

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 미체결 주문 | 12×3 | post-only 페그 주문(가격·상한 p*)·reduce-only·시간 상자 남은 시간·idempotency 키 | `rm.orders.open` |
| 체결 | 12×3 | 체결가·수량·maker/taker·수수료·체결 모형 태그·캠페인 id(페이지) | `rm.orders.fills` |
| 취소·거절 | 12×2 | 취소 사유(TRIGGERED 시 SCOUT 취소, kill, 창)·거절 코드 | `rm.orders.cancels` |

- 머리 고정 표기 "paper-shadow · 실주문 0". 목록은 페이지 단위.

#### SCR-04 백테스트 — 재생 run·귀속·dual-run (현행 데스크 백테스트 대응)

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 재생 run 목록 | 6×4 | runkey·입력 매니페스트 해시·정책 fingerprint·DecisionHash·상태·크기(전체 20GB LRU, golden·표시 run 제외) | `rm.replay.runs` |
| run 요약 | 6×2 | 캠페인 수·순손익·수수료·펀딩·maker 비율 | `rm.replay.summary` |
| 귀속 | 6×2 | 알파 ↔ 집행 귀속(진입 위치·관리·비용) | `rm.replay.attribution` |
| dual-run 교차표 | 12×3 | I36 divergence census(Arm A 후보 ↔ v3 카드 상태, 비게이트, BURNED 창 표시) | `rm.replay.divergence` |

- 상호작용: 읽기 전용. run 시작 버튼은 두지 않는다. 재생은 CLI `crypto-runtime replay`로만 실행한다(U-2). 화면은 "명령 안내" 모달에서 문구만 보여 준다.
- 상태: BURNED 창(2026-09-18 08:07Z~)에 걸친 run은 `BURNED` 칩, M1 증거로 표시하지 않는다(S-09).
- 수용: run 비교 수치는 read model 값 그대로. 두 run의 차이도 서버가 계산한 값만 쓴다.

#### SCR-05 진행률 0~100

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 11단 막대 | 12×1 | 눈금 0·10·…·100. 현재 % = **완료 행 ÷ 10**(결정 C1). 0% = 설계 동결(시작점) | 진행률 파일 |
| 배지 3개 | 4×1 ×3 | 플랫폼 NN% · 설계 배지 g/12 · 경제성 M0~M3 상태(합치지 않음, 진행률 §1-1) | 같음 |
| 체크포인트 표 | 12×5 | 10행(10%…100%): 이름·포함 ID·상태·다음 행 green check g/n(표시만, %에 가산 0)·판정일·증거 링크 | 같음 |
| check 드로어 | — | check_id·소유 ID·명령·기대 정규식·증거 경로·T 번호 | 같음 |

- 상호작용: 행 클릭 → check 목록 드로어. 증거 링크 = 저장소 상대 경로(`pipeline/results/session_*`) 표시·복사.
- 상태: 파일 없음 = ERROR(`PROGRESS_FILE_MISSING`, 생성기 D08-b 미완 표시). 되돌림 이력(진행률 §7)이 있으면 해당 행에 되돌림 칩.
- 수용: 표시 % = 파일의 값. 화면에서 행 수를 세어 다시 계산하지 않는다.

#### SCR-06 데이터 용량 예산 — "저장이 상한 안에 있나"

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 워터마크 게이지 | 4×2 | 단계 W0~W5, 예산 사용률 %, C: 여유 GB, runway 일수(두 축 중 심한 쪽, data_lifecycle §6-1) | `rm.health.storage.watermark` |
| 구역별 예산 | 8×3 | 구역 Z1~Z12 사용량 막대 + 상한(정본 = ARCHITECTURE §3 전체 디스크 예산, 합계 B_v3 76.5GB · 착수 게이트 C: 여유 ≥ 115GB ∧ runway ≥ 30일) | `rm.health.storage.zones[]` |
| 스트림별 표 | 12×3 | 스트림·bytes/day·활성 보존·예산 대비 %·파일 수·8MB 미만 비율 | `rm.health.storage.streams[]` |
| 자동 압축 보관 현황 | 6×3 | 정비 태스크: 마지막 봉인·compaction·롤업 시각, 가장 오래된 미정비 파티션 나이, `retention_debt` 바이트, 최근 `RetentionApplied` 사건(스트림·파티션·원본 → Parquet+ZSTD·해시 일치·원본 제거 바이트) | `rm.health.storage.maintenance` |
| 레거시 감축 | 6×3 | Arm A·C:/pt·rust/target 등 관측 경로별 현재 GB와 감축 목표 GB(ARCH §3 감축 표). 삭제는 대표님 승인 항목이므로 "승인 대기" 칩 | `rm.health.storage.legacy[]`(정비 태스크의 크기 조회 결과, 삭제 0) |

- 상호작용: 스트림 행 클릭 → 보존 정책 드로어(소유 writer·보존 기간·GB 상한·다운샘플·초과 시 동작). `RetentionApplied` 행 클릭 → 사건 드로어.
- 상태: 정비 실패 2회 연속, WAL 체크포인트 연속 실패, 체크포인트 > 8MB는 Annunciator로 올린다(data_lifecycle §6-3). 상한이 없는 스트림이 read model에 나타나면 `UNBOUNDED_STREAM` 칩(설계 미완 표시, 대표님 지시 1).
- STALE 한계: 5분 `# unverified initial`.
- 수용: 스트림 표의 모든 행에 보존 기간·GB 상한·소유 writer가 채워져 있다. 빈칸이면 위젯 오류로 표시한다.

#### SCR-07 시스템 — 능력·품질 · 런타임 건강

탭 2개로 나눈다. 현행 데스크 자가발전의 이상 후보(2σ)는 런타임 건강 탭의 경보 원장으로 흡수한다.

**탭 1 · 능력·품질**

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 능력 행렬 | 8×4 | 스트림 × 심볼: READY / DEGRADED / NOT_READY, 원천(WS·REST SSOT 고정 선언), READY 복귀 히스테리시스(연속 60초) | `rm.capability.matrix` |
| 품질 사건 | 4×4 | CapabilityDegraded/Recovered 최근 사건, mark 폴백 사슬 상태(WS mark → REST premiumIndex → markPriceKlines 소급, S-12) | `rm.capability.events` |
| 결손 태그 | 12×2 | TAPE_INCOMPLETE·B_RECONSTRUCTED·STORAGE_DEGRADED 구간 | `rm.capability.gaps` |

- 수용: 카드 NOT_READY 사유가 이 화면의 능력 칸과 1:1로 이어진다(SCR-02 카드 드로어 → 능력 칸 링크).

**탭 2 · 런타임 건강**

| 위젯 | 격자 | 내용 | 원천 |
|---|---|---|---|
| 프로세스 램프 | 4×2 | crypto-runtime · crypto-surface · 정비 태스크 · 텔레그램 | `rm.health.processes` |
| 권한 상태 | 4×2 | AuthorityState(kill_epoch·mode·reason·tripped_at), Arm A epoch와 나란히(불일치 = 🚨, S-11) | `rm.health.authority` |
| 지연·성능 | 4×2 | ingest lag p50/95/99, barrier 닫힘 지연, 결정 지연, 원장 P0 commit p50/p99, WAL 크기 | `rm.health.perf` |
| supervisor | 6×2 | 보호전용 모드 여부, 워커 예외 횟수, 복구 시간 | `rm.health.supervisor` |
| 경보 원장 | 6×3 | 경보 이력(페이지) | `rm.health.alerts_log` |

- 상태: runtime heartbeat 나이 > 30초 `# unverified initial`이면 전 화면에 STALE 전파. surface 자체 장애는 브라우저 쪽 ErrorState(연결 끊김·마지막 수신 시각).
- 수용: `./ctl bot status`가 보여 주는 v3 AuthorityState와 이 화면 값이 같다.

#### SCR-08 설정/정보

| 위젯 | 내용 | 원천 |
|---|---|---|
| 표시 설정 | 테마(다크 기본·라이트), 모션 줄이기, 사이드바 상태(레일·펼침·닫힘), 시간대(UTC/KST) | `localStorage`(per-viewer, try/catch) |
| 정책 정보(읽기 전용) | policy_fingerprint, 파라미터 버전, 활성 절제 arm, MMR 표 버전 | `rm.health.policy` |
| 계약 정보 | 축 12개의 스키마 파일·major·서버 gen | `/api/v1/health` |
| 명령 안내 | KILL_ENTRIES·KILL_FLATTEN·KILL_CLEAR CLI 문구와 텔레그램 명령(복사만). "KILL_CLEAR = 대표님 승인" 고정 표기 | 정적 |

- 수용: 이 화면에서 바꿀 수 있는 것은 표시 설정뿐이다. 서버로 가는 설정 쓰기는 0이다.

### §6-5. 위젯 카탈로그

| ID | 위젯 | 입력 | 표시 규칙 | 금지 |
|---|---|---|---|---|
| W-00 | 섹션 프레임 | 제목·상태 칩·as_of | **무테 섹션**: 위쪽 1 px 선 `--line` + 머리(제목 13.5 px/600 · 상태 칩 · 오른쪽 as_of 시각, hover = 출처 전체 U-4) + 본문, 섹션 사이 여백 20 px. **박스는 독립 객체만**(impeccable Box gate): 시나리오 카드·캠페인 카드·팝업·드로어·차트 그림판. 표·목록·통계는 정렬·글자·여백·1 px 선으로 묶는다. 섹션 머리 위 `SCR-0x` 같은 작은 글씨 머리표 금지 | 모든 섹션 박스, 박스 안 박스, 하단 출처 줄, 선택 표시용 >1 px 옆줄 |
| W-01 | stat tile | 값·단위·기준값·변화 | 값은 JetBrains Mono tabular. 상승·하락은 색 + 화살표 ▲▼ | 값 트윈 애니메이션 |
| W-02 | 카드 칩 | 카드 종류·수명 상태·주/부·정렬·net_room_r | 글자 코드(SB·SX·RB·RF) + 카드 색 + 틀 무늬(거부형 = 실선, 돌파형 = 점선) + 방향 화살표 | 색만으로 종류 구분 |
| W-03 | 레벨 사다리 | 구역[]·선[]·현재가 | 세로 가격축. 구역 = 띠(등급 = 채움 농도), blocking = 빗금, 보호선 = 실선(S_close)·이중선(E_rt) | 화면에서 구역 폭 계산 |
| W-04 | 타임라인 | 사건[](시각·종류·값) | 가로 시간축. 사건 종류별 도형. 겹치면 묶음 개수 표시 | 사건 재정렬(서버 순서 = 원장 seq) |
| W-05 | 게이지 | 값·상한·단계 경계 | 반원 또는 막대. 단계 경계 눈금(W1 80%·W2 85%·W3 90%·W4 95%) | 상한 없는 게이지 |
| W-06 | 스파크라인 | 시계열(서버가 다운샘플한 점) | 선 1개, 마지막 점 강조, 축 없음, hover에 값 | 화면 쪽 이동평균 |
| W-07 | 표 | 행[]·열 정의·페이지 | 행 높이 36 px, 숫자 열 오른쪽 정렬 tabular, 200행 초과 시 가상 스크롤, 페이지 단위 | 무한 누적 스크롤 |
| W-08 | 사유 코드 칩 | 코드·정의 | 코드 원문 표시 + 팝오버 정의 | 코드 번역만 표시(원문 숨김) |
| W-09 | LSM phase 칩 | phase·a·dwell | phase 원문 + 방향 기호 | — |
| W-10 | 상태 위젯 6종 | 공통 상태 표 | §6-4 공통 상태 | 빈칸을 "없음"으로 표시 |

### §6-6. 모션 사양

**토큰** (스톡봇 `tokens.css`·`motion.ts` 승계)

| 토큰 | 값 | 쓰임 |
|---|---|---|
| `--dur-hover` | 120 ms | hover·press |
| `--dur-drawer` | 180 ms | 드로어(데스크톱 오른쪽 24 px 이동, 폰 아래 32 px) |
| `--dur-modal` | 240 ms | 모달(아래 8 px + scale 0.98 → 1) |
| `--dur-flash` | 600 ms | 값 변경 배경 틴트(상승 `--up-soft`, 하락 `--down-soft`) |
| `--dur-fade` | 150 ms | 모션 줄이기의 모든 전환(크로스페이드) |
| `--ease` | cubic-bezier(0.22, 1, 0.36, 1) | 모든 전환 |
| `--scramble-frames` | 글자당 3 frame(rewampui 원본) | 글자 스크램블 확정 간격 |
| `--dur-skeleton` | 1.2 s 선형 반복 `# unverified initial` | skeleton 광택 |

전환은 transform·opacity만 쓴다. 레이아웃 속성(width·height·top) 애니메이션은 금지한다. 진행 막대 폭은 transform scaleX로 한다.

**글자 스크램블** — rewampui.com(character-scramble-text 등)은 자바스크립트 앱이라 본문을 읽지 못했다. 그래서 일반 방식으로 명세한다. 수치는 `# unverified initial`이고, **구현 전에 브라우저로 원본 효과와 맞춘다.**

| 항목 | 명세 |
|---|---|
| 방식 | 각 글자 칸이 무작위 문자를 순환하다가 **왼쪽부터 차례로 최종 글자로 확정**된다 |
| 문자 집합 | `A–Z a–z 0–9 @#$%&`(rewampui `CharacterScrambleText` 원본). 한글 원문이면 확정 전에 기호 `@#$%&`만 순환 |
| 시간 | 원본 = **글자 1개가 animation frame 3개마다 왼쪽부터 확정**(60 fps ≈ 50 ms/글자), 총 프레임 = 글자 수 × 3, 순환 갱신 = frame당 1회, 공백은 순환하지 않음. 트리거 = 마운트 + 클릭(재생) |
| 폭 | 고정폭(JetBrains Mono) 또는 `min-width`로 칸 폭을 잠가 레이아웃이 흔들리지 않게 한다 |
| 적용처 | Splash 부제 1회 · 화면 제목 진입 1회 · 카드 칩 수명 상태가 **TRIGGERED로 바뀌는 순간** 1회 · 캠페인 OPEN·EXIT 토스트 제목 · 사유 코드 칩 첫 등장 |
| 금지처 | **실시간 가격**·수량·손익·R·net_room_r·시계·진행률 숫자·표 셀·kill 배지·경보 문구. 같은 요소에서 1초 안에 다시 발생하면 생략한다 |
| 접근성 | `aria-label`에 최종 문구를 둔다. 순환 중인 문자는 `aria-hidden` |
| 모션 줄이기 | 스크램블 없이 최종 문구를 바로 표시 |

**기타 모션**

| 대상 | 규칙 |
|---|---|
| 로딩 skeleton | 150 ms 지연 뒤 표시, 광택 1.2 s. 모션 줄이기면 광택 없이 정적 회색 |
| 진행 바 | Splash 점검 = 결정형(4단계). 재생 run 진행 = 결정형(read model의 진행 값). 값이 없으면 막대 대신 "진행 값 없음" 문구(가짜 비결정형 막대 금지) |
| 숫자 전환 | 가격·수량·R·손익은 **즉시 교체** + 600 ms 배경 틴트. 중간값을 보여 주는 트윈은 금지한다(판단 화면에 존재하지 않는 값이 나타나므로). 진행률 막대 폭만 240 ms 전환, 숫자는 즉시 |
| 카드 상태 전이 | 칩 테두리 색 180 ms 전환 + TRIGGERED 때 스크램블 1회 |
| 시장 테이프 | rewampui `VelocityMarquee` 방식: 같은 항목 3벌을 이어 `translate3d`로 흘림(한 벌 폭에서 되감기), 속도 **32 px/s** `# unverified initial`(r3), 마우스 올림 = 정지, 탭이 숨으면 멈춤. 값 교체는 즉시(틴트만) |
| 사이드바 | rewampui `Sidebar` 방식: 활성 알약·막대 = 스프링 강성 420·감쇠 32, 말풍선 = 140/220 ms(x −8 → 0, scale 0.96 → 1), 아이콘 hover 모션 450 ms. **열고 닫기·펼치기 = 폭 모션 260 ms `--ease`**(`@property --sbw` 등록 길이 전환, 본문이 함께 밀림) + 이름 라벨 페이드 180 ms·슬라이드 220 ms + ☰ 안쪽 패널 접힘 260 ms. **레이아웃 속성은 움직이지 않는다는 일반 규칙의 예외**: 사이드바는 본문 폭을 바꾸는 레이아웃 요소라 폭 전환이 필요하다(r3 대표님 "열고닫는 모션이 없는 게 아쉽다"). 모션 줄이기 = 즉시 전환 |
| reduced-motion | OS 설정 또는 `data-motion="reduce"`면 모든 전환 = 150 ms 크로스페이드, 스크램블·광택·입자 수렴 끔, 틴트는 애니메이션 없이 600 ms 정적 표시 | 테이프 = 정지·가로 스크롤 |

### §6-7. 디자인 토큰

다크가 기본이다. 라이트는 스톡봇 라이트 토큰(본문 대비 4.5:1 보정분)을 승계한다. 토큰은 `ui/desk/src/lib/tokens.css` `:root`에 둔다.

| 분류 | 토큰 | 값 | 규칙 |
|---|---|---|---|
| 바탕 | `--bg` `--s1` `--s2` `--s3` | #0b1220 · #0f182a · #141f37 · #1a2844 | 스톡봇 값 승계 |
| 선 | `--line` `--line2` | #22314f · #30436a | — |
| 글자 | `--ink` `--ink2` `--ink3` | #e7edf6 · #aab6ca · #7d8aa1 | — |
| 선택·포커스 | `--accent` | #b69cff | 선택·포커스·브랜드에만 |
| 상승/하락 | `--up` `--down` | #ff5468(빨강) · #4a8dff(파랑) | 스톡봇 한국 관례 승계(가정: 대표님 변경 가능). 롱 = up, 숏 = down |
| 상태 | `--ok` `--warn` `--crit` `--live` | #34d1a4 · #f5a524 · #ff7a45 · #2ad4c4 | ok = 시스템 정상 전용. STALE = warn. kill 래치 ON = crit |
| 카드 4종 | `--card-sb` `--card-sx` `--card-rb` `--card-rf` | #4cc9f0 · #f472b6 · #a3e635 · #fdba74 `# unverified initial` | 카드 칩·지도 표식에만. 글자 코드와 틀 무늬를 반드시 함께 쓴다. 경보 색과 구분되는지는 visual-validation에서 대비·색각 검사로 확정 |
| 정렬 태그 | WITH · NEUTRAL · AGAINST | WITH = `--ink` 채움 · NEUTRAL = `--ink3` 외곽선 · AGAINST = `--warn` 외곽선 | AGAINST는 제약(전량 resting·PROMOTE 불가, D-26)이 있어 주의색 |
| 순위 태그 | 주 · 부 | 주 = 채움 · 부 = 외곽선 | — |
| 타이포 | `--f-sans` · `--f-mono` | Pretendard Variable · JetBrains Mono | 숫자는 모두 `font-variant-numeric: tabular-nums`. 글꼴 파일은 `ui/desk/public/fonts`에 자체 호스팅(오프라인 동작) |
| 크기 | `--fs-12`~`--fs-32` | 12·13·14·15·16·18·20·24·32 px | 본문 최소 12 px |
| 간격·모서리 | `--sp-*` · `--r-panel` `--r-chip` `--r-overlay` | 4·8·12·16·24·32 px · 8·4·12 px | — |
| 층 | `--z-*` | rail 10 · masthead 20 · drawer 40 · backdrop 50 · modal 60 · popover 70 · tooltip 90 · splash 100 | 스톡봇 승계 |

### §6-8. 성능 예산 (전부 `# unverified initial`, 100% soak에서 실측으로 잠금)

| 항목 | 예산 |
|---|---|
| 프레임 | 60 fps 유지. 메인 스레드 작업 ≤ 8 ms/frame |
| 동시 애니메이션 | ≤ 6개. 스크램블 동시 ≤ 2개. 초과분은 즉시 최종 상태로 |
| WS 델타 | Worker가 축별로 모아 animation frame당 1회 게시. 틱커는 250 ms마다 1회 반영 |
| 느린 클라이언트 | surface는 클라이언트 송신 큐가 차면 중간 델타를 버리고 `resync`를 보낸다. 클라이언트는 스냅샷을 다시 받는다 |
| 숨은 탭 | 렌더 중지, WS 유지. 다시 보이면 gen 차이를 확인하고 필요하면 resync |
| 번들 | 초기 JS ≤ 250 KB(gzip). 화면별 지연 로딩 |
| 첫 화면 | 커튼이 걷힌 뒤 1초 안에 SCR-01 값 표시(스냅샷 캐시 없음 기준) |
| REST | p95 ≤ 200 ms(C100-02에서 측정) |
| 표 | 200행 초과 가상 스크롤, 페이지 크기 50 |
| 메모리 | 브라우저 탭 힙 ≤ 300 MB |

### §6-9. 접근성

| 항목 | 규칙 |
|---|---|
| 대비 | 본문 4.5:1, 큰 글자·아이콘 3:1(WCAG 2.2 AA) |
| 색 의존 금지 | 방향 = 색 + ▲▼, 카드 = 색 + 글자 코드 + 틀 무늬, 상태 = 색 + 문구 |
| 키보드 | 모든 조작 키보드 가능. `/`·`Ctrl K` 팔레트, Esc 오버레이 닫기, 포커스 링 `--accent` 2 px |
| 오버레이 | 포커스 가두기, 닫으면 여는 요소로 포커스 복귀, `role=dialog`·`aria-modal` |
| 실시간 읽기 | `aria-live=polite`는 Annunciator에만. 가격 틱은 읽지 않는다 |
| 표 | `th scope`, 정렬 상태 `aria-sort` |
| 모션 | reduced-motion 존중(§6-6) |
| 터치 | 폰에서 터치 대상 ≥ 44 px |

### §6-10. 현행 Python 데스크에서의 이관 순서와 폐기

현행 = `scripts/ops/crypto_desk.py`(3,132줄, :9103, orca 제어면 소유, ARCH §4). Arm A 라이브는 영구 정지다(결정 B4).

| 단계 | 시점 | 내용 |
|---|---|---|
| M0 | 지금 ~ 90% | Python 데스크는 유지보수만 한다. 새 기능은 0이다. 자동기동 결함은 `b70d00fa`로 제거됐다 |
| M1 | 20% 완료 뒤 착수(대표님 2026-09-24 승인) · 수용 100%(C100-01) | `crypto-surface` + `ui/desk` 셸·계약·상태 위젯. 이후 눈금마다 그 눈금의 read model 화면을 붙인다(30~40% 지도 → SCR-02 차트·사다리, 50% 카드북, 60~70% 자본·관리 → SCR-03). SCR-07·SCR-06을 먼저 붙인다(런타임 건강·저장 축만 있으면 됨) |
| M2 | 100% | SCR-01~03을 붙인다(80%·90%에서 생긴 read model 사용) |
| M3 | 100% | SCR-04 백테스트(읽기 전용), SCR-05 진행률(D08-b 생성기 파일) |
| M4 | 100%(C100-03) | 텔레그램 알림·조회 이관(읽기 전용). kill은 `operator_command` |
| M5 | 100%(C100-10·11) | Python 데스크 퇴역: `legacy/`로 이동, :9103 종료. 삭제는 대표님 승인 항목. orca 제어면 등록 변경은 프로젝트 밖이므로 대표님이 대상을 지정한 뒤 한다 |

**라우트 처분표** — 처분은 라우트 이름 기준 제안이다. 각 라우트의 내용·소비자는 이번에 확인하지 않았다. C100-10 전에 라우트별 소비자를 확인한다.

| 현행 라우트 | 처분 |
|---|---|
| `/api/overview` · `/api/markets` · `/api/status` | SCR-01 · 시장 테이프 · SCR-07로 이관 |
| `/api/observe` · `/api/observe/summary` | SCR-02로 이관 |
| `/api/interpretation` | SCR-01 방향성·뉴스 해석(§19 outbox enum)으로 이관 |
| `/api/funnel` · `/api/rejected` | SCR-02 · SCR-03 why-not으로 이관 |
| `/api/portfolio` · `/api/risk_policy` · `/api/sizing_cells` | SCR-03 자본·리스크 탭으로 이관 |
| `/api/trade` · `/api/trade/journal` | SCR-03 보유 포지션·포지션 팝업·주문 탭·성과 탭으로 이관 |
| `/api/replay/result` · `/status` · `/entries` · `/compare` · `/setup` | SCR-04(읽기 전용)로 이관 |
| `/api/replay/run` · `/variation` · `/dials` | **폐기** — 재생 실행은 CLI만(U-2) |
| `/api/kill` · `/api/ctl` · `/api/autotrade` | **폐기** — 데스크 mutation 0(U-2·U-3) |
| `/api/briefing` | **폐기** — 폴링마다 응답 전문 저장 경로(U-6). 해석은 outbox enum으로 대체 |
| `/api/logs` | SCR-07 경보 원장으로 대체, 원문 로그 열람은 폐기 |
| `/api/bundle_*` · `/api/graduation*` · `/api/growth_policy` · `/api/self_improvement` · `/api/insights` · `/api/roster` · `/api/context` | 폐기 후보(v3 12축에 대응 축 없음). 소비자 확인 뒤 확정 |
| `/api/perf_series` | SCR-03 성과 탭으로 이관 |
| `/api/macro/history` · `/api/hyperliquid/*` | SCR-01 시장 요약(미 지수 줄)·달력·지표 상세·고래·포지셔닝으로 이관(요약 시계열만, 보존 상한 = 데이터 설계) |

### §6-11. 구현 체크포인트 매핑 (진행률 100% 눈금의 I35 하위 작업)

하위 작업은 check 수를 늘리지 않는다. n은 0 게이트에서 동결되므로 기존 check C100-01~03에 묶는다(진행률 §1-2·§3).

| 하위 작업 | 내용 | 산출 파일 | 선행 | 묶이는 check | 수용 |
|---|---|---|---|---|---|
| I35-a | 스키마 12축 v1 + TS 타입 생성 | `rust/crypto-domain/schemas/readmodel/*.v1.json` | 80%(`runtime::projection`) | C100-01 | 스키마-타입 불일치 0 |
| I35-b | `crypto-surface`: reader·REST·WS·정적 서빙, 쓰기 라우트 0 | `rust/crypto-surface/src/{readmodel_reader,routes,ws}.rs` · `bin/crypto-surface.rs` | I35-a | C100-01 | `cargo test -p crypto-surface` ✓ok · arch_deps ✓ok · A-2 |
| I35-c | `ui/desk` 셸: Splash·TopBar·Annunciator·Rail/Tabbar·CommandPalette·오버레이·토큰·모션 | `ui/desk/src/lib/shell/*` · `tokens.css` | Node 도구체인 승인 | C100-01 | reduced-motion 경로 시험, 스크램블 금지처 정적 스캔 |
| I35-d | 상태 위젯 6종 + 위젯 카탈로그 W-00~W-10 + Worker | `ui/desk/src/lib/widgets/*` · `desk.worker.ts` | I35-c | C100-01 | A-1 계약 대조 시험 |
| I35-e | 화면 SCR-01~08(v2 8페이지) | `ui/desk/src/lib/pages/*` | I35-d | C100-01 | 화면별 수용 기준 |
| I35-f | T25 · 화면 재계산 0 · why-not 사유 코드 · REST p95 측정 · 30초 확인 | `ui/desk/tests/*` · soak 계측 | I35-e | C100-02 | T25 ✓ · A-1~A-4 |
| I35-g | 텔레그램 알림·조회 이관(읽기 전용, kill = `operator_command`) | surface 텔레그램 모듈 | I35-b | C100-03 | 호출자 허용목록 시험(S-11) |
| I35-h | Python 데스크 퇴역(§6-10 M5) | `legacy/` 이동 | I35-e·C100-10 | C100-10·11 | :9103 응답 0, 대표님 OK |

위험: Node 도구체인이 아직 승인되지 않았다(진행률 §3 100% 위험). 스크램블 수치는 rewampui 원본과 대조하기 전까지 `# unverified initial`이다. 카드 4종 색은 visual-validation 검사 전까지 확정하지 않는다.

## §7. 경제성 트랙 (M0~M3 — 막대와 별도 표시)
- 배지 4개: M0 측정 신뢰 · M1 holdout 비용 후 엣지 하한 > 0 · M2 월 로그수익 하한 ≥ log 1.5 · M3 일 기하평균 하한 ≥ 10%(`STRATEGY.md` §0-2 D-1).
- 상태 집합: `NOT_RUN · PENDING_FORWARD(d/n*일) · PASS · FAIL · INCONCLUSIVE · SAMPLE_INSUFFICIENT · DATA_UNAVAILABLE`. v3.1의 `INCONCLUSIVE_NO_UNTOUCHED`는 PENDING_FORWARD로 흡수한다.
- M1 판정식 = D-1식(KST 일 로그수익 단측 α 0.0125 하한 > 0, 체결 arm ③ 비관). 대상 = H1 mask fingerprint(I33-p).
- historical FINAL = D-35 (a) 셀 묶음 1회. 채택되면 forward 창은 보강 증거로 강등된다. FINAL이 소모됐거나 셀이 `DATA_UNAVAILABLE`이면 forward 창 [T_f, T_f+n\*)으로 판정한다(동결 시각 T_f 뒤 달력 창을 공개 아카이브에서 다시 적재해 같은 커널로 재생).
- 배지와 함께 보이는 값: policy fingerprint(짧게) · historical FINAL 잔여(1 또는 0) · forward 창과 경과 일수 · 하한 L(α 0.0125, arm ③) · MDE와 μ_target · DSR·PBO 공시값.
- M2·M3는 M1 PASS 뒤에 평가한다. 플랫폼 100%의 조건이 아니다. 막대와 평균 내지 않는다.
- ② 플랫폼 구현/인수는 패키지 기술 적격·동일 커널 측정·안전·복구·저장·데스크 계약으로 판정한다(D-40). M1 FAIL은 해당 패키지 승격을 막고 새 정책은 연구→새 동결→새 창으로 평가한다. 기동 권한은 별도로 유지한다.

```
플랫폼  ██████░░░░ 60%   (60 완료 · 다음 눈금 70: 3/11 · 선행 green 4)
설계    PASS (D08 판정일)
경제    M0 PASS · M1 PENDING_FORWARD 41/390일 [fp 3a9c…, FINAL 잔여 0] · M2 대기 · M3 대기
```
- 위 블록은 표시 형식 예시다(값은 가상).
- 대표님께 미리 알릴 점: forward 창 n\*은 가정상 수백 일일 수 있다(약 390~870일, `# unverified initial`). 그래서 플랫폼 100%인데 M1이 PENDING인 상태가 정상적으로 생길 수 있다.
