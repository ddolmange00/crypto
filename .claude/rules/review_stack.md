# 독립 검수 스택 — Review SSOT (CRYPTO_PROJECT)

> 메인 루프 + 모든 서브에이전트 공통. 이 프로젝트는 **실거래 완전 차단(paper 섀도우 @ mainnet 공개데이터 단일 — binance_virtual/testnet 은퇴)** — CLAUDE.md §2 정책 불가침.
> V3 라이브 코드 = `00_auto_trade/src/auto_trade/**` 단일 트리. 실행 = `python3 -m auto_trade.app run`. 아래 review_priority 경로는 이 트리 기준이다.
> 구 `codex_delegation.md`(Codex/GPT-5.5 운영론)는 2026-07-02 제거 — 부활 시 git 이력에서 복원.

## 1. 현행 검수 스택 (4채널)

| 채널 | 정체 | 용도 |
|---|---|---|
| ① **자기 엄밀검증** | 작성자 본인 | 0-A/0-D + `pytest -q` + 호출부·계약·부호·None/NaN·lookahead 검토. 독립검수는 "완료 관문"이 아니라 맹점 커버 — 내 작업은 내가 먼저 검증 |
| ② **`/deep-review`** | 다관점 Claude 적대 하니스(`.claude/workflows/deep-review.js`) | 다양 실패모드 렌즈 병렬 Attack → 독립 skeptic Refute(오탐 제거) → Completeness critic. focus: `order-path` / `learning-loop` / `signal-side` / `general`. 맥락-독립이지 모델-독립 아님 |
| ③ **Grok 검수** (`invoke-grok` review) | 외부 frontier 모델(headless CLI) | **모델-독립 기본 채널 (역할배분 v2, 대표님 2026-07-18)** — 실행 probe 가능·V3 캠페인 슬라이스 검수의 표준 독립 렌즈(quant/safety Claude 렌즈와 2렌즈 짝). 자기완결 프롬프트 필수(Claude 맥락 없음)·findings는 실코드 대조 후 채택 |
| ③′ **`/indie-review`** | 로컬 ollama `deepseek-r1:7b` (`scripts/llm/independent_review.py`) | **모델-독립 보조** — 유출 0·무료·키불필요(코드가 기기 밖으로 안 나감). grok 불가 시 대체 또는 가산. 외부 provider(groq 등)는 `INDIE_REVIEW_ALLOW_EXTERNAL=1` 명시 옵트인 + 대표님이 공개 가능 코드라 직접 판단한 1회성 행위만. *능력*이 아닌 *독립성* 채널(7b 추론력 한계 — 오탐 많음, 실코드 대조 필수) |
| ④ **대표님 ChatGPT-웹 수동 교차** | 외부 frontier 모델(수동) | **최고위험 S0 영역만**(실거래누수·kill_switch우회·lookahead). throughput 낮음 — 진짜 필요한 파일만 |

**운영:** review_priority 영역 변경 = ② + ③ **둘 다**(순수 가산 — 독립 시각 겹칠수록 맹점 커버↑). **⚠️ 하니스 가동 중 커밋 금지 + 종료 후 `git status/diff` 대조 의무(2026-08-04 실사고: refuter 의 뮤테이션 프로브가 세션 만료로 미복원 → `git add -A` 가 라이브 배선 삭제를 커밋에 쓸어담음 — c017f0e7 오염).** 모든 finding 은 실코드 대조 후 채택(0-A/0-D — 맹신 금지). 검수 = 버그 + 개선아이디어 발굴이지 완료차단 게이트가 아님(**S0만 즉시 차단**).

