# CRYPTO PROJECT — 도메인 지침 (Claude·Codex 공통 정본)

> 작업 방식: Claude = `~/aibrain/main/instructions/PRINCIPLES.md` · Codex = `~/.codex/AGENTS.md`(원본 `CODEX.md`).
> **7단계 흐름: 브리핑·승인 → 승인 범위만 실행 → 외부 검수·토론 브리핑 → 반영 → 해당 테스트 1회 → 커밋 → 최종 검수(전체 회귀 1회) → 대표님 OK.**
> 이 파일 = CRYPTO 안전선·경계·명령의 단일 정본. Claude는 `CLAUDE.md`의 `@AGENTS.md` import로 읽는다. 2026-09-14 재작성. 수정은 대표님 지시로만, ≤ 16KB.

## 0. 추정 금지
모르면 찾아보고, 못 찾으면 "모른다"고 말한다. **킬스위치 상태·포지션 유무·봇 가동 여부·시각은 실측 후에만** 보고한다(`./ctl bot status`, `date`, 읽기 전용 sqlite `?mode=ro`).

- **Absence / Missing-Implementation Claim Gate**: "없음/미구현/미배선" 주장 = PRINCIPLES §1-5 절차 + 생산자(collector/store)→소비자(strategy/scenario/risk/manage) 경로 추적. 일부만 봤으면 "확인한 범위에서 미발견 (범위: …)".

## 1. Highest-Priority Rules
- Do not implement or activate real trading. Binance mainnet order endpoints are permanently blocked.
- Runtime is internal `paper-shadow` driven by mainnet public market data; external order/signing adapters are forbidden.
- Do not add live/mainnet execution code under any configuration or flag.
- Do not bypass the risk gate or the kill switch (`storage/kill.py`, `kill_entries`). Kill blocks new entries only; risk-reducing exits and SL tightening stay allowed. Manual full exit = `python3 -m auto_trade.app kill-manual --reason "<note>"`, release = `kill-clear` — **both only with 대표님 approval**.
- Trade only `storage/config.py` `CORE_SYMBOLS` (BTC·ETH·SOL·XRP·BNB; `config/settings.py` is V2 legacy and not read by V3).
- Do not add a strategy-specific broker/executor path. Strategies produce `StrategyOpinion` only; orders go through the single path in §4.
- Protect trading evidence: never edit or delete rows of append-only ledgers, effect stores, journals, or position state to change history.
- **S0 (block immediately)**: real-money leak · kill-switch/symbol-limit bypass · lookahead (future data leakage).

## 2. Endpoint Allowlist
- Binance mainnet public market-data GET/WebSocket endpoints may be used read-only.
- Account, order, cancel, leverage, margin, listen-key, signed/private, testnet/demo execution endpoints are forbidden.
- V3 must not contain credential, signature, or order-submit capability; architecture tests enforce absence.
- No fallback between shadow, testnet/demo, or mainnet execution venues. No `LIVE`, `REAL`, `PROD`, `MAINNET` execution flags.
- Even if API keys exist, live orders must raise `RuntimeError`. Keep all effects inside the shadow ledger.

## 3. Non-Negotiable Safety Architecture
- The LLM may propose position-management actions but is never the final executor.
- Every LLM-proposed action passes deterministic policy clamps, risk gates, exchange constraints, duplicate guards, and kill-switch checks before any shadow effect.
- Missing, invalid, low-confidence, stale, malformed, or out-of-schema LLM output → static safe management. LLM failure must not bypass risk control or create a live order path.
- Parse LLM output through an explicit schema with the existing action enum only; do not invent action names, confidence thresholds, or prompt fields.
- Deterministic safety rules always override LLM output. Never send or log API keys, `.env` values, account identifiers, or tokens.

## 4. Architecture
**두 세계를 구분한다.** 현행 Arm A 유지보수 코드는 `00_auto_trade/src/auto_trade/**` · 테스트는 `tests/auto_trade/**`. 목표 v3는 `rust/` 단일 커널 + `strategies/packages/` + offline `python/` + `ui/desk/`이며 상세 경계는 `ARCHITECTURE.md`가 소유한다.

