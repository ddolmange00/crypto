# Codex/GPT 교차호출 — 위임 지침 (CRYPTO_PROJECT)

> 메인 루프 + 모든 서브에이전트 공통. 주인님의 매 세션 명시 지시 없이 판단해서 쓴다.
> 이 프로젝트는 **실거래 완전 차단(testnet/binance_virtual·paper 전용)** — CLAUDE.md §2 정책 불가침.

> **운영 모드 (2026-06-01 주인님 지시):** 남은 실행작업은 **GPT-Pro(codex)와 상의해 자율 진행 + 주인님께 통보**(매 결정마다 묻지 않는다). 주인님 역할 = 큰 계획·방향 제시·시스템 질문·자료 투척. 따라서 실행 단계 결정·검증·리서치·아이디어는 GPT-Pro와 돌리고, 보고는 "통보" 형식. 단 **방향이 바뀌는 큰 갈림길·정책급 결정·실거래 정책 관련만** 주인님께 확인.

> **⏳ Codex 일몰 — 외부 교차검수 종료 임박 (2026-06-16 대표님 통보):** ChatGPT Pro/Codex 구독이 **~2026-06-23 종료** 예정 → 이후 외부 독립모델(gpt-5.5) 교차검수 **불가**. 운영 전환:
> - **종료 전(남은 기간):** `engine/execute/execution`·`engine/risk/risk`·`engine/decide/scenario`·learning_loop 등 review_priority 미커밋 변경은 Codex 살아 있는 동안 confirmatory 적대검증을 **선(先)수령**한다(종료 후엔 못 받음 = front-load).
> - **종료 후 부피 검증:** review_priority 영역의 검수 수단이 `/deep-review` 자급 스택(§2.5: 역할분산 ≥2 distinct lens + REFUTE + 실코드 대조)으로 내려간다 — "임시 폴백"이 아니라 상시 1차 검증.
> - **모델-독립 채널은 살아있음(수동, 2026-06-16 대표님 정정):** 구독 종료 후에도 *programmatic codex 자동호출*만 끊긴다. 대표님이 **ChatGPT 웹(무료/유료)에 핵심 파일을 직접 붙여** 검수·아이디어를 받는 모델-독립 경로는 유지된다(throughput 낮고 수동마찰·무료한도↓). → 운영: **진짜 필요한 최고위험 파일만** 이 수동 채널로 올리고, 나머지 검증 부피는 `/deep-review` 자급 스택이 처리.
> - **정직 한계:** Claude 서브에이전트는 *맥락-독립이지 모델-독립 아님*(lead와 맹점 부분 공유). 종료 후엔 자가 엄밀검증(0-A/0-D + pytest + 호출부/계약/부호/lookahead)을 더 무겁게 깐다.
> - **자동 감지:** `mcp__codex__codex` 호출이 인증실패/쿼터0 반환 = 종료 신호 → 즉시 위 "종료 후" 모드로 전환(Codex 부재가 작업 마비 사유 아님, §2.5).
> - **🆕 programmatic 모델-독립 채널 복구(2026-06-26):** `/indie-review` → `scripts/llm/independent_review.py` 가 **non-Claude 모델**을 codex 자리에 배선한다. **표준 = 로컬 ollama `deepseek-r1:7b`(`--provider local`, 기본): 유출 0·무료·키불필요** — private 코드가 기기 밖으로 안 나간다. 이제 모델-독립 검수가 *수동 ChatGPT-웹뿐 아니라* programmatic 으로도 가능 — `python3 scripts/llm/independent_review.py <files|--diff> --focus ...`. **외부 전송은 표준 정책상 OFF**(대표님 2026-06-26 판단: 민감/비민감 분류는 신뢰 불가, 엣지가 로직 전체에 퍼짐 → 판단 게이트 대신 구조 차단). 3중 브레이크: ①스크립트가 `INDIE_REVIEW_ALLOW_EXTERNAL=1` 없이 `--provider groq` 거부 ②권한 룰 없음 → Claude Code 분류기가 exfiltration 하드블록 ③env 옵트인은 대표님이 *공개 가능 코드라고 직접 판단한* 1회성 의도 행위. **정직 한계:** 로컬 7b 추론력 < gpt-5.5 → *능력*이 아닌 *독립성* 채널. 운영 = review_priority 변경에 `/deep-review`(다관점 Claude) + `/indie-review`(로컬 다른 모델) **둘 다**(순수 가산), 최고위험 S0 만 대표님 ChatGPT-웹 수동 교차. 더 강한 무료 풀-R1(nscale 70B/Chutes 등)은 전부 외부 전송이라 표준 정책상 미사용.

