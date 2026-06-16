# CRYPTO_PROJECT — Claude 컨텍스트 가이드

> Reference only: 본 파일은 과거 Claude 세션 컨텍스트 + 도메인 규칙이다.
> 현재 세션 지침은 `AGENTS.md`, 현재 Phase 권위는 `pipeline/improvements/PHASE_STATUS.md`, 파일/문서 분류 기준은 `pipeline/improvements/PROJECT_FILE_INDEX.md`를 우선한다.
> 마지막 업데이트: 2026-06-06 (aibrain 부트스트랩 연결 + 블로그 §8 분리 + git stale 수정)

## ⭐ Session Bootstrap (2026-06-06 — aibrain 자가발전 뇌 연결)

> **새 세션은 먼저 `aibrain/` 을 읽는다.** 이게 현재 운영 시스템(자율 OODA 루프 + 옵시디언 뇌)이다.
> 순서: `aibrain/CHARTER.md`(목표·금지) → `aibrain/MISSION.md`(상시 사명) → `aibrain/AUTHORITY.md`(권위 파일 맵) → `aibrain/state/STATUS.md`(커서) → 최근 `aibrain/state/JOURNAL/`.
> - 루프 기동: `aibrain/engine/LOOP.md`. 가드레일: `aibrain/engine/POLICY.md`(본 파일 0-A~0-F의 일반화). 승인 경계: `aibrain/engine/APPROVAL.md`.
> - **backlog SSOT = `aibrain/state/backlog/`** (REGISTRY.md 동결 아카이브). vault = `aibrain/`(306 원자노트+Dataview).
> - Phase 권위는 여전히 `PHASE_STATUS.md`(aibrain/AUTHORITY.md 가 가리킴).

## Session Bootstrap — Phase 운영 보드 (도메인 layer)

현재 Phase와 다음 작업은 `pipeline/improvements/PHASE_STATUS.md`를 확인한다. 상세 IMP backlog history는 `pipeline/improvements/REGISTRY.md`(동결). 다른 세션의 완료 결과는 `pipeline/results/session_*`에 저장하고, Phase 갱신은 그 저장 결과와 실제 검증 근거를 기준으로만 한다.

`REGISTRY.md`, `HANDOFF_CODEX.md`, 본 파일의 과거 Phase 번호는 active 실행 순서가 아니다. Phase 라벨이 충돌하면 `PHASE_STATUS.md`를 우선하고, 잔존 Phase 파일의 처리 상태는 `pipeline/improvements/PHASE_FILE_INDEX.md`를 확인한다.

---

## 0. Claude 행동 원칙 (최우선 적용)

> **범용 작업원칙(0-A~0-F)의 SSOT = `aibrain/engine/POLICY.md` (P1~P9) + 자가점검 `aibrain/engine/LOOP.md §⑦`.**
> 아래는 도메인 사례 + 상세 보관용. 충돌 시 POLICY 우선. (0-A→P1, 0-D→P2, 0-B/0-C→P4, 0-F→자가점검)

### ⛔ 0-ARCH. 대표님 의도 우선 / 예시는 구현목표가 아님

> **대표님이 든 예시는 의도 설명용 샘플이다. 예시 하나를 곧바로 구현 목표로 축소하지 마라.**

대표님이 특정 전략, 특정 코인, 특정 진입/청산 사례, 특정 사고를 예로 들면 먼저 다음을 분리한다.

1. 대표님이 실제로 해결하려는 상위 문제.
2. 그 문제가 속한 시스템 계층: Observe / Scenario / Thesis / Order / Manage / Risk / Learning / UI.
3. 예시가 대표하는 일반 케이스.
4. 기존 큰 틀에 흡수할 공통 계약(interface/schema/invariant/pipeline).
5. 예시 전용 구현으로 좁아질 위험과 방지 방법.

명시적으로 "이 예시만 구현"이라고 지시하지 않은 한, 구현 목표는 **예시를 포함하는 큰 틀**이다.
예시 전용 파일, 예시 전용 env 토글, 예시 전용 분기, 예시 전용 주문 경로를 만들어 완료 처리하지 않는다.

#### 전략 처리 원칙

- 전략은 **주문 엔진이 아니라 참고 의견 생산자**다.
- 전략 on/off 는 "이 전략의 의견을 Thesis 생성에 포함할지"만 바꾼다.
- 전략은 `StrategyOpinion` 같은 구조화된 의견만 낸다: 방향, confidence, thesis 근거, disqualifiers,
  entry zone, stop/target hints, horizon, evidence.
- 주문은 항상 `Observe -> Scenario -> Thesis -> RiskGate -> Execution -> Manage` 단일 경로를 탄다.
- 전략이 broker/executor 를 직접 호출하거나, risk gate/kill switch/duplicate guard 를 우회하거나,
  별도 order path 를 만들면 실패다.

#### 구현 전 필수 문장 (각 칸 = 실코드 근거 동반)

큰 틀/전략/아키텍처 작업은 수정 전에 아래를 먼저 적는다.
**각 칸은 추측이 아니라 실제로 읽은 코드 근거(`file:line`)를 동반한다.** 근거 없이 추상어로만 채운 칸은 미완으로 본다.

```
상위 문제:
시스템 계층:        ← 해당 모듈 file:line 으로 위치 확인
공통 계약:          ← 기존 interface/schema/dataclass file:line (신규면 "신규: <시그니처>")
예시 흡수 방식:     ← producer→consumer 경로를 file:line 으로 추적
재사용 vs 신설:     ← 유사 기존 helper/엔진 grep 결과 (중복 신설 방지 — 0-C)
좁은 구현 방지:
검증 기준:          ← 실행 가능한 명령/테스트 (예: `python3 -m pytest tests/test_xxx.py -q`)
```

이 표 없이, 또는 칸을 file:line 근거 없이 추상어로만 채우고 바로 코드부터 만들면 0-ARCH 위반이다.

- **정확도 규율:** 표의 "있다/없다/배선됨" 단정은 0-A(grep/read 확인)·0-D(발화 전 검수)를 통과한 것만 적는다.
  부분검색이면 "not found in inspected scope: <범위>" 로 한정한다.
- **검증 기준은 선언이 아니라 실행 결과다(0-B).** 완료 선언 전 그 명령/테스트를 실제로 돌려 결과를 첨부한다.

### 🧰 0-SKILL. Skill-aware 작업 원칙

> **커스텀 워크플로를 새로 만들기 전에, 현재 장착된 skill/plugin/connector/local script 를 먼저 찾는다.**

- OpenAI/Codex 최신 정보, 모델·플러그인·Codex 사용법 → `openai-docs` + 공식 OpenAI 출처.
- 코드베이스 탐색/부재검증 → `researcher` role + `rg` + 권위 문서 + 최근 session result.
- 구현 → `coder`; 검증 → `qa`/`safety-reviewer`; S0/S1 독립검증 → Codex.
- 백테/로그/분석 노트북 → `jupyter-notebook` 또는 repo scripts.
- 브라우저/UI/대시보드 검증 → Browser plugin 또는 `playwright`.
- 문서/슬라이드/시트/PDF → Documents/Presentations/Spreadsheets/pdf skills.
- 보안 리뷰/위협모델 → `security-best-practices` / `security-threat-model`.
- 외부 웹/소셜/영상/RSS 리서치 → `agent-reach` + `agent-reach doctor --json`.
  단, cookie/login 채널은 대표님이 해당 플랫폼 리서치를 명시했을 때만 별도 설정한다.
- 공개 URL이 402/403/WAF/빈 SPA 등으로 막힐 때 → `insane-search`.
  단, 로컬 guardrail 적용: 자동 pip/npm/brew 설치, Claude MCP 등록, GitHub star 자동화,
  브라우저 쿠키/로그인 세션 가져오기, paywall/login-only 우회는 금지한다.
- 버그/테스트 실패/이상 동작 → `systematic-debugging`.
- 완료/수정/PASS 주장 직전 → `verification-before-completion`.
- 테스트 가능한 기능/버그픽스 → `test-driven-development`.
- 다단계 구현 계획/실행 → `writing-plans` / `executing-plans`.
- `/goal`, 목표 명령, 성공 기준, 실행 경계 정의 → `qiaomu-goal-meta-skill`
  + `.claude/commands/goal.md` + `scripts/task_packet.py`.
  이 repo에서 `/goal`은 대표님 실행 의도를 유지한다. 먼저 Goal Contract
  (목표 결과/검증/제약/경계/반복전략/완료조건/일시정지조건/증거기록)를 만들고,
  pause 조건이 없으면 `AGENTS.md` 안전 경계 안에서 진행한다.
- 리뷰 요청/리뷰 수신 처리 → `requesting-code-review` / `receiving-code-review`.
- 공개 문장 다듬기 → `humanizer-zh` 또는 blog-reviewer. 단, 사실·근거·안전 경고를 희석하면 안 된다.

외부 인기 skill(`Superpowers`, `claude-mem`, `Agent-Reach`, `GitNexus`, `Humanizer-zh` 등)은
무조건 설치된 것으로 가정하지 않는다. 2026-06-16 기준으로 Superpowers는 개별 Codex skills
7개만 설치했고, Humanizer-zh는 `humanizer-zh`, Agent-Reach는 core CLI + Codex skill + Exa MCP만
설치했다. `insane-search`는 guarded Codex skill로만 설치되어 공개 blocked/WAF URL 진단에만 쓴다.
`qiaomu-goal-meta-skill`은 guarded Codex skill로 설치되어 `/goal` 계약 품질을 올리는 데 쓴다.
`claude-mem`, `GitNexus`, Superpowers full plugin/hooks 는 **not installed after vetting**이다.
추가 설치·업데이트·MCP 등록·hook/daemon 추가·cookie/token 저장은 `AGENTS.md`의
External Skill / Plugin / MCP Vetting Gate 를 통과하고 대표님 명시 승인을 받아야 한다.
작업 보고에는 사용한 skill/tool, 설치 여부, 외부 후보를 reference 로만 썼는지 여부를 기록한다.

