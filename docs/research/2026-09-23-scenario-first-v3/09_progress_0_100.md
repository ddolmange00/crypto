---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, v3.1, design-evidence]
---

> **정본 아님.** 정본 = 루트 `STRATEGY.md`·`ARCHITECTURE.md`·`PLAN.md`·`plan/scenario_first_v3.md`(2026-09-23 v3.1 반영). 이 파일은 진행률 0~100 게이트 설계 원문 보존(D-6).

# v3 진행률 0~100% 게이트 설계 (pm-strategy / planning-analyst, 읽기 전용)

실측 시각: 2026-09-23 14:04~14:07 KST(`date` 실행). 파일은 만들거나 고치지 않았습니다. cargo, pytest, 봇 조작도 하지 않았습니다.

## 결론

1. **진행률 막대는 "플랫폼(구현)" 하나에만 씁니다. 설계 배지(D08)와 경제성 배지(M0~M3)는 따로 표시합니다.**
   - 근거: STRATEGY.md:1088 "세 배지를 하나의 완료율로 합치지 않는다", PLAN.md:13 "판정은 플랫폼과 경제성을 분리한다".
   - 막대 규칙: 11개 눈금 = 게이트 11개입니다. 눈금 사이의 값은 다음 게이트의 수용 check 중 green이 된 비율로 계산합니다.
2. **눈금 배치.**

   | % | 도달하면 |
   |---|---|
   | 0 | 설계 동결(D08) |
   | 10 | 기준선 봉인, 저장 전제, 도구체인, holdout 잠금 |
   | 20 | H1 레이크, domain·수치·시간 계약 |
   | 30 | 지도 생산자, I30-a 이관 동결 |
   | 40 | LSM·추세·rank |
   | 50 | 카드북, 트리거·레시피 |
   | 60 | 미세구조, 자본·리스크 |
   | 70 | 관리·회계 |
   | 80 | 섀도우, 재생, 공개 ingest 기록기 |
   | 90 | 검증 사다리 판정 기록, 24/7 shadow 코어 |
   | 100 | 데스크, dual-run 진단, soak·인수 |

3. **순환(VER-02)은 이렇게 풉니다.**
   - 90%에 필요한 것은 M1 결과가 PASS인 것이 아니라 "⑧ 판정이 기록됨"입니다.
   - forward holdout은 라이브 런타임이 필요 없습니다. 동결 시각 T_f 뒤의 달력 창을 공개 아카이브에서 다시 적재하고, 같은 커널로 재생해 판정합니다.
   - P6(I34-b) 진입 조건을 `M0 PASS ∧ M1 ≠ FAIL`로 바꿉니다. D-20 문구가 바뀌므로 **대표님 결정 D-33**이 필요합니다.
4. **현재 위치: 플랫폼 0% 미도달(출발선 전), 설계 배지 0/12.**
   - 정본 5종이 미커밋입니다. `rust/`와 `plan/`은 untracked입니다.
   - D08은 🟡입니다.
   - 생성기는 무조건 `return 0`을 냅니다(build_cryptoplan.py:2223).
   - Rust 소스는 144줄입니다.
   - **봇이 또 재기동됐습니다.** 13:15:35 KST에 다시 떴고 현재 PID 14100입니다(logs/v3_runtime.log:2710638). 07:49:36에 이어 두 번째이며, 누가 띄웠는지는 미확인입니다.
   - 디스크는 C: 170G, G: 161G 여유로 회복됐습니다(14:04 `df -h`). 12:09 7.5M 이후 약 2시간 만에 약 160GB가 늘었는데, 줄어든 원인도 늘어난 원인도 미확인입니다.
5. **새 작업 ID는 11개입니다.** D08-b, I20-b, I20-c, I20-e, I21-a, I23-d, I32-p, I34-a, I34-b, R07-a, I33-p이고, 기존 ID 7개의 범위도 바꿉니다(§5).
6. **0% 전에 대표님이 결정할 항목**
   - D-23~D-32: 시나리오 v3.1 결정
   - D-33: P6 진입 조건
   - D-34: 2025-04-01~09-30을 LAB Phase-2와 v3 중 어느 쪽이 소비할지
   - T22(헤지)를 R08로 보낼지
   - holdout 원장 위치, 레이크 writer 규칙
   - AGENTS §10 명령 추가(지침 수정)
   - 생성기 수정 승인

---

## §1 진행률 산정 규칙

### 1-1 세 배지
| 배지 | 내용 | 표기 |
|---|---|---|
| 설계 | 0% 게이트의 check 12개(D08) | `설계 PASS` 또는 `설계 g/12` |
| **플랫폼(막대)** | 10~100% 게이트의 check. 100% = `PLATFORM_SHADOW_COMPLETE`(PLAN.md:13) | `NN% (다음 눈금 g/n)` |
| 경제성 | M0·M1·M2·M3 각각의 상태(§8) | 막대와 섞지 않음 |

### 1-2 단위: 수용 check
- check 1개에 다음 필드를 둡니다: `check_id`(C<눈금>-<nn>), `소유 ID`, `명령`, `기대 출력(요약 줄 정규식)`, `증거 파일`, `반례 T`, `층(contract/E2E)`.
- check 표는 새 파일로 만들지 않고 `plan/scenario_first_v3.md` §2의 각 ID 아래에 둡니다(AGENTS §6 새 backlog 파일 금지).
- 테스트 이름은 `t30_pair_cards_armed`처럼 T 번호를 앞에 붙입니다. 그래야 `cargo test -- --list`로 T별 존재를 셀 수 있습니다(VER-11).

### 1-3 green 조건 (모두 충족)
1. 명령이 실제로 실행됐고 exit 0이며, 출력이 기대 정규식과 맞습니다.
2. 증거 파일 경로(`pipeline/results/session_*.md` 또는 run 산출)가 check 칸에 적혀 있습니다.
3. 증거에 git sha가 기록돼 있고, 그 커밋 이후 소유 경로가 바뀌지 않았습니다. 바뀌었으면 `STALE`이며 green이 아닙니다.
4. mock·stub이 아닙니다. T check는 소유 crate의 공개 API를 호출해야 하고, 테스트 안에서 만든 가짜 구현으로는 green이 될 수 없습니다(VER-13 "목으로 통과 처리" 차단).

### 1-4 식
```
P = 10·k + ⌊10 · g/n⌋
k   = 자기 check 전부와 그 아래 모든 눈금 check가 green인 가장 높은 눈금
      (눈금 PASS = check 전량 green ∧ 그 커밋의 ⑦ 전체 회귀 1회 green ∧ lead 판정 ∧ 대표님 OK)
g/n = 눈금 k+10의 green check 수 / 전체 check 수 (n은 0 게이트에서 동결, 바꾸려면 재승인)
0 게이트 미통과 → "0% 미도달 · 설계 g/12"
```
- 위 눈금 check를 병렬로 먼저 끝낸 경우 %에는 넣지 않고 `선행 green n건`으로 따로 보여 줍니다.
- 회귀로 check가 red가 되면 k가 자동으로 내려갑니다. 내려간 이력은 STATUS에 한 줄로 남깁니다.

### 1-5 %를 올리지 않는 것
- 증거 경로가 없는 ✅(I20 ✅ 사례, VER-06)
- 문서·계획·테스트 파일이 있기만 한 것
- `cargo check`만 통과한 것
- 세션 기록만 있고 재실행하지 않은 결과
- 경제성 PASS

