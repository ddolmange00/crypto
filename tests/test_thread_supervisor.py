"""F3 (P5-1) ThreadSupervisor 계약 테스트 — 데몬 스레드 생존 감시 + 재기동 + crash-loop 가드.

스레드 실제 sleep 없이 check_once() 를 직접 호출(loop 우회)로 검증 — 스위트 속도 유지.
"""

from __future__ import annotations

from bot_app.loops import ThreadSupervisor, is_thread_supervisor_enabled


class _FakeThread:
    """is_alive() 를 제어 가능한 스레드 대역(실 스레드 미기동)."""

    def __init__(self, alive: bool = True) -> None:
        self._alive = alive

    def is_alive(self) -> bool:
        return self._alive

    def kill(self) -> None:
        self._alive = False


def test_dead_thread_restarted_and_alerted():
    """(i) 등록 스레드 사망 → 팩토리 재호출 + 경보 발송."""
    alerts: list = []
    made: list = []
    dead = _FakeThread(alive=False)

    def factory():
        t = _FakeThread(alive=True)
        made.append(t)
        return t

    sup = ThreadSupervisor(alert_fn=alerts.append)
    sup.register("scan-loop", factory, dead)
    sup.check_once()

    assert len(made) == 1, "사망 스레드는 팩토리로 1회 재기동돼야 함"
    assert any("scan-loop" in a for a in alerts), "사망 경보에 스레드 이름 포함"


def test_alive_thread_noop():
    """(iv) 정상(alive) 스레드 → 재기동·경보 없음."""
    alerts: list = []
    made: list = []
    alive = _FakeThread(alive=True)

    def factory():
        t = _FakeThread(alive=True)
        made.append(t)
        return t

    sup = ThreadSupervisor(alert_fn=alerts.append)
    sup.register("position-monitor", factory, alive)
    sup.check_once()

    assert made == [], "정상 스레드는 재기동하지 않음"
    assert alerts == [], "정상 스레드는 경보 없음"


def test_crash_loop_gives_up_after_max_with_single_alert():
    """(ii) 롤링 윈도우 내 재기동 3회 초과 → 재기동 중단 + '포기' 경보 1회(스팸 없음)."""
    alerts: list = []
    made: list = []
    cur = _FakeThread(alive=False)

    def factory():
        # 재기동해도 즉시 죽는 스레드(crash-loop 시뮬)
        t = _FakeThread(alive=False)
        made.append(t)
        return t

    sup = ThreadSupervisor(alert_fn=alerts.append, window_sec=600, max_restarts=3)
    sup.register("scan-loop", factory, cur)

    # 6회 점검 — 3회 재기동 후 포기, 이후는 no-op
    for _ in range(6):
        sup.check_once()

    assert len(made) == 3, "허용 재기동(3회)까지만 시도하고 이후 포기"
    giveup = [a for a in alerts if "포기" in a]
    assert len(giveup) == 1, "'수동 개입 필요' 포기 경보는 정확히 1회(스팸 금지)"


def test_crash_loop_window_prunes_old_restarts():
    """윈도우 밖 재기동 이력은 만료 → crash-loop 카운트에서 제외(무한 봇에서 재기동 재허용)."""
    alerts: list = []
    made: list = []
    cur = _FakeThread(alive=False)

    def factory():
        t = _FakeThread(alive=False)
        made.append(t)
        return t

    sup = ThreadSupervisor(alert_fn=alerts.append, window_sec=600, max_restarts=3)
    sup.register("scan-loop", factory, cur)

    # t=0,1,2 에 3회 재기동(윈도우 내)
    sup.check_once(now=0.0)
    sup.check_once(now=1.0)
    sup.check_once(now=2.0)
    assert len(made) == 3
    # 윈도우(600s) 지난 뒤 점검 → 옛 이력 prune → 재기동 재허용(포기 아님)
    sup.check_once(now=700.0)
    assert len(made) == 4, "윈도우 밖 이력 prune 후 재기동 재허용"
    assert [a for a in alerts if "포기" in a] == [], "prune 되면 포기 경보 없음"


def test_alert_failure_does_not_block_restart():
    """경보 발송 실패해도 재기동은 계속(spec: 실패해도 계속)."""
    made: list = []
    dead = _FakeThread(alive=False)

    def factory():
        t = _FakeThread(alive=True)
        made.append(t)
        return t

    def bad_alert(_msg):
        raise RuntimeError("telegram down")

    sup = ThreadSupervisor(alert_fn=bad_alert)
    sup.register("safety-monitor", factory, dead)
    sup.check_once()  # 경보 예외를 삼키고 재기동 진행

    assert len(made) == 1, "경보 실패해도 팩토리 재기동은 수행"


def test_shutdown_flag_suppresses_restart_and_alert(monkeypatch):
    """S2 보완: shutdown 요청 상태에서 dead thread → 재기동·경보 0 (정상 종료 오인 방지)."""
    from bot_app.state import _state

    alerts: list = []
    made: list = []
    dead = _FakeThread(alive=False)

    def factory():
        t = _FakeThread(alive=True)
        made.append(t)
        return t

    sup = ThreadSupervisor(alert_fn=alerts.append)
    sup.register("scan-loop", factory, dead)

    monkeypatch.setattr(_state, "_shutdown_requested", True)
    sup.check_once()

    assert made == [], "shutdown 중에는 재기동하지 않음"
    assert alerts == [], "shutdown 중에는 경보 없음"


def test_supervisor_enabled_env_toggle(monkeypatch):
    """(iii) env=0 → 미기동 판정. 기본(미설정)=ON."""
    monkeypatch.setenv("CRYPTO_THREAD_SUPERVISOR_ENABLED", "0")
    assert is_thread_supervisor_enabled() is False
    monkeypatch.setenv("CRYPTO_THREAD_SUPERVISOR_ENABLED", "1")
    assert is_thread_supervisor_enabled() is True
    monkeypatch.delenv("CRYPTO_THREAD_SUPERVISOR_ENABLED", raising=False)
    assert is_thread_supervisor_enabled() is True


def test_registered_names_reflect_registration():
    sup = ThreadSupervisor()
    sup.register("scan-loop", lambda: None, _FakeThread())
    sup.register("safety-monitor", lambda: None, _FakeThread())
    assert sup.registered_names() == ["scan-loop", "safety-monitor"]
