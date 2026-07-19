"""P0-1 회귀 가드 — 실행정책 문서 정렬.

정책 변경 이력:
    (구) IR-P0-1: "testnet-first" — binance_virtual/testnet 중심, paper=smoke 한정.
    (현) 2026-07-17: testnet 은퇴 (BINANCE_TESTNET_* 키 삭제) → **paper-shadow @
        mainnet 공개데이터** 단일 정책 (CLAUDE.md §2 · README.md · AGENTS.md).
        testnet 호가창이 얇아 성능측정이 무효라 페이퍼-섀도우(mainnet REST 가격
        기반)로 대체됨.

아래 두 문서-정렬 테스트는 (구) "testnet-first" assert 에서 (현) paper-shadow @
mainnet 정책 assert 로 재작성됐다. 문서가 아래 3계약을 명시하는지 lock-in 한다:
    (a) 실거래 = 계정·주문·취소·서명/private endpoint capability 금지,
    (b) mainnet 공개 시장데이터 read-only 만 허용,
    (c) 검증 = paper-shadow 내부 체결 전용.

config-level (mode default·allowlist) 계약:
    · `test_p0_1_load_settings_default_is_paper` / `_binance_virtual_is_explicit_opt_in`
      — 2026-07-19 testnet 은퇴 반영: load_settings() default = paper, binance_virtual 은
      명시 opt-in(mode 인자 or BOT_MODE) 일 때만. 구 default binance_virtual assert 에서 재작성.
    · `test_p0_1_mainnet_is_permanently_blocked` — allowlist 계약(불변, mainnet 영구 차단).
파일명은 최소 변경 도리로 유지(구 "testnet_first" 히스토리 명).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, PAPER_MODE, load_settings


REPO_ROOT = Path(__file__).resolve().parent.parent


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def test_p0_1_agents_md_states_paper_shadow_policy():
    """AGENTS.md 가 현행 paper-shadow @ mainnet 정책 3계약을 명시하는지 lock-in."""
    text = _read("AGENTS.md")
    lowered = text.lower()
    # (a) 실거래/주문·서명 capability 금지.
    assert "주문/서명 코드 0" in text or "주문·서명 capability가 없는" in text
    # (b) mainnet 공개 시장데이터 read-only 만 허용.
    assert "mainnet 공개 시장데이터" in text
    assert "읽기만 허용" in text
    # (c) 검증 = paper-shadow 내부 체결 전용.
    assert "paper-shadow" in lowered
    assert "paper-shadow 내부 체결만" in text or "paper-shadow 전용" in text


def test_p0_1_readme_states_paper_shadow_policy():
    """README.md 가 현행 paper-shadow @ mainnet 정책 3계약을 명시하는지 lock-in."""
    text = _read("README.md")
    lowered = text.lower()
    # (a) 실거래/주문·서명 capability 금지.
    assert "주문·서명 capability가 없는" in text
    assert "서명/private endpoint" in text
    # (b) mainnet 공개 시장데이터 read-only (GET/WebSocket) 만 허용.
    assert "mainnet 공개 시장데이터" in text
    assert "get/websocket만 허용" in lowered
    # (c) 검증 = 내부 paper-shadow 원장 · testnet/demo 주문 adapter fallback 없음.
    assert "paper-shadow" in lowered
    assert "testnet/demo" in lowered and "fallback으로 두지 않" in text


def test_p0_1_load_settings_default_is_paper(monkeypatch):
    """load_settings() 의 default 모드는 paper 여야 한다 (paper-shadow @ mainnet 섀도우 기본 러너).

    2026-07-19: testnet 은퇴(BINANCE_TESTNET_* 삭제 → binance_virtual 동작 불가) 반영 —
    구 "testnet-first" default(binance_virtual) → paper. 런타임 경로(bot.py·main.py)는 mode 를
    명시 전달하고 .env 는 BOT_MODE 를 명시하므로 실행 거동 무변화(default 는 bare load_settings()만 영향)."""
    monkeypatch.delenv("BOT_MODE", raising=False)
    s = load_settings()
    assert s.mode == PAPER_MODE, (
        f"P0-1 회귀: load_settings() default mode={s.mode} (paper 여야 함)"
    )


def test_p0_1_binance_virtual_is_explicit_opt_in(monkeypatch):
    """binance_virtual 은 명시 opt-in(mode 인자 or BOT_MODE)일 때만 선택된다 (은퇴 venue 자동선택 금지)."""
    monkeypatch.delenv("BOT_MODE", raising=False)
    # (a) 명시 mode 인자 → binance_virtual.
    assert load_settings(mode=BINANCE_VIRTUAL_MODE).mode == BINANCE_VIRTUAL_MODE
    # (b) 명시 BOT_MODE env → binance_virtual.
    monkeypatch.setenv("BOT_MODE", BINANCE_VIRTUAL_MODE)
    assert load_settings().mode == BINANCE_VIRTUAL_MODE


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
