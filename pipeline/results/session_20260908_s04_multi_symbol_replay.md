---
type: session_result
status: implemented_pending_review
updated: 2026-09-08
tags: [S04, v2-rebuild, replay, multi-symbol, shared-capital, universe, determinism]
---

# S04 — 다중 심볼·공유 자본 리플레이 (구현 증거)

계약 = `01_flow_V3/DESIGN_V2_REBUILD.md` §8 · §11 S04 · §15.4. 사전 지도 =
`01_flow_V3/11_replay/research.md` §"2026-09-08 — S04 사전 지도". 브랜치 `feature/v2-rebuild`
(기준 HEAD `9dc532a8` = S03). **커밋하지 않음** — lead 통합 몫.

## ① 변경 파일·요지

| 파일 | 요지 |
|---|---|
| `00_auto_trade/src/auto_trade/replay/universe.py` **(신규 371줄)** | `ReplayUniverse`/`load_universe`/`universe_identity`/`dataset_directories`. 심볼→데이터셋 **callable provider**(transport 무수정) · 공통 시간축 = 봉 close_time **교집합** · **이벤트축**(데이터셋이 기록한 실제 `fundingTime` ∪ KST 자정 — 좌표 = 시각−1ms 이고 그 좌표의 **틱 시각은 정확히 T** = 정산이 노출된 뒤다, lookahead 아님) · exchangeInfo **선택**(합성 금지) · 유니버스 정체(`universe_id`/`universe_digest`) |
| `replay/driver.py` | `run_replay(dataset_dirs, …)`(단일 경로 = 길이 1 유니버스, 기존 호출부 무손상) · config 심볼 **정렬 정규화** · `_refuse_uncovered_symbols` 를 "config 전 심볼이 유니버스에 있어야"로 일반화(삭제 아님) · boundaries = 봉(warmup 적용 후) ∪ 이벤트 → `max_ticks` 절단 · `_run_id` 의 manifest digest → `universe_digest` + `exchange_info_source` · 리포트 `datasets:[{id,digest,symbol}]`·`exchange_info_source` 추가, `dataset.dataset_id`/`digest` 는 유니버스 좌표(단일이면 종전 값) · **REPORT_VERSION 6→7** · fidelity 를 유니버스 기준으로(창 끝 = min(end_date), unloaded_series 합집합, note 가 출처·미커버 심볼 인용) |
| `replay/batch.py` | `run_batch(dataset_dirs, …)` · CLI `--datasets a,b,c`(기존 `--dataset` 은 길이 1 유니버스로 위임, 동시 지정은 거절) · 출력 `<universe_id>__<step>.json` · 헤더 `universe_id`/`datasets`/`symbols`(+`symbol`= 이어붙임) · 변천사 키 `universe_id`(옛 행은 `dataset_id` 폴백 — 단일 유니버스에서 두 값이 같아 중복 부풀지 않음) · **BATCH_VERSION 8→9** |
| `docs/HANDOFF_CODEX.md` · `01_flow_V3/11_replay/Goal.md` | 소비 기준 한 줄 갱신(batch 9 / report 7 + 축 구분) |
| 테스트 6파일 | 아래 ② |

**손대지 않음(계약)**: `transport.py` · `clock.py` · `bootstrap.py` 조립 · `effect_store` 스키마 ·
`portfolio_reducer` 판정 · `market_view.py` · `arbiter.py` · `P/risk/**` · `P/execute/**` ·
`P/infra/kill.py` · `data/auto_trade_runtime/**` · `config/**` · `.env` · 봇/`./ctl`.

## ② 추가/재표현 테스트

**신규 (`tests/auto_trade/replay/test_driver.py`)**
- `test_two_datasets_replay_as_one_universe_on_one_clock` — 리포트 datasets 2·symbols 2, 런 store **1개**, 관측 원장의 두 심볼 `tick_as_of` **동일**(한 틱 = 한 좌표).
- `test_the_symbol_enumeration_order_cannot_change_the_run` — 심볼·데이터셋 나열을 뒤집어도 **같은 run_id · byte-identical 리포트**(사전 지도 결정론 축).
- `test_a_configured_symbol_without_its_own_dataset_refuses_the_run` — 일반화된 커버리지 가드(기존 0건 → 1건).
- `test_the_shared_axis_is_the_intersection_and_never_fills_a_missing_symbol` — 시작일이 다른 2심볼: 축 = 교집합, 결손 미충전.
- `test_the_event_axis_lands_funding_and_kst_midnight_between_bars` — 이벤트 좌표 생성 + 15m 흡수 / 4h 격자 밖 KST 자정 추가.
- `test_the_universe_serves_one_exchange_info_snapshot_and_says_which` — 가장 이른 `serverTime` 선택, 미커버 심볼을 note 가 명시, 출처가 run identity 에 결속.
- `test_a_universe_refuses_two_datasets_for_the_same_symbol` · `test_the_universe_provider_routes_by_symbol_and_never_substitutes`.
- 네트워크 0 AST 테스트에 `universe_module` 추가(파라미터화 3모듈).

