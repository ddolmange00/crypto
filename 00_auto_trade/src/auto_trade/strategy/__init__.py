"""``auto_trade.strategy`` 는 ``auto_trade.strategies`` 로 옮겼다 (R1).

이 모듈은 **같은 객체**를 돌려주는 별칭이다(복사본 아님): durable 원장·설정
문자열에 박힌 옛 ``module:qualname`` 이 그대로 디코드돼야 한다.
"""

# R1 (2026-09-14): 옛 경로 호환 shim — 한 릴리스 유지 후 제거한다.
from auto_trade._legacy_paths import alias_package

alias_package(__name__, "auto_trade.strategies",
    exclude=('breakout', 'crowding', 'failed_auction', 'mean_reversion', 'trend_resume',),)
