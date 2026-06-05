# CRYPTO_PROJECT — Claude 컨텍스트 가이드

> Reference only: 본 파일은 과거 Claude 세션 컨텍스트다.
> 현재 세션 지침은 `AGENTS.md`, 현재 Phase 권위는 `pipeline/improvements/PHASE_STATUS.md`, 파일/문서 분류 기준은 `pipeline/improvements/PROJECT_FILE_INDEX.md`를 우선한다.
> 마지막 업데이트: 2026-05-18 (0-F 자가 점검 4가지 추가 — 신총괄 부임 학습)

## Session Bootstrap — Phase 운영 보드

새 세션 시작 시 현재 Phase와 다음 작업은 `pipeline/improvements/PHASE_STATUS.md`를 먼저 확인한다. 상세 IMP backlog와 근거는 `pipeline/improvements/REGISTRY.md`를 확인한다. 다른 세션의 완료 결과는 `pipeline/results/session_*`에 저장하고, Phase 갱신은 그 저장 결과와 실제 검증 근거를 기준으로만 한다.

`REGISTRY.md`, `HANDOFF_CODEX.md`, 본 파일의 과거 Phase 번호는 active 실행 순서가 아니다. Phase 라벨이 충돌하면 `PHASE_STATUS.md`를 우선하고, 잔존 Phase 파일의 처리 상태는 `pipeline/improvements/PHASE_FILE_INDEX.md`를 확인한다.

---

## 0. Claude 행동 원칙 (최우선 적용)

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

#### 🚦 IMP 적용 표준 프로세스 (5단계)

**원칙: 단일 IMP = 단일 옵션 플래그.** 모든 변경은 켜고 끌 수 있어야 효과 분리·롤백 가능.

```
1. 백테스트 검증
   - PF / MDD / Sharpe / 총 P&L 4지표 모두 기준선 대비 측정
   - Grid search로 최적 파라미터 발굴
   - 결과 REGISTRY 또는 IMP-XXX.md 파일에 기록

2. settings.py 옵션(플래그) 추가 — 롤백/효과분리용
   - 플래그는 롤백·효과분리용이지 "기본 OFF"용이 아니다. **testnet 이 곧 검증 환경 → 신규 기능은 켜고 관측해야 검증된다.** 정합성/버그 수정은 ON 이 기본. 전략값은 백테 "효과없음/악화" 데이터 근거가 있을 때만 OFF (규칙으로 OFF 박기 금지).
   - validate()에 범위 체크 추가
   - 환경변수 오버라이드 가능하게 (load_settings 내)

3. 코드 흐름 연결 (격리 원칙)
   - simulator.py / signal engine / bot.py 중 해당 위치에만 최소 수정
   - 옵션이 OFF면 기존 코드 경로 그대로 (no-op 보장)
   - 다른 IMP 코드와 섞이지 않도록 명확한 주석 (# IMP-XXX: ...)

4. 회귀 테스트 + 신규 단위 테스트
   - python3 -m pytest tests/ -q → 전체 PASS (회귀 0건)
   - 옵션 ON/OFF 양쪽 동작 검증 테스트 추가
   - 옵션 활성화 시 백테스트 1회 실행 → 검증 단계 수치 재확인

5. REGISTRY 적용 이력 기록
   - IMP 상태 → ✅ 완료 (검증) 또는 🟢 적용 (코드 반영)
   - 적용 일자 / 활성화 여부 / 어느 설정으로 활성화되는지 명시
   - 롤백 방법 한 줄 기록 (예: `settings.imp_xxx_enabled = False`)

[6. Paper Trading 모니터링 — 별도 트랙]
   - 위 5단계 완료 후 paper / binance_virtual 환경에서 N주 관측
   - **켠 상태로 관측하는 것이 검증.** 효과 미달(데이터 근거) 시 플래그 OFF 로 롤백
```

#### 적용 시 금지 사항

