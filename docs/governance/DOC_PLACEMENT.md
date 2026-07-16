---
type: board
status: active
updated: 2026-06-27
tags: [crypto, governance, placement]
---

# DOC_PLACEMENT — 새 파일(문서·코드)은 어디로 가는가 (증식 방지 규칙)

> 작성: 2026-06-27 (REPO_CONSOLIDATION_PLAN Phase 2). 목적: "문서가 정리 안 되고 계속 생긴다"의 근본 = 관심사별 SSOT 부재 → 이 표로 못박는다.
> 갱신: 2026-06-27 Phase D (FILE_ORG_OBSIDIAN_DESIGN §5) — frontmatter **의무화** + **코드 파일 배치 규칙** 추가.
> **철칙: 새 doc 이 아래 SSOT 중 하나에 귀속되지 않으면 만들지 않는다.** (별도 폴더·중복 시스템 신설 금지.)
> 갱신: 2026-07-16 — **V3 재구축 기간 문서 체계** 편입(아래 §V3 재구축 SSOT). 설계 권위 flow_V2 → 01_flow_V3 이관, 감시 진입점 = `01_flow_V3/PLAN.md`.

## ★ V3 재구축 SSOT (2026-07-16 — cutover 전까지 이 절이 최우선)

> 재구축 캠페인(`00_auto_trade` 코드 + `01_flow_V3` 설계) 기간 동안 **아래가 최상위 권위**다. flow_V2/trade는 라이브 V2로 **cutover 전까지 참조·유지**(삭제 금지)하되, 목표 설계 권위는 아니다. 대표님 대화(2026-07-16): "설계 권위 01_flow_V3 이관 · 감시 진입점 = 01_flow_V3/PLAN.md."

| 무엇을 쓰나 | 어디에 (SSOT) |
|---|---|
| **V3 목표 설계·로드맵·진행 (⭐ 감시 진입점)** | **`01_flow_V3/PLAN.md`** — 재구축 board. Phase 체크리스트·다음 슬라이스. **대표님이 매일 여는 단일 진입점** |
| V3 층별 목표(최종형태) | `01_flow_V3/<NN_*>/Goal.md` |
| V3 층별 계획(슬라이스 체크리스트) | `01_flow_V3/<NN_*>/plan.md` — 슬라이스는 이 파일에 날짜 섹션 추가(**새 파일 X**) |
| V3 층별 자료조사(이중트랙) | `01_flow_V3/<NN_*>/research.md` — 조사 누적(**새 파일 X**) |
| V3 생산 코드 | `00_auto_trade/src/auto_trade/<layer>/` (11 package) |
| V3 계약 테스트 | `tests/auto_trade/<layer>/` |
| 슬라이스 완료 증거·검수 findings | `pipeline/results/session_<날짜>_<주제>.md` (기존 규칙 그대로) |

**★ 루프 산출 착지 규칙 (코덱스/그록 서브에이전트 강제 — lead 가 검문):** 조사→`<NN>/research.md` · 계획→`<NN>/plan.md` · 진행 갱신→`PLAN.md` 체크박스 · 완료 증거→`pipeline/results/`. **+예외 1: 대표님 액션 필요 건의 = 루트 `건의사항.md`**(2026-07-17 대표님 신설 — 설치·지침개선·승인 요청 비동기 채널, 매 루프 시작 시 확인). 이 5곳 밖 새 파일 금지. 대표님 감시 = 매번 같은 자리 diff.

**flow_V2 위상(강등):** `flow_V2/SYSTEM_FLOW_MAP.md`·`flow_V2/ENGINE_DESIGN_INDEX.md`는 **라이브 V2 운영 설계 참조**로 유지(cutover 전 삭제·이관 금지). V3 목표 설계 권위 아님.

### V3 폴더 번호 지도 (목표형 — cutover에 완성, 대표님 2026-07-16)

