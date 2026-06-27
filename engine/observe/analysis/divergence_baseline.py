"""engine/observe/analysis/divergence_baseline.py — A5 괴리 rolling baseline (동적 z-score history).

전문 트레이더 엣지의 **동적 파라미터화** 핵심: 군중↔스마트머니 괴리(div)의 "극단"을
고정 마법수가 아니라 **심볼별 자기 rolling 분포 대비 robust z-score**로 판정한다.
이를 위해 per-symbol 괴리 관측치를 시간에 걸쳐 누적(persist)해 baseline 을 만든다.

설계
----
- per-symbol deque(maxlen) + 디스크 영속(JSON, atomic tmp→replace). 재시작에도 누적 보존
  (LSR 은 historical API 가 없어 라이브 관측을 쌓는 수밖에 없음 — rvol_tod 의 klines 재계산과 다름).
- **연속 중복 dedup**: LSR 은 5m 갱신이라 15s 스캔이 동일 div 반복 → MAD 인위축소 방지 위해
  직전과 같은 값은 미기록(distinct 관측만 누적 → 분포 왜곡 차단).
- **lookahead 차단**: 소비자는 반드시 ``zscore(현재div)``(과거 history 대비) **먼저** 호출 후
  ``record(현재div)``. record 전 history 는 과거만 → z-score 에 현재/미래 미포함.
- RLock(스캔 daemon + telegram 스레드 동시접근). 테스트 격리=``CRYPTO_DIVERGENCE_BASELINE_PATH``.
"""
from __future__ import annotations

import json
import math
import os
import threading
from collections import deque
from pathlib import Path
from typing import Deque, Dict, List, Optional, Tuple

from engine.observe.analysis.positioning import divergence_zscore
from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical

_LOCK = threading.RLock()


def _default_path() -> str:
    return os.environ.get(
        "CRYPTO_DIVERGENCE_BASELINE_PATH",
        str(PROJECT_ROOT / "data" / "divergence_baseline.json"),
    )


def _default_maxlen() -> int:
    try:
        return max(20, int(os.environ.get("CRYPTO_DIVERGENCE_BASELINE_MAXLEN", "288")))
    except (TypeError, ValueError):
        return 288  # 288 distinct obs × ~5m LSR 갱신 ≈ 24h baseline(일주기 포착)


