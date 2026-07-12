"""IMP-354: trade ledger venue(paper / binance_virtual) 분리 유틸.

`data/trade_log.json` 은 venue 무구분 단일 SSOT 다. 각 엔트리의 ``mode`` 필드
("paper" | "binance_virtual" — 라이브 경로가 ``settings.mode`` 로 태깅: bot.py / executor.py)로
**active venue 의 trade 만** 골라, 학습·성과·사이징 계산이 과거 다른 venue 데이터(특히
binance_virtual 의 가짜-testnet net-R, IMP-352)와 섞이지 않게 한다.

설계 원칙(§6 learning_loop · Codex 자문 2026-06-04):
- ``reconstruct_positions`` / ``build_learning_positions`` 는 **순수 함수로 유지**한다.
  venue 는 명시 파라미터로만 받고, 이 모듈이 진입점(bot/dashboard/script)에서 active venue 를
  결정해 명시 전달한다. (학습 함수가 .env 상태로 비결정적이 되면 backtest/test/historical
  report 가 흔들린다 → env read 는 boundary 에서만.)
- 필터 default ON. 단 paper 미활성 시 active=binance_virtual 이고 현 데이터 전부
  binance_virtual → 필터=no-op(활성화 전 동작 불변). 롤백: ``CRYPTO_LEDGER_VENUE_FILTER_ENABLED=0``.

필터 순서(build_learning_positions): venue → reconstruct → close_ts window → require_trade_style
→ fill_artifact guard.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional
from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical

PAPER = "paper"
BINANCE_VIRTUAL = "binance_virtual"

# 진입점(CLI/단독 리뷰)이 .env 를 os.environ 에 로드하지 않아도 active venue 를 일관 결정하기
# 위한 기본 프로젝트 .env 경로. resolve_active_venue(PROJECT_ENV_PATH) 로 명시 전달하면
# os.environ(CRYPTO_BROKER) 우선·없으면 이 .env 의 값을 읽는다 → 봇 데몬(os.environ 보유)은
# 동작 불변, .env 미로드 CLI 는 binance_virtual 오판 대신 올바른 venue 로 정합(Codex S1 2026-06-09).
PROJECT_ENV_PATH = PROJECT_ROOT / ".env"


def ledger_venue_filter_enabled() -> bool:
    """IMP-354 venue 필터 토글. default ON. =0/false/no/off → 전체 ledger(롤백)."""
    return os.getenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _read_crypto_broker_from_env_file(env_path: Path) -> str:
    """`.env` 의 CRYPTO_BROKER 값(견고 파싱: 공백·인라인주석·따옴표). 없으면 ''."""
    try:
        for line in Path(env_path).read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith("#") or "=" not in s:
                continue
            key, _, val = s.partition("=")
            if key.strip() == "CRYPTO_BROKER":
                return val.split("#", 1)[0].strip().strip('"').strip("'").lower()
    except OSError:
        pass
    return ""


def active_ledger_venue(env_path: Optional[Path] = None) -> str:
    """현재 활성 ledger venue 문자열.

    CRYPTO_BROKER(shell env 우선, 없으면 env_path 의 .env)==paper → 'paper', 그 외
    'binance_virtual'. bot 이 CRYPTO_BROKER=paper 시 settings.mode=PAPER_MODE 로 가므로
    trade_log 엔트리의 ``mode`` 와 정합한다.
    """
    broker = os.environ.get("CRYPTO_BROKER", "").strip().lower()
    if not broker and env_path is not None:
        broker = _read_crypto_broker_from_env_file(env_path)
    return PAPER if broker == PAPER else BINANCE_VIRTUAL


def resolve_active_venue(env_path: Optional[Path] = None) -> Optional[str]:
    """소비처 진입점에서 1회 호출 — 필터 활성 시 active venue, 비활성 시 None(=전체).

    이 함수만 flag/env 를 읽는다(boundary). 반환값을 reconstruct_positions/
    build_learning_positions/filter_trades_by_venue 에 venue 로 명시 전달한다.

    ⚠️ **런타임(reporting/display) 전용** — 학습·사이징(EV p_win·Kelly W)은 런타임 venue 가
    binance_virtual(가짜SL testnet, IMP-352)일 때 무효 데이터를 학습하므로 `resolve_learning_venue`
    를 쓴다(L3-b 진단 2026-07-06). 대시보드·리포트·status 는 런타임 실적 표시라 본 함수 유지.
    """
    if not ledger_venue_filter_enabled():
        return None
    return active_ledger_venue(env_path)


def resolve_learning_venue(env_path: Optional[Path] = None) -> Optional[str]:
    """학습·사이징(EV p_win·Kelly W) 전용 venue — **런타임 venue 와 분리**(L3-b 2026-07-06).

    default = ``paper``(메인넷-가격 유효 성과 소스). binance_virtual net-R 은 가짜SL testnet
    (IMP-352)이라 학습/사이징에 쓰지 않는다 — 런타임이 binance_virtual 이어도 학습은 paper 로
    고정한다 — 이원화 방지: raw p̂ 공급 = engine_health(본 함수 venue)이고, 라이브 EV 게이트
    (win_prior.resolve_entry_p_win)와 라이브 Kelly(E6 단일 kelly_fraction_from_rr — 동일 shrunk
    win_prior p̂ 소비) **둘 다** 그 값을 쓴다(구 get_pnl_r_history_by_signal 은 L-C orphan 삭제).
    env `CRYPTO_LEARNING_VENUE`(학습 venue 의 **유일** 제어 — W4 dual-blast 봉합 2026-07-12):
    'active'=구 런타임 venue 폴백(롤백) · 'paper'/'binance_virtual'=명시 override · 'all'=명시 전체
    혼합(학습 오염 감수, 명시 opt-in). **미설정=paper 고정** — display/런타임 필터 롤백 플래그
    (CRYPTO_LEDGER_VENUE_FILTER_ENABLED)와 **분리**한다: 그 플래그는 대시보드 표시 롤백용이므로
    이를 =0 으로 두어도 학습 보호(paper 고정)는 풀리지 않는다(구 결합은 misconfig 시 가짜SL
    binance_virtual net-R 을 EV p_win·Kelly·self_evolution·rollup 에 침묵 재유입시키는
    CONTAMINATED-LEARN 방향 실패였음). paper 표본이 min_sample 미달이면 Kelly=fallback·EV=prior 폴백.

    **적용 범위(§3-J, T5 follow-up 완료 2026-07-06)**: 전 학습·성과분석 경로 통일 —
    진입 EV p_win·Kelly W + data_rollup(weapon_weights/engine_params 집계)·self_evolution·
    threshold_advisor(AI 학습)·attribution·weekly_review·daily_self_review(net-R 분석)가 **전부
    본 함수 사용**(가짜SL 학습 오염 원천 차단, 학습소스 이원화 0). resolve_active_venue 잔존 = display
    (dashboard·status)·position 회계(trade_logger merge/gross stats)·diagnostic scripts = 런타임 정당.
    """
    raw = os.getenv("CRYPTO_LEARNING_VENUE", "").strip().lower()
    if raw == "active":
        return resolve_active_venue(env_path)          # 롤백: 구 런타임 venue 동작
    if raw in (PAPER, BINANCE_VIRTUAL):
        return raw                                     # 명시 override
    if raw == "all":
        return None                                    # 명시 전체 혼합(학습 오염 감수, opt-in)
    # display 필터 플래그(CRYPTO_LEDGER_VENUE_FILTER_ENABLED)와 분리 — 표시 롤백이 학습 보호를
    # 해제하지 않는다(W4 dual-blast 봉합). 전체 혼합은 CRYPTO_LEARNING_VENUE=all 명시로만.
    return PAPER                                        # default: 유효 성과 소스


def filter_trades_by_venue(trades: List[dict], venue: Optional[str]) -> List[dict]:
    """venue 의 trade 엔트리만 반환(순수). venue=None → 원본 그대로(필터 없음).

    legacy 무태그(mode 없음/빈값) 엔트리는 binance_virtual(구 testnet 런타임)로 간주 —
    paper 신규 데이터만 mode='paper' 태그를 가지므로 paper 필터에는 들어가지 않는다.
    원본 list 는 mutate 하지 않는다.
    """
    if venue is None:
        return trades
    out: List[dict] = []
    for t in trades:
        m = str(t.get("mode") or "").strip().lower()
        if m == venue:
            out.append(t)
        elif not m and venue == BINANCE_VIRTUAL:
            out.append(t)  # 무태그 legacy = 구 binance_virtual
    return out
