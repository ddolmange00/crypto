# 세션 결과 — 저빈도 매매 근본원인 확정 (2026-06-11)

> 주인님 지시: "1·3 하면서 2로 진행." #2(저빈도 근본진단)가 메인. + 우선순위를 나처럼 따져라.

## 우선순위 판정 (워크플로 w0kdsjex1)
"R3 나머지(SEQ enforce·풀백 cohort)"를 곧이곧대로 안 하고 타이밍부터 판정: **NO, 둘 다 data-blocked**(SEQ clean 13·풀백 8, 봇 저빈도가 율속). synthesis가 에이전트 사실오류 교차검증 적발(over_extension observe 0건→실제 11k+). → 데이터 미차단 레버=over_extension.

## #1·#3 (지원 작업, 커밋 72aed2a, e46e792)
- #3: seq_health_observe payload 에 decision_id enrich(forward net-R join 가능화).
- #1: `scripts/enforce_readiness_monitor.py` 통합 모니터(over_extension/풀백/SEQ 한눈에).
- over_extension 분석기(`scripts/analyze_over_extension.py`) + **버그수정**: 두 분석기 sys.path 누락→forward-join 조용히 깨짐.

## #2 저빈도 근본원인 — 확정 (워크플로 wiye4x8kk + 직접 ground-truth)
**체인(전부 실데이터)**:
1. 엔진이 **RR=1.0 진입 생성**(scalp TP1=entry±1R, trend_pullback:242·breakdown:233). 최근 500 fee_edge_blocked = **100% RR=1.0·100% shadow**.
2. RR=1.0 손익분기 승률 ~57% vs **실제 43.8%**(paper 80체결 mean net-R −0.194R) → 구조적 −EV.
3. **fee_edge=정당 거부**(표준 공식, 버그 아님). 완화 금지(−EV 누적→학습 fee-drag 오염).
4. **⭐ 진짜 근본 = follow-through 부재**: 포지션별 max MFE **median 0.31R·70%<0.5R·≥1.0R 14.5%·≥1.5R 3.9%**. 끝자락(FOMO) 진입.

**⛔ 워크플로 진단 반증(ground-truth 가치)**: 진단이 권한 "TP1을 1.5R로" → MFE 데이터로 반증(1.5R 도달 3.9%뿐, TP1 올려도 안 닿음). **TP1 geometry는 레버 아님.**

**결론 = 레버는 selectivity**(주인님 도리 PF=entry/selectivity 입증): RR 아니라 진입 품질. follow-through 있는 셋업만(끝자락 회피). 레버=①over_extension_gate(분석기 구축됨, 데이터 대기) ②anticipatory entry([[project_anticipatory_entry]]).

## 핵심 함의
- 저빈도를 "더 매매하게" 풀려는 시도 금지(fee_edge 완화=−EV 누적). **진입 품질↑이 정답.**
- 봇 저빈도 = 모든 enforce 게이트 데이터 율속의 근본(셋업 품질 낮아 진입 드뭄). 품질 올리면 빈도·데이터 둘 다 개선.
- 기준선: RR1.0/승률43.8%/median MFE 0.31R (재현=reconstructor net-R + mfe_path peak-R).

## 다음 = selectivity 강화 방향 (주인님 결정)
①over_extension enforce 트랙(끝자락 차단, 데이터 누적+codex) ②anticipatory entry 설계(움직임 전 진입) ③signal 품질 자체(follow-through 예측 입력).
메모리=`project_low_freq_root_cause`.
