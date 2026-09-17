# Target Playbooks LAB v0.1 — 목표형 전략 연구 코드

상태: **초기 구현 + 합성 계약검사 통과**. 실데이터 백테스트·수익성·운영 승격은 미실행.
기존 `strategy_campaign_bt`/BT01 임시 runner와 독립적이다. 운영 코드·수집기·시장 DB를 변경하지 않는다.
정본 대조: `STRATEGY.md` §5 PB01–05, §6 관리, §18 PB06. PB06은 정본의 v2 검수대기 설계를 따른 연구 템플릿이다.
정본의 기존 ACTIVE 무기 8개와 목표 플레이북 수를 혼동하지 않는다. 아래 11개는 독립 알파 11개라는 뜻이 아니다.

## 연구 템플릿
| ID | 목표 | 사전 선언 사건 순서 | OHLCV seed |
|---|---|---|---|
| PB01 | 추세 눌림·재개 | TREND → PULLBACK → LOW_CONFIRMED → RESUME | 구현 |
| PB02 | 압축 돌파·수용 | COMPRESSION → BREAK → ACCEPT → RETEST | 구현 |
| PB03 | 스윕 회복 | SWEEP → RECLAIM → LOCAL_CONFIRM | 구현 |
| PB04 | 균형구간 회귀 | BALANCE → EDGE_TOUCH → RECLAIM | 구현 |
| PB05 | 추세 전환 정착 | OLD_BREAK → OPPOSITE_ACCEPT → RETEST | 구현 |
| PB06 | 사건 이후 수용 | EVENT → POST_EVENT_BAR → DIRECTION_ACCEPT | 외부 사건 필수 |
| A | 압축 돌파 첫 눌림 | COMPRESSION → BREAK → ACCEPT → FIRST_RETEST | 구현, PB02 변형 |
| B | 돌파 실패 후 복귀 | OUTSIDE_BREAK → BREAK_FAILED → RECLAIM → FAILED_RETEST | 구현, PB03 변형 |
| C | 시장 역풍 중 상대강도 | MARKET_PULLBACK → RS_HOLD → MARKET_RECOVERY → OWN_BREAK | 동기화 종목 자료 필수 |
| D | 현물 견조·선물 비관 해소 | SPOT_HOLD → PERP_PESSIMISM → SPOT_BREAK → PERP_ACCEPT | 현물/선물/펀딩 필수 |
| E | 과열 붕괴 후 반등 실패 | OVERHEAT → OLD_BREAK → FIRST_BOUNCE → BOUNCE_FAILED | 구현, PB05 변형 |

## 모듈과 실제 구현 범위
`models.py`는 UTC 시점·자료/사건/시나리오·의도 계약, `catalog.py`는 목표와 미검증 연구 seed를 소유한다.
`price_events.py`는 고정 길이 과거 창의 단일 시간봉 탐지기다. 4H/1H/15m/5m 통합·VPVR 완성형이 아니다.
`scenarios.py`는 순서·동일 레벨·원 무효화·자료 적격성을 검사하며, 필수 자료가 없으면 DATA_UNAVAILABLE로 거절한다.
`management.py`는 역할별 감축, 원 논지 종료, 구조 보호, 목표 연장, 새 사건 ADD/재진입 의도를 만든다.
`risk.py`는 연구용 수량/가용자본 검사다. 계좌 로그성장 최적화기나 production 리스크 엔진이 아니다.
`simulator.py`는 한 심볼 내 공용자본·다중 캠페인·가상 tranche·비용·잔여재고를 계산하는 오프라인 모형이다.
`adapters.py`는 이미 받은 응답을 정규화한다. HTTP 호출·키·수집기·DB 쓰기는 없다.
`legacy_bridge.py`는 기존 NoiseBuffer/구조 보호선 부품의 읽기 전용 검증만 수행한다. 기존 진입·E0 엔진은 사용하지 않는다.

## 관리 계약
1R 자동 본전/자동 불타기 없음. 초기 R 불변. 구조 보호선은 후퇴하지 않고 다음 실행봉부터 유효하다.
CORE/TACTICAL/EXPANSION=40/35/25는 연구 seed다. 일부 무효화는 해당 역할만 감축하고, 원 논지 무효화는 대기 증가 의도까지 취소한다.
반대 실패 ADD는 반대 셋업→무효화→재탈환→수용→리테스트의 같은 레벨/기회 계보를 요구한다. 단독 실패는 주문이 아니다.
목표 도달은 별도 사건이다. runner는 TACTICAL 감축과 구조/순보상 근거의 연장을 비교하고 PB04는 목표 종료·트레일 금지를 사용한다.
가상 주문은 다음 봉 시가와 불리한 슬리피지로 처리한다. 갭 손절은 시가부터, 수수료는 진입·종료 각각 한 번 기장한다.
부분체결은 선언한 고정 체결률 모형이며 미체결 잔여는 취소 기록한다. 실제 호가 queue 모형은 아니다.

## 실행 — 저장소 루트
```powershell
.\.venv-win\Scripts\python.exe -B -X utf8 -m research.lab.backtest.target_playbooks_v1.verify
.\.venv-win\Scripts\python.exe -B -X utf8 -m research.lab.backtest.target_playbooks_v1.run --catalog
.\.venv-win\Scripts\python.exe -B -X utf8 -m research.lab.backtest.target_playbooks_v1.run --bars canonical_bars.jsonl --strategy A --side 1 --out research/lab/results/target_A_scenario_001
```
독립 압축본은 상위 폴더에서 `python -m target_playbooks_v1.test_contracts`로 검사한다. 별도 패키지 설치는 필요 없다.
`--events canonical_events.jsonl --strategy D --out <새 폴더>`로 외부 사건을 재생할 수 있다. 기존 출력 폴더는 덮어쓰지 않는다.
**CLI는 시나리오 재생만 한다. 관리/체결 API는 코드에 있지만 전체 관리 사건 생산·주입을 자동 조립하는 손익 CLI는 아직 없다.**

