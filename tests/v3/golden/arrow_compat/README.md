# arrow_compat golden (ARCHITECTURE.md §10-5 호환 게이트)

pyarrow 25.0.1 ↔ arrow-rs 59.3.0 양방향 왕복 게이트. 허용 Arrow 타입 11종
(Int8/16/32/64 · Boolean · Utf8 · Binary · FixedSizeBinary(32) · Timestamp(µs, "UTC") ·
Decimal128(38, 8) · Float64 `*_f64` 열) 각 1열, 4행(경계값 + 열마다 null 1개).

| 파일 | 쓴 쪽 | 생성 방법 |
|---|---|---|
| `pyarrow_allowed_types.arrows` | pyarrow 25.0.1 | 아래 ① (IPC stream, 무압축) |
| `pyarrow_allowed_types.zstd.arrows` | pyarrow 25.0.1 | 아래 ① (IPC stream, record-batch body ZSTD) |
| `rust_copy.arrows` | arrow-rs 59.3.0 | 아래 ② (위 무압축 파일을 읽어 IPC stream으로 다시 씀) |
| `rust_copy.parquet` | parquet-rs 59.3.0 | 아래 ② (같은 batch를 Parquet + ZSTD level 3으로 씀) |
| `generate_pyarrow_golden.py` | — | ①의 생성 스크립트 (pyarrow 버전이 25.0.1이 아니면 쓰지 않고 종료) |

① pyarrow 파일 생성 (레포 루트, 프로젝트 venv):

```
python/.venv/Scripts/python.exe tests/v3/golden/arrow_compat/generate_pyarrow_golden.py
```

② Rust 사본 생성·고정 (평소 실행은 바이트 비교만 하고, 이 변수를 줄 때만 이 디렉터리에 다시 씀):

```
CRYPTO_ARROW_COMPAT_BLESS=1 cargo test --manifest-path rust/Cargo.toml --locked -p crypto-store --test lake arrow_compat
```

검증 두 쪽:

- Rust `rust/crypto-store/tests/lake/arrow_compat.rs` — pyarrow 파일 2개를 타입·값(Float64는 비트)까지
  읽어 확인하고, 사본을 임시 디렉터리에 다시 써서 Rust 안 왕복과 고정 바이트 일치를 확인한다.
  금지 타입(LargeUtf8·view·Float16/32·tz 없는 Timestamp·Date·Duration·Map·Union·List·Struct·
  Dictionary 등)이 레이크 스키마 검사에서 거부되는 것은 `rust/crypto-store/tests/lake/schema.rs`.
- Python `python/tests/test_arrow_compat.py` — pyarrow로 Rust 사본 2개를 읽어 원본과 같음(스키마·값·
  Float64 비트, Parquet 열 압축 ZSTD)을 확인한다.

arrow/parquet 또는 pyarrow 버전을 올리면 ①·②를 다시 만들고 두 쪽 테스트를 모두 통과시킨다(§10-5 "버전 상향 시 필수 통과").
