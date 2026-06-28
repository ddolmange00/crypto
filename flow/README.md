# flow/ — 매매흐름 엔진별 계획 문서 (중앙화 인덱스)

> 🗺️ **시스템이 어떻게 작동하나 한눈에 = [`SYSTEM_FLOW_MAP.md`](SYSTEM_FLOW_MAP.md)** (실 런타임 file:line +
> 단계별 사고과정 + 현재 미흡/부족 알고리즘). 엔진별 상세 계획은 아래 `<layer>/<pkg>/plan.md`.

> 2026-06-20: 엔진 소스 폴더에 흩어져 있던 계획 README 를 **flow/ 한곳으로 중앙화**.
> **2026-06-21 — engine 폴더 1:1 미러 규칙(대표님)**: flow 는 `engine/<layer>/<pkg>/` 폴더구조를 **그대로 미러**.
> 차이는 leaf 내용물뿐 — engine 엔 알고리즘 `.py`, flow 엔 그 자리에 **`plan.md`(계획→완료보고서) + `research.md`(자료조사)
> 2파일**. 즉 **`flow/<layer>/<pkg>/{plan,research}.md`**. 코드는 그대로 `engine/<layer>/<pkg>/`(소스 잡음 0).
> 매 leaf 작업: 자료조사(research.md)→구현계획(plan.md)→구현/감사·보완→검수→완성 시 plan.md 를 **완료보고서**로 갱신.
> (구 `flow/<layer>/<pkg>.md` 단일파일 규칙은 폐기 — 기존 4개 analysis/signal/scenario/monitor 는 폴더형으로 점진 이전.)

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

> **🔁 미러 스윕 진행상황·재개 = [MIRROR_SWEEP.md](MIRROR_SWEEP.md)** (22 leaf 체크리스트 + 루프 절차 + 재개 프롬프트, SSOT).

## 작업 방식 = Skeleton-First (대표님 /goal 2026-06-20)

> 목표(북극성): "이론적으로 최고의 정보로 만든, 세계 최고 수익률의 코인 선물 자동매매 시스템." 안전은 제약(코드 가드)이지 목표가 아니다.
> 권위 SSOT = `pipeline/board/PHASE_STATUS.md` §Work Method + `AGENTS.md` §Work Method. flow/ 는 그 뼈대 spine 의 엔진별 상세.

- **2단계**: Stage 1 = **이론적 완성**(뼈대=5컴포넌트 단일경로 설계+구현 + **살붙이기**=구현 엔진 점검·보완·보수·기능추가, 관찰모드 없이 실경로 갈아끼움) → Stage 2 = 이론 완성 *후* 실데이터로 세부 수치만 조정. ⚠️ 뼈대만으론 데이터 안 좋아짐 — 살붙이기 이론완성이 먼저(대표님 2026-06-21). **봇 = 연결/작동 체크 용 단발만 → 즉시 종료.**
- **슬라이스 절차**: `자료조사 → 구현계획 → 구현(갈아엎기) → 검수 → 보완 → 검수`.
  - **자료조사 = 설치된 검색 CLI 스택 최대 활용**: Exa(`mcporter call exa.web_search_exa`)→fetch(Exa/Jina)→blocked면 insane-search→다출처 종합 deep-research + 트위터/유튜브/GitHub/RSS(agent-reach, **read-only**). 검색결과=가설→실코드 대조.
  - **검수 = Codex(영역매칭 슬래시) + 자체 `/deep-review`·역할에이전트 ≥2 적대렌즈, 둘 다 가산** — 버그+개선아이디어 발굴이지 완료 차단 게이트 아님(S0만 즉시 차단). 상세 = AGENTS §Work Method.
  - 성능검증(AUC/IC/PF)은 전 컴포넌트 완성+봇 ON 후 "제일 마지막".

