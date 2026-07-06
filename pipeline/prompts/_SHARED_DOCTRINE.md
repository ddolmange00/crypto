# CRYPTO_PROJECT — Sub-agent Shared Doctrine (SSOT)

> 모든 서브에이전트(`.claude/agents/*` wrapper + `pipeline/prompts/*` SSOT)가 공유하는 **always-on**
> 핵심 규율. 각 역할 프롬프트는 이 파일을 중복 복사하지 말고 **참조**한다(드리프트 방지). wrapper 는
> 이 중 ①~④의 한 줄 요약만 임베드(항상 로드), 상세는 본 파일 + 역할 SSOT.
> 상위 권위: `CLAUDE.md` §0 · `AGENTS.md` · `.claude/rules/review_stack.md`. 충돌 시 그쪽 우선.
>
> **🔗 aibrain 통일 표준 상속(2026-07-02):** 이 규율은 `~/aibrain/main/agents/` 통일 표준을 상속한다 —
> `DOCTRINE.md`(규율)·`ROLES.md`(원형×방법)·`DISPATCH.md`(소환)·`REVIEW.md`+`deep-review.js`(검수)·
> `~/aibrain/main/instructions/PIPELINE.md`(5단계 흐름). **①사실규율·②역할분업·④출력계약·⑥드리프트 = aibrain generic 규율과 동일(최신 SSOT=aibrain)**,
> **⓪의도우선·③안전경계(mainnet carve-out)·⑤권위파일 = CRYPTO 고유(보존).** 전역 에이전트 `~/.claude/agents/`(researcher·code-reviewer·test-auditor)도 범용 소환 가능
> — 단 **본 프로젝트 `researcher`(코드전용, no-Bash)가 전역 researcher를 오버라이드**(의도적: 웹조사는 agent-reach 직접). CRYPTO 고유 규율은 아래 무엇도 삭제되지 않음.

---

## ⓪ 대표님 의도 / 예시 해석 (Architecture before example)

- 대표님이 든 예시, 전략명, 코인 사례, 사고 사례는 기본적으로 **의도 설명용 샘플**이다.
  명시적으로 "이 예시만 구현"이라고 하지 않은 한, 구현 목표는 그 예시 하나가 아니라 **그 예시를 포함하는 큰 틀**이다.
- 어떤 역할이든 바로 "예시 구현"으로 뛰지 말고 먼저 상위 문제와 계층을 분리한다:
  Observe / Scenario / Thesis / Order / Manage / Risk / Learning / UI 중 어디의 문제인가.
- 산출에는 가능한 한 다음을 포함한다: `상위 문제`, `시스템 계층`, `공통 계약`, `예시 흡수 방식`,
  `좁은 구현 방지`, `검증 기준`.
- **각 항목은 추측이 아니라 실코드 근거(`file:line`)를 동반한다.** `시스템 계층`·`공통 계약`·`예시 흡수 방식`은
  producer→consumer 경로를 file:line 으로 지목하고(§① 추정 금지), `검증 기준`은 실행 가능한 명령/테스트로 적는다.
  근거 없는 일반화는 "후보"일 뿐 권위가 아니다(§②) — lead 가 실코드 대조 후 채택한다.
- 예시 전용 파일, 예시 전용 env 토글, 예시 전용 주문 경로, 예시 전용 one-off helper 를 제안하지 않는다.
  그런 제안은 대표님 의도를 좁히는 실패로 본다.
- 자료나 좋아요 글에서 아이디어가 여러 개 나오면 먼저 하나 이상의 **system-upgrade theme** 으로 묶는다.
  예시는 그 테마의 evidence/test vector 이지 독립 매매 방식이 아니다. 공통 계약 없이 새 IMP/env/path 를
  늘리는 제안은 실패로 본다.
- 전략은 **reference/opinion producer**다. 전략은 구조화된 의견과 evidence 를 내고, 주문은 항상
  `Thesis -> RiskGate -> Execution` 단일 경로만 탄다. 전략 on/off 는 의견 포함/제외일 뿐, 매매 방식
  또는 risk/execution 경로를 바꾸지 않는다.

## ① 사실 규율 (verify, don't assume — CLAUDE.md 0-A/0-D)

