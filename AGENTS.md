# CRYPTO PROJECT — 도메인 지침 (Claude·Codex 공통 정본)

> 작업 방식: Claude = `~/aibrain/main/instructions/PRINCIPLES.md` · Codex = `~/.codex/AGENTS.md`(원본 `CODEX.md`).
> 공통 작업 방식·모델 선택·검수 금지사항 = `~/aibrain/main/instructions/PRINCIPLES.md`. 이 파일은 도메인 안전선·계약·명령만 소유한다.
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
- 우선순위(대표님 2026-09-14): ① 전략·시나리오·포지션관리 — 나쁜 자리 진입·조기 손절·수익 반납을 트레이더 사고로 고친다 ② 각 과정 최적화 ③ 검증은 목표와 영향 범위에 맞게 선택하되 매매·안전·인수 계약을 약화하지 않는다.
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

## 10. 검증 도구 참조 — 실행 순서·횟수 강제 아님
검수의 공통 금지사항은 전역 `PRINCIPLES.md` §4에만 둔다. 아래는 필요한 범위에 선택하는 명령 예시다. 인수·수치 기준은 `STRATEGY.md`·`ARCHITECTURE.md`·승인된 `PLAN.md`가 소유한다.
```bash
.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/<layer>/test_<대상>.py --basetemp=C:/pt/<짧은이름>
cargo test --manifest-path rust/Cargo.toml --locked -p <crate>
cargo clippy --manifest-path rust/Cargo.toml --locked -p <crate> -- -D warnings
python3 scripts/diagnostics/safety_invariant_check.py --paths <변경 파일>
```
테스트는 운영 저장소를 쓰지 않는 격리 환경에서 실행한다. `--basetemp`는 짧은 슬래시 경로를 쓰고 불필요한 임시 디렉터리를 누적하지 않는다. 실패를 숨기거나 테스트 개수로 완료를 판정하지 않는다.

## 11. 반드시 보존할 매매 계약
- 검수 모델·호출 수·단계가 아니라 실제 계약 위반 여부로 판단한다. 전략 의미·비용·사이징·시각 정렬을 확인하지 않고 실행 성공을 수익성이나 전략 정합 증거로 쓰지 않는다.
- kill/리스크·심볼 제한·SL no-retreat·reduce-only·부분체결·중복·복구 계약을 검수 간소화 명분으로 생략하지 않는다. 계좌·주문·서명·private endpoint 금지는 §1~§3 그대로다.
- 홀드아웃 잠금·탐색 이력·승격 조건은 정본 설계대로 유지한다. 옛 역할 프롬프트로 새 검수 횟수나 수치 합격선을 추가하지 않는다.
- 지침 정리는 전략 코드·생산 런타임·기존 동결 기준선·LAB C-E1 수정 승인이 아니다.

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
