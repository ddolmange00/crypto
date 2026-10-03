# 2026-10-02 I43 — 종료 native 원본의 복구 상태 조립·공통 소비

## 2026-10-02 15:10 KST 부분 인수

종료 native 원본을 보존된 캠페인의 복구 상태로 조립하고, 기존 정규 Kernel이 추가 체결을 정확히 한 번 기장하는 경로를 구현·격리 인수했다. 자동 full-state 복구·상주 source 전달·closed/orphan 재고 보호·기정산 funding correction은 미완이다. 전체 목표는 ② 환경/실제 desk→같은 커널① 연구→여러③이며 I43/②와 goal을 완료로 표시하지 않는다.

최종 source/card/view 검사 후22961/89090d exit0(build3m43s): arch_kernel_purity15·terminal_order_source8 통과. source 시험은 일반·older pinned·kill·optional frozen·actual writer failure5사례 및 음성12형을 포함한다. 앞서 보강6target24494/1186e0 exit0(build1m32s)에서 arch_deps18·arch_kernel_purity15·kernel_funding_source7·native_fill_booking1(기존16사례)·strategy_registry6·terminal_order_source8 통과. 최종 card/view 변경 뒤 동작은 관련2target으로 확인했고 최종 clippy는6target 전체를 확인했다. 시험 수를 전체 실행 환경 완료 근거로 쓰지 않는다.

최종 `cargo clippy --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime --lib --test terminal_order_source --test native_fill_booking --test arch_kernel_purity --test arch_deps --test kernel_funding_source --test strategy_registry -- -D warnings`는35c3ad exit0(5.38s). production2경로 `safety_invariant_check.py --skip-env-keys --paths …`는02f6a8 exit0 PASS(환경키 lint만 제외, mandatory kill wiring 포함), 소유Rust5경로 rustfmt check는a832a6 exit0. CLI fresh build b53b1b exit0(0.34s) 후 `bundle compile --root strategies`는62unchanged, `bundle verify --root strategies`는62match/exit0. A/B186파일 크기·SHA256은 직전 인수 및 이번 compile 전후 변경0. 현재 정상 결정 경로/IR 형식은 유지하므로 v39/0.31.0 자산을 새 버전으로 다시 만들지 않았다.

2026-10-02 15:10:04 +09:00 실측: 이번 소유 `crypto_i43_terminal_*` TempDir 잔여0, C 여유321847685120B·공유 rust/target7114756582B. fixture TempDir는 수명 종료 때 정리됐으며 별도 빌드/worktree/download/운영 데이터 사본 생성0. 직접 삭제0B·회수 용량 미측정(0B 보고), 다른 작업자의 임시물/빌드/데이터는 정리하지 않았다. 최종 계획/상태/구조 정합과 기존HTML 재생성·check는 아래 마감 기록에 남긴다.

## 구현·검증 과정

후속6target24494/1186e0 exit0(build1m32s): arch_deps18·arch_kernel_purity15·kernel_funding_source7·native_fill_booking1(기존16사례)·strategy_registry6·terminal_order_source8 통과. 첫84237은 fixture에서 LedgerRow.payload(String)를 Value처럼 접근한 컴파일 오류로 종료했다. payload_value로 정정했고 생산 보호/회계 계약을 완화하지 않았다. 새 실제 소비 시험은 보통·older pinned·kill·optional frozen·실제 writer failure5사례다. 성공은 추가 native5의 실제 기장/비용·최초 release/pin 보존/회계·Protected·SQL chain, 실패는 확정 원장 head 유지와 미확정 누적 기장/consumption cursor 불변·hard failure latch를 확인한다. 최신 archive no-op/stale 거부와 다음 step 추가 기장0을 포함한다.

실제 future capture와 확정되지 않은 knowledge barrier를 음성 fixture에 추가한75734/732e2c exit0(build59.03s)이다. 이후 source와 현재 card/view 소유를 명시 대조하여 다른 카드의 FillFact로 전달되는 것을 막았으며 card/view 음성12형 및 actual2target22961/89090d를 인수했다. 최종 source를 이 시점에 고정하고 위 clippy/마감을 수행했다.

목표=② 전체 패키지 paper-shadow 실행 환경/실제 desk→동일 커널① 연구→여러③. 직전 turn은 계획 정본 갱신 및 v39 종료 원본 보존/CAS/hash·실제 회귀 인수로 authoritative progress였다. 현재는 보존된 원본을 복구 상태에서 기존 native 소비로 넘기는 연결이다. 전체 I43/② 목표는 미완이며 축소하지 않는다.

