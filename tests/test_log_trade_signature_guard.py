"""재발 방지 가드 (2026-06-01): log_trade 호출부 ↔ 정의 시그니처 정합.

배경(라이브 사고): 2026-06-01 19:18~19:48 봇이 `log_trade() got an unexpected
keyword argument 'leverage'` TypeError 로 진입/청산 trade 를 조용히 미기록 →
trade_log stale → boot_audit size_mismatch(BNBUSDT). 호출부가 leverage=/trade_style=
를 전달했으나 그 시점 def 가 미수용(caller↔def drift). 본 테스트는 전 코드베이스의
log_trade(...) 호출 keyword 가 def 파라미터의 부분집합인지 AST 로 검증해 재발 차단.
"""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import engine.learn.review.trade_logger as tl


def _allowed_param_names() -> set:
    inst = set(inspect.signature(tl.TradeLogger.log_trade).parameters.keys())
    mod = set(inspect.signature(tl.log_trade).parameters.keys())
    return (inst | mod) - {"self"}


def _iter_log_trade_calls(tree: ast.AST):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = None
        if isinstance(fn, ast.Attribute):
            name = fn.attr            # x.log_trade(...)
        elif isinstance(fn, ast.Name):
            name = fn.id              # log_trade(...)
        if name == "log_trade":
            yield node


def test_all_log_trade_callers_match_signature():
    allowed = _allowed_param_names()
    root = Path(__file__).resolve().parent.parent
    offenders = []
    for py in list((root / "engine").rglob("*.py")) + [root / "bot.py"]:
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"))
        except (SyntaxError, OSError):
            continue
        for call in _iter_log_trade_calls(tree):
            for kw in call.keywords:
                if kw.arg is None:
                    continue  # **kwargs unpack — 정적 검증 불가(키는 spread_bps/volatility_* 로 def 내)
                if kw.arg not in allowed:
                    offenders.append(f"{py.name}:{call.lineno} log_trade(..., {kw.arg}=) — def 미수용")
    assert not offenders, "log_trade caller↔def 시그니처 불일치:\n" + "\n".join(offenders)


def test_log_trade_accepts_leverage_and_trade_style():
    """사고 당시 누락 파라미터(leverage/trade_style)가 def 에 존재함을 명시 고정."""
    allowed = _allowed_param_names()
    assert "leverage" in allowed
    assert "trade_style" in allowed
    assert "trigger_price" in allowed
    assert "fill_vs_trigger_bps" in allowed
