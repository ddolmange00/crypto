"""engine/infra/ws/user_data_stream.py — S1-4 C: Binance Futures user data stream (ACCOUNT_UPDATE).

listenKey 기반 실시간 포지션 수신 → thread-safe snapshot. positionRisk REST 폴링(IMP-332
Step A background reconciler)을 실시간 push 로 업그레이드(ghost 즉시 감지, REST 빈도↓).

codex(2) 설계 준수:
- 이벤트 단독 SSOT 금지: 연결/재연결 직후 REST baseline 은 호출자가 set_baseline() 으로 주입.
- ACCOUNT_UPDATE 는 '바뀐 포지션'만 push → 이벤트에 없다고 ghost drop 하지 않는다(delta 갱신).
  단 pa(positionAmt)=0 인 포지션은 명시적 청산 → cache 에서 제거(ghost 즉시 감지).
- listenKey 60분 유효 → keepalive(30분) + 만료/끊김 시 재발급 후 재연결.
- testnet(stream.binancefuture.com) 전용 — 실거래 차단 정책(CLAUDE.md §2).

asyncio WS 는 백그라운드 데몬 스레드에서 실행, 봇 메인(동기)은 get_position_snapshot() 으로 조회.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import Callable, Dict, Optional

logger = logging.getLogger(__name__)

# testnet 전용(실거래 차단). mainnet(wss://fstream.binance.com)은 정책상 사용 안 함.
_WS_BASE_TESTNET = "wss://stream.binancefuture.com/ws"
_KEEPALIVE_INTERVAL_SEC = 30 * 60   # 30분 (listenKey 60분 유효)
_RECV_TIMEOUT = 60
_RECONNECT_BACKOFF = (1, 2, 5, 10, 30)


class UserDataStreamClient:
    """listenKey WS → ACCOUNT_UPDATE 실시간 포지션 cache.

    snapshot 형식: {SYMBOL: {"qty": float(>0), "side": "LONG"/"SHORT", "entry": float}}.
    pa=0(flat) 은 청산 → cache 에서 제거.
    """

    def __init__(
        self,
        *,
        create_listen_key: Callable[[], Optional[str]],
        keepalive_listen_key: Callable[[], bool],
        on_update: Optional[Callable[[Dict[str, dict]], None]] = None,
        fetch_baseline: Optional[Callable[[], Optional[Dict[str, dict]]]] = None,
        base_url: str = _WS_BASE_TESTNET,
    ) -> None:
        self._create_lk = create_listen_key
        self._keepalive_lk = keepalive_listen_key
        self._on_update = on_update
        self._fetch_baseline = fetch_baseline   # codex(3) S1: 재연결마다 REST baseline 재취득
        self._base_url = base_url
        # CLAUDE.md §2(실거래 차단): user-data(ACCOUNT_UPDATE)=계좌 스트림 → mainnet 절대 금지.
        # base_url 임의 주입이 mainnet host 면 fail-CLOSED(testnet 전용 불변식 자기완결, #21 Codex S0-hardening).
        if "fstream.binance.com" in base_url or "fapi.binance.com" in base_url:
            raise ValueError(
                "user-data stream(계좌 ACCOUNT_UPDATE)은 mainnet 금지 — testnet 전용 (CLAUDE.md §2)"
            )
        self._listen_key: Optional[str] = None
        self._positions: Dict[str, dict] = {}
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ka_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._last_event_at: float = 0.0
        self._baseline_at: float = 0.0
        self._baseline_ready: bool = False
        self._connected = False

    # ── public ────────────────────────────────────────────────
    def start(self) -> bool:
        """listenKey 생성 후 WS + keepalive 스레드 시작. 실패 시 False(REST fallback 유지)."""
        if self._thread is not None and self._thread.is_alive():
            return True
        self._listen_key = self._create_lk()
        if not self._listen_key:
            logger.warning("[user-stream] listenKey 생성 실패 — 미시작(REST reconcile fallback 유지)")
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="binance-user-stream")
        self._thread.start()
        self._ka_thread = threading.Thread(
            target=self._keepalive_loop, daemon=True, name="user-stream-ka",
        )
        self._ka_thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if self._ka_thread is not None:           # #21: keepalive 스레드도 정리(stop join 누락 보완)
            self._ka_thread.join(timeout=2)
        self._connected = False

    def _redact(self, value: object) -> str:
        """listenKey 가 예외 문자열로 로그에 새지 않게 마스킹(#21 Codex S2).

        listenKey 는 connect URL(`{base}/{listenKey}`, :179)에 직접 삽입되고, websockets
        예외(InvalidURI 등)가 그 URL 을 str() 에 담는다(실증: websockets 15.0.1 InvalidURI
        가 URI 포함). 그 예외를 raw 로깅하면 계좌 user-data 세션토큰 누수 → 마스킹.
        """
        text = str(value)
        lk = self._listen_key
        if lk:
            text = text.replace(lk, "***")
        return text

    def is_connected(self) -> bool:
        return self._connected

    def last_event_age_sec(self) -> Optional[float]:
        """마지막 ACCOUNT_UPDATE 수신 후 경과(초). 미수신 시 None. cache 신선도 판정용."""
        if self._last_event_at <= 0:
            return None
        return time.time() - self._last_event_at

    def set_baseline(self, positions: Dict[str, dict]) -> None:
        """codex(2): 연결/재연결 직후 REST positionRisk baseline 주입(이벤트 단독 SSOT 금지)."""
        with self._lock:
            self._positions = dict(positions)

    def _refresh_baseline(self) -> None:
        """codex(3) S1: 연결/재연결마다 REST baseline 재취득. 실패 시 _baseline_ready=False →
        is_fresh()=False → background REST 백스톱이 살아나 stale snapshot 으로 destructive
        reconcile 하는 것을 막는다(놓친 외부청산/부분청산 gap 복구)."""
        if self._fetch_baseline is None:
            # 외부 baseline(startup set_baseline)에만 의존 — 재취득 불가, ready 로 간주
            self._baseline_ready = True
            self._baseline_at = time.time()
            return
        try:
            bl = self._fetch_baseline()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[user-stream] baseline 재취득 실패 → REST 백스톱 유지: %s", exc)
            self._baseline_ready = False
            return
        if bl is None:
            self._baseline_ready = False
            return
        self.set_baseline(bl)
        self._baseline_ready = True
        self._baseline_at = time.time()
        if self._on_update is not None:
            try:
                self._on_update(self.get_position_snapshot())
            except Exception:  # noqa: BLE001
                pass

    def is_fresh(self, max_age_sec: float) -> bool:
        """codex(4) S1: REST 백스톱 skip 가능 여부 — 연결+baseline 준비+최근 이벤트/baseline
        신선. 하나라도 아니면 False → background reconciler 가 REST 정합 백스톱을 돌린다."""
        if not self._connected or not self._baseline_ready:
            return False
        age = self.last_event_age_sec()
        if age is None:
            # 이벤트 미수신 — baseline 신선도로 판정
            return self._baseline_at > 0 and (time.time() - self._baseline_at) < max_age_sec
        return age < max_age_sec

    def get_position_snapshot(self) -> Dict[str, dict]:
        with self._lock:
            return dict(self._positions)

    # ── keepalive ─────────────────────────────────────────────
    def _keepalive_loop(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(_KEEPALIVE_INTERVAL_SEC)
            if self._stop.is_set():
                break
            try:
                if not self._keepalive_lk():
                    logger.warning("[user-stream] keepalive 실패 → listenKey 재발급(재연결)")
                    self._listen_key = None  # _stream_loop 가 재발급 후 재연결
            except Exception as exc:  # noqa: BLE001
                logger.debug("[user-stream] keepalive error: %s", exc)

    # ── WS loop ───────────────────────────────────────────────
    def _run(self) -> None:
        try:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(self._stream_loop())
            self._loop.close()
        except Exception as exc:  # noqa: BLE001
            logger.error("[user-stream] thread crashed: %s", self._redact(exc))

    async def _stream_loop(self) -> None:
        import websockets  # asyncio websocket
        attempt = 0
        while not self._stop.is_set():
            if not self._listen_key:
                self._listen_key = self._create_lk()
                if not self._listen_key:
                    await asyncio.sleep(_RECONNECT_BACKOFF[min(attempt, len(_RECONNECT_BACKOFF) - 1)])
                    attempt += 1
                    continue
            url = f"{self._base_url}/{self._listen_key}"
            try:
                async with websockets.connect(url, ping_interval=180, open_timeout=10) as ws:
                    logger.info("[user-stream] connected (ACCOUNT_UPDATE)")
                    self._connected = True
                    attempt = 0
                    self._refresh_baseline()  # codex(3) S1: 재연결마다 REST baseline 재취득
                    while not self._stop.is_set():
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=_RECV_TIMEOUT)
                            self._handle_message(json.loads(msg))
                            if not self._listen_key:
                                # listenKeyExpired/keepalive 실패 → 무효화 → 재연결(baseline 재취득)
                                logger.info("[user-stream] listenKey 무효 → 재연결")
                                break
                        except asyncio.TimeoutError:
                            continue
            except Exception as exc:  # noqa: BLE001
                self._connected = False
                self._baseline_ready = False  # codex S1: 끊김 → 재연결 baseline 전까지 stale
                if self._stop.is_set():
                    break
                delay = _RECONNECT_BACKOFF[min(attempt, len(_RECONNECT_BACKOFF) - 1)]
                logger.warning("[user-stream] disconnected (%s), reconnect in %ds", self._redact(exc), delay)
                attempt += 1
                self._listen_key = None  # 재연결 시 listenKey 재발급(만료 가능성)
                await asyncio.sleep(delay)
        self._connected = False

    def _handle_message(self, data: dict) -> None:
        et = data.get("e")
        if et == "listenKeyExpired":
            logger.warning("[user-stream] listenKey expired → 재발급 후 재연결(baseline 재취득)")
            self._listen_key = None
            self._baseline_ready = False  # codex S1: 만료 → 재연결 baseline 전까지 stale
            return
        if et != "ACCOUNT_UPDATE":
            return  # ORDER_TRADE_UPDATE 등 다른 이벤트는 이 단계 미사용
        self._last_event_at = time.time()
        acct = data.get("a") or {}
        pos_list = acct.get("P") or []
        changed = False
        with self._lock:
            for p in pos_list:
                try:
                    sym = p.get("s", "")
                    if not sym:
                        continue
                    pa = float(p.get("pa", 0) or 0)
                    if abs(pa) < 1e-12:
                        # flat = 청산 → cache 제거(ghost 즉시 감지, S2 해소)
                        if sym in self._positions:
                            del self._positions[sym]
                            changed = True
                        continue
                    self._positions[sym] = {
                        "qty": abs(pa),
                        "side": "LONG" if pa > 0 else "SHORT",
                        "entry": float(p.get("ep", 0) or 0),
                    }
                    changed = True
                except (TypeError, ValueError):
                    continue
        if changed and self._on_update is not None:
            try:
                self._on_update(self.get_position_snapshot())
            except Exception as exc:  # noqa: BLE001
                logger.debug("[user-stream] on_update callback error: %s", exc)
