"""리플레이 한 런의 **정량 성적표** — 격리 store 를 읽어 헤지펀드식 지표로 접는다 (R1-7).

이 모듈은 판정하지 않는다(거울 규율). 모든 숫자는 봇이 리플레이 중 이미 확정해 durable 하게
적어둔 사실(체결 원장·리스크 판정 평면·관측 스냅샷)의 **집계 또는 그 항등식**이고, 없는 것은
합성하지 않고 ``미기록`` 으로 낸다. 새 체결 모델도, 새 손익 정의도 여기 없다.

**입력은 셋뿐이다.**

* ``run_dir`` — 드라이버가 만든 격리 run store. 읽는 파일 3개:
  ``runtime.sqlite3``(체결 원장 ``shadow_account_fills`` · 열린 포지션 · 계정 상태 ·
  ``execution_order_facts`` 의 진입 시점 라벨) · ``observation_snapshots.sqlite3``(스캔 틱마다
  적힌 레짐·마크 시계열) · ``risk_decisions.sqlite3``(06 판정 평면 — 거절 사유).
  **전부 ``mode=ro`` 로 연다** (``infra/telegram_desk.py:211`` 선례): 성적표를 만드는 행위가
  런 store 의 바이트를 바꾸면 "같은 런을 두 번 읽으면 같은 리포트"가 깨진다. 프로덕션 store
  클래스(``SqliteEffectStore`` 등)를 쓰지 않는 이유도 같다 — 그 생성자는 DDL·마이그레이션·
  계정 시드 INSERT 를 실행한다(``infra/effect_store.py:694``, ``:1457``).
* ``seed_capital`` — 자본 시뮬의 기준 자본. 원장의 ``shadow_account_state.seed_equity`` 와
  다르면 **숨기지 않고 둘 다 싣고 경고**한다(조용한 폴백 금지).
* ``dataset_meta`` / ``fidelity`` — 드라이버가 이미 소유한 출처·신뢰 라벨을 **그대로 인용**한다
  (여기서 재계산하지 않는다). manifest digest 와 집행 등급(MODELED)이 리포트에 반드시 실리는
  이유: 어떤 데이터로, 얼마나 모델된 체결로 만든 숫자인지 없이는 성적표를 읽을 수 없다.

**단위(정직성의 핵심).**

* **트레이드 = 완전히 청산된 포지션 1개**(부분 청산은 그 포지션의 구성 체결이다). 창 끝에
  아직 열려 있는 포지션은 트레이드가 아니다 — 승률·R 분포에서 **제외**하고 그 수를 경고로 낸다
  (미완 거래를 승패에 넣는 것이 백테스트 생존편향의 첫 경로다).
* **에쿼티 곡선 = 청산 체결(부분 포함) 순차 적용**. 실현 기준이므로 보유 중 평가손실은
  곡선에 없다 — 이 낙폭은 시가평가 낙폭의 **하한**이다(``dashboard/crypto_reader.py:861-865``
  가 같은 이유로 두 기준을 나눠 표기한다). ``drawdown_basis`` 가 그 사실을 인용한다.
* **레짐 = 진입 시점 라벨**. 1순위는 진입 주문이 OPEN 에 묶어 적은 ``execution_order_facts
  .regime``(``infra/effect_store.py:555-557`` 의 birth regime = 봇이 그때 실제로 읽은 값),
  없으면 진입 순간 **이전** 마지막 관측 스냅샷의 레짐(PIT — 미래 스냅샷은 절대 안 쓴다),
  둘 다 없으면 ``미기록``. 어느 경로로 붙었는지 트레이드마다 ``regime_source`` 로 남는다.
* **시장 방향 = 보유 구간 심볼 마크 수익률의 부호**(진입 시각 이전 마지막 마크 → 청산 시각
  이전 마지막 마크). "하락 구간에서 이 전략이 무엇을 했나" = 대표님이 요구한 **하락장 대비**의
  답이고, 매매 방향(롱/숏)과 독립인 축이다. 임계 밴드는 발명하지 않는다 — 기본값 0 은 순수
  부호 분류이고, 밴드를 쓰려면 호출자가 ``flat_band_fraction`` 으로 명시한다.
* **IS/OOS 분할 = 창의 마지막 :data:`OOS_HOLDOUT_FRACTION` 구간을 홀드아웃으로 선언**한 것이다
  (A6 / DESIGN_FLESH_AND_SKIN §2-C B5 — 5년 단일 창 성적으로 로스터를 고르면 과적합 가드가 0).
  경계는 **데이터셋 창에서만** 유도된 하나의 선언된 시각이고(트레이드 인덱스가 아니다 — 전략이
  바뀌면 인덱스 경계는 움직이지만 이 경계는 움직이지 않는다), 트레이드는 **진입 체결 시각**으로
  코호트에 배정된다(:data:`SPLIT_ATTRIBUTION` — 근거는 :class:`HoldoutSplit` 문서). 이 축은
  **측정일 뿐 판정이 아니다**: 통과/탈락 게이트도, 로스터 선택 로직도 여기 없다(통과 기준 확정 =
  대표님 몫, ``01_flow_V3/11_replay/plan.md:133``).

**재현성**: 문서에 벽시계 필드가 없고, 모든 컬렉션은 결정론적 순서로 정렬되며, 실수는 고정
자리수로 반올림된다 — 같은 run store + 같은 인자 = **byte-동일 JSON**.

**안전**: 네트워크·주문·서명 표면 0(이 모듈은 sqlite 읽기와 산술만 한다).
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import statistics
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from auto_trade.execution.models import OrderAction
from auto_trade.storage.observation_snapshots import _observation_visibility, observation_read_snapshot
from auto_trade.research.learn.risk_decisions import RiskLane, RiskVerdict
from auto_trade.position.models import Situation

logger = logging.getLogger(__name__)

#: (observed time, nullable value, knowledge time) parallel arrays. Knowledge is
#: max(captured, written, visible); legacy unknown physical clocks use captured.
#: None is a superseding observation, never permission to revive an older value.
_Series = Tuple[List[float], List, List[float]]


#: 판 2 = IS/OOS 홀드아웃 분할 블록(``split`` — 코호트 R 공간 낙폭 · 학습상태 프로브 포함)을
#: 싣는 첫 판. 판 1 성적표는 그 블록이 없으므로 "과적합 가드 없이 읽힌 단일 창 성적"이다 —
#: 새 성적표와 같은 잣대로 비교하지 않는다.
#: 판 3 = **W_d 일별 평가자산 경로**(``daily_equity`` — R4 §4 비교 계약의 단위: 미실현·펀딩
#: 포함, 전체 KST 달력일, 무거래일 포함, 결측은 결측, 파산은 terminal)와 **인수 입력 생산
#: 현황**(``acceptance`` — 생산한 것만 판정하고 못 만든 것은 이름으로 돌려주는 INCONCLUSIVE),
#: 그리고 여정 census 의 네 번째 상태(``excursions.pending``). 판 2 이하는 실현 곡선만 있어
#: 낙폭·꼬리를 미실현 없이 셌고, census 의 ``count=0`` 이 "되돌림 없음"과 "아직 복기 전"을
#: 한 얼굴로 냈다.
QUANT_REPORT_VERSION = 3
#: 런 store 안의 성적표 파일명(드라이버의 ``report.json`` 과 별개 산출물).
QUANT_REPORT_FILENAME = "quant_report.json"

RUNTIME_DB_FILENAME = "runtime.sqlite3"
#: S07: the 05 watch lane's durable DEFER census (``learn/watch_disposition``), which the
#: allocation section reads for the "why was this refused" axis. Same filename the runtime
#: composition uses (``app/bootstrap._WATCH_DISPOSITIONS_DB_FILENAME``).
WATCH_DISPOSITIONS_DB_FILENAME = "watch_dispositions.sqlite3"
OBSERVATION_SNAPSHOTS_DB_FILENAME = "observation_snapshots.sqlite3"
RISK_DECISIONS_DB_FILENAME = "risk_decisions.sqlite3"
#: 청산 복기 레인이 쓰는 학습 평면 — ``position_excursions`` (MFE/MAE 원장)의 집.
LEARNING_DB_FILENAME = "learning.sqlite3"

#: ``hit_rate_mfe_ge_1r`` 의 정직한 뜻. 원장은 TP1 좌표를 싣지 않으므로(포지션마다 도면이 다르다)
#: "TP1 에 닿았나"를 셀 수 없다. 대신 **1R 거리까지 유리하게 갔던 포지션의 비율**을 센다 —
#: 대부분의 도면에서 TP1 이 1R 부근이라는 사실에 기댄 **대리 지표**이지 TP1 도달률이 아니다.
#: (없는 필드를 발명하는 대신 있는 필드로 세고, 이름과 주석이 그 차이를 말한다.)
EXCURSION_HIT_RATE_NOTE = (
    "hit_rate_mfe_ge_1r = share of closed positions whose MFE reached 1.0R. The ledger carries no "
    "per-position TP1 coordinate, so this is a PROXY for 'reached TP1 distance', not a TP1 hit rate."
)

#: ``pending`` 의 뜻 — 무엇을 기다리는가. 세 게이트를 그대로 인용한다(``learn/exit_review``:
#: 성숙 지평 / 정산 증빙 / 귀속 셀). "복기가 안 됐다"를 "되돌림이 0 이었다"로 읽지 않게 한다.
EXCURSION_PENDING_REASON = (
    "closed positions with no exit-review verdict yet: the run window ended before the markout "
    "maturity horizon, or the exit fill's funding proof / birth cell was not yet resolved "
    "(learn/exit_review). This is NOT 'no give-back' — it is 'not reviewed yet'."
)
#: verdict 평면 자체를 못 읽은 경우 — 뺄셈을 하지 않고 종결 전량을 pending 으로 두되 그 사실을 말한다.
EXCURSION_PENDING_REVIEWS_UNREADABLE = (
    "the exit_reviews plane is unreadable in this run store, so every closed position is counted "
    "as pending (an unreadable plane is not evidence of zero reviews)."
)

#: 표본이 이 수 미만이면 모든 셀에 ``small_sample`` 라벨이 붙는다. 근거는 이 모듈이 아니라
#: 인수 기준이 이미 소유한다(``learn/acceptance.py`` 의 n_eff 하한은 200 — 그보다 훨씬 낮은
#: 이 값은 "통계로 읽지 말라"는 **최소 경고선**이지 합격선이 아니다).
SMALL_SAMPLE_MINIMUM = 30

#: 없는 사실의 단일 표기(합성 금지 — 빈 문자열·0 으로 위장하지 않는다).
UNRECORDED = "미기록"

#: 문서에 싣는 실수의 자리수. 부동소수 repr 잡음이 diff 를 흔들지 않게 고정한다.
_ROUND_DIGITS = 10

_OPEN_ACTIONS = (OrderAction.ENTRY.value, OrderAction.ADD.value)
_CLOSE_ACTIONS = (OrderAction.REDUCE.value, OrderAction.PROTECT.value)
#: 잔량이 이 이하면 청산 완료로 본다(``dashboard/crypto_reader.py:487`` 와 같은 먼지 경계).
_OPEN_QTY_EPS = 1e-12

# ── 청산 사유 계열 (어휘 SSOT = 실제 생산자) ──────────────────────────────────────
# 생산자: ``execute/models.py:901``(protective_stop / take_profit) ·
#         ``app/manage_execution.py:4038``(kill_flatten / manage:<situation>).
EXIT_FAMILY_STOP = "stop_loss"
EXIT_FAMILY_TAKE_PROFIT = "take_profit"
EXIT_FAMILY_TIME = "time"
EXIT_FAMILY_SIGNAL = "signal"
EXIT_FAMILY_KILL = "kill"
EXIT_FAMILY_OTHER = "other"
EXIT_FAMILY_UNRECORDED = UNRECORDED

_MANAGE_REASON_PREFIX = "manage:"
#: ``manage:*`` 중 **시간 축**이 사유인 것(나머지 manage 판정은 신호 축으로 접는다). 이 두 개만
#: 열거하는 이유: 나머지 situation 의 계열 배정은 이 모듈이 발명할 사실이 아니고, 원본 사유는
#: ``close_reason_counts`` 에 전건 그대로 남으므로 정보가 손실되지 않는다.
_TIME_SITUATIONS = frozenset(
    {Situation.SCENARIO_EXPIRED.value, Situation.TIME_BUDGET_EXHAUSTED.value}
)

MARKET_DIRECTION_UP = "up"
MARKET_DIRECTION_DOWN = "down"
MARKET_DIRECTION_FLAT = "flat"
MARKET_DIRECTION_UNRECORDED = UNRECORDED

#: 곡선·낙폭이 무엇을 세는지 리포트가 스스로 말한다(읽는 사람이 기준을 오해하지 않게).
DRAWDOWN_BASIS = (
    "realized close fills only — 보유 중 미실현 낙폭은 포함되지 않는다(시가평가 낙폭의 하한)."
)

#: 코호트 낙폭의 두 기준 — 문서에도 실어서 리포트만 보고 오해하지 않게 한다(quant REFUTE F1).
COHORT_DRAWDOWN_NOTE = (
    "max_drawdown_r = 코호트 net-R 누적곡선의 최대 낙폭(자본 규모 무관 · 코호트 간 비교는 이것으로만). "
    "max_drawdown_pct_seed_restarted = 그 코호트 체결만 seed 에서 다시 굴린 견적 낙폭 — "
    "체결 금액이 그 시점 복리 자본에 비례하므로 **코호트 간 비교 불가**."
)

# ── IS/OOS 홀드아웃 분할 (A6 · DESIGN_FLESH_AND_SKIN §2-C B5) ──────────────────────
#: 창의 **마지막** 이 비율이 OOS 홀드아웃이다. 0.20 인 이유(직관 아님):
#:
#: * 대상 창은 5년(``11_replay/plan.md:127-131`` — metrics 아카이브 2020-09~)이고 0.20 = **1년**이다.
#:   1년은 인수 기준이 이미 소유한 최소 관측 캘린더(``learn/acceptance.py`` 의
#:   ``minimum_calendar_days=180``)의 두 배 — 즉 홀드아웃 쪽만으로도 그 하한을 넘는 유일한
#:   자릿수다(0.10 = 반년이면 그 하한에 딱 걸려 여유가 없고, 0.30 = 1.5년이면 IS 가 3.5년으로
#:   줄어 레짐 다양성을 잃는다).
#: * 홀드아웃은 **뒤쪽**이어야 한다: 앞을 잘라내면 최근 레짐이 학습 구간에 들어가 "지금 시장에서
#:   되는가"라는 질문 자체가 사라진다.
#:
#: 이 값은 **분할 좌표**이지 합격선이 아니다(합격선은 이 모듈이 소유하지 않는다).
OOS_HOLDOUT_FRACTION = 0.20

#: 트레이드가 어느 코호트로 가는가 — **진입 체결 시각**. 청산 시각이 아닌 이유:
#: 경계를 걸쳐 열려 있던 포지션의 *결정*은 경계 이전 정보로 내려진 IS 결정이다. 청산 시각으로
#: 배정하면 그 IS 결정이 OOS 성적에 섞여(= IS 정보가 홀드아웃으로 새어) 가드 자체가 무의미해진다.
#: 이 모듈의 다른 진입-시점 축(레짐 라벨)과도 같은 좌표계다(WFA 의 진입-배정 관례와 동일).
#:
#: **알려진 비대칭(관례로 선언)**: 경계 뒤에 붙은 ADD 는 OOS 정보로 내린 **새 리스크 결정**이지만
#: 그 경제는 진입이 IS 인 포지션에 합산되어 IS 로 간다. 진입-배정을 택한 이상 피할 수 없는 귀결이고
#: (포지션 하나를 두 코호트로 쪼개면 net-R 분모가 갈라진다), 경계 근처 소수 건에 한정된다 —
#: 숨기지 않고 여기 적어 둔다.
SPLIT_ATTRIBUTION = "entry_fill_time"

#: 분할이 불가능한 사유(코드) — 조용히 빈 블록을 내지 않고 이유를 싣는다.
SPLIT_REASON_WINDOW_UNRECORDED = "dataset_window_unrecorded"
SPLIT_REASON_WINDOW_NOT_FORWARD = "dataset_window_not_forward"

#: 학습 상태 — 이 분할이 **무엇에 대해** 홀드아웃인가의 전제. 리플레이 드라이버의 틱 목록에는
#: 캘리브레이션 레인이 없으므로(``replay/driver.py:543-548`` = scan/watch/entry/exit/manage/kill)
#: 무기 파라미터·셀 게이트는 런 내내 얼어 있고, 그때 OOS 는 "학습에 쓰이지 않은 구간"이다.
#: 그 전제를 문서로만 두면 나중에 캘리브레이션 틱이 배선되는 순간 조용히 거짓이 된다 —
#: 그래서 **런 store 를 실제로 프로브**해 상태를 리포트에 싣는다.
LEARNING_STATE_FROZEN = "frozen"
LEARNING_STATE_IN_RUN_FITTED = "in_run_fitted"
#: 프로브 자체가 실패한 경우(파일 손상 등). 얼었다고 **주장하지 않는다** — 보수적으로
#: in_run_fitted 와 같은 강등을 받는다.
LEARNING_STATE_UNVERIFIED = "unverified"

CALIBRATION_DB_FILENAME = "calibration.sqlite3"

#: 일관성 라벨 — **기계적 관찰이지 판정이 아니다**(pass/fail 게이트 없음).
#: ``is<부호>oos<부호>`` 형태(부호 = ``+``/``-``/``0``)로, SYSTEM_AUDIT §15 가 R폭 임계를 방어한
#: "두 구간 일관성" 기준을 그대로 기계화한 것이다(그 문서는 6월/4~5월 두 구간의 합계 부호가
#: 함께 +인 구간만 신뢰했다 — ``01_flow_V3/SYSTEM_AUDIT.md:1961-1975``).
#:
#: ⚠️ **"독립 구간"이라 부르지 않는다 — 파라미터 독립이지 경로 독립이 아니다.** 학습이 얼어 있어
#: (:data:`LEARNING_STATE_FROZEN`) OOS 가 파라미터를 만들지 않았다는 뜻일 뿐, 두 구간은 하나의
#: 연속 런이라 경로가 경계를 넘는다: 경계를 걸쳐 열린 포지션 · heat/슬롯 점유 · 같은 KST 일자의
#: 일손실 래치 · 복리로 커진 자본. 따라서 이 라벨은 "두 구간에서 같은 부호가 나왔다"는 관찰이지
#: 통계적 독립 표본 두 개의 검정이 아니다.
CONSISTENCY_UNAVAILABLE = "unavailable"
CONSISTENCY_INSUFFICIENT_N = "insufficient_n"
CONSISTENCY_EXPECTANCY_UNRECORDED = "expectancy_unrecorded"
#: 학습이 런 안에서 갱신됐다(또는 확인 불가) — 부호 비교가 과적합 가드로서 성립하지 않으므로
#: 부호 라벨을 붙이지 않는다.
CONSISTENCY_LEARNING_NOT_FROZEN = "learning_not_frozen"


class QuantReportRefused(RuntimeError):
    """성적표를 만들 수 없다 — 조용한 빈 리포트 대신 큰 실패."""


# ── 값 유틸 ───────────────────────────────────────────────────────────────────────
def _round(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), _ROUND_DIGITS)


def _json_safe(value: object, *, path: str) -> object:
    """인용 블록(dataset_meta·fidelity)을 결정론적 JSON 값으로 정규화한다.

    허용: None/bool/int/float(유한)/str/Enum/datetime/date/Path/Mapping/Sequence.
    그 밖은 **거부**한다 — 성적표에 들어갈 수 없는 객체를 ``str()`` 로 뭉개면 출처 인용이
    조용히 거짓말이 된다.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise QuantReportRefused(f"{path} carries a non-finite float")
        return _round(value)
    if isinstance(value, Enum):
        return _json_safe(value.value, path=path)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {
            str(key): _json_safe(item, path=f"{path}.{key}")
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_json_safe(item, path=f"{path}[{index}]") for index, item in enumerate(value)]
    raise QuantReportRefused(f"{path} is not JSON-safe: {type(value).__name__}")


