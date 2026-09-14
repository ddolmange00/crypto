#!/usr/bin/env python3
"""단일 리플레이 러너 — Backtest 런처가 서브프로세스로 부르는 얇은 진입점.

**이 파일이 크립토 프로젝트 안에 있는 이유**: 엔진은 각 프로젝트에 남는다는 런처의 계약
(``replay/adapters/base.py``) 때문이다. 백테스트의 가치는 *봇의 실제 코드*를 과거에 재생하는
데 있으므로, 엔진을 런처로 옮기면 그것은 실코드가 아니라 복사본이 되고 백테스트 결과와 실전
동작이 갈라진다. 런처는 이 스크립트를 **부르기만** 한다.

**재구현 0**: 아래는 전부 기존 함수 호출이다. ``load_dataset`` · ``bar_close_times`` ·
``driver._run_id`` · ``run_replay`` · ``build_quant_report`` — 새로 계산하는 로직은 없다.

**run_id 를 미리 확정한다**: ``driver._run_id`` 는 벽시계를 쓰지 않는 순수 함수이므로
실행 전에 계산할 수 있다. 크립토 desk 는 이것을 몰라 runs/ 디렉터리 mtime 으로 **추측**하고
("run_id 는 실행 전 미정" 이라 주석에 적혀 있다), 그 추측은 동시 1런 계약에 의존한다.
여기서는 생산자가 run_id 와 총 틱 수를 **선언**해 handle 파일에 먼저 쓴다 — 런처가
``RunHandle(run_id, total_units)`` 를 추측 없이 반환할 수 있게.

**진행률 분모도 정확해진다**: ``bar_close_times(step)`` 의 길이가 곧 tick_count 다. desk 의
``span_days*86400//step`` 추정(주석이 "run_replay 기본과 다르면 표시만 어긋남"이라 인정)을
대체한다.

실행:
    crypto/.venv-win/Scripts/python.exe -X utf8 scripts/replay/run_one.py \\
        --dataset <abs> --runs-root <abs> --handle <abs.json> [--bundle f.json|--strategy id] [--step 5m]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import traceback
from datetime import UTC, datetime
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SRC = _REPO / "00_auto_trade" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _write_handle(path: Path, payload: dict) -> None:
    """원자적 write — 런처가 반쪽 JSON 을 읽는 일이 없게 temp + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="단일 리플레이 실행")
    p.add_argument("--dataset", required=True, help="데이터셋 디렉터리(절대경로)")
    p.add_argument("--runs-root", required=True,
                   help="런 저장 루트(절대경로). 상대경로면 cwd 에 따라 산출물이 흩어진다")
    p.add_argument("--handle", required=True, help="run_id·진행 상태를 쓸 JSON 경로")
    p.add_argument("--bundle", default=None, help="번들 파일명(bundles/ 안)")
    p.add_argument("--strategy", default=None, help="전략 id (번들 없이 기준 매뉴얼로 실행)")
    # 기본값 리터럴 금지(safety REFUTE S3): 미지정(None)이면 아래에서 드라이버 SSOT
    # (DEFAULT_REPLAY_MANAGE_MODE)로 해석한다 — 드라이버 기본이 바뀌어도 런처가 조용히
    # 다른 축이 되는 이원화 차단. (driver 는 이 시점에 아직 임포트 전이라 직접 참조 불가.)
    p.add_argument("--manage-mode", default=None, choices=("lattice", "playbook_only"),
                   help="08 관리 권한 — 미지정=드라이버 기본(현행 lattice, 라이브 거울) / playbook_only(구 §1-B 매뉴얼 채점)")
    p.add_argument("--step", default="5m",
                   help="틱 간격. 기본 5m — 15m 은 짧은 레그 대기 전략을 관측 0 으로 "
                        "전멸시킨다(2026-08-02 실측, crypto_desk 판정값)")
    a = p.parse_args(argv)

    handle = Path(a.handle)
    dataset_dir = Path(a.dataset)
    runs_root = Path(a.runs_root)

    def fail(stage: str, exc: BaseException) -> int:
        # 실패는 실패로 보이게 — 사유 전문을 남긴다(조용한 빈 화면 금지).
        _write_handle(handle, {
            "phase": "error", "stage": stage,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc()[-2000:],
            "updated_at": _now(),
        })
        print(f"[run_one] 실패({stage}): {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    # ── 1. run_id 와 총 틱 수를 실행 **전에** 확정 ──────────────────────────
    try:
        from auto_trade.research.replay import driver
        from auto_trade.position.models import ManageMode
        from auto_trade.research.replay.bundle import load_bundle_file
        from auto_trade.research.replay.loader import load_dataset

        bundle = None
        if a.bundle:
            bundle = load_bundle_file(_REPO / "data" / "replay" / "bundles" / Path(a.bundle).name)
        elif a.strategy:
            # 단일 전략도 배치와 **같은 기준 매뉴얼**을 쓴다 — 즉석 playbook 을 만들면
            # 같은 내용이 다른 id 로 기록돼 성적표 원장에 두 identity 가 생긴다.
            from auto_trade.research.replay.batch import BASELINE_SCORING_PLAYBOOK
            from auto_trade.research.replay.bundle import StrategyBundle
            bundle = StrategyBundle(
                bundle_id=f"launcher-{a.strategy}@{BASELINE_SCORING_PLAYBOOK.playbook_id}",
                strategy_id=a.strategy,
                playbook=BASELINE_SCORING_PLAYBOOK,
            )

        _write_handle(handle, {"phase": "loading", "dataset": dataset_dir.name,
                               "updated_at": _now()})
        loaded = load_dataset(dataset_dir)
        manifest = loaded.manifest
        ticks = loaded.bar_close_times(a.step)

        # run_replay 가 config 미지정 시 만드는 것과 **똑같이** 만든다(driver.py 실측):
        #   config = RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=(manifest.symbol,))
        # 다르게 만들면 config_digest 가 달라져 미리 계산한 run_id 가 실제와 어긋난다.
        cfg = driver.RuntimeConfig(
            mode=driver.RuntimeMode.SHADOW, symbols=(manifest.symbol,)
        )
        manage_mode = (
            ManageMode(a.manage_mode) if a.manage_mode
            else driver.DEFAULT_REPLAY_MANAGE_MODE
        )

        run_id = driver._run_id(
            manifest_digest=manifest.digest,
            config_digest=cfg.digest,
            bundle=bundle,
            step_interval=a.step,
            warmup_ticks=0,
            tick_count=len(ticks),
            book_model=driver.DEFAULT_BOOK_MODEL,
            mark_price_interval="1m",
            runtime_source_digest=driver.runtime_source_content_digest(),
            manage_mode=manage_mode,
        )
    except Exception as exc:
        return fail("prepare", exc)

    run_dir = runs_root / run_id
    _write_handle(handle, {
        "phase": "running", "run_id": run_id, "total_ticks": len(ticks),
        "run_dir": str(run_dir), "dataset": dataset_dir.name, "step": a.step,
        "bundle": a.bundle, "strategy": a.strategy,
        "started_at": _now(), "updated_at": _now(),
    })
    print(f"[run_one] run_id={run_id} ticks={len(ticks):,} step={a.step}")

    # ── 2. 실행 ─────────────────────────────────────────────────────────────
    try:
        report = driver.run_replay(
            dataset_dir, config=cfg, bundle=bundle,
            runs_root=runs_root, step_interval=a.step,
            manage_mode=manage_mode,
        )
    except Exception as exc:
        return fail("replay", exc)

    # ── 3. 헤지펀드급 지표 병합(실패해도 기본 리포트는 살린다) ─────────────
    quant_error = None
    try:
        from auto_trade.research.replay import report as report_mod
        payload = report.as_document()
        quant = report_mod.build_quant_report(
            runs_root / report.run_id,
            seed_capital=report.economics.seed_equity,
            dataset_meta=payload["dataset"],
            fidelity=payload["fidelity"],
        )
        _ = quant  # driver 가 report.json 을 이미 썼다 — 여기서는 산출 가능 여부만 확인
    except Exception as exc:
        quant_error = f"{type(exc).__name__}: {exc}"

    _write_handle(handle, {
        "phase": "done", "run_id": report.run_id, "total_ticks": len(ticks),
        "run_dir": str(runs_root / report.run_id),
        "report": str(runs_root / report.run_id / driver.REPORT_FILENAME),
        "quant_error": quant_error,
        "updated_at": _now(),
    })
    print(f"[run_one] 완료 run_id={report.run_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