**전략 연구 전용 게이트(2026-09-13 추가):** *전략*(진입 규칙·리밸런스 주기·팩터·파라미터) 변경은 위 4채널과 별도로
**계획 1회 + 완성 코드 1회**의 모델-독립 감사를 거친 뒤에야 백테/replay 숫자를 인용한다 — 감사 대상은 "코드가 도는가"가
아니라 **"구현이 계획한 전략과 같은 것인가"**(AI 코드는 완벽히 실행되면서 틀린 전략을 구현한다). 채널 우선순위·대체
규칙·근거·실존 확인(버전) = `pipeline/prompts/CHECKLIST_quant_backtest.md` §6, 방법론 = 같은 파일 §0.5(유죄 추정 4단)·
§2(홀드아웃 3요소). 검수자 체크리스트 반영 = `.claude/agents/strategy-reviewer.md` 11·12번.

**보조 채널(역할 구분):** 구현 후 회귀 확인 = `qa` 에이전트(pytest·import·킬스위치 상태) 또는 lead 직접, 수치 검증 = `backtester`(PF/승률/MDD) — 서명/수식 검수(`quant-reviewer`)와 역할 구분.

## 2. review_priority 영역 (검수 우선 적용 — 완료차단 아님)

```yaml
review_priority:                # 경로 = 00_auto_trade/src/auto_trade/ 기준
  order_execution: true        # app/entry_execution.py, app/exit_execution.py, execute/lifecycle.py
  risk_engine: true            # risk/engine.py (evaluate_entry_intent)
  position_sizing: true        # risk/sizing.py, risk/edge_policy.py(edge_sizing size_mult), qty 산출
  liquidation_logic: true      # manage/service.py·manage/lifecycle.py 청산/관리 액션, risk/liquidation.py
  stop_loss_logic: true        # manage/stops.py (enforce_no_retreat·apply_stop_update)
  portfolio_allocation: true   # risk/heat.py, risk/portfolio_reducer.py, concurrent cap
  broker_adapter: true         # execute/shadow.py (paper 섀도우 브로커 — 실거래 누수 1순위)
  gate_policy: true            # risk/edge_policy.py (edge gate)
  learning_loop: true          # 최중검수 — 아래 §5 참조
review_optional: [report_ui, dashboard, telegram_message, logging, metrics, docs, env_example]
```

기준: review_priority 변경은 구현 후 ②+③ 1회 검수 권장. **S0 발견 시에만 즉시 차단**, S1~S3은 보완 입력으로 처리 후 진행. optional 영역은 판단.

## 3. Findings Severity (S0~S3) + 처리 기준

```yaml
severity:
  S0:  # 치명 — 발견 즉시 hard-block (코드 가드)
    - real_money_leak      # mainnet 실주문 누수 (정책1) — 절대 불가침
    - policy_break         # kill_switch/심볼제한 우회 (정책2·3) — 절대 불가침
    - lookahead            # 미래누설 (학습·백테 오염)
  S1:  # 중대 — 보완 우선 입력 (진행 차단 아님, 즉시 수정 권장)
    - risk_miscalculation  # 사이징·레버리지·heat 오산
    - stoploss_bug         # SL 부호·방향·미발화
  S2:  # 일반 — 보완 입력 (logic_bug, edge_case)
    - latent_coupling      # 현재 무해하나 미래 배선/작업에서 터질 잠재 결합 결함(라벨·타입·소유권·스타일 불일치)
  S3:  # 경미 — defer 가능 (style, refactor)
```

- **latent_coupling 필수 체크 (PRINCIPLES §3-J):** 모든 검수는 "지금 에러 안 남·테스트 통과"에 안주하지 않고 **"이 구조가 앞으로의 작업·배선에서 에러를 유발하는가"를 반드시 점검**한다. 라벨/타입/소유권/스타일 불일치를 "현재 무해"로 넘기지 말고 findings 에 명시(S2, 침묵 금지). 착수 시점 사전 분리로 원천 제거를 우선한다(애매함 방치 = 대충 넘기기 금지).

- **S0:** 채택된(=실코드 확인된) S0 발견 시 **즉시 차단** — 해소 전 진행 불가. 코드 가드는 어떤 이유로도 우회 금지.
- **S1~S2:** 보완 우선 입력. 진행 비차단 — findings 를 세션결과에 기록하고 보완.
- **S3:** defer 가능(세션결과 기록).

## 4. Finding 3분류 (accepted / rejected / uncertain) — 오탐 추적

