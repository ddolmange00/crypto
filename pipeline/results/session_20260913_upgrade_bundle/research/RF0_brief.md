# R0 — 사람이 읽는 코드베이스: 규칙·문서·tripwire (sonnet 브리프)

> **APPROVED-BY-대표님 2026-09-14.** 브리핑·질문 없이 즉시 실행. 커밋 금지(lead 가 R1 과 함께 커밋).

## 목표 (대표님 말)
"Claude/GPT 없이도 파일 이름만 보고 어디를 수정해야 하는지 찾을 수 있다." 코드는 R1 이 옮긴다 — R0 는 **규칙과 지도**만 만든다. 이 문서들은 R1 의 새 디렉터리 이름을 기준으로 쓴다(아래 매핑).

## R1 디렉터리 매핑 (정본 — R0 문서는 이 이름을 쓴다)
| 현재 `auto_trade/` | R1 이후 | 한 문장 |
|---|---|---|
| `observe/` | `market_data/` (`sources/binance|deribit|hyperliquid|macro`, `features/`, `models/`) | 시장 데이터 취득·표준화·파생 |
| `levels/` | `structure/` | 가격 구조·레벨 |
| `strategy/` + `weapons/` | `strategies/` (`trend_resume/ breakout/ failed_auction/ mean_reversion/ crowding/` — F1 family_id 로 배치, `registry.py evaluator.py models.py` 공통) | 시장 의견(StrategyOpinion)만 생성 |
| `scenario/` | `setup/` | 의견 → 매매 후보(진입·무효화·목표·2차진입 선언) |
| `entry/` | `entry/` | 진입 감시·트리거·인텐트 |
| `risk/` | `risk/` | 허용 여부·수량·스탑 |
| `execute/` | `execution/` | 주문·체결(섀도우)만 |
| `manage/` | `position/` | 열린 포지션 관리 |
| `learn/` + `replay/` | `research/` | 결과 분석·학습·리플레이 |
| `infra/` | `storage/`(DB·원장·저장소) + `shared/`(time·ids·errors 등 정말 공용만) | 저장소 / 공용 |
| `app/` | `app/` (`bootstrap.py runtime.py loops/{scan,watch,entry,manage,kill}_loop.py`) | 조립·호출 순서만 |

## 할 것
1. **`ARCHITECTURE.md`**(레포 루트, 1페이지): 흐름 `market_data → structure → strategies → setup → entry → risk → execution → position → research`, 단계 사이 계약 객체 1개씩(`SymbolSnapshot → LevelBook → StrategyOpinion → ScenarioCandidate → EntryIntent → RiskDecision → (shadow) ExecutionResult → PositionState → TradeResult` — 실제 클래스명은 `grep "^class "` 로 확인해 쓴다, 지어내지 마라), 의존 방향(상위가 하위 구현을 import 하지 않는다: `strategies/` 는 `market_data/sources/` 를 모른다 등), 디렉터리 표(위).
2. **디렉터리별 `README.md`**(11개: market_data structure strategies setup entry risk execution position research storage app) — 각 ≤ 25줄: `책임(한 문장) / 입력 / 출력 / 절대 하지 않는 것 / 핵심 파일(질문 형태: engine.py = "이 진입을 허용할 것인가?")`. 핵심 파일은 현재 파일을 실제로 열어 그 파일이 답하는 질문을 쓴다.
3. **`AGENTS.md` §4 Architecture 에 5줄 추가**(기존 §4 아래, ≤ 16KB 유지 — 넘기면 §4 의 V2 이력 줄을 지워라): ① 의존 방향(위 순서, 역방향 import 금지, `app/` 은 오케스트레이션만) ② 파일 크기 경고선(함수 60 · 클래스 300 · 파일 500 · 엔진 800 · 1000+ 리팩터링 대상; 선언·매핑 표는 예외) ③ 함수 동사 규칙(fetch/read/load · calculate/estimate/compute · build/create/materialize · evaluate/assess/validate/is/can · apply/update/transition/record · execute/submit/cancel; `resolve_` 는 후보 중 선택일 때만; `process/handle/do/run_logic` 금지) ④ `utils/helpers/common/misc/base.py` 금지 — 정확한 이름(`time.py price_math.py …`) ⑤ 숫자는 detector 본문이 아니라 해당 전략 `config.py` dataclass 에.
4. **import 방향 tripwire**: `.claude/hooks/posttooluse_pycheck.py` 에 검사 1개 추가(보고만, 차단 아님 — 기존 훅 계약 유지): 편집된 파일의 `from auto_trade.<pkg>` import 가 위 순서에서 **역방향**이면 경고 1줄. 매핑 표를 훅 안의 튜플 하나로(현재 이름과 R1 이름 둘 다 인식 — R1 전환기).
5. 루트 `README.md` 가 있으면 "무엇인가 / 실행 / paper-shadow 상태 / 주요 명령(`./ctl`)" 4절이 있는지 확인해 없는 절만 채운다(≤ 60줄). `DEVELOPMENT.md`·`CHANGELOG.md` 는 만들지 않는다(대표님 원문에는 있으나 세션 결과·PLAN 이 그 역할 — 보고에 한 줄).

## 산출·검증
- 파일 목록을 보고 `pipeline/results/session_20260913_upgrade_bundle/research/RF0_report.md` 에: `[생성/수정 파일] [AGENTS.md 크기 wc -c] [훅 자가 테스트: 역방향 import 샘플 1개 경고 출력 원문] [남은 위험]`.
- `python3 scripts/diagnostics/prompt_drift_audit.py` 1회(지침 문서 변경 시 필수) 출력 요약.

## 금지
코드 이동·개명(R1) · 운영 코드 수정 · 새 규칙 파일 신설 · 장문(각 README ≤ 25줄, ARCHITECTURE ≤ 120줄) · 실제 클래스명 지어내기.
