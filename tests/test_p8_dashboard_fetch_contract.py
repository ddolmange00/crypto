"""P8 dashboard fetcher 추출 계약.

engine/infra/ops/crypto_dashboard_state.py 의 공개 마켓데이터 fetcher(가격/잔고)를
engine/infra/ops/crypto_dashboard_fetch.py 로 추출. behavior-preserving:
- 실본문은 fetch 모듈에만(중복 0).
- dashboard_state 는 외부 호출 3개를 재노출(동일 객체) → 기존 호출부·소비자 무변경.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path


FETCH_MODULE = "trade.infra.ops.crypto_dashboard_fetch"
STATE_MODULE = "trade.infra.ops.crypto_dashboard_state"

# fetch 모듈이 소유해야 할 심볼
# 2026-07-17: testnet HMAC 잔고 조회(_fetch_testnet_usdt_balance_live·_BALANCE_CACHE) 은퇴.
# _fetch_testnet_usdt_balance 는 None 반환 seam 으로 잔존(소비자 계약·P8 재노출 보존).
FETCH_FUNCS = (
    "_fetch_testnet_usdt_balance",
    "_fetch_ticker_last_price",
    "_fetch_testnet_last_price",
    "_fetch_mainnet_last_price",
)
FETCH_STATE = ("_MARK_PRICE_CACHE", "_TESTNET_TICKER_BASE", "_MAINNET_TICKER_BASE")

# dashboard_state 가 호출부 호환을 위해 재노출해야 할 3개
STATE_REEXPORTED = (
    "_fetch_testnet_usdt_balance",
    "_fetch_testnet_last_price",
    "_fetch_mainnet_last_price",
)


def test_fetch_module_owns_fetcher_symbols():
    fetch = importlib.import_module(FETCH_MODULE)
    for name in FETCH_FUNCS + FETCH_STATE:
        assert hasattr(fetch, name), f"{FETCH_MODULE} 에 {name} 없음"


def test_state_reexports_external_fetchers_same_object():
    fetch = importlib.import_module(FETCH_MODULE)
    state = importlib.import_module(STATE_MODULE)
    for name in STATE_REEXPORTED:
        assert getattr(state, name) is getattr(fetch, name), (
            f"{STATE_MODULE}.{name} 가 fetch 모듈과 다른 객체 — 호출부 호환 깨짐"
        )


def test_fetcher_defs_not_duplicated_in_state():
    """실본문이 dashboard_state 에 남아있지 않아야 한다(복붙 중복 금지)."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "trade" / "infra" / "ops" / "crypto_dashboard_state.py").read_text()
    tree = ast.parse(src)
    defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for name in FETCH_FUNCS:
        assert name not in defined, f"{name} 가 dashboard_state 에 def 로 중복 잔존"


def test_endpoint_urls_live_only_in_fetch_module():
    root = Path(__file__).resolve().parents[1]
    state_src = (root / "trade" / "infra" / "ops" / "crypto_dashboard_state.py").read_text()
    fetch_src = (root / "trade" / "infra" / "ops" / "crypto_dashboard_fetch.py").read_text()
    assert "_MAINNET_TICKER_BASE =" in fetch_src
    assert "_MAINNET_TICKER_BASE =" not in state_src
