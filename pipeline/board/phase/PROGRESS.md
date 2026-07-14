---
type: board
status: active
updated: 2026-07-14
tags: [crypto, phase, progress, big-theme-only]
---

# Phase PROGRESS — 큰 주제만 (1페이지)

> **이 파일 = 전체 프로젝트의 “큰 주제” 보드만.**  
> 세부 엔진 슬라이스·수식·defer 표·세션 디테일 **금지** (그건 아래로).
>
> | 무엇 | 어디 (SSOT) |
> |---|---|
> | 시스템 설계·운영 도리·P0~P6 | `flow_V2/SYSTEM_FLOW_MAP.md` |
> | **trade/ 엔진 전체 설계 인덱스** | **`flow_V2/ENGINE_DESIGN_INDEX.md`** |
> | **엔진 설계+작업 큐** | **`flow_V2/ENGINE_DESIGN_INDEX.md`** (§8) |
> | 엔진 층별 근거 plan/research/result | `flow_V2/<NN_*>/` |
> | 완료 로그 | [DONE.md](DONE.md) |
> | 옛 상세·디테일 포인터 | [DETAIL.md](DETAIL.md) |

---

## 지금 큰 줄기 (2026-07-14)

| # | 큰 주제 | 상태 | 디테일 SSOT |
|---|---|---|---|
| 1 | **trade/ 재구축 (Wave 1~5)** | ✅ 완주 (engine/ 소멸) | `flow_V2/README.md` · 각 `result.md` |
| 2 | **파이프라인 뼈대 (시나리오 공장)** | 🔶 슬라이스 A~G0 1차 ✅ · **운영 정합(생산·소비) 잔여** | `flow_V2/ENGINE_DESIGN_INDEX.md` · `03_strategy_scenario/` |
| 3 | **관리 21 · 손익 비대칭** | 🔶 핵심 동적 ✅ · residual/운영 이슈 | `flow_V2/06_manage/` · ENGINE Track B |
| 4 | **크립토 전용 대시보드** | 🔶 1차 분리·개편 완료 (`dashboard/` :9102) | `ops/dashboard.md` · `dashboard/` |
| 5 | **전략 알파 팩토리** | ⬜ **최후** (뼈대·관리 완주 후) | ENGINE Track E · 대표님 2026-07-14 |
| 6 | **텔레그램 알림 UI · 오류 문구 sweep** | ⬜ 대기 | 마감 라인 |
| 7 | **Stage-2 paper 실측** | 🔶 표본 게이트 통과 · prior 정책 보류 | ENGINE Track D |

---

## 엔진 우선순위 (대표님 2026-07-14 확정 — 알파보다 뼈대)

```
① 어떤 전략을 꽂아도 잘 꺼내 씀 (StrategySpec → 시나리오 공장 소비)
② 시나리오 생성·1/2차·확증·큐 정합 완주
③ 포지션관리 비대칭 완주 (수익 길게 · 손실 최소)
④ 그 다음에야 기존 전략 보완 / 알파 추가 / 전략별 레버 분배
```

> 전략별 레버·알파 팩토리 = **성적 관측 후 · 마지막**.  
> 세부 Track ID = `flow_V2/ENGINE_DESIGN_INDEX.md` only.

## 마감 라인 (UI·운영 — 엔진 본진과 별개)

```
Wave 5 ✅ · 대시보드 🔶 · 텔레그램 ⬜ · 알파 ⬜(최후)
```

---

## 로드맵 P0~P6 (한 줄)

| | 상태 | 잔여(큰 것만) |
|---|---|---|
| P0~P2 · P4 · P5 | ✅ | Stage-2 실측만 (P2) |
| P3 | 🔶 | 전략 risk budget · F4 heat (데이터/다심볼 조건) |
| P6 | 🔶 | F5 다거래소 · F11 거대함수 (트리거 시) |

상세 F#/슬라이스 = `flow_V2/SYSTEM_FLOW_MAP.md` Part B·D. **여기 복붙 금지.**

---

## 다음 (대표님 확인용 — 주제 단위만)

1. **엔진 본진(우선):** 시나리오 도면 생산·소비 정직 (NO PLAN/export) + 관리 residual  
2. **운영:** paper 봇 ON · 포지션 카드/풀브리핑 정합  
3. **나중:** 전략 보완·알파 · 전략별 레버 (성적 본 뒤) · 텔레그램  

---

## 작성 규칙 (에이전트·클로드 공통)

1. **PROGRESS에 쓰지 말 것:** file:line, pytest 줄 수, 함수명, B1/B2 슬라이스 표, env 키 나열, deep-review 에이전트 수.  
2. **큰 주제 상태만** ✅/🔶/⬜ 와 **한 줄 포인터**.  
3. 세부 계획·잔여 = 해당 `flow_V2/<폴더>/plan|result.md` 에 append.  
4. 시스템 횡단 설계 변경 = `SYSTEM_FLOW_MAP.md`.  
5. 세션 증거 = `pipeline/results/session_*` (여기 장문 금지).

갱신: 2026-07-14 — 엔진 우선순위 록 (뼈대·관리 ≫ 알파; 전략별 레버는 성적 후).