def _instant(text: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return None if value is None else value.isoformat()


def _row_value(row: sqlite3.Row, key: str, default: object = None) -> object:
    """컬럼이 없는 세대의 DB 도 조용한 오류 대신 ``default`` 로 읽는다."""
    return row[key] if key in row.keys() else default


def _optional_float(value: object) -> Optional[float]:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _optional_text(value: object) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _connect_readonly(path: Path) -> Optional[sqlite3.Connection]:
    """완료된 replay store를 byte-identical immutable reader로 연다.

    Windows SQLite는 ``mode=ro``만으로도 WAL 모드 DB 옆에 빈 ``-wal`` 파일을 만들 수
    있다. WAL이 없을 때는 ``immutable=1``로 그 생성을 막는다. 기존 WAL이 있으면 아직
    체크포인트되지 않은 durable row가 있을 수 있으므로 일반 read-only 연결로 함께 읽는다.
    """
    if not path.is_file():
        return None
    try:
        wal_path = path.with_name(f"{path.name}-wal")
        immutable = "" if wal_path.is_file() else "&immutable=1"
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro{immutable}", uri=True, timeout=5.0
        )
    except sqlite3.Error as exc:
        logger.warning("quant report cannot open %s read-only: %s", path, exc)
        return None
    connection.row_factory = sqlite3.Row
    return connection


def _symbol_side_from_position_id(position_id: str) -> Tuple[Optional[str], Optional[str]]:
    """``{scenario_id}:{leg_id}:{SYMBOL}:{side}`` 의 뒤 두 축(SSOT = ``learn/exit_review.py:225``)."""
    parts = str(position_id).rsplit(":", 2)
    if len(parts) != 3 or not parts[1].strip() or not parts[2].strip():
        return None, None
    return parts[1].strip().upper(), parts[2].strip().lower()


def _exit_family(close_reason: Optional[str]) -> str:
    if not close_reason:
        return EXIT_FAMILY_UNRECORDED
    reason = close_reason.strip().lower()
    if reason == "protective_stop":
        return EXIT_FAMILY_STOP
    if reason == "take_profit":
        return EXIT_FAMILY_TAKE_PROFIT
    if reason == "kill_flatten":
        return EXIT_FAMILY_KILL
    if reason.startswith(_MANAGE_REASON_PREFIX):
        situation = reason[len(_MANAGE_REASON_PREFIX) :]
        return EXIT_FAMILY_TIME if situation in _TIME_SITUATIONS else EXIT_FAMILY_SIGNAL
    return EXIT_FAMILY_OTHER


# ── 트레이드 ──────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class TradeRecord:
    """완전히 청산된 포지션 1개 = 트레이드 1건. 전부 원장 사실 또는 그 가중평균."""

    position_id: str
    symbol: str
    side: str
    strategy_id: Optional[str]
    regime: Optional[str]
    regime_source: str
    opened_at: Optional[datetime]
    closed_at: datetime
    holding_seconds: Optional[float]
    quantity: float
    entry_price: Optional[float]
    exit_price: Optional[float]
    net_pnl: float
    net_r: Optional[float]
    fees_quote: float
    funding_quote: float
    close_reason: Optional[str]
    exit_family: str
    market_return: Optional[float]
    market_direction: str
    #: 청산 체결 중 net_pnl/net_r 이 비어 있던 건이 있으면 False(그 트레이드의 경제는 부분 사실).
    economics_complete: bool

    @property
    def is_win(self) -> bool:
        return self.net_pnl > 0

    @property
    def is_loss(self) -> bool:
        return self.net_pnl < 0

    def as_document(self) -> Dict[str, object]:
        return {
            "position_id": self.position_id,
            "symbol": self.symbol,
            "side": self.side,
            "strategy_id": self.strategy_id or UNRECORDED,
            "regime": self.regime or UNRECORDED,
            "regime_source": self.regime_source,
            "opened_at": _iso(self.opened_at),
            "closed_at": _iso(self.closed_at),
            "holding_seconds": _round(self.holding_seconds),
            "quantity": _round(self.quantity),
            "entry_price": _round(self.entry_price),
            "exit_price": _round(self.exit_price),
            "net_pnl": _round(self.net_pnl),
            "net_r": _round(self.net_r),
            "fees_quote": _round(self.fees_quote),
            "funding_quote": _round(self.funding_quote),
            "close_reason": self.close_reason or UNRECORDED,
            "exit_family": self.exit_family,
            "market_return": _round(self.market_return),
            "market_direction": self.market_direction,
            "economics_complete": self.economics_complete,
        }


# ── 집계 셀 ───────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class GroupPerformance:
    """한 셀(전체·레짐·시장방향·심볼·전략·청산계열)의 성적. 모든 분해가 같은 타입을 쓴다."""

    label: str
    trades: int
    wins: int
    losses: int
    scratches: int
    win_rate: Optional[float]
    net_pnl_sum: float
    gross_profit: float
    gross_loss: float
    profit_factor: Optional[float]
    net_r_samples: int
    net_r_sum: Optional[float]
    net_r_average: Optional[float]
    small_sample: bool

    def as_document(self) -> Dict[str, object]:
        return {
            "label": self.label,
            "trades": self.trades,
            "wins": self.wins,
            "losses": self.losses,
            "scratches": self.scratches,
            "win_rate": _round(self.win_rate),
            "net_pnl_sum": _round(self.net_pnl_sum),
            "gross_profit": _round(self.gross_profit),
            "gross_loss": _round(self.gross_loss),
            # None = 정의 불가. gross_loss 가 0 이면 "무손실 표본"이고, trades 가 0 이면 "표본 없음"
            # — 둘을 구분해 읽을 수 있도록 분자·분모를 함께 싣는다.
            "profit_factor": _round(self.profit_factor),
            "net_r_samples": self.net_r_samples,
            "net_r_sum": _round(self.net_r_sum),
            "net_r_average": _round(self.net_r_average),
            "small_sample": self.small_sample,
        }


def _group(label: str, trades: Sequence[TradeRecord], *, minimum: int) -> GroupPerformance:
    wins = [trade for trade in trades if trade.is_win]
    losses = [trade for trade in trades if trade.is_loss]
    gross_profit = sum(trade.net_pnl for trade in wins)
    gross_loss = abs(sum(trade.net_pnl for trade in losses))
    net_rs = [trade.net_r for trade in trades if trade.net_r is not None]
    decided = len(wins) + len(losses)
    return GroupPerformance(
        label=label,
        trades=len(trades),
        wins=len(wins),
        losses=len(losses),
        scratches=len(trades) - decided,
        # 분모는 승패가 갈린 건수다 — 정확히 0 인 스크래치를 패배로 세면 승률이 아래로 왜곡된다.
        win_rate=(len(wins) / decided) if decided else None,
        net_pnl_sum=sum(trade.net_pnl for trade in trades),
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        profit_factor=(gross_profit / gross_loss) if gross_loss > 0 else None,
        net_r_samples=len(net_rs),
        net_r_sum=sum(net_rs) if net_rs else None,
        net_r_average=(sum(net_rs) / len(net_rs)) if net_rs else None,
        small_sample=len(trades) < minimum,
    )


def _grouped(
    trades: Sequence[TradeRecord],
    key,
    *,
    minimum: int,
) -> Tuple[GroupPerformance, ...]:
    """라벨별 셀 — 라벨 사전순 고정(결정론)."""
    buckets: Dict[str, List[TradeRecord]] = {}
    for trade in trades:
        buckets.setdefault(str(key(trade)), []).append(trade)
    return tuple(
        _group(label, buckets[label], minimum=minimum) for label in sorted(buckets)
    )


# ── 자본 시뮬 ─────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class EquityPoint:
    at: datetime
    equity: float
    drawdown_fraction: float

    def as_document(self) -> Dict[str, object]:
        return {
            "at": _iso(self.at),
            "equity": _round(self.equity),
            "drawdown_fraction": _round(self.drawdown_fraction),
        }


@dataclass(frozen=True)
class CapitalSimulation:
    """seed_capital 을 원장의 청산 체결로 굴린 결과 — 실현 기준(위 DRAWDOWN_BASIS)."""

    seed_capital: float
    ledger_seed_equity: Optional[float]
    seed_matches_ledger: Optional[bool]
    final_capital: float
    return_pct: float
    realized_net_pnl: float
    fees_quote_total: float
    funding_quote_total: float
    ledger_fees_paid: Optional[float]
    ledger_realized_pnl: Optional[float]
    ledger_funding_pnl: Optional[float]
    max_drawdown_pct: float
    max_drawdown_quote: float
    longest_drawdown_seconds: float
    longest_drawdown_ongoing: bool
    curve: Tuple[EquityPoint, ...]

    def as_document(self) -> Dict[str, object]:
        return {
            "seed_capital": _round(self.seed_capital),
            "ledger_seed_equity": _round(self.ledger_seed_equity),
            "seed_matches_ledger": self.seed_matches_ledger,
            "final_capital": _round(self.final_capital),
            "return_pct": _round(self.return_pct),
            "realized_net_pnl": _round(self.realized_net_pnl),
            "fees_quote_total": _round(self.fees_quote_total),
            "funding_quote_total": _round(self.funding_quote_total),
            "ledger_fees_paid": _round(self.ledger_fees_paid),
            "ledger_realized_pnl": _round(self.ledger_realized_pnl),
            "ledger_funding_pnl": _round(self.ledger_funding_pnl),
            "max_drawdown_pct": _round(self.max_drawdown_pct),
            "max_drawdown_quote": _round(self.max_drawdown_quote),
            "longest_drawdown_seconds": _round(self.longest_drawdown_seconds),
            "longest_drawdown_ongoing": self.longest_drawdown_ongoing,
            "drawdown_basis": DRAWDOWN_BASIS,
            "curve": [point.as_document() for point in self.curve],
        }


# ── 깔때기 ────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ExecutionFunnel:
    """진입 레인의 판정 → 체결 → 트레이드 좁힘.

    판정 수는 06 평면(``risk_decisions.sqlite3``)의 **ENTRY 레인만** 센다(ADD 레인은 이미
    열린 포지션을 키우는 판정이라 '진입 깔때기'가 아니다). 드라이버의 ``ReplayFunnel`` 이
    스캔 셀 센서스를 포함한 전 레인 집계를 따로 싣는다 — 여기는 같은 평면의 다른 투영이다.
    """

    risk_plane_available: bool
    entry_evaluations: int
    entry_allowed: int
    entry_denied: int
    entry_no_inputs: int
    top_deny_reasons: Tuple[Tuple[str, int], ...]
    entry_fills: int
    add_fills: int
    closing_fills: int
    positions_opened: int
    positions_closed: int
    open_positions_at_end: int
    partially_closed_open_positions: int

    def as_document(self) -> Dict[str, object]:
        return {
            "risk_plane_available": self.risk_plane_available,
            "entry_evaluations": self.entry_evaluations,
            "entry_allowed": self.entry_allowed,
            "entry_denied": self.entry_denied,
            "entry_no_inputs": self.entry_no_inputs,
            "top_deny_reasons": [
                {"reason": reason, "count": count} for reason, count in self.top_deny_reasons
            ],
            "entry_fills": self.entry_fills,
            "add_fills": self.add_fills,
            "closing_fills": self.closing_fills,
            "positions_opened": self.positions_opened,
            "positions_closed": self.positions_closed,
            "open_positions_at_end": self.open_positions_at_end,
            "partially_closed_open_positions": self.partially_closed_open_positions,
        }


# ── 배분 축 (S07, R4 §2-c) ────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ExposurePoint:
    """한 좌표의 방향별·총 약정 위험 (틱별 시계열의 한 점).

    단위는 **quote 현금**(USDT)이다. 리포트는 R 단위(= 위험현금 / (자본 x 기준 리스크 비율))를
    복원할 수 없다 — 원장은 트레이드별 ``initial_risk_cash`` 는 항등식으로 주지만 그 시점의 R
    **분모**(자본 x style_base_r)는 싣지 않는다. 그래서 여기는 현금으로 말하고, 정책 비교용
    무차원 축은 시드 자본 대비 비율(:attr:`AllocationCensus.peak_gross_fraction_of_seed`)로 낸다.
    이름에 ``_r`` 을 붙여 현금을 담는 것은 두 정책을 다른 자로 비교하게 만드는 거짓 라벨이다.
    """

    at: datetime
    long_risk_cash: float
    short_risk_cash: float
    open_positions: int

    @property
    def gross_risk_cash(self) -> float:
        return self.long_risk_cash + self.short_risk_cash

    def as_document(self) -> Dict[str, object]:
        return {
            "at": _iso(self.at),
            "long_risk_cash": _round(self.long_risk_cash),
            "short_risk_cash": _round(self.short_risk_cash),
            "gross_risk_cash": _round(self.gross_risk_cash),
            "open_positions": int(self.open_positions),
        }


@dataclass(frozen=True)
class AllocationCensus:
    """이 런의 **배분 축** — 정책 A/B 를 같은 자로 비교하기 위한 절 (S07).

    사전 지도 §5 가 "추가 필요"로 지목한 다섯 가지가 여기 있다: ①틱별 노출 R 시계열 + 최대
    동시 포지션 ②배제/축소 사유 census ③사용된 Σ̂ 요약 ④배분/정책 버전 ⑤부분체결·취소로 끝난
    짝 상태. 이것들이 없으면 두 정책의 리포트를 나란히 놓아도 **무엇이 달랐는지** 말할 수 없다 —
    실현 손익만으로는 "배분이 달라서"와 "운이 달라서"가 구분되지 않기 때문이다.

    **생산되지 않은 것은 0 이 아니라 부재로 싣는다**(§3-O②): 배분 평면이 없는 런
    (정책 A, 또는 배분이 한 번도 돌지 않은 런)은 ``available=False`` 로 그 사실을 말하고,
    빈 census 로 위장하지 않는다.
    """

    available: bool
    unavailable_reason: Optional[str]
    #: 약정 위험 시계열(quote 현금) — 좌표 오름차순.
    exposure_curve: Tuple[ExposurePoint, ...]
    max_concurrent_positions: int
    peak_gross_risk_cash: float
    peak_long_risk_cash: float
    peak_short_risk_cash: float
    #: 시드 자본 대비 최대 총 약정 위험 — 두 정책을 같은 자로 비교하는 **무차원** 축.
    peak_gross_fraction_of_seed: Optional[float]
    #: defer 사유별 건수 (``allocation:*`` · ``arbiter_deferred`` · ``outbox_conflict`` · 정책 A 의
    #: ``market_view:*``). 코드 문자열은 데이터이므로 정책이 바뀌어도 census 는 그대로 흐른다.
    defer_census: Tuple[Tuple[str, int], ...]
    #: 이 런이 실제로 쓴 Σ̂ 요약 (source·표본수·n_eff·수축량·창).
    covariance_summary: Mapping[str, object]
    #: 이 런의 배분 정책 정체 (``run_id`` 에 들어간 그 문자열).
    allocation_policy: str
    #: 부분체결·취소로 끝난 진입 주문 (짝 상태 — R4 "헤지 한쪽만 체결" 축).
    partial_entries: int
    cancelled_entries: int

    def as_document(self) -> Dict[str, object]:
        return {
            "available": self.available,
            "unavailable_reason": self.unavailable_reason,
            "allocation_policy": self.allocation_policy,
            "exposure_curve": [point.as_document() for point in self.exposure_curve],
            "max_concurrent_positions": int(self.max_concurrent_positions),
            "peak_gross_risk_cash": _round(self.peak_gross_risk_cash),
            "peak_long_risk_cash": _round(self.peak_long_risk_cash),
            "peak_short_risk_cash": _round(self.peak_short_risk_cash),
            "peak_gross_fraction_of_seed": _round(self.peak_gross_fraction_of_seed),
            "defer_census": [
                {"code": code, "count": count} for code, count in self.defer_census
            ],
            "covariance": dict(self.covariance_summary),
            "pair_states": {
                "partial_entries": int(self.partial_entries),
                "cancelled_entries": int(self.cancelled_entries),
            },
        }


def _absent_allocation(reason: str, policy: str = "") -> AllocationCensus:
    return AllocationCensus(
        available=False,
        unavailable_reason=reason,
        exposure_curve=(),
        max_concurrent_positions=0,
        peak_gross_risk_cash=0.0,
        peak_long_risk_cash=0.0,
        peak_short_risk_cash=0.0,
        peak_gross_fraction_of_seed=None,
        defer_census=(),
        covariance_summary={},
        allocation_policy=policy,
        partial_entries=0,
        cancelled_entries=0,
    )


