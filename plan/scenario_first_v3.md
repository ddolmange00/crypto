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
  - k = 자기 check와 그 아래 모든 눈금 check가 green인 가장 높은 눈금(눈금 PASS = check 전량 green ∧ 그 커밋의 ⑦ 전체 회귀 1회 green ∧ lead 판정 ∧ 대표님 OK).
  - g/n = 눈금 k+10의 green check 수 ÷ 전체 check 수.
- **n은 0% 시작점에서 동결한다.** 바꾸려면 재승인.

  | 눈금 | 10 | 20 | 30 | 40 | 50 | 60 | 70 | 80 | 90 | 100 |
  |---|---|---|---|---|---|---|---|---|---|---|
  | n | 18 | 14 | 12 | 12 | 14 | 11 | 11 | 13 | 23 | 12 |
- 90% n 13 → 23: 대표님 2026-09-27 "저대로 플랜에 넣고 일단 권장대로 가자"(컨텍스트 층 I38-a·b·c·d·e·f, C90-14~23) = 재승인.
- 위 눈금 check를 먼저 끝내면 %에 넣지 않고 `선행 green n건`으로 따로 보인다.
- 회귀로 check가 red가 되면 k가 자동으로 내려간다. 내려간 이력은 `aibrain/state/STATUS.md`에 한 줄.

### §0-4 %를 올리지 않는 것
증거 경로 없는 `완료` · 문서·계획·테스트 파일이 있기만 한 것 · `cargo check`만 통과한 것 · 재실행하지 않은 세션 기록 · 경제성 PASS.

### §0-5 판정 절차
1. lead가 check 표와 ⑦ 회귀 요약 줄을 인용해 판정한다.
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
| 포함 ID · check | I20(C10-01~03·14) · I20-b(C10-04~06) · I20-c(C10-07~10·12) · I20-d(C10-15·16) · I20-f(C10-17·18) · I21-a(C10-11) · 공통 C10-13(⑦ 회귀). n = 18 |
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

### §1-9 90% — 검증 판정 기록 + 24/7 shadow 코어
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 80% `완료`. C90-09~12(I34-b)는 `M0 PASS ∧ M1 ≠ FAIL`(D-33) 뒤에만 |
| 포함 ID · check | I38-a(C90-14·15) · I38-b(C90-16·17) · I38-c(C90-18·19) · I38-f(C90-23) · I38-d(C90-20·21) · I38-e(C90-22) · I33(C90-01·02·04·05·07·08) · R05·R07-a(C90-03) · I33-p(C90-06) · I34-b(C90-09~12) · 공통 C90-13. n = 23 |
| 수용 명령 → 기대 출력 | `pipeline/results/session_<d>_v3_validation_ladder.md` ①~⑦ · holdout 원장에 `FreezeEvent`·`PowerRegistration`·(`HoldoutOpened` 또는 `ForwardWindowDeclared`) 행, `crypto-runtime holdout verify` → `chain=ok` · M0 = PASS · M1 ∈ {PASS, INCONCLUSIVE, SAMPLE_INSUFFICIENT, PENDING_FORWARD} 기록 · `cargo test -p crypto-runtime --test recovery --test supervisor --test authority_inbox --test storage_watermark` → ✓ok |
| 반례 T | T26 T39 T43 T44 T88 T112 T113 T119 T120 T121 T125 T127 T128 T135 |
| 대표님 확인(필수) | 동결 사건 · M1 판정 보고 · 24/7 기동(OWN-L) · kill 입력 경로(AGENTS §1·§13) |
| 하지 않는 것 | 미측정을 PASS로 표기 · 결과를 본 뒤 격자 변경 · historical FINAL 재개봉 · M1 INCONCLUSIVE·SAMPLE_INSUFFICIENT에서 튜닝 · full-tier 정책이 H1 mask의 M1 PASS를 승계 |
| 롤백 | §1-12 |

### §1-10 100% — 데스크·dual-run 진단·soak·인수
| 항목 | 내용 |
|---|---|
| 들어가는 조건 | 90% `완료` |
| 포함 ID · check | I35(C100-01~03) · I36(C100-04·05) · I37(C100-06~12). n = 12 |
| 수용 명령 → 기대 출력 | `cargo test --manifest-path rust/Cargo.toml --locked`(default-members) + `pytest python/tests` → 전부 green · `pnpm --dir ui/desk build` → exit 0 · failure matrix 26/26 · soak 5일 리포트 · 백업·복원 훈련 리포트 · `build_cryptoplan.py --check` → exit 0 |
| 반례 T | T19~T27 E2E · T25 · T110 · T122 |
| 대표님 확인(필수) | Node·pnpm 도구체인(OWN-F) · legacy 이동·레거시 처분 · 최종 OK |
| 하지 않는 것 | Python 화면 서버 · 화면에서 재계산 · Arm A 라이브 dual-run·Arm A forward 재생(D-36) · dual-run 결과로 우위/열위 판정 · 기준선 창 결과를 M1 증거로 사용(BURNED) |
| 롤백 | soak divergence → soak 5일만 다시(% 유지) · failure matrix red → 그 항목 소유 눈금 |

