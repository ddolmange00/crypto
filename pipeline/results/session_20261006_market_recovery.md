# I44 — 인증된 Store·시장 재수집 owner 결합

2026-10-06 작업. cold recovery가 보존하던 Store buffer, native market Core, 적용된 decision 입력과 현재 publication 증거를 한 소유자에 연결했다. 실제 원본 파일을 복원한 뒤 재수집·timer를 적용할 수 있고, 미확인 체결 출력은 확인 전 보관한다. 경제 session 최종 재결합과 전체 상주 복구는 계속 진행 중이다.

변경:

- RecorderRecovery::begin_market_reconciliation은 미적용 WAL0, checkpoint+applied cut count, 현재 확인된 economic chain/tail·queue0·failure 없음, cutoff를 검사한다. 새 Store가 소유한 전체 물리 Tape의 prefix와 EOF next sequence가 cold/WAL 검증 결과와 정확히 같아야 한다. cold 검사 뒤 실제 namespace lease가 추가된 경우도 거부한다.
- 아홉 family 원래 buffer의 source/root/window/policy/receipt/게시 대사는 PreparedBufferAdoption으로 먼저 준비한다. selector의 개별 게시 정합, 원래 pending 입력의 restart, native transport restart가 모두 준비된 후 infallible assignment로 같은 fresh sink와 original Core에 결합한다. 실패한 cold owner는 소비되어 다시 cold recovery해야 한다. 기존 restore_checkpoint_buffers도 prepare/apply로 같은 구현을 사용한다.
- RecorderMarketRecovery는 원래 Core의 apply_input_observed/evaluate와 durable pending timer만 제어해서 제공한다. 원래 ingest allocator와 Tape를 사용하며 커널·Core의 mutable reference, decision append, 실행 session은 내보내지 않는다. 새 네트워크 연결이나 background loop를 시작하지 않는다. 원래 route epoch seed는 읽기 전용으로 제공하고 기존 book은 native restart 계약대로 무효화한다.
- Core/observer 오류는 실패로 고정한다. 원래 Tape failure와 Store drop counters의 변화도 이후 적용·timer·체결 확인을 거부한다. 조회 coverage 부족은 새 실제 poll 뒤 다시 확인할 수 있다. 이 경계는 economic 실행 권한이 아니다.
- 인증된 selector에 남은 미게시 MarkRow는 값·source·receipt를 유지한 원본으로 보존한다. 준비된 selector와 추가 held map의 entry/text 예산을 복제 전에 검사한다. 공개 Store record_mark는 원본 exact equality로 단 한 번만 소비한다.
- private NativeRecoverySink는 복원된 원래 Core에만 빌려준다. 따라서 native selector가 실제 정상화 입력을 처리해 선택한 Sampled→Ws/Official 또는 Ws→Official 업그레이드는 같은 slot, 원본 이상 receipt, close+원래 official window 이내 조건으로 held 권한을 한 번 소비한다. 기존 게시 원본에 대한 비교는 완화하지 않는다. 임의 공개 grant/setter나 별도 selector 구현은 추가하지 않았다.
- 첫 trade 확인 전에는 기존 게시 원본만 기존 guard에서 억제·acknowledge하고, 나머지 과거 및 새 window의 미게시 native output을 같은 bounded quarantine에 보관한다. 과거 분봉을 보관한 동안 최신 분봉이 먼저 buffer/staging되어 영구 순서 거부를 만들던 문제를 막는다. 동일 quarantine key의 다른 행·receipt, 예산 초과, history 이전 출력은 거부한다.
- trade 확인은 기존 원본 전부 일치, 새로운 ID gap0, CORE5의 실제 terminal query coverage, native timer/cursor 조건을 유지한다. 확인 뒤 전체 quarantine의 native value와 기존 buffer 순서를 먼저 검증하고 시간순으로 원래 Store buffer에 넘긴다. 이후 새 window는 일반 경로를 사용하며 미확인 역사 출력은 계속 거부한다. 조회 시각만 보고 체결 연속성을 추정하지 않는다.

실행한 검증:

