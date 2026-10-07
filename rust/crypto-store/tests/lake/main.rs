//! H1 lake tests (PLAN I21 C20-02 · C20-04 T04 T05 · I22 C20-09 T114 · C20-12 T111; ARCHITECTURE.md
//! §3-2 rows f·g · §3-7 · §5-3 · §10-5). Every test works inside its own temporary directory; no
//! repository data under `data/` is read or written. The arrow_compat golden files under
//! `tests/v3/golden/arrow_compat/` are read (and rewritten only with `CRYPTO_ARROW_COMPAT_BLESS=1`).
mod arrow_compat;
mod fixture;
mod ingest;
mod ingest_refusals;
mod live_staging;
mod publication;
mod reader;
mod row_rules;
mod schema;
mod staging;
mod staging_gc;
mod verify;
