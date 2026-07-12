"""engine/infra/common/env.py — env 파서 commons SSOT (PIPELINE_RESTRUCTURE R1).

코드베이스 전반에 모듈마다 복제되던 `_env_bool`/`_env_flag`/`_env_float` 헬퍼 중 **AST-동일
(byte-identical) 최대 클러스터**를 단일화한다. ⚠️ 의미가 *발산하는* 변종(예: ""→default vs
""→False, .strip() 유무, NaN/positivity 체크 등)은 통합하지 않는다 — 각 모듈의 계약을 보존
(naive 통합 시 게이트 임계/안전플래그 파싱이 바뀜, 0-A). 본 commons 는 *동일 의미* 사본만 흡수.

세 함수는 의미가 다르므로 별개다(특히 ""(빈 문자열) 처리):
- ``env_bool(name, default)``  : None/"" → default,  set {"0","false","no","off"}.
- ``env_flag(name, default=True)``: None → default,  tuple ("0","false","no","off","")  (""→False).
- ``env_float(name, default)`` : None/"" → default,  float() 실패 → default.
"""
from __future__ import annotations

import os


def env_bool(name: str, default: bool) -> bool:
    """env bool — None/빈문자열 → default, {"0","false","no","off"} → False (그 외 True)."""
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def env_flag(name: str, default: bool = True) -> bool:
    """env flag — None → default, ("0","false","no","off","") → False (빈문자열도 False)."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def env_float(name: str, default: float) -> float:
    """env float — None/빈문자열 → default, float() 파싱 실패 → default."""
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default