### §1-11 의존 그래프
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
| M1 FAIL | economic edge(결함 없음) | 되돌리지 않음. **90에서 정지**(I34-b 착수 금지) | 경제 배지 FAIL. 새 정책 = R06/R07 → 새 동결 → 새 forward 창 | 연구 트랙에서만 |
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
- 계약에 개발 산출 경로도 넣는다: `C:/pt/<고정 이름>`(ARCH §3-2 w행이 정본 = BUILD_ARTIFACT, 직전 실행 1회분, 5GB 경보 — 2026-09-24 이 줄의 옛 값 'EPHEMERAL·TTL 1일·10GB'를 정본에 맞춤) · `rust/target`(상한 8GB) · `logs/`(크기 회전 + zstd) · `data/replay_v3/runs`(LRU 20GB, golden·보고서 인용 run 제외) · `data/research_v3/studies`(5GB/개). 수치 `# unverified initial`.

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
| rust/target | 8GB |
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
| C10-12 | AGENTS §10에 `cargo test -p <crate> --locked`(⑤)·default-members 전체(⑦)와 basetemp 고정 이름 재사용 규약(ARCH §10-7) 추가 | `AGENTS.md` — 2026-09-23 반영(대표님 "문서들 전부 업데이트" 지시) | 지침 diff ✅ |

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

### I33 · 검증 사다리 (90%, 게이트)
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

### R05 · 보정 (90%)
- evidence_score 버킷별 실현 · 강도 튜플 vs 반응 · 접근 성격 가설 재검증(표본 3일 → 5년) → calibrated_probability 셀 승격 기준. check = C90-03(R07-a와 공유, walk-forward artifact).

### R07-a · 사전 등록 격자 (90%)
- 선택 가능한 설정 = DSR의 N = **38개**. 기준 설정에서 1요인씩 바꾸고 상호작용 모서리 4개만 예외. 축: 기준 1 · room_min_r 3 · mgmt.emergency_m 2 · 러너 ⑦ 3 · ⑧ 1 · ⑨ 1 · map.core_cap 2 · map.fatigue_tau_max 2 · ⑭ 1 · map.link 2 · 페그 ⑩ 3 · mgmt.k_trail 2 · horizon 2 · κ 2 · ⑰ R7 EXIT 1 · ⑫ 1 · 모서리 4 · lsm.eps_k 2 · lsm.n_arm 2 · ⑱ 1. 값 = STRATEGY §12.
- 선택 기준(사전 등록): RESEARCH 창 D-1식 일 로그수익 하한(arm ③)의 DSR 조정값 최대, 동률이면 바뀐 파라미터가 적은 쪽. VALIDATION에서는 선택안 vs 기준 1회만.
- 나머지 파라미터는 `# unverified initial`로 고정하고 R07 잔여(M1 뒤)로 둔다.

| check | 작업 | T·증거 |
|---|---|---|
| C90-03 | 격자 38개 사전 등록(결과를 본 뒤 변경 금지) + R05 walk-forward artifact. 목록 밖 config_hash 재생 요청 → 거부 | T135 |

### I33-p · 동결 사건·검정력·forward 선언 (90%)
- M1 판정 대상 = `policy_fingerprint`(SemanticFingerprint에서 `latency_model_version`을 뺀 해시; latency는 Tape 속성) 중 capability mask = **H1 tier**{BOOK: MISSING, aggTrades 수신시각: MISSING, TEXT: MISSING, mark: A_OFFICIAL 아카이브 또는 B_RECONSTRUCTED}. full-tier(호가 페그·큐 arm) 정책은 M1 PASS를 승계하지 않고 I34-b 시작 때 자기 forward 창을 `declare-forward`로 선언한다.

| check | 작업 | T·증거 |
|---|---|---|
| C90-06 | 검정력 등록: σ̂_ℓ, VIF, n\*, MDE_FINAL을 holdout 원장에 기록 + H1 mask fingerprint 등록 | 원장 `PowerRegistration` |

