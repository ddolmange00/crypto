# Normalized diff and actual function scope

Raw baseline/first-freeze/race-freeze ZIP bytes are unchanged. Diffs normalize both decoded sides to LF only for review; no source byte restoration was performed. AST comparison excludes line offsets/comments and compares top-level functions/classes plus imports. Nested edits appear under their enclosing function.

## initial

- `00_auto_trade/src/auto_trade/replay/report.py`: +36 / -28 normalized lines.
  - changed `_read_observations`, current lines [2282, 2334].
  - changed `_value_at`, current lines [2539, 2554].
  - Imports changed: ['from auto_trade.infra.observation_snapshots import _observation_visibility']; removed [].
- `tests/auto_trade/replay/test_report.py`: +124 / -1 normalized lines.
  - changed `_build_run_store`, current lines [366, 582].
  - added `_history_snapshot`, current lines [220, 225].
  - added `test_observation_history_applies_knowledge_cut_before_revision_rank`, current lines [228, 246].
  - added `test_observation_history_legacy_unknown_clocks_use_captured_time`, current lines [292, 309].
  - added `test_observation_history_missing_mark_cannot_fill_midnight_equity`, current lines [312, 328].
  - added `test_observation_history_null_or_invalid_revision_is_a_tombstone`, current lines [250, 270].
  - added `test_observation_history_partial_clock_schema_is_unavailable`, current lines [331, 338].
  - added `test_observation_history_unsealed_row_waits_for_restart_seal`, current lines [273, 288].
- `scripts/analysis/daily_self_review.py`: +40 / -11 normalized lines.
  - added `_observation_count_units`, current lines [1222, 1229].
  - added `_observation_history_window`, current lines [1197, 1219].
  - changed `data_quality_section`, current lines [2306, 2336].
  - changed `market_view_section`, current lines [1232, 1301].
  - Imports changed: ['from auto_trade.infra.observation_snapshots import _observation_visibility']; removed [].
- `tests/test_daily_self_review.py`: +90 / -0 normalized lines.
  - added `test_observation_censuses_count_only_revisions_known_before_window_end`, current lines [353, 405].
  - added `test_observation_censuses_legacy_capture_cut_and_revision_units`, current lines [409, 429].
  - added `test_observation_censuses_partial_knowledge_schema_is_explicitly_unavailable`, current lines [432, 440].

## migration_race

- `00_auto_trade/src/auto_trade/replay/report.py`: +15 / -14 normalized lines.
  - changed `_read_observations`, current lines [2282, 2335].
  - Imports changed: ['from auto_trade.infra.observation_snapshots import _observation_visibility, observation_read_snapshot']; removed ['from auto_trade.infra.observation_snapshots import _observation_visibility'].
- `tests/auto_trade/replay/test_report.py`: +60 / -0 normalized lines.
  - added `_schema_migration_reader`, current lines [341, 370].
  - added `test_observation_history_schema_migration_cannot_leak_future_clock`, current lines [373, 398].
- `scripts/analysis/daily_self_review.py`: +19 / -16 normalized lines.
  - changed `_observation_history_window`, current lines [1199, 1222].
  - Imports changed: ['from auto_trade.infra.observation_snapshots import _observation_visibility, observation_read_snapshot']; removed ['from auto_trade.infra.observation_snapshots import _observation_visibility'].
- `tests/test_daily_self_review.py`: +40 / -0 normalized lines.
  - added `test_observation_censuses_schema_migration_is_one_snapshot`, current lines [444, 480].
