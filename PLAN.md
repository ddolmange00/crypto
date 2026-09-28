# PLAN — crypto (열린 작업만)

> 규격 = `~/aibrain/main/instructions/PROJECT_LAYOUT.md` §2·§7-1. **열린 것만 적는다.** 닫히면 줄을 지우고 [CHANGELOG.md](CHANGELOG.md)에 한 줄.
> 목표 = [STRATEGY.md](STRATEGY.md) v3.1 · 구조 = [ARCHITECTURE.md](ARCHITECTURE.md) · 안전선 = [AGENTS.md](AGENTS.md) · 커서 = [aibrain/state/STATUS.md](aibrain/state/STATUS.md) · 화면 = [docs/cryptoplan.html](docs/cryptoplan.html)(`scripts/viz/build_cryptoplan.py`) · **게이트 명령·check 표·ID 상세 = [plan/scenario_first_v3.md](plan/scenario_first_v3.md)** · 반례 T = `STRATEGY.md` §13.
> 2026-09-23 v3.1 설계 동결판. 옛 ID 이관 = plan §4.

## 0. 큰 그림 — 무엇을 만들면 끝인가

**최종 완성 형태** (`STRATEGY.md` §0-1 원문)

> paper-shadow 런타임(mainnet 공개데이터 · 주문·서명 코드 0)이, 월·주·일봉 지도와 4H 흐름 위에 1H·4H 레벨 시나리오(지지 반등·지지 이탈·저항 돌파·돌파 실패)를 먼저 세우고, 시나리오가 대기 상태일 때만 15m·5m·1m 트리거(=전략)를 평가해 호가창 지정가로 단계 진입하며, 진입 뒤에도 다음 레벨의 같은 4시나리오로 불타기·익절·보호·승격·청산을 한 캠페인으로 관리하고, 같은 관측·같은 정책이면 같은 결정을 내리는(리플레이 = 라이브 동일 커널) 상태에서 측정 사다리 M0→M1→M2→M3를 통과한 상태.

**판정은 셋으로 나누고 합치지 않는다.** 설계 = D08(0% 시작점). 플랫폼 = §1 10행(100% = `PLATFORM_SHADOW_COMPLETE`: 동일 커널·복구·5일 soak·legacy authority zero). 경제성 = M0 측정 신뢰 · M1 미사용 holdout 비용 후 엣지 하한 > 0 · M2 월 로그수익 하한 ≥ log 1.5 · **M3 일 기하평균 하한 ≥ 10%**(`STRATEGY.md` §0-2 D-1), 표시 = plan §7. 90% 행은 M1 **판정 기록**만 요구한다. 24/7 shadow(I34-b) 진입 = `M0 PASS ∧ M1 ≠ FAIL`(D-33). M1 FAIL은 실패축을 귀속해 그 눈금으로 되돌린다(plan §1-12). 실거래는 없다(`AGENTS.md` §1).

**저장 원칙(대표님 2026-09-23 지시).** 모든 저장 경로는 보존 기간 · GB 상한 · 소유 writer 1개 · 디스크 워터마크 가드를 계약으로 가진다. 하나라도 비면 저장 금지(설계 미완). 활성 보존이 지난 데이터는 정비 태스크가 자동으로 봉인 → Parquet+ZSTD → 보관 계층 → 해시 검증 → 원본 제거하고 `RetentionApplied`를 남긴다. 거래 증거는 삭제하지 않고 압축 보관만 한다. 기존 약 86GB는 10% 눈금에서 감축한다(I20-d).

| 목표 | 완성 기준 | 귀속 ID |
|---|---|---|
| G1 설계 동결 | v3.1 정본 커밋 · D-13~D-38 기록 · S0·S1 accepted 0 · 화면 parity(`--check` exit 0) | D08 · D08-b |
| G2 기준선·저장·holdout | Arm A 봉인·영구 정지(D-36) · 저장 계약(B_v3 76.5GB)·워터마크 · 레거시 86GB 감축 · 자동 압축 보관 · holdout 선잠금 | I20 · I20-b · I20-c · I20-d · I20-f · I21-a |
| G3 레이크·계약 | H1 1m 레이크(writer = crypto-store 단독) · domain·수치·시간·봉 SSOT · Arm A 원장 COLD | I21 · I22 · I20-e |
| G4 지도 커널 | 생산자·sTF 뷰·blocking·LSM 21행·추세 5상태·rank가 PIT로 재현, 오라클 parity PASS | I23 · I23-d · I24 · I25 |
| G5 시나리오 커널 | 카드 4종·여지 게이트·트리거 13사건·레시피 9·미세구조 | I26 · I27 · I28 |
| G6 캠페인 커널 | 1R·feasibility·BUILD/PYRAMID·관리 R0~R19·회계 항등식·이관 동결 | I29 · I30-a · I30 |
| G7 섀도우·재생 | 3-arm 체결·보호 판정·DecisionHash·Golden Tape·공개 ingest 기록기 | I31 · I32 · I32-p · I34-a |
| G8 검증·24/7 | 사다리 판정 기록(M0 PASS·M1 기록) · 24/7 shadow 코어·저장 정비 | I33 · R05 · R07-a · I33-p · I34-b |
| G9 인수 | 데스크·dual-run 진단·failure matrix·5일 soak·legacy zero | I35 · I36 · I37 |
| G10 지속 연구 | 레시피 추가·잔여 튜닝·양방향·포지셔닝(주력과 분리) | R06 · R07 · R08 · R09 |

