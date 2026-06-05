# 통합 마스터 로드맵 R10 — 매매 파이프라인 한 단계 업그레이드

> 작성 2026-05-30. **자가발전 3-loop(SELF_EVOLUTION_ARCHITECTURE.md) + OpenAlice 8패턴
> (OPENALICE_INTEGRATION_REPORT) 통합 + 현 시스템 문제 진단 + 발전 로드맵.** 코드·실데이터 검증 기반.
> 원칙: **인프라가 "돈 버는 본체"를 밀어내지 않는다.** 성능 본체(parity→Loop B 파라미터 정교화)가 축,
> OpenAlice 인프라는 지지대. testnet 전용·실거래 차단 정책 준수.

---

## 0. 가장 중요한 진실 (먼저 못박는다)

> **현 시스템의 #1 문제는 "전 엔진이 돈을 잃는다"이다.** 실데이터 검증: 정화 71 포지션,
> **6 엔진 전부 net_r 음수** (TrendPullback −0.24 / Scalp3m −0.38 / Breakdown −0.48 /
> Day15m −0.35 / Day5m −0.84 / Scalp1m −1.82). 원인은 **수수료 지배**(왕복 0.08% vs 스탑 0.35%,
> Scalp1m fee drag 2.08R) + **검증 안 된 엉터리 파라미터**.
>
> **이건 EventLog·Guard Pipeline·UTA 로 절대 안 풀린다.** 돈을 벌게 만드는 건 오직:
> (1) backtest-live **parity** → (2) **Loop B 파라미터 정교화**(스탑/수수료/엔진 수치를 backtest 로 교정)
> → (3) 선택 학습(Loop A, 이미 가드 완료). 인프라 8패턴은 이걸 *받쳐주는* 토대일 뿐, 본체가 아니다.

---

## 1. 현 시스템 문제점 진단 (검증됨)

### 1.1 성능 (본체 — 최우선)
| # | 문제 | 근거 | 영향 |
|---|---|---|---|
| P1 | **전 엔진 net 적자** | 실데이터 6엔진 전부 음수 | 자가발전이 "전 엔진 끄기"로 작동할 뻔(IMP-236 상대중심화로 1차 방어) |
| P2 | **수수료 지배** | fee drag 2.08R(Scalp1m), 왕복 0.08% > pre-fee EV | 저TF 스캘프 구조적 손실 |
| P3 | **엉터리 파라미터 미검증** | 31 엔진이 YAML/default 수치(`atr_sl_mult` 등) 그대로, backtest 최적화 0 | "rough→정교" 미실현 |
| P4 | **backtest≠live parity gap** | simulator 가 weapon_weight 미적용(`:816`) + regime 정적(`:888`) | 어떤 개선도 검증 불가 |

### 1.2 구조 (지지대)
| # | 문제 | 근거 | 영향 |
|---|---|---|---|
| S1 | **자가발전 = 선택만** | weapon_weight 는 엔진 *선택*만, 내부 수치 못 바꿈 | Loop B 없으면 정교화 불가 |
| S2 | **Guard 산재** | 15+ guard 가 executor/risk_engine 하드코딩(파일 전수 확인) | 신규 guard = executor 수정 = high-risk |
| S3 | **데이터 분산·계보 부재** | trade_log / trade_journal 분리, 단일 event log 없음, regime 태깅 0행, 학습 시간창 없음 | 학습 입력 출처 추적·정합 어려움 |
| S4 | **UTA 추상 없음** | binance_virtual/paper 가 executor 직접 분기 | 실거래 차단 정책 4중 산재, 확장 비용 |
| S5 | **엔진 선택 단순** | `max(analysis_score)` boost 후 — 포트폴리오·상관·regime 조건부 라우팅 미반영 | 동시 고상관 진입·regime 부적합 엔진 선택 |
| S6 | **LLM 비통합** | fire-and-forget advisor, 소견 체계화·주간 문서 없음 | "왜 나쁜지" 정성 분석 유실 |
| S7 | **사람 검토 주기 없음** | 고위험 변경 human gate·주간 문서 부재 | 자동 폭주 vs 방치 양극 |

