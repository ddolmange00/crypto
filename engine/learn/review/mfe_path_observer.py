"""IMP-356: MFE-path 관측 인프라 — 보유 중 favorable_r 궤적 기록 (순수 관측).

IMP-357~360 enforce 임계(MFE_R 분포·R-도달률·giveback·시간대별 회복률)를 **데이터로**
결정하기 위한 시계열 기록 계층. 차단/청산/사이징 변경 일절 없음 — 기록만 한다.

설계:
- position_monitor 5초 틱마다 호출되므로 throttle 로 기록 폭주 차단(같은 키 N초 미만 + 동일
  age bucket 이면 skip; age bucket(0.1 단위) 전환 시엔 즉시 기록해 궤적 해상도 보존).
- 최종 mfe_pct/mae_pct/net_r/volatility_zone/regime 은 **청산 trade_log 에 이미 있으므로**
  여기선 시계열 current_r 궤적만 남기고 분석 시 decision_id/pair_id 로 join 한다(배관 최소).
- **디스크 write 는 백그라운드 daemon writer 스레드**(Codex S2 해소): monitor hot-path 는
  큐에 put_nowait(논블로킹·~μs)만 하고 SL/TP 판정을 위해 파일 I/O 를 절대 기다리지 않는다.
  큐 가득(드롭)/write 실패 모두 fail-soft — 관측 누락이 매매에 영향 주지 않음.
- fail-soft: 기록 실패가 매매 경로에 절대 영향 주지 않음(예외 삼킴).

flag: ``CRYPTO_MFE_PATH_OBSERVER_ENABLED`` default ON(관측은 무해). OFF 면 완전 no-op.
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Optional

from engine.time_utils import iso_now_kst

from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical
_DEFAULT_PATH = PROJECT_ROOT / "reports" / "mfe_path.jsonl"
_lock = threading.Lock()
# 키별 마지막 기록 상태 (last_ts_mono, last_age_bucket) — throttle 용. closed 포지션 키는
# purge 되지 않으므로(Codex S3) 상한 초과 시 일괄 정리 — throttle 재구축은 무해(다음 틱 재기록).
_last_record: dict = {}
_MAX_TRACKED_KEYS = 500

# Codex S2: hot-path I/O 제거 — write 는 백그라운드 daemon writer 가 큐에서 drain.
_write_queue: "queue.Queue" = queue.Queue(maxsize=10000)
_writer_thread: Optional[threading.Thread] = None
_writer_lock = threading.Lock()


def _writer_loop() -> None:
    while True:
        item = _write_queue.get()
        try:
            rec, path = item
            p = path if isinstance(path, Path) else (Path(path) if path else _DEFAULT_PATH)
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001 — write 실패는 관측 누락일 뿐 매매 무영향
            pass
        finally:
            _write_queue.task_done()


def _ensure_writer() -> None:
    global _writer_thread
    if _writer_thread is not None and _writer_thread.is_alive():
        return
    with _writer_lock:
        if _writer_thread is not None and _writer_thread.is_alive():
            return
        _writer_thread = threading.Thread(
            target=_writer_loop, name="mfe-path-writer", daemon=True
        )
        _writer_thread.start()


def flush(timeout: float = 2.0) -> bool:
    """큐에 쌓인 기록이 전부 디스크에 써질 때까지 대기(테스트/종료용). 완료면 True.

    daemon writer 라 프로세스 종료 시 미처리분 손실 가능 → atexit 에서 호출(best-effort).
    """
    end = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < end:
        if _write_queue.unfinished_tasks == 0:
            return True
        time.sleep(0.005)
    return _write_queue.unfinished_tasks == 0


atexit.register(flush)


def mfe_path_observer_enabled() -> bool:
    return os.getenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _throttle_interval_sec() -> float:
    try:
        return float(os.getenv("CRYPTO_MFE_PATH_THROTTLE_SEC", "30") or 30)
    except (TypeError, ValueError):
        return 30.0


def reset_throttle_state() -> None:
    """테스트/재시작용 — throttle 상태 초기화."""
    with _lock:
        _last_record.clear()


def record_mfe_path_point(
    *,
    symbol: str,
    signal_engine: str = "",
    trade_style: str = "",
    side: str = "",
    hold_minutes: Optional[int] = None,
    max_hold: Optional[int] = None,
    current_r: Optional[float] = None,
    current_pnl_pct: Optional[float] = None,
    tp1_hit: bool = False,
    time_stop_due: bool = False,
    decision_id: str = "",
    pair_id: str = "",
    mode: str = "",
    native_max_hold: Optional[int] = None,
    ats_runner: Optional[bool] = None,
    ats_reason: str = "",
    runner_state: str = "",
    path: Optional[Path] = None,
    _now_mono: Optional[float] = None,
) -> bool:
    """궤적 한 점을 JSONL 에 append. 기록했으면 True, throttle/비활성/실패면 False.

    throttle: 같은 키(decision_id|symbol:side) 마지막 기록 후 interval 미만 AND 동일 age
    bucket 이면 skip. age bucket 전환은 즉시 기록(+R 도달·되돌림 순간 누락 방지).
    """
    if not mfe_path_observer_enabled():
        return False

    # 함수 전체 fail-soft (Codex S3): throttle 키/age 계산·조립·큐 put 까지 전 구간을 감싸
    # 어떤 malformed 입력(hold_minutes/max_hold 비수치 등)이나 큐 Full 예외도 호출부(매매
    # 경로)로 전파되지 않는다. S2: 디스크 write 는 백그라운드 writer 가 담당(논블로킹 put_nowait).
    try:
        key = decision_id or f"{symbol}:{side}"
        now = _now_mono if _now_mono is not None else time.monotonic()
        interval = _throttle_interval_sec()
        age_frac = (
            (hold_minutes / max_hold)
            if (max_hold and max_hold > 0 and hold_minutes is not None)
            else None
        )
        bucket = int(age_frac * 10) if age_frac is not None else None

        with _lock:
            if len(_last_record) > _MAX_TRACKED_KEYS:  # 무한성장 방지(throttle 재구축은 무해)
                _last_record.clear()
            last = _last_record.get(key)
            if last is not None:
                last_ts, last_bucket = last
                if (now - last_ts) < interval and bucket == last_bucket:
                    return False  # throttle skip
            _last_record[key] = (now, bucket)

        rec = {
            "ts": iso_now_kst(),
            "symbol": str(symbol or ""),
            "signal_engine": str(signal_engine or ""),
            "trade_style": str(trade_style or ""),
            "side": str(side or ""),
            "hold_minutes": int(hold_minutes) if hold_minutes is not None else None,
            "max_hold": int(max_hold) if max_hold is not None else None,
            "age_fraction": round(age_frac, 4) if age_frac is not None else None,
            "current_r": round(float(current_r), 4) if current_r is not None else None,
            "current_pnl_pct": (
                round(float(current_pnl_pct), 4) if current_pnl_pct is not None else None
            ),
            "tp1_hit": bool(tp1_hit),
            "time_stop_due": bool(time_stop_due),
            "decision_id": str(decision_id or ""),
            "pair_id": str(pair_id or ""),
            # venue(mode) 기록 — enforce 검증 시 paper(클린) vs binance_virtual(가짜SL) 궤적 분리용
            # (codex: path row venue 미기록 → binance_virtual 분석 오염). 미주입 시 "".
            "mode": str(mode or ""),
            # 적응형 시간제한 결정 관측 — enforce 검증용(연장 vs native 결과 비교). max_hold 는
            # override 後 effective, native_max_hold 는 override 前. ats_runner=RUNNER 판정.
            "native_max_hold": int(native_max_hold) if native_max_hold is not None else None,
            "ats_runner": bool(ats_runner) if ats_runner is not None else None,
            "ats_reason": str(ats_reason or ""),
            # precedence SSOT(2026-06-12): 통합 RUNNER/EXHAUSTION/NEUTRAL 판정. ats_runner(bool)와
            # 나란히 기록해 임계 drift(독립 모듈 불일치) 빈도 측정. "" = 미산출.
            "runner_state": str(runner_state or ""),
        }
        _ensure_writer()
        target = path if isinstance(path, Path) else (Path(path) if path else _DEFAULT_PATH)
        _write_queue.put_nowait((rec, target))  # 논블로킹 — 큐 가득(Full)이면 드롭(fail-soft)
        return True
    except Exception:  # noqa: BLE001 — 관측 전 구간 실패는 매매 경로에 영향 없음
        return False
