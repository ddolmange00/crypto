# SELF_DEV — Claude 자가발전 루프 (대표님 GOAL, 2026-06-21)

> 봇에 self-evolution 루프가 있듯, **Claude(나) 자체도 매 사이클 더 똑똑해지고 부족한 점을 채운다.**
> `project_brain/`(봇/시스템 자가발전)·AGENTS "Standing capability-upgrade loop"(자료-투척 수동)와 **상보**:
> 이건 **자가-구동(self-driven)** — 대표님 지시·자료 없이도 내 실수·갭을 스스로 찾아 역량을 키운다.

## 한 줄
**매 사이클 ①내 실수/갭을 스스로 진단 → ②전용 스킬·에이전트·가드레일을 자작 → ③필요한 도구(CLI/MCP/커넥터/플러그인)를 발굴·검증·설치 → ④기록·검증해 다음 세션이 더 강하게 시작.**

## 4단 루프 (슬래시 `/self-improve` 가 실행)

1. **Reflect(반성·진단)** — 최근 세션(transcript/JOURNAL/memory) + `LESSONS.md` 미해결분에서:
   - (a) 저지른 *실수* (예: 2026-06-21 PaperBroker probe 가 라이브 paper 상태 오염)
   - (b) 반복된 *마찰* (같은 수동작업·우회·재확인)
   - (c) *역량 갭* (못 했거나 어렵게 우회한 것 — 도구·스킬·지식 부재)
2. **Triage(분류)** — 각 항목을 산출물로 매핑:
   - 규칙/가드레일 → `LESSONS.md`(append) + 영속 memory/AGENTS fold
   - 반복 워크플로 → **전용 스킬 자작**(`.claude/skills/<name>/SKILL.md` 또는 `.claude/commands/<name>.md`)
   - 역할 갭 → **에이전트 자작**(`.claude/agents/<name>.md`, prompts SSOT 정합)
   - 도구 부재 → **발굴·검증·설치**(CLI/MCP/커넥터/플러그인, §도구 획득)
3. **Act(자작·획득)** — 위 산출물을 *실제로 생성*하고 즉시 검증(스킬 로드/명령 파싱/pytest/import).
4. **Record(기록)** — 사이클 결과를 `LESSONS.md` + `CAPABILITY_WISHLIST.md` 에 남기고, 항구 규칙은
   AGENTS.md/memory 로 fold(다음 세션 default). 막히면 다음 안전 항목으로(1건 전진+검증+기록).

## 권한 경계 (대표님 2026-06-21: "스스로 만들고 스스로 찾고 설치")

| 작업 | 자율도 |
|---|---|
| 전용 스킬/명령/에이전트/가드레일/memory **자작** (내가 쓰는 코드) | ✅ **완전 자율** + 통보 |
| 설치된 도구의 CLI **래퍼/스킬화** | ✅ 완전 자율 |
| 외부 CLI/MCP/마켓 스킬/플러그인/커넥터 **발굴·검증** | ✅ 자율(Vetting Gate 8범주 실행) |
| **저위험 read-only dev 도구**(린터/포매터/정적분석기 — 코드 미실행·네트워크X·시크릿X) 설치 | ✅ **standing 승인**(대표님 2026-06-21): Vetting 통과 시 설치+통보(재허락 X). 예: ruff. |
| 그 외 외부 코드 **설치/등록**(외부코드 실행·네트워크·시크릿·런타임/프로덕션 의존성·MCP 서버) | ⚠️ Vetting 통과 + 후보 surface→대표님 1-click 승인 (supply-chain 가드 불가침, AGENTS Vetting Gate) |
| **불가침(자율 절대 금지)** | 실거래 mainnet 발주·kill_switch 우회·심볼제한 우회·시크릿 노출·파괴적 비가역 작업 |

## 거버넌스 (aibrain 원칙 차용)
- **보강은 자유, 완화는 엄격**(가드 약화는 증거+검증 필수, EVOLUTION.md 비대칭 원칙).
- **가역 우선** — 자작물은 git 추적(롤백 가능), 외부설치는 백업/제거 가능.
- **검증 없이 "추가됨" 금지** — 스킬은 로드 확인, 명령은 파싱, 코드는 pytest/import.
- **"referenced ≠ installed"** 구분(AGENTS Vetting Gate).
- 한 사이클 1~3건(폭주 금지), 진척은 LESSONS/WISHLIST 에 기록해 이어받기.

## 성공 신호
대표님이 "이것도 해" 안 해도, 매 사이클 내가 실수에서 가드를 만들고, 반복작업을 스킬로 굳히고,
부족한 도구를 찾아 채우며 — **세션마다 측정 가능하게 더 유능해진다.**

## 파일
- `LESSONS.md` — 실수·갭 → 도출 개선 (append-only 원장, SSOT).
- `CAPABILITY_WISHLIST.md` — 원하는 역량/도구 후보 + 상태(wanted/vetting/installed/rejected).
- 실행 = `/self-improve` (`.claude/commands/self-improve.md`).