### 1-6 판정 주체와 절차
1. lead가 check 표와 ⑦ 회귀 요약 줄을 인용해 판정합니다.
2. 검수 채널은 AGENTS §11을 따릅니다. 전략 구역은 astra, S0 구역은 astra + safety-auditor, 인프라는 opus code-reviewer입니다. accepted S0·S1·S2가 0건이어야 합니다.
3. 대표님 OK를 받으면 PLAN 진행률 행에 PASS와 판정일을 적습니다.
4. 눈금 안의 세부 진행률은 lead가 ⑥ 커밋마다 갱신합니다. 대표님 OK는 눈금 통과 때만 받습니다.

### 1-7 표시 위치
| 위치 | 내용 | 비고 |
|---|---|---|
| `PLAN.md` §0 아래 "진행률" 표 | 11행(% · 이름 · 상태 · g/n · 판정일 · 증거) + 경제 배지 행 | 문서 수정은 D08에서 |
| `aibrain/state/STATUS.md` 커서 1줄 | `플랫폼 NN% (다음 g/n) · 설계 · M0/M1/M2/M3 · 되돌림 이력` | — |
| `docs/cryptoplan.html` | 배지 3개 + 11단 막대 | **생성기 수정(D08-b)은 별도 승인.** 현재 식은 "완료 행 ÷ 전체 행"(build_cryptoplan.py:676)이라 폐기 |

### 1-8 작업량 균형 (가정, check·계약 객체·반례 수를 합산한 상대 단위)
| 구간 | 0→10 | 10→20 | 20→30 | 30→40 | 40→50 | 50→60 | 60→70 | 70→80 | 80→90 | 90→100 |
|---|---|---|---|---|---|---|---|---|---|---|
| 단위 | 26 | 24 | 22 | 24 | **30** | 23 | 25 | **29** | **30** | **32** |

- **40→50이 무겁습니다.** I26 카드와 I27 트리거는 하나의 계약 사슬입니다. 둘로 나누면 트리거 없는 카드는 TRIGGERED를 시험할 수 없습니다.
- **80→90과 90→100이 무겁습니다.** 긴 재생 계산과 5일 soak처럼 달력 시간이 들어가기 때문입니다. 개발량 자체는 비슷합니다.
- **M1 forward 창은 막대 밖입니다.** 수백 일이 걸릴 수 있습니다(VER-04 가정: 약 390~870일).

---

## §2 체크포인트 표

명령은 모두 **제안 형태**이며 대부분 아직 저장소에 없습니다. 지금 있는 것은 `./ctl bot status`, `rust/crypto-shadow/tests/no_private_capability.rs`, `build_cryptoplan.py`(`--check` 없음)입니다. 이하 cargo 명령은 `--manifest-path rust/Cargo.toml --locked`를 생략해 적었고, `✓ok` = `^test result: ok\. \d+ passed; 0 failed`입니다.

| % | 이름 | 포함 ID (기존 / **신규**) | 산출물 | 수용 시험: 게이트 명령 → 기대 출력 · T | 대표님 확인 | 롤백 기준 |
|---|---|---|---|---|---|---|
| **0** | 설계 동결 | D08 / **D08-b** | 정본 5종 + plan + rust 골격 커밋, 결정 D-13~D-34 기록, finding 반영표, check 표 동결, T 사양 T01~T125 | `.venv-win/Scripts/python.exe scripts/viz/build_cryptoplan.py --check` → exit 0, `parse_failures=0 evidence_missing=0 state_mismatch=0` · `git status --porcelain -- STRATEGY.md ARCHITECTURE.md PLAN.md AGENTS.md PHASE.md plan/ aibrain/state/STATUS.md rust/` → 빈 출력 | **필수**: D08 OK, D-23~D-34, AGENTS 개정 지시, 생성기 수정 승인 | 정본 권위 충돌(S0/S1) 재발견 → 미통과 |
| **10** | 기준선 봉인·저장 전제·도구체인·holdout 잠금 | I20(재정의) / **I20-b, I20-c, I21-a** | 기준선 봉인본(ATTACH 사본) + sha256·행수 매니페스트, ARCH §3 저장 예산표, `python/` uv + lock, Rust 의존 재배치·lints, arch 테스트 3종, holdout 원장 시드 | `./ctl bot status` → `미가동` ∧ 봉인 뒤 24h `crypto_ctl start` 마커 0 · `uv run --project python python -c "import duckdb,pyarrow,polars,scipy;print('ok')"` → `ok` · `cargo clippy --all-targets -- -D warnings` → exit 0 · `cargo test -p crypto-shadow --test no_private_capability` 와 `-p crypto-runtime --test arch_deps --test arch_kernel_purity` → ✓ok · `crypto_etl holdout verify` → `chain=ok final_locked>=1` | **필수**: 봇 정지, 재기동 주체 조사 대상 지정(프로젝트 밖), 설치·의존 변경, COLD 매체, AGENTS §10 | 봉인본 해시 불일치, holdout chain 불일치 (봉인 뒤 재기동은 경보만, §7) |
| **20** | H1 레이크 + domain·수치·시간·봉 SSOT | I21, I22(확장) / **I20-e** | `data/lake/binance_um/...` Parquet + 매니페스트 + coverage matrix, 09-18 fixture tape 매니페스트, crypto-domain 계약 전부, crypto-data bars·PIT, crypto-store lake reader·seal·StorageBudget, Arm A 원장 Parquet export | `crypto_etl verify --manifest …` → `integrity=PASS` · `crypto-runtime lake verify` → `seal content_hash=` · `cargo test -p crypto-domain -p crypto-data -p crypto-store` → ✓ok · **T01(초↔ms 포함) T02 T04 T05 T27′(잠금 창 로더 거부) T38′(봉 해시) T45 T105** | 다운로드(공개 GET) 승인, COLD 이동 | 매니페스트 무결 FAIL, content_hash 변동 |
| **30** | 지도 생산자 + 이관 동결 | I23, I30-a(선행 D08로 이동) / **I23-d** | crypto-map `producers/views/blocking/zone`, 오라클 parity 리포트, 밀도 보고, STRATEGY §14-8 처분표, `tests/v3/golden/primitive/*` | `cargo test -p crypto-map` → ✓ok · `crypto-runtime perf map` 리포트 · `golden_export_*.py` → cases.jsonl, 처분 누락 0 · **T41 T49 T62 T63c T64c T65 T66c T77 T78** | 밀도가 하한 미달이면 D-32 결정 | parity 불일치, 처분 누락 |
| **40** | 레벨 상태기계·추세·rank | I24(21행), I25 | crypto-map `lsm/trend/alignment/approach`, crypto-data `barrier`, crypto-scenario `rank` | `cargo test -p crypto-map --test lsm_transitions --test trend_states --test barrier_order` 와 `-p crypto-scenario --test rank_total` → ✓ok · **T09 T29b T30c T33c T34 T50~T58 T61 T74~T76 T92c T94 T95 T107 T108c T109** | 보고만 | 전이표 반례 red |
| **50** | 카드북 + 트리거·레시피 | I26, I27 | crypto-scenario `book/room_gate/cards/arbitrate/trigger/recipe`, `strategies/schema` + 패키지 9, FX-0918-A 보고 | `cargo test -p crypto-scenario` → ✓ok · FX-0918-A 1회 실행 보고서(비게이트) · **T06 T08c T10 T11 T18 T29a T30 T33 T37c T40c T42c T59 T60 T63 T64 T66 T67~T73 T97c T100(보고)** | 보고만 | 카드·트리거 반례 red |
| **60** | 미세구조 + 자본·리스크 | I28, I29 | crypto-scenario `micro`, crypto-campaign `approval/sizing/reservation/feasibility/protection_debt` | `cargo test -p crypto-scenario --test microstructure` 와 `-p crypto-campaign --test capital --test primitive_golden` → ✓ok · **T03c T08 T14 T16 T19c T23 T36c T37 T40 T42 T43c T44c T46 T83 T84 T96 T98 T102** | 보고만 | 사이징·feasibility 반례 red |
| **70** | 관리 문법·회계 | I30 | crypto-campaign `manage/ratchet/pyramid/checkpoint/promotion/accounting`, 절제 arm 파라미터 16축 | `cargo test -p crypto-campaign --test manage_grammar --test accounting_identity --test ablation_arms` → ✓ok · **T07 T12 T13 T15 T17 T21c T24c T31 T32 T35 T36 T79~T81 T85~T87 T88c T89~T91 T99 T103 T106 T108** | 보고만 | 관리 반례·항등식 red |
| **80** | 섀도우·재생·공개 ingest 기록기 | I31, I32 / **I32-p, I34-a** | crypto-shadow 전체, crypto-store 원장·체크포인트, crypto-runtime `replay/chain/funnel` + Golden Decision Tape, crypto-py 휠, `live` 기록기, census 리포트 | `cargo test -p crypto-shadow` 와 `-p crypto-runtime --test golden_decision_tape --test replay_determinism --test quarantine` → ✓ok, `--release`도 같은 DecisionHash · `pytest python/tests/test_crypto_py_smoke.py` → `passed` · 기록기 24h 리포트(bytes/day, census) · **T19 T20 T21 T24 T27 T38 T47 T82 T92 T93 T97 T101 T104** | **필수**: 기록기 기동 승인 | T38 hash 불일치 |
| **90** | 검증 사다리 판정 기록 + 24/7 shadow 코어 | I33(순서 재배치), R05 / **R07-a, I33-p, I34-b** | `session_<d>_v3_validation_ladder.md`, 동결 사건·검정력 등록·HoldoutOpened 원장 행, crypto-runtime `recovery/supervisor/control/maintenance` | 사다리 리포트 ①~⑦ · holdout 원장 `FreezeEvent`·`PowerRegistration`·(`HoldoutOpened` 또는 `ForwardWindowDeclared`) 행 존재 · M0 = PASS · M1 ∈ {PASS, INCONCLUSIVE, SAMPLE_INSUFFICIENT, PENDING_FORWARD} 기록 · `cargo test -p crypto-runtime --test recovery --test supervisor --test authority_inbox --test storage_watermark` → ✓ok · **T26 T39 T43 T44 T88 T110~T125(데이터 플레인)** | **필수**: 동결 사건 확인, M1 판정 보고, 24/7 기동 승인, kill 입력 경로(AGENTS §1·§13) | M0 FAIL, M1 FAIL → §7 축별 되돌림 |
| **100** | 데스크·dual-run 진단·soak·인수 | I35, I36(비게이트로 재정의), I37 | crypto-surface + `ui/desk`, divergence census, failure matrix 23/23, soak 리포트, `legacy/` 이동 | `cargo test --workspace` + `pytest python/tests` → 전부 green · failure matrix 23/23 · soak 5일(잠금 성능 예산 이내 ∧ unreconciled divergence 0 ∧ protection debt 지속 < 잠금값 ∧ 저장 plateau) · `build_cryptoplan.py --check` exit 0 · **T19~T27 E2E, T25, T110~T125 plateau** | **필수**: Node 도구체인, legacy 이동·레거시 삭제, 최종 OK | soak divergence → soak만 재시작(%는 유지) |