❌ 5단계 중간에 다른 IMP 작업 끼워넣기 — 한 번에 하나만  
❌ 옵션 플래그 없이 코드 직접 변경 — 롤백 불가  
❌ 정합성/버그 수정을 "규칙상" default OFF 로 박기 — testnet 검증 자체를 막는다 (OFF 는 데이터 근거 있을 때만)  
❌ REGISTRY 미기록으로 적용 — 다른 세션에서 추적 불가  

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

- **호칭은 항상 "주인님"** — 다른 호칭 사용 금지.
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
| **Git** | 미설정 (git repository 아님) |

---

## 2. ⚠️ 절대 위반 금지 정책

### 정책 1: 실거래 절대 차단

| 구분 | 상태 |
|---|---|
| `paper` (PaperBroker) | ✅ 오프라인 smoke/test 경로로만 허용 |
| `binance_virtual` (데모 테스트넷) | ✅ 권장 런타임. `main.py`는 이 모드로 고정 |
| Binance 메인넷 실거래 발주 | ❌ **절대 금지** |
| 실거래 연결 코드 추가 | ❌ **절대 금지** |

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

> 블로그 양식 SSOT: `/Users/ljm/STOCKBOT_V2/pipeline/BLOG_TEMPLATE_GUIDE.md`
> 코인봇 개발일지 작성 시 반드시 해당 파일 전문 읽고 준수.

### 핵심 강제 규칙

| 규칙 | 내용 |
|---|---|
| 1인칭 시점 | "저/제가" 만 사용. "사용자/주인님/User" 3인칭 **절대 금지** |
| 코드블록 금지 | ` ``` ` 로 시작하는 블록 **절대 금지** (네이버 깨짐) |
| 인사 고정 | 본문 첫 줄 반드시 "안녕하세요, 똘맹이입니다 😊" |
| 결론 인용 | 본문 시작 직후 `> **"한 줄 결론"**` 인용블록 |
| 투자 유의사항 | 마무리 전 코인 도메인 유의사항 고정 (Testnet/실거래 운영 환경 명시) |
| 태그 | 18~25개, `#CRYPTOBOT` `#코인봇` `#자동매매` 등 포함 |
| 호들갑 금지 | "대박!", "혁신적!" 등 과도한 감탄사 자제 |

### 제목 형식

```
📊 [CRYPTOBOT 개발일지] {한 줄 후크} ({YYYY-MM-DD})
```

후크 = 결과 + 감정 + 숫자 1개 조합. 예: "숏 신호 엔진 3종 추가 — BB 스퀴즈 & 청산 반등 & 펀딩 중립 포착"

### 섹션 흐름 권장

1. 🚨 사건/발견 → 2. 🔍 진단 → 3. 💡 깨달음 → 4. 🔧 수정 → 5. ✅ 검증 → 6. 🌅 다음 단계

### AI 호출 패턴

```
다음 작업 내용을 /Users/ljm/STOCKBOT_V2/pipeline/BLOG_TEMPLATE_GUIDE.md 양식대로
{YYYY-MM-DD} 날짜 블로그로 작성해줘:

작업 내용:
- {라운드 요약}
운영 데이터:
- {신호 통계 / 결함}
도메인: coin
프로젝트명: CRYPTOBOT
```

### 2026-05-16 SSOT 신규 규칙 (BLOG_TEMPLATE_GUIDE.md §10-A, §10-B 동기화)

- **말투 변주 (§10-A):** "~요" / "~습니다" 비율 **7:3~6:4** 균형. 같은 종결어미 3연속 금지. 의문문/단언/감탄 변주 필수.
- **시각 다양화 (§10-B):** 표 ≥3개 / 인용블록 ≥4개 / 섹션당 이모지 ≥1 / 굵게 강조 섹션당 ≥1. 짧은 단락 + 긴 단락 교차.
- **이모지 톤 매핑:** 사건 😵🚨 / 진단 🔍 / 깨달음 💡 / 작업 🔧 / 검증 ✅ / 다음 🌅

### 블로그 작성 후 필수 검토 — 4단계 (SSOT §11-1 동기화, D 가장 중요)

게시 전 반드시 **A → B → C → D** 순서로 검수. 통과 후 1줄 메모 (`> _검수 통과: ..._`).

#### A. 오타 / 띄어쓰기