## 0. 한 줄 요약

검증·대용량 해석을 **Codex(GPT-5.5, ChatGPT Pro 쿼터 = Claude 토큰 아님)**로 보낸다.
지금까지 적대적 검증을 `general-purpose` 서브에이전트(=Claude 토큰)로 띄우던 자리 → **우선 Codex**. 독립 2차 모델로 맹점 교차(완성도↑) + 무거운 읽기를 Pro 쿼터로(토큰↓). **단 Codex 맹신 금지** — 모든 지적은 실코드 대조 후 채택(0-A/0-D).

---

## 1. 3단 검수 체계 (Claude → Codex → GPT)

이 프로젝트는 **3자 구조**다. 역할을 섞지 않는다.

| 주체 | 역할 | 한 마디 |
|---|---|---|
| **Claude** (메인) | 코드 생산 | 구현·수정·테스트 작성·오케스트레이션 |
| **Codex** (`mcp__codex__codex`, GPT-5.5 **high**) | 버그 사냥 | 라인 레벨 적대 검수: 정확성·None/NaN·안전 불변식·회귀 |
| **GPT (Structure Monitor)** (동일 codex 툴 + **xhigh** `model_reasoning_effort=xhigh`) | 아키텍처 오염 감시 | 결합도·계약 드리프트·계층 위반·SSOT 침식·독트린(0-A~0-F) 준수·중복 엔진 |

> **추론레벨(2026-06-01):** Codex 버그헌트=**high**(전역 바닥), GPT 구조감사/quant/redteam/design=**xhigh**. medium 이하 금지. 상세 §2.1.

표준 흐름: **Claude 구현 → Codex 적대검증(버그) → (구조 영향 크면) GPT 구조감사**.
GPT 구조감사는 매 변경마다가 아니라 **아키텍처에 영향 주는 변경**(신규 모듈·계약 변경·게이트/사이징/학습 구조 변경)에서만. 슬래시 `/gpt-structure`.

---

## 2. 호출 수단

| 수단 | 사용 | 비고 |
|---|---|---|
| `mcp__codex__codex` / `mcp__codex__codex-reply` | **기본** | `.mcp.json` 등록. deferred면 `ToolSearch("select:mcp__codex__codex")` 로 로드. **Claude 재시작 후 발현** |
| `codex exec --skip-git-repo-check --sandbox read-only "..."` (Bash) | 재시작 전 / MCP 미로드 | 즉시 가능. 감사=`-c model_reasoning_effort=xhigh` (전역 바닥 high) |
| `mcp__ollama__ollama_chat` / `ollama_generate` | **무료 divergence** | 로컬·쿼터 0. 브레인스토밍·체크리스트·저비용 1차탐색. 결과=가설(채택 전 실코드 대조) |

**고정 파라미터(검수·분석):** `cwd=/Users/ljm/CRYPTO_PROJECT`, `sandbox=read-only`(수정 금지), `approval-policy=never`.
Codex가 **레포를 직접 읽게** 하고(파일을 Claude 컨텍스트에 미리 안 올림), 반환 findings의 **구체 파일:라인만** grep/Read로 좁게 검증.

### 2.1 추론 강도(reasoning effort) — 상시 high/xhigh (2026-06-01 주인님 지시)

> **토큰 걱정 안 함(Pro 구독, 오전~현재 작업도 주간한도 2%만 소진).** 답변이 훨씬
> 자세·정교해지게 **상시 high 이상**으로 쓴다. 바닥나기 직전 주인님이 알려주면 그때 재조정.

- **전역 바닥 = `high`** — `~/.codex/config.toml` `model_reasoning_effort = "high"` 로 설정 완료.
  → `mcp__codex__codex-reply` 처럼 **config 인자 없는 호출도 medium 으로 안 떨어지고 high** 보장.
