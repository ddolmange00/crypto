# Material Intake — Claude Code 서브에이전트/지침 정교화 (Hermes/supergoal 계기)

## Source

- Date: 2026-06-08
- Source type: `paste` / `link`
- Source path or reference: ① X 게시물(Nous Research "Hermes Skills Hub 691 skills" 주장) + 링크 `github.com/robzilla1738/supergoal` ② 대표님 2차 투척 = Claude Code Sub-Agent/Multi-Agent 리소스 레포트(VoltAgent/rahulvrane/zhsama/wshobson, 공식 docs, Reddit, observability)
- User request: "이거 참고하고 전문 에이전트 소환해 웹검색으로 Claude Code 스킬·플러그인·효율화를 싹 조사 → 크립토 지침 업데이트 방향 계획 수립"
- Sensitivity: `public`

## Source Summary

- **Key point (출처 정정 — 0-D):** 게시물의 "Nous Research Hermes Skills Hub 691개 스킬"과 링크 `robzilla1738/supergoal`은 **서로 다른 물건이며 주장이 과장됨.**
  - `supergoal` = 개인(robzilla1738) MIT 단일 스킬("심층계획 `/supergoal` → 자율실행 `/goal`", 3-strike 재시도+로컬메모리). Nous Research·Hermes와 무관. 별 175.
  - 진짜 Hermes Hub는 별개(`NousResearch/hermes-agent` + hermeshub.xyz): 번들 ~80개/17카테고리, 검증 커뮤니티 ~22개. "691"은 docs 근거 없음. **Hermes 스킬은 Hermes Agent 전용**(Claude Code 직접 설치 대상 아님).
- **Evidence:** WebFetch(github.com/robzilla1738/supergoal, hermes-agent.nousresearch.com) + WebSearch. 멀티에이전트 워크플로(에이전트 29, 토큰 2.1M, 11분, runId wf_ed00d728-6ca): 내부실측 4 + 웹조사 7 + 후보검증 18.
- **Limits/uncertainty:** 외부 repo 별/커밋수는 조회 시점값. 외부 도입(Tier 3)은 모두 대표님 승인 게이트 대상이라 본 계획에선 "보류/참조"로만 둠.

## Project Relevance

- **Active Phase fit:** 인프라/거버넌스 정교화(런타임 매매로직 불변). aibrain `7-Q Cleanup/Observability`·메타거버넌스 성격. PHASE_STATUS 변경 없음.
- **Affected modules or docs:** (신규) `.claude/agents/`, `.claude/hooks/`, `.claude/settings.json` hooks 블록 / (수정) `.claude/rules/codex_delegation.md`, `AGENTS.md` / (참조·재사용) `scripts/safety_invariant_check.py`(이미 FORBIDDEN_EXECUTION_HOSTS·LIVE_FLAG_RE·ROUND_ORDER_RE 보유 — 확인됨), `pipeline/prompts/*.md`(11역할 실존), `pipeline/orchestrator.md`, `pipeline/results/ROLE_OUTPUT_CONTRACT.md`.
- **Existing local pattern to reuse:** 11 역할프롬프트 + 3단 검수 도리(Claude→Codex→GPT) + S0~S3 게이트 + CHECKS.md impact-class. **이미 글로 정교함 — 부족한 건 "강제"뿐.**
- **Conflicts with current code or policy:** 없음. 단 외부 마켓플레이스 통째 설치는 §Dependency Discipline(승인필요)·공급망·blind-spot 중복으로 **reject**. 실거래 차단/시크릿 정책은 본 계획이 *강화*함.

## 핵심 진단 (4개 내부실측 만장일치)