### 1.3 보고서 정정 (검증)
- ❌ EventLog "reconstructor 가 paper_shadow join 제거" — `paper_shadow_log.json` 없음 + 참조 0건. **제거할 join 없음**. EventLog 가치는 *데이터 계보/Loop C* 이지 reconstructor 단순화 아님.
- ❌ IMP-235~238 채번 충돌 — 235(_KNOWN_ENGINES)·236(Loop A 가드) 이미 사용. **재채번**(§5).
- ⚠️ kelly "Beta-Binomial" 부정확 / "2318 PASS"→현 2330 / "다음=Step4"→Step4 는 P2 후퇴.

---

## 2. 목표 — 한 단계 업그레이드된 매매 파이프라인

현재: `스캔 → 엔진들 점수 → max 선택 → guard 산재 → 발주 → 로그 분산`.
목표(업그레이드): **읽기 → 판단 → staging → guard pipeline → 실행 → event log → 학습 → 자가발전** 의
일관 파이프라인. 각 단계가 명시적 컴포넌트 + 단일 이벤트 로그로 관측.

```
[읽기]   market_data + regime(1h trend×ADX, 동적) + multi-TF confluence + LLM scenario
   ▼     ← 업그레이드: regime 을 학습셀·엔진라우팅·파라미터셀 3곳에 일관 주입
[판단]   엔진 후보 점수 → weapon_weight(학습된 선택) → regime 조건부 라우팅 → 상관-aware 선택
   ▼     ← 업그레이드: max() 단순선택 → 포트폴리오/상관/regime 인지 선택
[staging] OrderStager (Trading-as-Git) → LLM 자가검수(소견) → 통과 시 push
   ▼     ← 신규: 모든 발주가 commit_hash + 검수 경유 (무검증 발주 0)
[guard]  GuardPipeline (15+ guard 미들웨어, 순서 env, 단일 토글)
   ▼     ← 업그레이드: 산재 if-block → 체인 미들웨어
[실행]   UTA Account (paper/testnet/[mainnet 차단]) — 정책 1회 검증
   ▼     ← 업그레이드: executor 직접분기 → Account 추상
[로그]   EventLog SSOT (append-only events.jsonl, 타입드)
   ▼     ← 신규: 분산 로그 → 단일 이벤트 스트림 (학습 데이터 계보 SSOT)
[학습]   3-loop: A 선택(weapon_weight) / B 파라미터(backtest grid+holdout) / C LLM 소견
   ▼     ← 본체: B 가 엉터리 수치를 backtest 로 정교화
[자가발전] daily 스케줄(A·B) + 주간 소견 문서 + 사람 승인 게이트(고위험)
```

---

## 3. 통합 로드맵 — 우선순위 (성능 본체 축 + 인프라 지지대)

### Track 1 — 성능 본체 (자가발전 정교화) ★최우선
| ID | 작업 | Loop | 상태 | 의존 |
|---|---|---|---|---|
| **R10-1** | backtest-live **parity** (simulator 에 weapon_weight + regime 주입) | — | ⏳ P0-0 | — |
| ~~R10-2~~ | ✅ Loop A 학습기 가드(상대중심화·시간창·합성키) = **IMP-236 완료** | A | ✅ | — |
| **R10-3** | **Loop B 파라미터 grid** (`CRYPTO_TH__<KEY>` hook 재사용) + best선정 | B | ⏳ | R10-1 |
| **R10-4** | Loop B **walk-forward holdout** (regime 분할, PF≥1.2 게이트) + `engine_params.json` 영속 | B | ⏳ | R10-3 |
| **R10-5** | A3 **ε-exploration** + cold-start N_warm(eligible 0 완화) | A | ⏳ | IMP-236 |
| **R10-6** | 견고 **daily 스케줄러**(C2 디스크멱등·C3 diff알림) — A·B 자동 | A·B | ⏳ | R10-1·3·5 |