검수 채널(특히 로컬 7b)은 환각·오탐이 많다. 모든 finding 을 3분류하고 **근거 1줄**씩 남긴다:

- **accepted** — 실코드로 진짜 확인 → 수정 대상 (예: "SL 부호 버그 manage/stops.py:52 실확인")
- **rejected** — 환각/오탐 → 기각 (예: "공식 틀렸다 주장 → 실코드 0-A 표준식과 일치")
- **uncertain** — 코드상 모호 → paper 섀도우/데이터 검증 필요. defer 하되 세션결과에 남겨 추적 유지.

## 5. Learning Loop 변경 = 최중검수

학습 루프는 주문보다 위험하다: 학습 오류 → 파라미터 오염 → **모든 엔진 오염**. 학습 lookahead = S0.
대상(경로 = `00_auto_trade/src/auto_trade/`): `learn/ledger.py`(durable 결정 저널 learning.sqlite3)·`learn/attribution.py`·`learn/calibration.py`·`learn/point_in_time.py`(PIT/no-lookahead)·`learn/effective_n.py`·`learn/acceptance.py`·`learn/trials.py`·`manage/conviction.py`·`infra/decision_journal.py`·경험 체인(decision_id/sl_basis).
→ `/deep-review learning-loop` + `/indie-review --focus learning-loop` 둘 다, 0-A 가장 엄격 적용(엔진 코드 안 읽고 key_conditions/conviction 직관 추정 금지 — 2026-05-30 실사고).

## 6. 서브에이전트 불변 규칙

- **병렬 캡 = 동시 3~5.** 그 이상은 조정 오버헤드가 이득을 잡아먹는다. 프롬프트에 개수·범위 명시(막연한 "병렬화" 금지).
- **서브에이전트는 공짜가 아니다.** multi-agent ≈ 단일 대비 ~15x 토큰 + 상호의존 작업엔 열위. **흡수하는 verbose 출력 > 기동 오버헤드일 때만** 스폰(pytest/백테/대용량 로그 위임 등). 구현 자체는 위임 대상 아님.
- **named agent 우선 결정트리:** ①정의된 역할 매핑(검증·백테·QA·문서·자료분석)? → named agent(researcher/safety-auditor/backtester/qa/doc-curator/material-analyst…) ②역할 무관 단발 탐색? → Explore ③역할 무관 병렬 기계작업(N파일 동형)? → general-purpose ×N. read-only 역할은 도구레이어에서 mutation 불가.
- **적대검증 서브에이전트 조건:** ①**≥2 distinct lens**(safety-auditor + quant/qa 등) ②**적대 프레이밍(REFUTE)** ③결과 실코드 대조 후 채택. 서브는 lead 와 모델 맹점을 부분 공유 → S0 은 모델-독립 채널(③/④) 교차 권장.
- **2-lens 표준 = `safety-auditor` + `quant-reviewer`(REFUTE)** — 실행/안전 breadth + 수식·부호·lookahead·통계 적대 재계산. SSOT = `pipeline/prompts/execution_safety_auditor.md` / `pipeline/prompts/quant_reviewer.md`.
- **artifact handoff 의무.** 각 서브에이전트는 `pipeline/results/ROLE_OUTPUT_CONTRACT.md` 형식의 구조화 산출로 반환, lead 가 병합. 자유서술 합치기 금지.
- **severity 분류 = §3 고정.** 외부 워크플로의 임의 퍼센트 기준을 들여오지 않는다. S0만 hard-block.

## 7. 서브에이전트 output 필수 양식

① Role/goal ② Inspected scope(파일·grep어) ③ Facts checked(직접 확인만) ④ Files changed(없으면 none) ⑤ Findings: S0~S3 × accepted/rejected/uncertain(근거 1줄) + **검수 채널 사용 내역**(deep-review/indie-review/자체) ⑥ **S0 미해소 잔존 여부**(있으면 즉시 차단, S1~S3은 보완 입력으로 기록) ⑦ Recommendation: apply now / defer / reject.
