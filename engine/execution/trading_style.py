"""engine/execution/trading_style.py — 매매 스타일 마스터 스위치 (Phase 6 overhaul, 2026-06-13).

대표님 지시(시스템 갈아엎기): 새 zone-timed 매매를 옛 즉시진입(last.close)과 *병렬*(default-OFF)로
두면 둘 다 발화해 중복/충돌. → 단일 마스터 스위치로 **스타일 자체를 교체**한다.

CRYPTO_TRADING_STYLE:
  "legacy" (기본): 기존 즉시진입(scan→execute_signal at last.close). 롤백 경로.
  "zone"          : 새 스타일 — 진입은 zone 좌표(scenario) 도달 시 발주, 즉시진입 경로 OFF(중복 제거).
                    structural SL/TP(구조 청산) + 차트패턴 candidate + MAX_LOSS_R 백스톱과 한 세트.

zone-style 은 scenario entry/execute 를 *함의*한다(is_scenario_entry/execute_enabled 가 OR). 즉
CRYPTO_TRADING_STYLE=zone 하나로 진입 경로가 zone 으로 단일화되고, 즉시 execute_signal 은 skip 된다
(bot.py). 별도 CRYPTO_SCENARIO_* 플래그는 legacy 에서 zone 진입만 부분 관측할 때 쓴다(겹침 방지는
스타일 스위치가 보장 — legacy+scenario_execute 동시는 운영자 책임, 권장 안 함).
"""
from __future__ import annotations

import os


def trading_style() -> str:
    """현재 매매 스타일 — "legacy" | "zone". 미지값/미설정 → "legacy"(안전 롤백 기본)."""
    v = os.getenv("CRYPTO_TRADING_STYLE", "legacy").strip().lower()
    return v if v in ("legacy", "zone") else "legacy"


def is_zone_style() -> bool:
    """zone-timed 매매 스타일 활성? (진입 단일화 = scenario 경로, 즉시진입 OFF)."""
    return trading_style() == "zone"