def _read_allocation_census(
    base: Path,
    fills: Sequence[Mapping[str, object]],
    *,
    allocation_policy: str,
    seed_capital: float,
) -> AllocationCensus:
    """배분 축을 run store 에서 조립한다 (순수 읽기 — 아무것도 재판정하지 않는다).

    노출 시계열은 **체결 원장(fills)** 에서 직접 재구성한다: 진입/ADD 체결은 그 시각에 자기
    ``initial_risk_cash`` 만큼 방향 노출을 얹고, 청산 체결은 그 시각에 뺀다. 틱 단위 mark 노출이
    아니라 **약정 위험** 축이라 정책 비교에 맞는 자다 — 두 정책이 다른 것은 "얼마나 걸었나"이지
    "그 뒤 가격이 어디로 갔나"가 아니기 때문이다.

    S07 검수 (Codex S2) — **접힌 트레이드가 아니라 체결에서 세는 이유**. 구판은 ``trades`` 를
    돌면서 ``initial_risk_cash = net_pnl / net_r`` 로 분모를 역산했고, 그 결과 두 부류가 곡선에서
    통째로 빠졌다: ① ``net_r`` 이 없거나 **정확히 0** 인 트레이드(분모를 역산할 수 없다) ②
    **아직 열려 있는 포지션**(``_fold_trades`` 는 완전 청산만 접는다). 둘 다 노출은 **실제로
    있었다** — 창이 끝날 때까지 열려 있던 포지션이야말로 그 창의 최대 동시 노출을 만든 장본인이다.
    원장은 ``initial_risk_cash`` 를 체결 행에 직접 싣고 있으므로(``shadow_account_fills``) 역산도
    제외도 필요 없다. 그 값이 0 이하인 행만 건너뛴다 — 지어내지 않는다(0-A).

    defer census 는 ``watch_dispositions`` 의 ``stage='gate'`` 행을 코드별로 합산한다. 그 평면이
    없는 런(관측 평면 미기록)은 빈 census 가 아니라 **부재 사유**를 싣는다.
    """
    curve: list = []
    events: list = []
    committed: Dict[str, float] = {}
    for fill in sorted(fills, key=lambda item: (item["observed_at"], item["event_id"])):
        position_id = str(fill["position_id"])
        side = str(fill["side"] or "").strip().lower()
        risk = fill["initial_risk_cash"]
        risk = 0.0 if risk is None else abs(float(risk))
        if str(fill["action"]) in _CLOSE_ACTIONS:
            # A close releases what this position actually committed — never more (a partial close
            # of an unrecorded entry would otherwise drive the curve negative).
            release = min(committed.get(position_id, 0.0), risk)
            if release <= 0.0:
                continue
            committed[position_id] -= release
            events.append((fill["observed_at"], side, -release))
            continue
        if not math.isfinite(risk) or risk <= 0.0:
            continue
        committed[position_id] = committed.get(position_id, 0.0) + risk
        events.append((fill["observed_at"], side, +risk))
    long_r = 0.0
    short_r = 0.0
    open_count = 0
    max_open = 0
    peak_gross = 0.0
    peak_long = 0.0
    peak_short = 0.0
    for at, side, delta in sorted(events, key=lambda item: (item[0], item[1], item[2])):
        if side == "short":
            short_r += delta
        else:
            long_r += delta
        open_count += 1 if delta > 0 else -1
        max_open = max(max_open, open_count)
        peak_long = max(peak_long, long_r)
        peak_short = max(peak_short, short_r)
        peak_gross = max(peak_gross, long_r + short_r)
        curve.append(
            ExposurePoint(
                at=at,
                long_risk_cash=long_r,
                short_risk_cash=short_r,
                open_positions=max(0, open_count),
            )
        )

    defer_census: Tuple[Tuple[str, int], ...] = ()
    census_connection = _connect_readonly(base / WATCH_DISPOSITIONS_DB_FILENAME)
    if census_connection is not None:
        try:
            rows = census_connection.execute(
                "SELECT code, SUM(count) AS total FROM watch_dispositions "
                "WHERE stage = 'gate' GROUP BY code ORDER BY total DESC, code ASC"
            ).fetchall()
            defer_census = tuple(
                (str(row["code"]), int(row["total"])) for row in rows
            )
        except sqlite3.Error:
            defer_census = ()
        finally:
            census_connection.close()

    partial = 0
    cancelled = 0
    runtime_connection = _connect_readonly(base / RUNTIME_DB_FILENAME)
    covariance_summary: Dict[str, object] = {}
    if runtime_connection is not None:
        try:
            row = runtime_connection.execute(
                "SELECT "
                " SUM(CASE WHEN state = 'PARTIALLY_CONSUMED' THEN 1 ELSE 0 END) AS partial,"
                " SUM(CASE WHEN state = 'RELEASED' THEN 1 ELSE 0 END) AS released"
                " FROM risk_reservations"
            ).fetchone()
            if row is not None:
                partial = int(row["partial"] or 0)
                cancelled = int(row["released"] or 0)
            # 이 런이 실제로 승인에 실은 배분 정체 — 값이 아니라 **몇 가지였나**를 싣는다
            # (배분이 창 안에서 몇 번 갱신됐는지가 정책 비교의 관측치다).
            versions = runtime_connection.execute(
                "SELECT COUNT(DISTINCT allocation_version) AS n FROM execution_order_facts "
                "WHERE allocation_version IS NOT NULL AND allocation_version <> ''"
            ).fetchone()
            # S07 검수 (quant #12): 결속이 없는 승인은 체결 재검에서 **영구 면제**된다("기록 없음"은
            # "낡음"이 아니므로 통과가 맞다). 그 면제가 예외인지 상시인지는 세어야 알 수 있다 —
            # 이 수가 진입 주문 수에 가까우면 재검 자체가 사실상 꺼져 있는 것이다.
            binding = runtime_connection.execute(
                "SELECT "
                " SUM(CASE WHEN allocation_version IS NULL OR allocation_version = ''"
                "          THEN 1 ELSE 0 END) AS missing,"
                " COUNT(*) AS total"
                " FROM execution_order_facts WHERE parent_client_order_id IS NULL"
            ).fetchone()
            covariance_summary = {
                "distinct_allocation_versions": int((versions or {"n": 0})["n"] or 0),
                "allocation_binding_missing": int((binding or {"missing": 0})["missing"] or 0),
                "allocation_binding_orders": int((binding or {"total": 0})["total"] or 0),
            }
        except sqlite3.Error:
            covariance_summary = {}
        finally:
            runtime_connection.close()

    if not curve and not defer_census:
        return _absent_allocation("no_allocation_evidence", allocation_policy)
    return AllocationCensus(
        available=True,
        unavailable_reason=None,
        exposure_curve=tuple(curve),
        max_concurrent_positions=max_open,
        peak_gross_risk_cash=peak_gross,
        peak_long_risk_cash=peak_long,
        peak_short_risk_cash=peak_short,
        peak_gross_fraction_of_seed=(
            None if seed_capital <= 0 else peak_gross / seed_capital
        ),
        defer_census=defer_census,
        covariance_summary=covariance_summary,
        allocation_policy=allocation_policy,
        partial_entries=partial,
        cancelled_entries=cancelled,
    )


# ── 분포 ──────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class TradeDistribution:
    """R·보유시간 분포와 양 끝 트레이드(무엇이 벌었고 무엇이 잃었나)."""

    net_r_samples: int
    net_r_unrecorded: int
    best_net_r: Optional[float]
    worst_net_r: Optional[float]
    net_r_minimum: Optional[float]
    net_r_q1: Optional[float]
    net_r_median: Optional[float]
    net_r_q3: Optional[float]
    net_r_maximum: Optional[float]
    average_win_r: Optional[float]
    average_loss_r: Optional[float]
    payoff_ratio: Optional[float]
    expectancy_r: Optional[float]
    holding_seconds_samples: int
    holding_seconds_average: Optional[float]
    holding_seconds_median: Optional[float]
    top_trades: Tuple[TradeRecord, ...]
    bottom_trades: Tuple[TradeRecord, ...]

    def as_document(self) -> Dict[str, object]:
        return {
            "net_r_samples": self.net_r_samples,
            "net_r_unrecorded": self.net_r_unrecorded,
            "best_net_r": _round(self.best_net_r),
            "worst_net_r": _round(self.worst_net_r),
            "net_r_minimum": _round(self.net_r_minimum),
            "net_r_q1": _round(self.net_r_q1),
            "net_r_median": _round(self.net_r_median),
            "net_r_q3": _round(self.net_r_q3),
            "net_r_maximum": _round(self.net_r_maximum),
            "average_win_r": _round(self.average_win_r),
            "average_loss_r": _round(self.average_loss_r),
            "payoff_ratio": _round(self.payoff_ratio),
            # 항등식: expectancy_r = p·E[win R] + (1−p)·E[loss R] = mean(net_r) (R 표본 기준).
            "expectancy_r": _round(self.expectancy_r),
            "holding_seconds_samples": self.holding_seconds_samples,
            "holding_seconds_average": _round(self.holding_seconds_average),
            "holding_seconds_median": _round(self.holding_seconds_median),
            "top_trades": [trade.as_document() for trade in self.top_trades],
            "bottom_trades": [trade.as_document() for trade in self.bottom_trades],
        }


# ── IS/OOS 분할 ───────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class SplitCohort:
    """한 코호트(FULL/IS/OOS)의 경제 — 셀 성적 + **두 기준의** 낙폭.

    **교차 비교용 낙폭은 R 공간 하나뿐이다** (``max_drawdown_r``): 코호트 트레이드의 net-R 을
    진입 시각 순으로 누적한 곡선의 최대 peak-to-trough(단위 = R). R 은 진입 시점 리스크로 이미
    정규화된 값이라 자본 규모와 무관하다.

    ``max_drawdown_pct_seed_restarted`` / ``..._quote_seed_restarted`` 는 :func:`_simulate_capital`
    을 그 코호트 체결에만, ``seed_capital`` 에서 다시 출발해 적용한 것이다. **코호트 간 비교에
    쓸 수 없다** — 체결의 견적 손익은 그 시점 자본에 비례하고(``risk/edge_policy.py:48`` 의
    ``equity × risk_fraction``, 사이징 상한도 ``portfolio.equity`` 배수), 자본은 실현손익으로
    복리 성장한다. 그래서 IS 가 자본을 두 배로 불린 뒤의 OOS −1R 은 견적으로 두 배 크고, seed
    재시작 시뮬은 그 커진 금액을 원래 seed 로 나눠 **낙폭%를 부풀린다**(초안의 "seed 재시작이면
    비교 가능"이라는 주장은 틀렸다 — quant REFUTE F1, 2026-08-17 정정). 이 필드는 "그 구간의
    체결을 그 자체로 굴리면 어땠나"라는 절대 금액 감각용이다.

    표본 수는 두 개다(둘 다 ``performance`` 에 실린다): ``trades`` = 완전 청산 건수,
    ``net_r_samples`` = 그중 net-R 이 기록된 건수. 기대값·R 낙폭은 후자로만 계산되므로 일관성
    라벨의 표본 게이트도 **둘의 최솟값**을 본다(:func:`_consistency`).
    """

    performance: GroupPerformance
    #: R 공간 최대 낙폭(단위 R, 부호 없는 크기) — 코호트 간 비교는 이 값으로만 한다.
    max_drawdown_r: float
    max_drawdown_pct_seed_restarted: float
    max_drawdown_quote_seed_restarted: float
    first_entry_at: Optional[datetime]
    last_close_at: Optional[datetime]

    def as_document(self) -> Dict[str, object]:
        document = self.performance.as_document()
        document.update(
            {
                "max_drawdown_r": _round(self.max_drawdown_r),
                "max_drawdown_pct_seed_restarted": _round(
                    self.max_drawdown_pct_seed_restarted
                ),
                "max_drawdown_quote_seed_restarted": _round(
                    self.max_drawdown_quote_seed_restarted
                ),
                "first_entry_at": _iso(self.first_entry_at),
                "last_close_at": _iso(self.last_close_at),
            }
        )
        return document


@dataclass(frozen=True)
class ConsistencyVerdict:
    """IS↔OOS 기대값의 **부호 일치** 관찰 — 라벨일 뿐 게이트가 아니다.

    기대값 = 각 코호트의 ``net_r_average``. 이 모듈이 이미 잠근 항등식(승률 가중 기대값 =
    R 표본 평균, :class:`TradeDistribution` 주석)에 따라 그 값이 곧 expectancy_r 이므로
    **두 번째 수식을 만들지 않는다**. 입력이 된 두 수를 함께 실어 라벨을 스스로 검산할 수 있게 한다.
    """

    label: str
    in_sample_expectancy_r: Optional[float]
    out_of_sample_expectancy_r: Optional[float]
    sign_agreement: Optional[bool]
    both_positive: Optional[bool]
    minimum_cohort_trades: int

    def as_document(self) -> Dict[str, object]:
        return {
            "label": self.label,
            "in_sample_expectancy_r": _round(self.in_sample_expectancy_r),
            "out_of_sample_expectancy_r": _round(self.out_of_sample_expectancy_r),
            "sign_agreement": self.sign_agreement,
            "both_positive": self.both_positive,
            "minimum_cohort_trades": self.minimum_cohort_trades,
        }


@dataclass(frozen=True)
class HoldoutSplit:
    """선언된 IS/OOS 분할과 그 위의 성적 — **측정이지 선택이 아니다**.

    * 경계(``boundary_at``) = ``window_start + (window_end − window_start) × (1 −
      fraction)``. 데이터셋 창에서만 유도되므로 전략·매뉴얼·파라미터를 바꿔도 같은 창이면
      **같은 시각**이다(성적표끼리 나란히 놓을 수 있는 유일한 조건). 창을 모르면 지어내지 않고
      ``available=False`` + ``reason`` 으로 낸다.
    * 배정 = :data:`SPLIT_ATTRIBUTION`(진입 체결 시각). 진입 시각이 없는 트레이드는 어느
      코호트에도 넣지 않고 ``unattributed_trades`` 로 센다(추정 배정 금지). 경계 뒤 ADD 의
      비대칭은 그 상수 문서에 선언돼 있다.
    * ``full`` 은 :attr:`QuantReport.overall` 과 같은 코호트다(시스템-청산 제외 후 전략 코호트) —
      분할이 헤드라인과 다른 모집단을 세지 않는다는 잠금.
    * ``learning_state`` = 이 런에서 학습 평면이 갱신됐는가의 **실측**(:func:`_learning_state`).
      ``frozen`` 이 아니면 OOS 가 파라미터를 만든 것이므로 부호 비교는 과적합 가드가 아니다 →
      일관성 라벨을 :data:`CONSISTENCY_LEARNING_NOT_FROZEN` 로 강등하고 경고를 단다.
    * 이 분할이 주는 독립성은 **파라미터 독립**이지 경로 독립이 아니다
      (:data:`CONSISTENCY_UNAVAILABLE` 위 주석의 경로 결합 목록 참조).

    **AcceptanceSpec 재사용 판정(0-A, 강제 재사용 기각).** ``learn/acceptance.py`` 의
    :class:`~auto_trade.research.learn.acceptance.AcceptanceSpec` 은 이 자리에 맞지 않아 호출하지 않는다.
    근거는 세 가지이고 전부 그 파일의 실코드다:

    1. ``AcceptanceMetrics`` 는 18개 필드를 **전부** 요구한다 — ``dsr_probability`` ·
       ``pbo`` · ``bh_q`` · ``n_eff`` · ``regime_coverage`` · ``expected_shortfall_r`` ·
       ``reported_capacity_notional`` · ``reported_fill_rate`` 등. 리플레이 성적표는 그중
       어느 것도 생산하지 않는다. 넣으려면 값을 **지어내야** 하고(0-A 위반), 0 으로 채우면
       ``evaluate_acceptance`` 는 항상 REJECT 를 뱉는다 — 측정 축에 붙은 상시 거짓 탈락 도장이다.
    2. 그 계약은 **ONE-SHOT 캠페인 승격**용이다(docstring: "Frozen ONE-SHOT campaign promotion
       contract"). 짝인 ``learn/trials.py`` 의 홀드아웃 봉인은 열람 1회 + 열람 후 trial 추가
       금지다. 배치는 같은 창을 전략마다·재실행마다 다시 채점하므로, 그 원장에 물리면 첫 런이
       홀드아웃을 태워 나머지가 전부 거부되거나(운영 불가) 봉인을 우회하게 된다(규율 파괴).
    3. 이 블록은 **판정하지 않는다**. 통과 기준은 대표님이 확정할 몫이고(plan.md:133) 그때
       ``AcceptanceMetrics.holdout_direction_consistent`` 로 들어갈 입력이 바로 여기
       :attr:`consistency` 의 ``both_positive``/``sign_agreement`` 다 — 재사용은 **그 시점의
       한 필드 배선**이지 지금의 강제 호출이 아니다.
    """

    available: bool
    reason: Optional[str]
    fraction: float
    attribution: str
    learning_state: str
    boundary_at: Optional[datetime]
    window_start: Optional[datetime]
    window_end: Optional[datetime]
    minimum_cohort_trades: int
    full: SplitCohort
    in_sample: Optional[SplitCohort]
    out_of_sample: Optional[SplitCohort]
    unattributed_trades: int
    consistency: ConsistencyVerdict

    def as_document(self) -> Dict[str, object]:
        return {
            "available": self.available,
            "reason": self.reason,
            "fraction": _round(self.fraction),
            "attribution": self.attribution,
            "learning_state": self.learning_state,
            # 코호트 낙폭 두 기준의 뜻은 리포트가 스스로 말한다(코호트마다 반복하지 않고 여기 한 번).
            "cohort_drawdown_note": COHORT_DRAWDOWN_NOTE,
            "boundary_at": _iso(self.boundary_at),
            "window_start": _iso(self.window_start),
            "window_end": _iso(self.window_end),
            "minimum_cohort_trades": self.minimum_cohort_trades,
            "full": self.full.as_document(),
            "in_sample": None if self.in_sample is None else self.in_sample.as_document(),
            "out_of_sample": (
                None if self.out_of_sample is None else self.out_of_sample.as_document()
            ),
            "unattributed_trades": self.unattributed_trades,
            "consistency": self.consistency.as_document(),
        }


# ── 여정 평면 (MFE/MAE) ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ExcursionCensus:
    """이 런의 ``position_excursions`` 요약 — "얼마까지 갔다가 얼마를 반납했나".

    실현 net-R 만으로는 관리(익절 사다리·트레일·보유시간)를 채점할 수 없다: 같은 -0.2R 이라도
    "1.8R 까지 갔다가 반납한 것"과 "한 번도 유리하게 가지 못한 것"은 다른 병이다. 이 평면은
    청산 복기 레인이 포지션마다 한 번 봉인한 여정(``learn/excursion_stats``)을 그대로 요약한다
    — 이 리포트는 아무것도 다시 계산하지 않는다.

    **네 가지** 상태를 구분해 말한다(빈 화면·조용한 0 금지): 평면이 없다(``available=False`` +
    사유) / 평면은 있는데 행이 없다(``available=True``, ``count=0``) / 행이 있다(요약 전량) /
    그리고 어느 경우든 **``pending``** — 완전종결됐는데 아직 복기 verdict 가 없는 포지션 수.

    ``pending`` 이 네 번째 상태인 이유 (S05): 구판의 ``count=0`` 은 두 개의 아주 다른 사실을
    한 얼굴로 냈다 — "이 창의 거래는 되돌림이 없었다"와 "창이 성숙 지평보다 짧아 **아직 아무도
    복기하지 않았다**". 후자는 데이터가 없는 것이 아니라 **아직 시간이 안 된 것**이고, 그 창의
    관리 성적을 0 으로 읽으면 안 된다. 그래서 종결 포지션 수에서 verdict 가 있는 포지션 수를
    빼서 그 크기를 세고, 사유(``pending_reason``)로 무엇을 기다리는지 말한다.
    """

    available: bool
    reason: str | None = None
    count: int = 0
    mfe_r: Mapping[str, float | None] = field(default_factory=dict)
    mae_r: Mapping[str, float | None] = field(default_factory=dict)
    peak_giveback_r: Mapping[str, float | None] = field(default_factory=dict)
    time_to_peak_seconds: Mapping[str, float | None] = field(default_factory=dict)
    hit_rate_mfe_ge_1r: float | None = None
    #: 완전종결됐으나 복기 verdict 가 아직 없는 포지션 수 (미성숙 / 펀딩 미완 / 셀 없음).
    pending: int = 0
    pending_reason: str | None = None

    def _pending_document(self) -> dict[str, object]:
        document: dict[str, object] = {"pending": self.pending}
        if self.pending:
            document["pending_reason"] = self.pending_reason or EXCURSION_PENDING_REASON
        return document

    def as_document(self) -> dict[str, object]:
        if not self.available:
            return {"available": False, "reason": self.reason, **self._pending_document()}
        if self.count == 0:
            return {"available": True, "count": 0, **self._pending_document()}
        return {
            "available": True,
            "count": self.count,
            "mfe_r": dict(self.mfe_r),
            "mae_r": dict(self.mae_r),
            "peak_giveback_r": dict(self.peak_giveback_r),
            "time_to_peak_seconds": dict(self.time_to_peak_seconds),
            "hit_rate_mfe_ge_1r": _round(self.hit_rate_mfe_ge_1r),
            "hit_rate_note": EXCURSION_HIT_RATE_NOTE,
            **self._pending_document(),
        }