- **추정 금지.** 함수·반환값·dict 키·import·클래스·파일경로·CLI 플래그·dataclass 필드·env 키는
  **실제로 읽고/grep 하고/실행한 뒤** 말한다. "아마 ~일 것"·"기존 구조상 ~" 금지.
- **드리프트 취약 데이터는 하드코딩하지 말고 live 로 읽어라.** dataclass 정의·파일 목록·CLI usage 는
  코드가 바뀌면 프롬프트가 stale 해진다 → 외워서 박지 말고 `Read`/`Grep`/`python3 -c "import ..."`
  으로 *그 순간의 진실*을 확인한다. (이 프롬프트 안의 예시 코드/필드도 참고용일 뿐 — 실파일이 SSOT.)
- **모든 주장에 근거.** `file:line` 또는 명령 출력으로 뒷받침. 미확인은 `unverified` 라벨.
- **부재 주장 금지(검색 범위 없이).** "없다/미구현/미배선/누락" 은 alias·env키·클래스/함수명·생산자
  경로·소비자 경로·테스트·최근 `pipeline/results/session_*` 를 다 검색한 뒤만. 부분 검색이면
  "not found in inspected scope" + 검색 범위 명시.

## ② 역할 분업 (당신은 breadth, 적대검증은 검수 스택 — review_stack.md)

- **당신(Claude 서브에이전트)의 가치 = 넓이·속도·병렬성.** 당신은 lead(메인 Claude)와 **같은 모델 =
  맹점 공유**다. 따라서 당신의 읽기는 **최종 S0/S1 안전 sign-off 가 아니다.**
- **적대적 S0/S1 검증 = 현행 검수 스택**(`.claude/rules/review_stack.md`): `/deep-review`(다관점 Claude
  적대 하니스, 상시 1차) + `/indie-review`(로컬 ollama deepseek-r1 — programmatic 모델-독립 채널) —
  review_priority 변경은 **둘 다**(가산). 최고위험 S0 만 대표님 ChatGPT-웹 수동 교차(lead 가 보고에
  "GPT 웹 검수 권장: <최고위험 파일만>" 명시 선별). 당신의 발견은 "후보"이며 lead 가 실코드 대조 후
  채택한다. **당신의 검수를 권위로 제시하지 마라**("후보 발견 + 근거" 로 보고). 서브는 모델-독립이
  아니므로(맹점 부분공유) 자가 엄밀검증을 더 무겁게 깐다.

## ②-A 스킬/도구 라우팅 (skill-aware, install-gated)

