"""§16 B5 direction_block SSOT (trade/risk/direction_block.py — W5-S3 이주, 구 decide shim 소멸).

핀: has_safety_block(volatility/event/stand_down=True, 그 외 False) · is_directional_block_long.
"""
import types

from trade.risk.direction_block import has_safety_block, is_directional_block_long


def _analysis(*, block_long=False, vol_block=False, ev_block=False, posture="neutral"):
    return types.SimpleNamespace(
        block_long=block_long,
        volatility=types.SimpleNamespace(block_entry=vol_block),
        event_risk=types.SimpleNamespace(block_entry=ev_block),
        market_bias=types.SimpleNamespace(posture=posture),
    )


def test_safety_block_volatility():
    assert has_safety_block(_analysis(vol_block=True)) is True


def test_safety_block_event():
    assert has_safety_block(_analysis(ev_block=True)) is True


def test_safety_block_stand_down():
    assert has_safety_block(_analysis(posture="stand_down")) is True


def test_no_safety_block_directional_only():
    # 방향성 bear block(block_long)만 — 안전블록 아님.
    assert has_safety_block(_analysis(block_long=True)) is False


def test_directional_block_long_true():
    # block_long True + 안전블록 없음 → bypass 대상.
    assert is_directional_block_long(_analysis(block_long=True)) is True


def test_directional_block_long_false_when_safety():
    # block_long True 라도 안전블록 있으면 bypass 대상 아님.
    assert is_directional_block_long(_analysis(block_long=True, vol_block=True)) is False


def test_directional_block_long_false_when_not_blocked():
    assert is_directional_block_long(_analysis(block_long=False)) is False


def test_missing_attrs_safe():
    # 속성 없는 객체도 fail-soft(False).
    assert has_safety_block(types.SimpleNamespace()) is False


def test_hard_block_field_authoritative():
    # report 가 hard_block 노출 시 그게 1순위(tier1 event 포함 — Codex S2). 3성분과 무관하게 따른다.
    a = _analysis(block_long=True)        # 3성분 전부 False
    a.hard_block = True                   # 그러나 authoritative hard_block True
    assert has_safety_block(a) is True
    assert is_directional_block_long(a) is False   # 안전블록 → bypass 대상 아님
    a2 = _analysis(block_long=True)
    a2.hard_block = False
    assert has_safety_block(a2) is False
    assert is_directional_block_long(a2) is True
