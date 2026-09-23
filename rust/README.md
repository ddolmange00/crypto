# rust/ — v3 시나리오 우선 커널 (workspace)

> 구조·경계·계약 = [`../ARCHITECTURE.md`](../ARCHITECTURE.md) §1~§7 · 판단 규칙 = [`../STRATEGY.md`](../STRATEGY.md) · 작업 = [`../PLAN.md`](../PLAN.md) I22~I37.
> 2026-09-23 골격 생성(대표님 의존성 설치 승인). 매매 로직은 아직 없다 — 계약 타입은 I22, 지도는 I23~I25부터.
> **절대 안전선**: 이 workspace는 authenticated order / signature / private endpoint capability를 만들지 않는다. `crypto-shadow/tests/no_private_capability.rs`가 금지 토큰의 부재를 테스트한다(`cargo test -p crypto-shadow`).

| crate | 책임 (ARCHITECTURE §1) | 의존 → |
|---|---|---|
| `crypto-domain` | 타입·enum·버전·fingerprint. IO 없음 | — |
| `crypto-data` | 공개 WS/REST 어댑터, EventEnvelope, PIT/watermark, 봉 SSOT, 호가, 파생 상태, 능력 레지스트리, Parquet 로더 | domain, store |
| `crypto-map` | 레벨 생산자·구역·병합·**레벨 상태기계**·추세 5상태·정렬 태그 | domain, data |
| `crypto-scenario` | 카드 4종·여지 게이트·짝 카드·revision·트리거 문법·레시피 패키지(TOML) | domain, map |
| `crypto-campaign` | 1R 사이징·단계·feasibility·예약·캠페인 관리 문법·승격·회계 | domain, scenario |
| `crypto-shadow` | 지정가 정책·큐 모델·3-arm 체결·보호 상태기계. **private endpoint 0** | domain, campaign |
| `crypto-store` | Arrow/Parquet 레이크, SQLite WAL 원장·체크포인트, DataFusion 질의 | domain |
| `crypto-runtime` | 조립 유일 지점: 라이브 모드·재생 모드(같은 커널), dirty DAG, supervisor, decision hash | 전부 |
| `crypto-surface` | Axum read model·WebSocket 델타. mutation 권한 0 | domain, store |
| `crypto-py` | PyO3 바인딩(연구자용). `default-members` 밖 — `maturin develop` 또는 `cargo build -p crypto-py` | map, scenario, campaign, runtime |

의존 방향(불변): `domain ← data ← map ← scenario ← campaign ← shadow ← runtime`; `store`는 잎; `surface`·`py`는 소비자.

```bash
cd rust
cargo check            # default-members (crypto-py 제외)
cargo test -p crypto-shadow   # 금지 토큰 부재 테스트
cargo clippy --all-targets
```
`target/`은 `.gitignore`. 툴체인 = `rust-toolchain.toml`(1.97.1 고정), 잠금 = `Cargo.lock`(커밋).
