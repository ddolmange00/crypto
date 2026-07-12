---
type: plan
status: active
updated: 2026-07-12
campaign: trade-rebuild Wave 4
component: learn
basis: [whitepaper/07_learn.md Part2, flow_V2/07_learn/research.md]
---

# Wave 4 — 07_learn 실행 계약 (lead 설계, 2026-07-12) — 최중검수(lookahead=S0)

## 착수 게이트 5줄 (PRINCIPLES §7-1)

- **상위 문제:** 학습층이 engine/learn에 잔류(61파일) + Wave 3까지 적발된 회계·귀속 결함 6종(keying 붕괴·dual-lock RMW·codec/floor 스키마·신규 키 소비 부재·orphan 스택·표시 라벨) + 백테가 학습/판정의 소비 대상인데 live 정합 갭 4종.
- **시스템 계층:** trade/learn/ (manage 하류·전 층의 되먹임 원점). net-R SSOT = reconstructor 단일 경로 불변.
- **공통 계약:** lookahead=S0(방어 6지점 보존 — 인과창 −2.0s/900s·WFA purge+24h embargo·running-mark shadow·TTL·final-close 배정·init 기준) · venue=paper 학습 · fill-artifact 3축 가드 · review_stack §5(learning loop 최중검수: deep-review learning-loop + indie 필수).
- **검증 명령:** pytest 전체 실제 종료코드 · net-R 회계 byte-identical 검증(이주 전후 build_learning_positions 전 코호트 출력 diff=0) · 거동 변경 = 오프라인 replay + 2-lens REFUTE.
- **경계(불가침):** trade/entry/{win_prior,kelly_sizing}(소비자 — 이주 금지) · trade_journal/trade_log_reader 파일 I/O(infra 성격 — Wave 5 판정) · response_log 생산자(manage) · 안전코어.

## 설계 판정 (research §A~§C가 백서를 수정하는 4점)

1. **R3 γ=0.99/일 기각(§C-2)**: 문헌 정박 없음 + 유효창 100 = 과도한 기억. 감쇠 도입 시 γ = 1−1/√L(L=실측 정상구간, 단위 명시) — **L 실측 전 load-bearing 배선 금지**(prior 지배 현 상태 유지가 안전).
2. **suppression/승격 = DSR/PBO 1차 + FDR 상보(§C-3)**: trials ledger에 N 집계 규율(명시+암묵·ρ̂ 상관맵으로 유효 N 감소) + 승격 허들 t≥3.0 참조. 소표본 임계는 margin 넉넉히 + 자체 캘리브레이션.
3. **계층 pooling = 하이브리드(§C-1)**: full 계층 MLE 기각(최상위 그룹 소수 붕괴 위험) — 현 SHRINK_K credibility 틀에 by_strategy 중간 레벨 확장만, positive-part 클립.
4. **백서 §1.4.3 kelly r-history 서술 stale(§B ⑤)**: E6로 무효 — 정오표 + orphan 스택 via-negativa.

## 슬라이스 (도리 B — researcher 제안 순서 채택)

| # | 작업 | 성격 | 검증 |
|---|---|---|---|
| **L-A** | dual-lock 봉합(§B ②): trade_logger 모듈/인스턴스 락 단일화(동일 파일 RMW 상호배제) — 이주 전 선결 | 거동(동시성) | concurrent write 회귀 pin + pytest |
| **L-B** | net-R core 이주: reconstructor·ledger_venue·가드·trade_logger·engine_health·codec 등 review 군 → trade/learn/ (AST-identical, E1/M-A 방식) + ai_native 군 → trade/learn/feedback/ | 구조 | AST 대조 + **회계 byte-identical diff=0**(전 코호트) + pytest + grep 0 |
| **L-C** | via-negativa+소비 배선(§B ④⑤): r_history orphan 스택 삭제(+test_kelly_feedback 정리) · entry_trade_style/entry_score reconstructor carry + by_style 재귀속(대시보드 소비는 표시층이라 최소) | 거동(회계 확장) | 재귀속 오프라인 검증(M-E 4건 재현) + pytest |
| **L-D** | engine_health keying 정합(§B ①): `source_engine or signal` 통일(data_rollup 동형) — **거동 변경**(shrunk p_win raw 공급 변화) | 거동(최중) | 오프라인: 신구 keying별 엔진 p̂ 대조표 + flip 영향(EV 게이트) 측정 + 2-lens REFUTE |
| **L-E** | codec/floor 스키마(§B ③): 미등록 short-key 방어(≥3자 강제 or 충돌 거부) · 'floor' 이중 스탬퍼 라벨 분리(entry_floor vs stop_floor) — 학습 귀속 스키마라 이주와 동반 | 거동(스키마) | codec 왕복 pin + 귀속 분리 검증 |
| **L-F** | 백테 정합 배치(W3 defer 승계): sim kill-path 전역 스왑 · next-open 결정 소비 정직화 · fee_edge ceiling 미러 · gap-through flat 진입 | 거동(백테) | live↔백테 판정 flip 측정 + pin |
| **L-G** | trials ledger + suppression 판정(판정 2, 백서 R4-3/M3): DSR/PBO 1차+FDR 상보, N 집계(ρ̂ 유효 N) — **관측·판정 리포트 우선**(자동 OFF 배선은 페이퍼 성적 축적 후) | 신설(판정) | 과거 코호트 오프라인 리포트 + 2-lens |
| **L-H** | 마감: trade/learn/DESIGN.md + 백서 07 정오표(§1.4.3·win_prior 경로·R3 γ) + sl-hotloop-blocking-llm 선두 확인(W3 defer) + deep-review learning-loop + indie + result.md | 문서·검수 | 검수 S0/S1=0 |

- **명시 제외(과설계 방지)**: bandit 온라인 가중 전면 도입(백서 신규① — 데이터 부족, 알파팩토리 국면 재판정) · 감쇠 γ 배선(판정 1 — L 실측 선결) · full 계층 MLE(판정 3).
- **일시정지 조건:** S0(lookahead) · 회계 diff≠0 설명 불가 · L-D flip 영향이 대규모(재설계 판단) · 같은 blocker 3연속.