T 뒤의 `c`는 contract 층, `′`는 변형입니다. 층이 따로 적히지 않은 T는 그 눈금에서 E2E로 끝납니다.

---

## §3 체크포인트 상세

### 0% 설계 동결 (check 12개)
| check | 내용 | 근거 |
|---|---|---|
| C00-01 | D-13~D-22 대표님 OK를 §0-3에 기록 | PLAN.md:52 🟡 |
| C00-02 | 시나리오 v3.1 D-23~D-32 결정 기록 | v3.1 §결론 5 |
| C00-03 | D-33(P6 진입 = M0 PASS ∧ M1 ≠ FAIL), D-34(2025-04~09 소비 주체), T22→R08, holdout 원장 위치, 레이크 writer 규칙 결정 | VER-02·VER-01·VER-13 |
| C00-04 | accepted finding 반영 diff와 반영표(입력 기준 CON 30 · VER 17 · ENTRY 23 · MGMT 20 · SAF 20 · RP 21 · DATA 15), NEW-01~07 중 lead가 채택한 것 | 각 finding |
| C00-05 | M1 사양 하나로 통일. 판정 = D-1식(KST 일 로그수익 단측 α 0.0125 하한 > 0, 체결 arm ③ 비관). DSR·PBO는 동결 적격 조건(A)으로 층을 나눔 | VER-03·CON-20 |
| C00-06 | TEST-01 제목을 42개에서 T01~T125 전수로 고침. T마다 contract/E2E 소유 ID를 적고, P 출구 = 소속 ID T의 합집합 | VER-13·CON-29·CON-30 |
| C00-07 | PLAN §2에 새 ID 11개 삽입, I20 → 🟡, I36 재정의, I33 순서 재배치, "진행률" 표 신설 | §5 |
| C00-08 | ARCH §1 의존 재배치, §2 AuthorityState·CoreSymbol, §3 저장 계층·보존 클래스, §5 성능, §6 AuthorityChanged 반영 | RP-09·CON-09·DATA |
| C00-09 | D08-b 생성기 `--check` 구현. 파싱 실패, 증거 없는 ✅, 문서 간 상태 불일치 중 하나라도 있으면 exit 1 | VER-11·12 |
| C00-10 | 정본과 `rust/` 골격 커밋(이번 작업 파일만 명시 add, target 제외 `.gitignore:92`) | git 실측 |
| C00-11 | AGENTS.md 작업트리 변경분에 대표님 지시 기록, 세션 결과 표에 추가 | CON-31 |
| C00-12 | 최종 반증에서 S0·S1 accepted 0(D08의 "P0/P1" 표기를 S0/S1로 통일) | PLAN.md:52 |
- 선행: 없음.
- 위험: 결정 항목 10건 이상이 대표님 한 번의 검수에 몰립니다. 권장은 결정 묶음을 (진입·관리) / (검증·holdout) / (지침·도구) 셋으로 나눠 올리는 것입니다.