def _excursion_summary(values: Sequence[float]) -> dict[str, float | None]:
    """min/p25/median/p75/max/mean — 분위수는 ``_quartiles`` 하나가 소유한다(이원화 금지)."""
    ordered = sorted(float(value) for value in values)
    q1, median, q3 = _quartiles(ordered)
    return {
        "min": _round(ordered[0]) if ordered else None,
        "p25": _round(q1),
        "median": _round(median),
        "p75": _round(q3),
        "max": _round(ordered[-1]) if ordered else None,
        "mean": _round(sum(ordered) / len(ordered)) if ordered else None,
    }


def _reviewed_position_ids(path: Path) -> Tuple[frozenset, bool]:
    """복기 verdict 를 가진 position_id 전량과 "그 평면을 읽을 수 있었나".

    ``pending`` 의 분자다: 종결 − 복기됨. 평면을 못 읽으면 뺄셈을 하지 않는다(못 읽은 것을
    "복기 0 건"으로 세면 종결 전량이 pending 으로 부풀어 거짓 사실이 된다).
    """
    connection = _connect_readonly(path)
    if connection is None:
        return frozenset(), False
    try:
        rows = connection.execute("SELECT position_id FROM exit_reviews").fetchall()
    except sqlite3.Error:
        return frozenset(), False
    finally:
        connection.close()
    return frozenset(str(row["position_id"]) for row in rows), True


def _read_excursions(
    path: Path, *, closed_position_ids: Sequence[str] = ()
) -> ExcursionCensus:
    """런 store 의 학습 평면에서 여정 원장을 읽는다 (read-only — 이 리포트는 쓰지 않는다).

    ``closed_position_ids`` = 이 창에서 **완전종결**된 포지션 전량. 그중 복기 verdict 가 없는
    것이 ``pending`` 이다 — 창이 성숙 지평보다 짧거나(가장 흔함), 정산 증빙이 아직 없거나,
    귀속 셀이 서지 않은 포지션. 이 수를 세지 않으면 "행 0"이 두 사실을 한 얼굴로 낸다.
    """
    reviewed, reviews_readable = _reviewed_position_ids(path)
    pending_ids = (
        [item for item in closed_position_ids if item not in reviewed]
        if reviews_readable
        else list(closed_position_ids)
    )
    pending = len(pending_ids)
    pending_reason = (
        EXCURSION_PENDING_REASON
        if reviews_readable
        else EXCURSION_PENDING_REVIEWS_UNREADABLE
    )
    connection = _connect_readonly(path)
    if connection is None:
        return ExcursionCensus(
            available=False,
            reason=f"run store has no readable {path.name} (the exit-review lane wrote none)",
            pending=pending,
            pending_reason=pending_reason,
        )
    try:
        rows = connection.execute(
            "SELECT mfe_r, mae_r, peak_giveback_r, time_to_peak_seconds "
            "FROM position_excursions"
        ).fetchall()
    except sqlite3.Error as exc:
        # 테이블 부재도 여기로 온다 — 평면이 없다는 사실을 사유와 함께 말하고, 0 으로 위장하지 않는다.
        return ExcursionCensus(
            available=False,
            reason=f"position_excursions plane is unreadable in {path.name}: {exc}",
            pending=pending,
            pending_reason=pending_reason,
        )
    finally:
        connection.close()

    mfe = [value for value in (_optional_float(row["mfe_r"]) for row in rows) if value is not None]
    mae = [value for value in (_optional_float(row["mae_r"]) for row in rows) if value is not None]
    giveback = [
        value
        for value in (_optional_float(row["peak_giveback_r"]) for row in rows)
        if value is not None
    ]
    time_to_peak = [
        value
        for value in (_optional_float(row["time_to_peak_seconds"]) for row in rows)
        if value is not None
    ]
    if not rows:
        return ExcursionCensus(
            available=True, count=0, pending=pending, pending_reason=pending_reason
        )
    _, time_median, _ = _quartiles(sorted(time_to_peak))
    return ExcursionCensus(
        available=True,
        count=len(rows),
        pending=pending,
        pending_reason=pending_reason,
        mfe_r=_excursion_summary(mfe),
        mae_r=_excursion_summary(mae),
        peak_giveback_r=_excursion_summary(giveback),
        # 정점까지의 시간은 중앙값 하나만 싣는다(분포 전량은 여정 평면 자체가 소유한다).
        # NULL 인 행(정점이 없던 포지션)은 분모에서 빠진다 — 0 초로 위장하지 않는다.
        time_to_peak_seconds={
            "median": _round(time_median),
            "samples": len(time_to_peak),
        },
        hit_rate_mfe_ge_1r=(
            sum(1 for value in mfe if value >= 1.0) / len(mfe) if mfe else None
        ),
    )


# ── 일별 평가자산 W_d (R4 §4 측정 단위) ───────────────────────────────────────────
#: 평가자산의 정의 — 리듀서가 라이브에서 쓰는 그 식 하나다(``risk/portfolio_reducer.py:337``
#: ``equity = cash_balance + funding_pnl + unrealized_pnl``). 여기서 다시 정의하지 않고
#: **오프라인에서 같은 식을 재구성**한다: 런 store 에는 틱별 equity 원장이 없고
#: (``shadow_account_state`` 는 singleton 을 덮어쓴다) 실현 곡선(``capital.curve``)은 청산
#: 시각에만 점이 찍히므로, KST 자정의 미실현 포함 자산은 세 평면에서 다시 세워야 한다.
DAILY_EQUITY_DEFINITION = (
    "W_d = cash + funding + unrealized at KST midnight, rebuilt offline from three run-store "
    "planes: fills (cash = seed + Σrealized − Σfee, and the open-position book), funding "
    "settlements (Σ funding_amount), and observation-snapshot marks (unrealized). Same identity "
    "as risk/portfolio_reducer's marked equity. ℓ_d = ln(W_d / W_{d-1})."
)
#: 자정에 열린 포지션이 있는데 그 심볼의 마크 관측이 없으면 그 날의 W_d 는 **결측**이다.
#: 0 으로 채우거나 마지막 값으로 끌고 가지 않는다(R4 §4: "자정 평가 미확인은 0 채움 금지").
DAILY_EQUITY_MARK_MISSING = "mark unavailable at the KST midnight for an open position"
#: 계좌가 0 이하가 된 날 — log 0 = −∞ 이므로 유한 수익률로 바꾸지 않고 terminal 로 남긴다.
DAILY_EQUITY_TERMINAL_BANKRUPT = "bankrupt"

_KST = timezone(timedelta(hours=9))


@dataclass(frozen=True)
class DailyEquityPoint:
    """KST 달력일 하루의 종료 시점(다음 자정) 평가자산과 그 날의 로그수익."""

    #: KST 달력일 (ISO date).
    day: str
    #: 이 날을 끝내는 KST 자정 (UTC 표기).
    at: datetime
    equity: Optional[float]
    cash: Optional[float]
    funding: Optional[float]
    unrealized: Optional[float]
    #: ℓ_d = ln(W_d / W_{d-1}). 어느 한쪽이 결측·파산이면 ``None``.
    log_return: Optional[float]
    #: 이 날 체결이 하나라도 있었나 (무거래일도 달력에서 빠지지 않는다).
    traded: bool
    #: ``bankrupt`` 이면 계좌가 0 이하 — 이후 날은 전부 terminal 이다.
    terminal: Optional[str] = None
    #: 결측 사유 (``equity is None`` 일 때만).
    reason: Optional[str] = None

    def as_document(self) -> dict[str, object]:
        return {
            "day": self.day,
            "at": self.at.isoformat(),
            # Statistical round-trip: rounding tiny positive equity to zero
            # would manufacture a bankruptcy when this curve is reopened.
            "equity": self.equity,
            "cash": _round(self.cash),
            "funding": _round(self.funding),
            "unrealized": _round(self.unrealized),
            # Statistical input: preserve float round-trip precision, not display precision.
            "log_return": self.log_return,
            "traded": self.traded,
            "terminal": self.terminal,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class FundingSettlement:
    """정산 1건 — W_d 의 funding 항이 라이브 원장과 **같은 규칙**을 쓰기 위해 필요한 축 전부.

    두 시각이 다른 질문에 답한다:

    * ``settlement_at`` = 거래소가 정산한 경계. "이 자정까지 정산됐나"는 이 시각이 답한다.
    * ``observed_at`` = 원장이 그 정산을 인식한 순간. 라이브는 **이 시각**으로 소급 청산
      (backdated close)의 역보정을 판정한다: 청산이 과거 봉으로 소급되면 그 뒤 인식된 정산은
      그 포지션이 실제로 들고 있지 않았으므로 ``funding_pnl`` 에서 빼낸다
      (``infra/effect_store.py:9337-9406``). 오프라인 재구성이 이 규칙을 빼면 W_d 의 funding 이
      리듀서의 ``funding_pnl`` 보다 크다(2026-09-08 검수 S2 #9).
    * ``available_at`` = **원장이 그 정산을 쓸 수 있게 된 시각** = 행의 ``available_at`` 과
      ``written_at`` 중 늦은 쪽. 라이브 정산 게이트가 두 시계를 다 보므로
      (``infra/effect_store.py:6503`` — ``settlement_at <= now AND available_at <= now``)
      오프라인도 같은 계약을 쓴다. 이것을 버리면 UTC 17:00 에 원장에 실린 정산이 UTC 15:00
      (KST 자정) 자산에 유입돼 그 날의 ℓ_d 가 미래를 먹는다(2026-09-08 R2 검수 S0 재현:
      10,000 → 10,500).
    """

    position_id: str
    settlement_at: datetime
    observed_at: datetime
    available_at: datetime
    amount: float


@dataclass(frozen=True)
class DailyEquityCurve:
    """전체 KST 달력일의 W_d 경로 — R4 §4 비교 계약의 단위."""

    available: bool
    reason: Optional[str] = None
    days: Tuple[DailyEquityPoint, ...] = ()
    #: 첫 행의 하루가 **시작될 때**의 평가자산 = 창의 첫 KST 자정 자산. 첫 ℓ_d 의 분모이고,
    #: 낙폭 경로의 시작 고점이다(``None`` = 그 자정이 결측·파산이라 기준선이 없다).
    baseline_equity: Optional[float] = None

    def as_document(self) -> dict[str, object]:
        document: dict[str, object] = {
            "available": self.available,
            "definition": DAILY_EQUITY_DEFINITION,
            "baseline_equity": self.baseline_equity,
            "n_days": len(self.days),
            "missing_days": sum(1 for day in self.days if day.equity is None),
            "no_trade_days": sum(1 for day in self.days if not day.traded),
            "terminal_day": next(
                (day.day for day in self.days if day.terminal is not None), None
            ),
            "days": [day.as_document() for day in self.days],
        }
        if not self.available:
            document["reason"] = self.reason
        return document


def growth_evidence_from_daily_equity(
    curve: DailyEquityCurve, *, candidate_id: str, policy_digest: str,
    code_digest: str, data_identity: str,
):
    """Read-only S18 adapter; supplied lineage must come from the actual run.

    The owner in learn/acceptance evaluates and seals trials. This adapter opens
    no store and never rounds, fills missing days, or manufactures a zero arm.
    """
    from auto_trade.research.learn.acceptance import GrowthEvidence

    problems: List[str] = []
    if not curve.available:
        problems.append(f"daily_equity_unavailable:{curve.reason}")
    prior = curve.baseline_equity
    if type(prior) not in (int, float) or not math.isfinite(prior):
        problems.append("missing_or_invalid_baseline_equity")
    rows: List[Tuple[date, Optional[float]]] = []
    terminal = type(prior) in (int, float) and math.isfinite(prior) and prior <= 0
    for point in curve.days:
        day = date.fromisoformat(point.day)
        expected_at = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=_KST)
        if point.at != expected_at:
            problems.append(f"invalid_kst_close:{point.day}")
        equity = point.equity
        finite_equity = type(equity) in (int, float) and math.isfinite(equity)
        if point.terminal not in (None, "bankrupt"):
            problems.append(f"unknown_terminal:{point.day}")
        if terminal or point.terminal == "bankrupt" or (finite_equity and equity <= 0):
            terminal = True
            value = -math.inf
        else:
            value = point.log_return
            if not finite_equity:
                problems.append(f"missing_or_invalid_equity:{point.day}")
            if (finite_equity and equity > 0 and type(prior) in (int, float)
                    and math.isfinite(prior) and prior > 0 and type(value) in (int, float) and math.isfinite(value)):
                # Difference of logs avoids ratio overflow; tolerate only rounding
                # error, not serializer rounding that turns subthreshold into pass.
                measured = math.log(equity) - math.log(prior)
                if not math.isclose(value, measured, rel_tol=1e-12, abs_tol=1e-12):
                    problems.append(f"log_equity_mismatch:{point.day}")
            elif value is not None:
                problems.append(f"unverifiable_daily_log_return:{point.day}")
        rows.append((day, value))
        prior = equity
    return GrowthEvidence(candidate_id, policy_digest, code_digest, data_identity, tuple(rows), tuple(dict.fromkeys(problems)))


def growth_evaluation_document(evaluation, *, registration=None) -> dict[str, object]:
    """Serialize existing stage verdicts with an exact durable look/window receipt.

    This never opens a dataset or writes a registry. The existing acceptance
    evaluator must have used ledger.for_growth(spec) BEFORE its lazy loader.
    Without that receipt its conservative, unattested result is unchanged.
    ACCEPT here concerns M2/M3/M4 statistical evidence, not execution fidelity or
    proof of achievable live economic performance.
    """
    from auto_trade.research.learn.acceptance import AcceptanceDisposition, GrowthEvaluation
    from auto_trade.research.learn.trials import GrowthLookReceipt, TrialWindow

    if type(evaluation) is not GrowthEvaluation:
        raise ValueError("a typed growth evaluation is required")
    document = evaluation.as_document()
    if registration is None:
        return document
    if type(registration) is not GrowthLookReceipt or evaluation.holdout_access is None:
        raise ValueError("growth registration requires a bound holdout evaluation")
    spec, access = evaluation.spec, evaluation.holdout_access
    actual = (registration.trial_id, registration.campaign_id, registration.candidate_id,
        registration.spec_digest, registration.look_index, registration.window,
        registration.code_digest, registration.policy_digest, registration.data_identity,
        registration.requested_at)
    expected = (spec.trial_id, spec.campaign_id, spec.candidate_id, spec.digest, spec.look_index,
        TrialWindow(spec.window_start, spec.window_end), spec.code_digest, spec.policy_digest,
        spec.data_identity, access.requested_at)
    if (actual != expected or (access.trial_id, access.campaign_id, access.data_identity) !=
            (spec.trial_id, spec.campaign_id, spec.data_identity)
            or registration.written_at.tzinfo is None or registration.written_at.utcoffset() is None
            or registration.written_at < access.requested_at):
        raise ValueError("growth look/window receipt differs from evaluated lineage")
    document["registry"] = {
        "scope": "all_final_holdouts_in_shared_trial_ledger", "look_index": registration.look_index,
        "trial_id": registration.trial_id, "spec_digest": registration.spec_digest,
        "candidate_id": registration.candidate_id, "campaign_id": registration.campaign_id,
        "code_digest": registration.code_digest, "policy_digest": registration.policy_digest,
        "data_identity": registration.data_identity, "window_start": registration.window.start.isoformat(),
        "window_end": registration.window.end.isoformat(), "timezone": "Asia/Seoul",
        "requested_at": _iso(registration.requested_at), "written_at": _iso(registration.written_at),
        "durable": registration.durable,
    }
    attested = {"holdout_not_bound", "look_sequence_not_attested", "physical_window_overlap_not_attested"}
    document["unresolved"] = [reason for reason in evaluation.unresolved if reason not in attested]
    if registration.durable is not True:
        document["unresolved"].append("trial_registry_not_durable")
    dispositions = [stage.disposition for stage in evaluation.stages]
    incomplete = ({s.stage for s in evaluation.stages} != {"M2", "M3", "M4"} or len(evaluation.stages) != 3)
    if document["unresolved"] or incomplete or AcceptanceDisposition.INCONCLUSIVE in dispositions:
        final = AcceptanceDisposition.INCONCLUSIVE
    elif AcceptanceDisposition.REJECT in dispositions:
        final = AcceptanceDisposition.REJECT
    else:
        final = AcceptanceDisposition.ACCEPT
    document["final_disposition"] = final.value
    return document


def _kst_midnights(start: datetime, end: datetime) -> Tuple[datetime, ...]:
    """``[start, end]`` 안의 KST 자정 순간들 — 좌표 SSOT 는 유니버스가 소유한다.

    ``replay/universe._kst_midnight_coordinates`` 가 전진 좌표(자정−1ms)를 만드는 그 함수이고,
    리플레이의 kill·리스크 일 경계가 실제로 밟는 순간이 그것이다. 여기서 같은 달력 산수를 두
    번째로 구현하면 "리포트가 부르는 자정"과 "런이 밟은 자정"이 갈라진다(사설 이름을 그대로
    쓰는 이유 = ``universe.py`` 에 공개 별칭을 새로 만들지 않기 위함, driver 의 전례와 동일).
    """
    from auto_trade.research.replay.universe import _kst_midnight_coordinates

    # The calendar takes midnight-1ms coordinates, while this API takes instants.
    # Integer timedelta arithmetic avoids rounding sub-ms bounds through float timestamps.
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    millisecond = timedelta(milliseconds=1)
    start_ms = (start - epoch) // millisecond - 1
    end_ms = (end - epoch) // millisecond - 1
    return tuple(
        instant
        for coordinate in _kst_midnight_coordinates(start_ms, end_ms)
        if start <= (instant := epoch + (coordinate + 1) * millisecond) <= end
    )


