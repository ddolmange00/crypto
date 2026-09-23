---
type: result
status: awaiting-owner-review
updated: 2026-09-23
tags: [crypto, scenario-first, v3, design, docs]
---

# session_20260923 · 시나리오 우선 v3 설계 — 정본 갱신 (문서 작업, 코드 변경 0)

## 목표 (대표님 원문)
"너가 한번 위 내용이랑 쭉 읽고나서 어떻게 하면 최고의 진짜 고수익 코인 트레이딩 시스템이 구축될지 조사된 문서들 전체적으로 쫙 읽고 최종 설계 파일들 갱신해줘 … 아예 갈아엎어도 좋아 … PLAN STRATEGY, 아키텍쳐 … 큰 파이프라인, 그걸 위한 세부설계까지" (2026-09-23). 선행 확정: 생성형(관문형 아님), 월·주·일봉 → 4H → 1H 시나리오 4종 → 15m/5m/1m → 호가 지정가, 진입 후 불타기·익절 시나리오, 심볼 5개.

## 결정 (대표님 위임, lead 판단 · `STRATEGY.md` §0-2)
D-13 생성형 시나리오 우선 · D-14 TF 위계(지도 MO1/W1/D1 · 흐름 4H · 시나리오 TF 4H+1H · 발화 15m/5m/1m · 관리 TF = 시나리오 TF) · D-15 4카드 = 레벨 상태기계 분기(틀 2 × 미러) · D-16 정렬 태그 단일 손잡이(역방향 허용, 목표 첫 반대 레벨·러너 0·배수 0.5) · D-17 여지 게이트(비용 + 1R ∧ 3×비용) · D-18 단계 40/35/25 총위험 불변 + 불타기 2종 + 승격 · D-19 무기 19 → 레시피 9 / 증거 3 / 은퇴 7 · D-20 Rust 새 커널, 19무기 parity 중단, 검증(M1) 뒤 라이브 배관 · D-21 비용 예산.

## 변경 파일
| 파일 | 변경 |
|---|---|
| `STRATEGY.md` | v3: §0~§6·§14·§15 전면 재작성(224KB → 261KB), §8·§9·§10·§12에 RISK-00/EXEC-00/EVID-00/PARAM-00 삽입, §11 OPS-03 1문장, §12 시간대 역할 행 교체, §13 T29~T42(14건) + TEST-02 판정행·요약 갱신, §16 v3 주석, §17 S11~S15. §7·§18~§23 v2 그대로 |
| `ARCHITECTURE.md` | v3 전면 재작성(4KB → 약 18KB): 두 세계, crate 10, 계약 객체, 데이터·저장, 프로세스, 결정론·버전, 이벤트 소싱·복구, 검증 플레인, 현행 Python V3 지도(유지) |
| `PLAN.md` | v3 재작성: §0 목표 G1~G9, §1 슬라이스 P0~P8, §2 ID D08·I20~I37·R05~R09, §3 OWN-A~F |
| `plan/scenario_first_v3.md` | 신설: 단계 게이트·ID 상세·산출물·옛 ID 이관표·범위 밖 |
| `PHASE.md` | 커서 2행·Phase 6 행·변경 규칙 1줄·updated |
| `01_flow_V3/PLAN.md` | Arm A 계층 계획 배너 1문단 |
| `01_flow_V3/CHECKLIST.md` | 2026-09-23 지시 🟡 1줄, updated |
| `aibrain/state/STATUS.md` | 커서 재작성 |
| `docs/research/README.md` | 09-23 색인 절 |
| `docs/research/2026-09-23-scenario-first-v3/` | README + 01~05(충돌 행렬·복기·코드 지도·스톡봇·GPT 산출물) 신설 |
| `docs/research/2026-09-23-scenario-first-v3/gpt/CRYPTO_FINAL_DESIGN_VNEXT.md` · `docs/research/2026-09-23-scenario-first-v3/gpt/SCENARIO_FIRST_MASTER_SPEC.md` · `docs/research/2026-09-23-scenario-first-v3/gpt/CLAUDE_READ_SCENARIO_FIRST.md` | 첫 줄 흡수/답변 배너(미추적 파일, 이동은 OWN-F) |
| `docs/cryptoplan*.html` | `scripts/viz/build_cryptoplan.py` 재생성(아래 검증) |
| 메모리 | `project-scenario-first-intent.md` 갱신 |

