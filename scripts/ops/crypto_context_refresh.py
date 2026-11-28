"""레이크 원천 자동 갱신(2026-10-22 정민님 "이런 데이터들도 자동수집기 일정에 포함해서 계속 자동수집").

왜: 1분봉·OI만 수동으로 채워지고 롱숏비(9-25)·펀딩(9-30)·DVOL(9-28)·CFTC(10-02)·공포탐욕(10-04)은 수동 명령을
  아무도 다시 돌리지 않아 멈춰 있었다. 데스크 TERDIEN 지표와 연구가 읽는 원천을 한 곳에서 계속 채운다.
무엇(모두 공개 자료 · 키·서명·주문 없음 — AGENTS §2):
  · 레이크(binance_um, data.binance.vision 일별·월별 파일 → 스테이징 → `crypto-runtime lake ingest`):
      bars_1m · mark_1m (plan-download → download → stage --months) /
      open_interest_hist_1m · positioning_1m(metrics 일별) · funding_1m(월별만 발행 — 달이 끝나야 들어온다) (lake context)
      + 이번 달 펀딩은 공개 REST /fapi/v1/fundingRate 로 같은 스트림에 채운다(crypto_etl funding-rest, 10-25)
      각 (심볼, 원천)마다 레이크 마지막 날 다음날부터 어제(UTC)까지. 이미 있으면 건너뛴다.
  · 보조 원천(JSON, 기존 파일에 합쳐 씀): Deribit DVOL BTC·ETH · Alternative.me 공포탐욕 · CFTC TFF BTC·ETH ·
      DefiLlama 스테이블코인 · Bybit/OKX OI·펀딩(v2) → 교차 거래소 OI 합계.
주기: 커맨더 잡 `crypto-context-refresh`(6시간). 한 번에 하나만(잠금 파일). 단계 실패는 기록하고 다음 단계로 간다.
기록: data/runtime_v3/context_refresh/last_run.json (단계별 결과·소요). 계획 JSON은 같은 폴더에 덮어쓴다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / "python" / ".venv" / "Scripts" / "python.exe"
RT = ROOT / "rust" / "target" / "release" / "crypto-runtime.exe"
LAKE = ROOT / "data" / "lake"
WORK = ROOT / "data" / "runtime_v3" / "context_refresh"
LOCK = WORK / "refresh.lock"
SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB"]
CONTEXT_STREAMS = ["open_interest_hist_1m", "positioning_1m", "funding_1m"]
BAR_STREAMS = ["bars_1m", "mark_1m"]
DAY_US = 86400 * 10**6


def utc_day(us: int) -> str:
    return datetime.fromtimestamp(us / 1e6, timezone.utc).strftime("%Y-%m-%d")


def run(args: list, timeout: int = 900) -> tuple[int, str]:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "python" / "src"))
    try:
        p = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timeout {timeout}s"


def etl(*a, timeout: int = 900) -> tuple[int, str]:
    return run([str(PY if PY.is_file() else sys.executable), "-m", "crypto_etl", *a], timeout)


def lake_last_us() -> dict:
    """(symbol, stream) → max_open_time_us from the binance_um manifest (the lake's own record)."""
    m = json.loads((LAKE / "_manifests" / "binance_um.json").read_text(encoding="utf-8"))
    out = {}
    for s in m["series"]:
        f0 = s["files"][0]["path"].replace("\\", "/").split("/") if s.get("files") else None
        if f0 and len(f0) >= 3:
            out[(f0[1], f0[2])] = int(s["max_open_time_us"])
    return out


def ingest(text: str) -> list[str]:
    """Ingest every staging job the ETL output names; returns one result line per job."""
    jobs = sorted(set(re.findall(r'"job_dir":\s*"([^"]+)"', text)))
    res = []
    for j in jobs:
        code, out = run([str(RT), "lake", "ingest", "--job", j.replace("\\\\", "/").replace("\\", "/")], 1800)
        line = next((l for l in out.splitlines() if l.startswith("lake ingest")), out.strip()[-200:])
        res.append(f"{'ok' if code == 0 else f'rc={code}'} {line}")
    return res


def refresh_lake(log: dict) -> None:
    yday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    last = lake_last_us()
    # 1) context streams (metrics daily · fundingRate monthly)
    for sym in SYMS:
        for st in CONTEXT_STREAMS:
            lu = last.get((sym, st))
            if lu is None:
                log[f"{sym}/{st}"] = "레이크에 없음 — 건너뜀"; continue
            first = utc_day(lu + DAY_US) if st != "funding_1m" else utc_day(lu + 8 * 3600 * 10**6)
            if first > yday:
                log[f"{sym}/{st}"] = f"최신({utc_day(lu)})"; continue
            plan = WORK / f"plan_{sym}_{st}.json"
            code, out = etl("lake", "context", "--stream", st, "--symbol", sym, "--from", first, "--through", yday, "--out", str(plan), "--download", "--stage")
            if code != 0 and '"job_dir"' not in out:
                if st == "funding_1m" and code == 1 and '"unavailable_days"' in out:
                    log[f"{sym}/{st}"] = "월 파일 미발행 — 이번 달은 REST 보충(1b)"; continue
                log[f"{sym}/{st}"] = f"rc={code} {out.strip()[-240:]}"; continue
            log[f"{sym}/{st}"] = ingest(out) or f"새 파일 없음({first}~{yday})"
    # 1b) funding of the CURRENT month (monthly archive not published yet) from public REST, same lake stream (10-25)
    for sym in SYMS:
        code, out = etl("funding-rest", "--symbol", sym, "--root", str(ROOT))
        if code != 0:
            log[f"{sym}/funding_1m 이번 달"] = f"rc={code} {out.strip()[-200:]}"; continue
        res = ingest(out)
        log[f"{sym}/funding_1m 이번 달"] = res
        if res and all(r.startswith("ok") for r in res):
            zp = json.loads(out.strip().splitlines()[-1]).get("zip")
            if zp:
                (ROOT / zp).unlink(missing_ok=True)  # 적재 끝난 원본 zip (봉인된 레이크가 증거)
    # 2) bars · mark: one public plan for every symbol, then stage the months that changed
    plan = WORK / "plan_bars.json"
    gap = min(utc_day(last[(s_, "bars_1m")] + DAY_US) for s_ in SYMS if (s_, "bars_1m") in last)
    code, out = etl("lake", "plan-download", "--out", str(plan), "--through", yday, "--gap-from", gap, "--full")  # --full 빈 목록 = 전체 과거 재계획 없음(기본값은 BNB 전체)
    log["bars/plan"] = f"rc={code}"
    if code in (0, 1) and plan.is_file():
        code, out = etl("lake", "download", "--plan", str(plan), timeout=1800)
        log["bars/download"] = f"rc={code} {out.strip()[-160:]}"
        for sym in SYMS:
            for st in BAR_STREAMS:
                lu = last.get((sym, st))
                if lu is None or utc_day(lu + DAY_US) > yday:
                    log[f"{sym}/{st}"] = "최신" if lu else "레이크에 없음"; continue
                m0, m1 = utc_day(lu + DAY_US)[:7], yday[:7]
                code, out = etl("lake", "stage", "--venue", "binance_um", "--symbol", sym, "--stream", st, "--months", m0 if m0 == m1 else f"{m0}..{m1}")
                log[f"{sym}/{st}"] = ingest(out) if '"job_dir"' in out else f"rc={code} {out.strip()[-200:]}"
    code, out = etl("lake", "prune-downloads", "--manifest", str(LAKE / "_manifests" / "binance_um.json"))  # 적재 끝난 zip 정리(DP-9)
    log["download/prune"] = f"rc={code} {out.strip()[-160:]}"


def refresh_json(log: dict) -> None:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d"); wk = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")  # DVOL: through the last CLOSED hour of today
    q = (datetime.now(timezone.utc) - timedelta(days=90)).strftime("%Y-%m-%d"); lr = str(LAKE)
    steps = [("dvol BTC", ["options", "dvol", "--lake-root", lr, "--currency", "BTC", "--start", wk, "--end", tomorrow]),
             ("dvol ETH", ["options", "dvol", "--lake-root", lr, "--currency", "ETH", "--start", wk, "--end", tomorrow]),
             ("공포탐욕", ["fear-greed", "--lake-root", lr]),
             ("CFTC BTC", ["cftc-tff", "--lake-root", lr, "--symbol", "BTC", "--from", q]),
             ("CFTC ETH", ["cftc-tff", "--lake-root", lr, "--symbol", "ETH", "--from", q]),
             ("스테이블코인", ["stablecoin-supply", "--lake-root", lr])]
    steps += [(f"교차 OI·펀딩 {s}", ["cross-venue", "oi-funding", "--lake-root", lr, "--symbol", s, "--start", wk, "--end", today]) for s in SYMS]
    steps += [(f"교차 OI 합계 {s}", ["cross-venue", "oi-aggregate", "--lake-root", lr, "--symbol", s]) for s in SYMS]
    for name, a in steps:
        code, out = etl(*a, timeout=600)
        log[name] = f"{'ok' if code == 0 else f'rc={code}'} {out.strip().splitlines()[-1][:200] if out.strip() else ''}"


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, str(os.getpid()).encode()); os.close(fd)
    except FileExistsError:
        if time.time() - LOCK.stat().st_mtime < 3 * 3600:
            print("다른 갱신이 진행 중 — 건너뜀"); return 0
        LOCK.unlink(missing_ok=True); return main()
    t0 = time.time(); log: dict = {}
    try:
        for name, fn in (("레이크", refresh_lake), ("보조 원천", refresh_json)):
            try:
                fn(log)
            except Exception as e:  # noqa: BLE001 — 단계 실패는 기록하고 다음 단계로
                log[name] = f"실패: {e!r}"
    finally:
        LOCK.unlink(missing_ok=True)
        (WORK / "last_run.json").write_text(json.dumps(dict(at=int(time.time()), seconds=round(time.time() - t0), steps=log), ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in log.items():
        print(k, v)
    subprocess.run([str(PY if PY.is_file() else sys.executable), str(ROOT / "scripts" / "ops" / "crypto_data_health.py"), "--quiet"], cwd=ROOT, timeout=120)  # 상태판 갱신
    bad = [k for k, v in log.items() if isinstance(v, str) and (v.startswith("rc=") or v.startswith("실패"))]
    if bad:
        print("실패 단계: " + ", ".join(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