## 검증과 아직 남은 범위
원격 Windows 실행: `Ran 43 tests in 0.005s / OK`, 기존 구조 보호선 부품 검사 PASS, 당시 Git tracked_status 빈 문자열.
검사 증거는 원격 `verification_20260916T195057094455Z/`에 저장했다. 합성 검사이며 이익/수익률 증거가 아니다.
데이터실 SQLite 연결, 다중 시간봉 통합, 3종 외부 사건 생산기, multiasset 공동자본, 선물 펀딩/증거금/청산은 미연결이다.
전체 BT01 B0–B8 ablation, regret matrix, MFE/MAE/반납 귀인, 성장 최적 사이징, 전방 검증은 미완료다.
사전 정의된 사건의 의미를 검사하는 코드와 실제 시장에서 그 사건을 충분히 식별하는 코드는 구분한다. 위 초기 탐지식을 최적 전략으로 해석하지 않는다.

## v0.2 데이터실 통합 / 복구 기록 — 2026-09-17
`integration/`에 데이터실 읽기 전용 연결 계층을 추가했다. 원본 SSOT는 `C:\Users\ddolm\orca\data\bars\crypto.sqlite3`이며 LAB은 `mode=ro` + `PRAGMA query_only=ON`으로만 읽는다. 수집기·시장 DB·운영 코드는 수정하지 않는다.

추가 모듈은 `data_reader.py`, `timeframes.py`, `activation.py`, `relative_strength.py`, `management_feed.py`, `execution.py`, `pipeline.py`, `connect.py`다. `test_integration.py`는 연결 중단으로 27줄에서 잘렸던 파일을 2026-09-17에 현재 API 계약에 맞춰 복구했다. 잘린 사본은 `test_integration.partial_20260917.py`로 보존한다.

데이터 변환은 DB의 inclusive `close_ts`를 LAB의 exclusive close boundary(`close_ts+1`)로 바꾸고 `quote_scale`로 정수 가격을 복원한다. `FETCHED_SNAPSHOT`과 `BACKFILL_CLOSE_ASSUMPTION`을 분리하며, 후자는 당시 원본 revision/PIT가 존재했다는 증거가 아니라 완결봉을 마감 시점부터 사용할 수 있었다는 명시적 연구 가정이다.

5분봉을 기준으로 15m/1h/4h/1d를 gap-aware 재합성한다. 미완성 bucket은 만들지 않고 gap 발생 시 구조·피벗 상태를 초기화한다. 피벗은 우측 확인봉 종료 이후에만 노출한다. 15분 셋업은 완결된 1h/4h 맥락과 전방 구조를 확인한 뒤 별도 후속 5분 트리거를 거쳐 활성화한다.

C 상대강도 연구는 동기화된 BTC/대상 15분봉만 허용하고 현재 봉 이전 자료로 beta/residual을 계산한다. D/PB06은 필요한 외부 producer가 아직 연결되지 않았으므로 `DATA_UNAVAILABLE`로 거절한다. 캠페인 관리 사건은 `ScopedSimulator`를 통해 명시적 campaign id에만 전달하며 broadcast API 사용을 금지한다.
### v0.2 PC 검증 결과
복구 후 사용자 PC에서 기존 계약 + 복구 통합 계약을 함께 실행했다.

```text
Ran 51 tests in 0.030s
OK
```

실제 DB wire 재검증은 `2024-01-01T00:00Z`~`2024-01-08T00:00Z`, BTCUSDT/ETHUSDT/SOLUSDT/XRPUSDT, 5m/15m/1h/4h/1d에 대해 수행했다. 총 11,620행을 읽었고 5분봉 8,064개를 처리했다. 재합성 parity는 15m 2,688개, 1h 672개, 4h 168개, 1d 28개를 DB 저장본과 비교했으며 mismatch=0이었다.

A 후보 wire 결과는 셋업 10개 중 후속 조건을 만족한 활성화 1건(SOLUSDT)이었다. 이 실행의 grade는 `REAL_DATA_WIRING_ONLY_NO_PNL`이고 `portfolio=null`, `real_market_backtest_executed=false`다. 따라서 활성화 1건은 수익성 증거나 매매 추천이 아니다.

재검증 출력은 `C:\pt\target_wire_recovery_20260917`에 immutable run 산출물로 저장했다. 실행 중 source code unchanged가 확인됐다.

### 현재 남은 범위
- D의 현물/무기한선물/funding producer 및 PB06 이벤트 producer 연결
- 도미넌스·국내 현물·환율 자료의 실제 장기 history coverage 감사 및 조건부 연구 연결
- multiasset 공동자본, 선물 funding/증거금/청산 모델
- 목표형 관리 전체를 포함한 실데이터 PnL replay와 비용/귀인 분석
- BT01 B0–B8 ablation, MFE/MAE/regret matrix, OOS/전방 검증

현재 v0.2는 **데이터실→인과적 다중 시간봉→시나리오 활성화 연결이 실제 DB에서 검증된 단계**다. 전략 수익성 검증이나 production 승격 단계는 아니다.
