# 2026-10-02 — I42/I43 실제 사건 보존 경계

## 목표와 범위

전체 목표는 ② 전체 전략패키지 paper-shadow 실행 환경/실제 데스크 → ① 같은 Rust 커널 연구 환경 → 여러 ③ 패키지다. 이번에는 선행 사건 producer의 6일 보존 경계가 실제 조회에 적용되는지 확인하고 보완한다. 운영 저장소·주문·봇·collector를 사용하지 않는 격리 입력이며, 전체 신규 거래나 readiness 인수를 대신하지 않는다.

착수 호스트 확인 시각 2026-10-02 01:11:29 KST. 그때 cargo/rustc/clippy-driver 프로세스 조회에서 실행 중 항목은 출력되지 않았다. 선행 미커밋 변경을 보존하고 shared `rust/target` 하나를 사용했다. 기존 참조 A/B 40버전의 120 source/IR/manifest 파일 byte 수와 SHA256을 수정 전에 확보했다.

## 실제 재현

준비된 native retention 시험의 private `kernel::feed` import를 제거했다. 공개 모듈을 확장하지 않고 문서화된 6일 계약을 fixture의 기대 경계로 사용했다.

baseline `cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime --test package_binding actual_retention_boundary -- --nocapture --test-threads=1`(68313)은 exit 1, build 1m39s/동작 2.94s다. 실제 driver/LSM이 level11 TOUCH를 생성했다. available_at=1719795660000000, 만료 경계=1720314060000000, 그 뒤 1분=1720314120000000에서 조회가 계속 Some(old TOUCH)를 반환했다. 다른 level12/13의 actual 접근/TOUCH와 H1 capability-gap 사건이 새 prefix로 발생해 만료분이 전체의 절반에 못 미쳤다.

원인 경로: native driver emission → SymbolLane.recent_events → 6일 cutoff 계산 → 만료 prefix가 절반 이상일 때만 물리 drain → read_track_events/find_event가 물리 Vec 전체를 조회. 논리 만료가 물리 정리 시점에 종속되어 다른 track의 사건 수가 과거 선행 근거의 조회 가능성을 바꾸었다.

## 보완

- SymbolLane에 private `recent_event_start`를 두고 두 reader가 논리 보존 slice만 조회하게 했다. 기존 cutoff 계산·일괄 물리 drain 조건은 유지하고 drain 뒤 start를 0으로 맞춘다. 사건 없는 barrier에서도 경계를 갱신한다. 신규 per-event 저장이나 상주 태스크를 추가하지 않았다.
- native 경계 시험은 직전/정각/직후의 old TOUCH 조회, 다른 track의 새 사건 보존, 다음 빈 입력을 확인한다. 별도 native 입력 공백→만료→회복 시험은 물리 prefix 정리 뒤 같은 track의 아직 유효한 사건과 회복 입력의 새 사건을 보존하고 old 사건이 부활하지 않는지 확인한다.
- actual emission만 소비하며 사건을 생성하거나 과거 원장을 고치지 않는다. 열린 캠페인이 이미 검증해 보존한 pinned TOUCH/CloseBreak/death 메모리는 바꾸지 않는다. 선행 결손은 package Unknown/증가 거부의 기존 소비 계약으로 넘기며 common 의무 보호/감축을 차단하지 않는다.
- 판단 의미 변경에 맞춰 engine v29 및 새 참조 A/B0.21.0 선언을 추가하고 v28을 archive 호환에 포함했다. 현재판 fixture 9경로를 새 버전에 맞췄다. 이전 120자산은 수정하지 않는다. 신규 봉인 IR/manifest와 불변 대사는 fresh CLI의 실제 결과로 확인한다.

## 실행 검증

production 3경로(`kernel/symbol.rs`, `replay/kernel_run.rs`, `bundle_cli.rs`) manual safety(76476) exit 0, PASS.

첫 11 target Cargo(85086)는 exit 1, build 9m57s다. arch_deps18·arch_kernel_purity15·bundle_cli3은 통과했으며 kernel_reuse3건은 아직 작성하지 않은 새0.21.0 봉인 IR을 찾지 못해 실패했다. 당시 실제 retention 동작 시험은 실행되지 않았다. 처음의 no_private_capability 소유 package 누락도 crypto-shadow를 포함해 고쳤다. 준비 실패를 동작 인수로 기록하지 않는다.

이후 source보다 늦게 생성된 fresh CLI를 확인하고 compile40 unchanged/2 written(c8d476)·verify42 match(ec4241) exit 0을 확인했다. 이전40버전120파일의 byte/SHA256 변경0, 새6파일/전체126파일이다.

