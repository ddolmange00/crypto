"""R2 전략 성적표 배치 러너 — 무기고 전 전략을 한 데이터셋에 1전략 1런으로 재생한다.

대전환 계약(대표님 2026-08-01): "전략은 백테스트 돌리면서 하나하나 수립" — 그 성적표 생산기.
각 전략은 빈 매뉴얼 번들(= 순수 전략 필터)로 재생되므로 성적은 '현행 관리 로직 그대로의
그 전략 단독' 성적이다. 관리 매뉴얼 비교(A/B)는 번들에 스텝을 넣어 같은 CLI로 돌리면 된다.

재현성 규율: run_id 가 입력 결정론이므로 이미 존재하는 런(report.json)은 재실행하지 않고
읽어 온다(같은 입력 = 같은 결과 — R1-8 실측 계약). 산출 = ``data/replay/batches/<dataset_id>.json``
(전략별 핵심 지표 + 각 run_id/디렉터리 포인터 — desk 전략 카드의 '백테스트' 슬롯이 소비).

사용:
    PYTHONPATH=00_auto_trade/src python3 -m auto_trade.replay.batch \
        --dataset data/replay/datasets/<id> [--strategies RF6_...,A_...] [--runs-root data/replay/runs]
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from auto_trade.app.composition import assemble_weapons
from auto_trade.manage.playbook import ManagementPlaybook
from auto_trade.replay.bundle import StrategyBundle
from auto_trade.replay.driver import DEFAULT_RUNS_ROOT, ReplayStoreExists, run_replay
from auto_trade.replay.report import build_quant_report

logger = logging.getLogger(__name__)

DEFAULT_BATCHES_ROOT = "data/replay/batches"
DEFAULT_HISTORY_ROOT = "data/replay/strategy_history"


def _weapons_root() -> Path:
    import auto_trade.weapons as weapons_pkg

    return Path(list(weapons_pkg.__path__)[0])


def _strategy_source_snapshot(strategy_id: str, snapshots_root: Path) -> Optional[dict]:
    """전략 소스 폴더를 결정론적 tar.gz 로 압축해 저장하고 (path, sha256) 를 돌려준다.

    성적표의 "어떤 코드의 성적인지"를 영구 고정한다(대표님 2026-08-02: 수치를 바꿔 재백테스트할
    때 1:1 비교가 가능해야 한다). 같은 소스는 같은 sha256 → 파일 하나로 dedup 된다.
    mtime/uid 를 0 으로 고정해 아카이브 바이트가 소스 내용에만 결정된다.
    """
    src = _weapons_root() / strategy_id
    if not src.is_dir():
        return None
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=9) as tf:
        for path in sorted(src.rglob("*.py")):
            info = tarfile.TarInfo(name=f"{strategy_id}/{path.relative_to(src)}")
            data = path.read_bytes()
            info.size = len(data)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tf.addfile(info, io.BytesIO(data))
    raw = buf.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    snapshots_root.mkdir(parents=True, exist_ok=True)
    out = snapshots_root / f"{strategy_id}-{digest[:12]}.tar.gz"
    if not out.exists():
        out.write_bytes(raw)
    return {"path": str(out), "source_sha256": digest}


def _append_history(
    history_root: Path,
    strategy_id: str,
    entry: Dict[str, object],
) -> None:
    """전략 변천사 원장 — append-only jsonl. 같은 (source_sha256, dataset, step) 중복은 스킵."""
    history_root.mkdir(parents=True, exist_ok=True)
    path = history_root / f"{strategy_id}.jsonl"
    key = (entry.get("source_sha256"), entry.get("dataset_id"), entry.get("step_interval"))
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                old = json.loads(line)
            except Exception:
                continue
            if (old.get("source_sha256"), old.get("dataset_id"), old.get("step_interval")) == key:
                return
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")


def _all_strategy_ids() -> List[str]:
    return sorted(assemble_weapons().active_weapon_ids)


def _empty_bundle(strategy_id: str) -> StrategyBundle:
    return StrategyBundle(
        bundle_id=f"r2-batch-{strategy_id}",
        strategy_id=strategy_id,
        playbook=ManagementPlaybook(playbook_id="r2-none", steps=()),
    )


def _existing_report(runs_root: Path, run_id: str) -> Optional[dict]:
    path = runs_root / run_id / "report.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def run_batch(
    dataset_dir: str | Path,
    *,
    strategy_ids: Optional[Sequence[str]] = None,
    runs_root: str | Path = DEFAULT_RUNS_ROOT,
    batches_root: str | Path = DEFAULT_BATCHES_ROOT,
    seed_capital: float | None = None,
    step_interval: str = "5m",
) -> Path:
    dataset_dir = Path(dataset_dir)
    runs_root = Path(runs_root)
    batches_root = Path(batches_root)
    snapshots_root = batches_root / "strategy_snapshots"
    history_root = batches_root.parent / "strategy_history"
    ids = list(strategy_ids) if strategy_ids else _all_strategy_ids()

    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    rows: List[Dict[str, object]] = []
    for index, strategy_id in enumerate(ids, start=1):
        row: Dict[str, object] = {"strategy_id": strategy_id}
        try:
            bundle = _empty_bundle(strategy_id)
            try:
                report = run_replay(
                    dataset_dir, bundle=bundle, runs_root=runs_root,
                    step_interval=step_interval,
                )
                doc = report.as_document()
            except ReplayStoreExists as exc:
                # 같은 입력 재실행 = typed clean-store refusal → 기존 리포트 재사용.
                # 경로 문자열을 '/'로 파싱하지 않는다(Windows '\\' 경로와 동일 계약).
                doc = _existing_report(runs_root, exc.run_id)
                if doc is None:
                    raise
                row["reused"] = True
            economics = doc.get("economics") or {}
            funnel = doc.get("funnel") or {}
            row.update({
                "run_id": doc.get("run_id"),
                "bundle_effect": (doc.get("bundle") or {}).get("effect"),
                "candidates": funnel.get("scan_candidates"),
                "entry_fills": funnel.get("entry_fills"),
                "closes": economics.get("closes"),
                "wins": economics.get("wins"),
                "losses": economics.get("losses"),
                "net_r_sum": economics.get("net_r_sum"),
                "return_fraction": economics.get("return_fraction"),
                "max_drawdown_fraction": economics.get("max_drawdown_fraction"),
                "fees_paid": economics.get("fees_paid"),
            })
            try:
                quant = build_quant_report(
                    runs_root / str(doc.get("run_id")),
                    seed_capital=seed_capital or economics.get("seed_equity") or 10000.0,
                    dataset_meta=doc.get("dataset") or {},
                    fidelity=doc.get("fidelity") or {},
                )
                q = json.loads(quant.to_json()) if hasattr(quant, "to_json") else None
                if q:
                    overall = q.get("overall") or {}
                    dist = q.get("distribution") or {}
                    row.update({
                        "profit_factor": overall.get("profit_factor"),
                        "win_rate": overall.get("win_rate"),
                        "expectancy_r": dist.get("expectancy_r"),
                        "by_market_direction": (q.get("breakdowns") or {}).get("by_market_direction"),
                        "warnings": [w.get("code") for w in (q.get("warnings") or [])],
                    })
            except Exception as exc:
                row["quant_error"] = f"{type(exc).__name__}: {exc}"
        except Exception as exc:  # 한 전략 실패가 배치를 죽이지 않는다 — 실패는 실패로 기록
            row["error"] = f"{type(exc).__name__}: {exc}"
        # 소스 스냅샷 + 변천사 원장 (성공·실패 무관 — "이 코드로 이 결과"가 기록의 본질)
        try:
            snap = _strategy_source_snapshot(strategy_id, snapshots_root)
            if snap:
                row["source_sha256"] = snap["source_sha256"]
                row["source_snapshot"] = snap["path"]
                _append_history(history_root, strategy_id, {
                    "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "source_sha256": snap["source_sha256"],
                    "source_snapshot": snap["path"],
                    "dataset_id": manifest["dataset_id"],
                    "step_interval": step_interval,
                    "window": {"start": manifest.get("start_date"), "end": manifest.get("end_date")},
                    "symbol": manifest.get("symbol"),
                    "run_id": row.get("run_id"),
                    "candidates": row.get("candidates"),
                    "closes": row.get("closes"),
                    "net_r_sum": row.get("net_r_sum"),
                    "win_rate": row.get("win_rate"),
                    "profit_factor": row.get("profit_factor"),
                    "error": row.get("error"),
                })
        except Exception as exc:
            row["snapshot_error"] = f"{type(exc).__name__}: {exc}"
        rows.append(row)
        done = row.get("error") is None
        logger.warning("batch %d/%d %s %s", index, len(ids), strategy_id,
                       "ok" if done else f"ERROR {row['error']}")
        print(f"[{index}/{len(ids)}] {strategy_id}: "
              + (f"closes={row.get('closes')} net_r={row.get('net_r_sum')}" if done else f"ERROR {row['error']}"),
              flush=True)

    out_root = Path(batches_root)
    out_root.mkdir(parents=True, exist_ok=True)
    out_path = out_root / f"{manifest['dataset_id']}__{step_interval}.json"
    out_path.write_text(json.dumps({
        "batch_version": 2,
        "dataset_id": manifest["dataset_id"],
        "dataset_digest": manifest["digest"],
        "step_interval": step_interval,
        "symbol": manifest.get("symbol"),
        "window": {"start": manifest.get("start_date"), "end": manifest.get("end_date")},
        "rows": rows,
    }, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print(f"batch written: {out_path} ({len(rows)} strategies)", flush=True)
    return out_path


def main() -> None:
    from auto_trade.replay._cli import configure_utf8_console

    configure_utf8_console()
    parser = argparse.ArgumentParser(description="R2 strategy scorecard batch")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--strategies", default="", help="comma ids (default: all weapons)")
    parser.add_argument("--runs-root", default=DEFAULT_RUNS_ROOT)
    parser.add_argument(
        "--batches-root",
        default=DEFAULT_BATCHES_ROOT,
        help="batch JSON/snapshot output root (parallel callers must use separate roots)",
    )
    parser.add_argument("--step", default="5m", help="replay step interval (기본 5m — 최단 레그 대기 900s 도 관측되는 실측 판정값)")
    args = parser.parse_args()
    ids = [s.strip() for s in args.strategies.split(",") if s.strip()] or None
    run_batch(
        args.dataset,
        strategy_ids=ids,
        runs_root=args.runs_root,
        batches_root=args.batches_root,
        step_interval=args.step,
    )


if __name__ == "__main__":
    main()
