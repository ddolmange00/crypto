# 세션 결과 — 지침 스택·도구·aibrain 전수 감사 + 저위험 수정 적용 (2026-07-02 19:39)

> 목표: 메인지침·서브에이전트 지침·작업도구(skills/CLI/커넥터/플러그인)·aibrain 연결의 전수 감사
> → 문제점 조목조목 + 해결안, 확정 결함(죽은참조·중복·모순)은 즉시 수정.
> 방법: read-only 감사 에이전트 4개 병렬 → findings 실코드 대조 → 수정 에이전트 3개 병렬 → 리드 검증.

## 1. 전체 판정

- **안전 바닥 = 클린 (S0 = 0).** 실거래 차단·킬스위치·심볼제한 경계는 지침 3층(wrapper·doctrine·prompt)과
  훅 기계화(PreToolUse/PostToolUse 등록·SSOT import 체인) 전부 정합.
- **문제의 본질 = "배선 없는 선언" + "역사 미분리".**
  ① aibrain 상속·동기화가 전부 자발적 read/cp 컨벤션(자동 로드 장치 0, drift 감지 0).
  ② 규칙 본체와 도입 이력이 미분리되어 자동 로드 지침의 **35~40%가 dead/dormant**(특히 Codex 일몰 서사 8회 중복).
  ③ 6~7월 폴더 재편(scripts/ 하위분류, project_brain 은퇴, aibrain 3버킷)의 참조 갱신이 누락 — 死경로 ~60곳.

## 2. 발견 수치 (감사 4렌즈 종합)

| 범주 | 수치 |
|---|---|
| 모순 | 9건 (상2: AGENTS "Codex available" 잔존 / "S0/S1 게이트" 자기모순) |
| 중복 | 20군, 개별 서술 ~60회 (최다: Codex 일몰 8회, "S0만 hard-block" 11회) |
| 죽은 참조 | 지침 6 + 프롬프트 44곳/9파일 + 커맨드·aibrain 10+ ≈ **60곳** |
| 자동 로드 부하 | CLAUDE.md+codex_delegation+MEMORY ≈ 74KB/세션, dead·dormant ≈ 35~40% (codex_delegation 단독 70%) |
| 서브에이전트 | 11:11 매핑 정상 · 실사용 2/11(safety-reviewer·researcher), 휴면 9/11 · no-Bash 역할에 실행지시 3건 |
| 도구 스택 | 커맨드 dormant 6(배너 정합)·alive 4 / 훅 2 등록·실효 / deepseek-r1:7b 실존 / codex MCP disable 정합 |
| 스킬 이중 등재 | root-cause-trace·safe-probe (프로젝트 fork판 vs 전역 symlink→aibrain 일반판, 세션 목록 2회 노출 실증) + thinking 라우터 2개 |
| aibrain | 상속 자동로드 장치 **0** · engine POLICY **역방향 drift**(CRYPTO판 P0가 마스터에 미환류) · 환류 LEDGER 6행(실작동) · 백업 git+tar 최신(단 오프사이트 0) |

## 3. 적용된 수정 (27건+, 전부 의미 불변·저위험)

### 지침 체인 (Fixer 1 — 9건)
- AGENTS.md:126 "S0/S1 gate" → "Only an accepted S0 hard-blocks" (M2 해소)
- AGENTS.md:128 "Codex is available" → 일몰 사실 + dormant playbook 명시 (M1 해소)
- HANDOFF_CODEX 루트경로 → docs/ (AGENTS:19·CLAUDE:24), AGENTS:523 shared/patterns → aibrain 실경로
- CLAUDE.md §6 완료 표 4행 정리
- CHECKS.md: /codex-* 필수 → /deep-review+/indie-review, aibrain_validate_state.py 강제 → pytest+import 게이트
- POLICY/APPROVAL: CHARTER.md(부재) → "CLAUDE.md §2 + AGENTS Highest-Priority Rules", PITFALLS → LESSONS.md
- codex_delegation.md 헤더에 섹션 상태 지도 1줄 (활성 §2.4·2.5·4·5·9 / 휴면 §0~3·6~8.5)