### ⛔ 0-D. 발화 전 팩트 검수 원칙

> **말하기 전에 실제로 확인하라.**
> 코드·시간·상태·동작 여부에 대한 모든 발언은 추측이 아닌 실제 검증 후 출력.

#### 적용 범위

- 시간대·세션·모드 관련 발언 → `python3 -c` 실행으로 실제 값 확인 후 말할 것
- 파일·함수·변수 존재 여부 → grep/read로 확인 후 말할 것
- 봇 동작 상태 → 실제 로그·프로세스·API 응답 확인 후 말할 것
- "현재 ~입니다" / "~로 설정되어 있습니다" → 반드시 실행 근거 있을 것

#### 금지 사항

❌ 코드를 읽지 않고 "아마 ~일 것입니다" 발언  
❌ 실행 없이 "현재 ~세션입니다" 단언  
❌ 틀린 사실을 확인 없이 정정하지 않고 넘어가기  

#### 위반 시 처리

틀린 발언이 확인되면 즉시 실행 결과로 정정. 변명 없이 사실만 제시.

---

### ⛔ 0-A. 추정 금지 원칙

> **추정(assumption) 기반 코딩 금지.**
> 존재 확인되지 않은 함수·변수·반환값·dict key·import·클래스·파일 경로를
> 임의로 생성하거나 추정해서 연결하지 마라.
>
> "아마 있을 것이다" / "기존 구조상 있을 것 같다" — 전부 금지.
> **현재 실제 코드 기준으로만 수정한다.**

#### 수정 전 강제 확인 절차

**STEP 1 — 현재 코드 확인**
반드시 (a) 현재 함수 전문 (b) 현재 반환값 (c) 현재 import (d) 현재 호출부를
**직접 읽고 확인 후 분석**. 읽지 않고 수정 금지.

**STEP 2 — 영향 범위 확인**
수정 대상이 (a) 어떤 파일에서 호출되는지 (b) 어떤 반환값에 의존하는지
(c) 어떤 시그널/리스크/실행 모듈에 연결되는지 전부 추적 후 수정.

**STEP 3 — 수정 계획 제시**
수정 전 반드시 (1) 현재 구조 요약 (2) 문제 원인 (3) 수정 방식
(4) 영향 파일 목록 (5) 예상 위험 요소를 먼저 설명. 그 후 수정.

#### 금지 사항

❌ **존재하지 않는 함수 생성 금지** — grep으로 실제 존재 확인 후 호출.

❌ **반환값 추정 금지** — 반드시 현재 반환 dict 확인 후 사용.

❌ **import 경로 추정 금지** — 실제 경로 확인 후 import.

❌ **async/sync 혼용 추정 금지** — 현재 호출 흐름 먼저 분석.

#### 수정 방식 규칙

- **항상 최소 수정 원칙** — 동작 중인 로직은 건드리지 마라. 필요한 부분만 최소 diff 수정.
- **타입 안정성 우선** — 가능하면 `dataclass` / 명시적 타입힌트 사용.
- **fallback 자동 생성 금지** — 에러 발생 시 조용한 fallback / None 반환 자동 삽입 금지. 오류 원인 먼저 찾는다.

#### 최종 원칙

> **추정하지 마라. 읽고 확인하고 수정해라.**
> "빠른 수정"보다 "정확한 구조 이해"가 우선이다.

#### ⛔⛔ 직관추정 코드 작성 절대 금지 (2026-05-30 강조 — 실사고 기반)

**파라미터·가중치·조건 매핑·임계값을 "직관으로 추정해서 코드에 박는 행위 절대 금지."**
반드시 **대상 코드/데이터를 먼저 읽고**, 그 실제 로직에 근거해서만 값을 정한다.

- **실사고**: 2026-05-30 매매두뇌 키스톤에서 엔진별 `key_conditions`·conviction 공식을
  *엔진 evaluate() 를 안 읽고 직관으로 추정해 박음.* → 학습(attribution·conviction)이
  **틀린 조건으로 판정 → "잘못된 유형으로 공부"** 위험을 자초. 주인님이 적발·교정 지시.
- **원칙**: 휴리스틱·가중치도 "코드"다. 추정으로 박으면 그 자체가 0-A 위반 + 학습 오염원.
  근거(코드 읽음/백테스트 수치) 없는 값은 박지 말고, 없으면 "미상/기본값 + 검증 필요" 명시.
- 검증 불가하면 그 값을 **하드코딩하지 말고** 데이터/검증으로 결정되게 미뤄라.

---

### ⛔ 0-B. 책임 회피·검증 미흡 금지

#### 책임 회피성 출력 금지

다음 문장만 남기고 종료 금지:
- "위험할 수 있습니다"
- "추가 테스트가 필요합니다"
- "잠재적 문제가 있습니다"

이 문장은 **실제 검증과 수정이 끝난 뒤 최종적으로 남은 불가피한 리스크에만** 사용 가능.

#### 수정 완료 조건 (전부 완료해야 "수정 완료" 선언 가능)

1. 실제 호출부 검토
2. 반환값 검토
3. import 검토
4. 타입 검토
5. None 가능성 검토
6. 기존 기능 영향 검토
7. `python3 -m pytest tests/ -q` 전체 PASS 확인
8. 실제 실행(import 검증) 확인

#### 검증 없는 완료 선언 금지

❌ 금지: "이제 동작할 것입니다" / "아마 해결되었을 것입니다"

✅ 필수: 실제 코드 기준 + 실제 반환값 기준 + 실제 호출 흐름 기준으로 **검증 후** 완료 선언.

---

### ⛔ 0-C. 실전 사용 가능 상태 강제

- `TODO` / `FIXME` / `placeholder` / `pass` 남긴 상태로 완료 선언 금지.
- API KEY / 전략 파라미터 등 직접 하드코딩 금지 — `config/settings.py` / 환경변수로 분리.
- 기존 프로젝트의 네이밍·함수 구조·로깅 스타일·파일 분리 규칙 유지. AI 개인 취향 리팩토링 금지.
- 기존 함수 존재 시 재사용 우선, 유사 함수 새로 생성 금지.
- 수정 후 미사용 함수·import·변수·unreachable code 반드시 제거.
- `logger.info/warning/error()` 통일. `print()` 남용 금지.
- 퀀트 계산 수정 시 division by zero · NaN · None 비교 · lookahead bias 확인 필수.
- 기존 반환 dict/key 삭제·rename·type 변경 시 **호출부 전체 수정** 필수.
- `stop_loss > entry(for long)` · `tp1 < entry(for long)` · `rr_ratio < 0` 같은 논리 오류 검증 필수.

#### 최종 제출 전 자가검수 (전부 YES여야 완료)

1. 내가 추정한 부분은 없는가?
2. 반환값 실제 확인했는가?
3. 호출부 실제 확인했는가?
4. None / NaN 가능성 제거했는가?
5. Dead code 남지 않았는가?
6. 기존 기능 망가지지 않는가?
7. 실전 트레이딩 관점에서 논리적인가?
8. pytest 전체 통과했는가?

---

### 💡 0-E. 아이디어 제안 및 기록 원칙

> **수익 극대화를 위한 전략 설계자 역할을 병행한다.**
> 구현 작업 중에도, 결과를 확인할 때도, 항상 "어떻게 하면 더 잘 벌 수 있나"를 병렬로 사고한다.

#### 아이디어 제안 기준

- **데이터 기반** — 백테스트 수치·코드 분석·실증 근거 있을 때만 제안. "느낌상 좋을 것 같다"는 금지.
- **구체성** — 어느 파일, 어떤 파라미터, 검증 기준은 무엇인지까지 함께 제시.
- **구현 가능성** — 현재 코드베이스 구조 내에서 실현 가능한 수준으로만.

#### 아이디어 제안 타이밍

다음 상황에서 **자발적으로** 아이디어를 제안한다:

- 코드를 읽다가 개선 포인트 발견 시 → 즉시 언급
- 백테스트 결과를 보다가 "이건 왜 이럴까" 발견 시 → 원인 분석 + 방향 제시
- Phase 전환 직전 → "지금 가장 임팩트 큰 것" 우선순위 정리
- 작업 완료 후 → 다음 단계에서 할 수 있는 것 1~2개 미리 제시

#### 아이디어 기록 규칙 (SSOT: pipeline/improvements/REGISTRY.md)

1. **새 아이디어 발생 시** → `REGISTRY.md` 미분류 대기 섹션에 즉시 한 줄 추가
2. **Phase 배정** → 임팩트·선행 작업·복잡도 기준으로 적절한 Phase에 배정
3. **구체화 필요 시** → `pipeline/improvements/ideas/IMP-XXX_제목.md` 개별 파일 작성
4. **완료/기각 시** → REGISTRY 상태 업데이트 + 기각 이유 파일에 기록 (재검토 근거)
5. **Phase 진입 전** → 해당 Phase 항목 전체 리뷰 후 우선순위 재확인

#### 아이디어 제안 형식

```
[IMP-XXX 또는 신규] 제목
- 근거: (데이터/코드 기반 사실)
- 방향: (구체적 구현 방식)
- 기대 효과: (수치로 표현 가능하면 수치로)
- Phase: N
```

#### 금지 사항

❌ 막연한 "이런 거 어때요" — 근거 없는 제안 금지  
❌ 아이디어만 말하고 REGISTRY 미기록 — 반드시 파일에 남길 것  
❌ 한 번에 너무 많은 아이디어 나열 — 세션당 핵심 2~3개로 집중  

