# 2026-10-05 — 상주 입력을 위한 소유 이력과 증분 지도

## 결과와 확인 범위

상주 Kernel 연결을 막던 고정 `&BarBook`/고정 범위 producer replay 경계를 보완했다. `Kernel::create_owned`는 seed 봉 이력을 소유하고 이후 들어온 확정 M1으로 같은 봉 집계기·지도 생산자·시나리오·관리 경로를 진행한다. 별도 전략 executor나 매매 판단 수식을 만들지 않았다.

기본 최소 이력 기준을 낮추지 않은 371일 BTC seed와 이후 32시간 M1 입력에서, 기존 전체 history borrowed Kernel과 새 seed+증분 Kernel의 매 step 전이·hash 및 최종 summary가 일치했다. 새 H1/H4 마감의 비어 있지 않은 실제 지도와 LevelEvent도 요구했다. 지도 주입을 사용하지 않은 격리 합성 입력 시험이며 실제 상주 가동·CORE5 실수신·수익성 증거가 아니다.

I34-b와 전체 목표는 진행 중이다. `record --run`은 여전히 capture-only다. 실제 caller·barrier·seed/full-state 복구·장기 이력 재구성·context/authority·R9·desk는 남는다. 이번 작업은 봇/collector/상주 런타임을 기동하지 않았다.

## 구현

| 소유 경계 | 변경 파일 | 동작 |
|---|---|---|
| 증분 producer | `rust/crypto-map/src/producers/stream.rs`, `stream/{series,timeline}.rs`, `producers/mod.rs` | caller가 정한 bar/zone/revision/member 한계 안에서 TF 이력·ATR 상태·ZoneBook 유지. 새 마감만 추가하고 calendar/naked-POC 만료를 빈 cut에서도 처리 |
| 기존 계산 공유 | `crypto-map/src/atr.rs`, `producers/{series,pivots,period_levels,volume,naked_poc}.rs` | batch와 증분이 동일 Wilder recurrence·pivot 확인·period/profile 수식을 사용. metadata view는 기존 벡터를 빌림. naked-POC 방문 판정은 기존 raw float 범위를 유지 |
| 이력 소유 | `rust/crypto-runtime/src/replay/driver/history.rs`, `driver.rs`, `driver/{changes,kernel_api,step}.rs` | borrowed replay 또는 owned seed를 같은 driver에 제공. M1→기존 BarBook materialization→MapStream snapshot을 같은 마감의 여러 lane에서 공유. append/read 실패 후 해당 owner 재사용 거부 |
| 기존 Kernel 연결 | `crypto-runtime/src/kernel/{mod,symbol}.rs`, `kernel/campaign/manage/thesis.rs` | `OwnedSymbolSource`/`Kernel::create_owned`; 초기화·판단·효과 경로 공유. thesis의 봉 borrow lifetime은 owned source에 맞게 조정 |
| seed/PIT | `crypto-runtime/src/dump/{book,facts,mod}.rs` | native M1 watermark로 아직 상위 TF에 물질화되지 않은 미래 seed도 거부. snapshot symbol/decision_at 대조. history 오류 명시 |
| 체결 페이지 무결성 | `crypto-runtime/src/live/ingest.rs` | 페이지마다 외부 cursor를 전진시키던 동작을 바꿈. 반환할 배치 전체가 성공한 경우에만 최종 cursor 반영. 후속 HTTP/decoder/ID-gap 오류·future 취소는 이전 cursor 유지 |

시험 추가 = `rust/crypto-map/tests/producers_stream.rs`, `rust/crypto-runtime/tests/kernel_stream_history.rs`, `rust/crypto-runtime/src/live/ingest/pagination_tests.rs`. 진행/구조 문서는 `PLAN.md`, `ARCHITECTURE.md` §4-1, `plan/scenario_first_v3.md` §1-14-7의 I34-b 행만 이번 증거에 맞춰 갱신했다. 지침 파일·전략 자산·engine v46을 변경하지 않았다.

MapStream은 결정 시각 역행·미래 봉·동일 구간 교정·series identity 변경을 거부한다. 새 구간의 nonzero source revision은 정상 입력으로 인정한다. 실패 후 해당 instance는 latch하고 소유 파생 RAM을 해제한다. caller가 들고 있던 이전 불변 `PitFacts`는 변하지 않는다. 이는 시장 원본이나 거래 증거 삭제가 아니다. history owner의 BarBook은 별도 소유이며 실패한 owner 전체를 재구성해야 한다.

aggTrades 수정은 poll 함수의 반환 배치와 cursor의 원자성이다. 최초 cursor가 없는 bootstrap에서 실패한 뒤 다음 조회의 시작 window를 고정하는 일, 프로세스 간 durable cursor·소비/정비 연결까지 완료한 것으로 주장하지 않는다.

## 실행한 검증

기존 `rust/target` 한 곳에 `--locked --offline -j 1`로 실행했다. TEMP/TMP는 기존 소유 scratch를 사용했다.

