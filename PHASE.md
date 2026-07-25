---
type: board
status: active
updated: 2026-07-20
tags: [crypto, phase, roadmap, ssot]
---

# CRYPTO_PROJECT — 제품 전체 작업 계획

> **역할:** 대표님이 확인하는 제품 전체 순서·현재 단계·승격 조건의 단일 SSOT.
> V3의 슬라이스 순서와 계층별 구현 계약은 [`01_flow_V3/PLAN.md`](01_flow_V3/PLAN.md)와
> `01_flow_V3/<NN_layer>/plan.md`만 소유한다. 이 파일에는 세부 슬라이스를 복제하지 않는다.
> 대표님 지시별 수행 여부는 [`01_flow_V3/CHECKLIST.md`](01_flow_V3/CHECKLIST.md)에서 확인한다.

## 1. 현재 실행 커서

| Field | Value |
|---|---|
| Active Phase | **Phase 2 — V3 단독 paper-shadow 검증·수익 게이트 (운영 cutover 07-20 05:04, 대표님 지시)** |
| Immediate next task | V3 단독 데이터 누적·라이브 관찰 + 일일 다이제스트 등 후속 알림 슬라이스 |
| V3 target runtime | `paper-shadow @ mainnet public data` (주문·서명 코드 0) |
| V2 cutover state | 운영 cutover 완료(07-20 05:04) — V2 봇 중단 · V2 코드는 `5dbc104`로 전면 purge(대표님 지시 선집행) |
| Mainnet/live trading | 영구 차단 — 공개 시장데이터 읽기만 허용 |
| Phase update source | 실코드 + `python3 -m pytest` 결과 + `pipeline/results/session_*` |

Phase 1(V3 이론적 완성)은 2026-07-20 완료됐고(§4 게이트 7/7), 같은 날 05:04 대표님 지시로 V3 단독
운영 cutover가 이뤄졌다(V2 봇 중단). 이후 07-20 대표님 지시로 V2 코드·데이터·테스트가 `5dbc104`로 전면
purge됐다. 최신 증거 = 슬라이스 42 전체(a~j) 완결·M9-a/b/c 학습
귀인 완결(`1bb4e22`·`87d3df6`)이고, 현재 `tests/auto_trade` **`3315 passed`**(2026-07-25 lead 실행 —
07-25 청산/성장 슬라이스 B1·A·B + scenario_store db-lock·Layer-0 reaper 반영본)다.
잔여 계약은 `01_flow_V3/PLAN.md`와 `01_flow_V3/08_manage/plan.md`가 소유한다.

## 2. 문서 권위와 읽는 순서

```text
PHASE.md
  제품 전체 순서 · 현재 Phase · 진입/완료/승격 조건

└─ 01_flow_V3/PLAN.md
   현재 V3 실행 큐 · 횡단 계약 · 완료 증거 포인터

   └─ 01_flow_V3/<NN_layer>/plan.md
      계층별 세부 작업계약 · 열린 체크리스트

   └─ 01_flow_V3/<NN_layer>/{Goal.md,research.md}
      목표형 계약 · 채택 근거
```

- 구현 사실의 최종 권위는 현재 코드와 테스트다. 문서 의도·정적 등록·테스트 전용 배선·실제 runtime
  composition을 구분한다.
- 완료 증거는 `pipeline/results/session_*`, 과거 원문은 Git 이력에 둔다.
- `flow_V2/`는 역사 설계 문서다. 라이브 V2 코드(`trade/`·`bot_app/`·`bot.py`·`main.py`·`backtest.py`)는
  2026-07-20 커밋 `5dbc104`로 전면 purge됐다(대표님 지시 "V2 지워버리자"). V3 목표·진행 권위가 아니다.

## 3. 전체 승격 순서

| Phase | 목표 | 현재 판정 | 상세 |
|---|---|---|---|
| **1** | V3 단일 폐회로의 이론적 완성 | **✅ 완료 (2026-07-20)** | §4 게이트 7/7 · `01_flow_V3/PLAN.md` |
| **2** | paper-shadow 최종 검증·수익 게이트 | **진행 중** (cutover 07-20 05:04 · 데이터 누적) | 전 계층 완성 뒤 Stage 4 |
| **3** | V3 정본을 읽는 전용 Dashboard | 🟡 최소본 완료 · 전용 표면 대기 | 대시보드가 V3 store(`runtime.sqlite3`) 직독(cutover 동반) · 전용 재구축은 이월 |
| **4** | Telegram 알림·조회 관제 | 🟡 알림+조회 desk 구현 · 재시작 후 운용 | V3 알림 + `infra/telegram_desk.py` 명령(`/status`·`/positions`·`/today`·`/market`·`/news`·`/macro`·`/kill`·`/killclear`) · financial kill 원격 해제 없음 |
| **5** | V2 정리 | 🟡 V2 코드 purge 선집행(`5dbc104`) · 잔여 정리는 승인 후 | cutover는 07-20 05:04 완료 · V2 코드 삭제는 대표님 지시로 선집행됨 |

