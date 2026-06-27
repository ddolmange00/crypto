---
description: CRYPTO_PROJECT /goal — 모호한 목표를 검증가능한 실행 계약으로 수렴시킨 뒤 skeleton-first 로 실행. 인자=대표님 목표/작업
---

# CRYPTO_PROJECT `/goal`

`/goal`은 단순 계획이 아니라 **검증 가능한 실행 계약**이다. 대표님 요청을 좁은 예시 구현으로 줄이지 말고,
먼저 Goal Contract 를 만든 뒤 `AGENTS.md` §Work Method(skeleton-first), `project_brain/`, 현재 Phase board,
코드 가드 안에서 실행한다. 목표가 명확·저위험이면 계약 작성 후 **묻지 말고 진행**한다.

> 상세 품질기준·인터뷰 질문은행·lint = `qiaomu-goal-meta-skill`(`references/goal-command-playbook.md`,
> `references/default-goal-strategy.md`, `references/interview-checklist.md`, `scripts/lint_goal_command.py`).
> 본 명령은 그 스킬의 CRYPTO 적응·자급 버전이다.

## 입력

$ARGUMENTS

비어 있으면 대표님에게 목표를 한 줄로 다시 달라고 짧게 요청한다.

## 1. 먼저 분류 (1문장) — 어떤 종류의 목표인가

- **친숙 vs 미지 도메인**: 미지면 *discovery-first* — 도메인 규칙을 지어내지 말고 권위 문서/실코드/runtime
  증거를 먼저 읽게 만드는 계약으로.
- **저위험 vs 고위험**: 저위험 미지점은 **보수적 best default 채택 + 1문장 사유** 후 진행. 고위험(주문/리스크/
  청산/사이징/학습·실거래 정책)은 계약에 codex_required 검수 + 대표님 게이트를 명시.
- **신규 vs 기존 코드**: 기존이면 `Observe→Scenario→Thesis→RiskGate→Execution→Manage` 어느 계층인지 file:line 으로.

## 2. Goal Contract 작성 (한국어, 8항목, placeholder 금지)

**첫 출력은 빈 템플릿이 아니라 placeholder 없는 *최선 실행버전*이다**(대표님이 그대로 복사·승인할 수 있게).
`/goal` 명령문을 따로 복사해야 하면 prefix 는 반드시 `/goal`.

1. **목표 결과**: 활동이 아니라 끝났을 때 사실로 확인 가능한 *상태*.
2. **검증**: 실행할 정확한 명령·로그·파일·리포트·runtime evidence(모호한 "잘 됨/고급" 금지 — 명령/증거로 번역).
3. **제약**: 바꾸면 안 되는 동작·공개 계약·데이터 형식·코드 가드.
4. **경계**: 허용 파일/디렉터리 + 금지 파일/디렉터리(구체적으로 — "필요한 건 다 수정" 같은 광범위 경계 금지).
5. **반복 전략**: 한 번에 한 초점, 실패 후 로그/테스트/문서 등 *새 증거*를 보고 조정(증거 없는 재시도 금지).
6. **완료 조건**: 어떤 증거가 있으면 멈추는지(증명되면 멈춤).
7. **일시정지 조건**: 대표님 결정, credentials, `.env`, paid service, destructive action, live/mainnet order,
   scope conflict, 같은 blocker 3연속.
8. **증거 기록**: 의미 있는 작업이면 `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md`.

## 3. 모호하면 — numbered 선택지 (옵션 되묻기 남발 금지)

저위험 미지점은 default 로 진행하고, **비용·위험·소유권·제품 방향·외부 권한이 바뀌는 것만** 묻는다.
물을 땐 `AskUserQuestion` 으로 2~4개 번호 선택지 + 권장 default(첫 항목)로. 정책급·실거래·SSOT 전면개편만
멈춰서 확인하고, 그 외는 1줄 정정 후 직진.

## 4. CRYPTO 고정 제약

- 호칭 항상 **대표님**. 예시는 의도 설명용 샘플(명시 "이 예시만" 아니면 큰 틀·계층·공통 계약부터).
- 전략 = 주문 실행기가 아니라 Thesis 참고 의견 생산자. 주문은 단일 경로
  `Observe→Scenario→Thesis→RiskGate→Execution→Manage`.
- **코드 가드(불가침)**: Binance mainnet/live 주문·실계좌 발주 금지(if mainnet→raise), kill_switch·심볼제한·
  risk-gate·duplicate-guard 우회 금지.
- `.env`·credentials·external-service auth·Notion publish·runtime collector start·live execution·dependency
  install 은 명시 승인 없이는 안 함.
