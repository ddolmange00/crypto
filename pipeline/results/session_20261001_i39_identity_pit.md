# I39 실행 신원·결과 재사용·OI PIT 보완 — 2026-10-01

대표님 목표: ② 패키지 기반 paper-shadow 실행 환경/데스크 → ① 동일 커널 연구 환경 → 여러 ③ 전체 전략패키지. 이번 작업은 승인된 I39 기반 보완이다. 전체 패키지 소비/활성화/상주/복구/데스크는 I40 이후 열린 작업이다. 작업 트리에만 반영했으며 commit/push·봇/수집기/운영 replay 기동·kill 변경·설치·실거래 없음.

## 결과와 동작 계약

- 엔진 v8 신원 충돌을 v9로 분리했다. 구 결과는 그대로 보존하며 현재 판단/수익성의 증거로 승계하지 않는다.
- 파싱된 MMR 조건(version/provenance/max notional/심볼별 mmr·cum), 주 venue 및 사용 중인 Hyperliquid seal, 심볼별 history 시작점을 fingerprint에 추가했다. warm-up이 Tape 창 밖에서 바뀌어도 다른 신원이다. 바이너리/배포 해시는 RunKey에 넣지 않는다.
- reader 로딩 전에 source 지문을 캡처하고 config 생성 뒤 대조한다. kernel-stage는 실행 종료 전 현재 config/fingerprint를 재확인한다. 입력 변경 시 출력은 미봉인으로 남고 완료 재사용을 거부한다.
- kernel-stage는 `create_new`를 사용해 출력 덮어쓰기를 거부한다. 모든 run의 header → day/campaign → summary → funnel 뒤 completion seal을 기록·sync한다. 레코드 순서/수·원출력 chain hash·manifest·현재 기대 header가 일치할 때만 `--resume`으로 읽는다. 중복/중단/잘린/손상된 출력, 구 summary만 있는 출력은 거부한다.
- 격자 runner는 Rust 검증기를 항상 호출하고 child exit를 상위 exit로 전달한다. binary checksum 디렉터리로 기존 결과를 보존한다. 같은 binary에서 입력이 달라진 경우 새 output 경로가 필요하며 자동 덮어쓰기/폴백은 없다.
- 청산맵 초기 OI에도 `admitted_at <= interval admission` 필터를 적용했다. 늦은 초기 OI 값은 이미 admitted된 구간을 바꾸지 않는다. 과거 운영 데이터에서 실제 lookahead가 발생했다고 단정하지 않는다.

## 변경 파일

| 범위 | 파일 |
|---|---|
| OI PIT | `rust/crypto-map/src/liquidation/interval.rs` |
| 신원/source 고정 | `rust/crypto-runtime/src/replay/{kernel_run,kernel_input_identity,mod}.rs` |
| 출력/재사용 | `rust/crypto-runtime/src/dump/mod.rs`, `replay/kernel_stage/{mod,lines,reuse,reuse_tests}.rs` |
| CLI/runner | `rust/crypto-runtime/src/bin/crypto-runtime/evidence.rs`, `scripts/research/r07a_grid_run.sh` |
| 격리 시험 | `rust/crypto-runtime/tests/kernel_reuse.rs`, `tests/v3/test_r07a_runner.py` |
| 기존 시험 출력 계약 정합 | `rust/crypto-runtime/tests/kernel_stage.rs`(schema로 summary 조회, completion 제외 semantic chunk 비교; 실행하지 않고 컴파일만 검사) |
| 기록 | `ARCHITECTURE.md`, `PLAN.md`, `plan/scenario_first_v3.md`, `aibrain/state/STATUS.md`, 기존 cryptoplan 생성 화면 |

기존 관리/진입/시나리오/연구 미커밋 변경을 보존했다. 위 파일에서도 선행 변경이 있는 경우 그대로 유지했다. 지침 파일을 수정하지 않았다.

## 실행한 검증

운영 lake/holdout을 읽는 kernel_stage·golden·replay_determinism 시험은 실행하지 않았다. `kernel_reuse`는 synthetic 1분봉을 실제 staging/ingest 경로로 격리 TempDir에 저장하고, 유효한 synthetic holdout seed/RESEARCH와 빈 macro artifact를 구성해 실제 kernel-stage를 호출한다. 실제 자료에서 읽은 것은 작은 MMR 설정·전략 선언뿐이다.

