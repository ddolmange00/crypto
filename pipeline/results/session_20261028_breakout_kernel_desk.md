# 2026-10-28 돌파 레인 커널 연결 · 데스크 재배선 — "열린 포지션 없음" 원인 수정 (상주 교체 전 단계까지)

> 지시(정민님 10-28): "열린 포지션이 없다는데 뭐지" → 원인 보고 → "ㄱㄱ 권장대로 진행해".
> 권장안 = §40(10-26) 돌파 레인 Rust 커널 이식 마무리 → 데스크 서버에 돌파 칸 등록 → 홈·자동매매 칸을 새 엔진에 연결, 구 엔진 전용 칸 삭제 → 상주 교체(재기동 승인 별도).

## 1. 원인 (실측)
| 단계 | 위치 | 확인 | 결과 |
|---|---|---|---|
| 화면 문구 | `ui/desk/src/lib/desk.js` 홈 `#posMini` | 코드 | 포지션 목록이 비면 "열린 포지션 없음" |
| 읽는 원천 | `positions()` = `rmRows('campaigns')` | 코드 | 구 Rust 시나리오 엔진 readmodel |
| 원천 값 | GET `:9113/api/v1/rm/campaigns` | curl | `EMPTY`, 0행 (gen 100732) |
| 구 엔진 | GET `/api/v1/control` | curl | `runtime_live=false`, 하트비트 1,266,098 s(≈14.7일) 전 |
| 가동 엔진 | `data/runtime_v3/breakout_v3/ledger.jsonl` | python | 열린 거래 3건 `live=true` — BTC 10-28 06:31 · XRP 08:47 · ETH 11:18 KST 체결 |
| 연결 | 돌파 엔진 결과 = `deskfeed/breakout_v3` → 관찰 옆 패널·커맨더만 | 배포 번들 grep | 홈·자동매매·상단 바는 구 엔진 축 |

같은 원인 칸: 홈 열린 포지션·평가금·체결, 상단 바 평가금·포지션·대기 주문, 자동매매 탭 전부(퍼널·하루 진입·진입 미사유·카드·청산), 기록 타임라인. 잠복: 작업 트리 `panels.js`가 이미 `axis('breakout')`(당시 surface `AXIS_UNSUPPORTED`)를 읽어, 그 상태로 dist를 빌드했으면 돌파 패널까지 비었을 것.

## 2. 변경 파일
- Rust: `rust/crypto-runtime/src/kernel/breakout.rs` 미사용 import 2건 제거(10-26 B단계 코드는 이번에 처음 컴파일). 신규 시험 `rust/crypto-runtime/tests/breakout_checkpoint.rs`.
- 데스크(작업 트리만, dist 미빌드):
  - `ui/desk/src/lib/data.js` — 읽기 묶음 `NAMES`에 `breakout` 추가.
  - `ui/desk/src/lib/desk.js` — 자본·포지션·대기 주문을 돌파 레인 축으로(`BRK_*` 도우미, 평가금 = SUMMARY 청산 자본 + 열린 거래 순 R × 1R). 홈 자산 곡선(엔진 시작 0 % → 청산마다 → 지금), 홈 포지션(손익·R), 최근 사건(체결·청산·돌파 대기). 자동매매 탭 재작성(요약 줄 · 성과/판정 · 종목별 지금 · 포지션 · 대기 주문 · 청산 내역 · 위험). 타임라인·시작 화면·시스템 축 이름표의 구 엔진 참조 교체.
  - `ui/desk/src/lib/shell.js` — 자동매매 탭: "진입 미사유"·신호 퍼널·하루 진입·미배선 포지션 차트/관리 기록 칸 삭제, "종목별 지금" 표 추가, 열 머리 교체.
  - `ui/desk/src/lib/panels.js` — 돌파 패널이 1분 묶음(D.rm.breakout)을 재사용(심볼마다 축 재조회 제거).
  - `ui/desk/src/lib/scenario-projection.js` 삭제(사용처 0, git 이력으로 복구 가능).
- 운영 변경: 데스크 서버(crypto-surface) 교체 — 백업 `rust/target/debug/crypto-surface.exe.bak-20261028`, 새 exe sha256 `edf0e836c42a…`, 새 PID 36532 healthy. `breakout` 칸은 상주가 투영하기 전까지 `PROJECTION_UNAVAILABLE`(503), 나머지 12칸 200.
- 디자인 레퍼런스: `.design/refs/20261028-tv-am-support1.png`(요약 줄·빈 상태 문장 ← TradingView 모의매매 계좌 관리) · `.design/refs/20261028-tv-account-manager-full.png`(탭 건수·포지션 열 순서 ← TradingView Account Manager).

