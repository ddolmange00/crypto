from __future__ import annotations

import os
import asyncio
from types import SimpleNamespace
from pathlib import Path

import pytest

from auto_trade.storage.windows_stop import WindowsStopEvent, signal_stop_event, stop_event_name


def test_stop_event_name_is_stable_and_scoped_to_the_data_dir(tmp_path: Path) -> None:
    first = stop_event_name(tmp_path / "one")
    assert first == stop_event_name(tmp_path / "one")
    assert first != stop_event_name(tmp_path / "two")
    assert str(tmp_path) not in first


@pytest.mark.skipif(os.name != "nt", reason="Windows kernel event integration")
def test_named_stop_event_round_trip_is_local_and_non_persistent(tmp_path: Path) -> None:
    data_dir = tmp_path / "runtime"
    data_dir.mkdir()

    with WindowsStopEvent(data_dir) as event:
        assert event.wait(0) is False
        assert signal_stop_event(data_dir) is True
        assert event.wait(1000) is True

    assert signal_stop_event(data_dir) is False
    assert list(data_dir.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows runtime stop wiring")
def test_app_runtime_turns_the_named_event_into_orderly_controller_shutdown(
    tmp_path: Path, monkeypatch
) -> None:
    from auto_trade.app import __main__ as app_main

    data_dir = tmp_path / "runtime"
    data_dir.mkdir()

    class _Controller:
        stopped = False

        async def run_forever(self, *, shutdown) -> None:
            await shutdown.wait()
            self.stopped = True

    controller = _Controller()
    monkeypatch.setattr(
        app_main,
        "build_runtime",
        lambda *_args, **_kwargs: SimpleNamespace(controller=controller),
    )

    async def exercise() -> None:
        task = asyncio.create_task(app_main._run(object(), str(data_dir)))
        for _ in range(100):
            if signal_stop_event(data_dir):
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail("runtime never created its Windows graceful-stop event")
        await asyncio.wait_for(task, timeout=3.0)

    asyncio.run(exercise())
    assert controller.stopped is True
