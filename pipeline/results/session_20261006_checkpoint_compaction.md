# I44 checkpoint lineage 압축과 실제 Tape 완료 위치

- 작업일: 2026-10-06 KST
- 상태: I44 진행 중. 상주 부팅·재개·Desk 인수는 열려 있다.
- 목적: 기존 native 판단 상태를 손실 없이 보존하면서 반복 lineage 저장을 줄이고, 단일 TapeWriter의 실제 내구성 확인 결과를 판단 완료 위치와 연결한다.
- 이전 full-file 근거: [checkpoint artifact](session_20261006_checkpoint_artifact.md).

## 결과와 적용 범위

지도 revision의 touch/reaction/member-reaction 이력은 직전 revision과 동일한 prefix 길이 및 변경 tail만 저장하도록 checkpoint DTO를 바꿨다. native 매매 상태의 표현과 판단 규칙은 유지했다. prefix는 native 배열에서 먼저 비교하므로 전체 DTO를 반복 할당하지 않으며, 복원은 native prefix를 복제한 뒤 tail을 해석한다. 축소·재정렬·중간 수정·해산 상태와 정확한 float bits를 보존한다.

중첩 lineage encoding은 명시적 v2다. 누락·지원하지 않는 encoding과 이전 확장 길이를 벗어난 prefix를 거부한다. 용량 검사는 작은 wire tail이 아니라 모든 revision을 복원할 때 필요한 전체 native entry를 합산한다. 상위 snapshot 이름의 v1은 유지하지만 예전 encoding 없는 lineage를 묵시적으로 변환하지 않는다. 운영 파일 호환성/이관 인수로 해석하지 않는다.

Tape prefix의 소유권을 crypto-store의 단일 TapeWriter로 모았다. 기존 prefix/row/chain hash wire를 그대로 사용하며, capture와 decision 전체 행을 포함한 prefix를 실제 TapeReceipt로 반환한다. reopen의 기존 reader scan에서 prefix를 재구성한다. 미래 append용 max_record_bytes 정책은 과거 정상 행에 소급 적용하지 않는다.

writer는 내구성 쓰기 성공 후에만 prefix를 갱신한다. 부분/불확실 쓰기 또는 segment 마감 실패 뒤에는 reopen 전까지 정상 prefix 조회와 추가 append를 거부한다. 입력 검증이나 공간 사전 검사 실패는 쓰기 여부가 불확실한 경우와 구분한다.

RecorderCore는 실제 enriched cut receipt를 검증하고 Kernel 성공 후 완료 위치를 공개한다. DecisionSession은 입력 commit까지 성공한 뒤 해당 위치를 공개한다. 관찰 중 실제 bar correction 실패도 즉시 core/session 실패 latch로 전달하여, 마지막 정상 cut의 위치를 새로운 checkpoint 가능 상태로 오인하지 못하게 했다. 모든 transport/rollup 상태를 통합한 health 체계를 구현한 것은 아니다.

## 같은 rich fixture의 full-file 검증

kernel_first_trade fixture 자체는 이번 작업에서 수정하지 않았다. 1,120일 BTC/ETH history와 원래 6,200봉 조건에서 SCOUT+CONFIRMATION 상태를 파일로 저장했다. captured DTO와 원래 Kernel을 해제한 뒤 파일을 인증·복원하고, 이후 1,399개 cut의 hash와 최종 native 상태 및 기존 lifecycle/원장 계약을 확인했다.

| 관측 | 이전 파일 | 이번 파일 |
|---|---:|---:|
| 전체 파일 | 439,141,232 bytes | 396,603,648 bytes |
| 쓰기 | 93.6108719 s | 82.5549402 s |
| 인증·읽기 | 178.3207944 s | 158.1497455 s |
| 시험 전체 | 430.28 s | 396.95 s |

전체 파일은 42,537,584 bytes, 9.6865% 감소했다. native 확장 entry는 BTC 8,721,033 / ETH 8,721,031로 유지했다. 위 시간은 debug/shared host의 순차 실행 관측이다. 통제된 성능 비교나 상주 runtime 자원 인수, 메모리 개선 증거로 사용하지 않는다. 8 MB checkpoint 경고선을 통과 기준으로 낮추거나 실제 상태를 버리지 않았다.

## 실행한 검증

모두 기존 rust/target, --manifest-path rust/Cargo.toml --locked --offline -j1을 사용했다. runtime 시험은 --test-threads=1로 실행했다.

