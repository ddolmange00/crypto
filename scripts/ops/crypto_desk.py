"""CRYPTO 데스크탑 앱 서버 — CryptoTrader.app의 유일한 데이터·제어면 (:9103).

대표님 확정(2026-08-01): "대시보드 내용을 이 앱에다가 구현 — **대시보드는 이제 없어질거야.**"
데이터는 `dashboard/crypto_reader.py`(순수 stdlib·sqlite ro)를 인프로세스로 직접 호출한다 —
읽기 로직은 복제하지 않고(이원화 금지), 은퇴 대상이던 FastAPI/uvicorn 웹서버 껍데기(:9102,
`dashboard/app.py`)는 **2026-08-17 삭제 완료**다(U-i). 마지막 미이관 표면이던 LLM 복기 2면은
`/api/llm/reviews` 로 이관됐다.

* GET  ``/``            — Desk v2 셸(브리핑/자동매매/관측/백테스트/자가발전).
* GET  ``/desk/*.js``   — 고정 allowlist의 Desk v2 화면·차트 모듈.
* GET  ``/api/status``  — 봇(프로세스 프로브)·kill·포지션 요약.
* GET  ``/api/trade`` · ``/api/overview`` · ``/api/briefing`` · ``/api/funnel`` — 앱 자체 데이터면.
* GET  ``/api/context`` — LLM 컨텍스트 단일 표면(스키마 버전·섹션별 as_of·토큰 예산·절단 선언).
* GET  ``/api/llm/reviews`` — LLM 복기 2면(청산 채점 집계 · 관리 섀도우 비교 — 표시 전용).
* GET  ``/api/replay/entries`` · ``/api/replay/compare`` — 완료 성적 목록 / A vs B 비교(차이 열).
* GET  ``/api/replay/dials`` — 전략별 오버라이드 가능 다이얼 + 현재값(변주 폼 재료).
* POST ``/api/ctl``     — {target: bot, action: start|stop|restart} → ``./ctl`` 위임.
* POST ``/api/kill``    — {op: manual|clear, reason} → ``python3 -m auto_trade.app kill-manual/clear``.
* POST ``/api/bundle_draft`` — 자연어 전략 초안 큐(Replay Lab 입력 대기열).
* POST ``/api/replay/variation`` — 다이얼 변주 → 번들 저장(LLM 미경유, 조립과 같은 검증).

안전 계약:
* **바인드 = 127.0.0.1 고정** (외부 노출 없음). 모든 제어는 기존 운영 SSOT(``./ctl``·app CLI)로
  위임만 한다 — 이 파일에 프로세스 kill/nohup 로직 없음(5-OPS 준수).
* **localhost CSRF 방어**: POST는 커스텀 헤더 ``X-Crypto-Desk: 1`` 필수(교차 출처 JS는 preflight
  없이 커스텀 헤더를 붙일 수 없고, 이 서버는 CORS를 일절 승인하지 않으므로 외부 웹페이지가
  버튼을 대신 누를 수 없다) + Origin 헤더가 있으면 same-origin만 허용.
* 봇 기동/정지 버튼은 대표님이 직접 누르는 채널이다 — runtime 시작 승인 규율의 *실행 방법*이지
  자동 기동이 아니다(데스크는 스스로 봇을 시작하지 않는다).
* macOS 알림: 배경 폴러가 v3_status를 읽어 kill 래치 변화·열린 포지션 수 변화를
  ``osascript display notification``으로 미러링(관측 전용, 봇 코드 무접촉).

실행: ``python3 scripts/ops/crypto_desk.py`` (포그라운드) / ``--ensure`` (이미 떠 있으면 0으로
종료, 아니면 자식으로 분리 기동 — CryptoTrader.app 런처가 쓰는 모드).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ``python scripts/ops/crypto_desk.py`` loads this file as ``__main__``.  Register
# that instance before desk_jobs imports the package name, otherwise producer
# threads would execute against a second module with separate LLM/cache state.
if __name__ == "__main__":
    sys.modules.setdefault("scripts.ops.crypto_desk", sys.modules[__name__])

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CTL = PROJECT_ROOT / "ctl"
CTL_PY = PROJECT_ROOT / "scripts" / "ops" / "crypto_ctl.py"
DESK_HOST = "127.0.0.1"
DESK_PORT = int(os.environ.get("CRYPTO_DESK_PORT") or 9103)
# (2026-08-17 U-i) 구 대시보드(:9102)는 삭제됐다 — 데스크는 그 포트에 어떤 의존도 없다.
_CTL_TIMEOUT_SECONDS = 120.0  # ctl bot restart는 graceful 유예+SIGKILL escalate까지 품는다
_OBSERVE_AUTOSTART_TIMEOUT_SECONDS = 30.0
# 부팅-창 판정 예산 (2026-09-03 실사고: 머신 부하에서 spawn→signed 가 17s+ 를 먹자
# ①10s readiness 가 우리 데스크를 '미기동'으로, ②한 발짜리 서명 probe 가 부팅 중인
# 우리 데스크를 'NON-desk'로 오판·거부했다). 셸의 ensure 하드 타임아웃 75s 안에
# 최악 복합 경로(grace 소진→해제→fresh spawn→readiness)가 20+50=70s 로 들어온다.
_FOREIGN_PORT_GRACE_SECONDS = 20.0
_DESK_READY_TIMEOUT_SECONDS = 50.0
_NOTIFY_POLL_SECONDS = 10.0
#: 요청이 떠 있는 동안 알림 폴러가 물러서는 간격과 그 최대 횟수 (합 = 최대 30초 지연).
_NOTIFY_BUSY_BACKOFF_SECONDS = 5.0
_NOTIFY_MAX_DEFERRALS = 6
_IS_WINDOWS = sys.platform == "win32"
_DESK_BOOT_LOG = PROJECT_ROOT / "logs" / "crypto_desk_boot.log"
_DESK_OWNER_FILE = PROJECT_ROOT / "logs" / ".crypto_desk_owner"
_DESK_LIFECYCLE_LOCK = PROJECT_ROOT / "logs" / ".crypto_desk_lifecycle.lock"
# 자동매매 토글 = 봇 수명주기의 SSOT (대표님 계약 2026-08-10).
#   ON  → 앱을 꺼도 봇은 계속 돈다 · 앱 기동이 죽은 봇을 복원한다
#   OFF → 봇 정지 상태(토글이 그 자리에서 정지) — 앱 종료는 봇을 건드리지 않는다(2026-09-03 계약)
# 앱 수명주기가 아니라 이 토글이 봇을 소유한다. 파일은 재부팅을 견디는 durable 상태이고,
# 존재 자체가 ON 이다(내용은 사람이 읽을 기록용). logs/ 가 아니라 런타임 데이터 옆에 두는 이유는
# 로그 로테이션·정리가 매매 의사를 지워서는 안 되기 때문이다.
_AUTOTRADE_FLAG = PROJECT_ROOT / "data" / "auto_trade_runtime" / "autotrade_enabled"
_LLM_REFRESH_SECONDS = int(os.environ.get("CRYPTO_LLM_REFRESH_SECONDS") or 1800)
_LLM_PRODUCERS = (
    ("desk_brief", PROJECT_ROOT / "scripts" / "llm" / "ollama_desk_brief.py"),
    ("manage_shadow", PROJECT_ROOT / "scripts" / "llm" / "ollama_manage_shadow.py"),
    ("trade_review", PROJECT_ROOT / "scripts" / "llm" / "ollama_trade_review.py"),
)
_LLM_STATE_LOCK = threading.Lock()
_LLM_STATE: dict = {
    "running": False,
    "last_started_at": None,
    "last_finished_at": None,
    "producers": {},
}

_ALLOWED_CTL = {("bot", "start"), ("bot", "stop"), ("bot", "restart")}


def _interpretation_db_path() -> Path:
    from dashboard.desk_interpretation import STORE_NAME

    return PROJECT_ROOT / "data" / "auto_trade_runtime" / STORE_NAME


#: 패널별 **최소 기록 간격(초)**. 여기 없는 패널은 종전대로 200 GET 마다 기록한다.
#:
#: D2 2차(2026-09-14) 실측: ``ollama_desk_brief.sqlite3`` 는 8.29 GB 이고 그 중 **5.76 GB 가
#: ``observe`` 패널 5,509행**(행당 평균 1.05 MB)이다. ``save_evidence`` 는 payload 가 바이트
#: 단위로 같을 때만 행을 재사용하는데 관찰 payload 에는 호가·나이·``queried_at`` 이 들어 있어
#: **매 요청 반드시 새 행**이다 — 즉 12초 폴링이 1 MB 를 8 GB 짜리 rollback-journal
#: (``journal_mode=delete``) sqlite 에 계속 INSERT 하고 되읽었다. 그게 라이브 로그에서 total
#: 31.0 s 중 이름 없이 남던 ~18 s 다(1차 계측은 ``self._json`` 을 부르기 전에 total 을 끊었다).
#: 간격을 두면 증거 흐름은 유지되고(지금도 분당 1 스냅샷) 쓰기는 1/5 로 준다. 건너뛴 응답은
#: 직전 스냅샷의 id 를 빌려 쓰지 않고 ``capture_throttled`` 로 그 사실을 말한다.
_CAPTURE_MIN_INTERVAL_S = {"observe": 60.0}
_CAPTURE_LAST: dict = {}
_CAPTURE_LAST_LOCK = threading.Lock()


def _capture_desk_response(path: str, payload: dict) -> dict:
    """Archive selected data GETs, after assembly, without changing existing fields."""
    from dashboard.desk_interpretation import capture_response

    parsed = urllib.parse.urlsplit(path)
    if parsed.path in {"/api/markets", "/api/hyperliquid/cohort"}:
        from dashboard.desk_interpretation import capture_content
        from scripts.ops.desk_data import briefing_content_snapshot

        def content_rows(kind, rows, context=None):
            if not isinstance(rows, list):
                return rows
            return [{**row, **capture_content(_interpretation_db_path(),
                        briefing_content_snapshot(kind, row, context=context))}
                    if isinstance(row, dict) else row for row in rows]

        # Copy the producer payload: cached source rows never acquire generated
        # prose or archive metadata and never become their own next model input.
        if parsed.path == "/api/markets":
            people = payload.get("public_figures")
            return {**payload, "news": content_rows("news", payload.get("news")),
                    "public_figures": ({**people, "rows": content_rows("people", people.get("rows"))}
                                       if isinstance(people, dict) else people)}
        return {**payload, "rows": content_rows("whales", payload.get("rows"), payload)}
    panels = {
        "/api/trade": "trade", "/api/trade/journal": "trade_journal",
        "/api/briefing": "briefing", "/api/observe": "observe",
        "/api/rejected": "rejected", "/api/insights": "insights", "/api/roster": "roster",
        "/api/replay/entries": "replay_entries", "/api/replay/compare": "replay_compare",
        "/api/replay/result": "replay_result",
    }
    panel = panels.get(parsed.path)
    if panel is None:
        return payload
    query = urllib.parse.parse_qs(parsed.query)
    keys = {
        # D2(2026-09-14): ``sections`` 가 빠져 있으면 core 응답과 deep 응답이 **같은 scope** 로
        # 아카이브돼 서로를 덮는다 — 두 조립은 다른 표면이므로 증거 좌표도 달라야 한다.
        "observe": ("symbol", "tf", "sections"),
        "trade_journal": ("position_id", "page", "page_size", "as_of"),
        "replay_compare": ("a", "b"),
    }.get(panel, ())
    params = {key: query[key][0] for key in keys if key in query}
    if panel == "observe":
        params["symbol"] = str(payload.get("symbol") or params.get("symbol") or "BTCUSDT").upper()
        params["sections"] = str(params.get("sections") or payload.get("sections") or "all").lower()
        if params["sections"] == "deep":
            params.pop("tf", None)   # 분석 판은 TF 와 무관한 조립이다(좌표에 거짓 축을 넣지 않는다)
        else:
            params["tf"] = params.get("tf") or "15m"
    source_ref = parsed.path + ("?" + urllib.parse.urlencode(sorted(params.items())) if params else "")
    scope_params = {key: value for key, value in params.items() if key != "as_of"}
    scope = panel + (":" + ":".join(scope_params[key] for key in sorted(scope_params)) if scope_params else "")
    interval = _CAPTURE_MIN_INTERVAL_S.get(panel)
    if interval is not None:
        now = time.monotonic()
        with _CAPTURE_LAST_LOCK:
            last = _CAPTURE_LAST.get(scope)
            due = last is None or now - last >= interval
            if due:
                _CAPTURE_LAST[scope] = now
        if not due:
            from dashboard.desk_interpretation import capture_skipped

            return capture_skipped(payload, reason=(
                f"capture_interval:{scope} — 직전 스냅샷이 {round(now - last, 1)}초 전이라 "
                f"이 응답은 아카이브하지 않았습니다(최소 간격 {round(interval)}초)."),
                db_path=_interpretation_db_path(), scope=scope)
    return capture_response(_interpretation_db_path(), payload, scope=scope, panel=panel,
                            source_ref=source_ref, source_cutoff=params.get("as_of"))


def autotrade_enabled() -> bool:
    """자동매매 토글 상태. 파일 존재 = ON."""
    try:
        return _AUTOTRADE_FLAG.is_file()
    except OSError:
        # 판정 불가는 OFF 로 읽지 않는다 — OFF 로 읽으면 teardown 이 돌던 봇을 죽인다.
        # 켜져 있다고 보고 봇을 남기는 쪽이 안전하다(대표님이 앱에서 다시 끌 수 있다).
        return True


def set_autotrade(enabled: bool) -> None:
    """토글을 durable 하게 기록한다. 앱 종료·재부팅을 넘어 유지된다."""
    if enabled:
        _AUTOTRADE_FLAG.parent.mkdir(parents=True, exist_ok=True)
        _AUTOTRADE_FLAG.write_text(
            f"on\n# 자동매매 ON — 앱을 꺼도 봇은 계속 돕니다 ({_now_iso()})\n",
            encoding="utf-8",
        )
        return
    try:
        _AUTOTRADE_FLAG.unlink()
    except FileNotFoundError:
        pass


def _now_iso() -> str:
    from datetime import datetime as _dt, timezone as _tz

    return _dt.now(_tz.utc).astimezone().isoformat(timespec="seconds")


def _win_helpers():
    """Lazy import — keeps desk importable when scripts/ops is on sys.path."""
    ops_dir = str(Path(__file__).resolve().parent)
    if ops_dir not in sys.path:
        sys.path.insert(0, ops_dir)
    import win_process as wp  # type: ignore

    return wp


def _python_bin(*, windowed: bool = False) -> str:
    """Desk/ctl child interpreter — prefer project venv; windowed→pythonw on Windows."""
    override = os.environ.get("CRYPTO_OPS_PYTHON")
    if override:
        base = override
    elif _IS_WINDOWS:
        candidates = (
            PROJECT_ROOT / ".venv-win" / "Scripts" / "python.exe",
            PROJECT_ROOT / ".venv" / "Scripts" / "python.exe",
        )
        base = str(next((path for path in candidates if path.is_file()), Path(sys.executable)))
    else:
        venv_py = PROJECT_ROOT / ".venv" / "bin" / "python"
        base = str(venv_py) if venv_py.is_file() else sys.executable
    if windowed and _IS_WINDOWS:
        return _win_helpers().prefer_pythonw(base)
    return base


def _ctl_cmd(*args: str) -> list[str]:
    """Cross-platform ``./ctl`` invocation (Windows has no POSIX shell ctl wrapper)."""
    # ctl itself is short-lived CLI — use python.exe (hidden via CREATE_NO_WINDOW).
    if _IS_WINDOWS or not CTL.is_file():
        return [_python_bin(windowed=False), "-X", "utf8", str(CTL_PY), *args]
    return [str(CTL), *args]


def _detached_popen(cmd: list[str], **kwargs) -> subprocess.Popen:
    """Spawn a child that survives the parent shell exiting (app lifecycle, no console)."""
    if _IS_WINDOWS:
        wp = _win_helpers()
        return wp.popen_hidden(
            cmd,
            cwd=kwargs.get("cwd"),
            env=kwargs.get("env"),
            stdout=kwargs.get("stdout", subprocess.DEVNULL),
            stderr=kwargs.get("stderr", subprocess.DEVNULL),
            stdin=kwargs.get("stdin", subprocess.DEVNULL),
            detached=True,
        )
    kw = dict(kwargs)
    kw.setdefault("start_new_session", True)
    return subprocess.Popen(cmd, **kw)


def _append_boot_log(message: str) -> None:
    """Windowless bootstrap diagnostics. Failure to log must not block desk startup."""
    try:
        import datetime as _dt

        _DESK_BOOT_LOG.parent.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        with _DESK_BOOT_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {message.rstrip()}\n")
    except OSError:
        pass


@contextmanager
def _lifecycle_lease(timeout_seconds: float = 60.0):
    """Serialize a complete teardown with the next desktop owner's claim."""
    src = PROJECT_ROOT / "00_auto_trade" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from auto_trade.storage.process_lock import ProcessLease, SingletonAlreadyHeld

    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while True:
        try:
            lease = ProcessLease.acquire(_DESK_LIFECYCLE_LOCK)
            break
        except SingletonAlreadyHeld:
            if time.monotonic() >= deadline:
                raise TimeoutError("desk lifecycle lock timed out") from None
            time.sleep(0.05)
    try:
        yield
    finally:
        lease.release()


