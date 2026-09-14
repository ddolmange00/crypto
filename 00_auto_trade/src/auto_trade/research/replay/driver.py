"""Replay 드라이버 — 로컬 데이터셋 위에서 **프로덕션 런타임 그대로** 한 창을 재생한다 (R1-5·R1-7).

`run_replay` 는 백테스터의 실행 진입점이다. 새 판정 로직을 만들지 않는다: 조립은
`app/bootstrap.build_runtime`, 관측은 `observe/*`, 판정은 05/06/08, 체결은 `execute/shadow` 가
그대로 소유하고, 이 모듈이 하는 일은 셋뿐이다 — **시간을 밀고**(VirtualClock),
**틱을 순서대로 부르고**(RuntimeTicks), **끝나면 격리 store 를 읽어 리포트를 만든다**.

조립 게이트 (2026-08-01 safety/quant 2렌즈 findings 를 코드로 잠근 것):

* **①inert notifier**: `build_runtime` 기본 알림 계층은 env 자격증명으로 **실발신**한다
  (startup/체결/kill/atexit). 리플레이가 그대로 조립하면 과거 데이터 재생이 대표님 폰을
  울린다 → 토큰 없는 :class:`TelegramNotifier` 를 명시 주입하고 ``configured is False`` 를
  **검사해서 아니면 조립을 거부**한다(assert 문이 아니라 raise — ``python -O`` 로 사라지지 않게).
* **②오배선 가드**: 라이브 transport 로 리플레이를 조립하면 조용히 성공하면서 **실시간 시세로
  과거를 재생**한다 → transport 가 :class:`HistoricalTransport` 인스턴스가 아니면 거부한다.
  역방향(프로덕션 코드가 replay 를 import)은 기존 아키텍처 테스트가 이미 0 으로 잠근다.
* **③부분 데이터셋 거부**: manifest 의 필수 시리즈(klines·markPriceKlines·fundingRate·metrics)에
  MISSING 파티션이 하나라도 있으면 **런을 시작하지 않는다**. 시작한 뒤 생기는 구멍(계획에 없던
  interval 요청 등)도 `app/scan.py` 의 per-symbol except 가 error 문자열로 강등해 삼키므로,
  드라이버가 transport 층에서 직접 관측해 **런 중단으로 승격**한다.
* **④체크섬 재대조 + digest 인용**: 로드 시 디스크 바이트를 manifest sha256 과 다시 대조하고
  (`replay/loader.py` — 루트 격리 포함), 리포트는 manifest digest 를 반드시 싣는다. 빌드의
  공표 CHECKSUM 대조는 **신규 다운로드 분기**의 보장이고, ``skip_existing`` 재사용 파일은
  zip CRC 로컬 검증이다(`replay/dataset.py` — 공표 재대조까지 하려면 파일을 지우고 재빌드).
* **⑤집행 fidelity 명시**: 아카이브 ``bookDepth`` 는 ±% 누적 버킷이라 호가 레벨을 복원할 수
  없다 → depth 합성 금지(lead 판정 2026-08-01). 그래서 진입 레인이 요구하는 top-of-book/depth 는
  **모델**로 세운다(R1-6): :class:`~auto_trade.research.replay.book_model.ModeledBook` 이 확정 봉 종가 위에
  스프레드·사다리를 얹고, 리포트의 ``fidelity`` 블록이 등급(MODELED)과 **파라미터 전량**을
  인용한다. ``book_model=None`` 으로 돌리면 호가가 부재한 정직한 런이 되고(체결 0), 그 사실도
  같은 블록이 말한다 — 어느 쪽이든 "이 체결이 무엇 위에 서 있는가"를 성적표만 보고 안다.
* **⑥거래소 규칙(수량 격자) 출처 명시**: 주문 수량 격자의 유일한 소스는 ``/fapi/v1/exchangeInfo``
  이고, 못 얻으면 조립이 실측 폴백 표 + 최소치 상향 편향으로 내려가 사이징이 라이브보다
  보수적으로 굽는다(venue_bracket.py:242-311 — 그 폴백은 예외를 삼키므로 침묵하면 성적표만
  보고는 알 수 없다). 데이터셋이 스냅샷을 실으면 transport 가 그 바이트를 서빙하고, 어느
  쪽이든 리포트 ``fidelity`` 가 등급(``SNAPSHOT_AT_DOWNLOAD`` / ``MEASURED_FALLBACK_BIASED``)과
  그 한계를 인용한다.

**시간**: 전진은 step 봉(기본 15m) 경계마다 ``clock.advance_to(closeTime+1ms)`` 이고, 그 좌표 안에서
레인이 끝날 때마다 ``clock.advance(_LANE_ADVANCE_SECONDS)``(1µs)가 더해진다. 실 sleep 은 0 이다.
봉이 닫힌 그 순간으로 점프하므로 transport 는 그 봉까지만 노출한다(PIT — 첫 레인이 좌표 그
자체에서 돌고 이후 레인의 이동은 ≤8µs 라 어떤 데이터 노출 경계도 넘지 않는다).
``TickContext.started/deadline_monotonic`` 만은 **호스트 monotonic**으로 만든다: 이 좌표를 읽는
유일한 소비자가 `app/scan.py` 의 데드라인 스킵(``self._monotonic()`` = host ``time.monotonic``)
이라, 가상 좌표를 넣으면 첫 틱부터 전 심볼이 deadline_skipped 로 사라진다. 대신 예산을 하루로
두어 **벽시계가 결과를 바꾸지 못하게** 한다(재현성).

**재현성**: ``run_id`` 는 (유니버스 digest, 규칙 스냅샷 출처, 번들 digest, config digest, step, warmup, 틱 수,
호가 모델 파라미터, mark 해상도, indicator warm-up contract, **런타임 소스 내용 digest**)의
해시다 — 벽시계가 들어가지 않으므로 같은 입력의 두 런은 같은 run_id 와 **같은 리포트 JSON** 을
만든다. 소스 digest 는 커밋 SHA 가 아니라 ``auto_trade/**/*.py`` 의 경로+실제 바이트를 정렬해
해시하므로 커밋하지 않은 수정도 다른 런이 된다. 리포트가 그 64자리 digest 를 그대로 인용하고,
배치는 digest 가 없거나 현재 소스와 다른 옛 리포트를 재사용하지 않는다.
그래서 실행마다 다른 store 를 쓰도록 run 디렉터리가 이미 있으면 거부한다(과거 런의 잔여 상태가
다음 런의 성적표에 섞이는 것이 재현성의 첫 번째 파괴 경로다).

**안전**: 주문·서명 표면 0. 네트워크 capability 0(이 모듈은 소켓을 여는 어떤 모듈도 import 하지
않고, 데이터는 로컬 데이터셋에서만 온다). 킬 authority·리스크 게이트는 프로덕션 경로 그대로다.
"""

from __future__ import annotations

import asyncio
import hashlib
import heapq
import json
import logging
import math
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from auto_trade.app.bootstrap import AssembledRuntime, build_runtime
from auto_trade.app.composition import (
    WeaponParameterOverrideError,
    validate_parameter_overrides,
)
from auto_trade.app.types import (
    DEFAULT_ENTRY_INTERVAL_SECONDS, DEFAULT_PASSIVE_TAPE_INTERVAL_SECONDS, TickContext,
)
from auto_trade.entry.watcher import (
    ENTRY_QUARTER_COOLOFF_SECONDS_KEY,
    QUARTER_COOLOFF_SECONDS,
    # 쿼터 경계 경과 초의 규칙(UTC 정규화)은 watcher 소유다 — 드라이버가 같은 산수를 두 번째로
    # 구현하면 "리플레이가 언제 쿨오프를 벗어나는가"와 "watcher 가 언제 통과시키는가"가 갈라진다.
    # 사설 이름을 그대로 쓰는 이유는 05 watcher 가 이 슬라이스의 무수정 경계이기 때문이다.
    _seconds_into_quarter,
)
from auto_trade.execution.models import OrderAction
from auto_trade.storage.config import (
    APP_ENTRY_INTERVAL_KEY, EXECUTION_PASSIVE_POLL_INTERVAL_KEY, RuntimeConfig, RuntimeMode,
)
from auto_trade.market_data.indicators import INDICATOR_WARMUP_CONTRACT_VERSION
from auto_trade.storage.market_data import PublicRestRequest
from auto_trade.storage.notify import TelegramNotifier
from auto_trade.position.models import ManageMode
from auto_trade.position.service import REASON_MANUAL_ONLY_SUPPRESSED
from auto_trade.research.learn.exit_review import DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS
from auto_trade.research.learn.attribution import DEFAULT_MARKOUT_HORIZON_BARS
from auto_trade.research.learn.risk_decisions import RiskVerdict
from auto_trade.research.learn.scan_disposition import ScanDisposition
from auto_trade.research.learn.trials import (
    TRIAL_MODE_FINAL_HOLDOUT,
    TRIAL_MODE_RESEARCH,
    TrialRecord,
)
from auto_trade.strategies.evaluator import DETECTOR_CONFIGURATION_ERROR_PREFIX
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.research.replay.book_model import MODELED_GRADE, ModeledBook
from auto_trade.research.replay.bundle import StrategyBundle
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.research.replay.dataset import (
    FUNDING_RATE, KLINES, MANIFEST_FILENAME, MARK_PRICE_KLINES, METRICS, DatasetManifest,
)
from auto_trade.research.replay.loader import LoadedDataset
from auto_trade.research.replay.transport import (
    HistoricalDatasetGap,
    HistoricalTransport,
    SeriesKey,
)
from auto_trade.research.replay.universe import (
    DatasetRef,
    ReplayUniverse,
    dataset_directories,
    load_universe,
    manifest_refs,
    universe_data_identity,
)

logger = logging.getLogger(__name__)


