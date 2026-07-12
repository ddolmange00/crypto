"""build_id / 변경일지 SSOT — data/version_log.jsonl.

매 배포 1줄: {build_id, ts, date, note, flags_changed}. 매매 row 는 write 시점의
``current_build_id()`` 를 stamp → 어느 버전이 어떤 성과를 냈는지 사후추정 없이 귀속한다.

- build_id 는 날짜기반 수동(예 ``v-20260603-a``). ``scripts/set_build.py`` 로 1줄 append.
- 봇은 ``current_build_id()`` 로 최신 build_id 를 읽어 매매에 stamp (env CRYPTO_BUILD_ID 우선).
- PnL 개편 Phase 2 (project-pnl-attribution-overhaul). epoch/비교는 Phase 4 별도.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import List, Optional, Sequence

from trade.infra.common.time_utils import iso_now_kst
from config.settings import PROJECT_ROOT, Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-B/§5-D-2)

logger = logging.getLogger("crypto.engine.learn.review.version_log")

_PROJECT_ROOT = PROJECT_ROOT
VERSION_LOG_PATH = Settings.version_log_path  # 경로 SSOT (DATA_LAYER §5-D-2)

ENV_BUILD_ID = "CRYPTO_BUILD_ID"   # 긴급/테스트 고정 오버라이드 (version_log 보다 우선)
UNSET_BUILD_ID = "v-unset"         # version_log 비어있고 env 도 없을 때 (정직하게 미stamp 표시)

# mtime 기반 캐시 — 매매 write 마다 디스크 재파싱 방지.
_cache: dict = {"mtime": None, "build_id": None}


def load_version_log(path: Optional[Path] = None) -> List[dict]:
    """version_log.jsonl 전 항목 (오래된→최신 순). 손상 줄은 skip.

    fail-soft: 파일 I/O·권한·인코딩 오류는 [] 반환(매매 write 경로에서 호출되므로 절대
    raise 금지). silent 아님 — logger.warning 으로 진단 가능하게 남긴다.
    """
    p = path or VERSION_LOG_PATH
    try:
        if not p.exists():
            return []
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:  # 손상/권한/디렉터리/non-UTF8
        logger.warning("[version_log] read fail (%s): %s — [] 반환(fail-soft)", p, exc)
        return []
    out: List[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def current_build_id() -> str:
    """매매 stamp 용 현재 build_id. 우선순위: env override → version_log 최신 → UNSET.

    ⚠️ 이 함수는 trade-write 임계영역 안에서 호출된다 → **절대 raise 금지**. 어떤 예외도
    fail-soft 로 캐시값/UNSET 반환 (Codex S1: build_id 가 매매 write 를 깨면 안 됨).
    """
    try:
        env = os.environ.get(ENV_BUILD_ID)
        if env and env.strip():
            return env.strip()
        try:
            mtime = VERSION_LOG_PATH.stat().st_mtime if VERSION_LOG_PATH.exists() else None
        except OSError:
            mtime = None
        if mtime is not None and _cache["mtime"] == mtime and _cache["build_id"]:
            return _cache["build_id"]
        bid = UNSET_BUILD_ID
        for entry in reversed(load_version_log()):
            cand = entry.get("build_id")
            if cand and str(cand).strip():
                bid = str(cand).strip()
                break
        _cache["mtime"] = mtime
        _cache["build_id"] = bid
        return bid
    except Exception as exc:  # noqa: BLE001 — 매매 write 보호용 최후 방어선
        logger.warning("[version_log] current_build_id fail-soft: %s", exc)
        return _cache.get("build_id") or UNSET_BUILD_ID


def append_version(
    build_id: str,
    note: str,
    flags_changed: Sequence[str] = (),
    *,
    ts: Optional[str] = None,
) -> dict:
    """변경일지 1줄 append. 반환 = 기록된 entry dict.

    build_id 는 필수(빈 값이면 ValueError). flags_changed 는 어떤 설정 플래그가 바뀌었는지
    (Phase 4 epoch 자동분류 입력). 호출부는 ``scripts/set_build.py`` 또는 테스트.
    """
    bid = (build_id or "").strip()
    if not bid:
        raise ValueError("build_id must be a non-empty string")
    # 중복 build_id 차단 — 같은 id 가 epoch 경계 양쪽 매매에 찍히면 timestamp 로도 분리 불가
    # (Codex S0). 하드 거부해 attribution 오염을 원천 차단(set_build.py 는 자동 suffix 라 무영향).
    if any(str(e.get("build_id") or "") == bid for e in load_version_log()):
        raise ValueError(f"build_id '{bid}' 는 이미 존재합니다 — 새 id 를 쓰세요(epoch 귀속 오염 방지)")
    stamp = ts or iso_now_kst()
    entry = {
        "build_id": bid,
        "ts": stamp,
        "date": stamp[:10],
        "note": (note or "").strip(),
        "flags_changed": [str(f).strip() for f in flags_changed if str(f).strip()],
    }
    VERSION_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with VERSION_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    _cache["mtime"] = None  # 다음 current_build_id() 가 새로 읽도록 무효화
    return entry


def suggest_build_id(today: str, existing: Optional[List[dict]] = None) -> str:
    """오늘 날짜(YYYY-MM-DD) 기준 다음 build_id 자동 제안: v-YYYYMMDD-<letter>.

    같은 날 이미 a..z 가 있으면 다음 글자. today 는 호출부(CLI)가 주입(테스트 결정성).
    """
    ymd = today.replace("-", "")
    prefix = f"v-{ymd}-"
    used = set()
    for e in (existing if existing is not None else load_version_log()):
        bid = str(e.get("build_id") or "")
        if bid.startswith(prefix):
            suffix = bid[len(prefix):]
            if len(suffix) == 1 and suffix.isalpha():
                used.add(suffix.lower())
    for code in range(ord("a"), ord("z") + 1):
        ch = chr(code)
        if ch not in used:
            return prefix + ch
    # a..z 소진(하루 26배포 초과) → 숫자 suffix fallback
    return prefix + str(len(used))