- Fresh release `crypto-runtime --lib --test kernel_reuse --test arch_deps --test arch_kernel_purity`: 24 + 3 + 18 + 15 passed. 이후 policy 변경의 실제 새 RunKey assertion과 fixture 오류 처리 개선 후 `--test kernel_reuse`를 다시 실행해 3 passed.
- Fresh release `crypto-map --lib --test liquidation_map`, `crypto-shadow --test no_private_capability`: 5 + 5 + 7 passed. admission·과거 시점 snapshot·소스 금지 capability/의존 방향 검사 포함.
- Fresh release `crypto-data --test pit_revision`, `crypto-campaign --test approval`, `crypto-shadow --test effect_gate --test shadow_fills --test protection`: 3 + 13 + 4 + 11 + 9 passed. 미래/수정 관측 배제·kill/epoch·심볼/자본·중복·보호 우선·SL no-retreat·reduce·부분체결/late fill 계약 포함. 운영 입력 없이 fixture로 검사했다.
- Fresh release `crypto-runtime --test kernel_order s0_`: synthetic kernel 4 passed, 다른 6건은 필터로 실행하지 않았다. barrier 뒤 닫히는 bar/mark 거부·catch-up에서 미래 fill 배제·닫힌 캠페인의 주문/stop 정합을 검사했다. 운영 lake를 읽는 T127/T93 통합 시험을 수행한 것으로 쓰지 않는다.
- `cargo clippy --locked --offline --release -p crypto-runtime --lib --test kernel_reuse --test kernel_stage -- -D warnings`: 최종 exit 0. kernel_stage 통합 시험은 컴파일 검사이며 실행 증거가 아니다.
- stdlib `test_r07a_runner.py`: fake executable/소유 scratch로 child 실패 전파·summary 무검증 건너뛰기 방지·미등록 row 사전 거부 3 passed. 실제 grid/replay 프로세스를 운영 데이터에 실행하지 않았다.
- Git Bash `bash -n scripts/research/r07a_grid_run.sh`: PASS. `safety_invariant_check.py`: PASS. 이 Python 스캐너는 Rust 안전의 전수 증거가 아니며 위 fresh Rust 검사와 구분한다.
- cryptoplan 생성 및 `--check`: exit 0, parse_failures/evidence_missing/state_mismatch 모두 0. 5장 갱신, 기존 70% 유지. bigpicture 147,790자(120,000자 상한 초과) 경고는 기존 OWN-B에 남았고 내용을 삭제하지 않았다. 브라우저 시각 검수 미실행. `git diff --check`: exit 0.

초기 integration fixture는 seeded holdout/유효한 대문자 ID/macro calendar 계약이 빠져 실패했다. fixture를 유효한 입력으로 수정했고 제품 계약을 완화하지 않았다. clippy의 owned 비교 및 fixture `expect()` 지적을 수정한 뒤 통과했다. rustfmt stdin의 CRLF/UTF-8 처리 실패는 파일을 쓰지 않았으며, 정상화 후 변경한 Rust 파일만 포맷했다. 전체 cargo fmt/형식 재작성은 하지 않았다.

## 남은 사항과 상태

I39 = ⬜ → 🟡. 코드 보완과 유한 격리 검증을 기록하며 전체 플랫폼 인수 완료를 선언하지 않는다. 70% 역사 체크포인트·M1/holdout 판정은 유지한다.

1. 기존 v8 golden/운영 결과는 재동결하지 않았다. v9에 맞는 정식 golden 갱신·debug/release·병렬 대조 및 상주 성능/자원 예산은 미실행이다. 유한 fixture를 장기 성능/경제성 입증으로 쓰지 않는다.
2. source identity는 전체 venue seal을 써 해당 창과 무관한 새 입력도 cache를 무효화할 수 있다. 올바른 입력으로 오인하는 재사용을 먼저 차단한 보수적 범위다. 작은 control artifact/identity 대조 비용만 추가했고 장기 throughput 개선 수치는 측정하지 않았다.
3. 전체 패키지의 국면/시나리오/entry/management IR와 실제 소비, 명시 registry/활성/immutable pin, revision·full checkpoint, resident IO·authority·storage, desk 명령, 참조 A/B 교체·failure matrix·soak는 계속 열린 계획이다. 다음 주 구현은 I40 계약/IR.
4. 결과 봉인 포맷은 마지막 summary 가정을 허용하지 않는다. 기존 kernel_stage 시험을 schema 기반으로 맞췄으며 확인한 JSONL 소비자는 schema별 파싱을 사용한다. 확인 범위를 넘어 모든 외부 소비자의 호환을 주장하지 않는다.
5. 연구 진단 TTL/revision/join·분류 CLI 배열/동시성·정산 모형 한계는 별도 열린 범위이며 이번 I39 수정으로 해결됐다고 쓰지 않는다.

Rollback: 이번 변경 부분을 선행 미커밋 변경과 구분해 복원한다. v9 산출물은 구 결과와 혼합하지 않으며 증거를 삭제하지 않는다. 이미 실행한 원장 변경/운영 배포는 없다.

## 작업 재료 정리

승인된 OWN-F `cargo clean --profile dev`로 기존 debug/증분 캐시를 정리했다(명령 보고 6.2GiB; 사전 실측 debug 6,614,518,899B). 별도 target/venv/worktree를 만들지 않았다. release 공유 target을 유지했다. TempDir 및 runner 소유 scratch는 시험 종료 시 정리했고 `.scratch_i39`는 남아 있지 않다(시험 scratch 용량은 별도 합산하지 않았다). 사용자 운영 데이터/다른 세션 자료는 삭제하지 않았다. 2026-10-01 04:38:20 KST 호스트 실측: target 6,369,666,295B(6.37GB), 7,200파일, Z11 8GB 미만. 운영 가동 상태의 새 실측이 아니다.
