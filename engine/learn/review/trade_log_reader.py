"""engine/learn/review/trade_log_reader.py — data/trade_log.json RAW 읽기 SSOT (PIPELINE_RESTRUCTURE R3).

`data/trade_log.json` 은 engine.learn.review.trade_logger 가 **항상 list[dict]** 로 기록한다
(trade_logger.py:72/833 — json.dump(list)). 그런데 ~30곳이 load+검증 보일러플레이트를
*제각각 폴백*(어떤 곳은 [], 어떤 곳은 never-written dict 'trades' 키 탐침, 어떤 곳은
list 가정·미검증)으로 재구현해 왔다. 본 모듈이 *한 개의 올바른 raw read* 를 캡슐화해
스키마/경로 변경 시 한 곳만 고치게 한다.

⚠️ READ-ONLY — 쓰기 없음(쓰기 SSOT = trade_logger). 성과/net-R 은 position_reconstructor
(reconstruct_positions / build_learning_positions) 를 쓴다(본 모듈은 *raw row* 리더).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Optional, Union
from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical

_PROJECT_ROOT = PROJECT_ROOT
# 쓰기 SSOT(trade_logger._LOG_PATH)와 동일 default — env 오버라이드는 호출측이 path= 로 전달.
TRADE_LOG_PATH = _PROJECT_ROOT / "data" / "trade_log.json"


def load_raw_trades(path: Optional[Union[str, os.PathLike]] = None) -> List[dict]:
    """data/trade_log.json → trade-row dict 리스트.

    파일 부재 / 손상(JSON 파싱 실패) / list 아님 → 빈 리스트(fail-soft).
    trade_logger 는 항상 list 를 기록하므로 list-or-[] 가 전 사이트에 정합(과거 일부의
    dict 'trades' 폴백은 실제로 도달 불가한 dead 방어코드였다).
    """
    p = Path(path) if path is not None else TRADE_LOG_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return []
    return raw if isinstance(raw, list) else []