### 10% 기준선·저장 전제·도구체인·holdout (check 13개, 약 26 단위)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C10-01 | Arm A 결정 원장 기준선 봉인. runtime·scan_dispositions·watch_dispositions·calibration·learning의 창 행을 ATTACH로 사본화하고 sha256·행수·PK 최소·최대를 기록. 기준선 끝 = 첫 정지 실패 시각으로 고정(후보: `2026-09-22T22:40:29Z` stopping, logs/v3_runtime.log:2709603) | `pipeline/results/session_<d>_arm_a_baseline_seal.md` |
| C10-02 | 봇 정지 실측(승인), 봉인 뒤 24h 동안 start 마커 0 | `./ctl bot status`, `logs/v3_runtime.log` |
| C10-03 | 재기동 주체 식별·차단 기록(07:49:36·13:15:35 두 건). 주체 후보 orca control.orchestrator는 가설이고 프로젝트 밖이라 대표님 지정 필요 | 세션 결과 |
| C10-04 | 디스크 전제: C: 여유 ≥ 135GB ∧ runway ≥ 30일(48h 동안 `df` 3회, 가정값). 저장소 밖 소비원 규명(대표님 지정 시) | I20-b |
| C10-05 | 보존 계약표: 스트림별 클래스·일 예산·소유·소비자. 소비자가 0이면 저장하지 않음 | ARCH §3 |
| C10-06 | COLD 매체 결정 + 레거시 처분 매니페스트(삭제 0) | I20-b |
| C10-07 | `python/pyproject.toml`(==3.12.*) + `uv.lock`, 설치 승인 기록, import 스모크. `.venv-win`은 건드리지 않음 | I20-c |
| C10-08 | `rust/Cargo.toml` lints·profile(overflow-checks), crate 6개 의존 재배치(data IO 0, datafusion `sql` optional, rand 제거) | I20-c W01 |
| C10-09 | `no_private_capability.rs` 확장(범위·토큰, 읽기 실패 = FAIL) | I20-c W02 |
| C10-10 | `arch_deps.rs`·`arch_kernel_purity.rs` | I20-c W02 |
| C10-11 | holdout 원장 시드: BURNED(LAB BTC 2020~2024, support_bounce 5년, 09-18 fixture, Arm A 운영 구간, Arm A replay 노출 데이터셋 `BTCUSDT_2021-08-01_2026-07-30`, CORE_BO50 TEST), LAB 예약 2025-04-01~09-30(D-34), zoo EXPOSED, trials 계보 import, FINAL 잠금 행(시간창 [t0,t1), venue 무관), prev_sha256 체인 | I21-a |
| C10-12 | AGENTS §10에 `cargo test -p <crate> --locked`(⑤)와 `cargo test --workspace --locked`(⑦) 추가(대표님 지시) | 지침 |
| C10-13 | ⑦ 회귀 1회 | — |
- 선행: 0.
- 위험:
  - 재기동 주체가 프로젝트 밖이면 차단은 대표님만 할 수 있습니다.
  - 디스크가 2시간 안에 ±160GB씩 움직여(§6) runway를 계산할 수 없습니다.
  - FINAL 후보 창이 남지 않을 수 있습니다(BTC는 대부분 BURNED, 미확인). 그러면 historical FINAL이 없는 것으로 선언하고 forward 창으로 갑니다.

### 20% H1 레이크 + 계약 (check 14개, 약 24 단위)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C20-01 | H1 정본 = Binance USDT-M perp 1m. 기존 `data/replay/datasets`(4심볼) 인벤토리, BNB 전 구간과 2026-07-31 이후 공백만 새로 공개 GET으로 받음(승인·예산 확인 뒤) | `python/src/crypto_etl/sources/binance_vision.py` |
| C20-02 | native Parquet + `_manifest.json` 무결 PASS | `crypto_etl write/manifest_build` |
| C20-03 | coverage matrix(심볼×TF×연도×tier, 시작·끝·결측률). '5년' 대신 '공통 coverage 시작일 ~ 잠금 경계' | `capability_matrix.py` |
| C20-04 | T04·T05 | I21 |
| C20-05 | 09-18 fixture tape 별도 매니페스트. 1m이 없으면 T42 강등을 기대값에 명시 | I21 |
| C20-06 | Kraken 교차검증 리포트(판단 입력 금지) | `kraken_ohlcvt.py` |
| C20-07 | domain 계약 전부 + `enum Symbol`(T45) + `AuthorityState` + `FORBIDDEN_CONFIG_PREFIXES`(T105) | `crypto-domain/src/*` |
| C20-08 | 수치·시간·정준 해시 교차 golden(Python ↔ Rust 바이트 동일) | `num.rs time.rs canon.rs`, `crypto_contracts` |
| C20-09 | lake reader(Int64 시각 거부, tz 정규화) + content_hash seal + arrow_compat golden | `crypto-store/lake/*` |
| C20-10 | bars·PIT: T01(초↔ms 포함), T02, 봉 시리즈 해시 2회 동일(T38′) | `crypto-data/bars/*`, `pit.rs` |
| C20-11 | 잠금 창을 open 사건 없이 읽으면 에러(T27′) | `crypto-store/holdout.rs` |
| C20-12 | `StorageBudget` preflight: 쓰기 전 여유 ≥ max(reserve, 1.5 × 예정량) | `crypto-store/retention.rs` |
| C20-13 | I20-e: Arm A 원장을 Parquet ZSTD로 export → 행수·해시 대사 → COLD 이동(삭제는 별도 승인) | `crypto_etl` |
| C20-14 | ⑦ 회귀 | — |
- 선행: 10. I22의 domain·수치 부분은 0만 있으면 착수할 수 있고, 과거 로더는 C20-02 뒤입니다.
- 위험:
  - 공개 아카이브의 실제 범위와 BNB 상장일은 미확인입니다(네트워크 금지).
  - 다운로드 용량이 미측정입니다.

### 30% 지도 + 이관 동결 (check 12개, 약 22 단위)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C30-01 | 생산자 5종 + PIT available_at(T49) | `crypto-map/{pivots,cluster,profile,period_levels,naked_poc,round_levels}.rs` |
| C30-02 | sTF 뷰 7단계, blocking 판정표, 등급, T1 선택(T62, T63c, T64c, T65, T66c, T77, T78) | `views.rs blocking.rs zone.rs` |
| C30-03 | T41. 대상을 'MO1 < 24개월 ∧ D1 ≥ 365' 한 경우로 줄임 | CON-30 |
| C30-04 | 독립 오라클 parity: W1·MO1·D1 = Binance 1w/1M/1d 원본 봉, 기간 레벨 = DuckDB SQL(UTC) | VER-16 |
| C30-05 | Python 참조 parity: 기존 생산자(swing·VP)만, `pycompat.rs` | `scripts/research/golden_export_map.py` |
| C30-06 | revision 시계열 재생 = 일괄 계산 결과 | SAF-11 |
| C30-07 | `perf map` release 측정 | — |
| C30-08 | I23-d 밀도 보고: 5심볼×1H/4H×전 이력, blocking 간격/ATR 분포, 예비 ROOM_FAIL | `python/crypto_research/density.py` |
| C30-09 | FX-0918-A 03:00 지도 뷰 재현(보고) | v3.1 §I-1a |
| C30-10 | I30-a 처분표: `position/*.py` 29파일 + risk/management + execution/protection + entry/{lifecycle,premise,invalidation} + setup/geometry_primitives + structure/swing + kill.py flatten 정책. 누락 0 | STRATEGY §14-8 |
| C30-11 | 소비 ID별 golden vector 목록 동결 + `legacy_git_sha` 고정 + cases.jsonl 생성. `export_golden_rust.py`는 형식으로 재사용하지 않음(NEW-07) | `tests/v3/golden/primitive/*` |
| C30-12 | ⑦ 회귀 | — |
- 선행: 20. I30-a는 0과 I20-c만 있으면 병렬로 할 수 있습니다.
- 위험:
  - 밀도: 초기값 기준으로 09-18~19 BTC 1H·4H 카드가 0건이었습니다(v3.1 §I-1a). 하한에 못 미치면 D-32 결정 전에는 50%의 의미가 약해집니다.
  - I30-a는 Python `.venv-win`에서 읽기 전용으로 실행해야 합니다.

