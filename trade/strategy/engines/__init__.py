"""trade/strategy/engines/ — 55 시그널 엔진 물리 이주 (W2-S4, 2026-07-11).

구 ``engine/decide/signal/*.py`` 엔진 클래스 정의 파일 + 엔진 전용 공용 모듈
(``base``·``engine_lifecycle``·``setup_primitives``·``multi_tf/_common``·
``chart_patterns/base``) 을 물리 이동한 위치. 로직 변경 0 — import 경로만
``trade.strategy.engines.*`` 로 수렴(대량 기계 이주, W2-S2 registry.py 이주의 연장).

조립층 모듈(``engine_profile``·``entry_evidence``·``thesis_builder``·``grade``·
``threshold_resolver``·``alt_gate``·``scenario_classifier`` 등 executor/risk/
gate_policy 가 공유 소비하는 모듈)은 이주 대상이 아니며 ``engine/decide/signal/``
에 그대로 남는다 — 본 패키지의 엔진 파일은 필요 시 그 경로를 그대로 import 한다
(하향 의존, 순환 없음).
"""
