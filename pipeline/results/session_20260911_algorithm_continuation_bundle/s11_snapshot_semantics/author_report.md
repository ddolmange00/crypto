# S11 snapshot semantics — implementation evidence

**Author-owned four files frozen; final focused result: 129 passed.** Final check tracked 663 source files with zero in-run drift. The source changed intentionally; no pre/post implementation hash invariance is claimed. Source drift since that check at evidence finalization: `[]`.

Author: Astra implementation worker. Einstein supplied original and pinned initial-v4 QA; Euclid supplied the quant contract review; lead owns integration/independent numeric refutation and full regression. Final integration/full-engine validation is not attributed to this worker.

Applied local skills: `root-cause-trace` for producer→consumer tracing and actual red counterexamples; `safe-probe` for fake-clock/inert collector and TEMP-only checks without operational persistence or network.

The existing collector → ForceOrderRead → cascade → witness JSON path now carries immutable `ForceOrderSnapshot(raw_json, first_received_at, last_received_at, duplicate_count=0)` records, derived `payload_digest`/`diagnostic`, exact uncapped Decimal strings, and v4 proxy/dedup/cap semantics. Existing default v3 constructors retain their payload keys and nested observation serialization uses `observation.payload()`; no historical raw/uncapped values are fabricated.

`e="forceOrder"`, E, T, side, l/ap and optional st are validated. Only st=1 or absent st is eligible; missing l/ap/T never falls back to q/p/E as measured flow. Malformed recognized snapshots leave unavailable diagnostics. Raw originals include q/z/p and unknown fields without treating them as alternate measured operands. Canonical numeric JSON normalizes exact integer/decimal values without float conversion or ambient rounding; numeric strings remain distinct. A duplicate preserves the first body/receipt and adds no proxy. Its updated count/latest receipt cannot leak into an older read: that bucket returns MISSING with no raw/totals.

Uncapped sums survive every update; the single 50M proportional projection preserves arrival-order independence and both sides. The 5M floor and strategy roster are unchanged. Near-tied float sides preserve exact raw dominance with bounded float rounding. Raw storage bounds are 30 buckets ×128 unique snapshots per symbol, **16,384 Unicode characters per body**, not 16KiB. Overflow/capacity rejection taints the minute, not a quiet/partial measurement. Existing epoch/disconnect/discard/recovery rules remain; no second persistence pipeline was created.

The proxy limitation follows the [official Binance stream contract](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market#all-market-liquidation-order-streams): l is last filled quantity, ap is order average price, and snapshots are throttled. l×ap is neither exact per-fill notional nor a market lower bound. The partial-order fixture preserves proxy 680 rather than claiming a replacement notional of 800. No economic win/promotion is claimed.

| Run | Actual result |
|---|---|
| `author_red` on sealed baseline | 34 failures; mixed numeric/reception failures and expected absent-v4-API failures |
| `author_green_initial` | 102 passed |
| `author_green_boundaries` | 123 passed |
| `author_projection_boundary_red` | **2 passed**; anticipated exact-5M issue was not reproduced, no arithmetic change made |
| `author_rejected_read_red` | 2 read exceptions: lower-case raw symbol; out-of-domain T with normal E |
| `author_green_final` | 127 passed after those corrections |
| `author_numeric_identity_red` | 1 failure: equal numeric forms accumulated 7.8M instead of 2.6M |
| `author_green_canonical_final` | **129 passed**, 663 source files, drift 0 |

Final outer command (all tests isolated by the existing harness, no pytest cache):

```text
.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/run_checks.py author_green_canonical_final tests/auto_trade/observe/test_cascade.py tests/auto_trade/observe/test_capture.py
```

Every run preserves exact child argv/cwd/TEMP in `started.json`, full `pytest.log`, JUnit, before/after source maps, and source ZIP. Final ZIP SHA256: `535f2a44958eee29064221d7fe7c70e2a73ddafa6929bcc9d2e8e9ea563185c9`.

Existing assertion adjustments: old fragment fixtures gained required e/E; the old capture semantic assertion now explicitly checks v4 proxy plus raw/uncapped evidence. Existing numerical/PIT/coverage assertions were preserved. The misleading legacy test name `keeps_lower_bound` became `keeps_snapshot_proxy`; class comment now states both-side sum. Added regressions cover duplicate threshold, cap permutations, strict malformed input, full identity/venue, partial fills, exact numeric precision/overflow, future duplicate receipt, eviction/reconnect and witness tamper rejection. Lead's six initial integration checks are separate evidence pinned to its earlier ZIP, not final-worker validation.

| Frozen owned path | SHA256 |
|---|---|
| `00_auto_trade/src/auto_trade/observe/models.py` | `533ae65031f0925e3bb206e59ddc7aae4b0e9b9be86f503163fcbd5082f58117` |
| `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py` | `e8baadd01dce152fda11fcab5c1a3d3a7bd45616faf1d3e0f5ba9a5d63a8a135` |
| `tests/auto_trade/observe/test_cascade.py` | `0621829a5584f6c20fa884e46eff3490c834a4df5d244c325c130ff5c4e083dd` |
| `tests/auto_trade/observe/test_capture.py` | `264a72ca96317581040e224d5f8c781e8713a55f93776c5629a51350b78f5b04` |

Original bytes/hashes: `author_before.zip` / `author_before.json`. Final map: `author_owned_after.json`; bounded original-to-final diff: `author_owned.diff`; full run metadata and limitations: `author_results.json`; evidence hashes: `author_artifact_index.json`. Only the four owned files and author-prefixed evidence were written by this worker. Frozen S12 A/B inputs/source elsewhere were not edited.
