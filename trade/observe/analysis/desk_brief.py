"""크립토 데스크 해석 브리핑 producer — 봇 산출 사실을 로컬 LLM이 데스크 리포트체로 해석(표시 전용).

STOCKBOT_V3 `interpretation_brief.py`(2026-07-19 owner 거울 원칙) 이식 — 크립토 적응:
- **입력 = 봇이 이미 영속한 사실만**: data/state/{market_brief,daily_bias,news_feed}.json
  + 오프라인 일정(_ALL_FOMC/_ALL_CPI/_ALL_NFP). 해석이 화면에 없는 사실을 참조할 수 없음(거울 정합).
- **LLM = Advisor only**: 해석문 생성만. 매매 결정·게이트 무접촉. 배관 = 기존
  `trade.learn.ai_native.llm_client.generate_json(ModelRole.RESEARCH)`(로컬 ollama qwen2.5:7b) 재사용 —
  신설 배관 0(재사용 우선).
- **환각 차단**: news_notes 는 입력 헤드라인과 매칭될 때만 채택(발명 드롭). 스키마 불일치 = 전체
  드롭 + 구 브리핑 유지(부분 신뢰 금지).
- **fingerprint 캐시 + 최소 간격**: 사실 내용 해시(미장은 0.1 단위 라운딩)가 같으면 재생성 0,
  달라도 CRYPTO_DESK_BRIEF_MIN_INTERVAL_SEC(기본 900s) 내 재생성 금지(로컬 LLM 생성 1~3분 고려).
- fail-soft 전 계층: ollama 미가동/타임아웃/스키마 불일치 = 구 브리핑 유지 또는 honest None.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DESK_BRIEF_FILENAME = "desk_brief.json"
_MAX_FIELD = 700                # 필드당 클램프(폭주 방지)
_MAX_NOTES = 5                  # 입력·출력 다이어트(로컬 7B 생성시간 보정)
_TIMEOUT_SEC = 420.0            # 데몬 스레드 전용 — 매매 틱 무접촉

_SYSTEM_PROMPT = """당신은 크립토 선물 트레이딩 데스크의 시장 해석 애널리스트다. 아래 JSON 의 '사실'만
사용해 코인 선물(BTC/ETH 중심) 데스크용 해석을 한국어로 쓴다. 규칙(위반 시 출력 폐기):
1. 입력에 없는 사실·수치·뉴스를 절대 만들지 마라. 모르는 것은 비워라.
2. 각 해석은 '왜'(원인)와 '그래서'(함의)를 담아라 — 나열 금지.
3. 출력은 반드시 아래 스키마의 JSON 만:
{"market_thesis": "현 시장 국면 해석(왜 이 국면인가·오늘 데스크가 유의할 것·2~4문장)",
 "us_impact_on_crypto": "미장 지수·VIX·달러·금리 움직임이 크립토 리스크선호에 갖는 함의(2~4문장)",
 "event_watch": "다가오는 일정(FOMC/CPI/NFP/실적)이 크립토 변동성·방향에 갖는 함의(1~3문장)",
 "news_notes": [{"headline": "입력 뉴스/소셜 제목 그대로", "why_matters": "이 뉴스가 왜 중요한가
   1~2문장", "crypto_impact": "BTC/ETH/알트 어느 쪽에 어떤 방향 영향인지 1~2문장"}],
 "caveats": "이 해석의 한계·확인 필요한 것 1~2문장"}"""


def _clip(v: Any, n: int = _MAX_FIELD) -> Optional[str]:
    return str(v)[:n] if isinstance(v, str) and v.strip() else None


def _read_json(path: Path) -> Optional[dict]:
    try:
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8") or "{}")
        return raw if isinstance(raw, dict) else None
    except (OSError, ValueError):
        return None


def _upcoming_offline() -> List[Dict[str, Any]]:
    """다음 FOMC/CPI/NFP D-n — 하드코딩 캘린더(네트워크 0). crypto_dashboard_state 와 동일 계산."""
    try:
        from trade.observe.scanner.event_calendar_client import _ALL_CPI, _ALL_FOMC, _ALL_NFP
        today = datetime.now(timezone.utc).date()
        out: List[Dict[str, Any]] = []
        for kind, dates in (("FOMC", _ALL_FOMC), ("CPI", _ALL_CPI), ("NFP", _ALL_NFP)):
            future = sorted(d for d in dates if d >= today.isoformat())
            if not future:
                continue
            nxt = future[0]
            try:
                dd = (datetime.strptime(nxt, "%Y-%m-%d").date() - today).days
            except ValueError:
                continue
            out.append({"kind": kind, "date": nxt, "d_days": dd})
        out.sort(key=lambda x: x["date"])
        return out
    except Exception:  # noqa: BLE001
        return []


def _build_facts(state_dir: Path) -> Optional[Dict[str, Any]]:
    """영속 파일 → LLM 입력 사실 축약(화이트리스트·토큰 절약). 핵심 결측 = None(해석 생략)."""
    brief = _read_json(state_dir / "market_brief.json") or {}
    bias = _read_json(state_dir / "daily_bias.json") or {}
    news = _read_json(state_dir / "news_feed.json") or {}
    us = brief.get("us_indices")
    news_items = [n for n in (news.get("items") or []) if isinstance(n, dict)][:_MAX_NOTES]
    social = [s for s in (brief.get("social_events") or []) if isinstance(s, dict)][:_MAX_NOTES]
    if not isinstance(us, dict) and not bias.get("verdict") and not news_items:
        return None  # 해석할 사실 자체가 없음(봇 수집 전) — honest 생략
    return {
        "미장": us if isinstance(us, dict) else None,
        "다가오는_일정": _upcoming_offline(),
        "실적_이벤트": [
            {"ticker": e.get("ticker"), "direction": e.get("direction"),
             "surprise_pct": e.get("surprise_pct")}
            for e in (brief.get("earnings_events") or []) if isinstance(e, dict)
        ][:_MAX_NOTES],
        "오늘의_방향성": {
            "verdict": bias.get("verdict"), "score": bias.get("score"),
            "confidence": bias.get("confidence"),
            "reasons": list(bias.get("reasons") or [])[:6],
        } if bias.get("verdict") else None,
        "크립토_뉴스": [
            {"headline": n.get("headline"), "source": n.get("source")} for n in news_items
        ],
        "소셜_이벤트": [
            {"headline": s.get("headline"), "speaker": s.get("speaker"),
             "impact": s.get("impact"), "direction": s.get("direction")} for s in social
        ],
    }


def _fingerprint(facts: Dict[str, Any]) -> str:
    """사실 내용 해시 — 미장 수치는 0.1 단위 라운딩(미세 변동으로 인한 LLM 재생성 방지)."""
    fp_src = dict(facts)
    us = fp_src.get("미장")
    if isinstance(us, dict):
        fp_src["미장"] = {
            k: (round(v, 1) if isinstance(v, (int, float)) else v) for k, v in us.items()
        }
    payload = json.dumps(fp_src, ensure_ascii=False, sort_keys=True)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def _match(txt: Optional[str], pool: List[str]) -> Optional[str]:
    """LLM 제목 → 입력 풀 정규화. 정확 일치 우선 · 접두 매칭은 유일할 때만(모호=드롭 — STOCKBOT
    safety-audit R1 보수측 포팅). 미매칭 = None(발명 드롭)."""
    if not txt:
        return None
    if txt in pool:
        return txt
    hits = [orig for orig in pool if txt[:40] in orig or orig[:40] in txt]
    return hits[0] if len(hits) == 1 else None


def _validate(raw: Any, facts: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """LLM 출력 스키마 검증 + 환각 뉴스 차단. 핵심 해석 전무/불일치 = None(전체 드롭)."""
    if not isinstance(raw, dict):
        return None
    thesis = _clip(raw.get("market_thesis"))
    us_impact = _clip(raw.get("us_impact_on_crypto"))
    if thesis is None and us_impact is None:
        return None
    pool = [str(n.get("headline") or "") for n in (facts.get("크립토_뉴스") or [])]
    pool += [str(s.get("headline") or "") for s in (facts.get("소셜_이벤트") or [])]
    notes = []
    for n in (raw.get("news_notes") or [])[:_MAX_NOTES]:
        if not isinstance(n, dict):
            continue
        head = _match(_clip(n.get("headline"), 300), pool)
        if head is None:
            continue  # 입력에 없는 뉴스 해석 = 환각 → 드롭
        notes.append({"headline": head, "why_matters": _clip(n.get("why_matters")),
                      "crypto_impact": _clip(n.get("crypto_impact"))})
    return {
        "market_thesis": thesis,
        "us_impact_on_crypto": us_impact,
        "event_watch": _clip(raw.get("event_watch")),
        "news_notes": notes,
        "caveats": _clip(raw.get("caveats")),
    }


def _default_generate(facts: Dict[str, Any]) -> Any:
    """기존 llm_client 배관(ModelRole.RESEARCH → 로컬 ollama qwen2.5:7b). 실패 = (None, meta)."""
    from trade.learn.ai_native.llm_client import ModelRole, generate_json
    prompt = _SYSTEM_PROMPT + "\n\n[사실]\n" + json.dumps(facts, ensure_ascii=False)
    parsed, _meta = generate_json(
        ModelRole.RESEARCH, prompt,
        timeout_s=_TIMEOUT_SEC, num_predict=1400, temperature=0.2,
        required_keys=("market_thesis",),
    )
    return parsed


def _min_interval_sec() -> float:
    try:
        v = float(os.getenv("CRYPTO_DESK_BRIEF_MIN_INTERVAL_SEC", "900"))
        return max(0.0, v)
    except (TypeError, ValueError):
        return 900.0


def refresh_desk_brief(
    project_root: Optional[Path] = None, *, generate_fn=None, now: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    """데스크 해석 갱신(내용 fingerprint + 최소간격 캐시 — 사실이 바뀐 경우에만 LLM 1회). 절대 raise 없음.

    반환 = 현재 브리핑 dict(생성 실패 = 구 브리핑 유지 · 전무 = None). 화면 정직성:
    model·source_fingerprint·generated_at_utc 를 함께 영속(표시층이 "AI 해석(모델·시점)" 라벨).
    """
    try:
        if project_root is None:
            from config.settings import PROJECT_ROOT as _ROOT
            project_root = Path(_ROOT)
        state_dir = Path(project_root) / "data" / "state"
        out_path = state_dir / DESK_BRIEF_FILENAME
        cached = _read_json(out_path)
        facts = _build_facts(state_dir)
        if facts is None:
            return cached
        fp = _fingerprint(facts)
        if isinstance(cached, dict):
            if cached.get("source_fingerprint") == fp:
                return cached  # 같은 사실 = 재생성 0
            try:  # 최소 간격 가드(미장 실시간 갱신으로 인한 LLM 스래싱 방지)
                gen_at = datetime.fromisoformat(str(cached.get("generated_at_utc")))
                age = ((now or datetime.now(timezone.utc)) - gen_at).total_seconds()
                if age < _min_interval_sec():
                    return cached
            except (TypeError, ValueError):
                pass
        gen = generate_fn if generate_fn is not None else _default_generate
        raw = gen(facts)
        brief = _validate(raw, facts)
        if brief is None:
            logger.warning("desk_brief: LLM 출력 스키마 불일치/실패 — 이번 사이클 폐기(구 브리핑 유지)")
            return cached
        brief.update({
            "generated_at_utc": (now or datetime.now(timezone.utc)).isoformat(),
            "model": os.getenv("CRYPTO_AINC_MODEL_RESEARCH", "qwen2.5:7b"),
            "source_fingerprint": fp,
        })
        state_dir.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(out_path.suffix + ".tmp")
        tmp.write_text(json.dumps(brief, ensure_ascii=False), encoding="utf-8")
        tmp.replace(out_path)
        logger.info("desk_brief: 재생성(notes=%d)", len(brief["news_notes"]))
        return brief
    except Exception as exc:  # noqa: BLE001 — 데몬 무중단 계약
        logger.warning("desk_brief refresh skipped (fail-soft): %s", exc)
        try:
            if project_root is not None:
                return _read_json(Path(project_root) / "data" / "state" / DESK_BRIEF_FILENAME)
        except Exception:  # noqa: BLE001
            pass
        return None


__all__ = ["DESK_BRIEF_FILENAME", "refresh_desk_brief"]