**신규 (공유 자본)**
- `tests/auto_trade/app/test_opportunity_gate.py::test_two_symbols_contend_for_one_shared_heat_budget_at_the_arbiter` — **실제 `OpportunityArbiter`** 로 BTC+ETH 동시 후보 → 예산 150(후보 1개치 100)이면 1건만 선정, 250이면 2건(기각 원인이 예산임을 대조로 증명). 기존 stub arbiter 가 `heat_budget` 을 버려 아무도 보지 않던 경로.
- 같은 파일 `test_the_shared_cluster_budget_is_charged_across_symbols` — 포트폴리오 예산이 남아도 같은 클러스터면 나눠 쓴다.
- `tests/auto_trade/infra/test_effect_store.py::test_two_symbols_share_one_portfolio_risk_budget_in_the_reservation_ledger` — **실제 `prepare` 예약 경로**: BTC 예약 후 ETH 예약이 `ReservationCapExceeded(portfolio risk cap)`, 원장 행 1개. 예산을 넓히면 2개(대조).
- 같은 파일 `test_two_symbols_share_one_cluster_risk_budget_in_the_reservation_ledger`.

**재표현**
- `tests/auto_trade/risk/test_portfolio_reducer.py` `_adapter`(구 :177-178) → `allowed_symbols`/`correlation_clusters` **2심볼**(라이브 형상). `MultiMarkReader` 추가.
  - `test_two_symbols_fold_into_one_account_at_one_watermark` — 두 심볼 포지션이 한 스냅샷·한 좌표, 예약 2건이 한 원장.
  - `test_one_symbols_missing_mark_fails_the_whole_account_closed` — ETH 마크 결손 → 계좌 전체 `MarkUnavailable`(fail-closed 결합을 잠금), 복귀 시 정상.
- `tests/auto_trade/execute/test_models_approval.py` `_decision_and_intent`/`_order` 에 `symbol=`·`limits=` 인자(기본 BTCUSDT 의 정체 문자열·client_order_id 는 **종전 그대로**).
- `tests/auto_trade/replay/test_batch.py` — 판 9 헤더 검증 + `test_a_two_dataset_batch_scores_one_universe`(파일명·헤더·창 교집합·런 성적표 좌표 일치·변천사 `universe_id`).
- `test_driver.py` 기존 3건(digest 인용·lean/full·스냅샷 종단)을 유니버스 좌표로 갱신, `_run_id` 호출 3곳 인자 교체, `REPORT_VERSION` 상수 대조 7.

> 검수 반영으로 추가된 테스트 9건(시간 동작 계약·레인 순서·정산 반례·`snapshot_gap_days`·와이어
> 정산 표기·미스캔 데이터셋·손상 스냅샷·배치 digest 두 축)은 **⑧** 각 항에 이름으로 인용했다.

## ③ 검증 (실행 출력 그대로)

> **판 주의**: 아래는 **⑧ 검수 반영 이전**의 회귀 수치다. 현행 코드의 검증 출력은 **⑧-검증**이다
> (지정 묶음 469 passed · 전체 6644 passed, 1 skipped · safety PASS).

지정 묶음:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider \
  tests/auto_trade/replay tests/auto_trade/risk/test_portfolio_reducer.py \
  tests/auto_trade/app/test_opportunity_gate.py tests/auto_trade/app/test_ticks_clock_seam.py \
  tests/auto_trade/app/test_bootstrap_runtime.py
→ 300 passed in 94.07s (0:01:34)
```

전체:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
→ 6635 passed, 1 skipped in 397.33s (0:06:37)
```

S03 기준선 = `6619 passed, 1 skipped`(HEAD `9dc532a8` 커밋 메시지) → **+16 신규, 신규 실패 0**.

안전 불변식:

```
& .\.venv-win\Scripts\python.exe -B scripts/diagnostics/safety_invariant_check.py \
  --paths 00_auto_trade/src/auto_trade --skip-env-keys
→ safety invariant check: PASS
```

## ④ 2심볼 스모크 (BTC 5년 + ETH 5년, `%TEMP%` 격리, step 5m, warmup 6048, max_ticks 120)

> **판 주의**: 아래 수치는 **⑧ 검수 반영 이전 코드**의 산출이다(쿨오프 off·봉/정산 축만). ⑧-1·⑧-2
> 로 결정 시각과 레인 순서가 바뀌었으므로 `run_id`·funnel·economics 는 그대로 재현되지 않는다 —
> 현행 코드의 다중 심볼 실측은 **⑧-4**(3심볼)이다.

`run_id=replay-afa44074ef9a634c` · runs_root `%TEMP%\s04-2sym-mtgamboc`(= `data/replay/runs` 무오염)

| 항목 | 값 |
|---|---|
| `dataset.dataset_id` | `BTCUSDT+ETHUSDT_d5dc80d5a8ff` |
| `dataset.datasets` | **2건** — `BTCUSDT_2021-08-01_2026-07-30_c2eb4576c7f9`(f490a149…) · `ETHUSDT_2021-12-01_2026-07-30_a3919cf14b5f`(a8d19119…) |
| `dataset.symbols` | **2건** `["BTCUSDT","ETHUSDT"]` |
| `dataset.exchange_info_source` | `BTCUSDT_…c2eb4576c7f9`(serverTime 1786874410894 < ETH 1786888811956) |
| 창 | `2021-12-22T00:05Z ~ 2021-12-22T09:55Z` (교집합 시작 2021-12-01 = ETH 시작일 + warmup 6048틱) |
| market_view | **`selection_active: true`** (rev 119, anchor BTCUSDT, `rs_rank {"ETHUSDT": 1}`, bias neutral) — 관측 원장 `market_view_json` 두 심볼 행에 동일 기록 |
| 관측 좌표 | 두 심볼 `tick_as_of` 동일(`2021-12-22T09:55:00Z`) |
| funnel | ticks 120 · cell_observations 9,120 · candidates 82 · scenarios 82 · risk_evaluations 7(allowed 2 / denied 5) · **entry_fills 2 · positions_closed 2** |
| economics | closes 4(부분청산 포함) · wins 0 / losses 2 · net_r_sum −1.0197 · return_fraction −0.749% · fees 30.71 |
| 속도 | 225.1s / 120틱 = **1,875.9 ms/틱**(2심볼) |