읽은 경계=terminal source/checked native snapshot→native_fills의 active prefix→booking/해제 예약 정산→protection→state/Kernel.restore_state, replay Tape identity/genesis recovery, 기존 원장 reader/writer. 원본에는 같은 실행의 RunKey가 들어 있고 RunKey는 Tape hash를 포함한다. 이를 같은 실행의 시장 입력으로 재투입하면 신원 자기참조가 생기므로 새로운 raw receipt ingress/시장 stream/두 번째 executor를 만들지 않았다. 현재 genesis 복구를 full-state 복구로 바꾸어 읽지 않는다.

새 `kernel/terminal_source/restore.rs`는 원래 native prefix를 보존한 추가 receipt만 기존 `record_late_fill`로 대조한다. intent/kill epoch/정책·queue/arm·bar cursor 등 producer 상태 변경 또는 order reopening은 거부한다. run/knowledge boundary, 원래 campaign/ledger/budget owner·symbol/side/STF·full pin·기하/R0, 최초 release와 현재 settlement, 누적 layer quantity/risk/notional/last fill을 대조한다. 같은 원본의 최신 cumulative 상태에 맞는 committed archive를 요구하며 소비 cursor를 추측하지 않는다.

`DecisionState.restore_terminal_native_order`는 확인된 복구 상태의 barrier와 knowledge 시각을 일치시키고, 충돌 없는 terminal order의 미소비 native prefix만 조립한다. 현금/예약/보호를 여기서 변경하지 않고 다음 정규 Kernel step의 기존 `book_pending_native_fills`→booking/해제 grant 정산으로 소비한다. suffix 없는 최신 원본은 no-op, stale source·closed/orphan·campaign-close source는 명시 거부다. 원래 살아 있는 campaign 상태를 필요로 하며 원본 보존을 checkpoint로 쓰거나 전략/예약을 재개하지 않는다.

최초 checke1dbd6은 EpisodeGeom의 PartialEq 부재로 실패했다. 계약의 정준 geometry digest를 비교하여 해결했고 checkc33df0 exit0(3.87s). actual source target69637/13f803 exit0(build3m35s): 기존6+새2시험 통과. 새 실제 원장 source→복구 상태 조립→정규 Kernel은3+5를8로 기장하고 current source/ledger chain·최초 release/pin·회계 항등식과 최신 archive no-op/stale 거부·다음 step 신규 체결0을 확인했다. producer/prefix/owner/run/future/closed/orphan/conflict8형에서 시작하여 최종12형으로 보강했다. 이후 확정 barrier guard와 pinned/kill/frozen/writer-failure5사례를 추가한84237은 fixture 컴파일 오류87444f exit1로 종료했고, 수정 뒤24494 및 최종22961을 수거했다. 실패 기록과 후속 결과를 대체하지 않는다.

범위 한계=복구 상태 조립 API와 실제 Kernel fixture 인수다. 현재 `recover_kernel`의 genesis 재생에 새 원본 전달을 자동 배선하거나 full-state/suffix·상주 전달을 인수한 것은 아니다. closed/orphan의 실제 재고 보호전용 상태/회계·기정산 funding correction/원본 자체의 영속 전달/단일 확정 인계는 C/D/E 및 I44에서 이어간다. PACKAGE_PROGRAMS_UNBOUND·기정산 이전 native/protection guard 유지. 주문/market 입력에 새 원본을 넣지 않아 현재 정규 실행 의미와 v39/.31 불변 IR 자산은 유지한다.

변경=runtime `kernel/terminal_source/mod.rs`·새 `restore.rs`, `tests/terminal_order_source.rs`·`tests/terminal_order_source/fixture.rs`·새 `restore.rs`, 이 세션 및 기존 PLAN/상세plan/STATUS/ARCHITECTURE와 파생HTML. 기존 미커밋 변경 보존. 기동/중지·킬·비밀·설치/의존·운영 데이터·FINAL·commit/push 변경0. 테스트는 synthetic source/기존 격리 ledger만 사용하며 운영 lake/store를 읽지 않는다. shared rust/target 하나만 사용하고 source prefix 검증에 전체 원장을 매 틱 순회하거나 운영 데이터를 복사하지 않는다.

## 문서 마감

PLAN의 I43/최신 커서, 상세plan §1-14-7의11단위·즉시 실행 인계, STATUS, ARCHITECTURE §6-1의 restore API 계약을 같은 부분 인수 범위로 맞췄다. 기존 `scripts/viz/build_cryptoplan.py`와 `--check`는exit0, parse_failures/evidence_missing/state_mismatch 모두0. 기존 bigpicture147792자/상한120000자 초과는 유지되며 OWN-B 정리 대상이다. 화면의 기존70%는 과거 플랫폼 체크포인트 값이며 새 전체②/①/③ 완료율로 사용하지 않는다. 실제 브라우저 QA는 실행하지 않았다. 소유 범위 git diff --check exit0(CRLF 안내만 출력), untracked 소유 파일은 별도 공백/UTF-8 읽기를 확인한다.