def reconstruct_daily_equity(
    *,
    fills: Sequence[Mapping[str, object]],
    settlements: Sequence[FundingSettlement],
    marks: Mapping[str, _Series],
    seed_equity: float,
    window_start: datetime,
    window_end: datetime,
) -> DailyEquityCurve:
    """세 평면에서 KST 자정 평가자산 경로를 다시 세운다 (순수 함수 — I/O 0).

    **완전한 KST 달력일만 싣는다**: 한 행이 되려면 그 날의 시작 자정과 끝 자정이 **둘 다** 창
    안에 있어야 한다. 그래서 첫 행은 창의 **두 번째** 자정으로 끝나는 날이고, 첫 자정 앞 토막
    (예: 09:00 KST 에 시작한 창의 그날 나머지 15 시간)은 하루가 아니므로 행이 되지 않는다.
    체결이 하나도 없던 날은 빠지지 않는다(R4 §4 "전체 달력일·무거래일 포함").

    기준선 W_0 = **첫 자정의 평가자산**이다(창 시작의 ``seed_equity`` 가 아니다). 앞 토막을
    행으로 세지 않는 것과 같은 이유다: 첫 ℓ_d 가 seed 대비면 그것은 "하루의 수익률"이 아니라
    "토막 + 하루"의 수익률이고, 그 수를 달력일 통계에 섞으면 첫날만 창 길이에 따라 값이 변한다
    (2026-09-08 검수 S1 #7/#5). 첫 자정 자산이 결측·파산이면 첫 행의 ℓ_d 는 ``None`` 이다.
    """
    midnights = _kst_midnights(window_start, window_end)
    if len(midnights) < 2:
        return DailyEquityCurve(
            available=False,
            reason=(
                "the run window does not contain a full KST calendar day "
                f"({window_start.isoformat()} .. {window_end.isoformat()}) — a complete day "
                "needs the midnight that starts it and the midnight that ends it"
            ),
        )
    ordered = sorted(
        fills, key=lambda fill: (fill["observed_at"], str(fill.get("event_id", "")))
    )
    settled = sorted(settlements, key=lambda item: (item.settlement_at, item.position_id))
    traded_days = {
        fill["observed_at"].astimezone(_KST).date().isoformat() for fill in ordered
    }

    points: list = []
    baseline: Optional[float] = None
    # 첫 자정은 **기준선만** 만든다 — 그 자정으로 끝나는 하루는 창 안에서 시작하지 않았으므로
    # 행이 아니다. 자산 계산은 똑같이 돌려서(아래 ``emit``) 기준선·파산 상태를 세운다.
    previous_equity: Optional[float] = float(seed_equity)
    bankrupt = False
    for index, at in enumerate(midnights):
        emit = index > 0
        day = (at.astimezone(_KST).date() - timedelta(days=1)).isoformat()
        traded = day in traded_days
        if bankrupt:
            if emit:
                points.append(
                    DailyEquityPoint(
                        day=day,
                        at=at,
                        equity=None,
                        cash=None,
                        funding=None,
                        unrealized=None,
                        log_return=None,
                        traded=traded,
                        terminal=DAILY_EQUITY_TERMINAL_BANKRUPT,
                    )
                )
            continue
        cash = float(seed_equity)
        book: dict = {}
        for fill in ordered:
            if fill["observed_at"] > at:
                break
            if fill["available_at"] > at:
                # 시장 사건은 자정 이전이지만 원장은 자정 뒤에 알았다 — 그 자정의 현금·장부가
                # 아니다(정산과 같은 두 시계 계약, ``infra/effect_store.py:9513``).
                continue
            cash += float(fill["realized_pnl"]) - float(fill["fee_quote"])
            _apply_fill_to_book(book, fill)
        # 포지션별 **완전 청산 시각** — 라이브의 역보정이 기준으로 삼는 그 순간(청산 체결의
        # ``observed_at``). **이 자정에 원장이 보는 체결로만** 세운다: 전체 체결로 세우면 자정
        # 뒤에 원장이 알게 된 소급 청산이 자정 전 펀딩 손실을 그 자정 자산에서 지운다(현금·
        # 정산 두 평면이 ``available_at`` 을 지키는데 그 사이의 파생값 하나가 미래를 먹는
        # 경로 — 2026-09-08 R3 검수 S0 재현: 9,500 → 10,000).
        closed_at = _position_close_times(ordered, at=at)
        funding = sum(
            row.amount
            for row in settled
            # 정산 경계와 **원장 가용 시각**을 다 대조한다 — 라이브 정산 게이트와 같은 계약
            # (``infra/effect_store.py:6503``). 정산 시각만 보면 자정 뒤에 원장이 알게 된
            # 금액이 그 자정 자산에 미리 들어간다(R2 검수 S0).
            if row.settlement_at <= at
            and row.available_at <= at
            and _funding_accrued(row, closed_at)
        )
        unrealized, missing_symbol = _unrealized_at(book, marks=marks, at=at)
        if unrealized is None:
            if emit:
                points.append(
                    DailyEquityPoint(
                        day=day,
                        at=at,
                        equity=None,
                        cash=float(cash),
                        funding=float(funding),
                        unrealized=None,
                        log_return=None,
                        traded=traded,
                        reason=f"{DAILY_EQUITY_MARK_MISSING} ({missing_symbol})",
                    )
                )
            # 결측은 사슬을 끊는다 — 다음 날의 ℓ_d 는 결측 자산과 비교할 수 없다.
            previous_equity = None
            continue
        equity = cash + funding + unrealized
        if equity <= 0:
            bankrupt = True
            if emit:
                points.append(
                    DailyEquityPoint(
                        day=day,
                        at=at,
                        equity=float(equity),
                        cash=float(cash),
                        funding=float(funding),
                        unrealized=float(unrealized),
                        log_return=None,
                        traded=traded,
                        terminal=DAILY_EQUITY_TERMINAL_BANKRUPT,
                    )
                )
            previous_equity = None
            continue
        log_return = (
            math.log(equity / previous_equity)
            if previous_equity is not None and previous_equity > 0
            else None
        )
        if emit:
            points.append(
                DailyEquityPoint(
                    day=day,
                    at=at,
                    equity=float(equity),
                    cash=float(cash),
                    funding=float(funding),
                    unrealized=float(unrealized),
                    log_return=log_return,
                    traded=traded,
                )
            )
        else:
            baseline = float(equity)
        previous_equity = equity
    return DailyEquityCurve(
        available=True, days=tuple(points), baseline_equity=baseline
    )


def _position_close_times(
    ordered: Sequence[Mapping[str, object]], *, at: datetime
) -> Dict[str, datetime]:
    """포지션 id → 그 포지션이 **0 이 된** 체결의 ``observed_at`` (열린 채면 키 없음).

    ``at`` 시점의 **원장이 보는** 체결만 센다 — 현금·장부를 세우는 그 필터와 같은 두 시계
    계약(``observed_at <= at`` 그리고 ``available_at <= at``)이다. 이것이 없으면 미래에 원장에
    실릴 소급 청산이 과거 자정의 펀딩 역보정을 앞당긴다(R3 검수 S0).
    """
    book: dict = {}
    closed: Dict[str, datetime] = {}
    for fill in ordered:
        if fill["observed_at"] > at:
            break
        if fill["available_at"] > at:
            continue
        position_id = str(fill["position_id"])
        was_open = position_id in book
        _apply_fill_to_book(book, fill)
        if was_open and position_id not in book:
            closed[position_id] = fill["observed_at"]
    return closed


def _funding_accrued(
    row: "FundingSettlement", closed_at: Mapping[str, datetime]
) -> bool:
    """이 정산이 그 포지션에 실제로 accrue 됐나 — 라이브 역보정과 같은 판정.

    소급 청산(backdated close)은 청산 체결의 ``observed_at`` 보다 **뒤에 인식된** 정산을
    ``funding_pnl`` 에서 빼낸다(``infra/effect_store.py:9337-9406``). 오프라인도 같은 잣대를
    써야 W_d 의 funding 이 리듀서의 그 값과 같다.
    """
    closed = closed_at.get(row.position_id)
    return closed is None or row.observed_at <= closed


def _apply_fill_to_book(book: dict, fill: Mapping[str, object]) -> None:
    """체결 하나를 열린-포지션 장부에 적용한다 (수량·가중평균 진입가만 — 판정 0)."""
    position_id = str(fill["position_id"])
    action = str(fill["action"])
    quantity = float(fill["quantity"])
    price = float(fill["price"])
    entry = book.get(position_id)
    if action in _OPEN_ACTIONS:
        if entry is None:
            book[position_id] = {
                "symbol": fill.get("symbol"),
                "side": str(fill["side"]),
                "quantity": quantity,
                "entry_price": price,
            }
            return
        total = entry["quantity"] + quantity
        if total <= _OPEN_QTY_EPS:
            book.pop(position_id, None)
            return
        entry["entry_price"] = (
            entry["entry_price"] * entry["quantity"] + price * quantity
        ) / total
        entry["quantity"] = total
        return
    if entry is None:
        return
    entry["quantity"] -= quantity
    if entry["quantity"] <= _OPEN_QTY_EPS:
        book.pop(position_id, None)


def _unrealized_at(
    book: Mapping[str, Mapping[str, object]],
    *,
    marks: Mapping[str, _Series],
    at: datetime,
) -> Tuple[Optional[float], Optional[str]]:
    """열린 장부의 미실현 손익 — 마크가 하나라도 없으면 ``(None, 그 심볼)``.

    fail-closed 인 이유는 라이브 리듀서와 같다(``MarkUnavailable``): 한 심볼의 마크가 없는데
    나머지만 더하면 그 날의 평가자산이 **조용히 틀린 수**가 된다. 없는 것은 없다고 말한다.
    """
    total = 0.0
    stamp = at.timestamp()
    for entry in book.values():
        symbol = entry.get("symbol")
        if not symbol:
            return None, UNRECORDED
        mark = _value_at(marks.get(str(symbol).upper()), stamp)
        if mark is None:
            return None, str(symbol)
        move = float(mark) - float(entry["entry_price"])
        signed = move if str(entry["side"]).lower() == "long" else -move
        total += float(entry["quantity"]) * signed
    return total, None


def _read_funding_settlements(path: Path) -> Tuple[FundingSettlement, ...]:
    """``shadow_funding_settlements`` 행 전량 — W_d 의 funding 항.

    정산 시각은 ``settlement_at``(거래소가 정산한 그 경계)를 쓰고, 옛 행처럼 비어 있으면
    ``observed_at`` 으로 내려간다. **원장 가용 시각도 함께 읽는다**(``available_at``·
    ``written_at`` 중 늦은 쪽): 라이브 정산 게이트가 두 시계를 다 보는데
    (``infra/effect_store.py:6503``) 오프라인이 정산 시각만 보면 자정 뒤에 원장에 실린 금액이
    그 자정 자산에 들어간다(R2 검수 S0). 두 컬럼이 다 비어 있는 옛 행은 그 행이 들고 있는
    가장 늦은 시계(``settlement_at``·``observed_at``)로 내려간다 — 없는 시각을 지어내지 않고,
    그 행이 증명할 수 있는 만큼만 쓴다. **인식 시각(``observed_at``)과 포지션 id 도 함께 싣는다**:
    라이브 원장이 소급 청산의 역보정을 그 두 축으로 판정하므로, 그것 없이는 오프라인 W_d 가
    라이브 ``funding_pnl`` 과 다른 수가 된다(:class:`FundingSettlement`).

    파싱 못 하는 행은 **버리지 않고** 런을 조용히 낙관적으로 만들지 않기 위해 로그로 드러낸 뒤
    제외한다(그 사실은 W_d 의 결측이 아니라 금액 누락이므로 합계가 계좌 원장과 어긋나며,
    재구성 검증 테스트가 그것을 잡는다).
    """
    connection = _connect_readonly(path)
    if connection is None:
        return ()
    try:
        rows = connection.execute(
            # ``SELECT *`` 인 이유: 가용 시각 컬럼을 이름으로 골라 읽으면 그 컬럼이 없는 세대의
            # DB 에서 쿼리 자체가 죽고, 아래 except 가 그것을 "정산 0 건"으로 삼킨다(조용한
            # 폴백). 열은 :func:`_row_value` 로 있으면 읽고 없으면 없다고 말한다.
            "SELECT * FROM shadow_funding_settlements ORDER BY settlement_at, observed_at"
        ).fetchall()
    except sqlite3.Error as exc:
        logger.warning("quant report cannot read funding settlements: %s", exc)
        return ()
    finally:
        connection.close()
    settlements = []
    for row in rows:
        observed = _instant(row["observed_at"])
        raw = row["settlement_at"] or row["observed_at"]
        parsed = _instant(raw)
        if parsed is None or observed is None:
            logger.warning("funding settlement row has an unparseable time: %r", raw)
            continue
        known = [
            stamp
            for stamp in (
                _instant(_row_value(row, "available_at")),
                _instant(_row_value(row, "written_at")),
            )
            if stamp is not None
        ]
        available = max(known) if known else max(parsed, observed)
        settlements.append(
            FundingSettlement(
                position_id=str(row["position_id"]),
                settlement_at=parsed,
                observed_at=observed,
                available_at=available,
                amount=float(row["funding_amount"]),
            )
        )
    return tuple(settlements)


# ── 승격 평가 (연구 재생과 분리) ──────────────────────────────────────────────────
#: 이 성적표가 어떤 용도의 산출인가. 리플레이 리포트는 **연구 재생**이 기본이다 — 같은 창을
#: 몇 번이든 다시 채점해도 되는 측정이고, 캠페인 홀드아웃을 열지 않는다. 승격 평가는 별개
#: 규율(캠페인 1회 열람·봉인)이며 그 라벨은 드라이버 리포트의 ``review.evaluation_mode`` 가
#: 소유한다. 여기서는 "이 리포트가 인수 판정의 입력을 얼마나 생산했는가"만 정직하게 낸다.
ACCEPTANCE_MODE_RESEARCH = "research_replay"
#: 생산자가 **구조적으로 없는** 입력 — 임의 통과값을 넣지 않고 이름을 그대로 돌려준다.
#: 왜 각각 없는지(추측이 아니라 이 리포트가 읽는 평면에 그 사실이 없다):
#: * ``dsr_probability``/``pbo``/``bh_q`` — 다중 시험 보정은 **시도 전량의 계보**를 요구하는데
#:   이 리포트는 런 하나만 본다(계보는 ``learn/trials`` 평면의 몫).
#: * ``worst_core_cell_net_r_lcb`` — 셀별 하한은 졸업 평면(``learn/calibration``)의 산출이다.
#: * ``base_cost_passed``/``stressed_cost_passed`` — 비용 스트레스는 다른 비용 가정으로 창을
#:   **다시 돌려야** 나온다(한 런의 사후 계산으로는 만들 수 없다).
#: * ``outer_fold_direction_consistent``/``holdout_direction_consistent`` — 캠페인 축(폴드·홀드
#:   아웃 간 부호 일관)이지 런 축이 아니다. 같은 이름의 IS/OOS 분할(``split``)은 **이 창을 둘로
#:   자른 것**이라 외부 폴드가 아니다 — 그것으로 이 칸을 채우면 라벨이 거짓말한다.
#: * ``reported_capacity_notional``/``reported_fill_rate`` — 호가 깊이 실측이 필요한데 이 런의
#:   체결은 **모델 북** 위에 서 있다(``fidelity.execution == MODELED``): 모델이 만든 체결률을
#:   실측 체결률로 보고하면 그 자체가 거짓 증거다.
#: * ``net_r_lcb``/``profit_factor_lcb`` — 이 리포트가 내는 것은 **점추정**(net_r 합·PF)이고
#:   인수 기준이 요구하는 것은 **하한**이다. 점추정을 하한 칸에 넣는 것은 불확실성을 0 으로
#:   선언하는 것과 같다.
#: * ``regime_coverage`` — "충분한 레짐을 봤나"는 선언된 레짐 모집단이 있어야 분모가 선다.
#:   이 런은 자기가 만난 레짐만 알 뿐 모집단을 모른다.
#: * ``expected_shortfall_r`` — 인수 임계(``maximum_expected_shortfall_r`` = 2.0)의 단위는
#:   **R**(트레이드 리스크 배수)인데 이 리포트가 잴 수 있는 꼬리는 **일 로그수익**의 꼬리다.
#:   두 단위를 같은 게이트에 넣으면 로그수익 0.03 이 임계 2.0 을 언제나 통과해 "상시 통과
#:   게이트"가 된다(2026-09-08 검수 S1 #3 — 임의 통과값 금지 계약 위반). 그래서 R 칸은
#:   **미생산**으로 두고, 실제로 잰 일 로그수익 꼬리는 단위를 이름에 박아
#:   :data:`OBSERVED_DAILY_TAIL_FIELD` 로 ``acceptance.observed`` 에 따로 싣는다.
ACCEPTANCE_UNPRODUCED_FIELDS: Tuple[str, ...] = (
    "bh_q",
    "base_cost_passed",
    "dsr_probability",
    "expected_shortfall_r",
    "holdout_direction_consistent",
    "net_r_lcb",
    "outer_fold_direction_consistent",
    "pbo",
    "profit_factor_lcb",
    "regime_coverage",
    "reported_capacity_notional",
    "reported_fill_rate",
    "stressed_cost_passed",
    "worst_core_cell_net_r_lcb",
)
#: W_d 경로가 있어야만 생산되는 입력 — 창에 완전한 KST 달력일이 없으면 이것들도 미생산이다.
ACCEPTANCE_DAILY_EQUITY_FIELDS: Tuple[str, ...] = (
    "calendar_days",
    "max_drawdown_duration_days",
    "max_drawdown_fraction",
)
#: 인수 입력이 **아닌** 관측치의 이름 — 단위를 이름이 싣는다. 최악 5% 일의 평균 로그수익
#: (부호 그대로: 음수 = 손실). "손실만 골라 tail 로 나누기"가 아니라 **정렬한 일 수익 하위
#: 5% 의 평균**이다 — 손실 날이 tail 보다 적으면 분모가 tail 이라 꼬리를 과소평가한다
#: (2026-09-08 검수 S2 #4).
OBSERVED_DAILY_TAIL_FIELD = "expected_shortfall_daily_log"
#: 꼬리 분위 — 최악 5%.
DAILY_TAIL_FRACTION = 0.05


@dataclass(frozen=True)
class AcceptanceReadiness:
    """인수 기준 대비 이 런의 **입력 생산 현황** — 판정이 아니라 판정 가능성의 보고.

    왜 ``evaluate_acceptance`` 를 그대로 부르지 않는가 (§3-O③): 그 함수는 18개 입력 전량을
    요구하는데 이 런은 8개만 생산한다. 나머지에 그럴듯한 값을 채우면 아무도 측정하지 않은
    숫자로 산 ACCEPT 나 placeholder 가 찍은 REJECT 가 나온다. 그래서 생산한 것만 **같은 게이트
    표**로 판정하고(``learn/acceptance.ACCEPTANCE_GATES``), 못 만든 것은 이름을 그대로
    ``metric_not_produced:<field>`` 로 올려 그 자체가 INCONCLUSIVE 의 사유가 되게 한다.
    """

    mode: str
    spec_version: str
    spec_digest: str
    disposition: str
    reasons: Tuple[str, ...]
    produced: Mapping[str, object]
    unproduced: Tuple[str, ...]
    #: 이 창에서 **실제로 잰** 값이지만 인수 입력이 아닌 것 — 단위가 spec 의 그 축과 다르다.
    #: 판정에 쓰이지 않으므로 게이트 표에 넣지 않고 이름에 단위를 박아 따로 싣는다.
    observed: Mapping[str, object] = field(default_factory=dict)

    def as_document(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "spec_version": self.spec_version,
            "spec_digest": self.spec_digest,
            "disposition": self.disposition,
            "reasons": list(self.reasons),
            "produced": {
                key: (value if isinstance(value, (bool, int)) else _round(value))
                for key, value in sorted(self.produced.items())
            },
            "unproduced": list(self.unproduced),
            "observed": {
                key: (value if isinstance(value, (bool, int)) else _round(value))
                for key, value in sorted(self.observed.items())
            },
        }