### 프롬프트·에이전트 (Fixer 2 — 44곳+/12파일)
- scripts/ 평면 死경로 → diagnostics/llm/viz/research 실경로 일괄 교정 (qa·blog×2·media·notion·doc-curator·researcher·doctrine·WORK·agents README)
- backlog SSOT 죽은 참조(project_brain/state/backlog·aibrain/state) → "REGISTRY 동결 + PHASE_STATUS 보드" 통일 (3 prompt + AUTHORITY.md)
- no-Bash 역할(doc-curator·notion-publisher·blog-writer)의 "실행하라" 지시 → "lead에 실행 위임" 문구화 (권한 불변)
- blog path-drift 자기모순 노트 정리, _SHARED_DOCTRINE에 /indie-review 1행 추가 (실운영 반영)
- 검증: `prompt_drift_audit.py` PASS, 잔존 평면경로 0

### 커맨드·훅·aibrain (Fixer 3 — 9건)
- goal.md §5 은퇴 경로(CHARTER/MISSION/STATUS/JOURNAL) → 현행 SSOT로 교체
- codex-review.md "git 아님" 교정, indie-review.md groq 잔재 → deepseek-r1 표준, self-improve.md mcp-registry 死참조 교체
- pretooluse_safety_gate.py SELF_PROTECT_EXACT에 `.claude/settings.local.json` 추가 (py_compile OK) — allowlist 무경고 확장 갭 봉합
- aibrain: guide/INDEX.md Dataview `FROM "library"` + 死링크 3건 교정, skills.index.json shared/→main/ 8건(JSON valid), START_HERE git 서술·templates 경로, README 버전 0.8.0

### 리드 검증
- AGENTS/CLAUDE/hook 실물 spot-check 정상. pytest -q 결과는 본 파일 하단 추기.

## 4. 잔여 — 대표님 결정 필요 (효과 큰 순)

1. **⭐ `~/.claude/CLAUDE.md` 전역 레이어 신설 + `@~/aibrain/main/instructions/MAIN.md` import** —
   상속 죽은링크(F-1)를 파일 1개로 구조적 해소. MAIN.md 42줄이라 비용 미미. 전 프로젝트 영향이라 승인 필요.
2. **codex_delegation.md 분할** — 휴면 Codex 운영론 ~210줄(70%)을 docs/ dormant로 이동, 활성 ~90줄만 자동 로드
   → 매 세션 ~20KB 절감. (상태 지도 배너는 임시 완충으로 이미 적용.)
3. **AGENTS.md 다이어트 80KB→~45KB** — 설치기록·미설치 후보표·Capability Map 이력 서사를 TOOLING_LEDGER로 분리.
4. **일몰 서사 8회 → 1 SSOT** + **행동원칙 3벌(0-계열/P1~P10/15원칙) 통합** 여부.
5. **스킬 이중 등재 해소** — root-cause-trace·safe-probe: (a) 프로젝트판 삭제+aibrain symlink 단일화(특화 사례는 LESSONS로)
   vs (b) 프로젝트판 유지. 현행 fork 방치가 최악. thinking 라우터 2개도 동일 결정.
6. **engine POLICY 역drift 환류** — CRYPTO판 P0(의도우선)를 aibrain 마스터에 반영 (SYNC 계약 복원).
7. **우선순위 명문화 2건** — MAIN "최소 변경" vs CRYPTO "갈아엎기"(M6), P10 "선택 대기" vs 능동 파트너(M5).
8. **paper 역할 재서술(M4)** — CLAUDE §2 "paper=오프라인 전용" vs 실운영 "paper=메인넷가격 섀도우 기본" (안전정책 표라 승인 필요).
9. **permissions**: `Bash(git checkout *)` 무프롬프트 allowlist(미커밋 변경 파기 가능) 축소 여부.
10. **휴면 9 에이전트** 처리(backtester/qa 실배선 vs blog계열 dormant 라벨), quant-REFUTE named 렌즈 정형화.
11. **정책3(kill_switch 우회) 기계화 부재** — 훅 룰 6종에 미포함(현재 검수 의존). 의도 확인.
12. **aibrain 오프사이트 백업 0** — git remote 없음 + tar 동일 디스크. 원격 사설 repo 권장.
13. **F821 위생 3건** (alt_gate.py Any ×2, binance_virtual.py OrderQueryResult — 런타임 무해 실증) — engine/ 경계라 이번 범위 제외.
14. **전역 플러그인 오염** — vercel/fiftyone/huggingface/duckdb 60+ 무관 스킬이 crypto 세션 상시 노출.

## 5. aibrain 작동방식 판정 (질문 회신)

