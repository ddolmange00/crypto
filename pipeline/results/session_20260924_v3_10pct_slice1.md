---
type: result
status: awaiting-owner-ok
updated: 2026-09-24
tags: [crypto, v3, 10pct, storage-contract, retention, toolchain, I20-b, I20-c, I20-f, I20-d]
---

# session_20260924 · v3 10% 눈금 첫 묶음 — 도구체인 · 저장 계약 · 자동 압축 보관 · 레거시 처분 목록

## 목표
대표님 2026-09-24 "오케이 전부 승인"(D08 설계 확정 OWN-E · 데스크 뼈대 20% 뒤 선행 착수 · 설치·의존 OWN-F). 10% 눈금 중 대표님 추가 결정 없이 가능한 항목을 구현한다: I20-c(C10-07~10) · I20-b C10-05 · I20-f C10-17 · I20-d C10-15(삭제 0) · I20-b C10-04 1회차.

## 편성
- coding 팀: implementation-worker(opus) — 도구체인 · 보관 파이프라인 · 저장 계약 CLI · 검수 반영 3건 · 최종 반영 1건 / test-engineer(opus) — 구조 검사 테스트 보강 / implementation-worker(sonnet) — Python uv.
- operations-knowledge 팀: runtime-monitor(sonnet) — 레거시 처분 목록·디스크 1회차(`session_20260924_legacy_reduction.md`).
- independent-review 팀: code-quality-reviewer·architecture-reviewer(opus) + verification-auditor(opus) ③ 1회, ⑦ 최종 1회.

## 변경 파일
- Rust 작업공간: `rust/Cargo.toml`(workspace.dependencies·lints·profile) · crate 10개 `Cargo.toml`(의존 재배치: 커널 IO 0, datafusion `sql`·reqwest/tungstenite/tokio `live` optional, rand 제거, surface→store·py→runtime 제거, clap·fs4 추가) · `Cargo.lock` · 커널 6개 `clippy.toml`.
- `crypto-domain`: `canonical.rs`(§5-6 정준 JSON·tagged hash·보관 행 확장) · `stream_registry.rs`(R1~R11).
- `crypto-store/src/retention/**`: 정책 로더·검증, 봉인→Parquet+ZSTD→원자 게시→3중 검증→유예 뒤 원본 제거→RetentionApplied 체인 로그, 단일 writer 잠금, StorageBudget preflight, 스키마 결합 논리 해시(rows.v2).
- `crypto-runtime`: `maintain --plan`, `archive seal|verify`(clap), 보관 계층 원 구역 합산·unattributed_bytes·ARCH 클래스 대조.
- 테스트: `crypto-store/tests/retention.rs` · `crypto-runtime/tests/{maintain_plan,arch_deps,arch_kernel_purity}.rs` · `crypto-shadow/tests/no_private_capability.rs`(확장).
- `config/v3/storage_policy.toml`(ARCH §3-2 a~w · Z1~Z12 · W0~W5 · 게이트).
- `python/{pyproject.toml, uv.lock, .python-version}`(3.12.10, duckdb·pyarrow·polars·scipy, dev pytest).
- 문서: `ARCHITECTURE.md`(§1-4 강화 행 · §3-2 d·e·n·o·p·r·w 셀 · §4-1·§10-3 clap·fs4 · §5-6 보관 행 인코딩) · `PLAN.md`(OWN-E·F 승인, OWN-G 대기, I20 C10-02 red, I35 선행 착수) · `plan/scenario_first_v3.md`(C10-05 기대 출력, C10-16 SQLite 대사 요건, 옛 C:/pt 값 정정, M1 선행) · `rust/README.md` · `crypto-data/src/lib.rs` 문서 주석.

