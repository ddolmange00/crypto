"""진입층 — EV·등급·사이징 → OrderRequest 조립 (백서 04).

단일 주문경로의 entry 단계. 전략층(TradeSignal) 하류·risk(evaluate_order) 상류.
사이징/게이트/등급 위성 모듈이 여기 거주한다(안전코어·발주 seam 은 상·하류 소유).
"""