> **철칙: 번호 폴더 = 껍데기(sort 순서용), import 패키지는 그 안 `src/`.** Python 모듈명은 숫자로 시작 못 함(`05_config`는 import 불가) → 번호 폴더는 `NN_name/src/name/` 패턴으로만 코드를 담는다(`00_auto_trade/src/auto_trade/`가 표준).

| # | 폴더 | 정체 | 현 위치 |
|---|---|---|---|
| **00**_auto_trade | 봇 코드 SSOT | 있음 |
| **01**_flow | 설계·로드맵·캠페인 | 현 `01_flow_V3` (cutover 후 `_V3` 제거) |
| **02**_dashboard | 웹 대시보드 UI (로직은 00, 여긴 진입점) | 신규(현 `dashboard/`=V2) |
| **03**_telegram | 텔레그램 러너·명령 진입점 (로직은 00) | 신규(현 `bot_app/`=V2) |
| **04**_docs | 문서·거버넌스·화이트페이퍼 | 현 `docs/`+`whitepaper/` |
| **05**_config | 설정 | 현 `config/` |
| **06**_data | 매매·관측·학습 데이터 | 현 `data/` |
| **07**_ops | 운영·진단·분석 스크립트 | 현 `scripts/`+`ops/` |
| **08**_tests | 테스트 | 현 `tests/` |
| **09**_pipeline | 작업보드·세션결과·검수·intake | 현 `pipeline/` |
| **10**_archive | 은퇴물 | `flow_V2`·`trade`·`project_brain`·`pinescript`·`colab`·`reports`·`viz` |

**실행 규율 (라이브 봇 안전 — 대표님 판정):**
1. **지금**: V2 라이브 폴더(`trade`·`bot_app`·`config`·`flow_V2`·`dashboard` 등)는 **무손상 유지**. 번호 rename 0. 위 지도는 **기록만** — V3 폴더가 새로 생길 때 이 번호를 따른다.
2. **설계·조사 완료 후**: 봇 off → `00_auto_trade` 알고리즘 구현.
3. **cutover**: V3가 V2 대체 → V2 폴더 `10_archive`로 이관/삭제 + 위 번호 전면 완성. import 패키지 rename은 이 시점 일괄(§6).

## 관심사별 단일 SSOT

| 무엇을 쓰나 | 어디에 (SSOT) | 형식 |
|---|---|---|
| 목표 아키텍처·로드맵·운영도리·안전불변식 | **V3 재구축 = `01_flow_V3/PLAN.md`** (위 §V3 재구축 SSOT) · 라이브 V2 = `flow_V2/SYSTEM_FLOW_MAP.md` (cutover 전 참조) | 재구축 기간 = V3 우선 |
| 진행상태·**큰 주제** 다음작업·완료 로그 | `pipeline/board/phase/{PROGRESS,DONE,DETAIL}.md` | PROGRESS=**큰 주제만**(텔레그램·API·Wave·알파). 엔진 슬라이스 금지 |
| **trade 엔진 전체 설계·캠페인 인덱스** | **`flow_V2/ENGINE_DESIGN_INDEX.md`** | 엔진 본진 우선순위·폴더 지도 (2026-07-14) |
| **trade 엔진 세부 작업 통합 큐** | **`flow_V2/ENGINE_DESIGN_INDEX.md`** | 잔여·defer 전표 Track A~F (실행 큐 SSOT) |
| **trade 층별 근거 plan/research/result** | **`flow_V2/<NN_*>/`** | 슬라이스 증거·장문 (재구축 후) |
| 작업방식·거버넌스(문서배치·완료게이트·정리계획) | `docs/governance/` | 규칙 doc |
| 엔진별 계획·설계·자료조사 (구 engine 시대) | `flow/<layer>/<pkg>/` | 이주 완료 분은 flow_V2·trade/DESIGN 우선 |
| **지시 1건 활성 작업기록(설계계획→구현)** | `pipeline/tasks/YYYY-MM-DD_<slug>.md` | **임시 scratch — 완료시 distill 후 삭제** |
| 세션 결과·증거 | `pipeline/results/session_<날짜>_<주제>.md` | 세션당 1개 |
| 외부자료 마이닝 기록 | `pipeline/material_intake/` + `~/aibrain/guide/LEDGER.md` | intake 레코드 + 흡수 매핑 |
| 영속 사실(교훈·선호·결정) | memory 파일(자동 recall) | 사실당 1개 원자 파일 |
| 교차프로젝트 지식·스킬·도구 | `~/aibrain/`(guide·main·domains 3버킷) | 활용가이드 + 공용키트 + 도메인지식 + 흡수원장(guide/LEDGER) |
| backlog 이력 | `pipeline/board/REGISTRY.md`(동결) | append-only 아카이브 |
| 범용 행동도리·가드 | `AGENTS.md` + `project_brain/engine/POLICY.md`·`APPROVAL.md` | 도리 SSOT |
| 정적 레퍼런스(아키텍처 historical) | `docs/`(architecture·strategy historical 스냅샷) | 읽기전용 참고 |
| **재사용 지식(참고문헌·리서치·매매법 조사)** | `~/aibrain/domains/invest/crypto/{references,research}` | 프로젝트엔 포인터만, 지식 본체는 aibrain |
| **렌더된 시각화 산출물(.html·.svg·.png 다이어그램/차트)** | `docs/architecture/` + 그 README 표 등록 의무 | **루트 금지.** 같은 주제=기존 파일 **갱신**(신설 X), 세대교체 시 구본 삭제 |