#: 데이터셋에 구멍이 있으면 런을 시작조차 하지 않는 시리즈(게이트③).
REQUIRED_SERIES: Tuple[str, ...] = (
    KLINES.name,
    MARK_PRICE_KLINES.name,
    FUNDING_RATE.name,
    METRICS.name,
)
#: 시간을 미는 봉 간격(닫힌 봉 경계 = 전진 좌표).
DEFAULT_STEP_INTERVAL = "15m"
#: premiumIndex 가 실을 mark price 봉의 해상도(transport 기본값과 같은 값을 명시 주입).
DEFAULT_MARK_PRICE_INTERVAL = "1m"
DEFAULT_RUNS_ROOT = "data/replay/runs"
#: 런 store 안에 남는 성적표 파일(런의 durable 산출물).
REPORT_FILENAME = "report.json"
#: 모든 좌표의 레인 순서 (``_drive`` 참조) = **라이브 워커 순서 하나뿐**이다. 좌표 종류별
#: 분기는 2026-09-08 검수 2차에서 제거했다: 1차 교정은 정산 좌표에서만 entry 를 맨 뒤로
#: 돌렸는데, 그러면 리플레이가 라이브보다 **엄격**해진다. 라이브의 5s 루프들은 서로 독립
#: 실행이라 같은 순간에 ``entry→manage`` 순서가 실제로 가능하고(``app/supervisor``의 워커별
#: 독립 supervise 태스크 · ``app/worker_group`` 의 레인별 cadence), 그 순서에서 승인되는
#: 인텐트를 리플레이만 거절하면 채점 대상이 라이브가 아니게 된다. 기본 채점 권한은
#: **LATTICE = 라이브 거울**이므로(PHASE.md, 대표님 2026-09-03) 리플레이가 라이브보다 옳으면
#: 안 된다. 정산은 라이브와 똑같이 *그 순간을 관측한 레인*이 반영한다(정산·자정 좌표는
#: 이벤트축이 좌표로 얹는 것까지가 계약이고, 그 좌표의 레인 순서는 봉 좌표와 같다).
_LIVE_LANE_ORDER: Tuple[str, ...] = (
    "scan", "watch", "entry", "exit", "manage", "exit_review", "kill",
)
#: 틱 데드라인 예산(초). 리플레이엔 지킬 cadence 가 없으므로 넉넉히 두어 호스트 속도가
#: 결과(스킵된 심볼)를 바꾸지 못하게 한다 — 벽시계 비의존 = 재현성 계약의 일부.
_TICK_BUDGET_SECONDS = 86_400.0
#: 한 좌표 안에서 **레인 사이**로 가상 시계를 밀어 주는 양(초, = 1µs).
#:
#: 왜 필요한가 (U0-b/U0-c 잔여 위험 1): 구판은 한 좌표의 전 레인을 **정지한 시계** 위에서 돌렸다.
#: 그러면 ``app/ticks.RuntimeTicks._monotonic_now`` 가 "주입 시계가 전진하지 않았다"를 보고 자기
#: 손으로 ``+1µs`` 타이브레이크를 **합성**한다 — 즉 결정 좌표가 어떤 시계에도 없는 값이 되고,
#: 저장소(물리 시계 = 같은 가상 시계)는 그 좌표를 관측할 수 없다. 그 간극을 덮으려고 읽기/쓰기
#: 경로가 ``infra/visibility_clock.CLOCK_TIEBREAK_TOLERANCE_SECONDS`` 를 들고 있다.
#:
#: 고침은 관용오차가 아니라 **시계를 실제로 전진시키는 것**이다: 레인마다 1µs 를 밀면 매 레인의
#: ``self._clock()`` 이 직전 좌표보다 크므로 합성 분기(``candidate <= self._last_now``)가 replay
#: 에서는 **도달 불가**가 된다. 라이브 시계는 실제로 흐르므로 같은 분기가 라이브에서는 여전히
#: 방어선으로 남는다(이 상수는 replay 전용 좌표 규율이지 그 가드의 제거가 아니다).
#:
#: 왜 1µs 인가: ``datetime`` 의 해상도가 마이크로초라 그보다 작은 전진은 반올림되어 사라진다.
#: 좌표는 초 단위로 떨어져 있고(봉·정산·TTL), 한 좌표의 레인 수는 8 이하라 총 이동은 ≤8µs —
#: 어떤 만료·freshness 판정도 이 크기에 걸리지 않는다(가장 짧은 창이 5s 워치 틱이다).
_LANE_ADVANCE_SECONDS = 1e-6
#: 성적표 스키마 판 — 2 = ``manage_mode``(이 런의 08 관리 권한), 3 = 실제 런타임 소스
#: 바이트의 digest, 4 = 매뉴얼-only 억제 크기(``funnel.manage_suppressed_by_action`` +
#: ``manage_mode_note``) + 실현-전용 낙폭 개명(``max_realized_drawdown_*`` — 구
#: ``max_drawdown_*`` 는 미실현 미포함인데 무한정 이름이었다). 판 5 = 관리 권한이 런
#: 파라미터가 됐다(대표님 (b) 2026-09-03 — 기본 LATTICE = 라이브 거울, ``manage_mode``/
#: ``manage_mode_note`` 는 이 런이 실제로 쓴 권한을 싣는다). 판 6 = ENTRY/ADD 체결과
#: 부분청산/완전종결 분모를 분리한다. 판 2 이하는 dirty tree 를
#: 식별할 수 없고, 판 3 이하는 억제 크기를 말하지 않으며, 판 4 이하는 전부 매뉴얼-only
#: 채점이므로 새(격자) 런과 같은 잣대로 비교하지 않는다. 판 7 = **유니버스**(S04): 한 런이
#: 여러 데이터셋(심볼)을 하나의 시계·자본·reservation·kill authority 로 재생할 수 있고,
#: ``dataset.datasets`` 가 데이터셋별 (id·digest·symbol) 을, ``dataset.exchange_info_source``
#: 가 규칙 스냅샷을 준 데이터셋을 싣는다. ``dataset.dataset_id``/``digest`` 는 이제 **유니버스**
#: 좌표다(단일 데이터셋 런에서는 종전과 같은 값). 판 6 이하는 단일 심볼 런이므로 심볼 간
#: 자본 경합이 채점된 적이 없다 — 같은 잣대로 비교하지 않는다. 판 7 은 **시간 동작 계약**도
#: 함께 싣는다(``time_axis``): 라이브와 같은 쿼터 쿨오프를 쓰고, 봉 사이의 정산·자정·마감시각
#: (쿨오프 종료·인텐트/시나리오 TTL)을 좌표로 밟는다 — 레인 순서는 모든 좌표에서 라이브 워커
#: 순서 그대로다(``_LIVE_LANE_ORDER``). 판 6 이하는 쿨오프를 끄고(0.0) 봉 경계만 밟았으므로 **결정 시각 자체가 다른 런**
#: 이다 — 같은 잣대로 비교하지 않는다.
#: 판 8 = **09 복기 계약**(S05): 성적표가 이 런의 성숙 지평(``review.markout_*``)과 평가 용도
#: (``review.evaluation_mode`` — 연구 재생 / 승격 평가)를 싣는다. 판 7 이하는 지평이 라이브
#: 선언값 하나로 고정이었고 용도 라벨이 없었다 — excursion 0 행이 "되돌림이 없었다"인지 "창이
#: 지평보다 짧아 아직 복기 전"인지 성적표만 보고 답할 수 없었다.
REPORT_VERSION = 8
#: 집행 fidelity 등급 (lead 판정 2026-08-01, 11_replay/plan.md "게이트 진행" ⑤):
#: "진입 집행 = 모델 체결 + fidelity 등급 명시(MODELED)로 우회 — R1-7 리포트에 등급 필수 인용".
#: 어휘 SSOT 는 모델이 소유한다(등급 문자열이 두 곳에서 갈라지면 리포트가 거짓말한다).
EXECUTION_FIDELITY_GRADE = MODELED_GRADE
#: 호가가 아예 없는 런의 등급 — 모델을 끄면(book_model=None) 진입 레인이 book 을 못 얻는다.
ABSENT_FIDELITY_GRADE = "ABSENT"
#: 리플레이 기본 호가 모델. 근거·보수성·한계는 ``replay/book_model.py`` 가 소유한다.
DEFAULT_BOOK_MODEL = ModeledBook()
#: 번들 적용 축 어휘 (리포트 ``bundle.effect``). 번들 없는 런 / 무기 조립 필터 / 무기 파라미터
#: 재다이얼 / 선언 매뉴얼 오버레이.
BUNDLE_EFFECT_NONE = "none"
BUNDLE_EFFECT_STRATEGY_FILTER = "strategy_filter"
BUNDLE_EFFECT_PARAMETERS = "parameters"
BUNDLE_EFFECT_PLAYBOOK = "playbook"
#: 로스터 가정축 — 무기의 선언 상태를 이 런에서만 덮어썼다(관측 전용 무기의 "돈을 걸었다면" 채점).
BUNDLE_EFFECT_FORCED_STATE = "forced_state"
#: 리플레이 기본 관리 권한 = LATTICE (대표님 (b) 확정 2026-09-03: "지금 돌고 있는 봇 그대로를
#: 백테스트로 검증" — 라이브 런타임의 유일 값과 동일 축). 구 §1-B "관리는 매뉴얼이 전부" 시절의
#: 고정 상수(PLAYBOOK_ONLY, A4-b)는 이 개정으로 **선택 가능한 런 파라미터**로 강등됐다 —
#: 매뉴얼-only 채점 연구는 ``run_replay(manage_mode=ManageMode.PLAYBOOK_ONLY)`` 로 그대로
#: 가능하다. 격자 재량의 크기는 실측된 사실이다(A4-a: 30일 런 하나에 tighten 21·partial 3 발화)
#: — 그래서 두 모드의 성적표는 같은 잣대로 비교하지 않고, run_id 가 mode 를 물고 있어 store 도
#: 절대 섞이지 않는다. 라이브 조립은 ``build_runtime`` 가드로 여전히 LATTICE 만 받는다.
DEFAULT_REPLAY_MANAGE_MODE = ManageMode.LATTICE
#: 성적표가 실어 나르는 매뉴얼-only 채점 모드의 자기 한계 선언 (CR-4 2차 검수 MAJOR-2).
#: 이 성적표가 shadow 승인의 근거 문서이므로, "격자를 껐다"는 사실만이 아니라 **껐을 때 무엇이
#: 얼마나 억제됐는가**(``funnel.manage_suppressed_by_action``)와 그 카운트의 정직한 범위를
#: 함께 말한다(2렌즈 REFUTE 반영). 카운트 = 선출 뒤 HOLD 로 강등돼 저널에
#: ``manual_only_suppressed:<action>`` 으로 남은 격자 재량 액션(게이트 ②)뿐:
#: * 생산 지점 4곳에서 닫힌 대안(conviction·degree·realized-reduce-soften·time-axis, 게이트 ①)과
#:   증강 ADD 레인 차단(게이트 ③, 로그만 남고 durable 흔적 0)은 선출 자체가 없어 안 세어진다 —
#:   게이트 ① 폐쇄는 ②에 도달하는 **액션 라벨 자체를 바꿀 수 있다**(예: 완화가 닫혀 보수 기저
#:   PARTIAL/EXIT 로 선출된 뒤 억제 — 격자였다면 TIGHTEN 이었을 조합).
#: * 매뉴얼 스텝이 발화한 틱은 저널 사유가 ``playbook_*`` 로 대체돼(overlay 계약) 그 틱의
#:   억제는 카운트에 없다 — 스텝을 선언한 번들의 카운트는 하한이다.
PLAYBOOK_ONLY_MANAGE_MODE_NOTE = (
    "playbook_only: 08 lattice discretionary actions (trail tighten / undeclared partial / "
    "early-exit demotions / ADD) were NOT executed. funnel.manage_suppressed_by_action counts "
    "ONLY elected-then-suppressed actions (journal reason manual_only_suppressed:<action>); it is "
    "a LOWER BOUND: alternates closed at their four production points (conviction / degree / "
    "realized-reduce-soften / time-axis) and the blocked ADD lane leave no counted trace, "
    "production-point closure can change which action label gets counted, and a tick whose "
    "playbook step fired journals the step reason instead of the suppression."
)
LATTICE_MANAGE_MODE_NOTE = (
    "lattice: the full 08 management lattice ran with the live runtime's authority "
    "(trail tighten / partials / ADD / early-exit demotions all executed). "
    "funnel.manage_suppressed_by_action is structurally empty in this mode (the manual-only "
    "suppression gates never fire). KNOWN parity gap vs live (quant REFUTE 2026-09-03): the "
    "credentialed macro context axis is dark in replay — bootstrap only assembles the macro "
    "collector when no transport is injected, so MACRO_FAVORABLE_HOLD / add-macro-bias / "
    "macro hold-floor extensions never fire here (the event-window axis IS live). Do NOT "
    "compare this scorecard against playbook_only rows — the management axis differs."
)


def manage_mode_note_for(mode: ManageMode) -> str:
    """성적표 note 는 실제로 돈 관리 권한이 소유한다 — 판 5에서 mode 별로 갈렸다."""
    return (
        PLAYBOOK_ONLY_MANAGE_MODE_NOTE
        if mode is ManageMode.PLAYBOOK_ONLY
        else LATTICE_MANAGE_MODE_NOTE
    )


#: 거래소 규칙(수량 격자) 등급 — 데이터셋 스냅샷을 서빙한 런.
EXCHANGE_INFO_SNAPSHOT_GRADE = "SNAPSHOT_AT_DOWNLOAD"
#: 스냅샷 없는 (구) 데이터셋 — 조립이 실측 폴백 표 + 최소치 상향 편향으로 내려간 런.
EXCHANGE_INFO_FALLBACK_GRADE = "MEASURED_FALLBACK_BIASED"

_RUNTIME_SOURCE_DIGEST_VERSION = b"auto-trade-runtime-source-v1\0"


