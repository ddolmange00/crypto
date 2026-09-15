"""
utils/llm_async_check.py — LLM advisor fire-and-forget wire-in for CRYPTO (2026-05-23).

목적:
- 매수/청산 latency 0 유지 — Ollama 호출이 발주를 차단하지 않음.
- ``trade.learn.ai_native.llm_advisor`` 의 sync API 를 daemon thread (또는 asyncio.to_thread) 로 wrap.
- 결과는 jsonl 영속 (``data/llm_advice_log.jsonl``) → 사후 학습 자산 (365d retention).

호출 패턴 (sync executor 용):
    run_entry_post_check(symbol=..., signal_meta=..., market_meta=...)
        → daemon thread 발사 후 즉시 return.

호출 패턴 (asyncio 환경 용):
    asyncio.create_task(run_entry_post_check_async(...))

env:
- CRYPTO_LLM_ENTRY_PC_ENABLED (default "1")
- CRYPTO_LLM_EXIT_SANITY_ENABLED (default "1")
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import Any, Dict, Optional

logger = logging.getLogger("crypto.utils.llm_async_check")

_ENTRY_PC_ENABLED = os.environ.get(
    "CRYPTO_LLM_ENTRY_PC_ENABLED", "1"
) not in ("0", "false", "False", "")
_EXIT_SANITY_ENABLED = os.environ.get(
    "CRYPTO_LLM_EXIT_SANITY_ENABLED", "1"
) not in ("0", "false", "False", "")

_FALSE_VALUES = {"0", "false", "False", "no", "off", ""}

# 첫 호출 가시성.
_first_entry_logged = False
_first_exit_logged = False


def _env_enabled(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw not in _FALSE_VALUES


def is_entry_post_check_enabled() -> bool:
    return _env_enabled("CRYPTO_LLM_ENTRY_PC_ENABLED", _ENTRY_PC_ENABLED)


def is_exit_sanity_enabled() -> bool:
    return _env_enabled("CRYPTO_LLM_EXIT_SANITY_ENABLED", _EXIT_SANITY_ENABLED)


# ── sync fire-and-forget (executor 용) ───────────────────────────────────────

def run_entry_post_check(
    *,
    symbol: str,
    signal_meta: Dict[str, Any],
    market_meta: Optional[Dict[str, Any]] = None,
    join: bool = False,
    join_timeout: float = 35.0,
) -> Optional[threading.Thread]:
    """매수 직후 비동기 (daemon thread) LLM sanity check.

    Args:
        symbol:      코인 심볼
        signal_meta: ``ask_entry_sanity_check`` 입력
        market_meta: 선택 시장 컨텍스트
        join:        테스트용 — True 시 thread.join(join_timeout) 후 반환.
        join_timeout:join=True 시 대기 시간 (기본 35s).

    Returns:
        발사된 Thread (테스트 / 디버깅용). 비활성 시 None.

    정책:
    - latency 0 — 호출 즉시 return.
    - 예외는 전부 흡수.
    """
    global _first_entry_logged
    if not is_entry_post_check_enabled():
        return None
    market_meta = market_meta or {}

    def _worker() -> None:
        global _first_entry_logged
        try:
            from trade.learn.ai_native.llm_advisor import ask_entry_sanity_check
            verdict = ask_entry_sanity_check(symbol, signal_meta, market_meta)
            if not _first_entry_logged:
                logger.info(
                    "[llm_async] first entry post-check fired: %s → "
                    "approve=%s fallback=%s latency=%.0fms",
                    symbol, verdict.approve, verdict.fallback, verdict.latency_ms,
                )
                _first_entry_logged = True
            else:
                logger.debug(
                    "[llm_async] entry post-check %s approve=%s fallback=%s",
                    symbol, verdict.approve, verdict.fallback,
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[llm_async] entry worker fail: %s", exc)

    try:
        th = threading.Thread(target=_worker, name=f"llm-entry-{symbol}", daemon=True)
        th.start()
        if join:
            th.join(join_timeout)
        return th
    except Exception as exc:  # noqa: BLE001
        logger.debug("[llm_async] entry thread spawn fail: %s", exc)
        return None


def run_exit_post_check(
    *,
    symbol: str,
    exit_reason: str,
    position_meta: Dict[str, Any],
    market_meta: Optional[Dict[str, Any]] = None,
    join: bool = False,
    join_timeout: float = 35.0,
) -> Optional[threading.Thread]:
    """청산 직후 비동기 (daemon thread) LLM sanity check.

    Args:
        symbol:        코인 심볼
        exit_reason:   ExitSignal value
        position_meta: ``ask_exit_sanity_check`` 입력
        market_meta:   선택
        join:          테스트용
        join_timeout:  join=True 시 대기 시간.

    Returns:
        Thread or None.
    """
    global _first_exit_logged
    if not is_exit_sanity_enabled():
        return None
    market_meta = market_meta or {}

    def _worker() -> None:
        global _first_exit_logged
        try:
            from trade.learn.ai_native.llm_advisor import ask_exit_sanity_check
            verdict = ask_exit_sanity_check(
                symbol, exit_reason, position_meta, market_meta,
            )
            if not _first_exit_logged:
                logger.info(
                    "[llm_async] first exit post-check fired: %s → "
                    "approve=%s fallback=%s latency=%.0fms",
                    symbol, verdict.approve, verdict.fallback, verdict.latency_ms,
                )
                _first_exit_logged = True
            else:
                logger.debug(
                    "[llm_async] exit post-check %s approve=%s fallback=%s",
                    symbol, verdict.approve, verdict.fallback,
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[llm_async] exit worker fail: %s", exc)

    try:
        th = threading.Thread(target=_worker, name=f"llm-exit-{symbol}", daemon=True)
        th.start()
        if join:
            th.join(join_timeout)
        return th
    except Exception as exc:  # noqa: BLE001
        logger.debug("[llm_async] exit thread spawn fail: %s", exc)
        return None


def ask_exit_sanity_blocking(
    symbol: str,
    exit_reason: str,
    position_meta: Dict[str, Any],
    market_meta: Optional[Dict[str, Any]] = None,
    timeout_s: float = 30.0,
):
    """청산 직전 LLM 응답을 기다리는 동기 헬퍼 (position_monitor 5분 cycle 내 처리 OK).

    Args:
        timeout_s: ask_exit_sanity_check 의 자체 timeout (~30s default).

    Returns:
        ``LLMVerdict`` 또는 None (비활성 / 실패).
    """
    if not is_exit_sanity_enabled():
        return None
    try:
        from trade.learn.ai_native.llm_advisor import ask_exit_sanity_check
        return ask_exit_sanity_check(
            symbol, exit_reason, position_meta, market_meta or {},
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[llm_async] exit blocking fail: %s", exc)
        return None


# ── asyncio 변형 (event loop 환경 용) ────────────────────────────────────────

async def run_entry_post_check_async(
    *,
    symbol: str,
    signal_meta: Dict[str, Any],
    market_meta: Optional[Dict[str, Any]] = None,
) -> None:
    """asyncio.to_thread 기반 fire-and-forget — 호출 패턴::

        asyncio.create_task(run_entry_post_check_async(...))
    """
    global _first_entry_logged
    if not is_entry_post_check_enabled():
        return
    try:
        from trade.learn.ai_native.llm_advisor import ask_entry_sanity_check
        verdict = await asyncio.to_thread(
            ask_entry_sanity_check, symbol, signal_meta, market_meta or {},
        )
        if not _first_entry_logged:
            logger.info(
                "[llm_async] first entry post-check (async): %s → "
                "approve=%s fallback=%s latency=%.0fms",
                symbol, verdict.approve, verdict.fallback, verdict.latency_ms,
            )
            _first_entry_logged = True
    except Exception as exc:  # noqa: BLE001
        logger.debug("[llm_async] async entry fail: %s", exc)


async def run_exit_post_check_async(
    *,
    symbol: str,
    exit_reason: str,
    position_meta: Dict[str, Any],
    market_meta: Optional[Dict[str, Any]] = None,
) -> None:
    global _first_exit_logged
    if not is_exit_sanity_enabled():
        return
    try:
        from trade.learn.ai_native.llm_advisor import ask_exit_sanity_check
        verdict = await asyncio.to_thread(
            ask_exit_sanity_check, symbol, exit_reason,
            position_meta, market_meta or {},
        )
        if not _first_exit_logged:
            logger.info(
                "[llm_async] first exit post-check (async): %s → "
                "approve=%s fallback=%s latency=%.0fms",
                symbol, verdict.approve, verdict.fallback, verdict.latency_ms,
            )
            _first_exit_logged = True
    except Exception as exc:  # noqa: BLE001
        logger.debug("[llm_async] async exit fail: %s", exc)


__all__ = [
    "is_entry_post_check_enabled",
    "is_exit_sanity_enabled",
    "run_entry_post_check",
    "run_exit_post_check",
    "ask_exit_sanity_blocking",
    "run_entry_post_check_async",
    "run_exit_post_check_async",
]