> 속도 주석(냉정): 이 값을 사전 프로파일의 267 ms/틱(단일 심볼·30일 데이터셋·후보 0 창)과 직접
> 나눠 "심볼당 7배"로 읽지 말 것 — 데이터셋(5년 파티션 I/O)·창(후보 82·체결 2 = 04~08 레인이
> 실제로 일함)이 모두 다르다. **동일 조건 비교는 미측정**이다. S06 가속 대상 판정은 그 비교를
> 만든 뒤에 한다.

**selection_active=True 의 의미**: 사전 지도가 "현 리플레이는 V-3 유니버스 필터를 한 번도 채점한
적이 없다"고 기록한 그 축이 이번 런에서 처음으로 활성화됐다(앵커 BTC + 랭크 가능 피어 1).

## ⑤ 이벤트축이 기존 런 리포트에 준 변화 (A/B 실측) — **⑧-9 로 교체됨(무효)**

> **이 절의 A/B 는 귀속 불가다**(2026-09-08 검수): 양쪽에 같은 `max_ticks` 를 걸어 창 끝이
> 달라졌으므로 아래 funnel 차이가 절단 효과인지 정산 좌표 효과인지 분리되지 않는다.
> **같은 시작·종료 시각으로 재실행한 결과가 ⑧-9** 이고, 재실행에서 아래 `scan_rejects 12→10`
> 은 사라졌다(= 절단 효과였다). 아래 표는 이력 보존용이며 판정 근거로 쓰지 않는다.

같은 데이터셋·창에서 **control = 이벤트축 비활성(구 축: 봉 경계만)** vs **treatment = 현재 코드**,
격리 `%TEMP%` runs_root, step 5m.

| 런 | ticks | 창 | funnel 동일? | economics 동일? |
|---|---|---|---|---|
| `ETHUSDT_2026-08-25_2026-08-31`, warmup 0, max_ticks 300 | 300 / 300 | 끝 `08-26T01:00` → `08-26T00:55` | **동일** | 동일 |
| `ETHUSDT_2026-08-02_2026-08-31`, warmup 6048, max_ticks 300 | 300 / 300 | 끝 `08-24T01:00` → `08-24T00:50` | **다름** | 동일 |

두 번째 런의 funnel 차이(전량): `scan_abstains 10758→10759` · `scan_defers 612→613` ·
`scan_rejects 12→10`. 경제(closes 2 · return −1.124%)는 **불변**.

**원인(추정 아님, 실측)**: 아카이브의 실제 `fundingTime` 은 00/08/16 UTC 에서 **1~26ms 흔들린다**
(예 `2026-08-27T16:00:00.013Z`, `2026-08-28T00:00:00.026Z`). 그래서 5m 봉 경계와 정확히 겹치지
않고, 정산 순간이 별도 전진 좌표가 된다 — `ETHUSDT_2026-08-25_2026-08-31` 7일 창에서 **+10 좌표**
(5m/15m/1h 모두 10, 4h 는 17 = KST 자정 7개 추가). `max_ticks=300` 절단이 그 좌표를 포함하므로
창 끝이 그만큼 앞으로 당겨지고, 마지막 몇 틱의 셀 판정 카운트가 바뀐 것이 위 funnel 차이다.
**결과를 좋게 만들려는 조정 없음** — 정산 시각을 8h 상수 격자로 반올림하면 차이는 사라지지만
그것은 데이터가 말하지 않은 시각을 지어내는 것이므로 하지 않았다.

## ⑥ exchangeInfo 선택 규칙과 근거

**규칙**: 스냅샷을 실은 데이터셋 중 **가장 이른 `serverTime`** 하나를 골라 **그 바이트를 그대로**
서빙한다(동률·미판독 시 dataset_id 사전순 = 결정론). 선택된 데이터셋 id 는 리포트
`dataset.exchange_info_source` 와 **run identity**(`_run_id` 페이로드)에 결속된다.

**근거 3**:
1. **fidelity 등급의 진실성** — transport 는 스냅샷을 `/fapi/v1/exchangeInfo` 응답 몸통으로
   재직렬화 없이 되돌려준다. 데이터셋별 심볼 필터를 병합하면 거래소가 한 번도 낸 적 없는 합성
   문서가 되어 `SNAPSHOT_AT_DOWNLOAD`("빌드 시점의 실제 응답")가 거짓 라벨이 된다.
2. **병합의 이득 = 0(실측)** — BTC·ETH 5년 데이터셋의 스냅샷은 둘 다 **전 거래소 865 심볼**을
   싣고 크기까지 같으며(1,069,334 B), 다른 것은 sha 와 취득 시각뿐(4시간 차). 병합해도 얻는
   심볼이 없다.
3. **등급 note 의 한계 최소화** — note 가 인용하는 값이 "창이 끝난 뒤 N일에 찍힌 규칙"이므로,
   가장 이른 스냅샷이 그 N 을 가장 작게 만든다.

**부수 발견(수정함)**: 그 N(=`snapshot_gap_days`)은 **한 번도 리포트에 실린 적이 없었다** —
`datetime.fromisoformat(manifest.end_date)` 가 `date` 객체를 받아 `TypeError` 를 냈고 그것을
`except (ValueError, TypeError, AttributeError)` 가 삼켜 항상 `None` 이었다(조용한 폴백). 유니버스
창 끝(`min(end_date)`)의 `isoformat()` 으로 고쳤고, 새 테스트가 note 의 `"day(s) after the window
end"` 문구를 잠근다.

