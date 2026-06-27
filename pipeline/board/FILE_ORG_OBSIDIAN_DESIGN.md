# 파일 조직 + Obsidian 탐색 설계 (Design only)

> 작성: 2026-06-27. 트리거: 대표님 "bot_* 루트 산개·scripts 더미 정리 + 새 파일이 정제 위치에 + Obsidian 제대로 활용해 가독성·탐색성".
> **이 문서는 설계만.** 실행은 §6 단계별 대표님 승인 후. 코드 가드 4종 불변.

---

## 1. 진단 (측정, 2026-06-27)

| 영역 | 현황 | 판정 |
|---|---|---|
| **루트 `bot_*.py` 9개** | background_admin·commands_leaf·commands_state·loops·scan·scan_helpers·state·status·valuation. **23개 파일이 import** | 🔴 코드 산개 — 패키지화 필요(import 전수 영향) |
| **`scripts/` 139개 flat** | 서브폴더 0. 접두어: analyze 30·daily 5·verify/repair/render/llm/session… | 🔴 거대 더미 — 카테고리 서브폴더 |
| 문서 계층 | board/flow/tasks/results + DOC_PLACEMENT + 흡수원장 | ✅ 정리됨(이번 세션) |
| `engine/` | decide/execute/infra/learn/manage/observe/risk 7서브 | ✅ 잘 조직됨(모범) |
| 루트 `.obsidian` | **존재하나 미활용**(Home/Dataview 없음) | 🟡 vault 잠재력 미사용 |
| `reports/`(191)·`data/`(47) | 런타임 생성물 | ✅ 그대로(gitignore 대상 점검만) |

**원칙(대표님):** 폴더 과다 생성 지양 + 한 폴더 무정리 적체 반대 = **2-레벨 카테고리**(engine/ 처럼 의미단위 서브폴더, 그 안은 평평).

---

## 2. 코드 파일 조직

### 2-1. 루트 `bot_*.py` 9개 → `bot_app/` 패키지
앱/런타임 레이어(텔레그램봇 + 스캔루프 오케스트레이션)를 도메인 레이어(engine/)와 분리.

| 현재 | → 이동 |
|---|---|
| `bot_scan.py` | `bot_app/scan.py` |
| `bot_loops.py` | `bot_app/loops.py` |
| `bot_commands_leaf.py` | `bot_app/commands_leaf.py` |
| `bot_commands_state.py` | `bot_app/commands_state.py` |
| `bot_state.py`·`bot_status.py`·`bot_valuation.py`·`bot_background_admin.py`·`bot_scan_helpers.py` | `bot_app/{state,status,valuation,background_admin,scan_helpers}.py` |

- **`bot.py` 는 루트 유지**(엔트리포인트 `python3 bot.py` 불변) — `from bot_app import scan` 식으로 import.
- **`bot_app/__init__.py` 신설**.
- ⚠️ **영향: 23개 importer + tests/test_p8_bot_*** — `import bot_scan`→`from bot_app import scan` 일괄 치환(perl) 필요.
- **절차**: ① git mv 9개 → bot_app/ ② import 전수 치환 ③ `pytest -q` **전수 PASS** ④ bot import + main --health.
- 대안 명칭: `runner/`·`botcore/` — `bot_app` 권장(앱 레이어 의미 명확, `bot.py`와 비충돌).

### 2-2. `scripts/` 139개 → 카테고리 서브폴더 (2-레벨)
> ⚠️ **위험 재평가(2026-06-27 발견): scripts/ 는 heavily-imported 패키지다.** `from scripts.X import` 가
> **tests + engine 런타임 포함 ~40곳**에서 사용 (예: `engine/learn/review/weekly_review.py` →
> `scripts.p4_counterfactual_analytics`, `boot_audit_hook.py` → `scripts.crypto_ledger_audit` = **봇 런타임 의존**).
> ~28개 스크립트가 `scripts.X` 모듈로 import됨. 서브폴더 이동 시: ①각 서브폴더 `__init__.py` 패키지화
> ②`from scripts.X` → `from scripts.<cat>.X` **~40 import 사이트 갱신** ③스크립트 상호 import 갱신
> ④settings 권한·doc 경로 ⑤**전체 pytest + 봇 부팅**(런타임 import 깨지면 봇 안 뜸). = **🟠 高위험(설계의 "중"보다 상향)**.
>
> **권장: Phase B는 단독 집중 세션**(mega-세션 말미 강행 금지). 또는 안전 서브셋(아래 분류 중 *imported-as-package
> 아닌* 순수 standalone만 우선 이동, ~28 imported 모듈은 scripts/ 루트 유지). 카테고리(접두어 기반):