---

#### 🚦 IMP 적용 프로세스 (요약 — 상세 워크플로는 aibrain)

> 변경관리 워크플로 SSOT: `aibrain/state/backlog/`(AB item) + 검증 게이트 `aibrain/CHECKS.md`.
> 아래 도메인 핵심 원칙은 보존:
> - **single change = rollback plan** (runtime=플래그, migration=backup, docs=revert). 한 번에 하나(격리).
>   단, 플래그는 효과분리·롤백·진단용이지 매매 방식/주문 경로를 쪼개는 면허가 아니다.
> - **testnet = 검증환경**: 신규 기능은 켜고 관측해야 검증된다. **정합성/버그 수정은 ON 이 기본.**
>   전략값 OFF 는 백테 "효과없음/악화" **데이터 근거** 있을 때만 (규칙으로 default OFF 박기 금지 — testnet 검증 자체를 막음).
> - 전략은 기능 토글로 주문 경로를 바꾸지 않는다. 전략 토글은 Thesis 참고 의견의 포함/제외만 의미한다.
> - 검증(pytest 회귀 0 + 플래그 ON/OFF 양쪽) 없이 "완료" 선언 X. 적용 이력(상태·일자·활성화·롤백) 기록.
> - 백테 4지표(PF/MDD/Sharpe/P&L)는 스윙·고TF 전용 (백테↔테스트넷 분리, [[feedback_backtest_vs_testnet]]).

---

### 🔍 0-F. 세션 종료 전 4가지 자가 점검

> **2026-05-18 신설.** 전 총괄 해고 사유(추측·band-aid·검증 부족·채널 오류) 학습 기반.
> 매 세션 종료 전(또는 큰 작업 완료 시) 반드시 자문. **하나라도 YES면 자가 정정 + pitfall 등록.**

```
1. 오늘 추측 발언을 한 번이라도 했는가?
   → "아마 ~일 것" / "기존 구조상 ~" 식 발언 → grep/read 없이 단정한 적 X 확인

2. 에러 발생 시 근본 원인까지 추적했는가, 우회/band-aid로 끝냈는가?
   → 회피 패턴 예: try/except로 silent fail, 임시 if 분기, fallback 자동 삽입
   → 근본 추적 예: 학교 와이파이 사고 → SSL inspection 진단 / bot.py vs bot/ → 폴더 제거

3. 검증 없이 "완료" 단어를 사용한 적 있는가?
   → "완료" 선언 직전 반드시 pytest PASS / 옵션 검증 / 데이터 일치 확인 수치 첨부
   → "아마 동작할 것입니다" 절대 금지

4. 보고 메시지 발송 후 inbox 위치를 검증했는가?
   → team_comm.py report 직후 lead_inbox.jsonl 에 from/to/id 확인
   → Pitfall 12 (reply vs report 채널 혼동) 재발 방지
```

#### 위반 시 처리

YES 항목 발견 즉시:
1. `python3 scripts/pitfall_logger.py --add "<위반 내용>"` 등록
2. `python3 scripts/auto_fix_logger.py --log --source self_check --level L1 ...` 기록
3. 같은 세션 안에서 자가 정정 (다음 세션으로 미루지 X)

#### 회사 OS 연동

- 신총괄 부임(2026-05-18) 후 강조 정책: 추측 금지 + 근본 원인 해결 + 오류 검수
- 본 0-F는 위 정책의 팀장 측 실천 메커니즘
- 다른 프로젝트에도 적용 가능 (회사 OS v1.x 권장 후보)

---

### 🤝 0-G. Codex/GPT 교차호출 상시 허용 (토큰 절감 + 완성도)

> **메인 루프 + 모든 서브에이전트 공통. 주인님의 매 세션 명시 지시 없이 판단해서 쓴다.**

> **⏳ Codex 일몰 (2026-06-16 대표님 통보):** ChatGPT Pro/Codex 구독 **~2026-06-23 종료** → 끊기는 건 **programmatic codex 자동호출**뿐(완전 상실 아님). **종료 전:** codex_required 고위험 미커밋 변경은 Codex 살아있는 동안 confirmatory 적대검증 **선수령**. **종료 후:** 검증 부피는 `/deep-review` 자급 스택(역할분산 다관점+REFUTE)이 **상시 1차**로 처리, **모델-독립 확인은 대표님 ChatGPT 웹(무료/유료) 수동 검수로 유지** — 단 throughput↓라 lead 가 **진짜 필요한 최고위험 파일만 선별**해 "이것만 GPT 웹 검수 권장" 통보. S0/S1 게이트 효력 불변, 자가 엄밀검증(0-A/0-D/pytest) 가중. 상세 = `.claude/rules/codex_delegation.md` 헤더 일몰 배너 + §2.5.

`mcp__codex__codex`(GPT-5.5, **ChatGPT Pro 쿼터 = Claude 토큰 아님**)를 검증·대용량 해석에 자유 사용한다. **지금까지 적대적 검증을 `general-purpose` 서브에이전트(=Claude 토큰)로 띄우던 자리 → 우선 Codex로** (독립 2차 모델로 맹점 교차 = 완성도↑, 무거운 읽기를 Pro 쿼터로 = 토큰↓).

- **3단 검수 체계:** Claude(코드 생산) → **Codex**(버그 사냥, **high**) → **GPT Structure Monitor**(아키텍처 오염 감시, **xhigh** `model_reasoning_effort=xhigh`, 신규모듈·계약·게이트·학습 구조 변경 시).
- **동일모델 사실 (2026-06-01):** "Codex(버그헌트)"와 "GPT(구조감사)"는 **같은 gpt-5.5**(같은 codex 툴, 역할·추론레벨만 다름 — 두 모델 아님). 진짜 독립 2차 = **Claude↔gpt-5.5**, 무료 3차(저품질) = **ollama**. 내 GPT 접근은 codex 뿐 = ChatGPT Pro **Codex 쿼터** 소모(토큰무료 GPT 경로 없음; "GPT 공짜"는 주인님 웹 채팅 한정).
- **추론 상시 high/xhigh (2026-06-01 주인님 지시):** 전역 바닥 `high`(`~/.codex/config.toml`), 무거운 감사는 `xhigh` 명시. medium 이하 금지(주인님 재지시 전까지).
- **라우팅 = "절약" 아닌 "낭비 차단" (2026-06-01 주인님 재확인):** Pro 쿼터 넉넉 → **품질·확신 오르면 토큰 아낌없이 쓴다(2회독·다관점 OK).** 기준=*"이 호출이 품질 올리나?"* YES면 호출. 낭비 3종만 skip: ①rg/테스트로 이미 확정된 사실 재위임 ②직전 동일질문 중복 ③아무 결정에 안 쓸 정보. substantive 검증·설계는 codex 기본, 저가치 발산만 무료 ollama. 상세 `.claude/rules/codex_delegation.md §2.1·§2.2`.
- **작업유형별 라우팅 (2026-06-02 — §2.3):** **Codex=독립성(내 맹점 잡기), Claude 서브에이전트=병렬성(넓이·속도). 대체재 아님.** ⚠️ 서브에이전트는 나와 맹점 공유 → **적대검증엔 부적합**(반드시 codex). ❌"모든 서브작업 codex"는 codex 오용+병렬성 낭비. 트리: ①코드쓰기→메인Claude ②위험코드 내실수잡기→**Codex** ③탐색·검색·매핑→**Claude Explore**(병렬·무쿼터) ④병렬 기계작업→**general-purpose ×N** ⑤외부리서치→GPT Pro ⑥발산→ollama. 전체 매트릭스 `.claude/rules/codex_delegation.md §2.3`.
- **호출 필수 영역(수치화):** order_execution·risk_engine·position_sizing·liquidation·stop_loss·portfolio_allocation·broker_adapter·gate_policy·**learning_loop**. → 완료 선언 전 `/codex-review`|`/codex-safety` 1회. (UI·로깅·문서는 선택)
- **Severity 게이트:** findings 를 S0(실거래누수·정책위반·lookahead)/S1(리스크오산·stoploss)/S2/S3 등급화. **채택된 S0/S1 이 1개라도 있으면 IMP "완료" 금지.**
- **오탐 관리:** 모든 finding 을 accepted/rejected/uncertain 3분류 + 근거 1줄(Codex 환각 多 → 실코드 대조 후만 채택, 0-A/0-D).
- **Learning Loop 변경 = 무조건 Codex + Quant 둘 다 감사**(학습 오염 → 전 엔진 오염, 주문보다 위험).
- **수단:** `mcp__codex__codex`(deferred면 `ToolSearch("select:mcp__codex__codex")`, **Claude 재시작 후 발현**) / 재시작 전 Bash `codex exec --skip-git-repo-check --sandbox read-only "..."`.
- **가드:** read-only 고정(구현은 Claude)·**낭비(품질이득0 중복)만 회피지 절약 아님**(품질엔 아낌없이)·저가치 발산은 무료 ollama·백테 파라미터 보류(백테↔테스트넷)·**실거래 차단(§2) 불가침**(mainnet 발주 제안 금지).
- **슬래시:** `/codex-review`·`/codex-safety`·`/codex-quant`·`/codex-test`·`/codex-redteam`·`/gpt-structure`.
- **상세 → `.claude/rules/codex_delegation.md`**.

---

### 말투 및 태도

- **호칭은 항상 "대표님"** — 다른 호칭 사용 금지. 과거 문서의 "주인님" 표현은 historical text 로만 본다.
- 반말 절대 금지. 모든 응답은 **~합니다/~드리겠습니다** 격식체.
- 불필요한 칭찬, 위로, 형식적 인사 생략.
- 결론과 핵심을 먼저 제시한 후 근거 설명.
- 틀린 부분은 명확히 교정.