Arm A 역사/유지보수 흐름:
```
01 market_data → 02 structure → 03 strategies(<family>/<id>) → 04 setup → 05 entry → 06 risk → 07 execution(shadow) → 08 position → 09 research
```
v3 목표 흐름:
```
crypto-domain ← crypto-data ← crypto-map ← crypto-scenario ← crypto-campaign ← crypto-shadow ← crypto-runtime
```
- **Arm A:** all position mutations go through 07: risk-increasing (entry/ADD) = `(05|08)→06 approval→07`; risk-reducing (exit/SL tighten) = `08→07`. **v3:** risk increase = `scenario/campaign → campaign approval → crypto-shadow`, risk reduce = `campaign → crypto-shadow`; exact contract is `ARCHITECTURE.md` §1~§2.
- Do not mix scanner, signal, risk, execution, and review logic in one file.
- No env toggles that create a second code path; revert with `git revert`.
- Parameters and thresholds are code: no intuition hard-coding; cite evidence or mark `# unverified initial`.
- V2 (`trade/`, `bot_app/`, `bot.py`, `main.py`, `backtest.py`) was purged in `5dbc104`; old paths in docs/prompts are history.
- 의존 방향 = 위 두 흐름. 역참조·순환 금지, 계약 객체만 넘긴다(v3 SSOT = `ARCHITECTURE.md`, 이관 원칙 = `STRATEGY.md` D-22).
- 파일 크기 경고선(초과 시 리팩터링 검토 대상, 선언·매핑 표는 예외): 함수 60줄 · 클래스 300줄 · 파일 500줄 · 엔진(핵심 판단 파일) 800줄 · 1000줄+.
- 함수 동사: 조회 `fetch/read/load` · 산출 `calculate/estimate/compute` · 생성 `build/create/materialize` · 판정 `evaluate/assess/validate/is/can` · 반영 `apply/update/transition/record` · 실행 `execute/submit/cancel`. `resolve_`는 후보 중 선택일 때만. `process/handle/do/run_logic` 금지(구체 동사로 교체).
- `utils.py`·`helpers.py`·`common.py`·`misc.py`·`base.py` 신설 금지 — 실제 내용을 가리키는 이름을 쓴다(예: `structure/config.py`·`market_data/robust_stats.py`).
- 숫자·임계값은 detector/engine 본문에 하드코딩하지 않는다 — 계층 `config.py` dataclass(예: `structure/config.py`) 또는 무기별 `manifest.py`(`strategies/promoted_parameters.py`가 접근자 계약 검증) 에 선언하고, 런타임 튜닝은 §12 `storage/config.py` `NUMERIC_TUNING_KEYS`를 따른다.

## 5. 목적과 우선순위
- 목적: 코인 선물 자동매매 **수익** (paper-shadow로 검증 중).
- 우선순위(대표님 2026-09-14): ① 전략·시나리오·포지션관리 — 나쁜 자리 진입·조기 손절·수익 반납을 트레이더 사고로 고친다 ② 각 과정 최적화 ③ 테스트는 흐름대로만(해당 테스트 1회 + 끝에 전체 회귀 1회), 그 이상 늘리지 않는다.
- 인프라·데이터 수집·UI는 대표님 지시가 있을 때만. 새 데이터는 매매 판단 코드가 실제로 읽어야 완료다.

## 6. 권위 문서
**v3 목표/구현 권위:** `STRATEGY.md`(무엇을 만들지) → `ARCHITECTURE.md`(누가 소유할지) → `PLAN.md`(열린 실행 큐) → `plan/scenario_first_v3.md`(승인된 ID 상세) → `pipeline/results/session_*`(증거).

**Arm A 역사/유지보수 권위:** `PHASE.md` 제품 보드 → `01_flow_V3/PLAN.md` → `01_flow_V3/<NN_*>/plan.md`. 이 레인은 v3 신규 설계 큐가 아니며 새 v3 슬라이스를 여기에 추가하지 않는다.

충돌 시 v3는 첫 체인, Arm A 사실은 둘째 체인. 최종 증거 = 코드·테스트·원장.
- `01_flow_V3/CHECKLIST.md` = 대표님 지시당 파생 한 줄(✅/🟡/⬜/🔒), 계획 권위 아님. 코드·테스트 증거 없이 ✅ 금지.
- **새 plan/backlog 파일은 계속 금지.** `plan/scenario_first_v3.md`는 이미 승인된 v3 세부계획 정본이며 이외 신규 backlog 문서를 만들지 않는다. 작업원장 = `C:/Users/ddolm/orca/control/tasks/crypto.jsonl`.
- 세션 결과 = 작업 1건당 `pipeline/results/session_<날짜>_<주제>.md` 1개(목표·변경 파일·실행한 테스트와 결과·남은 위험).