## 실행한 검증과 결과
- `cargo clean` 1회(D10): 5.9GiB 회수 → 재빌드 후 rust/target 3.07GB(Z11 8GB의 38%).
- ⑦ 전체 회귀(최종 반영 뒤): `cargo fmt --all -- --check` FMT_OK · `cargo clippy --locked --all-targets -- -D warnings` 경고 0 · `cargo test --locked`(default-members) — domain 9 · arch_deps 18 · arch_kernel_purity 15 · maintain_plan 11 · no_private_capability 7 · retention 30, 전부 `test result: ok`(합 90).
- `crypto-runtime maintain --plan`(실제 저장소, 읽기 전용) → `unbounded=0 unowned=0 no_consumer=0 arch_mismatch=0 overrides=4 unattributed_bytes=90869350977` exit 0(최종 반영 뒤). unattributed = 레거시 §3-9(data/auto_trade_runtime 51.31GB · replay 24.91GB · replay_archive 7.92GB 등).
- `uv run --project python python -c "import duckdb,pyarrow,polars,scipy;print('ok')"` → ok. python/.venv 456MB + uv cache 707MB(저장소 밖).
- 실제 `data/archive`에 `archive seal`은 실행하지 않았다(시험은 임시 디렉터리만).
- Arm A pytest는 돌리지 않았다(Arm A 파일 변경 0).

## 검수
- ③ 1회: S0 0 · S1 1(IPC 끝 표식 뒤 바이트) · S2 다수 → 채택분 전부 반영(단일 writer 잠금, 원천 경로 검증, preflight, 스키마 결합 해시, 행 b SOR, 원 구역 합산, arch 테스트 허용 목록화, private 토큰 보강 등).
- ⑦ 최종 1회: S0 0 · 지금 수정 F1(로그 찢긴 꼬리로 영구 정지) · F2(EOS 없는 스트림 수용) · F3(override로 제거 규칙 완화 가능) · F7(매니페스트 변조 시 SOR 원본 제거 가드) → 전부 반영: F1 = 잠금 아래에서 줄바꿈 없는 로그 꼬리만 잘라내고 바이트 수 보고 · F2 = EOS 표식 없는 스트림 `MissingEndOfStream` 거부 · F3 = override는 원본 제거 규칙이 같거나 더 엄격한 쪽만 허용(`OverrideLoosensRemoval`), seal도 행 대조 · F7 = 원본 보존 클래스의 `source_removed` 상태 = `ManifestInvalid`. 이 규칙으로 행 t(ballast)의 EPHEMERAL override가 잡혀 보관 불가 클래스 BUILD_ARTIFACT로 고침. F4(ARCH '—' 칸 대비 TOML 소비자 기입)는 대표님 판단 항목, F5·F6·F8~F14는 기록.

## 운영 확인(읽기 전용)
- 봇: 미가동(마지막 `runtime phase -> failed` 2026-09-23T05:24:16Z), kill 래치 ON(epoch 103), 포지션 0 — `./ctl bot status` 2026-09-24 03:01.
- **C10-02 red**: 데스크 `scripts/ops/crypto_desk.py`(PID 42684, 09-23 18:25 orca 제어면 기동)가 부속 수집기 3개(hyperliquid 443행 · 거시 발표 520행 · 인물 게시물 554행)로 `data/auto_trade_runtime`에 계속 쓴다(hyperliquid_observations.sqlite3 03:00:30, public_figure_posts 03:00:26, macro_releases 02:33:03 수정). 봇 start 마커는 0.
- 디스크 게이트 1회차: 2026-09-24 01:46:16 +0900 C: 여유 219,645,530,112 B(204.56 GiB). 2회차 ≥ 09-26 01:46, 3회차 ≥ 09-28 01:46.

## 남은 위험·제한
- COLD 매체 미지정(OWN-G): SOR·ROLLUP·EVENT_SLICE 원본은 로컬 영구 유지.
- 자동 트리거(C10-18: 쓰기 주체 preflight 배선 + OS 예약 `maintain --once`, OWN-L)와 I20-f 1단계(활성 보존 경과 판정)는 미구현.
- 레거시 LG3(SQLite → .arrows → seal)는 원본 대사 경로와 전용 정책 행이 필요(C10-16 전 설계 결정).
- 로그 마지막 완전한 줄의 변조는 검출하지 못함(외부 앵커 = 80% 원장). Windows 디렉터리 fsync no-op. 봉인 원본 read-only 표시는 미구현.
- `arch_deps.rs` 1117줄(1000줄 경고선 초과, S3).
- 맥 테스트 환경 경로 미확인 — 이번 검증은 이 호스트에서 최소 1회씩만 했다.