**설계 방향(일반형=aibrain SSOT / 구체형=프로젝트, LEDGER 환류 추적)은 올바름. 실작동 증거도 있음**(stockbot이
/indie-review·안전훅 흡수, INTAKE 가동, 백업 최신). **그러나 배선이 전부 사람 의존이라 3가지가 구조적으로 샘:**
① 상속 미로드(MAIN.md를 읽게 하는 장치 0) ② 복사 배포 drift(이미 engine 역drift·스킬 이중등재 발생)
③ 참조 무결성(개편 당일 기준 死링크 4건+). 처방 = 전역 CLAUDE.md @import(①) + symlink 배포 확대(②) +
pre-commit 참조 체커 1개(③). git 서브모듈·인라인 복제는 비권장(분석 근거는 감사 원문).

## 6. 검증 게이트

- 코드 변경 = 훅 1줄(py_compile OK)뿐, engine/ 무접촉.
- prompt_drift_audit.py PASS · skills.index.json JSON valid · 죽은참조 잔존 rg 검사 0 (은퇴 아카이브 파일 내 자기참조 제외).
- pytest -q: 전체 실행에서 FAILED 3건 → 개별 재실행 시 2건(test_ladder_execute·test_maker_order_registry) PASS
  = 라이브 봇 동시-writer flaky(기지 패턴). 잔존 1건 `test_crypto_env_governance` = `.env`의 래더 플래그 3종
  (LIMIT_ORDER/PAPER_RESTING_SIM/PENDING_MAKER_LIFECYCLE, 6/29 P3에서 의도 ON)이 테스트 허용목록 미등록 —
  **본 세션과 무관한 기존 불일치**(.env·테스트·거버넌스 모듈 무접촉 확인). → 잔여 #15로 등재.

