"""섀도우 엔진 묶음 실행(2026-10-28 정민님 "둘 섞어라 — 매매할 때 전략 하나만 쓰는 사람이 어딨냐").

무엇: 데스크 피드(crypto_desk_feed.run_side_feeds)가 5분마다 이 파일 하나를 분리 실행하고, 이 파일이 섀도우 엔진을 차례로 돌린다.
  1) TERDIEN V3 돌파(scripts/ops/crypto_breakout_v3.py) — 공개 REST 1분봉 캐시(terdien_v2/live) 갱신 포함
  2) ZONE3-SP v1 지지 눌림(scripts/ops/crypto_zone3_sp.py --no-refresh) — 방금 갱신된 캐시만 읽는다
  3) BTC 일봉 20일 신저가 숏(scripts/ops/crypto_turtle_short.py --no-refresh, 10-29 추가) — 캐시 읽기만
  4) BTC 묶음 계좌(scripts/ops/crypto_shadow_mix.py, 10-30 00:00 KST 부터) — 세 엔진의 BTC 거래를 한 계좌로(deskfeed/shadow_mix)
  두 엔진이 같은 캐시 파일을 동시에 쓰지 않게 하려고 차례로 돈다(캐시 쓰기는 같은 tmp 이름 → replace).
각 엔진의 켜기·끄기(desired.json)·잠금·원장·데스크 피드는 그대로 각자 것 — 꺼진 엔진은 그 엔진이 스스로 건너뛴다.
로그: 엔진마다 자기 engine.log(≤ 5MB, 넘으면 새로). 가상 체결만 — 주문·서명·계좌 경로 없음.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINES = (("crypto_breakout_v3.py", "breakout_v3", ()), ("crypto_zone3_sp.py", "zone3_sp", ("--no-refresh",)),
           ("crypto_turtle_short.py", "turtle_short", ("--no-refresh",)))
LOG_CAP = 5 * 10**6
TIMEOUT_S = 240  # 한 엔진이 멈춰도 다음 주기를 막지 않게(정상 실행 4~10초)


def main() -> int:
    rc_all = 0
    for script, work, extra in ENGINES:
        log = ROOT / "data" / "runtime_v3" / work / "engine.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > LOG_CAP:
            log.unlink()
        with open(log, "a", encoding="utf-8") as lf:
            try:
                rc = subprocess.run([sys.executable, str(ROOT / "scripts" / "ops" / script), "--once", *extra], cwd=ROOT,
                                    stdout=lf, stderr=lf, timeout=TIMEOUT_S).returncode
            except subprocess.TimeoutExpired:
                lf.write(f"{script} 시간 초과({TIMEOUT_S}s) — 다음 주기에 다시\n"); rc = 1
        rc_all = rc_all or rc
    try:  # 4) BTC 묶음 계좌(세 엔진 결과를 한 계좌로 — 판단은 안 바꾸고 읽기만)
        sys.path.insert(0, str(ROOT / "scripts" / "ops"))
        import crypto_shadow_mix as MIX
        o = MIX.build(ROOT)
        print(f"{time.strftime('%m-%d %H:%M')} 섞음 계좌 ${o['equity']:,.0f} · 열림 {o['open']} · 대기 {o['pending']} · 재생 열림 {o['replay_open']}", flush=True)
    except Exception as e:  # noqa: BLE001 — 엔진 결과는 이미 기록됨, 섞음 계좌만 이번 주기 건너뜀
        print(f"{time.strftime('%m-%d %H:%M')} 섞음 계좌 실패 {type(e).__name__}: {e}", flush=True); rc_all = rc_all or 1
    return rc_all


if __name__ == "__main__":
    sys.exit(main())
