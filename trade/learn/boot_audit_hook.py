"""trade/learn/boot_audit_hook.py — 봇 startup audit hook.

Phase C (2026-05-23): STOCKBOT `bot/client.py` 의 boot path audit hook 패턴 mirror.
봇 startup 직후 `scripts/crypto_ledger_audit.run_audit()` 자동 호출하여
이상 발견 시 Telegram alert 발송 (또는 logger warning).

## 환경변수
- `CRYPTO_BOOT_AUDIT_ENABLED` (default 1) — boot audit ON/OFF
- `CRYPTO_BOOT_AUDIT_AUTOFIX` (default 0) — `--apply` 동등 (state_without_trade
  orphan 만 자동 제거; 위험한 trade 수정은 절대 자동 안 함)
- `CRYPTO_BOOT_AUDIT_STALE_HOURS` (default None) — stale 임계 override

## 호출 위치
`bot.py:main()` 내부 백그라운드 스레드 start 직전:

    from engine.learn.review.boot_audit_hook import run_boot_audit
    run_boot_audit(notifier=notifier, broker_positions=broker.positions if broker else None)
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on", "y", "t"}


def _env_float_opt(name: str) -> Optional[float]:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _format_audit_message(summary: Dict[str, Any]) -> str:
    """Telegram-friendly HTML 포맷."""
    if "error" in summary and summary.get("total_trades", 0) == 0:
        return f"🩺 <b>Boot Audit</b> — 데이터 없음 ({summary['error'][:120]})"
    issues = summary.get("issues", {})
    any_issue = any(v > 0 for v in issues.values())
    if not any_issue:
        return (
            f"✅ <b>Boot Audit OK</b>\n"
            f"trades={summary.get('total_trades')} "
            f"open={summary.get('open_positions')} "
            f"state={summary.get('position_state_records')}"
        )
    lines = ["🚨 <b>Boot Audit — 이상 감지</b>"]
    for k, n in issues.items():
        if n > 0:
            lines.append(f"• {k}: <b>{n}</b>")
    if summary.get("applied"):
        lines.append(f"\n✅ auto-fix: {summary.get('fixed', {})}")
    else:
        lines.append("\n💡 <code>python3 scripts/crypto_ledger_audit.py --apply</code>")
    return "\n".join(lines)


def _send_audit_message(
    msg: str,
    *,
    notifier: Optional[Any] = None,
    telegram_send: Optional[Callable[[str], Any]] = None,
) -> bool:
    """Send one Telegram/audit message through the available notifier contract."""
    if telegram_send is not None:
        try:
            telegram_send(msg)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Boot audit telegram_send failed: %s", exc)
            return False
    if notifier is not None:
        for method_name in ("send", "send_message", "_send_message"):
            send_fn = getattr(notifier, method_name, None)
            if callable(send_fn):
                try:
                    send_fn(msg)
                    return True
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Boot audit notifier.%s failed: %s", method_name, exc
                    )
    return False


def _format_issue_counts(issues: Dict[str, Any]) -> str:
    active = [f"{k}={v}" for k, v in issues.items() if int(v or 0) > 0]
    return ", ".join(active) if active else "none"


def _orphan_type_counts(summary: Dict[str, Any]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    details = summary.get("details", {})
    for item in details.get("orphan_samples", []) or []:
        typ = str(item.get("type", "unknown"))
        counts[typ] = counts.get(typ, 0) + 1
    return counts


def _server_current_position_only(summary: Dict[str, Any]) -> bool:
    """True when issues are current Binance-held positions lacking local history."""
    issues = summary.get("issues", {})
    if int(issues.get("orphan_position", 0) or 0) <= 0:
        return False
    if any(
        int(v or 0) > 0
        for k, v in issues.items()
        if k != "orphan_position"
    ):
        return False
    orphan_types = set(_orphan_type_counts(summary))
    if not orphan_types:
        return False
    return orphan_types.issubset({"broker_without_trade", "broker_without_state"})


def _format_checking_message(summary: Dict[str, Any]) -> str:
    issues = summary.get("issues", {})
    broker_n = summary.get("broker_position_records")
    state_n = summary.get("position_state_records")
    trade_n = summary.get("open_positions")
    return (
        "🔎 <b>부팅 정합성 확인중</b>\n"
        f"감지: <code>{_format_issue_counts(issues)}</code>\n"
        f"Binance 서버 현재 포지션과 로컬 장부를 비교중입니다. 사실 확인중.\n"
        f"server_positions={broker_n} state_records={state_n} trade_openers={trade_n}"
    )


def _format_final_message(
    summary: Dict[str, Any],
    *,
    post_fix_summary: Optional[Dict[str, Any]] = None,
) -> str:
    final = post_fix_summary or summary
    issues = final.get("issues", {})
    any_issue = any(int(v or 0) > 0 for v in issues.values())
    if not any_issue:
        fixed = summary.get("fixed", {})
        fixed_line = f"\n자동 수정: <code>{fixed}</code>" if fixed else ""
        return (
            "✅ <b>부팅 정합성 해결완료</b>\n"
            "로컬 원장(브로커 상태·position_state·trade_log) 대조 후 남은 오류가 없습니다."
            f"{fixed_line}"
        )

    # 문구 정직화(2026-07-12 실사고): 이 감사는 **네트워크 미호출 — 로컬 파일 대조 전용**이다
    # (crypto_ledger_audit: broker.positions·PositionStateStore·trade_log 상호 대조). 구 문구
    # "Binance 서버에 실제 보유 중 확인"은 서버 조회를 한 것처럼 읽혀, paper 모드에서 합성/외부
    # 주입 orphan 포지션을 "거래소 실보유"로 오인시켰다(테스트넷 주문 오해 유발). 실제 의미 =
    # "런타임 브로커가 보유 중인데 trade_log 이력이 없는 orphan" — 그대로 서술한다.
    if _server_current_position_only(final):
        types = _orphan_type_counts(final)
        return (
            "✅ <b>부팅 정합성 확인완료</b>\n"
            "런타임 브로커에 보유 중이나 trade_log 이력이 없는 포지션입니다(로컬 원장 대조 — 거래소 서버 조회 아님).\n"
            "봇은 현재 포지션 보호 편입을 시도하고, 과거 trade_log 는 추정으로 덮어쓰지 않습니다.\n"
            f"분류: <code>{types}</code>"
        )

    return (
        "🚨 <b>부팅 정합성 에러발생</b>\n"
        "로컬 원장 대조 후에도 자동 해결할 수 없는 장부 불일치가 남았습니다.\n"
        f"남은 항목: <code>{_format_issue_counts(issues)}</code>\n"
        "추정 close/open 기록은 쓰지 않았습니다. 수동 reconciliation 이 필요합니다."
    )


def run_boot_audit(
    notifier: Optional[Any] = None,
    broker_positions: Optional[Dict[str, Any]] = None,
    enabled_override: Optional[bool] = None,
    autofix_override: Optional[bool] = None,
    log_path: Optional[Path] = None,
    position_state_path: Optional[Path] = None,
    telegram_send: Optional[Callable[[str], Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Boot path audit hook.

    Parameters
    ----------
    notifier:
        TelegramNotifier 또는 send/send_message 메서드 보유 객체 (optional).
    broker_positions:
        실시간 broker.positions dict (optional, cross-check 강화용).
    enabled_override:
        명시값 우선; 없으면 `CRYPTO_BOOT_AUDIT_ENABLED` env 참조.
    autofix_override:
        명시값 우선; 없으면 `CRYPTO_BOOT_AUDIT_AUTOFIX` env 참조.
    telegram_send:
        notifier 미제공 시 직접 send 콜백 주입 (test 용).

    Returns
    -------
    audit summary dict, 또는 skip 시 None.
    """
    enabled = (
        enabled_override
        if enabled_override is not None
        else _env_bool("CRYPTO_BOOT_AUDIT_ENABLED", True)
    )
    if not enabled:
        logger.info("Boot audit disabled (CRYPTO_BOOT_AUDIT_ENABLED=0) — skipped")
        return None

    autofix = (
        autofix_override
        if autofix_override is not None
        else _env_bool("CRYPTO_BOOT_AUDIT_AUTOFIX", False)
    )
    stale_override = _env_float_opt("CRYPTO_BOOT_AUDIT_STALE_HOURS")

    # lazy import — script 모듈을 engine import 시 무겁게 끌고가지 않도록.
    try:
        from scripts.diagnostics.crypto_ledger_audit import run_audit, _DEFAULT_LOG_PATH, _DEFAULT_POSITION_STATE_PATH
    except ImportError as exc:
        logger.warning("Boot audit import failed: %s", exc)
        _send_audit_message(
            "🚨 <b>부팅 정합성 에러발생</b>\n"
            f"audit 모듈 import 실패: <code>{str(exc)[:160]}</code>",
            notifier=notifier,
            telegram_send=telegram_send,
        )
        return None

    log_p = log_path or _DEFAULT_LOG_PATH
    state_p = position_state_path or _DEFAULT_POSITION_STATE_PATH

    try:
        summary = run_audit(
            log_path=log_p,
            position_state_path=state_p,
            broker_positions=broker_positions,
            apply_fix=autofix,
            stale_hours_override=stale_override,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Boot audit run_audit failed: %s", exc)
        _send_audit_message(
            "🚨 <b>부팅 정합성 에러발생</b>\n"
            "Binance 서버 포지션 비교/audit 실행 중 예외가 발생했습니다.\n"
            f"오류: <code>{str(exc)[:160]}</code>",
            notifier=notifier,
            telegram_send=telegram_send,
        )
        return None

    issues = summary.get("issues", {})
    any_issue = any(v > 0 for v in issues.values())

    if any_issue:
        logger.warning("Boot audit detected issues: %s", issues)
    else:
        logger.info("Boot audit OK (issues=%s)", issues)

    sent = False
    post_fix_summary: Optional[Dict[str, Any]] = None
    if any_issue:
        sent = _send_audit_message(
            _format_checking_message(summary),
            notifier=notifier,
            telegram_send=telegram_send,
        ) or sent
        if summary.get("applied"):
            try:
                post_fix_summary = run_audit(
                    log_path=log_p,
                    position_state_path=state_p,
                    broker_positions=broker_positions,
                    apply_fix=False,
                    stale_hours_override=stale_override,
                )
                summary["post_fix_summary"] = post_fix_summary
            except Exception as exc:  # noqa: BLE001
                logger.warning("Boot audit post-fix verification failed: %s", exc)
        sent = _send_audit_message(
            _format_final_message(summary, post_fix_summary=post_fix_summary),
            notifier=notifier,
            telegram_send=telegram_send,
        ) or sent
    else:
        sent = _send_audit_message(
            _format_audit_message(summary),
            notifier=notifier,
            telegram_send=telegram_send,
        )

    if not sent and any_issue:
        # 알림 채널 없으면 logger.warning 으로 보존 (운영자가 로그 점검).
        logger.warning(
            "Boot audit alert (no notifier): %s",
            _format_final_message(summary, post_fix_summary=post_fix_summary),
        )

    summary["alert_sent"] = sent
    return summary
