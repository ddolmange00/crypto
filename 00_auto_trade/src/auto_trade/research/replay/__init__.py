"""Replay Lab — StrategyBundle 단위 백테스터 (11_replay 캠페인, R1).

패키지 확정(2026-08-01 lead 판정): replay 전용 코드는 이 단일 패키지에 응집한다 — 코덱스
설계의 4패키지 분산안(app/replay + infra/historical + …)은 R1 스미어링 사고의 재판이라 기각.
프로덕션 로직은 절대 복제하지 않는다: 조립=`app/bootstrap.build_runtime` 주입, 체결=`execute/
shadow`, 수수료=`app/fees`, 관리=`manage/playbook`(프로덕션 소유)을 import로만 소비한다.
"""

from auto_trade.research.replay.bundle import StrategyBundle
from auto_trade.research.replay.clock import VirtualClock

# ``dataset`` 은 여기서 eager re-export 하지 않는다: 이 패키지를 import 하면 그 모듈이 이미
# sys.modules 에 들어가서 ``python3 -m auto_trade.research.replay.dataset`` 이 runpy 경고와 함께
# 모듈을 두 번 실행한다(실측 RuntimeWarning). 소비자는 `auto_trade.research.replay.dataset` 에서
# 직접 import 한다 — CLI 를 가진 유일한 모듈이라 다른 re-export 와 성격이 다르다.
from auto_trade.research.replay.transport import (
    HistoricalDatasetGap,
    HistoricalTransport,
    SeriesKey,
)

# ``loader`` 와 ``driver`` 도 같은 이유로 re-export 하지 않는다: 둘 다 ``dataset`` 을 import
# 하므로(시리즈 어휘·manifest SSOT) 여기서 끌어오면 그 모듈이 패키지 import 시점에
# sys.modules 로 들어가 위와 똑같은 runpy 이중 실행 경고를 되살린다(2026-08-01 실측:
# ``python3 -m auto_trade.research.replay.dataset`` -> RuntimeWarning). 소비자는
# ``auto_trade.research.replay.driver`` / ``auto_trade.research.replay.loader`` 에서 직접 import 한다.

__all__ = [
    "HistoricalDatasetGap",
    "HistoricalTransport",
    "SeriesKey",
    "StrategyBundle",
    "VirtualClock",
]
