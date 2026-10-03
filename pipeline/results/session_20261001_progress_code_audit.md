# 진행상황·코드·알고리즘 검수 브리핑 — 2026-10-01

## 목표와 확인 범위

대표님 요청: 진행상황을 파악하고 코드·파일·알고리즘을 추측 없이 검수하여 보완점과 남은 사항을 브리핑한다. 소스 수정·커밋·운영 변경은 수행하지 않았다. 이 파일은 이번 검수 기록이다.

- 기준 HEAD: `de83efba`. 시작 시 이미 tracked 변경 54개와 다수 untracked 연구 파일·결과가 있었다. 기존 변경과 연구 자료를 보존했다.
- 권위 문서: `AGENTS.md`, `STRATEGY.md`, `ARCHITECTURE.md`, `PLAN.md`, `plan/scenario_first_v3.md`, `aibrain/state/STATUS.md`.
- 코드 확인: v3 카드 생성·증거·진입 의도 → 캠페인 승인·관리 → shadow effect/protection → runtime/replay 식별·출력·holdout·저장 정비, 최근 미커밋 변경, semantic 분류 CLI/outbox와 진입 진단/격자 실행 스크립트.
- 결과 확인: I33 C90-01/02 기록, I38 검수 기록, `data/research_v3/studies/i33_ladder/{c90_02,diag_entry,diag_fix1,hyp_101,hyp_102,hyp_103,r07a}`의 기존 JSONL/JSON/Parquet를 읽고 재집계했다.
- 전체 저장소 모든 파일의 전수 코드 검수가 아니다. Arm A 전체·LAB 전체·UI 전체 회귀, 네트워크 원천 재조회, 운영 레이크 재생·새 백테스트는 수행하지 않았다.

## 현재 진행

`PLAN.md` 완료 행은 20~80%의 7개다. 문서 규약상 표시 진행률은 **70%**다. 10%는 저장 감축 잔여, 90%는 검증·운영 코어, 100%는 데스크·인수 작업이 열려 있다. 이 수치는 문서상의 플랫폼 진척이며 수익성 달성률이 아니다.

I33은 실제로 C90-01 자료·지도 재확인 기록과 C90-02 standalone 결과가 있고, R07-a 38행 결과도 모두 존재한다. 그러나 `PLAN.md:84,86`은 I33/R07-a를 아직 미착수로 표시한다. STATUS의 갱신 표기도 09-26인 반면 본문에는 09-29 작업이 들어 있다. `build_cryptoplan.py --check`는 통과했으나 이 최신성 문제를 잡지 못한다.

종료 직전 2026-10-01 **02:06:43~49 KST**(명령 전후 Get-Date 실측), 읽기 전용 `./ctl bot status --log-lines 1`: **기존 Arm A 봇 미가동, kill_entries=1, epoch=103, 열린 포지션 0**. CLI 제목의 “V3”는 현행 Python 봇에 대한 명칭이다. 이를 새 Rust 커널의 AuthorityState 확인으로 해석하지 않는다. 기동/중지/kill 변경은 하지 않았다.

## 경제성 — 기존 원출력 재집계

창은 RESEARCH `RES-V3-01`(2021-08-01~2025-09-11), BTC/ETH/SOL/XRP 각각 초기 10,000 USDT인 standalone이다. 아래 합계는 공유 자본 포트폴리오 결과가 아니다. BNB는 잠금·웜업 제약 때문에 이 실험에서 제외된 상태다.

| 정책 | 체결 캠페인 | 4심볼 최종 자산 변화 합계 | 균등 평균 일 기하수익 | 일 로그수익 하한 α=0.0125 |
|---|---:|---:|---:|---:|
| T 사건 방향 수정 전 기준 | 221 | −1,077.10 USDT | 별도 기존 산출물 | 별도 기존 산출물 |
| 수정 후 기준 `diag_fix1` | 218 | −1,136.21 USDT | −0.001973% | −0.0000329078 |
| 101 트리거 종가 지정가 | 327 | −1,547.94 USDT | −0.002646% | −0.0000413703 |
| 102 15m 러너 추적 | 220 | −1,164.86 USDT | −0.002022% | −0.0000333464 |
| 103 두 변경 결합 | 327 | −1,504.06 USDT | −0.002559% | −0.0000401980 |

R07-a는 38행 × 4심볼 summary 152개를 확인했다. **38행 모두 4심볼 합 자산 변화가 음수**다. 그 기준 최소 손실은 row_20, −546.47 USDT다. 전부 수정 전 커널 결과이며 현재 정책의 판정이나 승격 근거로 사용할 수 없다.

