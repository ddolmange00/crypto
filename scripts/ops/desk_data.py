"""CryptoTrader 앱 데이터 어댑터 — 관찰·마켓 브리핑·성과 시리즈 (2026-08-01).

대표님 확정 스펙의 데이터층:
* 관찰(`observe_payload`) — 봇이 실제 참고하는 관측(스냅샷 직독: 지지/저항/매물대·TF별 수급·
  regime·판정 근거)을 **한글 번역**해 내보내고, 실시간 시세·펀딩·OI는 Binance **공개** GET으로 보강.
* 마켓(`markets_payload`) — 미장 지수(야후 공개)·크립토 6심볼 24h·경제 캘린더(로컬 무키 일정)·
  최근 뉴스(CoinDesk RSS) — 헤지펀드급 브리핑의 재료. 섹션별 fail-soft(실패 = 그 섹션만 미확인).
* 성과 시리즈(`perf_series`) — 구 대시보드 차트 4종의 데이터(daily/mtm/growth)를 경량 추출.

원칙: 판독 실패 = 미확인(None)이지 0/False 위장 금지 · 외부 GET은 전부 공개·무키·무서명
(주문 capability 0) · 영어 식별자는 표시층에 노출하지 않는다(번역 사전이 이 모듈의 SSOT).
"""
from __future__ import annotations

import json
import re
import math
import sqlite3
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "00_auto_trade" / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "00_auto_trade" / "src"))

_SNAPSHOT_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "observation_snapshots.sqlite3"

# 공개 마켓데이터 호스트는 하드코딩하지 않는다 — allowlist SSOT(infra/endpoints.py)에서 파생.
from auto_trade.infra.endpoints import PublicMarketDataEndpoint

_PUBLIC_REST = PublicMarketDataEndpoint.binance_usdm().rest_base_url

# 구조/단기 레벨 구분 = 봇 SSOT의 거울(levels/query.py STRUCTURAL_MIN_TIMEFRAME=H1).
# 저TF(3m/5m/15m) 프로파일의 최소 분해능은 수수료 왕복 바닥(0.303%) 안쪽이라 봇 관리층이
# '구조'로 읽지 않는다 — 표시도 같은 잣대로 나눠야 화면이 봇의 사고를 거울한다.
from auto_trade.levels.query import STRUCTURAL_MIN_TIMEFRAME, timeframe_rank_seconds
from auto_trade.observe.models import Timeframe

_STRUCTURAL_FLOOR_S = timeframe_rank_seconds(STRUCTURAL_MIN_TIMEFRAME)


def _tf_seconds(tf) -> int | None:
    try:
        return timeframe_rank_seconds(Timeframe(str(tf)))
    except Exception:
        return None


SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT")

# ── 한글 번역 사전 (영어 변수명을 표시층에 내보내지 않는다 — 대표님 지시) ──────────
LEVEL_KIND_KR = {
    "vpvr_hvn": "매물대 (고밀집)",
    "vpvr_poc": "매물대 중심 (POC)",
    "vpvr_lvn": "매물대 공백 (LVN)",
    "naked_poc": "미방문 POC",
    "swing": "스윙 고/저점",
    "session": "세션 레벨",
    "round": "라운드 넘버",
    "avwap": "기준 VWAP",
    "projected_liquidation": "청산 예상선",
}
REGIME_KR = {"trend": "추세", "range": "횡보", "transition": "전환 구간", "unknown": "판정 불가"}
HEALTH_KR = {"healthy": "정상", "partial": "부분 결측", "unusable": "사용 불가"}
QUALITY_KR = {"valid": "정상", "degraded": "저하", "unusable": "사용 불가"}
OVERLAY_KR = {
    "vol_shock": "변동성 충격",
    "liquidity_drought": "유동성 고갈",
    "liquidation_cascade": "청산 연쇄",
    "derivative_dislocation": "파생 왜곡(펀딩 극단)",
    "contagion": "전이 리스크",
    "event_window": "이벤트 창",
    "data_degraded": "데이터 저하",
    "exchange_degraded": "거래소 저하",
}
TF_ORDER = ("1m", "3m", "5m", "15m", "1h", "4h")

SYMBOL_INFO = {
    "BTCUSDT": ("비트코인", "최초의 암호화폐이자 시장의 기축 — 전체 시장 방향을 이끄는 대장. 반감기 공급 일정과 기관 수급(ETF)이 중장기 동력."),
    "ETHUSDT": ("이더리움", "스마트컨트랙트 플랫폼 1위. 디파이·스테이블코인·L2 생태계의 기반이라 온체인 활동과 동행."),
    "SOLUSDT": ("솔라나", "고속·저비용 L1. 밈코인·신규 리테일 유입의 중심지라 위험선호 국면에서 베타가 큼."),
    "XRPUSDT": ("리플", "국경 간 송금 특화. 규제 뉴스(SEC)와 결제 채택 소식에 이벤트성 급등락이 잦음."),
    "BNBUSDT": ("바이낸스코인", "바이낸스 거래소 유틸리티 토큰. 거래소 실적·소각 일정과 연동, 상대적으로 저변동."),
    "DOGEUSDT": ("도지코인", "대표 밈코인. 펀더멘털보다 심리·유명인 발언에 반응 — 순수 위험선호 지표에 가까움."),
}

# 관리 상황 27종 (manage/models.py Situation — 2026-08-01 실값 추출)
SITUATION_KR = {
    "liquidation_imminent": "청산 임박",
    "exchange_degraded_with_position": "거래소 저하(포지션 보유 중)",
    "protection_debt": "보호주문 미배치",
    "kill_exit_required": "KILL 청산 필요",
    "structural_invalidation": "구조 무효화",
    "thesis_disqualifier_fired": "논지 결격 발화",
    "scenario_expired": "시나리오 만료",
    "adverse_liquidity_shift": "유동성 악화",
    "reversal_evidence": "반전 증거",
    "tp1_reached": "1차 목표 도달",
    "signal_decay": "신호 소멸",
    "profit_barrier_rejection": "이익권 저항 거부",
    "breakeven_earned": "본절 확보",
    "exhaustion_giveback": "이익 반납(소진)",
    "time_budget_exhausted": "시간 예산 소진",
    "trend_alive": "추세 유효",
    "healthy_pullback": "건강한 눌림",
    "event_window_approaching": "이벤트 임박",
    "regime_transition": "레짐 전환",
    "planned_ladder_ready": "계획 분할 준비",
    "pyramid_proof_ready": "불타기 조건 충족",
    "secondary_signal_supports": "보조 신호 지지",
    "no_material_change": "특이사항 없음",
    "scale_in_invalidated": "2차 진입 무효화",
    "macro_favorable_hold": "매크로 우호 유지",
    "target_zone_reached": "목표 구간 도달",
    "invalidation_zone_approached": "무효화선 접근",
}
ACTION_KR = {
    "full_exit": "전량 청산",
    "exit_only": "청산만(반대 진입 금지)",
    "protect_or_exit": "보호 또는 청산",
    "rearm_protection": "보호주문 재배치",
    "partial_exit": "부분 청산",
    "cancel_resting": "대기 주문 취소",
    "tighten_stop": "손절 타이트닝",
    "hold": "보유 유지",
    "add_partial": "부분 추가 진입",
}
GATE_REASON_KR = {
    "kill_entries": "KILL 스위치 활성",
    "drawdown_limit": "낙폭 한도",
    "daily_loss_limit": "일일 손실 한도",
    "symbol_not_allowed": "비허용 심볼",
    "symbol_position_exists": "동일 심볼 포지션 보유",
    "liquidation_buffer_unavailable": "증거금·청산버퍼 부족",
    "risk_capacity_exhausted": "리스크 예산 소진",
    "correlation_cluster_unknown": "상관 클러스터 미등록",
    "protection_debt": "보호주문 미배치",
    "edge_not_selectable": "기대값 미달",
    "edge_not_selectable_after_current_cost": "비용 반영 후 기대값 미달",
    "entry_cost_over_fee_floor": "진입 비용이 수수료 하한 초과",
    "target_reward_under_fee_floor": "목표 보상이 수수료 하한 미만",
    "execution_not_feasible": "집행 불가(호가 여건)",
    "venue_bracket_unusable": "거래소 한도 정보 불가",
    "notional_policy_unusable": "명목가 정책 불가",
    "portfolio_snapshot_stale": "포트폴리오 상태 낡음",
    "portfolio_snapshot_from_future": "포트폴리오 시계 역전",
    "intent_stale": "진입 의도 만료",
    "intent_already_reserved": "이미 예약된 의도",
    "intent_payload_digest_mismatch": "의도 내용 불일치",
    "edge_cell_key_mismatch": "기대값 셀 불일치",
    "edge_style_mismatch": "기대값 스타일 불일치",
    "edge_capacity_unavailable": "기대값·용량 정보 없음",
    "risk_style_unconfigured": "스타일 리스크 미설정",
}
EXIT_REASON_KR = {
    "reduce": "부분 청산",
    "protect": "보호주문 체결 (SL/TP)",
    "flatten": "전량 청산",
    "close": "청산",
    "enter": "진입",
    "add": "추가 진입",
}
# shadow_account_fills.action 실값 사전 (2026-08-04 실측: entry/add/reduce/protect —
# 'enter'는 원장에 없다. EXIT_REASON_KR 는 청산 사유 사전이라 진입 계열이 빠져 있었다.)
_FILL_ACTION_KR = {
    "entry": "진입",
    "add": "추가 진입",
    "reduce": "부분 청산",
    "protect": "보호주문 체결 (SL/TP)",
}
DECISION_VERDICT_KR = {
    "allow": "승인",
    "deny": "거절",
    "accepted": "채택",
    "suppressed": "억제됨",
    # 관리 저널 reason 실값 (grok T2: 'hold' 미번역으로 영문 잔존)
    "hold": "홀드(관망)",
}


def gate_reasons_kr(raw) -> str:
    """게이트 사유(JSON 배열 문자열 or 리스트) → 한글 나열."""
    try:
        items = json.loads(raw) if isinstance(raw, str) else list(raw or [])
    except Exception:
        return str(raw)
    return " · ".join(GATE_REASON_KR.get(x, x) for x in items)


_EVIDENCE_KR = (
    ("vol_shock off", "변동성 충격 꺼짐"),
    ("vol_shock on", "변동성 충격 켜짐"),
    ("derivative_dislocation", "펀딩 왜곡 점검"),
    ("event_window=none", "예정 이벤트 창 없음"),
    ("event_window=pre", "이벤트 임박(사전 창)"),
    ("event_window=post", "이벤트 직후(사후 창)"),
    ("liquidation_cascade=quiet", "청산 연쇄 조용함"),
    ("liquidation_cascade", "청산 연쇄 점검"),
    ("regime=trend", "레짐 판정: 추세"),
    ("regime=range", "레짐 판정: 횡보"),
    ("regime=transition", "레짐 판정: 전환 구간"),
)

_CACHE: dict = {}
_CACHE_REASONS: dict = {}
# ThreadingHTTPServer 아래에서 이 모듈의 캐시가 무락으로 공유되던 것을 봉합(T2 검수
# 2026-08-04): producer 스탬피드(동시 공개 GET·sqlite 다중 오픈) 방지 + 사유 보존.
_CACHE_LOCK = threading.RLock()


def _cached(key: str, ttl: float, producer):
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and time.monotonic() - hit[0] < ttl:
            return hit[1]
        try:
            value = producer()
            _CACHE_REASONS.pop(key, None)
        except Exception as exc:
            # 실패를 '빈 값'으로만 위장하지 않는다 — 사유는 _CACHE_REASONS 로 보존
            # (방향 패널의 _cached_or_failure 와 동일 정신, 전 표면 공통화).
            value = None
            _CACHE_REASONS[key] = f"{type(exc).__name__}: {exc}"
        _CACHE[key] = (time.monotonic(), value)
        return value


def _cached_reason(key: str) -> str | None:
    """key 의 마지막 producer 실패 사유(성공/미실행 시 None)."""
    return _CACHE_REASONS.get(key)


class _CollectFailure:
    """수집 실패 sentinel — 사유(예외명)를 캐시에 실어 '실패'를 '빈 값'으로 위장하지 않는다."""

    __slots__ = ("reason",)

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __repr__(self) -> str:  # 로그·디버깅 표기
        return f"_CollectFailure({self.reason!r})"


