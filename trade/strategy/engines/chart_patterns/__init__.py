"""trade/strategy/engines/chart_patterns/ — 고전 차트패턴 엔진 패키지 (Phase 5, 2026-06-13 재설계; W2-S4 이주).

대표님 미션: 차트패턴(헤드앤숄더·컵앤핸들·더블탑/바텀 등)을 plug-in 엔진으로 1개씩 추가.
공통 anti-FOMO 계약은 base.ChartPatternEngine 이 강제(닫힌봉 넥라인 돌파·0.5ATR 초과추격 skip·
per-symbol 쿨다운·lookahead-clean). 각 패턴은 detect() 만 구현. default = EntryPluginSpec.default_enabled
(A/B 패턴 ON, folklore C등급 OFF — C-5 weapon-toggle, pattern_reliability.FOLKLORE_ENGINES).
"""