## ⑦ 미해결 / 잔여 위험

- ~~**S2 (결정론, ≥3심볼)** — ≥3심볼 byte-identity 미측정~~ → **⑧-4 에서 해소**: BTC+ETH+SOL
  5년 데이터셋 3종을 정/역순으로 돌려 `run_id`·`report.json` sha256·체결 원장 6행까지 동일함을
  실측했다. 당시 가설이던 "write 인터리브 → 자동증가 id → 비결정론"은 **기각**이다(정렬 키 =
  내용 해시 `scenario_id`, 읽기·arbiter 모두 명시 정렬 — Codex 독립 확인 + 위 실측).
- **S2 (게이트 in-batch 무차감)** — `opportunity_gate` 는 heat/exposure 를 배치당 1회 읽고 배치
  안에서 차감하지 않는다(의도된 설계). 실차감은 arbiter 의 running budget 하나뿐이며, 이번에
  그 경로에 테스트가 생겼다. 다만 한 배치가 여러 심볼을 실을 때 in-batch 노출 예산(V-4)이
  후보별로 같은 `base_exposure` 를 본다는 사실은 그대로다 — 정책 판정은 S07/S15 몫.
- **S2 (`MIN(existing cap)` 재적용)** — `effect_store.prepare` 는 활성 예약 중 최솟값 상한을 다시
  적용한다(§15.4 개정 대상). 심볼이 늘수록 옛 상한을 물고 있는 예약 하나가 새 심볼의 진입을
  막을 수 있다. 이번 슬라이스는 스키마·판정을 건드리지 않았다(계약상 금지).
- **S2 (kill 빈도 상한의 심볼 수 파생)** — `bootstrap` 의 entry/add rate 상한이
  `len(config.symbols)` 에서 파생되므로 **심볼 수가 다른 두 런은 동일 정책 비교가 아니다**.
  유니버스 성적표를 비교할 때 심볼 수를 함께 읽어야 한다(리포트 `symbols` 가 그 값을 싣는다).
- **S2 (`MarkUnavailable` 계좌 결합)** — 한 심볼의 마크 결손이 계좌 전체의 그 틱 판정을 막는다.
  이번에 테스트로 명시했을 뿐 정책은 그대로다(심볼 수 ↑ = 발화 확률 ↑).
- **속도** — 2심볼 5년 창 1,875.9 ms/틱(⑧ 이전 코드 기준). ⑧-1 의 마감 좌표가 결정 빈도를 올려
  3심볼 런은 계획 120 좌표 → **실제 159 틱**(319.1s = 2.01 s/틱)이 됐다. 단일 심볼 대비 배수는
  여전히 **동일 조건 미측정**이다(S06 입력).
- **desk 표면** — `scripts/**` 는 다른 작업자 소유라 손대지 않았다. 소비 키
  (`dataset.dataset_id`/`digest`/`symbols`, 배치 `symbol`/`dataset_id`/`dataset_digest`)를
  **전부 보존**했고 단일 데이터셋 런에서는 값까지 종전과 같다. 다중 데이터셋 배치에서 데스크
  라벨은 `BTCUSDT+ETHUSDT` 로 보이며(오류 아님), `datasets`/`symbols` 를 읽는 화면 갱신은 후속
  몫이다.

## ⑧ 검수 반영 (2렌즈 — opus code-reviewer · Codex gpt-6-astra dissent, 2026-09-08)

원문 = `pmb_s04_review.md`(Codex) + opus 요지. 아래 1~10 은 그 지시 번호 그대로다.
**측정값은 전부 실행 출력 그대로이고, 결과를 맞추려는 조정은 하지 않았다.**

### 반영 요약

| # | 지시 | 상태 | 실제로 한 것 |
|---|---|---|---|
| 1 | 시간 동작 계약(쿨오프·TTL 좌표) | ✅ 반영 | 조립의 `quarter_cooloff_seconds=0.0` **삭제**(라이브 10s 그대로) + **동적 마감축** 신설 |
| 2 | 동일 시각 정산/진입 우선순위 | ✅ 반영(**1차 과교정 → 2차 되돌림**) | 좌표 종류별 레인 순서를 **폐기**하고 라이브 워커 순서 단일로 복귀 + 라이브↔리플레이 판정 **동등성** 테스트 (⑧-2) |
| 3 | `snapshot_gap_days` 창 오기 | ✅ 반영 | 기준 = 실제 재생 창 끝(`window_end`), 반례 테스트 |
| 4 | ≥3심볼 결정론 실증 | ✅ 반영 | BTC+ETH+SOL 정/역순 2런 — report **sha256 동일**(아래 표) |
| 5 | 배치 `dataset_digest` 값 변경 | ✅ 반영 | `dataset_digest` = manifest digest 복원, 유니버스 좌표는 새 키 `universe_digest` |
| 6 | 펀딩 이벤트축 조용한 소실 | ✅ 반영 | transport 의 `_wire_int` 재사용·파싱 실패 loud·좌표 수를 리포트(`time_axis`)와 로그에 |
| 7 | 유니버스 ⊋ config 가드 부재 | ✅ 반영 | 스캔되지 않는 데이터셋 = 런 거절 |
| 8 | 손상 exchangeInfo 삼킴 · 문서 정정 | ✅ 반영 | 선택기 fail-closed + docstring/증거 정정(아래 ⑧-8) |
| 9 | A/B 재해석(같은 창) | ✅ 반영 | 같은 시작·종료로 2건 재실행 — ⑤ 를 아래 표로 **교체** |
| 10 | 배치 판 9 의 데스크 라벨 | ✅ 확인(수정 불요) | S16-e 작업자가 `scripts/ops/desk_data.py` 에서 이미 교정 — 실측 대조 |

