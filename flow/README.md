# flow/ — 매매흐름 엔진별 계획 문서 (중앙화 인덱스)

> 2026-06-20: 엔진 소스 폴더에 흩어져 있던 계획 README 를 **flow/ 한곳으로 중앙화**(대표님 — "각 엔진 폴더에
> readme 면 찾기 힘들다"). 구조 = **`flow/<layer>/<pkg>.md`**(engine 소스 미러 — 레이어 폴더 안에 pkg 파일):
> `flow/observe/analysis.md` · `flow/decide/signal.md` · `flow/decide/grade.md` …. 코드는 그대로
> `engine/<layer>/<pkg>/`, **계획 문서만** flow/ 로 분리(소스 잡음 0).

## 매매흐름 (코드 = engine/<layer>/<pkg>, import = engine.<layer>.<pkg>.*)

```
observe/  ① 시장관측      analysis · scanner · regime · market_context
decide/   ②③④ 시나리오·논거  signal · scenario · thesis · grade
risk/     리스크 게이트     risk
execute/  ④ 발주          entry · execution
manage/   ⑤ 포지션관리     manage · monitor
learn/    ⑦ 학습          review · ai_native
infra/    인프라          common · state · policy · ops · notify · ws · backtest
```
흐름: observe → decide → risk(게이트) → execute(발주) → manage(보유·청산) → learn(귀속·자가발전).

## 2계층 문서 구조 (대표님 2026-06-19, 위치 갱신 2026-06-20)
- **전역 = Phase**(`pipeline/improvements/PHASE_STATUS.md`+`phase/` 3뷰): 전체 시퀀싱.
- **엔진 계획 = `flow/<layer>/<pkg>.md`**(구 `engine/<layer>/<pkg>/README.md` — 2026-06-20 flow/ 이전):
  그 엔진 업그레이드 계획(목적/구조도/설계/목표/완료/자료조사 running log).
- **순서**: 전역 phase 엔진지정 → flow/ 엔진계획 상세 → 작업 시 갱신 → 완료 phase DONE 반영.
- **자료조사·아이디어**: 한 엔진 자료는 그 `flow/<layer>/<pkg>.md` `## 자료조사·아이디어` 한 곳에 날짜 누적
  (새 파일 금지). 생성적 아이디어 렌즈 매 슬라이스(feedback_generative_idea_lens_each_slice).

## 5 컴포넌트 ↔ 엔진계획 인덱스 (찾기용)

| # 컴포넌트 | 상태 | 엔진계획(flow/) | 설계 SSOT(pipeline/improvements/) | 코드(engine/) |
|---|---|---|---|---|
| **① 시장분석** | ✅ A→A' 완료 | [observe/analysis](observe/analysis.md) | MARKET_ANALYSIS_OBSERVE_REDESIGN.md | observe/analysis·scanner·regime |
| **② 차트패턴/방향** | ✅ C-1~C-6 완료 | [decide/signal](decide/signal.md) | SIGNAL_SCENARIO_REDESIGN.md | decide/signal(~50 엔진) |
| **③ 지지저항** | 🔵 **활성**(R-1~R-3) | [observe/analysis](observe/analysis.md) | SR_OBSERVE_REDESIGN.md | observe/analysis(zone_score·sr_levels) |
| **④ 진입발주** | 🔵 **설계착수**(order-path codex_req) | [decide/scenario](decide/scenario.md) | ENTRY_ORDER_REDESIGN.md | decide/scenario·thesis·grade, execute |
| **⑤ 포지션관리** | 🔵 **설계착수**(manage codex_req) | [manage/monitor](manage/monitor.md) | POSITION_MANAGE_REDESIGN.md | manage/manage·monitor |

> ①과 ③은 둘 다 observe/analysis 엔진(코드 공유)이라 계획도 [observe/analysis.md](observe/analysis.md)
> 한 파일에 ① 슬라이스(A~E)·③ 슬라이스(R-1~)로 섹션 구분돼 누적된다.

## 엔진 → 계획 doc 상태 (전체)

| layer/pkg | 컴포넌트 | flow/ 계획 |
|---|---|---|
| **observe/analysis** | ①시장분석·③지지저항 | ✅ [observe/analysis](observe/analysis.md) |
| observe/scanner·regime·market_context | ①시장분석(데이터/레짐/맥락) | ⬜ TBD(필요 시 flow/observe/…) |
| **decide/signal** | ②차트패턴 | ✅ [decide/signal](decide/signal.md) |
| decide/scenario·thesis·grade | ④진입·등급 | ⬜ TBD |
| risk/risk | 안전 | ⬜ TBD |
| execute/entry·execution | ④발주 | ⬜ TBD |
| manage/manage·monitor | ⑤포지션관리 | ⬜ TBD |
| learn/review·ai_native | ⑦학습 | ⬜ TBD |

> ⬜ TBD = 착수 시 `flow/<layer>/<pkg>.md` 생성(빈 파일 남발 금지). 템플릿 = observe/analysis.md 참고.
