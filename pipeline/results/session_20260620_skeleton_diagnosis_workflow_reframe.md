# Session — 뼈대 진단 + Skeleton-First 워크플로 재정렬 (/goal)

> 2026-06-20. 대표님 /goal: 뼈대 연결성 진단 + phase/지침 문서를 skeleton-first·make-money·
> `자료조사→구현계획→구현→검수→보완→검수` 워크플로로 재정렬, observe-first/과잉안전 문구 삭제.

## Priority Snapshot
- ✅ **뼈대 진단 완료** — 메인 경로(REST)는 단일경로대로 이어짐. 진짜 "흩어짐"은 추적 문서 2개(flow 5컴포넌트 ↔ PHASE_STATUS R0~R7)가 서로 모름. 끊긴 배선 6건·이론공백 3건·깨진참조 4건 확정.
- ✅ **문서 ~28개 재정렬** — PHASE_STATUS skeleton-first 전면 재작성 + AGENTS/CLAUDE/codex_delegation/_SHARED_DOCTRINE/agents·prompts/project_brain/설계문서 observe-first·cohort·완료차단 게이트 삭제.
- ✅ **코드 가드 전부 보존** (대표님 결정): mainnet 실주문 차단·kill_switch·심볼제한·전략→Thesis 단일경로. AGENTS 24·PHASE 11·CLAUDE 8 hit 확인.
- ✅ **검증**: `prompt_drift_audit.py PASS`, 링크 유효, 깨진참조 정정, ENTRY_CORE_REBUILD superseded 이동.
- ➡️ **다음**: Stage 1 뼈대 작업 — ⑤ 포지션관리(DOC-ONLY 최대공백) + 끊긴 배선 W1~W3 봉합.

## Work goal
시스템 결함이 많은 상태에서 봇 구동 데이터 쌓기 무의미 → 먼저 (1) 뼈대 연결성 진단, (2) phase 문서 skeleton-first 재정렬, (3) 지침/에이전트 문서를 새 워크플로로 + observe-first/과잉안전 삭제.

## 진단 결과 (read-only, 3 서브에이전트 수렴)
### 뼈대 연결성
- 라이브 봇 메인 경로 = WIRED: `scanner.scan → 엔진평가+build_entry_decision → maybe_enqueue_scenario → scenario_queue → build_thesis(veto) → executor(risk+kill+sizing) → _monitor_loop → trade_logger/self_evolution`. file:line 연속 추적됨.
- **#1 흩어짐 = 추적 시스템 분리**: flow/ 5컴포넌트 A→A′ 캠페인 ↔ PHASE_STATUS Roadmap v4(R0~R7)가 상호 미참조 → PHASE_STATUS 가 spine 을 통합하도록 재작성으로 해소.

### 끊긴/엉킨/유령 배선 (Stage 1 봉합 대상 = 새 PHASE_STATUS §1-A W1~W6)
- W1 WS-scalp fast-path dead-end (bot_loops.py:542, scenario enqueue 부재 → 단일경로 미합류)
- W2 ⑤ scenario→관리 dead-on-arrival (Position.scenario_type 부재, engine/manage 미소비)
- W3 entry_params dead-link (bot_scan.py:1311, LLM 진입파라미터↔체결 귀속 끊김)
- W4 학습 폐회로=Kelly 1개 (weapon/engine_params no-op) — Stage 2
- W5 engine/manage/monitor 유령 모듈(preset_safety.py CLI 전용, 네이밍 혼선)
- W6 거대함수 3개 (_run_scan_once_impl~1244 / check_and_act~990 / _execute_signal_locked~663)

### 이론 미흡 Top 3
- ⑤ 포지션관리 DOC-ONLY(코드 0줄) — 최대 공백
- ③ 지지저항 forward AUC≈0.49 무변별 (단 성능검증=봇 ON 후 제일 마지막)
- ④ STEP4 named-scenario 상태머신 미결(필요/중복) + WS scalp 미적용

### 깨진 참조 4건 → 전부 정정
- ENTRY_CORE_REBUILD.md(삭제된 confluence_zone_map 지목) → superseded/ 이동 + 배너
- SR_OBSERVE §1 G1(ZoneStrength UNWIRED) → R-1 해소로 정정
- SR_ALGORITHM §5(select_style_sr 제거) → 미실행·보존결정 정정
- MARKET_ANALYSIS §8(signal_normalize.py) → market_state_score.py 로 정정

