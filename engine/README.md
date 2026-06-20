# engine/ — 매매과정 7계층 구조 + 엔진별 계획 인덱스

> 2026-06-19 7계층 nesting: 23개 평면 폴더 → 매매과정(Observe→…→Learning) 계층 폴더로 묶음.
> 트리만 봐도 **매매 흐름**이 보인다. import = `engine.<layer>.<pkg>.*`.

## 매매과정 흐름 (폴더 = 단계)

```
engine/
  observe/    ① 시장관측      analysis · scanner · regime · market_context
  decide/     ②③④ 시나리오·논거  signal · scenario · thesis · grade
  risk/       리스크 게이트     risk
  execute/    ④ 발주          entry · execution
  manage/     ⑤ 포지션관리     manage · monitor
  learn/      ⑦ 학습          review · ai_native
  infra/      인프라          common · state · policy · ops · notify · ws · backtest
  (직속 모듈: event_calendar · llm_advisor · macro_bias · macro_regime_provider ·
              microstructure_signal · time_utils — cross-cutting, 계층 무관)
```

흐름: `observe`(시장 관측) → `decide`(시그널·시나리오·논거) → `risk`(게이트) → `execute`(발주)
→ `manage`(보유·청산) → `learn`(귀속·자가발전). risk 는 decide↔execute 사이 안전 게이트.

## 2계층 문서 구조 (대표님 2026-06-19)
- **전역 = Phase**(`pipeline/improvements/PHASE_STATUS.md`+`phase/` 3뷰): 전체 시퀀싱. 엔진 상세 직접수정 X.
- **엔진 = `engine/<layer>/<pkg>/README.md`**: 그 엔진 업그레이드 계획(목적/구조도/설계/목표/완료/자료조사 running log).
- **순서**: 전역 phase 엔진지정 → 엔진 README 상세 → 작업 시 갱신 → 완료 phase DONE 반영.
- **자료조사**: 한 엔진 아이디어·자료는 그 엔진 README `## 자료조사·아이디어` 한 곳에만 날짜 누적(새 파일 금지).

## 엔진 → 컴포넌트 맵 + doc 상태

| layer/pkg | 컴포넌트 | 핵심 모듈 | doc |
|---|---|---|---|
| **observe/analysis** | ①시장분석·③지지저항 | confluence·zone_score·effective_breadth·cross_engine·sr_levels·zone_scenario | ✅ [README](observe/analysis/README.md) |
| observe/scanner | ①시장분석(데이터) | market_data·binance_live_client·us_market_client | ⬜ TBD |
| observe/regime | ①시장분석(레짐) | regime_classifier·macro_regime_provider | ⬜ TBD |
| observe/market_context | ①시장분석(맥락) | weapon_weights·tier mult | ⬜ TBD |
| **decide/signal** | ②차트패턴 ← **활성** | trend_pullback·breakdown·multi_tf·~50 엔진·engine_profile | ✅ [README](decide/signal/README.md) |
| decide/scenario | ④진입 | zone_scenario dispatch·scenario_queue | ⬜ TBD |
| decide/thesis | ④진입 | thesis_builder(생각→주문) | ⬜ TBD |
| decide/grade | 등급 | threshold_resolver·tier 분류 | ⬜ TBD |
| risk/risk | 안전 | risk_engine·kill_switch·kelly_sizing·correlation/duplicate guard | ⬜ TBD |
| execute/entry·execution | ④발주 | executor·binance_virtual·paper_broker·event_reduce_executor | ⬜ TBD |
| manage/manage·monitor | ⑤포지션관리 | position_monitor·chandelier_stop·청산/트레일 | ⬜ TBD |
| learn/review·ai_native | ⑦학습 | engine_profile·attribution·conviction·feature_ic·self_evolution·LLM | ⬜ TBD |
| infra/* | 인프라 | common·state·policy·ops·notify·ws·backtest | ⬜ 필요 시 |

> ⬜ TBD = 해당 엔진 업그레이드 착수 시 README 생성(빈 파일 남발 금지). 템플릿은 observe/analysis/README.md 참고.
