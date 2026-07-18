# Stage 2 Slice 13 — E5c CellKey + CalibrationStore 완료

- 일시: 2026-07-17 KST
- 범위: `00_auto_trade/src/auto_trade/{observe,scenario,entry,risk,execute,infra,learn,app}` 및 대응 테스트/활성 V3 plan
- 봇/runtime: 시작하지 않음
- commit: 생성하지 않음

## 구현 판정 4건 반영

1. `CellKey = strategy_id × regime × side × style` 4축을 공통 frozen contract로 확정했다. liquidity/event는 graduation PK에서 제외했다.
2. 09 research의 shrinkage 후보 범위 150–300에서 보수 하단 `k=150`을 채택했다. 연구 근거가 없던 `minimum_n_eff=20`, A/B/C lower cuts `0.20/0.10/0.00`은 constructor dials로 명시했고 `A > B > C`를 생성 시 강제했다. 추정식은 `prior + (raw-prior) × n_eff/(n_eff+k)`이다.
3. entry prepare 시점의 strategy/regime/style을 `execution_order_facts`에 저장한다. management fill은 `parent_client_order_id`의 position identity를 확인한 뒤 원 entry facts를 상속하며, 부모 facts 부재는 거부한다. `read_shadow_fills(*, as_of)`는 aware timestamp를 필수화하고 이후 fill을 배제한다. legacy facts는 NULL을 추정 백필하지 않는다.
4. `(cell_key, decision, reasons, arming_state, observed_at)` append telemetry를 영속화했다. approve는 concrete effect-store가 immutable order facts에서 파생해 effect/projection과 같은 transaction에 기록하며 replay는 중복 없이 누락 mapping을 복구한다. deny는 entry preparation service에서 기록한다.

## Calibration / production path

- 완결 position의 slice-11 shadow fills만 CellKey별 point-in-time observation으로 축적한다. partial exits는 `Σ net_pnl / Σ allocated initial_risk_cash`로 합성한다.
- `n_eff`는 raw count, lag-1 temporal dependence 보정, 동일 correlation-cluster 비중첩 동시성 한계 중 보수 최솟값이다.
- graduation은 전역이 아니라 per-cell이며 `n_eff >= threshold`, positive shrunk LCB, 현재 observation digest와 일치하는 monotonicity proof를 모두 요구한다.
- arm/demote transition은 code/data/config digest를 보관하고 transition 시각 이후 lookup에만 반영한다. 늦게 유입된 historical fill은 기존 proof/arm을 재사용하지 못한다.
- graduated cell은 실제 A/B/C band와 `n_eff`를 가진 `EdgeEstimate`, 나머지는 typed bootstrap `n_eff=0`을 산출한다.
- watcher가 intent 발화 시 snapshot의 point-in-time regime으로 CellKey를 고정한다. EntryIntent canonical digest가 CellKey를 포함하고 06은 stale digest 및 `edge.cell_key != intent.cell_key`를 deny한다.

## TDD / 검수

- RED부터 고정: CellKey binding, watcher regime, forged CellKey, future fill after `as_of`, per-cell graduation, band determinism, late historical proof refusal, telemetry durability/atomic rollback/replay repair, missing management parent.
- Quant REFUTE: partial-exit R weighting, dependence-adjusted `n_eff`, authoritative transition ledger, same-time proof conflict, active C band, late-historical proof reuse를 점검했다. accepted finding 0건.
- Safety REFUTE: future-regime snapshot, stale digest, parent identity, concrete telemetry bypass, telemetry atomicity, missing parent, claim CAS를 점검했다. accepted S0/S1 0건. Claim CAS diff hunk 없음.
- recomputed digest까지 통제하는 주장은 기각했다. 현재 승인 계약은 payload drift 검출 + intent/edge CellKey exact equality이며, 적대 producer 인증은 별도 `frame_id → authoritative CellKey` registry/attestation이라는 신규 계약이 필요하다.
- pre-E5c READY entry migration 주장은 기각했다. V3 bot-off 신규 slice에 운영 READY state가 없으며, 사실을 추정 백필하지 않는 계약을 유지했다.
- `/deep-review` JS는 Codex shell에서 top-level `return` syntax error로 실행 불가했다. `/indie-review`는 sandbox에서 local Ollama `127.0.0.1:11434` 연결이 차단되어 실행 불가했다. 이를 성공 검수로 계산하지 않았다.

## 검증 증거

```text
$ PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
exit 0
urllib3 NotOpenSSLWarning: ssl module is compiled with LibreSSL 2.8.3
........................................................................ [ 11%]
........................................................................ [ 22%]
........................................................................ [ 34%]
........................................................................ [ 45%]
........................................................................ [ 56%]
........................................................................ [ 68%]
........................................................................ [ 79%]
........................................................................ [ 90%]
..........................................................               [100%]

$ PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
exit 0
(no output)

$ python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
exit 0
safety invariant check: PASS
```

## 범위/잔존 판정

- E5c 변경은 V3 경로와 대응 테스트/설계 문서에 한정했다.
- `execute.claim()` CAS, `weapons/`, `trade/`, `bot_app/`는 수정하지 않았다.
- 전체 worktree에는 세션 시작 전부터 다른 작업의 `trade/**`, `bot_app/**`, results 등 변경이 존재했다. 그대로 보존했으며 E5c 완료 근거에 포함하지 않았다.
