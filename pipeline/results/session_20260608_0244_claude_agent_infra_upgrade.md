# Session Result — Claude Code 에이전트/지침 정교화 (Tier 1–3 실행)

## Priority Snapshot

- **✅ 완료:** Claude Code 네이티브 강제 레이어 도입 (hooks 2 + sub-agents 11 + 문서 patch + 외부도입 게이트 + 퀀트 체크리스트 + property test + 변이테스트). 전체 회귀 **4214 passed, 0 failed**.
- **⚠️ 리스크:** 없음(런타임 매매로직 0 변경). Codex 안전감사 S0=0, **S1×3 전부 해소**.
- **⛔ 차단/결정필요:** 없음.
- **➡️ 다음:** 새 hooks/agents는 다음 세션 부팅 시 자동 활성(이미 본 세션 중 활성 확인됨). 잔여 follow-up은 §Deferred.

## 1. Work goal

게시물(Hermes 691스킬=과대광고, 링크는 무관한 supergoal) + 대표님 Sub-Agent 리소스 레포트를 계기로, **Claude Code를 이 프로젝트에 정교·정확하게 쓰도록 지침·서브에이전트를 업그레이드**. 멀티에이전트 조사(29 agents)로 "거버넌스가 전부 문서·명예규율, 네이티브 강제 0" 진단 → 도리를 hooks+agents로 물질화. 대표님 `/goal "티어1~3 풀 실행"`.

## 2. Changed files

**신규:**
- `.claude/hooks/pretooluse_safety_gate.py` — Edit/Write/MultiEdit/Bash 안전 게이트 (mainnet order-ep/LIVE flag/secret deny, .env·safety-tooling ask).
- `.claude/hooks/posttooluse_pycheck.py` — 편집 후 py_compile + safety_invariant_check, Bash 후 git-dirty 백스톱.
- `.claude/settings.json` — hooks 배선 + `disableSkillShellExecution: true`.
- `.claude/agents/*.md` — 11 역할 서브에이전트 + `README.md` (pipeline/prompts SSOT의 thin wrapper, read-only tool allowlist).
- `pipeline/prompts/CHECKLIST_quant_backtest.md` — wshobson 퀀트 스킬 참조 흡수(설치 X) + 프로젝트 도리 통합.
- `tests/test_safety_invariants_property.py` — Hypothesis 안전불변식 14건.
- `pipeline/material_intake/2026-06-08_claude_agent_infra_upgrade.md` — intake/계획서.

**수정:**
- `AGENTS.md` — 네이티브 sub-agents 안내 + "Native Enforcement Layer(hooks)" + "External Skill/Plugin/MCP Vetting Gate(8종 위협)".
- `.claude/rules/codex_delegation.md` — §2.4 (네이티브 에이전트 + Explore/general-purpose/named 결정트리, 병렬 3-5캡, artifact handoff, xhigh 수치트리거, learning-loop 자동조건).
- `pyproject.toml` — dev: hypothesis>=6, mutmut>=2.
- `.gitignore` — .hypothesis/, .mutmut-cache.

**런타임/엔진/리스크/실행 코드: 0 변경.**

## 3. Summary

- **Tier 1 (무설치·safe-additive):** PreToolUse 게이트가 실거래 차단·시크릿 정책을 *도구 레이어에서 결정론적으로* 강제(비우회 deny). PostToolUse가 편집/Bash 후 자동 검증. 11역할을 네이티브 에이전트로 물질화(read-only = 도구레이어 실거래 차단). 문서 gap 패치.
- **Tier 2:** 외부 도입 8종 위협 게이트 명문화 + disableSkillShellExecution. wshobson 퀀트 체크리스트 **참조 흡수**(설치 X). 안전 불변식 property test.
- **Tier 3:** mutmut 변이테스트 — kelly.py 35→38 killed(49중), Kelly 공식 미검증 갭 발견→구체값 테스트로 폐쇄.

## 4. Tests run and result

