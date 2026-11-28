"""데이터 신선도 상태판 (2026-10-25 정민님 "현황을 꺼져있는지 안꺼져있는지 모르겠고 … 체계화", "연구할 때 사용되는 모든
데이터들이 완벽하게 수집되고 계산되어야").

무엇: 연구·데스크가 읽는 원천마다 "마지막 자료 시각"을 원천 자신의 기록(레이크 manifest·JSON 행·피드 `at`)에서 읽고,
  기대 주기와 비교해 OK / 지연 / 정지로 판정한다. 커맨더 실행 기록(runs.jsonl 끝부분)에서 crypto job별 마지막 시작·
  종료·결과와 연속 건너뜀도 모은다. 파일 mtime이 아니라 자료 시각으로 판정한다 — 성공(rc 0)으로 끝났는데 자료가
  안 늘어난 실패(10-22~25 맥락 갱신 0회, TERDIEN sklearn 실패)를 잡으려는 것이다.
쓰기: data/runtime_v3/deskfeed/data_health.json 하나를 덮어쓴다(작음, 저장 행 z). 읽기 전용 외에 부작용 없음.
종료 코드: 0 = 필수 원천 전부 OK · 1 = 필수 원천 지연/정지 있음(커맨더 실행 기록에 실패로 남는다).
기대 주기: 각 원천의 발행 주기 + 수집 주기에서 나온 운영 한도다(아래 SOURCES 표의 근거 열).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAKE = ROOT / "data" / "lake"
FEED = ROOT / "data" / "runtime_v3" / "deskfeed"
RUNS = ROOT.parent / "control" / "orchestrator" / "runs.jsonl"
HOLDS = ROOT.parent / "control" / "ops" / "holds.json"
OUT = FEED / "data_health.json"
SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB"]
H = 3600
DAY = 86400

# (id, 한국어 이름, 묶음, 필수 여부, 최대 허용 나이 초, 근거)
#  - 일별 파일(data.binance.vision)은 UTC 하루가 끝난 뒤 발행 → 어제 끝까지가 정상. 6h 갱신 + 발행 지연 → 2.5일.
#  - 펀딩은 월 파일만 발행되지만 이번 달은 공개 REST로 같은 스트림에 채운다(crypto_etl funding-rest) → 정산 8h + 갱신 6h.
LAKE_STREAMS = [
    ("bars_1m", "1분봉", True, int(2.5 * DAY), "일별 파일 · 6시간 갱신"),
    ("mark_1m", "마크 1분봉", True, int(2.5 * DAY), "일별 파일 · 6시간 갱신"),
    ("open_interest_hist_1m", "미결제약정 5분", True, int(2.5 * DAY), "일별 파일 · 6시간 갱신"),
    ("positioning_1m", "롱숏 비율", True, int(2.5 * DAY), "일별 파일 · 6시간 갱신"),
    ("funding_1m", "펀딩", True, 16 * H, "8시간 정산 · 이번 달은 REST 보충 · 6시간 갱신"),
]
# JSON 원천: (상대 경로, 행 목록 키, 시각 키, 이름, 필수, 허용 나이, 근거)
JSON_SOURCES = [
    ("options/dvol_btc.v1.json", "rows", "at_us", "DVOL BTC", True, 8 * H, "1시간봉 · 6시간 갱신"),
    ("options/dvol_eth.v1.json", "rows", "at_us", "DVOL ETH", True, 8 * H, "1시간봉 · 6시간 갱신"),
    ("sentiment/fear_greed.v1.json", "rows", "available_at_us", "공포탐욕", True, 2 * DAY, "일 1회 · 6시간 갱신"),
    ("liquidity/stablecoin_supply.v1.json", "rows", "available_at_us", "스테이블코인 공급", True, 2 * DAY, "일 1회 · 6시간 갱신"),
    ("positioning/cftc_tff_btc.v1.json", "rows", "available_at_us", "CFTC BTC", True, 10 * DAY, "주 1회(금) 발표"),
    ("positioning/cftc_tff_eth.v1.json", "rows", "available_at_us", "CFTC ETH", True, 10 * DAY, "주 1회(금) 발표"),
    ("macro/macro_calendar.v1.json", "events", None, "경제 일정", True, 26 * H, "하루 1회 갱신(파일 시각)"),
    ("macro/us_macro_daily.v1.json", "series", None, "미국 지표 일간", True, 3 * H, "매시 갱신(파일 시각)"),
    # 서프라이즈 행은 발표가 있을 때만 생긴다(행 시각은 마지막 발표) → 하루 1회 재계산 여부를 파일 시각으로 본다
    ("macro/macro_surprise.v1.json", "rows", None, "지표 서프라이즈", True, 26 * H, "하루 1회 재계산(파일 시각)"),
] + [(f"cross_venue/oi_aggregate_{s.lower()}.v1.json", "rows", "available_at_us", f"합산 미결제 {s}", True, 8 * H, "6시간 갱신") for s in SYMS] \
  + [(f"cross_venue/oi_funding_{s.lower()}.v2.json", "rows", "available_at_us", f"거래소별 OI·펀딩 {s}", True, 8 * H, "6시간 갱신") for s in SYMS]
# 데스크 피드: (상대 경로 또는 폴더/*, 이름, 허용 나이, 근거) — 데스크가 꺼져 있으면(커맨더 보류) 판정 '보류'
FEED_SOURCES = [
    ("market.json", "시장 요약", 15 * 60, "5분"),
    ("sym/*.json", "심볼 차트", 15 * 60, "5분"),
    ("breakout_v3/model.json", "돌파 섀도우 엔진", 30 * 60, "5분(엔진 실행마다)"),
    ("zone3_sp/model.json", "지지 눌림 섀도우 엔진", 30 * 60, "5분(엔진 실행마다)"),
    ("shadow_mix/model.json", "섀도우 섞음 계좌", 30 * 60, "5분(엔진 실행마다)"),
    ("signals/*.json", "검증 신호", 45 * 60, "15분"),
    ("forecast/*.json", "방향 예측", 45 * 60, "15분"),
    ("liq/*.json", "청산 지도", 3 * H, "60분"),
    ("hl_whales.json", "고래 포지션", 45 * 60, "15분"),
    ("news.json", "뉴스", 45 * 60, "15분"),
    ("book/*.json", "오더북 중계", 60, "0.45초"),
    ("liq_prints/[A-Z]*.json", "청산 체결", 5 * 60, "5초"),
]


def read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def verdict(age: float | None, limit: int) -> str:
    if age is None:
        return "없음"
    return "OK" if age <= limit else ("지연" if age <= 3 * limit else "정지")


def lake_rows(now: float) -> list[dict]:
    m = read_json(LAKE / "_manifests" / "binance_um.json") or {"series": []}
    last = {}
    for s in m["series"]:
        f0 = s["files"][0]["path"].replace("\\", "/").split("/") if s.get("files") else None
        if f0 and len(f0) >= 3:
            last[(f0[1], f0[2])] = int(s["max_open_time_us"]) / 1e6 + 60  # 마지막 1분 행이 닫힌 시각
    out = []
    for stream, name, req, limit, why in LAKE_STREAMS:
        for sym in SYMS:
            t = last.get((sym, stream))
            age = now - t if t else None
            out.append(dict(group="레이크", id=f"lake/{sym}/{stream}", name=f"{name} {sym}", required=req, last=t, age_s=age,
                            limit_s=limit, basis=why, verdict=verdict(age, limit)))
    return out


def json_rows(now: float) -> list[dict]:
    out = []
    for rel, key, tkey, name, req, limit, why in JSON_SOURCES:
        p = LAKE / rel
        doc = read_json(p)
        t = None
        if doc is not None:
            if tkey:
                ts = [r.get(tkey) for r in doc.get(key, []) if r.get(tkey)]
                t = max(ts) / 1e6 if ts else None
                if t and rel.startswith("options/dvol"):
                    t += H  # 1시간봉 시작 시각 → 종가가 알려지는 시각
            else:
                t = p.stat().st_mtime
        age = now - t if t else None
        out.append(dict(group="맥락", id=rel, name=name, required=req, last=t, age_s=age, limit_s=limit, basis=why, verdict=verdict(age, limit)))
    return out


def feed_rows(now: float, desk_held: bool) -> list[dict]:
    out = []
    for rel, name, limit, why in FEED_SOURCES:
        paths = sorted((FEED / rel.split("/")[0]).glob(rel.split("/")[1])) if "*" in rel else [FEED / rel]
        ts = []
        for p in paths:
            doc = read_json(p) if p.suffix == ".json" else None
            at = doc.get("at") if isinstance(doc, dict) else None
            ts.append(float(at) if isinstance(at, (int, float)) and at > 1e9 else (p.stat().st_mtime if p.exists() else None))
        known = [t for t in ts if t]
        t = min(known) if known and len(known) == len(ts) else None  # 하나라도 없거나 낡으면 가장 오래된 것으로
        age = now - t if t else None
        v = "보류" if desk_held else verdict(age, limit)
        out.append(dict(group="데스크", id=f"deskfeed/{rel}", name=name, required=False, last=t, age_s=age, limit_s=limit,
                        basis=why, verdict=v, files=len(paths)))
    return out


def job_rows(now: float, tail_bytes: int = 6_000_000) -> list[dict]:
    try:
        with open(RUNS, "rb") as f:
            f.seek(max(0, os.path.getsize(RUNS) - tail_bytes))
            lines = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return []
    jobs: dict[str, dict] = {}
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        j = r.get("job") or ""
        if not j.startswith("crypto-"):
            continue
        d = jobs.setdefault(j, dict(group="작업", id=j, name=j, last_start=None, last_done=None, last_rc=None, skips_in_row=0, skip_reason=None))
        ts = datetime.fromisoformat(r["ts"]).timestamp()
        ev = r.get("event")
        if ev == "start":
            d["last_start"] = ts
            d["skips_in_row"] = 0
        elif ev in ("done", "failed", "timeout"):
            d["last_done"], d["last_rc"] = ts, r.get("returncode", 1 if ev != "done" else None)
        elif ev == "skipped":
            d["skips_in_row"] += 1
            d["skip_reason"] = r.get("reason")
    for d in jobs.values():
        held = bool(d["skip_reason"] and "커맨더센터" in d["skip_reason"])
        if held and d["skips_in_row"]:
            d["verdict"] = "보류"
        elif d["skips_in_row"] >= 2:
            d["verdict"] = "건너뜀"
        elif d["last_rc"] not in (0, None):
            d["verdict"] = "실패"
        else:
            d["verdict"] = "OK"
    return sorted(jobs.values(), key=lambda d: d["id"])


def main() -> int:
    ap = argparse.ArgumentParser(description="데이터 신선도 상태판")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    now = time.time()
    holds = read_json(HOLDS) or {}
    desk_held = any(k.startswith("crypto/") and "dashboard" in k for k in holds)
    rows = lake_rows(now) + json_rows(now) + feed_rows(now, desk_held)
    jobs = job_rows(now)
    bad = [r for r in rows if r["required"] and r["verdict"] != "OK"]
    doc = {"at": int(now), "ok": not bad, "bad": [r["id"] for r in bad], "sources": rows, "jobs": jobs}
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, OUT)
    if not args.quiet:
        fmt = lambda s: "—" if s is None else (f"{s / 60:.0f}분" if s < 2 * H else (f"{s / H:.1f}시간" if s < 2 * DAY else f"{s / DAY:.1f}일"))
        stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).astimezone().strftime("%m-%d %H:%M") if t else "—"
        for r in rows:
            print(f"{r['verdict']:<3} {r['group']:<3} {r['name']:<18} 마지막 {stamp(r['last'])} · 나이 {fmt(r['age_s']):>7} · 한도 {fmt(r['limit_s'])} ({r['basis']})")
        for j in jobs:
            print(f"{j['verdict']:<3} 작업  {j['id']:<26} 시작 {stamp(j['last_start'])} · 결과 {j['last_rc']} · 연속 건너뜀 {j['skips_in_row']}")
        print(f"필수 원천 {len([r for r in rows if r['required']])}개 중 이상 {len(bad)}개")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