**파이프라인** `지도(MO1/W1/D1) → 흐름(4H) → 레벨 시나리오(4H·1H) → 발화(15m/5m/1m) → 집행(호가) → 다음 레벨 관리`. 리스크 증가 = `scenario → campaign 승인 → shadow`, 감소 = `campaign → shadow`.

## 1. 진행률 — 체크포인트 10행

**0% = 설계 동결(D08, 이번 커밋)** — 행이 아니라 시작점. 화면 진행률 = `완료` 행 수 ÷ 10. 행 `완료` = 그 눈금 check 전량 green ∧ ⑦ 전체 회귀 1회 ∧ lead 판정 ∧ 대표님 OK. 상태 = ⬜ 미착수 · 🟡 진행 · `완료`(✅ — 생성기 `build_cryptoplan.py`는 `완료` 한 단어만 세므로 칸에는 이 단어를 쓴다. 세부 g/n은 %에 더하지 않고 '다음 눈금 g/n'으로 따로 표시). 들어가는 조건·명령·기대 출력·반례 T·롤백 = plan §1.

| 눈금 | 이름 | 포함 ID | 수용 게이트 | 상태 |
|---|---|---|---|---|
| 10% | 기준선 봉인·저장 계약·데이터 감축·자동 압축 보관·도구체인·holdout 잠금 | I20 · I20-b · I20-c · I20-d · I20-f · I21-a | 봉인 매니페스트 · 정지 뒤 24h start 마커 0 · 저장 계약표 빈칸 0 · 디스크 게이트(여유 ≥ 115GB ∧ runway ≥ 30일) · 승인분 감축 실행·해시 대사 · 압축 보관 T112c T113c · clippy·arch 3종 T137 · holdout `chain=ok` | 🟡 |
| 20% | H1 레이크 + domain·수치·시간·봉 SSOT | I21 · I22 · I20-e | 매니페스트 `integrity=PASS` · seal content_hash · T01 T02 T04 T05 T27′ T38′ T45 T105 T111 T114 T115 T123 T124 T134 | 완료 |
| 30% | 지도 생산자 + 이관 동결 | I23 · I23-d · I30-a | 오라클 parity · 밀도 보고 · 처분 누락 0 · golden 동결 · T41 T49 T62 T63c T64c T65 T66c T77 T78 | 완료 |
| 40% | 레벨 상태기계·추세·rank | I24 · I25 | T09 T29b T30c T33c T34 T50~T58 T61 T74~T76 T92c T94 T95 T107 T108c T109 | 완료 |
| 50% | 카드북 + 트리거·레시피 + 조기 경제성 | I26 · I27 | FX-0918-A 보고(비게이트) · C50-14 보고(미달 = 60% 착수 보류) · T06 T08c T10 T11 T18 T29a T30 T33 T37c T40c T42c T59 T60 T63 T64 T66 T67~T72 T97c T100 | 완료 |
| 60% | 미세구조 + 자본·리스크 | I28 · I29 | T03c T08 T14 T16 T19c T23 T36c T37 T40 T42 T43c T44c T46 T73 T83 T84 T96 T98 T102 T126 T127c T131 T132 T136 | 완료 |
| 70% | 관리 문법·회계·절제 arm | I30 | T07 T12 T13 T15 T17 T21c T24c T31 T32 T35 T36 T79~T81 T85~T87 T88c T89~T91 T99 T103 T106 T108 T133 | 완료 |
| 80% | 섀도우·재생·공개 ingest 기록기 | I31 · I32 · I32-p · I34-a | debug·release 같은 DecisionHash · 휠 스모크 · 기록기 24h bytes/day · T19 T20 T21 T24 T27 T38 T47 T82 T92 T93 T97 T101 T104 T116 T117 T118 T129c T130 | 완료 |
| 90% | 검증 판정 기록 + 24/7 shadow 코어 | I38-a · I38-b · I38-c · I38-f · I38-d · I38-e · I33 · R05 · R07-a · I33-p · I34-b | 사다리 ①~⑦ · 동결·검정력·forward 원장 행 · M0 PASS · M1 기록 · T26 T39 T43 T44 T88 T112 T113 T119 T120 T121 T125 T127 T128 T135 | 🟡 |
| 100% | 데스크·dual-run 진단·soak·인수 | I35 · I36 · I37 | failure matrix 26/26 · 5일 soak(예산·divergence 0·저장 plateau) · 백업 복원 · legacy zero · T19~T27 E2E T25 T110 T122 | ⬜ |

## 2. 작업 ID (상세·check·명령 = `plan/scenario_first_v3.md` 같은 ID)

