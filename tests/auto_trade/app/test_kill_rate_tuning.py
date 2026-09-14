"""KILL-1 (2026-07-27): freq-kill ENTRY/ADD 축 분리 — 다이얼 등록 + composition 배선 계약.

**왜 이 슬라이스가 있나.** 빈도 kill 은 폭주 루프(신규 포지션 남발)를 막는 장치인데, 카운터가
ENTRY claim 과 ADD claim 을 **합산**해 하나의 임계와 비교하고 있었다. ADD 는 성격이 다르다 —
이미 열린 승자에 계획대로 계단식 증량(Turtle 유닛 / 사다리 rung / secondary add)을 얹는 것이다.
합산의 결과: 실측 2026-07-26T15:54Z 10분 창 = ADD 5 + ENTRY 1 = 6 >= 5 → ``entry_rate:6/10m``
래치 → **정상 불타기가 신규 진입을 스스로 차단**했다("먹을 때 크게"의 자기 종료).

ENTRY 축도 같은 병이었다(2026-07-27): 손으로 고른 ``count = 5`` 가 구조적 정상 최대치(심볼 6개 ×
동시보유 1)보다 **작아서**, 책을 정상적으로 꽉 채우는 것만으로 6번째 진입에서 자기 진입을 차단했다.

이 파일이 잠그는 것:
  1. 두 임계가 등록된 typed 다이얼이며 범위 밖 값은 **부팅 실패**다(조용한 클램프 없음).
  2. 두 천장 모두 손으로 고른 숫자가 아니라 **구조적 상한에서 유도**된다 — 그리고 그 유도가
     composition root 에서 **LIVE 입력**(심볼 수 · 실제 ``AddConfig.pyramid_max_adds``)을 쓴다.
     (§3-N 재발 방지: 유도 함수만 만들고 조립에서 안 쓰면 라이브에선 상수와 다를 바 없다.)
  3. ENTRY 천장 > 심볼 수 (자기차단 금지). 단 유도의 회전 항은 **실측된 정상 최대치**(10분 창 3건)
     기준이지 폭주 프로파일이 아니다 — churn(수수료) 방어는 이 축이 아니라 재진입 쿨다운(MK-1)이다.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.storage.config import (
    KILL_ADD_RATE_COUNT_KEY,
    KILL_ENTRY_RATE_COUNT_KEY,
    NUMERIC_TUNING_BOUNDS,
    NUMERIC_TUNING_KEYS,
    RuntimeConfig,
    RuntimeMode,
)
from auto_trade.storage.kill import (
    AuthorityVersionSnapshot,
    KillPolicyTuning,
    derive_add_rate_count,
    derive_entry_rate_count,
)
from auto_trade.position.adds import AddConfig

from tests.auto_trade.app.test_bootstrap_runtime import _build, _config

_NOW = datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc)


class _FrozenAuthority:
    """A read-only durable-authority stand-in holding ONE active metric reason."""

    def __init__(self, kill_reason: str) -> None:
        self._snapshot = AuthorityVersionSnapshot(
            kill_entries=True,
            kill_epoch=1,
            portfolio_version=1,
            bracket_version="bracket-v1",
            health_version="health-v1",
            kill_reason=kill_reason,
        )

    def read(self) -> AuthorityVersionSnapshot:
        return self._snapshot


def test_both_rate_dials_are_registered_with_bounds():
    for key in (KILL_ENTRY_RATE_COUNT_KEY, KILL_ADD_RATE_COUNT_KEY):
        assert key in NUMERIC_TUNING_KEYS
        assert key in NUMERIC_TUNING_BOUNDS


@pytest.mark.parametrize(
    "key,over_ceiling",
    (
        # ENTRY 상한은 유도 기본값(6심볼x21=126)보다 커야 하므로 1000 — 그 위는 거부된다.
        (KILL_ENTRY_RATE_COUNT_KEY, 1001.0),
        (KILL_ADD_RATE_COUNT_KEY, 101.0),
    ),
)
def test_out_of_range_rate_dial_fails_boot(key, over_ceiling):
    # 0/음수/천장 초과는 조용히 무시되지 않고 부팅에서 거부된다.
    for bad in (0.0, -1.0, over_ceiling):
        with pytest.raises(ValueError):
            RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning={key: bad})
    RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning={key: 7.0})  # 안쪽 값은 통과


def test_registered_bounds_admit_each_axis_derived_default():
    """§3-J: 유도 기본값이 등록 범위 밖이면 운영자가 그 값을 다이얼로 되돌릴 수 없다(잠재 결함)."""
    from auto_trade.storage.kill import DEFAULT_ADD_RATE_COUNT, DEFAULT_ENTRY_RATE_COUNT

    for key, default in (
        (KILL_ENTRY_RATE_COUNT_KEY, DEFAULT_ENTRY_RATE_COUNT),
        (KILL_ADD_RATE_COUNT_KEY, DEFAULT_ADD_RATE_COUNT),
    ):
        low, high = NUMERIC_TUNING_BOUNDS[key]
        assert low < float(default) <= high
        RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning={key: float(default)})


def test_composition_derives_both_ceilings_from_live_inputs(tmp_path):
    """조립이 유도 함수를 실제로 쓰는가 — 심볼 수는 CORE 6 이 아니라 **이 런타임의** 심볼 수여야 한다."""
    assembled = _build(tmp_path)
    tuning = assembled.ticks._kill_tuning
    config = _config()

    expected_add = derive_add_rate_count(
        symbol_count=len(config.symbols),  # 이 테스트 런타임은 심볼 2개
        pyramid_max_adds=AddConfig().pyramid_max_adds,
    )
    assert tuning.add_count == expected_add == 8  # 2 x (3 Turtle 유닛 + 사다리 1)
    expected_entry = derive_entry_rate_count(symbol_count=len(config.symbols))
    assert tuning.count == expected_entry == 4  # 2 x (동시보유 1 + 창 안 재진입 1)
    # 자기차단 방지 불변식: 임계는 구조적 정상 최대치(=심볼 수)보다 엄격히 커야 한다.
    assert tuning.count > len(config.symbols)
    # 그리고 그 값이 kill facts 를 조립하는 포트폴리오 리듀서에도 같은 객체로 흘러야 한다(SSOT 하나).
    assert assembled.ticks._portfolio_store._kill_tuning is tuning


def test_pyramid_unit_cap_dial_moves_the_add_ceiling(tmp_path):
    """§3-N: 유도 입력이 바뀌면 천장도 따라와야 한다 — 안 그러면 다이얼이 stale 상수를 남긴다."""
    config = _config(**{"manage.pyramid_max_adds": 5.0})
    assembled = _build(tmp_path, config=config)

    assert assembled.ticks._kill_tuning.add_count == 2 * (5 + 1)


def test_explicit_add_rate_dial_overrides_the_derivation(tmp_path):
    config = _config(**{KILL_ADD_RATE_COUNT_KEY: 40.0, KILL_ENTRY_RATE_COUNT_KEY: 9.0})
    assembled = _build(tmp_path, config=config)

    assert assembled.ticks._kill_tuning.add_count == 40
    assert assembled.ticks._kill_tuning.count == 9


def test_the_shared_window_is_never_dial_forked(tmp_path):
    """두 축은 하나의 창을 공유한다 — 창을 다이얼로 갈라놓으면 사유 라벨과 해제 규칙이 어긋난다."""
    assembled = _build(tmp_path)
    defaults = KillPolicyTuning()

    assert assembled.ticks._kill_tuning.window_minutes == defaults.window_minutes == 10


# ── 탈출 불차단 (구조확정 2): 새 사유도 절대 전량청산을 요구할 수 없다 ──────────────────────


@pytest.mark.parametrize("reason", ("entry_rate:6/10m", "add_rate:24/10m"))
def test_neither_freq_kill_axis_can_ever_demand_a_flatten(reason):
    """건의 2026-07-19-01 불변식: 빈도 kill 오발동을 전량청산으로 바꾸면 phantom kill 이 실손실이 된다.

    KILL-1 이 추가한 ``add_rate:`` 는 ``entry_rate:`` 와 **같은** code-hard veto 를 상속해야 한다 —
    운영자가 실수로 allowlist 에 넣어도 무시된다.
    """
    from auto_trade.app.manage_execution import AuthorityKillExitSource

    prefix = reason.split(":", 1)[0] + ":"
    source = AuthorityKillExitSource(
        _FrozenAuthority(reason),
        exit_reason_prefixes=frozenset({prefix, "drawdown:"}),
    )
    assert source.exit_required("BTCUSDT", _NOW) is False
    assert source.flatten_epoch("BTCUSDT", _NOW) is None


def test_both_freq_prefixes_come_from_the_kill_ssot():
    """§3-K: veto 집합은 kill.py 사유 SSOT 를 참조해야 한다 — 지역 리터럴은 rename 시 조용히 죽는다
    (실제로 ``reducer_unavailable`` 리터럴이 그렇게 썩었다)."""
    from auto_trade.storage.kill import (
        ADD_RATE_KILL_REASON_PREFIX,
        ENTRY_RATE_KILL_REASON_PREFIX,
        FORBIDDEN_EXIT_KILL_PREFIXES,
    )

    assert ENTRY_RATE_KILL_REASON_PREFIX in FORBIDDEN_EXIT_KILL_PREFIXES
    assert ADD_RATE_KILL_REASON_PREFIX in FORBIDDEN_EXIT_KILL_PREFIXES