수정 후 기준에서는 XRP 단독 최종 자산이 10,010.77 USDT다. 따라서 “현재 4심볼 모두 최종 손익 음수”라고 확대해서 말하지 않는다. 합계·균등 일 수익 하한은 음수다.

이 결과는 연구 정보다. **정식 M1 FAIL 판정으로 바꾸지 않는다.** 비용 후 엣지 입증·동결 적격·holdout/forward 판정 완료 증거는 확인한 I33 자료와 원장에서 미발견이다. M2/M3 달성 주장도 할 수 없다.

## 우선 보완할 결함

### 1. 다른 결정 정책이 같은 실행 식별자를 공유한다

근거: `rust/crypto-runtime/src/replay/kernel_run.rs:84`, `replay/kernel_identity.rs`, `crypto-domain/src/fingerprint.rs`.

수정 전 `c90_02`와 수정 후 `diag_fix1`의 4심볼 헤더를 비교했다. 각 심볼에서 `run_key`, `fingerprint_digest`, `tape_hash`, `package_set_hash`, `config_hash`, `grid_config_hash`, `engine_version`, `capability_mask_hash`가 **전부 동일**하다. 그러나 DecisionHash와 최종 자산은 달라졌다. BTC 예: `2ce06a2c00fb4876… → a9eab56ede4c4523…`, 9,799.06 → 9,659.62 USDT.

현재 엔진 상수는 여전히 `crypto-runtime.kernel.v8`이다. `kernel_run.rs:15`는 golden 출력이 달라지는 코드 변경에 버전 갱신을 요구한다. 같은 Tape와 같은 정책 지문으로 다른 결정 결과가 식별되므로 T38 재현성 계약 보완이 먼저다. 버전·정책 식별 갱신과 golden 이력 관리 후 비교해야 한다. 기존 결과 원본을 덮어써서 이 차이를 지우면 안 된다.

### 2. 수정 커널의 격자 재실행을 기존 스크립트가 건너뛴다

근거: `scripts/research/r07a_grid_run.sh:15`.

기존 `run_<SYM>.jsonl`에 summary 문자열만 있으면 반환한다. 엔진/지문/Tape/config 일치 확인이 없다. 현재 152개가 모두 완결돼 있으므로 이 스크립트로 같은 결과 경로를 재실행하면 수정 전 결과를 재사용한다. 커널 수정 뒤 재실행이 필요하다는 기존 세션 기록과 실제 실행 도구가 맞지 않는다.

실행 식별자별 결과 경로·입력 identity 검증·실패 상태 전파를 갖춰야 한다. 현재 함수는 replay의 실패 종료값을 로그에만 적고 마지막 echo가 성공으로 끝난다. 이 실패 전파 문제는 코드 대조로 확인했으며 실패 replay를 실제 기동해 재현하지 않았다.

### 3. 진입 진단의 시간 구간·조인이 결론과 맞지 않는다

근거: `scripts/research/entry_diag.py:82,83,132`, `rust/crypto-scenario/src/ttl.rs:51`.

- 기간 정의가 세 가지다: 카드 수명 TTL은 생성 뒤 sTF 마감 횟수(`ttl.rs:51`), scenario outcome의 CARD_TTL 지평은 **TRIGGERED 시각 + TTL 길이**(`replay/outcome.rs:147`), 진단의 청산 후 관찰은 **청산 시각 + TTL 길이**다. 원장 카드와 비교한 **221건 모두** 진단 종료 시각이 카드 수명 만료보다 늦다(0.05~174.35시간). outcome 지평을 가진 조인 184건에서는 181건이 그 지평보다 늦고 3건은 이르다(차이 −6.47~170.35시간). “카드 지평 안”이라는 보고 문구만으로 이들을 같은 구간으로 해석할 수 없다. 청산 후 새 관찰 기간을 의도했다면 그 기준이라고 명시하고, trigger 기준 통계와 구분해야 한다. 이 차이만으로 모든 청산 후 관찰이 금지된다는 주장은 하지 않는다.
- 기존 Parquet를 재조인하면 캠페인 **18건의 card_id가 시나리오 출력에 없다**. 추가로 `filled=True`인데 시나리오 결과가 `NOT_TRIGGERED`인 카드가 **19건**이다. 현재 코드는 card_id 존재만으로 filled를 붙인다. 캠페인과 scenario-only 재생의 카드 revision·트리거 사건·기하를 정합해야 한다.
- 원출력 집계에서 비교 대상 결과는 체결 184장(T1 56/E 114/TIMEOUT 14), 미체결 490장(T1 269/E 151/TIMEOUT 70)이다. 이 차이는 관측된 비교다. 매칭되지 않은 사례와 서로 다른 진입 조건을 해결하기 전 “선택 편향이 손실의 주원인”을 확정된 인과 설명으로 삼지 않는다.
- `load_bars`는 manifest reader 대신 Parquet glob과 전체 revision의 arg_max를 쓴다. 수정행·orphan이 생기는 경우의 유효성 보완도 필요하다. 현재 데이터에 그런 행이 실제 포함돼 수치가 바뀌었다는 주장은 하지 않는다.