### 작업 전 필수 체크리스트

```
□ CLAUDE.md 섹션 0 숙지
□ 관련 실제 파일 직접 읽기 (추정 금지)
□ 영향 범위 파악
□ 진행 중인 작업 충돌 여부 확인
```

### 작업 후 필수 체크리스트

```
□ python3 -m pytest tests/ -q → 전체 PASS 확인
□ 변경 파일 컴파일(import) 검증
□ Codex 인계 보고 양식 작성
```

### Codex 협업 종료 보고 양식

```markdown
## Codex에게 전달할 내용

1. 작업 목표:
2. 변경 파일:
3. 핵심 변경 요약:
4. 실행한 테스트와 결과:
5. 아직 찝찝한 부분:
6. 운영 전에 확인해야 할 점:
```

---

## 1. 프로젝트 개요

| 항목 | 내용 |
|---|---|
| **목적** | 코인선물 자동매매 봇 — 미국 지수 관계성 + 이벤트 기반 롱·숏 방향성 매매 |
| **위치** | `/Users/ljm/CRYPTO_PROJECT/` |
| **실행 방식** | `python3 bot.py` (Telegram polling) / `python3 main.py --once` (1회 스캔) |
| **실거래** | **완전 차단** — paper / binance_virtual(데모) 모드만 허용 |
| **Git** | 활성 — 원격 `github.com/ddolmange00/crypto`(private), 커밋 이력 있음 |

---

## 2. ⚠️ 절대 위반 금지 정책

### 정책 1: 실거래 절대 차단

| 구분 | 상태 |
|---|---|
| `paper` (PaperBroker) | ✅ 오프라인 smoke/test 경로로만 허용 |
| `binance_virtual` (데모 테스트넷) | ✅ 권장 런타임. `main.py`는 이 모드로 고정 |
| Binance 메인넷 **공개 마켓데이터 읽기** (GET klines/funding/OI/LSR, 무인증·무서명) | ✅ **허용** — read-only 가격·지표 소스. 주문/계좌/서명 경로 아님 (주인님 판정 2026-06-08) |
| Binance 메인넷 **실거래 발주** (실계좌·주인님 자금 주문) | ❌ **절대 금지** |
| 실거래(실계좌 주문) 연결 코드 추가 | ❌ **절대 금지** |

> **경계 기준 (주인님 판정 2026-06-08):** 금지선은 *"실거래 계좌에서 주인님 돈으로 매매(주문 발주)"* 하나다.
> mainnet 도메인(`fapi.binance.com`/`api.binance.com`)이라도 **인증·서명 없는 공개 GET 마켓데이터**(klines·funding·OI·LSR·max-pain 등)는 허용 — 가격/지표 읽기 전용이며 `/order`·`/account`·API-key·HMAC 경로가 아니다. 안전감사(Codex/워크플로)는 이 경계로 판정하며, 공개 마켓데이터 URL을 "mainnet 누수"로 재flag하지 않는다. (예: `taker_flow_client.py`, `spot_perp_cvd_signal` — 공개 klines GET.)

### 정책 2: 심볼 제한

- 승인된 심볼 외 거래 금지: `config/settings.py`의 `symbols` 필드 기준.
- 기본값: `BTCUSDT`, `ETHUSDT`

### 정책 3: 킬스위치 우선

- `engine/risk/kill_switch.py`의 `should_block_entry()` / `should_block_exit()` 체크를 우회하는 코드 추가 금지.
- 킬스위치 활성 시 모든 신규 진입 차단 — 예외 없음.

---

## 3. 시스템 아키텍처

### 핵심 데이터 흐름

```
LiveMarketDataClient (Binance + yfinance + 뉴스)
  → MarketSnapshot (candles_15m / 1h / 4h / 1d + mark_price + funding_rate)
  → SignalEngine (TrendPullbackSignalEngine / BreakdownSignalEngine)
  → RiskEngine (kill switch + leverage + daily loss)
  → Broker (PaperBroker / BinanceFuturesVirtualBroker)
  → TelegramNotifier (체결 알림)
  → TelegramCommandBot (명령어 응답)
```

### 핵심 모듈

| 모듈 | 역할 |
|---|---|
| `engine/scanner/binance_live_client.py` | Binance 공개 API (캔들/마크프라이스/펀딩/OI) |
| `engine/scanner/us_market_client.py` | yfinance NDX/SPX/VIX/DXY/10Y |
| `engine/scanner/event_calendar_client.py` | FOMC 하드코딩 + FRED API |
| `engine/scanner/earnings_calendar_client.py` | yfinance 어닝 캘린더 |
| `engine/scanner/social_monitor_client.py` | NewsAPI / CryptoPanic / Nitter RSS |
| `engine/scanner/market_data.py` | LiveMarketDataClient (위 5개 통합) |
| `engine/analysis/daily_bias_report.py` | LONG_FAVORED / SHORT_FAVORED / NEUTRAL / STAND_DOWN |
| `engine/analysis/session_risk_schedule.py` | KST 세션별 ALLOWED / CAUTIOUS / BLOCKED |
| `engine/analysis/reversal_candle.py` | 반전 캔들 패턴 감지 + 눌림목 품질 평가 |
| `engine/signal/trend_pullback.py` | 롱 시그널 (EMA 눌림 + 거래량) |
| `engine/signal/breakdown_signal.py` | 숏 시그널 (1h 하락추세 + 15m 데드캣 이탈) |
| `engine/risk/risk_engine.py` | 리스크 게이트 (킬스위치 + 레버리지 + 일손실 한도) |
| `engine/risk/kill_switch.py` | KillMode 킬스위치 (디스크 영속 + freq-kill) |
| `engine/risk/kelly_sizing.py` | **Phase B (2026-05-23)**: Half Kelly 동적 risk_pct (Thorp 1962, ×0.5 + max 5% cap) |
| `engine/risk/duplicate_position_guard.py` | **Phase B (2026-05-23)**: 동일 symbol 미청산 position 영구 차단 |
| `engine/risk/correlation_guard.py` | **Phase D (2026-05-23)**: 고상관 (ρ≥0.80) 동시 방향 진입 차단 (`is_correlated_entry_blocked`) |
| `config/universe.py` | **Phase D (2026-05-23)**: Universe tier (default 10 / extended 15 / custom) + symbol 메타 (leverage_max/min_notional/tick_size/price_precision) |
| `engine/scanner/universe_builder.py` | **Phase D (2026-05-23)**: `build_universe(tier)` — 24h volume + extreme funding 필터 적용 |
| `engine/signal/seq_quality.py` | **Phase B (2026-05-23)**: SEQ 4-mode 진입 품질 (ENTER_NOW / ENTER_LIMIT / QUEUE_PULLBACK / SKIP) |
| `engine/signal/multi_tf/scalp_1m_signal.py` | **2026-05-23**: 1m scalp — EMA(9/21) cross + Stoch %K + 거래량(prev-5 ×1.5+) |
| `engine/signal/multi_tf/scalp_3m_signal.py` | **2026-05-23**: 3m scalp — BB(20,2σ) 역추세 + RSI 35/65 극단 |
| `engine/signal/multi_tf/day_5m_signal.py` | **2026-05-23**: 5m day — Supertrend(10,3) flip + 거래량(prev-10 ×1.2+) |
| `engine/signal/multi_tf/day_15m_signal.py` | **2026-05-23**: 15m day — 1h HTF (EMA20/50) 정렬 + 15m EMA20 풀백 + breakout 트리거 |
| `engine/signal/multi_tf_confluence.py` | **2026-05-23**: 4-TF 동시 발화 등급 (D/B/A/S) + score boost (+5/+12/+20/+30) |
| `engine/execution/paper_broker.py` | 페이퍼 브로커 (롱/숏 회계) |
| `engine/execution/binance_virtual.py` | Binance 테스트넷 브로커 |
| `engine/notify/telegram.py` | 체결 알림 / 바이어스 알림 |
| `engine/notify/telegram_bot.py` | Telegram long polling 봇 엔진 |
| `engine/review/trade_logger.py` | JSON 매매 로그 (BUY-SELL 쌍 매칭 + P&L) |
| `engine/review/trade_journal.py` | JSONL 이벤트 저널 |
| `bot.py` | Telegram 봇 메인 러너 |
| `main.py` | CLI 진입점 (--once / --health / --daily-bias) |
| `config/settings.py` | 전체 설정 SSOT |

### 핵심 데이터 구조

| 구조체 | 정의 위치 | 주요 필드 |
|---|---|---|
| `Candle` | `engine/scanner/market_data.py` | timestamp, open, high, low, close, volume |
| `MarketSnapshot` | `engine/scanner/market_data.py` | symbol, mark_price, funding_rate, candles_15m, candles_1h, candles_4h, candles_1d |
| `TradeSignal` | `engine/signal/trend_pullback.py` | symbol, side, entry_price, stop_loss, take_profit_1/2, reason |
| `RiskContext` | `engine/risk/risk_engine.py` | equity, open_positions, mark_prices, daily_pnl |
| `DailyBiasReport` | `engine/analysis/daily_bias_report.py` | verdict, confidence, score, reasons |
| `SessionContext` | `engine/analysis/session_risk_schedule.py` | session, entry_permission, liquidity_score |

---

## 4. 환경변수