### 40% LSM·추세·rank (check 12개, 약 24 단위)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C40-01 | LSM 21행(T50~T58) | `crypto-map/lsm.rs` |
| C40-02 | T61·T107·T108c | 〃 |
| C40-03 | 결손·갭(T94·T95), 가격 원천 표 | 〃 |
| C40-04 | T30c(APPROACH 사건), T33c(PROVISIONAL), T34 | 〃 |
| C40-05 | 전이 키 멱등, 에피소드 기하 동결 | 〃 |
| C40-06 | barrier·전순서 키: 셔플해도 같은 해시(T92c) | `crypto-data/barrier.rs` |
| C40-07 | 추세 5상태·성숙도(T76), T09(v3 문구) | `trend.rs` |
| C40-08 | 정렬·BTC 컨텍스트(T74)·rank 전함수(T75)·TRANSITION(T109) | `alignment.rs`, `crypto-scenario/rank.rs` |
| C40-09 | T29b(EXHAUSTED 태그) | `trend.rs` |
| C40-10 | FX-0918-A LevelEvent 시각표 재현(보고) | — |
| C40-11 | `perf step --stage map` | — |
| C40-12 | ⑦ 회귀 | — |
- 선행: 30.
- 위험: 21행 전함수와 결손 경로가 조합되면 반례 수가 크게 늘어납니다.

### 50% 카드북 + 트리거·레시피 (check 13개, 약 30 단위, 가장 무거움)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C50-01 | 카드 4종·짝·주/부·TTL·revision(T30, T59, T60) | `crypto-scenario/{book,cards,pairing,ttl}.rs` |
| C50-02 | 여지 게이트(T29a, T40c, T63, T64, T66) | `room_gate.rs risk_geometry.rs` |
| C50-03 | T08c(stages[]는 실구조 앵커가 있을 때만), T37c(목표·러너) | `cards.rs` |
| C50-04 | 중복 가드·심볼 중재·5심볼 배분(T70~T73) | `arbitrate.rs` |
| C50-05 | 능력 결손 태그(T42c) | `tags.rs` |
| C50-06 | 트리거 13 사건(T06, T10, T11, T18) | `trigger/*` |
| C50-07 | T33(추격 금지), T67~T69, T97c | `intent.rs` |
| C50-08 | 패키지 스키마·컴파일러·9종·fingerprint | `recipe/*`, `strategies/schema/strategy_package.v1.json` |
| C50-09 | 증거 제공자 3 + I30-a 목록 중 I27 golden 전부 PASS | `evidence.rs` |
| C50-10 | Tier A 패키지를 추가해도 코어 수정 0 | — |
| C50-11 | FX-0918-A 카드 결정표 1회 보고(T100, 비게이트, 사전 등록 config_hash) | — |
| C50-12 | `perf step --stage scenario` | — |
| C50-13 | ⑦ 회귀 | — |
- 선행: 40.
- 위험:
  - 레시피 9종을 이식할 때 옛 detector 수치를 권위값으로 쓸 수 있습니다. 모두 `# unverified initial`로 둡니다.
  - 09-18 fixture를 통과시키려고 파라미터를 바꾸는 일은 금지입니다(SAF-14).

### 60% 미세구조 + 자본·리스크 (check 11개, 약 23 단위)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C60-01 | 미세구조 6종(T03c) | `crypto-scenario/micro.rs` |
| C60-02 | SCOUT 타이밍 + 결손 강등(T42). L2 결손이면 1m OHLCV, 1m 결손이면 5m, CONVICTION은 sTF로 정상 평가 | CON-19 |
| C60-03 | u(P) 분모, R0_plan/R_filled(T36c, T96, T102) | `crypto-campaign/sizing.rs` |
| C60-04 | p* 정확 선형식(T98) | `sizing.rs` |
| C60-05 | feasibility: E 기준 청산, `risk.max_leverage`·ISOLATED(T14, T84) | `feasibility.rs`, CON-25 |
| C60-06 | BUILD 예약·PYRAMID 한도·미체결 예산 이월 금지(T16, T83, T37, T40, T08 E2E) | `reservation.rs` |
| C60-07 | 승인 비공개 생성자·kill epoch(T43c, T44c), protection debt(T19c, T23) | `approval.rs protection_debt.rs` |
| C60-08 | 손실 ≤ R0 계획(T46) | — |
| C60-09 | I29 golden 전부 PASS | `tests/primitive_golden.rs` |
| C60-10 | `perf step --stage campaign` | — |
| C60-11 | ⑦ 회귀 | — |
- 선행: 50. I28과 I29는 I26 이후 서로 병렬로 할 수 있습니다.
- 위험: 수량 반올림 방향이 틀리면 1R 초과가 생깁니다(S1).

### 70% 관리·회계 (check 11개, 약 25 단위)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C70-01 | thesis-health 4층 + 결정 목록 R0~R19 전함수 | `manage.rs thesis_health.rs` |
| C70-02 | T 사건×정렬 매트릭스(T79~T81, T17, T35, T90, T91) | `manage.rs` |
| C70-03 | 보호 2선·ratchet·no-retreat CAS(T31, T32, T103) | `ratchet.rs` |
| C70-04 | PYRAMID 식·BUILD/PYRAMID 분리(T12, T13, T15, T36) | `pyramid.rs` |
| C70-05 | HOLD_CHECKPOINT(T87), 이벤트 창(T85, T86), kill 2종(T88c), fingerprint 2등급(T89) | `checkpoint.rs` |
| C70-06 | T07(entry_card_pin ≠ current), T99, T106 | `promotion.rs` |
| C70-07 | T21c·T24c(부분체결·체결 PnL 회계) | `accounting.rs` |
| C70-08 | 회계 항등식(Money e16 exact) | 〃 |
| C70-09 | I30 golden 전부 PASS | — |
| C70-10 | 절제 arm ①~⑯을 config 변형으로 구현. 각 변형이 NUMERIC 경계를 통과하고 기본값과 다른 decision hash를 냄. 코드 분기 0 | VER-15 |
| C70-11 | ⑦ 회귀 | — |
- 선행: 60과 C30-10·C30-11.
- 위험: 핵심 매매 판단 구역이므로 astra 검수가 필수입니다(AGENTS §11).

