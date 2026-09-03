"""결함 B 계측 계약 — 느린 레인 틱(manage·entry)의 국면 내역과 로그 시각 축.

라이브에서 entry/exit/manage/kill 네 레인이 함께 TimeoutError 로 실패했고, 원인 잡의 비용이
어디인지 답할 수단이 없었다. 오프라인 실측이 세 후보를 이미 기각했으므로(순수 판정 50.0ms ·
replay 인코딩 38.2ms · store 읽기 0~5ms) 잔여 90% 는 라이브 국면 계측으로만 좁혀진다.

이 파일은 그 계측이 **거짓 위안이 되지 않도록** 잠근다. 2026-09-03 2렌즈 REFUTE 채택분:
* 예외로 끝난 틱에서도 내역이 남는다(S1-1 — 실측 실패모드가 "수 초 블록 후 database is locked").
* 라벨별 통과 횟수를 센다(S2-1 — 조기반환이 있어 ``positions=N`` 은 국면 실행 횟수가 아니다).
* 벽시계와 함께 스레드 CPU 를 잰다(S2-2 — "느리다"와 "남의 락을 기다렸다"는 다른 처방이다).
* **합계=전체는 산술 항등식이라 커버리지 증거가 아니다**(S2-4) — 그래서 라벨 계약을 따로 잠근다.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from auto_trade.app import ticks as ticks_module
from auto_trade.app.__main__ import _LOG_DATEFMT, _LOG_FORMAT
from auto_trade.app.types import SLOW_REDUCER_RUN_SECONDS, PhaseStopwatch

_REPO_ROOT = Path(__file__).resolve().parents[3]

#: ``run_once``/``_manage_position`` 이 실제로 마크하는 국면. 라벨은 **그 구간이 하는 일**을
#: 가리켜야 한다 — 이름이 내용을 오도하면 다음 수술이 엉뚱한 곳을 판다(quant REFUTE S1-2/3/4).
_DECLARED_PHASES = (
    "funding_reconcile",
    "add_latch_prune",
    "scenario_join",
    "lease_acquire",
    "kill_authority",
    "frame_gate",
    "position_marks",
    "frame_assemble",
    "macro_context",
    "level_book",
    "group_evidence",
    "add_inputs",
    "flow_reads",
    "decide",
    "post_decide",
    "record_decision",
    "conformance_fold",
    "execute_plan",
    "kill_estimate",
    "add_lane",
    "signal_arrivals",
)


def test_marks_partition_the_tick_and_name_every_segment():
    """구간은 겹치지 않고 이어진다.

    합이 전체와 같은 것은 텔레스코핑의 **항등식**이지 커버리지 증거가 아니다(마크를 하나 빼도
    합은 그대로고, 빠진 구간은 직전 라벨로 오귀속될 뿐이다). 그래서 여기서 잠그는 것은
    '합=전체'가 아니라 **어떤 라벨이 생겼는가**다.
    """

    watch = PhaseStopwatch("manage", logging.getLogger("auto_trade.app.manage_execution"))
    time.sleep(0.01)
    watch.mark("b")
    time.sleep(0.01)
    watch.mark("c")
    watch.mark("epilogue")
    assert set(watch._totals) == {"prologue", "b", "c"}
    assert watch._totals["b"] >= 0.008


def test_repeated_labels_accumulate_with_a_pass_count():
    """포지션 루프는 같은 라벨을 반복 통과한다 — 합계와 **통과 횟수**가 함께 있어야 1건당
    비용을 물을 수 있다(positions=N 은 국면 실행 횟수가 아니다)."""

    watch = PhaseStopwatch("manage", logging.getLogger("auto_trade.app.manage_execution"))
    for _ in range(3):
        watch.mark("level_book")
        time.sleep(0.005)
        watch.mark("execute_plan")
    watch.mark("epilogue")
    assert watch._totals["level_book"] >= 0.012
    assert watch._counts["level_book"] == 3


def test_wall_and_cpu_are_measured_separately():
    """벽시계≫CPU = 대기(락·네트워크), 벽시계≈CPU = 계산 — 처방이 다르므로 축을 나눈다."""

    # Windows ``GetThreadTimes`` 는 실질 15.6ms 격자라 수십 ms 구간은 0 으로 반올림될 수 있다
    # (실측). 계측 대상이 2~5s 틱이라 무해하지만, 테스트는 그 격자 위에서 재야 한다.
    watch = PhaseStopwatch("manage", logging.getLogger("auto_trade.app.manage_execution"))
    watch.mark("waiting")
    time.sleep(0.15)          # 대기: 벽시계는 흐르고 CPU 는 거의 안 쓴다
    watch.mark("burning")
    # 벽시계가 아니라 **CPU 로 목표를 채운다**: 부하가 걸린 기기에서는 바쁜 구간도 선점당해
    # 벽시계만큼 CPU 가 쌓이지 않는다(테스트를 병렬로 돌리다 실제로 red 를 봤다).
    cpu_target = time.thread_time() + 0.08
    wall_cap = time.perf_counter() + 5.0
    while time.thread_time() < cpu_target and time.perf_counter() < wall_cap:
        pass
    watch.mark("epilogue")
    assert watch._totals["waiting"] >= 0.10
    assert watch._cpu["waiting"] < 0.05        # 대기 구간은 CPU 를 쓰지 않는다
    assert watch._cpu["burning"] >= 0.05       # 계산 구간은 쓴다 (15.6ms 격자 여유 포함)


def test_fast_tick_logs_nothing(caplog):
    """정상 틱(5초마다)에서 로그를 한 줄도 늘리지 않는다 — 홍수 금지."""

    watch = PhaseStopwatch("manage", logging.getLogger("auto_trade.app.manage_execution"))
    watch.mark("level_book")
    with caplog.at_level(logging.WARNING, logger="auto_trade.app.manage_execution"):
        watch.log_if_slow()
    assert caplog.records == []


def test_slow_tick_names_the_expensive_phase(caplog, monkeypatch):
    """느린 틱은 총소요·포지션 수·국면 내역(벽시계/CPU/통과수)을 한 줄로 남긴다."""

    watch = PhaseStopwatch("manage", logging.getLogger("auto_trade.app.manage_execution"))
    watch.note_units(4)
    watch.mark("level_book")
    # 실제로 초를 태우지 않고 임계만 낮춰 발화 경로를 태운다(테스트 시간 = 비용).
    monkeypatch.setattr(
        "auto_trade.app.types.SLOW_REDUCER_RUN_SECONDS", 0.0
    )
    time.sleep(0.01)
    with caplog.at_level(logging.WARNING, logger="auto_trade.app.manage_execution"):
        watch.log_if_slow()
    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "slow manage tick" in message
    assert "units=4" in message
    assert re.search(r"level_book=\d+\.\d\ds/cpu\d+\.\d\d\(1\)", message), message


def test_logging_is_emitted_once_even_if_called_twice(caplog, monkeypatch):
    """``finally`` 소유로 바뀐 뒤의 이중 호출 방어 — epilogue 가 자기에게 누적되면 안 된다."""

    watch = PhaseStopwatch("manage", logging.getLogger("auto_trade.app.manage_execution"))
    watch.mark("level_book")
    monkeypatch.setattr(
        "auto_trade.app.types.SLOW_REDUCER_RUN_SECONDS", 0.0
    )
    with caplog.at_level(logging.WARNING, logger="auto_trade.app.manage_execution"):
        watch.log_if_slow()
        watch.log_if_slow()
    assert len(caplog.records) == 1


def test_instrumentation_never_aborts_a_protective_tick(caplog, monkeypatch):
    """관측이 보호 틱을 깨뜨리지 않는다 — 이 파일의 다른 fail-soft 관례와 동형."""

    watch = PhaseStopwatch("manage", logging.getLogger("auto_trade.app.manage_execution"))
    monkeypatch.setattr(
        "auto_trade.app.types.SLOW_REDUCER_RUN_SECONDS", 0.0
    )
    watch._totals = None  # 포맷 단계에서 확실히 터지는 상태를 주입
    with caplog.at_level(logging.WARNING, logger="auto_trade.app.manage_execution"):
        watch.log_if_slow()  # raise 하지 않아야 한다
    assert any("instrumentation failed" in r.getMessage() for r in caplog.records)


def test_slow_threshold_is_one_ssot_shared_with_the_lane_logger():
    """레인 WARN 과 국면 WARN 의 임계가 갈라지면 내역 없는 WARN·WARN 없는 내역이 생긴다."""

    assert ticks_module._SLOW_REDUCER_RUN_SECONDS == SLOW_REDUCER_RUN_SECONDS


def test_runtime_log_lines_carry_a_utc_timestamp():
    """시각 없는 로그로는 어떤 지연 진단도 불가능하다(결함 B 추적의 전제 도구)."""

    record = logging.LogRecord(
        name="auto_trade.app.manage_execution",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="slow manage tick: total %.2fs",
        args=(3.14,),
        exc_info=None,
    )
    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATEFMT)
    formatter.converter = time.gmtime
    line = formatter.format(record)
    assert re.match(
        r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z WARNING "
        r"auto_trade\.app\.manage_execution: slow manage tick: total 3\.14s$",
        line,
    ), line


def test_the_declared_phases_are_actually_marked_on_the_production_path():
    """클래스만 초록이고 배선이 빠지면 계측은 거짓 위안이다 — 마크 지점을 소스로 잠근다.

    (단위 테스트는 스톱워치 자체만 태우므로, 마크 한 줄이 사라져도 초록으로 남는다. 실
    파이프라인 조립은 이 파일의 범위 밖이라 호출 지점을 계약으로 고정한다.)
    """

    source = (
        _REPO_ROOT / "00_auto_trade" / "src" / "auto_trade" / "app" / "manage_execution.py"
    ).read_text(encoding="utf-8")
    for phase in _DECLARED_PHASES:
        assert 'phases.mark("%s")' % phase in source, phase
    # 발화는 ``run_once`` 의 finally 단 한 곳이 소유한다(예외 틱도 내역을 남기려면 그래야 한다).
    assert source.count("phases.log_if_slow()") == 1
    assert "finally:\n            phases.log_if_slow()" in source


_ENTRY_PHASES = (
    "recovery_scan",
    "intent_reap",
    "ready_read",
    "lease_acquire",
    "recovery_finalize",
    "portfolio_read",
    "process_intent",
)


def test_the_entry_lane_is_instrumented_too():
    """결함 B 는 4레인 클래스다 — manage 만 계측하면 원인이 entry 일 때 아무 숫자도 안 나온다.

    (라이브 실측: ``entry ... run 2.70s`` · ``4.09s`` — manage 와 같은 단일 reducer 스레드.)
    """

    source = (
        _REPO_ROOT / "00_auto_trade" / "src" / "auto_trade" / "app" / "entry_execution.py"
    ).read_text(encoding="utf-8")
    for phase in _ENTRY_PHASES:
        assert 'phases.mark("%s")' % phase in source, phase
    assert source.count("phases.log_if_slow()") == 1
    assert ("finally:" + chr(10) + " " * 12 + "phases.log_if_slow()") in source