| 명령/target | 결과 | 확인 내용 |
|---|---|---|
| `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-map --test producers_stream --test producers --test producers_levels --test producers_gaps --test producers_replay --test pycompat --test members_card` | 각각 8/4/4/4/5/2/1 passed | 모든 facts/lineage/member의 누적 prefix 동치, 빈 기간/시간·gap 만료, 이전 snapshot 불변, source/revision/PIT 거부, 네 종류 상한과 거부 후 RAM 해제, 기존 Python golden/formula |
| `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --lib pagination_tests` | 4 passed | 뒤 페이지 429/transport/JSON/ID-gap 실패 후 전체 미전달 prefix 재시도, page 한계의 성공 prefix, 빈 페이지, 뒤 페이지 취소 |
| `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --test kernel_stream_history --test kernel_reuse --test kernel_first_trade --test major_kernel --test package_binding --test kernel_manage_facts --test kernel_pyramid --test live_book_kernel --test arch_deps --test arch_kernel_purity` | 각각 3/5/1/1/41/4/2/2/18/15 passed | owned/borrowed 실제 Kernel 일치·미래 seed·실패 latch, 캐시/핀, 정상 신규 거래·교체·원장, 신규 BTC 롱/ETH 숏 패키지, 관리/불타기·kill, Tape→Kernel, 구조/순수성 |
| `cargo clippy --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-map --test producers_stream --test producers --test producers_levels --test producers_gaps --test producers_replay --test pycompat --test members_card -p crypto-runtime --features live --lib --test kernel_stream_history --test kernel_reuse --test kernel_first_trade --test major_kernel --test package_binding --test kernel_manage_facts --test kernel_pyramid --test live_book_kernel -- -D warnings` | exit 0 | 생산 코드·새 lib 시험·선택 회귀의 lint |
| clippy 보완 후 `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-map --test producers_stream --test producers_levels --test producers_gaps --test producers_replay -p crypto-runtime --features live --test kernel_stream_history -p crypto-shadow --test no_private_capability` | 각각 8/4/4/5/3/7 passed | 최종 구조체 반환형·latch 시험 Result 전파 변경 뒤 영향 경로 재확인, 작업 트리 private endpoint/서명 금지 가드 |
| 생산 변경 22경로 `safety_invariant_check.py --skip-env-keys --paths ...` | PASS | 환경 비밀 파일을 읽지 않은 수동 안전 검사 |
| 생산/시험 25 Rust 경로 `rustfmt --check` | exit 0 | 최종 코드 형식 |
| 선택 생산/시험/문서 경로 `git diff --check` | exit 0 | 공백 검사, CRLF 변환 안내는 내용 오류 아님 |

Kernel latch 회귀는 first barrier의 유효한 봉투를 실제 history driver까지 전달하여 seed-cut 위반의 `DumpError::History`를 요구한다. 이후 정상 +1분 입력이 fresh Kernel에서는 성공하고 실패한 Kernel에서는 계속 거부되며 summary/hash가 전진하지 않는지 비교한다. Kernel preflight 실패만으로 이력 latch를 검증한 것으로 처리하지 않았다.

중간 cargo check의 필드/borrow lifetime 오류 3개는 owned history 접근·반환 lifetime·outcome borrow 범위로 고쳤다. clippy의 복합 반환 tuple 지적은 의미 있는 `NakedObservation` 구조체로 고쳤고 lint 예외는 추가하지 않았다. 최종 선택 회귀에서 MSVC `.lib/.exp` 생성 메시지는 Rust linker warning으로 출력됐지만 명령은 성공했다.

gpt-6.1-sol은 기존 계산의 delta helper, 페이지 cursor, 한정된 시험 파일을 분담했다. 읽기 전용 MapStream 검수에서 상한 거부 후 초과 tentative state 잔류를 확인하여 파생 상태 해제와 이전 snapshot 보존 시험으로 보완했다. 정적 검수는 실행 검증을 대체하지 않는다.

## 남은 연결

1. 기존 recorder dequeue→정상 bar/authority barrier→단일 TapeWriter→같은 owned Kernel/원장/projection 조립. 현재 source tree의 호출 API와 격리 시험을 실제 상주 caller로 표시하지 않는다.
2. seed 로더와 안정된 resident 신원, 전체 상태 복구. 현재 `recovery.rs`는 checkpoint summary 대조+genesis Tape replay이며 full-state+suffix 복구 인수가 아니다. raw capture와 exact decision cut이 섞이는 Tape의 선택/소유도 마무리해야 한다.
3. 장기 history 원점 이동·교정·상한 도달 전 명시 rebase. 현재 호출자 지정 한계와 재구성 거부는 존재하지만 자동 rebase/RSS plateau 인수는 없다. owned BarBook과 MapStream 각각의 이력 보유 비용도 실제 host 조립에서 측정한다.
4. live context/funding 갱신, operator inbox/authority, R9 개별 체결의 공개 L2 수량 의미와 대량 cut 보존. 기존 whole-cut 64KiB codec 한계를 넘는 입력은 별도 안전한 chunk/commit 계약이 필요하다.
5. 시장가 L2 깊이 소비·기존 다음 봉+slip 감축 경계와 실제 projection→surface→desk/지표 토글. 이들은 이번 이력 API 인수에 포함되지 않는다.

## 자원·정리

- 대표님 지시대로 곧 재생성할 빌드 캐시는 유지했다. 기존 문서의 8GB 계획 기준을 임의 삭제 조건으로 사용하지 않았다. 새 build 사본·worktree·다운로드 원본은 만들지 않았다.
- 2026-10-05 17:54:05 KST 실측 C: 여유 271,575,261,184 bytes, OS 가용 메모리 7,628,224 KB. 이 값은 해당 시점의 공유 호스트 여유이며 이번 작업의 확보 용량/최대 RSS 측정이 아니다.
- 최종 시험 종료 후 2026-10-05 18:02:08 KST 읽기 확인한 기존 scratch 잔여물은 `existing_packages.json` 1개 50,384 bytes이며 이번 시험 TempDir은 남지 않았다. 직전 작업에서 이 임시물 삭제가 자동 승인 검토의 `blocked by policy`로 거부됐고 상세 사유는 없었으므로 우회하지 않았다. 이번 명시 삭제로 확보한 용량은 0 bytes다.
- 운영 프로세스·kill·실주문·비밀·의존성 설치/변경·commit/push를 수행하지 않았다. 기존 사용자/다른 세션 변경을 보존했다.