### 80% 섀도우·재생·ingest 기록기 (check 13개, 약 29 단위)
| check | 작업 | 파일·모듈 |
|---|---|---|
| C80-01 | post-only·페그·시간 상자·cancel/replace(T97) | `crypto-shadow/limit_policy.rs` |
| C80-02 | 3-arm·부분체결(T19, T20, T21) | `arms.rs fills.rs` |
| C80-03 | 보호 판정기 = 상주 stop 모형(T47, T82) + purity | `protection.rs` |
| C80-04 | 비용·펀딩·역사실(T24) | `costs.rs counterfactual.rs` |
| C80-05 | 원장 writer: lockfile, BEGIN EXCLUSIVE, 16KB 상한, P0 레인, 월 회전, 체크포인트 저장소 | `crypto-store/ledger/*` |
| C80-06 | 재생·DecisionHash 체인·Golden Decision Tape(T38: 2회, 스레드 수, debug vs release) | `crypto-runtime/{replay,chain}.rs` |
| C80-07 | T92·T93·T104·T27 | `kernel.rs recovery.rs` |
| C80-08 | 퍼널 항등식(관측 적격 = Σ 탈락 + 종결 + 진행 중) + FX-0918-B 재현(T101) | `funnel.rs` |
| C80-09 | I32-p crypto-py 바인딩·휠 스모크 | `rust/crypto-py` |
| C80-10 | I34-a `live` 공개 ingest + capability census가 호스트 실측과 일치(bookTicker·depth는 READY, markPrice·kline·aggTrade WS는 MISSING → REST) | `live/*`, CON-24 |
| C80-11 | I34-a capture-only 기록기 24h(기동 승인). bytes/day 실측으로 예산 가정값 교체 | 데이터 플레인 |
| C80-12 | `perf replay` | — |
| C80-13 | ⑦ 회귀 | — |
- 선행: 70. I34-a는 20 이후 병렬로 착수할 수 있습니다.
- 위험:
  - 이 호스트는 markPrice WS 프레임이 0입니다. REST 백필이 가능한지는 미확인입니다.
  - L2 일 용량은 0.5~4GB로 미측정입니다(가정).

### 90% 검증 사다리 판정 기록 + 24/7 shadow 코어 (check 13개, 약 30 단위)
| check | 작업(순서 고정) |
|---|---|
| C90-01 | ① 자료 무결, ② 지도 parity 재확인 |
| C90-02 | ③ H1 5심볼 standalone(RESEARCH 창, 레이크에서 잠금 창 제외) |
| C90-03 | R07-a 사전 등록 격자(≤ 40 설정, 결과를 본 뒤 격자 변경 금지) + R05 walk-forward artifact |
| C90-04 | ④ 절제 6+10축, ⑤ 레짐, ⑥ 비용 스트레스(arm ③), ⑦ 공유 자본(가용 심볼 시간 가변 가중), capability tier별 활성 레그 표 |
| C90-05 | 동결 적격(A): DSR > 0.95(N = trial 행 수), PBO < 0.5 → 동결 사건(fingerprint·config_hash·recipe_set_hash·calibration) |
| C90-06 | I33-p 검정력 등록: σ̂_ℓ, VIF, n\*, MDE_FINAL을 holdout 원장에 기록 |
| C90-07 | M0 판정 = PASS |
| C90-08 | ⑧ historical FINAL을 1회 열거나 forward 창 [T_f, T_f+n\*)을 선언. M1 상태와 귀속 축 기록 |
| C90-09 | I34-b checkpoint·recovery, supervisor 보호전용(T26, T39). 정합 전 신규 0 |
| C90-10 | I34-b 운영자 inbox → AuthorityChanged, kill 원천 1개, dual-run fan-out(T43, T44, T88 E2E) |
| C90-11 | I34-b 저장 정비 태스크(봉인, compaction, TTL, 월 회전, 워터마크 W0~W5, ballast), T110~T125 |
| C90-12 | 성능 예산 잠금값 기록 |
| C90-13 | ⑦ 회귀 |
- 선행: 80. C90-09~12는 `M0 PASS ∧ M1 ≠ FAIL`(D-33) 뒤에만 합니다.
- 위험:
  - DSR·PBO가 불합격이면 동결 사건을 쓸 수 없고 R07-a를 다시 해야 합니다. 이때도 격자는 바꿀 수 없어 새 사전 등록이 필요합니다.
  - 5심볼 장기 재생을 이 호스트에서 돌릴 때 시간이 얼마나 걸릴지 미측정입니다.

### 100% 데스크·dual-run·soak·인수 (check 12개, 약 32 단위)
| check | 작업 |
|---|---|
| C100-01 | I35 readmodel 세대 파일 + Axum + Svelte 12축(Node 도구체인 승인) |
| C100-02 | T25, 화면 재계산 0, why-not 응답에 사유 코드 포함 + p95 응답시간 측정 |
| C100-03 | 텔레그램 알림 이관(읽기 전용) |
| C100-04 | I36 divergence census. Arm A 후보 ↔ v3 카드 상태 교차표, 비게이트, fixture 창 제외, BURNED이므로 M1 증거 아님 |
| C100-05 | I36 v3 동결 정책 vs 비교 arm(⑥ 3m 관리 변형, fixed-R BE)을 같은 forward 창에서 비교. 비게이트, '우위/열위' 문구 삭제 |
| C100-06 | failure matrix 23/23 |
| C100-07 | T19~T27 E2E |
| C100-08 | 5일 soak: 잠금 예산 이내 ∧ divergence 0 ∧ protection debt 지속 < 잠금값 ∧ 저장 plateau(retention_debt ≤ 1일) |
| C100-09 | 백업·복원 훈련 |
| C100-10 | legacy authority zero: 봉인 해시 대조, `00_auto_trade` → `legacy/`, legacy 쓰기 0 |
| C100-11 | 승인받은 레거시 처분 실행, 문서·화면 재생성, `--check` exit 0 |
| C100-12 | ⑦ 전체 회귀 |
- 선행: 90.
- 위험:
  - soak가 실패하면 5일을 다시 세야 합니다.
  - Node 도구체인은 아직 승인되지 않았습니다.

---

## §4 의존 그래프

### 4-1 순환·역순 제거 결과
| # | 문제 | 근거 | 해소 |
|---|---|---|---|
| 1 | P5가 M1을 요구하는데 forward shadow는 P6에 있음 | PLAN.md:43·44, plan:14·15 | 90%는 판정 기록만 요구. forward 창은 아카이브 재적재 + 같은 커널 재생으로 판정. P6 진입 = M0 PASS ∧ M1 ≠ FAIL(D-33) |
| 2 | I30-a가 I29 뒤에 있는데 I27·I29가 golden을 요구 | PLAN.md:63 | I30-a의 선행을 D08로 바꾸고 30%로 이동 |
| 3 | holdout 잠금이 데이터를 본 뒤에 옴 | plan:35 | I21-a(10%)를 I21(20%) 앞에 두고, 로더 거부는 20% |
| 4 | R07이 M1 뒤에 있어 초기값으로 holdout을 소모 | PLAN.md:74 | R07-a를 90% 안, 동결 사건 앞으로 |
| 5 | I22는 🟡인데 선행 I21은 ⬜ | PLAN.md:55 | domain·수치는 0만 선행, 과거 로더는 C20-02 뒤(같은 20%) |
| 6 | P1 출구가 P2의 T를 요구 | plan:10·11 | T를 contract/E2E 두 층으로 나눔(§2 `c` 표기) |
| 7 | Arm A 기준선이 봇 재가동으로 계속 오염됨 | 실측 2회 재기동 | ATTACH 봉인본으로 기준선을 떼어 냄. I36은 비게이트 |
| 8 | retention 담당 ID가 없음 | plan:133 | I20-b(계약, 10) → I34-b(구현, 90) → I37(plateau, 100) |
| 9 | T 번호 충돌: 데이터 렌즈 T43~ vs SAF T43~T49, v3.1 T50~T109 | 입력 설계 3종 | 데이터 플레인을 T110~T125로 |
| 10 | 레이크 writer: Rust 렌즈 P-3(Python이 native 작성) vs 데이터 렌즈 P5(crypto-store 단독) | 입력 설계 | 권장: 과거 native 파티션은 Python(pyarrow, DuckDB COPY 금지)이 쓰고 Rust seal이 정체성을 판정. 라이브 파티션과 원장은 crypto-store 단독. watermark로 시간을 나눠 파티션당 writer 1개. 0 게이트에서 결정 |
| 11 | holdout 원장 위치 3안(tests/v3·data/research_v3·config/v3) | 입력 설계 | 권장: git 추적 JSONL + prev_sha256 체인 하나. 10%에서 Python이 시드만 쓰고, 20% 이후 open·freeze는 `crypto-runtime holdout` CLI 단일 writer, crypto-store가 검증. 0 게이트에서 결정 |

