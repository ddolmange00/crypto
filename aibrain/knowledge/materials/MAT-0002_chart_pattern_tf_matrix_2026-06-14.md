---
material: MAT-0002
title: 차트패턴 × 타임프레임 최적성 매트릭스 (Phase 3-1 조사)
source_type: research
origin: self
target_modules: [engine/decide/signal]
target_systems: []
classification: idea-source
derived_ideas: []
derived_backlog: []
status: mined
source_path: 세션 워크플로 tasks/w34i1yhpw.output (3축: 현구현+도메인/내부+웹)
created: 2026-06-14
updated: 2026-06-14
---

# 차트패턴 × TF 최적성 (관찰단계 입력)

## 무엇인가
chart_patterns 13종 전부 **15m 단일 TF 하드코딩 + 실현 net-R 0건**(trade_log 635행, chart 엔진 0). TF 최적성에 내부 측정 근거 전무 → 본 매트릭스는 **도메인 관례/연구 시작점**(측정 아님). enforce 는 백테(고TF)↔테스트넷(분/스캘프) 분리 검증 후만.

## 타깃 매핑 — 패턴별 권장 TF (◎권장/○가능/△주의/✗부적합, [신뢰수준])
| 패턴 | 현재 | 권장 이동 | 근거 |
|---|---|---|---|
| H&S / Inverse H&S | 15m △ | **→1h/4h ◎** [측정: Bulkowski·NBER] | 분봉 휩쏘 가짜 빈발 |
| Double Top/Bottom | 15m △ | **→1h/4h ◎** [측정] | 동상 |
| Rising Wedge | 15m △ | **→1h/4h ◎** [측정] | down돌파 failure 6% 강함 |
| Cup & Handle | 15m ✗ | **→4h/1d ◎** [관례] | ⭐최대 불일치(15m=12.5h 형성창 과소) |
| Asc/Desc Triangle | 15m ◎ | 15m 유지(+1h) [연구] | ADX게이트 적정 |
| Bull/Bear Flag | 15m ◎ | **15m 유지(적합)** [관례] | 단기 연속 |
| Range Breakout | 15m ◎ | 15m 유지 [관례] | 세션 레인지 |
| Symmetrical Triangle | 15m △ | **후순위(약체)** [측정: fail rank 34/39] | 원전 약체 |
| Falling Wedge | 15m △ | **⚠️함정** [측정] | "롱 명성"과 반대로 약체, bear 하방돌파만 |

## 차용 가능
- TF 차등 인스턴스화: `base.py:48 _candles_attr` 파라미터화(detect 불변=저비용). Cup→4h/1d·reversal대형→1h/4h·Flag/Triangle/Range→15m 유지.
- ⚠️ confirm_key 에 TF 태그(동일패턴 다TF dedup 충돌 방지) + 봉수기반(Flag _pole_bars/Cup _min_bars) TF별 재튜닝(swing점 기반은 스케일-상대라 이식 깨끗).
- 품질 결합: 패턴 × confluence_zone(S/R) × approach_character(orderly74%/panic69%=유일 내부측정) × rvol(가짜돌파 1순위 위험). observe 필수컬럼=패턴·형성TF·rvol·regime·appr_character·net-R.
- 학술: Lo-Wang — 패턴=약한신호, **fee가 생사** → 우리 fee_edge 게이트와 정합.

## 금지 (절대, 0-A)
- 외부 "성공률 85~89%" 코드 임계 하드코딩 금지 — 🔴C 자가차팅 + Bulkowski 원전(failure rate) 왜곡.
- venue 무시 enforce 금지: 고TF=백테, 분/스캘프=테스트넷(메인넷가격 페이퍼). cohort n≥30 + /codex-quant 전 게이트화 금지.
- 숏 패턴(H&S top·Desc Tri·Rising Wedge) regime별 숏 edge 입증 전 보수적([[feedback_short_edge_unproven]]).

## 대표님 결정 포인트
- **.env 13종 전부 =1**(docstring "1개씩 활성" 계약과 불일치) — 의도적 관찰 가동인지 확인 필요(D5 연계).
- 구현 우선순위: ① Cup&Handle TF 교정(최대 불일치) ② reversal 대형 1h/4h ③ per-pattern×TF observe cohort 배선(측정 0건 해소).

## 관련
- 원천: source_path + aibrain/research/github_2026-06-14/01_chart_analysis.md
- 적용: SYSTEM_REBUILD_EXECUTION_PLAN.md Phase 3 (차트패턴·MSS·EQS). 구현은 별도 섹터(codex_required /codex-review).
