"""``auto_trade.app.watch`` 는 ``auto_trade.app.loops.watch_loop`` 로 옮겼다 (R1)."""

# R1 (2026-09-14): 옛 경로 호환 shim — 한 릴리스 유지 후 제거한다.
from auto_trade._legacy_paths import alias_module

alias_module(__name__, "auto_trade.app.loops.watch_loop")
