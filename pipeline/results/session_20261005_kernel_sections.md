# 2026-10-05 — 불변 원본 결합과 전체 Kernel owner 재구성

## 결과와 확인 범위

기존 개별 owner snapshot을 같은 완료 cut의 KernelStateSections로 조립하고, 신뢰된 메모리 capture에서 새 Kernel을 구성하는 경로를 추가했다. 원본 이력·context·정책이 다른 복원은 거부한다. 새 커널의 후속 native 판단과 원장 hash는 기존 연속 실행과 일치했다. 작업 트리 반영이며 파일에서 시작하는 운영 cold boot, durable suffix 복구나 경제성 인수는 아니다.

- borrowed MapReplay는 원래 timeline의 소비 batch 수·last_applied·unscaled와 ZoneBook/held 상태를 복원한다. 신뢰된 원본에서 ATR/timeline을 다시 구성하지만 과거 zone 판단 공식을 재실행하지 않는다.
- borrowed 이력은 미래 봉을 적재할 수 있으므로 held/reaction 커서는 전체 길이가 아닌 해당 producer cut까지 닫힌 prefix로 검사한다. held facts가 이미 도달한 batch를 생략하면 거부한다. held가 해제된 memo는 더 이른 producer cut을 정상적으로 보존할 수 있다. streaming의 닫힌 입력 계약은 유지된다.
- BarAggregator의 실제 미마감 M1·pending/materialized/sealed 상태, 보존 봉·미수집 구간·기간/정책, ContextSeries의 trade/funding/positioning/청산지도, macro/text/options/cross-venue의 실제 행·coverage·입력 순서·미래 행을 결합한다. 큰 벡터는 1,024행 단위 borrowed/projection으로 해시하며 Kernel 생성 시 식별값을 보존한다. cached artifact digest만 믿고 실제 행 검사를 생략하지 않는다.
- COT/OI aggregate에서 loader가 버린 원본 메타데이터는 기존 source commitment를 결합하고, 현재 보존된 semantic rows도 다시 해시한다. 폐기된 원본을 재구성했다는 의미는 아니며 외부 artifact 인증은 남는다.
- config는 engine/run/config, 실제 policy/spec/MMR/recipe/injection과 registry 원본 binding을 대조한다. 작은 비직렬화 정책은 기존 kernel_identity와 같은 derived Debug 표현을 engine/schema에 묶으며, 관측 float은 기존 exact bits 계약을 사용한다.
- CapturedKernelState는 임의 Deserialize/외부 생성자를 제공하지 않는다. 새로운 sinkless Kernel에서 decision/ledger/books/input/auxiliary/history를 검증한 뒤 성공한 객체만 반환한다. 오류는 비공개 후보를 버리며 원본 커널·원장을 변경하지 않는다.
- 원장 전체 검증과 지정 physical checkpoint row를 통해 chain/회계 fence/cut을 확인한다. pointer 뒤의 실제 durable suffix는 anchor에 혼합하지 않는다. 현재 테스트의 파일은 기존 summary anchor이고 전체 상태는 메모리 handle이다. 이 차이를 durable 전체 파일 인증으로 포장하지 않는다.
- capture API는 사용하는 campaign export 제약만 받는다. owner import budget은 restore에 전달한다. 큰 history enum은 Box로 보관하며 동일한 wire 구조를 유지한다.

## 실행한 검증

기존 rust/target 하나, Cargo locked/offline/jobs=1과 테스트 단일 스레드를 사용했다. 임시 경로는 pipeline/scratch/major_structure_20261005였다.

- aggregator_identity: 2 passed. 아직 마감된 상위 봉이 없어도 M1 입력 차이·수정/결측·emission·seal이 원본 식별값에 반영된다.
- context_snapshot_identity: 3 passed. 1,024행 경계와 u64 식별자, coverage·물리 순서·미래 행, cached digest가 같아도 바뀐 실제 행, loaded private context·fallback metadata를 확인했다.
- borrowed_history_snapshot: 4 passed. 원래 timeline/held/clear 및 JSON 왕복 뒤 후속 facts 일치, 원본 미래 봉·unread 변경 거부, future held/reaction cursor와 allocation 손상 거부.
- kernel_state_sections: 1 passed. seed 30분 이후 결측을 포함한 native cut을 새 owned Kernel로 가져왔다. 다른 실제 risk 설정(같은 config_hash), 미마감 M1 seed, 미래 context coverage, 잘못된 physical checkpoint seq를 거부했다. 이후 350분의 실제 전이/hash·최종 상태가 일치했다.
- kernel_first_trade: 1 passed, 142.72 s (debug/shared host 관측). BTC/ETH 6,200봉의 실제 SCOUT 체결·CONFIRMATION 대기 cut에서 capture했다. 원본 실행을 끝내고 해당 Kernel을 해제한 뒤 새 Kernel을 구성하여, 패키지 교체·핀 유지·공통 보호/청산을 포함한 후속 1,399개 판단의 chain을 매 cut 비교했다. 최종 DecisionSummary도 일치하고 기존 거래/원장 검증을 보존했다.
- owned_history_snapshot: 1 passed; producer_stream_snapshot: 8 passed. 기간 중간 seed·대기 순서·결측·ATR/수정/만료·scope/용량·실패 latch의 기존 계약을 확인했다.
- arch_deps 18 passed, arch_kernel_purity 15 passed.
- crypto-data/crypto-map lib 및 crypto-runtime live-feature lib + 7개 관련 test target clippy -D warnings 최종 PASS.
- 27 production paths 수동 safety check PASS(무관한 env-key lint 제외), 소유 Rust 32개 formatting/check와 scoped whitespace check PASS.