- 공유 rust/target, CARGO_BUILD_JOBS=1, 기존 소유 scratch의 TEMP/TMP, --manifest-path rust/Cargo.toml --locked --offline -j1. synthetic 입력과 TempDir만 사용했다.
- cargo test -p crypto-runtime --features live --lib --test live_decision_session --test live_census: lib53/census27/session40 PASS(build23.63s; run0.03/3.58/0.63s). 이전 초기 target fixture도 PASS(build37.48s/run0.20s).
- 실제 BTC ID100@10s, ID101@70s를 가진 Core와 Store를 native cut·joint checkpoint 후 폐기했다. 복원 뒤 실제 REST contiguous ID102@80s/103@135s/104@195s를 query/receipt304s로 받아 과거 minute60과 새 minute120/180 모두 quarantine3으로 보존한다. CORE5 coverage 전 확인은 실패한다. 실제 나머지 CORE5 terminal poll 뒤 확인하면 quarantine0이 된다.
- 원래 hour+settle timer로 총6jobs/8rows(원래 CORE5 bar5, trade3)를 단 한 번 staging했다. PublicationHistory를 실제 파일에서 다시 읽어 trade 세 행의 전체 native 값, ID101..102/103/104, buy quantity/CVD2e8/1e8/1e8, sell0, count, revision0, receipt304s를 확인했다. 추가 timer에서 job 증가0이며 경제 chain/summary와 원래 ledger가 유지됐다.
- 잘못된 실제 poll receipt는 controlled apply를 실패로 고정하고 이후 timer/확인을 거부한다. cold 검사 뒤 실제 Tape namespace lease 추가 및 Store section 없는 artifact의 market 진입도 거부되며 ledger는 유지된다.
- PremiumIndex sample10/70/130s로 생성한 pending sampled minute60을 native cut133s·Store checkpoint134s 후 owner 폐기했다. cold restart140s 뒤 실제 decoded MarkKline receipt150s는 원래 deadline180s 안에서 Official로 교체된다. 실제 staging 재조회로 OHLC100/104/98/102, Official source, receipt150s, revision0 및 중복job0을 확인했다. 경제 chain/summary·ledger 불변이다.
- 단위 검증은 native held row의 body/source/receipt 변경 거부와 권한 보존, exact 원본 단일 소비, held+quarantine 합산 cap 경계와 동일 key 재전달/충돌, 확인 전 해제 거부 및 해제 뒤 unknown historical 거부를 포함한다. 빈 lake도 실제 PublicationHistory loader와 Store TapeWriter를 사용했다.
- runtime live lib+census/session clippy -D warnings PASS(8.03s), store lib clippy PASS(12.68s). 생산10경로 manual safety PASS. 소유 Rust14경로 rustfmt --check 및 scoped diff --check PASS.
- 처음 live feature를 빠뜨린 실행은 테스트0으로 끝났으므로 검증 증거로 세지 않았다. 새 child fixture의 module path 컴파일 오류는 명시 path로 고친 뒤 위 전체 대상이 통과했다. 최종 미해결 빌드/검증 오류는 없다. Windows linker lib/exp 생성과 Git LF/CRLF 안내만 있었다.

변경 경로:

- runtime checkpoint/recovery.rs, 새 checkpoint/recovery/market.rs와 market/native_sink.rs.
- runtime core/publication.rs, rollup.rs, sink.rs, sink/{restore,publication}.rs, 새 sink/recovery_guard.rs 및 recovery_guard/tests.rs.
- store lake/publication.rs의 인증된 trade 원본 읽기 접근자.
- tests/live_decision_session/checkpoint.rs, 새 checkpoint/market_recovery.rs 및 market_recovery/marks.rs.
- 기존 PLAN·ARCHITECTURE·승인 세부계획의 I44 문단, 이 결과 파일, 승인된 작업원장.

남은 경계:

이 owner는 시장 재수집 단계다. 최종 physical ledger pointer/tail와 단일 writer를 재검증하고, durable 마지막 economic cut/sequence와 Core·pending·transport를 실행 session에 재결합하는 인수는 남는다. market 확인 중 상태를 다시 checkpoint하는 지원, 장시간 quarantine 동안 pending 소비, 나머지 context의 post-checkpoint raw recurrence 대사도 열린 작업이다. 원래 seed 영속 확보, 미예약/봉인 origin 이관, 전체 C90-34/35·자원·Desk 및 원래 CORE5 전략/진입/증액/관리 완성을 이번 단계로 대체하지 않는다. CLI record --run은 capture-only이며 운영 가동과 수익성은 이번 증거 범위 밖이다.

정리: 2026-10-06T06:31:57.1167243+09:00 C: 여유253,561,561,088bytes. 소유 scratch에는 기존 crypto_i43_gate_pzLp1v·crypto_i43_gate_xR7fEd·crypto_i43_net_BLslVc·crypto_i43_net_py2fTl과 existing_packages.json(50,384bytes)만 남았다. 테스트 TempDir는 자동 정리됐고 자동 회수량은 미측정, 수동 삭제/측정된 수동 회수량0bytes다. 재사용할 공유 빌드 캐시와 다른 작업자의 파일을 보존했다. 운영 봇/collector 시작·재시작, 운영 replay, kill 해제, 사용자 데이터 삭제, 의존성 설치, commit/push는 하지 않았다.
