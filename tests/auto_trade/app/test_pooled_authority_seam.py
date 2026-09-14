"""리플레이 전용 authority 연결 재사용 seam — 라이브 불변 · 판정 동치 · 소유 경계.

kill authority 는 정책3 이라 판정 코드를 손대지 않는다. 바뀌는 것은 **조립에서 고르는 연결
전략 하나**뿐이고(``_ReplayPooledAuthorityVersionStore`` 는 ``_connect`` 만 오버라이드한다),
그것도 하네스 지문(transport+clock 동시 주입)이 있을 때만 고를 수 있다. 이 파일이 잠그는 것:

1. 기본(라이브) 조립은 **정확히** ``AuthorityVersionStore`` 를 만든다 — 하위 클래스도 아니다.
2. transport·clock 없이 풀링을 요구하는 조립은 거부된다(관례가 아니라 게이트).
3. 풀 store 는 같은 스레드에 **같은 핸들**을 돌려준다(= 최적화가 실제로 켜졌다는 증거).
4. 풀 store 의 읽기/트립/해제 결과가 비풀링 store 와 동치이고, **다른 연결이 방금 쓴 것을
   본다**(WAL 스냅샷 고착이 없다 — 재사용 핸들의 유일한 진짜 위험).
5. 런타임 teardown 이 그 핸들을 실제로 반납한다(Windows 파일락).
6. 이 seam 을 아는 프로덕션 파일은 조립(bootstrap)과 리플레이 드라이버 둘뿐이다.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from auto_trade.app.bootstrap import (
    _AUTHORITY_SQLITE_TIMEOUT_SECONDS,
    _MAIN_DB_FILENAME,
    _ReplayPooledAuthorityVersionStore,
    build_runtime,
)
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.storage.kill import AuthorityVersionStore
from auto_trade.research.replay.clock import VirtualClock
from tests.auto_trade.scan_fixtures import BASE, FakeScanTransport


def _config() -> RuntimeConfig:
    return RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",))


def _build(tmp_path, **kwargs):
    return build_runtime(
        _config(),
        base_path=tmp_path,
        transport=FakeScanTransport(),
        clock=VirtualClock(BASE),
        **kwargs,
    )


def test_the_live_assembly_keeps_the_unpooled_kill_authority(tmp_path) -> None:
    """라이브 기본값 = 매 호출 새 연결 = '스토어 파일 교체 감지' 계약 그대로."""

    assembled = _build(tmp_path)
    try:
        assert type(assembled.authority_store) is AuthorityVersionStore
        # teardown 루프가 타입이 아니라 ``close`` 유무로 거르는 근거: 라이브 store 는 반납할
        # 핸들이 없어서 close 자체가 없다.
        assert not hasattr(assembled.authority_store, "close")
    finally:
        assembled.close()  # 라이브 조립에서도 teardown 이 조용히 통과해야 한다


def test_a_live_assembly_cannot_pool_the_kill_authority(tmp_path) -> None:
    """정책3: 연결-매회-개설은 성능 다이얼이 아니라 fail-closed 계약이다 — 라이브는 못 끈다."""

    config = _config()
    with pytest.raises(ValueError, match="replay-only"):
        build_runtime(
            config, base_path=tmp_path / "live", pooled_authority_store=True
        )
    # transport 만 주입한 조립도 거부된다(시계가 라이브면 하네스가 아니다 — manage_mode 와 동일 지문).
    with pytest.raises(ValueError, match="replay-only"):
        build_runtime(
            config,
            base_path=tmp_path / "half",
            transport=FakeScanTransport(),
            pooled_authority_store=True,
        )


def test_the_replay_assembly_reuses_one_authority_handle(tmp_path) -> None:
    assembled = _build(tmp_path, pooled_authority_store=True)
    try:
        store = assembled.authority_store
        assert isinstance(store, _ReplayPooledAuthorityVersionStore)
        first = store._connect()
        first.close()  # 풀에 반납(진짜 close 아님)
        second = store._connect()
        second.close()
        assert first is second
        # 대조군(이 단언이 실제로 구분한다는 증거): 라이브 store 는 매번 새 연결을 연다.
        plain = AuthorityVersionStore(tmp_path / _MAIN_DB_FILENAME)
        one = plain._connect()
        two = plain._connect()
        try:
            assert one is not two
        finally:
            one.close()
            two.close()
    finally:
        assembled.close()


def test_the_pooled_store_judges_exactly_like_the_unpooled_one(tmp_path) -> None:
    """같은 파일에 두 store 를 걸고 교차 검증 — 재사용 핸들이 남의 커밋을 못 보면 여기서 죽는다."""

    path = tmp_path / "runtime.sqlite3"
    plain = AuthorityVersionStore(path)
    pooled = _ReplayPooledAuthorityVersionStore(path)
    try:
        # 행이 없는 상태: 두 store 가 같은 말을 한다.
        assert pooled.is_uninitialized() is True
        assert plain.is_uninitialized() is True
        assert pooled.read() == plain.read()

        pooled.initialize(
            kill_epoch=0,
            portfolio_version=1,
            bracket_version="bracket-1",
            health_version="health-1",
        )
        assert pooled.is_uninitialized() is False
        assert plain.read() == pooled.read()

        pooled.clear()
        assert pooled.read().kill_entries is False

        # 다른 연결(비풀링)의 커밋을 재사용 핸들이 즉시 본다 = WAL 스냅샷 고착 없음.
        plain.trip("daily_loss:2026-01-01")
        after_external_trip = pooled.read()
        assert after_external_trip.kill_entries is True
        assert after_external_trip.kill_reason == "daily_loss:2026-01-01"
        assert after_external_trip == plain.read()

        # 반대 방향: 풀 store 의 커밋을 새 연결이 본다.
        assert pooled.clear_if_reason("daily_loss:") is True
        assert plain.read().kill_entries is False
        assert plain.read() == pooled.read()

        # 수동 축도 같은 코드다(상속 — 오버라이드는 _connect 뿐).
        pooled.set_manual_kill("manual:probe")
        assert plain.read().manual_reason == "manual:probe"
        assert pooled.clear_manual_kill() is True
        assert plain.read().kill_entries is False
    finally:
        pooled.close()


def test_runtime_teardown_returns_the_pooled_authority_handles(tmp_path) -> None:
    assembled = _build(tmp_path, pooled_authority_store=True)
    store = assembled.authority_store
    store.read()  # 핸들 1개 개설
    assembled.close()
    # close() 뒤에도 store 는 쓸 수 있고(핸들 재개설), 그 결과는 파일을 새로 연 비풀링 store 와
    # 같다 — 'fail-closed 스냅샷으로 조용히 강등' 이 아니라는 증거.
    assert store.read() == AuthorityVersionStore(tmp_path / _MAIN_DB_FILENAME).read()
    store.close()


def test_the_pooled_variant_opens_with_the_live_connect_parameters() -> None:
    """타임아웃이 kill.py 에서 바뀌면 여기서 먼저 깨진다(조용한 이원화 차단)."""

    source = inspect.getsource(AuthorityVersionStore._connect)
    (timeout,) = re.findall(r"timeout=(\d+(?:\.\d+)?)", source)
    assert float(timeout) == _AUTHORITY_SQLITE_TIMEOUT_SECONDS
    assert "isolation_level=None" in source  # 풀도 autocommit 으로 연다


def test_only_the_composition_root_and_the_replay_driver_know_the_seam() -> None:
    """프로덕션 트리에서 이 seam 을 아는 파일은 2 개다 — 라이브 경로엔 주입 지점이 없다."""

    root = Path("00_auto_trade/src/auto_trade")
    owners = {
        root / "app" / "bootstrap.py",   # seam 선언 + 라이브 거부 게이트 + 풀 store
        root / "research" / "replay" / "driver.py",   # 유일한 주입 지점
    }
    found = {
        path
        for path in root.rglob("*.py")
        if "pooled_authority_store" in path.read_text(encoding="utf-8")
    }
    assert found == owners
