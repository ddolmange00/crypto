# 아이디어 카탈로그 감사 → 구현 계획 (2026-06-07)

> 출처: aibrain/knowledge/ideas 306노트 중 미완 76개 실코드 감사(16배치 워크플로) + active AB 백로그 20개 감사.
> 원칙(주인님 지시 2026-06-07): **우선순위 수립 → 계획적·정교하게 → 인과관계 안 섞이게 차근차근(한 번에 하나, 격리).**
> SSOT 주의: 아이디어 노트 status 는 마이그레이션 스냅샷(lag). **검증된 권위 = AB 백로그.** 본 계획이 활성 실행 순서.

## 0. 감사 인벤토리 (미완 76 = 실제론)
- **drift 23**: 미완 표기인데 실제 built (IMP-352/353/371/372/366/097/098/099/341/340/312/318/324/325/112/113/114/212/019/205/218/098-B + 015 superseded). → 카탈로그 정합 필요(코드 무변경).
- **implement-now 2** (고가치·미구현): IMP-091, IMP-090-B. 둘 다 long-bias 정조준.
- **supersede-reject 4**: IMP-083-B(AB-0030 대체)·IMP-016-B(백테harness만)·IMP-214(미빌트 ledger)·IMP-024(Hurst 데드모듈).
- **needs-owner 3**: IMP-223(maker진입)·IMP-108-B(게이트튜닝)·IMP-206(.env정리). 정책·리스크표면 → owner.
- **keep-backlog 44**: 저가치/데이터대기/partial. 대부분 defer(0-E: 저가치 남발 금지).

## 1. 인과관계(의존성) 원칙 — 왜 이 순서인가
**라이브 트레이딩 행동을 바꾸는 변경끼리 동시 적용하면 귀속(attribution) 불가.** 특히:
- **IMP-091**(score 방향대칭화) = 숏 발화율 정상화 → 숏 행동 변경.
- **IMP-090-B 배선**(SHORT_CHAMPION preset) = 숏 엔진셋 추가 → 숏 행동 변경.
- 둘이 **동시에 라이브 가면 "어느 게 숏 성과를 바꿨나" 분리 불가** → 반드시 순차 + 사이 관측.
- 반면 **카탈로그 정합**(노트 status)·**백테 검증**(오프라인)은 라이브 무영향 → 선행/병렬 안전.

## 2. 단계별 실행 계획 (격리 + 게이트)

### Phase 0 — 카탈로그 정합 (zero-risk, 즉시) ✅선행
- drift 23노트: 각 실코드 재확인(0-A) 후 status→done. supersede 4 + IMP-015 → rejected(사유 1줄).
- **코드 0변경.** 게이트: 노트별 built 증거 file:line 확인 후만 flip. 롤백=git.
- 목적: 카탈로그를 현실과 일치 → "뭐가 진짜 남았나" 확정 + 검증질문 종결.

### Phase 1 — IMP-090-B SHORT_CHAMPION 백테 검증 (offline, 라이브 무영향)
- `backtest.py --preset SHORT_CHAMPION` 고TF 히스토리 실행 → PF/MDD/Sharpe/P&L 4지표.
- 게이트: **PF≥1.2 + 양수 P&L**(feedback_perfection_standard). 통과=Phase 3 GO, 미달=배선 보류(noise 방지).
- 코드 0변경(검증만). 인과 무관 → Phase 0/2와 병렬 안전.

### Phase 2 — IMP-091 롱-숏 score normalization (HIGH, 격리 라이브 변경) ⭐핵심
- confluence.score 를 방향대칭(long/short 각 산출)로 정규화. 근거: confluence.py:172/246/339 "롱 기준" + breakdown:145 base=analysis.score + ≥60 요구 = 숏 비대칭(long-bias 근본).
- **codex-required**(signal/quant): /codex-quant + /codex-safety, S0/S1=0 게이트.
- 롤백 플래그 + observe→enforce(검증된 정합수정이라 observe 후 ON). **단독 변경**(Phase 3와 동시 금지).
- 관측: 숏 발화율·long/short 균형(IMP-110 75%롱 완화 확인). pytest 회귀 0.

### Phase 3 — IMP-090-B SHORT_CHAMPION 배선 (조건부: Phase1 GO + Phase2 관측 후)
- preset_per_symbol 에 SHORT_CHAMPION 적용. **Phase2 관측 안정 후**만 → 숏 귀속 분리.
- 게이트: Phase1 백테 통과 필수. codex-safety(broker/preset 경로). 롤백=preset 해제.

### Phase 4 — needs-owner 3건 (owner 결정 — 자율 진행 X)
- IMP-223 maker진입 활성화(fee bleed, 거의 빌트) / IMP-108-B 게이트튜닝(진입엣지 완화=owner) / IMP-206 .env 정리(위험). 도달 시 데이터와 함께 주인님께 상신.

### Phase 5 — keep-backlog 44 triage (대부분 defer)
- 저가치/데이터대기 → 봇 체결 누적·필요 시 개별 재평가. 일괄 구현 금지(0-E). 빠른 가치 후보만 선별(예: IMP-099-B event_calendar 연결).

## 3. 진행 규칙
- 한 Phase = 한 격리 변경 + 롤백. 각 Phase 후 pytest 회귀 0 + (라이브 변경 시) codex S0/S1=0 확인 후 다음.
- 매 Phase 완료 시 본 문서 + aibrain JOURNAL 갱신. 라이브 변경(Phase2/3)은 관측 데이터 확인 후 enforce.