- `python3 -m pytest tests/ -q` → **4214 passed, 0 failed** (47s, addopts override로 카운트 확인).
- `tests/test_safety_invariants_property.py` → 14 passed (clamp ceiling-wins/floor-positive/NaN-passthrough, kelly half=full/2 & risk_pct∈[0,cap] & 공식값, compute_rr≥0).
- PreToolUse 게이트 단위검증 → **18/18** (Codex 우회 케이스 포함; /tmp/gate_test.py).
- mutmut(kelly.py, scoped) → 38/49 killed(78%), 잔여 9=등가변이/기본인자/kelly_from_trades 경계.
- `scripts/prompt_drift_audit.py` → PASS.
- **라이브 실증:** 본 세션 중 hooks 활성화됨 — order-ep 포함 Bash가 실제 deny됨, PostToolUse 백스톱이 git-dirty 파일 warning 표면화.

## 5. Codex 안전감사 (read-only, high) — findings

3단 검수: Claude(구현) → **Codex(gpt-5.5 적대검증)**. `.claude/hooks/*` 대상.

- **S0:** 0건.
- **S1 accepted (전부 해소):**
  - Bash 우회(matcher Edit/Write만) → PreToolUse에 **Bash 브랜치 추가**(order-ep/secret deny) + PostToolUse **Bash git-dirty 백스톱**.
  - 경로 비정규화(`./engine`·symlink) → **`os.path.realpath` 정규화**.
  - host case-sensitive → **lowercase 비교**.
- **S2 accepted (해소):**
  - bare host 무조건 deny(공개 데이터 URL FP) → **strict-path만 deny**, 그 외 PostToolUse warning.
  - safety-tooling 자기보호 없음 → settings/hooks/safety스크립트 편집 **ask**.
  - secret 정규식 suffix키/value-scoped placeholder 누락 → **정규식 개선**.
- **S3 / uncertain (defer):** 테스트 fixture의 긴 dummy 토큰 FP → 문서화(값에 dummy/fake/test 포함 권장). kelly_from_trades 파티션 변이 → follow-up.
- **재검증:** 수정 후 18/18 게이트 테스트 PASS. 잔존 S0/S1 = **0** → 완료 게이트 통과.

## 6. Phase impact

매매 엣지/런타임 무관 — 개발·안전 거버넌스 인프라(aibrain 7-Q Observability 병행 범주). `PHASE_STATUS.md` 변경 없음.

## 7. Ideas found (follow-up)

- mutmut 광범위 실행(executor.py combined_mult clamp, risk_engine, position_sizing) — 시간박스 필요.
- kelly_from_trades 파티션 경계 테스트 보강(잔여 변이 3건).
- ~~PostToolUse Bash 백스톱이 기존 dirty warning을 매 Bash 재노출~~ → **해결(2026-06-08)**: 세션별 fingerprint 캐시(`/tmp/crypto_bash_backstop_<session_id>.json`)로 "세션 내 신규 finding만" 표면화. dedup 검증 통과(1회차 표면화→2회차 무출력).

## 8. Applied now

§2·§3 전부. (모든 항목 본 세션 구현+검증 완료.)

## 9. Deferred to phase

- Tier 3 확장 변이테스트 / kelly_from_trades 테스트 → 거버넌스 트랙 후속.
- Trail of Bits mutation/differential skills(외부설치) → 대표님 승인 시.

## 10. Blocked items requiring 대표님 decision

- 없음. (reject 확정: 마켓플레이스 통째설치 wshobson/0xfurai/zhsama = 공급망+blind-spot 중복; CoinGlass MCP = 지표 중복.)

## Rollback

- hooks: `.claude/settings.json`의 hooks 블록 삭제(또는 hook 파일 삭제).
- agents: `.claude/agents/` 삭제.
- 문서: git revert.
- deps: `pip uninstall hypothesis mutmut`.
모두 런타임/주문/리스크 동작 불변.
