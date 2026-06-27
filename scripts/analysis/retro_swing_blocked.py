"""봇이 차단한 진입 신호를 *스윙 horizon(24h)* 으로 후행 재평가 — read-only.

shadow_trades.jsonl 의 짧은 horizon(60~90분)으론 본전이어도, 스윙(큰 TF)으론
저점 롱/고점 숏의 큰 움직임 시작일 수 있다. 각 차단 신호의 ts 부터 24h klines
(공개 GET·무서명·정책 허용)로 신호방향 MFE(최대 유리 이동)와 종료 후행을 계산.

block_reason 별 집계 + 'MFE 큰데 막힌 자리'(스윙 기회 놓침 후보) 식별. 봇 무변경.
"""
import json
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)

SHADOW = str(Settings.shadow_trades_path)
HORIZON_BARS = 24       # 1h 봉 24개 = 24h 스윙
MIN_BARS = 6            # 후행 6h 미만이면 스킵(미래라 데이터 부족)

_kl = {}
def klines(sym):
    if sym in _kl:
        return _kl[sym]
    try:
        url = f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval=1h&limit=300"
        d = json.loads(urllib.request.urlopen(url, timeout=10).read())
        _kl[sym] = [(int(k[0]), float(k[2]), float(k[3]), float(k[4])) for k in d]  # open_ms, high, low, close
    except Exception:
        _kl[sym] = []
    return _kl[sym]

def reason_key(br):
    if "역방향" in br or "misalign" in br:
        return "OBI/펀딩 역방향(반전 의심)"
    if "rvol" in br:
        return "rvol 저변동"
    if "ADX" in br:
        return "ADX 방향성없음"
    if "score" in br:
        return "score 미달"
    return "기타"

rows = [json.loads(l) for l in open(SHADOW) if l.strip()]
agg = defaultdict(list)   # key -> [(mfe, end), ...]
misses = []               # 큰 스윙 놓침 후보
n_eval = 0
for r in rows:
    ts, sym, side = r.get("ts"), r.get("symbol"), r.get("side")
    entry = r.get("would_entry_price")
    br = r.get("block_reason", "?")
    if not (ts and sym and side and entry):
        continue
    try:
        base = int(datetime.fromisoformat(ts).timestamp() * 1000)
    except Exception:
        continue
    kl = klines(sym)
    fut = [k for k in kl if k[0] >= base][:HORIZON_BARS]
    if len(fut) < MIN_BARS:
        continue
    n_eval += 1
    if side == "long":
        mfe = max((k[1] - entry) / entry * 100 for k in fut)   # 최대 high
        end = (fut[-1][3] - entry) / entry * 100
    else:
        mfe = max((entry - k[2]) / entry * 100 for k in fut)   # 최대 low(숏 유리)
        end = (entry - fut[-1][3]) / entry * 100
    key = reason_key(br)
    agg[key].append((mfe, end))
    if mfe >= 2.0:
        misses.append((round(mfe, 1), round(end, 1), sym, side, ts[:16], reason_key(br)))

print(f"차단신호 {len(rows)} 중 24h 스윙 후행 평가 가능 = {n_eval}건 (나머지는 최근=미래라 제외)")
print()
print(f"{'차단 사유':<26} {'n':>4} {'평균MFE':>8} {'평균종료':>8}  {'스윙해석'}")
print("-" * 70)
for k, v in sorted(agg.items(), key=lambda x: -len(x[1])):
    n = len(v); amfe = sum(m for m, _ in v) / n; aend = sum(e for _, e in v) / n
    verdict = "⚠️ 스윙 기회 놓침 의심" if amfe >= 1.5 and aend > 0 else ("정당(스윙도 약함)" if amfe < 1.0 else "혼재")
    print(f"{k:<26} {n:>4} {amfe:>+7.2f}% {aend:>+7.2f}%  {verdict}")

print(f"\n스윙 MFE ≥ 2% 인데 막힌 자리 ({len(misses)}건, 큰 순):")
for m in sorted(misses, reverse=True)[:15]:
    print(f"  MFE {m[0]:+.1f}% 종료 {m[1]:+.1f}% — {m[2]} {m[3]} @ {m[4]} ({m[5]})")
