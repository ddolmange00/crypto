"""Scenario-layer contracts and 2-pass state machine (백서 03).

zone_scenario(planner) → queue(enqueue/2-pass 상태기계) → fire(TradeSignal 어댑터) →
pipeline(orchestration hooks). types/policy 는 계층 공유 계약. 실거래 발주는 하지 않으며
executor 단일경로를 경유한다(주문 X, 의견/좌표만).
"""