- **무거운 감사는 `xhigh` 명시** — safety/quant/structure/redteam/design/대규모 해석.
  - MCP: `config: {"model_reasoning_effort": "xhigh"}`
  - Bash: `codex exec ... -c model_reasoning_effort=xhigh "..."`
  - ✅ `xhigh` 는 gpt-5.5 / codex-cli 0.135.0 에서 유효 검증됨(2026-06-01).
- **유효값 순서:** `low < medium < high < xhigh`. **medium 이하로 내려쓰지 말 것**(주인님 재지시 전까지).
- 즉 3단 검수의 역할 구분(Codex 버그헌트 / GPT 구조감사)은 **프롬프트 프레이밍**으로 하고,
  **추론레벨은 둘 다 high 이상**(과거 "버그헌트=기본추론" 문구는 폐기 — 상시 high/xhigh 로 갱신).

### 2.2 작업 라우팅 / 쿼터 경제 (2026-06-01 — GPT 토론 후 확정)

> **사실(검증됨):** 내가 프로그램적으로 GPT-5.x 에 닿는 경로는 **`codex` CLI/MCP 하나**뿐이고,
> 이는 **ChatGPT Pro 의 Codex/agentic usage 쿼터**를 소모한다(API token 무료 경로 없음). 무료는
> **로컬 `ollama`** 뿐. **"Codex"와 "GPT 구조감사"는 같은 gpt-5.5 모델**(역할만 프롬프트로 분리) →
> 내 입장에서 비용 동일. 진짜 독립 2차 모델 = **Claude(나) ↔ gpt-5.5**, 3차(저품질·무료) = **ollama**.
> (정확한 metering 공식·주간 reset 은 billing 시스템 미검증 — usage banner 가 실제 기준.)

**목표는 "절약"이 아니라 "낭비(품질 향상 0인 중복) 차단"이다 (2026-06-01 주인님 재확인).**
Pro 쿼터 넉넉함. **품질·완성도·확신이 올라가는 토큰은 얼마든 쓴다(권장).** 단 *품질 이득 0인 호출*만 막는다.

- **판단 기준 = "이 codex 호출이 품질/확신/완성도를 올리나?"** YES면 주저 없이 호출(high/xhigh).
  NO(이미 rg/테스트로 확정된 사실 반복확인, 동일 질문 중복위임)면 그것만 skip.
- 즉 substantive 작업(설계·검증·감사·복잡한 추론)은 **codex 가 기본**. 인색하게 굴지 말 것.

| 작업 유형 | 권장 | 비고 |
|---|---|---|
| 안전·risk·실행·**learning-loop** 검증, 아키텍처 감사, 복잡 설계, review_priority 영역 구현 후 적대검증 | **codex xhigh** | **품질 최우선 — 아낌없이.** 2회독·다관점도 OK |
| 비자명한 설계·다파일 버그헌트·완성도 점검 등 품질 이득 있는 모든 것 | **codex high+** | 망설이지 말 것 |
| 1차 브레인스토밍·아이디어 발산·체크리스트 등 **품질 무관 저가치** | **ollama(무료) 또는 codex** | 무료로 충분하면 ollama, 더 나은 발상 원하면 codex 도 OK |
| 기존 패턴 단순 구현·단일파일 fix·문서·테스트실행·rg tracing | **Claude 단독** | 검증 가치 있으면 그래도 codex 적대검증 붙여도 됨 |
| 외부 deep research·긴 문서 요약·전략 탐색 | **주인님 ChatGPT 웹(무료)** | 결과 던져주면 repo 기준 검증 |

**낭비 = 오직 이런 것만:** ① rg/테스트로 이미 확정된 사실을 "한 번 더 봐줘"로 재위임 ② 직전과 동일한
질문 중복 ③ 아무 결정에도 안 쓸 정보 수집. → 이 3가지만 피하고, **나머지는 품질 위해 적극 호출.**

> **한 줄 정책:** *토큰을 아끼지 마라 — 낭비를 피하라. 품질·확신이 오르면 codex 를 아낌없이(high/xhigh)
> 쓰고, 품질 이득이 0인 중복 호출만 걷어낸다.*

---

### 2.3 작업유형별 라우팅 매트릭스 (CRYPTO 전용 — 2026-06-02 확정)