발견/수정: borrowed 검증이 전체 선적재 길이를 사용해 정상 held/reaction cursor를 거부하던 문제를 실제 실패로 확인하고 closed prefix로 수정했다. 초기 test compile의 정수 타입/chain field 접근도 수정했다. 정적 검사에서는 큰 history enum 배치와 fixture의 Default 후 재할당을 정리했다. 테스트를 통과시키기 위해 매매·시점 계약을 낮추지 않았다.

첫 긴 복원은 시험의 2,000,000-entry 한도를 넘어서 거부됐다. 실제 capture는 BTC 8,721,033 / ETH 8,721,031 중첩 항목이었다. 1,120일 준비 이력을 보존하는 이 합성 fixture의 import budget을 이미 메모리에 있는 capture의 측정 합계 17,442,064로 정했다. 이는 운영 한도 변경이나 메모리/저장 성능 인수가 아니다. 작은 budget의 실제 거부는 별도 corruption/bounds 사례로 유지했다.

## 남은 작업

현행 recovery.rs는 여전히 summary checkpoint를 검증하고 genesis Tape부터 재생한다. 다음 연결은 인증된 전체 파일의 bounded codec/Arrow IPC·zstd, 원래 Tape 위치, 지정 checkpoint 뒤 durable rows와 정확히 한 번 효과를 대사하는 suffix sink, 확인 후 writer 인계다. 상주 CLI/authority 및 실제 desk 연결은 그 뒤의 열린 작업이다.

기존 crypto-store는 Arrow IPC compression·Parquet ZSTD·SHA256과 incremental hashing/fsync 도구를 이미 가진다. 새 의존성 없이 해당 계층을 재사용할 수 있다. retention/durable의 HashingReader/Writer, lake의 bounded batch 작성, archive의 IPC 종료/trailing bytes 검사, TapeReader::open_after가 확인된 재사용 지점이다. 현재 LedgerReplaySink::new는 genesis부터 시작하므로 checkpoint chain에서 시작하는 별도 조립이 필요하다. ARCH의 checkpoint 8MB는 초과 경보 기준이며 이를 임의의 작업 중단선으로 바꾸지 않는다. 전체 state DTO는 현재 clone되므로 운영 압축/메모리 인수는 별도다.

## 정리와 작업 경계

운영 봇·collector·live-store replay 기동, 실주문/서명/계좌 연결, kill 해제, 의존성 설치, commit/push를 하지 않았다. 기존 미커밋·스테이징 변경을 보존했다.

재사용 rust/target과 50,384-byte package baseline을 유지했다. 정상 종료한 이번 테스트의 임시 SQLite는 남지 않았다. 기존에 자동 검토가 삭제를 거부한 네 scratch 폴더는 재시도하지 않았다. 이번 명시 삭제/확보 용량은 0 bytes다. 별도 build target이나 운영 데이터 전체 사본을 만들지 않았다. 2026-10-05 23:33:08 KST 관측 C: free 264,701,956,096 bytes.

## 변경 파일

- rust/crypto-data/src/bars/snapshot.rs
- rust/crypto-map/src/producers/mod.rs
- rust/crypto-map/src/producers/replay.rs
- rust/crypto-map/src/producers/replay/snapshot.rs
- rust/crypto-map/src/producers/cluster/snapshot.rs
- rust/crypto-runtime/src/replay/context/mod.rs
- rust/crypto-runtime/src/replay/context/immutable_identity.rs
- rust/crypto-runtime/src/replay/context/macro_ctx.rs
- rust/crypto-runtime/src/replay/context/text_ctx.rs
- rust/crypto-runtime/src/replay/context/options_ctx.rs
- rust/crypto-runtime/src/replay/context/cross_venue_ctx.rs
- rust/crypto-runtime/src/replay/context/cot_ctx.rs
- rust/crypto-runtime/src/replay/context/oi_aggregate_ctx.rs
- rust/crypto-runtime/src/dump/book.rs
- rust/crypto-runtime/src/dump/facts.rs
- rust/crypto-runtime/src/dump/facts/snapshot.rs
- rust/crypto-runtime/src/replay/driver.rs
- rust/crypto-runtime/src/replay/driver/snapshot_identity.rs
- rust/crypto-runtime/src/replay/driver/history.rs
- rust/crypto-runtime/src/replay/driver/history/snapshot.rs
- rust/crypto-runtime/src/replay/driver/history/borrowed_snapshot.rs
- rust/crypto-runtime/src/replay/driver/borrowed_history_snapshot.rs
- rust/crypto-runtime/src/kernel/mod.rs
- rust/crypto-runtime/src/kernel/snapshot.rs
- rust/crypto-runtime/src/kernel/snapshot/binding.rs
- rust/crypto-runtime/src/kernel/snapshot/restore.rs
- rust/crypto-runtime/src/recovery.rs

- rust/crypto-runtime/tests/aggregator_identity.rs
- rust/crypto-runtime/tests/borrowed_history_snapshot.rs
- rust/crypto-runtime/tests/context_snapshot_identity.rs
- rust/crypto-runtime/tests/kernel_state_sections.rs
- rust/crypto-runtime/tests/kernel_first_trade.rs

진행 문서: PLAN.md, ARCHITECTURE.md §6-4, plan/scenario_first_v3.md I44. 작업원장은 기존 crypto.jsonl에 in_progress로 추가한다.