| 서브폴더 | 대상(접두어) | 예 |
|---|---|---|
| `scripts/analysis/` | analyze_*·진단분석 (~30+) | analyze_zone_score, analyze_early_exit |
| `scripts/ops/` | daily_*·run_*·restart·healthcheck·bot_ctl | daily_retro_*, restart_bot.sh |
| `scripts/diagnostics/` | verify_*·repair_*·safety_invariant_check·*_check | verify_policy_consistency |
| `scripts/llm/` | llm_*·ai_native 관련 | llm_action_ledger |
| `scripts/viz/` | render_*·dashboard·chart | render_trade_charts |
| `scripts/research/` | session_*·phase_*·backtest 분석·m1/scalp 실험 | session_bootstrap |
| `scripts/lib/` | 공유 헬퍼·import되는 것 | (import 영향 주의) |

- ⚠️ **영향**: 직접실행 경로(`settings.local.json` 권한, docs/CLAUDE 예시, cron/hook). 이동 후 그 경로 갱신.
- import되는 스크립트(다른 스크립트가 import)는 `scripts/lib/`로 별도 — 이동 시 import 영향 점검.
- **절차**: 카테고리별 git mv → 실행경로 참조 갱신 → 권한룰 갱신 → smoke(주요 스크립트 1회 실행).

> §2 둘 다 **코드 이동 = blast radius 큼** → 설계만. 실행은 §6 Phase B/C 승인 후 단계.

---

## 3. 문서 조직 (이번 세션 완료 — 유지·확인)

4계층 + 외부 지식창고로 이미 정리됨:
```
board/(phase 큰틀·거버넌스) → flow/<engine>/(엔진별 계획·설계·자료) → tasks/(지시 1건 작업) → results/(완료증거)
                                                                              + ~/aibrain/library/(지식·아이디어)
```
배치 규칙 = `board/DOC_PLACEMENT.md`. 추가 조치 없음. (docs/ = 정적 레퍼런스.)

---

## 4. Obsidian 탐색·가독성 설계 (연구 기반)

> 연구 확인(2026-06-27, Exa): 표준 = **MOC(Map of Content) 허브 + Dataview(SQL쿼리 동적 대시보드=stale 방지) + frontmatter/tags + 템플릿**. 루트 `.obsidian` 이미 존재 → vault 활성화만.