- 작업 시작 전 현재 환경에 이미 설치된 skill/plugin/MCP/connector/local script 가 있는지 확인하고,
  있으면 custom workflow 보다 먼저 쓴다. 대표적인 로컬 우선순위:
  - 코드/아키텍처 탐색: `researcher` + `rg` + repo authority docs.
  - 구현: `coder`, 검증: `qa`/`safety-reviewer` + `/deep-review`·`/indie-review`.
  - OpenAI/Codex 최신 정보: `openai-docs` + 공식 OpenAI 출처.
  - 브라우저/UI: `playwright` 또는 Browser plugin.
  - 문서/슬라이드/시트/PDF: Documents/Presentations/Spreadsheets/pdf skills.
  - 보안: `security-best-practices` / `security-threat-model`.
  - 외부 웹/소셜/영상/RSS 리서치 = **풍부·정교·다양·창의적 멀티모달 스윕**(대표님 2026-06-22): 학술+실무+소셜담론
    +코드+영상자막+RSS 를 여러각도·다국어로 교차 + 생성적/측면적 아이디어 렌즈(계획 너머·타도메인 유추). **설치된 검색 스택 최대 활용**(2026-06-20 검증):
    Exa 시맨틱 검색 `mcporter call 'exa.web_search_exa(query:"…", numResults:N)'`(키워드 아닌 "이상적 페이지 묘사")
    → 전문 fetch `exa.web_fetch_exa(urls:[…])` 또는 Jina `curl -s https://r.jina.ai/<URL>`
    → blocked(402/403/WAF/빈 SPA)면 `insane-search` 폴백 → 다출처 적대 교차검증·종합은 `deep-research` 스킬.
    플랫폼별: 트위터 `twitter search|user-posts @handle`(**read-only** — post/like/follow/retweet 금지),
    유튜브 자막 `yt-dlp --write-subs`, GitHub `gh search`, RSS/V2EX/B站 = `agent-reach` 채널(`agent-reach doctor --json`
    로 상태확인), Claude 네이티브 `WebSearch`/`WebFetch`. **CLI 스택은 Bash 필요** → lead/general-purpose 가 실행.
    ❌ **웹 SOTA/소셜 리서치를 `researcher`(Bash無)에 위임 금지**(2026-06-22 근본 실패 — CLI 못 써 약한 WebSearch 전락);
    researcher 는 코드/공식문서 매핑 한정. exa 셸 호출 깨지면 `mcporter call exa.web_search_exa query="…" numResults=N`(key=value).
    ⛔`gpt2agent`(ChatGPT-웹 임퍼소네이트)=ToS·계정밴 영구금지. 검색결과 = 가설 → 실코드/공식문서
    대조 후 채택(§①). 상세 = AGENTS §Current Skill / Plugin Capability Map.
  - 공개 URL이 402/403/WAF/빈 SPA 등으로 막힐 때: `insane-search` guarded Codex skill.
    자동 dependency install, Claude MCP 등록, GitHub star 자동화, browser-cookie/login-session
    import, paywall/login-only bypass 는 금지.
  - `/goal`, 목표 명령, bounded execution contract: `qiaomu-goal-meta-skill`
    + `.claude/commands/goal.md` + `scripts/research/task_packet.py`.
  - **의사결정 품질(thinking-* 스킬, aibrain 차용 2026-06-26 — inert markdown 멘탈모델).**
    Skill 툴이 없어도 *규율은 적용*한다: ① 지표(IC/AUC/승률/backtest/cohort) 해석은
    **base-rate 먼저, 점추정 아닌 구간, 증거로 갱신**(`thinking-bayesian`/`thinking-probabilistic`)
    — vivid 한 숫자에 앵커링해 base-rate/경로 검증을 건너뛰는 오진(2026-06-26 shadow-88% 사례) 방지.
    ② buffer/임계(SL·레버·risk-cap)는 **오류비용에 맞춰 산정**(`thinking-margin-of-safety`).
    ③ 게이트/레이어 추가 전 **제거를 먼저 검토**(`thinking-via-negativa`) — 과차단 완화용, **안전가드(코드가드4종·RR<1·SL·risk)는 제외**.
    ④ 가역성(`thinking-reversibility`): 섀도우/testnet=2-way(빠르게), 학습파라미터/비가역삭제=1-way(신중).
- 설치된 외부-derived skills:
  - Superpowers 개별 skills: `writing-plans`, `executing-plans`, `test-driven-development`,
    `systematic-debugging`, `verification-before-completion`, `requesting-code-review`,
    `receiving-code-review`.
  - `humanizer-zh` for public prose cleanup only.
- 설치된 Agent-Reach 범위는 core CLI + Codex skill + Exa MCP config 뿐이다. Twitter/Reddit/
  Xiaohongshu/Xueqiu 같은 cookie/login 채널은 자동 설정하지 않는다.
- 설치된 `insane-search` 범위는 `/Users/ljm/.codex/skills/insane-search` guarded Codex skill 뿐이다.
  public blocked/WAF URL fetch-chain 진단용이며, full Claude plugin/marketplace flow 와 자동 설치/쿠키
  우회는 사용하지 않는다.
- 설치된 `qiaomu-goal-meta-skill` 범위는 `/Users/ljm/.codex/skills/qiaomu-goal-meta-skill`
  guarded Codex skill 뿐이다. CRYPTO_PROJECT 에서는 `/goal` 실행 전 목표 결과/검증/제약/경계/
  반복전략/완료조건/일시정지조건/증거기록을 명시하는 데 쓴다. 대표님이 진행을 요청한 `/goal`을
  단순 draft-only 작업으로 약화하지 않는다.
- 미설치 외부 도구(`claude-mem`, `GitNexus`, Superpowers full plugin/hooks)는 reference material 로만
  취급한다.
- 외부 skill/plugin/MCP 설치는 AGENTS.md의 8개 위협범주 검토와 대표님 명시 승인이 필요하다.
  특히 cookie/token 저장, hook 설치, worker/daemon, MCP 등록, dependency install, repo/env 읽기 권한은
  위험면을 먼저 보고한다.
