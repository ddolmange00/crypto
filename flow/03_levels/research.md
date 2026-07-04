---
type: research
status: active
updated: 2026-07-04
component: levels
tags: [crypto, levels, research]
---

# 03_levels — 자료조사·근거

> 레벨 계산(SR·피보·전고저·손절·익절)의 설계 근거. 실코드·문헌·백테 근거 누적.

## SR 알고리즘 근거
- 2단 클러스터링(가격 근접 → 역할 분류): chain-merge 단일 클러스터 버그 방지. SSOT = `sr_levels.py`.
- squeeze fee_floor = 왕복 taker fee(0.16%) 기준 — S/R gap이 수수료보다 작으면 진입 -EV(산수적 정당). ⚠️ 저변동장 scalp 전멸의 직접 원인이나 문제는 임계가 아니라 "gap을 최근접 zone으로만 측정하는 틀"(진입 0건 진단).

## 손절·익절 근거
- 손절: 구조 무효선(structural invalidation) 기반이 원칙. 전역 stop_floor 0.35%는 최소 바닥.
- 익절: grade × style 곡선(tp_policy). 승격 시 익절분 방어선 남기고 구조 손절로 확장(본절 당김 금지 — IMP-359 교훈).

## 미해결·후속
- key_levels vs sr_levels swing 중복(개편 2 대상).
- style별 fee_floor/min_sl 분기 수치 = 데이터 근거 후 확정(0-A).