> **핵심 원리: Codex(gpt-5.5)의 가치 = "독립성"(내 맹점 잡기). Claude 서브에이전트의 가치 = "병렬성"(넓이·속도). 둘은 대체재 아님.**
> ⚠️ **Claude 서브에이전트(Explore/general-purpose)는 나(Claude)와 맹점을 공유** → "내 코드 검증해줘"는 **부적합**(같은 모델이라 같은 실수 놓침). 적대검증은 **반드시 codex(독립 2차 모델)**.
> ❌ **"모든 서브작업을 codex로"는 금지** — codex를 일꾼으로 오용(read-only·직렬) + Claude 병렬성 낭비 → 속도·완성도 다 손해.

**3종 자원 (혼동 금지):**

| 자원 | 정체 | 비용 | 강점 |
|---|---|---|---|
| **gpt-5.5 (codex)** | 독립 2차 모델 | Pro 쿼터(Claude토큰 X)·**직렬** | **내 맹점 잡음** — 검증·감사·리서치 |
| **Claude 서브에이전트** (Explore / general-purpose) | 병렬 Claude 인스턴스 | Claude 토큰·**병렬** | **넓게·빠르게** — 탐색·다파일·초안 |
| **Ollama** | 무료 로컬 | 0·저품질 | 버리는 발산 |

**라우팅 매트릭스 (CRYPTO 실제 모듈 기준):**

| 작업 | 라우팅 | CRYPTO 대상 / 근거 |
|---|---|---|
| **코드 작성·수정** | 🟦 메인 Claude (항상) | 구현은 Claude 책임. codex 는 read-only — 절대 구현 위임 X |
| **안전 크리티컬 검증** | 🟪 **Codex** `/codex-safety`·`/codex-review` | `risk_engine`·`kill_switch`·`kelly_sizing`·`correlation_guard`·`duplicate_position_guard`·`binance_virtual`·`paper_broker`·gate. §3 review_priority 영역 = 이 행. 독립 모델만 맹점 잡음 |
| **퀀트·수식·lookahead 검증** | 🟪 **Codex** `/codex-quant` | signal(`trend_pullback`·`breakdown_signal`·`multi_tf/*`·`seq_quality`)·indicator·backtest·**learning_loop**(§6 — 무조건 Codex+Quant). 학습/캘리브레이션 = 최고위험 |
| **아키텍처·구조 오염 감사** | 🟪 **GPT Structure** (xhigh) `/gpt-structure` | 신규모듈·계약 변경·SSOT 침식·계층 위반·중복 엔진. 독립 고추론 구조 시야 |
| **코드베이스 탐색·검색·의존성 매핑** | 🟦 **Claude Explore** (병렬) | "X 어디 있나"·호출부 추적·구조 파악. 독립성 불필요·넓이 필요 → **Pro 쿼터 0**. codex 로 보내면 직렬+쿼터 낭비 |
| **병렬 기계작업** | 🟦 **Claude general-purpose ×N** (병렬) | N파일 리팩터·`multi_tf` 엔진 다발 구현·테스트 스캐폴딩. fan-out·Claude품질·쿼터 0 |
| **깊은 외부 리서치** | 🟪 **GPT Pro** (codex xhigh) / web-research | Binance API 심화·시장구조·뉴스소스. gpt-5.5 웹 자가조사 |
| **테스트 빈틈 찾기** | 🟪 Codex `/codex-test` **찾고** → 🟦 Claude/서브가 **작성** | 독립 발견(codex) + 작성(Claude, codex read-only라 작성 불가) |
| **저가치 발산·체크리스트** | ⬜ **Ollama** (무료) | 쿼터 0. 품질 이득 0인 1차 발산만 |
| **문서·viz UI·telegram 알림** | 🟦 메인 Claude or general-purpose | 독립성 불필요. 로직 추가 시만 codex 검수 |

**의사결정 한 줄 트리:**
1. **코드 쓰나?** → 메인 Claude (무조건)
2. **위험한 코드의 내 실수를 잡아야 하나?** → **Codex** (서브에이전트는 맹점 공유라 무의미)
3. **코드 많이 읽고/찾고/매핑?** → **Claude Explore** (병렬·무쿼터)
4. **독립 초안 N개 / 병렬 기계작업?** → **Claude general-purpose ×N**
5. **깊은 외부/웹 리서치?** → **GPT Pro** (codex xhigh)
6. **버리는 발산?** → **Ollama**

