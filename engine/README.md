# engine/ — 엔진별 설계·업그레이드 계획 인덱스

> 2계층 문서 구조(대표님 2026-06-19):
> - **전역 계획 = Phase** (`pipeline/improvements/PHASE_STATUS.md` + `phase/` 3뷰) — 전체 시퀀싱(어느 엔진을
>   언제 업그레이드할지). 전역 phase 짤 때 엔진 계획문서를 직접 수정하지 않는다.
> - **엔진 계획 = `engine/<name>/README.md`** — 그 엔진의 *업그레이드 방향 계획*(목적/구조도/설계계획/목표/
>   완료/자료조사·아이디어 running log). **그 엔진을 실제 작업할 때** 이 파일을 갱신한다.
> - **순서**: 전역 phase 가 "지금 엔진 X" 지정 → 엔진 X README 가 상세 계획 보유 → 작업하며 엔진 README
>   갱신 → 완료가 전역 phase(DONE)에 1줄 반영.
>
> **자료조사·아이디어 규약**: 한 엔진의 아이디어·자료수집은 **그 엔진 README 의 `## 자료조사·아이디어` 섹션
> 한 곳에만** 날짜로 누적한다(새 파일 남발 금지 — [[AGENTS.md#Material Idea Intake]]). 방대한 자료 1차정리용
> 임시 파일은 만들 수 있으나, 바로 해당 엔진 README + phase 로 fold 후 임시파일 폐기.

## 엔진 → 컴포넌트/계층 맵 + doc 상태

> 5컴포넌트(대표님 멘탈모델): ①시장분석 ②차트패턴 ③지지저항 ④진입발주 ⑤포지션관리.
> 7계층(코드 뼈대): Observe→Scenario→Thesis→Risk→Execution→Manage→Learning (+UI/Ops/Infra). 지도=[[ARCHITECTURE_MAP_2026-06-17]].

| 엔진 폴더 | 컴포넌트 | 계층 | 핵심 모듈 | doc |
|---|---|---|---|---|
| **analysis** | ①시장분석·③지지저항 | Observe | confluence·zone_score·effective_breadth·cross_engine·sr_levels·zone_scenario·regime입력 | ✅ [README](analysis/README.md) |
| **scanner** | ①시장분석 | Observe(데이터) | market_data·binance_live_client·us_market_client·event/earnings/social | ⬜ TBD |
| **regime** | ①시장분석 | Observe(레짐) | regime_classifier·macro_regime_provider | ⬜ TBD |
| **market_context** | ①시장분석 | Observe(맥락) | weapon_weights·tier multipliers | ⬜ TBD |
| **signal** | ②차트패턴 | Scenario | trend_pullback·breakdown·multi_tf·setup_primitives·34 엔진 | ⬜ TBD |
| **scenario** | ④진입발주 | Scenario | zone_scenario dispatch·scenario_queue·thesis_type | ⬜ TBD |
| **thesis** | ④진입발주 | Thesis | thesis_builder(생각→주문 다리) | ⬜ TBD |
| **entry** | ④진입발주 | Execution(진입) | entry facade | ⬜ TBD |
| **execution** | ④진입발주 | Execution | executor·binance_virtual·paper_broker·event_reduce_executor | ⬜ TBD |
| **risk** | (안전) | Risk | risk_engine·kill_switch·kelly_sizing·correlation/duplicate guard | ⬜ TBD |
| **manage** | ⑤포지션관리 | Manage | 청산/트레일/부분익절/회복 오케스트레이션 | ⬜ TBD |
| **monitor** | ⑤포지션관리 | Manage | position_monitor·chandelier_stop | ⬜ TBD |
| **grade** | (등급) | Scenario/Grade | grade·tier 분류 | ⬜ TBD |
| **review** | ⑦학습 | Learning | engine_profile·attribution·conviction·feature_ic·self_evolution | ⬜ TBD |
| **ai_native** | ⑦학습 | Learning/LLM | action_executor·context_builder·LLM 관리층 | ⬜ TBD |
| **ws** | (인프라) | Infra | binance_ws_client·fast_path_runner (default OFF) | ⬜ TBD |
| **backtest** | (검증) | — | backtester | ⬜ TBD |
| **notify** | (UI) | UI | telegram·telegram_bot | ⬜ TBD |
| **scanner/common/state/policy/ops** | (인프라) | Infra/Ops | 공용 유틸·상태·정책·외부시스템 | ⬜ 필요 시 |

> ⬜ TBD = 해당 엔진 업그레이드 착수 시 README 생성(템플릿 아래). 전부 미리 만들지 않는다(빈 파일 남발 금지).

## 엔진 README 템플릿

```markdown
# engine/<name>/ — <엔진 한 줄 정의>

> 컴포넌트: <①~⑤> · 계층: <Observe~Learning> · 전역 phase: [[PHASE_STATUS]] §<현 트랙>

## 1. 목적
<이 엔진이 시스템에서 푸는 문제 1~2줄>

## 2. 구조 (모듈 맵)
| 모듈 | 역할 | 상태(라이브/observe/미배선) |
|---|---|---|

## 3. 설계·업그레이드 계획
<A→A' 방향. 상세 설계문서 있으면 링크([[...]]). 빠진 개념·알고리즘.>

## 4. 목표
<측정 가능한 완료 기준(예: conviction AUC>0.55, 회귀0, Codex S0/S1=0).>

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|

## 6. 자료조사·아이디어 (running log — 새 파일 금지, 여기 날짜로 누적)
### YYYY-MM-DD
- <자료/아이디어 + 출처 + routing(apply now / phase defer / reject)>
```