### Track 2 — 학습 토대 인프라 (OpenAlice, 본체 지지)
| ID | 작업 | OpenAlice | ROI | 의존 |
|---|---|---|---|---|
| **R10-7** | **EventLog SSOT** `engine/event_log.py` (append-only, 타입드, mirror) | ① | 高(데이터계보·Loop C) | — |
| **R10-8** | **Guard Pipeline** `engine/risk/guard_pipeline.py` (15+ guard 미들웨어, 5+10 단계) | ② | 高(S2, 신규guard 비용↓) | — |
| **R10-9** | **Loop C 소견 종합기** + 주간 문서(`weekly_trade_review_YYYY-Www.md`) + human gate | (③변형) | 高(S6·S7, 주인님 아이디어) | R10-7, Compaction |
| **R10-10** | **Compaction** `engine/ai_native/compaction.py` (qwen LLM 비용↓) | ⑥ | 中(Loop C 비용) | — |
| **R10-11** | **Default+override** `default/` + `data/brain/` (Loop B 파라미터/소견 prompt) | ⑦ | 中 | — |
| **R10-12** | **UTA Account** `engine/execution/account.py` (정책1 Account 레벨 단일화) | ④ | 中(S4) | — |
| **R10-13** | **Connector Center** + **Tool Center**(MCP 노출) | ⑤⑧ | 中 | R10-7 |

### Track 3 — 매매 판단 업그레이드 (S5 — 읽기/선택 정교화) ★별도 설계 필요
| ID | 작업 | 비고 |
|---|---|---|
| **R10-14** | regime 동적 주입 일관화(학습셀·엔진라우팅·파라미터셀 3곳) | regime_cell(IMP-231) 확장 |
| **R10-15** | 엔진 선택 업그레이드: `max()` → regime 조건부 라우팅 + 상관-aware 포트폴리오 선택 | **서브에이전트 quant 설계 권장** |
| **R10-16** | Trading-as-Git staging + LLM 자가검수 (무검증 발주 0) | OpenAlice ③ 변형 |

---

## 4. Phase 시퀀싱 (성능 우선, 인프라 병행)

| Phase | 목표 | 항목 | 산출/검증 |
|---|---|---|---|
| **R10-P0** | 검증 토대 | R10-1 parity + R10-7 EventLog(병행) | parity 후 backtest=live 동작 + events.jsonl 7종 emit |
| **R10-P1** | **수치 정교화 본체** | R10-3 grid + R10-4 holdout + engine_params.json | 엉터리 SL → backtest holdout 으로 교정, PF≥1.2 게이트 |
| **R10-P2** | 학습 자동화 | R10-5 ε + R10-6 스케줄러 + R10-8 Guard Pipeline(병행) | A·B 일일 자동, guard 미들웨어 |
| **R10-P3** | 소견·관측 | R10-9 Loop C 주간문서 + R10-10 Compaction + R10-11 Default | 주간 소견 문서 + 사람 승인 게이트 |
| **R10-P4** | 판단 업그레이드 | R10-14·15·16 (regime 라우팅·상관선택·staging) | 읽기/선택 정교화 (별도 quant 설계) |
| **R10-P5** | 확장 인프라 | R10-12 UTA + R10-13 Connector/Tool | 추상화·MCP |

> **각 항목 = 단일 IMP·단일 플래그·테스트·REGISTRY 기록** (CLAUDE.md §0-E). default 활성화는 testnet 관측 후.

---

## 5. IMP 재채번 + 보고서 정정

- 사용중(이번 세션): **IMP-235**(_KNOWN_ENGINES 정합), **IMP-236**(Loop A 가드).
- OpenAlice 보고서의 "IMP-235~238" → **IMP-237 이후로 재채번**:
  - IMP-237 = R10-1 parity / IMP-238 = R10-3 Loop B grid / IMP-239 = R10-4 holdout / IMP-240 = R10-7 EventLog / IMP-241 = R10-8 Guard Pipeline … (착수 시 REGISTRY 에 순차 채번)
- EventLog 근거 정정: "reconstructor join 제거"(틀림) → "**데이터 계보 SSOT + Loop C 입력 + H3 시간창 토대**"로 가치 재정의.
- 채번 충돌·근거오류는 총괄 클로드(보고서 작성자)에게도 공유 권장.

---

## 6. 즉시 다음 액션

**R10-P0 시작 = R10-1 backtest-live parity (IMP-237).** 이유: Loop B(수치 정교화 본체)를 돌리려면
backtest 가 live 를 정확히 재현해야 함. parity 없이 grid 돌리면 in-sample 과적합 + live 괴리.
- simulator 후보 선택에 weapon_weight 적용(live `bot.py:1666` 미러) + snapshot regime 동적 주입 옵션.
- 검증: 동일 입력에서 backtest 선택 = live 선택, regime 셀 일치.