- 조사 띄어쓰기: ❌ "하는가 를" → ✅ "하는지를"
- 종결어미 자연도: "갔어요/갔거든요/갔었어요" 톤 일관
- 영문 약어 + 한글 조사: "BUY 가 / BUY 를" 띄어쓰기 통일
- 외래어 표기 / 숫자+단위 일관 ("100점", "+15%", "1:1.5")

#### B. 문맥 (문장 단위)

- 인용블록과 본문 톤 일치
- 💡 박스는 직전 문단의 자연스러운 풀이일 것 (뜬금없는 박스 X)
- 나열 시 형식 일관 ("첫째/둘째" 동일 형식)
- 한 문장 2줄 초과 시 분할
- **동의어 변주** — 한 단락에 같은 단어 3회+ 사용 X

#### C. 흐름 (구조 단위)

- **결론 ↔ 마무리 반복 금지** — 헤더 결론과 마무리는 **다른 각도**로 마감
- **섹션 간 자연 연결** — 끊기면 연결 다리 한 줄 삽입
- **시제 점프 X** — 한 섹션 안 과거/현재/미래 동시 등장 시 단락 분리
- **강조어 인플레이션** — "진짜/정말/핵심/무엇보다" 글 전체 **2회 이하**
- **섹션당 메시지 1개** — 톤 점프 금지
- 타임라인 일관 (글 작성 시점 기준 고정)
- 이모지 톤 일관 (감정/액션/검증이 섹션 의도와 일치)

#### D. 팩트 검증 (가장 중요) ⭐

- **직접 인용은 출처 검증** — 인용 못 하면 일반화 ("월가에서는...")
- **수치 정확성** — "100점 만점" 등 실제 코드 최대값 일치 확인
- **개수/카운트** — "엔진 11개" / "테스트 346건" 실제 코드와 대조
- **기능 명세** — 명령어 동작 / 환경변수 이름 / 모듈 개수가 현재 코드와 일치
- **인과 단언 주의** — "X 때문에 Y" 단정은 데이터 근거 있을 때만. 추측이면 "그게 원인 같다" 톤
- **상관 vs 인과 명확 구분**
- **테스트 통과율** — "전체 회귀 0건"은 실제 신규 회귀 0건일 때만
- **운영 환경 정확** — "paper" / "binance_virtual(testnet)" / "실거래" 구분. CRYPTO_PROJECT는 실거래 차단 정책 ([§2](#2-⚠️-절대-위반-금지-정책))
- **명령어 종류 정확** — "분석 명령" vs "발주 명령" 구분
- 날짜·기간 표현 정확 (CPI 발표 = 한국 21:30 또는 22:30, 펀딩비 8시간 주기 등)
- 프로젝트 현황 기술 = 실제 코드 일치 (없는 기능 "완성됐다" X)

#### E. 검수 통과 메모

검수 완료 후 글 하단에 1줄 추가:

```
> _검수 통과: {YYYY-MM-DD HH:MM} — 오타 {N}건 / 문맥 {N}건 / 흐름 {N}건 / 팩트 {N}건 수정_
```

> **A → B → C → D 4단계 모두 통과 전 "완성" 선언 금지.** D(팩트)가 가장 중요.

---

## 9. 운영 메모

- `bot.py` 는 Telegram 폴링(메인 스레드) + 스캔루프(daemon) + 모닝바이어스(daemon) 3스레드 구조.
- 스캔 주기 기본값: 300초 (5분). `--scan-interval` 인수로 변경 가능.
- 킬스위치 상태는 `data/kill_switch.json`에 디스크 영속화 → 봇 재시작 후에도 유지됨.
- 매매 로그: `data/trade_log.json` (JSON, BUY-SELL 쌍 매칭).
- 이벤트 저널: `reports/trade_journal.jsonl` (JSONL, 전체 이벤트).
- 실제 체결 없이 시그널만 보려면 `--no-execute` 플래그 사용.
- 블로그 작성 양식 SSOT: `/Users/ljm/STOCKBOT_V2/pipeline/BLOG_TEMPLATE_GUIDE.md` (§8 참조).