- **안전은 목표가 아니라 제약이다(make-money 북극성).** 잔액 0 + testnet/paper 전용 테스트 단계 → observe-first/
  cohort n≥30/default-OFF/완료차단 게이트 도리는 쓰지 않는다. **검수에서 S0(실거래 누수 / kill_switch·심볼제한
  우회 / lookahead)만 즉시 차단**, S1~S3 은 보완 입력. (SSOT = AGENTS §Work Method.)
- Phase/status 주장은 `pipeline/improvements/PHASE_STATUS.md`(skeleton-first 보드) + 실제 검증 결과 근거.

## 5. Bootstrap / Discovery (작업 전)

- `AGENTS.md`(특히 §Work Method) · `project_brain/CHARTER.md` · `MISSION.md` · `AUTHORITY.md` ·
  `project_brain/state/STATUS.md` · 최신 `project_brain/state/JOURNAL/`
- `pipeline/improvements/PHASE_STATUS.md`(현재 Phase·뼈대 spine) · 컴포넌트 상세 = `flow/<layer>/<pkg>.md`
- 최신 관련 `pipeline/results/session_*`
- 파일 범위 명확 시 `python3 scripts/task_packet.py --goal "<목표>" --paths <files...>`.
  불명확하면 read-only mapping 으로 target 좁힌 뒤 task packet.

## 6. 슬라이스 절차 (skeleton-first — AGENTS §Work Method)

`자료조사 → 구현계획 → 구현(갈아엎기) → 검수 → 보완 → 검수`.
- **자료조사**: 설치된 검색 CLI 스택 *최대 활용* — Exa(`mcporter call 'exa.web_search_exa(...)'`)→전문 fetch
  (Exa/Jina)→blocked면 insane-search→다출처 종합 `deep-research`; 트위터/유튜브/GitHub/RSS = agent-reach
  (**read-only**); WebSearch/WebFetch. CLI=Bash 필요(lead/general-purpose). 검색결과=가설→실코드/공식문서 대조.
  결과는 `flow/<layer>/<pkg>.md` `## 자료조사·아이디어` 누적.
- **구현계획**: 같은 flow 문서에 공식·수치근거·실코드 매핑·계약.
- **구현**: 실경로에 갈아끼움(0-A: 수정 전 함수전문·반환·import·호출부 read, 추정 금지).
- **검수**: 버그+개선아이디어 발굴을 꼼꼼·다관점으로 — Codex 영역매칭 슬래시(`/codex-safety`·`/codex-quant`·
  `/codex-review`·`/gpt-structure`) + 자체 `/deep-review`(focus 매칭) + 역할 에이전트 ≥2 적대렌즈. 둘 다 가산.
- **보완→검수**: 발견 반영 후 재확인.
- 성능검증(AUC/IC/PF/net-R)은 전 컴포넌트 완성+봇 ON 후 "제일 마지막".

## 7. 실행 정책

- 목표가 충분히 명확·저위험이면 묻지 말고 진행.
- 같은 실패 반복 금지 — 같은 blocker 3연속이면 `blocked` 보고.
- 완료 전 `verification-before-completion`: 방금 실행한 검증 결과만 말한다(의도·코드인스펙션만으로 완료선언 금지).

## 8. Quality Bar — 강한 goal 인가

강한 goal: ①하나의 구체 결과 ②정확한 검증 명령/증거 ③무관 파일·시크릿·기본 브랜치 보호 ④write 경계 명시
⑤실패 후 반복법 ⑥증명되면 멈춤 ⑦인간결정·크리덴셜·반복 blocker 면 일시정지.

**거부·수정**할 goal: "더 좋게/끝내/버그수정"만 · 검증 없음 · repo/머신 전체 편집 권한 · 새 증거 없는 재시도 ·
모호어("고급·professional·자연스럽게")를 검증으로 둠 · `[목표]` 같은 placeholder 잔존 · 외부 auth/시크릿/결제/
파괴적 작업/모호한 제품결정에 일시정지 조건 없음.

## 9. 최소 출력 형태 (채워서 — placeholder 없이)

```text
목표 결과:
검증:
제약:
경계:
반복 전략:
완료 조건:
일시정지 조건:
증거 기록:
```

이 계약을 placeholder 없이 채워 작성한 뒤, pause 조건이 없으면 §6 슬라이스 절차로 실행한다.

> 산출물이 *파일*인 `/goal`(별도 goal 문서로 저장하는 경우)이면
> `python3 ~/.codex/skills/qiaomu-goal-meta-skill/scripts/lint_goal_command.py <file>` 로 placeholder·필수마커
> 검증. 인라인 계약은 불요이고, **본 명령 템플릿(goal.md) 자체는 lint 대상이 아니다**(빈 레이블·`[목표]` 부정예시가
> 정상 매치되어 의도적으로 fail 한다 — lint 는 *채워진 인스턴스 산출물* 용).