따라서 기존 “손절 후 T1 31%, 반대 방향 27%라 구조 손절 사냥이 아니다” 통계는 정의를 수정하고 재집계하기 전 확정 결론으로 사용하지 않는다. 실제 커널 손익 합계는 이 진단의 관찰 기간과 별개의 JSONL summary에서 확인했다.

### 4. 뉴스 분류의 동시 실행 멱등성이 깨진다

근거: `python/src/crypto_semantic/__main__.py:26,37,43`, `outbox.py:143`.

known_hashes 조회는 append 잠금 밖에 있다. 분류기 두 개가 같은 입력을 동시에 조회한 뒤 append하면 둘 다 쓴다. 네트워크·LLM을 호출하지 않는 fake 분류기로 두 작업을 barrier에서 맞춰 실제 CLI 함수를 실행했다: 둘 다 exit 0, 저장 2행, 고유 input_hash 1개. 파일 잠금은 쓰기를 직렬화하지만 중복 판정까지 보호하지 않는다.

단일 writer 또는 잠금 안에서 원자적인 check-and-append가 필요하다. 현재 Rust TEXT 로더에도 이 중복을 제거하는 경로는 확인한 `load_outbox` 범위에서 미발견이다. 서로 다른 분류를 중복 기록하면 리플레이 지문과 활성 분류 선택이 작업 완료 순서의 영향을 받는다.

### 5. 지원한다고 명시한 배열 입력이 CLI에서 실패한다

근거: `python/src/crypto_semantic/__main__.py:24,60`.

`--input` 도움말은 bare JSON array를 허용한다. 그런데 list 여부 분기 전에 `manifest.get(...)`를 호출한다. 격리 파일 `[]`로 실행해 `AttributeError: 'list' object has no attribute 'get'`를 재현했다. 입력형 분기와 명시적 schema 검증이 필요하다.

### 6. 알려진 kernel_stage 시험 실패가 현재 코드에도 남아 있다

근거: `rust/crypto-runtime/tests/kernel_stage.rs:120`, `src/replay/kernel_stage/mod.rs:327,328`.

생산 출력은 summary 뒤 funnel을 쓴다. 시험은 마지막 행을 summary로 단정한다. 09-30 세션은 이 시험 실패를 기록했고 현재 코드도 같은 불일치다. 이번에는 운영 레이크를 읽는 시험을 재실행하지 않았다(`kernel_stage.rs:62`). schema로 summary를 찾아 1행 존재·DecisionHash·계좌 일별 연속성·출력 결정성을 검증하도록 고쳐야 한다. 실패를 단순 제거해서 계약을 약화하면 안 된다.

## 알고리즘 판단과 남은 구현

현재 관측은 “진입 수를 늘리는 두 가설과 러너 변경이 이 연구 창에서 개선하지 못했다”까지다. 모든 가능한 진입·관리 개선이 불가능하다는 결론은 아니다. 다음 우선 연구 축은 카드 생성의 레벨·방향 선택, 확인까지 소진된 목표 거리, 트리거 후 체결 조건의 관계다. 새 가설을 등록하고 PIT 사건·동일 revision의 결과로 검증해야 하며 연구 결과로 VALIDATION/FINAL을 반복 열어서는 안 된다.

코드에서 카드 rank는 지도 편향·흐름·성숙도·위험·TF 충돌 등으로 결정한다(`book/create.rs:217`, `rank.rs`). 거시·청산맵·옵션·거래소 간 증거는 주로 evidence 목록 기록이며 `cards/mod.rs:312`의 evidence_score는 0이다. 이는 보정 전 사이징 금지(I14)를 지키는 설계다. **자료 배선 완료를 카드 선택 성능 개선이나 컨텍스트의 경제적 유효성 입증으로 바꾸지 않는다.** R05 보정·실제 수익 절제 비교가 남았다.