| ID | 눈금 | 작업 | 선행 | 수용 | 상태 |
|---|---|---|---|---|---|
| D08 | 0 | v3.1 설계 동결: 정본 5종·plan·rust 골격 커밋, D-13~D-38 기록, finding 반영표 | — | C00-01~08·10~12 · S0·S1 accepted 0 | 완료 — 대표님 OK 2026-09-24(OWN-E) · `pipeline/results/session_20260923_v31_design_final.md` |
| D08-b | 0 | 생성기 v3: `--check` exit≠0 · 3배지·g/n · T100+·접미 ID 링크 | D08 | C00-09 | 완료 — C00-09 green(`--check` → `parse_failures=0 evidence_missing=0 state_mismatch=0`, 2026-09-24) · `pipeline/results/session_20260924_v3_10pct_slice2.md` |
| I20 | 10 | Arm A 기준선 봉인·영구 정지 확인(D-36)·kill inbox 배선 | D08 | C10-01~03 · C10-14 | 완료 — 대표님 OK 2026-09-26 · 09-23 14:24:01 KST 정지(봇 start 마커 0) · C10-01 green(82 테이블 · 529,321 행 · 창에 못 든 행 0 · verify 82/82 · 원본 불변, `pipeline/results/session_20260924_arm_a_baseline_seal.md`) · C10-02·03 green(2026-09-25 00:42 KST 실측: 미가동 · 자동매매 의사 OFF(자동 기동 불가) · `T_stop_final` 뒤 start 마커 0(마지막 09-23 13:15) · 45 파일 55,111,554,144 B = 09-24 10:32 기준선 — 봇이 꺼진 동안 24h 용량 창 대기는 폐지, 대표님 2026-09-25 "섀도우 돌리기 완벽 구현 전까지는 봇 안켜") · C10-14 green(kill 입력 단일화, S0 검수 = safety-auditor S0 0 · opencode muse spark 1.3 xhigh S0 0·sign, `pipeline/results/session_20260924_v3_10pct_slice2.md`) |
| I20-b | 10 | 저장 계약표(보존·GB 상한·writer·소비자·워터마크)·B_v3 76.5GB·디스크 게이트·W1~W5 | D08 | C10-04~06 | 완료 — 대표님 OK 2026-09-26 · C10-05 green(`maintain --plan` clean, 09-24, `pipeline/results/session_20260924_v3_10pct_slice1.md`) · C10-04 green(2026-09-25 00:42 C: 여유 204.9 GiB ≥ 115GB; runway는 80% 기록기 24h bytes/day로 이관) · C10-06 green(COLD = `G:\내 드라이브\crypto_cold\`, OWN-G 2026-09-24) |
| I20-c | 10 | 도구체인: `python/` uv+lock · Rust 의존 재배치·lints·target 상한 · arch 테스트 3종 | D08 | C10-07~10 · C10-12 · T137 | 완료 — 대표님 OK 2026-09-26 · C10-07~10·12 green(09-24, `pipeline/results/session_20260924_v3_10pct_slice1.md`) |
| I20-d | 10 | 레거시 86GB 감축: 처분 매니페스트 → 승인 단계 실행(C:/pt·실패 run·VACUUM·무소비 저장소·Kraken zip·.git) | I20 I20-b I20-f | C10-15·16 | 🟡 C10-15 green(처분 매니페스트, `pipeline/results/session_20260924_legacy_reduction.md`) · C10-16 D2·D3·LG1 실행: 파일 217개 29,786,610,604 B 삭제 · 보존분 40 테이블 14,103 행 y 봉인 verify 40/40 · C: 여유 230.7 GB(같은 세션 결과) · LG2 부분(2026-09-25): `observation_snapshots` 1.93 → 0.58 GB(해시 대사 뒤 교체) — `runtime.sqlite3`는 데스크가 파일을 잡고 있어 데스크 정지 창 필요 · LG3는 섀도우 경로 뒤, desk_exposure 묶음은 WAL이 달라 중복이 아님(보존) |
| I20-f | 10 | 자동 압축 보관: 봉인 → Parquet+ZSTD → 보관 계층 → 해시 검증 → 원본 제거 · `RetentionApplied` · 자동 트리거 | I20-b I20-c | C10-17·18 · T112c T113c | 완료 — 대표님 OK 2026-09-26 · C10-17 green(T112c·T113c, 09-24, `pipeline/results/session_20260924_v3_10pct_slice1.md`) · C10-18 green(2026-09-26 05:07 KST 예약 실행 exit 0: `maintain-once.log` → `source_removals=122 source_bytes=1843673712 log_records=122 refused=0 stalled=0` · `data/archive/retention_log.jsonl` `source_removed` 122행(x 91 SOR_PERMANENT · y 31 RAW_ROLLING, 제거 직전 사본 재검증) · 해시 불일치 원본 제거 0, `aibrain/state/STATUS.md`) |
| I21-a | 10 | holdout 선잠금: BURNED B01~B08 · FINAL 잠금(D-35 a) · prev_sha256 체인 | D08 | C10-11 · T134 | 완료 — 대표님 OK 2026-09-26 · C10-11 green(`crypto_etl holdout verify` → `chain=ok final_locked=5 burned=27`, `pipeline/results/session_20260924_v3_10pct_slice2.md`) · T134 로더 거부는 C20-11과 함께 |
| I21 | 20 | H1 레이크: Binance USDT-M 1m 정본 + Kraken FINAL 셀 · 매니페스트·coverage matrix | I21-a I20-c | C20-01~06 · T04 T05 | 완료 — 대표님 OK 2026-09-26 · C20-01~06 green(2026-09-25): 공개 GET 1,832건 CHECKSUM 일치 → 적재 14 시리즈(binance_um 10 · 28,679,909행 · kraken 4 · 13,693,255행) · `lake verify` 2회 `integrity=PASS` seal 동일(binance_um `23861aa6…` · kraken `de142abb…`) · coverage matrix · FX-0918-A 매니페스트(결측 0) · Kraken 교차검증(native 1h = 1m 재집계 221,870h 일치) · T04·T05 시험 — `pipeline/results/session_20260925_v3_20pct_slice3.md` |
| I22 | 20 | crypto-domain 계약·수치·시간·봉·PIT + crypto-store lake reader·seal·StorageBudget·holdout 로더 거부 | D08 | C20-07~12 · T01 T02 T45 T105 | 완료 — 대표님 OK 2026-09-26 · C20-07 green(domain 계약 · `enum Symbol` · `AuthorityState` · `FORBIDDEN_CONFIG_PREFIXES` · `stream_registry.rs` R1~R11 · T45 T105) · C20-08 green(수치·시간·정준 해시 golden Rust ↔ Python 바이트 동일) — 둘 다 `pipeline/results/session_20260924_v3_10pct_slice2.md` · C20-09 green(lake reader Int64 시각 거부·tz 정규화·content_hash seal·arrow_compat golden·DuckDB VIEW 읽기 전용 T114 T124 · 실제 레이크 `verify` 2회 seal 동일) · C20-10 green(봉·PIT T01 T02 T38′ T115) · C20-11 green(holdout 로더 거부, Python 규칙 동치 14/14, T27′ T123 T134) · C20-12 green(StorageBudget + Z1 구역 상한 + 레지스트리 밖 스트림 핸들 없음 T111) — `pipeline/results/session_20260925_v3_20pct_slice3.md` |
| I20-e | 20 | Arm A 봉인 원장 Parquet ZSTD export → 대사 → COLD | I20 I20-f | C20-13 | 완료 — 대표님 OK 2026-09-26 · C20-13 green(2026-09-25: `archive verify` x 91 · y 31 = 122/122 3중 일치 · 비밀값 0 · `G:\내 드라이브\crypto_coldrchive\` 125개 292,911,916 B sha256 일치, 로컬 원본 유지) — `pipeline/results/session_20260925_v3_20pct_slice3.md` |
| I23 | 30 | crypto-map 생산자 5종·sTF 뷰·blocking·구역 · 오라클·Python parity | I22 I21 | C30-01~07 · T41 T49 | 완료 — 대표님 OK 2026-09-26 · C30-01~07 green(2026-09-25): 생산자 5종 + PIT · 뷰 7단계·blocking·T1 · T41 · 오라클 기간 레벨 32 시리즈 mismatch 0 · 봉 OHLC 불일치 0(거래량 106건 = Binance 원천 주기별 아카이브 불일치) · Python parity swing 30·VP 23 mismatch 0 · 증분 = 일괄 · perf close당 1.94 s(증분 builder 필요) — `pipeline/results/session_20260925_v3_30pct_slice1.md` |
| I23-d | 30 | 지도 밀도 보고(D-32) | I23 | C30-08·09 | 완료 — 대표님 OK 2026-09-26 · C30-08 green(표본 밀도: blocking 간격 중앙값 0.56~0.81 A_s, 월 카드 하한 미달 XRP 1개월 AGAINST만) · C30-09 green(FX-0918-A 03:00 MATCH 5 · SHIFTED 5 · MISSING 0) — `pipeline/results/session_20260925_v3_30pct_slice1.md` |
| I30-a | 30 | 기존 관리 코드 이관 감사·동결(처분표·golden 목록·legacy_git_sha) | D08 I20-c | C30-10·11 | 완료 — 대표님 OK 2026-09-26 · C30-10 green(STRATEGY §14-8 처분표, `undisposed=0`, reachable 396/434) · C30-11 green(golden 6종 126행, `legacy_git_sha=75116beb`) — `pipeline/results/session_20260925_v3_30pct_slice1.md` · **freeze** |
| I24 | 40 | 레벨 상태기계 21행·결손·barrier 전순서 | I23 | C40-01~06·10 · T50~T58 | 완료 — 대표님 OK 2026-09-26 · C40-01~06·10 green(2026-09-26): LSM 21행·반례 T50~T58·T61·T94·T95·T107·T30c·T33c·T34·T108c `lsm_transitions` 17 · barrier·전순서 T92c `barrier_order` 8 · FX-0918-A 시각표 MATCH 3·SHIFTED 9·MISSING 0(보고) · 착수 전 점검 ① 부모 등급 카드 탐색 범위 한정 ② 지도 replay builder(close당 1.96 s → 1.5 ms) · 회귀 Rust 301·Python 114 passed — `pipeline/results/session_20260926_v3_40pct.md` |
| I25 | 40 | 추세 5상태·정렬·BTC 컨텍스트·rank 전함수 | I23 | C40-07~09·11 · T09 T74~T76 | 완료 — 대표님 OK 2026-09-26 · C40-07~09·11 green(2026-09-26): 추세 5상태·성숙도 T76·EXHAUSTED T29b·정렬·BTC 컨텍스트 T74 `trend_states` 14 · rank 전함수 T75·T109 `rank_total` 5(하락 미러 = 가격 반사, STRATEGY 정정) · `perf step --stage map` H1 p50 1,357 µs(보고) — `pipeline/results/session_20260926_v3_40pct.md` |
| I26 | 50 | ScenarioBook: 카드 4종·여지 게이트·중재·능력 태그·조기 경제성 | I24 I25 | C50-01~05·14 · T30 T59 | 완료 — 대표님 OK 2026-09-26 · C50-01~05 green(2026-09-26): 카드북·짝·rank·TTL·수명·태그·중재 `scenario_book` 21 · 위험 기하·여지 게이트(p* 정본 식, 기준가 = cap) `room_gate` 7 · `arbitrate` 5 · C50-14 조기 경제성 **INSUFFICIENT**(WITH∧PRIMARY n 19 < 30, p̂ 0.421 ≥ 문턱 0.396) → D-32 결정(대표님 2026-09-26 "쭉 진행하자" = 권장안: 60% 진행, 판정 칸은 90% RESEARCH 창에서 재측정) — `pipeline/results/session_20260926_v3_50pct.md` |
| I27 | 50 | 트리거 13사건·intent·레시피 패키지 9·증거 3 | I26 I30-a | C50-06~12 · T06 T10 T11 T18 | 완료 — 대표님 OK 2026-09-26 · C50-06~12 green(2026-09-26): 트리거 문법·NEW_SWING_CONFIRMED `trigger_grammar` 22 · 의도·추격 금지 `entry_intent` 12 · 레시피 9종 컴파일·검증 `recipe_packages` 15 · 증거 RF3/4/6 6 · leg_lifecycle golden PASS · FX 카드표 0건(설계 일치) · perf p50 2,175 µs — `pipeline/results/session_20260926_v3_50pct.md` |
| I28 | 60 | 미세구조 6종·SCOUT 타이밍·결손 강등 · OFI = 1m 롤업(원시 0) | I26 | C60-01·02 · T03c T42 T136 | 완료 — 대표님 "쭉 진행하자" 2026-09-26 · C60-01·02 green: 미세구조 6종·OFI 1m 롤업(원시 0)·NotReady 타입·SCOUT 경로 강등(T03c T42 T136) `microstructure` 16 — `pipeline/results/session_20260926_v3_60pct.md` |
| I29 | 60 | 자본·리스크: u(P)·p*·feasibility(E 기준·ISOLATED·L*·MMR 표)·예약·승인·protection debt | I26 I30-a | C60-03~10 · T14 T73 T126 T131 | 완료 — 대표님 "쭉 진행하자" 2026-09-26 · C60-03~10 green: 사이징·R0/R_filled·수량 양자화·p*·feasibility L*(T84 T131)·MMR 표·예약·PYRAMID 한도·allocate·승인(모듈 전용 생성자)·kill epoch·보호 부채·golden(`add_risk_gate` 분류) `capital` 16 · `primitive_golden` 4 · `reservation` 8 · `approval` 13 · 독립 검수 S0 3건 수정 · perf campaign p95 28 µs — `pipeline/results/session_20260926_v3_60pct.md` |
| I30 | 70 | 관리 R0~R19·ratchet·PYRAMID·checkpoint·승격·회계·절제 arm | I29 I30-a | C70-01~10 · T12 T31 T133 | 완료 — 대표님 "쭉 진행하자" 2026-09-26 · C70-01~11 green: 결정 목록 R0~R19(전수 속성 시험)·T 매트릭스·R7 THESIS_DEGRADE · 보호 2선 ratchet·PYRAMID·체크포인트·kill·fingerprint · 승격·회계 항등식 · 핀 기하 논지(lsm_pinned_step + scenario::thesis) · golden PASS · 절제 arm PASS 15·PASS_FIXTURE 7·PENDING(80%) 4·FAIL 0 · 독립 검수 S0 0 · 회귀 Rust 534·Python 117 — `pipeline/results/session_20260926_v3_70pct.md` |
| I31 | 80 | crypto-shadow: 지정가 정책·3-arm·보호 판정·비용 | I30 | C80-01~04 · T19 T47 T129c | 완료 — 대표님 "쭉 진행하자" 2026-09-26 · C80-01~04 green: 지정가 정책·3-arm 체결(booked = trade-through를 큐로 상한)·부분 체결·비용·counterfactual·effect gate(재무장 no-retreat)·보호 판정(분별 stop 선 이력·mark 대체·PROT_UNION) `shadow_fills` 11 · `protection` 9 · `effect_gate` 4 · `no_private_capability` 7 · 독립 검수 S0 8건 수정 — `pipeline/results/session_20260926_v3_80pct.md` |
| I32 | 80 | 원장 writer·재생·DecisionHash·Golden Tape·퍼널 | I31 | C80-05~08·12 · T27 T38 T130 | 완료 — 대표님 "쭉 진행하자" 2026-09-26 · C80-05~08·12 green: append-only 원장·Tape·live staging(RECEIVED_AT) `ledger` 14 · `tape` 7 · Kernel::step ①~⑪·quarantine·DecisionHash·복구(commit 순서 재현) `kernel_order` 10 · `replay_determinism` 6 · `quarantine` 2 · Golden Tape engine v2 재동결(btc `05ad516a…` · fx `e2cb391e…`, debug=release) · 퍼널 항등식 3 run 위반 0 · T101 MATCH 8·SHIFTED 4 · perf replay 리포트 — `pipeline/results/session_20260926_v3_80pct.md` |
| I32-p | 80 | crypto-py 바인딩·휠 스모크 | I32 | C80-09 | 완료 — 대표님 "쭉 진행하자" 2026-09-26 · C80-09 green: 바인딩 + 휠 스모크 10 passed(scratch venv) · 도메인 u64 id 16-hex 경계 통일(Rust·Python·golden canon) — `pipeline/results/session_20260926_v3_80pct.md` |
| I34-a | 80 | 공개 ingest·capability census·capture-only 기록기 24h | I22 I20-b | C80-10·11 · T118 | 완료 — 대표님 2026-09-27 "가동필요하면 하고 끝나면 끄고 마무리" · "24시간 점검도 투머치, 이상없으면 끝내자" · C80-10 green(공개 ingest·census 호스트 실측 일치 `live_census` 21) · C80-11 기록기 기동 모드 + 실측 39분(24h → 대표님 단축): 오류·끊김·버린 행 0, 하루 환산 Tape 279 MB + staging 9 MB, census READY 35·MISSING 15(WS 3종 → REST), 워터마크 W0 — 리포트 수치만 보존, 캡처물 삭제 — `pipeline/results/session_20260926_v3_80pct.md` |
| I38-a | 90 | 컨텍스트 층 ①: 이미 있는 v3 부품 연결 — 공개 입력선(`live`) → 커널 · 미세구조(OFI·CVD·흡수·SCOUT 경로) · 증거 RF3/RF4/RF6 · 실제 펀딩(`premiumIndex`) · 비용 입력(spread p95·ATR 5m) | I32 I34-a | C90-14·15 | 완료 — 대표님 "저대로 플랜에 넣고 권장대로 가자" 2026-09-27 · 무료 아카이브(data.binance.vision) 적재: funding 전 기간 · positioning(metrics 5m) 전 기간 · trades_1m 2026-08-01~09-25(aggTrades 전 기간 100GB는 보류) · 원본 zip 삭제, lake 1.5GB · 배선: 실제 펀딩·RF3/4/6 증거·CVD·테이커 비중·ATR 5m·SCOUT 경로 → 커널(엔진 v3) · 절제 ⑳㉑㉒ PASS(전체 29 arm FAIL 0) · golden 재동결(btc `ff64b8fc…` 전이 3397 불변, COST_FAIL 240→224·ROOM_FAIL 399→415) · Rust 611 passed·pytest 122 · 과거 호가 없음 → BOOK MISSING(OFI·spread) — `pipeline/results/session_20260927_v3_i38a.md` |
| I38-b | 90 | 컨텍스트 층 ②: 포지셔닝 수집(바이낸스 롱숏 3종·OI 이력·테이커 비율·펀딩 이력, Hyperliquid 공개 포지션) + **자체 청산맵**(Rust, 지도 생산자 7 = 강도 보정자) — 유료 히트맵(CoinGlass) 대체 | I38-a | C90-16·17 | 완료 — 대표님 "권장대로 가자"·"직접 그릴수 있으면 그리는게 낫지" 2026-09-27 · 라이브 수집(바이낸스 OI 이력·롱숏 2종·정산 펀딩, Hyperliquid `/info` metaAndAssetCtxs 전용 — 주문 경로 불가 시험) · OI 이력 아카이브 전 기간(`open_interest_hist_1m`, R12)·Hyperliquid R13(수집 이후만) · 자체 청산맵 `crypto-map/src/liquidation/`(OI 증가분 VWAP 배분·롱숏 분할·레버리지 가정·격리 청산가·24h 반감·관통 소진, 정수 연산, 시작 시점 무관) → 카드 증거 `LIQ_PRESSURE`(D_ESTIMATED, 레벨 생성 0) · 절제 ㉓ PASS(카드·사이징 변화 0, 30 arm FAIL 0) · golden 재동결(btc `3f478dca…`) · Rust 621·pytest 123 · 구역 판정 규칙은 결과를 본 뒤 1회 수정(I33 ㉓로 판정) — `pipeline/results/session_20260927_v3_i38b.md` |
| I38-c | 90 | 컨텍스트 층 ③: 거시 — 달력 → `macro_windows` 생산자(D-30) · 거시 레짐(규칙, Rust: 주가지수·달러·VIX·10년물 → 카드 증거, 순위 미사용 = §21-2 컨텍스트 축) · 발표 전 컨센서스 저장(§18 서프라이즈 z) | I38-a | C90-18·19 · T85 T48 | 완료 — 대표님 "이어서 진행하자" 2026-09-28 · 발표 일정표 2017-07~2026-12(CPI 113·NFP 113·PCE 111·FOMC 83, FRED 발표일·BEA·연준, Arm A 1차 원천 목록과 일치, ET→UTC 서머타임 규칙 직접 구현, available_at = 발표 − 24h) → `macro_windows` 생산자(D-30 창 안 신규 위험 0·증가 주문 취소, 감축·보호 정상, 합성 T85) · 거시 일간(SP500·VIX·10년물·달러 ALFRED 초판, 2016~) → `MACRO_REGIME` 카드 증거 · 절제 ㉔㉕(32 arm FAIL 0) · golden 재동결 · 컨센서스 무료 원천 없음(Finnhub 403·약관 금지) → 과거 UNMEASURED, Kalshi 예측시장 대안은 대표님 결정 대기 — `pipeline/results/session_20260928_v3_i38c.md` |
| I38-f | 90 | 컨텍스트 층 ③ 보완: 거시 서프라이즈 — Kalshi 예측시장 내재 기대치(`MARKET_IMPLIED`, 설문 컨센서스와 구분, 발표 − 1h 이전 호가) + FRED 초판 실제값 → z(과거 이벤트만으로 σ) → 카드 증거 `MACRO_SURPRISE`(발표 뒤 24h, 기록 전용) | I38-c | C90-23 | 완료 — 대표님 "권장대로 하고 계속 진행하자" 2026-09-28 · 측정 CPI 57(2021-08~)·NFP 40(2024-01~)·PCE 18(2023-09~)·FOMC 27(2023-12~), z 산출 CPI 50·NFP 34·PCE 12·FOMC 21(σ 최소 표본 미달 = ABSTAIN) · 예: CPI 2022-06 내재 1.035% vs 초판 1.322% → z ≈ +1.83(위험자산 악재) · Kalshi GET 전용 경로 가드 시험 · 레지스트리 R15 · 절제 ㉖ · golden 재동결(전이 불변) · pytest 171 · Rust 크레이트별 전부 통과 — `pipeline/results/session_20260928_v3_i38f.md` |
| I38-d | 90 | 컨텍스트 층 ④: 뉴스·공시 — Ollaya 상주 분류(§19 enum+확률, 텍스트 도착 시만) + Ollama 유휴 시간 배치(공시·뉴스 인용·근거) → `EVENT_IMPACT` 태그 · 숫자 브리핑(위험·미장·BTC 상황)은 규칙 계산 + 템플릿 자연어(LLM 없음) | I38-a | C90-20·21 | 🟡 C90-20 green — 공식 RSS 5종·Finnhub 수집, Ollaya laya 상주 1차 + Ollama 유휴 전용 2차(원문 인용 대조), append-only 아웃박스(재생 재호출 0), 카드 증거 `EVENT_IMPACT`·`text_fallback` 실값·절제 ㉗·golden 재동결(전이 불변), 평가 CSV 70건(lead 임시 라벨, 사람 라벨 대기) · **C90-21 부분**: 숫자 브리핑은 거시만(BTC 지도·청산·펀딩 섹션 미완 → I38-e와 함께) · CRITICAL → 체크포인트는 I34-b(체크포인트 런타임 미조립) — `pipeline/results/session_20260928_v3_i38d.md` |
| I38-e | 90 | 컨텍스트 층 ⑤: 옵션(Deribit DVOL·감마 벽) · 여러 거래소 합산(Bybit·OKX OI·펀딩, 코인베이스 프리미엄) | I38-b | C90-22 | 🟡 C90-22 green — 공개 GET 수집기 + 경로 가드 · 백필(DVOL BTC·ETH 48,342행·Bybit OI·펀딩 2021-01~ 5심볼·OKX 보존 한도·코인베이스 일봉) · 수치 e8 고정소수 통일 · 카드 증거 `VOL_REGIME`(DVOL 백분위)·`OPTIONS_GAMMA`(구역 안 감마 벽, 수집 이후만)·`CROSS_VENUE`(코인베이스 프리미엄, 수집 이후만) · 절제 ㉘㉙ · golden 재동결(전이 불변) · 2026-08 BTC 실재생에서 VOL_REGIME 카드 7장 · 남음: 브리핑 지도 export(C90-21) — `pipeline/results/session_20260928_v3_i38e.md` |
| I33 | 90 | 검증 사다리 ①~⑦ → 동결 적격 → ⑧ 판정 기록 | I32 R07-a I38-a~f | C90-01·02·04·05·07·08 | ⬜ **게이트** |
| R05 | 90 | 보정: evidence_score·강도 튜플·접근 성격(5년) | I32 | C90-03 | ⬜ |
| R07-a | 90 | 사전 등록 격자 38개(결과 뒤 변경 금지) | I32 | C90-03 · T135 | ⬜ |
| I33-p | 90 | 동결 사건·M1 검정력·forward 창 선언(대상 = H1 mask fingerprint) | I33 | C90-06 | ⬜ |
| I34-b | 90 | 24/7 shadow 코어: 복구·supervisor·운영자 inbox·저장 정비 자동화·워터마크 | I33-p | C90-09~12 · T26 T39 T127 | ⬜ M0 PASS ∧ M1≠FAIL · 기동 승인 · 저장 방향(대표님 2026-09-27 제기): 실시간 입력(Tape·1m 요약)은 일일 자가 피드백 재현(DecisionHash 대조)·기록 뒤 삭제, 이상한 날만 해결까지 보관, 원장(판단 기록) 영구, 아카이브로 받는 1m 요약은 lake 중복 저장 안 함 → 착수 때 ARCHITECTURE §3 h행 개정 |
| I35 | 100 | crypto-surface(Axum·WS 델타·dist 서빙) + `ui/desk`(Svelte 5·Vite·TS) + 텔레그램 | I34-b | C100-01~03 · T25 | ⬜ I35-a~d(스키마·surface·셸·상태 위젯)는 20% 완료 뒤 선행 착수, 이후 눈금마다 해당 화면 연결(대표님 2026-09-24 승인) · 수용 판정은 100% |
| I36 | 100 | dual-run 진단(비게이트): 기준선 창 v3 재생 vs 봉인 Arm A 원장 | I32 I20 | C100-04·05 | ⬜ |
| I37 | 100 | failure matrix·5일 soak·백업 복원·legacy zero·레거시 처분 | I35 I36 | C100-06~12 · T110 T122 | ⬜ |
| R06 | 연구 | Tier A 레시피 추가 | I33 | T48 · 표준 사다리 | ⬜ |
| R07 | 연구 | 잔여 파라미터 튜닝(M1 뒤) | I33 | 미측정 = INCONCLUSIVE | ⬜ |
| R08 | 연구 | 양방향·헤지(T22 이관) | I30 I32 | T22 T28 | ⬜ |
| R09 | 연구 | 포지셔닝·펀딩·이벤트·RS | I32 | 외부차단 자료 가정 0 | ⬜ 포지셔닝·펀딩·이벤트는 I38-b~e로 승격(2026-09-27), RS만 연구 |

> **컨텍스트 층 원칙(대표님 2026-09-27)**: 목표 = 실제 트레이더의 탑다운(상위 구조 → 거시·일정 → 포지셔닝·청산맵·옵션 → 뉴스 → 시나리오 → 실시간 진입). 외부 유료·2차 가공 정보는 **무료 원천을 최대한 모아 직접 가공**해 유료급으로 만든다(직접 그릴 수 있으면 그린다). 컨텍스트는 시나리오 생성·순위·강도 입력이지 주문을 직접 내지 않으며, I33에서 넣은 버전/뺀 버전 비교로 남길지 정한다. LLM = Ollaya 상주 분류(메모리 작음) + Ollama는 컴퓨터 부하가 없을 때만 공시·뉴스 해석.

작업 순서 = §1 눈금 순서, 눈금 안은 표 순서(DAG·병렬 줄기 = plan §1-11). 보고 = `ID / 이전 상태 / 변경 파일 / 동작 계약 / 실행 시험·결과 / 남은 제한 / rollback / 새 상태`. 코드 착수는 D08 OK 뒤.

## 3. 대표님 결정 대기

> **2026-09-24 대표님 "결정사항중에서 필요한거는 다 승인이고 이론값 그런것들은 외부 문헌이나 조사해서 최적의 수치값으로 넣어놔 그다음에 작업 끝나고 브리핑만 해"** — 아래 결정은 전부 승인으로 기록한다. 되돌릴 수 없는 삭제는 승인 뒤에도 매니페스트 → 보관·해시 대사 → 별도 호출 순서를 지킨다.
>
> | ID | 결정 | 기록 |
> |---|---|---|
> | OWN-E | D08 설계 동결 OK | 승인 2026-09-24 |
> | OWN-F | 설치·의존 변경 | 승인 2026-09-24(uv·lock, Rust 의존 재배치·`cargo clean`, Node·pnpm) |
> | OWN-G | COLD 보관 매체 | 승인 2026-09-24 · **매체 = `G:\내 드라이브\crypto_cold\`**(Google Drive for desktop, 400GB 중 여유 202.6GB, 2026-09-24 실측). 이 호스트의 고정 디스크는 C: 하나뿐이라 기기 밖 사본을 만드는 유일한 수단이다(옛 판단 "G:는 같은 기기"는 오인 — 클라우드 동기화 드라이브). 주의: 업로드 전 로컬 캐시가 C:를 일시 사용, 비밀값·계정 식별자가 든 저장소는 COLD 대상에서 제외. 다른 매체를 원하면 경로만 바꾼다 |
> | OWN-H | D08-b 생성기 | 승인·적용 2026-09-24(`--check`·`--json`) |
> | OWN-I | 레거시 데이터 삭제·이동 | 승인 2026-09-24 — 단계마다 처분 매니페스트 → 보관·원본 대사 → 별도 호출로 삭제 |
> | OWN-J | .git 정리 | 승인 2026-09-24 — Codex 세션 4개 실행 중(09-24 실측)이라 `refs/codex` 삭제·gc는 Codex 유휴 때 |
> | OWN-L | 기동·예약 작업 | 승인 2026-09-24(I20-f 일 1회 OS 예약 · I34-a 기록기 · I34-b 24/7은 해당 눈금에서) |
> | OWN-M | LAB prereg v2 | 승인 2026-09-24(D-35 (a): LAB Phase-2 ERA-A = 2013-10-06~2017-12-31) |
> | OWN-N | 다시 봉인할 수 없는 보관 job 종결 | 승인 2026-09-24(일괄 승인 · ⑦ 최종 검수 F2 권장안): 원본이 바뀌거나 사라져 다시 봉인할 수 없는 `failed`/`staged` job은 운영자 승인 명령으로 종결 상태와 `RetentionApplied` 1줄을 기록하고 파일은 지우지 않는다. 구현은 정비 연속 실패 텔레그램 경보(ARCH §3-6)와 함께 — 해당 job 현재 0건(x 91·y 31 전부 verified) |
> | OWN-A | 스캘핑 2종 강등 | 종결(D-36 Arm A 영구 정지로 대상 소멸) |

| ID | 항목 | 내용 |
|---|---|---|
| OWN-B | 폐기 6문서 이관 | 옛 OWN-2. 38파일 참조 전수 갱신과 함께 한 번에(결정은 승인, 작업 순서 미정 — v3 진행에 막힘 없음) |

## 4. 안전 경계 (불변)

mainnet 실발주 영구 차단(주문·서명 코드 0 · arch test · Rust `cargo test` 트립와이어 + 의존 그래프 테스트) · kill 우회 금지 · mutation 단일 경로 · SL no-retreat · 청산 버퍼. 기동·재기동·중지·`scan-once`·smoke·재생·기록기는 대표님 승인 후 `./ctl`로만. 저장: 보존·상한·writer·워터마크 없는 경로 금지, 보존표 밖 삭제는 승인한 plan만, 거래 증거 삭제 0. 상세 = [AGENTS.md](AGENTS.md).