## 실행한 검증
- 조사: 읽기 전용 조사팀 5(opus) — 크립토 설계 문서 전수·스톡봇·BTC 09-18 원장 복기(`?mode=ro`)·현행 코드 지도·주말 GPT 산출물. 파일 수정·봇 조작·pytest·replay 0.
- 문서 구조: STRATEGY.md 조립 스크립트(`scratchpad/splice_strategy.py`)가 §0~§23 헤딩 23개·T 행 84개(28×2 + 14×2) 확인. 화면 생성기 실행 결과는 본 문서 하단 "화면 검증"에 기록.
- 코드 변경 0 · 테스트 실행 0 · 커밋 0(대표님 OK 뒤 문서 커밋 1회 예정).

## 남은 위험·범위 밖 제안
1. **관리 워커 영구 정지**(2026-09-18 34h 실사고, `app/worker_group.py:83-100`) — 현행 코드에는 핫픽스하지 않는다(대표님 09-23: 봇 정지, v3 구현에서 해소).
2. 현재 봇 가동·킬 래치 상태 미실측(`./ctl bot status` 미실행). 원장상 09-19 21:45Z 이후 체결 0.
3. 다른 세션의 미커밋 변경(`storage/scenario_store.py`·`target_playbooks_v1/integration/timeframes.py`)은 손대지 않음.
4. 모든 v3 수치는 `# unverified initial`. 값의 권위는 I33 절제·R07 튜닝.
5. 화면 생성기는 v2 절 구조(§14 PB01~05·§15·§16)를 전제한다. v3는 그 앵커를 유지했으나 카드(SC-*) 중심 화면은 생성기 수정이 필요하다(별도 작업, 승인 필요).
6. GPT 문서 3개는 2026-09-23 대표님 승인으로 `docs/research/2026-09-23-scenario-first-v3/gpt/`로 이동 완료.

## 화면 검증
- 실행: `.venv-win/Scripts/python.exe scripts/viz/build_cryptoplan.py` (2026-09-23) → 노드 12개 · '없음' 처리 0건 5장 합계 367,764자 · 장별 상한 120,000자  · `class="empty"` 블록(없음/파싱 실패) = 0건(1차 실행에서 `app` 입력·출력 파싱 실패 1건 → §2 10단 표의 `app/` 셀 괄호 제거로 해소).
- 5장 파일: `docs/cryptoplan.html`·`-bigpicture`·`-strategy`·`-plan`·`-code` 재생성.

## 후속 조치 (대표님 지시 2 · 2026-09-23 07:38~ KST)
대표님 원문: "의존성 설치는 승인하고 현행 봇 관리 워커는 일단 정지시켜두고 새로운 환경으로 이제 시스템 업글할거니까 그때 이제 설계대로 구현하면서 그런 에러사항들 잡아가는 식으로 하면서 자연스럽게 픽스 하는게 나을거같아 그전까지는 굳이 자동매매는 돌릴 필요가 없을거같다. GPT문서는 리서치로 옮겨두고 그동안 내가 문서 검토하고있어볼꼐"