### 4-2 DAG
```
[0 D08·D08-b]
 ├─►[10 I20봉인 · I20-b · I20-c · I21-a]─►[20 I21 H1 → I22 과거로더]
 │                                        [20 I22 domain·수치·시간 (0만 선행)]
 ├─►[30 I30-a 이관 동결]──────────── golden 공급 ─────────────┐
 │         [30 I23 지도·I23-d]◄── 20                          │
 │                ▼                                           │
 │   [40 I24 LSM] + [40 I25 추세·rank]                         │
 │                ▼                                           │
 │   [50 I26 카드북] ─► [50 I27 트리거·레시피] ◄────────────────┤
 │        ├─►[60 I28 미세구조]                                 │
 │        └─►[60 I29 자본·리스크] ◄───────────────────────────┤
 │                ▼                                           │
 │   [70 I30 관리·회계·절제 arm] ◄──────────────────────────────┘
 │                ▼
 │   [80 I31 섀도우 ─► I32 재생 · I32-p]   [80 I34-a ingest·기록기 (20 이후 착수 가능·기동 승인)]
 │                ▼
 │   [90 I33: ①②③ → R07-a·R05 → ④~⑦ → 동결 적격 → I33-p → ⑧ 판정 기록]
 │                ▼  M0 PASS ∧ M1≠FAIL (D-33)
 │   [90 I34-b 24/7 shadow·복구·inbox·정비]
 │                ▼
 │   [100 I35 · I36(비게이트) · I37]
 └─► 경제 배지: forward 창 [T_f, T_f+n*) 달력 진행 (막대 밖)
     연구: R06·R08·R09 (I32 이후 병렬) · R07 잔여(M1 이후)
```

### 4-3 병렬 줄기
| 줄기 | 경로 | 비고 |
|---|---|---|
| A 커널 | 20 → 30 → … → 80 | 주 경로 |
| B 데이터·저장 | I20-b → I21 → I20-e → I34-a → I34-b 정비 → I37 plateau | 디스크 전제에 묶임 |
| C 이관 감사 | I30-a(0 이후) → golden을 I27·I29·I30에 공급 | Python 읽기 전용 |
| D 오프라인 Python | I20-c → golden export → crypto_research(30 밀도, 90 사다리) | — |
| E 연구 | R06·R08·R09(I32 이후) | 막대 밖 |

### 4-4 렌즈별 사다리 대응
| 렌즈 제안 | 통합 눈금 |
|---|---|
| 시나리오 v3.1 L-3: 10 승인 · 20 계약·FX 동결 · 30 지도·밀도 · 40 LSM · 50 rank·카드 · 60 트리거 · 70 자본 · 80 I30-a+I30 · 90 섀도우·재생 · 100 I33 | 0 · 20 · 30 · 40 · 40/50 · 50/60 · 60 · 30(I30-a)/70 · 80 · 90 |
| Rust/Python §9-1: 0 헌장·W01 · 10 I20·I21 · … · 60 I29·I30-a · 90 I33 · 100 I34~I37 | W01 → 10 · Kraken H1 → Binance H1 20 · I30-a → 30 · I34 → 80(a)/90(b) |
| 데이터 수명주기: 30 writer · 40 H1 적재 · 50 원장 core · 60 기록기 · 70 정비 · 80 §10 시험 · 90 24h 실측 · 100 plateau | 20 · 20 · 80 · 80 · 90 · 90 · 80 · 100 |

---

## §5 새 작업 ID 제안
| ID | 내용 | 배치 % | 이유 | 대표님 승인 |
|---|---|---|---|---|
| **D08-b** | 생성기 v3: `--check` exit≠0, 진행률 식 교체, 3배지, 증거 없는 ✅ 거부, v3 crate 노드, `I30-a` 앵커 수정 | 0 | VER-11·12, build_cryptoplan.py:676·2223 | 생성기 수정 |
| **I20-b** | 저장 예산·보존 계약, 디스크 전제 게이트, 레거시 처분 매니페스트, COLD 매체 | 10 | VER-09·CON-27·DATA-01~15 | COLD, 조사 대상 |
| **I20-c** | v3 도구체인: `python/` uv + lock, Rust 의존 재배치·lints, arch 테스트 3종, AGENTS §10 | 10 | VER-10·RP-09·SAF-08·18 | 설치, 의존, 지침 |
| **I21-a** | holdout 선잠금: 분류, LAB·zoo·trials·Arm A replay 노출 import, FINAL 잠금, 체인 | 10 | VER-01·SAF-13 | D-34 |
| **I20-e** | Arm A 결정 원장 Parquet export·대사·COLD | 20 | VER-09 ③ | COLD 이동 |
| **I23-d** | 지도 밀도 보고(D-32) | 30 | v3.1 §I-1a | 하한 미달 시 |
| **I32-p** | crypto-py 바인딩·휠 스모크 | 80 | VER-10 ③ | — |
| **I34-a** | 공개 ingest + census + capture-only 기록기(결정 0) | 80(20 이후 착수 가능) | VER-02 보정, CON-24, DATA-10 | 기동 |
| **R07-a** | 동결 전 사전 등록 격자(P5 안) | 90 | VER-05 | — |
| **I33-p** | 정책 동결 사건 + M1 검정력 등록 + forward 창 선언 | 90 | VER-02·04·05 | 창 길이 보고 |
| **I34-b** | I34 나머지: 24/7 shadow, checkpoint, supervisor, 운영자 inbox, 저장 정비, 워터마크 | 90 | CON-09·SAF-01·DATA | 기동, kill 경로(AGENTS §1·§13) |

기존 ID 범위 변경:

| ID | 변경 |
|---|---|
| I20 | 재봉인으로 재정의하고 🟡로 되돌림 |
| I22 | crypto-store lake reader·StorageBudget·holdout 로더 거부·CoreSymbol·AuthorityState 추가 |
| I30-a | 선행을 D08로, 범위 확장, kill.py flatten 포함 |
| I33 | 순서 재배치(C90-01~08) |
| I36 | 비게이트 진단으로 재정의 |
| I37 | 봉인 재확인, plateau, 백업·복원, 레거시 처분 추가 |
| R07 | 잔여분만 M1 이후 |
| R08 | T22·T28 추가 |
| R06 | T48을 착수 조건으로 |

