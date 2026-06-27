from __future__ import annotations

import gzip
import json


def test_scan_jsonl_reads_pruned_response_log_archive(tmp_path):
    """AB-0017: daily retro pack must see archived response_log rows."""
    from scripts.ops.daily_retro_pack import _scan_jsonl

    active = tmp_path / "data" / "response_log.jsonl"
    archive_dir = active.parent / "archive"
    active.parent.mkdir()
    archive_dir.mkdir()
    active.write_text("", encoding="utf-8")
    with gzip.open(archive_dir / "response_log.pruned_20260617.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"pair_id": "o1", "action": "BE_R"}) + "\n")

    rows = list(_scan_jsonl(active))

    assert rows == [{"pair_id": "o1", "action": "BE_R"}]
