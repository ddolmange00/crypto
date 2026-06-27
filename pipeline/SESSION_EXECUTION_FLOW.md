# CRYPTO_PROJECT — 세션 AI 작업 실행 구조 (MCP·스킬 포함)

> 새 세션이 무엇을 읽고(0) · 어떤 규칙을 숙지하고(1) · 작업유형별로 어떤 주체/MCP/스킬을
> 자율 동원하며(2) · 편집마다 무엇이 강제되고(3) · 완료(4)·종료 후(5) 무엇을 하는지.
> 2026-06-08 기준 실제 파일·동작. 렌더: Obsidian / GitHub / VS Code Mermaid / mermaid.live.

```mermaid
flowchart TD
  subgraph P0["0 · 세션 적재"]
    A0["자동주입<br/>CLAUDE.md · codex_delegation.md · MEMORY.md<br/>skills 목록 · .claude/agents 등록 · settings.json hooks 활성"]
    A1["부트스트랩 읽기<br/>aibrain CHARTER→MISSION→AUTHORITY→STATUS→JOURNAL<br/>→ PHASE_STATUS.md → AGENTS.md"]
    A0 --> A1
  end
  subgraph P1["1 · 규칙 숙지"]
    R0["의도해석: 예시≠구현목표<br/>큰 틀·계층·공통계약 먼저"]
    R1["행동: 0-A 추정금지 · 0-D 팩트검수 · 0-F 종료4점검"]
    R2["안전 불가침: 실거래차단 · kill_switch · 심볼제한 · 메인넷주문 금지"]
    R3["라우팅 도리: 구현=Claude / 적대검증=Codex / 넓이=서브에이전트"]
  end
  subgraph P2["2 · 작업유형별 자동 라우팅"]
    T1["코드 작성·수정<br/>메인 Claude"]
    T2["위험코드 내 실수<br/>Codex 독립검증"]
    T3["탐색·매핑<br/>Explore 병렬"]
    T4["병렬 기계작업<br/>general-purpose xN (3~5)"]
    T5["역할 작업<br/>.claude/agents 11"]
    T6["버리는 발산<br/>ollama 무료"]
  end
  subgraph AG["네이티브 서브에이전트 · description 자동선택"]
    G1["researcher · RO"]
    G2["safety-reviewer · RO"]
    G3["backtester · +Bash RO"]
    G4["qa · +Bash RO"]
    G5["coder · Edit/Write"]
    G6["doc-curator"]
    G7["material-analyst"]
    G8["blog-writer/-reviewer · media-planner · notion-publisher"]
  end
  subgraph MCP["MCP 무기고 · 자율 사용"]
    M1["codex gpt-5.5 Pro쿼터<br/>적대검증 · 프로젝트 등록(.mcp.json)"]
    M2["ollama 로컬무료<br/>발산·1차탐색"]
    M3["시장데이터 RO<br/>Massive Market Data · Crypto.com<br/>교차확인용 · 로컬 Binance/Deribit 우선"]
    M4["게이트형 · 명시요청/승인<br/>notion 발행 · computer-use/chrome UI · filesystem"]
  end
  subgraph SK["스킬·명령 · 자율 사용"]
    K1["검증: /codex-review /codex-safety /codex-quant<br/>/codex-test /codex-redteam /gpt-structure"]
    K2["보안·리뷰: /security-review · engineering:code-review · /verify · /simplify<br/>Superpowers-derived debug/TDD/verify/review skills"]
    K3["자료·연구: openai-docs · agent-reach · insane-search · web/browser · GitHub/Drive/Notion connectors<br/>cookie/login 채널과 bypass성 확장은 task-gated"]
    K4["데이터·백테분석: jupyter-notebook · spreadsheets · repo scripts<br/>data:analyze/create-viz/validate-data"]
    K5["문서·산출: documents · presentations · spreadsheets · pdf<br/>blog roles · humanizer-zh"]
    K6["운영/목표/메모리/그래프: /goal · /run · /loop · built-in memory+aibrain<br/>qiaomu-goal-meta-skill · GitNexus/claude-mem류는 install-gated"]
  end
  subgraph GT["3 · 강제 레이어 STOP · 편집/Bash 마다"]
    PA["PreToolUse: 메인넷ep/LIVE/secret 도입 → DENY · .env/안전툴링 → ASK"]
    PB["PostToolUse: 편집후 py_compile+safety_check · Bash후 git-dirty 백스톱(세션 dedup)"]
  end
  subgraph DN["4 · 완료 게이트"]
    D1["pytest 전체 PASS · safety_invariant_check · prompt_drift_audit"]
    D2["codex_required 변경 → codex 검증 1회 · 채택 S0/S1 있으면 완료 차단"]
  end
  subgraph AF["5 · 종료 후"]
    F1["session_result 기록 · 메모리/REGISTRY/backlog 갱신"]
    F2["PHASE_STATUS 증거 있을 때만 · 보고 핵심요약(완료/리스크/차단/다음)"]
  end

  P0 --> P1 --> P2
  T5 --> AG
  T2 --> M1
  T6 --> M2
  T3 --> M3
  T1 --> K2
  T5 --> K3
  P2 --> GT --> DN --> AF
  D2 -.-> M1
  D1 -.-> K1
```