class _FeedUnavailable(RuntimeError):
    """캐시에 남은 수집 실패의 재발생 — 원인 예외명을 ``reason`` 으로 그대로 전달한다."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _failure_reason(exc: BaseException) -> str:
    """표면에 적을 실패 사유 — 캐시 재발생은 원인 예외명, 그 외는 예외 클래스명."""
    return exc.reason if isinstance(exc, _FeedUnavailable) else type(exc).__name__


_FAILURE_TTL = 60.0  # 실패는 짧게 잡는다 — 일시 장애가 성공 TTL 만큼 화면을 죽이지 않게


def _cached_or_failure(key: str, producer, *, ttl: float, failure_ttl: float = _FAILURE_TTL):
    """``_cached`` 의 실패-표면화 변종 (2026-08-03 침묵 폴백 봉합).

    ``_cached`` 는 producer 예외를 삼켜 ``None`` 을 성공값과 같은 TTL 로 캐시한다 — 호출부의
    try/except 가 영원히 발화하지 않아 실패가 '조용한 빈 값'이 됐다. 이 변종은 실패를
    ``_CollectFailure(예외명)`` 로 짧게 캐시해 돌려주므로 호출부가 사유를 화면에 적을 수 있다.
    (``_cached`` 자체의 시그니처·거동은 다른 호출자 때문에 건드리지 않는다.)
    """
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit is not None:
        age, value = now - hit[0], hit[1]
        if age < (failure_ttl if isinstance(value, _CollectFailure) else ttl):
            return value
    try:
        value = producer()
    except Exception as exc:
        # 중첩 캐시(예: klines)에서 올라온 실패는 원인 예외명을 잃지 않는다.
        value = _CollectFailure(_failure_reason(exc))
    _CACHE[key] = (now, value)
    return value


def _get_json(url: str, timeout: float = 6.0):
    request = urllib.request.Request(url, headers={"User-Agent": "CryptoTraderDesk/1"})
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ── 관찰 페이지 ──────────────────────────────────────────────────────────────

def _latest_snapshot(symbol: str) -> dict | None:
    if not _SNAPSHOT_DB.exists():
        return None
    conn = sqlite3.connect(f"file:{_SNAPSHOT_DB}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT * FROM observation_snapshots WHERE symbol = ? ORDER BY seq DESC LIMIT 1",
            (symbol,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _levels_kr(levels: dict, mark: float | None) -> dict:
    """레벨 → 표시행. 핵심 = ``structural`` 플래그(봇과 같은 H1+ 잣대 — TF 판독 불가는
    비구조로 fail-closed). 대표님 실지적(2026-08-01): 3m 매물대가 15m 차트에 '저항 100%'로
    떠서 근거 없는 선처럼 보였다 — 원인은 봇이 아니라 무필터 표시였다."""
    def rows(items, role, limit):
        out = []
        for item in (items or []):
            price = item.get("price")
            distance = None
            if isinstance(price, (int, float)) and isinstance(mark, (int, float)) and mark:
                distance = (price - mark) / mark * 100.0
            seconds = _tf_seconds(item.get("timeframe"))
            out.append({
                "price": price,
                "kind": LEVEL_KIND_KR.get(item.get("kind"), item.get("kind")),
                "strength": item.get("strength"),
                "timeframe": item.get("timeframe"),
                "tf_seconds": seconds,
                "structural": bool(seconds is not None and seconds >= _STRUCTURAL_FLOOR_S),
                "role": role,
                "distance_pct": round(distance, 3) if distance is not None else None,
            })
        out.sort(key=lambda r: abs(r["distance_pct"]) if r["distance_pct"] is not None else 999.0)
        return out[:limit]

    return {
        "supports": rows(levels.get("supports"), "support", 10),
        "resistances": rows(levels.get("resistances"), "resistance", 10),
        "nodes": rows(levels.get("nodes"), "node", 8),
        "abstained": levels.get("structure_abstained_timeframes") or [],
    }


def _evidence_kr(raw: str | None) -> list[str]:
    try:
        items = json.loads(raw or "[]")
    except Exception:
        return []
    lines = []
    for sentence in items:
        text = str(sentence)
        # 미구현 오버레이 축(coverage=unimplemented) — 영어 원문 대신 한글 상태 문장으로.
        if "coverage=unimplemented" in text:
            axis = text.split(" ", 1)[0].split("=", 1)[0]
            axis_kr = OVERLAY_KR.get(axis, axis)
            lines.append(f"{axis_kr} — 이 축은 관측 미구현(봇이 아직 보지 않음)")
            continue
        translated = None
        for prefix, kr in _EVIDENCE_KR:
            if text.startswith(prefix):
                translated = kr
                break
        detail = text.split(" ", 1)[1] if " " in text else ""
        lines.append(f"{translated or text}" + (f" — {detail}" if translated and detail else ""))
    return lines


def _bar_flow_kr(raw: str | None) -> list[dict]:
    try:
        flow = json.loads(raw or "{}")
    except Exception:
        return []
    rows = []
    for tf in TF_ORDER:
        cell = flow.get(tf)
        if not isinstance(cell, dict):
            continue
        rows.append({
            "tf": tf,
            "delta_ratio": cell.get("delta_ratio"),      # 순매수 비율(체결 델타/거래량)
            "delta_z": cell.get("delta_z"),              # 델타 z-점수(평소 대비 강도)
            "cvd_slope": cell.get("cvd_slope"),          # 누적 델타(CVD) 기울기
            "divergence": cell.get("divergence"),        # 가격-델타 괴리
        })
    return rows


def observe_payload(symbol: str) -> dict:
    symbol = symbol if symbol in SYMBOLS else "BTCUSDT"
    name, description = SYMBOL_INFO[symbol]

    snapshot = _latest_snapshot(symbol)
    observed: dict = {"available": False}
    if snapshot:
        age_min = None
        try:
            age_min = round((time.time() - float(snapshot["observed_at"])) / 60.0, 1)
        except Exception:
            pass
        levels = {}
        try:
            levels = json.loads(snapshot.get("levels_json") or "{}") or {}
        except Exception:
            levels = {}
        mark = levels.get("mark_price") or snapshot.get("mark_price")
        observed = {
            "available": True,
            "age_min": age_min,
            "mark_price": snapshot.get("mark_price"),
            "regime": REGIME_KR.get(snapshot.get("regime"), snapshot.get("regime")),
            "health": HEALTH_KR.get(snapshot.get("data_health"), snapshot.get("data_health")),
            "level_quality": QUALITY_KR.get(snapshot.get("level_book_quality"), snapshot.get("level_book_quality")),
            "overlays": [OVERLAY_KR.get(o, o) for o in (snapshot.get("overlays") or "").split(",") if o],
            "levels": _levels_kr(levels, mark),
            "bar_flow": _bar_flow_kr(snapshot.get("bar_flow_json")),
            "evidence": _evidence_kr(snapshot.get("condition_evidence")),
        }

    def _live():
        ticker = _get_json(f"{_PUBLIC_REST}/fapi/v1/ticker/24hr?symbol={symbol}")
        premium = _get_json(f"{_PUBLIC_REST}/fapi/v1/premiumIndex?symbol={symbol}")
        oi = _get_json(f"{_PUBLIC_REST}/fapi/v1/openInterest?symbol={symbol}")
        return {
            "last": float(ticker["lastPrice"]),
            "change_pct": float(ticker["priceChangePercent"]),
            "high": float(ticker["highPrice"]),
            "low": float(ticker["lowPrice"]),
            "volume_quote": float(ticker["quoteVolume"]),
            "funding_rate": float(premium["lastFundingRate"]),
            "next_funding_at": int(premium["nextFundingTime"]),
            "open_interest": float(oi["openInterest"]),
        }

    live = _cached(f"live:{symbol}", 10.0, _live)
    return {
        "symbol": symbol,
        "name": name,
        "description": description,
        "live": live or {"available": False},
        "observed": observed,
        "tradingview": f"BINANCE:{symbol}.P",
    }


# ── 마켓 브리핑 (미장·크립토·캘린더·뉴스) ─────────────────────────────────────

_YAHOO = (
    ("^GSPC", "S&P 500"),
    ("^IXIC", "나스닥"),
    ("^DJI", "다우존스"),
    ("DX-Y.NYB", "달러인덱스"),
    ("^TNX", "미 10년물 금리"),
    ("^VIX", "VIX (공포지수)"),
)


def _yahoo_quote(ticker: str):
    """야후 일봉에서 '직전 세션 대비 변화율'을 경우 전수로 판정한다 (2026-08-01 대표님 지시:
    "제대로 모든 경우 따져" — 하드코딩 closes[-2]는 '마지막 봉=현재 세션' 가정이라 기각).

    판정 축 = 세션 동일성: 마지막 일봉의 날짜(거래소 tz)와 마지막 체결(regularMarketTime)의
    날짜를 비교한다. 케이스 전수:
      A 장중            : 마지막 봉=진행중 오늘 봉(같은 날짜) → prev=직전 봉.
      B 장마감 직후     : 마지막 봉=오늘 완결 봉(같은 날짜)   → prev=직전 봉(오늘 세션 변화율 유지).
      C 주말/야간       : 마지막 봉=금요일, 마지막 체결도 금요일(같은 날짜) → prev=목요일 봉
                          = '마지막 세션(금)의 변화율'을 표시 — 관례와 일치.
      D 장전(개장 전)   : 마지막 체결=어제 → C와 동일 구조.
      E 개장 직후 lag   : 체결은 오늘인데 오늘 봉이 아직 안 붙음(날짜 어긋남) → prev=마지막 봉
                          (=어제 종가). 고정 closes[-2]는 여기서 '그저께 대비'로 틀렸다.
      F 휴장일          : 봉 자체가 없어 날짜 비교로 자연 처리(달력이 아니라 세션 기준).
      G 데이터 부족/불명 : 변화율 None(미확인) — 부풀린 값(5d 기준 chartPreviousClose)으로
                          위장하지 않는다(§3-N).
    반환: market_open(정규 세션 내 여부 — currentTradingPeriod.regular 실측 판정, 불명=None)과
    session_day(변화율이 어느 세션의 것인지)를 함께 내 표시층이 '장마감·선물 병기'를 결정한다.
    """
    data = _get_json(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(ticker)}"
        "?interval=1d&range=5d"
    )
    result = data["chart"]["result"][0]
    meta = result["meta"]
    price = meta.get("regularMarketPrice")
    offset = meta.get("gmtoffset") or 0

    raw_closes = (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    stamps = result.get("timestamp") or []
    pairs = [
        (t, c) for t, c in zip(stamps, raw_closes)
        if isinstance(t, (int, float)) and isinstance(c, (int, float))
    ]

    def _day(epoch):
        return datetime.fromtimestamp(epoch + offset, tz=timezone.utc).date()

    last_trade = meta.get("regularMarketTime")
    prev = None
    session_day = None
    if pairs and isinstance(last_trade, (int, float)):
        bar_day = _day(pairs[-1][0])
        trade_day = _day(last_trade)
        session_day = trade_day.isoformat()
        if bar_day == trade_day:            # A/B/C/D — 마지막 봉이 곧 마지막 세션
            prev = pairs[-2][1] if len(pairs) >= 2 else None
        elif bar_day < trade_day:           # E — 새 세션 체결은 시작됐는데 봉이 아직 안 붙음
            prev = pairs[-1][1]

    change = None
    if isinstance(price, (int, float)) and isinstance(prev, (int, float)) and prev:
        change = (price - prev) / prev * 100.0

    market_open = None
    regular = ((meta.get("currentTradingPeriod") or {}).get("regular") or {})
    if isinstance(regular.get("start"), (int, float)) and isinstance(regular.get("end"), (int, float)):
        market_open = regular["start"] <= time.time() < regular["end"]

    return {
        "price": price,
        "change_pct": round(change, 2) if change is not None else None,
        "session_day": session_day,
        "market_open": market_open,
    }


# 장마감 이후엔 현물 지수가 멈추므로 방향은 지수 선물이 이어 말한다(대표님 2026-08-01:
# "장마감 이후 변화는 밑에 작게 선물 변화 적어주면 될거같다"). 선물은 세션이 거의 연속이라
# 같은 산식(직전 세션 대비)이 그대로 유효하다.
_FUTURES = {"^GSPC": "ES=F", "^IXIC": "NQ=F", "^DJI": "YM=F"}


def _us_indices():
    rows = []
    for ticker, kr in _YAHOO:
        try:
            quote = _yahoo_quote(ticker)
        except Exception:
            quote = {"price": None, "change_pct": None, "session_day": None, "market_open": None}
        # is_equity = 미장 배너 판정 대상(주식 지수 3종). DXY는 야후가 24h 창(04:00~익일
        # 03:59 UTC)을 regular로 정의해 주말에도 market_open=True — 실측 2026-08-01. 그 값
        # 자체는 참이지만 '미국 주식시장 장중' 판정에 섞으면 배너가 오판한다.
        row = {"name": kr, "is_equity": ticker in _FUTURES, **quote}
        # 정규장 밖(또는 판정 불명)이면 선물 병기 — 장중엔 현물이 실시간이라 불필요.
        if ticker in _FUTURES and quote.get("market_open") is not True:
            try:
                fut = _yahoo_quote(_FUTURES[ticker])
                if fut.get("price") is not None:
                    row["futures"] = {"price": fut["price"], "change_pct": fut["change_pct"]}
            except Exception:
                pass
        rows.append(row)
    return rows if any(r["price"] is not None for r in rows) else None


def _crypto_board():
    rows = []
    for symbol in SYMBOLS:
        try:
            t = _get_json(f"{_PUBLIC_REST}/fapi/v1/ticker/24hr?symbol={symbol}")
            rows.append({
                "symbol": symbol.replace("USDT", ""),
                "last": float(t["lastPrice"]),
                "change_pct": float(t["priceChangePercent"]),
                "volume_quote": float(t["quoteVolume"]),
            })
        except Exception:
            rows.append({"symbol": symbol.replace("USDT", ""), "last": None, "change_pct": None, "volume_quote": None})
    return rows if any(r["last"] is not None for r in rows) else None


def _btc_dominance():
    data = _get_json("https://api.coingecko.com/api/v3/global", timeout=8.0)
    market = data["data"]
    return {
        "btc_dominance": round(float(market["market_cap_percentage"]["btc"]), 1),
        "total_mcap_change_24h": round(float(market["market_cap_change_percentage_24h_usd"]), 2),
    }


# 지표 해설 사전 (대표님 2026-08-01: "예상치나 어떻게 나와야 좋은건지, 이 지표가 뭔지 설명").
# 컨센서스(예상치) 실수치는 무키 공개 소스가 없어 싣지 않는다 — 지어내는 대신 '읽는 법'을 준다(§3-A).
CALENDAR_GUIDE = {
    "fomc": {
        "name": "FOMC 성명 (연준 금리 결정)",
        "what": "미국 중앙은행이 기준금리와 정책 방향을 발표합니다. 성명서 문구와 파월 기자회견이 시장 유동성 기대를 통째로 움직입니다.",
        "good": "금리 인하 또는 비둘기(완화적) 발언 = 위험자산·크립토에 호재. 동결이어도 '인하 임박' 신호면 호재.",
        "bad": "금리 인상 또는 매파(긴축적) 발언·인하 지연 시사 = 크립토에 악재.",
        "note": "발표 직후 30분~1시간 변동성 극대 — 봇 이벤트 창(event_window)이 이 시간대를 감지합니다.",
    },
    "cpi": {
        "name": "미국 CPI (소비자물가)",
        "what": "미국 인플레이션의 대표 지표. 연준 금리 경로를 결정하는 1순위 입력이라 발표 순간 전 자산이 반응합니다.",
        "good": "예상보다 낮게(인플레 둔화) = 금리 인하 기대 상승 = 크립토에 호재.",
        "bad": "예상보다 높게(인플레 재점화) = 긴축 장기화 우려 = 크립토에 악재.",
        "note": "헤드라인보다 근원(Core) CPI가 더 중요하게 읽힙니다. 컨센서스 수치는 무키 공개 소스가 없어 미제공 — 발표 직후 '예상 대비 방향'이 가격을 움직입니다.",
    },
    "nfp": {
        "name": "미국 고용보고서 (NFP)",
        "what": "비농업 신규 고용·실업률·임금 상승률. 미국 경기 체력의 월간 성적표입니다.",
        "good": "완만한 둔화(연착륙 + 금리 인하 여지) = 크립토에 대체로 호재. 단 급락(침체 신호)은 오히려 위험회피로 악재.",
        "bad": "너무 뜨거움(임금·고용 서프라이즈) = 긴축 유지 우려로 악재. 너무 차가움(침체) = 위험자산 전반 투매.",
        "note": "'적당히 나쁜 게 호재'인 골디락스 해석이 자주 나옵니다 — 방향이 비선형이라 발표 직후 첫 반응에 낚이기 쉬운 지표.",
    },
}


def _calendar():
    """월 네비게이션용 전체 일정(로컬 무키 SSOT = observe/macro_calendar). 이번 달 1일 이후
    전부를 내보내 UI가 ◀▶로 월을 넘긴다(구식: upcoming 5개만 → 다음 달이 빈 달력으로 보이던 것)."""
    from auto_trade.observe.macro_calendar import all_events

    kr = {"fomc": "FOMC 성명", "cpi": "미국 CPI", "nfp": "미국 고용보고서(NFP)"}
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = [
        {
            "label": kr.get(e.kind.value, e.label),
            "kind": e.kind.value,
            "at_utc": e.scheduled_at.isoformat(),
            "d_days": round((e.scheduled_at - now).total_seconds() / 86400.0, 1),
        }
        for e in all_events()
        if e.scheduled_at >= month_start
    ]
    return rows or None


_NEWS_FEEDS = (
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
)


def _news():
    for source, url in _NEWS_FEEDS:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 CryptoTraderDesk/1"})
            with urllib.request.urlopen(request, timeout=8.0) as resp:
                root = ET.fromstring(resp.read())
            items = []
            for item in root.iter("item"):
                title = (item.findtext("title") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                link = (item.findtext("link") or "").strip()
                if title:
                    items.append({"title": title, "published": pub[:16], "link": link, "source": source})
                if len(items) >= 6:
                    break
            if items:
                return items
        except Exception:
            continue
    return None


def markets_payload() -> dict:
    """헤지펀드 브리핑 재료 — 섹션별 fail-soft, 실패 섹션은 None(미확인) + 사유 병기.

    ``section_failures`` (T2 검수 2026-08-04): 실패 섹션의 producer 예외 사유를 실어
    '외부 API 오류'와 '데이터 원래 없음'을 UI 가 구분할 수 있게 한다.
    """
    payload = {
        "us_indices": _cached("us_indices", 120.0, _us_indices),
        "crypto": _cached("crypto_board", 30.0, _crypto_board),
        "global": _cached("btc_dominance", 300.0, _btc_dominance),
        "calendar": _cached("macro_calendar", 3600.0, _calendar),
        "calendar_guide": CALENDAR_GUIDE,
        "news": _cached("news", 300.0, _news),
        "as_of": datetime.now(timezone.utc).isoformat(),
    }
    failures = {
        section: reason
        for section, key in (
            ("us_indices", "us_indices"),
            ("crypto", "crypto_board"),
            ("global", "btc_dominance"),
            ("calendar", "macro_calendar"),
            ("news", "news"),
        )
        if payload[section] is None and (reason := _cached_reason(key))
    }
    if failures:
        payload["section_failures"] = failures
    return payload


# ── 데스크 브리핑 서사 (대표님 2026-08-01: "시장 분위기·크립토 분위기·BTC 유력 시나리오
#    브리핑 — 진짜 헤지펀드급으로") — 룰 기반 한국어 조립. 모든 수치는 공개 시세/봇 원장
#    인용이고, 해석 어휘는 교과서적 관계 서술(위험선호/우호적/부담)로 한정한다(§3-N).

def desk_view(reader) -> dict:
    m = markets_payload()
    us = m.get("us_indices") or []
    market: list[str] = []

    eq = [r for r in us if r.get("is_equity") and isinstance(r.get("change_pct"), (int, float))]
    if eq:
        avg = sum(r["change_pct"] for r in eq) / len(eq)
        tone = "위험선호" if avg > 0.3 else ("위험회피" if avg < -0.3 else "혼조")
        names = " · ".join(f"{r['name']} {r['change_pct']:+.2f}%" for r in eq)
        session = "" if any(r.get("market_open") is True for r in eq) else "(마지막 세션 기준) "
        market.append(f"미국 증시는 {session}{tone} — {names}.")
        futs = [(r["name"], r["futures"]) for r in us if r.get("futures") and r["futures"].get("change_pct") is not None]
        if futs:
            fparts = " · ".join(f"{n.split()[0]} 선물 {f['change_pct']:+.2f}%" for n, f in futs)
            market.append(f"장외 지수 선물은 {fparts} — 다음 세션 갭 방향의 힌트입니다.")

    vix = next((r for r in us if "VIX" in (r.get("name") or "")), None)
    if vix and isinstance(vix.get("price"), (int, float)):
        level = "낮은 수준(안도 국면)" if vix["price"] < 16 else ("보통 수준" if vix["price"] < 22 else "높은 수준(공포 국면)")
        chg = f"({vix['change_pct']:+.2f}%)" if isinstance(vix.get("change_pct"), (int, float)) else ""
        market.append(f"VIX {vix['price']:.2f}{chg} — 변동성 기대는 {level}입니다.")
    dxy = next((r for r in us if "달러" in (r.get("name") or "")), None)
    tnx = next((r for r in us if "10년" in (r.get("name") or "")), None)
    macro_bits = []
    if dxy and isinstance(dxy.get("change_pct"), (int, float)):
        macro_bits.append(f"달러인덱스 {dxy['price']:.1f}({dxy['change_pct']:+.2f}%)"
                          + (" — 약세는 위험자산에 우호적" if dxy["change_pct"] < 0 else " — 강세는 위험자산에 부담"))
    if tnx and isinstance(tnx.get("price"), (int, float)):
        macro_bits.append(f"미 10년물 {tnx['price']:.2f}%")
    if macro_bits:
        market.append(" · ".join(macro_bits) + ".")

    crypto: list[str] = []
    board = m.get("crypto") or []
    btc = next((c for c in board if c.get("symbol") == "BTC" and c.get("change_pct") is not None), None)
    if btc:
        if eq:
            avg = sum(r["change_pct"] for r in eq) / len(eq)
            if avg > 0.3 and btc["change_pct"] < -1:
                rel = "미장 위험선호와 달리 크립토는 조정 — 디커플링 구간입니다"
            elif avg < -0.3 and btc["change_pct"] > 1:
                rel = "미장 약세에도 크립토는 강세 — 독립 수급이 붙은 구간입니다"
            else:
                rel = "미장과 대체로 동행 중입니다"
        else:
            rel = "미장 대비 판정 미확인"
        crypto.append(f"BTC {btc['last']:,.0f}({btc['change_pct']:+.2f}%) — {rel}.")
        alts = [c["change_pct"] for c in board if c.get("symbol") != "BTC" and isinstance(c.get("change_pct"), (int, float))]
        if alts:
            alt_avg = sum(alts) / len(alts)
            breadth = "알트 전반 동반 하락" if alt_avg < -0.5 else ("알트 전반 동반 상승" if alt_avg > 0.5 else "알트는 혼조")
            crypto.append(f"{breadth}(6종 평균 {alt_avg:+.2f}%).")
    g = m.get("global") or {}
    if g:
        crypto.append(f"BTC 도미넌스 {g.get('btc_dominance')}% · 전체 시총 24h {g.get('total_mcap_change_24h'):+.2f}% — 도미넌스가 오르면 알트에서 BTC로 자금이 몰리는 국면입니다.")

    btc_lines: list[str] = []
    snapshot = _latest_snapshot("BTCUSDT")
    if snapshot:
        try:
            levels = json.loads(snapshot.get("levels_json") or "{}") or {}
        except Exception:
            levels = {}
        mark = levels.get("mark_price") or snapshot.get("mark_price")
        lv = _levels_kr(levels, mark)
        res = next((x for x in lv["resistances"] if x["structural"]), None)
        sup = next((x for x in lv["supports"] if x["structural"]), None)
        regime = REGIME_KR.get(snapshot.get("regime"), snapshot.get("regime"))
        if res and sup:
            btc_lines.append(
                f"구조 지형: 위 저항 {res['price']:,.0f}({res['timeframe']}·{res['distance_pct']:+.2f}%) · "
                f"아래 지지 {sup['price']:,.0f}({sup['timeframe']}·{sup['distance_pct']:+.2f}%) — "
                f"봇 레짐 판정은 '{regime}'. 이 박스를 어느 쪽으로 깨는지가 다음 방향입니다."
            )
        age_min = None
        try:
            age_min = round((time.time() - float(snapshot["observed_at"])) / 60.0)
        except Exception:
            pass
        if age_min is not None and age_min > 30:
            btc_lines.append(f"(관측은 {age_min}분 전 스냅샷 — 봇 정지 중이라 지형이 오래됐을 수 있습니다.)")
    status = _cached("ins_status", 10.0, lambda: reader.v3_status()) or {}
    btc_rows = [s for s in ((status.get("scenarios") or {}).get("scenarios") or []) if s.get("symbol") == "BTCUSDT"]
    active = next((s for s in btc_rows if s.get("status") == "active"), None)
    if active:
        legs = active.get("plan_legs") or []
        leg = legs[0] if legs else {}
        side = "롱" if active.get("side") == "long" else "숏"
        lo_, hi_ = leg.get("entry_low"), leg.get("entry_high")
        stop = leg.get("stop_price") or active.get("stop_price")
        band = f"{lo_:,.0f}~{hi_:,.0f}" if isinstance(lo_, (int, float)) and isinstance(hi_, (int, float)) else "미확인"
        btc_lines.append(
            f"봇 유력 도면: {active.get('strategy_id')} {side} — 진입 {band}"
            + (f" · 손절 {stop:,.0f}" if isinstance(stop, (int, float)) else "")
            + ". 트리거 전이라 '노리는 자리'이지 포지션이 아닙니다."
        )
    elif btc_rows:
        btc_lines.append(f"BTC 활성 도면 없음 — 대기/만료 시나리오 {len(btc_rows)}건 (자동매매 페이지에서 큐 확인).")
    else:
        btc_lines.append("BTC 시나리오 없음 — 봇이 돌기 시작하면 유력 도면이 여기 잡힙니다.")

    return {"market": market, "crypto": crypto, "btc": btc_lines}


# ── 자동매매 페이지 확장 (게이트·시나리오·결정 저널·졸업 — 변형 24 이식) ────────

def _scenario_display_state(scenario: dict) -> tuple[str, str]:
    """시나리오 표시 상태 — reader status='active'여도 TTL 음수면 만료(원장 잔존).

    반환: (state_key, state_kr). UI 기본 필터 = waiting/active 만.
    """
    ttl = scenario.get("ttl_min")
    if isinstance(ttl, (int, float)) and ttl < 0:
        return "expired", "만료"
    raw = str(scenario.get("status") or "waiting").lower()
    kr = {"waiting": "대기", "active": "활성", "expired": "만료", "invalidated": "무효화"}.get(raw, raw)
    if raw in ("expired", "invalidated"):
        return raw, kr
    # durable status 가 active 이고 TTL 여유 있으면 대기로 표기(발화 전 큐)
    if raw == "active":
        return "waiting", "대기"
    return raw or "waiting", kr or "대기"


def trade_extras(reader) -> dict:
    """자동매매 페이지의 구 대시보드 이식분 — 전부 한글 라벨."""
    status = reader.v3_status()
    gate = status.get("gate_telemetry") or {}

    # 06 리스크 판정(사이징 인과) — 2026-08-04 미표시 이월 해소. 사유는 게이트 사전 재사용.
    risk_raw = {}
    try:
        risk_raw = reader.risk_decisions_summary() or {}
    except Exception as exc:  # 표면 실패는 사유와 함께 표기(숨김 금지)
        risk_raw = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    risk_block = {
        "available": bool(risk_raw.get("available")),
        "reason": risk_raw.get("reason"),
        "kst_day": risk_raw.get("kst_day"),
        "today": risk_raw.get("today") or {},
        "deny_top": [
            {"label": GATE_REASON_KR.get(code, code), "count": n}
            for code, n in (risk_raw.get("deny_reasons_top") or [])
        ],
        "recent": [
            {
                "ts": str(r.get("ts") or "")[11:16],
                "lane": {"entry": "진입", "add": "추매"}.get(r.get("lane"), r.get("lane")),
                "deny": r.get("verdict") == "deny",
                "verdict": {"allowed": "승인", "deny": "거절"}.get(r.get("verdict"), r.get("verdict")),
                "symbol": (r.get("symbol") or "").replace("USDT", ""),
                "strategy": r.get("strategy"),
                "reasons": " · ".join(GATE_REASON_KR.get(x, x) for x in (r.get("reasons") or [])[:3]),
                "size": (f"{r['quantity']:g} · 리스크 {r['risk_cash']:.0f}"
                          if r.get("quantity") is not None and r.get("risk_cash") is not None else ""),
            }
            for r in (risk_raw.get("recent") or [])
        ],
    }
    recent = [
        {
            "ts": str(row.get("ts") or "")[:16].replace("T", " "),
            "ts_utc": str(row.get("ts") or ""),
            "decision": DECISION_VERDICT_KR.get(row.get("decision"), row.get("decision")),
            "deny": row.get("decision") == "deny",
            "strategy": row.get("strategy_id"),
            "regime": REGIME_KR.get(row.get("regime"), row.get("regime")),
            "reasons": gate_reasons_kr(row.get("reasons")),
        }
        for row in (gate.get("recent") or [])[:8]
    ]
    top_reasons = [
        {"label": gate_reasons_kr(row.get("reasons")), "count": row.get("count")}
        for row in (gate.get("by_reason") or [])[:3]
    ]
    by_decision = {
        (DECISION_VERDICT_KR.get(row.get("decision"), row.get("decision"))): row.get("count")
        for row in (gate.get("by_decision") or [])
        if isinstance(row, dict)
    }

    scenarios_block = status.get("scenarios") or {}
    queue = []
    queue_state_counts: dict[str, int] = {}
    for scenario in (scenarios_block.get("scenarios") or []):
        # reader status 필터를 풀고 TTL 기반 표시 상태를 붙인다(만료 잔존 원장 정직 표기).
        state_key, state_kr = _scenario_display_state(scenario)
        queue_state_counts[state_kr] = queue_state_counts.get(state_kr, 0) + 1
        legs = scenario.get("plan_legs") or []
        leg = legs[0] if legs else {}
        tp1 = (leg.get("tp1_price") if leg else None) or scenario.get("tp1_price") or scenario.get("tp1")
        if tp1 is None:
            # 존 구조 익절 폴백(payoff.targets) — 평면 키가 비어도 원장에 익절이 실존한다
            zone = _scenario_tp1_zone(scenario.get("scenario_id") or "")
            if zone:
                tp1 = zone["price"]
        queue.append({
            "symbol": scenario.get("symbol"),
            "side": "롱" if scenario.get("side") == "long" else "숏",
            "strategy": scenario.get("strategy_id"),
            "style": scenario.get("style"),
            "entry_low": leg.get("entry_low") if leg else scenario.get("entry_low"),
            "entry_high": leg.get("entry_high") if leg else scenario.get("entry_high"),
            "stop": (leg.get("stop_price") if leg else None) or scenario.get("stop_price"),
            "tp1": tp1,
            "ttl_min": scenario.get("ttl_min"),
            "state": state_key,
            "state_kr": state_kr,
            # 거울 정직화(grok T2 S2): 표시 상태는 데스크의 TTL 재해석이므로 봇 durable
            # status 원문을 병기한다 — '대기'가 원장 어휘가 아님을 소비자가 알 수 있게.
            "status_raw": str(scenario.get("status") or "").lower() or None,
            "expired": state_key == "expired",
        })
        if len(queue) >= 24:
            break
    # by_state: leg 집계(원장) + 표시 상태 집계(TTL 거울) — UI는 display 우선
    by_state_kr = {"waiting": "대기", "expired": "만료", "active": "활성", "invalidated": "무효화"}
    by_state_ledger = {
        by_state_kr.get(row.get("state"), row.get("state")): row.get("count")
        for row in (scenarios_block.get("by_state") or [])
    }
    by_state = queue_state_counts or by_state_ledger

    decisions_raw = reader.v3_decisions(10)
    decisions = [
        {
            "ts": str(row.get("ts") or "")[:16].replace("T", " "),
            "symbol": (row.get("position_id") or "").split(":")[2] if (row.get("position_id") or "").count(":") >= 2 else "",
            "situation": SITUATION_KR.get(row.get("situation"), row.get("situation")),
            "action": ACTION_KR.get(row.get("action"), row.get("action")),
            "verdict": DECISION_VERDICT_KR.get(row.get("reason"), row.get("reason")),
        }
        for row in (decisions_raw.get("decisions") or [])
    ]

    calibration = status.get("calibration") or {}
    liveness = status.get("liveness") or {}
    return {
        "risk": risk_block,
        "gate": {
            "recent": recent,
            "top_reasons": top_reasons,
            "by_decision": by_decision,
            "available": bool(gate.get("available")),
            # 누적 거절 상위는 전체 원장 — "지금 원인"으로 읽히면 안 됨(UI P0)
            "top_reasons_scope": "원장 누적(전체 기간) — 오늘·현재 원인 아님",
            "recent_scope": "최근 8건",
        },
        "scenario_queue": {
            "rows": queue,
            "by_state": by_state,
            "by_state_ledger": by_state_ledger,
            "default_filter": "live",  # live = 만료 제외
        },
        "decisions": decisions,
        "calibration_note": calibration.get("reason"),
        "today": (liveness.get("today") or {}),
    }


def logs_tail(reader, name: str, lines: int, level: str | None, query: str | None) -> dict:
    return reader.logs(name, lines, level or None, query or None)


# ── 관찰 페이지 확장 (미니 캔들차트+레벨/체결 마커·시나리오 도면·봇 뉴스) ───────

_RUNTIME_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "runtime.sqlite3"


def _active_plans_from_store(*, now: datetime | None = None) -> dict:
    """심볼별 최신 *실제 대기 중인 진입 leg* 도면.

    실사고(2026-08-01 대표님 "왜 BTC는 노리는 자리 빼버린거야"): reader v3_status는 최근 40건
    캡이라 봇 재가동 직후 DOGE 187건이 캡을 잠식 → BTC 활성 도면 25건이 원장에 실존하는데
    화면에서 '없음'이 됐다. 도면 조회는 캡 구조와 무관해야 하므로 여기서 직독한다.
    구조 실측(2026-08-01): 진입=legs[0].band{low,high} · 손절=invalidation.boundary ·
    익절=payoff.targets[0].band{reference,low,high}.

    ``scenarios.status='active'``는 04 문서가 보존 중이라는 뜻이지 05 진입 leg가 대기 중이라는
    뜻이 아니다. terminal leg도 state reaper가 돌기 전까지 이 row 아래 남는다. 따라서 반드시
    ``scenario_legs.runtime_json.state``와 leg 자체의 ``not_before + max_wait_seconds``를 함께
    확인한다. 이 투영은 cleanup/reaper 실행 여부에 의존하지 않으며 ADD rung은 열린 포지션의
    08 관리 경로 소유라 초기 진입 도면에서 제외한다.
    """
    if not _RUNTIME_DB.exists():
        return {}
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    plans: dict[str, dict] = {}
    try:
        conn = sqlite3.connect(f"file:{_RUNTIME_DB}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT s.scenario_id, s.candidate_json, s.created_at, s.expires_at, "
            "l.leg_id, l.runtime_json, l.revision "
            "FROM scenarios s JOIN scenario_legs l ON l.scenario_id=s.scenario_id "
            "WHERE s.status='active' ORDER BY s.created_at DESC, l.leg_id"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return {}

    rows_by_scenario: dict[str, list] = {}
    for row in rows:
        rows_by_scenario.setdefault(row["scenario_id"], []).append(row)

    watchable_states = {"waiting", "approaching", "armed"}
    for scenario_rows in rows_by_scenario.values():
        row = scenario_rows[0]
        try:
            cand = json.loads(row["candidate_json"] or "{}")
            symbol = cand.get("symbol")
            if not symbol or symbol in plans:
                continue  # created_at 내림차순 — 심볼별 최신 유효 도면 1건만

            scenario_expires = None
            expires_raw = row["expires_at"] or cand.get("expires_at")
            if expires_raw and not str(expires_raw).startswith("9999"):
                exp = datetime.fromisoformat(str(expires_raw).replace("Z", "+00:00"))
                if exp.tzinfo is None:
                    raise ValueError("stored scenario expiry must be timezone-aware")
                scenario_expires = exp
                if now >= exp:
                    continue

            created_at = datetime.fromisoformat(
                str(cand.get("created_at") or row["created_at"]).replace("Z", "+00:00")
            )
            if created_at.tzinfo is None:
                raise ValueError("stored scenario creation must be timezone-aware")
            specs = {leg["leg_id"]: leg for leg in cand.get("legs", ())}
            pending_legs = []
            for leg_row in scenario_rows:
                try:
                    runtime = json.loads(leg_row["runtime_json"] or "{}")
                    state = runtime.get("state")
                    leg = specs.get(leg_row["leg_id"])
                    if (
                        runtime.get("scenario_id") != row["scenario_id"]
                        or runtime.get("leg_id") != leg_row["leg_id"]
                        or runtime.get("revision") != int(leg_row["revision"])
                        or state not in watchable_states
                        or not leg
                        or leg.get("role") == "add"
                    ):
                        continue
                    trigger = leg.get("trigger") or {}
                    reference_raw = trigger.get("not_before")
                    reference = (
                        datetime.fromisoformat(str(reference_raw).replace("Z", "+00:00"))
                        if reference_raw
                        else created_at
                    )
                    if reference.tzinfo is None:
                        raise ValueError("stored leg trigger reference must be timezone-aware")
                    max_wait = float(trigger["max_wait_seconds"])
                    if not math.isfinite(max_wait) or max_wait <= 0.0:
                        raise ValueError(
                            "stored leg max_wait_seconds must be finite and positive"
                        )
                    deadline_at = reference + timedelta(seconds=max_wait)
                    if scenario_expires is not None and scenario_expires < deadline_at:
                        deadline_at = scenario_expires
                    if now >= deadline_at:
                        continue
                except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                    # Per-leg isolation: one malformed sibling cannot erase another valid armed
                    # leg in the same scenario from the operator projection.
                    continue
                pending_legs.append(
                    {"spec": leg, "state": state, "deadline": deadline_at}
                )
            if not pending_legs:
                continue
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            continue  # 손상 row 하나가 다른 심볼의 정직한 도면까지 숨기면 안 된다

        selected = pending_legs[0]
        leg = selected["spec"]
        band = leg.get("band") or {}
        target = ((cand.get("payoff") or {}).get("targets") or [{}])[0]
        tband = target.get("band") or {}
        plans[symbol] = {
            "scenario_id": row["scenario_id"],
            "leg_id": leg.get("leg_id"),
            "leg_state": selected["state"],
            "pending_leg_count": len(pending_legs),
            "pending_legs": [
                {
                    "leg_id": item["spec"].get("leg_id"),
                    "role": item["spec"].get("role"),
                    "state": item["state"],
                    "entry_low": (item["spec"].get("band") or {}).get("low"),
                    "entry_high": (item["spec"].get("band") or {}).get("high"),
                    "ttl_min": max(
                        0.0, (item["deadline"] - now).total_seconds() / 60.0
                    ),
                }
                for item in pending_legs
            ],
            "strategy": cand.get("strategy_id"),
            "side": "롱" if cand.get("side") == "long" else "숏",
            "entry_low": band.get("low"),
            "entry_high": band.get("high"),
            "stop": (cand.get("invalidation") or {}).get("boundary"),
            "tp1": tband.get("reference"),
            "tp1_zone": ({"price": tband.get("reference"), "low": tband.get("low"),
                          "high": tband.get("high")} if tband.get("reference") is not None else None),
            "waiting": True,
            "ttl_min": max(
                0.0, (selected["deadline"] - now).total_seconds() / 60.0
            ),
        }
    return plans


def _scenario_tp1_zone(scenario_id: str) -> dict | None:
    """도면 익절 폴백 — reader의 평면 tp1_price가 비어도 원장 candidate_json의
    payoff.targets[0](존 구조: band.low/high·reference)에는 익절이 실존한다(2026-08-01
    대표님 실지적 — R_gex 익절 빈칸의 원인). 표시 전용 직독(ro), 실패 = None."""
    if not scenario_id or not _RUNTIME_DB.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{_RUNTIME_DB}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT candidate_json FROM scenarios WHERE scenario_id = ?", (scenario_id,)
        ).fetchone()
        conn.close()
    except sqlite3.Error:
        return None
    if not row or not row["candidate_json"]:
        return None
    try:
        targets = (json.loads(row["candidate_json"]).get("payoff") or {}).get("targets") or []
        band = (targets[0] or {}).get("band") or {}
        ref = band.get("reference")
        if isinstance(ref, (int, float)):
            return {"price": ref, "low": band.get("low"), "high": band.get("high")}
    except Exception:
        return None
    return None


def _fill_markers(symbol: str, limit: int = 30) -> list[dict]:
    """진입/청산 마커 — 죽은 V2 chart_markers 대체: shadow_account_fills 직독(재배선)."""
    if not _RUNTIME_DB.exists():
        return []
    conn = sqlite3.connect(f"file:{_RUNTIME_DB}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT position_id, side, action, price, observed_at FROM shadow_account_fills "
            "WHERE position_id LIKE ? ORDER BY observed_at DESC LIMIT ?",
            (f"%:{symbol}:%", limit),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        out.append({
            "ts": row["observed_at"],
            "price": row["price"],
            # 원장 실값 = entry/add/reduce/protect (grok T2 실측: 'enter' 0건 — 구 오타로
            # 진입 167건이 전부 청산 삼각형(▼)으로 그려졌다).
            "entry": row["action"] in ("entry", "add"),
            "side": row["side"],
            "label": _FILL_ACTION_KR.get(row["action"])
            or EXIT_REASON_KR.get(row["action"], row["action"]),
        })
    return out


# 봇 시야 차트 TF — 대표님 지적(2026-08-01): TF마다 봐야 할 지평이 다른데 한 차트에 전부
# 섞였다. 차트가 TF를 갖고, 레벨은 structural 플래그로 층을 나눠 그린다.
_CHART_TFS = {"15m": 96, "1h": 120, "4h": 120}


def _klines(symbol: str, tf: str) -> list[dict]:
    raw = _get_json(
        f"{_PUBLIC_REST}/fapi/v1/klines?symbol={symbol}&interval={tf}&limit={_CHART_TFS[tf]}"
    )
    return [
        {"t": k[0], "o": float(k[1]), "h": float(k[2]), "l": float(k[3]),
         "c": float(k[4]), "v": float(k[5])}
        for k in raw
    ]


# ── 확정봉 klines (방향 축 전용) ────────────────────────────────────────────────────
# 위 `_klines`(차트용)를 재사용할 수 없는 이유 3가지: ①`_CHART_TFS` 밖 interval 은 KeyError
# ②taker 집계(인덱스 9)를 버려 CVD 계산 불가 ③미확정(forming) 봉을 그대로 실어 같은 시각을
# 나중에 다른 값으로 기록한다(원장 repaint = 후속 백테스트 조인축 오염). 방향 축의 raw 는
# 영구 원장에 append 되므로 여기서는 확정봉만 쓴다.
#
# 공개 현물 klines 호스트(무인증·무서명·주문 표면 0) — 정책 §2 "공개 마켓데이터 읽기 허용"
# 범위이며 `_kimchi_axis` 의 공개 현물 시세 GET 과 같은 성격이다(선물 호스트는 allowlist
# SSOT 파생 `_PUBLIC_REST`, 현물은 그 allowlist 밖이라 여기서 한 번만 명시한다).
_SPOT_PUBLIC_REST = "https://api.binance.com/api/v3"

_KLINE_CLOSED_TTL_1D = 3600.0  # 일봉은 하루 한 번만 갱신 — 5분 주기마다 다시 받을 이유가 없다
_KLINE_CLOSED_TTL_1H = 600.0   # 1시간봉: 시간대 프로파일·CVD·괴리가 같은 fetch 를 공유한다
_KL_1D_LIMIT = 140             # 일목 선행스팬(52봉 창 + 26봉 변위)과 돈치안 21봉을 함께 덮는다
_KL_1H_LIMIT = 720             # 30일 × 24시간 = 시간대 변동성 프로파일. CVD 24봉도 이 창에서 자른다
_KL_1H_SPOT_LIMIT = 26         # 현물 CVD 24봉 + 확정 여유 2


def _closed_klines(symbol: str, interval: str, limit: int, *, with_taker: bool = False,
                   spot: bool = False) -> list[dict]:
    """공개 klines GET → **확정봉만** 담은 리스트(오래된 순).

    closeTime(인덱스 6)이 현재 시각보다 미래인 봉 = 아직 형성 중 → 드롭한다. `with_taker` 면
    takerBuyBase(인덱스 9)도 싣는다 — 필드가 없으면 ``None`` 이고 0 으로 채우지 않는다
    (0 은 '완전 균형 봉'이라는 실제 판독값이다).
    """
    base = f"{_SPOT_PUBLIC_REST}/klines" if spot else f"{_PUBLIC_REST}/fapi/v1/klines"
    raw = _get_json(f"{base}?symbol={symbol}&interval={interval}&limit={int(limit)}", timeout=10.0)
    now_ms = time.time() * 1000.0
    bars: list[dict] = []
    for k in raw:
        close_ms = float(k[6])
        if close_ms > now_ms:  # forming 봉 — 확정 전 값은 원장에 넣지 않는다
            continue
        bar = {
            "t": int(k[0]), "close_ms": int(close_ms),
            "o": float(k[1]), "h": float(k[2]), "l": float(k[3]),
            "c": float(k[4]), "v": float(k[5]),
        }
        if with_taker:
            taker = k[9] if len(k) > 9 else None
            bar["taker_buy"] = None if taker is None else float(taker)
        bars.append(bar)
    return bars


def _closed_klines_cached(symbol: str, interval: str, limit: int, ttl: float, *,
                          with_taker: bool = False, spot: bool = False) -> list[dict]:
    """`_closed_klines` 의 캐시 경유본 — 키에 (시장·interval·limit·taker)를 전부 실어 서로 다른
    창이 섞이지 않게 한다. 캐시에 남은 실패는 원인 예외명을 실어 다시 던진다(빈 리스트로
    위장하면 그것이 침묵 폴백이다)."""
    market = "spot" if spot else "perp"
    key = f"klines_closed:{market}:{symbol}:{interval}:{int(limit)}:{int(with_taker)}"
    result = _cached_or_failure(
        key,
        lambda: _closed_klines(symbol, interval, limit, with_taker=with_taker, spot=spot),
        ttl=ttl,
    )
    if isinstance(result, _CollectFailure):
        raise _FeedUnavailable(result.reason)
    return result or []


def _daily_bars(symbol: str) -> list[dict]:
    """1일 확정봉 — 일목·돈치안이 같은 fetch 를 공유한다(주기당 GET 1회/심볼·TTL 1시간)."""
    return _closed_klines_cached(symbol, "1d", _KL_1D_LIMIT, _KLINE_CLOSED_TTL_1D)


def _perp_hourly_bars(symbol: str) -> list[dict]:
    """선물 1시간 확정봉(taker 포함) — 시간대 변동성·CVD 괴리가 공유한다."""
    return _closed_klines_cached(symbol, "1h", _KL_1H_LIMIT, _KLINE_CLOSED_TTL_1H, with_taker=True)


def _spot_hourly_bars(symbol: str) -> list[dict]:
    """현물 1시간 확정봉(taker 포함) — 현물 CVD·괴리가 공유한다."""
    return _closed_klines_cached(symbol, "1h", _KL_1H_SPOT_LIMIT, _KLINE_CLOSED_TTL_1H,
                                 with_taker=True, spot=True)


def _finite(value) -> bool:
    """표시·기록에 실어도 되는 유한 실수인가 (NaN/inf/None/문자 배제)."""
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def _fmt_px(price: float) -> str:
    """가격 표기 — 심볼별 자릿수 차(BTC 10만대 vs DOGE 0.1)를 흡수한다."""
    magnitude = abs(float(price))
    if magnitude >= 1000:
        return f"{price:,.0f}"
    if magnitude >= 1:
        return f"{price:,.2f}"
    return f"{price:.5f}"


def _rsi14(closes: list[float]) -> float | None:
    """Wilder RSI(14) — 표시 참고용(봇 판정과 무관, 계산식은 표준 Wilder smoothing)."""
    if len(closes) < 15:
        return None
    avg_gain = avg_loss = 0.0
    for i in range(1, 15):
        d = closes[i] - closes[i - 1]
        avg_gain += max(d, 0.0)
        avg_loss += max(-d, 0.0)
    avg_gain /= 14.0
    avg_loss /= 14.0
    for i in range(15, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * 13 + max(d, 0.0)) / 14.0
        avg_loss = (avg_loss * 13 + max(-d, 0.0)) / 14.0
    if avg_loss == 0:
        return 100.0
    return round(100.0 - 100.0 / (1.0 + avg_gain / avg_loss), 1)


def _direction_read(momentum: dict, bar_flow: list, levels: dict, plan: dict | None,
                    regime: str | None, funding_rate: float | None) -> dict:
    """방향 판독 (대표님 2026-08-01: "롱인지 숏인지 뭐가 유리한지 관망이면 관망 해석해서 띄워라").

    룰 기반 점수제 — 교과서 관례 룰만 쓰고 근거를 전부 열거한다(§3-N: 예측 단정이 아니라
    '우위' 표기 + 근거 인용, 봇 판정과 무관·매매 미사용). 점수차 2 미만 = 관망."""
    long_s = 0.0
    short_s = 0.0
    reasons: list[dict] = []

    def add(side, weight, text):
        nonlocal long_s, short_s
        if side == "롱":
            long_s += weight
        elif side == "숏":
            short_s += weight
        reasons.append({"side": side, "text": text})

    for tf_key, kr in (("15m", "15분"), ("1h", "1시간"), ("4h", "4시간")):
        v = (momentum or {}).get(tf_key)
        if not isinstance(v, (int, float)):
            continue
        if v <= 30:
            add("롱", 1.0, f"RSI {kr} {v} — 과매도(반등 여지)")
        elif v >= 70:
            add("숏", 1.0, f"RSI {kr} {v} — 과열(되돌림 여지)")

    for f in (bar_flow or []):
        if f.get("tf") not in ("1h", "4h"):
            continue
        dr = f.get("delta_ratio")
        if not isinstance(dr, (int, float)):
            continue
        if dr >= 0.05:
            add("롱", 1.0, f"{f['tf']} 순매수 {dr * 100:+.1f}% — 매수 체결 우위")
        elif dr <= -0.05:
            add("숏", 1.0, f"{f['tf']} 순매수 {dr * 100:+.1f}% — 매도 체결 우위")

    res = next((x for x in (levels.get("resistances") or []) if x.get("structural")
                and isinstance(x.get("distance_pct"), (int, float))), None)
    sup = next((x for x in (levels.get("supports") or []) if x.get("structural")
                and isinstance(x.get("distance_pct"), (int, float))), None)
    if res and sup:
        up_room = abs(res["distance_pct"])
        down_room = abs(sup["distance_pct"])
        if up_room >= down_room * 2:
            add("롱", 1.0, f"구조 여유 — 위 저항까지 {up_room:.2f}% vs 아래 지지 {down_room:.2f}% (위가 열림)")
        elif down_room >= up_room * 2:
            add("숏", 1.0, f"구조 여유 — 아래 지지까지 {down_room:.2f}% vs 위 저항 {up_room:.2f}% (아래가 열림)")
        else:
            add("중립", 0.0, f"구조 박스 안 — 저항 {up_room:.2f}% / 지지 {down_room:.2f}% (여유 비등)")

    if isinstance(funding_rate, (int, float)):
        if funding_rate >= 0.0005:
            add("숏", 0.5, f"펀딩 {funding_rate * 100:+.4f}% — 롱 쏠림 비용(역추세 숏에 우호)")
        elif funding_rate <= -0.0005:
            add("롱", 0.5, f"펀딩 {funding_rate * 100:+.4f}% — 숏 쏠림 비용(역추세 롱에 우호)")

    if plan and plan.get("side") in ("롱", "숏"):
        add(plan["side"], 1.0, f"봇 유력 도면 {plan['side']} ({plan.get('strategy') or ''})")

    gap = long_s - short_s
    threshold = 2.0
    if regime in ("전환 구간", "횡보"):
        threshold = 2.5   # 방향성 낮은 레짐 = 확신 임계 상향
        reasons.append({"side": "중립", "text": f"레짐 '{regime}' — 방향 확신 임계 상향(관망 편향)"})
    if gap >= threshold:
        verdict = "롱 우위"
    elif gap <= -threshold:
        verdict = "숏 우위"
    else:
        verdict = "관망"
    return {
        "verdict": verdict,
        "long_score": round(long_s, 1),
        "short_score": round(short_s, 1),
        "reasons": reasons,
        "note": "규칙 기반 해석(참고용) — 봇 판정·매매와 무관, 근거는 위 실측 인용이 전부입니다.",
    }


def observe_extras(symbol: str, reader, tf: str = "15m") -> dict:
    """관찰 페이지 추가분: TF별 캔들(공개 klines)+마커, RSI 모멘텀, 활성 도면, flow 신선도."""
    tf = tf if tf in _CHART_TFS else "15m"
    candles = _cached(f"klines:{symbol}:{tf}", 60.0, lambda: _klines(symbol, tf)) or []
    momentum = {}
    for mtf in _CHART_TFS:
        rows = _cached(f"klines:{symbol}:{mtf}", 120.0, lambda m=mtf: _klines(symbol, m)) or []
        momentum[mtf] = _rsi14([c["c"] for c in rows])
    markers = _cached(f"markers:{symbol}", 30.0, lambda: _fill_markers(symbol)) or []

    status = _cached("v3_status_light", 10.0, lambda: reader.v3_status()) or {}
    # 도면 = 원장 직독(심볼별 최신 활성·만료 제외) — reader 40캡 잠식과 무관
    # (2026-08-01 실사고: 봇 재가동 직후 DOGE가 캡을 잠식해 BTC 활성 도면 25건이 '없음' 표시)
    plan = (_cached("store_plans", 10.0, _active_plans_from_store) or {}).get(symbol)
    flow = None
    for row in ((status.get("observations") or {}).get("symbols") or []):
        if row.get("symbol") == symbol:
            flow = {
                "age_min": row.get("age_min"),
                "open_interest": row.get("open_interest"),
                "taker_ratio": row.get("taker_ratio"),
                "funding_rate": row.get("funding_rate"),
            }
            break
    # 방향 판독 — 스냅샷 레벨·수급·레짐 + 실시간 모멘텀/펀딩을 한 판으로 해석(표시 전용)
    snapshot = _latest_snapshot(symbol)
    lv = {}
    regime = None
    bar_flow = []
    if snapshot:
        try:
            raw_levels = json.loads(snapshot.get("levels_json") or "{}") or {}
        except Exception:
            raw_levels = {}
        lv = _levels_kr(raw_levels, raw_levels.get("mark_price") or snapshot.get("mark_price"))
        regime = REGIME_KR.get(snapshot.get("regime"), snapshot.get("regime"))
        bar_flow = _bar_flow_kr(snapshot.get("bar_flow_json"))
    direction = _direction_read(
        momentum, bar_flow, lv, plan, regime,
        (flow or {}).get("funding_rate"),
    )
    # direction_ai 가 extras.direction.regime 을 읽는데 _direction_read 산출엔 regime 키가
    # 없어 AI 번들 regime 이 영구 None 이었다(codex T2 S2) — 판독 입력값을 그대로 병기.
    direction["regime"] = regime

    extras = {"candles": candles, "chart_tf": tf, "momentum": momentum,
              "markers": markers, "plan": plan, "flow": flow, "direction": direction}
    # 방향 데이터 패널 (2026-08-02) — 축별 TTL 캐시라 가볍다. AI 판독은 LLM 생성이 수십 초라
    # 페이지 로딩을 막지 않도록 별도 엔드포인트(/api/observe/ai)로 분리 — UI 가 비동기로 채운다.
    extras["direction_panel"] = direction_panel(symbol)
    return extras


_LEARNING_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "learning.sqlite3"
VERDICT_KR = {"good": "잘함", "regret": "아쉬움", "unevaluable": "판정 불가"}
_REGRET_KIND_KR = {
    "captured": "거의 다 먹음",
    "correct_invalidation": "옳은 손절",
    "indecisive": "판정 보류",
    "missed_runner": "더 갈 수 있었음",
    "premature_stop": "너무 이른 손절",
    "unevaluable": "판정 불가",
}


def exit_verdicts(position_ids) -> dict:
    """청산 복기 verdict 조인 — learning.sqlite3 exit_reviews 직독(봇 판정 인용, 재판정 0)."""
    pids = [p for p in position_ids if p]
    if not pids or not _LEARNING_DB.exists():
        return {}
    conn = sqlite3.connect(f"file:{_LEARNING_DB}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        marks = ",".join("?" for _ in pids)
        rows = conn.execute(
            f"SELECT position_id, verdict, regret_kind FROM exit_reviews "  # noqa: S608 — 자리표시자만 보간
            f"WHERE position_id IN ({marks})",
            pids,
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {
        row["position_id"]: {
            "verdict": row["verdict"],
            "verdict_kr": VERDICT_KR.get(row["verdict"], row["verdict"]),
            "regret_kind_kr": _REGRET_KIND_KR.get(row["regret_kind"], row["regret_kind"]),
        }
        for row in rows
    }


def bot_news(reader) -> list[dict] | None:
    """봇이 수집한 뉴스(임팩트 관측 포함) — 있으면 RSS보다 우선.

    V3 news_observations 직독(`_build_news_panel`)만 탄다. 구 구현은 `reader.state()`(은퇴한
    V2 export 플레인 `crypto_dashboard.json` 우선 경로)를 경유해 — 죽은 소스 참조 0 계약
    위반 + stale V2 파일이 재출현하면 V3 스토어를 가리는 위험이 있었다(T2 검수 2026-08-04,
    grok·codex 동시 지적). ``reader`` 인자는 데스크 핸들러 호출 계약 유지용."""
    del reader
    try:
        from dashboard.crypto_reader import _build_news_panel

        panel = _cached("v3_news_panel", 30.0, lambda: _build_news_panel(limit=6)) or {}
        items = (panel.get("items") or [])[:6]
        return [
            {"title": item.get("headline"), "source": item.get("provider"), "link": item.get("url")}
            for item in items
            if item.get("headline")
        ] or None
    except Exception:
        return None


# ── 자가발전 진단 (대표님 2026-08-01 지시: "문제점·어떤 변수 수치를 바꿔야 하는지·
#    어떤 전략이 있으면 좋을지·현재 전략 뭐가 아쉬운지 판단해서 알려주는 페이지") ──────
#
# 원칙: LLM 아님 — 결정론 규칙. 모든 주장에 원장 실측 수치를 근거로 인용하고, 다이얼 제안은
# NUMERIC_TUNING_KEYS(infra/config SSOT)에 실존하는 키만 낸다(0-A — 없는 키 발명 금지).
# 이 페이지는 '제안'이지 봇 재판정이 아니다 — 봇 매매에 어떤 영향도 없다.

from auto_trade.infra.config import NUMERIC_TUNING_KEYS

_TUNING_FILE = PROJECT_ROOT / "config" / "runtime_tuning.json"


def _dials(*names) -> list[str]:
    return [n for n in names if n in NUMERIC_TUNING_KEYS]


def _engine_perf(account: dict) -> dict[str, dict]:
    """전략(signal_engine)별 실체결 성적 집계 — 먼지 제외. insights·roster 공용(이원화 금지)."""
    per: dict[str, dict] = {}
    for x in (account.get("exits") or []):
        if x.get("is_dust"):
            continue
        eng = x.get("signal_engine") or "미기록"
        nr = x.get("net_r")
        if not isinstance(nr, (int, float)):
            continue
        slot = per.setdefault(eng, {"n": 0, "wins": 0, "net_r": 0.0})
        slot["n"] += 1
        slot["net_r"] += nr
        if nr > 0:
            slot["wins"] += 1
    return per


def insights_payload(reader) -> dict:
    admin = _cached("ins_admin", 10.0, lambda: reader.v3_admin()) or {}
    status = _cached("ins_status", 10.0, lambda: reader.v3_status()) or {}
    review = _cached("ins_review", 30.0, lambda: reader.daily_review()) or {}
    account = _cached("ins_account", 30.0, lambda: reader.v3_account(150)) or {}

    insights: list[dict] = []

    def add(severity, title, evidence, action, dials=()):
        insights.append({
            "severity": severity,  # 주의 | 제안 | 정보
            "title": title,
            "evidence": evidence,   # 원장 실측 인용 (이 줄 없으면 규칙이 잘못된 것)
            "action": action,
            "dials": list(dials),
        })

    # R1 — KILL 래치
    kill = admin.get("kill") or {}
    if kill.get("available") and kill.get("kill_entries"):
        add("주의", "KILL 래치가 신규 진입을 전부 막고 있습니다",
            f"사유 {kill.get('kill_reason') or '미확인'} · 발동 {str(kill.get('kill_tripped_at') or '')[:16] or '시각 미확인'} UTC — 이후 게이트 거절이 전부 이 사유로 쌓입니다.",
            "해제: manual=자동매매 페이지 '매매 ON' · daily_loss=다음 KST 자정 자동 · 빈도(rate)=윈도 배수 시 자동. (drawdown 축은 2026-08-04 은퇴 — 영구 잠금 설계라 제거)",
            _dials("risk.max_daily_loss_fraction"))

    # R2/R3 — 청산 복기 유형 집계(최근 7일)
    graded = review.get("graded") or {}
    kinds: dict[str, int] = {}
    for day in (graded.get("recent_days") or []):
        for k, v in (day.get("regret_kinds") or {}).items():
            kinds[k] = kinds.get(k, 0) + int(v or 0)
    total_regret = sum(kinds.values())
    if total_regret >= 5:
        premature = kinds.get("premature_stop", 0)
        runner = kinds.get("missed_runner", 0)
        if premature / total_regret >= 0.4:
            add("제안", "손절이 과민합니다 — 아쉬움의 최다 유형이 '너무 이른 손절'",
                f"최근 7일 아쉬움 {total_regret}건 중 너무 이른 손절 {premature}건({premature / total_regret * 100:.0f}%) — 청산 후 가격이 되돌아온 케이스입니다.",
                "스톱 버퍼·무효화 판정 거리를 넓히는 방향을 백테스트로 검증할 가치가 있습니다.",
                _dials("entry.buffer_atr", "manage.trail_atr_buffer_mult", "manage.invalidation_decisive_atr_mult"))
        if runner / total_regret >= 0.4:
            add("제안", "익절이 과민합니다 — 러너를 놓치고 있습니다",
                f"최근 7일 아쉬움 {total_regret}건 중 '더 갈 수 있었음' {runner}건({runner / total_regret * 100:.0f}%).",
                "트레일 여유·1차 익절 비중을 줄이는 방향(먹을때크게)을 검증할 가치가 있습니다.",
                _dials("manage.trail_runner_slack", "manage.signal_exit_giveback_floor_r", "manage.tp1_scaleout_base"))

    # R4 — 게이트 거절 구조
    gate = status.get("gate_telemetry") or {}
    by_reason = [r for r in (gate.get("by_reason") or []) if isinstance(r, dict)]
    deny_total = sum(int(r.get("count") or 0) for r in by_reason)
    if by_reason and deny_total:
        top = by_reason[0]
        top_kr = gate_reasons_kr(top.get("reasons"))
        share = int(top.get("count") or 0) / deny_total
        if "symbol_position_exists" in str(top.get("reasons") or "") and share >= 0.5:
            add("제안", "거절의 대부분이 '동일 심볼 포지션 보유' — 후보는 많은데 슬롯이 없습니다",
                f"누적 거절 {deny_total:,}건 중 {int(top.get('count') or 0):,}건({share * 100:.0f}%)이 이 사유.",
                "심볼 유니버스 확장 또는 RS 3슬롯 포트폴리오(2026-07-29 확정 설계)의 착수가 진입 기회의 가장 큰 레버입니다.")
        elif "edge_not_selectable" in str(top.get("reasons") or ""):
            add("제안", "거절 1위가 기대값 미달 — 임계 대비 후보 질이 낮습니다",
                f"누적 거절 {deny_total:,}건 중 {int(top.get('count') or 0):,}건({share * 100:.0f}%) = {top_kr}.",
                "기대값 셀 표본이 쌓이기 전 과차단인지 확인할 가치가 있습니다.",
                _dials("risk.edge_slope"))

    # R5 — 전략별 성적 (실체결 exits의 signal_engine 집계 — 먼지 제외, roster와 공유)
    per = _engine_perf(account)
    strategies = sorted(
        ({"engine": k, "n": v["n"], "win_pct": round(v["wins"] / v["n"] * 100, 1),
          "net_r": round(v["net_r"], 2), "low_sample": v["n"] < 20}
         for k, v in per.items() if v["n"] >= 3),
        key=lambda r: r["net_r"])
    if strategies:
        worst = strategies[0]
        best = strategies[-1]
        if worst["net_r"] < 0 and worst["n"] >= 10:
            add("제안", f"아쉬운 전략: {worst['engine']}",
                f"최근 표본 {worst['n']}건 · 합계 {worst['net_r']:+.2f}R · 승률 {worst['win_pct']}%"
                + (" (표본 부족 — 단정 금지)" if worst["low_sample"] else ""),
                "Replay Lab 가동 시 1순위 재검·개선 후보입니다. 그 전에는 관찰만(성급한 OFF 금지 — 페이퍼로 돌려 학습).")
        if best["net_r"] > 0 and best["n"] >= 10:
            add("정보", f"기여 1위 전략: {best['engine']}",
                f"최근 표본 {best['n']}건 · 합계 {best['net_r']:+.2f}R · 승률 {best['win_pct']}%"
                + (" (표본 부족)" if best["low_sample"] else ""),
                "이 전략이 잘 먹는 레짐·시간대를 넓히는 변형이 신규 전략 1순위 아이디어입니다.")

    # R6 — 관망(abstain) 병목
    missed = review.get("missed") or {}
    abstain = (missed.get("abstain_top") or [])
    if abstain:
        top_a = abstain[0]
        add("정보", "진입 못 한 최다 사유 (관망)",
            f"{top_a.get('label') or top_a.get('reason')} {top_a.get('count')}건 (최근 scan 기준).",
            "'필수 근거 부족'이 1위면 전략이 요구하는 관측 필드 대비 실제 캡처가 모자란 것 — 관측 소스 점검이 전략 추가보다 먼저입니다.")

    # R7 — 셀 졸업(학습 진행)
    calibration = status.get("calibration") or {}
    if calibration.get("reason"):
        add("정보", "학습 셀 졸업 상태", str(calibration.get("reason")),
            "졸업 전 셀은 보수 prior로 눌려 있습니다 — 표본이 답이므로 봇을 돌리는 것 자체가 개선입니다.")

    # 현재 다이얼 오버라이드 (runtime_tuning.json — 없으면 전부 코드 기본값)
    overrides = None
    try:
        if _TUNING_FILE.exists():
            overrides = json.loads(_TUNING_FILE.read_text(encoding="utf-8"))
    except Exception:
        overrides = None

    return {
        "available": True,
        "insights": insights,
        "strategies": strategies[::-1],   # 표는 좋은 순
        "dial_overrides": overrides,
        "dial_note": "다이얼 변경 = config/runtime_tuning.json 수정 후 ./ctl bot restart (키·범위 SSOT = infra/config.py NUMERIC_TUNING_KEYS · 등록 안 된 키는 부팅 실패).",
        "note": "규칙 기반 제안 — 근거 수치는 전부 원장 인용 · 봇 매매에 영향 없음. 최종 판단은 대표님.",
    }


# ── 보유 전략 roster (대표님 2026-08-01: "자동매매 페이지 안에 보유 전략 정리") ──────
# 소스 = 무기 매니페스트 SSOT(auto_trade.weapons.*.manifest.SPEC) + 실체결 성적 + 시나리오 큐.
# 이름은 전부 한글 사전(영어 label 미노출 — label 의미 번역, 2026-08-01 실사양 대조).

_WEAPON_KR = {
    "A_pullback_swing": "추세 눌림 스윙",
    "A5_htf_day_pullback": "상위TF 정렬 15분 눌림 (데이)",
    "A6_breakdown_short_swing": "데드캣 붕괴 숏 (1h 하락 + 15m EMA20 거부)",
    "B_breakout_day": "수용된 돌파 리테스트 (데이)",
    "BM1_momentum_burst_scalp": "절제된 15분 모멘텀 임펄스",
    "BM2_vol_contraction_scalp": "볼린저 스퀴즈 돌파 스캘프",
    "BM3_day5m_transition_day": "5분 슈퍼트렌드 전환 (데이)",
    "C1_topping_reversal_swing": "천장 반전 차트 패턴 숏",
    "C2_bear_continuation_swing": "하락 지속 차트 패턴 숏",
    "L1_fvg_reclaim_day": "종가 확정 FVG 되찾기 (데이)",
    "L2_naked_poc_magnet_scalp": "미방문 세션 POC 자석 스캘프",
    "L3_trendline_bounce_day": "투영 추세선 반등·리테스트 (데이)",
    "L4_scalp3m_mr_scalp": "3분 종가-거부 평균회귀 스캘프",
    "RF1_band_fade_scalp": "레인지 밴드 페이드 (켈트너·VWAP 회귀)",
    "RF3_crowd_fade_scalp": "군중-스마트머니 괴리 페이드",
    "RF4_funding_fade_scalp": "펀딩 극단 역추세 페이드",
    "RF6_lsr_flat_funding_scalp": "롱숏비 군중 극단 페이드 (펀딩 평탄)",
    "R_gex_reversal_scalp": "옵션 만기 맥스페인 페이드",
    "S_sweep_reversal_swing": "레인지 유동성 스윕 반전 스윙",
}
_FAMILY_KR = {
    "trend_pullback": "추세 눌림", "trend_breakdown": "추세 붕괴", "momentum": "모멘텀",
    "momentum_burst": "변동성 돌파", "breakout": "돌파", "chart_pattern": "차트 패턴",
    "level": "레벨·매물대", "positioning_fade": "포지셔닝 역추세",
    "options_positioning": "옵션 포지셔닝", "liquidity_reversal": "유동성 반전",
}
_STYLE_KR = {"scalp": "단타", "day": "데이", "swing": "스윙"}


_WEAPON_BRIEFS_PATH = Path(__file__).resolve().parent / "weapon_briefs.json"


def _weapon_briefs() -> dict:
    """전략 상세 해설(만든 이유·진입·무효화·타깃·파라미터) — 실코드 docstring에서 추출한
    한글 사전(weapon_briefs.json). 부재 시 빈 dict(UI가 '해설 준비 중' 정직 표기)."""
    try:
        return json.loads(_WEAPON_BRIEFS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _replay_scorecards() -> dict:
    """Replay 배치 성적표(data/replay/batches/*.json) → strategy_id별 최신 결과.

    같은 전략이 여러 데이터셋에 있으면 전부 싣는다(심볼별 성적 — RF 계열은 BTC 무발화가
    정상이라 단일 심볼로 판정하면 거짓 0). 파일이 없으면 빈 dict = 슬롯 자체 비표시.
    """
    root = PROJECT_ROOT / "data" / "replay" / "batches"
    out: dict[str, list] = {}
    if not root.is_dir():
        return out
    for path in sorted(root.glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        window = doc.get("window") or {}
        step = doc.get("step_interval")
        label = f"{doc.get('symbol') or '?'} {window.get('start') or ''}~{window.get('end') or ''}" + (f" · {step}틱" if step else "")
        for row in doc.get("rows") or []:
            sid = row.get("strategy_id")
            if not sid:
                continue
            closes = row.get("closes") or 0
            candidates = row.get("candidates") or 0
            if closes:
                verdict = "measured"
            elif candidates:
                verdict = "no_entry"     # 후보는 있었으나 트리거/게이트 미통과
            else:
                verdict = "no_candidates"  # 심볼 궁합·조건 미충족 — 판정불가
            out.setdefault(sid, []).append({
                "dataset": label,
                "verdict": verdict,
                "candidates": candidates,
                "entries": row.get("entry_fills") or 0,
                "closes": closes,
                "net_r": round(row["net_r_sum"], 2) if row.get("net_r_sum") is not None else None,
                "win_rate_pct": round(row["win_rate"] * 100, 1) if row.get("win_rate") is not None else None,
                "profit_factor": row.get("profit_factor"),
                "max_dd_pct": round(row["max_drawdown_fraction"] * 100, 2) if row.get("max_drawdown_fraction") is not None else None,
                "warnings": row.get("warnings") or [],
            })
    return out


def _strategy_history() -> dict:
    """전략 변천사 원장(strategy_history/*.jsonl) → id별 최근 항목 목록(최신 먼저)."""
    root = PROJECT_ROOT / "data" / "replay" / "strategy_history"
    out: dict[str, list] = {}
    if not root.is_dir():
        return out
    for path in root.glob("*.jsonl"):
        entries = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except Exception:
                continue
            entries.append({
                "at": e.get("recorded_at"),
                "source_sha": (e.get("source_sha256") or "")[:12],
                "dataset": f"{e.get('symbol') or '?'} {(e.get('window') or {}).get('start') or ''}~{(e.get('window') or {}).get('end') or ''}",
                "step": e.get("step_interval"),
                "closes": e.get("closes"),
                "net_r": round(e["net_r_sum"], 2) if e.get("net_r_sum") is not None else None,
                "win_rate_pct": round(e["win_rate"] * 100, 1) if e.get("win_rate") is not None else None,
            })
        if entries:
            out[path.stem] = sorted(entries, key=lambda x: x.get("at") or "", reverse=True)[:12]
    return out


def strategy_roster(reader) -> dict:
    import importlib
    import pkgutil

    import auto_trade.weapons as weapons_pkg

    briefs = _cached("weapon_briefs", 60.0, _weapon_briefs) or {}
    scorecards = _cached("replay_scorecards", 300.0, _replay_scorecards) or {}
    history = _cached("strategy_history", 300.0, _strategy_history) or {}
    account = _cached("ins_account", 30.0, lambda: reader.v3_account(150)) or {}
    perf = _engine_perf(account)
    status = _cached("ins_status", 10.0, lambda: reader.v3_status()) or {}
    queue_count: dict[str, int] = {}
    for s in ((status.get("scenarios") or {}).get("scenarios") or []):
        if s.get("status") in ("active", "waiting"):
            sid = s.get("strategy_id") or ""
            queue_count[sid] = queue_count.get(sid, 0) + 1

    rows = []
    for module in pkgutil.iter_modules(weapons_pkg.__path__):
        if module.name.startswith("_"):
            continue
        try:
            spec = importlib.import_module(f"auto_trade.weapons.{module.name}.manifest").SPEC
        except Exception:
            continue
        p = perf.get(spec.strategy_id)
        rows.append({
            "id": spec.strategy_id,
            "name": _WEAPON_KR.get(spec.strategy_id, spec.label),
            "family": _FAMILY_KR.get(spec.family, spec.family),
            "style": _STYLE_KR.get(spec.style, spec.style),
            "sides": "·".join(sorted(("롱" if s.value == "long" else "숏") for s in spec.supported_sides)),
            "regimes": "·".join(REGIME_KR.get(r.value, r.value) for r in sorted(spec.allowed_regimes, key=lambda x: x.value)),
            "active": spec.state.value == "active",
            "disabled_reason": spec.disabled_reason or None,
            "n": p["n"] if p else 0,
            "win_pct": round(p["wins"] / p["n"] * 100, 1) if p and p["n"] else None,
            "net_r": round(p["net_r"], 2) if p else None,
            "low_sample": (p["n"] < 20) if p else True,
            "queued": queue_count.get(spec.strategy_id, 0),
            "brief": briefs.get(spec.strategy_id),
            "backtests": scorecards.get(spec.strategy_id) or [],
            "history": history.get(spec.strategy_id) or [],
        })
    # 성적순(표본 있는 것 먼저 net-R 내림차순), 무표본은 이름순 뒤
    rows.sort(key=lambda r: (r["net_r"] is None, -(r["net_r"] or 0), r["id"]))
    return {"available": True, "count": len(rows), "rows": rows,
            "note": "무기 매니페스트 SSOT 인용 · 성적 = 실체결 net-R 합계(먼지 제외) · 대기 = 시나리오 큐(활성+대기)"}


# ── 성과 차트 시리즈 (구 대시보드 4종의 경량 추출) ────────────────────────────

def perf_series(reader) -> dict:
    account = reader.v3_account(50)
    if not account.get("available"):
        return {"available": False}
    daily = [
        {"date": d.get("date"), "pnl": d.get("pnl"), "cumulative": d.get("cumulative"), "segment": d.get("segment")}
        for d in (account.get("daily") or [])
    ]
    growth = account.get("growth") or {}
    mtm = account.get("mtm") or {}
    mtm_meta = mtm.get("meta") or {}
    growth_meta = growth.get("meta") or {}
    recon = (mtm.get("reconstruction_check") or {})
    return {
        "available": True,
        "daily": daily[-120:],
        "growth_curve": (growth.get("curve") or [])[-240:],
        "growth_benchmark": (growth.get("benchmark_btc") or [])[-240:],
        "underwater": (growth.get("underwater") or [])[-240:],
        "mtm_curve": (mtm.get("curve") or [])[-500:],
        "growth_label": growth.get("label"),
        # KPI·배지 (구 대시보드 meta의 앱 축약 — 판정 문장은 리더 인용, 재작성 금지)
        "kpi": {
            "final_equity": mtm_meta.get("final_equity"),
            "unrealized_now": mtm_meta.get("unrealized_now"),
            "max_drawdown_pct": mtm_meta.get("max_drawdown_pct"),
            "alpha_vs_btc_pct": growth_meta.get("alpha_vs_btc_pct"),
            "alpha_blank_reason": growth_meta.get("alpha_blank_reason"),
            "reconstruction_verified": recon.get("verified"),
        },
    }


# ── 방향 데이터 패널 (2026-08-02 대표님: "전부 착수 — 관찰탭 + AI 방향성") ─────────────
# 전 축 무키 공개 소스. 각 축 = {label, value(표시문자열), read(한글 해석), lean(long/short/neutral)}.
# lean 은 표시용 단순 규칙(임계는 각 축 read 에 명시) — 봇 판정·매매와 무관한 참고 표면.

_DERIBIT = "https://www.deribit.com/api/v2"
_DVOL_INDEX = {"BTCUSDT": "btcdvol_usdc", "ETHUSDT": "ethdvol_usdc"}
_DERIBIT_CCY = {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}
_QUADRANT_KR = {
    "new_longs": ("신규 매수 유입", "long"),
    "new_shorts": ("신규 매도 유입", "short"),
    "short_covering": ("숏 커버링(청산성 상승)", "neutral"),
    "long_liquidation": ("롱 청산(포지션 이탈)", "neutral"),
}
_FLOW_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "observations.sqlite3"


def _axis(label, value, read, lean="neutral", raw=None):
    """한 축 = 표시(label/value/read/lean) + 기록용 숫자 원값(raw — 나중 전략 수립·백테스트 조인축)."""
    return {"label": label, "value": value, "read": read, "lean": lean, "raw": raw}


def _basis_axis(symbol: str):
    d = _get_json(f"{_PUBLIC_REST}/fapi/v1/premiumIndex?symbol={symbol}")
    mark, index = float(d["markPrice"]), float(d["indexPrice"])
    # 결측=실패(0% 중립 위장 금지) — KeyError 가 _cached_or_failure 로 올라가 사유로 표면화된다.
    funding = float(d["lastFundingRate"])
    bp = (mark - index) / index * 1e4
    lean = "short" if bp > 5 else "long" if bp < -5 else "neutral"
    read = ("선물이 현물보다 비쌈(콘탱고) — 롱 과열 쪽" if bp > 5
            else "선물이 현물보다 쌈(백워데이션) — 공포·숏 우위 쪽" if bp < -5
            else "현물-선물 괴리 미미(±5bp 안)")
    axes = [_axis("현물-선물 괴리(basis)", f"{bp:+.1f}bp", read, lean, raw=bp)]
    f_lean = "short" if funding >= 0.0005 else "long" if funding <= -0.0005 else "neutral"
    f_read = ("롱이 비용을 내는 중(롱 크라우딩) — 역풍" if funding >= 0.0005
              else "숏이 비용을 내는 중(숏 크라우딩) — 역풍" if funding <= -0.0005
              else "펀딩 중립(±0.05% 안)")
    axes.append(_axis("펀딩비", f"{funding * 100:+.4f}%", f_read, f_lean, raw=funding))
    return axes


def _lsr_axes(symbol: str):
    axes = []
    g = _get_json(f"{_PUBLIC_REST}/futures/data/globalLongShortAccountRatio?symbol={symbol}&period=5m&limit=1")
    ratio = float(g[0]["longShortRatio"])
    lean = "short" if ratio >= 2.5 else "long" if ratio <= 0.4 else "neutral"
    read = ("개미 롱 극단(≥2.5) — 역발상 숏 신호권" if ratio >= 2.5
            else "개미 숏 극단(≤0.4) — 역발상 롱 신호권" if ratio <= 0.4
            else "롱/숏 계좌비 중립권")
    axes.append(_axis("개미 롱/숏 비율(LSR)", f"{ratio:.2f}", read, lean, raw=ratio))
    t = _get_json(f"{_PUBLIC_REST}/futures/data/topLongShortPositionRatio?symbol={symbol}&period=5m&limit=1")
    top = float(t[0]["longShortRatio"])
    if ratio <= 0 or top <= 0:
        # 비정상 비율을 괴리 0(정렬)으로 위장하지 않는다 — 실패 사유로 표면화.
        raise ValueError(f"non-positive LSR ratio (global={ratio}, top={top})")
    gap = math.log(ratio / top)
    g_read = ("개미가 상위 트레이더보다 롱에 몰림 — 개미 편향 경계" if gap > 0.15
              else "개미가 상위 트레이더보다 숏에 몰림 — 개미 편향 경계" if gap < -0.15
              else "개미-상위 포지션 정렬(괴리 작음)")
    axes.append(_axis("상위 트레이더 비율(top)", f"{top:.2f} · 괴리 {gap:+.2f}",
                      g_read, "neutral", raw=gap))
    return axes


def _dvol_axis(symbol: str):
    name = _DVOL_INDEX.get(symbol)
    if not name:
        return []
    d = _get_json(f"{_DERIBIT}/public/get_index_price?index_name={name}")
    dvol = float(d["result"]["index_price"])
    read = ("옵션시장 기대 변동성 높음(>60) — 급변 경계" if dvol > 60
            else "기대 변동성 낮음(<35) — 압축 후 확장 경계" if dvol < 35
            else "기대 변동성 보통")
    return [_axis("DVOL(옵션 기대변동성)", f"{dvol:.1f}", read, "neutral", raw=dvol)]


def _iv_spread_axis(symbol: str):
    """10% OTM 풋-콜 IV 스프레드 — 옵션 시장의 방향 공포 게이지(25Δ 스큐의 정직한 근사 라벨).

    만기 7~45일 인스트루먼트만, moneyness 풋 0.85~0.95 / 콜 1.05~1.15 의 mark_iv 평균 차.
    """
    ccy = _DERIBIT_CCY.get(symbol)
    if not ccy:
        return []
    d = _get_json(f"{_DERIBIT}/public/get_book_summary_by_currency?currency={ccy}&kind=option", timeout=10.0)
    rows = d.get("result") or []
    import time as _t
    now_ms = _t.time() * 1000
    puts, calls = [], []
    for row in rows:
        iv = row.get("mark_iv")
        under = row.get("underlying_price")
        name = str(row.get("instrument_name") or "")
        parts = name.split("-")
        if iv is None or not under or len(parts) != 4:
            continue
        try:
            strike = float(parts[2])
        except ValueError:
            continue
        creation = row.get("creation_timestamp") or now_ms
        del creation  # 만기는 이름의 날짜 — 정확 파싱 대신 moneyness 만으로도 프록시 성립
        m = strike / float(under)
        if parts[3] == "P" and 0.85 <= m <= 0.95:
            puts.append(float(iv))
        elif parts[3] == "C" and 1.05 <= m <= 1.15:
            calls.append(float(iv))
    if not puts or not calls:
        return []
    spread = sum(puts) / len(puts) - sum(calls) / len(calls)
    lean = "short" if spread > 5 else "long" if spread < -2 else "neutral"
    read = ("풋(하락 보험)이 비쌈 — 옵션시장 하락 공포" if spread > 5
            else "콜이 비쌈 — 옵션시장 상승 베팅 우위" if spread < -2
            else "풋-콜 균형")
    return [_axis("풋-콜 IV 스프레드(10% OTM)", f"{spread:+.1f}%p", read, lean, raw=spread)]


def _kimchi_axis(symbol: str):
    if symbol != "BTCUSDT":
        return []
    up = _get_json("https://api.upbit.com/v1/ticker?markets=KRW-BTC")[0]["trade_price"]
    # 공개 현물 시세 GET(무인증·무서명·주문 표면 0) — 정책 §2 "공개 마켓데이터 읽기 허용" 범위.
    # 김프 = 업비트 KRW가 ÷ (바이낸스 현물가 × USDKRW) − 1. desk 표시 전용.
    spot = float(_get_json("https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT")["price"])
    fx = _cached("usdkrw", 600.0, lambda: _yahoo_quote("KRW=X")) or {}
    rate = fx.get("price")
    if not rate:
        return []
    prem = (float(up) / (spot * float(rate)) - 1.0) * 100
    lean = "short" if prem > 5 else "long" if prem < -1 else "neutral"
    read = ("김프 과열(>5%) — 한국 리테일 탐욕, 고점 경계" if prem > 5
            else "역프(<-1%) — 리테일 공포, 바닥권 신호로 자주 언급" if prem < -1
            else "김프 평온(통상 0~3%)")
    return [_axis("김치프리미엄", f"{prem:+.2f}%", read, lean, raw=prem)]


def _fng_axis():
    d = _get_json("https://api.alternative.me/fng/?limit=1")
    rows = d.get("data") or []
    if not rows:
        raise ValueError("fng payload has no data rows")
    # 결측=실패(0=극단공포 위장 금지) — KeyError 가 실패 사유로 표면화된다.
    value = int(rows[0]["value"])
    row = rows[0]
    lean = "long" if value <= 20 else "short" if value >= 80 else "neutral"
    read = ("극단 공포(≤20) — 역발상 매수 구간으로 자주 언급" if value <= 20
            else "극단 탐욕(≥80) — 고점 경계" if value >= 80
            else f"{row.get('value_classification', '')} 구간")
    return [_axis("공포탐욕지수", f"{value}", read, lean, raw=float(value))]


def _oi_quadrant_axis(symbol: str):
    if not _FLOW_DB.exists():
        return []
    conn = sqlite3.connect(f"file:{_FLOW_DB}?mode=ro", uri=True, timeout=2.0)
    try:
        rows = conn.execute(
            "SELECT observed_at, open_interest, mark_price FROM flow_observations "
            "WHERE symbol=? AND open_interest IS NOT NULL AND mark_price IS NOT NULL "
            "ORDER BY observed_at DESC LIMIT 130",
            (symbol,),
        ).fetchall()
    finally:
        conn.close()
    if len(rows) < 2:
        return []
    latest = rows[0]
    hour_ago = next((r for r in rows if latest[0] - r[0] >= 3300), rows[-1])
    if latest[0] - hour_ago[0] < 600:
        return []
    d_oi = (latest[1] / hour_ago[1] - 1.0) * 100 if hour_ago[1] else 0.0
    d_px = (latest[2] / hour_ago[2] - 1.0) * 100 if hour_ago[2] else 0.0
    if abs(d_oi) < 0.05:
        quad, (kr, lean) = "flat", ("미결제 변화 미미", "neutral")
    else:
        quad = ("new_longs" if d_px >= 0 else "new_shorts") if d_oi > 0 else \
               ("short_covering" if d_px >= 0 else "long_liquidation")
        kr, lean = _QUADRANT_KR[quad]
    span_min = int((latest[0] - hour_ago[0]) / 60)
    return [_axis(
        "미결제약정×가격 4상한",
        f"OI {d_oi:+.2f}% · 가격 {d_px:+.2f}% ({span_min}분)",
        f"{kr} — OI 증가+가격 상승=신규 롱, OI 감소+가격 상승=숏 커버 등 4상한 해석 · 상한={quad}",
        lean,
        raw=d_oi,
    )]


def _cascade_axis(symbol: str):
    snapshot = _latest_snapshot(symbol)
    if not snapshot:
        return []
    try:
        evidence = json.loads(snapshot.get("condition_evidence") or "[]")
    except Exception:
        return []
    line = next((e for e in evidence if str(e).startswith("liquidation_cascade")), "")
    if not line:
        return []
    if "coverage=" in line:
        state = line.split("coverage=", 1)[1]
        return [_axis("청산 캐스케이드 감시", "피드 미관측", f"봇 감시 상태: {state} — 관측 불가 구간", "neutral")]
    return [_axis("청산 캐스케이드 감시", "감시 중", line, "neutral")]


# ── 구조·수급 축 (2026-08-03 신규 5종 — 전부 확정봉 공개 klines 기반) ──────────────────
_ICHIMOKU_TENKAN = 9
_ICHIMOKU_KIJUN = 26
_ICHIMOKU_SPAN_B = 52
_ICHIMOKU_SHIFT = 26
# 오늘 자리의 구름을 만들려면 26봉 전 시점에서 52봉 창을 볼 수 있어야 한다 → 52+26 = 78 확정봉.
_ICHIMOKU_MIN_BARS = _ICHIMOKU_SPAN_B + _ICHIMOKU_SHIFT


def _mid_channel(bars: list[dict], end_idx: int, window: int) -> float | None:
    """bars[end_idx-window+1 : end_idx+1] 의 (최고가+최저가)/2 — 일목 3선의 공통 원형."""
    start = end_idx - window + 1
    if start < 0 or end_idx < 0 or end_idx >= len(bars):
        return None
    chunk = bars[start:end_idx + 1]
    return (max(b["h"] for b in chunk) + min(b["l"] for b in chunk)) / 2.0


def _ichimoku_axis(symbol: str):
    """일목균형표 구도(1d) — 오늘 자리의 구름은 **26봉 전 계산분**이다(선행 변위).

    변위 정렬: 선행스팬 A/B 는 계산 시점보다 26봉 *앞*에 그려진다. 따라서 "오늘 종가가 구름
    위/아래인가"를 판정하려면 오늘 창이 아니라 인덱스 ``len-1-26`` 에서 계산한 값을 써야 한다.
    현재 창으로 계산하면 오늘 데이터로 오늘 구름을 만드는 셈이고, 그것이 미래 누설이다.
    """
    bars = _daily_bars(symbol)
    if len(bars) < _ICHIMOKU_MIN_BARS:
        return []
    last_idx = len(bars) - 1
    close = bars[last_idx]["c"]
    tenkan = _mid_channel(bars, last_idx, _ICHIMOKU_TENKAN)
    kijun = _mid_channel(bars, last_idx, _ICHIMOKU_KIJUN)
    past_idx = last_idx - _ICHIMOKU_SHIFT  # 오늘 구름의 '계산 시점' 봉 (26봉 전)
    span_a_parts = (
        _mid_channel(bars, past_idx, _ICHIMOKU_TENKAN),
        _mid_channel(bars, past_idx, _ICHIMOKU_KIJUN),
    )
    span_b = _mid_channel(bars, past_idx, _ICHIMOKU_SPAN_B)
    if not all(_finite(x) for x in (close, tenkan, kijun, span_b, *span_a_parts)) or close <= 0:
        return []
    span_a = (span_a_parts[0] + span_a_parts[1]) / 2.0
    top, bottom = max(span_a, span_b), min(span_a, span_b)
    raw = (close - (span_a + span_b) / 2.0) / close
    if not _finite(raw):
        return []
    if close > top:
        lean, position = "long", "구름 위"
    elif close < bottom:
        lean, position = "short", "구름 아래"
    else:
        lean, position = "neutral", "구름 안"
    tk_state = ("전환선>기준선(단기 우위)" if tenkan > kijun else "전환선≤기준선(단기 열위)")
    read = (
        f"{position} · {tk_state} — 전환 {_fmt_px(tenkan)} / 기준 {_fmt_px(kijun)} · "
        f"구름 {_fmt_px(bottom)}~{_fmt_px(top)}(26봉 전 계산분이 오늘 자리에 놓인 값) · "
        "추세 필터 용도 — 방향 알파 아님(Deng 2021 · Vietnam 2022: 단독 초과수익 미확인)"
    )
    return [_axis("일목 구도(1d)", f"{position} · 구름중앙 대비 {raw * 100:+.2f}%",
                  read, lean, raw=raw)]


_DONCHIAN_WINDOW = 20


def _donchian_axis(symbol: str):
    """돈치안 20일 채널 위치(1d) — 상/하단은 **직전 20봉**(현재 봉 제외, Turtle 표준).

    현재 봉을 창에 넣으면 오늘 고가가 스스로 상단이 되어 돌파가 영원히 성립하지 않는다.
    위치값은 채널 폭 대비 종가 위치이며 1 초과 = 상단 밖(돌파), 0 미만 = 하단 밖(이탈)이다
    — 돌파 크기를 잃지 않으려 클램프하지 않는다.
    """
    bars = _daily_bars(symbol)
    if len(bars) < _DONCHIAN_WINDOW + 1:
        return []
    window = bars[-(_DONCHIAN_WINDOW + 1):-1]
    upper = max(b["h"] for b in window)
    lower = min(b["l"] for b in window)
    close = bars[-1]["c"]
    span = upper - lower
    if not all(_finite(x) for x in (upper, lower, close)) or span <= 0 or close <= 0:
        return []
    raw = (close - lower) / span
    if not _finite(raw):
        return []
    if close > upper:
        lean, state = "long", "직전 20일 상단 돌파 마감"
    elif close < lower:
        lean, state = "short", "직전 20일 하단 이탈 마감"
    else:
        lean, state = "neutral", "채널 내부"
    read = (
        f"{state} — 상단 {_fmt_px(upper)} / 하단 {_fmt_px(lower)} · 종가 {_fmt_px(close)} "
        f"(채널 폭 {span / close * 100:.2f}%) · 20일 채널 돌파는 BTC 일봉 추세지표 중 "
        "유일하게 살아남은 축(Gerritsen 2020) · 위치 1 초과=상단 밖, 0 미만=하단 밖"
    )
    return [_axis("돈치안 20일 위치(1d)", f"{raw * 100:.0f}% · {state}", read, lean, raw=raw)]


_CVD_BARS = 24


def _normalized_delta(bars: list[dict]) -> float | None:
    """봉 묶음의 정규화 taker 델타 = Σ(2·takerBuy − volume) ÷ Σvolume ∈ [-1, 1].

    봉 델타 식은 봇 SSOT 와 동일하다(00_auto_trade/src/auto_trade/observe/indicators.py:167-181
    ``bar_taker_delta`` — 거래소가 taker BUY 만 주므로 sells = volume − takerBuy). taker 집계가
    빠진 봉이 하나라도 있으면 ``None``: 0 으로 메우면 '완전 균형 봉'이라고 거짓말하는 것이다
    (같은 파일 :184-196 ``cumulative_volume_delta`` 의 태도).
    """
    total_delta = 0.0
    total_volume = 0.0
    for bar in bars:
        taker = bar.get("taker_buy")
        volume = bar.get("v")
        if not _finite(taker) or not _finite(volume) or volume < 0:
            return None
        total_delta += 2.0 * float(taker) - float(volume)
        total_volume += float(volume)
    if total_volume <= 0:
        return None
    value = total_delta / total_volume
    return value if _finite(value) else None


def _spot_cvd_axis(symbol: str):
    """현물 CVD(1h) — 최근 24개 확정 1시간봉의 현물 taker 순매수 비중."""
    bars = _spot_hourly_bars(symbol)
    if len(bars) < _CVD_BARS:
        return []
    value = _normalized_delta(bars[-_CVD_BARS:])
    if value is None:
        return []
    read = (
        f"최근 {_CVD_BARS}시간 현물 체결의 순매수 비중 {value * 100:+.1f}% "
        "(+면 시장가 매수 우위, −면 매도 우위) · 선물이 아닌 현물 수급이라 레버리지 없는 "
        "실수요 쪽 신호로 읽는다 · 이 데스크에서 가격 다이버전스 검정 0건 — 기록용"
    )
    return [_axis("현물 CVD(1h)", f"{value * 100:+.1f}%", read, "neutral", raw=value)]


def _cvd_gap_axis(symbol: str):
    """현물−선물 정규화 CVD 차 — 양쪽 공통 봉 시각 24개의 같은 창에서만 계산한다."""
    spot_bars = {b["t"]: b for b in _spot_hourly_bars(symbol)}
    perp_bars = {b["t"]: b for b in _perp_hourly_bars(symbol)}
    window = sorted(set(spot_bars) & set(perp_bars))[-_CVD_BARS:]
    if len(window) < _CVD_BARS:
        return []
    spot_value = _normalized_delta([spot_bars[t] for t in window])
    perp_value = _normalized_delta([perp_bars[t] for t in window])
    if spot_value is None or perp_value is None:
        return []
    gap = spot_value - perp_value
    if not _finite(gap):
        return []
    read = (
        f"현물 {spot_value * 100:+.1f}% vs 선물 {perp_value * 100:+.1f}% "
        f"(같은 {_CVD_BARS}시간 창) · 양수면 현물 매수가 선물보다 강함(실수요 주도), "
        "음수면 선물 레버리지 주도 · 이 데스크에서 검정 0건 — 기록용"
    )
    return [_axis("현물-선물 CVD 괴리(1h)", f"{gap * 100:+.1f}%p", read, "neutral", raw=gap)]


_GK_LOG_TERM = 2.0 * math.log(2.0) - 1.0
_TOD_MIN_BUCKET_SAMPLES = 20


def _gk_variance(bar: dict) -> float | None:
    """Garman-Klass 봉 분산 = 0.5·ln(H/L)² − (2ln2−1)·ln(C/O)² (1980 추정량).

    수식 SSOT = ``auto_trade.observe.indicators.garman_klass_variance`` — 그쪽은 검증된
    ``CandleBar`` 전용이라(불변식이 H≥max(O,C) 등을 보장) raw REST dict 를 받는 이 데스크
    래퍼가 입력 검증(`_finite`·양수)을 대신 진다. 수식·상수(2ln2−1)는 동일해야 하며,
    수식을 고치면 양쪽을 함께 고친다(교차 참조 잠금, 2026-08-04 grok T1 #12)."""
    values = (bar.get("o"), bar.get("h"), bar.get("l"), bar.get("c"))
    if not all(_finite(x) and float(x) > 0 for x in values):
        return None
    o, h, l, c = (float(x) for x in values)
    variance = 0.5 * math.log(h / l) ** 2 - _GK_LOG_TERM * math.log(c / o) ** 2
    return variance if _finite(variance) else None


def _tod_gk_profile(bars: list[dict]) -> dict[int, float] | None:
    """UTC 시각(0~23) → 평균 GK 분산. 24버킷이 다 차고 버킷당 표본 ≥20 일 때만 반환한다
    (표본이 얕은 버킷이 섞이면 백분위가 표본잡음의 순위가 된다)."""
    buckets: dict[int, list[float]] = {}
    for bar in bars:
        variance = _gk_variance(bar)
        if variance is None or not _finite(bar.get("t")):
            continue
        hour = datetime.fromtimestamp(bar["t"] / 1000.0, timezone.utc).hour
        buckets.setdefault(hour, []).append(variance)
    if len(buckets) < 24:
        return None
    if min(len(v) for v in buckets.values()) < _TOD_MIN_BUCKET_SAMPLES:
        return None
    return {hour: sum(v) / len(v) for hour, v in buckets.items()}


def _midrank_percentile(values: list[float], target: float) -> float | None:
    """midrank 백분위(0~100) — 본체는 봇 SSOT ``observe.indicators.midrank_percentile`` 위임.

    빈 입력 계약만 데스크가 더 엄격하다: 봇은 레거시 패리티로 50.0 을 반환하지만(호출부가
    min-sample 게이트로 방어) 데스크는 ``None``(0.0≠미상 — 빈 분포에 중위 백분위를 제조하지
    않는다). 이 앞단 가드 뒤로는 한 정의만 존재한다(중복 수식 제거, 2026-08-04 grok T1 #12)."""
    if not values:
        return None
    from auto_trade.observe.indicators import midrank_percentile

    return midrank_percentile(values, target)


def _tod_volatility_axis(symbol: str):
    """시간대 변동성(30d) — 30일 1시간봉 GK 분산의 UTC 24버킷 프로파일에서 현재 시각의 백분위."""
    profile = _tod_gk_profile(_perp_hourly_bars(symbol))
    if not profile:
        return []
    hour = datetime.now(timezone.utc).hour
    current = profile.get(hour)
    if not _finite(current):
        return []
    raw = _midrank_percentile(list(profile.values()), current)
    if not _finite(raw):
        return []
    level = "높은" if raw >= 70 else "낮은" if raw <= 30 else "평범한"
    peak_hour = max(profile, key=lambda h: profile[h])
    read = (
        f"최근 30일 1시간봉의 Garman-Klass 분산을 UTC 시각 24버킷으로 평균한 프로파일에서 "
        f"현재 {hour:02d}시(UTC)는 {level} 변동성 구간(백분위 {raw:.0f}) · 이 심볼의 최고 변동 "
        f"시각 = {peak_hour:02d}시 UTC · 문헌 정점 16-17 UTC(Eross 2019 · Hansen 2024, 미국 장중) "
        "· 변동성은 방향이 아니라 크기 — 기울기 집계에 넣지 않는다(중립 고정)"
    )
    return [_axis("시간대 변동성(30d)", f"{hour:02d}시 UTC · 백분위 {raw:.0f}",
                  read, "neutral", raw=raw)]


_DIRPANEL_TTL = 120.0


def direction_panel(symbol: str = "BTCUSDT") -> dict:
    """방향 데이터 전 축 수집(무키 공개 소스) — 축별 실패는 그 축만 사유와 함께 표기(숨김 금지).

    2026-08-03: 이 docstring 이 거짓이었다 — 축 수집은 `_cached` 를 탔고 그 함수가 producer
    예외를 삼켜 ``None`` 을 캐시했기 때문에 아래 failures 가 영원히 비어 있었다(실패가 '축이
    그냥 안 뜬 화면'으로 위장). 이제 `_cached_or_failure` 를 타고 실패 사유를 실제로 싣는다.
    """
    collectors = [
        ("basis", "현물-선물 괴리·펀딩", lambda: _basis_axis(symbol)),
        ("lsr", "롱/숏 비율", lambda: _lsr_axes(symbol)),
        ("dvol", "옵션 기대변동성", lambda: _dvol_axis(symbol)),
        ("iv_spread", "풋-콜 IV 스프레드", lambda: _iv_spread_axis(symbol)),
        ("kimchi", "김치프리미엄", lambda: _kimchi_axis(symbol)),
        ("fng", "공포탐욕지수", _fng_axis),
        ("oi_quadrant", "미결제약정 4상한", lambda: _oi_quadrant_axis(symbol)),
        ("cascade", "청산 캐스케이드", lambda: _cascade_axis(symbol)),
        ("ichimoku", "일목 구도", lambda: _ichimoku_axis(symbol)),
        ("donchian", "돈치안 20일", lambda: _donchian_axis(symbol)),
        ("spot_cvd", "현물 CVD", lambda: _spot_cvd_axis(symbol)),
        ("cvd_gap", "현물-선물 CVD 괴리", lambda: _cvd_gap_axis(symbol)),
        ("tod_vol", "시간대 변동성", lambda: _tod_volatility_axis(symbol)),
    ]
    axes, failures = [], []
    for key, name, fn in collectors:
        result = _cached_or_failure(f"dirpanel:{key}:{symbol}", fn, ttl=_DIRPANEL_TTL)
        if isinstance(result, _CollectFailure):
            failures.append(f"{name}: {result.reason}")
            continue
        axes.extend(result or [])
    longs = sum(1 for a in axes if a["lean"] == "long")
    shorts = sum(1 for a in axes if a["lean"] == "short")
    tilt = ("롱 기울기" if longs > shorts else "숏 기울기" if shorts > longs else "중립")
    return {
        "available": bool(axes),
        "axes": axes,
        "tally": {"long": longs, "short": shorts,
                  "neutral": sum(1 for a in axes if a["lean"] == "neutral")},
        "tilt": tilt,
        "failures": failures,
        "feed": direction_feed_stats(),
        "note": "전 축 무키 공개 데이터 · 표시/AI 판독용 — 봇 매매 판정과 무관",
    }


# ── 방향 데이터 영구 기록 (2026-08-02 대표님: "데이터만 남겨줘 실시간으로 — 나중에 GPU 업글
# 후 이 데이터로 전략 수립·시나리오·진입 배선") ──────────────────────────────────────────
# append-only sqlite 시계열. raw(숫자 원값)가 후속 학습·백테스트 조인축이고, 표시 문자열은
# 사람 검수용 사본이다. 기록 주체 = desk 백그라운드 데몬(crypto_desk._direction_recorder_loop).
_DIRECTION_FEED_DB = PROJECT_ROOT / "data" / "direction_feed" / "direction_feed.sqlite3"


def record_direction_feed(symbol: str, panel: dict) -> int:
    """패널 1회 수집분을 시계열 원장에 append — 반환 = 이번에 쓴 행 수."""
    _DIRECTION_FEED_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DIRECTION_FEED_DB), timeout=5.0)
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS direction_axes (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                observed_at REAL NOT NULL,
                symbol TEXT NOT NULL,
                axis TEXT NOT NULL,
                raw REAL,
                value_text TEXT NOT NULL,
                lean TEXT NOT NULL,
                read TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_direction_axes_sym_t "
            "ON direction_axes(symbol, axis, observed_at)"
        )
        now = time.time()
        rows = [
            (now, symbol, a["label"], a.get("raw"), a["value"], a["lean"], a["read"])
            for a in (panel.get("axes") or [])
        ]
        conn.executemany(
            "INSERT INTO direction_axes (observed_at, symbol, axis, raw, value_text, lean, read) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def direction_feed_stats() -> dict:
    """기록 현황(관찰탭 표시용) — 총 행수·최근 기록 시각."""
    if not _DIRECTION_FEED_DB.exists():
        return {"rows": 0, "last_at": None}
    conn = sqlite3.connect(f"file:{_DIRECTION_FEED_DB}?mode=ro", uri=True, timeout=2.0)
    try:
        total, last = conn.execute(
            "SELECT COUNT(*), MAX(observed_at) FROM direction_axes"
        ).fetchone()
        return {"rows": int(total or 0), "last_at": last}
    except sqlite3.OperationalError:
        return {"rows": 0, "last_at": None}
    finally:
        conn.close()


# ── 자연어 초안 → 백테스트 번들 생성기 (2026-08-04 R④ — 초안 큐의 "생성기 연결 대기" 해소) ──
_BUNDLE_GEN_MODEL = "qwen2.5:14b"
_BUNDLES_DIR = PROJECT_ROOT / "data" / "replay" / "bundles"
_BUNDLE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _arsenal_specs() -> dict:
    """무기고 SPEC 요약(id → {label, style, sides, parameter keys}) — 조립 1회 캐시(불변 코드 기준).

    생성기의 두 용도: ①프롬프트에 실존 전략·선언 파라미터만 제시 ②산출 번들의 strategy_id·
    parameter_overrides 를 SPEC 로 선제 검증(드라이버 fail-closed 의 앞단 정직 오류).
    """
    def _produce():
        from auto_trade.app.composition import assemble_weapons
        weapons = assemble_weapons()
        out = {}
        for spec in weapons.strategy_registry.active_specs:
            out[spec.strategy_id] = {
                "label": spec.label,
                "style": spec.style,
                "sides": "/".join(sorted(s.value for s in spec.supported_sides)),
                "parameters": sorted(spec.parameters.keys()),
            }
        return out
    return _cached("arsenal_specs", 600.0, _produce) or {}


def generate_bundle_from_draft(draft_id: int, draft_text: str) -> dict:
    """자연어 초안 1건 → WEAPON_FORMAT §4 번들 JSON 생성·검증·저장.

    로컬 ollama 전용(유출 0). 검증은 3겹 fail-closed: ①LLM 출력 JSON 파싱 ②실물
    ``replay/bundle.bundle_from_document``(모르는 키·타입·no-retreat·오름차순 전부 거절)
    ③무기고 SPEC 대조(strategy_id 실존 + overrides 키가 선언된 파라미터인지). 실패는 사유
    문자열로 반환한다 — 거짓 성공 없음. 생성 기록은 초안 큐 JSONL 에 append(파생 view 재료).
    """
    text = (draft_text or "").strip()
    if not text:
        return {"error": "빈 초안"}
    specs = _arsenal_specs()
    if not specs:
        return {"error": "무기고 SPEC 로드 실패 — 번들 검증 불가라 생성을 거부합니다"}
    menu = "\n".join(
        f"- {sid}: {v['label']} · style={v['style']} · sides={v['sides']} · parameters={v['parameters']}"
        for sid, v in sorted(specs.items())
    )
    prompt = (
        "너는 암호화폐 선물 봇의 백테스트 번들 작성기다. 아래 '전략 초안'을 읽고, 보유 무기 중"
        " 가장 맞는 전략 하나를 골라 번들 JSON 을 만들어라.\n\n"
        "## 출력 규격 (JSON 오브젝트 **만** 출력 — 설명·코드펜스 금지)\n"
        '{"bundle_id": "<영문-숫자-하이픈 슬러그>", "strategy_id": "<보유 무기 id 그대로>",'
        ' "notes": "<초안 요지 1문장(한국어)>", "parameter_overrides": {},'
        ' "playbook": {"playbook_id": "<슬러그>", "steps": [...]}}\n'
        "## 규칙\n"
        "- **전략 선택은 초안의 방향과 성격이 맞아야 한다**: 롱 초안이면 sides 에 long 이 있는 전략만,"
        " 눌림(pullback) 초안이면 pullback 계열을 우선한다. 이름만 비슷한 반대 방향 전략 금지.\n"
        "- steps 액션 어휘는 정확히 2개: partial_exit(trigger_r, fraction) · move_stop(trigger_r, stop_to_r)\n"
        "- trigger_r 오름차순 · partial_exit fraction 합 < 1\n"
        "- move_stop 의 stop_to_r 는 **반드시 그 trigger_r 보다 작아야 한다**(본절 = stop_to_r 0.0).\n"
        '  예: 1R 에서 30% 익절 + 본절 = [{"action":"partial_exit","trigger_r":1.0,"fraction":0.3},'
        ' {"action":"move_stop","trigger_r":1.5,"stop_to_r":0.0}]\n'
        "- parameter_overrides 키는 그 전략의 parameters 목록에 있는 것만, 확신 없으면 빈 객체 {}\n"
        "- 초안이 관리(익절/본절/분할)를 말하지 않으면 steps=[] 로 두어라(순수 전략 재생)\n\n"
        f"## 보유 무기\n{menu}\n\n## 전략 초안 (#{draft_id})\n{text}\n"
    )
    body = json.dumps({
        "model": _BUNDLE_GEN_MODEL, "prompt": prompt, "stream": False, "format": "json",
        "options": {"temperature": 0.1, "num_predict": 700},
    }).encode()
    try:
        request = urllib.request.Request(
            _OLLAMA_URL, data=body, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=180.0) as resp:
            raw = (json.loads(resp.read().decode("utf-8")).get("response") or "").strip()
    except Exception as exc:
        return {"error": f"로컬 LLM 호출 실패({type(exc).__name__}) — ollama 가 떠 있는지 확인"}
    if raw.startswith("```"):
        raw = raw.strip("`\n")
        raw = raw[raw.index("{"):] if "{" in raw else raw
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        return {"error": f"LLM 출력이 JSON 이 아님: {exc}", "raw_head": raw[:200]}

    # ③ 무기고 SPEC 선제 대조 — 드라이버 거절을 여기서 정직한 문장으로 앞당긴다.
    sid = str(doc.get("strategy_id") or "")
    if sid not in specs:
        return {"error": f"strategy_id '{sid}' 는 보유 무기가 아님", "raw_head": raw[:200]}
    declared = set(specs[sid]["parameters"])
    overrides = doc.get("parameter_overrides") or {}
    if not isinstance(overrides, dict):
        return {"error": f"parameter_overrides 는 객체여야 함 (수신 타입: {type(overrides).__name__})"}
    unknown = sorted(set(overrides.keys()) - declared)
    if unknown:
        return {"error": f"선언되지 않은 파라미터 오버라이드 {unknown} — {sid} 의 parameters 만 가능"}
    # capability handshake (codex T2 S2): replay driver 는 무기-파라미터 오버라이드 축이
    # 미배선이라 non-empty overrides 번들을 전부 거절한다(driver.py:498-501) — 생성 성공
    # 후 실행에서 반드시 죽는 번들을 만들지 않고, 여기서 같은 사실을 정직하게 앞당긴다.
    if overrides:
        return {
            "error": "parameter_overrides 는 아직 replay 가 소비하지 못함(무기-파라미터 축 미배선)"
            " — 빈 객체 {} 로 다시 생성하거나 오버라이드 없이 초안을 표현하세요",
        }

    # ② 실물 검증 — 실패는 실물 예외 문장 그대로(자리 포함).
    try:
        from auto_trade.replay.bundle import bundle_from_document
        bundle = bundle_from_document(doc)
    except Exception as exc:
        return {"error": f"번들 검증 거절: {exc}", "raw_head": raw[:300]}

    slug = _BUNDLE_ID_RE.sub("-", bundle.bundle_id).strip("-") or f"draft-{draft_id}"
    _BUNDLES_DIR.mkdir(parents=True, exist_ok=True)
    # 원자적 생성("x") — ThreadingHTTPServer 동시 동일 slug 요청이 exists()/write 사이에서
    # 서로를 덮어쓰는 경쟁을 봉합(codex T2 S3).
    path = _BUNDLES_DIR / f"{slug}.json"
    n = 2
    while True:
        try:
            with path.open("x", encoding="utf-8") as fh:
                fh.write(json.dumps(doc, ensure_ascii=False, indent=2))
            break
        except FileExistsError:
            path = _BUNDLES_DIR / f"{slug}-{n}.json"
            n += 1
    return {
        "ok": True, "bundle_id": bundle.bundle_id, "strategy_id": sid,
        "file": path.name, "steps": len(doc.get("playbook", {}).get("steps") or []),
        "note": "번들 저장됨 — 백테스트 실행의 '번들' 드롭다운에서 선택",
    }


_OLLAMA_URL = "http://localhost:11434/api/generate"
_DIRECTION_AI_MODEL = "qwen2.5:14b"


def direction_ai(symbol: str, panel: dict, extras: dict) -> dict:
    """방향 데이터 전 축 + 관찰 스냅샷을 로컬 LLM 에 넣어 한국어 방향성 판독을 받는다.

    로컬 ollama 전용(유출 0) · 실패 = blank_reason 정직 표기 · 판독은 참고 서술이지
    봇 판정이 아니다(캐비앳 고정 — desk_brief 와 같은 규율).
    """
    def _produce():
        packet = {
            "symbol": symbol,
            "axes": [{k: a[k] for k in ("label", "value", "read", "lean")} for a in panel.get("axes") or []],
            "tally": panel.get("tally"),
            "momentum_rsi": extras.get("momentum"),
            "regime": ((extras.get("direction") or {}).get("regime")
                       if isinstance(extras.get("direction"), dict) else None),
            "bot_plan_side": (extras.get("plan") or {}).get("side"),
        }
        prompt = (
            "너는 암호화폐 선물 데스크의 시니어 애널리스트다. 아래 JSON은 "
            f"{symbol} 의 방향 데이터 전 축이다(수급·파생·옵션·심리·구조).\n"
            "한국어로 5문장 이내: ①현재 기울기(롱/숏/관망)와 확신도(낮음/중간/높음) "
            "②그 근거가 되는 축 2~3개를 값과 함께 ③반대 방향이 맞을 조건 1개. "
            "과장 금지, 데이터에 없는 값 언급 금지.\n\n" + json.dumps(packet, ensure_ascii=False)
        )
        body = json.dumps({
            "model": _DIRECTION_AI_MODEL, "prompt": prompt, "stream": False,
            "options": {"temperature": 0.2, "num_predict": 400},
        }).encode()
        request = urllib.request.Request(
            _OLLAMA_URL, data=body, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=90.0) as resp:
            out = json.loads(resp.read().decode("utf-8"))
        text = (out.get("response") or "").strip()
        if not text:
            return {"available": False, "blank_reason": "빈 응답"}
        return {"available": True, "text": text, "model": _DIRECTION_AI_MODEL,
                "caveat": "로컬 AI 참고 서술 — 봇 판정·매매와 무관"}

    try:
        return _cached(f"dir_ai:{symbol}", 300.0, _produce) or \
            {"available": False, "blank_reason": "생성 실패(캐시 미적중)"}
    except Exception as exc:
        return {"available": False, "blank_reason": f"로컬 AI 미가동 또는 오류: {type(exc).__name__}"}


__all__ = ["SYMBOLS", "direction_ai", "direction_panel", "markets_payload",
           "observe_payload", "perf_series"]


# ── 셀 졸업 승인 큐 (졸업 루프 완결 2026-08-05 — 대표님 "관리 페이지에 띄우고 승인 버튼") ──
# 생산 = 봇의 record-only proof lane(evaluate_graduation_candidates → learning.sqlite3 proposals).
# 이 데스크는 그 제안을 quoted 로 보여주고(재유도 금지 — 거울 도리), 승인 버튼이 눌리면
# 캘리브레이션 store 의 승인 apply(record_monotonicity_verification)를 부른다. 적용 시점에
# store 가 digest 일치·게이트를 재검증하므로 낡은 승인은 proof row 만 남는 무해 no-op 이다.

# ⚠️ latent 결합(grok S2): 데스크와 봇 둘 다 CalibrationConfig **코드 기본값**을 쓴다 —
# 어느 한쪽만 dial 을 바꾸면 config digest 가 갈려 "승인 성공·lookup 무효"의 침묵 불일치가
# 된다. dial 변경은 반드시 양쪽 동시(코드 기본값 한 곳 수정)여야 한다.
_GRAD_LEARNING_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "learning.sqlite3"
_GRAD_CALIBRATION_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "calibration.sqlite3"


def _grad_live_transitions() -> dict[tuple, str]:
    """현행(라이브) 셀별 최신 전이 상태 — sqlite ro 직독(전이 원장 quoted)."""
    out: dict[tuple, str] = {}
    with sqlite3.connect(f"file:{_GRAD_CALIBRATION_DB}?mode=ro", uri=True) as connection:
        rows = connection.execute(
            """
            SELECT strategy_id, regime, side, style, state FROM calibration_transitions
            ORDER BY observed_at ASC, id ASC
            """
        ).fetchall()
    for strategy_id, regime, side, style, state in rows:
        out[(strategy_id, regime, side, style)] = state
    return out


def graduation_queue() -> dict:
    """승인 큐 payload — 셀별 최신 제안(현행 계약 digest 로 필터) + 라이브 상태 주석."""
    def produce():
        from auto_trade.learn.calibration import CalibrationConfig, SqliteCalibrationStore
        from auto_trade.learn.graduation_proposals import SqliteGraduationProposalStore

        if not _GRAD_LEARNING_DB.exists():
            return {"available": False, "reason": "learning.sqlite3 미생성(봇 미가동)", "proposals": []}
        calibration_store = SqliteCalibrationStore(_GRAD_CALIBRATION_DB)
        proposals_store = SqliteGraduationProposalStore(_GRAD_LEARNING_DB)
        candidates = proposals_store.proposals(
            config_digest=calibration_store.config_digest,
            code_digest=calibration_store.code_digest,
            limit=200,
        )
        live = _grad_live_transitions() if _GRAD_CALIBRATION_DB.exists() else {}
        seen: set[tuple] = set()
        rows: list[dict] = []
        for candidate in candidates:  # newest-first — 셀당 최신 1건
            key = (
                candidate.strategy_id,
                candidate.regime,
                candidate.side.value,
                candidate.style,
            )
            if key in seen:
                continue
            seen.add(key)
            live_state = live.get(key, "bootstrap")
            rows.append(
                {
                    "cell": {
                        "strategy_id": candidate.strategy_id,
                        "regime": candidate.regime,
                        "side": candidate.side.value,
                        "style": candidate.style,
                    },
                    "proposed_state": candidate.proposed_state,
                    "proposal_time_state": candidate.current_state,
                    "live_state": live_state,
                    # 이미 반영 = 라이브 상태가 제안 목표와 같음(승인됐거나 기계가 강등 처리)
                    "already_applied": live_state == candidate.proposed_state,
                    "eligible": candidate.eligible,
                    "monotonicity_verified": candidate.monotonicity_verified,
                    "n_eff": round(candidate.n_eff, 2),
                    "observation_count": candidate.observation_count,
                    "raw_net_r": round(candidate.raw_net_r, 4),
                    "shrunk_net_r": round(candidate.shrunk_net_r, 4),
                    "shrunk_lcb": round(candidate.shrunk_lcb, 4),
                    "band": candidate.band,
                    "gate_failures": list(candidate.gate_failures),
                    "as_of": candidate.as_of.isoformat(),
                    # 승인 버튼이 그대로 POST 하는 quoted 필드 — 판정 입력이 아니라
                    # 서버 재계산과의 바인딩 검증 대상(grok S1: verified 류 신뢰 입력 0)
                    "apply_payload": {
                        "strategy_id": candidate.strategy_id,
                        "regime": candidate.regime,
                        "side": candidate.side.value,
                        "style": candidate.style,
                        "evidence_digest": candidate.evidence_digest,
                    },
                }
            )
        return {"available": True, "proposals": rows}

    return _cached_or_failure("graduation_queue", produce, ttl=10.0)


def graduation_apply(payload: dict) -> dict:
    """승인 apply — 대표님 버튼의 유일한 실행부.

    판정은 전부 store 의 :meth:`apply_graduation_approval` 이 **서버 재계산**한다(grok S1
    봉합 — 클라이언트 payload 의 verified/digest 는 신뢰 입력이 아니라 바인딩 검증 대상).
    단조성 실패·통계 미달·표본 이동·위조 digest 전부 명시 거부되고 durable 부작용 0."""
    from auto_trade.learn.calibration import SqliteCalibrationStore
    from auto_trade.scenario.edge import CellKey
    from auto_trade.strategy.models import Side as _Side

    try:
        strategy_id = str(payload["strategy_id"]).strip()
        regime = str(payload["regime"]).strip()
        side = _Side(str(payload["side"]))
        style = str(payload["style"]).strip()
        evidence_digest = str(payload["evidence_digest"]).strip()
    except (KeyError, ValueError, TypeError) as exc:
        return {"ok": False, "error": f"잘못된 승인 payload: {type(exc).__name__}: {exc}"}
    if not strategy_id or not regime or not style or not evidence_digest:
        return {"ok": False, "error": "빈 필드가 있습니다"}
    cell_key = CellKey(strategy_id=strategy_id, regime=regime, side=side, style=style)
    store = SqliteCalibrationStore(_GRAD_CALIBRATION_DB)

    def _proposal_exists(digest: str) -> bool:
        # 승인 원장 바인딩(codex S1): record-only 제안 원장에 이 digest 의 제안이 실재해야
        # 한다 — 현행 계약(config/code digest)으로 필터된 제안만 유효(구 dial 제안 배제).
        from auto_trade.learn.graduation_proposals import SqliteGraduationProposalStore

        if not _GRAD_LEARNING_DB.exists():
            return False
        return any(
            candidate.evidence_digest == digest
            for candidate in SqliteGraduationProposalStore(_GRAD_LEARNING_DB).proposals(
                config_digest=store.config_digest,
                code_digest=store.code_digest,
            )
        )

    try:
        state = store.apply_graduation_approval(
            cell_key,
            evidence_digest=evidence_digest,
            observed_at=datetime.now(timezone.utc),
            proposal_exists=_proposal_exists,
        )
    except ValueError as exc:
        return {"ok": False, "error": f"적용 거부: {exc}"}
    armed = state == "armed_tiered"
    with _CACHE_LOCK:
        _CACHE.pop("graduation_queue", None)  # 다음 조회가 즉시 새 상태를 본다
    return {
        "ok": True,
        "state": state,
        "armed": armed,
        "note": (
            "승인 적용 — 셀 armed_tiered (다음 진입부터 tiered 사이징)"
            if armed
            else f"승인 처리됨 — 현재 상태 {state}"
        ),
    }