def _owner_is_current(owner_token: str | None) -> bool:
    if not owner_token:
        return True
    try:
        return _DESK_OWNER_FILE.read_text(encoding="ascii").strip() == owner_token
    except OSError:
        return False


def _read_owner() -> tuple[bool, str | None]:
    try:
        return True, _DESK_OWNER_FILE.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return False, None


def _write_owner(owner_token: str) -> None:
    _DESK_OWNER_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = _DESK_OWNER_FILE.with_name(
        f"{_DESK_OWNER_FILE.name}.{os.getpid()}.tmp"
    )
    try:
        temporary.write_text(owner_token + "\n", encoding="ascii")
        os.replace(temporary, _DESK_OWNER_FILE)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _claim_owner(owner_token: str | None) -> tuple[bool, str | None]:
    """Atomically supersede older teardown and return rollback state for failed ensure."""
    if not owner_token:
        return False, None
    with _lifecycle_lease():
        previous = _read_owner()
        _write_owner(owner_token)
        return previous


def _restore_owner_after_failed_ensure(
    failed_token: str | None, previous: tuple[bool, str | None]
) -> None:
    """Rollback only our failed claim; never overwrite a newer concurrent window."""
    if not failed_token:
        return
    with _lifecycle_lease():
        if not _owner_is_current(failed_token):
            return
        existed, previous_token = previous
        if existed and previous_token is not None:
            _write_owner(previous_token)
        else:
            try:
                _DESK_OWNER_FILE.unlink()
            except FileNotFoundError:
                pass


def _spawn_logged_detached(cmd: list[str]) -> subprocess.Popen:
    """Detached child with a durable stdout/stderr trail instead of DEVNULL."""
    _DESK_BOOT_LOG.parent.mkdir(parents=True, exist_ok=True)
    with _DESK_BOOT_LOG.open("ab", buffering=0) as output:
        return _detached_popen(
            cmd,
            cwd=str(PROJECT_ROOT),
            stdout=output,
            stderr=output,
            stdin=subprocess.DEVNULL,
        )


# ── 데이터 = crypto_reader 인프로세스 직독 (2026-08-01 대표님 확정: 대시보드 은퇴) ──────────
# "대시보드 내용을 이 앱에다가 구현 — 대시보드는 이제 없어질거야." 읽기 로직은 복제하지 않고
# dashboard/crypto_reader.py(순수 stdlib·sqlite ro)를 이 프로세스가 직접 호출한다(이원화 금지 —
# 삭제된 것은 FastAPI/uvicorn 웹서버 껍데기뿐). 실측: v3_admin 0.91s·v3_account 0.4s·
# daily_review 0.01s — 구 HTTP 경유(15s+ 관측)의 렉이 여기서 해소된다.
import sys as _sys

if str(PROJECT_ROOT) not in _sys.path:
    _sys.path.insert(0, str(PROJECT_ROOT))
# The desk's sibling modules (``desk_data``, ``desk_jobs``, ``win_process``) are imported lazily
# inside request handlers. As a script, ``scripts/ops`` is ``sys.path[0]`` by construction; when the
# module is IMPORTED (tests build the server in-process) that used to hold only as a side effect of
# ``_win_helpers()`` having run on an earlier request — U10's non-waiting ``/api/status`` path
# removed that accident and ``/api/trade`` raised ``ModuleNotFoundError: desk_data``. Pin it here.
_OPS_DIR = str(Path(__file__).resolve().parent)
if _OPS_DIR not in _sys.path:
    _sys.path.insert(0, _OPS_DIR)

_READER = None
# Reader 초기화만 직렬화한다. 캐시 producer는 이 락 밖에서 실행해 느린 집계가 다른 API 읽기를 막지 않는다.
_READER_LOCK = threading.RLock()
_CACHE: dict = {}
_CACHE_TTL_SECONDS = 5.0
_CACHE_LOCK = threading.RLock()
#: One single-flight lock PER KEY, not a fixed stripe set. 64 stripes meant ``hash(key) % 64``
#: could put a liveness probe behind a heavy read model: astra measured ``/api/status`` answering
#: ZERO times while a colliding producer was held, and with the Desk demoted to LOW I/O (hot-fix 7)
#: a heavy producer holds its lock for minutes (lead observed ~3 min after boot). The key set here
#: is the route/section vocabulary plus per-symbol suffixes — bounded and small — so a lock per key
#: costs nothing and removes the collision CLASS rather than making it rarer.
_CACHE_KEY_LOCKS: dict = {}
#: How long a non-waiting caller will hold still for a producer that is already running before it
#: gives up and answers from what it has. Small enough that a liveness probe cannot time out on it.
_CACHE_NOWAIT_GRACE_SECONDS = 0.05
#: 이 시간을 넘은 ``/api/observe`` 요청은 단계별 벽시계를 부팅 로그에 한 줄로 남긴다. 화면의
#: 폴링 주기(12 s)와 클라이언트 타임아웃(20 s) 사이에서 어느 리더가 느려졌는지 사후에 짚기 위한
#: 최소 계측이다 — 정상 응답에는 아무것도 남기지 않는다.
_OBSERVE_SLOW_LOG_SECONDS = 2.0


def _desk_data_module():
    """``_json`` 처럼 라우트 밖에서도 불리는 자리에서 쓰는 desk_data 핸들.

    모듈 최상단 import 는 순환이라 못 쓴다(desk_data 가 이 모듈의 경로 세팅에 의존). 여기서
    sys.modules 캐시를 타므로 요청당 비용은 없다.
    """
    import desk_data

    return desk_data


def _cache_key_lock(key: str):
    with _CACHE_LOCK:
        lock = _CACHE_KEY_LOCKS.get(key)
        if lock is None:
            lock = _CACHE_KEY_LOCKS[key] = threading.RLock()
        return lock


#: How many data GETs are being served right now. The background admin poller reads this and
#: stands aside rather than starting the same expensive producer the request is waiting on
#: (py-spy of a cold ``/api/observe``: ``_notifier_loop`` -> ``_fetch_v3_admin`` was 25.6 % of the
#: samples, running concurrently with the request in the notifier thread).
_INFLIGHT_REQUESTS = 0
_INFLIGHT_LOCK = threading.Lock()


@contextmanager
def _request_in_flight():
    global _INFLIGHT_REQUESTS
    with _INFLIGHT_LOCK:
        _INFLIGHT_REQUESTS += 1
    try:
        yield
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT_REQUESTS -= 1


def _requests_in_flight() -> int:
    with _INFLIGHT_LOCK:
        return _INFLIGHT_REQUESTS


def _reader():
    global _READER
    with _READER_LOCK:
        if _READER is None:
            import desk_data

            # 리더 생성은 desk_data 팩토리 하나만 쓴다 — 데스크와 LLM 스크립트가 같은
            # 조립(llm_context)을 같은 소스로 읽게 하기 위한 단일 진입점(이원화 금지).
            _READER = desk_data.build_reader()
        return _READER


def _run_receipted_lane(lane: str) -> dict:
    """Run one daemon iteration through the same receipt claimed by control jobs."""
    from scripts.ops import desk_jobs

    try:
        return desk_jobs.run_lane(lane, producer="thread")
    except Exception as exc:  # a receipt failure must not kill the long-lived desk thread
        detail = f"{type(exc).__name__}: {exc}"
        _append_boot_log(f"{lane} receipt/run failed: {detail}")
        return {
            "lane": lane,
            "producer": "thread",
            "processed": 0,
            "errors": [detail],
            "idempotent_skip": False,
            "details": {},
        }


def _lane_freshness(lane: str) -> dict:
    """Read-only producer liveness projection; missing evidence stays nullable."""
    try:
        from scripts.ops import desk_jobs

        return desk_jobs.lane_freshness(lane)
    except Exception:
        return {"last_produced_kst": None, "age_min": None, "producer": None}