### 4-1. Vault = 레포 루트 (기존 .obsidian 재사용)
md만 그래프/링크 대상 — engine/*.py 등은 노이즈 안 됨. 별도 docs-vault 불요.

### 4-2. `Home.md` (루트 MOC = 단일 진입 허브)
열면 프로젝트 전체가 한눈에:
```markdown
# 🏠 CRYPTO_PROJECT Home
## 🎯 지금
- Phase 보드 → [[pipeline/board/PHASE_STATUS]]
- 남은 작업 → [[pipeline/board/STAGE1_REMAINING_PLAN]]
## 🔧 엔진 (flow) — 아래 Dataview 자동
## 📋 활성 작업 (tasks) — 아래 Dataview 자동
## 📊 최근 세션결과 — 아래 Dataview 자동
## 📚 지식창고 → ~/aibrain/library (외부 vault)
## 🗺️ 규칙 → [[pipeline/board/DOC_PLACEMENT]] · [[pipeline/board/PROJECT_FILE_INDEX]]
```

### 4-3. Dataview 동적 대시보드 (Home.md 내 — 수동 인덱스 불요, 항상 최신)
```dataview
TABLE status, updated FROM "pipeline/tasks" WHERE file.name != "README" SORT updated DESC
```
```dataview
TABLE component, status FROM "flow" WHERE type = "design" SORT component
```
```dataview
TABLE file.mtime AS 수정 FROM "pipeline/results" SORT file.mtime DESC LIMIT 10
```
→ 새 task/설계/결과가 생기면 Home이 **자동 반영**(대표님이 폴더 안 뒤져도 됨).

### 4-4. Frontmatter 표준 (Dataview 쿼리 가능하게)
모든 신규 .md 상단:
```yaml
---
type: design | task | result | board | reference | research
status: active | done | dormant | superseded
component: observe/analysis | decide/signal | ... (해당 시)
updated: YYYY-MM-DD
tags: [crypto, ...]
---
```
→ 이게 Dataview의 쿼리 키. **이것만 지키면 탐색이 자동화**됨.

### 4-5. 플러그인 (대표님 1회 설치)
- **Dataview** (필수 — 동적 대시보드). 설정→커뮤니티플러그인→제한모드 끄기→Dataview 설치·활성.
- (선택) **Templater**(신규 doc 템플릿 자동), **Folder Note**(폴더=개요노트).

### 4-6. 활용 팁
- **그래프뷰**: 태그/폴더 색상으로 board↔flow↔tasks 관계 시각화.
- **wikilink `[[ ]]`**: 설계문서끼리·flow↔board 연결 → 클릭 탐색.
- Home.md를 Obsidian 시작노트로 고정(설정→기본 새 탭).

---

## 5. 지침 업데이트 (새 파일이 정제 위치에 — 증식 방지)

1. **`DOC_PLACEMENT.md`에 frontmatter 의무화 추가** — 신규 .md = §4-4 frontmatter 필수(Dataview 색인).
2. **코드 파일 배치 규칙 신설**(DOC_PLACEMENT 또는 AGENTS): 도메인로직=`engine/<layer>/`, 앱/런타임=`bot_app/`, 운영·분석 스크립트=`scripts/<category>/`, 테스트=`tests/`. 루트엔 엔트리(main/bot/backtest)·설정만.
3. **(선택) PostToolUse hook 확장** — 새 .md가 규정 폴더 밖(루트·임의위치) 생성되면 경고(기존 `posttooluse_pycheck.py` 패턴). 강제 아닌 알림.
4. **서브에이전트 도리**: 산출물은 `pipeline/results/`(증거) 또는 지정 flow/tasks에만. 자유위치 .md 생성 금지(`ROLE_OUTPUT_CONTRACT` 보강).

---

## 6. 단계 실행계획 (설계만 — 각 Phase 대표님 승인 후)

| Phase | 내용 | 위험 | 가역 |
|---|---|---|---|
| **A. Obsidian 활성화** | Home.md MOC + Dataview 대시보드 + frontmatter 표준 문서화 | 🟢 무위험(md+config만, 코드 무관) | 완전 |
| **B. scripts/ 카테고리화** | ✅ **완료(2026-06-27)** — 143개(.py 139+.sh 4) → 6 서브폴더(analysis 46·research 38·ops 21·diagnostics 18·llm 15·viz 5). namespace package(__init__ 불요). import 3형태 전수 갱신(`from scripts.X`/`from scripts import X`/파일경로 로더) + sys.path root 계산 110파일 +1레벨 보정 + .sh cd·hook(safety_invariant_check 경로)·settings·운영지침 갱신. pytest EXIT=0·bot import·health ok·safety S0/S1=0 | 🟠 **高**(2-2 재평가) → 무사 완료 | git |
| **C. bot_app/ 패키지화** | 9개 → bot_app/ + import 23곳 치환 + pytest 전수 | 🟠 코드 리팩터 | git |
| **D. 지침 업데이트** | ✅ **완료(2026-06-27, `9a17cfc`+`88ede59`)** — DOC_PLACEMENT frontmatter 의무화+코드배치 규칙, ROLE_OUTPUT_CONTRACT 산출물위치, AGENTS placement 1줄, 루트 .md sprawl 경고 hook(대표님 승인). | 🟢 문서 | 완전 |

권장 순서: **A(즉효·무위험) → D(규칙 고정) → B → C**. A는 대표님이 Obsidian만 켜면 바로 효과.

---

## 부록: 권장 최종 트리 (요약)
```
CRYPTO_PROJECT/
├─ main.py · bot.py · backtest.py        (엔트리만)
├─ bot_app/                              (앱/런타임: scan·loops·commands·state…)  ★신설
├─ engine/<layer>/                       (도메인 로직 — 현행 유지)
├─ scripts/<category>/                   (analysis·ops·diagnostics·llm·viz·research·lib)  ★카테고리화
├─ config/ · tests/ · utils/
├─ pipeline/ (board · flow는 별도최상위 · tasks · results · material_intake · blog · decisions · weekly_trade_review)
├─ flow/<layer>/<pkg>/                   (엔진별 계획·설계·자료)
├─ docs/                                 (정적 레퍼런스)
├─ project_brain/engine/                 (휴면 도리만)
├─ Home.md                               (Obsidian MOC 허브)  ★신설
└─ reports/ · data/ (런타임)
```