## 신규 doc 결정 트리

1. **대표님 지시 1건 작업 시작?** → `pipeline/tasks/<날짜>_<slug>.md` 생성(설계계획→구현 기록). **완료시 distill(설계→flow·증거→results·Phase→board) 후 삭제.**
2. **trade 엔진 방향·캠페인?** → `flow_V2/ENGINE_DESIGN_INDEX.md` 먼저 → 세부 `flow_V2/<NN_*>/plan.md` 누적. **새 파일 X.**
3. 목표 아키텍처·로드맵? → `flow_V2/SYSTEM_FLOW_MAP.md`. **큰 주제** 진행(텔레그램·대시보드 분리·Wave)? → `pipeline/board/phase/PROGRESS.md` (**엔진 슬라이스 디테일 금지**).
4. 세션 결과? → `pipeline/results/session_*` 1개.
5. 외부자료? → material_intake + 흡수원장. 영속 교훈/결정? → memory.
6. 위 어디에도 안 맞음 → **만들지 마라**(임시면 `/tmp`).

## Frontmatter 표준 (Obsidian/Dataview 색인 — 신규 .md **의무**)

**신규 .md 는 상단 YAML frontmatter 필수**(Phase D 2026-06-27 — 권장→의무). 이게 Obsidian Dataview 쿼리 키 = 탐색 자동화. frontmatter 없는 신규 .md 는 색인 누락 → 증식·미아의 원인.
```yaml
---
type: design | task | result | board | reference | research   # 문서 종류 (필수)
status: active | done | dormant | superseded                  # 생애상태 (필수)
component: observe/analysis | decide/signal | ... (해당 시)     # flow 엔진 매핑 (선택)
updated: YYYY-MM-DD                                            # 필수
tags: [crypto, ...]                                            # 필수
---
```
- **의무 범위**: `pipeline/`·`flow/` 신규 .md. **예외(frontmatter 면제)**: 코드 디렉터리 co-located `README.md`, `docs/` 정적 레퍼런스, `.claude/` 커맨드·룰·에이전트(자체 형식), 루트 `CLAUDE.md`/`AGENTS.md`/`Home.md`.
- 탐색 허브 = 루트 `Home.md`(MOC). Dataview 설치 시 활성 tasks·flow 설계·최근 results 자동표.
- frontmatter 없어도 폴더/mtime 기반 Dataview는 동작하나, **신규 문서는 위 키를 반드시 채운다**(서브에이전트 포함).
- PostToolUse hook(`posttooluse_pycheck.py`)이 규정 폴더 밖 신규 .md 생성을 **경고**(강제 아님, 알림) — 아래 §코드/문서 배치 위반 경고 참조.