class DivergenceBaselineProvider:
    """per-symbol 괴리 rolling baseline + 동적 z-score. 디스크 영속·thread-safe."""

    def __init__(self, path: Optional[str] = None, maxlen: Optional[int] = None,
                 autoflush_every: int = 0) -> None:
        self._path = path or _default_path()
        self._maxlen = maxlen if maxlen is not None else _default_maxlen()
        # autoflush_every>0 면 record N건마다 자동 영속(별도 flush 훅 불필요). 0=수동 flush.
        self._autoflush = max(0, int(autoflush_every))
        self._since_flush = 0
        self._hist: Dict[str, Deque[float]] = {}
        self._last: Dict[str, float] = {}
        self._last_signed: Dict[str, Tuple[float, float]] = {}  # 관측시점 (div, z) 캐시(런타임·비영속)
        self._dirty = False
        self._load()

    def _load(self) -> None:
        with _LOCK:
            try:
                with open(self._path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                return
            if not isinstance(data, dict):
                return
            for sym, vals in data.items():
                if not isinstance(vals, list):
                    continue
                clean = [float(v) for v in vals
                         if isinstance(v, (int, float)) and math.isfinite(v)]
                if not clean:
                    continue
                self._hist[sym] = deque(clean[-self._maxlen:], maxlen=self._maxlen)
                self._last[sym] = clean[-1]

    def record(self, symbol: str, div: Optional[float]) -> None:
        """괴리 관측 1건 누적(연속 중복은 skip). div None/비유한 → 무시."""
        if div is None or not math.isfinite(div):
            return
        with _LOCK:
            if symbol in self._last and self._last[symbol] == div:
                return  # 연속 동일(LSR 미갱신) → dedup
            dq = self._hist.get(symbol)
            if dq is None:
                dq = deque(maxlen=self._maxlen)
                self._hist[symbol] = dq
            dq.append(div)
            self._last[symbol] = div
            self._dirty = True
            self._since_flush += 1
            do_flush = self._autoflush > 0 and self._since_flush >= self._autoflush
        if do_flush:
            self.flush()

    def history(self, symbol: str) -> List[float]:
        with _LOCK:
            dq = self._hist.get(symbol)
            return list(dq) if dq else []

    def zscore(self, symbol: str, div: Optional[float], *, min_samples: int = 20) -> Optional[float]:
        """현재 div 의 robust z-score(과거 history 대비). 소비자는 record **전** 호출(lookahead 차단)."""
        return divergence_zscore(div, self.history(symbol), min_samples=min_samples)

    def sample_count(self, symbol: str) -> int:
        with _LOCK:
            dq = self._hist.get(symbol)
            return len(dq) if dq else 0

    def set_last_signed(self, symbol: str, div: Optional[float], z: Optional[float]) -> None:
        """관측 시점의 (div, z) 1쌍 캐시 — 소비자(예: market_state G3)가 재산출/재fetch 없이 읽는다.
        z 는 record **전** 산출값(lookahead 0). div/z None·비유한 → 해당 심볼 캐시 **무효화**
        (Codex S2: 실패 스캔에서 이전 값이 stale 로 남아 G3 오염되는 것 방지 — 미관측=폴백)."""
        with _LOCK:
            if div is None or z is None or not (math.isfinite(div) and math.isfinite(z)):
                self._last_signed.pop(symbol, None)
                return
            self._last_signed[symbol] = (float(div), float(z))

    def last_signed(self, symbol: str) -> Optional[Tuple[float, float]]:
        """가장 최근 set_last_signed (div, z). 미관측 → None(소비자 폴백)."""
        with _LOCK:
            return self._last_signed.get(symbol)

    def flush(self) -> bool:
        """dirty 면 atomic 영속. 변경 없으면 no-op. 반환=기록 여부."""
        with _LOCK:
            if not self._dirty:
                return False
            snapshot = {s: list(d) for s, d in self._hist.items()}
            self._dirty = False
            self._since_flush = 0
        try:
            from engine.infra.common.atomic_io import atomic_write_json  # R1-4 SSOT (ensure_ascii=True 보존)
            atomic_write_json(self._path, snapshot, indent=None, ensure_ascii=True)
            return True
        except OSError:
            with _LOCK:
                self._dirty = True  # 다음 flush 재시도
            return False


_default_provider: Optional[DivergenceBaselineProvider] = None


def get_default_provider() -> DivergenceBaselineProvider:
    """프로세스 전역 싱글톤. 첫 호출 시 생성(디스크 load), 이후 재사용."""
    global _default_provider
    with _LOCK:
        if _default_provider is None:
            try:
                _af = max(1, int(os.environ.get("CRYPTO_DIVERGENCE_BASELINE_AUTOFLUSH", "10")))
            except (TypeError, ValueError):
                _af = 10
            # 싱글톤은 autoflush(record 10건마다 영속) → 별도 flush 훅 불필요. 재시작 누적 보존.
            _default_provider = DivergenceBaselineProvider(autoflush_every=_af)
        return _default_provider


def reset_default_provider() -> None:
    """테스트용 — 싱글톤 재생성 강제."""
    global _default_provider
    with _LOCK:
        _default_provider = None


# A2: spot-perp CVD 괴리 전용 baseline(LSR 괴리와 분리 — 다른 metric·다른 분포).
_cvd_provider: Optional[DivergenceBaselineProvider] = None


def get_cvd_provider() -> DivergenceBaselineProvider:
    """spot-perp CVD 괴리 rolling baseline 싱글톤(positioning 과 별도 파일·분포)."""
    global _cvd_provider
    with _LOCK:
        if _cvd_provider is None:
            path = os.environ.get(
                "CRYPTO_CVD_BASELINE_PATH",
                str(PROJECT_ROOT / "data" / "cvd_divergence_baseline.json"),
            )
            try:
                _af = max(1, int(os.environ.get("CRYPTO_DIVERGENCE_BASELINE_AUTOFLUSH", "10")))
            except (TypeError, ValueError):
                _af = 10
            _cvd_provider = DivergenceBaselineProvider(path=path, autoflush_every=_af)
        return _cvd_provider


def reset_cvd_provider() -> None:
    global _cvd_provider
    with _LOCK:
        _cvd_provider = None


__all__ = [
    "DivergenceBaselineProvider", "get_default_provider", "reset_default_provider",
    "get_cvd_provider", "reset_cvd_provider",
]
