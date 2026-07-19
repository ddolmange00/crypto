# Session 2026-07-19 — 슬라이스 42i-h: kill_exit dormant seam + REVERSAL/ADVERSE flow detector

> 커밋: `8564cf9` · 검증: `tests/auto_trade` **1905 passed (EXIT=0)** · 자체 2-lens REFUTE S0=0
> **라이브 거동 변화 0** — 전 축 dormant(활성 조건 명시), 대표님 승인·이력 생산자 대기

## [원인/목적]
관리 스파인의 미생산 3종(#4 KILL_EXIT_REQUIRED P1 / #8 ADVERSE_LIQUIDITY_SHIFT P2 / #9
REVERSAL_EVIDENCE P2) 생산자 완성. kill_exit는 정책 성격(비가역 실현손실 확정)이라 처분표를
건의사항.md 2026-07-19-01로 대표님께 표면화 — 승인 전 dormant.

## [수정 내용]
- **kill_exit**: AuthorityKillExitSource — 사유-prefix allowlist(기본 빈 집합=byte-identical) +
  forbidden 7종 하드거부(entry_rate freq-kill·recovery·worker_critical·reducer_unavailable·
  authority_facts_invalid·fail-closed — flatten 영구 금지, allowlist에 넣어도 무시+경고).
  승인 시 config `"drawdown:"` 한 줄로 활성.
- **flow_facts.py 신설**: REVERSAL = 이질 3카테고리 **전부** 필수(H1 directional_reversal_pattern
  +볼륨확장 · momentum 붕괴(42i-c 소스 재사용) · flow 인자 ≥1) — 단일 캔들 발화 금지, 2카테고리
  강등 없음(ADVERSE와 semantic 분리). ADVERSE = flow 인자 ≥2(OI unwind z≤−2.5+가격역행 ·
  taker flip 지속≥3+z≤−1.5 · funding crowding ≥95pct+역행 — **sign-flip 미사용**: 문헌이
  바닥 신호와 겹침을 반증). 두 detector flow SSOT 공유·side-대칭·결측=abstain.
- **이력 소스 판정(0-A)**: V3에 관측 시계열 영속 부재 실확인 → 임계 발명 대신 detector=순수
  함수(FlowReads None→abstain), **flow 이력 생산자(append-only 테이블+rolling z/percentile+
  min-n 게이트) = 후속 슬라이스 이관**. 문헌 원칙(research.md §42i-h — 분포 기반·자체 실측
  선행)과 정합.
- htf closed-bar 가드(lookahead-class 봉합).

## [검증 결과]
`PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade` → **1905 passed, EXIT=0**
(42i-g 1859 → +46: flow 28·service 5·kill_exit 13). co-fire→REVERSAL 선출·kill 불변식 4종·
3-합류·side-대칭 lock.

## [남은 위험 / 후속]
- **활성 조건**: kill_exit=건의 2026-07-19-01 승인 · ADVERSE/REVERSAL=flow 이력 생산자 슬라이스.
- 임계 전부 config forward-tuning 다이얼(09 IC 확정 대상 — method-anchor prior).
- EXIT_ONLY "종결 전 반대 진입 0" 게이트 = M6 소관(주석 명시).
- **42i-g grok 델타 MAJOR 2건 batch-3 진행 중**(loss-side vs REARM 복구 계약·F6 완전성 재정의)
  — 완료 시 별도 커밋.