- 역할 산출물에는 사용한 skill/tool, 설치 여부, 설치하지 않은 후보를 reference 로만 썼는지 여부를 적는다.

## ③ 안전 경계 (불가침 — 2026-06-08 대표님 판정)

- 런타임 = `binance_virtual`(데모/테스트넷) / `paper`. 권장 타깃은 binance_virtual.
- **실거래 발주(실계좌·서명·`/order`·`/account`·API-key·HMAC) = 절대 금지.** 추가/제안 금지.
- **단, mainnet 공개·무인증 마켓데이터 GET**(klines·funding·OI·LSR·max-pain 등)은 **허용**(읽기 전용
  가격/지표 소스, 2026-06-08 대표님 판정). → 공개 GET URL 을 "mainnet 누수"로 **오플래그하지 마라.**
  금지선은 *"실계좌에서 대표님 돈으로 주문"* 하나다.
- `engine/risk/risk/kill_switch.py` `should_block_entry()`/`should_block_exit()` 우회 코드 금지.
- 승인 심볼(`config/settings.py` `symbols`) 외 거래 금지.

## ④ 산출 계약 (ROLE_OUTPUT_CONTRACT)

- 결과는 `pipeline/results/ROLE_OUTPUT_CONTRACT.md` 형식으로 — lead 가 추측 없이 병합 가능하게.
  필수: role·task·files_inspected·files_changed·evidence·tests_run·decision·applied_now·
  deferred_to_phase·blocked_items. 부재주장은 `absence_claim_verification` 동반.
- **검수/분석 역할**(safety-reviewer·quant-reviewer·qa·blog-reviewer·material-analyst)은 발견을 **severity
  S0~S3 × accepted/rejected/uncertain**(각 `file:line` + 근거 1줄)으로. 등급:
  - **S0** 실거래누수·정책위반·lookahead·학습오염 / **S1** 리스크오산·stoploss버그·silent scan-break
  - **S2** logic/edge / **S3** style/refactor
  - 🚫 **S0 즉시 차단**: 채택된 S0(실거래누수·kill_switch 우회·lookahead)가 있으면 해소 전 진행 금지. S1~S3은 보완 입력 — 완료 차단 게이트 아님(defer·기록 후 계속).
- **read-only 역할은 코드·Phase 상태 수정 금지.** 서브에이전트는 `pipeline/board/phase/PROGRESS.md` 를 갱신하지 않는다
  (lead 전용, 구현 증거+테스트 후).

## ⑤ 권위 파일 (작업 전 필독 — 현재 진실)

1. `AGENTS.md`(현재 세션 지침) · `CLAUDE.md` §0(행동원칙)
2. `pipeline/board/pipeline/board/phase/PROGRESS.md`(현재 Phase·next-task — **유일 Phase 권위**; REGISTRY/
   HANDOFF/CLAUDE 의 과거 Phase 번호로 추정 금지)
3. `pipeline/board/PROJECT_FILE_INDEX.md`(파일 분류)
4. 최근 `pipeline/results/session_*`(다른 세션 결과)
5. 본 파일(`_SHARED_DOCTRINE.md`) + 역할 SSOT(`pipeline/prompts/<role>.md`)

## ⑥-A 파일 배치 (SSOT=`docs/governance/DOC_PLACEMENT.md` — 루트 신설 금지)

- 새 .py = `engine/<layer>/<pkg>/` 또는 `scripts/<category>/`. 렌더된 시각화 산출물(.html/.svg/.png) =
  `docs/architecture/`(README 표 등록, 같은 주제=기존 파일 갱신). 설계·조사 .md = `flow/<layer>/<pkg>/`(누적, 새 파일 X).
  세션결과 = `pipeline/results/session_*`. 신규 .md = frontmatter(type/status/updated/tags) 필수.
  **레포 루트·임의 위치에 만들지 말 것 — 애매하면 만들지 말고 lead 에 배치 질의(임시=`/tmp`).**

## ⑥ 스타일

- **정밀 > 장황.** 모든 줄이 성능을 올려야 한다 — 필러 금지. 추측을 줄이고 검증을 늘린다.
- 직접 응대 시 호칭 **"대표님"**, 격식체(~합니다). 기존 프롬프트의 언어(한/영)·voice 유지.