| 남은 범위 | 코드·기록상 현재 사실 | 완료 전에 필요한 것 |
|---|---|---|
| 10% 저장 감축 | I20-d 진행 중, LG2 desk 정지 창·LG3/LG5 잔여 | 소유 범위·봉인/해시 대사·승인된 정지 창 |
| I33/R05/R07-a | 연구 결과 존재, 정책 식별 결함, 38행 구 커널 결과 | 결과 식별 복원, 연구 정합성, 절제·레짐·비용 스트레스·공유 자본·보정·DSR/PBO·M0 판정 |
| I33-p | CLI holdout은 verify/declare까지 확인 | 동결 사건·검정력 등록·잠긴 VALIDATION/FINAL 또는 forward 창의 정본 절차 |
| 관리 북 연동 | 캠페인 PROMOTE/REPLAN 효과는 적용, 모듈 문서에서 ScenarioChangeRequest→ScenarioRevision 다리가 미구현이라고 명시 | 시나리오 북과 관리 카드 revision까지 단일 계약으로 연결 |
| I34-b | Tape capability에서 STORAGE 사실을 읽지만 live census W4 연동은 해당 모듈 문서상 잔여 | resident supervisor·복구/inbox 통합·저장 정비·성능 예산·기동 게이트 |
| 청산·펀딩 모델 | margin 재검사 존재. C90-02 기록의 청산 엔진 잔여, 펀딩은 실제 정산 시점 대신 행 승인 당시 보유량에 적용하는 근사(`kernel/funding.rs`) | M0 판정 전 이 근사의 영향과 허용 범위 확인; 기존 ledger 증거 보존 |
| TEXT 품질·저장 | 사람 라벨 70건 대기 기록, 임시 라벨 평가와 구분. outbox 월 봉인·Z5 연동은 정비 작업에 위임 | 정식 분류 품질·폴백률·지연 측정, 위 동시성 수정, 월 봉인·보관·워터마크 |
| lake compaction | manifest 밖 orphan은 verify에서 보고하며 `lake/mod.rs:21`은 삭제하지 않는다고 명시 | 용량 집계·유예·소유권을 확인한 정비 경로 |
| 청산맵 PIT 경계 | `liquidation/interval.rs:206`의 시작 OI는 admitted_at 필터가 없고 끝 OI만 필터 | 시작 OI도 승인 시각 검증. 현재 실제 누출이 발생했다는 근거는 확인하지 못함 |
| I35 | `crypto-surface/src/lib.rs`는 빈 skeleton, `ui/desk`는 Vite mockup/preview 도구·자료 | 실제 read-model API/WS·Svelte 앱·통합 인수. Python 기존 데스크와 구분 |
| I36/I37 | 열린 작업으로 표시 | dual-run 진단·failure matrix 26항목·5일 soak·백업 복원·legacy authority zero |

## 운영 도구·자원 보완

`scripts/ops/crypto_ctl.py:650`의 log_tail은 로그 전체를 read_text/splitlines한다. `--log-lines 0`은 `[-0:]`라 로그 전체를 출력한다. 이번 status 실행에서 이 동작을 확인했다. 로그 크기는 **330,604,816 B**였다. 작은 tail 조회라도 전체 파일을 메모리에 읽으므로 뒤쪽 바이트를 제한적으로 읽고 0/음수 인수를 명시적으로 처리해야 한다. 과거 로그의 오류를 현재 운영 오류로 해석하지 않았다.

공유 `rust/target` 메타데이터 합계는 **12,903,051,446 B(약 12.9GB/12.0GiB)**: debug 6,614,518,899 B, release 6,288,532,547 B. 정본 Z11 상한은 8GB다. C: 여유는 당시 약 306GiB였으므로 디스크 임박 상태라는 주장은 하지 않는다. 이미 있던 공유 build 산출물의 소유권을 추정해 삭제하지 않았으며 추가 컴파일을 중단했다. 별도 target/venv는 만들지 않았다.

## 이번에 실행한 검증과 한계