### ⑧-1 시간 동작 계약 (S1)

**문제**: 드라이버가 조립에서 `quarter_cooloff_seconds=0.0` 을 주입해 05 의 쿼터 경계 쿨오프를
껐다. Codex probe: 경계 **+5ms** 의 같은 확정 후보가 라이브에서는 `DEFER`, 리플레이에서는
`INTENT` — 다른 시스템을 채점하고 있었다. 게다가 봉 *사이*의 만료(쿨오프 종료·인텐트 TTL)는
전진축에 없어 관측 없이 지나갔다.

**수정**(`replay/driver.py`):
- 조립에서 그 인자를 **제거**했다 — 이제 쿨오프는 라이브와 같은 경로로 해석된다
  (다이얼 `entry.quarter_cooloff_seconds` → 없으면 watcher 기본 10.0). 리포트
  `time_axis.quarter_cooloff_seconds` 가 그 값을 싣는다.
- **동적 마감축**(`_deadline_coordinates`): 매 틱 끝에 *그 런의 살아있는 상태*가 가진 만료 시각을
  좌표로 얹는다 — ①쿨오프 종료(살아있는 시나리오가 있고 지금이 창 안일 때, `watch_leg` 와 같은
  함수 `_seconds_into_quarter` 로 계산) ②READY 인텐트의 `expires_at`(집행 가능성 TTL 이 이미
  접혀 있다 — `opportunity_gate` 가 `min(intent, feasibility)` 로 발행) ③활성 시나리오 TTL.
  **정적 격자를 깔지 않는다**(상태가 없으면 좌표도 없다) · 계획 창을 넘지 않고 · 같은 좌표는 1회.
- `market_view_max_age` 는 좌표가 되지 않는다: 뷰는 **매 좌표의 scan 이 다시 발행**하므로
  (`app/scan` `tick_as_of`) 결정 시점 나이가 항상 0 이고 만료가 두 좌표 사이에 숨을 수 없다.

**반례 검증**(테스트 `test_the_boundary_defer_is_not_lost_because_the_cooloff_expiry_is_a_coordinate`):
경계 +5ms → `DEFER/quarter_boundary_cooloff`, 드라이버가 만드는 쿨오프 종료 좌표(+10s) → `INTENT`.
좌표↔시각 왕복(`_instant(_coordinate(t)) == t`)도 같은 테스트가 잠근다.

**실런 증거**: 3심볼 런의 진입 체결 3건이 전부 `00:15:10` · `02:00:10` · `04:00:10` —
**쿼터 경계 + 정확히 10초**다. 봉 축만 있었다면 그 진입은 5분 뒤 봉으로 밀리거나 만료로 죽었다.

### ⑧-2 같은 시각의 정산/진입 순서 (S1 — **1차 교정을 2차에서 되돌림**)