def _hyperliquid_collector_loop(*, once: bool = False) -> dict | None:
    """Refresh the credential-free public cohort on an isolated 15-minute lane.

    ``once=True`` is the control-registry job seam.  The daemon and the job use this
    same body so capture behavior cannot drift during the S16-c ownership transfer.
    """
    if not once:
        while True:
            _run_receipted_lane("hyperliquid-cohort")
            from scripts.ops import desk_jobs

            time.sleep(desk_jobs.seconds_until_next_slot("hyperliquid-cohort"))
    try:
        from auto_trade.storage.hyperliquid_observations import (
            SqliteHyperliquidObservationStore,
        )
        from auto_trade.market_data.hyperliquid_collector import HyperliquidCohortCollector
        from auto_trade.market_data.sources.hyperliquid_transport import (
            HyperliquidPublicTransport,
        )
        from auto_trade.market_data.sources.hyperliquid_source import (
            parse_verified_wallet_identities,
        )

        target = PROJECT_ROOT / "data" / "auto_trade_runtime" / "hyperliquid_observations.sqlite3"
        labels_path = PROJECT_ROOT / "config" / "hyperliquid_verified_wallets.json"
        identities = parse_verified_wallet_identities(
            json.loads(labels_path.read_text(encoding="utf-8"))
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        collector = HyperliquidCohortCollector(
            HyperliquidPublicTransport(timeout_seconds=30.0),
            SqliteHyperliquidObservationStore(target),
            verified_identities=identities,
        )
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        _append_boot_log(f"hyperliquid cohort disabled: {detail}")
        return {"processed": 0, "errors": [detail]} if once else None
    errors: list[str] = []
    details: dict = {}
    processed = 0
    try:
        result = collector.capture()
        processed = int(bool(result.inserted))
        details = {
            "capture_id": result.capture_id,
            "inserted": bool(result.inserted),
            "attempted_wallets": int(result.attempted_wallets),
            "successful_wallets": int(result.successful_wallets),
        }
        _append_boot_log(
            "hyperliquid cohort captured: "
            f"{result.successful_wallets}/{result.attempted_wallets} wallets"
        )
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        errors.append(detail)
        _append_boot_log(f"hyperliquid cohort refresh failed: {detail}")
    return {"processed": processed, "errors": errors, "details": details}


def _macro_refresh_seconds(now: datetime) -> float:
    """Tighten polling only around a known release; otherwise protect public sources."""
    try:
        from auto_trade.market_data.macro_calendar import all_events

        deltas = [
            (event.scheduled_at.astimezone(timezone.utc) - now).total_seconds()
            for event in all_events()
        ]
        nearest = min((abs(delta) for delta in deltas), default=float("inf"))
    except Exception:  # noqa: BLE001 — scheduler remains fail-soft
        return 3600.0
    if nearest <= 2 * 60:
        return 30.0
    if nearest <= 10 * 60:
        return 60.0
    if nearest <= 60 * 60:
        return 120.0
    # Recheck hourly even outside release windows (source retries and daily history).
    # Wake sooner when approaching T-1h, then enter the 120/60/30s cadence.
    future = [delta for delta in deltas if delta > 60 * 60]
    until_window = min((delta - 60 * 60 for delta in future), default=86400.0)
    return max(30.0, min(3600.0, until_window))


def _macro_release_cycle(*, once: bool = False) -> dict:
    """Collect official macro releases once; desk_jobs owns the persisted due guard."""
    del once
    from scripts.macro.fetch_macro_releases import run_collection_cycle as collect_macro

    data_dir = PROJECT_ROOT / "data" / "auto_trade_runtime"
    data_dir.mkdir(parents=True, exist_ok=True)
    wall_now = datetime.now(timezone.utc)
    try:
        receipt = collect_macro(data_dir, now=wall_now,
                                    history_path=PROJECT_ROOT / "data" / "reference" / "macro_monthly_history.sqlite3")
        inserted = int(receipt["inserted"])
        details = {
            "rows": int(receipt["rows"]),
            "inserted": inserted,
            "row_errors": int(receipt["row_errors"]),
            "skipped_sources": list(receipt.get("skipped_sources") or []),
            "sources": receipt.get("sources") or {},
        }
        _append_boot_log(
            f"macro briefing captured: {receipt['inserted']}/{receipt['rows']} new rows"
        )
        errors = [f"{source}: {item.get('error_code') or item.get('status')}"
                  for source, item in (receipt.get("sources") or {}).items()
                  if item.get("status") != "OK"]
        if receipt["row_errors"]:
            errors.append(f"macro row validation: {receipt['row_errors']}")
        return {"processed": inserted, "errors": errors, "details": details}
    except Exception as exc:  # noqa: BLE001 — public source failure is isolated
        detail = f"macro: {type(exc).__name__}: {exc}"
        _append_boot_log(f"macro briefing refresh failed: {detail}")
        return {"processed": 0, "errors": [detail], "details": {}}


def _public_figure_cycle(*, once: bool = False) -> dict:
    """Collect public-figure observations once on their independent five-minute lane."""
    del once
    from scripts.social.fetch_public_figure_posts import run_collection_cycle as collect_people

    data_dir = PROJECT_ROOT / "data" / "auto_trade_runtime"
    data_dir.mkdir(parents=True, exist_ok=True)
    wall_now = datetime.now(timezone.utc)
    try:
        receipt = collect_people(data_dir, now=wall_now)
        inserted = int(receipt["inserted"])
        details = {
            "inserted": inserted,
            "sources": len(receipt.get("sources") or {}),
        }
        _append_boot_log(f"public figure briefing captured: {inserted} new rows")
        return {"processed": inserted, "errors": [], "details": details}
    except Exception as exc:  # noqa: BLE001
        detail = f"public_figures: {type(exc).__name__}: {exc}"
        _append_boot_log(f"public figure briefing refresh failed: {detail}")
        return {"processed": 0, "errors": [detail], "details": {}}


def _briefing_observation_collector_loop() -> None:
    """Keep macro/public sublanes alive while sharing their control-job receipts."""
    while True:
        _run_receipted_lane("macro-releases")
        _run_receipted_lane("public-figures")
        time.sleep(30.0)


_CACHE_REASONS: dict = {}


def _cached(key: str, producer, *, wait: bool = True):
    """섹션별 TTL 캐시 + 단일 비행(stampede 방지) — 실패 = None(미확인, False 위장 금지).

    실패 사유는 ``_CACHE_REASONS[key]`` 에 보존한다(T2 검수 2026-08-04: 예외를 None 으로만
    삼키면 호출부·UI 가 '미생성'과 '읽기 실패'를 구분할 수 없다 — 사유 소멸 금지).

    ``wait=False`` = **LIVENESS 계약**: 이 호출자는 producer 를 절대 기다리지 않는다. 이미 누가
    같은 key 를 만들고 있으면 가진 값(나이와 함께 ``_CACHE_REASONS`` 에 사유 기록)을 그대로 주고,
    가진 값이 없으면 ``None``("warming")을 준다. ``/api/status`` · ``/`` 처럼 orchestrator
    keepalive 가 두드리는 경로가 무거운 read model 뒤에 줄 서는 것을 막는다 — 그게 astra 가 잰
    "producer 를 잡고 있는 동안 ``/api/status`` 응답 0회"이고, 데스크가 LOW I/O 로 내려간 뒤엔
    그 대기가 분 단위가 된다.
    """
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit is not None and now - hit[0] < _CACHE_TTL_SECONDS:
        return hit[1]
    # 같은 key만 단일비행으로 묶는다. producer는 sqlite/공개 GET/전기간 funnel을 포함할 수 있으므로
    # reader 전역 락 밖에서 계산하고, 공유 상태 대입만 짧게 잠근다.
    lock = _cache_key_lock(key)
    # -1 = block indefinitely (threading's own spelling for "no timeout").
    if not lock.acquire(timeout=-1 if wait else _CACHE_NOWAIT_GRACE_SECONDS):
        # A liveness/keepalive caller NEVER queues behind a producer. It answers from the last
        # value it has (however old — the caller is told the age), and says "warming" when there
        # has never been one. Blocking here is what made the orchestrator's probe hang.
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
            if hit is None:
                _CACHE_REASONS[key] = f"{key} 생성 중(warming) — 이전 값 없음"
            else:
                _CACHE_REASONS[key] = (
                    f"{key} 생성 중 — {time.monotonic() - hit[0]:.1f}s 전 값을 그대로 씀"
                )
        return None if hit is None else hit[1]
    try:
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
        if hit is not None and time.monotonic() - hit[0] < _CACHE_TTL_SECONDS:
            return hit[1]
        try:
            value = producer()
            reason = None
        except Exception as exc:
            value = None
            reason = f"{type(exc).__name__}: {exc}"
        with _CACHE_LOCK:
            if reason is None:
                _CACHE_REASONS.pop(key, None)
            else:
                _CACHE_REASONS[key] = reason
            _CACHE[key] = (time.monotonic(), value)
        return value
    finally:
        lock.release()


def _cache_reason(key: str) -> str | None:
    """key 의 마지막 producer 실패 사유(성공 시 None)."""
    with _CACHE_LOCK:
        return _CACHE_REASONS.get(key)


def _section(key: str, producer) -> dict:
    """캐시된 표면 섹션 — 실패는 ``{"available": False, "reason"}`` 로 화면까지 도달한다(빈 dict 금지)."""
    payload = _cached(key, producer)
    if payload is None:
        return {"available": False, "reason": _cache_reason(key) or f"{key} 생성 실패(사유 미기록)"}
    return payload


def _llm_status(*, probe: bool = False) -> dict:
    """Secret-free local LLM state for the app shell and briefing cards."""
    with _LLM_STATE_LOCK:
        state = json.loads(json.dumps(_LLM_STATE))
    if probe:
        try:
            from scripts.llm.ollama_client import ollama_status

            state["connection"] = ollama_status(timeout=3.0)
        except Exception as exc:
            state["connection"] = {
                "available": False,
                "ready": False,
                "provider": "ollama-local",
                "reason": f"{type(exc).__name__}: {exc}",
            }
    return state


def _llm_cycle() -> dict:
    """Run all advisory producers once; no output enters the order path."""
    import datetime as _dt
    from scripts.ops import desk_jobs

    full_cycle = desk_jobs.llm_full_cycle_due()

    with _LLM_STATE_LOCK:
        _LLM_STATE["last_started_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    connection = _llm_status(probe=True).get("connection") or {}
    with _LLM_STATE_LOCK:
        _LLM_STATE["connection"] = connection
    if not connection.get("ready"):
        reason = str(connection.get("reason") or "ollama not ready")[:500]
        return {
            "processed": 0,
            "errors": [f"ollama: {reason}"],
            "details": {
                "full_cycle": full_cycle,
                "skipped": True,
                "reason": reason,
            },
        }

    processed = 0
    errors: list[str] = []
    producers = _LLM_PRODUCERS if full_cycle else (("desk_content", _LLM_PRODUCERS[0][1]),)
    for name, script in producers:
        started = time.monotonic()
        try:
            cmd = [_python_bin(windowed=False), str(script)]
            if not full_cycle:
                cmd.append("--content-only")
            # The same desk producer also drains up to five saved page snapshots.
            timeout = 1020.0 if name == "desk_brief" else 600.0 if name == "desk_content" else 720.0
            if _IS_WINDOWS:
                proc = _win_helpers().run_hidden(
                    cmd,
                    cwd=PROJECT_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                )
            else:
                proc = subprocess.run(
                    cmd,
                    cwd=str(PROJECT_ROOT),
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                )
            lines = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()
            result = {
                "ok": proc.returncode == 0,
                "code": int(proc.returncode),
                "detail": lines[-1][:500] if lines else "completed without output",
                "elapsed_seconds": round(time.monotonic() - started, 2),
            }
        except Exception as exc:
            result = {
                "ok": False,
                "code": None,
                "detail": f"{type(exc).__name__}: {exc}"[:500],
                "elapsed_seconds": round(time.monotonic() - started, 2),
            }
        with _LLM_STATE_LOCK:
            _LLM_STATE["producers"][name] = result
        if result["ok"]:
            processed += 1
        else:
            errors.append(f"{name}: {result['detail']}")
    with _LLM_STATE_LOCK:
        _LLM_STATE["last_finished_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    return {
        "processed": processed,
        "errors": errors,
        "details": {"full_cycle": full_cycle, "producers": json.loads(json.dumps(_LLM_STATE["producers"]))},
    }


def _run_llm_cycle_guarded() -> dict:
    import datetime as _dt

    try:
        return _run_receipted_lane("llm-scheduler")
    finally:
        with _LLM_STATE_LOCK:
            _LLM_STATE["running"] = False
            _LLM_STATE["last_finished_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()


def _trigger_llm_cycle() -> bool:
    with _LLM_STATE_LOCK:
        if _LLM_STATE["running"]:
            return False
        _LLM_STATE["running"] = True
    threading.Thread(
        target=_run_llm_cycle_guarded,
        daemon=True,
        name="ollama-advisory-cycle",
    ).start()
    return True


def _llm_scheduler_loop(*, once: bool = False) -> dict | None:
    if once:
        return _llm_cycle()
    time.sleep(3.0)
    while True:
        _trigger_llm_cycle()
        from scripts.ops import desk_jobs

        time.sleep(desk_jobs.seconds_until_next_slot("llm-scheduler"))


def _unavailable(key: str) -> dict:
    """실패 응답 표준형 — 사유가 있으면 싣는다(조용한 available:false 금지)."""
    reason = _cache_reason(key)
    return {"available": False, "reason": reason} if reason else {"available": False}


def _fetch_v3_admin(timeout: float = 5.0, *, wait: bool = True) -> dict | None:
    """kill·open_positions·liveness·프로세스 — reader 인프로세스 직독(구 HTTP 프록시 대체).

    ``wait=False`` 는 liveness 계약(``_cached`` 참조): ``/api/status`` 와 ``/`` 는 producer 를
    기다리지 않고 가진 값(또는 warming)을 즉시 답한다.
    """
    del timeout
    return _cached("v3_admin", lambda: _reader().v3_admin(), wait=wait)


def _num(value) -> float | None:
    """표시 산술용 유한 실수 캐스팅 — bool/None/NaN/문자열은 전부 None(0 위조 금지)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and out not in (float("inf"), float("-inf")) else None


def _position_r_geometry(row: dict) -> dict:
    """열린 포지션의 SL/TP 까지 남은 거리 — %(가격) 와 R(위험단위) 둘 다.

    순수 산술이다(SQL 0 · 재판정 0). 부호 규약: **양수 = 아직 그 방향으로 남았다**.
      * LONG  ``sl_distance = mark − sl``   /  ``tp1_distance = tp1 − mark``
      * SHORT ``sl_distance = sl − mark``   /  ``tp1_distance = mark − tp1``
    R 환산 분모 = ``per_unit_risk``(= initial_risk_cash / initial_quantity), 봇이 favorable_r 을
    계산할 때 쓰는 그 분모 그대로다(manage_execution.py:315-318) — 그래서 이 R 값은 카드에 같이
    뜨는 current_r/mfe_r/mae_r 과 **같은 자**로 읽힌다.

    값을 못 만들면 0 을 지어내지 않고 ``*_reason`` 에 왜 못 만들었는지를 남긴다.
    """
    direction = str(row.get("direction") or row.get("side") or "").upper()
    sign = 1.0 if direction == "LONG" else (-1.0 if direction == "SHORT" else None)
    mark = _num(row.get("mark_price"))
    per_unit_risk = _num(row.get("per_unit_risk"))
    risk_reason = row.get("per_unit_risk_reason") or "R 환산 분모(per_unit_risk) 미확인"
    out: dict = {}
    for key, price, label in (
        ("sl", _num(row.get("stop_loss")), "손절가"),
        ("tp1", _num(row.get("take_profit_1")), "1차 익절가"),
    ):
        pct = r_mult = None
        reason = None
        if sign is None:
            reason = "포지션 방향 미상 — 거리 부호를 정할 수 없음"
        elif mark is None or mark <= 0:
            reason = "현재가(mark) 미확인 — 관측 마크가 아직 붙지 않음"
        elif price is None:
            reason = f"활성 보호주문에 {label} 없음(미배치 또는 이미 소진)"
        else:
            distance = (mark - price) * sign if key == "sl" else (price - mark) * sign
            pct = round(distance / mark * 100.0, 4)
            if per_unit_risk is None or per_unit_risk <= 0:
                reason = risk_reason
            else:
                r_mult = round(distance / per_unit_risk, 4)
        out[f"{key}_distance_pct"] = pct
        out[f"{key}_distance_r"] = r_mult
        out[f"{key}_distance_reason"] = reason
    return out


def _costs_block(account: dict | None) -> dict:
    """비용 축(수수료·펀딩) — 손실의 얼마가 비용이었는지.

    출처는 전부 ``shadow_account_state`` 의 durable 누계다(effect_store.py:9510-9518 —
    ``cash += realized_pnl − fee_quote`` 로 수수료는 실현손익과 **별도 컬럼**에 쌓이고, 펀딩은
    :6604 등에서 ``funding_pnl`` 에 쌓인다). 화면에 수수료가 한 글자도 없던 결함의 소비자면이다.

    ``fee_share_of_realized_loss`` 의 분모는 **수수료 前 실현손익(realized_pnl_gross)의 절댓값**이며
    ``fee_share_basis`` 로 그 정의를 같이 싣는다(분모를 오해하면 숫자가 거짓말이 된다). 실현손익이
    손실이 아니면 비율은 정의되지 않으므로 None + 사유.
    """
    account = account or {}
    fees = _num(account.get("fees_paid"))
    gross = _num(account.get("realized_pnl_gross"))
    funding = _num(account.get("funding_pnl"))
    settlements = account.get("funding_settlements") or {}
    missing_net_parts = [
        label for label, value in (
            ("실현손익", gross),
            ("수수료", fees),
            ("펀딩", funding),
        )
        if value is None
    ]
    share = None
    share_reason = None
    if fees is None:
        share_reason = "수수료 누계 미확인(shadow_account_state.fees_paid 없음)"
    elif gross is None:
        share_reason = "실현손익 누계 미확인(shadow_account_state.realized_pnl 없음)"
    elif gross >= 0:
        share_reason = "실현손익이 손실이 아님 — 손실 대비 수수료 비중은 정의되지 않습니다"
    else:
        share = round(fees / abs(gross) * 100.0, 2)
    return {
        "fees_paid": fees,
        "fees_reason": None if fees is not None else "shadow_account_state.fees_paid 미확인",
        "funding_pnl": funding,
        "funding_reason": (
            None if funding is not None
            else "shadow_account_state.funding_pnl 미확인(구 스키마 또는 계정 state 부재)"
        ),
        "funding_settlements_n": settlements.get("count"),
        "funding_settlements_total": settlements.get("total"),
        "funding_settlements_last_at": settlements.get("last_at"),
        "funding_settlements_reason": settlements.get("reason"),
        "realized_pnl_gross": gross,
        "net_after_costs": (
            None if (gross is None or fees is None or funding is None)
            else round(gross - fees + funding, 6)
        ),
        "net_after_costs_basis": (
            "실현손익(수수료 前) − 수수료 + 펀딩 — "
            + ", ".join(missing_net_parts)
            + " 계측 없음으로 net 미산출"
            if missing_net_parts else "실현손익(수수료 前) − 수수료 + 펀딩"
        ),
        "fee_share_of_realized_loss": share,
        "fee_share_reason": share_reason,
        "fee_share_basis": "수수료 ÷ |수수료 前 실현손익| × 100 (%)",
    }


def _funnel() -> dict:
    """공통 9축 깔때기 — 실패는 사유와 함께 반환한다(빈 dict 로 삼키지 않는다)."""
    import desk_data

    return _section("funnel", desk_data.funnel_summary)


def _overview() -> dict:
    """성과 페이지 데이터 — v3_account 경량 정규화(실키 대조: crypto_reader.py:2232-2262)."""
    raw = _cached("v3_account", lambda: _reader().v3_account(15))
    if raw is None:
        return _unavailable("v3_account")
    if not raw.get("available"):
        out = {"available": False}
        if raw.get("reason"):
            out["reason"] = raw["reason"]
        return out
    account = raw.get("account") or {}
    summary = raw.get("summary") or {}
    import desk_data
    raw_exits = (raw.get("exits") or [])[:15]
    verdicts = desk_data.exit_verdicts({row.get("position_id") for row in raw_exits})
    exits = []
    for row in raw_exits:
        verdict = verdicts.get(row.get("position_id")) or {}
        exits.append({
            "position_id": row.get("position_id"),
            "symbol": row.get("symbol"),
            # 결측/미지 side 를 '숏'으로 추정 표시하지 않는다 (codex T2 S2 — 거울 계약).
            "side": {"long": "롱", "short": "숏"}.get(
                str(row.get("side") or "").lower(), "미상"
            ),
            "net_r": row.get("net_r"),
            "reason": desk_data.EXIT_REASON_KR.get(row.get("exit_reason"), row.get("exit_reason")),
            "is_dust": row.get("is_dust"),
            "closed_at": row.get("ts"),
            "verdict": verdict.get("verdict"),
            "verdict_kr": verdict.get("verdict_kr"),
            "regret_kind_kr": verdict.get("regret_kind_kr"),
        })
    seed = account.get("seed")
    balance = account.get("balance")
    return_pct = None
    if isinstance(seed, (int, float)) and seed and isinstance(balance, (int, float)):
        return_pct = round((balance / seed - 1.0) * 100.0, 2)
    # 아쉬운 청산 상세(먹을때크게 추적) — daily_review graded 재사용(재판정 0)
    regret_items = []
    try:
        review = _cached("daily_review", lambda: _reader().daily_review()) or {}
        regret_items = (((review.get("graded") or {}).get("today") or {}).get("regret_items") or [])[:8]
    except Exception:
        regret_items = []
    return {
        "available": True,
        "account": {
            "seed": seed,
            "balance": balance,
            "return_pct": return_pct,
            "total_realized_net": account.get("total_realized_net"),
            "today_realized": account.get("today_realized"),
        },
        # 비용 축 — 리더가 생산하는데 이 정규화가 통째로 떨어뜨려 화면에 수수료가 한 글자도
        # 없었다(2026-09-03 감사, §3-O① 소비자 배선 단절).
        "costs": _costs_block(account),
        "summary": {
            "real_closed": summary.get("real_closed"),
            "dust_closed": summary.get("dust_closed"),
            "total_closed": summary.get("total_closed"),
            "win_rate_real": summary.get("win_rate_real"),
            "avg_r_real": summary.get("avg_r_real"),
        },
        "open_count": len(raw.get("open_positions") or []),
        "recent_exits": exits,
        "regret_items": regret_items,
    }


def _briefing() -> dict:
    """일일 브리핑 — daily_review를 **읽을 수 있는 한국어 문장**으로 조립 (대표님 2026-08-01:
    "저장된 파일내용 그대로 읽는게 아니라 한글로 알아볼 수 있게"). 값은 전부 봇 원장 인용 —
    문장은 포장일 뿐 재판정·가공 수치 없음. 실키 대조 = daily_review 실측 shape(2026-08-01)."""
    import desk_data

    raw = _cached("daily_review", lambda: _reader().daily_review())
    if raw is None:
        return {
            **_unavailable("daily_review"),
            "producer_status": {
                "macro_releases": _lane_freshness("macro-releases"),
                "public_figures": _lane_freshness("public-figures"),
            },
        }

    def _r(x):  # net-R 표기
        return f"{x:+.2f}R" if isinstance(x, (int, float)) else "미확인"

    def _count(x):
        return str(x) if isinstance(x, (int, float)) else "— / 계측 없음"

    sections = []

    graded = (raw.get("graded") or {})
    today = graded.get("today") or {}
    lines = []
    if not graded.get("available"):
        lines.append(f"채점 데이터를 읽지 못했습니다 — {graded.get('reason') or '사유 미확인'}.")
    elif today.get("count") is None:
        lines.append("오늘 청산 건수는 — / 계측 없음입니다.")
    elif today.get("count") == 0:
        lines.append("오늘 채점된 청산이 없습니다. 봇이 돌기 시작하면 청산마다 잘함/아쉬움이 여기 쌓입니다.")
    else:
        lines.append(
            f"청산 {today['count']}건 채점 — 잘한 청산 {_count(today.get('good'))}건 · "
            f"아쉬운 청산 {_count(today.get('regret'))}건 · 판정 불가 {_count(today.get('unevaluable'))}건."
        )
        if today.get("net_r_sum") is not None:
            lines.append(f"오늘 합계 { _r(today['net_r_sum']) } (표본 {_count(today.get('net_r_n'))}건).")
        kinds = today.get("regret_kinds") or {}
        if kinds:
            top = sorted(kinds.items(), key=lambda kv: -kv[1])[:3]
            lines.append("아쉬움 유형: " + " · ".join(f"{k} {v}건" for k, v in top) + ".")
    sections.append({"title": "오늘 성적", "lines": lines})

    entries = (raw.get("entries") or {})
    etoday = entries.get("today") or {}
    lines = []
    if not entries.get("available"):
        lines.append(f"진입 데이터를 읽지 못했습니다 — {entries.get('reason') or '사유 미확인'}.")
    elif etoday.get("count") is None:
        lines.append("오늘 진입 건수는 — / 계측 없음입니다.")
    elif etoday.get("count") == 0:
        lines.append("오늘 진입이 없습니다.")
    else:
        symbols = etoday.get("symbols") or {}
        detail = ", ".join(f"{sym} {n}건" for sym, n in sorted(symbols.items(), key=lambda kv: -kv[1]))
        lines.append(f"오늘 진입 {etoday['count']}건 — {detail}.")
    sections.append({"title": "오늘 진입", "lines": lines})

    missed = (raw.get("missed") or {})
    lines = []
    zero = missed.get("zero_entry_symbols") or []
    if zero:
        lines.append("오늘 한 번도 진입하지 않은 심볼: " + ", ".join(zero) + ".")
    for bucket, name in (("abstain_top", "관망(abstain)"), ("reject_top", "기각(reject)")):
        rows = (missed.get(bucket) or [])[:3]
        if rows:
            ranked = " · ".join(f"{row.get('label') or row.get('reason')} {row.get('count')}건" for row in rows)
            lines.append(f"{name} 사유 상위: {ranked}.")
    if not lines:
        lines.append(missed.get("reason") or "놓친 것 집계를 만들 데이터가 아직 없습니다.")
    if missed.get("scope_note"):
        lines.append(f"집계 범위: {missed['scope_note']}")
    sections.append({"title": "놓친 것", "lines": lines})

    patterns = raw.get("repeat_patterns") or []
    lines = [
        (("🔁 " if p.get("repeat") else "") + (p.get("detail") or p.get("label") or ""))
        for p in patterns
        if isinstance(p, dict)
    ] or ["감지된 반복 패턴이 없습니다."]
    sections.append({"title": "반복 패턴", "lines": lines})

    # 심볼별 성적 (drBySymbol 이식)
    by_symbol = ((graded.get("today") or {}).get("by_symbol") or {})
    if by_symbol:
        lines = [
            f"{sym}: 청산 {_count(v.get('count'))}건 · net {v.get('net_r_sum'):+.2f}R" if isinstance(v.get("net_r_sum"), (int, float))
            else f"{sym}: 청산 {_count(v.get('count'))}건"
            for sym, v in sorted(by_symbol.items())
            if isinstance(v, dict)
        ]
        sections.append({"title": "심볼별 성적", "lines": lines})

    recent = (
        desk_data.kst_calendar_performance_days(
            graded.get("recent_days") or [], end_day=raw.get("kst_day"), days=7
        )
        if graded.get("available") and raw.get("kst_day")
        else []
    )

    # AI 데스크 해석 — 로컬 LLM(ollama_desk_brief) 관측 해석 store 인용(봇 매매 미사용, caveats
    # 라벨 필수 — 대시보드 이식 인벤토리의 desk_brief 항목). 미생성이면 blank_reason 정직 표기.
    ai = None
    try:
        from dashboard.crypto_reader import _build_desk_brief
        raw_brief = _cached("desk_brief", _build_desk_brief)
        # 캐시가 실패를 삼킨 경우(None) 사유를 blank_reason 으로 승격 — AI 카드가 사유 없이
        # 통째로 소실되지 않게 한다 (grok T2 S2).
        brief = raw_brief or {"blank_reason": _cache_reason("desk_brief") or "브리핑 스토어 읽기 실패(사유 미기록)"}
        if brief.get("market_thesis") or brief.get("blank_reason"):
            ai = {
                "schema": brief.get("schema"),
                "thesis": brief.get("market_thesis"),
                "crypto_state": brief.get("crypto_state"),
                "structure_read": brief.get("structure_read"),
                "tactical_plan": brief.get("tactical_plan"),
                "catalyst_watch": brief.get("catalyst_watch"),
                "risk_watch": brief.get("risk_watch"),
                "us_impact": brief.get("us_impact_on_crypto"),
                "event_watch": brief.get("event_watch"),
                "caveats": brief.get("caveats"),
                "evidence_ids": brief.get("evidence_ids") or [],
                "input_digest": brief.get("input_digest"),
                "evidence_as_of": brief.get("evidence_as_of"),
                "age_seconds": brief.get("age_seconds"),
                "evidence_age_seconds": brief.get("evidence_age_seconds"),
                "stale": brief.get("stale"),
                "last_error": brief.get("last_error"),
                "model": brief.get("model"),
                "generated_at": brief.get("generated_at_utc"),
                "blank_reason": brief.get("blank_reason"),
            }
    except Exception:
        ai = None

    # 데스크 서사(시장·크립토·BTC 시나리오 — 헤지펀드 브리프의 메인 본문)
    desk_view = None
    try:
        desk_view = _cached("desk_view", lambda: desk_data.desk_view(_reader()))
    except Exception:
        desk_view = None

    # 비용 축 + 깔때기 — 브리핑도 성과 페이지와 **같은 producer** 를 인용한다(이원화 금지).
    # 실패는 사유를 실은 채로 넘어간다(조용한 빈칸 금지).
    account_raw = _cached("v3_account", lambda: _reader().v3_account(15))
    costs = (
        _costs_block((account_raw or {}).get("account"))
        if isinstance(account_raw, dict) and account_raw.get("available")
        else {"reason": (
            (account_raw or {}).get("reason")
            or _cache_reason("v3_account")
            or "계정 원장을 읽지 못했습니다(사유 미기록)"
        )}
    )
    funnel = _funnel()

    return {
        "available": True,
        "kst_day": raw.get("kst_day"),
        "sections": sections,
        "recent_days": recent,
        "recent_days_denominator": {
            "calendar_days": 7 if recent else None,
            "basis": "KST 달력일(무거래일 포함)",
        },
        "today_net_r": today.get("net_r_sum"),
        "today_exit_count": today.get("count"),
        "costs": costs,
        "funnel": funnel,
        "ai": ai,
        "llm": _llm_status(probe=False),
        "producer_status": {
            "macro_releases": _lane_freshness("macro-releases"),
            "public_figures": _lane_freshness("public-figures"),
        },
        "desk_view": desk_view,
        "note": raw.get("note"),
    }


# ── Replay Lab 실행 오케스트레이션 (2026-08-02 대표님: "남은 거 싹 — 헤지펀드급 백테스트") ──
# desk 는 실행 셔틀일 뿐 — 엔진 SSOT = auto_trade.research.replay.driver.run_replay(격리 store·
# inert notifier·오배선 assert 전부 driver 소유). 동시 1런, 상태는 메모리+run_dir/report.json.

_REPLAY_DATASETS_ROOT = PROJECT_ROOT / "data" / "replay" / "datasets"
_REPLAY_STATE: dict = {"status": "idle"}   # idle | running | done | error
_REPLAY_RUN_LOCK = threading.Lock()


def _replay_datasets() -> list[dict]:
    out = []
    if not _REPLAY_DATASETS_ROOT.exists():
        return out
    for entry in sorted(_REPLAY_DATASETS_ROOT.iterdir()):
        manifest = entry / "manifest.json"
        if not manifest.exists():
            continue
        try:
            m = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception:
            continue
        files = m.get("files") or []
        missing = sum(1 for f in files if str(f.get("status", "")).lower() == "missing")
        out.append({
            "id": entry.name,
            "symbol": m.get("symbol"),
            "start": m.get("start_date") or m.get("start"),
            "end": m.get("end_date") or m.get("end"),
            "digest": (m.get("digest") or "")[:16],
            "files": len(files),
            "missing": missing,
        })
    return out


def _replay_progress() -> dict:
    """실행 중 런의 진행률 — run store의 관측 카운트 / 총 틱 (read-only 폴링).

    run_id 는 실행 전 미정이라, 시작 시각 이후 mtime 인 runs 디렉터리를 진행 런으로 본다
    (desk 는 동시 1런 계약). 총 틱 = 데이터셋 일수 × 86400 / step초.
    """
    state = dict(_REPLAY_STATE)
    if state.get("status") != "running":
        return {}
    if not isinstance(state.get("total_ticks"), (int, float)):
        return {"available": False, "reason": "총 틱 수 — / 계측 없음", "progress_pct": None}
    runs_root = PROJECT_ROOT / "data" / "replay" / "runs"
    started = state.get("started_epoch")
    if not isinstance(started, (int, float)):
        return {"available": False, "reason": "시작 시각 — / 계측 없음", "progress_pct": None}
    newest = None
    if runs_root.is_dir():
        for entry in runs_root.iterdir():
            try:
                mt = entry.stat().st_mtime
            except OSError:
                continue
            if mt >= started - 5 and (newest is None or mt > newest[0]):
                newest = (mt, entry)
    if newest is None:
        return {"available": False, "reason": "진행 런 디렉터리 — / 계측 없음", "progress_pct": None}
    db = newest[1] / "observations.sqlite3"
    if not db.exists():
        return {"available": False, "reason": "관측 DB — / 계측 없음", "progress_pct": None}
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.0)
        try:
            done = con.execute("SELECT COUNT(*) FROM flow_observations").fetchone()[0]
        finally:
            con.close()
    except Exception:
        return {"available": False, "reason": "진행 카운트 — / 계측 없음", "progress_pct": None}
    total = max(int(state["total_ticks"]), 1)
    pct = min(99.9, round(done / total * 100, 1))
    elapsed = max(time.time() - started, 1.0)
    eta = round(elapsed / max(done, 1) * (total - done)) if done else None
    return {"progress_pct": pct, "ticks_done": done, "total_ticks": total,
            "elapsed_seconds": round(elapsed), "eta_seconds": eta}


_REPLAY_BUNDLES_ROOT = PROJECT_ROOT / "data" / "replay" / "bundles"


def _replay_bundles() -> list[dict]:
    """번들 파일 목록(WEAPON_FORMAT §4 스키마) — 깨진 파일은 사유와 함께 표시(숨김 금지)."""
    out = []
    if not _REPLAY_BUNDLES_ROOT.is_dir():
        return out
    src = str(PROJECT_ROOT / "00_auto_trade" / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from auto_trade.research.replay.bundle import BundleDocumentError, load_bundle_file
    for path in sorted(_REPLAY_BUNDLES_ROOT.glob("*.json")):
        try:
            bundle = load_bundle_file(path)
            out.append({
                "file": path.name, "bundle_id": bundle.bundle_id,
                "strategy_id": bundle.strategy_id,
                "steps": len(bundle.playbook.steps),
                "overrides": len(bundle.parameter_overrides),
                "notes": bundle.notes, "valid": True,
            })
        except (BundleDocumentError, ValueError, OSError) as exc:
            out.append({"file": path.name, "valid": False, "error": str(exc)[:200]})
    return out


def _replay_worker(dataset_id: str, strategy_id=None, bundle_file=None, *, start_date=None, end_date=None) -> None:
    import importlib
    src = str(PROJECT_ROOT / "00_auto_trade" / "src")
    if src not in sys.path:   # desk 는 reader 만 쓰면 V3 트리를 안 올린다 — replay 는 필요
        sys.path.insert(0, src)
    try:
        driver = importlib.import_module("auto_trade.research.replay.driver")
        bundle = None
        if bundle_file:
            from auto_trade.research.replay.bundle import load_bundle_file
            bundle = load_bundle_file(_REPLAY_BUNDLES_ROOT / Path(bundle_file).name)
        elif strategy_id:
            # 단일 전략 = 배치와 **같은 기준 매뉴얼**(BASELINE_SCORING_PLAYBOOK = hold_to_scenario_v1).
            # 예전의 즉석 ``playbook_id="none"`` 은 같은 내용(스텝 0)을 다른 이름으로 불러서 성적표·
            # 변천사 원장에 두 identity 를 만들었다 — 데스크 런과 배치 런이 같은 채점 기준을
            # 공유한다는 사실이 id·digest 로 보이지 않으면 비교가 성립하지 않는다(identity 이원화 제거).
            from auto_trade.research.replay.batch import BASELINE_SCORING_PLAYBOOK
            from auto_trade.research.replay.bundle import StrategyBundle
            bundle = StrategyBundle(
                bundle_id=f"desk-{strategy_id}@{BASELINE_SCORING_PLAYBOOK.playbook_id}",
                strategy_id=strategy_id,
                playbook=BASELINE_SCORING_PLAYBOOK,
            )
        # step=5m — 15m 기본은 짧은 레그 대기(900~4500s) 전략을 관측 0회로 전멸시킨다(2026-08-02 병목 실측)
        report = driver.run_replay(
            _REPLAY_DATASETS_ROOT / dataset_id, bundle=bundle, step_interval="5m",
            start_date=start_date, end_date=end_date,
        )
        payload = report.as_document()
        # 헤지펀드급 지표(R1-7) 병합 — 실패해도 기본 리포트는 살리고 사유를 정직 표기
        try:
            report_mod = importlib.import_module("auto_trade.research.replay.report")
            run_dir = Path(driver.DEFAULT_RUNS_ROOT) / report.run_id
            quant = report_mod.build_quant_report(
                run_dir,
                seed_capital=report.economics.seed_equity,
                dataset_meta=payload["dataset"],
                fidelity=payload["fidelity"],
            )
            payload["quant"] = json.loads(quant.to_json()) if hasattr(quant, "to_json") \
                else json.loads(json.dumps(quant, default=lambda o: getattr(o, "__dict__", str(o))))
        except Exception as exc:
            payload["quant_error"] = f"{type(exc).__name__}: {exc}"
        _REPLAY_STATE.update({"status": "done", "report": payload, "dataset": dataset_id})
    except Exception as exc:  # 실패는 실패로 보이게(사유 문자열) — 조용한 빈 화면 금지
        _REPLAY_STATE.update({"status": "error", "error": f"{type(exc).__name__}: {exc}",
                              "dataset": dataset_id})


def _replay_start(dataset_id: str, strategy_id=None, bundle_file=None, *, start_date=None, end_date=None) -> dict:
    datasets = {d["id"]: d for d in _replay_datasets()}
    if dataset_id not in datasets:
        return {"error": f"unknown dataset: {dataset_id}"}
    if bundle_file and not (_REPLAY_BUNDLES_ROOT / Path(bundle_file).name).is_file():
        return {"error": f"unknown bundle file: {bundle_file}"}
    src = str(PROJECT_ROOT / "00_auto_trade" / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from auto_trade.research.replay.driver import ReplayRefused, validate_replay_dates
    meta = datasets[dataset_id]
    try:
        start_date, end_date = validate_replay_dates(start_date, end_date,
            dataset_start=meta.get("start"), dataset_end=meta.get("end"))
    except ReplayRefused as exc:
        return {"error": str(exc)}
    with _REPLAY_RUN_LOCK:
        if _REPLAY_STATE.get("status") == "running":
            return {"error": "이미 백테스트가 실행 중입니다(동시 1런)."}
        _REPLAY_STATE.clear()
        total_ticks = None
        try:
            from datetime import date as _date
            span_days = (_date.fromisoformat(end_date) - _date.fromisoformat(start_date)).days + 1
            total_ticks = span_days * 86400 // 300  # step=5m 기본 (run_replay 기본과 다르면 표시만 어긋남)
        except Exception:
            pass
        _REPLAY_STATE.update({"status": "running", "dataset": dataset_id,
                              "strategy": strategy_id, "bundle": bundle_file,
                              "start_date": start_date, "end_date": end_date,
                              "started_epoch": time.time(), "total_ticks": total_ticks})
    threading.Thread(target=_replay_worker, args=(dataset_id, strategy_id, bundle_file),
                     kwargs={"start_date": start_date, "end_date": end_date},
                     daemon=True, name="replay-run").start()
    return {"started": dataset_id, "strategy": strategy_id, "bundle": bundle_file,
            "start_date": start_date, "end_date": end_date}


_DRAFTS_PATH = PROJECT_ROOT / "data" / "replay" / "bundle_drafts.jsonl"


def _save_bundle_draft(text: str) -> dict:
    """자연어 전략 초안 큐(append-only JSONL) — Replay Lab 자연어 생성기의 입력 대기열."""
    text = text.strip()
    if not text:
        return {"error": "empty draft"}
    if len(text) > 8000:
        return {"error": "draft too long (8000자 한도)"}
    _DRAFTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing = 0
    if _DRAFTS_PATH.exists():
        with open(_DRAFTS_PATH, "r", encoding="utf-8") as handle:
            existing = sum(1 for _ in handle)
    import datetime as _dt

    record = {
        "draft_id": existing + 1,
        "text": text,
        "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "status": "queued",
    }
    with open(_DRAFTS_PATH, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"draft_id": record["draft_id"]}


def _set_autotrade(enabled: bool) -> dict:
    """자동매매 토글을 세우고 봇 상태를 그에 맞춘다 — 토글이 봇 수명주기의 SSOT 다.

    ON  : 토글을 durable 하게 기록하고 봇이 없으면 기동한다. 앱 수명과 무관하게 계속 돈다.
    OFF : 토글을 지우고 봇을 **그 자리에서** 정지한다 — 이것이 봇을 끄는 유일한 화면 경로다
          (2026-09-03 계약: 앱 종료 teardown 은 봇을 건드리지 않는다).

    토글을 **먼저** 기록하는 순서가 중요하다. 기동/정지 도중 프로세스가 죽어도 대표님의 의사는
    디스크에 남아 다음 ensure 가 그 의사대로 복원한다(반대 순서면 의사가 유실된다).
    """
    set_autotrade(enabled)
    result = _run_ctl("bot", "start" if enabled else "stop")
    return {
        "enabled": autotrade_enabled(),
        "code": result.get("code"),
        "output": result.get("output"),
    }


def _run_ctl(target: str, action: str) -> dict:
    if _IS_WINDOWS:
        proc = _win_helpers().run_hidden(
            _ctl_cmd(target, action),
            cwd=PROJECT_ROOT,
            timeout=_CTL_TIMEOUT_SECONDS,
        )
    else:
        proc = subprocess.run(
            _ctl_cmd(target, action),
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=_CTL_TIMEOUT_SECONDS,
        )
    tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-12:])
    return {"code": proc.returncode, "output": tail}


def _run_kill(op: str, reason: str) -> dict:
    if op == "manual":
        cmd = [_python_bin(), "-m", "auto_trade.app", "kill-manual", "--reason", reason or "desk"]
    elif op == "clear":
        cmd = [_python_bin(), "-m", "auto_trade.app", "kill-clear"]
    else:
        return {"code": 2, "output": f"unknown kill op: {op}"}
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PROJECT_ROOT / "00_auto_trade" / "src")
    if _IS_WINDOWS:
        proc = _win_helpers().run_hidden(cmd, cwd=PROJECT_ROOT, env=env, timeout=30.0)
    else:
        proc = subprocess.run(
            cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=30.0, env=env
        )
    tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-8:])
    return {"code": proc.returncode, "output": tail}


def _notify(title: str, message: str) -> None:
    """Desktop notification — macOS osascript / Windows balloon. Fail-soft (observe only)."""
    # PowerShell single-quoted literals escape an apostrophe by doubling it.
    safe_title = title.replace("\\", " ").replace('"', "'").replace("'", "''")
    safe_message = message.replace("\\", " ").replace('"', "'").replace("'", "''")
    try:
        if _IS_WINDOWS:
            # Balloon tip via WinForms — PowerShell runs hidden (no console flash).
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "Add-Type -AssemblyName System.Drawing; "
                "$n = New-Object System.Windows.Forms.NotifyIcon; "
                "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                "$n.Visible = $true; "
                f"$n.ShowBalloonTip(4000, '{safe_title}', '{safe_message}', "
                "[System.Windows.Forms.ToolTipIcon]::Info); "
                "Start-Sleep -Milliseconds 4500; "
                "$n.Dispose()"
            )
            _win_helpers().run_hidden(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    ps,
                ],
                timeout=12.0,
            )
            return
        script = 'display notification "{}" with title "{}"'.format(safe_message, safe_title)
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5.0)
    except Exception:
        pass


class _NotifierState:
    def __init__(self) -> None:
        self.kill_active: bool | None = None
        self.open_positions: int | None = None


def _extract(admin: dict) -> tuple[bool | None, int | None, bool | None]:
    """v3_admin payload에서 (kill 활성, 열린 포지션 수, 봇 생존)을 보수적으로 뽑는다.

    실코드 대조(crypto_reader.py 2026-08-01): kill(kill_entries)·open_positions=int|None·
    processes.counts.bot(직접 프로세스 프로브)·liveness={"signals":[{age_min,...}]}.
    bot_alive 1순위 = 프로세스 프로브(2026-08-01 잔상 오표시 실사고 봉합 — durable 흔적은
    봇이 죽어도 5분간 신선하다), 2순위 = 흔적 나이. 판독 불가 = None(미확인) — False 위장 금지.
    """
    kill_active: bool | None = None
    positions: int | None = None
    bot_alive: bool | None = None
    try:
        kill = admin.get("kill") or {}
        if kill.get("available"):
            entries = kill.get("kill_entries")
            kill_active = bool(entries) if entries is not None else None
    except Exception:
        kill_active = None
    raw = admin.get("open_positions")
    if isinstance(raw, int):
        positions = raw
    try:
        processes = admin.get("processes") or {}
        bot_count = (processes.get("counts") or {}).get("bot")
        if processes.get("available") and isinstance(bot_count, int):
            bot_alive = bot_count > 0
    except Exception:
        bot_alive = None
    if bot_alive is None:
        # 1.5순위 — flock 점유(프로세스 열거 불가 기기의 정직 신호, crypto_reader._process_probe
        # 가 available=False 와 함께 싣는다). runtime.lock 은 봇이 살아있는 동안만 점유되고
        # clean stop 이 해제하므로 True=가동·False=정지 그대로다(2026-09-03 봇 가동 중 '정지'
        # 오표시 실사고 봉합 — Windows 시스템 파이썬 데스크에 psutil 이 없다).
        try:
            lock_held = (admin.get("processes") or {}).get("lock_held")
            if isinstance(lock_held, bool):
                bot_alive = lock_held
        except Exception:
            bot_alive = None
    if bot_alive is None:
        try:
            signals = (admin.get("liveness") or {}).get("signals") or []
            ages = [
                sig.get("age_min")
                for sig in signals
                if isinstance(sig, dict) and isinstance(sig.get("age_min"), (int, float))
            ]
            if ages:
                bot_alive = min(ages) < 5.0
        except Exception:
            bot_alive = None
    return kill_active, positions, bot_alive


def _notifier_loop(state: _NotifierState) -> None:
    # Boot: the app's very first requests and this poller want the same ``v3_admin`` producer.
    # Wait for the boot warm-up to publish it instead of racing it (the wait is bounded, so a
    # failed or absent warm-up can never silence the kill/position watch).
    _WARMUP_DONE.wait(timeout=_WARMUP_WAIT_SECONDS)
    while True:
        time.sleep(_NOTIFY_POLL_SECONDS)
        # A request in flight owns the disk right now. Give it the floor, but only for a bounded
        # number of backoffs — continuous polling from the app must not starve this watch.
        deferrals = 0
        while _requests_in_flight() and deferrals < _NOTIFY_MAX_DEFERRALS:
            time.sleep(_NOTIFY_BUSY_BACKOFF_SECONDS)
            deferrals += 1
        admin = _fetch_v3_admin()
        if admin is None:
            continue
        kill_active, positions, _alive = _extract(admin)
        if kill_active is not None and state.kill_active is not None and kill_active != state.kill_active:
            _notify("CRYPTO 봇", "KILL 래치 활성 — 신규 진입 차단" if kill_active else "KILL 래치 해제")
        if (
            positions is not None
            and state.open_positions is not None
            and positions != state.open_positions
        ):
            delta = positions - state.open_positions
            word = "진입" if delta > 0 else "청산"
            _notify("CRYPTO 봇", f"포지션 {word} — 열린 포지션 {positions}개")
        if kill_active is not None:
            state.kill_active = kill_active
        if positions is not None:
            state.open_positions = positions


_DIRECTION_RECORD_SECONDS = 300.0  # 5분 — LSR/펀딩 5m 프린트와 정렬(그보다 잘게 받아도 새 값 없음)


def _direction_recorder_loop(*, once: bool = False) -> dict | None:
    """방향 데이터 상시 수집 데몬 (대표님 2026-08-02: "데이터만 남겨줘 실시간으로 — 나중에
    이 데이터로 전략 수립·시나리오·진입 배선"). 6심볼 × 전 축을 5분마다 append-only 원장에
    기록한다. 실패는 다음 주기에 재시도(데몬은 죽지 않는다) — 성공/실패는 desk 로그에 남는다."""
    import desk_data
    if not once:
        time.sleep(15.0)  # 부팅 직후 혼잡 회피
        while True:
            _run_receipted_lane("direction-recorder")
            from scripts.ops import desk_jobs

            time.sleep(desk_jobs.seconds_until_next_slot("direction-recorder"))

    wrote = 0
    failed_axes = 0
    errors: list[str] = []
    try:
        for symbol in desk_data.SYMBOLS:
            try:
                panel = desk_data.direction_panel(symbol)
                panel_failures = [str(item) for item in (panel.get("failures") or [])]
                failed_axes += len(panel_failures)
                errors.extend(f"{symbol}: {item}" for item in panel_failures)
                if not panel.get("available"):
                    errors.append(f"{symbol}: direction panel unavailable")
                    continue
                wrote += desk_data.record_direction_feed(symbol, panel)
            except Exception as exc:
                detail = f"{symbol}: {type(exc).__name__}: {exc}"
                errors.append(detail)
                print(f"direction-recorder {detail}", flush=True)
        if wrote:
            print(f"direction-recorder: {wrote} rows appended", flush=True)
    except Exception as exc:
        detail = f"loop: {type(exc).__name__}: {exc}"
        errors.append(detail)
        print(f"direction-recorder {detail}", flush=True)
    if wrote == 0:
        errors.append("direction-recorder: 0 rows collected")
    warning = (
        f"direction rows below baseline: {wrote}<60 for {len(desk_data.SYMBOLS)} symbols"
        if wrote < 60
        else None
    )
    return {
        "processed": wrote,
        "rows": wrote,
        "failed_axes": failed_axes,
        "warning": warning,
        "errors": errors,
        "details": {
            "rows": wrote,
            "failed_axes": failed_axes,
            "symbols": len(desk_data.SYMBOLS),
        },
    }


# Desk v2 정적 조립 SSOT. 이름 allowlist 밖의 파일은 어떤 경로로도 내려주지 않는다.
_DESK_UI_DIR = Path(__file__).resolve().parent / "desk"
_DESK_SHELL_PATH = _DESK_UI_DIR / "shell.html"
_DESK_ASSETS = {
    f"/desk/{name}": _DESK_UI_DIR / name
    for name in (
        "charts.js",
        "ops.js",
        "opportunity.js",
        "portfolio.js",
        "research.js",
        "learning.js",
        "workbench.js",
    )
}


def _desk_ui_source_bundle() -> str:
    """Return the assembled source used by static UI contract tests."""
    paths = [_DESK_SHELL_PATH, *_DESK_ASSETS.values()]
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


_SHELL_HTML = (
    "<!DOCTYPE html><html lang=\"ko\"><meta charset=\"utf-8\"><body style=\"background:#0A0E14;color:#E8E4D8;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh\"><div><h2>UI 파일이 없습니다</h2><p>scripts/ops/desk/shell.html 복원이 필요합니다.</p></div></body></html>"
)


class DeskHandler(BaseHTTPRequestHandler):
    server_version = "CryptoDesk/1"

    # same-origin 허용값 2형(safety S3, 2026-08-01): 대표님이 localhost로 열어도 403이 나지 않게.
    _ALLOWED_ORIGINS = frozenset(
        {f"http://127.0.0.1:{DESK_PORT}", f"http://localhost:{DESK_PORT}"}
    )

    def _reject_cross_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if origin and origin not in self._ALLOWED_ORIGINS:
            self._json(403, {"error": "cross-origin rejected"})
            return True
        if self.headers.get("X-Crypto-Desk") != "1":
            self._json(403, {"error": "missing desk header"})
            return True
        return False

    def _security_headers(self) -> None:
        # 클릭재킹 봉합(safety S2, 2026-08-01): 악성 페이지가 데스크를 iframe하면 프레임 내부
        # 클릭이 same-origin fetch가 되어 커스텀 헤더 CSRF 방어를 우회한다 — 프레이밍 자체를
        # 서버가 금지한다(브라우저 다이얼로그 정책 의존 제거).
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        # 포트 소유증명 서명(safety S2): --ensure가 9103 점유자를 재사용하기 전 이 헤더로
        # "진짜 데스크"임을 확인한다(타 프로세스 점유 시 스푸핑 창 방지).
        self.send_header("X-Crypto-Desk-Server", "1")

    def _json(self, code: int, payload: dict, phases=None) -> None:
        """응답 1건. ``phases`` 를 주면 **응답 만들기 이후 구간까지** 계측된다.

        D2 2차(2026-09-14): 이 세 단계가 계측 밖이었다 — 아카이브 기록(``_capture_desk_response``
        는 200 GET 마다 payload 전량을 sqlite 에 쓰고 되읽는다), 직렬화, 소켓 쓰기. 관찰 응답이
        292 KB~1.17 MB 이고 데스크가 LOW I/O 라 이 구간이 요청 시간의 대부분일 수 있는데, 구
        계측은 ``self._json`` 을 부르기 **전에** total 을 끊어서 그 사실을 볼 수 없었다.
        """
        phase = _desk_data_module().observe_phase
        if code == 200 and self.command == "GET":
            payload = phase(phases, "archive_capture",
                            lambda: _capture_desk_response(self.path, payload))
        # D2(2026-09-14): 구분자 공백을 뺀다 — 같은 JSON, 실측 10.4 % 작은 바디
        # (관찰 core 326,147 B → 292,071 B). 데스크 응답은 짧은 키·숫자가 대부분이라
        # 공백 두 칸이 응답의 10 분의 1이었다. 소비자(JSON 파서)는 영향받지 않는다.
        body = phase(phases, "json_dumps", lambda: json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self.end_headers()
        phase(phases, "http_write", lambda: self.wfile.write(body))

    def _read_body(self) -> dict:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return {}
        try:
            length = int(raw_length)
        except ValueError:
            return {}
        if length <= 0 or length > 65536:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self) -> None:  # noqa: N802 — http.server contract
        # The count is what the background admin poller consults before it starts a producer.
        # Only the read path is counted: a keep-alive connection idling between requests must
        # not look busy, so this wraps the handler, not ``handle_one_request``.
        with _request_in_flight():
            self._serve_get()

    def _serve_get(self) -> None:
        request_path = urllib.parse.urlsplit(self.path).path
        history_readers = {
            "/api/macro/history": ("macro_history", "macro_history"),
            "/api/hyperliquid/history": ("hyperliquid_history", "hyperliquid_history"),
        }
        if request_path in history_readers:
            key, method = history_readers[request_path]
            payload = _cached(key, lambda: getattr(_reader(), method)())
            self._json(200, payload or _unavailable(key))
            return
        if request_path == "/api/interpretation":
            from dashboard.desk_interpretation import read_interpretation

            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            ids = query.get("evidence_id", [])
            if len(ids) != 1 or len(ids[0]) > 100 or not ids[0].startswith("ev_"):
                self._json(400, {"available": False, "error": "one evidence_id is required"})
                return
            self._json(200, read_interpretation(_interpretation_db_path(), ids[0]))
            return
        if request_path == "/api/replay/result":
            state = dict(_REPLAY_STATE)
            self._json(200, {"available": state.get("status") == "done" and isinstance(state.get("report"), dict),
                             "status": state.get("status"), "report": state.get("report"),
                             "dataset": state.get("dataset"), "error": state.get("error")})
            return
        if request_path == "/" or request_path.startswith("/index"):
            try:
                body = _DESK_SHELL_PATH.read_text(encoding="utf-8").encode("utf-8")
            except OSError:
                body = _SHELL_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)
            return
        # Cache-busting query(`?v=`)는 정적 자산 이름의 일부가 아니다. path만
        # allowlist와 정확히 비교하여 임의 파일 서빙·경로 탐색 차단은 유지한다.
        asset_path = _DESK_ASSETS.get(request_path)
        if asset_path is not None:
            try:
                body = asset_path.read_bytes()
            except OSError:
                self._json(404, {"error": "desk asset not found"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/overview":
            self._json(200, _overview())
            return
        if self.path == "/api/funnel":
            self._json(200, _funnel())
            return
        if self.path in {
            "/api/growth_policy",
            "/api/portfolio",
            "/api/sizing_cells",
            "/api/risk_policy",
            "/api/trials",
        }:
            # S16-e contract-only routes.  S14/S15/S17 values remain explicitly
            # unproduced; portfolio/risk payloads additionally quote S03's durable
            # geometry census without opening a second decision path.
            import desk_data

            producers = {
                "/api/growth_policy": desk_data.r4_growth_policy_payload,
                "/api/portfolio": desk_data.r4_portfolio_payload,
                "/api/sizing_cells": desk_data.r4_sizing_cells_payload,
                "/api/risk_policy": desk_data.r4_risk_policy_payload,
                "/api/trials": desk_data.r4_trials_payload,
            }
            cache_key = f"r4_slot:{self.path}"
            payload = _cached(cache_key, producers[self.path])
            if payload is None:
                payload = desk_data.r4_slot_failure_payload(
                    self.path, _cache_reason(cache_key)
                )
            self._json(200, payload)
            return
        if self.path == "/api/briefing":
            self._json(200, _briefing())
            return
        if self.path == "/api/llm/status":
            self._json(200, _llm_status(probe=True))
            return
        if self.path == "/api/llm/reviews":
            # LLM 복기 2면(청산 채점 집계 · 관리 섀도우 비교) — 구 :9102 전용 표면의 이관처.
            # 생산자는 이 프로세스의 LLM 사이클이 이미 돌린다(_LLM_PRODUCERS).
            import desk_data
            payload = _cached("llm_reviews_panel", desk_data.llm_review_panel)
            self._json(200, payload or _unavailable("llm_reviews_panel"))
            return
        if self.path.startswith("/api/context"):
            # LLM 컨텍스트 단일 표면 — "지금 상태 + 최근 판정 + 그 근거"를 스키마 버전·토큰
            # 예산과 함께 한 번에 준다(§2-D L1). 읽기 전용이고 조립 SSOT 는 desk_data.llm_context
            # 하나뿐이다 — 인프로세스 소비자(로컬 LLM 스크립트)는 같은 함수를 직접 부른다.
            import desk_data
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            raw_budget = (query.get("token_budget") or [None])[0]
            payload = _cached(
                f"api_context:{raw_budget}",
                lambda: desk_data.llm_context(_reader(), token_budget=raw_budget),
            )
            self._json(200, payload or _unavailable(f"api_context:{raw_budget}"))
            return
        if self.path == "/api/graduation":
            # 셀 졸업 승인 큐(read) — 봇 proof lane 의 제안을 quoted 로 표시(재유도 0).
            import desk_data
            self._json(200, desk_data.graduation_queue())
            return
        if self.path == "/api/markets":
            # 헤지펀드 브리핑 재료(미장·크립토·캘린더·뉴스) — desk_data가 섹션별 fail-soft 캐시 소유.
            import desk_data
            payload = desk_data.markets_payload(_reader())
            history = _cached("macro_history", lambda: _reader().macro_history()) or _unavailable("macro_history")
            payload = {**payload, "macro_history": desk_data.macro_history_with_releases(
                history, (payload.get("macro_releases") or {}).get("rows") or [])}
            self._json(200, payload)
            return
        if self.path == "/api/hyperliquid/cohort":
            payload = _cached("hyperliquid_cohort", _reader().hyperliquid_cohort)
            payload = payload or _unavailable("hyperliquid_cohort")
            history = _cached("hyperliquid_history", lambda: _reader().hyperliquid_history()) or _unavailable("hyperliquid_history")
            self._json(200, {**payload, **_lane_freshness("hyperliquid-cohort"),
                             "history": history.get("history") or [],
                             "history_meta": {key: value for key, value in history.items() if key != "history"}})
            return
        if self.path.startswith("/api/observe/ai"):
            # AI 방향성 판독 — LLM 생성이 수십 초라 페이지 로딩과 분리(UI 가 비동기로 채움)
            import desk_data
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            symbol = (query.get("symbol") or ["BTCUSDT"])[0].upper()
            panel = desk_data.direction_panel(symbol)
            # ``direction_ai`` 가 extras 에서 읽는 것은 ``direction`` 과 ``plan`` 둘뿐이다
            # (desk_data.direction_ai) — 분석 판 3개(646 KB·실측 3.7 s)를 만들어 버리던 자리라
            # deep 을 끈다. 같은 조립·같은 캐시키, 안 쓰는 섹션만 빠진다.
            extras = desk_data.observe_extras(symbol, _reader(), "15m", False)
            self._json(200, desk_data.direction_ai(symbol, panel, extras))
            return
        if self.path.startswith("/api/observe"):
            import desk_data
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            symbol = (query.get("symbol") or ["BTCUSDT"])[0]
            tf = (query.get("tf") or ["15m"])[0]
            # D2(2026-09-14): ``sections`` = 첫 화면 지연 대 응답 크기의 유일한 다이얼.
            #   core — 차트·구조·방향(첫 페인트가 기다리는 것만)
            #   deep — 분석 판 3개(decision·source_evidence·liquidation_estimate, 실측 646 KB)
            #   all  — 기본값(구 계약 그대로: 외부 소비자·테스트가 깨지지 않는다)
            sections = (query.get("sections") or ["all"])[0].lower()
            resolved = symbol if symbol in desk_data.SYMBOLS else "BTCUSDT"
            if sections == "deep":
                deep_phases: list = []
                deep_started = time.monotonic()
                deep_payload = desk_data.observe_phase(
                    deep_phases, "deep", lambda: desk_data.observe_deep_sections(resolved))
                self._json(200, {"symbol": resolved, "sections": "deep",
                                 "cache_age_s": desk_data.cache_age_s(f"observe-deep:v1:{resolved}"),
                                 **deep_payload}, deep_phases)
                deep_elapsed = time.monotonic() - deep_started
                if deep_elapsed >= _OBSERVE_SLOW_LOG_SECONDS:
                    _append_boot_log(
                        f"slow observe {resolved} sections=deep total={round(deep_elapsed, 2)}s — "
                        + desk_data.observe_phase_line(deep_phases, deep_elapsed)
                    )
                return
            warming = _observe_warming(resolved)
            if warming is not None:
                # 예열이 아직 이 심볼에 도달하지 않았다. 여기서 줄을 서면 응답이 클라이언트
                # 타임아웃(shell.html deskFetch = 20,000 ms)을 넘겨 **빈 화면**이 된다 —
                # 2026-09-14 대표님이 본 그 화면이다. 사유를 실어 즉시 돌려주고, 화면의 12초
                # 폴링이 예열 완료 직후 같은 경로로 다시 받는다.
                self._json(200, warming)
                return
            # D2 2차(2026-09-14): 아래 목록은 이 핸들러가 하는 일 **전부**를 겹치지 않게 덮는다.
            # 1차 계측은 observe_extras 안쪽 몇 개만 재고 reader·order_book·market_view·
            # 아카이브·직렬화·소켓 쓰기를 비워둬서, 라이브 실측에서 total 31.0 s 중 18 s 가
            # 이름 없이 남았다. 로그 끝의 ``residual`` 이 그 잔차를 산술로 드러낸다 — 0 에
            # 수렴하지 않으면 아직 안 덮은 작업이 있다는 뜻이다.
            phases: list = []
            started = time.monotonic()
            reader = desk_data.observe_phase(phases, "reader", _reader)
            payload = desk_data.observe_phase(
                phases, "observe_payload", lambda: desk_data.observe_payload(symbol))
            # extras 는 한 덩어리로 재고(형제 phase 와 겹치지 않게), 안쪽 분해는 별도 목록에
            # 담아 ``extras:`` 접두로 같은 줄에 싣는다 — 두 층을 더하면 이중 계상이 된다.
            extras_phases: list = []
            extras_started = time.monotonic()
            extras = desk_data.observe_extras(payload["symbol"], reader, tf,
                                              sections != "core", extras_phases)
            extras_elapsed = time.monotonic() - extras_started
            phases.append(("extras", extras_elapsed))
            payload.update(extras)
            payload["sections"] = sections
            payload["cache_age_s"] = desk_data.observe_phase(
                phases, "cache_age",
                lambda: desk_data.cache_age_s(f"observe-deep:v1:{payload['symbol']}")
                if sections != "core" else None)
            # 2026-09-05 캠페인 3차 표면화 — 심볼의 ±10bp 호가 불균형(로컬 호가북) + 시장관 멤버십.
            payload["order_book"] = desk_data.observe_phase(phases, "order_book", lambda: _section(
                f"order_book:{payload['symbol']}",
                lambda: desk_data.order_book_payload(payload["symbol"]),
            ))
            payload["market_view"] = desk_data.observe_phase(phases, "market_view", lambda: _section(
                f"market_view_symbol:{payload['symbol']}",
                lambda: desk_data.market_view_for_symbol(payload["symbol"]),
            ))
            # 호가 사다리(데스크 직접 공개 GET, 5초 캐시는 desk_data 소유) — 실패도 사유로 도달.
            try:
                payload["depth_ladder"] = desk_data.observe_phase(
                    phases, "depth_ladder",
                    lambda: desk_data.depth_ladder_payload(payload["symbol"]))
            except Exception as exc:  # noqa: BLE001
                payload["depth_ladder"] = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
            self._json(200, payload, phases)
            elapsed = time.monotonic() - started
            if elapsed >= _OBSERVE_SLOW_LOG_SECONDS:
                # 어느 리더가 몇 초인지 로그 한 줄로 남긴다 — 예열의 ``_warm`` 과 같은 표기라
                # 부팅 로그에서 예열 단계와 요청 단계를 나란히 읽을 수 있다.
                _append_boot_log(
                    f"slow observe {payload['symbol']}/{tf} sections={sections} "
                    f"total={round(elapsed, 2)}s — "
                    + desk_data.observe_phase_line(phases, elapsed)
                    + " | extras: "
                    + desk_data.observe_phase_line(extras_phases, extras_elapsed, prefix="extras:")
                )
            return
        if self.path == "/api/replay/setup":
            # 백테스트 준비 화면 재료 — 데이터셋 목록 + 전략(무기) 목록·해설
            import desk_data
            roster = _cached("roster", lambda: desk_data.strategy_roster(_reader())) or {}
            self._json(200, {
                "datasets": _replay_datasets(),
                "strategies": [
                    {"id": r["id"], "name": r["name"], "family": r["family"], "style": r["style"],
                     "sides": r["sides"], "brief": r.get("brief")}
                    for r in (roster.get("rows") or [])
                ],
                "bundles": _replay_bundles(),
                "run": dict(_REPLAY_STATE),
                "note": "전 무기 / 단일 전략 / 번들(전략·관리매뉴얼 세트) 선택 재생 · 체결 등급 = MODELED",
            })
            return
        if self.path == "/api/replay/status":
            payload = dict(_REPLAY_STATE)
            payload.update(_replay_progress())
            self._json(200, payload)
            return
        if self.path == "/api/replay/entries":
            # 비교 가능한 완료 성적 목록(격리 런 리포트 + 배치 성적표 행) — 비교 UI 의 선택지.
            import desk_data
            entries = _cached("replay_entries", desk_data.replay_entries)
            if entries is None:
                self._json(200, _unavailable("replay_entries"))
                return
            self._json(200, {"available": True, "entries": entries})
            return
        if self.path.startswith("/api/replay/compare"):
            import desk_data
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            self._json(200, desk_data.replay_comparison(
                (query.get("a") or [""])[0], (query.get("b") or [""])[0]
            ))
            return
        if self.path.startswith("/api/replay/dials"):
            # 파라미터 변주 폼 재료 — 전략의 오버라이드 가능 다이얼 + 현재값(SPEC 인용).
            import desk_data
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            self._json(200, desk_data.strategy_dials((query.get("strategy") or [""])[0]))
            return
        if self.path == "/api/roster":
            # 보유 전략 정리(자동매매 '보유 전략' 탭) — 무기 매니페스트 SSOT + 성적 join.
            import desk_data
            payload = _cached("roster", lambda: desk_data.strategy_roster(_reader()))
            self._json(200, payload or _unavailable("roster"))
            return
        if self.path == "/api/insights":
            # 자가발전 진단 — 규칙 기반 제안(desk_data 소유), 봇 매매 무영향.
            import desk_data
            payload = _cached("insights", lambda: desk_data.insights_payload(_reader()))
            self._json(200, payload or _unavailable("insights"))
            return
        if self.path == "/api/self_improvement":
            # U7 자가발전 — 섀도우 매매 분석(에피소드 단위)·드리프트·실험 registry·할 일 보드.
            # 읽기 전용이다: 이 경로에 mutation 은 없고 승격은 기존 /api/graduation_apply 하나다.
            # 패키지 경로로 임포트한다 — 맨 이름 ``import desk_data`` 는 sys.path 에 scripts/ops 를
            # 먼저 넣은 다른 소비자가 있어야 풀려서, 단독 실행 시 라우트가 500 이 된다.
            from scripts.ops import desk_data
            self._json(200, _section("self_improvement", desk_data.self_improvement_payload))
            return
        if self.path == "/api/perf_series":
            import desk_data
            payload = _cached("perf_series", lambda: desk_data.perf_series(_reader()))
            self._json(200, payload or _unavailable("perf_series"))
            return
        if self.path == "/api/status":
            from scripts.ops import desk_data
            # LIVENESS: never queue behind a producer (see ``_cached``). ``data_ok=False`` plus
            # ``data_reason`` is an honest "I could not read it right now", which is what the
            # orchestrator's keepalive needs — an answer, not a wait.
            admin = _fetch_v3_admin(wait=False)
            kill_active, positions, bot_alive = (
                (None, None, None) if admin is None else _extract(admin)
            )
            kill = ((admin or {}).get("kill") or {})
            today = (((admin or {}).get("liveness") or {}).get("today") or {})
            self._json(200, {
                "data_ok": admin is not None,
                # 왜 못 읽었는지(생성 중 / 실패 / 이전 값 나이)를 같이 싣는다 — data_ok=False 가
                # "봇이 죽었다"로 읽히면 안 된다.
                "data_reason": None if admin is not None else _cache_reason("v3_admin"),
                "bot_alive": bot_alive,
                # 자동매매 토글 = 봇 수명주기의 SSOT. bot_alive 와 별개로 보고한다:
                # ON 인데 bot_alive=False 는 "복원 대상"(다음 ensure 가 되살린다)이지 정상이 아니고,
                # OFF 인데 bot_alive=True 는 "토글 밖에서 수동 기동된 봇"이다(앱 종료는 건드리지 않음). 둘을 한 값으로 접으면
                # 그 두 상태가 화면에서 사라진다.
                "autotrade_enabled": autotrade_enabled(),
                "kill_active": kill_active,
                "kill_reason": kill.get("kill_reason"),
                "kill_tripped_at": kill.get("kill_tripped_at"),
                "open_positions": positions,
                # 화면 심볼 목록은 실행 유니버스 SSOT(infra/config.py CORE_SYMBOLS)의 projection.
                "universe": list(desk_data.SYMBOLS),
                # 모드 배너용 — 페이지마다 /api/trade 를 안 불러도 오늘 산출·KILL 맥락 표시
                "today": {
                    "kst_date": today.get("kst_date"),
                    "gate_decisions": today.get("gate_decisions"),
                    "fills": today.get("fills"),
                    "manage_decisions": today.get("manage_decisions"),
                },
                "as_of": __import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc
                ).isoformat(),
            })
            return
        if urllib.parse.urlparse(self.path).path == "/api/trade/journal":
            from scripts.ops import desk_data
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
            if "page" in query or "page_size" in query:
                try:
                    if set(query) - {"page", "page_size", "as_of"} or any(len(v) != 1 for v in query.values()):
                        raise ValueError("페이지 조회 인자가 올바르지 않습니다.")
                    page_text, size_text = query.get("page", ["0"])[0], query.get("page_size", ["10"])[0]
                    if not page_text.isascii() or not page_text.isdecimal() or not size_text.isascii() or not size_text.isdecimal():
                        raise ValueError("page와 page_size는 정수여야 합니다.")
                    cutoff = datetime.fromisoformat(query["as_of"][0].replace("Z", "+00:00")) if "as_of" in query else None
                    payload = desk_data.trade_journal_labels(_reader().trade_journal_page(
                        page=int(page_text), page_size=int(size_text), as_of=cutoff))
                except ValueError as exc:
                    self._json(400, {"available": False, "reason": str(exc)})
                    return
                except Exception:
                    logging.getLogger(__name__).exception("paged trade journal read failed")
                    self._json(500, {"available": False, "reason": "거래 목록 원장을 읽지 못했습니다."})
                    return
                self._json(200, payload)
                return
            identities = query.get("position_id", [])
            if (len(identities) != 1 or not identities[0].strip()
                    or len(identities[0]) > 200
                    or any(ord(char) < 32 for char in identities[0])):
                self._json(400, {"available": False, "reason": "position_id가 필요합니다."})
                return
            try:
                payload = desk_data.trade_journal_labels(_reader().position_journal(identities[0]))
            except Exception:
                logging.getLogger(__name__).exception("position journal read failed")
                payload = {"available": False, "position_id": identities[0],
                           "reason": "거래 근거 원장을 읽지 못했습니다."}
            self._json(200, payload)
            return
        if self.path == "/api/rejected":
            from dashboard.crypto_reader import _v3_learning_db_path, _v3_risk_decisions_db_path
            from dashboard.rejected_journal import rejected_journal
            self._json(200, _section("rejected_journal", lambda: rejected_journal(
                learning_path=_v3_learning_db_path(), risk_path=_v3_risk_decisions_db_path())))
            return
        if self.path == "/api/trade":
            # 자동매매 페이지 — 구 대시보드 계기판의 핵심 내용을 앱이 직접 소유(대시보드 은퇴).
            import desk_data
            admin = _fetch_v3_admin()
            account = _cached("v3_account", lambda: _reader().v3_account(15)) or {}
            if admin is None:
                self._json(200, {"available": False})
                return
            extras = _cached("trade_extras", lambda: desk_data.trade_extras(_reader())) or {}
            # 포지션 표시 필드 정규화(미실현=표시 합성 라벨 동반 — 봇 판정 아님)
            positions = []
            for row in (account.get("open_positions") or []):
                plan = row.get("plan") if isinstance(row.get("plan"), dict) else {}
                add_plan = plan.get("add_plan") if isinstance(plan.get("add_plan"), dict) else (
                    row.get("add_plan") if isinstance(row.get("add_plan"), dict) else {}
                )
                positions.append({
                    "position_id": row.get("position_id"),
                    "symbol": row.get("symbol"),
                    "direction": row.get("direction") or row.get("side"),
                    # 진행 R 3종 + SL/TP 까지의 거리 — 리더가 생산하는데 이 화이트리스트가
                    # 떨어뜨려 카드가 "지금 몇 R 인지"를 말하지 못했다(2026-09-03 감사 §3-O①).
                    # None 이면 반드시 *_reason 이 왜 없는지 말한다(빈칸 침묵 금지).
                    "current_r": row.get("current_r"),
                    "current_r_at": row.get("current_r_at"),
                    "current_r_reason": row.get("current_r_reason"),
                    "mfe_r": row.get("mfe_r"),
                    "mfe_r_reason": row.get("mfe_r_reason"),
                    "mae_r": row.get("mae_r"),
                    "mae_r_reason": row.get("mae_r_reason"),
                    "mae_r_basis": row.get("mae_r_basis"),
                    # outlook 정합도 최저점([-1,1]) — MAE 가 아니라 별개 축(이름 그대로 전달).
                    "conformance_trough": row.get("conformance_trough"),
                    "per_unit_risk": row.get("per_unit_risk"),
                    "per_unit_risk_reason": row.get("per_unit_risk_reason"),
                    "manage_decision_count": row.get("manage_decision_count"),
                    **_position_r_geometry(row),
                    "entry_price": row.get("entry_price"),
                    "qty": row.get("qty"),
                    "mark_price": row.get("mark_price"),
                    "mark_source": row.get("mark_source"),
                    "mark_observed_at": row.get("mark_observed_at"),
                    "mark_age_min": row.get("mark_age_min"),
                    "unrealized_pnl_usdt": row.get("unrealized_pnl_usdt"),
                    "unrealized_basis": row.get("unrealized_basis"),
                    "roe_pct": row.get("roe_pct"),
                    "stop_loss": row.get("stop_loss"),
                    "take_profit_1": row.get("take_profit_1"),
                    # 진입 주문 사실의 격리 레버리지(execution_order_facts.leverage) — 리더가
                    # 생산하는데 이 정규화가 떨어뜨려 화면에 도달하지 못했다(2026-09-03 대표님
                    # "배율이 몇배율로 진입했는지 나오면 좋겠다" — 소비자 배선 단절 §3-O①).
                    "leverage": row.get("leverage"),
                    "trade_style": row.get("trade_style"),
                    "hold_min": row.get("hold_min"),
                    "plan_brief": row.get("plan_brief"),
                    # Preserve the reader's saved design bands, distinct from
                    # filled prices and current protective orders.
                    "plan": plan or None,
                    "plan_reason": row.get("plan_reason"),
                    "plan_source": row.get("plan_source"),
                    # 캠페인 귀속 사유(U3) — 리더가 ``exposure_legacy_parents_v1`` 을 읽어 이
                    # 부모가 왜 캠페인 레인 밖인지(또는 그 표를 못 읽었는지)를 문장으로 적는데,
                    # 이 화이트리스트가 떨어뜨려 화면까지 도달하지 못했다(astra A7d S2 · §3-O①
                    # 생산자만 있고 소비자 없음). 소비자는 ``renderPositionCampaign`` 이다.
                    "campaign_reason": row.get("campaign_reason"),
                    "queue_state": row.get("queue_state"),
                    "live_tp_note": row.get("live_tp_note"),
                    "add_plan_note": (add_plan or {}).get("note"),
                    "design_sl": row.get("design_sl"),
                })
            acct = account.get("account") or {}
            seed = acct.get("seed")
            self._json(200, {
                "available": True,
                "positions_available": account.get("available") is True,
                "positions_reason": account.get("reason") if account.get("available") is not True else None,
                # 운영 탭 성과 셀 (대표님 2026-09-03 "% 중심") — 핸들러가 이미 쥔 v3_account 인용.
                "performance": {
                    "seed": seed,
                    "today_realized": acct.get("today_realized"),
                    "total_realized_net": acct.get("total_realized_net"),
                },
                "kill": admin.get("kill"),
                "liveness": admin.get("liveness"),
                "processes": {
                    "bot": (admin.get("processes") or {}).get("bot"),
                    "counts": (admin.get("processes") or {}).get("counts"),
                },
                "recurrence": admin.get("recurrence"),
                "open_positions": positions,
                "trade_journal": _section("trade_journal", lambda: desk_data.trade_journal_labels(_reader().trade_journal(limit=50))),
                # 03 발화→04 물질화→05 대기→06 평가→07 체결→종결의 공통 9축(오늘·전기간).
                # 축마다 단위가 다르므로 단 사이 비율은 계산하지 않는다.
                "funnel": _funnel(),
                # 2026-09-05 캠페인 3차 생산자들의 첫 화면 소비자(§3-O①): 시장관(BTC 편향·상대강도
                # 선별) · 방향 노출 예산(R 단위) · 코어 심볼 호가 압력 · WS 관측 평면 · 유동 관리 표본.
                "market_view": _section("market_view", desk_data.market_view_payload),
                "exposure": _section("exposure", lambda: desk_data.exposure_budget_payload(_reader())),
                "order_books": _section("order_books", desk_data.order_book_board),
                "stream_plane": _section("stream_plane", lambda: desk_data.stream_plane_payload(_reader())),
                "excursion_census": _section("excursion_census", desk_data.excursion_census_payload),
                **extras,
            })
            return
        if self.path == "/api/bundle_drafts":
            # 백테스트 초안 큐 목록(읽기) — 엔진 미연결 시에도 정직한 대기열 표시
            drafts = []
            if _DRAFTS_PATH.exists():
                try:
                    with open(_DRAFTS_PATH, "r", encoding="utf-8") as handle:
                        for line in handle:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                drafts.append(json.loads(line))
                            except json.JSONDecodeError:
                                continue
                except OSError:
                    drafts = []
            self._json(200, {
                "available": True,
                # Replay Lab 연결됨(/api/replay/run + /api/bundle_generate) — 구 "pending"
                # 카피는 실제 능력과 어긋난 stale 문구였다(grok T2 S3).
                "engine": "connected",
                "engine_note": "초안 → 번들 생성(검증) 후 백테스트 페이지의 '번들'로 실행합니다.",
                "drafts": list(reversed(drafts[-30:])),
            })
            return
        if self.path.startswith("/api/logs"):
            import desk_data
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            self._json(200, desk_data.logs_tail(
                _reader(),
                (query.get("name") or ["runtime"])[0],
                min(int((query.get("lines") or ["120"])[0]), 400),
                (query.get("level") or [""])[0],
                (query.get("q") or [""])[0],
            ))
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self._reject_cross_origin():
            return
        payload = self._read_body()
        try:
            if self.path == "/api/ctl":
                target = str(payload.get("target", ""))
                action = str(payload.get("action", ""))
                if (target, action) not in _ALLOWED_CTL:
                    self._json(400, {"error": f"disallowed: {target} {action}"})
                    return
                self._json(200, _run_ctl(target, action))
                return
            if self.path == "/api/autotrade":
                self._json(200, _set_autotrade(bool(payload.get("enabled"))))
                return
            if self.path == "/api/kill":
                self._json(200, _run_kill(str(payload.get("op", "")), str(payload.get("reason", ""))))
                return
            if self.path == "/api/bundle_draft":
                self._json(200, _save_bundle_draft(str(payload.get("text", ""))))
                return
            if self.path == "/api/llm/refresh":
                started = _trigger_llm_cycle()
                self._json(202 if started else 200, {"ok": True, "started": started})
                return
            if self.path == "/api/bundle_generate":
                # 초안 → 번들 생성(로컬 LLM·3겹 fail-closed 검증) — R④ 2026-08-04
                import desk_data
                try:
                    want = int(payload.get("draft_id"))
                except (TypeError, ValueError):
                    self._json(400, {"error": "draft_id 필요"})
                    return
                draft = None
                if _DRAFTS_PATH.exists():
                    with open(_DRAFTS_PATH, "r", encoding="utf-8") as handle:
                        for line in handle:
                            try:
                                rec = json.loads(line)
                            except json.JSONDecodeError:
                                continue
                            if rec.get("draft_id") == want and rec.get("text"):
                                draft = rec
                if draft is None:
                    self._json(404, {"error": f"초안 #{want} 없음"})
                    return
                result = desk_data.generate_bundle_from_draft(want, str(draft.get("text")))
                if result.get("ok"):
                    import datetime as _dt
                    with open(_DRAFTS_PATH, "a", encoding="utf-8") as handle:
                        handle.write(json.dumps({
                            "type": "bundle_generated", "draft_id": want,
                            "bundle_id": result.get("bundle_id"), "file": result.get("file"),
                            "at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                        }, ensure_ascii=False) + "\n")
                self._json(200 if result.get("ok") else 422, result)
                return
            if self.path == "/api/graduation_apply":
                # 셀 졸업 승인 — 대표님 버튼 전용 채널. 실행부는 desk_data.graduation_apply
                # (캘리브레이션 store 의 승인 apply — 적용 시점 digest·게이트 재검증이라
                # 낡은 승인은 무해 no-op). 실거래·주문과 무관한 학습 평면 전이만 커밋한다.
                import desk_data
                result = desk_data.graduation_apply(
                    payload if isinstance(payload, dict) else {}
                )
                self._json(200 if result.get("ok") else 422, result)
                return
            if self.path == "/api/replay/variation":
                # 다이얼 변주 → 번들 저장. 자연어 초안과 **같은 착지점**(번들 파일 + 초안 큐 기록)
                # 이되 수치는 대표님이 정한 값 그대로다(LLM 왕복 없음 — 숫자가 바뀌면 변주가 아님).
                import desk_data
                overrides = payload.get("overrides")
                result = desk_data.save_parameter_variation(
                    str(payload.get("strategy") or ""),
                    overrides if isinstance(overrides, dict) else {},
                    str(payload.get("notes") or ""),
                )
                if result.get("ok"):
                    import datetime as _dt
                    _DRAFTS_PATH.parent.mkdir(parents=True, exist_ok=True)
                    with open(_DRAFTS_PATH, "a", encoding="utf-8") as handle:
                        handle.write(json.dumps({
                            "type": "parameter_variation",
                            "strategy_id": result.get("strategy_id"),
                            "bundle_id": result.get("bundle_id"),
                            "file": result.get("file"),
                            "overrides": result.get("overrides"),
                            "at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                        }, ensure_ascii=False) + "\n")
                self._json(200 if result.get("ok") else 422, result)
                return
            if self.path == "/api/replay/run":
                # 백테스트 실행 — 재생은 격리 store·모의 체결(실거래 capability 0, driver가 assert 소유)
                self._json(200, _replay_start(
                    str(payload.get("dataset", "")),
                    strategy_id=str(payload.get("strategy", "") or "") or None,
                    bundle_file=str(payload.get("bundle", "") or "") or None,
                    start_date=payload.get("start_date"), end_date=payload.get("end_date"),
                ))
                return
        except subprocess.TimeoutExpired:
            self._json(504, {"error": "command timed out"})
            return
        except OSError as exc:
            # ctl 실행권한/경로 문제(safety U1) — 연결 리셋 대신 정직한 오류로 표면화.
            self._json(500, {"error": f"command failed to launch: {exc}"})
            return
        except Exception as exc:  # codex T2 S2: 비정형 payload(배열 등)의 AttributeError 가
            # 오류 JSON 없이 연결을 끊던 구멍 — 마지막 안전망으로 정직한 500을 보낸다.
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})
            return
        self._json(404, {"error": "not found"})

    def log_message(self, fmt: str, *args) -> None:  # quiet by default
        pass


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((DESK_HOST, port)) == 0


def _desk_owns_port(port: int, *, timeout: float = 3.0) -> bool:
    """포트 점유자가 진짜 데스크인지 서명 헤더로 증명(safety S2 — crypto_ctl 소유증명 원칙).

    타 로컬 프로세스가 9103을 점유 중이면 런처가 남의 페이지를 트레이딩 데스크로 제시하는
    스푸핑 창이 열린다 — 서명 없으면 재사용하지 않고 명시 실패한다.
    """
    try:
        with urllib.request.urlopen(
            f"http://{DESK_HOST}:{port}/api/status", timeout=max(0.05, float(timeout))
        ) as resp:
            return resp.headers.get("X-Crypto-Desk-Server") == "1"
    except Exception:
        return False


#: Warm-up 완료 신호. 알림 폴러가 첫 admin 조회 전에 여기서 기다린다.
_WARMUP_DONE = threading.Event()
#: 그 대기의 상한 — 예열이 실패하거나 오래 끌어도 kill/포지션 감시가 영구히 멈추면 안 된다.
_WARMUP_WAIT_SECONDS = 180.0
#: 화면이 당장 안 보는 나머지 심볼 사이의 양보 간격 (봇 디스크 레인 보호).
_WARMUP_SYMBOL_GAP_SECONDS = 2.0


def _warm(label: str, producer) -> str:
    """예열 한 단계. 실패는 삼키되 **사유와 함께** 부팅 로그에 남는다(조용한 폴백 금지)."""
    started = time.monotonic()
    try:
        producer()
        detail = "ok"
    except Exception as exc:  # noqa: BLE001 — 한 단계의 실패가 나머지 예열을 끝내지 않는다
        detail = f"{type(exc).__name__}: {exc}"[:200]
    return f"{label}={round(time.monotonic() - started, 2)}s({detail})"


#: 예열이 **착수한** 관찰 심볼(진행 중 포함). 여기 없는 심볼의 요청은 예열 뒤에 줄을 서는 대신
#: "warming" 으로 즉시 돌아간다 — 줄서기가 20초 클라이언트 타임아웃을 넘겨 빈 화면을 만들었다.
#: 착수 시점에 넣기 때문에 진행 중인 심볼의 요청은 같은 key 의 single-flight 에 합류한다(= 그
#: 계산이 끝나는 즉시 실제 값을 받는다).
_WARMUP_OBSERVE_STARTED: set[str] = set()


def _observe_warming(symbol: str) -> dict | None:
    """예열이 아직 이 심볼에 도달하지 않았으면 즉시 돌려줄 "warming" 응답, 아니면 ``None``."""
    if _WARMUP_DONE.is_set() or symbol in _WARMUP_OBSERVE_STARTED:
        return None
    return {"symbol": symbol, "available": False, "warming": True, "sections": "warming",
            "reason": f"데스크 예열 중 — {symbol} 관찰 조립이 아직 순서를 기다립니다"
                      f"(예열 착수: {', '.join(sorted(_WARMUP_OBSERVE_STARTED)) or '없음'})."}


def _warm_observe(desk_data, symbol: str) -> None:
    """``/api/observe`` 핸들러가 부르는 producer 그대로 — 같은 코드경로·같은 캐시키.

    응답을 만들지 않는다(직렬화·증거 아카이브 기록 없음): 요청이 기다리게 되는 **계산**만 미리
    돌려 캐시에 넣는다. 다른 조립을 따로 만들면 그 순간 이원화라 예열이 거짓말이 된다.
    """
    _WARMUP_OBSERVE_STARTED.add(symbol)
    payload = desk_data.observe_payload(symbol)
    resolved = payload["symbol"]
    # 첫 화면이 기다리는 core 를 먼저 데운다. 분석 판(deep)은 그 다음이다 — 한 덩어리로 데우면
    # 예열 도중 들어온 ``?sections=core`` 요청이 그 3.7 s 뒤에 줄을 선다.
    desk_data.observe_extras(resolved, _reader(), "15m", False)
    _cached(f"order_book:{resolved}", lambda: desk_data.order_book_payload(resolved))
    _cached(f"market_view_symbol:{resolved}", lambda: desk_data.market_view_for_symbol(resolved))
    desk_data.depth_ladder_payload(resolved)
    desk_data.observe_deep_sections(resolved)


def _boot_warmup() -> None:
    """부팅 직후 1회 — observe/trade/status read model 을 유니버스 전체에 대해 미리 계산한다.

    실사고(2026-09-14): 대표님이 앱을 열 때마다 데스크가 콜드로 떠서 ``/api/observe`` 가 36~57초,
    ``/api/trade`` 가 8~10초 걸렸다. 빈 화면을 본 대표님이 앱을 닫으면 데스크가 같이 죽어(런처
    teardown) **영영 예열되지 않는다.** 그 루프를 끊는 것이 이 스레드다 — 서버가 바인드된 직후
    백그라운드에서 돌기 때문에 포트는 즉시 응답하고, 앱의 첫 요청은 이미 채워진 캐시를 만나거나
    (같은 key 의 single-flight 로) 이미 도는 producer 에 합류한다.

    순서는 앱의 부팅 순서 그대로다: ``/api/status``·``/api/trade`` 의 공통 뿌리(v3_admin) →
    shell.html 이 boot() 에서 바로 쏘는 관찰 심볼(BTCUSDT) → 자동매매 페이지 → 나머지 심볼.
    """
    started = time.monotonic()
    stages: list[str] = []
    try:
        import desk_data

        stages.append(_warm("reader", _reader))
        stages.append(_warm("v3_admin", _fetch_v3_admin))
        first = desk_data.SYMBOLS[0] if desk_data.SYMBOLS else None
        if first:
            stages.append(_warm("observe:" + first, lambda: _warm_observe(desk_data, first)))
        for key, producer in (
            ("v3_account", lambda: _reader().v3_account(15)),
            ("trade_extras", lambda: desk_data.trade_extras(_reader())),
            ("trade_journal",
             lambda: desk_data.trade_journal_labels(_reader().trade_journal(limit=50))),
            ("market_view", desk_data.market_view_payload),
            ("exposure", lambda: desk_data.exposure_budget_payload(_reader())),
            ("order_books", desk_data.order_book_board),
            ("stream_plane", lambda: desk_data.stream_plane_payload(_reader())),
            ("excursion_census", desk_data.excursion_census_payload),
        ):
            stages.append(_warm(key, lambda k=key, fn=producer: _cached(k, fn)))
        for symbol in desk_data.SYMBOLS[1:]:
            # 남은 심볼은 화면이 당장 기다리는 것이 아니다. 사이에 숨을 한 번 돌려 봇의 디스크
            # 레인(4초 예산)이 이 예열에 연속으로 밀리지 않게 한다.
            time.sleep(_WARMUP_SYMBOL_GAP_SECONDS)
            stages.append(_warm("observe:" + symbol, lambda sym=symbol: _warm_observe(desk_data, sym)))
    except Exception as exc:  # noqa: BLE001 — 예열 실패가 데스크를 죽이지 않는다
        stages.append(f"aborted({type(exc).__name__}: {exc})"[:200])
    finally:
        _WARMUP_DONE.set()
    _append_boot_log(
        f"boot warm-up complete in {round(time.monotonic() - started, 2)}s — " + " ".join(stages)
    )


def start_boot_warmup() -> threading.Thread:
    """바인드 직후 호출 — 예열을 백그라운드로 띄운다(요청 처리를 막지 않는다)."""
    try:
        import desk_data as _desk_data

        if _desk_data.SYMBOLS:
            # 앱이 boot() 에서 곧바로 쏘는 관찰 심볼이다. 예열 스레드가 reader/v3_admin 를
            # 지나 여기 닿기까지 몇 초가 걸리는데, 그 사이의 요청까지 "warming" 으로 돌리면
            # 첫 화면이 근거 없이 비어 보인다 — 이 심볼만은 처음부터 실제 조립을 기다린다.
            _WARMUP_OBSERVE_STARTED.add(_desk_data.SYMBOLS[0])
    except Exception:  # noqa: BLE001 — 등록 실패가 예열 기동을 막지 않는다(게이트만 보수적으로)
        pass
    _append_boot_log("boot warm-up started (observe/trade/status read models)")
    thread = threading.Thread(target=_boot_warmup, daemon=True, name="desk-warmup")
    thread.start()
    return thread


def serve() -> None:
    # The desk yields to the bot before it opens a single store (2026-09-13 lane-starvation
    # incidents) — whoever launched it. The line lands in the boot log so ops can see what applied.
    _append_boot_log("priority: " + _win_helpers().yield_to_foreground("desk"))
    server = ThreadingHTTPServer((DESK_HOST, DESK_PORT), DeskHandler)
    # The socket is bound and listening as soon as the server object exists, so the launcher's
    # ``--ensure`` probe answers immediately while this fills the read-model caches behind it.
    start_boot_warmup()
    from dashboard.desk_interpretation import initialize_archive

    try:
        initialize_archive(_interpretation_db_path())
    except (OSError, sqlite3.Error):
        logging.getLogger(__name__).exception("Desk evidence archive unavailable; data responses remain available")
    state = _NotifierState()
    threading.Thread(target=_notifier_loop, args=(state,), daemon=True, name="desk-notifier").start()
    threading.Thread(target=_direction_recorder_loop, daemon=True, name="direction-recorder").start()
    threading.Thread(target=_llm_scheduler_loop, daemon=True, name="llm-scheduler").start()
    threading.Thread(
        target=_hyperliquid_collector_loop,
        daemon=True,
        name="hyperliquid-cohort",
    ).start()
    threading.Thread(
        target=_briefing_observation_collector_loop,
        daemon=True,
        name="briefing-observations",
    ).start()
    print(f"crypto desk on http://{DESK_HOST}:{DESK_PORT} (data: crypto_reader in-process)")
    server.serve_forever()


def _teardown(owner_token: str | None = None) -> int:
    """앱 종료 훅 — **데스크만 정리한다. 봇은 어떤 경우에도 건드리지 않는다.**

    대표님 계약 2026-09-03: "봇 돌아가는거랑 앱 끄는거랑 분리시켜놔줘 — 앱을 꺼도 자동매매
    켜져있으면 자동매매는 돌아가야지." 이 계약이 구 2026-08-04("앱 끄면 다시 꺼지게")·
    2026-08-10(토글 OFF 면 teardown 이 봇 정지) 계약의 봇-절반을 **대체**한다. 실사고
    (2026-09-03 01:5x): ctl 수동 기동된 봇(토글 OFF)이 포지션 2건을 들고 있는데 앱 종료
    teardown 이 봇을 죽였다 — 대표님 "설계한 적 없다".

    봇 수명주기의 소유자는 자동매매 토글·kill·ctl 뿐이다:
      * 자동매매 OFF 토글 = 그 자리에서 즉시 정지(``_set_autotrade`` — 앱 종료와 무관)
      * 자동매매 ON + 봇 사망 = 다음 앱 기동(ensure)이 복원
      * 앱 종료 = 데스크 프로세스만 정리(서명 헤더로 소유 증명된 포트 점유자만)
    """
    import signal as _signal

    import crypto_ctl

    # Hold one lease for the complete lifecycle transition. If a new ensure claims first, this
    # teardown is stale and touches nothing. If teardown owns the lease first, the new ensure
    # waits until bot/dash/desk shutdown is complete, then starts a clean generation.
    with _lifecycle_lease():
        if not _owner_is_current(owner_token):
            _append_boot_log("teardown skipped: desktop owner was superseded")
            return 0

        exit_code = 0
        # 봇은 건드리지 않는다 (대표님 계약 2026-09-03 — 앱 종료와 봇 수명 완전 분리).
        # 정지 경로는 자동매매 OFF 토글(즉시)·kill·ctl 뿐이며, teardown 은 상태를 알리기만 한다.
        print(
            "teardown: 봇 수명은 자동매매 토글 소유 — 앱 종료는 봇을 건드리지 않습니다"
            f" (자동매매 {'ON' if autotrade_enabled() else 'OFF'})",
            file=sys.stderr,
        )

        desk_stopped = not _port_in_use(DESK_PORT)
        if _port_in_use(DESK_PORT):
            if _desk_owns_port(DESK_PORT):
                for pid in crypto_ctl.port_listener_pids(DESK_PORT):
                    try:
                        if _IS_WINDOWS:
                            result = _win_helpers().run_hidden(
                                ["taskkill", "/PID", str(pid), "/F", "/T"],
                                timeout=15,
                            )
                            if result.returncode != 0:
                                detail = (result.stderr or result.stdout or "unknown taskkill failure").strip()
                                raise OSError(f"taskkill rc={result.returncode}: {detail}")
                            print(f"teardown: desk PID {pid} taskkill /F")
                        else:
                            os.kill(pid, _signal.SIGTERM)
                            print(f"teardown: desk PID {pid} SIGTERM")
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        print(f"teardown: desk PID {pid} 종료 실패 ({exc})", file=sys.stderr)
                        exit_code |= 1

                deadline = time.monotonic() + 2.0
                while _port_in_use(DESK_PORT) and time.monotonic() < deadline:
                    time.sleep(0.05)
                desk_stopped = not _port_in_use(DESK_PORT)
                if not desk_stopped:
                    print(
                        f"teardown: desk port {DESK_PORT} remains active after termination",
                        file=sys.stderr,
                    )
                    exit_code |= 1
            else:
                # 서명 없는 점유자 = 남의 프로세스 — 건드리지 않는다(스푸핑/오탐 양쪽 방어).
                print(
                    f"teardown: port {DESK_PORT} 점유자가 데스크 서명이 없어 건드리지 않습니다",
                    file=sys.stderr,
                )
        if desk_stopped and owner_token and _owner_is_current(owner_token):
            try:
                _DESK_OWNER_FILE.unlink()
            except FileNotFoundError:
                pass
        return exit_code


def _ensure_observe_mode_bot(owner_token: str | None = None) -> None:
    """앱 기동 시 봇 상태를 자동매매 토글에 맞춘다 (대표님 계약 2026-08-10).

    토글이 봇 수명주기를 소유한다:
    * 봇이 이미 가동 중 → 불간섭(kill 상태 그대로 — 매매 중이면 매매 유지).
    * 봇 미가동 + **자동매매 ON** → ``./ctl bot start``. 대표님이 켜둔 의사가 durable 하게 남아
      있으므로, 재부팅·크래시 뒤 앱을 켜면 매매가 스스로 재개된다. 이것이 "ON 이면 앱을 꺼도
      봇이 돈다"의 나머지 절반이다.
    * 봇 미가동 + 자동매매 OFF + **kill 래치 활성** → 관측모드로만 기동(진입 차단·관측/시나리오 가동).
      매매 의사 없이 데이터만 쌓는 기존 거동을 보존한다.
    * 봇 미가동 + 자동매매 OFF + kill 없음/미확인 → 자동 기동 **안 함**(켜는 순간 매매 가능
      상태이므로 대표님의 명시 조작만이 그것을 연다).
    실패는 전부 조용히 무시하지 않고 stderr 1줄.
    """
    # Status and possible start are one lifecycle transition. Whichever side wins the lease is
    # deterministic: helper-first means the following teardown stops it; teardown-first removes
    # the owner and this stale helper exits without starting an orphan bot.
    with _lifecycle_lease():
        if not _owner_is_current(owner_token):
            _append_boot_log("observe-mode autostart skipped: desktop owner was superseded")
            return
        try:
            with urllib.request.urlopen(
                f"http://{DESK_HOST}:{DESK_PORT}/api/status", timeout=8.0
            ) as resp:
                status = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            print(f"observe-mode autostart skipped: status probe failed ({exc})", file=sys.stderr)
            return
        if status.get("bot_alive") is True:
            return
        if autotrade_enabled():
            print("autotrade ON — restoring the bot the toggle owns", file=sys.stderr)
        elif status.get("kill_active") is not True:
            print("observe-mode autostart skipped: kill latch not active — manual start only", file=sys.stderr)
            return
        try:
            if _IS_WINDOWS:
                proc = _win_helpers().run_hidden(
                    _ctl_cmd("bot", "start"),
                    cwd=PROJECT_ROOT,
                    timeout=_OBSERVE_AUTOSTART_TIMEOUT_SECONDS,
                )
            else:
                proc = subprocess.run(
                    _ctl_cmd("bot", "start"),
                    cwd=str(PROJECT_ROOT),
                    capture_output=True,
                    text=True,
                    timeout=_OBSERVE_AUTOSTART_TIMEOUT_SECONDS,
                )
            tail = (proc.stdout + proc.stderr).strip().splitlines()[-1:] or ["(no output)"]
            print(f"observe-mode autostart: ctl bot start rc={proc.returncode} — {tail[0]}", file=sys.stderr)
        except Exception as exc:
            print(f"observe-mode autostart failed: {exc}", file=sys.stderr)


def _schedule_observe_mode_bot(owner_token: str | None = None) -> None:
    """Run optional observe-mode autostart outside the desk-readiness critical path.

    ``ctl bot start`` may legitimately wait on a prior teardown/process lock for up to 120s. The
    desktop shell only needs the signed desk HTTP surface, so making it wait for this optional work
    turns a close→immediate-reopen race into an app crash. A detached internal CLI owns the bounded
    wait and records its result in the bootstrap log.
    """
    cmd = [
        _python_bin(windowed=False), "-X", "utf8",
        str(Path(__file__).resolve()), "--observe-autostart",
    ]
    if owner_token:
        cmd.extend(["--owner-token", owner_token])
    _append_boot_log("observe-mode autostart helper scheduled")
    _spawn_logged_detached(cmd)


def _wait_for_desk_ready(timeout_seconds: float = 10.0) -> bool:
    """Bound readiness by one absolute deadline, including ownership HTTP latency.

    The old ``40 × sleep(0.25)`` loop ignored the 3s ownership request inside each iteration,
    so its advertised 10s ceiling was actually about 130s and raced the shell's 120s timeout.
    """
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            return False
        if _port_in_use(DESK_PORT) and _desk_owns_port(
            DESK_PORT, timeout=min(0.5, remaining)
        ):
            return True
        time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))


def _ensure(owner_token: str | None = None) -> int:
    """Ensure the signed desk surface is ready; never wait for optional bot startup."""
    previous_owner = _claim_owner(owner_token)
    try:
        port_in_use = _port_in_use(DESK_PORT)
        if port_in_use:
            if not _desk_owns_port(DESK_PORT):
                # Unsigned listener != foreign listener. Two benign shapes land here:
                #   * close -> immediate reopen race — the old signed Desk finishes teardown
                #     between the TCP connect and the HTTP signature probe (socket frees);
                #   * a Desk MID-BOOT — the socket is bound before its HTTP thread answers,
                #     so the signature probe times out (2026-09-03 실사고: 부하 하 콜드부트가
                #     spawn→signed 17s+ 를 먹자 한 발짜리 probe 가 우리 데스크를 foreign 으로
                #     오판·거부했고, 첫 ensure 가 띄운 데스크는 orphan 으로 남았다).
                # A genuinely foreign listener stays unsigned forever, so a bounded grace only
                # postpones the same refusal; a booting desk becomes signed inside it. Never
                # present or terminate an unsigned listener.
                deadline = time.monotonic() + _FOREIGN_PORT_GRACE_SECONDS
                while True:
                    port_in_use = _port_in_use(DESK_PORT)
                    if not port_in_use:
                        _append_boot_log(
                            f"desk port {DESK_PORT} released during ownership probe; starting a fresh server"
                        )
                        break
                    if _desk_owns_port(DESK_PORT):
                        _append_boot_log(
                            f"desk port {DESK_PORT} became signed during the boot grace window; presenting it"
                        )
                        break
                    if time.monotonic() >= deadline:
                        raise SystemExit(
                            f"port {DESK_PORT} is occupied by a NON-desk process — refusing to present it "
                            "as the trading desk (change CRYPTO_DESK_PORT or free the port)"
                        )
                    time.sleep(0.5)
        if not port_in_use:
            _append_boot_log(f"starting desk server on {DESK_HOST}:{DESK_PORT}")
            _spawn_logged_detached(
                [_python_bin(windowed=True), "-X", "utf8", str(Path(__file__).resolve())]
            )
            if not _wait_for_desk_ready(_DESK_READY_TIMEOUT_SECONDS):
                raise SystemExit(
                    f"desk did not come up within {_DESK_READY_TIMEOUT_SECONDS:.0f}s — see {_DESK_BOOT_LOG}"
                )
    except BaseException:
        _restore_owner_after_failed_ensure(owner_token, previous_owner)
        raise
    try:
        _schedule_observe_mode_bot(owner_token)
    except OSError as exc:
        # Optional observe autostart must never invalidate an already-ready signed desk.
        _append_boot_log(f"observe-mode autostart scheduling failed: {type(exc).__name__}: {exc}")
    return 0


def _load_dotenv_into_process() -> None:
    """Source ``.env`` into this process (values never logged) — same parser as ``crypto_ctl``.

    2026-09-05 실사고: 데스크는 `--ensure` 로 분리 기동되며 `.env` 를 읽지 않아 FINNHUB/FRED 키가
    .env 에 있어도 브리핑 capability 칩이 "키 없음"으로 떴고 macro 레인은 무키 폴백만 돌았다. 봇은
    ctl 이 소싱해 주지만 데스크는 그 경로를 안 탄다. 이미 셸이 준 값이 우선(``setdefault``)이고,
    분리 기동 자식은 ``os.environ`` 을 상속하므로 부모에서 한 번 소싱하면 양쪽 다 덮는다.
    """
    try:
        from crypto_ctl import load_env_file  # 같은 디렉터리(scripts/ops) — 파서 이원화 금지
    except ImportError:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "crypto_ctl", Path(__file__).resolve().with_name("crypto_ctl.py")
        )
        module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        assert spec and spec.loader
        spec.loader.exec_module(module)
        load_env_file = module.load_env_file
    loaded = 0
    for key, value in load_env_file().items():
        if key not in os.environ:
            os.environ[key] = value
            loaded += 1
    _append_boot_log(f".env sourced into desk process: {loaded} new keys (values not logged)")


def main() -> None:
    _load_dotenv_into_process()
    parser = argparse.ArgumentParser(description="CRYPTO desktop control desk")
    parser.add_argument("--ensure", action="store_true",
                        help="already-running이면 0 종료, 아니면 분리 기동(런처 전용)")
    parser.add_argument("--observe-autostart", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--owner-token", help=argparse.SUPPRESS)
    parser.add_argument("--teardown", action="store_true",
                        help="앱 종료 훅 — 데스크만 내린다(봇은 어떤 경우에도 건드리지 않음 — 2026-09-03 계약)")
    args = parser.parse_args()
    if args.teardown:
        raise SystemExit(_teardown(args.owner_token))
    if args.observe_autostart:
        _append_boot_log("observe-mode autostart helper started")
        _ensure_observe_mode_bot(args.owner_token)
        _append_boot_log("observe-mode autostart helper finished")
        return
    if args.ensure:
        # (2026-08-01) 대시보드 자동 기동 제거 — 데이터는 reader 인프로세스 직독.
        raise SystemExit(_ensure(args.owner_token))
    serve()


if __name__ == "__main__":
    main()