봉인 후 나머지8 target Cargo(48943)는 exit 1, build0.97s다. kernel_reuse5는 통과했고 package_binding은32통과/1실패(85.22s)다. 실제 경계 만료/다른 track 보존과 기존 TOUCH/초기 위험/HELD/L14·RETEST/runner·STF/GAP·owner/교체 회귀는 통과했다. 추가 공백 시험의 `read_track_events(old.track_id).is_empty()` 기대만 실패했다. 같은 track의 더 늦은 실제 사건은 아직 자신의6일 경계에 도달하지 않았으므로, old TOUCH 제외·남은 사건의 실제 available_at과 key 조회 유지로 기대를 바로잡았다. 생산 코드는 바꾸지 않았다. runtime strategy_registry 및 scenario4 target/shadow1 target은 이 명령에서 중단되어 아직 실행되지 않았다.

보정된 actual native2시험(40695) exit0, build3m46s/동작11.00s. 같은 track의 아직 유효한 실제 사건을 보존하면서 old TOUCH만 만료하고, 빈 입력→회복의 actual 새 사건은 두 reader로 조회된다. 앞서 원래 결함을 재현했던 다른 track prefix 경계 시험도 유지했다.

중단되어 실행되지 않았던 나머지6 target(95117) exit0, build6.04s(공용 Cargo cache lock 대기 포함): strategy_registry6·bundle_entry6·bundle_management12·bundle_stages5·thesis_signal8·no_private_capability7 통과. 마지막 shadow source scan 동작10.14s다. 테스트 선택은 운영 레이크 context_layer/kernel_order/kernel_stage를 포함하지 않는다.

선택11target의 증거는 위 실행별로 수거했다. 첫3target + kernel_reuse + 기존 package_binding32통과 + 보정된native2 + 나머지6target을 합쳐 인수 범위를 판단하며, 실패했던 command를 exit0으로 재표시하지 않는다. 생산 코드는 85086 실행 전에 확정되어 이후 변경하지 않았다. 보정은 공백 시험의 과도한 전체 track 삭제 기대만 수정한 것이다.

동일11target clippy(3791) exit0(11.75s). production3경로 manual safety는 PASS다. 선택 검사와 불변 자산 검증은 전체 I43/②·경제성 완료를 뜻하지 않는다.

## 남은 범위와 정리

이번 경계 시험은 synthetic warm-history/지도·국면 fixture에서 실제 native LSM을 사용하며 신규 승인/전체 거래·durable 복구·상주/데스크 인수는 아니다. 필수 선언 지원/적격표·TP/runner·revision/late fill·정상 신규 거래/readiness 및 전체 ②→①→여러③는 남는다. PACKAGE_PROGRAMS_UNBOUND를 유지한다.

새 scratch/worktree/빌드 사본/download/운영 데이터 사본을 만들지 않았다. 운영 bot/collector/store replay·kill·비밀·의존·FINAL·commit/push 변경 없음. 01:37:47 호스트 측정: shared release6,939,257,715B·8,431파일·debug없음·C: 여유298,253,615,104B. 검사한 소유8prefix TempDir 잔여0이다. kernel_reuse의 이름 없는 TempDir은 코드의 RAII 범위이며, 공용 temp를 소유 추정으로 삭제하지 않았다. 직접 삭제/확보0B. 이번 Cargo/clippy/safety handle은 terminal이다.

변경 production3경로와 actual test `package_programs/{mod,event_retention}.rs`, 현재판 fixture9경로, 새A/B0.21.0 source/IR/manifest 각3파일, PLAN/기존 상세 plan/ARCHITECTURE/STATUS/이 결과와 기존 생성기 파생 화면이다. 전체 목표와 PACKAGE_PROGRAMS_UNBOUND를 유지한다. 다음은 필수 선언의 실제 소비/적격표→TP/runner→revision/late fill→정상 신규 거래/readiness이며 뒤 full-state/상주/데스크·공유 계좌/장애·5일 soak→연구→여러 패키지를 이어간다.

기존 생성기 exit0, 최종 `--check` exit0(`parse_failures=0 evidence_missing=0 state_mismatch=0`). 이번 소유29경로의 scoped `git diff --check` exit0, 최종 이전120파일 byte/SHA256 변경0(전체126파일). 기존 bigpicture147,790자/상한120,000자 경고는 남는다. 브라우저 시각 검수/실제 데스크 인수와 운영 bot/kill/포지션 실측은 수행하지 않았다. 생성기의70%는 옛 체크포인트 기록이며 전체 패키지 프레임워크 완료율이 아니다.