- 기존 v3 `python/.venv`로 대상 pytest **146 passed**. holdout/운영자 inbox/분류 폴백/CLI/뉴스/일별 통계/거시/PIT/공개 원천 endpoint guard 포함. 네트워크 없음, fixture 저장소 사용.
- 기존 release 시험 바이너리 직접 실행 **108 passed**: `arch_deps` 18, `arch_kernel_purity` 15, `no_private_capability` 7, `manage_grammar` 14, `entry_intent` 13, `r07a_grid` 3, `shadow_fills` 11, `protection` 9, `effect_gate` 4, `ledger` 14. 앞 3개는 현재 파일/의존 그래프를 읽는 검사다. 이 결과를 모든 Rust 소스의 새 빌드/전체 회귀 성공으로 보고하지 않는다.
- `crypto_etl holdout verify`: `chain=ok final_locked=5 burned=27 research=1 validation=1`. 잠금/원장 변경 없음.
- `scripts/viz/build_cryptoplan.py --check`: `parse_failures=0 evidence_missing=0 state_mismatch=0`.
- `scripts/diagnostics/safety_invariant_check.py --paths ... --skip-env-keys`: PASS. 이 스크립트의 directory 탐색은 Python만 대상으로 하므로 Rust 검수 증거는 위 Rust 검사와 코드 대조로 구분한다.
- JSONL summary/실행 헤더/Parquet를 읽어 손익·identity·38행 완결성·TTL/조인을 재집계했다. 새로운 runtime/replay를 기동하지 않았다.
- 분류 CLI 배열 실패와 동시 중복을 fake 분류기·격리 파일로 재현했다. 실제 LLM·수집기 호출 없음.
- `cargo test --release --locked --offline -j 1 -p crypto-campaign -p crypto-scenario -p crypto-shadow -p crypto-domain -p crypto-map -p crypto-store --quiet`는 컴파일 중 중단했다. 종료 1은 중단 결과이며 테스트 실패/통과 수를 만들어 붙이지 않는다. 전체 fresh 회귀는 미완료다.
- 초기 `.venv-win` ETL 실행은 pyarrow 미설치로 실패했다. 의존성을 설치하지 않고 이미 있는 `python/.venv`를 사용해 해결했다. 첫 pytest의 34 setup errors는 제가 만든 basetemp 부모 경로가 없어서 발생했으며, 부모 생성 후 같은 대상 전부 146 passed로 확인했다. 제품 결함으로 분류하지 않는다.

## 정리와 권장 순서

이번 작업 소유 scratch를 경로 대사 후 제거했다: **26파일, 140,196 B(약 137KiB)**. Python fixture·bare-array/동시성 재현 파일이 포함된다. 기존 사용자 데이터·미커밋 변경·공유 target·프로세스는 임의 정리하지 않았다. 결과 문서 1개만 추가한다.

권장 순서: **정책 식별/격자 재사용 방지 → 진단 시간·revision·조인 정합 → 분류 CLI 결함과 회귀 계약 복구 → 카드 생성 가설 연구·사다리 판정 → 조건 충족 후 I34-b/I35~I37**. 38행 전체를 현재 커널의 선택 자료로 쓰려면 새 식별자 아래 재실행이 필요하지만, 음수 결과만 있는 기존 격자를 무조건 다시 돌리는 것을 수익성 개선 작업으로 대체하지 않는다. 봇 가동 가능·수익성 입증 완료라는 판정은 하지 않는다.

## 대표님 목표 재확인 뒤 보완 브리핑 — 전략 교체 가능한 프레임워크

대표님 후속 지시: 전략은 전체 파이프라인 위에서 계속 넣고 빼며 보완하고, 우선 그 틀을 완성한다. 따라서 위 권장 순서의 카드 수익성 연구는 프레임워크 개발과 분리할 연구 트랙이다. 이 절은 새 코드 추적으로 확인한 프레임워크 잔여다. PLAN/STRATEGY/안전 지침은 이번 브리핑에서 수정하지 않았다.

### 최우선: 패키지 선언 → 실제 전략 평가 연결

생산자→소비자 추적:

1. `crypto-scenario/src/recipe/{package,compile,validate}`에는 scope·conditions·stages·pyramid·management·policy_delta를 가진 패키지 계약, 컴파일과 검증이 있다. `RecipeCatalog`도 정의돼 있다.
2. 실제 runtime의 `recipe_cli.rs:207 load_recipe_catalog`는 TOML을 컴파일하지만 반환하는 것은 **CardKind별 Vec<RecipeVersion>와 패키지 집합 digest**다. `RecipeVersion`은 `crypto-domain/src/ids.rs:201`의 **recipe_id/version 두 필드**다. 위 패키지 규칙 본문은 이 반환값에 없다.
3. `replay/kernel_run.rs:523`은 그 반환값을 `KernelConfig.recipes`에 넣는다. 카드 생성 `book/create.rs:448`은 kind별 recipe version 목록을 넘긴다.
4. 진입 `kernel/campaign/entry/trigger.rs:97`은 allowed_recipes의 첫 ID를 고른다. `qualify_candidate`는 공통 KernelPolicies의 entry/lsm/scenario를 EntryRules로 넘겨 `qualify_stage`를 부른다. 이 경로에서는 패키지 conditions·stage event 제한·management/policy_delta를 평가하는 소비자를 확인하지 못했다.