def _acceptance_readiness(
    *,
    daily_equity: DailyEquityCurve,
    trades: Sequence["TradeRecord"],
) -> AcceptanceReadiness:
    """생산 가능한 인수 입력만 만들고 나머지는 이름으로 돌려준다.

    ``n_eff`` 는 종결 트레이드에서 기존 산출기(``learn/effective_n``)가 만들고, 낙폭·달력일은
    **W_d 경로**에서 만든다(실현 곡선이 아니다 — 실현 곡선의 낙폭은 미실현을 빼고 세므로 인수
    기준이 말하는 낙폭이 아니다). W_d 가 없으면 그 둘도 미생산이다. 일 수익의 꼬리는 인수 입력
    이 아니라 관측치로 낸다(:data:`OBSERVED_DAILY_TAIL_FIELD` — 단위가 R 이 아니다).
    """
    from auto_trade.app.bootstrap import correlation_clusters_for
    from auto_trade.research.learn.acceptance import AcceptanceSpec, evaluate_partial_acceptance
    from auto_trade.research.learn.effective_n import (
        EffectiveObservation,
        effective_sample_size,
    )

    # 군집 축 = 라이브 조립이 쓰는 그 상관 클러스터 맵(``app/bootstrap`` SSOT). 심볼을 축으로
    # 쓰면 같은 충격을 함께 맞는 동시 포지션들이 **독립 표본으로 세어져** 유효표본이 부풀고
    # (동일 군집 3 종목 동시 보유 → n_eff 3, 군집 축이면 1), 그 위에 선 인수 판정은 실제보다
    # 강한 증거를 주장한다(2026-09-08 검수 S2 #9). 현재 맵은 전 심볼 → ``crypto-majors`` 하나라
    # 동시 보유가 1 로 접히는 것이 **정직한 값**이다.
    clusters = correlation_clusters_for(
        sorted({trade.symbol for trade in trades if trade.symbol})
    )
    observations = [
        EffectiveObservation(
            position_id=trade.position_id,
            net_r=float(trade.net_r),
            opened_at=trade.opened_at,
            closed_at=trade.closed_at,
            correlation_cluster=clusters.get(trade.symbol) or trade.symbol,
        )
        for trade in trades
        if trade.opened_at is not None
        and trade.net_r is not None
        and math.isfinite(float(trade.net_r))
    ]
    produced: Dict[str, object] = {"n_eff": float(effective_sample_size(observations))}
    observed: Dict[str, object] = {}
    unproduced = list(ACCEPTANCE_UNPRODUCED_FIELDS)
    if not daily_equity.available:
        unproduced.extend(ACCEPTANCE_DAILY_EQUITY_FIELDS)
    else:
        equities = [day.equity for day in daily_equity.days if day.equity is not None]
        returns = [
            day.log_return for day in daily_equity.days if day.log_return is not None
        ]
        # 시작 고점 = 경로의 **기준선**(첫 자정 자산)이다. ``-inf`` 로 시작하면 첫 행이 무조건
        # 새 고점이 되어 "첫날 −10%" 가 낙폭 0 으로 보고된다(2026-09-08 검수 S2 #9). 기준선이
        # 결측이면(첫 자정 자산 없음) 첫 관측 자산이 고점이 되는 종전 거동으로 내려간다.
        peak = (
            float(daily_equity.baseline_equity)
            if daily_equity.baseline_equity is not None
            else float("-inf")
        )
        max_drawdown = 0.0
        longest = 0
        current = 0
        for day in daily_equity.days:
            if day.equity is None:
                continue
            if day.equity >= peak:
                peak = day.equity
                current = 0
            else:
                current += 1
                longest = max(longest, current)
                max_drawdown = max(max_drawdown, (peak - day.equity) / peak)
        # 꼬리 = **정렬한 일 로그수익의 하위 5% 평균**(부호 그대로 — 음수가 손실이다). 손실만
        # 골라 ``tail`` 로 나누면 손실 날이 tail 보다 적을 때 분모가 커져 꼬리를 과소평가한다
        # (2026-09-08 검수 S2 #4). 잰 날이 없으면 값이 아니라 빈칸이다.
        produced["calendar_days"] = len(daily_equity.days)
        produced["max_drawdown_fraction"] = max_drawdown
        produced["max_drawdown_duration_days"] = longest
        if returns:
            tail = max(1, int(round(len(returns) * DAILY_TAIL_FRACTION)))
            worst = sorted(returns)[:tail]
            observed[OBSERVED_DAILY_TAIL_FIELD] = sum(worst) / len(worst)
        if not equities:  # 전 일자가 결측이면 위 셋은 값이 아니라 빈칸이다
            for field_name in ACCEPTANCE_DAILY_EQUITY_FIELDS:
                produced.pop(field_name, None)
            unproduced.extend(ACCEPTANCE_DAILY_EQUITY_FIELDS)
    spec = AcceptanceSpec.stage_one_default()
    result = evaluate_partial_acceptance(
        spec, produced, unproduced=sorted(unproduced)
    )
    return AcceptanceReadiness(
        mode=ACCEPTANCE_MODE_RESEARCH,
        spec_version=spec.version,
        spec_digest=spec.digest,
        disposition=result.disposition.value,
        reasons=result.reasons,
        produced=produced,
        unproduced=tuple(sorted(unproduced)),
        observed=observed,
    )


# ── 리포트 ────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class QuantReport:
    """한 리플레이 런의 정량 성적표 — 벽시계 필드 0(같은 입력 = byte-동일 JSON)."""

    dataset: Mapping[str, object]
    fidelity: Mapping[str, object]
    overall: GroupPerformance
    capital: CapitalSimulation
    funnel: ExecutionFunnel
    distribution: TradeDistribution
    #: 선언된 IS/OOS 홀드아웃 분할 — 과적합 가드의 **측정 면**(선택 로직 없음).
    split: HoldoutSplit
    by_regime: Tuple[GroupPerformance, ...]
    by_market_direction: Tuple[GroupPerformance, ...]
    by_year: Tuple[GroupPerformance, ...]
    by_symbol: Tuple[GroupPerformance, ...]
    by_strategy: Tuple[GroupPerformance, ...]
    by_exit_family: Tuple[GroupPerformance, ...]
    close_reason_counts: Mapping[str, int]
    regime_source_counts: Mapping[str, int]
    #: 여정 평면 요약 (MFE/MAE/give-back/time-to-peak). 실현 R 만으로는 관리 축을 채점할 수 없다.
    excursions: ExcursionCensus
    #: KST 달력일 평가자산 경로 W_d (R4 §4 비교 계약의 단위 — 실현 곡선과 다른 축).
    daily_equity: DailyEquityCurve
    #: 인수 기준 대비 입력 생산 현황 (승격 판정 ≠ 연구 재생 — 임의 통과값 금지).
    acceptance: AcceptanceReadiness
    trades: Tuple[TradeRecord, ...]
    warnings: Tuple[Tuple[str, str], ...]
    #: 배분 축 (S07, R4 §2-c) — 정책 A/B 비교의 관측면. 기본값은 "계산 안 됨"이라는 **부재**이지
    #: 빈 census 가 아니다(§3-O②): 이 절을 만들지 않은 호출자의 리포트가 "노출 0"으로 읽히면
    #: 두 정책 비교가 조용히 틀린다.
    allocation: AllocationCensus = field(
        default_factory=lambda: _absent_allocation("not_computed")
    )
    small_sample_minimum: int = SMALL_SAMPLE_MINIMUM
    report_version: int = QUANT_REPORT_VERSION
    # 코호트 위생 (grok T5 S1, 2026-08-04): 헤드라인·분해 성적은 SYSTEM-CLOSE(kill 등 운영 기인
    # 청산) 트레이드를 학습 셀과 동일 집합(calibration.SYSTEM_CLOSE_REASONS)으로 제외한 전략
    # 코호트다. 제외 건수는 여기 표면화되고, ``trades``/``close_reason_counts`` 는 전건 그대로
    # 남는다(정보 무손실 — 숨김 아님).
    system_close_excluded: int = 0

    def as_document(self) -> Dict[str, object]:
        return {
            "report_version": self.report_version,
            "dataset": dict(self.dataset),
            "fidelity": dict(self.fidelity),
            "overall": self.overall.as_document(),
            "capital": self.capital.as_document(),
            "funnel": self.funnel.as_document(),
            "distribution": self.distribution.as_document(),
            "split": self.split.as_document(),
            "excursions": self.excursions.as_document(),
            "daily_equity": self.daily_equity.as_document(),
            "acceptance": self.acceptance.as_document(),
            "allocation": self.allocation.as_document(),
            "breakdowns": {
                "by_regime": [cell.as_document() for cell in self.by_regime],
                "by_market_direction": [
                    cell.as_document() for cell in self.by_market_direction
                ],
                "by_year": [cell.as_document() for cell in self.by_year],
                "by_symbol": [cell.as_document() for cell in self.by_symbol],
                "by_strategy": [cell.as_document() for cell in self.by_strategy],
                "by_exit_family": [cell.as_document() for cell in self.by_exit_family],
                "close_reason_counts": dict(self.close_reason_counts),
                "regime_source_counts": dict(self.regime_source_counts),
            },
            "trades": [trade.as_document() for trade in self.trades],
            "warnings": [
                {"code": code, "message": message} for code, message in self.warnings
            ],
            "small_sample_minimum": self.small_sample_minimum,
            "system_close_excluded": self.system_close_excluded,
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.as_document(), sort_keys=True, indent=indent, allow_nan=False)


# ── 진입점 ────────────────────────────────────────────────────────────────────────
def build_quant_report(
    run_dir: str | Path,
    *,
    seed_capital: float,
    dataset_meta: Mapping[str, object],
    fidelity: Mapping[str, object],
    flat_band_fraction: float = 0.0,
    small_sample_minimum: int = SMALL_SAMPLE_MINIMUM,
    top_n: int = 5,
    oos_fraction: float = OOS_HOLDOUT_FRACTION,
    allocation_policy: str = "",
) -> QuantReport:
    """격리 run store 를 읽어 :class:`QuantReport` 를 만든다 (순수 — 입력을 바꾸지 않는다).

    ``flat_band_fraction`` 은 시장 방향의 '횡보' 밴드다(|보유구간 수익률| ≤ 밴드 = flat).
    기본 0 = 순수 부호 분류 — 임의 임계를 발명하지 않고, 밴드가 필요하면 호출자가 정한다.

    ``oos_fraction`` = 창 **끝**에서 홀드아웃으로 떼는 비율(기본 :data:`OOS_HOLDOUT_FRACTION`).
    ``small_sample_minimum`` 은 일관성 라벨의 코호트 최소 표본 K 로도 쓰인다 — "통계로 읽지
    말라"는 선을 두 곳에서 다른 숫자로 말하지 않는다(K 신설 금지).
    """
    base = Path(run_dir)
    if not base.is_dir():
        raise QuantReportRefused(f"replay run directory does not exist: {base}")
    seed = float(seed_capital)
    if not math.isfinite(seed) or seed <= 0:
        raise QuantReportRefused("seed_capital must be a positive finite number")
    if not math.isfinite(float(flat_band_fraction)) or float(flat_band_fraction) < 0:
        raise QuantReportRefused("flat_band_fraction must be a non-negative finite number")
    if int(small_sample_minimum) < 1:
        raise QuantReportRefused("small_sample_minimum must be >= 1")
    if int(top_n) < 1:
        raise QuantReportRefused("top_n must be >= 1")
    if not math.isfinite(float(oos_fraction)) or not 0 < float(oos_fraction) < 1:
        raise QuantReportRefused("oos_fraction must be a finite fraction in (0, 1)")

    dataset_document = _quoted_dataset(dataset_meta)
    fidelity_document = _quoted_fidelity(fidelity)

    runtime_db = base / RUNTIME_DB_FILENAME
    connection = _connect_readonly(runtime_db)
    if connection is None:
        raise QuantReportRefused(
            f"replay run store has no readable {RUNTIME_DB_FILENAME}: {runtime_db} "
            "(a report over an absent ledger would be a fabricated one)"
        )
    try:
        fills = _read_fills(connection)
        open_position_ids = _read_open_position_ids(connection)
        account = _read_account_state(connection)
    finally:
        connection.close()

    marks, regime_series = _read_observations(base / OBSERVATION_SNAPSHOTS_DB_FILENAME)
    risk_counts, deny_reasons, risk_available = _read_entry_risk_decisions(
        base / RISK_DECISIONS_DB_FILENAME
    )
    trades, partial_open = _build_trades(
        fills,
        open_position_ids=open_position_ids,
        marks=marks,
        regime_series=regime_series,
        flat_band_fraction=float(flat_band_fraction),
    )
    # 코호트 위생 (grok T5 S1): 성적 통계는 전략 코호트만 — SYSTEM-CLOSE(운영 기인) 청산은
    # 학습 셀(calibration)과 동일 SSOT 집합으로 제외한다. 목록·사유 카운트는 전건 유지.
    from auto_trade.research.learn.calibration import SYSTEM_CLOSE_REASONS

    strategy_trades = tuple(
        trade for trade in trades if trade.close_reason not in SYSTEM_CLOSE_REASONS
    )
    system_close_excluded = len(trades) - len(strategy_trades)
    # census 의 pending 분모 = 이 창에서 **완전종결**된 포지션(부분청산만 된 열린 포지션 제외).
    excursions = _read_excursions(
        base / LEARNING_DB_FILENAME,
        closed_position_ids=tuple(trade.position_id for trade in trades),
    )
    capital = _simulate_capital(fills, seed=seed, account=account)
    # W_d (R4 §4): 실현 곡선과 **다른 축**이다 — 미실현·펀딩을 포함한 KST 자정 평가자산.
    # 창 좌표는 성적표가 인용하는 데이터셋 창 그대로다(리포트가 창을 새로 정의하지 않는다).
    window_start = _instant(str(dataset_document.get("window_start")))
    window_end = _instant(str(dataset_document.get("window_end")))
    if window_start is None or window_end is None:
        daily_equity = DailyEquityCurve(
            available=False,
            reason="dataset_meta carries no parseable window_start/window_end",
        )
    else:
        daily_equity = reconstruct_daily_equity(
            fills=fills,
            settlements=_read_funding_settlements(base / RUNTIME_DB_FILENAME),
            marks=marks,
            seed_equity=seed,
            window_start=window_start,
            window_end=window_end,
        )
    funnel = ExecutionFunnel(
        risk_plane_available=risk_available,
        entry_evaluations=sum(risk_counts.values()),
        entry_allowed=risk_counts[RiskVerdict.ALLOWED.value],
        entry_denied=risk_counts[RiskVerdict.DENY.value],
        entry_no_inputs=risk_counts[RiskVerdict.NO_INPUTS.value],
        top_deny_reasons=deny_reasons,
        entry_fills=sum(1 for fill in fills if fill["action"] == OrderAction.ENTRY.value),
        add_fills=sum(1 for fill in fills if fill["action"] == OrderAction.ADD.value),
        closing_fills=sum(1 for fill in fills if fill["action"] in _CLOSE_ACTIONS),
        positions_opened=len(
            {fill["position_id"] for fill in fills if fill["action"] in _OPEN_ACTIONS}
        ),
        positions_closed=len(trades),
        open_positions_at_end=len(open_position_ids),
        partially_closed_open_positions=partial_open,
    )
    overall = _group("all", strategy_trades, minimum=int(small_sample_minimum))
    distribution = _distribution(strategy_trades, top_n=int(top_n))
    split = _holdout_split(
        strategy_trades,
        fills=fills,
        dataset_document=dataset_document,
        seed=seed,
        fraction=float(oos_fraction),
        minimum=int(small_sample_minimum),
        # 분할의 전제(OOS 가 파라미터를 만들지 않았다)를 문서가 아니라 store 로 확인한다.
        learning_state=_learning_state(base),
    )

    return QuantReport(
        dataset=dataset_document,
        fidelity=fidelity_document,
        overall=overall,
        capital=capital,
        funnel=funnel,
        distribution=distribution,
        split=split,
        by_regime=_grouped(
            strategy_trades,
            lambda trade: trade.regime or UNRECORDED,
            minimum=int(small_sample_minimum),
        ),
        by_market_direction=_grouped(
            strategy_trades,
            lambda trade: trade.market_direction,
            minimum=int(small_sample_minimum),
        ),
        # 연도 = 청산 시각 UTC 기준 — 장기(다년) 성적표에서 "언제의 성적인지" 분해(2026-08-02).
        by_year=_grouped(
            strategy_trades,
            lambda trade: trade.closed_at.astimezone(timezone.utc).year,
            minimum=int(small_sample_minimum),
        ),
        by_symbol=_grouped(
            strategy_trades, lambda trade: trade.symbol, minimum=int(small_sample_minimum)
        ),
        by_strategy=_grouped(
            strategy_trades,
            lambda trade: trade.strategy_id or UNRECORDED,
            minimum=int(small_sample_minimum),
        ),
        by_exit_family=_grouped(
            strategy_trades, lambda trade: trade.exit_family, minimum=int(small_sample_minimum)
        ),
        close_reason_counts=_counts(
            trade.close_reason or UNRECORDED for trade in trades
        ),
        regime_source_counts=_counts(trade.regime_source for trade in trades),
        excursions=excursions,
        daily_equity=daily_equity,
        acceptance=_acceptance_readiness(
            daily_equity=daily_equity, trades=strategy_trades
        ),
        # S07 배분 축. 노출 곡선은 **체결 원장 전건**에서 세운다 — SYSTEM-CLOSE 제외도, 미청산도,
        # net-R=0 도 성적 코호트의 위생이지 "책이 실제로 얼마나 걸고 있었나"의 위생이 아니다
        # (그 노출은 실제로 있었다 — S07 검수, Codex S2).
        allocation=_read_allocation_census(
            base, fills, allocation_policy=allocation_policy, seed_capital=seed
        ),
        trades=trades,
        system_close_excluded=system_close_excluded,
        warnings=_warnings(
            trades=strategy_trades,
            overall=overall,
            capital=capital,
            funnel=funnel,
            split=split,
            marks_available=bool(marks),
            risk_available=risk_available,
            minimum=int(small_sample_minimum),
        ),
        small_sample_minimum=int(small_sample_minimum),
    )


# ── 인용 블록 ─────────────────────────────────────────────────────────────────────
def _quoted_dataset(dataset_meta: Mapping[str, object]) -> Dict[str, object]:
    """출처 인용 — digest 없는 성적표는 어떤 데이터로 만든 건지 말할 수 없으므로 거부한다."""
    if not isinstance(dataset_meta, Mapping):
        raise QuantReportRefused("dataset_meta must be a mapping")
    document = _json_safe(dataset_meta, path="dataset_meta")
    if not isinstance(document, dict):  # _json_safe(Mapping) 계약 — 방어적 잠금
        raise QuantReportRefused("dataset_meta did not normalize to a document")
    digest = document.get("digest") or document.get("dataset_digest")
    if not isinstance(digest, str) or not digest.strip():
        raise QuantReportRefused(
            "dataset_meta must carry a non-empty manifest 'digest' — a report without its "
            "dataset provenance is not quotable"
        )
    return document


def _quoted_fidelity(fidelity: Mapping[str, object]) -> Dict[str, object]:
    """신뢰 라벨 인용 — 집행 등급(MODELED 등)이 없으면 거부한다(체결의 실체를 숨기지 않는다)."""
    if not isinstance(fidelity, Mapping):
        raise QuantReportRefused("fidelity must be a mapping")
    document = _json_safe(fidelity, path="fidelity")
    if not isinstance(document, dict):
        raise QuantReportRefused("fidelity did not normalize to a document")
    execution = document.get("execution")
    if not isinstance(execution, str) or not execution.strip():
        raise QuantReportRefused(
            "fidelity must carry a non-empty 'execution' grade — the report must say how "
            "modelled its fills are"
        )
    return document