## 2계층 문서 구조 (대표님 2026-06-19, 위치 갱신 2026-06-20)
- **전역 = Phase**(`pipeline/board/PHASE_STATUS.md`+`phase/` 3뷰): 전체 시퀀싱 + 뼈대 spine 표 + 끊긴 배선 추적.
- **엔진 계획 = `flow/<layer>/<pkg>/plan.md`**: 그 엔진 대표 소개 + 업그레이드 계획 → 완료 시 완료보고서
  (목적/구조도/설계/목표/완료사항/감사보고서).
- **자료조사 = `flow/<layer>/<pkg>/research.md`**: 자료조사·생성적 아이디어·감사 findings 를 날짜로 누적.
- **순서**: 전역 phase 엔진지정 → research.md(조사) → plan.md(계획) → 구현/감사·보완 → 검수 → plan.md 완료보고서 → phase DONE.
- 생성적 아이디어 렌즈 매 슬라이스(feedback_generative_idea_lens_each_slice).

## 5 컴포넌트 ↔ 엔진계획 인덱스 (찾기용)

| # 컴포넌트 | 상태 | 엔진계획(flow/) | 설계 SSOT(pipeline/board/) | 코드(engine/) |
|---|---|---|---|---|
| **① 시장분석** | ✅ A→A' 완료 | [observe/analysis](observe/analysis/plan.md) | MARKET_ANALYSIS_OBSERVE_REDESIGN.md | observe/analysis·scanner·regime |
| **② 차트패턴/방향** | ✅ C-1~C-6 완료 | [decide/signal](decide/signal/plan.md) | SIGNAL_SCENARIO_REDESIGN.md | decide/signal(~50 엔진) |
| **③ 지지저항** | 🔵 이론 구현됨, family/IC 정교화 | [observe/analysis](observe/analysis/plan.md) | SR_OBSERVE_REDESIGN.md | observe/analysis(zone_score·sr_levels) |
| **④ 진입발주** | 🔵 ④-D′ 실교체 완료, 시나리오 상태머신·WS scalp 잔여 | [decide/scenario](decide/scenario/plan.md) | ENTRY_ORDER_REDESIGN.md, STEP4_NAMED_SCENARIOS_DESIGN.md | decide/scenario·thesis·grade, execute |
| **⑤ 포지션관리** | 🟢 출구엔진 빌드(~85-90%)·미러스윕 #12/#13 감사 S0/S1=0 (stale "DOC-ONLY" 정정) — 갭=시나리오 라우팅 소비 | [manage/manage](manage/manage/plan.md)·[manage/monitor](manage/monitor/plan.md) | POSITION_MANAGE_REDESIGN.md | manage/manage·monitor |

> ①과 ③은 둘 다 observe/analysis 엔진(코드 공유)이라 계획도 [observe/analysis/plan.md](observe/analysis/plan.md)
> 한 파일에 ① 슬라이스(A~E)·③ 슬라이스(R-1~)로 섹션 구분돼 누적된다.

## 엔진 → 계획 doc 상태 (전체)

| layer/pkg | 컴포넌트 | flow/ 계획 |
|---|---|---|
| **observe/analysis** | ①시장분석·③지지저항 | ✅ [observe/analysis](observe/analysis/plan.md) |
| observe/scanner·regime·market_context | ①시장분석(데이터/레짐/맥락) | ⬜ TBD(필요 시 flow/observe/…) |
| **decide/signal** | ②차트패턴 | ✅ [decide/signal](decide/signal/plan.md) |
| decide/scenario·thesis·grade | ④진입·등급 | ⬜ TBD |
| risk/risk | 안전 | ⬜ TBD |
| execute/entry·execution | ④발주 | ⬜ TBD |
| manage/manage·monitor | ⑤포지션관리 | ⬜ TBD |
| learn/review·ai_native | ⑦학습 | ⬜ TBD |

> ⬜ TBD = 착수 시 `flow/<layer>/<pkg>/` 폴더 생성(`research.md`+`plan.md` 쌍). 템플릿 = observe/analysis/{research,plan}.md 참고.
> 미러 스윕 진행: ✅ observe/analysis(2026-06-21 감사완료) → 다음 observe/market_context → scanner → regime → decide/… 순.