(잔여 #15) **env 거버넌스 허용목록 갱신** — 래더 3플래그가 의도 ON이면 `find_disallowed_crypto_env_keys`
허용목록에 등재, 아니면 플래그 OFF. tests/ 영역이라 이번 경계 밖 — 다음 세션 1분 수정감. → **2차에서 해소(§7)**

---

## 7. 2차 실행 (대표님 승인 1·2·3·4 + 최종 목표 지시 — 같은 날 저녁)

**대표님 최종 목표(북극성, 메모리 user_goal_model_independent_quality 성문화):** Fable 모드 종료 후에도
일반 Opus·새 프로젝트·새 세션에서 동일한 급의 사고·작업 품질 재현 — 품질을 모델이 아니라 하네스에 박는다.

### 적용 내역
1. **전역 레이어 신설(승인 1)** — `~/.claude/CLAUDE.md` 작성: `@~/aibrain/main/instructions/MAIN.md` import
   (상속 죽은링크 F-1 구조 해소, 전 프로젝트 자동 주입) + 품질 하네스 5항(skeleton-first·적대검수·사고스킬
   라우팅·능동직진·증거기록) + "프로젝트 delta 우선" 충돌 규칙(M6 해소).
2. **Codex 스택 완전 제거(승인 2 — "당분간 안 씀, 없애자")** — codex_delegation.md 삭제 → 활성 내용만
   `.claude/rules/review_stack.md`(79줄) 신규 SSOT로. codex-* 커맨드 5개 + gpt-structure 삭제, .mcp.json
   codex 제거, 활성 문서 ~20개 참조 현행 스택(/deep-review + /indie-review + S0만 ChatGPT-웹)으로 갱신.
   부활 시 git 이력에서 복원. → 자동 로드 컨텍스트 ~28KB→~8KB.
3. **AGENTS.md 다이어트(승인 3)** — 80,086→45,000B(881→531줄). 이력 서사는 `pipeline/board/TOOLING_LEDGER.md`
   (신설, 무손실)로 이동. 안전 불변식(Highest-Priority·Endpoint Allowlist·Non-Negotiable Safety) 보존 검증.
4. **번들(승인 4)** —
   - 스킬 이중 등재 해소: 도메인 사례→LESSONS.md 이관 + 일반화 교훈→aibrain 병합 후 프로젝트판
     root-cause-trace·safe-probe·thinking-model-router 삭제. **세션 스킬 목록에서 이중 등재 소멸 실증.**
   - engine POLICY 역drift 환류: P0(의도우선)·P5 플래그 규율·LOOP 4블록을 aibrain 마스터에 일반화 병합,
     P10을 능동직진으로 정렬(M5 해소). aibrain 커밋 1f07f3c.
   - M4 paper 재서술: CLAUDE §2 paper 행 = "섀도우 기본 러너(메인넷 REST 가격 페이퍼 + resting LIMIT 시뮬)".
   - settings.local.json: `git checkout *` → `git checkout -b *` 축소, disabledMcpjsonServers 정리.
   - env 거버넌스: 래더 3플래그 `_ENGINE_EXTRA_KEYS` 등재 → 거버넌스 테스트 PASS(#15 해소).
   - F821 3건 해소(alt_gate Any, binance_virtual OrderQueryResult top-level import·순환없음 확인) →
     ruff F821 clean, W-0005 close 가능.
   - aibrain MAIN.md·START_HERE에 최종 목표 성문화.
5. **aibrain 원격 사설 백업 완료** — auto 모드 분류기가 신규 원격지 전체 push를 차단(정상 동작)하여
   대표님이 `!` 직접 실행 → `https://github.com/ddolmange00/aibrain` **PRIVATE 확인**(gh repo view 실측,
   pushedAt 2026-07-02T11:31Z). 오프사이트 백업 갭(감사 F-D) 해소.

### 검증
- prompt_drift_audit PASS · deep-review.js node --check OK · 활성 문서 codex 잔존 0(경로명 ~/.codex/skills 제외)
- CLAUDE §2 실거래 차단 표·AGENTS 안전 3절 보존 spot-check 완료 · 스킬 이중 등재 소멸 실증
- pytest 전체: FAILED 2건(test_paper_mode_no_leg2·test_executor_not_blocked_when_maker_disabled) —
  **본 세션 무관 확정**: ①동일 2건이 1차 전체 실행(코드 무변경 시점)에도 실패 ②개별·파일쌍 실행은 모두 PASS
  = 전체 스위트에서만 발현하는 기존 테스트 순서-의존 오염 ③거버넌스 분류 함수는 런타임 호출자 0(테스트 전용)
  이라 이번 코드 수정이 봇 동작에 영향 불가. env 거버넌스 테스트는 수정 후 PASS.

(잔여 #16) 테스트 순서-의존 오염 격리 → **§8에서 해소.**

---

## 8. 3차 실행 (잔여 5건 — 대표님 "마저 진행" 지시)

1. **kill_switch 우회 기계화** — `safety_invariant_check.py`에 `kill_switch_gate_unwired` 룰(앵커 4점:
   kill_switch 정의 2 + risk_engine 진입배선 + position_monitor 청산배선 — 사라지면 error, PostToolUse 훅이
   편집 직후 자동 감지) + kill_switch.py 수정 시 PreToolUse ask. 음성 테스트(배선 제거 시뮬)로 발화 검증.
   의미적 약화는 정적 한계 명시 — review_stack 검수 도메인 유지.
2. **quant-REFUTE named 렌즈** — `quant-reviewer` agent + `pipeline/prompts/quant_reviewer.md` SSOT 신설
   (수식·부호·lookahead=S0·fee/slippage·표본/과적합·귀속·div0/NaN 렌즈). 2-lens 표준 = safety-reviewer +
   quant-reviewer로 review_stack에 성문화. prompt_drift_audit PASS. 에이전트 목록 라이브 등록 확인.
3. **휴면 에이전트 처리** — 블로그 4종 dormant 라벨(frontmatter), backtester/qa 사용 시점을 review_stack·
   README에 배선(회귀=qa, 수치=backtester, 수식=quant-reviewer 역할 구분). 로스터 = 12 agents.
4. **전역 플러그인 정리** — 프로젝트 settings.json에서 vercel/fiftyone/huggingface/duckdb 4종 프로젝트-수준
   비활성(github·context7 유지, 타 프로젝트 무영향). 다음 세션부터 무관 스킬 ~60개 소거.
5. **#16 테스트 오염 근치** — 근본원인 = `bot.py:43` `load_dotenv(override=True)`가 `import bot` 테스트
   ~29개 경유로 실 .env를 os.environ 전역 주입; 6/29 ON된 래더 플래그 4종만 conftest 기존 격리 픽스처(~25개)
   에서 커버 누락. 수정 = conftest autouse 격리 픽스처 +23줄(assert 약화 없음, 활성경로 테스트 setenv 우선
   유지). **전체 pytest 5,813건 전건 PASS(EXIT=0)** + 3-파일 재현 경로 리드 재검증 PASS.
   장기 근치 후보(범위 밖 기록): 테스트 환경에서 bot.py dotenv 로드 skip 구조.

**이로써 감사 잔여 결정 사항 전부 종결.** 미해결로 남긴 것 없음.