## Changed files (문서만, 코드 .py 무변경)
- **재작성**: `pipeline/improvements/PHASE_STATUS.md`(skeleton-first 2단계 보드, make-money 북극성, spine 표, W1~W6, 코드가드 4종)
- **AGENTS.md**: §Work Method(skeleton-first canon) 신설 / S0/S1 완료차단→S0-only / v3 Execution Plan→Skeleton-First Guardrails / Candidate Evaluation 격하 / delegation·skill·intake 정합
- **CLAUDE.md** §0(0-G S0-only 격하, SSOT=AGENTS Work Method 포인터; §2 정책1/2/3 보존)
- **.claude/rules/codex_delegation.md**(§3 codex_required→review-priority, §4 S0-only, §2.4 learning_loop 격하, §9 정합; Codex 역할분담·슬래시 유지)
- **pipeline/prompts/**: _SHARED_DOCTRINE.md + coder/qa/execution_safety_reviewer/material_idea_analyst/blog_reviewer/notion_publisher/media_planner/WORK_news_trading_integration (S0-only·observe/byte-identical 삭제)
- **project_brain/**: engine/LOOP.md(§⑤ VERIFY), CHECKS.md(게이트+표 셀) S0-only 격하 (POLICY/CHARTER/MISSION clean)
- **설계문서**: SR_OBSERVE/SR_ALGORITHM/MARKET_ANALYSIS 참조정정, superseded/ENTRY_CORE_REBUILD 배너, CONFLUENCE_ZONE_DESIGN(observe-first 3단 삭제·설계본문 보존), DAILY_RETRO_PLAN(§5 cohort 삭제·자동변경금지 보존)
- **flow/README.md**(작업방식 skeleton-first 섹션 + PHASE_STATUS 교차링크 + 5컴포넌트 표 실상태)

## 새 워크플로 canon (SSOT = AGENTS.md §Work Method, PHASE_STATUS §Work Method)
- 북극성 = "이론적으로 최고의 정보로 만든, 세계 최고 수익률 코인 선물 자동매매." 안전 = 제약(코드가드)이지 목표 아님.
- 2단계: Stage 1 뼈대(5컴포넌트 단일경로 설계+구현, 관찰모드 없이 실경로 갈아끼움) → Stage 2 살붙이기+사후 튜닝(봇 ON 후 임계 조정).
- 슬라이스: 자료조사(flow/) → 구현계획(flow/) → 구현 → 검수(버그+개선아이디어) → 보완 → 검수.
- 검수 = 버그+아이디어 발굴, 완료차단 게이트 아님. **S0(실거래누수/kill_switch 우회/lookahead)만 즉시 차단**, S1~S3은 보완 입력.
- 성능검증(AUC/IC/PF/net-R)은 전 컴포넌트 완성+봇 ON 후 "제일 마지막".

## Tests run and result
- `python3 scripts/prompt_drift_audit.py` → **PASS**
- 코드가드 보존 grep: AGENTS mainnet/RuntimeError/kill=24, PHASE_STATUS=11, CLAUDE=8 hit (유지)
- 잔존 완료차단 게이트 sweep → 전부 S0-only 새 문구로 격하 확인
- 코드(.py) 무변경 → pytest 불요

## Phase impact
PHASE_STATUS 가 skeleton-first 2단계 보드로 전환. 구 Phase 0~7/Roadmap R0~R7/Activation Board = git+REGISTRY+phase/DONE 보존(이력). active 다음 = Stage 1 (⑤ 포지션관리 + W1~W3 배선 봉합).

## 대표님 결정 (이번 세션)
- 안전 경계: 코드 가드(mainnet 차단·kill_switch) 보존, 워크플로 도리·문구 전부 삭제.
- 실행 범위: 전부 이번 턴 실행.

## Ideas found / Deferred
- ⑤-S0a (Position.scenario_type + manage 소비) = W2 와 동일, Stage 1 1순위.
- W6 거대함수 분할 = 위생, 컴포넌트 작업 중 동반.
- W4 학습 폐회로 확장 = Stage 2(봇 ON 데이터 의존).

---

## 추가 (2026-06-20 후속) — 자료조사·검수 스택 강화 + 자체 다관점 검수

대표님 추가지시: 자료조사 단계 = 설치된 검색 CLI 최대 활용 / 검수 단계 = Codex + 자체 에이전트로 꼼꼼·다관점.

### 실증 인벤토리 (Workflow wf_652f1884, 2-에이전트 라이브 재검증)
- **자료조사 스택(verified-now)**: Exa(`mcporter call 'exa.web_search_exa(...)'`/`web_fetch_exa`) · agent-reach 채널(web=Jina `r.jina.ai`, youtube=`yt-dlp --write-subs`, github=`gh search`, rss/v2ex/bilibili) · twitter-cli(**read-only**) · insane-search(blocked URL) · deep-research 스킬 · WebSearch/WebFetch · mcporter. reddit/linkedin 등 로그인 채널=off.
- **검수 스택**: Codex 6슬래시(/codex-review·-safety·-quant·-test·-redteam·/gpt-structure, 모델독립) + 자체 /deep-review(focus order-path/learning-loop/signal-side/general) + 역할 에이전트(safety-reviewer/qa/backtester, 맥락독립). Codex 일몰 ~2026-06-23.

### 박은 곳 (자료조사 + 검수 스택)
- AGENTS.md §Work Method step1(자료조사 스택+순서+Bash 라우팅)·step4(검수 영역매칭 슬래시+Codex다운시 deep-review+≥2 적대렌즈, 둘 다 가산)
- pipeline/prompts/_SHARED_DOCTRINE.md §②-A(검색스택 사용순서+researcher Bash 라우팅)
- PHASE_STATUS.md §Work Method step1/step4 미러, flow/README.md §작업방식 미러
- pipeline/prompts/researcher.md(자료조사 주역 — 검색스택 라우팅 포인터, researcher=WebSearch/WebFetch 한정)

### 자체 다관점 검수 (Workflow wf_560d598c, 3 적대렌즈→종합) + 반영
- verdict: **S0/S1=0, hallucinated 도구 0, 코드가드 4종 무손상, 4계층 일관.** apply-now 3건 전부 반영:
  - C1(S2): flow 엔진문서(monitor/scenario/signal) §목표·빌드의 폐기된 observe-first/데이터게이트/S0-S1=0 게이트 잔재 = 이전 턴 sweep 누락(README만 갱신) → skeleton-first 로 정리(최고위험 codex_required 게이트·코드가드·§완료/running-log 과거기록은 보존)
  - C2(S3): flow/README `mcporter exa…` → `mcporter call exa…`
  - C3(S3): `yt-dlp --write-sub` → `--write-subs` (AGENTS·_SHARED 2곳)
- defer(C5): orchestrator.md §1-C + SESSION_EXECUTION_FLOW.md K3 에 검색스택 포인터 1줄(하위권위·SSOT 커버, 기능갭 아님 — 다음 문서정리 슬라이스).

### 검증
- `prompt_drift_audit.py` PASS · yt-dlp/mcporter 교정 확인 · 현재-원칙 observe-first 잔존 0(running-log 과거기록만 보존) · 코드(.py) 무변경.

---

## 추가 (2026-06-20 후속2) — `/goal` 명령어 보강

대표님 지적: `/goal`이 "기존 세팅이랑 다르게 부실". 진단(현 `.claude/commands/goal.md` 84줄 vs qiaomu 원본 SKILL.md 9902B):
(A) 원본 풍부함 누락 — Quality Bar·Anti-patterns·모호과제 numbered-choice 인터뷰·discovery/risk 분류·"첫 출력=placeholder 없는 copy-ready"·references/lint 연계. (B) 6/16 파일이라 오늘 skeleton-first 재정렬 미반영(2단계·슬라이스·자료조사/검수 스택·make-money·S0-only).

**보강(`.claude/commands/goal.md` 재작성)**: §1 discovery/risk 분류 + §2 8항목(placeholder 금지) + §3 numbered-choice 인터뷰(AskUserQuestion) + §4 코드가드+skeleton-first(안전=제약·S0-only) + §6 슬라이스 절차(자료조사 검색스택·검수 Codex+자체) + §8 Quality Bar/Anti-patterns + §9 copy-ready + qiaomu references/lint 포인터.

**검수(Workflow wf_dac12e82, 2렌즈→종합)**: **S0/S1/S2=0, 코드가드 무손상, 참조 전부 실존(0-A 검증), canon 정합.** apply-now=lint 실행 연계 1줄(반영, goal.md 자체는 메타-템플릿이라 lint 제외 명시). reject 2(Strong Examples·이중언어 생략=의도적 타당). verdict=PASS.