# ── store 읽기 (전부 read-only) ───────────────────────────────────────────────────
def _read_fills(connection: sqlite3.Connection) -> Tuple[Dict[str, object], ...]:
    """체결 원장 + 그 주문이 OPEN 에 묶어 적은 라벨(심볼·전략·레짐·스타일).

    ``available_at`` = 그 체결을 **원장이 쓸 수 있게 된 시각**(행의 ``available_at``·
    ``visible_at`` 중 늦은 쪽, 관측시각 하한). 라이브 쓰기가 두 시계를 따로 싣고
    (``infra/effect_store.py:9513``) PIT 소비자는 둘 다 대조해야 한다 — 관측시각만 보면 자정
    뒤에 원장에 들어온 청산의 실현손익이 그 자정 자산에 미리 잡힌다(R2 검수 S0 동류).
    옛 행처럼 두 컬럼이 비면 관측시각 = 가용시각이다(그 행이 아는 유일한 시계).
    """
    rows = connection.execute(
        """
        SELECT s.*,
               f.symbol AS fact_symbol,
               f.strategy_id AS fact_strategy_id,
               f.regime AS fact_regime,
               f.style AS fact_style
        FROM shadow_account_fills s
        LEFT JOIN execution_order_facts f
          ON f.client_order_id = s.client_order_id
        ORDER BY s.observed_at, s.event_id
        """
    ).fetchall()
    fills: List[Dict[str, object]] = []
    for row in rows:
        observed_at = _instant(row["observed_at"])
        if observed_at is None:
            # 시각을 해석 못 하는 행은 시간축 위에 놓을 수 없다 — 지어내지 않고 건너뛰되 기록한다.
            logger.warning(
                "quant report skips a fill with an unparseable observed_at: %s", row["event_id"]
            )
            continue
        fills.append(
            {
                "event_id": str(row["event_id"]),
                "position_id": str(row["position_id"]),
                "action": str(row["action"]),
                "side": str(row["side"]).lower(),
                "quantity": float(row["quantity"]),
                "price": float(row["price"]),
                "realized_pnl": float(row["realized_pnl"]),
                "fee_quote": float(row["fee_quote"]),
                "net_pnl": _optional_float(row["net_pnl"]),
                "net_r": _optional_float(row["net_r"]),
                "initial_risk_cash": _optional_float(_row_value(row, "initial_risk_cash")),
                "funding_quote": float(_row_value(row, "allocated_funding_quote", 0.0) or 0.0),
                "close_reason": _optional_text(_row_value(row, "close_reason")),
                "observed_at": observed_at,
                "available_at": _fill_available_at(row, observed_at),
                "symbol": _optional_text(row["fact_symbol"]),
                "strategy_id": _optional_text(row["fact_strategy_id"]),
                "regime": _optional_text(row["fact_regime"]),
                "style": _optional_text(row["fact_style"]),
            }
        )
    return tuple(fills)


def _fill_available_at(row: sqlite3.Row, observed_at: datetime) -> datetime:
    """체결 행의 원장 가용 시각 — ``available_at``·``visible_at`` 중 늦은 쪽(관측시각 하한).

    ``visible_at`` 은 COMMIT 가시성 봉인(epoch 실수)이고 ``available_at`` 은 그 체결의 출처
    가용시각(ISO)이다(``infra/effect_store.py:5697-5711``). 둘 중 하나만 보면 늦게 봉인된
    행 또는 늦게 도착한 출처 하나를 놓친다.
    """
    stamps = [observed_at]
    parsed = _instant(_row_value(row, "available_at"))
    if parsed is not None:
        stamps.append(parsed)
    visible = _optional_float(_row_value(row, "visible_at"))
    if visible is not None:
        stamps.append(datetime.fromtimestamp(visible, tz=timezone.utc))
    return max(stamps)


def _read_open_position_ids(connection: sqlite3.Connection) -> Tuple[str, ...]:
    rows = connection.execute(
        "SELECT position_id, quantity FROM shadow_account_positions ORDER BY position_id"
    ).fetchall()
    return tuple(
        str(row["position_id"])
        for row in rows
        if float(row["quantity"] or 0.0) > _OPEN_QTY_EPS
    )


def _read_account_state(connection: sqlite3.Connection) -> Optional[Dict[str, float]]:
    row = connection.execute(
        "SELECT * FROM shadow_account_state WHERE singleton_id = 1"
    ).fetchone()
    if row is None:
        return None
    return {
        "seed_equity": float(row["seed_equity"]),
        "realized_pnl": float(row["realized_pnl"]),
        "fees_paid": float(row["fees_paid"]),
        "funding_pnl": float(row["funding_pnl"]),
    }


def _read_observations(
    path: Path,
) -> Tuple[Dict[str, _Series], Dict[str, _Series]]:
    """심볼별 (마크 시계열, 레짐 시계열). 파일이 없으면 둘 다 빈 사전 = '미기록'.

    Keep every sealed revision. ``_value_at`` applies its knowledge cutoff before
    choosing a revision, so a future backfill cannot remove the earlier known row.
    Legacy rows have unknown physical clocks and retain captured-at fallback.
    """
    connection = _connect_readonly(path)
    if connection is None:
        return {}, {}
    try:
        with observation_read_snapshot(connection) as cursor:
            columns = {row["name"] for row in cursor.execute(
                "PRAGMA table_info(observation_snapshots)"
            )}
            clocks = {"written_at", "visible_at"} & columns
            if clocks and len(clocks) != 2:
                raise sqlite3.DatabaseError("unsupported partial observation knowledge-clock schema")
            clause, args = _observation_visibility(None, has_clocks=bool(clocks))
            clock_columns = ", written_at, visible_at" if clocks else ""
            rows = cursor.execute(
                "SELECT symbol, observed_at, captured_at, mark_price, regime" + clock_columns
                + " FROM observation_snapshots WHERE " + clause
                + " ORDER BY symbol, observed_at, captured_at, seq", args,
            ).fetchall()
    except sqlite3.Error as exc:
        logger.warning("quant report cannot read observation snapshots: %s", exc)
        return {}, {}
    finally:
        connection.close()

    marks: Dict[str, _Series] = {}
    regimes: Dict[str, _Series] = {}
    for row in rows:
        symbol = str(row["symbol"]).upper()
        at = float(row["observed_at"])
        captured = float(row["captured_at"])
        knowledge = max([captured] + [float(row[name]) for name in clocks if row[name] is not None])
        try:
            mark = _optional_float(row["mark_price"])
        except (TypeError, ValueError):
            mark = None  # Malformed legacy mark is still a superseding observation.
        times, values, stamps = marks.setdefault(symbol, ([], [], []))
        times.append(at)
        values.append(mark if mark is not None and mark > 0 else None)
        stamps.append(knowledge)
        regime = _optional_text(row["regime"])
        times_r, values_r, stamps_r = regimes.setdefault(symbol, ([], [], []))
        times_r.append(at)
        values_r.append(regime)
        stamps_r.append(knowledge)
    return marks, regimes


def _read_entry_risk_decisions(
    path: Path,
) -> Tuple[Dict[str, int], Tuple[Tuple[str, int], ...], bool]:
    """06 ENTRY 레인 판정 수 + 거절 사유 상위. 평면이 없으면 0 과 ``available=False``."""
    counts = {verdict.value: 0 for verdict in RiskVerdict}
    connection = _connect_readonly(path)
    if connection is None:
        return counts, (), False
    try:
        rows = connection.execute(
            "SELECT verdict, reasons_json FROM risk_decisions WHERE lane = ?",
            (RiskLane.ENTRY.value,),
        ).fetchall()
    except sqlite3.Error as exc:
        logger.warning("quant report cannot read the risk decision plane: %s", exc)
        return counts, (), False
    finally:
        connection.close()

    reason_counts: Dict[str, int] = {}
    for row in rows:
        verdict = str(row["verdict"])
        if verdict in counts:
            counts[verdict] += 1
        if verdict != RiskVerdict.DENY.value:
            continue
        try:
            reasons = json.loads(str(row["reasons_json"]))
        except (TypeError, ValueError):
            continue
        if not isinstance(reasons, list):
            continue
        for reason in reasons:
            key = str(reason).strip()
            if key:
                reason_counts[key] = reason_counts.get(key, 0) + 1
    # 많은 순 → 같은 수면 사유 사전순(결정론).
    ordered = tuple(
        sorted(reason_counts.items(), key=lambda item: (-item[1], item[0]))
    )
    return counts, ordered, True


# ── 트레이드 조립 ─────────────────────────────────────────────────────────────────
def _build_trades(
    fills: Sequence[Mapping[str, object]],
    *,
    open_position_ids: Sequence[str],
    marks: Mapping[str, _Series],
    regime_series: Mapping[str, _Series],
    flat_band_fraction: float,
) -> Tuple[Tuple[TradeRecord, ...], int]:
    """완전 청산된 포지션만 트레이드로 접는다. 두 번째 반환값 = 부분청산 상태로 열린 포지션 수."""
    by_position: Dict[str, List[Mapping[str, object]]] = {}
    for fill in fills:
        by_position.setdefault(str(fill["position_id"]), []).append(fill)

    still_open = set(open_position_ids)
    partial_open = 0
    trades: List[TradeRecord] = []
    for position_id in sorted(by_position):
        position_fills = by_position[position_id]
        closes = [fill for fill in position_fills if fill["action"] in _CLOSE_ACTIONS]
        if not closes:
            continue
        if position_id in still_open:
            partial_open += 1
            continue
        trades.append(
            _trade(
                position_id,
                position_fills,
                closes,
                marks=marks,
                regime_series=regime_series,
                flat_band_fraction=flat_band_fraction,
            )
        )
    trades.sort(key=lambda trade: (trade.closed_at, trade.position_id))
    return tuple(trades), partial_open


def _trade(
    position_id: str,
    position_fills: Sequence[Mapping[str, object]],
    closes: Sequence[Mapping[str, object]],
    *,
    marks: Mapping[str, _Series],
    regime_series: Mapping[str, _Series],
    flat_band_fraction: float,
) -> TradeRecord:
    opens = [fill for fill in position_fills if fill["action"] in _OPEN_ACTIONS]
    parsed_symbol, parsed_side = _symbol_side_from_position_id(position_id)
    labelled = opens or list(position_fills)
    symbol = next(
        (str(fill["symbol"]) for fill in labelled if fill["symbol"]), parsed_symbol or UNRECORDED
    )
    side = str(labelled[0]["side"]) or (parsed_side or UNRECORDED)
    strategy_id = next((str(fill["strategy_id"]) for fill in labelled if fill["strategy_id"]), None)

    opened_at = min((fill["observed_at"] for fill in opens), default=None)
    closed_at = max(fill["observed_at"] for fill in closes)
    quantity = sum(float(fill["quantity"]) for fill in opens)
    entry_price = _weighted_price(opens)
    exit_price = _weighted_price(closes)

    net_pnls = [fill["net_pnl"] for fill in closes]
    net_rs = [fill["net_r"] for fill in closes]
    known_pnls = [value for value in net_pnls if value is not None]
    known_rs = [value for value in net_rs if value is not None]
    # NET-R SSOT (grok T5 S1, 2026-08-04): 포지션 net-R = sum(exit net_pnl) / sum(exit
    # initial_risk_cash) — attribution/calibration 과 동일식(learn/attribution.py 서두의
    # "no dualization" 계약). 구식 sum(per-fill net_r)은 리스크 분모가 슬라이스라 다구간
    # 청산에서 이중 계상된다(균등 2-leg 청산이면 정확히 2배). 단일 청산에서는 두 식이
    # 항등이므로 기존 단일-fill 성적은 불변.
    risk_slices = [fill["initial_risk_cash"] for fill in closes]
    ssot_ready = (
        len(known_pnls) == len(closes)
        and all(value is not None and value > 0 for value in risk_slices)
    )
    position_net_r = (
        sum(known_pnls) / sum(risk_slices) if ssot_ready and closes else None
    )

    regime, regime_source = _regime_for(
        opens, symbol=symbol, opened_at=opened_at, regime_series=regime_series
    )
    market_return = _market_return(
        symbol, opened_at=opened_at, closed_at=closed_at, marks=marks
    )
    return TradeRecord(
        position_id=position_id,
        symbol=symbol,
        side=side,
        strategy_id=strategy_id,
        regime=regime,
        regime_source=regime_source,
        opened_at=opened_at,
        closed_at=closed_at,
        holding_seconds=(
            None if opened_at is None else (closed_at - opened_at).total_seconds()
        ),
        quantity=quantity,
        entry_price=entry_price,
        exit_price=exit_price,
        net_pnl=sum(known_pnls),
        net_r=position_net_r,
        fees_quote=sum(float(fill["fee_quote"]) for fill in position_fills),
        funding_quote=sum(float(fill["funding_quote"]) for fill in closes),
        close_reason=_optional_text(closes[-1]["close_reason"]),
        exit_family=_exit_family(_optional_text(closes[-1]["close_reason"])),
        market_return=market_return,
        market_direction=_market_direction(market_return, band=flat_band_fraction),
        economics_complete=len(known_pnls) == len(net_pnls) and len(known_rs) == len(net_rs),
    )


def _weighted_price(fills: Sequence[Mapping[str, object]]) -> Optional[float]:
    quantity = sum(float(fill["quantity"]) for fill in fills)
    if quantity <= _OPEN_QTY_EPS:
        return None
    return sum(float(fill["price"]) * float(fill["quantity"]) for fill in fills) / quantity


def _regime_for(
    opens: Sequence[Mapping[str, object]],
    *,
    symbol: str,
    opened_at: Optional[datetime],
    regime_series: Mapping[str, _Series],
) -> Tuple[Optional[str], str]:
    """진입 시점 레짐 — ①진입 주문 사실 ②진입 이전 마지막 관측 스냅샷 ③미기록."""
    for fill in opens:
        if fill["regime"]:
            return str(fill["regime"]), "entry_order_fact"
    if opened_at is not None:
        observed = _value_at(regime_series.get(symbol), opened_at.timestamp())
        if observed is not None:
            return str(observed), "observation_snapshot"
    return None, UNRECORDED


def _market_return(
    symbol: str,
    *,
    opened_at: Optional[datetime],
    closed_at: datetime,
    marks: Mapping[str, _Series],
) -> Optional[float]:
    """보유 구간 심볼 마크 수익률 — 양 끝 모두 관측이 있을 때만(보간·외삽 금지)."""
    if opened_at is None:
        return None
    series = marks.get(symbol)
    if series is None:
        return None
    start = _value_at(series, opened_at.timestamp())
    end = _value_at(series, closed_at.timestamp())
    if start is None or end is None or float(start) <= 0:
        return None
    return (float(end) - float(start)) / float(start)


def _value_at(series, at: float):
    """``at`` 시점에 **그 프로세스가 실제로 들고 있던** 마지막 관측. 없으면 None.

    Both observed and knowledge times must be <= at. Within an observed coordinate,
    captured time then seq rank revisions. Skip future knowledge first; a known
    None returns immediately, suppressing an older valid mark or regime.
    """
    if not series:
        return None
    times, values, knowledge = series
    index = bisect_right(times, at)
    while index > 0:
        index -= 1
        if knowledge[index] <= at:
            return values[index]
    return None


def _market_direction(market_return: Optional[float], *, band: float) -> str:
    if market_return is None:
        return MARKET_DIRECTION_UNRECORDED
    if abs(market_return) <= band:
        return MARKET_DIRECTION_FLAT
    return MARKET_DIRECTION_UP if market_return > 0 else MARKET_DIRECTION_DOWN


# ── 자본 시뮬 ─────────────────────────────────────────────────────────────────────
def _simulate_capital(
    fills: Sequence[Mapping[str, object]],
    *,
    seed: float,
    account: Optional[Mapping[str, float]],
) -> CapitalSimulation:
    """청산 체결의 net_pnl 을 시간순으로 seed 에 적용한다(=실현 기준 자산 경로).

    ``net_pnl`` 은 원장이 이미 확정한 **수수료·펀딩 반영 후** 값이다
    (``infra/effect_store.py:5277`` — realized − 진입분 수수료 − 청산 수수료 + 펀딩), 그러므로
    여기서 수수료를 다시 빼면 이중 차감이 된다. 수수료·펀딩 합계는 별도 필드로만 낸다.
    """
    closes = [fill for fill in fills if fill["action"] in _CLOSE_ACTIONS]
    ordered = sorted(closes, key=lambda fill: (fill["observed_at"], fill["event_id"]))
    equity = seed
    peak = seed
    peak_at = min((fill["observed_at"] for fill in fills), default=None)
    max_drawdown_fraction = 0.0
    max_drawdown_quote = 0.0
    longest = 0.0
    ongoing = False
    curve: List[EquityPoint] = []
    for fill in ordered:
        equity += 0.0 if fill["net_pnl"] is None else float(fill["net_pnl"])
        at = fill["observed_at"]
        if equity >= peak:
            peak = equity
            peak_at = at
            drawdown = 0.0
        else:
            drawdown = (peak - equity) / peak if peak > 0 else 0.0
            if peak_at is not None:
                longest = max(longest, (at - peak_at).total_seconds())
        # 낙폭의 크기와 비율은 **그 고점에서** 재야 한다 — 마지막 고점으로 환산하면 다른 시점의
        # 두 사실을 곱하게 된다(창 끝에 신고점을 찍은 런에서 낙폭이 부풀거나 줄어든다).
        max_drawdown_fraction = max(max_drawdown_fraction, drawdown)
        max_drawdown_quote = max(max_drawdown_quote, peak - equity)
        curve.append(EquityPoint(at=at, equity=equity, drawdown_fraction=drawdown))
        ongoing = equity < peak
    ledger_seed = None if account is None else float(account["seed_equity"])
    return CapitalSimulation(
        seed_capital=seed,
        ledger_seed_equity=ledger_seed,
        seed_matches_ledger=(
            None if ledger_seed is None else abs(ledger_seed - seed) <= 1e-9
        ),
        final_capital=equity,
        return_pct=(equity - seed) / seed * 100.0,
        realized_net_pnl=equity - seed,
        fees_quote_total=sum(float(fill["fee_quote"]) for fill in fills),
        funding_quote_total=sum(float(fill["funding_quote"]) for fill in closes),
        ledger_fees_paid=None if account is None else float(account["fees_paid"]),
        ledger_realized_pnl=None if account is None else float(account["realized_pnl"]),
        ledger_funding_pnl=None if account is None else float(account["funding_pnl"]),
        max_drawdown_pct=max_drawdown_fraction * 100.0,
        max_drawdown_quote=max_drawdown_quote,
        longest_drawdown_seconds=longest,
        longest_drawdown_ongoing=ongoing,
        curve=tuple(curve),
    )


# ── IS/OOS 분할 ───────────────────────────────────────────────────────────────────
def _split_boundary(
    dataset_document: Mapping[str, object], *, fraction: float
) -> Tuple[Optional[datetime], Optional[datetime], Optional[datetime], Optional[str]]:
    """(경계, 창 시작, 창 끝, 불가 사유) — 경계는 **창에서만** 나온다(트레이드 인덱스 금지).

    트레이드 분위수로 자르면 같은 창의 두 전략이 서로 다른 경계를 갖고, 전략 코드를 고칠 때마다
    경계가 움직여 "같은 홀드아웃에서의 성적"이라는 말 자체가 성립하지 않는다.
    """
    start = _instant(str(dataset_document.get("window_start")))
    end = _instant(str(dataset_document.get("window_end")))
    if start is None or end is None:
        return None, start, end, SPLIT_REASON_WINDOW_UNRECORDED
    if end <= start:
        return None, start, end, SPLIT_REASON_WINDOW_NOT_FORWARD
    return start + (end - start) * (1.0 - fraction), start, end, None