### I34-b · 24/7 shadow 코어 (90%)
- 선행 = `M0 PASS ∧ M1 ≠ FAIL`(D-33). 1차 운용 정책 = H1 mask fingerprint(라이브에서도 R7·R10 호가를 결정에서 가리고 경계 고정가).

| check | 작업 | T·증거 |
|---|---|---|
| C90-09 | checkpoint·recovery, supervisor 보호전용. 정합 전 신규 0 | T26 T39 |
| C90-10 | 운영자 inbox → AuthorityChanged, kill 원천 1개(`operator_command`), 첫 부팅·inbox 판독 불가 반례. **착수 조건(C10-14 safety 검수 2026-09-24 defer 3건)**: ① `./ctl bot status`가 Arm A epoch와 v3 AuthorityState를 나란히 보이고 불일치면 경보 ② trip/clear의 Arm A 기록과 inbox 기록을 직렬화(Arm A `BEGIN IMMEDIATE`를 쥔 채 inbox 기록, inbox 실패여도 Arm A 커밋) — 동시 명령에서 순서 역전 방지 ③ reducer가 FLATTEN 뒤 CLEAR 없는 ENTRIES를 받아도 FLATTEN 유지(STRATEGY RISK-06) 시험 | T43 T44 T88 T127 T128 |
| C90-11 | 저장 정비 태스크: I20-f 함수를 정비 태스크로 이관(OS 예약 해제) · 봉인 · compaction · TTL · 원장 회전(조건부) · 워터마크 W1~W5 · ballast | T112 T113 T119 T120 T121 T125 |
| C90-12 | 성능 예산 잠금값 기록 | 리포트 |

### I35 · crypto-surface + 데스크 + 텔레그램 (100%)
- 스택: Rust `crypto-surface`(Axum read model · WS 델타 · `ui/desk` 정적 dist 서빙 · 명령 경계) + **Svelte 5 + Vite + TS(pnpm)** `ui/desk`. Python 화면 서버 0. 화면 구성·기능 = §6.
- 참고(읽기만): 스톡봇 대시보드 구현 · rewampui(글자 모션·로딩창·앱 실행창·위젯 박스·팝업).

| check | 작업 | T·증거 |
|---|---|---|
| C100-01 | readmodel 세대 파일(`data/runtime_v3/readmodel/<axis>/gen-<n>.arrow`, 최근 2세대 ≤ 50MB) + Axum + Svelte 12축(Node·pnpm 승인) | `pnpm --dir ui/desk build` exit 0 |
| C100-02 | LLM 격리, 화면 재계산 0, why-not 응답에 사유 코드 포함 + p95 응답시간 측정 | T25 |
| C100-03 | 텔레그램 알림 이관(읽기 전용, kill은 `operator_command`) | — |

### I36 · dual-run 진단 (100%, 비게이트)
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
| C100-12 | ⑦ 전체 회귀 | 요약 줄 |

### R06 · R07 · R08 · R09 (연구, 막대 밖)
- R06 레시피 연구: 추세선(L3)·밴드 회귀(RF1)·naked POC 자석(L2)·옵션 만기(R_gex)·이벤트(PB06) 부품을 Tier A 패키지 후보로. 착수 조건 = T48, 표준 사다리 통과 시만.
- R07 잔여 튜닝: R07-a 밖 파라미터, M1 뒤, 사전 등록 실험. 미측정 = INCONCLUSIVE.
- R08 양방향·헤지: 격리 simulator, 무손절 원안 R00 vs 제한안 R01, T22(헤지, D-27 심볼당 one-way에 따라 이관)·T28.
- R09 포지셔닝·펀딩·이벤트·상대강도. 옵션·forceOrder 원시는 승인 시 `data/research_v3/lake_optional/` 별도 예산.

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
- 24/7 shadow 진입 = `M0 PASS ∧ M1 ≠ FAIL`(D-33). M1 FAIL(economic edge) = 90%에서 정지, 새 정책은 연구 트랙 → 새 동결 → 새 forward 창.

```
플랫폼  ██████░░░░ 60%   (60 완료 · 다음 눈금 70: 3/11 · 선행 green 4)
설계    PASS (D08 판정일)
경제    M0 PASS · M1 PENDING_FORWARD 41/390일 [fp 3a9c…, FINAL 잔여 0] · M2 대기 · M3 대기
```
- 위 블록은 표시 형식 예시다(값은 가상).
- 대표님께 미리 알릴 점: forward 창 n\*은 가정상 수백 일일 수 있다(약 390~870일, `# unverified initial`). 그래서 플랫폼 100%인데 M1이 PENDING인 상태가 정상적으로 생길 수 있다.