- crypto-map lineage unit: 4 통과. exact bits, append/중간 변경/축소/해산, member identity/재정렬, encoding/prefix 오류, 전체 확장 allocation 합산.
- borrowed_history_snapshot: 4 통과; producer_stream_snapshot: 8 통과.
- kernel_state_sections: 1 통과. 작은 full-file 50,880 bytes 유지.
- crypto-store tape: 최종 8 통과. mixed capture/decision/reopen prefix와 역사적 행에 대한 미래 정책 비소급 포함.
- crypto-store writer failure unit: 1 통과. 실제 마감된 Arrow stream에 대한 쓰기 오류 뒤 prefix/empty append/retry 거부 및 reopen 복원.
- arch_deps: 18 통과; arch_kernel_purity: 15 통과.
- kernel_checkpoint_recovery: 1 통과; positioned_decision_tape: 5 통과.
- live_book_kernel: 최종 2 통과; live_decision_session: 최종 11 통과. 마지막 observer 수정 뒤 재실행했으며 실제 correction 직후 이전 완료 위치 거부, 재시도 추가 쓰기 없음, 원래 Kernel hash/summary 보존을 확인했다.
- kernel_first_trade: 1 통과, 396.95 s. 위 rich fixture의 실제 full-file 복원 결과.
- clippy -D warnings: crypto-map/crypto-store lib, crypto-runtime live lib와 live_book_kernel/live_decision_session/positioned_decision_tape, crypto-store tape test target 통과. writer의 초기 collapsible_if 지적은 동작 변경 없이 수정 후 재실행했다.
- safety_invariant_check.py: 변경한 production 15경로 통과.
- 소유 Rust 20파일 rustfmt --check 및 해당 파일/현재 문서의 git diff --check 통과.

실행하지 않은 test target이나 운영 실행은 인수로 기록하지 않는다. Rust production 경로의 수동 safety 검사이며 Python 환경/의존성 변경은 없었다.

## 변경 파일

Production:

- rust/crypto-map/src/producers/snapshot/lineage.rs
- rust/crypto-map/src/producers/snapshot/lineage/prefix.rs
- rust/crypto-store/src/tape/{mod.rs,prefix.rs,reader.rs,writer.rs}
- rust/crypto-runtime/src/decision_tape.rs
- rust/crypto-runtime/src/decision_tape/{positioned.rs,positioned/stream.rs}
- rust/crypto-runtime/src/live/recorder/{core.rs,decision.rs,decision_sink.rs,session.rs,sink.rs,start.rs}

Tests:

- rust/crypto-map/src/producers/snapshot/lineage/tests.rs
- rust/crypto-store/src/tape/writer/failure_tests.rs
- rust/crypto-store/tests/tape.rs
- rust/crypto-runtime/tests/{live_book_kernel.rs,live_decision_session.rs}

현재 진행 문서: PLAN.md, ARCHITECTURE.md, plan/scenario_first_v3.md. 기존 결과와 캐시 보존 지침을 유지하며 현재 I44 상태 문단을 갱신했다.

## 정리와 남은 연결

시험 소유 TempDir는 정상 종료 시 자동 정리됐다. rich fixture의 i43f_first_6D9U7q 폴더가 사라졌음을 확인했으며 그 안 full-file의 측정 크기는 396,603,648 bytes였다. 폴더 전체 크기와 공유 디스크의 순 확보량은 별도 측정하지 않아 수치로 주장하지 않는다. 수동 삭제는 0 bytes다.

기존 정리 거절 대상 crypto_i43_gate_pzLp1v / crypto_i43_gate_xR7fEd / crypto_i43_net_BLslVc / crypto_i43_net_py2fTl 및 existing_packages.json(50,384 bytes)은 보존했다. 공유 rust/target 등 곧 재사용할 빌드 캐시를 상한 수치만 맞추기 위해 삭제하지 않았다. 2026-10-06 00:54:54 KST 관측 C: 여유는 261,469,351,936 bytes다.

record --run의 현재 production 경로는 capture-only다. stable resident RunKey/genesis, 원래 seed/context/registry/source pin, checked session resume와 누적 완료 수, pending WAL/단일 writer authority, archived prefix 증명, 실제 Desk 및 상주 자원 인수가 남는다. 미래 전체 Tape hash를 요구하는 offline ReplayRunKey를 무리하게 재사용하거나, 미래 봉이 들어간 offline history book을 resident seed로 주입하지 않는다.

현재 구현·격리 검증과 운영 가동/수익성은 구분한다. 봇/collector/replay runner 기동, kill 해제, 주문 endpoint, 계좌/비밀 설정, 의존성 설치, commit/push는 수행하지 않았다.