**1차 교정(2026-09-08 오전)은 과교정이었다. 정직하게 적는다.** 당시 문제 서술("진입이 정산 전
자본을 읽는다")을 받아 좌표 종류별 레인 순서를 도입했다 — 정산 좌표(펀딩 ∪ KST 자정)에서만
유일한 리스크-증가 레인(entry)을 맨 뒤로 돌리는 `_SETTLEMENT_FIRST_LANE_ORDER`
(`scan→watch→exit→manage→exit_review→kill→entry`). **그 결과 리플레이가 라이브보다 엄격해졌다.**

**되돌린 이유(Codex 2차 검수 S1)**: 라이브의 레인들은 독립 5s 루프이고 워커마다 별도 태스크로
돈다(`app/supervisor.py` `TaskSupervisor._supervise` · `app/worker_group.py` 레인별 cadence) —
같은 순간에 `entry→manage` 순서가 **실제로 가능**하다. Codex 는 실제 tick 함수와 06 엔진으로
반례를 재현했다: **라이브 가능 순서 = 승인, 1차 교정 리플레이 = 거절(`below_venue_minimum`)**.
리플레이의 기본 채점 권한은 **LATTICE = 라이브 거울**이므로(`PHASE.md`, 대표님 2026-09-03 판정)
리플레이가 라이브보다 "더 옳으면" 안 된다 — 라이브에서 났을 진입을 리플레이가 지워버리면 그
성적표는 라이브의 성적표가 아니다.

**2차 수정(현재 코드)**: 좌표 종류별 분기를 제거했다. 모든 좌표(봉·정산·자정·마감)가
`_LIVE_LANE_ORDER` = `scan→watch→entry→exit→manage→exit_review→kill` 하나로 돈다. 이벤트축과
마감축은 그대로다 — 정산·자정은 여전히 **좌표로 얹히고**(그 순간이 관측된다), 정산은 라이브와
똑같이 *그 순간을 관측한 레인*이 반영한다.

| 좌표 종류 | 레인 순서 |
|---|---|
| 봉 · 정산(펀딩 ∪ KST 자정) · 마감(쿨오프·TTL) | `scan→watch→entry→exit→manage→exit_review→kill` (라이브 워커 순서 단일) |

**계좌 반례**(`tests/auto_trade/execute/test_models_approval.py::test_a_funding_charge_flips_another_symbols_approval_at_the_same_instant`):
실제 06 엔진으로 같은 ETH 인텐트가 평가자산 33.34 에서 **승인**, 0.01(≈0.03%)을 정산으로
빼면 **거절**(`below_venue_minimum`). 이 반례는 폐기되지 않았다 — 이제 "순서가 판정에 실린다"는
**민감도 사실**로 남고, 그 사실 위에서 리플레이가 라이브와 같은 답을 내는지를
`tests/auto_trade/replay/test_driver.py::test_the_settlement_instant_decision_matches_the_live_lane_order`
가 잠근다: 같은 입력에서 **라이브 워커 순서(라이브 소스 `AppWorkerGroup._build_loops` 에서 읽음)와
리플레이 레인 순서의 승인/거절이 동일**(둘 다 승인)이고, 폐기된 정산-우선 순서는 같은 입력에서
거절이었음을 함께 단언한다(재도입 시 이 테스트가 깨진다). 실런의 실제 호출 순서는
`test_every_coordinate_including_settlement_runs_the_live_lane_order` 가 잠근다 — 스파이가 본
좌표 수 = `time_axis.ticks`(정산 좌표 포함 전량)이고 재정렬된 좌표 0개다.

**남는 위험(정직)**: 라이브의 순서 자체가 독립 루프라 **비결정적**이다. 리플레이는 라이브에서
가능한 순서 중 **하나**를 결정론적으로 고정할 뿐이며, "라이브가 반드시 이 순서로 돈다"는 주장은
아니다. 따라서 같은 순간의 정산×진입 상호작용은 라이브에서 리플레이와 다른 순서로 날 수 있다 —
이 축의 잔여 오차는 제거된 것이 아니라 **거울 쪽(덜 엄격한 쪽)으로 정렬**된 것이다.

### ⑧-3 `snapshot_gap_days` (S1)

기준을 manifest 종료일 → **이 런이 실제로 재생한 창의 끝**으로 바꿨다. 구판은 5년 데이터셋의
스모크 창(2021-12-22 종료)에서 실제 1,698일 시차를 **17일**로 표시했다(적격성을 수십 배 좋게
보이게 하는 방향). 테스트 `test_the_snapshot_gap_is_measured_against_the_replayed_window_end` 가
두 기준이 다른 답을 내는 최소 반례를 잠근다.

### ⑧-4 ≥3심볼 결정론 실증 (S1)

BTC+ETH+SOL **5년 데이터셋 3종**, 교집합 창, step 5m, warmup 6048, `max_ticks=120`,
runs_root = `%TEMP%\s04-3sym-determinism`(저장소 무오염). **데이터셋 나열 순서만 뒤집어** 2회 실행.

| 항목 | forward `(BTC, ETH, SOL)` | reverse `(SOL, ETH, BTC)` |
|---|---|---|
| `run_id` | `replay-3299410e65629074` | `replay-3299410e65629074` |
| `report.json` sha256 | `a58b49fc81352030e0cb4c13dff46bafcdafc9ddc7162398954294ea003d93f9` | **동일** |
| 창 | `2021-12-22T00:05:00Z ~ 09:55:00Z` | 동일 |
| `time_axis` | bars 119 · funding 1 · midnight 0 · planned 120 · **deadline 39** · ticks **159** | 동일 |
| funnel | cell_observations 18,126 · candidates 122 · scenarios 122 · risk 11(allowed 3 / denied 8) · **entry_fills 3 · closes 3** | 동일 |
| economics | realized −128.5709 · fees 56.1209 · net_r_sum −2.9720 · return −1.8469% · wins 0 / losses 3 | 동일 |
| 체결 원장 6행(진입 3 + 보호청산 3) | position_id·시각·가격·수량·net_pnl 전량 | **동일** |
| 벽시계 | 319.1s | 330.5s |

체결 시각 = `00:15:10` / `02:00:10` / `04:00:10`(BTC long · BTC short · ETH long) — 세 진입 모두
**쿨오프 종료 좌표**에서 났다. 즉 이 런은 후보·리스크 판정·체결이 실제로 일어나는 창이고,
심볼 3개가 한 계좌를 다투는 경로(risk_denied 8)가 함께 채점됐다.

> **1차 시도 정정(냉정)**: 첫 실행에서는 `run_id`·sha256 이 **달랐다**. 원인은 리플레이가 아니라
> **내가 런 도중 `driver.py` 의 미사용 import 를 지운 것**이다 — `runtime_source_digest` 는
> 호출 시점의 소스 바이트를 읽으므로 두 런의 소스 지문이 갈라졌다(그 외 필드는 전부 동일했다).
> 소스를 동결하고 재실행한 것이 위 표다. 결정론 결함이 아니었고, 그 사실을 지운 채 성공만
> 적지 않는다.
>
> Codex 의 판정도 확인됐다: "write 인터리브 → 자동증가 id → 비결정론" 가설은 **기각**이다.
> 정렬 키는 내용 해시(`scenario_id`)이고 읽기·arbiter 모두 명시 정렬이다. ⑦ 의 그 서술을 정정한다.

### ⑧-5 배치 `dataset_digest`

`dataset_digest` 는 **manifest digest 그대로** 복원했다(운영 파이프라인
`scripts/replay/run_batch_pipeline.ps1:190` 이 입력 manifest 와 대조해 다르면 throw ·
`scripts/ops/desk_data.py` 가 같은 키로 두 성적표의 데이터셋 동일성 판정). 유니버스 좌표는 새 키
`universe_digest` 가 싣는다. 데이터셋 여럿이면 대조할 단일 manifest 가 없으므로 `dataset_digest`
는 **빈 문자열**이고, 두 소비자 모두 빈 값을 건너뛴다. 테스트가 두 축을 함께 잠근다.

### ⑧-6 펀딩 좌표의 조용한 소실

`isinstance(stamp, int)` 필터 → transport 소유 파서 `_wire_int` 재사용(문자열·실수 표기 채택),
못 읽는 행은 `UniverseRefused` 로 **크게 실패**. 채택된 좌표 수는 리포트 `time_axis`
(`planned_funding`/`planned_midnight`)와 기동 로그가 함께 말한다 — "정산이 봉 경계와 겹쳐 0개"와
"파서가 한 행도 못 읽어 0개"가 더는 같은 성적표로 보이지 않는다.

### ⑧-7 스캔되지 않는 데이터셋

유니버스에 실렸지만 config 가 스캔하지 않는 심볼이 있으면 **런을 거절**한다. 그 데이터셋은
성적표에 한 줄도 남기지 않으면서 ①공통 시간축을 교집합으로 좁히고 ②유니버스 digest(=run
identity)를 바꾸며 ③exchangeInfo 스냅샷 선택의 후보가 되기 때문이다.

### ⑧-8 손상 스냅샷 · 문서 정정

- `_resolve_exchange_info` 의 파싱 실패 삼킴(`symbols=set()`) → `UniverseRefused`. 디스크 경로는
  로더(`dataset.parse_exchange_info_document`)가 먼저 거절하므로 이 가드는 **두 번째 겹**이고,
  테스트가 두 겹을 각각 잠근다.
- `test_models_approval.py` docstring 정정: 픽스처가 두 심볼을 넣는 클러스터는 **`btc-beta`**
  (픽스처 라벨)이고, 라이브는 `bootstrap._DEFAULT_CORRELATION_CLUSTER = "crypto-majors"` 로
  전 심볼을 단일 클러스터에 넣는다 — **형상이 같을 뿐 값은 픽스처 것**이라고 적었다.
- 위 ① 표의 좌표 서술 정정: "좌표 = 시각−1ms" 는 **관측 시각이 T−1ms 라는 뜻이 아니다.**
  좌표 T−1 의 실제 틱 시각은 `좌표+1ms` = **정확히 T** 이고, 그 틱의 transport 는 T 이하의 정산을
  노출한다 — 즉 **정산이 반영된 뒤**를 읽는다(lookahead 아님). 모듈 docstring 도 같은 말로 고쳤다.
- `_resolve_exchange_info` docstring 정정: "가장 이른 스냅샷 = 창에 가장 가깝다"는 **후보가 전부
  재생 창 뒤에 찍혔을 때만** 참이다. 규칙은 여전히 결정론적이지만 그 주장은 조건부라고 적었고,
  리포트는 등급이 아니라 실제 일수를 싣는다(⑧-3).
- **run identity 전면 무효화(재계산 비용)**: 이 슬라이스는 `runtime_source_digest`(소스 바이트)·
  `_run_id` 페이로드(유니버스 digest + exchange_info_source)·`REPORT_VERSION` 7 을 모두 바꿨다.
  따라서 **`data/replay/runs` 의 기존 런은 전부 캐시 미스**이고 배치는 재실행한다. 판 6 이하 행은
  단일 심볼 채점일 뿐 아니라 **결정 시각 자체가 다르므로**(쿨오프 off·봉 축만) 같은 잣대로
  비교하지 않는다.

### ⑧-9 이벤트(정산)축 A/B — **같은 시작·종료 시각으로 재실행** (⑤ 교체)

구 A/B 는 양쪽에 같은 `max_ticks` 를 걸어 창 끝이 달라졌다(절단 효과와 정산 좌표 효과가 섞여
귀속 불가). 재실행은 control 의 마지막 좌표를 기준으로 treatment 의 좌표 수를 맞춰 **창을 동일**
하게 만든다. control = `ReplayUniverse.event_boundaries` 를 빈 축으로 대체(정산축 off), treatment =
현재 코드. **마감축(쿨오프·TTL)은 양쪽 다 켜져 있으므로 남는 차이는 정산 좌표뿐이다.**

| 케이스 | 창(양쪽 동일) | control ticks | treatment ticks | funnel 차이(전량) | economics |
|---|---|---:|---:|---|---|
| `ETHUSDT_2026-08-25_2026-08-31`, warmup 0, 봉 300 | `08-25T00:05Z ~ 08-26T01:00Z` | 300 (bars 300 · deadline 0) | 301 (bars 300 · funding 3 · midnight 1 → planned 301 · deadline 0) | `ticks +1` · `scan_cell_observations 11,400→11,438` · `scan_abstains 900→904` · `scan_defers 10,500→10,534` | **완전 동일**(양쪽 후보 0·체결 0) |
| `ETHUSDT_2026-08-02_2026-08-31`, warmup 6048, 봉 300 | `08-23T00:05Z ~ 08-24T01:00Z` | 380 (bars 300 · **deadline 80**) | 382 (bars 300 · funding 3 · midnight 1 → planned 302 · deadline 80) | `ticks +2` · `scan_cell_observations 14,440→14,516` · `scan_abstains 13,630→13,701` · `scan_defers 773→778` | **완전 동일**(closes 2 · net_r_sum −2.0044 · realized −96.0892 · fees 17.1189 · return −1.1244%) |

**귀속 판정**: 차이는 **추가된 정산 틱 자신의 관측치뿐**이다(틱당 셀 38개 × 추가 틱 수 = case1 +38,
case2 +76 — 정확히 일치). 구 A/B 가 보고했던 `scan_rejects 12→10` 은 **사라졌다**(양쪽 14) —
그것은 정산 좌표가 아니라 **`max_ticks` 절단으로 창이 달라진 효과**였음이 이 재실행으로 분리됐다.
경제 결과는 두 케이스 모두 완전 동일하다.

**한계(냉정)**: 두 창 모두 정산 좌표가 열린 포지션과 겹치지 않았다(case1 은 후보 0, case2 의
정산 시각에는 포지션이 없었다). 따라서 이 A/B 가 보인 것은 "정산 좌표가 관측을 더할 뿐 판정을
바꾸지 않았다"이지 "정산 좌표는 경제적으로 영향이 없다"가 아니다 — 정산이 포지션과 겹치는 창의
측정은 아직 없다. `funding_pnl` 은 3심볼 런에서도 0.0 이었다(창 10시간, 정산 좌표 1개, 포지션
보유 구간과 미교차).

### ⑧-10 배치 판 9 의 데스크 라벨 (S16-e 소관 — 실측 확인)

`scripts/**` 는 다른 작업자 소유라 무접촉이다. 확인 결과 **이미 교정돼 있다**:
`scripts/ops/desk_data.py:6772` `_CURRENT_BATCH_VERSION = 9`, 축 라벨(같은 파일 :7959)도
`"판 8 이하 = 단일 데이터셋·유니버스 축 이전; 판 6 이하 = 매뉴얼-only 채점"` 으로 분리돼 있다 —
"판 8 행 = 매뉴얼-only" 거짓 라벨은 남아 있지 않다. 추가 조치 불요.

### ⑧-검증 (실행 출력 그대로)

지정 묶음(검수 지시의 명령 그대로):

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider \
  tests/auto_trade/replay tests/auto_trade/entry tests/auto_trade/app/test_opportunity_gate.py \
  tests/auto_trade/app/test_ticks_clock_seam.py tests/auto_trade/app/test_bootstrap_runtime.py \
  tests/auto_trade/risk/test_portfolio_reducer.py tests/auto_trade/infra/test_effect_store.py
→ 469 passed in 113.54s (0:01:53)
```

전체:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
→ 6644 passed, 1 skipped in 353.66s (0:05:53)
```

안전 불변식:

```
& .\.venv-win\Scripts\python.exe -B scripts/diagnostics/safety_invariant_check.py \
  --paths 00_auto_trade/src/auto_trade --skip-env-keys
→ safety invariant check: PASS
```

### ⑧-잔여 위험 (이 검수 반영 뒤 새로 생긴 것)

- **결정 빈도가 늘었다** — 3심볼 120 계획 좌표 런이 실제로는 **159 틱**(마감 좌표 +39, +32.5%),
  A/B case2 는 300 → 380(+26.7%). 마감 좌표는 라이브의 5s watch/entry cadence 를 흉내 낸 것이라
  fidelity 는 올라갔지만 **벽시계 비용도 그만큼 올랐다**(S06 가속의 입력값이 바뀐다).
  3심볼 159틱 = 319.1s → **2.01 s/틱**. 단일 심볼 대비 배수는 여전히 **동일 조건 미측정**이다.
- **정산×포지션 교차 창 미측정** — ⑧-9 한계 그대로. 정산이 열린 포지션과 겹치는 창은 아직
  관측되지 않았다(순서 민감도는 단위 테스트로만 증명됨).
- **같은 순간의 레인 순서는 라이브에서 비결정적** — ⑧-2. 리플레이는 라이브에서 **가능한** 순서
  하나(`entry→manage`)를 결정론적으로 고정한다. 라이브가 반대 순서로 도는 순간의 판정 차이는
  제거된 것이 아니라 남아 있고, 리플레이는 그중 **덜 엄격한 쪽**(거울)으로 정렬돼 있다.
- **마감축의 상한** — 좌표는 살아있는 상태의 만료 시각에서만 나오고 창 밖으로 넘지 않지만,
  시나리오가 많은 창에서는 그 수가 시나리오 수에 비례한다. 상한을 코드로 걸지 않았다(조용한
  절단이 더 나쁘다) — 대신 리포트가 그 수를 싣는다.


## §9 Codex astra R3 확인 검수 (커밋 `923bebda` 격리 워크트리, read-only) — sign

> 대표님, 단일 레인 순서와 이벤트·마감축 유지, 잔여 오차의 정직한 기재를 확인했습니다(`P/replay/driver.py:641,873,882`; `pipeline/results/session_20260908_s04_multi_symbol_replay.md:274`).
> 승인 동등성 테스트는 통과했습니다. 실런 스파이는 읽기 전용 환경의 임시 디렉터리 생성 불가로 실행하지 못했습니다: **1 passed, 1 setup error**(`tests/auto_trade/replay/test_driver.py:1199,1327`).
> 라이브 등록은 kill→exit_review이며 기본 주기는 entry/manage 5초·kill 10초입니다. kill 선관측도 가능하지만, “가능한 순서 하나 고정” 계약상 신규 S1 이상은 발견하지 못했습니다(`P/app/worker_group.py:225,264`; `P/app/types.py:51`; `P/app/supervisor.py:155`).
> PM-B S04 R3: sign
> END_OF_PMB_S04_R3

lead 주: 실런 스파이 테스트 1건은 Codex 샌드박스의 임시 디렉터리 생성 불가로 setup error(코드 결함 아님) — lead 워크트리 전체 회귀에서 별도 확인.
