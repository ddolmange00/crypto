"""전략층 — 엔진(의견 생산자) → mixing → 전략 매트릭스 → 시나리오 큐 (백서 03).

단일 주문경로의 strategy 단계. 하위 패키지 ``scenario`` 가 pipeline·queue·fire·
zone_scenario 를 소유한다(안전코어·발주 seam 은 여기서 소비만).
"""