## 범례 — 자율 사용 가능 자원

### MCP (프로젝트 등록 = codex 단독; 나머지는 세션 가용)
| MCP | 용도 | 자율성 |
|---|---|---|
| `mcp__codex__codex` (gpt-5.5) | 적대 검증·안전감사·구조감사 | **자율** (Pro 쿼터, .mcp.json 등록) |
| `mcp__ollama__*` (로컬) | 버리는 발산·1차 탐색 | **자율** (무료) |
| Massive Market Data · Crypto.com Exchange | 시장데이터 읽기 교차확인 | 읽기전용, 로컬 Binance/Deribit 클라이언트 우선 |
| notion · computer-use/chrome · filesystem | 발행 / UI 자동화 / 파일 | **게이트형**(명시 요청·승인 시에만) |

### 스킬·슬래시 명령
| 묶음 | 항목 | 트리거 |
|---|---|---|
| 검증(프로젝트) | `/codex-review` `/codex-safety` `/codex-quant` `/codex-test` `/codex-redteam` `/gpt-structure` | codex_required 영역 변경 후 |
| 보안·리뷰 | `/security-review` · `engineering:code-review` · `/verify` · `/simplify` | diff 리뷰·구현 검증 |
| Superpowers-derived | `writing-plans` · `executing-plans` · `test-driven-development` · `systematic-debugging` · `verification-before-completion` · `requesting-code-review` · `receiving-code-review` | 다단계 계획, TDD, 루트원인 디버깅, 완료 전 검증, 코드리뷰 |
| 자료·연구 | `openai-docs` · `agent-reach` · `insane-search` · web/browser · GitHub/Google Drive/Notion connectors · `playwright` | OpenAI/Codex 최신정보, 외부자료, 소셜/영상/RSS, 공개 blocked/WAF URL 진단, UI검증 |
| 데이터·백테 | `jupyter-notebook` · `spreadsheets` · repo scripts · `data:analyze/create-viz/statistical-analysis/validate-data` | 백테/shadow/로그/시트 분석 |
| 문서·산출 | `documents` · `presentations` · `spreadsheets` · `pdf` · blog roles · `humanizer-zh` | 리포트·문서·슬라이드·PDF·대시보드·공개문장 다듬기 |
| 운영/목표/메모리 | built-in memory · `project_brain/` · `/goal` · `/run` `/loop` `/schedule` · `qiaomu-goal-meta-skill` · `consolidate-memory` · `update-config` | 실행·반복·상태연속성·검증 가능한 목표계약 |
| 외부 미설치/게이트 후보 | claude-mem · GitNexus · Superpowers full plugin/hooks · insane-search full Claude plugin/marketplace flow | reference only 또는 AGENTS.md 8범주 검토+대표님 승인 후 |

> 핵심: **예시는 의도 설명용 샘플 → 큰 틀·계층·공통계약 먼저.**
> 전략은 Thesis 참고 의견 생산자이며 주문은 `Thesis -> RiskGate -> Execution` 단일 경로만 탄다.
> **codex MCP = 독립 검증의 축, ollama = 무료 발산, 시장데이터 MCP = 읽기 교차확인.**
> notion/UI/filesystem 은 명시 요청+승인 없이는 자율 사용 금지(AGENTS.md 승인 게이트).
