"""engine/decide/signal/chart_patterns/ — 고전 차트패턴 엔진 패키지 (Phase 5, 2026-06-13 재설계).

대표님 미션: 차트패턴(헤드앤숄더·컵앤핸들·더블탑/바텀 등)을 plug-in 엔진으로 1개씩 추가.
공통 anti-FOMO 계약은 base.ChartPatternEngine 이 강제(닫힌봉 넥라인 돌파·0.5ATR 초과추격 skip·
per-symbol 쿨다운·lookahead-clean). 각 패턴은 detect() 만 구현. 전부 default-OFF(.env 로 1개씩 활성).
"""
