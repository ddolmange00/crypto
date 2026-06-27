"""bot_background_admin.py — 대시보드 export·검토준비 알림 admin 함수 (bot.py 에서 추출).

[2026-06-19 P8 Tier4] bot.py(orchestrator) 에서 백그라운드 admin 함수 5종 + 전용 상수 2개를 분리.
공유상태(_state/_state_lock)는 bot_state(leaf) import → bot.py 와 순환 없음.
behavior-preserving: 함수 본문·상수 byte-identical(이동만), logger 채널 "bot" 보존.
호출하는 loop(_dashboard_export_loop 등)은 bot.py 잔류 — bot.py 가 동일 객체 재노출.
"""

from __future__ import annotations

import logging
import os
import time

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
from bot_app.state import _state, _state_lock

logger = logging.getLogger("bot")

_ENFORCE_READY_ALERT_PATH = str(Settings.enforce_ready_alerted_path)  # 경로 SSOT (DATA_LAYER §5-D)
_last_readiness_check_ts: float = 0.0


def _maybe_export_crypto_dashboard() -> None:
    """IMP-277: crypto_dashboard.v2 JSON export (통합 V3 대시보드 입력).
    read-only·행동무관·fail-soft. 비활성: CRYPTO_DASHBOARD_EXPORT_ENABLED=0.
    """
    if os.getenv("CRYPTO_DASHBOARD_EXPORT_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    try:
        from engine.infra.ops.crypto_dashboard_state import export_crypto_dashboard
        # IMP-354 근본수정: 봇 자신의 scan heartbeat(_state.last_scan_at) + 실제 pid 주입 →
        # dashboard loop_running 이 외부 healthcheck.log 대신 실제 scan 루프 신선도로 판정
        # (healthcheck 프로세스 미가동 시 봇 정상인데 '봇 루프 미가동' 오탐 제거).
        with _state_lock:
            _scan_hb = getattr(_state, "last_scan_at", None)
        if hasattr(_scan_hb, "isoformat"):
            _scan_hb = _scan_hb.isoformat()
        export_crypto_dashboard(
            os.getenv("CRYPTO_DASHBOARD_OUT", str(Settings.crypto_dashboard_path)),
            log_path=os.getenv("CRYPTO_LOG_FILE"),
            scan_heartbeat_iso=_scan_hb,
            runtime_pid=os.getpid(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("crypto dashboard export failed: %s", exc)

def _load_alerted_review_codes(path: str) -> set:
    import json as _json
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = _json.load(fh)
        if isinstance(data, list):
            return {str(c) for c in data}
    except (OSError, _json.JSONDecodeError, ValueError):
        pass
    return set()

def _persist_alerted_review_codes(path: str, codes: set) -> None:
    import json as _json
    from pathlib import Path as _Path
    p = _Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(_json.dumps(sorted(codes), ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)

def _format_review_ready_alert(item: dict) -> str:
    topic = item.get("topic") or item.get("code") or "검토 항목"
    current = item.get("current")
    threshold = item.get("threshold")
    hint = item.get("hint") or ""
    lines = [
        "🔔 검토 타이밍 도달",
        f"• {topic}",
        f"• 누적 {current}/{threshold}건 (임계 도달)",
    ]
    if hint:
        lines.append(f"→ {hint}")
    return "\n".join(lines)

def _maybe_alert_review_readiness() -> None:
    """검토 대기열이 ready 로 전환된 항목을 1회 텔레그램으로 알림 (fire-once).

    notification-only·주문/전략 무영향·fail-soft. seen-set 은 디스크 영속이라
    봇 재시작 후 중복 알림 없음. 전송 성공한 code 만 seen-set 에 기록(전송 실패는 다음 주기 재시도).
    throttle: CRYPTO_ENFORCE_READY_ALERT_INTERVAL_SEC (기본 300s) — review_queue 는
    청산 시에만 변하므로 10s export 루프마다 JSON 재파싱하지 않게 간격 제한.
    """
    global _last_readiness_check_ts
    import json as _json
    if os.getenv("CRYPTO_ENFORCE_READY_ALERT_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    try:
        interval = float(os.getenv("CRYPTO_ENFORCE_READY_ALERT_INTERVAL_SEC", "300") or "300")
    except (TypeError, ValueError):
        interval = 300.0
    now = time.time()
    if now - _last_readiness_check_ts < interval:
        return
    _last_readiness_check_ts = now
    try:
        out_path = os.getenv("CRYPTO_DASHBOARD_OUT", str(Settings.crypto_dashboard_path))
        with open(out_path, "r", encoding="utf-8") as fh:
            dash = _json.load(fh)
        review_queue = dash.get("review_queue") or []
        if not review_queue:
            return
        from engine.infra.ops.crypto_dashboard_state import newly_ready_review_items
        alert_path = os.getenv("CRYPTO_ENFORCE_READY_ALERT_PATH", _ENFORCE_READY_ALERT_PATH)
        already = _load_alerted_review_codes(alert_path)
        newly = newly_ready_review_items(review_queue, already)
        if not newly:
            return
        with _state_lock:
            bot_ref = _state.bot
        if bot_ref is None:
            return  # 전송 불가 — seen-set 미기록(다음 주기 재시도)
        sent_codes = set()
        for it in newly:
            try:
                bot_ref.send(_format_review_ready_alert(it))
                sent_codes.add(str(it.get("code")))
            except Exception as exc:  # noqa: BLE001
                logger.warning("review readiness alert send failed (%s): %s", it.get("code"), exc)
        if sent_codes:
            _persist_alerted_review_codes(alert_path, already | sent_codes)
            logger.info("review readiness alert sent: %s", sorted(sent_codes))
    except Exception as exc:  # noqa: BLE001
        logger.debug("review readiness alert check failed: %s", exc)
