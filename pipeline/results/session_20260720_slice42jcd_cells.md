# Session 2026-07-20 — 슬라이스 42j-c+d(+batch-2): F3-stale·§4.4·kill 셀 (42j 완결)

> 커밋: `1bb4e22`(c+d) + batch-2(본 커밋) · 검증: `tests/auto_trade` **2217 passed (EXIT=0)** ·
> 검수: 자체 2-lens ×2 + grok 델타 ×1 — 전 채널 S0=0, MAJOR 전부 봉합

## [수정 내용]
- **F3-stale**: TIGHTEN 선출 stop이 add band 침범 틱에 pure-layer 조립 억제(1차) + 06 F3 deny
  backstop(2차) — 경계 판정 byte-동일 probe(0 mismatch). BE+pullback-ladder 동시 조립은 구조적
  dead path(F3 기준 정당 — PYRAMID 경로는 열림) 명시.
- **add-후-EXHAUSTION**: 원-R 분모 고정 하 peak/giveback 평단-불변(코드 무변경 정합 실증+lock).
- **§4.4 정밀화**: "P2 이하 관리효과에 한함, P0/P1 즉시 flatten은 예외(실잔량 close=회계 자기수렴)".
- **kill 셀**: DEBT∩KILL=KILL 승 carve-out · DEGRADED∩KILL=유예 유지(열화 중 blind flatten 위험).
- **batch-2(grok MAJOR)**: §4.4 예외가 DEBT 하 STRUCTURAL/THESIS에서 거짓임을 grok이 재현 →
  **carve-out을 P1 FULL_EXIT 전체로 일반화**(`p1_full_exit_overrides_protection_debt`, 대상 집합
  =_POLICY 유도 — 미래 P1 자동 편입, default False 격리·service만 ON). DEBT×전 FULL_EXIT 표
  테스트(on/off)·base-vs-service 이중상 경고·SHORT e2e·오표기 정정.

## [라이브 거동 변화 — 안전 방향]
STRUCTURAL∩DEBT·THESIS∩DEBT co-fire 시 REARM 선행 대신 **즉시 flatten**(죽은 thesis+debt 동반
소거 — churn·1틱 노출 제거). KILL 축은 처분표 승인 전 dormant 불변.

## [검증] 2209 → **2217 passed, EXIT=0**. probe: OFF→DEBT/REARM·ON→각 P1 flatten·LIQ 자연 우선·DEGRADED 유예 전부 기대일치.

## [잔여] EVENT_WINDOW·SECONDARY=정책-only 행(생산자 후속) · M9(귀인)=Phase 1 크리티컬 패스.