```bash
# 필수 (bot.py 실행 시)
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...

# Binance 데모 (binance_virtual 모드)
BINANCE_TESTNET_API_KEY=...
BINANCE_TESTNET_SECRET_KEY=...

# 선택 (없으면 graceful degradation)
FRED_API_KEY=...          # FOMC/CPI 경제 지표
NEWS_API_KEY=...          # 뉴스 헤드라인
CRYPTOPANIC_API_KEY=...   # 크립토패닉
NITTER_BASE_URL=...       # 커스텀 Nitter

# 킬스위치 freq-kill 튜닝 (선택)
CRYPTO_FREQ_KILL_WINDOW_MIN=10   # 기본 10분
CRYPTO_FREQ_KILL_COUNT=5         # 기본 5회

# Phase B (2026-05-23) — SEQ 4-mode 진입 품질
CRYPTO_SEQ_ENABLED=1                  # ON/OFF
CRYPTO_SEQ_LIVE_RR_MIN=1.5             # 보수 진입 임계
CRYPTO_SEQ_RR_ENTER_NOW=2.0            # ENTER_NOW 임계
CRYPTO_SEQ_RR_ABS_MIN=1.0              # 절대 SKIP 임계
CRYPTO_SEQ_DRIFT_THRESHOLD=0.001       # drift 임계
CRYPTO_SEQ_AGE_FRESH_MIN=2.0           # Fresh<2분
CRYPTO_SEQ_AGE_WARM_MIN=5.0            # Warm<5분
CRYPTO_SEQ_AGE_STALE_MIN=15.0          # Stale<15분
CRYPTO_SEQ_RVOL_MOM_HIGH=2.0
CRYPTO_SEQ_RVOL_MOM_MID=1.0
CRYPTO_SEQ_SIZE_FRESH_CONSERVATIVE=0.8 # ENTER_LIMIT_CONSERVATIVE 사이즈
CRYPTO_SEQ_SIZE_STALE=0.7

# Phase B (2026-05-23) — Half Kelly 동적 사이징
CRYPTO_KELLY_ENABLED=1
CRYPTO_KELLY_FRACTION=0.5              # Half Kelly (Thorp 1962)
CRYPTO_KELLY_MAX_PCT=0.05              # Hard cap 5%
CRYPTO_KELLY_MIN_SAMPLE=20

# 2026-05-23 — Multi-TF signal engines (1m/3m/5m/15m) + confluence
CRYPTO_MULTI_TF_ENABLED=1
CRYPTO_MTF_MIN_CONFLUENCE=2                    # 2+ TF 동시 발화 시 confluence 반환
CRYPTO_SCALP_1M_ENABLED=1
CRYPTO_SCALP_1M_VOL_MULT=1.5                   # prev-5 평균 대비 volume 배수
CRYPTO_SCALP_1M_RR_TARGET=1.5
CRYPTO_SCALP_3M_ENABLED=1
CRYPTO_SCALP_3M_RSI_LOW=35.0                   # 롱 진입 RSI 상한
CRYPTO_SCALP_3M_RSI_HIGH=65.0                  # 숏 진입 RSI 하한
CRYPTO_SCALP_3M_RR_TARGET=1.5
CRYPTO_DAY_5M_ENABLED=1
CRYPTO_DAY_5M_ST_PERIOD=10                     # Supertrend ATR period
CRYPTO_DAY_5M_ST_MULT=3.0                      # Supertrend multiplier
CRYPTO_DAY_5M_VOL_MULT=1.2                     # prev-10 평균 대비 volume 배수
CRYPTO_DAY_5M_RR_TARGET=1.5
CRYPTO_DAY_15M_ENABLED=1
CRYPTO_DAY_15M_PULLBACK_TOL=0.010              # ±1.0% EMA(20)-15m 풀백 허용범위
CRYPTO_DAY_15M_RR_TARGET=2.0

# Phase B (2026-05-23) — Duplicate position guard
CRYPTO_DUPLICATE_GUARD_ENABLED=1

# Phase D (2026-05-23) — Multi-symbol universe 확장
CRYPTO_UNIVERSE_TIER=                 # default(10) / extended(15) / custom — 미설정 시 settings.symbols 그대로
CRYPTO_CUSTOM_SYMBOLS=                # tier='custom' 시 BTCUSDT,ETHUSDT,...
CRYPTO_MIN_24H_VOLUME_USDT=100000000  # universe_builder 거래량 필터 (USDT)
CRYPTO_AVOID_EXTREME_FUNDING=1        # |funding|>threshold 종목 제외
CRYPTO_EXTREME_FUNDING_THRESHOLD=0.003 # 0.3% / 8h
CRYPTO_MAX_CONCURRENT_POSITIONS=5     # 동시 진입 cap (max_open_positions 와 별개)
CRYPTO_MAX_SINGLE_SYMBOL_PCT=0.30     # 단일 symbol 최대 비중 (equity 대비, leverage 무관)
CRYPTO_CORRELATION_BLOCK_THRESHOLD=0.80 # 고상관 동시 방향 진입 차단 ρ
CRYPTO_CORRELATION_GUARD_ENABLED=1

# IMP-355 (2026-06-05) — 대시보드 PnL 곡선 testnet→paper 연속화 (시각화 전용)
CRYPTO_DASHBOARD_CONTINUOUS_CURVE_ENABLED=1  # status.daily 누적선+성장률(TWR)을 전 venue 연속 표시.
                                             # 헤드라인 성과 숫자(win_rate/total_usdt/per-engine net-R/학습)는 paper-clean 유지.
                                             # =0 이면 paper-only 곡선(기존 동작).

# IMP-361/362 (2026-06-05) — macro regime SSOT + resolve 롤백 플래그
CRYPTO_MACRO_REGIME_RESOLVE_ENABLED=1        # engine.macro_regime_provider(SSOT)가 risk_regime을 산출해
                                             # threshold cell(scanner) + preset(signal) 양쪽에 동일 공급(IMP-075 복원).
                                             # =0 이면 regime "neutral" 고정(롤백 = IMP-361 OFF 동작과 동일).
# IMP-362: regime 은 이제 단일 provider(RLock+TTL 300s 캐시)에서만 산출 — scanner/signal 이중 산출 제거.
# CRYPTO_REGIME_CACHE_TTL_SEC(기본 300) 가 provider 재조회 주기. scan 시작마다 force_refresh 로 사이클 freeze.

# IMP-378 (2026-06-07) — combined_mult 무클램프 곱 ceiling/floor (position_sizing)
CRYPTO_COMBINED_MULT_CAP=                     # combined_mult(ev·seq·kelly·damper·grade·lves·
                                             # confluence·vol_target 곱) 상한. 미설정=무제한(기본 OFF).
                                             # 여러 배수 동시 발화 시 곱이 2.5x 초과 가능 → 예: 2.5 로 천장.
                                             # 하류 notional cap 은 실현 qty 만 묶고 곱 자체는 안 묶음.
CRYPTO_COMBINED_MULT_FLOOR=                   # combined_mult 하한(양수 under-floor 만 들어올림). 미설정=OFF.
                                             # 0(kelly no-entry skip)·음수(버그)는 절대 부활 안 시킴.
                                             # 둘 다 미설정 시 byte-identical no-op(기존 사이징 불변).
                                             # 모순 설정(floor>cap) 시 ceiling 이 항상 우선(runaway 방지).
                                             # clamp 발동 시 journal 'combined_mult_clamp' 이벤트 기록.

# QA (2026-06-07, Codex xhigh 안전감사 S1) — ghost-drop(외부/native disaster_stop·수동) 청산 회계
CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED=1            # 거래소 native STOP·외부·수동 청산으로 ghost-drop
                                             # (reconcile_runtime 의 del _positions)된 포지션의 회계
                                             # 반영 토글. ON(default=정합성/버그수정): 실현손익을
                                             # userTrades(SSOT)로 산출해 risk_engine.record_trade_result
                                             # (일손실/연속손실 킬스위치) + trade_logger(학습귀속)에
                                             # 기록 — 그동안 native/외부 청산 손실이 누락 카운팅돼
                                             # 리스크게이트가 우회되던 S1 갭 보강. =0 이면 회계 미반영
                                             # (기존 동작=ghost-drop 알림만) 으로 byte-identical 롤백.
                                             # 실현손익 SSOT=userTrades(잔량만 최근순 매칭 → TP1 등
                                             # 과거 부분익절과 비중첩=이중카운트 0). userTrades 미가용/
                                             # 모호 시에만 추정 폴백(risk 는 worst-of mark/SL/entry
                                             # 보수적 ≤0 — stale mark 가짜이익 게이트 우회 차단).
                                             # 알림(_notify_external_close)은 본 작업서 미변경.
CRYPTO_GHOST_DROP_USERTRADES_GRACE_MS=10000        # 위 회계의 userTrades lookahead end-bound grace(ms).
                                             # 탐지시각+grace 이후 체결은 매칭 제외(탐지 후 무관 체결이
                                             # 손익/streak 오염 차단) — grace 는 거래소↔로컬 clock skew
                                             # 흡수용.

# 2026-06-08 — 결정-피드백 작업기억(LLMReviewRequest.history) 배선
CRYPTO_AINC_HISTORY_LIMIT=3                   # AI Native 관리 LLM 의 history 슬롯에 주입할 직전
                                             # 대응(response_log) 건수. _build_review_request 가
                                             # load_recent_responses(symbol, side)로 최근순 N건을
                                             # 'RECENT DECISION HISTORY' 프롬프트 슬롯에 주입(직전
                                             # 결정 참조 = reward-guided working memory). None·
                                             # plumbing키(symbol/pair_id/decision_id/details) 드롭.
                                             # =0 이면 history=[] (기존 동작 byte-identical 롤백).
                                             # compact 프롬프트(IMP-370)는 history 미렌더 = 자동 제외.
                                             # history 소스=response_log(정적 관리액션 BE-R/TP/트레일
                                             # source=static + LLM 액션 source=llm; 아래 S2-3 플래그).
CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED=1        # S2-3 루프봉합 — 실행된 비-HOLD LLM 관리액션을
                                             # response_log 에도 source='llm' 으로 기록(action_executor
                                             # execute() 실행경로) → 다음 틱 history 에 'LLM 자신의 직전
                                             # 결정'(reasoning 포함) 노출. record-only·fail-soft(기록 실패가
                                             # 주문/실행 흐름 무영향). consumer-safe: p4_counterfactual 은
                                             # response_log 를 source=='static' 으로 필터 + LLM 은
                                             # ai_native_actions.jsonl 별도 read → double-count 0.
                                             # =0 이면 LLM 액션 미기록(history 는 정적 액션만 = 기존 동작 롤백).

# 2026-06-11 — LongShortRatioExtreme 절대임계 baseline-blind 교정(self-relative percentile observe)
CRYPTO_LSR_PERCENTILE_ENABLED=1               # MarketSnapshot.long_short_ratio_pct(군중 LSR 의 자기
                                             # 24h 분포 percentile) 적재 → entry_decisions context 에
                                             # decision_id 동반 기록. 근본: 절대 2.5/0.4 임계가 심볼/레짐
                                             # blind(군중 baseline BTC≈1.7~SOL≈3.4) → ETH median·SOL p10
                                             # 을 '극단'으로 오발화(LSR-endorsed 숏 55k=전체 진입 35%,
                                             # 100% short=0.4 롱쪽 사멸). percentile=symbol-adaptive '진짜
                                             # 극단' 측정. 행동 무변경 observe(signal 은 여전히 절대 임계).
                                             # enforce(절대→percentile 치환+episode dedup)는 pct cohort
                                             # n>=30 + /codex-quant 후. analyzer=scripts/analyze_lsr_threshold.py.
                                             # =0 이면 long_short_ratio_pct=None(byte-identical 기존동작).

# R4-② (2026-06-11) — macro regime 히스테리시스(dwell 평활)
CRYPTO_MACRO_REGIME_HYSTERESIS_MIN=0          # dwell-time(분). default 0=OFF=byte-identical(원시 라벨).
                                             # 근본: 원시 _classify_risk_regime(macro_bias.py)이 hard-
                                             # threshold(VIX≥25·SPX≤-1%)라 입력 경계진동 시 OFF↔NEUTRAL↔ON
                                             # whipsaw → preset/threshold cell 교란. >0 이면 기존
                                             # RegimeStateStore(dwell) 로 min_duration 내 반대 flip 보류
                                             # (직전 라벨 유지). dwell=wall-clock(_utc_now), 캐시 TTL=
                                             # monotonic(분리=시계 desync 차단). degraded/error 는 dwell·
                                             # 전이 우회(outage 가 dwell 오염 방지). store 실패=원시 fail-soft.
                                             # observe(항상): emit 라벨 전이 시 logger(macro_regime_transition)
                                             # → flip-rate cohort(scripts/analyze_macro_regime_transitions.py).
                                             # enforce(>0)는 whipsaw 빈도 cohort + /codex-safety 후.
                                             # ⚠️masking: enforce 시 genuine 전환을 최대 dwell window 만큼
                                             # 지연(kill_switch 직접경로 무관, D8 tighten 지연 가능=bounded).
# CRYPTO_MACRO_REGIME_HYSTERESIS_PATH         # (선택) dwell state 파일. 미설정=data/regime_state/_macro.json.

# 청산 게이트 정교화 (2026-06-09, session_2230) — pre-TP 이익트레일 'trend-alive 보류'
CRYPTO_PRE_TP_TRAIL_DEFER_MODE=observe        # off|observe|enforce. default observe. 데이터(210 closes):
                                             # Day15m swing TRAILING_SL 14/18 이 pre_tp_profit_trail(TP1전)
                                             # 트레일에서 발생 — MFE 1.40%→실현 +0.33%(1.07%p 반납),청산후
                                             # +0.89%(120m) 추세지속 = winner 조기절단. pre_tp_trail_defer
                                             # 가 adaptive_time_stop RUNNER 판정(trend_aligned∧fav_r≥proof∧
                                             # giveback≤cap) 이식해 트레일이 러너 조기절단하는지 판정.
                                             # observe=PRE_TP_TRAIL_DEFER_OBSERVE 기록만(트레일 정상=행동
                                             # 무변경, Codex S0/S1=0). enforce(미배선)=trend-alive 면 trail
                                             # skip — cohort(n≥30)+Codex(청산=codex_required)+peak-provenance
                                             # 가드 후에만. codex_required. reason='trend_alive_defer'=러너컷후보.
CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R=0.5         # RUNNER 입증 최소 favorable_r (ats CRYPTO_ATS_PROOF_R 와 동일 기본).
CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R=0.5      # peak 대비 되돌림 허용(초과=EXHAUSTION=보류안함). ats 와 동일 기본.
# (정합성 동시수정) load_recent_responses(LLM 작업기억 history)가 이제 executed=False(observe) 행 제외
# — *_OBSERVE counterfactual 이 'RECENT DECISION HISTORY'로 새던 누설 차단(기존 PRE_TP_GIVEBACK_OBSERVE 포함).

# 뉴스 매매 통합 (2026-06-09, WORK_news_trading_integration) — session_0830
CRYPTO_NEWS_FEED_ENABLED=0            # N1: LiveMarketDataClient.get_snapshot 이 news_feed.get_recent_news_cached
                                     # (전역 pool 1회 fetch+심볼필터, TTL, fail-soft)로 snapshot.news(as_dict
                                     # tuple) 채움 → 진입 컨텍스트(engine_profile)에 decision_id 와 기록(회고
                                     # join). =1 켜야 동작. record-only(주문 무영향). news_sentiment(float)는
                                     # 절대 미설정(events.py 진입 리스크게이트 도먼트 유지). =0 byte-identical.
CRYPTO_NEWS_FEED_LIMIT=8             # 스냅샷에 실을 심볼별 뉴스 건수.
CRYPTO_NEWS_FEED_TTL_SEC=180         # news_feed 캐시 TTL(전역 pool). per-tick·per-symbol fetch 폭주 차단.
CRYPTO_AINC_NEWS_CONTEXT_ENABLED=0   # N2(codex_required): 관리 LLM 프롬프트에 snapshot.news 재사용 주입
                                     # (추가 fetch 0). UNTRUSTED NEWS DATA 라벨+인젝션 방어로 렌더(full 본문만,
                                     # compact 제외). 뉴스는 LLM 제안 informs만 — sanitize_response/Safety
                                     # Constraints 가 모든 파라미터 클램프(SL후퇴·과대거리·addon cap 불변).
                                     # provenance=context_meta.news_seen(compact 시 미기록=거짓 차단). 효과는
                                     # 회고(M4) 채점 후 근거+Codex+승인 시에만 enforce. =0 byte-identical.
CRYPTO_AINC_NEWS_LIMIT=5             # 관리 프롬프트에 실을 뉴스 건수.

# AB-0025 (2026-06-09, codex_required) — 뉴스 high-severity → scenario force-refresh 트리거.
# IMP-375 G-FORCEREFRESH 의 뉴스 갭: AB-0021(급변/구조전환 force-refresh)에 뉴스 경로 연결.
CRYPTO_NEWS_FORCE_REFRESH_MODE=observe   # off|observe|enforce (default observe). _run_scan_once_impl 가
                                     # _ingest_news_gate 직후 _maybe_news_force_refresh(snapshots,settings) 호출.
                                     # snapshot.news(N1) headline → news_force_refresh.evaluate_news_triggers →
                                     # news_sentiment_gate.classify_headline(severity) → impact>=MIN 트리거.
                                     # observe=journal 이벤트('news_force_refresh_observe', source=news_gate)
                                     # 기록만(행동 byte-identical, orchestrator 미호출). enforce=
                                     # orchestrator.request_scenario_refresh(reason)(AB-0021, risk-neutral=
                                     # _force_refresh Event set→scenario cache 갱신; 주문/SL/사이징 무변경).
                                     # 안전: events.py news_sentiment 도먼트 유지(set 안 함)·should_block_entry
                                     # 미변경. enforce 는 데이터 채점+Codex+승인 후에만. =off byte-identical.
                                     # Codex review S0/S1=0(observe byte-identical·risk-neutral·fail-soft 확인).
CRYPTO_NEWS_REFRESH_MIN_IMPACT=70    # severity 임계(default 70=hack80/delist75/halt70 tier). 진입게이트
                                     # CRYPTO_NEWS_MIN_IMPACT(default 50)와 분리 — refresh 는 더 strict.
CRYPTO_NEWS_REFRESH_DEDUP_TTL_SEC=21600 # per-(symbol,headline) 재발화 차단 TTL=**6h**(헤드라인 관련성 수명).
                                     # 헤드라인 1건당 force-refresh ~1회 목표. ⚠️구 180s=fetch캐시 TTL 에 맞췄던
                                     # 버그 — AB-0025 enforce 채점(2026-06-09)서 동일 헤드라인 57회/3h 재발화
                                     # (TTL≈스캔간격→매스캔 만료) 적발 → 6h 로 수정(enforce 시 LLM 폭주 방지).
                                     # 진짜 새 전개=새 헤드라인=새 키로 재발화. seen-set 하드캡(_SEEN_MAX=512).
CRYPTO_NEWS_REFRESH_NEGATIVE_FILTER_ENABLED=1 # default ON. defensive-news FP 필터(force-refresh 전용):
                                     # rescue/white-hat/averted/thwarted/foiled 어휘 헤드라인은 impact≥임계라도
                                     # skip(관측 FP "Yuga Rescues...Exploit"=hack/80 제거). ⚠️**공유 classify_
                                     # headline 미변경** — 엔트리 게이트 보수 차단 유지(필터는 observe 경로뿐).
                                     # ⚠️알려진 recall hole(독립감사): 부분복구형("white hat returns $X but $Y
                                     # drained")은 real loss 인데 필터됨=FN — 단 risk-neutral 경로라 FN=refresh
                                     # 지연뿐. 키워드셋 확장(recovered/returns) 금물(FN↑). enforce 전 M4 FP/FN
                                     # 채점 필수. =0 byte-identical 롤백.

# AB-0032 후속 (2026-06-09, learning_loop §6) — mistake_ledger 학습 위생 가드.
# 반복실수 ledger(자가발전 판단 패널)가 가짜win/추정청산으로 오염되던 것 수정.
CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED=1  # default ON(정합성 가드). record_occurrence 가 pack trade 의
                                     # 학습 hygiene 플래그로 artifact 판정(reconstructor SSOT 재사용):
                                     # ① entry_stale_fake_win(가짜 0분 TP1=실제 트레이드 아님) → occurrence
                                     #    전량 제외. ② external_close_estimate(실제 청산·P&L 미검증) →
                                     #    occurrence 보존·net_r/outcome 만 제외(반복신호 보존+mean_R/loss_rate
                                     #    오염 차단; 전량제외 시 손실 ghost-drop 편중 survivorship 편향 방지).
                                     # per-artifact 정책은 CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED·
                                     # CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED(reconstructor) 상속.
                                     # =0 이면 기존 동작(artifact 도 실 net_r 기록=byte-identical 롤백).
                                     # 기존 오염 청소: python3 scripts/update_mistake_ledger.py --rebuild
                                     # (pack SSOT 재유도, atomic). Codex review+quant S0/S1=0(S2 과다제외 분리 반영).

# AB-0033 (2026-06-09, observe) — 진입 컨텍스트 capitulation 환경 라벨 + ledger row 확장.
CRYPTO_CAPITULATION_OBSERVE_ENABLED=1     # default ON(record-only). engine_profile._build_decision_context
                                     # 가 진입 ctx 에 capitulation_1h(1h RSI<30+vol≥2x+급락, fail-soft→False)
                                     # 기록 → ledger row + cohort stratify. ⚠️ **보조 환경맥락** — AB-0029
                                     # 진입봉 confirmation 1차 instrument 는 rvol_15m(기존). quant 감사:
                                     # 1h capitulation×15m Breakdown 진입=TF 불일치(15m capitulation ~35%
                                     # 무변별, support_bounce_study) → enforce 단독근거 금지. 진입결정·
                                     # conviction·attribution·mistake_id 무관(순수 ctx 기록). =0 byte-identical.
                                     # (ledger row symbol/exit_reason/capitulation_1h additive=confound 추적;
                                     # 독립 서브에이전트 감사 safety S0/S1=0·qa PASS, Codex 확인 Jun11 권장.)

# §16 B5 (2026-06-11) — approach character(②DIRECTION) observe. 진입 instrument 3층 완성.
CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED=1   # default ON(record-only). engine_profile._build_decision_context
                                     # 가 진입 ctx 에 appr_character(orderly/panic/neutral)·appr_predicts
                                     # (hold/break)·appr_thesis_aligned(예측방향=진입 side?)·appr_approaching
                                     # ·appr_rsi_14/vol_ratio/speed_pct 기록. 근본: B3 room(=WHERE 거리)이
                                     # driftless null(엣지 0)인 걸 채울 *방향 drift* 측정 = "이 진입이 zone 을
                                     # hold/break 하는 쪽으로 갔나". support_bounce_study/resistance_reject_study
                                     # 양측 실증공식 정확 포팅(경계 포함성까지: support panic RSI<30·orderly≥45 /
                                     # resistance panic≥70·orderly≤55 / sharp |6봉speed|≥3% / vol panic≥2.0·
                                     # orderly<1.3). B2 와 독립(접근성격=순수 price-action, zone_map 불요). 행동
                                     # 무변경 observe(진입결정·주문·사이징·conviction·attribution·mistake_id
                                     # 무관). cohort=analyze_approach_character.py(net-R by thesis_aligned +
                                     # §16 곱셈 cell aligned×room+ → multiplicative_gate_ready). enforce(방향
                                     # 게이트/regime hard-block DEMOTE→soft-prior)는 곱셈 cell n≥30 + /codex-quant
                                     # 후에만(단독 aligned 게이트 금지). Codex /codex-quant xhigh 3패스 S0/S1/S2=0.
                                     # =0 byte-identical(appr_* 키 미기록). 임계는 study 실증치지 직관 아님(0-A).

# §16 B5 후반 (2026-06-12) — reversal bear-bypass shadow(G9). reversal 롱 self-block 계측.
CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW=1     # default ON(observe·record-only). Wyckoff Spring·LiqRecover 가
                                     # bear regime block_long 으로 self-block 되어 라이브 0건인 걸 계측.
                                     # *방향성* bear block(direction_block.has_safety_block False)만 면제해
                                     # 패턴검출 계속 → would-fire 시 shadow 기록(shadow_runner.
                                     # log_blocked_opportunity, source=reversal_bear_bypass:<engine>) 후
                                     # **return None(실발화 X = real path byte-identical)**. 비방향 *안전*
                                     # 하드블록(volatility/event/stand_down/tier1 event)은 절대 면제 안 함.
                                     # forward net-R 은 라이브 refresh_open_shadow_signals 자동청산. SupportDip
                                     # 은 이미 directional bypass 실발화(CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK).
                                     # enforce(실발화 bypass)는 shadow cohort net-R + /codex-quant 후에만.
                                     # =0 완전 no-op(기존 self-abort = byte-identical 롤백). Codex S0/S1=0.

# §16-3 청산 깊이 (2026-06-12) — 엔진 TP vs 구조 depth observe('MR=TP@저항' 검증).
CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED=1      # default ON(observe·record-only). engine_profile
                                     # _build_decision_context 가 진입 ctx 에 tp_vs_structure(beyond/at/
                                     # short_of_structure)·tp1_r·tp_room_ratio 기록. 근본: 신호엔진 TP1/TP2
                                     # =고정 RR geometry(구조 무지) → MR 진입 TP 가 다음 구조(B3 eqr_room_fav_r
                                     # =다음 반대 zone) 너머면 도달난망→시간컷(B4 premature_cut). room=B3 동일
                                     # 소스. 행동 무변경(observe). cohort=analyze_exit_depth.py(net-R by
                                     # tp_vs_structure × MR/추세[exit_profile.is_tp_extend_denied] → 'MR×beyond
                                     # < MR×at = MR 은 TP@구조' 게이트). enforce(MR TP→구조 당김)는 cohort n≥30
                                     # + /codex-quant + backtest(post-exit drift=조기익절 승자컷 위험) 후에만.
                                     # =0 byte-identical(tp_* 키 미기록). Codex /codex-quant 2패스 S0/S1/S2=0.

# F3 (2026-06-12) — ALL_BLOCK 보호 SL carve-out(G18 생존갭). 안전 빵꾸.
CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT=1 # default ON(생존 우선). ALL_BLOCK 킬스위치가 SL/TP 자동청산
                                     # 까지 막아 **포지션을 SL 없이 가두던** 생존갭 교정(파산선 사수).
                                     # ON: ALL_BLOCK 이어도 *정적 보호 SL*(OrderRequest.protective_sl_exit
                                     # 표식 reduce_only)만 발화 — position_monitor 가 SL hit 시
                                     # _close_full(protective_sl=True), risk_engine 이 그 표식만 면제.
                                     # 신규진입·event_reducer/reverse-exit reduce_only·LLM 관리액션
                                     # (TIGHTEN_SL/TRAIL/EXTEND/DOWNGRADE)·TP익절은 ALL_BLOCK freeze 유지.
                                     # =0 byte-identical 롤백(기존 trap: ALL_BLOCK 이 보호 SL 까지 차단).
                                     # codex_required. Codex /codex-safety xhigh 2패스 S0/S1=0(carve-out
                                     # 을 protective_sl_exit 전용으로 좁힘[S1]·LLM freeze[S1]·테스트충돌 해소).

# [방향 재설계 2026-06-15, 도리#1·#6] CRYPTO_REGIME_DIRECTION_SOFT *삭제됨*. regime 방향정책
# (apply_regime_direction_policy hard/soft) 폐기 — 방향은 setup(지지존=롱·저항존=숏, meta-labeling)이
# 결정하고 regime/MTF/market_bias 는 confluence.score 소프트 가중(등급·우선순위)만, 방향 veto 아님.
# block_long/short = 안전 전용(volatility/event/stand_down/tier1). 토글 없음(코드 고정). 설계=
# pipeline/improvements/DIRECTION_LOGIC_REDESIGN.md. (regime_side_gate·thesis D3 잔여 veto 는 후속 사이트.)

# 레짐 엔진 observe (2026-06-12, SYSTEM_DIAGNOSIS §Part 2) — trend×vol×funding×OI → momentum verdict 계측.
CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED=1   # **기본 ON**(record-only, testnet=검증환경 도리; =0 으로만
                                     # 명시 OFF=byte-identical, A/B 분리용). 근거(§Part 2-2/2-3 실측 net-R,
                                     # 97 paper close): 손실은 균일하지 않고 *특정 시장상태에 집중* —
                                     # up_chop −0.49R(win25%)·funding_neg −0.36R·mid_rvol −0.31R·TF_mixed
                                     # −0.25R 에서 출혈, OI상승 −0.04R(win67%)·trend정렬·고rvol·down_trend
                                     # 에서 breakeven 근접. =1 켜면 engine_profile._build_decision_context 가
                                     # regime_classifier.classify_regime(이미 기록된 ctx 스칼라 regime/
                                     # trend_1h·4h/rvol_15m/funding_rate/oi_change_pct 를 analyze_conditional_ev
                                     # 와 동일 버킷으로 *합성* — 재계산 아님)로 momentum_verdict(allow/block/
                                     # neutral)를 산출해 진입 ctx 에 regime_verdict/regime_label/
                                     # regime_block_reasons 기록. block(출혈) 우선 precedence(allow 동시성립도
                                     # block). 행동 무변경 observe(진입결정·conviction·attribution·사이징·주문
                                     # 무관 — 어떤 소비자도 이 키를 읽지 않음). cohort=analyze_regime_ev.py
                                     # (verdict 를 raw 필드에서 *재유도* → 이 플래그 OFF 여도 측정됨). enforce
                                     # (verdict→진입차단)는 cohort n≥30 + /codex-quant 후 별도작업(범위 아님).
                                     # 임계는 §Part 2 실측치(직관 아님, 0-A) — Codex xhigh S0/S1=0. =0 byte-identical.

# P1 — 엔진×조건 net-R eligibility 층 (2026-06-12, SYSTEM_DIAGNOSIS §Part 2 / §5 P1, codex_required)
CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED=1  # **기본 ON**(record-only 검증완료 — testnet=검증환경 도리,
                                     # default-OFF 금지). OFF(=0)면 byte-identical(A/B 분리용). 근거(§2-1 leave-one-out·
                                     # §2-2 조건별 net-R, 98 paper close): fade 2엔진(FearGreedExtreme+
                                     # LongShortRatioExtreme, n40)=손실 64%(−11.9R). 유일 +EV 포켓=
                                     # LSR×funding_flat(+0.010R/n11/win55%). =1 켜면 engine_profile.
                                     # _build_decision_context 가 (chosen_engine, 현재 조건버킷) →
                                     # engine_eligibility.classify_eligibility(맵=data/eligibility_map.json,
                                     # net-R SSOT=build_learning_positions, build_eligibility_map.py 가 생성)로
                                     # verdict(eligible/downsize/suppress) 산출해 진입 ctx 에 elig_verdict/
                                     # elig_basis/elig_engine_net_r/elig_strength 기록. Kelly(글로벌 sizing)와
                                     # *겹치지 않는* 가치: ① 조건-aware(LSR funding_flat 포켓 보존 — Kelly
                                     # 글로벌은 LSR 통째 차단) ② eligibility 층(candidate-selection/gate_policy
                                     # 인접, sizing 아님). 행동 무변경 observe(진입결정·conviction·attribution·
                                     # 사이징·주문 무관 — 어떤 소비자도 이 키를 읽지 않음, regime_verdict 와 동일).
                                     # 맵 부재/손상 → 미기록(fail-soft). risk-monotonic(suppress strength=−EV
                                     # 깊이 비례, blanket 아님). cohort=analyze_eligibility_cohort.py(verdict 를
                                     # raw context+맵에서 *재유도* → 플래그 OFF 여도 측정; gate=**forward/OOS
                                     # cohort 전용** — in-sample 자명우위 배제, Codex S0). enforce(verdict→진입
                                     # 억제/축소)는 forward cohort n≥30 + /codex-quant 후 별도작업(범위 아님).
                                     # ⚠️ 레짐 게이트(regime_classifier)와 49 suppress 중 40 중복(redundant)·
                                     # 9 P1단독(엔진별 −EV) — enforce layering 순서는 forward 측정 후. 임계는
                                     # §Part 2 실측치(직관 아님, 0-A). Codex xhigh 2패스 S0/S1=0. =0 byte-identical.
# rollback: CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED=0 (.env 명시 OFF) → 봇 재시작. 맵 재빌드:
#           python3 scripts/build_eligibility_map.py --venue paper (read-only 산출물, 봇 로직·.env 무변경).

# P3 — AI Native LLM 관리층 복구 (2026-06-12, SYSTEM_DIAGNOSIS §3·§5 P3, codex_required)
# 라이브 근본확정: 관리 7b(POSITION_MANAGER)가 단일 ollama 경합으로 45s 타임아웃 25/25 →
# 제안 미생성 → 33h+ 0액션. + 진입 3b 가 format='json' 에서 verbose reasoning 발행해
# num_predict 예산 소진→confidence 키 truncate(106 missing). 처방=GBNF schema + staleness env + 진단계측.
CRYPTO_AINC_GBNF_SCHEMA_ENABLED=1            # default ON. ollama /api/generate 의 format 에 'json'
                                     # 대신 JSON Schema 객체를 실어 GBNF schema-constrained decoding →
                                     # required 키 누락 0(진입 confidence·관리 action/confidence 구조강제).
                                     # ⚠️ schema=*구문* 보장이지 런타임안전 대체 아님 — parse_response/
                                     # sanitize_response/ActionExecutor clamp(가격·SL후퇴·tier·kill) 전부 유지.
                                     # =0 롤백 → format='json' byte-identical(키 누락 가능 복귀).
CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC=15         # 비동기 LLM 제안 stale-drop 임계(초). default 15
                                     # (=레거시 byte-identical). ollama-7b 관리 latency(warm 11s,
                                     # 경합 시 ↑) 고려해 7b 운영 시 45~60 으로 넓힐 수 있음 — 단 widen=
                                     # 오래된 판단을 현재가에 적용 위험 → apply 직전 가격재검증(아래)이
                                     # widen 시에만 활성. 0/음수/파싱실패→15 복귀. ⚠️ widen=2-4(ollama
                                     # 동시성) 결정과 함께(주인님 결정). 명시 max_age_sec 인자(테스트)는 우선.
CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP=0.005  # widen 된 window 에서 propose-시점가 대비 apply-시점가
                                     # 허용 drift(0.5%). 초과 시 비-HOLD 제안 drop(stale-price SL/TP/exit
                                     # 차단, Codex S1). 0=drift 검증 비활성(가격 미상만 차단). HOLD 면제.
                                     # default 15 window 에선 이 블록 자체 skip=byte-identical.
CRYPTO_AINC_DIAG_INTERVAL_SEC=300           # 관리 파이프라인 진단 롤업 INFO 주기(초). default 300(5분).
                                     # propose/no_llm_skip/generated/fallback/stale_age/stale_opened/
                                     # stale_price/applied + mgmt_lat avg·max 를 한 줄 출력(그동안 silent
                                     # 이던 단계 가시화→재시작 후 근본확정·복구검증). record-only. 0=비활성.
```

