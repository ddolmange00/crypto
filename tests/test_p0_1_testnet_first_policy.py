"""P0-1 회귀 가드 (IR-P0-1 — testnet-first 정책 문서 정렬).

LEAD.md IR-P0-1 진단:
    프로젝트 방향이 "paper 제거 + binance_virtual/testnet 중심" 으로 바뀌었는데
    AGENTS.md / README.md / SYSTEM_ARCHITECTURE.md 에 "default paper" 잔류 →
    외부 AI 가 paper 복구 시도하거나 다른 정책 기준으로 수정할 위험.

영구 해결:
    1. AGENTS.md / README.md: "Recommended mode = binance_virtual" 명시,
       "paper = offline smoke tests only" 명시.
    2. config/settings.py: `load_settings()` 의 default = BINANCE_VIRTUAL_MODE.
    3. Binance mainnet 영구 차단 정책 명시.

본 테스트는 문서·코드 정렬을 lock-in 한다 (재발 시 fail).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, load_settings


REPO_ROOT = Path(__file__).resolve().parent.parent


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def test_p0_1_agents_md_states_testnet_first():
    text = _read("AGENTS.md")
    assert "binance_virtual" in text.lower()
    assert "testnet" in text.lower()
    # "paper" 는 smoke test 한정으로 언급되어야 한다.
    assert "offline smoke" in text.lower() or "smoke test" in text.lower()
    # mainnet 차단 명시.
    assert "mainnet" in text.lower()
    # "default paper" 같은 옛 정책 표현이 잔류하면 fail.
    lowered = text.lower()
    assert "default paper" not in lowered, (
        "P0-1 회귀: AGENTS.md 에 'default paper' 잔류"
    )
    assert "default mode: paper" not in lowered


def test_p0_1_readme_states_testnet_first():
    text = _read("README.md")
    lowered = text.lower()
    assert "recommended execution mode" in lowered
    assert "binance_virtual" in lowered
    assert "testnet" in lowered
    # mainnet 영구 차단 명시.
    assert "mainnet" in lowered
    assert "permanently blocked" in lowered or "blocked" in lowered
    assert "default paper" not in lowered, (
        "P0-1 회귀: README.md 에 'default paper' 잔류"
    )


def test_p0_1_load_settings_default_is_binance_virtual(monkeypatch):
    """load_settings() 의 default 모드는 binance_virtual 이어야 한다 (testnet-first)."""
    monkeypatch.delenv("BOT_MODE", raising=False)
    s = load_settings()
    assert s.mode == BINANCE_VIRTUAL_MODE, (
        f"P0-1 회귀: load_settings() default mode={s.mode} (binance_virtual 여야 함)"
    )


def test_p0_1_mainnet_is_permanently_blocked():
    """Binance mainnet base URL 은 허용 리스트에 포함되어 있으면 안 된다."""
    from config.settings import ALLOWED_BINANCE_VIRTUAL_BASE_URLS

    # 각 URL 은 testnet 또는 demo (비실거래) 환경이어야 한다.
    for url in ALLOWED_BINANCE_VIRTUAL_BASE_URLS:
        lowered = url.lower()
        is_testnet_or_demo = ("testnet" in lowered) or ("demo" in lowered)
        assert is_testnet_or_demo, (
            f"P0-1 회귀: testnet/demo 아닌 URL '{url}' 가 허용 리스트에 포함됨"
        )

    # mainnet 호스트 (fapi.binance.com / fapi-mm.binance.com) 직접 매칭 금지.
    # demo-fapi.binance.com 같은 비실거래 prefix 는 허용.
    forbidden_exact = (
        "https://fapi.binance.com",
        "https://fapi-mm.binance.com",
    )
    for url in ALLOWED_BINANCE_VIRTUAL_BASE_URLS:
        for forbidden in forbidden_exact:
            assert not url.lower().startswith(forbidden), (
                f"P0-1 회귀: mainnet base URL '{forbidden}' 가 허용 리스트에 포함됨"
            )
