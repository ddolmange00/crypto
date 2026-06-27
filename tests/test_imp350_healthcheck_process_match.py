"""IMP-350 — cryptobot_healthcheck 프로세스 매칭 엄격화.

구버그: `"bot.py" in line and "python" in line.lower()` → screen 래퍼·login wrapper·
무관 helper(argv 에 bot.py 포함) 를 봇으로 오인.
수정: restart_bot.sh BOT_PATTERN(`^\\S*[Pp]ython\\S* -u bot.py$`) 과 동일 SSOT regex.
"""
from __future__ import annotations

from scripts.ops.cryptobot_healthcheck import _BOT_CMD_RE


def _m(cmd: str) -> bool:
    return _BOT_CMD_RE.match(cmd) is not None


def test_matches_real_bot_commands():
    # 단순 python3 실행
    assert _m("python3 -u bot.py")
    # macOS Xcode Python 전체 경로 (대문자 Python)
    assert _m(
        "/Applications/Xcode.app/Contents/Developer/Library/Frameworks/"
        "Python3.framework/Versions/3.9/Resources/Python.app/Contents/MacOS/Python -u bot.py"
    )
    # 대문자 P 단독
    assert _m("Python -u bot.py")
    assert _m("/usr/bin/python3.11 -u bot.py")


def test_excludes_screen_wrapper():
    """screen 래퍼 — command 가 SCREEN 으로 시작(첫 토큰이 python 아님) → 제외."""
    assert not _m(
        "SCREEN -dmS cryptobot bash -lc cd '/Users/ljm/CRYPTO_PROJECT'; "
        "CRYPTO_LOG_FILE='/tmp/cryptobot.log' exec 'python3' -u bot.py > '/tmp/cryptobot.out' 2>&1"
    )


def test_excludes_login_and_bash_wrappers():
    assert not _m("login -pflq ljm /bin/bash -lc cd '/Users/ljm/CRYPTO_PROJECT'; exec python3 -u bot.py")
    assert not _m("-bash")


def test_excludes_unrelated_helper_with_botpy_in_argv():
    """Codex/helper 프로세스가 argv(JSON 등)에 bot.py·python 문자열을 포함해도 제외."""
    assert not _m(
        "/Users/ljm/.codex/.../MacOS/SkyComputerUseClient turn-ended "
        '{"cwd":"/Users/ljm/CRYPTO_PROJECT","msg":"... python bot.py ..."}'
    )


def test_excludes_main_py_and_args():
    """main.py·인자 동반 실행은 매칭 안 함(restart_bot.sh 와 동일 — 봇은 무인자 `-u bot.py`)."""
    assert not _m("python3 -u main.py --once")
    assert not _m("python3 main.py")
    assert not _m("python3 -u bot.py --scan-interval 60")  # 인자 동반(현 런처는 무인자)


def test_find_bot_process_smoke():
    """_find_bot_process 호출 시 dict 반환(ok 키 존재) — ps 실행 smoke."""
    from scripts.ops.cryptobot_healthcheck import _find_bot_process
    r = _find_bot_process()
    assert isinstance(r, dict) and "ok" in r
    if r["ok"]:
        assert "n_matches" in r and r["n_matches"] >= 1
