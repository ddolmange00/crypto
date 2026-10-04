# 2026-10-04 I47 ⓑ 커널 리더

## 목표·구현
- 네 축을 PIT로 읽어 카드 증거에만 기록한다(I14). `KernelRunSpec.policies.context` 스위치 기본 OFF, CLI/config 키 연결.
- 기존 MacroContext/CrossVenueContext 전달 객체 확장. kernel/**·crypto-campaign/** 수정 및 엔진 버전 변경 없음.
- 파일 없음·JSON/스키마/심볼 오류·원본 순서 오류는 ON 로드 거절. 결손·미공개·오래된 관측은 Unknown(None), 중립/0 대체 없음.
- 전체 원본 순서 검사 후 available_at_us <= window_end만 보관하고, 결정 시각에도 availability 검사.
- ON fingerprint에 공개 artifact digest+정책 상수 포함. OFF 항목은 직렬화·hash에서 생략.
- 초기 검증 지시 충돌은 lead의 2026-10-04 YES 답변으로 해결: 운영 lake 회귀는 병합 후 lead가 실행.
- data/**·FINAL 창·네트워크 접근 없음. 합성 fixture는 worktree 안 임시 디렉터리만 사용.

## 바꾼 파일 (같은 디렉터리는 묶어서 표기)
- `rust/crypto-domain/src/{scenario.rs,stream_registry.rs}`: 증거 enum·R16~R19 등록.
- `rust/crypto-domain/tests/contracts_market.rs`, `rust/crypto-store/tests/lake/schema.rs`: 미등록 거절 fixture R16→R20.
- `rust/crypto-scenario/src/{data_axes.rs,sentiment_ctx.rs,liquidity_ctx.rs,cot_ctx.rs,oi_aggregate_ctx.rs,lib.rs}`: 순수 읽기·정책·stance.
- `rust/crypto-scenario/src/book/{input.rs,evidence.rs}`: 네 축의 기록 전용 입력과 목록.
- `rust/crypto-scenario/tests/{i47_axes.rs,i47_record_only.rs,scenario_book.rs}`: stance/PIT/결손·I14·기존 literal 보완.
- `rust/crypto-runtime/src/replay/context/{axis_artifact.rs,data_axes.rs,sentiment_ctx.rs,liquidity_ctx.rs,cot_ctx.rs,oi_aggregate_ctx.rs}`: 로더.
- 같은 디렉터리 `{mod.rs,macro_ctx.rs,cross_venue_ctx.rs}`: OFF 기본값·전달 객체·identity.
- `rust/crypto-runtime/src/replay/{driver/step.rs,kernel_run.rs,kernel_identity.rs,kernel_stage/mod.rs}`: 실제 소비·run spec·fingerprint.
- `rust/crypto-runtime/src/bin/crypto-runtime/evidence.rs`, `src/config/ablation/{mod.rs,apply.rs,hash.rs}`: CLI·등록 키·OFF hash 보존.
- `rust/crypto-runtime/tests/{i47_context.rs,i47_identity.rs,i47_fixture/mod.rs,fixtures/i47/default_off_fingerprint.json}`: 합성 검증·기준 identity.
- `rust/crypto-runtime/tests/{event_window_kernel.rs,kernel_stage.rs,kernel_reuse.rs}`: 기존 literal OFF 필드 보완(대상 실행 안 함).
- 이 세션 파일. 실물 parse용 `tests/i47_probe.rs`는 실행 후 삭제한 임시 검증 파일.

## 축별 stance·수치 근거
- 신규 수치: 브리프/lead 2026-10-04 지정, 코드에 `# unverified initial` 표기. 수익성 검증값 아님.
- 심리: index ≤20 LONG 지지/SHORT 반대, ≥80 반대 방향, 중간 Silent. 관측 나이 >2일 Unknown.
- 공급: 30일 변화 ≥+2% LONG 지지, ≤−1% SHORT 지지, 중간 Silent. 반대 side는 Conflicting.
- 공급액은 Vol(i128) 직접 parse·checked 정수 계산. 31개 연속 일별 관측 모두 공개, 최신 >2일이면 Unknown.
- COT: BTC 133741+133742 / ETH 146021+146022의 동일 as_of base-unit 포지션·OI를 먼저 합산.
- COT net/OI e8의 최근 완전 공개 최대 52주(현재 포함), 모집단 표준편차 z ≥+2 SHORT 지지, ≤−2 LONG 지지, 중간 Silent.
- COT 이력 <26주·현재 시장 코드 결손·분산 0·release 기준 >14일이면 Unknown. 과거 불완전 주는 건너뜀.
- COT 원본 순서 `(release_at_us,as_of,market_code)` 검사(at_us 없음). Tuesday as-of는 공개 전 사용 불가.
- BTC/ETH 외 COT는 구조적 Missing, 파일 불필요. source grade A/B 검증, 규칙 출력은 기존 항목처럼 C_MODELLED.
- OI: 연속 24개 닫힌 시간의 OI 가중 settled funding/hour 평균 ×8; 양의 극단 SHORT 지지, 음의 극단 LONG 지지.
- OI 극단은 `EvidencePolicy::INITIAL.rf4_funding_extreme = Rate(50_000)` = 0.0005/interval 재사용(`crypto-scenario/src/evidence.rs`).
- 24h 평균·8h 환산은 lead 지정 `# unverified initial`. RF4 funding과 동일 계열, 계열 집계 1회 문서화.
- OI complete=false·Binance/Bybit OI/funding venue 결손·24h 간격 결손·미공개·나이 >2h이면 Unknown. OKX 제외.
- Silent는 측정값은 있으나 항목 없음, Unknown은 읽기 None. 사이즈·게이트·자동 청산 입력 아님.

## 실행 명령·결과 (요약 줄 원문)
- 모든 cargo는 shared target/--locked, 메모리 실측 후 -j 1, test-threads=2. 6GB 미만 구간은 5분 간격 재확인·대기.
- 아래 `T`는 `C:/Users/ddolm/orca/crypto/rust/target`; 실행 시에는 전체 절대 경로를 적음.
- 수정 전 `cargo test --manifest-path rust/Cargo.toml --target-dir T --locked -p crypto-runtime -j 1 --test i47_identity -- --test-threads=2 --nocapture`
  `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s`
- 기준 commit `8438fd6231841b56c89ce13c71955dd86c9dbb70`의 default fingerprint 저장 후 변경본과 바이트 일치 검사.
- `cargo test --manifest-path rust/Cargo.toml --target-dir T --locked -p crypto-scenario -j 1 --test i47_axes --test i47_record_only --test scenario_book -- --test-threads=2`
  `test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s`
  `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s`
  `test result: ok. 23 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s`
- 첫 빌드 e8_to_f64 i128 인수 오류, 다음 빌드 테스트 불변 ScenarioCard 수정 오류. 각각 명시 변환·검증 생성자로 수정 후 통과.
- `cargo test --manifest-path rust/Cargo.toml --target-dir T --locked -p crypto-runtime -j 1 --test i47_context --test i47_identity --test i47_probe --test ablation_arms --test arch_kernel_purity -- --test-threads=2 --nocapture`
  ablation_arms: `test result: ok. 7 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.02s`
  arch_kernel_purity: `test result: ok. 15 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.27s`
  i47_context: `test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.04s`
  i47_identity: `test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.04s`
  i47_probe: `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.07s`
  `I47 read-only probe: sentiment 3163 rows; liquidity 3230 rows; BTC/ETH COT parsed`
- 허용된 C:/pt/i47_probe/lake의 sentiment/liquidity/BTC·ETH COT만 parse. i64 초과 공급값 확인, 원본 수정·repo 복사 없음.
- COT lookback을 calendar slot 대신 완전 공개 주로 세도록 보완 후 scenario 재실행, 위 4/1/23 요약 동일.
- 최종 `cargo test --manifest-path rust/Cargo.toml --target-dir T --locked -p crypto-runtime -j 1 --test i47_context --test i47_identity -- --test-threads=2`
  `test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.07s`
  `test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.04s`
- `cargo clippy --manifest-path rust/Cargo.toml --target-dir T --locked -p crypto-domain -p crypto-scenario -p crypto-runtime -j 1 --all-targets -- -D warnings`
  `Finished \`dev\` profile [unoptimized + debuginfo] target(s) in 41.82s`
- 첫 clippy는 공유 target의 이전 라이브러리에서 신규 필드 미발견 오류. worktree 세 crate lib.rs 수정 시각만 갱신해 재빌드하니 소스 변경 없이 통과.
- 형식: 변경/신규 Rust 경로 목록을 `$i47RustFiles`에 담아 `rustfmt --edition 2024 --config skip_children=true --check $i47RustFiles` 실행, 출력 없음·exit 0.
- cargo fmt에는 --target-dir가 없어 변경 파일에 동일 formatter를 직접 사용했다. skip_children로 금지된 kernel/campaign 파일 자동 수정 방지.
- `python -B scripts/diagnostics/safety_invariant_check.py --skip-env-keys --paths $i47SourceFiles`(변경/신규 src Rust 파일 목록)
  `safety invariant check: PASS`
- `git -c core.safecrlf=false diff --check`: 출력 없음·exit 0. format·안전 검사·clippy는 최종 Rust 내용 기준.

## ARCHITECTURE §3-3 R16~R19 행 초안
| # | 입력 | 소비 함수 | 저장(기존 Python writer, LakePermanent) |
|---|---|---|---|
| R16 | Alternative.me 일별 공포탐욕·available_at PIT | `SentimentContext::read → evaluate_sentiment → build_card_evidence(FEAR_GREED)` | `sentiment/fear_greed.v1.json` |
| R17 | DefiLlama 총 공급 USD e8(i128)·available_at PIT | `LiquidityContext::read → evaluate_liquidity → build_card_evidence(STABLECOIN_LIQUIDITY)` | `liquidity/stablecoin_supply.v1.json` |
| R18 | CFTC TFF BTC/ETH base-unit 주간 포지션·release/available PIT | `CotContext::read → evaluate_cot → build_card_evidence(COT_POSITIONING)` | `positioning/cftc_tff_{btc,eth}.v1.json` |
| R19 | Binance/Bybit 닫힌 시간 합산 OI·가중 settled funding | `OiAggregateContext::read → evaluate_oi_aggregate → build_card_evidence(OI_AGGREGATE_FUNDING)` | `cross_venue/oi_aggregate_<symbol>.v1.json` |

## 남은 위험·인계·정리
- 운영 lake 네 회귀(context_layer/macro_context/options_cross_venue_context/golden_decision_tape) 미실행. 병합 후 lead 실행 필요.
- I14는 시나리오 생성~실제 Triggered까지 증거 목록 외 전체 출력 동일 확인. 운영 kernel 사이즈/청산 회귀는 lead 범위.
- OI aggregate 실물은 제공 probe 목록에 없어 합성 스키마·PIT만 검증. oi_funding_btc.v2.json은 upstream이며 새 reader 입력 아님.
- 정책 수치·COT 현재 포함 z·OI 환산의 경제성 미검증. historical receipt availability로 OI Unknown이 많아지는 것은 정상.
- 공개 artifact prefix 전체를 digest에 포함: 소비 lookback 밖 과거 원본 수정도 ON identity를 바꿀 수 있음.
- 임시 probe 소스 삭제. TempDir 파일 자동 정리 후 빈 `rust/.scratch/i47` 삭제, 확보 파일 용량 0B. shared target 보존.
- 정리 복합 명령은 자동 승인 검토에서 blocked by policy로 거절되어 실행 안 됨. 확인된 빈 디렉터리의 절대 LiteralPath 단일 비재귀 삭제는 성공.
- 최종 git status는 소스·합성 테스트·이 세션 파일만 변경이며 금지된 경로 변경 없음(최종 응답에 원문 첨부).
- 커밋/push/stash/reset/branch 생성 없음. ARCHITECTURE 본문 반영·검수·병합·커밋은 lead 소유.

## lead 병합·검증 (2026-10-04, 본 트리)
- 병합: worktree `C:/pt/wt_i47k`(base `8438fd62`) 변경 40파일을 `git apply --3way`로 본 트리(OWN-O 커밋 `02fe3cd6` 위)에 적용 — 충돌 0. 무샌드박스 실행 대조: 실행 전후 `data/` 최신 변경 시각 동일, 실행 중 본 트리에 생긴 sol 파일 0(작업 폴더 안에서만 씀).
- 독립 검수: opencode muse-spark-1.3 xhigh(읽기 전용, lookahead 중심) — S0·S1·S2 0, S3 2. ① `SlowDataContext::read` 스위치 미검사 → 결정 경로는 `read_data_axes`(스위치 재적용)만이라는 문서 주석 추가(OFF 축은 로드조차 안 됨). ② `ARCHITECTURE.md`의 레지스트리 범위 표기 R1~R14/R1~R15 → R1~R19 정정 + §3-3 R16~R19 행 추가.
- `default_off_identity_matches_base_commit`: 기준 캡처(8438fd62, engine v40) 대비 병합본은 OWN-O의 엔진 상향(v41) 문자열 8곳만 다르고 나머지 바이트 동일 — 기준 파일을 v41로 갱신하고 도출 근거를 시험 주석에 기록(엔진 상향마다 재캡처).
- 실행(release, `--test-threads=2`): `i47_context` 5 · `i47_axes` 4 · `i47_record_only` 1 · `scenario_book` 23 · `ablation_arms` 7 · `kernel_reuse` 5 · `strategy_registry` 6 · `crypto-domain contracts_market` 12 · `crypto-store lake` 56 passed. `i47_identity`는 기준 파일 갱신 전 3 passed / 1 failed(위 엔진 문자열) — 갱신 후 재실행은 아래 중단으로 미완.
- **미실행(호스트 메모리)**: 운영 lake 회귀 `context_layer`·`macro_context`·`options_cross_venue_context`·`golden_decision_tape`와 갱신 후 `i47_identity` — astra(I43 C) 빌드와 동시 실행 중 시스템 메모리 부족으로 Claude Code가 중단. 재실행은 대표님 지시 뒤(lake 회귀는 다른 빌드가 없을 때 단독 실행).
- 레이크 백필(승인 A)·운영 lake 재생(승인 B)은 위 회귀 통과 뒤.

## 백필 A·운영 lake 재생 B (lead, 2026-10-04 19시, 대표님 승인 A·B)
- 순서: I43 C 커밋(`34bb3bbb`) 뒤 본 트리 운영 lake 회귀를 먼저 확인했다. `context_layer`·`macro_context`·`options_cross_venue_context`의 카드 근거 시험 5건은 "no <근거> item reached a card: {}"로 실패하는데, 원인은 레지스트리 `[initial] active = []`(첫 커밋 `bbd1bfcc`부터)라 `strategy_registry/cards.rs:108`이 빈 패키지 선택을 돌려 카드가 생성되지 않는 것(I47ⓑ 이전부터, F 인수 조건). `i47_identity`(v42 지문)·`i47_context`·`i47_axes`·`i47_record_only` 통과. 증거 = `session_20261004_i43_funding_correction.md` lead 절.
- 백필 A(`python/.venv`, `crypto_etl`, 공개 원천만, 19:06 rc=0 전부): `fear-greed` 3,164행 · `stablecoin-supply` 3,231행 · `cftc-tff` BTC 674행(불완전 as_of 37주 제외)·ETH 510행(15주 제외) · `cross-venue oi-funding` v2 5심볼 각 501행(Bybit 기본 창 = 최근 구간, OKX OI 있음) · `cross-venue oi-aggregate` BTC 45,912 / ETH·SOL·XRP 42,240 / BNB 4,352시간행, `complete_rows` 0 — 레이크 Binance OI 끝과 Bybit 최근 창이 겹치지 않음(Bybit `available_at` = 수신 시각이라 과거 재생에서는 결손, 실시간 섀도우에서 의미; 계획대로). 쓰기 = 레이크 `sentiment/`·`liquidity/`·`positioning/`·`cross_venue/`(git 밖), 신규 약 64MB(레이크 Z1 10GB 구역 안), 기존 v1 파일 수정 0.
- 재생 B 1회: `rust/target/release/crypto-runtime.exe replay --stage kernel --run-manifest pipeline/results/session_20260929_v3_i33/c90_02_runs/manifest_BTC.json --out data/research_v3/studies/i47_replay_b/run_BTC.jsonl --sentiment-context --liquidity-context --cot-context --oi-aggregate-context`(RES-V3-01 BTC 2021-08-01~2025-09-11, 본 트리 12:56 release 바이너리 = `34bb3bbb` 코드). 결과 원문: `steps=2162880 transitions=122021 days=1502 campaigns=0 fills=0 … load_ms=40852 elapsed_ms=970807`, `exit=0`(16m12s). 실행 머리 줄 capability mask에 `FEAR_GREED`·`STABLECOIN_SUPPLY`·`CFTC_TFF`·`OI_AGGREGATE` = `LAKE_COVERAGE`, `fingerprint_digest 8d9dda03…`, `decision_hash 5aebd1de…`. 출력 756KB(연구 study 구역).
- 주장할 수 있는 것: 실제 백필 산출물을 커널 ON 로더가 거절 없이 읽었다(파일·스키마·심볼·원본 순서 검사 통과) · 실행 신원에 4축 capability가 실렸다. **주장하지 않는 것**: 근거가 카드에 닿았다(카드 0, 레지스트리 `active = []`) · 축별 Supporting/Silent/Unknown 분포(재생 출력에 축별 집계가 없음 — I48 과제).
- 남음: 근거→카드 인수는 활성 패키지 레지스트리가 생기는 F에서 운영 lake 카드 근거 회귀와 함께 확인. OKX `oiCcy` 기준 확인·거래소 과거 OI를 B_RECONSTRUCTED로 둘지 = I48.