| 조치 | 실행·실측 |
|---|---|
| 현행 봇 정지 | `./ctl bot status`(07:38 KST): PID 13720 실행중, uptime 2일15시간, kill 래치 ON(`manual:telegram:/kill`, epoch 103), 열린 포지션 0 → `./ctl bot stop`(07:40): 유예 20초 초과 → `taskkill /F` → ctl은 "종료 실패" 출력했으나 5초 뒤 `./ctl bot status` = **미가동, flock 해제**, `ps`에 PID 13720 없음. keepalive OFF 기록(재기동은 `bot start`로만). 관리 워커 핫픽스(I20)는 하지 않음 — v3 구현에서 해소 |
| GPT 문서 이동 | `CRYPTO_FINAL_DESIGN_VNEXT.md`·`SCENARIO_FIRST_MASTER_SPEC.md`·`CLAUDE_READ_SCENARIO_FIRST.md` → `docs/research/2026-09-23-scenario-first-v3/gpt/`. 정본·근거 문서의 참조 경로 갱신, 배너 문구 "이동됨"으로 |
| 의존성 설치 승인 | `rust/` workspace 골격 생성(`Cargo.toml`·`rust-toolchain.toml` 1.97.1·`README.md`·crate 10개 manifest+`lib.rs`·`crypto-shadow/tests/no_private_capability.rs` 금지 토큰 테스트). 외부 crate 등록·fetch·check 결과는 아래 "의존성 설치 결과" |
| 문서 갱신 | `PLAN.md`(I20 ✅·I22 🟡·G2·OWN-C/D/F 제거·OWN-A 보류·OWN-E 검토 중) · `plan/scenario_first_v3.md` I20 · `STRATEGY.md`(T39·§14-0·§14-6 핫픽스 문구) · `PHASE.md` 커서 · `STATUS.md` · `.gitignore`(`rust/target/`) |

### 의존성 설치 결과 (`rust/`, 2026-09-23 07:44~07:55 KST)
- 툴체인: cargo 1.97.1 · rustc 1.97.1(`rust-toolchain.toml` 고정), workspace resolver 3, edition 2024. `Cargo.lock` 생성(커밋 대상).
- 등록(`cargo add`, 최신 해석): serde 1.0.229 · serde_json 1.0.151 · thiserror 2.0.20 · chrono 0.4.45 · tokio 1.53.1 · arrow/parquet **59.3.0**(datafusion 55.1.0이 arrow 59를 쓰므로 직접 의존도 59로 정렬 — 처음 해석된 60.0.0은 이중 arrow가 되어 되돌림) · datafusion 55.1.0 · rusqlite 0.40.2(bundled) · reqwest 0.13.5(json·rustls — 이 버전의 기능 이름은 `rustls`, `rustls-tls` 아님) · tokio-tungstenite 0.30.0 · axum 0.8.9 · tracing 0.1.44 · tracing-subscriber 0.3.23 · toml 1.1.6 · rand 0.10.3 · anyhow 1.0.104 · pyo3 0.29.2(abi3-py312, `default-members` 밖).
- `cargo fetch` PASS · `cargo check -p crypto-domain -p crypto-map -p crypto-scenario -p crypto-campaign -p crypto-shadow` PASS · `cargo test -p crypto-shadow --test no_private_capability` → `1 passed`(금지 토큰 부재).
- 전체 `cargo check --workspace --exclude crypto-py`(datafusion·axum·reqwest 포함)는 백그라운드 실행 — 결과는 아래 줄에 추가한다.
- 운영 메모: 첫 `cargo add` 도중 1회 `failed to persist temporary file (os error 5)`(Windows 파일 잠금 추정) → 재시도로 통과. Python 연구 의존성(duckdb·polars·pyarrow)은 `python/` 신설 시 uv lock으로 등록(현재 `.venv-win`에는 duckdb 없음, 시스템 python 1.5.5).
- 전체 `cargo check --workspace --exclude crypto-py` = **PASS** (`Finished dev profile in 2m 11s`, rc 0, 07:57 KST). datafusion 55.1·arrow 59.3·axum 0.8.9·reqwest 0.13.5·tokio 1.53.1이 한 lock에서 함께 컴파일됨.