## 3. 실행한 시험과 결과
| 시험 | 명령 | 결과 |
|---|---|---|
| A단계 순수 로직 대조(오늘 자료) | `cargo test -p crypto-campaign --test breakout_parity` + `brk_compare.py C:/pt/brk_par28` | Python 72건(청산 68·열림 3·대기 1) 불일치 0 · 최대 \|ΔR\| 0 |
| B단계 커널 재생 대조 | `crypto-runtime perf replay --symbols BTC,ETH,SOL,XRP --from 2026-05-15T00:00:00Z --to 2026-10-27T00:00:00Z --single` + `brk_compare_k.py` | 청산 68건 체결 분·청산 분·사유·불타기·연구 R 불일치 0. 커널 비용 R 합계 +79.20R(연구 +84.93R), 차 평균 −0.084R, 최대 차 −2.51R(XRP +36R 추적 거래의 슬리피지·수수료) — 사전 등록상 비용 모델 차. 143 s · 최대 메모리 2.2 GB |
| 체크포인트 왕복 | `cargo test --release -p crypto-runtime --test breakout_checkpoint` | 통과 — 합성 200일, 997분마다 정규 JSON 저장·복원(포지션 보유 중 포함), 사건·최종 상태 무중단 실행과 동일 |
| 정적 검사 | `cargo clippy -p crypto-runtime --all-targets` · `--features live --lib --bins` · `-p crypto-campaign -p crypto-domain -p crypto-store -p crypto-surface --all-targets` (`-D warnings`) | 통과. `--features live --all-targets`는 시험 모듈 7건 실패 — 전부 10-10 이후 미변경 파일(`live/recorder/...`) 기존 부채 |
| 데스크 컴파일·타입 | `npx vite build --outDir C:/pt/desk_brk_check` · `svelte-check` | 통과 · 오류 0 |
| 새 데스크 서버 호환 | 시험 포트 9199에서 운영 readmodel 읽기 | 기존 칸 200, `breakout` 503 PROJECTION_UNAVAILABLE |
| 운영 불변 | `holdout_ledger.jsonl`·`ledger.sqlite3` 재생 전후 mtime·크기 | 동일 |

릴리스 빌드 `C:/pt/brk_tgt/release/crypto-runtime.exe`(`--features live`, 22분 43초) 준비 — 아직 운영 위치로 복사하지 않음.

## 4-0. 정민님 판정 (10-28 오후)
- **돌파 단독 엔진을 상주 유일 엔진으로 올리는 안 기각**("돌파 전에 미리 들어가 돌파분 먹고, 눌림 2차, 휩쏘 3차"). 상주 교체 보류 — 상주 시작·데이터 이동·데스크 dist 빌드 모두 하지 않음.
- 데스크 서버 교체(breakout 축 등록)는 무해해서 그대로 둠. 데스크 작업 트리의 돌파 레인 재배선은 배포 안 함(새 엔진 연결 때 다시 판단).
- 새 엔진 = `session_20261028_zone3_presplit_engine.md`(돌파 전 선진입 3분할 · BTC 기준 쌍).

## 4. 남은 일 (상주 교체 — 보류)
- 상주 교체 = **v63 코드 첫 배포**(운영 exe는 10-12 v59) + 레지스트리 `strategy_registry.v1.toml`(active = [], 옛 시나리오 패키지 끔) + **새 genesis**(보관 이동: `data/runtime_v3/{ledger.sqlite3*, checkpoints, tape, readmodel}` · `data/lake/tape` · `data/archive/RAW_ROLLING/h`·`_manifest/h.json` — 삭제 아님).
- seed = 레이크 마지막 완결 1분봉 다음(2026-10-27T00:00Z) 제안: 커널 레인이 그 시각에 예열 → 10-27 16:00 UTC 상자에서 Python과 같은 3건(BTC·ETH·XRP)을 재현할 것으로 예상(결정론 + B단계 일치). 레이크 끝~지금 1분봉은 상주 REST 따라잡기에 의존 — **실가동 전 미검증**.
- 교체 직후 데스크 dist 빌드(`npm run build`), Python 엔진은 커널 행 확인 뒤 `crypto_breakout_v3.py --disable`(병행 대조 후 끔). 커맨더 "섀도우 성적" 표는 아직 Python `commander.json`을 읽음 → 커널 축으로 바꾸는 일 남음(control 저장소).
- 남은 위험: 커널 레인 펀딩 미반영(§40 기록) · 국면 경계에서 BTC 일봉 EMA50 초기값 차이로 크기(2 %↔1 %) 드물게 다를 수 있음(§40) · `--features live` 시험 모듈 clippy 부채 7건.
- 커밋 없음(10-24 이후 미커밋 누적 그대로).

## 5. 작업 재료
- 유지: `C:/pt/brk_tgt`(빌드 폴더, 상주 교체에 씀 — 교체 후 삭제), `C:/pt/brk_par28`·`C:/pt/brk_par_k27`(대조 자료).
- 정리 대상(교체 후): 위 3개 + `C:/pt/desk_brk_check`.
