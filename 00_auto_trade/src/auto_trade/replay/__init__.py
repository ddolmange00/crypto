"""Replay Lab — StrategyBundle 단위 백테스터 (11_replay 캠페인, R1).

패키지 확정(2026-08-01 lead 판정): replay 전용 코드는 이 단일 패키지에 응집한다 — 코덱스
설계의 4패키지 분산안(app/replay + infra/historical + …)은 R1 스미어링 사고의 재판이라 기각.
프로덕션 로직은 절대 복제하지 않는다: 조립=`app/bootstrap.build_runtime` 주입, 체결=`execute/
shadow`, 수수료=`app/fees`, 관리=`manage/playbook`(프로덕션 소유)을 import로만 소비한다.
"""

from auto_trade.replay.bundle import StrategyBundle

__all__ = ["StrategyBundle"]