부분 코드나 테스트 존재만으로 Phase를 완료 처리하지 않는다. 완료 게이트와 실제 producer→consumer→runtime
배선을 모두 확인하고 대표님 승인 조건이 있는 단계는 승인 후에만 승격한다.

## 4. Phase 1 — V3 이론적 완성

### 목표

```text
Observe → Strategy → Scenario → Entry → Risk → Execute
                                      ↑          ↓
                                   Manage ← Position
                                      ↓
                                    Learn
```

mainnet 공개 시장데이터와 체결 스트림을 입력으로 사용하되, 모든 체결·보호주문·계좌 상태는 내부
paper-shadow 원장에서만 발생한다. 외부 주문·서명 adapter는 두지 않는다.

### 완료 게이트

- [x] 00~10 모든 계층의 필수 producer와 consumer가 단일 composition root에서 실제 연결됨 (M9-b로 09 원장 배선 완료 — LLM(M7)·O6 feed=Phase 2 이월, lead 판정 2026-07-20)
- [x] 전략별 detector → blueprint → watcher → trigger/invalidation → risk → shadow execution 1:1 추적 (18/18 ACTIVE·boot fail-closed 8불변식)
- [x] 진입·추가진입·축소·청산·보호주문이 승인된 06/07 단일 mutation 경로만 사용 (호출자 전수=app 4파일·service arch test 잠금)
- [x] 관리 soft facts·conviction·ADD·충돌 매트릭스와 learning 귀인이 닫힘 (42i-c/d/f/g·42j·M9-a/b/c)
- [x] restart·stale·gap·partial fill·unknown·kill TOCTOU에서 위험 증가 0 (시나리오별 회귀 테스트 전수 매핑)
- [x] `tests/auto_trade` 전체와 관련 아키텍처·안전 검사가 통과 (**2268 passed EXIT=0**, 2026-07-20)
- [x] 열린 항목이 `01_flow_V3/PLAN.md`와 계층 plan에만 존재하고 임시 task 문서가 누적되지 않음

> **Phase 1 완료 (2026-07-20)** — 감사·최종 판정 = [게이트 감사](pipeline/results/session_20260720_phase1_gate_audit.md) · [M9 완결·게이트 통과](pipeline/results/session_20260720_m9_attribution_phase1_close.md). 이월 항목(M6·M7·flow 이력·kill_exit 활성·O6·M10 잔여)은 PLAN·계층 plan에 기재.

## 5. Phase 2 — paper-shadow 검증·수익 게이트

- [ ] 전 계층 완성 후 nested walk-forward와 untouched holdout 실행
- [ ] 전략×regime×side×style 셀별 표본·net-R·payoff·비용·MDD 판정
- [ ] funding cost, KST 일일 경계, 02~06시 유동성, CPI/FOMC, stablecoin depeg 반영
- [ ] 배관 통과와 수익성 통과를 별도 판정하고 표본 부족을 실패와 구분
- [ ] 검증 결과로 임계 수치만 조정하며 미완성 구조를 성능값에 맞춰 되돌리지 않음

## 6. Phase 3~5 제품 표면과 cutover

- Dashboard와 Telegram은 V3 원장·상태의 read-only consumer다. 별도 매매 판단이나 주문 경로를 만들지 않는다.
- cutover는 V3 paper-shadow 진입점으로의 전환이며 mainnet 주문 활성화가 아니다(07-20 05:04 완료).
- **V2 코드 정리 선집행(2026-07-20):** cutover 후 대표님 지시("V2 지워버리자")로 `trade/`·`bot_app/`·`bot.py`·
  `main.py`·`backtest.py`·V2 데이터·테스트가 `5dbc104`로 전면 purge됐다. 보존 = `data/auto_trade_runtime`
  (V3 store)·`v2_perf_history.json`(성과곡선 소스)·`flow_V2/`(역사 문서). 이중 실행 0은 봇 중단으로 확보.
- Phase 5 잔여 = purge 후 stale 참조·문서 정리(본 감사 포함).

## 7. 변경 규칙

- 전체 제품 순서·Phase 완료 게이트: `PHASE.md`
- 대표님 지시별 수행 여부·상세 링크: `01_flow_V3/CHECKLIST.md` (파생 view, 계획 권위 아님)
- V3 중앙 실행 큐·현재 슬라이스·횡단 상태: `01_flow_V3/PLAN.md`
- 계층별 세부 계약·열린 일: `01_flow_V3/<NN_layer>/plan.md`
- 목표형·연구 근거: 같은 계층의 `Goal.md`·`research.md`에 누적
- 완료 증거: `pipeline/results/session_*`; 장문 과거 로그는 Git 이력
- 임시 작업 파일은 원칙적으로 만들지 않는다. 불가피한 경우 한 건만 두고 완료 즉시 위 SSOT에 흡수 후 삭제한다.