따라서 **패키지를 추가/삭제하면 목록·ID·집합 해시가 바뀌는 기반은 있지만, 선언한 전략 규칙이 실제 판단을 바꾸는 교체 틀의 완성으로 볼 수 없다.** 확인 범위는 위 loader→kernel config→book→entry qualifier 경로다. 공통 문법·리스크·집행 코드를 전략마다 복제하지 않고, 검증된 패키지 본문을 해당 평가 지점에 연결하는 작업이 먼저다.

### 전략 선택·교체·버전 경계

- 실제 loader는 발견한 모든 패키지를 카드 종류별로 넣는다. 이 함수에는 lifecycle/활성 전략 집합/선택 버전/variant/sTF/capability 필터가 없다. 첫 recipe 선택을 파일 경로 순서에 맡기는 현재 방식으로는 원하는 전략 조합을 명시적으로 선택할 수 없다.
- 같은 전략 여러 버전의 보존과 활성 버전 선택을 분리하고, 호환되지 않거나 필수 데이터가 없는 패키지는 사유를 남겨 거부해야 한다.
- 새 진입에는 새 전략 집합을 적용하되 열린 캠페인은 기존 패키지·정책 pin을 유지한다(ARCHITECTURE §5-10). 중간 교체 시 기존 포지션 관리·취소·재시작 복구까지 계약으로 검증해야 한다. 즉석 hot reload는 이번 목표에서 임의로 추가하지 않는다.

### 나머지 프레임워크 완료 작업

1. **단일 판단 연결 완결:** PROMOTE/REPLAN의 시나리오 북 revision 다리, 공통 보호·청산·회계 입력/효과 연결의 잔여를 닫는다.
2. **상주 paper-shadow 운영 조립(I34-b):** 이미 있는 공개 ingest/기록기와 Kernel::step을 resident 실행 경로로 연결한다. boot reconciliation, supervisor 보호 전용 모드, 운영자 inbox/kill 단일화, 저장 census/워터마크·자동 정비까지 묶는다. 현재 `live/recorder`는 기록기이며 이를 상주 매매 커널 완성으로 대체하지 않는다.
3. **재현 가능한 실험·평가:** 앞의 엔진 identity/기존 결과 재사용 오류와 진단 조인/기간 문제를 고치고, 전략 집합별 같은 입력 재생·결정/비용/사유 비교를 지원한다. M0 측정 신뢰·holdout 보호는 그대로 필요하다.
4. **운영 read model·제어면(I35):** 실행 중인 전략/버전, 시나리오→트리거→거절/진입→관리/청산, 자본·보호·복구·저장 상태를 실제 runtime 데이터에서 보여준다. surface skeleton과 mockup을 실제 UI 연동으로 완성한다.
5. **프레임워크 인수(I37):** 패키지 A/B 교체와 제거가 기대한 판단 차이를 만들고, kill/심볼/중복/부분체결/no-retreat/복구 안전선은 유지되는 E2E 사례. 이어 failure matrix·soak·백업 복원·legacy authority zero를 확인한다.
6. **정본의 완료 기준 정리:** 대표님이 확인한 프레임워크 완료와 전략의 경제성 연구를 명시적으로 구분한다. 기존 I33/I33-p/I34-b 의존·기동 게이트도 이 구분에 맞춰 정본에 반영할 작업이다. 이 브리핑으로 M0·안전/holdout 계약이나 현재 기동 조건을 이미 삭제·변경한 것으로 해석하지 않는다.

새 권장 구현 순서: **패키지 평가 연결·활성 집합/버전 선택 → 관리 북 연동 → 상주 커널/복구/정비 → identity·실험 평가 → 제어면 → 교체·장애 E2E/인수**. 수익 전략 탐색은 이 틀 위에서 병행·후속으로 수행한다. 프레임워크 완료의 대표 인수 사례는 “다른 두 패키지를 같은 fixture에 넣으면 선언한 차이가 실제 결정에 나타나고, 전략을 빼거나 버전을 바꿔도 공통 안전과 열린 캠페인 복구가 유지된다”이다.