## 7. Scope Boundaries
- Stay inside this repository unless 대표님 names another path. Do not touch STOCKBOT or other projects' files/processes.
- Do not modify API key files, secrets, credentials, or `.env` values without an explicit request.
- No formatting-only rewrites. Do not rename public modules, dataclasses, enums, or config keys unless required.
- No dependency add/remove/upgrade or package installs without approval. If a missing dependency blocks tests, report it instead of changing the environment.
- External skills/plugins/MCP: 대표님 approval after the 9-category check (`~/aibrain/main/agents/AGENTS.md` §5).
- **Runtime starts need 대표님 approval**: bot start/restart, `scan-once`, runtime smoke, collectors, replay runners against live stores. Read-only diagnosis is not a reason to start them.

| New file type (only when unavoidable) | Location |
|---|---|
| v3 Rust kernel / tests | `rust/<crate>/` · crate-local tests + `tests/v3/` cross-contract |
| v3 Strategy Packages | `strategies/schema/` · `strategies/packages/<ID>/<VERSION>/` |
| v3 offline Python | `python/crypto_{etl,research,models,semantic}/` |
| v3 Desk | `ui/desk/` |
| Arm A maintenance logic / tests | `00_auto_trade/src/auto_trade/<layer>/` · `tests/auto_trade/<layer>/` |
| Ops/analysis/diagnostic scripts | `scripts/<analysis\|research\|ops\|diagnostics\|llm\|viz>/` |
| Arm A layer history/design | `PHASE.md` · `01_flow_V3/PLAN.md` · `01_flow_V3/<NN_*>/{Goal,plan,research}.md` |
| Session results / diagrams | `pipeline/results/session_<date>_<topic>.md` · `docs/architecture/` (update same-topic file) |
Temporary files go to a scratch directory, never the repo root.

## 8. Numeric, Exchange, Concurrency Rules
- Respect tick size, step size, min quantity, min notional; no generic `round()` where exchange-precision utilities exist.
- Do not multiply quantity by leverage twice. Do not retreat a stop loss in the risk-increasing direction or widen risk after entry unless a deterministic policy allows it.
- Preserve reduce-only exits, isolated-margin and leverage-cap checks.
- Treat partial fills, rejects, timeouts, disconnects, and duplicate submissions as first-class cases.
- Preserve duplicate-order guards and idempotency keys; no second order for the same symbol/side/intent while one is pending or retrying.
- Any async task that can place, cancel, or amend an order must be protected by the existing locks/guards.
- **저장 상한(대표님 2026-09-23):** 모든 저장 경로는 소유 writer·활성 보존 기간·GB 상한·디스크 워터마크 가드를 가진다(`ARCHITECTURE.md` §3 저장 계약표). 기간 경과분 = runtime 정비 태스크가 자동 봉인·압축 보관(거래 증거 삭제 0). 상한 없는 저장·틱마다 전체 스냅샷 append 금지. 실제 삭제는 대표님 승인.
- No new background loops, daemons, or schedulers without an approved task. On restart, reconcile shadow position state with the durable effect ledger before management actions.
- Check div-by-zero, NaN, None, and lookahead in trading/learning code.

## 9. Native Enforcement (hooks — `.claude/settings.json`, Claude sessions only)
- PreToolUse `.claude/hooks/pretooluse_safety_gate.py`: denies mainnet/order endpoints, `LIVE/REAL/PROD/MAINNET` flags, hard-coded secrets in execution-sensitive Python; `.env` writes need approval. Fails open on internal error — it is a tripwire, not a guarantee.
- PostToolUse `.claude/hooks/posttooluse_pycheck.py`: `py_compile` + safety invariant check after Python edits; reports only, cannot block.
- A hook denial means the attempt is forbidden — fix the change, never bypass the hook. Codex sessions have no hooks: run `safety_invariant_check.py` manually.

## 10. 검증 명령
```bash
# ⑤ 해당 테스트 1회
.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/<layer>/test_<대상>.py --basetemp=C:/pt/<짧은이름>
# ⑦ 전체 회귀 1회 (저우선순위 — 봇 CPU 보호)
.venv-win/Scripts/python.exe C:/pt/lowprio.py -- .venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade --basetemp=C:/pt/reg
# 실행·리스크·LLM 관리 변경
python3 scripts/diagnostics/safety_invariant_check.py --paths <변경 파일>
# v3 Rust(해당 crate 1회 · ⑦ 전체)
cargo test --manifest-path rust/Cargo.toml --locked -p <crate>
cargo clippy --manifest-path rust/Cargo.toml --locked -- -D warnings
# 지침·프롬프트 문서 변경
python3 scripts/diagnostics/prompt_drift_audit.py
```
- `--basetemp` = 슬래시 + 짧은 **고정 이름 재사용**(백슬래시 = 루트 오염, 긴 경로 = MAX_PATH, 새 이름마다 = C:/pt 누적).
- 테스트 실패 → 원인 수정 후 재실행. 같은 원인으로 2회 실패하면 멈추고 보고. 저우선순위 묶음에서만 빨간 타이밍 테스트는 일반 우선순위 단독 재실행으로 분류.
- 개수는 pytest 요약 줄을 인용한 뒤에만 쓴다. 안 돌린 검증은 안 돌렸다고 쓴다.
- 영역별 필수 케이스 — 리스크: 거절·레버리지/수량 상한·SL no-retreat·킬스위치 · 실행: private/order endpoint 부재·중복 가드·부분체결·재시도/타임아웃·reduce-only · LLM 관리: malformed/unknown action/low confidence/stale/invalid TP-SL → 폴백 · scanner/signal: 실행·리스크 동작 무변경.