## 코드 파일 배치 (신규 .py — Phase D 2026-06-27)

> 코드도 문서처럼 "아무데나"를 막는다. 레이어별 SSOT 폴더가 있다.

| 무엇 | 어디에 (SSOT) |
|---|---|
| 도메인 로직(관찰·레벨·전략·진입·리스크·집행·관리·학습·인프라) | **`trade/<layer>/`** (observe·levels·strategy·entry·risk·execute·manage·learn·infra) — Wave 1~5 완주 후 `engine/` 소멸 |
| 앱/런타임(텔레그램 봇·스캔 루프 오케스트레이션) | `bot_app/` (Phase C) |
| 운영·분석·진단 스크립트 | `scripts/<category>/` (analysis·research·ops·diagnostics·llm·viz — Phase B) |
| 테스트 | `tests/` (`test_<대상>.py`) |
| 설정 | `config/` |
| 공유 유틸 | `utils/` |
| **루트** | **엔트리포인트(`main.py`·`bot.py`·`backtest.py`) + 설정만.** 새 `.py` 를 루트에 두지 않는다. |

- 새 스크립트는 접두어/관심사에 맞는 `scripts/<category>/` 에 둔다(루트·flat 금지 — Phase B 가 해소한 것을 재오염하지 말 것).
- 새 도메인 모듈은 해당 `trade/<layer>/` 하위. import 경로 = `trade.<layer>...` / `scripts.<category>...` / `bot_app...`. **`engine.` import 신설 금지.**

## 가지치기 정책 (증식 억제)

- **`pipeline/results/`**: 세션결과는 누적된다. **분기마다** 6개월 초과분을 `pipeline/results/_archive/<YYYY-Q#>/` 로 이동(삭제 아님). ⚠️ 이동 전 `rg -l "results/session_<파일>" --glob '!_archive/**'` 로 참조 확인(참조 있으면 보존). git 추적이라 가역.
- **`flow/`**: 패키지당 1파일 유지. 새 슬라이스는 그 파일에 날짜 섹션 추가(새 파일 금지).
- **`docs/` 겹침**: 활성 설계는 `pipeline/board`가 canonical. `docs/{architecture,strategy,reviews}` 는 **historical 참고**로만(활성 작업 두지 말 것).
- **재사용 지식은 aibrain 이관(2026-07-04)**: 참고문헌·리서치·매매법 조사(구 `docs/REFERENCES_100.md`·`docs/research/`)는 `~/aibrain/domains/invest/crypto/{references,research}` 백과사전으로 이관 완료. 프로젝트엔 살아있는 최신(flow 설계·코드)만 — 구현에 녹은 지식자료는 프로젝트에 남기지 않고 aibrain에서 꺼내 쓴다. 중복은 aibrain README ⭐핵심에 in-place 통합(새 파일 금지).
- **시각화 산출물(.html 등)**: 같은 주제(예: "매매 파이프라인 다이어그램")는 **1~2개 유지** — 새 그림이 필요하면 기존 파일을 갱신하고, 표현방식이 달라 신설했으면 superseded 구본을 삭제한다(git 가역). 2026-07-03 기준 파이프라인 시각화가 5개까지 증식했던 것이 반면교사(hook이 .md만 감시해 .html이 사각지대였음 — hook 확장으로 봉합).

## 은퇴된 시스템 (다시 만들지 말 것)

- `project_brain/state·knowledge`(자율 OODA 뇌 인스턴스·306 ideas) = 2026-06-27 은퇴(`~/CRYPTO_project_brain_archive_20260627.tar.gz`). backlog/journal/idea 시스템 **재신설 금지** — 위 SSOT로 대체됨. `project_brain/engine`(도리)만 유지.
- brain-tooling 스크립트(aibrain_dashboard·daily_briefing·aibrain_validate_state·aibrain_manifest·activation_readiness·install_dashboard_hook) = 삭제(git 복구가능). 재생성 금지.
