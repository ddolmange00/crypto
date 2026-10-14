# LAB PM Charter

LAB is the dedicated research sandbox for high-throughput Study and Backtest work.

- Existing production/runtime code is not authoritative for LAB internals; reuse contracts where useful.
- Reference implementations remain available for parity and regression checks.
- LAB code may be optimized, replaced, profiled, cached, vectorized, or reorganized when research throughput benefits.
- MarketData v1 remains the read-only source dataset; provenance and gap rules remain explicit.
- Fast paths must earn trust with reference parity on representative samples before replacing reference execution for large runs.
- Every experiment should retain candidate ID, dataset/timeframe, assumptions, costs, result metrics, and failure status.
- Study discovers conditional market phenomena; Backtest tests monetization; promotion to shadow requires separate robustness work.

Current priority: finish strict-O(N) fast execution parity, then produce B0 and begin candidate throughput.
