# 2026-10-04 OWN-O — LLM/TEXT 폴백 = 알림만 (STRATEGY D-41 코드 반영, engine v41)

## 목표
대표님 2026-10-03 결정 "알림만 남기는 거로"(PLAN §3 OWN-O, STRATEGY D-41). 뉴스 분류기 장애(FALLBACK)가 진입·카드를 보류하거나 R10으로 증가를 막던 동작을 없애고 알림 기록만 남긴다. 2026-10-03 /goal 승인 범위. 구현 = Sonnet 작업자, 검토·마감 = lead.

## 바꾼 것
- `crypto-campaign`: `promotion/llm_fallback.rs` 재작성 — `evaluate_llm_fallback(envelope, ids) -> Option<FallbackAlert>`(VALID = None, FALLBACK = 핵심 심볼·`available_at`·사유를 담은 알림 1건). `LlmFallbackPolicy`(1800초 보류)·`FallbackHold`·`FallbackOutcome`·`is_new_risk_held` 삭제. `manage/{decision,input,rows}.rs`에서 R10 `IncreaseBlock::LlmFallback`·`GateFacts.llm_fallback` 삭제. 나머지 R10 사유(KILL_ENTRIES·DATA_GAP·MARK_UNAVAILABLE·이벤트 창·W4·UNKNOWN_UNSUPPORTED) 유지 — lead가 diff로 확인.
- `crypto-scenario`: `tags.rs` `SymbolCapabilities.text_fallback`·`NotReadyCause::TextFallback` 삭제(카드 보류 없음), 문서 줄 갱신.
- `crypto-runtime`: `replay/context/text_ctx.rs` 알림 보존·`read_fallback_alerts()`, `driver/step.rs` 능력 계산에서 폴백 제거, `kernel/campaign/manage/{facts,mod}.rs` 게이트 입력 제거, `replay/{inputs,lines,kernel_identity}.rs`·`config/ablation/mod.rs` 정리. 삭제한 항목은 모두 serde 저장 형식이 아니었다(문자열 흔적 `"LlmFallback"`·`"NOT_READY:TEXT_FALLBACK"`은 쓰기 전용, reader 없음 — `rust/ config/ strategies/ python/ tests/v3/golden` 검색).
- 엔진 상향: `KERNEL_ENGINE_VERSION` v40 → **v41**, 보관 목록에 v40 추가, 참조 `REFERENCE_A/B/0.33.0` 신설(버전·엔진·`[compatibility.primitives]` 6줄의 엔진 문자열 — 0.31→0.32와 같은 형태), `bundle compile` 2 written·64 unchanged, `bundle verify` 66 match, 기존 패키지 디렉터리 변경 0.
- 시험 고정값 0.32.0 → 0.33.0(`kernel_reuse`·`package_binding`·`strategy_registry`·`package_programs/{mod,management,limits}`·`ablation_arms` 라벨). `crypto-scenario` 짝 고정 시험은 유지. T106 = 새 계약(알림만·보류 없음·그 봉투의 EVENT_IMPACT 없음·FALLBACK 행이 이전 VALID 행을 가리지 않음).
- **lead 결정 — 레지스트리 개수 상한**: `config/v3/strategy_registry.v1.toml` `max_package_versions` 64 → **256**. v41 상향으로 참조 버전이 66개가 되어 로더가 거부(`package-version read budget exceeded`, `kernel_reuse` 3건 실패)했다. 실측: 66개 `bundle.spkir.json` 합 1,107,611B(평균 16.8KB), 256개 ≈ 4.4MB로 기존 `max_frozen_bytes` 8MB 안 — 메모리 상한은 바이트 상한이 그대로 맡는다. 엔진 상향마다 2개씩 늘어난다. 상한 문자열을 바꾸는 `kernel_reuse.rs` 경계 시험도 갱신.

## 실행한 검증
- Sonnet: `crypto-campaign promotion` 7 · `manage_grammar` 18 · `crypto-scenario scenario_book` 23 · `thesis_signal` 8 · `entry_intent` 13 · release `ablation_arms` 7 · `bundle_cli` 3 · `package_binding` 39 · `strategy_registry` 6 · `terminal_order_source` 9 · `native_fill_booking` 1 · `kernel_funding` 8 · `kernel_funding_source` 7 · debug lib `replay::context::text_ctx` 9 passed. clippy(`-p crypto-campaign -p crypto-scenario -p crypto-runtime --all-targets -D warnings`) exit 0.
- lead(상한 수정 뒤, release `--test-threads=2`): `kernel_reuse` 5 passed.
- `cargo fmt --check`: exit 1이지만 7곳 모두 이번 변경 밖의 기존 형식 차이(`config/ablation/mod.rs:50` mod 순서 포함) — 별건으로 남김.
- `kernel_manage_facts`(1 실패: `a_barrier_without_a_mark_minute_blocks_increases_and_cancels_the_resting_build_order` 기대 1·실제 3)·`kernel_pyramid`(1 실패: `pullback_resume_posts_a_pyramid_layer…` "an R15 PYRAMID decision" 없음) — OWN-O 이전 HEAD `ebc44007`의 별도 worktree(공유 target, release)에서 **같은 두 시험이 같은 값으로 실패**(kernel_manage_facts 3 passed/1 failed `left: 3 right: 1`, kernel_pyramid 1/1 `an R15 PYRAMID decision`) → OWN-O 회귀 아님. 패키지 프로그램 미연결(`package_unavailable`/`PACKAGE_PROGRAMS_UNBOUND`, I41~)로 증가·PYRAMID가 막히는 기존 red로 판단 — t93·t127과 함께 **F 인수 조건**으로 이관(가드 유지). 비교 worktree는 실행 후 삭제.

## 남은 것
- 알림 전달 경로: 현재 Rust에 알림 출력 경로가 없다(`FallbackAlert`는 기록·조회만). Tape/데스크/텔레그램 전달은 I34-b·I35 소관.
- `kernel/campaign/manage/checkpoint.rs:79-83`: VALID 분류의 `risk == Critical`이 HOLD_CHECKPOINT(MGMT-07)를 발화 — D-41 "뉴스는 자동 청산 미사용"과의 관계를 대표님 판단으로 남김(OWN-O 범위 밖, 변경 없음).
- `config/v3/ablation/arm_27_text_layer_off.toml` 머리 주석(사전 등록 파일)·`tests/ablation_arms.rs:166` 라벨의 옛 경로는 주석/라벨만이라 유지.
- golden(`golden_decision_tape`)은 운영 lake를 읽는 시험이라 Sonnet이 실행하지 않음 — lead가 I47 병합 뒤 lake 회귀와 함께 실행.
