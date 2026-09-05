#!/usr/bin/env python3
"""Kaggle 외부 백테스트 오케스트레이터 — 패키징→업로드→발사→회수 (대표님 원클릭용).

로컬 CPU를 태우지 않고 캐글 CPU 커널에서 19전략 성적표를 뽑아, 결과 JSON만
data/replay/batches/ 로 되가져와 desk 전략 카드가 소비하게 한다.

반출 안전: auto_trade 소스는 공개 시장데이터 전용(계정·주문·서명 표면 0, 비밀 하드코딩 0 —
2026-08-02 grep 검증), 데이터셋은 Binance 공개 아카이브 재포장이다. 캐글 dataset/kernel 은
계정 기본 private 로 만든다.

사용 (프로젝트 루트에서):
  python3 scripts/replay/kaggle/launch.py package            # tar + metadata 생성
  python3 scripts/replay/kaggle/launch.py upload             # dataset 4+1종 업로드(첫회 create/이후 version)
  python3 scripts/replay/kaggle/launch.py bench              # 캐글 CPU ms/tick 실측 커널 발사
  python3 scripts/replay/kaggle/launch.py launch BTCUSDT --ms-per-tick 400   # 본 배치 발사(벤치값 입력)
  python3 scripts/replay/kaggle/launch.py pull               # 완료 커널 성적표 회수·병합
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
KROOT = ROOT / "data" / "replay" / "kaggle"
KERNEL_SRC = ROOT / "scripts" / "replay" / "kaggle"
BATCHES = ROOT / "data" / "replay" / "batches"
USER = "ddolmange"
STEP = "5m"
TICKS_12M = 105_120  # 365d @ 5m
KERNEL_BUDGET_H = 11.0  # 캐글 12h 제한에서 1h 안전 마진

DATASETS_12M = {
    "BTCUSDT": "BTCUSDT_2025-07-31_2026-07-30_a8b0909eb60f",
    "ETHUSDT": "ETHUSDT_2025-07-31_2026-07-30_bd0ff1029a1b",
    "SOLUSDT": "SOLUSDT_2025-07-31_2026-07-30_0668e3a04862",
    "XRPUSDT": "XRPUSDT_2025-07-31_2026-07-30_5d4cac299c76",
}
ALL_STRATEGIES = [
    "A5_htf_day_pullback", "A6_breakdown_short_swing", "A_pullback_swing",
    "BM1_momentum_burst_scalp", "BM2_vol_contraction_scalp", "BM3_day5m_transition_day",
    "B_breakout_day", "C1_topping_reversal_swing", "C2_bear_continuation_swing",
    "L1_fvg_reclaim_day", "L2_naked_poc_magnet_scalp", "L3_trendline_bounce_day",
    "L4_scalp3m_mr_scalp", "RF1_band_fade_scalp", "RF3_crowd_fade_scalp",
    "RF4_funding_fade_scalp", "RF6_lsr_flat_funding_scalp", "R_gex_reversal_scalp",
    "S_sweep_reversal_swing",
]


def _kaggle(*args: str) -> str:
    cmd = [sys.executable, "-m", "kaggle.cli"] if _module_cli() else ["kaggle"]
    proc = subprocess.run([*cmd, *args], capture_output=True, text=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0 and "already exists" not in out and "409" not in out:
        raise RuntimeError(f"kaggle {' '.join(args)} failed:\n{out}")
    return out


def _module_cli() -> bool:
    return shutil.which("kaggle") is None


def _meta(folder: Path, slug: str, title: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    # 구 아카이브 잔재 제거 — 남겨두면 version 업로드에 tar.gz 가 섞여 auto-extract 가 재발한다
    for stale in list(folder.glob("*.tar.gz")) + list(folder.glob("*.bin")):
        stale.unlink()
    (folder / "dataset-metadata.json").write_text(json.dumps({
        "title": title, "id": f"{USER}/{slug}", "licenses": [{"name": "CC0-1.0"}],
    }, indent=2))


def cmd_package() -> None:
    code_dir = KROOT / "code_pkg"
    _meta(code_dir, "crypto-replay-code", "crypto-replay-code")
    with tarfile.open(code_dir / "auto_trade_src.bin", "w:gz") as tf:
        tf.add(ROOT / "00_auto_trade" / "src" / "auto_trade", arcname="auto_trade")
    print("packaged: code")
    jul_dir = KROOT / "data_btc_jul"
    _meta(jul_dir, "crypto-replay-data-btc-jul", "crypto-replay-data-btc-jul")
    src = ROOT / "data" / "replay" / "datasets" / "BTCUSDT_2026-07-01_2026-07-30_3c5a186bee3f"
    with tarfile.open(jul_dir / "dataset_btc_jul.bin", "w:gz") as tf:
        tf.add(src, arcname=src.name)
    print("packaged: bench data (BTC Jul 30d)")
    for symbol, ds in DATASETS_12M.items():
        folder = KROOT / f"data_{symbol.lower()}_12m"
        slug = f"crypto-replay-data-{symbol.lower()}-12m"
        _meta(folder, slug, slug)
        with tarfile.open(folder / f"dataset_{symbol.lower()}_12m.bin", "w:gz") as tf:
            tf.add(ROOT / "data" / "replay" / "datasets" / ds, arcname=ds)
        print(f"packaged: {symbol} 12m")


def cmd_upload(only: str = "") -> None:
    for folder in sorted(KROOT.iterdir()):
        if not (folder / "dataset-metadata.json").exists():
            continue
        if only and only not in folder.name:
            continue
        if not any(folder.glob("*.bin")):
            print(f"skip {folder.name}: no .bin payload (package 먼저)")
            continue
        # create 는 신규일 때만 성공한다 — 그 외 어떤 사유든 version(기존 갱신)으로 폴백하고,
        # 둘 다 실패했을 때만 두 출력 전문을 그대로 보여준다(원인 은폐 금지).
        try:
            out = _kaggle("datasets", "create", "-p", str(folder))
            ok = "being created" in out or "successfully" in out.lower()
        except RuntimeError as exc:
            out, ok = str(exc), False
        if not ok:
            try:
                out = _kaggle("datasets", "version", "-p", str(folder), "-m", "refresh .bin payload")
            except RuntimeError as exc:
                print(f"FAILED {folder.name}:\n{exc}")
                continue
        print(f"uploaded: {folder.name}: {out.strip().splitlines()[-1] if out.strip() else 'ok'}")


def _push_kernel(folder: Path, slug: str, code_file: str, sources: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "kernel-metadata.json").write_text(json.dumps({
        "id": f"{USER}/{slug}", "title": slug, "code_file": code_file,
        "language": "python", "kernel_type": "script", "is_private": "true",
        "enable_gpu": "false", "enable_internet": "false",
        "dataset_sources": sources, "competition_sources": [], "kernel_sources": [],
    }, indent=2))
    print(_kaggle("kernels", "push", "-p", str(folder)).strip())


def cmd_bench() -> None:
    folder = KROOT / "kernel_bench"
    _prep(folder, KERNEL_SRC / "kernel_bench.py")
    _push_kernel(folder, "crypto-replay-bench", "kernel_bench.py",
                 [f"{USER}/crypto-replay-code", f"{USER}/crypto-replay-data-btc-jul"])
    print("bench kernel pushed — 상태: python3 scripts/replay/kaggle/launch.py pull")


def _prep(folder: Path, src: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / src.name
    shutil.copy(src, dest)
    return dest


def cmd_launch(symbol: str, ms_per_tick: float) -> None:
    DATASETS_12M[symbol]  # noqa: B018 — 부수효과(검증/출력) 유지, 미사용 바인딩 제거(ruff F841 sweep 2026-09-05)
    slug_data = f"crypto-replay-data-{symbol.lower()}-12m"
    per_strategy_h = TICKS_12M * ms_per_tick / 1000 / 3600
    per_kernel = max(1, int(KERNEL_BUDGET_H // per_strategy_h))
    if per_strategy_h > KERNEL_BUDGET_H:
        print(f"⚠️ 전략당 {per_strategy_h:.1f}h > 커널 예산 {KERNEL_BUDGET_H}h — 12h 초과 위험. step 상향 또는 기간 분할 필요.")
        return
    chunks = [ALL_STRATEGIES[i:i + per_kernel] for i in range(0, len(ALL_STRATEGIES), per_kernel)]
    print(f"{symbol}: 전략당 {per_strategy_h:.1f}h → 커널당 {per_kernel}전략 × {len(chunks)}커널")
    template = (KERNEL_SRC / "kernel_batch_template.py").read_text()
    for index, chunk in enumerate(chunks, start=1):
        slug = f"crypto-replay-{symbol.lower()}-12m-c{index:02d}"
        folder = KROOT / f"kernel_{symbol.lower()}_c{index:02d}"
        folder.mkdir(parents=True, exist_ok=True)
        body = (template
                .replace("{{DATA_SLUG}}", slug_data)
                .replace("{{DATA_TAR}}", f"dataset_{symbol.lower()}_12m.bin")
                .replace("{{CHUNK}}", ",".join(chunk))
                .replace("{{STEP}}", STEP))
        (folder / "kernel_batch.py").write_text(body)
        _push_kernel(folder, slug, "kernel_batch.py",
                     [f"{USER}/crypto-replay-code", f"{USER}/{slug_data}"])
    print(f"{len(chunks)}커널 발사 — 회수: python3 scripts/replay/kaggle/launch.py pull")


def cmd_pull() -> None:
    BATCHES.mkdir(parents=True, exist_ok=True)
    listing = _kaggle("kernels", "list", "--mine")
    slugs = [line.split()[0].split("/", 1)[1] for line in listing.splitlines()
             if line.strip().startswith(f"{USER}/crypto-replay")]
    for slug in slugs:
        status = _kaggle("kernels", "status", f"{USER}/{slug}")
        state = status.strip().splitlines()[-1] if status.strip() else "?"
        print(f"{slug}: {state}")
        if "COMPLETE" not in status.upper():
            continue
        dest = KROOT / "outputs" / slug
        dest.mkdir(parents=True, exist_ok=True)
        _kaggle("kernels", "output", f"{USER}/{slug}", "-p", str(dest))
        for name in ("bench.json",):
            if (dest / name).exists():
                print(f"  {name}: {(dest / name).read_text().strip()}")
        merged = 0
        for jf in dest.glob("batches/*.json"):
            partial = json.loads(jf.read_text())
            target = BATCHES / jf.name
            if target.exists():
                base = json.loads(target.read_text())
                have = {r["strategy_id"]: r for r in base["rows"]}
                for row in partial["rows"]:
                    have[row["strategy_id"]] = row
                base["rows"] = sorted(have.values(), key=lambda r: r["strategy_id"])
                target.write_text(json.dumps(base, ensure_ascii=False, indent=2, sort_keys=True))
            else:
                shutil.copy(jf, target)
            merged += 1
        if merged:
            print(f"  merged {merged} scorecard file(s) → {BATCHES}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["package", "upload", "bench", "launch", "pull"])
    parser.add_argument("symbol", nargs="?", default="BTCUSDT")
    parser.add_argument("--ms-per-tick", type=float, default=None)
    args = parser.parse_args()
    if args.command == "package":
        cmd_package()
    elif args.command == "upload":
        cmd_upload()
    elif args.command == "bench":
        cmd_bench()
    elif args.command == "launch":
        if args.ms_per_tick is None:
            raise SystemExit("--ms-per-tick 필요 (bench 결과의 ms_per_tick)")
        cmd_launch(args.symbol.upper(), args.ms_per_tick)
    elif args.command == "pull":
        cmd_pull()


if __name__ == "__main__":
    main()