def runtime_source_content_digest(source_root: Optional[Path] = None) -> str:
    """``auto_trade`` 런타임 Python 소스의 결정론적 내용 digest.

    git metadata 를 읽지 않는다. 정렬한 상대경로와 파일 바이트를 길이-prefix 로 묶으므로 같은
    checkout 의 미커밋 수정도 identity 를 바꾸고, 경로/내용 경계가 달라 생기는 이어붙임 충돌도
    없다. 테스트의 격리 소스 트리 외에는 기본 package root 만 읽는다.
    """
    root = (
        Path(source_root).resolve()
        if source_root is not None
        else Path(__file__).resolve().parents[1]
    )
    sources = sorted(
        (path for path in root.rglob("*.py") if path.is_file()),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    if not sources:
        raise ValueError(f"runtime source root carries no Python files: {root}")

    digest = hashlib.sha256()
    digest.update(_RUNTIME_SOURCE_DIGEST_VERSION)
    for path in sources:
        relative = path.relative_to(root).as_posix().encode("utf-8")
        content = path.read_bytes()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


class ReplayRefused(RuntimeError):
    """리플레이를 시작·계속할 수 없다 — 조용한 부분 실행 대신 큰 실패."""


class ReplayMisconfigured(ReplayRefused):
    """무기 다이얼이 detector 의 런타임 도메인 밖이었다 — 이 런은 채점 대상이 아니다.

    조립은 키 존재와 유한성만 본다(``app/composition._apply_parameter_overrides``). 값의 **범위**는
    detector 접근자(``strategy/primitives.parameter`` — 하한 배타·정수 요구 등)가 판정하고, 그
    위반은 ``DetectorConfigurationError`` → ``strategy/evaluator`` 가 셀 사유로 강등 →
    ``ScanDisposition.ERROR`` 로 기록된다. 즉 **런은 끝까지 돌고 후보 0 짜리 정상 성적표를 남긴다**
    — 오설정과 "이 창에 셋업이 없었다"가 구분되지 않는 거짓 성적표다. 그래서 드라이버가 그 사유를
    런 종료 시 읽어 report.json 을 **쓰지 않고** 크게 실패한다(재사용 가능한 깨끗한 성적표 금지).
    """


class ReplayStoreExists(ReplayRefused):
    """A deterministic run store already exists and must be reused explicitly."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.run_id = self.path.name
        super().__init__(
            f"replay run store already exists and is not empty: {self.path} "
            "(a rerun must start from a clean store — delete it or pass another runs_root)"
        )


# ── transport 계측 (게이트③ 승격 + 미서빙 경로 증거) ──────────────────────────────
class _ObservedHistoricalTransport(HistoricalTransport):
    """``HistoricalTransport`` 그대로 + 어떤 경로가 비었는지 세기만 하는 얇은 관측층.

    거동은 부모와 동일하다(응답을 바꾸지 않는다). 존재 이유는 하나: 서빙 경로에서 난
    :class:`HistoricalDatasetGap` 은 **데이터셋 구멍**이고 scan 레인이 error 문자열로 삼키므로,
    드라이버가 런 중단으로 승격하려면 그 사실을 여기서 붙잡아야 한다. 미서빙 경로(time·
    openInterestHist, 그리고 모델/스냅샷 미주입 시의 depth·exchangeInfo)의 거절은 구조적
    부재라 중단 사유가 아니라 **fidelity 증거**다.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.dataset_gaps: list[str] = []
        self.unserved_path_requests: Dict[str, int] = {}

    def fetch(self, request: PublicRestRequest) -> TransportResponse:
        try:
            return super().fetch(request)
        except HistoricalDatasetGap as gap:
            path = urlsplit(request.url).path
            # 서빙 집합은 인스턴스가 정한다(모델 북 주입 시 호가 2경로가 서빙으로 들어온다) —
            # 모듈 상수를 읽으면 모델 앵커 구멍이 '구조적 부재'로 오분류된다.
            if path in self.served_paths:
                self.dataset_gaps.append(f"{path}: {gap}")
            else:
                self.unserved_path_requests[path] = (
                    self.unserved_path_requests.get(path, 0) + 1
                )
            raise


# ── 리포트 ────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ReplayFunnel:
    """관측 → 판정 → 체결로 좁혀지는 깔때기 (전부 격리 store 의 durable 사실)."""

    ticks: int
    scan_cell_observations: int
    scan_candidates: int
    scan_abstains: int
    scan_defers: int
    scan_rejects: int
    scan_errors: int
    scenarios_materialized: int
    risk_evaluations: int
    risk_allowed: int
    risk_denied: int
    risk_no_inputs: int
    entry_fills: int
    add_fills: int
    closing_fills: int
    positions_opened: int
    positions_closed: int
    open_positions_at_end: int
    partially_closed_open_positions: int
    #: 매뉴얼-only 채점이 **선출 뒤 억제**한 격자 재량 액션의 크기 — ``{액션: 건수}``
    #: (09 저널의 ``manual_only_suppressed:<action>`` 행 집계). 이 필드가 0필드였을 때
    #: 성적표는 "격자를 껐다"고만 말하고 얼마나 껐는지 침묵했다(CR-4 MAJOR-2). 범위의 정직한
    #: 한계는 :data:`PLAYBOOK_ONLY_MANAGE_MODE_NOTE` 가 소유한다(생산 지점에서 닫힌 대안은
    #: 미포함). LATTICE 런에서는 억제 게이트가 아예 돌지 않아 구조적으로 빈 카운트다.
    manage_suppressed_by_action: Mapping[str, int] = field(default_factory=dict)

    def as_document(self) -> Dict[str, object]:
        document: Dict[str, object] = dict(sorted(asdict(self).items()))
        document["manage_suppressed_by_action"] = dict(
            sorted(self.manage_suppressed_by_action.items())
        )
        return document


@dataclass(frozen=True)
class ReplayEconomics:
    """섀도우 원장이 실제로 기록한 돈 (추정 0 — 전부 원장 필드 또는 그 항등식)."""

    seed_equity: float
    realized_pnl: float
    fees_paid: float
    funding_pnl: float
    closed_equity: float
    return_fraction: float
    closes: int
    wins: int
    losses: int
    win_rate: Optional[float]
    net_r_sum: Optional[float]
    net_r_average: Optional[float]
    #: **실현 청산 곡선**(청산 fill 의 net_pnl 누적)의 최대 낙폭 — 미실현 excursion 미포함
    #: (CR-4 MAJOR-3 개명: 구 ``max_drawdown_*`` 는 이 한계를 이름이 숨겼다). 열린 포지션이
    #: 물려 있는 구간의 마크 기준 손실은 여기 잡히지 않으므로, 라이브 kill 의 마크 기반
    #: drawdown(``risk/portfolio_reducer`` equity 낙폭)과 **비교 금지** — 같은 창이라도 이 값이
    #: 체계적으로 작다(낙관 편향 방향). 추가 한계 2건(2렌즈 REFUTE): 곡선은 SYSTEM_CLOSE 를
    #: 제외하지 않는 **전 청산 체결** 대상이고(net-R 코호트와 분모 다름), ``net_pnl is None``
    #: 슬라이스는 0 으로 접혀 낙폭을 낙관 방향으로 민다.
    max_realized_drawdown_quote: float
    max_realized_drawdown_fraction: float

    def as_document(self) -> Dict[str, object]:
        return dict(sorted(asdict(self).items()))


@dataclass(frozen=True)
class ReplayFidelity:
    """각 입력·집행 축이 '측정된 사실'인지 '유도'인지 '모델'인지 '부재'인지 — 성적표의 신뢰 라벨."""

    candles: str
    mark_price: str
    funding_rate: str
    derived_metrics: str
    top_of_book: str
    order_book_depth: str
    execution: str
    execution_note: str
    #: 주문 수량 격자(LOT_SIZE·MARKET_LOT_SIZE·MIN_NOTIONAL)의 출처 등급 + 그 한계.
    exchange_info: str
    exchange_info_note: str
    unserved_path_requests: Mapping[str, int]
    unloaded_series: Tuple[str, ...]
    #: 모델 북 파라미터 전량(모델을 끈 런은 빈 매핑). 이 블록이 없으면 MODELED 등급은
    #: "무엇을 가정했는지 말하지 않는 라벨"이 된다 — 등급과 가정은 항상 함께 실린다.
    book_model: Mapping[str, object] = field(default_factory=dict)
    aggregate_tape: Mapping[str, str] = field(default_factory=dict)
    captured_depth_sources: Mapping[str, str] = field(default_factory=dict)
    captured_depth_coverage: Mapping[str, object] = field(default_factory=dict)
    captured_funding_sources: Mapping[str, object] = field(default_factory=dict)

    def as_document(self) -> Dict[str, object]:
        document: Dict[str, object] = dict(sorted(asdict(self).items()))
        document["unserved_path_requests"] = dict(sorted(self.unserved_path_requests.items()))
        document["unloaded_series"] = list(self.unloaded_series)
        document["book_model"] = dict(sorted(self.book_model.items()))
        return document


@dataclass(frozen=True)
class ReplayTimeAxis:
    """이 런이 **실제로 밟은 시각들**의 구성 — 성적표만 보고 결정 빈도를 알 수 있게 한다.

    왜 리포트에 싣나: 좌표 종류별 개수가 없으면 "정산이 봉 경계와 겹쳐서 이벤트 좌표가 0개"와
    "펀딩 파서가 한 행도 못 읽어서 0개"가 같은 성적표로 보인다(조용한 축소 = 거짓 정상).
    두 축의 성격이 다르므로 따로 센다: ``planned_*`` 는 런 시작 전에 정해지는 정적 좌표
    (run identity 의 ``ticks``)이고, ``deadline`` 은 **그 런의 살아있는 상태**가 만든 동적
    좌표(쿨오프 종료·인텐트/시나리오 TTL)다.
    """

    #: 봉 마감 좌표(교집합 축, warmup·max_ticks 적용 후).
    planned_bars: int
    #: 데이터셋이 기록한 실제 ``fundingTime`` 에서 온 좌표 중 이 창에 든 것.
    planned_funding: int
    #: KST 자정 좌표 중 이 창에 든 것.
    planned_midnight: int
    #: 위 셋의 합집합 = 런 시작 전에 확정된 좌표 수(= ``_run_id`` 의 ``ticks``).
    planned_total: int
    #: 런 중 살아있는 상태가 요구한 만료 좌표 수(쿨오프 종료·TTL). 정적 격자가 아니다.
    deadline: int
    #: 실제로 실행된 틱 수 = ``planned_total + deadline``.
    ticks: int
    #: 이 런의 쿼터 경계 쿨오프(초) — 라이브와 같은 값이어야 판정이 같다.
    quarter_cooloff_seconds: float
    #: Tape runs use this exogenous grid in BOTH experiment arms, independent of orders.
    planned_passive: int = 0
    passive_grid_seconds: float = 0.0

    def as_document(self) -> Dict[str, object]:
        return dict(sorted(asdict(self).items()))


#: 이 런이 무엇을 위해 돌았는가 (S05 — 연구 재생 / 승격 평가 분리). 두 용도는 같은 코드로 같은
#: 창을 돌지만 **규율이 다르다**: 연구 재생은 몇 번이든 다시 돌려도 되고(계보 원장을 건드리지
#: 않는다), 승격 평가는 캠페인의 최종 holdout 을 1회 열고 그 캠페인을 봉인한다. 성적표가 자기
#: 용도를 말하지 않으면 연구용으로 수십 번 돌린 창의 성적이 나중에 "홀드아웃 성적"으로 읽힌다.
EVALUATION_MODE_RESEARCH = "research_replay"
EVALUATION_MODE_PROMOTION = "promotion_evaluation"


@dataclass(frozen=True)
class ReplayReview:
    """이 런의 09 복기 계약 — 성숙 지평과 평가 용도.

    지평을 싣는 이유: excursion 이 0 행인 성적표를 보고 "이 전략은 되돌림이 없었다"와 "창이
    지평보다 짧아 아직 복기되지 않았다"를 구분할 수 있어야 한다(리포트 census 의 ``pending``
    과 짝). 성숙 지평은 런 파라미터이므로 성적표가 그 값을 인용한다.
    """

    #: 복기 성숙 조건 ① — 청산 후 이만큼의 마크 봉이 쌓이면 성숙.
    markout_horizon_bars: int
    #: 복기 성숙 조건 ② — 청산 후 이 초가 지나면(마크가 부족해도) 있는 것으로 성숙 판정.
    markout_wait_deadline_seconds: float
    #: :data:`EVALUATION_MODE_RESEARCH` 또는 :data:`EVALUATION_MODE_PROMOTION`.
    evaluation_mode: str
    #: 승격 평가일 때 이 런이 홀드아웃을 연 캠페인 (연구 재생이면 빈 문자열).
    campaign_id: str = ""

    def as_document(self) -> Dict[str, object]:
        return dict(sorted(asdict(self).items()))


@dataclass(frozen=True)
class ReplayReport:
    """한 리플레이 런의 성적표 — 벽시계 필드 0(같은 입력 = byte-동일 JSON)."""

    run_id: str
    #: 이 런이 재생한 **유니버스**의 이름 — 단일 데이터셋이면 그 ``dataset_id`` 그대로다
    #: (기존 소비자·배치 파일명 호환), 여럿이면 ``BTCUSDT+ETHUSDT_<digest12>``.
    universe_id: str
    #: (dataset_id, digest) 정렬 목록의 digest. 데이터셋 하나의 manifest digest 를 대체한다 —
    #: 유니버스의 어느 데이터셋이 바뀌어도 다른 런이 된다(재현성 축).
    universe_digest: str
    #: 이 런을 먹인 데이터셋 전량(정체 인용 의무 — 성적표만 보고 출처를 답할 수 있어야 한다).
    datasets: Tuple[DatasetRef, ...]
    #: 거래소 규칙 스냅샷의 바이트를 공급한 데이터셋 id (없으면 빈 문자열 = 폴백 편향 런).
    exchange_info_source: str
    symbols: Tuple[str, ...]
    window_start: datetime
    window_end: datetime
    step_interval: str
    config_digest: str
    runtime_source_digest: str
    funnel: ReplayFunnel
    economics: ReplayEconomics
    fidelity: ReplayFidelity
    time_axis: ReplayTimeAxis
    review: ReplayReview
    bundle_id: str = ""
    bundle_digest: str = ""
    #: 번들이 이 런에 **실제로 무엇을 했는지** — 라벨이 아니라 적용된 축의 목록이다
    #: (:data:`BUNDLE_EFFECT_NONE` / ``strategy_filter`` / ``strategy_filter+parameters`` /
    #: ``strategy_filter+parameters+playbook`` …). 매뉴얼에 스텝이 없으면 관리 축은 아무것도
    #: 바꾸지 않으므로 그 축은 적히지 않는다 — 성적표가 "반영된 척"하지 않는다는
    #: 계약(§3-O②)이 이 필드의 존재 이유다.
    bundle_effect: str = "none"
    #: 이 런의 무기에 **실제로 얹힌** 파라미터 값. digest 만으로는 무엇을 바꿨는지 알 수 없으므로
    #: (같은 성적표를 나중에 다시 읽을 때 대조할 대상이 없다) 적용값 전량을 그대로 싣는다.
    bundle_parameter_overrides: Mapping[str, float] = field(default_factory=dict)
    #: 이 런의 무기에 **강제된** 로스터 상태(빈 문자열 = 강제 없음 = 무기 선언 그대로).
    #: 관측 전용(PASSIVE_OBSERVE) 무기를 ``active`` 로 강제해 얻은 성적표는 **가정 성적표**다 —
    #: 라이브 로스터라면 그 트레이드는 존재하지 않았다. 라벨 없이 나가면 그 사실이 사라지므로
    #: (``bundle.effect`` 의 ``forced_state`` 와 함께) 두 자리에서 말한다.
    bundle_force_state: str = ""
    #: 이 런의 08 관리 권한 (런 파라미터 — 기본 :data:`DEFAULT_REPLAY_MANAGE_MODE`).
    #: 성적표만 보고 "격자가 함께 채점됐는가"를
    #: 답할 수 있어야 한다 — 라벨 없는 성적표는 A4-a 의 실패(격자+매뉴얼 혼합 채점)를 반복한다.
    manage_mode: str = DEFAULT_REPLAY_MANAGE_MODE.value
    #: 모드의 자기 한계 선언 — 무엇이 집행되지 않았고 억제 카운트가 무엇을/무엇만 세는지
    #: (:func:`manage_mode_note_for`). 성적표만 읽는 소비자가 카운트를 전수로 오독하지 않게 한다.
    manage_mode_note: str = LATTICE_MANAGE_MODE_NOTE
    report_version: int = REPORT_VERSION

    def as_document(self) -> Dict[str, object]:
        return {
            "report_version": self.report_version,
            "run_id": self.run_id,
            "dataset": {
                # 키 이름은 유지하고 값만 유니버스 좌표로 승격한다(단일 데이터셋 런에서는
                # 종전과 **같은 dataset_id** 다) — 성적표를 읽는 기존 소비자를 죽이지 않으면서
                # 여러 데이터셋을 정직하게 싣는다. 데이터셋별 정체는 ``datasets`` 가 전량 싣는다.
                "dataset_id": self.universe_id,
                "digest": self.universe_digest,
                "datasets": [ref.as_document() for ref in self.datasets],
                "exchange_info_source": self.exchange_info_source,
                "symbols": list(self.symbols),
                "window_start": self.window_start.isoformat(),
                "window_end": self.window_end.isoformat(),
                "step_interval": self.step_interval,
            },
            "bundle": {
                "bundle_id": self.bundle_id,
                "digest": self.bundle_digest,
                "effect": self.bundle_effect,
                "parameter_overrides": dict(
                    sorted(self.bundle_parameter_overrides.items())
                ),
                "force_state": self.bundle_force_state,
            },
            "config_digest": self.config_digest,
            "runtime_source_digest": self.runtime_source_digest,
            "manage_mode": self.manage_mode,
            "manage_mode_note": self.manage_mode_note,
            "funnel": self.funnel.as_document(),
            "economics": self.economics.as_document(),
            "fidelity": self.fidelity.as_document(),
            "time_axis": self.time_axis.as_document(),
            "review": self.review.as_document(),
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.as_document(), sort_keys=True, indent=indent)


# ── 진입점 ────────────────────────────────────────────────────────────────────────
def validate_replay_dates(
    start_date: Optional[str],
    end_date: Optional[str],
    *,
    dataset_start: str,
    dataset_end: str,
) -> Tuple[str, str]:
    """Resolve inclusive UTC candle-close dates; None alone means dataset extent.

    Strict YYYY-MM-DD, real calendar dates, and containment are required. This
    pure boundary validator is shared with the Desk before it starts a worker.
    Actual shared bars are checked again by run_replay, before creating a store.
    """
    def parse(value: str, name: str) -> date:
        try:
            if not isinstance(value, str) or len(value) != 10:
                raise ValueError
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                raise ValueError
            return parsed
        except ValueError as exc:
            raise ReplayRefused(f"{name} must be a valid YYYY-MM-DD UTC date") from exc

    first = parse(dataset_start, "dataset_start")
    last = parse(dataset_end, "dataset_end")
    start = first if start_date is None else parse(start_date, "start_date")
    end = last if end_date is None else parse(end_date, "end_date")
    if first > last:
        raise ReplayRefused("datasets have no common UTC date window")
    if start > end:
        raise ReplayRefused("start_date must not be after end_date")
    if not first <= start <= end <= last:
        raise ReplayRefused(
            f"replay dates must be within dataset UTC dates {first} through {last}"
        )
    return start.isoformat(), end.isoformat()


def run_replay(
    dataset_dirs: str | Path | Sequence[str | Path],
    *,
    config: Optional[RuntimeConfig] = None,
    bundle: Optional[StrategyBundle] = None,
    runs_root: str | Path = DEFAULT_RUNS_ROOT,
    step_interval: str = DEFAULT_STEP_INTERVAL,
    mark_price_interval: str = DEFAULT_MARK_PRICE_INTERVAL,
    book_model: Optional[ModeledBook] = DEFAULT_BOOK_MODEL,
    warmup_ticks: int = 0,
    max_ticks: Optional[int] = None,
    manage_mode: ManageMode = DEFAULT_REPLAY_MANAGE_MODE,
    markout_horizon_bars: int = DEFAULT_MARKOUT_HORIZON_BARS,
    markout_wait_deadline_seconds: float = DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS,
    trial_ledger: Optional[object] = None,
    campaign_id: str = "",
    holdout_reason: str = "",
    final_holdout: bool = False,
    allocation_policy: Optional[object] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> ReplayReport:
    """데이터셋 창을 종단 재생하고 :class:`ReplayReport` 를 돌려준다.

    ``dataset_dirs`` = 데이터셋 디렉터리 하나 또는 **여럿**(S04). 여럿을 주면 그 심볼들이
    하나의 가상시계·runtime·평가자산·reservation·kill authority 위에서 함께 재생된다 —
    심볼별 독립 계좌를 사후 합산하는 것이 아니라, 같은 순간에 같은 예산을 다투는 그 경로다.
    전진 좌표는 심볼별 봉 close_time 의 **교집합**(창 = ``max(start)`` ~ ``min(end)``)에
    봉 사이의 펀딩 정산·KST 자정을 얹은 것이고, 없는 심볼·없는 봉은 다른 값으로 채우지 않는다
    (``replay/universe.py``).

    ``config`` 미지정 = 유니버스의 심볼 전량을 도는 SHADOW 기본 config. 어느 쪽이든 심볼 열은
    **정렬 정규화**된다 — 열거 순서가 ``config.digest``·스캔 순서·run identity 를 바꾸면 같은
    유니버스의 두 런이 다른 성적표를 낸다.

    ``book_model`` = 호가 모델(기본 :data:`DEFAULT_BOOK_MODEL`). ``None`` 이면 호가가 부재한
    런이 되고 진입 레인은 체결하지 못한다 — 어느 쪽이든 리포트 ``fidelity`` 가 그 사실을 싣는다.

    창 절단 두 손잡이는 **판정 로직이 아니라 좌표**다:

    * ``warmup_ticks`` — 앞 N 개 봉 경계를 **틱으로 돌지 않는다**. 그 구간의 봉은 transport 를
      통해 여전히 히스토리로 노출되므로(과거를 지우는 것이 아니다), 무기·레짐 분류기가 요구하는
      창(1h 264봉 = 11일 — observe/capture.py:88)을 채운 뒤부터 판정을 시작할 수 있다.
      그렇게 하지 않으면 런의 앞부분은 "요구 창 미달"이 확정된 스캔을 반복할 뿐이다.
    * ``max_ticks`` — warmup 이후 앞 N 개만 도는 스모크용 절단.
    * ``start_date`` / ``end_date`` — optional YYYY-MM-DD UTC **봉 마감 날짜**.
      양 끝 날짜를 포함한다: closeTime >= 시작일 00:00 UTC, closeTime < 종료일
      다음 날 00:00 UTC. 마지막 봉의 판정 시각은 closeTime+1ms(다음 날 자정)다.
      날짜 절단 → warmup_ticks → max_ticks 순서이며, 기존 과거 봉은 PIT 지표
      계산에 그대로 남는다. 생략한 끝은 공통 데이터셋 범위, 빈 문자열은 오류다.

    **관리 권한은 런 파라미터다** (``manage_mode`` — 기본 :data:`DEFAULT_REPLAY_MANAGE_MODE` =
    LATTICE, 대표님 (b) 2026-09-03): 기본 런은 라이브 런타임과 동일한 08 격자 전권으로 채점된다
    ("지금 돌고 있는 봇 그대로"). ``ManageMode.PLAYBOOK_ONLY`` 를 주면 구 §1-B 채점 — 시나리오
    선언 좌표(보호 SL·도면 TP·무효화)와 번들 매뉴얼의 선언 스텝만이 지배하고, 격자 재량 액션은
    집행되지 않고 09 원장에 ``manual_only_suppressed:<action>`` 사유로 기록된다. 성적표의
    ``manage_mode``/``manage_mode_note`` 가 실제 권한을 싣고, run_id 가 mode 를 물므로 두 모드의
    store 는 섞이지 않는다.

    ``bundle`` = 실행 단위(전략+시나리오+관리매뉴얼). 주면 그 전략 **하나만** 조립하고, 선언한
    ``parameter_overrides`` 를 그 무기의 SPEC 파라미터에 얹고, 매뉴얼을 08 레인에 주입한다
    (리포트 ``bundle.effect`` 가 적용된 축을, ``bundle.parameter_overrides`` 가 적용값을 싣는다).

    ``markout_horizon_bars`` / ``markout_wait_deadline_seconds`` = 09 청산 복기의 **성숙 지평**
    (기본 = 라이브 선언값 240 봉 / 7200s). 리플레이 창이 그보다 짧으면 종결 포지션이 끝내
    복기되지 않아 excursion 이 **한 행도 없는** 런이 되므로(그 상태는 리포트 census 의
    ``pending`` 이 말한다), 짧은 하니스 창은 이 값을 줄여 창 안에서 성숙에 도달시킨다. 두 값은
    ``run_id`` 에 들어가므로 다른 지평의 성적표는 자동으로 **다른 런**이다(같은 store 를 다투지
    않는다) — 지평이 다르면 채점한 질문 자체가 다르기 때문이다.

    ``allocation_policy`` = **정책축 A/B seam** (S07). ``None`` = 라이브 공동 배분(정책 B). 정책
    객체를 주면 그 객체가 04 게이트의 배분 판정을 통째로 소유한다 — 판정 안의 플래그가 아니라
    **런타임 치환**이므로, 두 정책의 성적표는 같은 유니버스·창·공유 자본 위에서 나온 서로 다른
    런이다. 비교 기준 정책 A(구 3심볼 선별 + 고정 2R/2R/3R)는
    ``risk.joint_allocation.LegacyMembershipPolicy`` 이며 라이브 조립은 그것을 절대 만들지 않는다
    (``DESIGN_V2_REBUILD.md:156`` "옛 값은 비교 기준 정책으로만 보존"). 정책은 ``run_id`` 에
    들어가므로 두 정책의 store 는 섞이지 않는다.

    ``trial_ledger``/``campaign_id``/``holdout_reason``/``final_holdout`` = 연구 계보 결속(S05).
    원장을 주면 **데이터를 로드하기 전에** 이 런의 정체(데이터 내용 정체 + config digest +
    런타임 소스 digest + 번들 + 정규화한 UTC 날짜 창)가 trial 로 기록된다 — 그 자체는 몇 번이든 일어난다(스윕의 19
    런 = 19 trial, 다중 시험 보정의 분모).

    ``final_holdout=True`` 인 런만 **최종 홀드아웃을 연다**: 데이터 정체당 1 회이고, 그 뒤 그
    캠페인은 봉인된다(추가 trial 거부). 재시작·캠페인 id 변경·holdout id 변경·dataset_id
    변경으로 "이미 본 구간"이 미사용으로 돌아가지 않는다 — 봉인 키가 이름이 아니라 데이터
    내용이기 때문이다. 원장을 준 연구 재생(``final_holdout=False``)은 홀드아웃을 열지 않으므로
    봉인과 무관하고, ``review.evaluation_mode`` 는 그 사실대로 ``research_replay`` 다.

    리포트의 ``window_start``/``window_end`` 가 실제로 돈 구간을 말한다.
    """
    if start_date is not None or end_date is not None:
        # Reject malformed input before loading archives or recording a trial.
        validate_replay_dates(start_date, end_date,
                              dataset_start="0001-01-01", dataset_end="9999-12-31")
    _refuse_invalid_parameter_overrides(bundle)
    if not isinstance(manage_mode, ManageMode):
        raise ReplayMisconfigured("manage_mode must be a ManageMode")
    if markout_horizon_bars <= 0:
        raise ReplayMisconfigured("markout_horizon_bars must be > 0")
    if (
        not math.isfinite(markout_wait_deadline_seconds)
        or markout_wait_deadline_seconds <= 0
    ):
        raise ReplayMisconfigured("markout_wait_deadline_seconds must be finite and > 0")
    # 데이터셋 로드가 길어져도 run identity 는 호출 시점의 dirty source tree 를 가리킨다.
    runtime_source_digest = runtime_source_content_digest()
    # 심볼 열은 manifest 만으로 정해진다 — 유니버스 로드는 같은 심볼 집합을 정렬해 돌려주므로
    # (``ReplayUniverse.symbols``) 기본 config 는 종전과 **같은 값**이고, 이 순서를 앞당기는
    # 이유는 계보 게이트가 로드 **전에** config digest 를 필요로 하기 때문이다.
    directories = dataset_directories(dataset_dirs)
    # Dates are metadata: validate the common manifest extent BEFORE committing a
    # trial/holdout, without opening archive series. Reuse the manifest schema's
    # integrity checks; omitted bounds and explicit full bounds normalize equally.
    manifests = tuple(DatasetManifest.read(path / MANIFEST_FILENAME) for path in directories)
    selected_start, selected_end = validate_replay_dates(
        start_date, end_date,
        dataset_start=max(manifest.start_date for manifest in manifests).isoformat(),
        dataset_end=min(manifest.end_date for manifest in manifests).isoformat(),
    )
    refs = manifest_refs(directories)
    config = _normalized_symbol_order(
        config
        or RuntimeConfig(
            mode=RuntimeMode.SHADOW, symbols=tuple(sorted({ref.symbol for ref in refs}))
        )
    )
    # 계보 게이트는 **로드 앞**이다 (S05): 봉인된 캠페인이 데이터를 한 바이트라도 읽은 뒤
    # 거절되면 그 열람은 이미 일어난 것이고, "홀드아웃 1회" 규율은 열람 자체를 막는 규율이다.
    # 결속 키는 이 런의 정체 셋 — 유니버스 digest(별칭·경로가 아니라 **내용**), config digest,
    # 런타임 소스 digest. manifest 만 읽어 유니버스 digest 를 얻으므로(``manifest_refs``,
    # 배치와 같은 SSOT) 시리즈 바이트는 게이트 통과 전에는 열리지 않는다.
    _bind_trial_lineage(
        trial_ledger,
        campaign_id=campaign_id,
        holdout_reason=holdout_reason,
        refs=refs,
        config_digest=config.digest,
        runtime_source_digest=runtime_source_digest,
        start_date=selected_start,
        end_date=selected_end,
        bundle=bundle,
        final_holdout=final_holdout,
    )
    universe = load_universe(directories)
    for loaded in universe.datasets:
        _refuse_incomplete_dataset(loaded)

    _refuse_uncovered_symbols(config, universe)
    intervals = universe.intervals
    if step_interval not in intervals:
        raise ReplayRefused(
            f"step interval {step_interval} is not in the intervals every dataset carries "
            f"{list(intervals)}"
        )
    if mark_price_interval not in intervals:
        raise ReplayRefused(
            f"mark-price interval {mark_price_interval} is not in the intervals every "
            f"dataset carries {list(intervals)}"
        )

    bars = universe.bar_close_times(step_interval)
    if not bars:
        raise ReplayRefused(f"dataset carries no {step_interval} bars to replay")
    start_ms = int(datetime.fromisoformat(selected_start).replace(
        tzinfo=timezone.utc).timestamp()) * 1000
    # Adding milliseconds (not a calendar day) also handles 9999-12-31.
    end_ms = int(datetime.fromisoformat(selected_end).replace(
        tzinfo=timezone.utc).timestamp()) * 1000 + 86_400_000
    bars = tuple(boundary for boundary in bars if start_ms <= boundary < end_ms)
    if not bars:
        raise ReplayRefused("selected UTC dates contain no shared bars to replay")
    if warmup_ticks < 0:
        raise ReplayRefused("warmup_ticks must be >= 0")
    if warmup_ticks:
        bars = bars[warmup_ticks:]
        if not bars:
            raise ReplayRefused(
                f"warmup_ticks={warmup_ticks} consumes every {step_interval} bar in the dataset"
            )
    # 이벤트축 (S04): 봉 경계만 밟으면 봉 *사이*의 펀딩 정산과 KST 자정이 관측 없이 지나간다.
    # warmup 은 **봉 축**에서만 세고(요구 창을 채우는 좌표는 봉이다), 그 뒤 재생 창 안의 이벤트
    # 좌표를 합집합으로 얹는다. 좌표 규약이 같으므로(instant-1ms) 경계와 정확히 겹치는 이벤트는
    # 여기서 그대로 흡수된다. 실측(2026-09-08, ETHUSDT 2026-08-25~31): 아카이브의 실제
    # ``fundingTime`` 은 00/08/16 UTC 에서 1~26ms 흔들리므로 5m 스텝에서도 정산 시각은 봉 경계와
    # 다르고, 7일 창에 좌표 10개가 는다(= 정산이 그 순간에 관측된다). KST 자정은 5m/15m/1h 격자
    # 위지만 4h 격자(00/04/08/12/16/20 UTC) 밖이라 4h 런에서 하루 한 좌표가 늘어난다.
    event_axis = universe.event_boundaries(start_ms=bars[0], end_ms=bars[-1])
    tape_symbols = frozenset(
        loaded.manifest.symbol for loaded in universe.datasets
        if any(key.series == "aggTrades" for key in loaded.planned_series)
    )
    captured_depth_symbols = tuple(sorted(
        loaded.manifest.symbol for loaded in universe.datasets
        if any(key.series == "capturedDepth" for key in loaded.planned_series)
    ))
    passive_grid_seconds = 0.0
    passive_coordinates = ()
    if tape_symbols:
        passive_grid_seconds = min(
            float(config.numeric_tuning.get(APP_ENTRY_INTERVAL_KEY, DEFAULT_ENTRY_INTERVAL_SECONDS)),
            float(config.numeric_tuning.get(EXECUTION_PASSIVE_POLL_INTERVAL_KEY,
                                            DEFAULT_PASSIVE_TAPE_INTERVAL_SECONDS)),
        )
        if not math.isfinite(passive_grid_seconds) or passive_grid_seconds <= 0:
            raise ReplayRefused("passive replay cadence must be finite and positive")
        grid_ms = max(1, math.ceil(passive_grid_seconds * 1000))
        grid_stop = bars[-1] + 1
        if max_ticks is not None and max_ticks > 0:
            grid_stop = min(grid_stop, bars[0] + grid_ms * max_ticks)
        passive_coordinates = range(bars[0], grid_stop, grid_ms)
    boundaries = tuple(sorted(set(bars) | set(event_axis.coordinates) | set(passive_coordinates)))
    if max_ticks is not None:
        if max_ticks < 1:
            raise ReplayRefused("max_ticks must be >= 1")
        boundaries = boundaries[:max_ticks]
    # 절단 뒤의 창 안에 실제로 든 좌표만 센다(잘린 좌표는 이 런에 없다).
    planned = frozenset(boundaries)
    funding_coordinates = frozenset(event_axis.funding) & planned
    midnight_coordinates = frozenset(event_axis.midnight) & planned
    passive_planned = frozenset(passive_coordinates) & planned
    # 시간 동작 계약 (2026-09-08 검수 S1 #1): 리플레이는 **라이브와 같은 쿨오프**를 쓴다. 구판은
    # 조립에서 0.0 을 주입해 게이트를 껐고, 그래서 경계 +5ms 의 같은 후보가 라이브에서는 DEFER,
    # 리플레이에서는 INTENT 였다(= 다른 시스템을 채점). 해석 규칙은 라이브 조립과 같다
    # (``app/bootstrap`` — 다이얼이 없으면 소비자 기본값).
    cooloff_seconds = float(
        config.numeric_tuning.get(
            ENTRY_QUARTER_COOLOFF_SECONDS_KEY, QUARTER_COOLOFF_SECONDS
        )
    )

    run_id = _run_id(
        universe_digest=universe.universe_digest,
        exchange_info_source=universe.exchange_info_source,
        config_digest=config.digest,
        bundle=bundle,
        step_interval=step_interval,
        warmup_ticks=warmup_ticks,
        tick_count=len(boundaries),
        book_model=book_model,
        mark_price_interval=mark_price_interval,
        runtime_source_digest=runtime_source_digest,
        manage_mode=manage_mode,
        markout_horizon_bars=markout_horizon_bars,
        markout_wait_deadline_seconds=markout_wait_deadline_seconds,
        allocation_policy_id=_allocation_policy_id(allocation_policy),
        window_start_ms=boundaries[0],
        window_end_ms=boundaries[-1],
    )
    base_path = Path(runs_root) / run_id
    if base_path.exists() and any(base_path.iterdir()):
        raise ReplayStoreExists(base_path)

    # 첫 틱 시각 = 첫 step 봉이 닫힌 그 다음 ms. 시계는 그 지점에서 시작해 앞으로만 간다.
    start = _instant(boundaries[0])
    # Captures can predate the replay window. Epoch-based virtual monotonic coordinates
    # retain their true age without clamping a negative receipt to a fresh origin.
    clock = VirtualClock(start, monotonic_origin_seconds=(
        start.timestamp() if captured_depth_symbols else 0.0
    ))
    transport = _ObservedHistoricalTransport(
        clock=clock,
        # 심볼 → 데이터셋 라우팅은 유니버스가 소유한다(transport 무수정 — 이 자리는 이미
        # callable provider 를 받는다, ``transport._as_provider``).
        dataset=universe.provider,
        mark_price_interval=mark_price_interval,
        book_model=book_model,
        # 규칙 스냅샷을 실은 데이터셋이면 조립의 exchangeInfo 읽기가 그것을 받는다 —
        # 없으면 조립은 예전처럼 실측 폴백(최소치 상향 편향)으로 내려가고 fidelity 가 말한다.
        # 스냅샷 바이트는 그 데이터셋의 manifest digest 안에 있고 run_id 가 유니버스 digest +
        # **선택된 출처**를 함께 먹으므로, 스냅샷을 붙이거나 출처가 바뀐 런은 자동으로
        # **다른 run_id** 다(재현성 축 유지). 유니버스는 한 데이터셋의 바이트만 서빙한다
        # (병합 금지 — 선택 규칙과 근거는 ``replay/universe._resolve_exchange_info``).
        exchange_info=universe.exchange_info,
        captured_depth_symbols=captured_depth_symbols,
    )
    if not isinstance(transport, HistoricalTransport):  # 게이트② (구조적 오배선 차단)
        raise ReplayRefused("replay requires a HistoricalTransport (live transport refused)")
    notifier = TelegramNotifier(token=None, chat_id=None)
    if notifier.configured:  # 게이트① (assert 문 금지 — -O 로 사라지면 게이트가 아니다)
        raise ReplayRefused("replay refuses a CONFIGURED notifier (it would alert 대표님)")

    # 쿨오프 seam 은 조립에서 제거됐다(2026-09-08): 구판은 여기서 ``quarter_cooloff_seconds=0.0``
    # 을 주입해 "봉마감+1ms = 매 틱이 쿼터 경계 위" 문제를 게이트를 끄는 것으로 풀었지만, 그것은
    # 라이브와 **다른 판정 시각**을 채점하는 것이었다. 이제 쿨오프는 라이브 그대로 켜져 있고,
    # 대신 **쿨오프가 끝나는 순간이 전진 좌표가 된다**(``_deadline_coordinates``) — 지연된 진입이
    # 사라지지 않고 라이브처럼 창 밖에서 체결된다.
    runtime = build_runtime(
        config,
        base_path=base_path,
        transport=transport,
        clock=clock,
        notifier=notifier,
        # 번들 = 실행 단위 (R1-6). 전략은 **조립에서** 걸린다: 무기 하나만 조립해야 그 번들의
        # 성적표가 그 전략의 것이다(19 무기를 다 조립하고 사후 필터링하면 다른 무기의 시나리오가
        # 같은 심볼·포지션 슬롯을 먹은 결과를 이 번들에 귀속시키게 된다). 파라미터 변주도 같은
        # 조립에서 그 무기의 SPEC 에 얹힌다(A3-b — 다른 주입 경로 없음). 관리매뉴얼은 08 레인에
        # 주입되어 선언 스텝이 틱 플랜을 오버레이한다. 번들이 없으면 셋 다 None = 라이브 조립 그대로.
        strategy_ids=None if bundle is None else (bundle.strategy_id,),
        parameter_overrides=None if bundle is None else bundle.parameter_overrides,
        # 로스터 가정축 (PLAN #25): 관측 전용 무기를 "돈을 걸었다면"으로 채점한다. 여기서도
        # **조립에서만** 걸린다 — 04 는 그 하나의 spec 이 준 ``strategy_state`` 를 그대로 읽고,
        # 리플레이 전용 분기는 어디에도 없다. 번들이 없으면 None = 라이브 로스터 그대로.
        force_state=None if bundle is None else bundle.force_state,
        playbook=None if bundle is None else bundle.playbook,
        # 채점 권한 (A4-b): 이 런의 포지션은 시나리오 선언 좌표 + 선언 매뉴얼만이 지배한다.
        # 격자의 재량 액션은 집행되지 않고 09 원장에 사유와 함께 남는다(무엇을 억제했는지 셀 수 있다).
        manage_mode=manage_mode,
        # authority 연결 재사용 (3라운드 perf, 2026-08-17 실측 5년 15m 600틱): kill 틱이 매 틱
        # authority 를 5.04회 연결·13.24문 실행하느라 13.26ms/틱(드라이브의 ~12~21%)을 썼고,
        # 재사용 후 2.21ms/틱 이 됐다. 비용의 본체는 connect 자체(0.40ms)가 아니라 **새 연결이
        # 매번 runtime.sqlite3 스키마를 다시 파싱**하는 것이다(read() 4.0ms → 0.04ms). 라이브가
        # 연결을 매번 새로 여는 이유는 "스토어 파일이 교체·삭제되면 fail-closed 로 죽는다"는
        # 계약인데(infra/kill.py), 리플레이의 authority 는 **이 프로세스가 방금 만든 런 전용
        # 파일**이고 아무도 그것을 바꾸지 않는다. 판정 코드는 그대로다(같은 클래스 상속,
        # _connect 만 다름) — 조립에서만 갈린다. 30일 풀런 report.json 은 sha256 동일.
        pooled_authority_store=True,
        # 성숙 지평 (S05) — 창 안에서 복기가 성숙하게 하는 런 파라미터. 기본값은 라이브 선언값
        # 그대로이므로 기존 런의 거동은 바뀌지 않는다.
        markout_horizon_bars=markout_horizon_bars,
        markout_wait_deadline_seconds=markout_wait_deadline_seconds,
        # S07 정책축: 배분 정책을 조립에서 갈아끼운다(번들과 같은 수법 — 리플레이 전용 분기 0).
        allocation_policy=allocation_policy,
    )
    window_end = _instant(boundaries[-1])
    logger.info(
        "replay run %s: %d planned coordinate(s) over %s..%s (%s bars + %d funding + %d KST "
        "midnight; cooloff %.1fs, universe=%s, symbols=%s)",
        run_id,
        len(boundaries),
        start.isoformat(),
        window_end.isoformat(),
        step_interval,
        len(funding_coordinates),
        len(midnight_coordinates),
        cooloff_seconds,
        universe.universe_id,
        ",".join(config.symbols),
    )
    try:
        deadline_ticks = asyncio.run(
            _drive(
                runtime,
                clock=clock,
                transport=transport,
                boundaries=boundaries,
                cooloff_seconds=cooloff_seconds,
                passive_tape_enabled=bool(tape_symbols),
            )
        )
        _refuse_misconfigured_run(runtime, base_path=base_path)
        report = _build_report(
            runtime,
            universe=universe,
            transport=transport,
            run_id=run_id,
            config=config,
            bundle=bundle,
            runtime_source_digest=runtime_source_digest,
            step_interval=step_interval,
            window_start=start,
            window_end=window_end,
            ticks=len(boundaries) + deadline_ticks,
            manage_mode=manage_mode,
            review=ReplayReview(
                markout_horizon_bars=markout_horizon_bars,
                markout_wait_deadline_seconds=markout_wait_deadline_seconds,
                # 승격 평가 = **홀드아웃을 연** 런이다. 원장에 계보만 기록한 런은 여전히
                # 연구 재생이다(봉인을 쓰지 않았으므로) — 라벨이 그 사실대로 말한다.
                evaluation_mode=(
                    EVALUATION_MODE_PROMOTION
                    if final_holdout
                    else EVALUATION_MODE_RESEARCH
                ),
                campaign_id="" if trial_ledger is None else campaign_id.strip(),
            ),
            time_axis=ReplayTimeAxis(
                planned_bars=len(frozenset(bars) & planned),
                planned_funding=len(funding_coordinates),
                planned_midnight=len(midnight_coordinates),
                planned_total=len(boundaries),
                deadline=deadline_ticks,
                ticks=len(boundaries) + deadline_ticks,
                quarter_cooloff_seconds=cooloff_seconds,
                planned_passive=len(passive_planned),
                passive_grid_seconds=passive_grid_seconds,
            ),
        )
        # 성적표를 런 store 옆에 남긴다: 리포트가 호출자의 메모리에만 있으면 그 런의 결과는
        # 프로세스가 끝나는 순간 사라진다(다음 슬라이스의 소비자 = 데스크 백테스트 화면).
        # 내용에 벽시계가 없으므로 이 파일도 재현성 계약 안에 있다.
        (base_path / REPORT_FILENAME).write_text(report.to_json() + "\n", encoding="utf-8")
    finally:
        # 런의 sqlite 핸들을 런과 함께 반납한다 (스토어당 스레드별 1개, infra/sqlite_conn).
        # 배치는 한 프로세스에서 런을 연달아 조립하므로, 여기서 닫지 않으면 끝난 런의 핸들이
        # 그 run 디렉터리를 잡은 채(Windows) 다음 런들과 함께 쌓인다.
        runtime.close()
    return report


async def _drive(
    runtime: AssembledRuntime,
    *,
    clock: VirtualClock,
    transport: _ObservedHistoricalTransport,
    boundaries: Sequence[int],
    cooloff_seconds: float,
    passive_tape_enabled: bool = False,
) -> int:
    """boot → (좌표마다 레인 순서대로 한 바퀴) → 정리. 돌려주는 값 = **동적** 좌표 수.

    좌표는 두 종류가 섞여 흐른다:

    * **계획 좌표**(``boundaries``) — 봉 마감 ∪ 정산 ∪ KST 자정. 런 시작 전에 확정되고
      run identity 의 ``ticks`` 가 이 개수다.
    * **마감 좌표**(동적) — *그 런의 살아있는 상태*가 가진 만료 시각(쿼터 쿨오프 종료·인텐트
      TTL·시나리오 TTL). 정적 격자를 깔지 않는 이유: 만료는 상태가 있을 때만 존재하고,
      없는 상태의 만료를 미리 밟으면 좌표가 창 길이만큼 폭발한다(``_deadline_coordinates``).
      계획 창을 넘지 않고(마지막 계획 좌표 이하), 같은 좌표는 한 번만 실행된다.

    **레인 순서**(2026-09-08 검수 2차 — 같은 시각의 정산/진입 우선순위):

    좌표 종류와 무관하게 ``_LIVE_LANE_ORDER`` 하나다
    (``scan→watch→entry→exit→manage→exit_review→kill``). 같은 날 1차 교정은 정산 좌표에서만
    entry 를 맨 뒤로 돌렸으나, 그것은 리플레이를 라이브보다 **엄격**하게 만드는 과교정이었다:
    라이브의 레인들은 독립 5s 루프라 같은 순간에 ``entry→manage`` 가 실제로 가능하고, 실제
    06 엔진 반례에서 그 순서는 승인·정산-우선 순서는 거절(``below_venue_minimum``)이었다.
    리플레이의 기본 채점 권한은 LATTICE = 라이브 거울이므로 라이브에서 나올 수 있는 판정을
    리플레이만 막지 않는다. 남는 한계(정직): 라이브 순서 자체가 독립 루프라 비결정적이며,
    리플레이는 그중 **라이브에서 가능한 한 순서**를 결정론적으로 고정한다.

    kill 틱 미러 (T5 투어 codex S1 #10 봉합, 2026-08-05): 종전엔 kill 틱을 생략하고 "authority 는
    리스크 게이트가 읽는다"로 갈음했지만, **래치를 채우는 평가 자체가 없으면** daily_loss 제동이
    백테스트에 부재해 라이브라면 정지했을 손실 구간에서도 계속 거래했다(낙관 편향). 이제 라이브
    워커 순서 그대로 manage 뒤에 kill 틱을 돌린다 — 재무 축(daily_loss·rate)이 가상 시계 위에서
    라이브와 동일하게 트립/해제(KST 자정)된다. 운영 축 오발은 구조적으로 없음: 마크는 같은 봉
    경계의 관측이라 신선하고(순단 없음), notifier 는 inert 조립 가드가 보장, 콜드 레지스트리
    창은 같은 경계의 scan 이 먼저 채운다. 보정 루프의 재현은 여전히 후속 슬라이스 몫이다.
    """
    lease = await runtime.boot.acquire_singleton()
    deadline_ticks = 0
    try:
        await runtime.boot.open_store()
        await runtime.boot.set_weapon_ids(runtime.weapons.weapon_ids)
        report = await runtime.boot.reconcile()
        runtime.ticks.set_boot_ready(report.ready_for_new_entries)

        ticks = runtime.ticks
        lanes = {
            "scan": ticks.scan_tick,
            "watch": ticks.watch_tick,
            "entry": ticks.entry_tick,
            "exit": ticks.exit_tick,
            "manage": ticks.manage_tick,
            # 청산 복기 레인 (PLAN #25). 이 레인이 유일한 excursion(MFE/MAE/give-back/
            # time-to-peak) 생산자이므로(``learn/excursion_stats``), 이것을 돌리지 않는 리플레이는
            # 실현 net-R 만 있고 "얼마까지 갔다가 얼마를 반납했나"는 **한 행도 없는** 런이었다.
            # 라이브에서는 별도 저주기 루프(``app/worker_group`` exit_review)가 돌리지만, 리플레이의
            # 시간은 좌표로만 흐르므로 여기서 매 좌표에 돌린다 — 판정은 같다(성숙 시점은 가상
            # 시계로 결정론적이고, 복기는 record-only·position 당 1회 봉인이라 더 자주 불러도
            # 결과가 바뀌지 않는다). 순서가 manage 뒤인 이유: 같은 좌표에서 방금 닫힌 포지션까지
            # 후보에 든다.
            "exit_review": ticks.exit_review_tick,
            "kill": ticks.kill_tick,
        }
        last_planned = boundaries[-1]
        pending = list(boundaries)
        heapq.heapify(pending)
        scheduled = set(boundaries)
        index = 0
        while pending:
            boundary_ms = heapq.heappop(pending)
            now = _instant(boundary_ms)
            clock.advance_to(now)
            started = time.monotonic()
            for lane in _LIVE_LANE_ORDER:
                # A prior maker's newly known fills are projected by the ordinary entry
                # lane immediately after tape, including its generation protection.
                if lane == "entry" and passive_tape_enabled:
                    await ticks.passive_tape_tick(TickContext(
                        tick_id=f"replay:{index}:passive_tape",
                        started_monotonic=started,
                        deadline_monotonic=started + _TICK_BUDGET_SECONDS,
                    ))
                    clock.advance(_LANE_ADVANCE_SECONDS)
                await lanes[lane](
                    TickContext(
                        tick_id=f"replay:{index}:{lane}",
                        started_monotonic=started,
                        deadline_monotonic=started + _TICK_BUDGET_SECONDS,
                    )
                )
                # 레인이 끝날 때마다 가상 시계를 민다(위 ``_LANE_ADVANCE_SECONDS``). 첫 레인은
                # 좌표 그 자체에서 돌고(PIT 좌표 불변), 뒤 레인들은 자기 고유 순간을 갖는다 —
                # 그래서 틱 시계가 합성 타이브레이크를 만들 일이 없다.
                clock.advance(_LANE_ADVANCE_SECONDS)
            _refuse_dataset_gap(transport, tick_index=index)
            for coordinate in _deadline_coordinates(
                runtime, now=now, cooloff_seconds=cooloff_seconds,
                include_passive=passive_tape_enabled,
            ):
                if boundary_ms < coordinate <= last_planned and coordinate not in scheduled:
                    scheduled.add(coordinate)
                    heapq.heappush(pending, coordinate)
                    deadline_ticks += 1
            index += 1
    finally:
        runtime.ticks.close()
        await runtime.boot.close_store()
        await lease.release()
    return deadline_ticks


def _deadline_coordinates(
    runtime: AssembledRuntime, *, now: datetime, cooloff_seconds: float,
    include_passive: bool = False,
) -> Tuple[int, ...]:
    """지금 살아있는 상태가 가진 만료 시각의 전진 좌표 (없으면 빈 튜플).

    구판의 축은 봉·정산·자정뿐이었다 — 그래서 두 봉 **사이**에서 인텐트가 만료되고 쿨오프가
    끝나는 것을 아무도 보지 않았고, 리플레이는 그 만료를 다음 봉에서야 알았다(라이브는 5s
    watch·entry cadence 로 그 순간을 밟는다). 여기서 만드는 좌표는 전부 **durable 상태에서
    읽은 실제 시각**이다:

    * **쿼터 쿨오프 종료** — 살아있는 시나리오가 있고 지금이 쿨오프 창 안이면, 그 창이 끝나는
      순간. watcher 의 규칙(``_seconds_into_quarter``)을 그대로 써서 두 좌표계가 갈라지지 않게 한다.
    * **인텐트 TTL** — 04 아웃박스의 READY 인텐트가 스스로 싣고 있는 ``expires_at``. 이 값에는
      집행 가능성 TTL(``opportunity_gate`` 의 ``min(intent, feasibility)``)이 이미 접혀 있다.
    * **시나리오 TTL** — 활성 시나리오의 ``expires_at``(``None`` = 나이로 죽지 않는 셋업).

    시장 관측 프레임의 나이(``market_view_max_age``)는 좌표가 되지 않는다: 뷰는 **매 좌표의
    scan 이 다시 발행**하므로(``app/scan`` ``tick_as_of``) 결정 시점의 나이가 항상 0 이고,
    만료가 두 좌표 사이에 숨을 수 없다.
    """
    coordinates: set = set()
    store = runtime.scenario_store
    scenarios = store.active_scenarios(now)
    for stored in scenarios:
        expires_at = stored.candidate.expires_at
        if expires_at is not None:
            coordinates.add(_coordinate(expires_at))
    for intent in store.read_ready_intents():
        coordinates.add(_coordinate(intent.expires_at))
    if include_passive:
        for order in runtime.effect_store.working_passive_orders():
            # Aggregate T == deadline is inclusive; expiry needs the first later ms.
            coordinates.add(_coordinate(order.deadline))
            coordinates.add(_coordinate(order.deadline + timedelta(milliseconds=1)))
        if runtime.passive_measurement_store is not None:
            for observation in runtime.passive_measurement_store.pending():
                coordinates.add(_coordinate(observation.state.spec.deadline))
                coordinates.add(_coordinate(observation.state.spec.deadline + timedelta(milliseconds=1)))
    if scenarios and cooloff_seconds > 0.0:
        elapsed = _seconds_into_quarter(now)
        if elapsed < cooloff_seconds:
            coordinates.add(
                _coordinate(now + timedelta(seconds=cooloff_seconds - elapsed))
            )
    return tuple(sorted(coordinates))


# ── 게이트 ────────────────────────────────────────────────────────────────────────
def trial_lineage_key(
    *,
    refs: Sequence[DatasetRef],
    config_digest: str,
    runtime_source_digest: str,
) -> Tuple[str, str, str]:
    """이 런의 **결속 키** — (data, config, code) 세 digest.

    데이터 축은 디렉터리 이름도 ``dataset_id`` 도 아니고 **내용 정체**
    (:func:`~auto_trade.research.replay.universe.universe_data_identity` — manifest 내용 digest 집합)다.
    구판은 ``universe_digest`` 를 썼는데 그 값은 ``dataset_id`` 를 먹으므로 manifest 의 이름만
    바꾼 사본이 "새 데이터"가 됐다(2026-09-08 검수 S1 #4 ③). 같은 바이트는 폴더명·데이터셋 id·
    캠페인 이름 무엇을 바꿔도 같은 구간이고, 데이터가 한 바이트라도 다르면 다른 구간이다.
    """
    return (
        universe_data_identity(refs),
        config_digest,
        runtime_source_digest,
    )


def _bind_trial_lineage(
    trial_ledger: Optional[object],
    *,
    campaign_id: str,
    holdout_reason: str,
    refs: Sequence[DatasetRef],
    config_digest: str,
    runtime_source_digest: str,
    start_date: str,
    end_date: str,
    bundle: Optional[StrategyBundle] = None,
    final_holdout: bool = False,
) -> None:
    """이 런의 계보를 **데이터 로드 전에** 원장에 기록한다 (S05).

    원장(``learn/trials``)은 이미 있는 자산이고 여기서 새 규율을 만들지 않는다 — trial 추가,
    홀드아웃 1회 열람, 열람 뒤 봉인, 그 사실의 durable 생존이 전부 그쪽 계약이다. 이 함수는
    그 계약을 리플레이 진입점에 연결한다.

    **두 행위는 분리돼 있다** (2026-09-08 검수 S2 #6): ``append_trial`` 은 이 런의 정체를 쌓는
    기록이라 캠페인당 몇 번이든 일어나고(스윕 19 전략 = 19 trial 행 — DSR/PBO 의 분모가 될
    시도 전량), ``open_final_holdout`` 은 **최종 홀드아웃을 여는 그 런에서만** 일어난다
    (``final_holdout=True``). 구판은 둘을 한 콜로 묶어 첫 런이 캠페인을 봉인했으므로 캠페인당
    런이 1 회뿐이었고, 승격 A/B(두 팔 = 두 런)조차 불가능했다. 반대로 홀드아웃 런에서는 계보
    행과 열람이 **한 트랜잭션**이어야 한다 — 따로 쓰면 모드 라벨만 남기고 열람을 소모하지 않는
    런이 생기고, 봉인은 연구 행만 세므로 같은 창이 그 뒤에도 승인된다(R4 검수 S1).

    trial_id 는 (캠페인·데이터 정체·config·code·번들·정규화한 UTC 날짜 창) 의 내용 해시다. 번들을 넣는 이유는
    스윕이다: 같은 데이터·설정·코드에서 전략만 바꿔 도는 19 런이 번들 없이는 **한 trial 로
    합쳐져** 계보가 1 행이 된다(같은 입력의 재실행만 멱등이어야 한다).

    날짜는 manifest 공통 범위로 정규화하고 검증한 뒤 받는다. 다른 날짜는 다른 trial이고,
    생략과 명시적 전체 범위는 같은 trial이다. 날짜를 data_digest/holdout data_identity에는
    넣지 않는다: 봉인은 기존처럼 데이터셋 전체를 소모하며 날짜 변경으로 다시 열 수 없다.

    **연구가 이미 읽은 창은 홀드아웃이 될 수 없다** (2026-09-08 R2 검수 S1): 열람은 그
    정체성이 **연구 모드** trial 행에 나타나면 거절된다(``holdout_already_used_in_research``).
    이 런의 계보 행은 그 검사 **뒤에** 같은 트랜잭션에서 쓰이므로 자기 자신을 물지 않는다 —
    구판은 행을 먼저 쓰고 trial_id 로 제외했는데, 계보 다섯 축이 연구 런과 똑같은 홀드아웃
    런이 **연구 행 자체**를 자기 행으로 제외해 봉인을 통째로 우회했다(2026-09-08 R3 검수 S1).
    모드는 여전히 trial_id 에 들어간다 — 두 용도의 런은 다른 행이어야 한다.
    """
    if trial_ledger is None:
        if campaign_id.strip() or holdout_reason.strip() or final_holdout:
            raise ReplayMisconfigured(
                "campaign_id/holdout_reason/final_holdout need a trial_ledger "
                "(lineage cannot be recorded)"
            )
        return
    if not campaign_id.strip():
        raise ReplayMisconfigured("a trial_ledger needs a campaign_id")
    reason = holdout_reason.strip()
    if not reason:
        raise ReplayMisconfigured(
            "a recorded run needs a reason (the ledger records WHY this window was opened)"
        )
    data_identity, config_key, source_key = trial_lineage_key(
        refs=refs,
        config_digest=config_digest,
        runtime_source_digest=runtime_source_digest,
    )
    mode = TRIAL_MODE_FINAL_HOLDOUT if final_holdout else TRIAL_MODE_RESEARCH
    trial_id = "trial-" + hashlib.sha256(
        json.dumps(
            {
                "campaign": campaign_id.strip(),
                "data": data_identity,
                "config": config_key,
                "code": source_key,
                "bundle": "" if bundle is None else bundle.digest,
                "mode": mode,
                "start_date": start_date,
                "end_date": end_date,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()[:24]
    # 원장 시각은 벽시계다(계보는 "언제 열었나"의 사실이지 재현성 축이 아니다 — run_id 에
    # 들어가지 않으므로 성적표의 byte-동일성은 그대로다).
    requested_at = datetime.now(timezone.utc)
    record = TrialRecord(
        trial_id=trial_id,
        campaign_id=campaign_id.strip(),
        hypothesis=reason,
        code_digest=source_key,
        data_digest=data_identity,
        config_digest=config_key,
        created_at=requested_at,
        mode=mode,
    )
    if final_holdout:
        # 홀드아웃 런은 계보 행과 열람을 **한 콜·한 트랜잭션**으로 쓴다: 둘을 따로 쓰면 모드
        # 라벨만 남기고 아무것도 소모하지 않는 런이 가능하다(2026-09-08 R4 검수 S1).
        trial_ledger.open_final_holdout(
            record,
            requested_at=requested_at,
            reason=reason,
            data_identity=data_identity,
        )
    else:
        trial_ledger.append_trial(record)


def _refuse_invalid_parameter_overrides(bundle: Optional[StrategyBundle]) -> None:
    """번들의 ``parameter_overrides`` 를 **런을 시작하기 전에** 무기 SPEC 과 대조한다 (A3-b).

    값 자체는 조립(``build_runtime`` → ``assemble_weapons``)이 적용하고 같은 규칙으로 다시
    거절한다. 그런데 거기서 처음 죽으면 그 전에 이미 데이터셋을 로드하고 run store 디렉터리를
    만든 뒤이고(``build_runtime`` 이 ``base_path`` 를 mkdir 한다), 오류도 리플레이 어휘가 아닌
    조립 예외로 샌다. 그래서 오타 하나는 **런 밖에서, 부작용 0 으로**, ``ReplayRefused`` 로
    말한다 — 규칙 자체는 조립이 소유한다(``app/composition.validate_parameter_overrides`` 가
    조립과 같은 함수를 부른다: 두 곳이 다른 규칙을 갖는 이원화 금지).
    """
    if bundle is None or not bundle.parameter_overrides:
        return
    try:
        validate_parameter_overrides((bundle.strategy_id,), bundle.parameter_overrides)
    except WeaponParameterOverrideError as exc:
        raise ReplayRefused(
            f"bundle {bundle.bundle_id} carries parameter_overrides that the weapon "
            f"refuses: {exc}"
        ) from exc


def _refuse_misconfigured_run(runtime: AssembledRuntime, *, base_path: Path) -> None:
    """런이 남긴 셀 사유에 detector 설정 오류가 있으면 성적표를 쓰지 않고 실패한다.

    이 게이트가 잡는 것은 **조립이 구조적으로 볼 수 없는 것**이다: 오버라이드 값이 SPEC 안에
    있고 유한해도(조립 통과) detector 접근자의 도메인 밖이면(예: 하한 배타인 다이얼에 0.0,
    정수만 받는 다이얼에 4.5) 매 틱 전 셀이 error 로 강등돼 **후보 0 인 정상 성적표**가 남는다.
    사유는 셀 원장(``learn/scan_disposition``)에 typed 로 남아 있으므로, 여기서 그것을 읽어
    "이 런은 채점 대상이 아니다"로 승격한다 — 조용한 0-후보 성적표는 오설정을 숨긴다.
    """
    store = runtime.scan_disposition_store
    if store is None:
        return
    faults: Dict[Tuple[str, str], int] = {}
    for run in store.runs():
        for reason in run.reasons:
            if reason.startswith(DETECTOR_CONFIGURATION_ERROR_PREFIX):
                key = (run.strategy_id, reason)
                faults[key] = faults.get(key, 0) + run.observation_count
    if not faults:
        return
    rendered = ", ".join(
        f"{strategy_id}/{reason} x{count}"
        for (strategy_id, reason), count in sorted(faults.items())
    )
    raise ReplayMisconfigured(
        f"run recorded detector configuration errors — no report was written because a "
        f"0-candidate scorecard would look identical to 'this window had no setup': "
        f"{rendered}. A dial is inside the spec but outside its detector's runtime domain "
        f"(strategy/primitives.parameter bounds); fix the override and delete the run store "
        f"at {base_path} before rerunning."
    )


def _refuse_incomplete_dataset(loaded: LoadedDataset) -> None:
    """필수 시리즈에 MISSING 파티션이 있으면 런 거부 (게이트③ 시작 전 절반)."""
    holes = [
        entry
        for entry in loaded.manifest.missing_files
        if entry.series in REQUIRED_SERIES and not loaded.captured_funding_covers_missing(entry)
    ]
    if holes:
        sample = ", ".join(
            f"{entry.series}{'@' + entry.interval if entry.interval else ''}:{entry.partition}"
            for entry in holes[:5]
        )
        raise ReplayRefused(
            f"dataset {loaded.manifest.dataset_id} is missing {len(holes)} required "
            f"partition(s) — a partial dataset would produce a silently truncated backtest "
            f"({sample}{', …' if len(holes) > 5 else ''})"
        )


def _normalized_symbol_order(config: RuntimeConfig) -> RuntimeConfig:
    """심볼 열을 정렬한 config (S04 결정론 축).

    심볼 열거 순서는 ``config.digest`` 와 스캔 순서(``app/scan._tick_symbol_order``)에 그대로
    들어가므로, 같은 유니버스를 다른 순서로 적어 부르면 **다른 run_id 의 다른 성적표**가 나온다.
    리플레이는 그 자유도를 갖지 않는다 — 정렬이 유일 표현이다. 라이브 조립은 손대지 않는다
    (이 정규화는 드라이버 안에서만 일어난다).
    """
    symbols = tuple(sorted(config.symbols))
    if symbols == tuple(config.symbols):
        return config
    logger.info(
        "replay normalized the configured symbol order %s -> %s (enumeration order must not "
        "change the run)",
        list(config.symbols),
        list(symbols),
    )
    return replace(config, symbols=symbols)


def _refuse_uncovered_symbols(config: RuntimeConfig, universe: ReplayUniverse) -> None:
    """config 가 도는 모든 심볼이 유니버스에 있어야 한다 (S04 일반화).

    v1 은 "one dataset = one symbol" 이라 이 게이트가 "데이터셋 심볼과 같은가"였다. 유니버스는
    여러 데이터셋을 묶으므로 규칙은 **커버리지**로 일반화된다: 데이터가 없는 심볼을 스캔하면
    그 심볼의 프레임은 매 틱 데이터셋 구멍이 되고, scan 레인이 그것을 심볼별 error 문자열로
    강등해 삼킨다(구멍 위의 성적표). 그래서 런을 시작하지 않는다.
    """
    covered = set(universe.symbols)
    scanned = set(config.symbols)
    uncovered = sorted(scanned - covered)
    if uncovered:
        raise ReplayRefused(
            f"config scans {uncovered} but the universe only carries "
            f"{list(universe.symbols)} — every configured symbol needs its own dataset "
            f"(a symbol is never filled from another symbol's data)"
        )
    # 반대 방향도 거절한다(2026-09-08 검수 S2 #7): 스캔되지 않는 데이터셋은 성적표에 한 줄도
    # 남기지 않으면서 **결과를 바꾼다** — 공통 시간축(교집합)을 좁히고, 유니버스 digest 를
    # 바꾸며(= 다른 run identity), exchangeInfo 스냅샷 선택의 후보가 된다. "실었는데 안 돌았다"는
    # 조용한 상태가 없어야 성적표가 정직하다.
    unscanned = sorted(covered - scanned)
    if unscanned:
        raise ReplayRefused(
            f"the universe carries datasets for {unscanned} that this config never scans — an "
            f"unscanned dataset still narrows the shared axis, changes the universe digest and "
            f"competes for the exchangeInfo snapshot, so it must not ride along silently "
            f"(scan them or drop their dataset directories)"
        )


def _refuse_dataset_gap(
    transport: _ObservedHistoricalTransport, *, tick_index: int
) -> None:
    """서빙 경로에서 난 데이터 구멍을 런 중단으로 승격 (게이트③ 런 중 절반)."""
    if transport.dataset_gaps:
        raise ReplayRefused(
            f"dataset gap at tick {tick_index} — the scan lane degrades this to a per-symbol "
            f"error string, so the driver stops the run instead of scoring a hole: "
            f"{transport.dataset_gaps[0]}"
        )


# ── 리포트 조립 ───────────────────────────────────────────────────────────────────
def _build_report(
    runtime: AssembledRuntime,
    *,
    universe: ReplayUniverse,
    transport: _ObservedHistoricalTransport,
    run_id: str,
    config: RuntimeConfig,
    bundle: Optional[StrategyBundle],
    runtime_source_digest: str,
    step_interval: str,
    window_start: datetime,
    window_end: datetime,
    ticks: int,
    time_axis: ReplayTimeAxis,
    review: ReplayReview,
    manage_mode: ManageMode = DEFAULT_REPLAY_MANAGE_MODE,
) -> ReplayReport:
    fills = runtime.effect_store.read_shadow_fills(
        as_of=window_end + timedelta(days=1)
    )
    account = runtime.effect_store.read_shadow_account()
    return ReplayReport(
        run_id=run_id,
        universe_id=universe.universe_id,
        universe_digest=universe.universe_digest,
        datasets=universe.refs,
        exchange_info_source=universe.exchange_info_source,
        symbols=tuple(config.symbols),
        window_start=window_start,
        window_end=window_end,
        step_interval=step_interval,
        config_digest=config.digest,
        runtime_source_digest=runtime_source_digest,
        manage_mode=manage_mode.value,
        manage_mode_note=manage_mode_note_for(manage_mode),
        funnel=_funnel(runtime, fills=fills, ticks=ticks, account=account),
        economics=_economics(fills=fills, account=account),
        fidelity=_fidelity(universe, transport, window_end=window_end),
        time_axis=time_axis,
        review=review,
        bundle_id="" if bundle is None else bundle.bundle_id,
        bundle_digest="" if bundle is None else bundle.digest,
        bundle_effect=_bundle_effect(bundle),
        bundle_parameter_overrides=(
            {} if bundle is None else dict(bundle.parameter_overrides)
        ),
        bundle_force_state=(
            ""
            if bundle is None or bundle.force_state is None
            else bundle.force_state.value
        ),
    )


def _bundle_effect(bundle: Optional[StrategyBundle]) -> str:
    """번들이 이 런에 적용한 축 (없으면 ``none``).

    네 축은 조립에서 실제로 걸린 것만 적는다: 전략은 무기 조립 필터(``strategy_ids``), 로스터
    상태는 그 무기 SPEC 에 강제된 ``force_state``, 파라미터는 그 무기 SPEC 에 얹힌 오버라이드,
    관리는 08 레인에 주입된 선언 매뉴얼. **비어 있는 오버라이드·
    스텝이 0 개인 매뉴얼은 아무것도 바꾸지 않으므로 그 축을 적지 않는다** — 그 런의 파라미터는
    무기 선언값이고 관리는 08 격자가 100% 한 것이라, 성적표가 그것을 번들의 성과로 읽히게 두면
    안 된다.
    """
    if bundle is None:
        return BUNDLE_EFFECT_NONE
    effects = [BUNDLE_EFFECT_STRATEGY_FILTER]
    if bundle.force_state is not None:
        effects.append(BUNDLE_EFFECT_FORCED_STATE)
    if bundle.parameter_overrides:
        effects.append(BUNDLE_EFFECT_PARAMETERS)
    if bundle.playbook.steps:
        effects.append(BUNDLE_EFFECT_PLAYBOOK)
    return "+".join(effects)


def _funnel(
    runtime: AssembledRuntime, *, fills: Sequence[object], ticks: int, account
) -> ReplayFunnel:
    counts = {disposition: 0 for disposition in ScanDisposition}
    scenarios = set()
    observations = 0
    if runtime.scan_disposition_store is not None:
        for run in runtime.scan_disposition_store.runs():
            counts[run.disposition] += run.observation_count
            observations += run.observation_count
            if run.first_scenario_id:
                scenarios.add(run.first_scenario_id)

    verdicts = {verdict: 0 for verdict in RiskVerdict}
    if runtime.risk_decision_store is not None:
        for record in runtime.risk_decision_store.records():
            verdicts[record.verdict] += 1

    # 매뉴얼-only 억제 크기 (CR-4 MAJOR-2): 09 저널이 남긴 ``manual_only_suppressed:<action>``
    # 행을 액션별로 센다. 사유 접두 SSOT = ``manage.service.REASON_MANUAL_ONLY_SUPPRESSED``.
    # 집계는 저널의 bounded SQL aggregate 를 쓴다(2렌즈 REFUTE 채택) — 전량 records() 로드는
    # (a) 무관한 행 1개의 digest corruption 이 다 끝난 런의 성적표 작성 자체를 죽이고
    # (b) 카운트 하나에 저널 전체를 메모리로 올린다. typed ``suppressed_action`` 이 원 액션
    # SSOT 이고 레거시 행만 사유 접미 폴백이다(폴백 소유 = 저널 메서드).
    suppressed_by_action = runtime.decision_journal.suppression_counts(
        f"{REASON_MANUAL_ONLY_SUPPRESSED}:"
    )

    opened = {fill.position_id for fill in fills if _is_open_action(fill)}
    closing = {fill.position_id for fill in fills if _is_close_action(fill)}
    open_at_end = {position.position_id for position in account.open_positions}
    closed = closing - open_at_end
    partially_closed_open = closing & open_at_end
    return ReplayFunnel(
        ticks=ticks,
        scan_cell_observations=observations,
        scan_candidates=counts[ScanDisposition.CANDIDATE],
        scan_abstains=counts[ScanDisposition.ABSTAIN],
        scan_defers=counts[ScanDisposition.DEFER],
        scan_rejects=counts[ScanDisposition.REJECT],
        scan_errors=counts[ScanDisposition.ERROR],
        scenarios_materialized=len(scenarios),
        risk_evaluations=sum(verdicts.values()),
        risk_allowed=verdicts[RiskVerdict.ALLOWED],
        risk_denied=verdicts[RiskVerdict.DENY],
        risk_no_inputs=verdicts[RiskVerdict.NO_INPUTS],
        entry_fills=sum(1 for fill in fills if fill.action is OrderAction.ENTRY),
        add_fills=sum(1 for fill in fills if fill.action is OrderAction.ADD),
        closing_fills=sum(1 for fill in fills if _is_close_action(fill)),
        positions_opened=len(opened),
        positions_closed=len(closed),
        open_positions_at_end=len(open_at_end),
        partially_closed_open_positions=len(partially_closed_open),
        manage_suppressed_by_action=suppressed_by_action,
    )


def _economics(*, fills: Sequence[object], account) -> ReplayEconomics:
    """원장 사실 + 그 항등식만 쓴다(추정 0).

    ``closed_equity`` 는 리듀서의 equity 정의(risk/portfolio_reducer.py:328
    ``cash_balance + funding_pnl + unrealized``)에서 미실현을 뺀 값이다 — 창 끝에 열린 포지션이
    남아 있으면 그만큼 **덜** 센 값이므로, ``open_positions_at_end`` 를 함께 읽어야 한다
    (funnel 이 그 수를 싣는 이유).
    """
    closes = [fill for fill in fills if _is_close_action(fill)]
    # NET-R SSOT (grok T5 S1, 2026-08-04): 성적은 POSITION 단위 — sum(exit net_pnl) /
    # sum(exit initial_risk_cash), attribution/calibration 과 동일식. 구식 fill-grain
    # sum(net_r)은 다구간 청산(playbook partial)에서 리스크 슬라이스 분모가 이중 계상돼
    # 균등 2-leg 청산이면 정확히 2배로 부풀었다. 단일 청산 포지션은 두 식이 항등.
    # 코호트 정렬 (codex T5 S1 #12): quant report 와 같은 SYSTEM-CLOSE 제외 집합을 쓴다 —
    # 한 batch 행에서 net-R(driver)과 PF/승률(report)이 다른 거래 집단을 가리키지 않게.
    from auto_trade.research.learn.calibration import SYSTEM_CLOSE_REASONS

    open_position_ids = {position.position_id for position in account.open_positions}
    closes_by_position: dict = {}
    for fill in closes:
        closes_by_position.setdefault(fill.position_id, []).append(fill)
    net_rs = []
    for position_id, slices in closes_by_position.items():
        if position_id in open_position_ids:
            continue  # 부분 청산만 된 미완 포지션 — 트레이드가 아니다(report 와 동일 단위)
        if any(item.close_reason in SYSTEM_CLOSE_REASONS for item in slices):
            continue  # 운영 기인 청산 — 전략 코호트 밖(report 와 동일 위생)
        pnls = [item.net_pnl for item in slices]
        risks = [item.initial_risk_cash for item in slices]
        if any(value is None for value in pnls):
            continue  # 경제 미완(부분 사실) 포지션은 R 표본에서 제외 — 부풀리지 않는다
        if any(value is None or value <= 0 for value in risks):
            continue
        net_rs.append(sum(pnls) / sum(risks))
    wins = sum(1 for value in net_rs if value > 0)
    losses = sum(1 for value in net_rs if value < 0)
    closed_equity = account.cash_balance + account.funding_pnl
    seed = account.seed_equity
    peak = 0.0
    trough = 0.0
    cumulative = 0.0
    for fill in sorted(closes, key=lambda item: (item.observed_at, item.event_id)):
        cumulative += 0.0 if fill.net_pnl is None else fill.net_pnl
        peak = max(peak, cumulative)
        trough = min(trough, cumulative - peak)
    return ReplayEconomics(
        seed_equity=seed,
        realized_pnl=account.realized_pnl,
        fees_paid=account.fees_paid,
        funding_pnl=account.funding_pnl,
        closed_equity=closed_equity,
        return_fraction=(closed_equity - seed) / seed if seed > 0 else 0.0,
        closes=len(closes),
        wins=wins,
        losses=losses,
        win_rate=(wins / len(net_rs)) if net_rs else None,
        net_r_sum=sum(net_rs) if net_rs else None,
        net_r_average=(sum(net_rs) / len(net_rs)) if net_rs else None,
        # ``trough`` 는 0 이하이므로 부호를 뒤집어 크기로 낸다(무매매 런의 -0.0 표기 방지).
        # 실현 청산 곡선의 낙폭이다 — 필드 주석(ReplayEconomics)의 비교 금지 계약 참조.
        max_realized_drawdown_quote=abs(trough),
        max_realized_drawdown_fraction=(abs(trough) / seed) if seed > 0 else 0.0,
    )


def _fidelity(
    universe: ReplayUniverse,
    transport: _ObservedHistoricalTransport,
    *,
    window_end: datetime,
) -> ReplayFidelity:
    model = transport.book_model
    modeled = model is not None
    book_grade = MODELED_GRADE if modeled else ABSENT_FIDELITY_GRADE
    tape_sources = {
        loaded.manifest.symbol: "ARCHIVE_EVENT_TIME_ASSUMED"
        for loaded in universe.datasets
        if any(key.series == "aggTrades" for key in loaded.planned_series)
    }
    depth_sources = {
        loaded.manifest.symbol: loaded.manifest.captured_depth.source
        for loaded in universe.datasets if loaded.manifest.captured_depth is not None
    }
    if depth_sources:
        book_grade = ("CAPTURED_BOOK_LEVELS" if len(depth_sources) == len(universe.symbols)
                      else "MIXED_CAPTURED_" + book_grade)
    depth_coverage = {}
    top_grades = set()
    funding_sources = {}
    for loaded in universe.datasets:
        symbol = loaded.manifest.symbol
        if symbol in depth_sources:
            snapshots = loaded.provider(SeriesKey("capturedDepth", symbol))
            events = sum(s.event_time is not None for s in snapshots)
            depth_coverage[symbol] = dict(
                snapshot_count=len(snapshots), event_time_count=events,
                first_received_at=snapshots[0].received_at.isoformat() if snapshots else None,
                last_received_at=snapshots[-1].received_at.isoformat() if snapshots else None,
                continuous_book_coverage=False,
            )
            top_grades.add("CAPTURED_EVENT_TIME_SNAPSHOTS" if events else ABSENT_FIDELITY_GRADE)
        else:
            top_grades.add(MODELED_GRADE if modeled else ABSENT_FIDELITY_GRADE)
        funding = loaded.manifest.captured_funding
        if funding is not None:
            funding_sources[symbol] = dict(
                source=funding.source, received_at=funding.received_at.isoformat(),
                body_sha256=funding.body_sha256, replay_availability=funding.replay_availability,
            )
    top_grade = next(iter(top_grades)) if len(top_grades) == 1 else "MIXED_" + "_".join(sorted(top_grades))
    snapshot_served = transport.serves_exchange_info
    # 스냅샷↔재생 창 거리 정량화(2렌즈 A7): 등급 문자열만으로는 "몇 달 뒤 규칙"과 "당일 규칙"이
    # 같은 SNAPSHOT_AT_DOWNLOAD 로 읽힌다 — 기계 판독 가능한 일수를 note 에 싣는다.
    snapshot_gap_days: Optional[int] = None
    snapshot_direction = "after"
    exchange_info = universe.exchange_info
    if snapshot_served and exchange_info:
        try:
            server_ms = json.loads(exchange_info).get("serverTime")
            # 기준은 **이 런이 실제로 재생한 창의 끝**이다(2026-09-08 검수 S1). 구판은 manifest
            # 종료일을 썼는데 warmup·max_ticks·교집합으로 잘린 런은 그 날짜에 도달조차 하지
            # 않는다 — 실측에서 실제 1,698일 시차가 17일로 표시됐다(데이터 적격성을 수십 배
            # 좋게 보이게 하는 방향의 오류).
            if isinstance(server_ms, int):
                snapshot_gap = (
                    datetime.fromtimestamp(server_ms / 1000, tz=timezone.utc) - window_end
                )
                snapshot_gap_days = abs(snapshot_gap).days
                snapshot_direction = "before" if snapshot_gap < timedelta(0) else "after"
        except (ValueError, TypeError, AttributeError):
            snapshot_gap_days = None  # 정량 실패는 미기재(추정 금지) — 등급·산문은 그대로
    return ReplayFidelity(
        candles="ARCHIVE_EXACT",
        # premiumIndex 는 아카이브 두 시리즈(markPriceKlines 종가 + 직전 정산 fundingRate)로
        # 조립된다 — 와이어 객체 자체가 아카이브에 없으므로 EXACT 가 아니라 DERIVED.
        mark_price="ARCHIVE_DERIVED",
        funding_rate=("MIXED_ARCHIVE_CAPTURE_EVENT_TIME_ASSUMED" if funding_sources else "ARCHIVE_DERIVED"),
        # OI·LSR·taker 는 아카이브 5분 프린트 그대로(열↔경로 대조 실측, transport 모듈 표).
        derived_metrics="ARCHIVE_EXACT_5M",
        top_of_book=top_grade,
        order_book_depth=book_grade,
        execution=EXECUTION_FIDELITY_GRADE if modeled or depth_sources else ABSENT_FIDELITY_GRADE,
        execution_note=(
            ("Captured book levels retain their original receipt and content identity; gaps are "
             "not replaced by modeled depth. These are sampled snapshots, not a continuous "
             "queue reconstruction or original HTTP-wire archive. Fills remain MODEL; archive "
             "tape availability assumes event time and missing nq retains the legacy total-q "
             "volume assumption. A capture without venue event time cannot supply bookTicker.")
            if depth_sources else
            (
                "archive bookDepth is a ±% cumulative bucket (no price levels) and bookTicker is "
                "unpublished after 2024-03, so the book is never reconstructed from data: fills "
                "run against a MODELED book (spread/ladder over the last closed kline close) whose "
                "full parameter set is in fidelity.book_model."
            )
            if modeled
            else (
                "no book model was injected, so top-of-book and depth are ABSENT: every lane that "
                "hard-requires the book errors instead of filling (entry fills are structurally 0 "
                "in this run) — see unserved_path_requests."
            )
        ),
        exchange_info=(
            EXCHANGE_INFO_SNAPSHOT_GRADE if snapshot_served else EXCHANGE_INFO_FALLBACK_GRADE
        ),
        exchange_info_note=(
            (
                "order quantity filters (LOT_SIZE / MARKET_LOT_SIZE / MIN_NOTIONAL) come from "
                f"dataset {universe.exchange_info_source}'s /fapi/v1/exchangeInfo snapshot "
                "(a multi-dataset universe serves ONE dataset's wire bytes as-is — the earliest "
                "serverTime, never a merged document), which is an APPROXIMATION: it holds the "
                "venue rules as of the dataset BUILD, not as of the replayed window"
                + (
                    f" (snapshot taken {snapshot_gap_days} day(s) {snapshot_direction} the window end)"
                    if snapshot_gap_days is not None
                    else ""
                )
                + ", so a grid change inside the window is not reproduced. Its bytes are inside "
                "the universe digest above, so re-attaching a newer snapshot is a different run."
                + (
                    " This snapshot carries NO rules for "
                    f"{', '.join(universe.exchange_info_uncovered_symbols)}: those symbols fall "
                    "back to the measured table with UPWARD-BIASED minimums."
                    if universe.exchange_info_uncovered_symbols
                    else ""
                )
            )
            if snapshot_served
            else (
                "this dataset carries no exchangeInfo snapshot, so the venue quantity filters fell "
                "back to the measured table with UPWARD-BIASED minimums (app/venue_bracket.py): "
                "replay order sizing is more conservative than the live book and small orders can "
                "be refused here that the venue would accept. Attach a snapshot with "
                "`python3 -m auto_trade.research.replay.dataset --attach-exchange-info <dataset_id>`."
            )
        ),
        unserved_path_requests=dict(transport.unserved_path_requests),
        unloaded_series=universe.unloaded_series,
        book_model=dict(model.parameters()) if model is not None else {},
        aggregate_tape=tape_sources,
        captured_depth_sources=depth_sources,
        captured_depth_coverage=depth_coverage,
        captured_funding_sources=funding_sources,
    )


def _is_open_action(fill) -> bool:
    return fill.action in (OrderAction.ENTRY, OrderAction.ADD)


def _is_close_action(fill) -> bool:
    return fill.action in (OrderAction.REDUCE, OrderAction.PROTECT)


def _allocation_policy_id(policy: Optional[object]) -> str:
    """A stable identity for the injected allocation policy, or ``""`` for the live one.

    S07 정책축. ``policy_id`` 는 정책 **종류**를, 그 뒤의 dataclass 필드들은 그 정책의 **설정**을
    싣는다(구 2R/2R/3R 값이 무엇이었나까지 id 에 들어가야 두 baseline 이 섞이지 않는다). 라이브
    정책(``None``)은 빈 문자열이라 기존 런의 ``run_id`` 가 바뀌지 않는다 — 정책축을 도입하면서 과거
    성적표를 통째로 무효화하지 않기 위해서다.
    """
    if policy is None:
        return ""
    identity = getattr(policy, "policy_id", None) or type(policy).__name__
    fields = getattr(policy, "__dataclass_fields__", None)
    if not fields:
        return str(identity)
    settings = {
        name: getattr(policy, name)
        for name in sorted(fields)
        if name != "policy_id"
    }
    return json.dumps(
        {"policy": str(identity), "settings": settings},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _run_id(
    *,
    universe_digest: str,
    exchange_info_source: str,
    config_digest: str,
    bundle: Optional[StrategyBundle],
    step_interval: str,
    warmup_ticks: int,
    tick_count: int,
    book_model: Optional[ModeledBook],
    mark_price_interval: str,
    runtime_source_digest: str,
    manage_mode: ManageMode = DEFAULT_REPLAY_MANAGE_MODE,
    markout_horizon_bars: int = DEFAULT_MARKOUT_HORIZON_BARS,
    markout_wait_deadline_seconds: float = DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS,
    allocation_policy_id: str = "",
    window_start_ms: Optional[int] = None,
    window_end_ms: Optional[int] = None,
) -> str:
    payload = json.dumps(
        {
            # 유니버스 정체 = (dataset_id, digest) 정렬 목록의 digest. 데이터셋 하나를 바꾸거나
            # 심볼을 더하면 다른 런이다(구 판의 단일 manifest digest 를 대체).
            "universe": universe_digest,
            # 규칙 스냅샷은 유니버스가 **하나를 골라** 서빙하므로, 그 선택이 수량 격자를 바꾼다
            # = 다른 런이다. digest 안에 이미 든 바이트와 별개로 '어느 것을 골랐나'를 잠근다.
            "exchange_info_source": exchange_info_source,
            "config": config_digest,
            "bundle": "" if bundle is None else bundle.digest,
            "step": step_interval,
            "warmup": warmup_ticks,
            # **계획** 좌표 수(봉 ∪ 정산 ∪ 자정, max_ticks 절단 후). 마감 좌표(쿨오프·TTL)는
            # 런 중 상태가 만들므로 시작 전에는 셀 수 없다 — identity 는 입력만으로 정해져야
            # 하므로 여기 들어가지 않는다(리포트 ``time_axis`` 가 실제 실행 수를 싣는다).
            "ticks": tick_count,
            # Equal-length selections in one immutable dataset are different runs.
            "window_start_ms": window_start_ms,
            "window_end_ms": window_end_ms,
            # 모델 파라미터가 바뀌면 체결가가 바뀐다 = 다른 런이다. id 에 넣지 않으면 두 성적표가
            # 같은 run_id 아래 같은 store 를 다투게 된다(재현성 축의 구멍).
            "book_model": None if book_model is None else dict(book_model.parameters()),
            # mark 시리즈 해상도도 판단을 바꾼다 (codex T5 S1 #13, 2026-08-04): 같은 데이터·
            # 설정으로 1m/5m 을 돌리면 다른 mark 경로 = 다른 런인데 id 가 같아지던 구멍.
            "mark_interval": mark_price_interval,
            # Recursive-indicator history depth changes signal values while all
            # external replay inputs remain byte-identical. Bind that explicit
            # numerical contract without invalidating runs for unrelated commits.
            "indicator_warmup_contract": INDICATOR_WARMUP_CONTRACT_VERSION,
            # 관리 권한은 성적을 직접 바꾼다 (A4-b). id 에 넣지 않으면 격자로 채점된 옛 런 store 가
            # 같은 run_id 를 갖고, 배치의 "기존 리포트 재사용" 경로가 **매뉴얼-only 행에 격자 성적을
            # 조용히 되먹인다** — 재현성 축의 구멍이자 §3-O 조용한 폴백.
            "manage_mode": manage_mode.value,
            # 성숙 지평은 **무엇을 채점했는가**를 바꾼다 (S05): 지평이 짧으면 더 이른 markout 으로
            # verdict·excursion 이 봉인되므로 같은 창의 두 지평은 서로 다른 성적표다. id 에 넣지
            # 않으면 그 둘이 같은 run store 를 다투고, 배치의 "기존 리포트 재사용"이 지평 A 의
            # 성적을 지평 B 의 행에 조용히 먹인다.
            "markout_horizon_bars": markout_horizon_bars,
            "markout_wait_deadline_seconds": markout_wait_deadline_seconds,
            # 배분 정책축 (S07). 두 정책은 같은 창에서 **다른 성적표**이므로 다른 런이어야 한다 —
            # id 에 넣지 않으면 정책 A 의 store 와 정책 B 의 store 가 같은 run_id 를 다투고, 배치의
            # "기존 리포트 재사용"이 A 의 성적을 B 의 행에 조용히 먹인다(manage_mode 와 같은 구멍).
            # 빈 문자열 = 라이브 정책이며, 기존 런의 id 는 바뀌지 않는다(키 자체가 빠지므로).
            **(
                {}
                if not allocation_policy_id
                else {"allocation_policy": allocation_policy_id}
            ),
            # 실제 package source 바이트를 먹으므로 같은 commit 의 dirty tree 도 다른 런이다.
            "runtime_source_digest": runtime_source_digest,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"replay-{hashlib.sha256(payload.encode()).hexdigest()[:16]}"


def _instant(epoch_ms: int) -> datetime:
    """봉 closeTime(ms) → 그 봉이 **확정된** 순간(closeTime + 1ms), UTC."""
    return datetime.fromtimestamp((epoch_ms + 1) / 1000.0, tz=timezone.utc)


def _coordinate(instant: datetime) -> int:
    """:func:`_instant` 의 역 — 그 순간에 틱하려면 밟아야 하는 경계 좌표(ms).

    ``_instant(_coordinate(t)) == t`` (ms 해상도). ms 미만은 버림이 아니라 **올림**으로 죽는다:
    좌표는 정수 ms 이므로, 마이크로초가 있는 만료 시각은 그 만료가 이미 지난 첫 정수 ms 에서
    관측된다(만료 전에 밟아 유효기간을 늘리지 않는다).
    """
    epoch_ms = math.ceil(instant.timestamp() * 1000.0)
    return epoch_ms - 1


__all__ = [
    "validate_replay_dates",
    "ABSENT_FIDELITY_GRADE",
    "BUNDLE_EFFECT_FORCED_STATE",
    "BUNDLE_EFFECT_NONE",
    "BUNDLE_EFFECT_PARAMETERS",
    "BUNDLE_EFFECT_PLAYBOOK",
    "BUNDLE_EFFECT_STRATEGY_FILTER",
    "DEFAULT_BOOK_MODEL",
    "DEFAULT_RUNS_ROOT",
    "DEFAULT_STEP_INTERVAL",
    "EXCHANGE_INFO_FALLBACK_GRADE",
    "EXCHANGE_INFO_SNAPSHOT_GRADE",
    "DEFAULT_REPLAY_MANAGE_MODE",
    "LATTICE_MANAGE_MODE_NOTE",
    "PLAYBOOK_ONLY_MANAGE_MODE_NOTE",
    "manage_mode_note_for",
    "REPORT_FILENAME",
    "EXECUTION_FIDELITY_GRADE",
    "REPORT_VERSION",
    "REQUIRED_SERIES",
    "ReplayEconomics",
    "ReplayFidelity",
    "ReplayTimeAxis",
    "ReplayFunnel",
    "ReplayMisconfigured",
    "ReplayRefused",
    "ReplayReport",
    "runtime_source_content_digest",
    "run_replay",
]
