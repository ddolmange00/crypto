# CRYPTO PROJECT

코인 선물 자동매매 시스템의 V3 재구축 저장소입니다. **V3 개발 대상 runtime**은 mainnet 공개
시장데이터를 읽되 주문·서명 capability가 없는 내부 paper-shadow 원장에서만 체결과 포지션을
시뮬레이션합니다. 2026-07-20 V3 단독 운영 cutover 후 기존 V2 코드는 커밋 `5dbc104`로 전면 purge됐습니다(`docs/research/2026-08-08-flow-v2-archive/flow_V2/`는 역사 문서로만 보존).

## 먼저 읽을 문서

1. [`AGENTS.md`](AGENTS.md) — 작업·검증·안전 지침
2. [`PHASE.md`](PHASE.md) — 제품 전체 작업 순서와 현재 Phase
3. [`01_flow_V3/CHECKLIST.md`](01_flow_V3/CHECKLIST.md) — 대표님 지시별 수행 여부와 상세 링크
4. [`01_flow_V3/PLAN.md`](01_flow_V3/PLAN.md) — V3 중앙 실행 큐와 현재 슬라이스
5. `01_flow_V3/<NN_layer>/{Goal,plan,research}.md` — 계층별 목표·세부계획·근거

## 현재 경로

| 경로 | 역할 |
|---|---|
| `00_auto_trade/src/auto_trade/` | V3 생산 코드 |
| `tests/auto_trade/` | V3 계약·통합 테스트 |
| `01_flow_V3/` | V3 설계·실행 계획 SSOT |
| `pipeline/results/` | 완료 증거와 검수 결과 |
| `docs/research/2026-08-08-flow-v2-archive/flow_V2/` | V2 역사 설계 문서(라이브 V2 코드 `trade/`·`bot_app/`는 `5dbc104`로 purge) |

현재 V3의 실행 커서는 `PHASE.md`와 `01_flow_V3/PLAN.md`에서 확인합니다. 과거 Phase 문서,
`REGISTRY.md`, `CLAUDE.md`, 옛 session result의 상태 문구로 현재 순서를 추정하지 않습니다.

## 실행 · 주요 명령 (`./ctl`)

기동·재기동·중지·`scan-once`·smoke는 대표님 승인 후 `./ctl`로만 합니다(수동 `nohup`·`kill -9`·
`pkill -f` 금지). 읽기 전용 조사는 승인 없이 가능합니다. 전체 옵션 = `AGENTS.md` §13.

```bash
./ctl bot status     # 프로세스+하트비트+kill 래치+열린 포지션 (읽기 전용)
./ctl bot restart     # 승인 필요
./ctl bot start|stop  # 승인 필요
```

## paper-shadow 상태

런타임은 mainnet 공개 시장데이터만 관찰하고 체결·포지션은 내부 paper-shadow 원장에서만
시뮬레이션합니다(실거래 주문·서명 capability 없음). 지금 이 순간 상태는 이 문서가 아니라
`./ctl bot status` 실측으로 확인합니다.

## 안전 경계

- mainnet 공개 시장데이터 GET/WebSocket만 허용합니다.
- 계정·주문·취소·레버리지·마진·listen-key·서명/private endpoint는 V3에서 금지합니다.
- testnet/demo를 포함한 외부 주문 adapter를 fallback으로 두지 않습니다.
- 모든 simulated mutation은 공용 Risk/Execute 경로와 durable shadow ledger를 통과합니다.
- `.env`, credential, runtime 시작, cutover는 대표님 명시 승인 없이는 변경·실행하지 않습니다.

## 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
python3 scripts/diagnostics/prompt_drift_audit.py
```

실행하지 않은 테스트나 runtime probe를 통과했다고 보고하지 않습니다.