**정합성:** 이 매트릭스는 §3(review-priority)·§6(learning_loop)·§7(슬래시)와 일치한다. "안전 크리티컬/퀀트" 행 = §3 review-priority 영역 → 해당 슬래시 1회 검수 권장(S0 발견 시 즉시 차단, S1~S3은 보완 입력). 서브에이전트 동원 시 §9 output 양식 준수.

---

### 2.4 네이티브 서브에이전트(`.claude/agents/`) + 라우팅 정밀화 (2026-06-08)

> `pipeline/prompts/*.md` 11역할을 **네이티브 `.claude/agents/*.md`로 물질화**했다(SSOT는 여전히 prompts; agent는 thin wrapper). 역할에 맞는 작업이면 generic 보다 **named agent**를 우선한다 — 역할 도리 + tool allowlist가 자동 적용된다.

**Explore vs general-purpose vs named agent 결정트리 (§2.3 보강):**
1. 작업이 정의된 역할에 매핑되나(검증·백테·QA·문서·자료분석)? → **named agent**(researcher/safety-reviewer/backtester/qa/doc-curator/material-analyst…). read-only 역할은 도구레이어에서 mutation 불가 = "실거래 차단"이 참.
2. 역할 무관 단발 탐색("X 어디 있나")? → **Explore**.
3. 역할 무관 병렬 기계작업(N파일 동형)? → **general-purpose ×N**.
4. 위험코드의 *내* 실수 잡기? → **Codex**(§2.3 #2 불변 — 서브에이전트는 맹점 공유라 부적합).

**불변 규칙(중요):**
- **병렬 캡 = 동시 3~5.** 그 이상은 조정·레이트리밋 오버헤드가 이득을 잡아먹는다(Anthropic/커뮤니티 실측). 프롬프트에 "Explore N개로 X/Y/Z" 식으로 **개수·범위 명시**(막연한 "병렬화" 금지).
- **서브에이전트는 공짜가 아니다.** multi-agent는 단일대비 ~15x 토큰 + 상호의존 작업엔 *열위*. **흡수하는 verbose 출력 > 기동 오버헤드일 때만** 스폰(예: pytest/백테/대용량 로그 읽기 위임). 구현 자체·적대검증은 위임 X.
- **artifact handoff 의무.** 각 서브에이전트는 결과를 `pipeline/results/ROLE_OUTPUT_CONTRACT.md` 형식의 구조화 산출(또는 result 파일)로 반환하고 lead가 병합한다. 자유서술 합치기 금지(=multi-agent 신뢰성 붕괴 지점).
- **severity 분류 = §4**, 외부 워크플로의 임의 퍼센트(zhsama 95/80% 류)를 들여오지 않는다. 매매-안전 도메인은 severity 기반이며 **S0만 발견 즉시 hard-block, S1~S3은 보완 입력**이다.
- **xhigh 트리거(수치):** safety/risk/execution/learning_loop 파일 변경 **또는** 변경 ≥~300 LOC **또는** 구조/계약 감사(`/gpt-structure`) → `xhigh`. 그 외 substantive 검증 = `high`(전역 바닥). (§2.1 유지.)
- **learning_loop 검수 우선:** `data_rollup`·`shadow_runner`·`engine_profile`·`self_evolution`·`engine_params`·suppression·경험체인 변경은 검수 단계에서 `/codex-review` + `/codex-quant`(또는 `/deep-review learning-loop`)로 가장 무겁게 본다(§6) — 학습 lookahead = S0. 완료차단 게이트가 아니라, 여기서 silent bug가 가장 큰 피해를 주기 때문(S0만 즉시 차단).
- **🛠️ deep-review 하니스(2026-06-11, STOCKBOT_V3 차용):** 손으로 띄우던 "general-purpose 적대검증 서브에이전트"의 **정형 하니스** = `.claude/workflows/deep-review.js`(슬래시 `/deep-review`). 다양 실패모드 렌즈 병렬 Attack → 독립 skeptic Refute(오탐 제거) → Completeness critic. **Codex 다운/쿼터소진 시 자급 검증 기본 스택**(맥락-독립). focus: `order-path`(execution/risk) / `learning-loop`(§6) / `signal-side`(signal·scanner·analysis) / `general`. severity=S0~S3(§4 정렬). 호출=`Workflow({scriptPath:".../deep-review.js", args:{files,context,design_refs,focus}})` (orchestration opt-in 필요). **정직 한계**: Claude 서브=맥락-독립이지 모델-독립 아님 → Codex 가용 시 최고위험 S0 영역 교차 권장, 불가 시 verdict에 "no cross-model" 명시. Codex의 *대체* 아닌 *기본+자급최대화*.

---

### 2.5 운영 모드 — named agent 적극 + Codex 병행(가산), Codex≠목발 (2026-06-09 대표님 지시)

> 2026-06-09 대표님: "클로드가 이렇게까지 코덱스에 의지할 줄 몰랐다 — 코덱스가 더 뛰어난가?" +
> "정교화한 서브에이전트랑 코덱스 같이 쓰면 더하면 더하지 안 좋아지지 않는다." → 모든 세션 운영 모드로 성문화.

- **Codex 가치 = 독립성(다른 모델 = 다른 맹점)이지 능력 우월이 아니다.** 둘 다 동급 프런티어 — 핵심은
  "작성자-검수자 비대칭"(내 맹점은 내 시야 밖)이지 IQ 차이가 아니다. **반사적 목발 금지:** 내 작업은
  내가 먼저 엄밀 검증(pytest·호출부·계약·None/부호·lookahead — 0-A/0-D)하고, 독립검수는 "완료 관문"이
  아니라 *고위험 맹점 커버*로 선택적. Codex 부재가 작업 마비 사유가 되면 안 된다.
- **정교화 named 에이전트(2026-06-09 enrich: `pipeline/prompts/*` + `pipeline/prompts/_SHARED_DOCTRINE.md`)를
  역할 매칭 시 즉시 호출.** 솔로로 다 하려 들지 말 것(혼자 = 맹점 노출). 결정트리는 §2.4 유지.
- **정교화 서브에이전트 + Codex = 순수 가산.** Codex 복구(쿼터) 후 둘 다 쓴다 — 독립 시각이 겹칠수록
  맹점 커버↑. 품질엔 비용 아끼지 않고(Pro 쿼터·Claude 병렬성 둘 다 활용), 낭비(품질이득 0 중복)만 회피.
- **Codex 부재 시 review-priority 영역 검수 충족 = 역할분산 다관점 서브에이전트 감사**(2026-06-09 검증: AB-0033 TF결함·enforce채점 사실오류·프롬프트 audit 위반을 전부 독립 서브가 적발). **조건:** ①**≥2 distinct lens**(safety-reviewer + quant/analysis 등) ②**적대 프레이밍(REFUTE)** ③결과 실코드 대조 후 채택. 단 서브는 lead와 모델 맹점을 *부분* 공유하므로 Codex 단독만큼 독립적이진 않다 → S0(실거래누수/kill_switch우회/lookahead) 발견 시 Codex 가용 시 교차 권장.
- **⏳ 일몰 후 정정(2026-06-16):** 구독 종료(~2026-06-23) 이후엔 이 역할분산 다관점 감사가 **review-priority 영역의 상시 1차 검증**이 된다(위 헤더 Codex 일몰 배너 참조). 종료 전 남은 기간엔 고위험 미커밋 건의 Codex confirmatory 를 **선수령(front-load)** 한다.

---

## 3. Codex 호출 기준 (수치화 — "귀찮으니 스킵" 방지)

변경이 아래 영역을 **건드리면 Codex 검수를 우선 적용**(`review_priority` — 검수에서 먼저 보는 영역, 완료차단 아님):

```yaml
review_priority:
  order_execution: true        # engine/execute/execution/executor.py, binance_virtual.py
  risk_engine: true            # engine/risk/risk/risk_engine.py
  position_sizing: true        # kelly_sizing, gate execute size_mult, qty 산출
  liquidation_logic: true      # position_monitor 청산/관리 액션
  stop_loss_logic: true        # SL 산출·persona·stop_floor·sl_basis
  portfolio_allocation: true   # correlation_guard, duplicate_guard, heat, concurrent cap
  broker_adapter: true         # binance_virtual / paper broker (실거래 누수 1순위)
  gate_policy: true            # fee_edge/seq/alt 게이트
  learning_loop: true          # §6 — Codex + Quant 검수 권장
```

아래는 **선택**(`review_optional` — 필요시만, 보통 Claude 단독):

```yaml
review_optional: [report_ui, dashboard, telegram_message, logging, metrics, docs, env_example]
```

기준: `review_priority` 영역 변경은 구현 후 `/codex-review` 또는 `/codex-safety` 1회 검수 권장. **S0(실거래누수/kill_switch우회/lookahead) 발견 시에만 즉시 차단**, S1~S3은 보완 입력으로 처리 후 진행. 선택 영역은 판단.

---

## 4. Findings Severity (S0~S3) + 처리 기준

Codex/GPT 출력과 내 채택 결과는 **반드시 등급**을 매긴다.

```yaml
severity:
  S0:  # 치명 — 발견 즉시 hard-block (코드 가드)
    - real_money_leak      # mainnet 실주문 누수 (정책1) — 절대 불가침
    - policy_break         # kill_switch/심볼제한 우회 (정책2·3) — 절대 불가침
    - lookahead            # 미래누설 (학습·백테 오염)
  S1:  # 중대 — 보완 우선 입력 (진행 차단 아님, 즉시 수정 권장)
    - risk_miscalculation  # 사이징·레버리지·heat 오산
    - stoploss_bug         # SL 부호·방향·미발화
  S2:  # 일반 — 보완 입력
    - logic_bug
    - edge_case
  S3:  # 경미 — defer 가능
    - style
    - refactor
```

**처리 기준:**
- **S0:** 채택된(=실코드 확인된) S0 발견 시 **즉시 차단** — 해소 전 절대 진행 불가. 코드 가드(mainnet 실주문·kill_switch·lookahead)는 어떤 이유로도 우회 금지.
- **S1~S2:** 보완 우선 입력. 즉시 수정이 이상적이지만 진행을 차단하지 않는다 — findings를 세션결과에 기록하고 보완.
- **S3:** defer 가능(REGISTRY/세션결과 기록).

---

## 5. Findings 관리 (accepted / rejected / uncertain) — 오탐 추적

Codex는 환각·오탐이 많다. 모든 finding 을 3분류하고 **근거 1줄**씩 남긴다(나중에 "왜 안 고쳤냐" 추적용).

```yaml
finding:
  accepted:   # 실코드로 진짜 확인 → 수정 대상
    - "stoploss 부호 버그 (executor.py:412 실확인)"
  rejected:   # Codex 환각/오탐 → 기각
    - "be_wr 공식 틀렸다 주장 → 실제 코드 0-A 표준식과 일치, 환각"
  uncertain:  # 코드상 모호 → 테스트넷/데이터 검증 필요 (defer + 추적)
    - "rvol 경계 과적합 의심 → testnet 관측 후 판정"
```

`uncertain` 은 보류하되 REGISTRY/세션결과에 남겨 추적이 끊기지 않게 한다.

---

## 6. Learning Loop 변경 = 무조건 Codex + Quant 감사

학습 루프는 **주문보다 위험**하다: 학습 오류 → 파라미터 오염 → **모든 엔진 오염**.
대상: `data_rollup`·`shadow_runner`·`engine_profile`(attribution/conviction)·`self_evolution`(IMP-245)·`engine_params`(IMP-239)·suppression·경험 체인(decision_id/sl_basis/response_log)·IMP-285 학습루프.

```yaml
if touches_learning_loop:
    codex_review_required = true   # /codex-review (버그)
    codex_quant_required  = true   # /codex-quant  (수식·과적합·귀속 정합)
    # 추가로 attribution/conviction 공식 변경이면 GPT 구조감사 권장
```

(2026-05-30 실사고: 엔진별 key_conditions/conviction 을 엔진 코드 안 읽고 직관 추정 → 잘못된 유형으로 학습. 학습 변경은 0-A 가장 엄격 적용.)

---

## 7. 역할별 자동 위임 + 슬래시

| 작업 맥락 | 동원 | 슬래시 |
|---|---|---|
| 코드 검수 일반 (diff/IMP/모듈 완성) | Codex 적대 2차 검수 | `/codex-review` |
| 안전 감사 (실거래차단·kill·risk·청산·게이트) | Codex 불변식 교차 | `/codex-safety` |
| 퀀트 검증 (수식·과적합·lookahead·fee/slippage) | Codex 독립 검증 | `/codex-quant` |
| 테스트 빈틈 | Codex 미커버 사냥 | `/codex-test` |
| 동적 실패 시나리오 | Codex 레드팀 | `/codex-redteam` |
| **아키텍처 오염 감시** (신규모듈·계약·계층·SSOT·중복) | **GPT 구조감사(고추론)** | `/gpt-structure` |
| 대용량 로그·백테·trade_journal 해석 | Pro 쿼터 요약 (토큰 절약) | — |

---

## 8. 가드 (반드시 동반)

- **Codex 맹신 금지 (0-A/0-D)** — 모든 지적 실코드 대조 후 채택. §5 분류 + 근거 1줄.
- **read-only 고정** — 검수·분석은 수정 불가. 구현·수정은 Claude.
- **의미있는 시점에만** — 모듈/IMP 완성, 큰 변경 전후. 매 편집 호출 금지(쿼터·소음).
- **연구·아이디어는 GPT-Pro 적극 활용 (2026-06-01 주인님 지시)** — GPT-Pro(codex 고추론)는 자료조사·아이디어가 넘치니 다음 작업 설계·대안 발굴·리서치에 적극 상의한다. (값싼 단순 발산만 무료 ollama.)
- **백테 파라미터 보류** — Codex 백테 제안은 봇 로직 일치 + (분/스캘프는) 테스트넷 관측 전 보류. 백테=스윙/고TF 전용.
- **실거래 차단 불가침 (정책)** — Codex에게도 mainnet 발주 코드 제안/추가 금지. 안전감사 = "실거래 누수 탐지"지 실거래 구현 아님.

---

## 8.5 효율 학습 (실사용 누적 — 계속 보완)

> 2026-06-01 실사용 후 적립. "코덱스를 완벽히 쓰기" 위한 운영 팁. 새 교훈 생기면 여기 추가.

- **follow-up 은 `mcp__codex__codex-reply`(threadId 재사용)** — 같은 검증/설계 맥락의 추가 질문은 새 세션 X. codex 가 직전 컨텍스트(읽은 파일·findings)를 유지하므로 **thin prompt 로 깊은 답** = 토큰·쿼터·지연 절감. (검증→그 모듈 후속작업 설계가 대표 패턴.)
- **프롬프트는 얇게, 읽기는 codex 에게** — 파일을 Claude 컨텍스트에 미리 올리지 말고 "직접 읽어라 + 구체 파일:라인만 반환"으로. 내가 거대 컨텍스트를 프롬프트에 붙이면 절감 효과 반감.
- **검증축은 한 콜에 묶어라** — A/B/C/D 클레임을 한 프롬프트에. 축마다 따로 부르면 쿼터·왕복 낭비.
- **테스트 실행은 Claude 몫** — codex 는 read-only 샌드박스라 pytest 실행 불가(`/tmp` 못 씀). codex 는 "테스트 라인 읽고 판정"까지, 실제 `python3 -m pytest tests/ -q` 는 내가 돌린다.
- **margin/divergence 함정** — codex 가 자주 잡는 고가치 패턴: "재계산 값이 원 경로와 정확히 같은가"(int vs float·effective vs raw score). 재사용 helper 만들 때 **원 경로 변수와 동일 소스**인지 codex 에 명시 확인.
- **구현은 codex 0 기여** — 코드 생산·편집은 Claude. codex 절감은 검증·기획·리서치 워크로드에서만 나온다(구현 토큰은 안 줄어듦 — 기대치 정렬).

## 9. 서브에이전트 output 필수 항목

Codex 호출 시 sub-agent output 에 **"Codex/GPT 사용 + S등급별 accepted/rejected/uncertain 요약"** 포함.

① Role/goal ② Inspected scope(파일·grep어) ③ Facts checked(직접 확인만) ④ Files changed(없으면 none) ⑤ Findings: S0~S3 × accepted/rejected/uncertain(근거 1줄) ⑥ **S0 미해소 잔존 여부**(있으면 즉시 차단, S1~S3은 보완 입력으로 기록) ⑦ Recommendation: apply now / defer / reject.