> **모든 거버넌스가 "문서·명예 규율"뿐이고, Claude Code 네이티브 강제 레이어가 0이다.**
> `.claude/agents/` 없음 · hooks 0 · 프로젝트 skills 없음 · MCP는 codex 단 1개 · permissions는 Bash 3줄.
> → 가장 임팩트 큰 업그레이드 = **기존 도리를 네이티브 메커니즘(hooks+agents)으로 물질화**(무설치·되돌리기 쉬움·실거래 차단을 도구 레이어에서 *참*으로).

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | **PreToolUse 보안 hook** (Edit\|Write → safety_invariant_check 호출, 메인넷host/LIVE-REAL-PROD플래그/.env시크릿 쓰기를 `permissionDecision:deny`로 차단) | hooks docs: PreToolUse는 권한검사 前 실행, deny는 bypassPermissions에서도 유지 = 유일한 비우회 가드. regex 이미 scripts에 존재(확인) | CLAUDE.md §0-C "하드코딩 말라"가 *요청*→*강제*로. 실거래 누수 결정론적 차단 | 잘못 차단(과탐) 시 작업 방해 → 스크립트 오류 시 `ask`로 fail-safe | hook 단위테스트 + 정상 Edit 통과 회귀 | `apply now` (Tier1) |
| MI-002 | **Stop/PostToolUse hook** — 변경된 engine/config 파일에 py_compile+pytest+safety_invariant_check 자동 (git diff로 스코프) | 모든 출처: "synthesis/verify 단계가 multi-agent 취약점"; AGENTS.md Verification Matrix가 honor-system | 회귀검증 자동화, "검증없는 완료선언" 기계적 차단 | 느린 hook → diff 스코프로 한정 | 변경파일만 도는지 확인 | `apply now` (Tier1) |
| MI-003 | **`.claude/agents/` 신설** — pipeline/prompts 11역할을 네이티브 서브에이전트로. tools=Read/Grep/Glob(backtester만 +Bash). read-only by construction | 공식 docs: tools 생략=전권상속, 명시=최소권한 allowlist. CLAUDE.md/메모리 자동상속됨 | 실거래 차단이 *도구레이어*에서 참. 컨텍스트 절감. 역할 재사용 | 동일파일 동시쓰기 금지(orchestrator 기존규칙) | 에이전트 1개 스폰 스모크 | `apply now` (Tier1, safety-reviewer·researcher·backtester 우선) |
| MI-004 | **도리 문서 gap 패치** (codex_delegation/AGENTS): Explore↔general-purpose 결정트리, xhigh 수치트리거, learning-loop 이중감사 자동조건, 품질게이트=S0/S1(95/80%아님), 병렬 3-5캡, artifact-handoff 의무 | 내부실측 gap 목록 + Anthropic "multi-agent ~15x토큰, 상호의존작업엔 열위" | 라우팅 모호성 제거, 토큰낭비 차단 | 문서비대화 주의 — 최소diff | prompt_drift_audit.py | `apply now` (Tier1) |
| MI-005 | **wshobson quantitative-trading 참조 흡수** (quant-analyst/risk-manager + backtesting/risk-metrics SKILL.md 체크리스트) → 로컬 backtester agent body·체크리스트 보강. **설치 아님, 참조만** | 검증: 파일 실존·MIT·활성(2026-06-05). 라이브주문/크레덴셜 코드 없음(백테/리스크 전용) | look-ahead/walk-forward 체크리스트 강화 | persona "tools"(SonarQube/Snyk/cloud) prose는 버림 | 흡수한 항목 코드대조 | `Phase defer` (Tier2) |
| MI-006 | **불변식 → Hypothesis property test** (stop_loss>entry(long), tp1<entry(long), rr≥0, combined_mult cap≥floor, userTrades P&L 이중카운트0) | 내부실측: CLAUDE.md §0-C 불변식이 테스트 미고정 | 부호/방향 버그를 속성기반으로 포착 | hypothesis 의존성(이미 있는지 확인 필요) | 의존성 확인+테스트 작성 | `Phase defer` (Tier2) |
| MI-007 | **외부 스킬/플러그인 도입 게이트 명문화** (HermesHub 8종 위협스캔: exfiltration/prompt-injection/destructive/obfuscation/secret/network/env/supply-chain) + `disableSkillShellExecution:true` | KF: skill `allowed-tools` 자가권한·inline `!cmd` 주입 공격면. PreToolUse만 비우회 | 향후 supergoal식 무검증 도입 재발방지 | 없음(정책추가) | 설정키 유효성 | `apply now`(게이트 문서) + `Phase defer`(설정 적용) |
| MI-008 | **Trail of Bits 보안 skills** (CC-BY-SA): differential-review/static-analysis/**mutation-testing**를 risk_engine·executor·kelly에 1회 — 332 테스트가 부호반전 잡는지 측정 | KF: Claude→Codex→GPT 도리와 결합, 외부 best option | 테스트 실효성 정량측정 | 외부설치=**대표님 승인필요** | 라이선스·설치범위 검토 | `reject`(지금) / 승인시 Tier3 |
| MI-009 | CoinGlass MCP(forgequant/GPSxtreme) net-new 시장데이터 | KF: 봇이 이미 funding/OI/liq/skew 계산 중 → 중복多 | 한계적 | 외부설치·ROI불확실 | — | `reject`(중복, [[reference_external_api_audit]] 결론과 일치) |
| MI-010 | 마켓플레이스 통째 설치 (wshobson/0xfurai/zhsama import) | 검증: 전부 MIT지만 install=공급망+승인+blind-spot 중복; 0xfurai/zhsama는 stale | — | 공급망 위험·도리위반 | — | `reject` |

## Apply Now (Tier 1 — 무설치 · safe-additive · 되돌리기 쉬움)

> 대표님 "실행" 한 마디면 아래를 한 항목씩(P6 격리) 적용 + 회귀확인 후 통보.

- **Idea:** MI-001~MI-004 (hooks 2종 + .claude/agents 핵심 3개 + 문서 gap 패치)
- **Files to inspect first:** `scripts/safety_invariant_check.py`(확인됨), `pipeline/prompts/{researcher,backtester,execution_safety_reviewer}.md`, `.claude/settings.local.json`, Claude Code hooks 공식 docs 입출력 계약
- **Files to change:** `.claude/settings.json`(hooks 블록 신설 — local 아닌 공유본), `.claude/hooks/*.sh`(신규), `.claude/agents/*.md`(신규), `.claude/rules/codex_delegation.md`·`AGENTS.md`(gap 패치, 최소diff)
- **Tests / checks:** hook 차단/통과 단위검증, 정상 Edit 회귀, 에이전트 스폰 스모크, `python3 -m pytest tests/ -q` 전체 PASS, `python3 scripts/diagnostics/prompt_drift_audit.py`
- **Rollback:** hooks=settings.json 해당 블록 삭제 / agents·hooks=파일 삭제 / 문서=git revert. 전부 런타임 매매로직 불변.

## Registry Candidates

- **Candidate title:** "Claude Code 네이티브 강제 레이어(hooks+agents) 도입 — 도리의 물질화"
- **Suggested impact:** `High` (안전 도리를 명예규율→기계강제로; 실거래 차단을 도구레이어에서 보장)
- **Suggested target Phase:** aibrain `7-Q Observability/Governance` 병행(런타임 불변이라 평행실행 허용 범주)
- **Why it belongs there:** 매매 엣지가 아니라 개발/안전 거버넌스 인프라. v3 크리티컬패스 비간섭.

## Deferred To Phase (Tier 2)

- **Deferred idea:** MI-005(wshobson 참조 흡수), MI-006(불변식 property test), MI-007 설정적용분
- **Target Phase:** Tier 1 안정화 후 동일 거버넌스 트랙
- **Prerequisite:** Tier 1 hooks/agents 가동 + hypothesis 의존성 확인
- **Reason for deferral:** 노력 중간, Tier 1이 토대

## Rejected / Not Useful

- MI-010 마켓플레이스 통째 설치 — 공급망+승인필요+blind-spot 중복(Claude 서브에이전트는 적대검증 부적합, 도리 §2.3).
- MI-009 CoinGlass MCP — 봇이 이미 동일지표 산출, ROI 불확실([[reference_external_api_audit]]).
- (조건부) MI-008 Trail of Bits — 가치 높으나 외부설치 = **대표님 승인 전 보류.**

## Follow-Up Questions

- Question: Tier 1을 지금 실행할까요(추천), 아니면 본 계획서까지만?
- Why it matters: hooks는 도구호출을 차단/검증하므로 *되돌릴 수 있지만 하니스 동작을 바꾸는* 실변경. 대표님이 명명한 이번 턴 범위는 "계획 수립"이라 실행은 한 마디 대기.

## Promotion Log

- REGISTRY updated: `no` (거버넌스 인프라 — IMP 트랙 아님)
- IMP detail file created: `no`
- PHASE_STATUS updated: `no` (런타임 무관)
- **실행 완료 (2026-06-08): Tier 1–3 전부 적용.** Apply-now(MI-001~004) + Tier2(MI-005~007) + Tier3(MI-008 변이테스트). Codex 안전감사 S0/S1=0(해소), 회귀 4214 passed.
- Session result: `pipeline/results/session_20260608_0244_claude_agent_infra_upgrade.md`
