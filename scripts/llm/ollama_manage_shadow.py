#!/usr/bin/env python3
"""Ollama AI-native 관리 섀도우 관찰자 — 봇의 결정론적 관리 판정을 로컬 LLM 이 사후 논평 (대표님 2026-07-23).

대시보드 ② AI Native Actions 패널을 채우는 **프로세스-밖 관측자**. 봇의 관리 LLM
(``manage/llm.py`` clamp)은 설계는 됐으나 런타임에 미배선(휴면) — 봇 관리 판정은 현재 100%
결정론적이다. 이 관찰자는 봇을 **건드리지 않고**, 봇이 이미 남긴 관리 판정(``manage_decisions``
저널)과 열린 포지션 상태를 재료로, 로컬 Ollama 모델(기본 `ollama_client.DEFAULT_MODEL` = gemma4:12b, 2026-09-05 실측 교체)이 "나라면 이 포지션에 어떤 관리 액션을
제안하겠는가 · 봇 판정에 동의하는가 · 왜"를 낸다. 결과는 dedicated store
(``ollama_manage_shadow.sqlite3``)에 append/upsert 하고 대시보드가 mode=ro 직독한다.

⚠️ 관측/표시 전용 — 봇 매매·파라미터·kill 에 **절대 영향 없음(재판정 0, 섀도우)**. 대표님이 미뤄둔
LLM governance(컴퓨터/GPU 확보 후)의 **관측 선행단계**일 뿐, 지금 봇을 지배하지 않는다.
대시보드=봇 거울: 봇 값(situation·action·favorable_r)은 인용, 제안/동의/근거만 LLM.

컨텍스트 계약(2026-08-17, §2-D L1): 열린 포지션(=지금 상태)은 데스크와 **같은 조립**
``desk_data.llm_context`` 에서 온다(자체 ``shadow_account_positions`` 직독 폐기 — 4중 조립의 한
갈래 제거). 판정-단위 상세(decision_id·situation·favorable_r·suppressed)와 포지션 레짐은 공유
컨텍스트에 없는 필드라 저널·주문사실 원장을 로컬로 읽는다.

clamp 근사(``_approx_clamp_source``): 봇의 실제 안전 clamp(``clamp_management_proposal``)를
오프라인 재구성하는 대신, 그 **2대 지배 규칙만** 실제 ``ACTION_RISK_ORDER`` 를 import 해 반영한다 —
① 하드우선 situation(structural_invalidation 등)이면 LLM 미참여(DETERMINISTIC_HARD),
② LLM 제안이 봇보다 위험을 완화(risk-rank↑)하면 clamp 가 거부(DETERMINISTIC_FALLBACK).
TTL/identity/confidence-floor/stop-protective 검사는 라이브 전용이라 오프라인 근사서 제외.

사용:
  python3 scripts/llm/ollama_manage_shadow.py                 # 열린 포지션 최신 판정 논평
  python3 scripts/llm/ollama_manage_shadow.py --limit 8 --model gemma4:12b
  python3 scripts/llm/ollama_manage_shadow.py --force         # 이미 논평한 판정도 재논평
주기 실행 = cron(예: 15분마다). 새 decision_id 만 새로 논평(idempotent).
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

# ACTION_RISK_ORDER 는 봇 SSOT(중복 하드코딩 금지) — 00_auto_trade/src 를 경로에 얹어 import.
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "00_auto_trade" / "src"))
from auto_trade.manage.models import ACTION_RISK_ORDER  # noqa: E402
from scripts.llm.ollama_client import generate_json, ollama_model  # noqa: E402

_STORE_NAME = "ollama_manage_shadow.sqlite3"

# 봇 관리 액션 vocab(ManageAction) — LLM 제안을 이 중 하나로 강제.
_ACTIONS = sorted(a.value for a in ACTION_RISK_ORDER)  # type: ignore[union-attr]
# 하드우선 situation: 봇 clamp 가 P0/P1 로 LLM 미참여시키는 국면(저널엔 priority 미기록 → situation 으로 근사).
_HARD_SITUATIONS = {"structural_invalidation", "liquidation_imminent", "liquidation_risk"}

_SYSTEM = (
    "You are a disciplined crypto-futures POSITION MANAGER reviewing how an automated bot is "
    "managing its OPEN positions. The bot's management is fully deterministic; you are a SHADOW "
    "second opinion (your proposal is recorded, NEVER executed). For EACH open position you get the "
    "bot's own recorded facts: symbol, side, strategy engine, regime, the bot's situation label, the "
    "action the bot just took, and R-multiples (favorable_r = current profit in R, max_favorable_r = "
    "peak). From the facts ONLY (no invented prices), decide:\n"
    " - action: the SINGLE management action YOU would propose now, chosen ONLY from this exact list: "
    + ", ".join(_ACTIONS) + ". (hold = leave as-is; tighten_stop = move stop up; partial_exit = bank "
    "part; full_exit = close; add_partial = add to a planned winner.)\n"
    " - confidence (0.0-1.0): how sure you are.\n"
    " - agrees (true/false): does your action match the bot's action?\n"
    " - rationale (<=14 words): why. Write the rationale ONLY in Korean (한국어 전용, 한자·영어 금지). "
    "e.g. '추세 살아있어 홀드' or '이익 절반 확보가 안전'.\n"
    "Return STRICT JSON only: {\"proposals\":[{\"position_id\":\"...\",\"action\":\"...\","
    "\"confidence\":0.0,\"agrees\":true,\"rationale\":\"...\"}]} — one object per input position, same "
    "position_id."
)


def _store_path(data_dir: Path) -> Path:
    return data_dir / _STORE_NAME


def _ensure_store(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=10)
    con.execute(
        "CREATE TABLE IF NOT EXISTS manage_shadow ("
        "  decision_id TEXT PRIMARY KEY, position_id TEXT, symbol TEXT, side TEXT,"
        "  engine TEXT, regime TEXT, situation TEXT, bot_action TEXT,"
        "  llm_action TEXT, confidence REAL, agrees INTEGER, clamp_source TEXT,"
        "  favorable_r REAL, rationale TEXT, model TEXT, observed_at TEXT, reviewed_at TEXT)"
    )
    return con


def _open_positions_from_context() -> list[dict]:
    """열린 포지션 = 공유 컨텍스트 조립(§2-D L1) — 자체 shadow_account_positions 직독 폐기.

    데스크와 같은 함수(``desk_data.llm_context``)를 인프로세스로 부른다(HTTP 아님 — 데스크가
    꺼져 있어도 섀도우 관찰자는 돈다). 실패는 사유를 남기고 빈 목록으로 — 침묵 폴백 금지.
    """
    sys.path.insert(0, str(_ROOT / "scripts" / "ops"))
    import desk_data

    try:
        context = desk_data.llm_context(desk_data.build_reader())
    except Exception as exc:  # noqa: BLE001 — 관찰자는 죽지 않는다(다음 주기 재시도)
        print(f"공유 컨텍스트 조립 실패: {type(exc).__name__}: {exc}")
        return []
    account = (context.get("sections") or {}).get("account") or {}
    return [row for row in (account.get("positions") or []) if row.get("position_id")]


def _latest_decision_per_position(learning: Path, position_ids: set[str]) -> list[dict]:
    """열린 각 포지션의 **최신** 관리 판정 1건(record_json) — 섀도우 논평 대상."""
    if not position_ids:
        return []
    lc = sqlite3.connect(f"{learning.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    out: list[dict] = []
    try:
        for pid in position_ids:
            row = lc.execute(
                "SELECT decision_id, record_json FROM manage_decisions "
                "WHERE position_id = ? ORDER BY seq DESC LIMIT 1",
                (pid,),
            ).fetchone()
            if row is not None:
                out.append({"decision_id": row[0], "record": json.loads(row[1])})
    finally:
        lc.close()
    return out


def _regime_for(runtime: Path, position_id: str) -> str | None:
    """scenario_id → regime — 논평 맥락의 레짐.

    엔진(strategy_id)은 공유 컨텍스트의 포지션 행이 이미 들고 있다. 레짐은 공유 조립의 포지션
    meta 에 없어(리더의 meta 질의가 leverage/style/strategy 만 뽑는다) 이 한 컬럼만 로컬로
    읽는다 — 없는 필드를 지어내지 않고, 있는 필드를 중복 조립하지도 않는다.
    """
    scenario = str(position_id).split(":")[0]
    rc = sqlite3.connect(f"{runtime.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    try:
        row = rc.execute(
            "SELECT regime FROM execution_order_facts WHERE scenario_id=? LIMIT 1",
            (scenario,),
        ).fetchone()
        return row[0] if row else None
    finally:
        rc.close()


def _approx_clamp_source(bot_action: str, llm_action: str, situation: str | None) -> str:
    """봇 안전 clamp 의 2대 지배 규칙만 오프라인 근사(실제 ACTION_RISK_ORDER 사용).

    ① 하드우선 situation → LLM 미참여(DETERMINISTIC_HARD).
    ② LLM 이 봇보다 위험 완화(risk-rank↑) → clamp 거부(DETERMINISTIC_FALLBACK).
    그 외 → LLM_CLAMPED(제안이 안전 clamp 를 통과했을 것).
    """
    if situation in _HARD_SITUATIONS:
        return "DETERMINISTIC_HARD"
    bot_rank = ACTION_RISK_ORDER.get(_action_enum(bot_action))
    llm_rank = ACTION_RISK_ORDER.get(_action_enum(llm_action))
    if bot_rank is None or llm_rank is None:
        return "DETERMINISTIC_FALLBACK"  # 알 수 없는 액션 = 보수적으로 거부
    if llm_rank > bot_rank:  # clamp_management_proposal:155 — 위험 완화 제안은 폴백
        return "DETERMINISTIC_FALLBACK"
    return "LLM_CLAMPED"


def _action_enum(value: str):
    """문자열 액션 → ACTION_RISK_ORDER 의 enum 키(대소문자 안전)."""
    from auto_trade.manage.models import ManageAction

    try:
        return ManageAction(str(value).lower())
    except (ValueError, AttributeError):
        return None


def _build_targets(data_dir: Path) -> list[dict]:
    runtime = data_dir / "runtime.sqlite3"
    learning = data_dir / "learning.sqlite3"
    # 열린 포지션(=지금 상태) = 공유 컨텍스트. 그 포지션의 **최신 관리 판정 원문**은 컨텍스트가
    # 담지 않는 판정-단위 상세(decision_id·suppressed·favorable_r)라 저널을 직접 읽는다.
    open_positions = {row["position_id"]: row for row in _open_positions_from_context()}
    decisions = _latest_decision_per_position(learning, set(open_positions))
    targets = []
    for item in decisions:
        rec = item["record"]
        pid = rec.get("position_id")
        position = open_positions.get(pid) or {}
        regime = _regime_for(runtime, pid or "")
        side = position.get("side") or (
            str(pid).split(":")[-1] if pid and ":" in str(pid) else "?"
        )
        symbol = position.get("symbol")
        if not symbol and pid and ":" in str(pid):
            parts = str(pid).split(":")
            symbol = parts[-2] if len(parts) >= 2 else None
        targets.append(
            {
                "decision_id": item["decision_id"],
                "position_id": pid,
                "symbol": symbol,
                "side": side,
                "engine": position.get("strategy_id"),
                "regime": regime,
                "situation": rec.get("situation"),
                "bot_action": rec.get("action"),
                "favorable_r": rec.get("favorable_r"),
                "max_favorable_r": rec.get("max_favorable_r"),
                "suppressed": rec.get("suppressed_situations") or [],
            }
        )
    return targets


def _call_ollama(model: str, targets: list[dict]) -> dict:
    facts = [
        {
            "position_id": t["position_id"],
            "symbol": t["symbol"],
            "side": t["side"],
            "engine": t["engine"],
            "regime": t["regime"],
            "bot_situation": t["situation"],
            "bot_action": t["bot_action"],
            "favorable_r": round(t["favorable_r"], 3) if t["favorable_r"] is not None else None,
            "max_favorable_r": (
                round(t["max_favorable_r"], 3) if t["max_favorable_r"] is not None else None
            ),
        }
        for t in targets
    ]
    prompt = _SYSTEM + "\n\nOPEN POSITIONS:\n" + json.dumps(facts, ensure_ascii=False)
    return generate_json(prompt, model=model, timeout=600.0, temperature=0.2)


def _clamp01(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return 0.0 if f < 0 else 1.0 if f > 1 else f


def _valid_action(value) -> str | None:
    return str(value).lower() if str(value).lower() in _ACTIONS else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/auto_trade_runtime")
    ap.add_argument("--limit", type=int, default=8, help="최대 논평 포지션 수")
    ap.add_argument("--model", default=ollama_model())
    ap.add_argument("--force", action="store_true", help="이미 논평한 decision 도 재논평")
    args = ap.parse_args()
    dd = Path(args.data_dir)

    con = _ensure_store(_store_path(dd))
    done = {r[0] for r in con.execute("SELECT decision_id FROM manage_shadow")}
    targets = _build_targets(dd)[: args.limit]
    todo = targets if args.force else [t for t in targets if t["decision_id"] not in done]
    if not todo:
        con.close()
        print(f"섀도우 논평 대상 없음 (열린 포지션 {len(targets)}건 모두 이미 논평됨).")
        return 0
    print(f"Ollama({args.model}) 섀도우 논평: {len(todo)}건 (열린 포지션) ...")

    scored = _call_ollama(args.model, todo)
    by_pid = {r.get("position_id"): r for r in (scored.get("proposals") or [])}
    now = _now_iso()
    n = 0
    for t in todo:
        r = by_pid.get(t["position_id"])
        if not isinstance(r, dict):
            print(f"missing LLM response for {t['position_id']} — not storing a fabricated hold")
            continue
        llm_action = _valid_action(r.get("action"))
        if llm_action is None:
            print(f"invalid LLM action for {t['position_id']} — row not stored")
            continue
        bot_action = str(t["bot_action"] or "hold").lower()
        clamp = _approx_clamp_source(bot_action, llm_action, t["situation"])
        agrees = 1 if bool(r.get("agrees")) or llm_action == bot_action else 0
        con.execute(
            "INSERT OR REPLACE INTO manage_shadow VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                t["decision_id"], t["position_id"], t["symbol"], str(t["side"]).upper(),
                t["engine"], t["regime"], t["situation"], bot_action,
                llm_action, _clamp01(r.get("confidence")), agrees, clamp,
                t["favorable_r"], str(r.get("rationale") or "")[:160],
                args.model, None, now,
            ),
        )
        n += 1
    con.commit()
    con.close()
    print(f"완료: {n}건 섀도우 논평 → {_store_path(dd)}")
    return 0


def _now_iso() -> str:
    import datetime as _dt

    return _dt.datetime.now(_dt.timezone.utc).isoformat()


if __name__ == "__main__":
    raise SystemExit(main())