def _drawdown_r(trades: Sequence[TradeRecord]) -> float:
    """코호트 net-R 누적곡선의 최대 낙폭(R 단위, 크기).

    순서는 **진입 시각**(코호트 배정과 같은 좌표계). 진입 시각이 없는 트레이드는 그 시각을
    지어내지 않고 청산 시각을 자리로 쓴다 — 순서를 total 하게 만들기 위한 것이고, 그런 트레이드는
    ``full`` 코호트에만 있을 수 있다(IS/OOS 는 진입 시각이 있는 것만 담는다).
    net-R 이 없는 트레이드는 0 으로 위장하지 않고 곡선에서 제외한다(그 수 = ``net_r_samples`` 차).
    """
    ordered = sorted(
        (trade for trade in trades if trade.net_r is not None),
        key=lambda trade: (
            trade.opened_at or trade.closed_at,
            trade.closed_at,
            trade.position_id,
        ),
    )
    cumulative = 0.0
    peak = 0.0
    worst = 0.0
    for trade in ordered:
        cumulative += float(trade.net_r)
        peak = max(peak, cumulative)
        worst = max(worst, peak - cumulative)
    return worst


def _cohort(
    label: str,
    trades: Sequence[TradeRecord],
    *,
    fills: Sequence[Mapping[str, object]],
    seed: float,
    minimum: int,
) -> SplitCohort:
    """코호트 셀 + 낙폭 두 기준(R 공간 = 비교용 · seed 재시작 견적 = 금액 감각용).

    견적 낙폭에는 새 수식이 없다 — 같은 :func:`_simulate_capital` 을 그 코호트 체결에만 적용한다.
    그 값이 **왜 코호트 간 비교에 못 쓰이는지**는 :class:`SplitCohort` 문서가 소유한다.
    """
    position_ids = {trade.position_id for trade in trades}
    simulation = _simulate_capital(
        [fill for fill in fills if str(fill["position_id"]) in position_ids],
        seed=seed,
        account=None,
    )
    return SplitCohort(
        performance=_group(label, trades, minimum=minimum),
        max_drawdown_r=_drawdown_r(trades),
        max_drawdown_pct_seed_restarted=simulation.max_drawdown_pct,
        max_drawdown_quote_seed_restarted=simulation.max_drawdown_quote,
        first_entry_at=min(
            (trade.opened_at for trade in trades if trade.opened_at is not None), default=None
        ),
        last_close_at=max((trade.closed_at for trade in trades), default=None),
    )


def _learning_state(base: Path) -> str:
    """런 store 의 캘리브레이션 평면을 프로브해 학습이 얼어 있었는지 **실측**한다.

    행이 하나라도 있으면 그 런은 자기 데이터로 학습 평면을 갱신한 것이므로 OOS 는 더 이상
    "학습에 쓰이지 않은 구간"이 아니다. 파일·테이블이 없으면 그 평면 자체가 없는 런이므로 frozen.
    프로브가 예상 밖 이유로 실패하면 얼었다고 **주장하지 않고** :data:`LEARNING_STATE_UNVERIFIED`.
    """
    path = base / CALIBRATION_DB_FILENAME
    if not path.is_file():
        return LEARNING_STATE_FROZEN
    connection = _connect_readonly(path)
    if connection is None:
        return LEARNING_STATE_UNVERIFIED
    try:
        names = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        probed = names & {"calibration_transitions", "calibration_observations"}
        if not probed:
            return LEARNING_STATE_FROZEN
        for table in sorted(probed):
            count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if int(count) > 0:
                return LEARNING_STATE_IN_RUN_FITTED
        return LEARNING_STATE_FROZEN
    except sqlite3.Error as exc:
        logger.warning("quant report cannot probe the calibration plane: %s", exc)
        return LEARNING_STATE_UNVERIFIED
    finally:
        connection.close()


def _expectancy_sign(value: float) -> str:
    if value > 0:
        return "+"
    if value < 0:
        return "-"
    return "0"


def _effective_n(cohort: SplitCohort) -> int:
    """라벨이 실제로 딛고 선 표본 = min(청산 건수, net-R 기록 건수).

    기대값은 net-R 표본으로만 계산된다 — 45건 중 5건만 net-R 이 기록된 코호트를 ``trades`` 로
    통과시키면 표본 5 짜리 부호에 "충분함" 도장을 찍게 된다(quant REFUTE F2).
    """
    return min(cohort.performance.trades, cohort.performance.net_r_samples)


def _consistency(
    in_sample: SplitCohort,
    out_of_sample: SplitCohort,
    *,
    minimum: int,
    learning_state: str,
) -> ConsistencyVerdict:
    """두 구간 기대값의 부호 관찰. 표본이 최소선 미만이면 부호를 읽지 않는다(우연과 구분 불가)."""
    in_expectancy = in_sample.performance.net_r_average
    out_expectancy = out_of_sample.performance.net_r_average
    if learning_state != LEARNING_STATE_FROZEN:
        # 학습이 런 안에서 갱신됐다면(또는 그 사실을 확인하지 못했다면) OOS 는 파라미터를 만든
        # 구간이다 — 부호가 같은 것은 가드 통과가 아니라 자기 데이터에 맞춘 결과일 수 있다.
        label = CONSISTENCY_LEARNING_NOT_FROZEN
    elif (
        _effective_n(in_sample) < minimum
        or _effective_n(out_of_sample) < minimum
    ):
        label = CONSISTENCY_INSUFFICIENT_N
    elif in_expectancy is None or out_expectancy is None:
        # 표본은 충분한데 net_r 이 기록되지 않은 경우 — 0 으로 위장하지 않는다.
        label = CONSISTENCY_EXPECTANCY_UNRECORDED
    else:
        label = (
            f"is{_expectancy_sign(in_expectancy)}oos{_expectancy_sign(out_expectancy)}"
        )
    graded = label not in (
        CONSISTENCY_INSUFFICIENT_N,
        CONSISTENCY_EXPECTANCY_UNRECORDED,
        CONSISTENCY_LEARNING_NOT_FROZEN,
    )
    return ConsistencyVerdict(
        label=label,
        in_sample_expectancy_r=in_expectancy,
        out_of_sample_expectancy_r=out_expectancy,
        # 라벨이 부호를 읽지 않은 경우 파생 플래그도 비운다 — 라벨과 플래그가 다른 말을 하지 않게.
        sign_agreement=(
            None
            if not graded
            else _expectancy_sign(in_expectancy) == _expectancy_sign(out_expectancy)
            and in_expectancy != 0
        ),
        both_positive=(
            None if not graded else in_expectancy > 0 and out_expectancy > 0
        ),
        minimum_cohort_trades=minimum,
    )


def _holdout_split(
    trades: Sequence[TradeRecord],
    *,
    fills: Sequence[Mapping[str, object]],
    dataset_document: Mapping[str, object],
    seed: float,
    fraction: float,
    minimum: int,
    learning_state: str,
) -> HoldoutSplit:
    boundary, window_start, window_end, reason = _split_boundary(
        dataset_document, fraction=fraction
    )
    full = _cohort("full", trades, fills=fills, seed=seed, minimum=minimum)
    unattributed = sum(1 for trade in trades if trade.opened_at is None)
    if boundary is None:
        return HoldoutSplit(
            available=False,
            reason=reason,
            fraction=fraction,
            attribution=SPLIT_ATTRIBUTION,
            learning_state=learning_state,
            boundary_at=None,
            window_start=window_start,
            window_end=window_end,
            minimum_cohort_trades=minimum,
            full=full,
            in_sample=None,
            out_of_sample=None,
            unattributed_trades=unattributed,
            consistency=ConsistencyVerdict(
                label=CONSISTENCY_UNAVAILABLE,
                in_sample_expectancy_r=None,
                out_of_sample_expectancy_r=None,
                sign_agreement=None,
                both_positive=None,
                minimum_cohort_trades=minimum,
            ),
        )
    # 배정 = 진입 체결 시각(:data:`SPLIT_ATTRIBUTION`). 경계 시각 자체는 OOS 에 속한다
    # (경계 = 홀드아웃의 첫 순간 — 반개구간 [start, boundary) / [boundary, end]).
    in_trades = [
        trade for trade in trades if trade.opened_at is not None and trade.opened_at < boundary
    ]
    out_trades = [
        trade for trade in trades if trade.opened_at is not None and trade.opened_at >= boundary
    ]
    in_sample = _cohort("in_sample", in_trades, fills=fills, seed=seed, minimum=minimum)
    out_of_sample = _cohort(
        "out_of_sample", out_trades, fills=fills, seed=seed, minimum=minimum
    )
    return HoldoutSplit(
        available=True,
        reason=None,
        fraction=fraction,
        attribution=SPLIT_ATTRIBUTION,
        learning_state=learning_state,
        boundary_at=boundary,
        window_start=window_start,
        window_end=window_end,
        minimum_cohort_trades=minimum,
        full=full,
        in_sample=in_sample,
        out_of_sample=out_of_sample,
        unattributed_trades=unattributed,
        consistency=_consistency(
            in_sample, out_of_sample, minimum=minimum, learning_state=learning_state
        ),
    )


# ── 분포 ──────────────────────────────────────────────────────────────────────────
def _distribution(trades: Sequence[TradeRecord], *, top_n: int) -> TradeDistribution:
    net_rs = sorted(trade.net_r for trade in trades if trade.net_r is not None)
    wins_r = [value for value in net_rs if value > 0]
    losses_r = [value for value in net_rs if value < 0]
    average_win = (sum(wins_r) / len(wins_r)) if wins_r else None
    average_loss = (sum(losses_r) / len(losses_r)) if losses_r else None
    holdings = sorted(
        trade.holding_seconds for trade in trades if trade.holding_seconds is not None
    )
    quartiles = _quartiles(net_rs)
    ranked = sorted(
        (trade for trade in trades if trade.net_r is not None),
        key=lambda trade: (trade.net_r, trade.closed_at, trade.position_id),
    )
    return TradeDistribution(
        net_r_samples=len(net_rs),
        net_r_unrecorded=sum(1 for trade in trades if trade.net_r is None),
        best_net_r=net_rs[-1] if net_rs else None,
        worst_net_r=net_rs[0] if net_rs else None,
        net_r_minimum=net_rs[0] if net_rs else None,
        net_r_q1=quartiles[0],
        net_r_median=quartiles[1],
        net_r_q3=quartiles[2],
        net_r_maximum=net_rs[-1] if net_rs else None,
        average_win_r=average_win,
        average_loss_r=average_loss,
        payoff_ratio=(
            (average_win / abs(average_loss))
            if average_win is not None and average_loss is not None and average_loss != 0
            else None
        ),
        # 승률 가중 기대값 = (승수×평균승R + 패수×평균패R) / 표본수. 스크래치(정확히 0R)는
        # 분자에 0 을 더하므로 이 값은 표본 평균과 항등이다 — overall.net_r_average 와 같은
        # 수가 나오는 것이 정상이고, 테스트가 그 항등식을 잠근다.
        expectancy_r=(
            (
                len(wins_r) * (average_win or 0.0) + len(losses_r) * (average_loss or 0.0)
            )
            / len(net_rs)
            if net_rs
            else None
        ),
        holding_seconds_samples=len(holdings),
        holding_seconds_average=(sum(holdings) / len(holdings)) if holdings else None,
        holding_seconds_median=statistics.median(holdings) if holdings else None,
        top_trades=tuple(reversed(ranked[-top_n:])),
        bottom_trades=tuple(ranked[:top_n]),
    )


def _quartiles(
    values: Sequence[float],
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """(Q1, 중앙값, Q3) — 표본 1건이면 그 값 자체, 0건이면 None."""
    if not values:
        return None, None, None
    if len(values) == 1:
        only = float(values[0])
        return only, only, only
    q1, q2, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, q2, q3


def _counts(labels) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for label in labels:
        key = str(label)
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


# ── 경고 (정직성 라벨) ────────────────────────────────────────────────────────────
def _warnings(
    *,
    trades: Sequence[TradeRecord],
    overall: GroupPerformance,
    capital: CapitalSimulation,
    funnel: ExecutionFunnel,
    split: HoldoutSplit,
    marks_available: bool,
    risk_available: bool,
    minimum: int,
) -> Tuple[Tuple[str, str], ...]:
    warnings: List[Tuple[str, str]] = []
    if not trades:
        warnings.append(
            ("no_trades", "완전히 청산된 트레이드가 0건 — 성적 지표는 전부 표본 없음입니다.")
        )
    elif overall.trades < minimum:
        warnings.append(
            (
                "small_sample",
                f"트레이드 {overall.trades}건 < 최소 표본 {minimum}건 — 승률·PF·기대값을 "
                "통계로 읽지 마십시오(우연과 구분되지 않습니다).",
            )
        )
    unrecorded_regime = sum(1 for trade in trades if trade.regime is None)
    if unrecorded_regime:
        warnings.append(
            (
                "regime_unrecorded",
                f"{unrecorded_regime}건은 진입 시점 레짐이 {UNRECORDED} — 레짐 분해에서 그 "
                f"셀({UNRECORDED})로 따로 셉니다(추정해 채우지 않습니다).",
            )
        )
    if trades and not marks_available:
        warnings.append(
            (
                "mark_series_unavailable",
                "관측 마크 시계열이 없어 보유 구간 시장 방향을 계산하지 못했습니다 — "
                f"시장 방향 분해는 전건 {UNRECORDED} 입니다.",
            )
        )
    unrecorded_direction = sum(
        1 for trade in trades if trade.market_direction == MARKET_DIRECTION_UNRECORDED
    )
    if marks_available and unrecorded_direction:
        warnings.append(
            (
                "market_direction_unrecorded",
                f"{unrecorded_direction}건은 보유 구간 양 끝 마크가 없어 시장 방향이 "
                f"{UNRECORDED} 입니다.",
            )
        )
    incomplete = sum(1 for trade in trades if not trade.economics_complete)
    if incomplete:
        warnings.append(
            (
                "incomplete_trade_economics",
                f"{incomplete}건은 청산 체결 일부에 net_pnl/risk 가 비어 있어 경제가 부분 "
                "사실입니다(그 트레이드의 net-R 은 부분 합으로 부풀리지 않고 미기록 처리).",
            )
        )
    if funnel.open_positions_at_end:
        warnings.append(
            (
                "open_positions_at_end",
                f"창 끝에 {funnel.open_positions_at_end}개 포지션이 열린 채 남았습니다 — "
                "트레이드 통계에서 제외되며 미실현 손익은 자본에 반영되지 않았습니다.",
            )
        )
    if funnel.partially_closed_open_positions:
        warnings.append(
            (
                "partially_closed_open_positions",
                f"{funnel.partially_closed_open_positions}개 포지션은 부분 청산 상태로 열려 "
                "있습니다 — 그 실현 손익은 자본 곡선에는 반영되고 트레이드 통계에는 없습니다.",
            )
        )
    if capital.seed_matches_ledger is False:
        warnings.append(
            (
                "seed_capital_ledger_mismatch",
                f"seed_capital({capital.seed_capital})이 원장 seed_equity"
                f"({capital.ledger_seed_equity})와 다릅니다 — 수익률·낙폭%는 전달된 "
                "seed_capital 기준입니다.",
            )
        )
    if capital.ledger_seed_equity is None:
        warnings.append(
            (
                "account_state_absent",
                "원장 계정 상태 행이 없어 seed/수수료/펀딩 대조를 하지 못했습니다.",
            )
        )
    if not split.available:
        warnings.append(
            (
                "holdout_split_unavailable",
                f"IS/OOS 분할 경계를 정하지 못했습니다({split.reason}) — 데이터셋 창"
                "(window_start·window_end)이 인용되지 않으면 경계를 지어낼 수 없습니다. 이 "
                "성적표는 과적합 가드 없는 단일 창 성적입니다.",
            )
        )
    elif trades and split.consistency.label == CONSISTENCY_INSUFFICIENT_N:
        warnings.append(
            (
                "holdout_split_insufficient_n",
                f"IS {split.in_sample.performance.trades}건(net-R "
                f"{split.in_sample.performance.net_r_samples}건) / OOS "
                f"{split.out_of_sample.performance.trades}건(net-R "
                f"{split.out_of_sample.performance.net_r_samples}건) — 한쪽의 유효 표본이 최소 "
                f"{minimum}건 미만이라 두 구간 일관성을 라벨하지 않았습니다(부호를 우연과 구분할 "
                "수 없습니다).",
            )
        )
    elif trades and split.consistency.label == CONSISTENCY_EXPECTANCY_UNRECORDED:
        warnings.append(
            (
                "holdout_split_expectancy_unrecorded",
                "표본은 충분한데 코호트 기대값(net-R 평균)이 비어 있어 일관성을 라벨하지 "
                "못했습니다 — 0 으로 위장하지 않고 미기록으로 둡니다.",
            )
        )
    if split.learning_state != LEARNING_STATE_FROZEN:
        warnings.append(
            (
                "holdout_learning_not_frozen",
                f"이 런의 학습 평면 상태가 {split.learning_state} 입니다 — 홀드아웃 구간이 "
                "파라미터를 만들었을 수 있으므로 두 구간 부호 일치는 과적합 가드로 읽을 수 "
                "없습니다(라벨을 강등했습니다).",
            )
        )
    if split.unattributed_trades:
        warnings.append(
            (
                "holdout_split_unattributed",
                f"{split.unattributed_trades}건은 진입 체결 시각이 없어 IS/OOS 어느 코호트에도 "
                "넣지 않았습니다(추정 배정하지 않습니다).",
            )
        )
    if not risk_available:
        warnings.append(
            (
                "risk_plane_absent",
                "06 판정 평면(risk_decisions.sqlite3)이 없어 진입 거절 깔때기는 "
                f"{UNRECORDED} 입니다.",
            )
        )
    return tuple(warnings)


__all__ = [
    "CALIBRATION_DB_FILENAME",
    "COHORT_DRAWDOWN_NOTE",
    "CONSISTENCY_EXPECTANCY_UNRECORDED",
    "CONSISTENCY_INSUFFICIENT_N",
    "CONSISTENCY_LEARNING_NOT_FROZEN",
    "ACCEPTANCE_MODE_RESEARCH",
    "ACCEPTANCE_UNPRODUCED_FIELDS",
    "AcceptanceReadiness",
    "CONSISTENCY_UNAVAILABLE",
    "ConsistencyVerdict",
    "DAILY_EQUITY_DEFINITION",
    "DRAWDOWN_BASIS",
    "DailyEquityCurve",
    "DailyEquityPoint",
    "EXCURSION_HIT_RATE_NOTE",
    "EXCURSION_PENDING_REASON",
    "EquityPoint",
    "ExcursionCensus",
    "ExecutionFunnel",
    "GroupPerformance",
    "HoldoutSplit",
    "LEARNING_DB_FILENAME",
    "LEARNING_STATE_FROZEN",
    "LEARNING_STATE_IN_RUN_FITTED",
    "LEARNING_STATE_UNVERIFIED",
    "MARKET_DIRECTION_DOWN",
    "MARKET_DIRECTION_FLAT",
    "MARKET_DIRECTION_UNRECORDED",
    "MARKET_DIRECTION_UP",
    "OBSERVATION_SNAPSHOTS_DB_FILENAME",
    "OOS_HOLDOUT_FRACTION",
    "QUANT_REPORT_FILENAME",
    "QUANT_REPORT_VERSION",
    "QuantReport",
    "QuantReportRefused",
    "RISK_DECISIONS_DB_FILENAME",
    "RUNTIME_DB_FILENAME",
    "SMALL_SAMPLE_MINIMUM",
    "SPLIT_ATTRIBUTION",
    "SPLIT_REASON_WINDOW_NOT_FORWARD",
    "SPLIT_REASON_WINDOW_UNRECORDED",
    "SplitCohort",
    "TradeDistribution",
    "TradeRecord",
    "UNRECORDED",
    "build_quant_report",
    "reconstruct_daily_equity",
]
