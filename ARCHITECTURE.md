# ARCHITECTURE.md — V3 흐름 지도 (파일 이름만 보고 어디를 고칠지 찾는다)

> 코드는 아직 이동하지 않았다(R1이 옮긴다). 이 문서는 R1 이후 디렉터리 이름을 기준으로 쓰고, 현재 위치를 괄호로 병기한다.
> 상세 계층 설계 = `01_flow_V3/<NN_*>/plan.md`. 각 계층 책임·핵심 파일 = 각 디렉터리 `README.md`.

## 흐름과 계약 객체

```
market_data → structure → strategies → setup → entry → risk → execution(shadow) → position → research
(observe)     (levels)    (strategy+     (scenario)              (execute)         (manage)   (learn+
                           weapons)                                                            replay)
```

| 단계 | 산출 계약 객체 | 정의 위치 |
|---|---|---|
| market_data | `SymbolSnapshot` | `00_auto_trade/src/auto_trade/market_data/models.py:2196` |
| structure | `LevelBook` | `00_auto_trade/src/auto_trade/structure/models.py:159` |
| strategies | `StrategyOpinion` | `00_auto_trade/src/auto_trade/strategies/models.py:207` |
| setup | `ScenarioCandidate` | `00_auto_trade/src/auto_trade/setup/models.py:828` |
| entry | `EntryIntent` | `00_auto_trade/src/auto_trade/entry/models.py:182` |
| risk | `RiskDecision`(+`RiskApproval`) | `00_auto_trade/src/auto_trade/risk/models.py:929` |
| execution(shadow) | `ExecutionEvent` | `00_auto_trade/src/auto_trade/execution/lifecycle.py:106` |
| position | `TradeCampaignParent`(+`ManageDecision`) | `00_auto_trade/src/auto_trade/position/models.py:385` |
| research | `PositionAttribution` | `00_auto_trade/src/auto_trade/research/learn/attribution.py:755` |

각 단계는 다음 단계로 전달할 계약 객체만 만든다. 리스크 증가(entry/ADD)는 `(setup|position)→risk 승인→execution`, 리스크 감소(exit/SL tighten)는 `position→execution`로만 흐른다(`AGENTS.md` §4).

## 의존 방향

- 위 순서가 SSOT다. **상위(뒤) 단계가 하위(앞) 단계의 구현 내부를 import 하지 않는다** — 하위 단계가 만든 계약 객체(위 표)만 참조한다. 예: `strategies/`는 `market_data/sources/`(거래소별 어댑터 내부)를 몰라야 하고 `market_data.models.SymbolSnapshot`만 안다.
- 반대로 **하위(앞) 단계가 상위(뒤) 단계를 import하면 역방향**이다 — 예: `market_data/`가 `strategies/`를 import. 금지.
- `storage/`(옛 `infra/`)는 모든 단계가 의존할 수 있는 최하위 공용 계층이라 순서 밖이다. `app/`은 조립·호출 순서만 가지며 모든 단계를 알 수 있지만, 어떤 단계도 `app/`을 import하지 않는다.
- 기계적 tripwire(경고만) = `.claude/hooks/posttooluse_pycheck.py`.

## 디렉터리 표 (R1 이동 완료 2026-09-14, 매핑 정본 = `pipeline/results/session_20260913_upgrade_bundle/research/RF0_brief.md`)

| 옛 `auto_trade/` | 현재 | 한 문장 |
|---|---|---|
| `observe/` | `market_data/` | 시장 데이터 취득·표준화·파생 |
| `levels/` | `structure/` | 가격 구조·레벨 |
| `strategy/` + `weapons/` | `strategies/`(+ `<family>/<weapon>/`) | 시장 의견(`StrategyOpinion`)만 생성 |
| `scenario/` | `setup/` | 의견 → 매매 후보(진입·무효화·목표·2차진입 선언) |
| `entry/` | `entry/` | 진입 감시·트리거·인텐트 |
| `risk/` | `risk/` | 허용 여부·수량·스탑 |
| `execute/` | `execution/` | 주문·체결(섀도우)만 |
| `manage/` | `position/` | 열린 포지션 관리 |
| `learn/` + `replay/` | `research/`(`learn/` `replay/`) | 결과 분석·학습·리플레이 |
| `infra/` | `storage/`(DB·원장·저장소 — `shared/` 분리는 R2 이후) | 저장소 / 공용 |
| `app/` | `app/` | 조립·호출 순서만 |

## 이 문서를 갱신할 때

- 계약 객체 이름·위치가 바뀌면(R1 이동 포함) 위 표의 파일 경로를 `grep "^class "`로 재확인 후 갱신한다. 지어내지 않는다.
- 계층 하나를 깊게 알고 싶으면 그 디렉터리의 `README.md`를 먼저 연다.