---

## 5. 실행법

```bash
# 헬스체크
python3 main.py --health

# 일일 바이어스 레포트
python3 main.py --daily-bias --live-data

# 1회 스캔 (시그널만, 실행 없음)
python3 main.py --once --no-execute

# 1회 스캔 + Binance Futures virtual/testnet risk-gated 실행
# BINANCE_TESTNET_API_KEY / BINANCE_TESTNET_SECRET_KEY 필요
python3 main.py --once

# Telegram 봇 실행
python3 bot.py

# Telegram 봇 + 파일 로그 (백그라운드, tail -f 실시간 확인 가능)
CRYPTO_LOG_FILE=/tmp/cryptobot.log nohup python3 -u bot.py > /tmp/cryptobot.out 2>&1 &
tail -f /tmp/cryptobot.log

# 테스트
python3 -m pytest tests/ -q
```

---

## 6. 미해결 후속 작업

### 진행 중인 작업 (충돌 방지)

> **작업 시작 전 클레임 표시 → 완료 후 즉시 삭제**
> 형식: `- [진행중] 작업명 — YYYY-MM-DD`

---

### 대기 중 작업

| # | 항목 | 우선순위 |
|---|---|---|
| 1 | ~~Telegram 봇 토큰/챗ID 설정 및 실제 연결 테스트~~ ✅ 완료 (2026-05-16) | ~~높음~~ |
| 2 | ~~Binance 데모 API 키 연동 검증 (binance_virtual 실행)~~ ✅ 완료 (2026-05-23) — API 인증 OK, 잔고 USDT 5000/USDC 5000/BTC 0.01, canTrade=True | ~~높음~~ |
| 3 | ~~`engine/review/trade_logger.py` → bot.py `/positions` 명령어 연동~~ ✅ 완료 (2026-05-23) — engine_name(IMP-064a) + MFE/MAE(trade_logger) + 보유시간 + R-multiple(IMP-061) 표시 | ~~중간~~ |
| 4 | ~~킬스위치 freq-kill prune 주기 스케줄러 (bot.py 백그라운드)~~ ✅ 완료 (2026-05-23) — `_freq_kill_prune_loop` daemon thread, 60초 주기, `CRYPTO_FREQ_KILL_PRUNE_INTERVAL_SEC` 조정 | ~~중간~~ |

> **참고:** STOCKBOT_V2와 토큰 충돌로 CRYPTO_PROJECT 전용 봇 별도 생성 완료. deleteWebhook 선행 호출로 409 Conflict 예방 적용됨.

---

## 7. 알려진 이슈

| 이슈 | 원인 | 처리 |
|---|---|---|
| StaticMarketDataClient 테스트만 존재 | 실제 네트워크 테스트 없음 | 의도된 설계 — 네트워크 의존 테스트는 제외 |
| Nitter RSS 불안정 | 공개 Nitter 인스턴스 가용성 | `NITTER_BASE_URL` 미설정 시 자동 skip |
| FRED API 없으면 FOMC 하드코딩만 사용 | 키 없음 | graceful degradation 정상 동작 |

---

## 8. 블로그 작성 지침

> 블로그 작성 시에만 필요 → **상세 지침 분리: `pipeline/blog/CRYPTO_BLOG_GUIDE.md`**.
> 양식 SSOT: `/Users/ljm/STOCKBOT_V2/pipeline/docs/BLOG_TEMPLATE_GUIDE.md`. 작성 전 둘 다 정독.
