"""진입 발주 EV/p_win/Kelly 사이징 관측 저널 (2026-07-19 — 대시보드 EV 패널 소스).

executor._compute_size_mult 이 fire 시점에 계산하는 사이징 인자(rr·p̂·kelly_pct·size_mult·ev)는
어떤 파일에도 안 남는 transient 다. 이 모듈은 그 값을 `data/state/entry_sizing.jsonl`(Settings SSOT)에
**fail-soft append** 한다 — `record_entry_sizing` 은 어떤 예외도 호출부(진입 발주)로 전파하지 않으며,
사이징 계산·발주 제어흐름과 완전 무관한 **순수 관측**이다(실거래 차단·kill_switch 불변).

상한 롤오버(`_MAX_LINES`)로 무한 증가를 봉합한다. 소비 = crypto_dashboard_state.build_ev_panel(read-only tail).
append 패턴은 TradeJournal.append_event(thread-lock·mkdir·iso_now_kst)와 동형.
"""

from __future__ import annotations

import json
import threading
from typing import Any, Dict

from config.settings import Settings
from trade.infra.common.time_utils import iso_now_kst

_LOCK = threading.Lock()
_MAX_LINES = 2000          # 유지 상한(대시보드는 tail N 만 소비)
_PRUNE_TRIGGER = 2500      # 이 줄 수 초과 시에만 재작성(steady-state 매 append 재작성 방지)
_PATH = Settings.entry_sizing_path


def record_entry_sizing(payload: Dict[str, Any]) -> None:
    """진입 사이징 trace 한 건을 append. **절대 raise 안 함**(관측 실패는 진입에 무영향).

    payload = {decision_id, symbol, side, engine, rr, p_hat, kelly_pct, size_mult, ev}.
    ts 미포함 시 iso_now_kst 로 채운다.
    """
    try:
        rec = dict(payload)
        rec.setdefault("ts", iso_now_kst())
        with _LOCK:
            _PATH.parent.mkdir(parents=True, exist_ok=True)
            with _PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
            _prune_locked()
    except Exception:  # noqa: BLE001 — 관측 영속 실패는 호출부(진입 발주)에 절대 전파 금지
        pass


def _prune_locked() -> None:
    """_PRUNE_TRIGGER 초과 시 최신 _MAX_LINES 만 유지(atomic replace). _LOCK 보유 상태 전제."""
    try:
        lines = _PATH.read_text(encoding="utf-8", errors="ignore").splitlines()
        if len(lines) <= _PRUNE_TRIGGER:
            return
        keep = [ln for ln in lines[-_MAX_LINES:] if ln.strip()]
        tmp = _PATH.with_suffix(_PATH.suffix + ".tmp")
        tmp.write_text("\n".join(keep) + "\n", encoding="utf-8")
        tmp.replace(_PATH)
    except Exception:  # noqa: BLE001 — 프루닝 실패는 무해(다음 append 재시도)
        pass