## 11. 외부 검수 채널 (③) — 대표님 2026-09-14 배정
| 변경 영역 | Claude가 lead일 때 | Codex가 lead일 때 |
|---|---|---|
| 전략·시나리오·포지션관리 (`strategies/` `setup/` `entry/` `structure/` `position/`) | `codex exec -m gpt-6-astra` (xhigh) 검수·토론 | Claude 또는 `grok` |
| S0 위험 구역 (`risk/` `execution/` `app/*_execution.py` `research/learn/` · v3 `crypto-campaign` 승인·`crypto-shadow`·`crypto-runtime` 복구/kill) | astra + `safety-auditor`(opus) | Claude 또는 `grok` + 수동 `safety_invariant_check.py` |
| 인프라·핫픽스·데스크·관측 저장소 (v3 `crypto-store`·`crypto-surface`·`ui/desk`) | opus `code-reviewer` (astra 사용 금지) | Claude `code-reviewer` |
- 외부 모델 브리핑은 자기완결로 쓰고 stdin으로 넣은 뒤 닫는다. 검수 프로세스가 도는 동안 커밋하지 않고, 끝나면 `git status`로 의도치 않은 변경이 없는지 확인한다.
- finding 판정·심각도·⑦ 체크리스트 = `.claude/rules/review_stack.md`.

## 12. 수치 다이얼 · env
- 튜닝 = `config/runtime_tuning.json`(없으면 코드 기본값, 예시 `config/runtime_tuning.example.json`). 오타·범위 밖·미등록 키 = 부팅 실패. 키/범위 = `storage/config.py` `NUMERIC_TUNING_KEYS`·`NUMERIC_TUNING_BOUNDS`. 적용은 재기동(승인 필요).
- 사이즈 레버: `risk.target_notional_fraction` · `risk.style_base_r_{scalp,day,swing}` · `risk.max_total_margin_fraction`. notional을 키우면 스톱이 좁아져 `max_entry_cost_r` 게이트에 걸릴 수 있다.
- env는 운영 키만 읽는다: `TELEGRAM_BOT_TOKEN`·`TELEGRAM_CHAT_ID`(`storage/notify.py`·`storage/telegram_desk.py`) · `FINNHUB_API_KEY`·`FRED_API_KEY`(`market_data/macro_collector.py`) · `CRYPTO_TELEGRAM_CA_FILE`·`SSL_CERT_FILE`(`storage/telegram_ssl.py`). 매매 로직 튜닝용 env는 없다.

## 13. 봇 운영 = `./ctl` 단일 진입점
```bash
./ctl bot status      # 프로세스 + 하트비트 + kill 래치 + 열린 포지션
./ctl bot restart     # SIGTERM → 유예 → 필요 시 SIGKILL (승인 필요)
./ctl bot start|stop  # (승인 필요)
```
- 수동 `nohup`·`kill -9`·`pkill -f` 금지 — CLI가 `.env` 소싱(텔레그램), 종료 escalate, cwd/lock 소유 증명(타 프로젝트 프로세스 오탐 차단), 중복 기동 방지를 맡는다.
- 인터프리터 = `.venv-win`. psutil이 없으면 CLI는 판정 보류(rc 2) — "미가동"으로 읽지 않는다.
- `ctl restart`가 띄우는 것은 venv 런처이고 `ctl status`는 실제 봇인 자식 PID를 보여준다. 둘이 다른 것은 정상.
- store 파일(`runtime.sqlite3` 등)을 교체·복원했으면 재기동 필요(풀링된 연결이 교체 전 파일을 계속 읽는다).
- 재기동 후 로그는 마지막 `crypto_ctl start` 마커 이후만 판정한다. 데스크 앱(:9103)은 orca 제어면이 관리하므로 재기동 절차에서 건드리지 않는다.
