"""관리층 — 5초 monitor: SL/TP·트레일·승격·부분청산 (백서 06).

포지션 진입 후 출구 관리. execute(집행) 상류·learn(성적표) 하류.
출구 수학 위성 모듈(트레일·부분청산·BE·타임스톱·승격·불타기)이 여기 거주한다.
상태기계(position_monitor)·안전코어(risk_submit·set_stop_loss·kill carve-out)는
발주 seam 소유(상·하류)이며 순수 출구 수학만 이 패키지가 소유한다.
"""