---

## §6 현재 위치 판정: 플랫폼 0% 미도달, 설계 배지 0/12

| 항목 | 실측(14:04~14:07 KST) | 영향 check |
|---|---|---|
| 정본 미커밋 | `git status --short` → ` M AGENTS.md ARCHITECTURE.md PHASE.md PLAN.md STRATEGY.md aibrain/state/STATUS.md`, `?? plan/`, `?? rust/`(target 제외 untracked 25파일, target은 `.gitignore:92`) | C00-10 red. rust 골격도 커밋이 없어 증거 sha가 없음 |
| D08 | PLAN.md:52 "🟡 최종본 준비 완료 · 대표님 확인" | C00-01 red |
| finding 반영 | 이번 입력의 accepted finding이 작업트리 문서에 미반영(예: PLAN.md:53 I20 ✅, :57 "9 전이", STRATEGY.md:979 "28개") | C00-04~07 red |
| 생성기 | :676 "완료 ÷ 전체", :2223 `return 0` | C00-09 red |
| Rust·Python | `.rs` 144줄. `python/`, `ui/`, `tests/v3`, `config/v3`, `strategies`, `data/lake` 없음 | 20% 이상 전부 red |
| 봇 | `./ctl bot status`: 실행 중 PID 14100, uptime 00:53:40, kill 래치 ON(epoch 103), 포지션 0, 하트비트 52.2분 전. `crypto_ctl start 2026-09-23T13:15:35+09:00`(logs/v3_runtime.log:2710638)은 07:49:36(:2709606) 이후 **두 번째 미확인 재기동**. runtime WAL mtime 14:06:58 | I20 ✅는 허위, C10-01~03 red |
| 디스크 | `df -h`: C: 170G 여유(83%), G: 161G 여유. 데이터 렌즈 12:09 실측(7.5M/7.0M) 대비 약 2시간에 약 160GB 변동, 원인 양쪽 모두 미확인 | C10-04: 여유는 순간적으로 충족. runway는 계산 불가 |
| 도구 | `.venv-win`에 duckdb·pyarrow 없음(렌즈 실측) | C10-07 red |

- 세션 기록의 골격 `cargo check` PASS는 세지 않았습니다. 재실행 출력이 없고 커밋도 없기 때문입니다(§1-3).
- 다음 순서: 0 게이트 결정 묶음 3개를 대표님께 올립니다 → 문서 반영 → D08-b → 커밋 → 설계 배지 12/12 → 0% 통과.

---

## §7 게이트 실패 시 되돌림 규칙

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
| M1 FAIL | economic edge(결함 없음) | 되돌리지 않음. **90에서 정지**(I34-b 착수 금지, D-20 취지) | 경제 배지 FAIL. 새 정책은 R06/R07 → 새 동결 → 새 forward 창 | 연구 트랙에서만 |
| M1 INCONCLUSIVE | 결함 없음 | 되돌리지 않음. I34-b 진행(D-33) | forward 연장 | **금지**(문턱을 낮춰 발화를 늘리는 튜닝 차단, VER-04) |
| M1 SAMPLE_INSUFFICIENT | — | 되돌리지 않음 | PENDING_FORWARD, 연장 | 금지 |
| DATA_UNAVAILABLE | 자료 | 20(I21) | 동결 전이면 창 재선언 | 자료만 |

- 공통 규칙
  - 귀속은 divergence axis, 퍼널, 역사실 증거로 합니다. 한 번에 하나의 소유 축만 되돌립니다.
  - 되돌리면 그 눈금의 check가 red가 되어 P가 자동으로 내려갑니다(§1-4). 위 눈금의 green은 `선행 green`으로 남기고, Golden Decision Tape는 fingerprint가 바뀌므로 C80-06을 다시 거쳐야 합니다.
  - historical FINAL은 1회만 씁니다. 같은 창을 다시 여는 것은 금지입니다.
- 비경제 실패
  - 봉인 뒤 봇 재기동: 봉인본은 불변이라 10%로 되돌리지 않고 경보만 냅니다. C100-10(legacy zero)이 red가 됩니다.
  - soak divergence: soak 5일만 다시 셉니다(%는 유지).
  - failure matrix의 red 항목: 그 항목의 소유 눈금으로 되돌립니다.

---

## §8 경제성 트랙 표시

- 배지는 4개입니다: M0 측정 신뢰, M1 holdout 비용 후 엣지 하한 > 0, M2 월 로그수익 하한 ≥ log 1.5, M3 일 기하평균 하한 ≥ 10%(PLAN.md:13).
- 상태 집합: `NOT_RUN · PENDING_FORWARD(d/n*일) · PASS · FAIL · INCONCLUSIVE · SAMPLE_INSUFFICIENT · DATA_UNAVAILABLE`. EVID-06의 4상태에 두 가지를 더했고, v3.1의 `INCONCLUSIVE_NO_UNTOUCHED`는 PENDING_FORWARD로 흡수합니다.
- 배지와 함께 보여 줄 값:
  - policy fingerprint(짧게)
  - historical FINAL 잔여(1 또는 0)
  - forward 창 [T_f, T_f+n\*)과 경과 일수
  - 하한 L(α 0.0125, arm ③)
  - MDE와 μ_target 비교
  - DSR·PBO 공시값
- M2·M3는 M1 PASS 뒤에 평가합니다. 플랫폼 100%의 조건이 아닙니다.
- 막대와 평균 내지 않습니다(STRATEGY.md:1088).

```
플랫폼  ██████▍░░░ 63%   (60 PASS · 70 진행 3/11 · 선행 green 4)
설계    PASS (D08 판정일)
경제    M0 PASS · M1 PENDING_FORWARD 41/390일 [fp 3a9c…, FINAL 잔여 0] · M2 대기 · M3 대기
```
- 대표님께 미리 알릴 점: forward 창 n\*은 가정상 수백 일일 수 있습니다(VER-04 예시 약 390~870일). 그래서 플랫폼이 100%인데 M1은 PENDING인 상태가 정상적으로 생길 수 있습니다.

---

**미확인**
- 봇 재기동 주체(07:49:36, 13:15:35)
- 디스크 급감·급회복 원인
- Binance 공개 아카이브의 실제 범위와 BNB 상장일
- FINAL 후보 창이 남는지
- L2·aggTrades 일 용량
- markPriceKlines REST 가용성
- 이번 결정 항목에 대한 대표님 선택

**관련 파일**
- C:/Users/ddolm/orca/crypto/PLAN.md (13, 43~44, 52~74)
- C:/Users/ddolm/orca/crypto/plan/scenario_first_v3.md (§1 9~16, §2, §4 133)
- C:/Users/ddolm/orca/crypto/STRATEGY.md (979, 1088)
- C:/Users/ddolm/orca/crypto/scripts/viz/build_cryptoplan.py (676, 2223)
- C:/Users/ddolm/orca/crypto/logs/v3_runtime.log (2709603, 2709606, 2710635, 2710638)
- C:/Users/ddolm/orca/crypto/aibrain/state/STATUS.md
- C:/Users/ddolm/orca/crypto/.gitignore (92)