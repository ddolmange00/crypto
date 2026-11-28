<!-- 독자: 정민님·다음 세션 · 매체: 세션 결과 · 톤: 담백·격식 · 종결: 개조식 -->
# 세션 2026-10-25 — 연구 바탕 데이터·계산 정비

> 지시(정민님, 10-25): "엔진은 전략 연구 끝나면 그때 하고, 지금은 그 바탕이 되는 거 전부 작업하자 … 연구할 때 사용되는 모든 데이터들이 완벽하게 수집되고 계산되어야 해. 저장될 거는 저장하고 실시간 호출할 거는 호출하고."
> 범위: 수집·계산·연구 도구만. 엔진·봇·데스크 화면 변경 없음. 커밋 없음(작업 트리 반영만).

## 1. 결과 요약
- 수집이 멈춰 있던 원천 3개를 복구했다(맥락 갱신 0회, 10월 펀딩 없음, DVOL 오늘 0시에서 끊김). 상태판으로는 필수 원천 44개 중 이상 0개(04:07 실측).
- 연구 계산 결함 5개를 고쳤다(DVOL 1시간 선행, 핵심 종목 거래량·OI 1e8배 축소, 실현 손익만 보는 낙폭, 블록 부트스트랩 동시 포지션, D-34 잠금 구간 미차단).
- 실패해도 rc 0으로 끝나던 경로 2개가 이제 실패로 남는다(데스크 피드, 맥락 갱신).
- 저장 공간: Drive 사본을 확인한 옛 판본 63.6GB를 지웠다. C: 여유 131GB → 188GB.

## 2. 변경

| 분야 | 무엇 | 파일 |
|---|---|---|
| 수집 | 맥락 갱신 시각 :41 → :44(:41 봇 keepalive와 같은 tick이라 항상 건너뜀) | `control/registry/jobs.json`(백업 = 세션 scratchpad) |
| 문서 | 파이프라인 지도의 펀딩·레이크 상태 문구를 복구 후 상태로 갱신 | `docs/architecture/trading_pipeline_diagram.html` |
| 수집 | 이번 달 펀딩을 공개 REST로 레이크 `funding_1m`에 채운다(월 파일 발행 전 구간). 아카이브 행과 ms·e8까지 동일 확인. 맥락 갱신 1b 단계로 자동화 | `crypto_etl/funding_rest.py`(신규) · `sources/binance_public.py`(허용 경로 2개) · `crypto_context_refresh.py` |
| 수집 | DVOL 갱신 끝 = 마지막 마감 1시간봉(형성 중 봉 제외) | `options_cli.py` · `crypto_context_refresh.py` |
| 수집 | TERDIEN 피드 실패 원인 sklearn 미설치 → `uv add scikit-learn==1.9.1` | `python/pyproject.toml` · `uv.lock` |
| 감시 | 데이터 신선도 상태판: 원천 자신의 자료 시각으로 OK/지연/정지, 커맨더 job 연속 건너뜀 | `scripts/ops/crypto_data_health.py`(신규) → `deskfeed/data_health.json` |
| 감시 | 데스크 피드·맥락 갱신이 부속 실패를 rc 1로 반환 | `crypto_desk_feed.py` · `crypto_context_refresh.py` |
| 계산 | DVOL 선행 1시간: `at_us`=봉 시작 → 종가는 +1h에 알려짐. 공용 `dvol_series` 로 연구 7곳 + 브리프 | `feature_scan.py` 외 6 · `crypto_research/brief.py` |
| 계산 | **거래량·OI 단위**: 핵심 레이크 `volume_e8`·`taker_buy_volume_e8`·`quote_volume_e8`·`sum_open_interest_e8` = Decimal(실제 값), 연구용 알트 레이크 = Int64 ×1e8. 일괄 `/1e8` 때문에 핵심 종목만 1e8배 작았다 → `E.real_sql`/`E.real_expr`로 13곳 수정 | `edge_scan.py` 외 연구 12 · `crypto_signal_marks.py` · `crypto_backtest.py` |
| 계산 | 평가기 `sim_book`: 1분봉 시가평가 낙폭 + 용량 상한(직전 20일 ADV 0.1%, 시작 10,000 USDT) + 종목당 1포지션, `frontier_book`(시가평가 낙폭으로 k 선택, 2026 창 미사용). `sim_rows`는 옛 결과 재현용으로 유지 | `portfolio_eval.py` |
| 계산 | 블록 부트스트랩: 뽑은 블록을 j번째 자리 시각으로 옮겨 이어 붙임(복사본 2곳 모두) | `portfolio_eval.py` · `minimax_smr.py` |
| 잠금 | D-34 코드 차단: B08·VALIDATION 구간 평가 금지, FINAL_LOCK 읽기 금지(`HoldoutViolation`) | `edge_scan.py` |
| 운영 | `ctl` 기본 backend arm-a → native | `crypto_ctl.py` · `tests/test_crypto_ctl_lock.py` |

## 3. 실행한 검증
- `python/tests/test_crypto_research_brief.py` 17 통과 · 공개 엔드포인트 가드 테스트 통과 · ctl 테스트 57 통과 1 건너뜀(앞 단계).
- 단위 수정 뒤 데스크 신호 표식을 다시 생성해 비교: 5종목 표식 수·내용 전후 동일(109/100/113/100/110). 연구 특성(VWAP·CVD·거래량 배수·OI 변화율)은 전부 비율이라 TERDIEN 입력은 이 수정으로 바뀌지 않는다. 다만 신호 표식의 OI는 레이크 값과 데스크 실시간 값을 이어 붙이므로, 수정 전에는 이음매에서 1e8배 단절이 있었다.
- 단위 변환: BTC 1분 거래량 60.5 BTC, ADA 49,003 ADA(같은 단위), OI BTC 93,266 BTC · ADA 3.36억 ADA, 펀딩 Int64 그대로.
- 평가기 합성 검사 5종 통과(추가 규칙을 끄면 `sim_rows`와 같음 · 시가평가 낙폭 ≥ 실현 낙폭 · 손계산 10% 눌림 → 낙폭 5% · 용량 상한 · 종목 중복 건너뜀).
- 실데이터(기록 행 2,843건, 2023-02-01~2025-03-26): `sim_rows == combo_lab.sim_capped` 유지.

| k | 기존 계산 | 종목당 1포지션 + 용량 + 시가평가 |
|---:|---|---|
| 0.6 | +1,993% · 낙폭 23.3% | +188% · 시가평가 낙폭 20.0% |
| 1.0 | +7,429% · 36.3% | +401% · 31.7% |
| 1.4 | +16,328% · 47.8% | +687% · 42.1% |
| frontier_book | — | k 1.6 · +853% · 시가평가 낙폭 46.8% |

  - 기존 행에서는 시가평가 낙폭이 실현 낙폭과 거의 같다. 연구 청산이 손절선에서 나므로 연쇄 손절 직전의 미실현 합이 실현 저점과 비슷해서다. 시가평가 경로가 실제로 작동하는지는 종목당 1포지션 열(19.6% → 20.0%)과 손계산 사례(5%)로 확인했다.
  - 893건이 같은 종목 중복으로 빠진다. 시작 10,000 USDT 기준으로는 용량 상한에 걸린 거래가 0%다.
  - 해석: 기록의 대부분이 같은 종목 동시 중복에서 나왔다. 이 표는 평가기 확인용이고 연구 결론이 아니다.
- 상태판: 필수 원천 44개 중 이상 0개. 맥락 갱신 job은 다음 :44 실행 전까지 '건너뜀 12'로 보인다(수동 실행으로 자료는 최신).
- `safety_invariant_check` PASS(변경한 ops·연구 파일).

## 4. 남은 문제·연구 단계로 넘기는 것
- **연구 창 결정 필요**: D-34 차단으로 zone_v2 GAP 창(2025-04-01~2026-05-15)이 막힌다. 잠금 변경은 정민님 결정이다. 허용 창 = 2022-08-01~2025-03-27 · 2026-05-15 이후.
- **재생성 필요**: TERDIEN 모델(`terdien_model.json`)과 A안 특성은 DVOL 선행 상태에서 학습됐다 → 연구 단계 첫 작업(R1).
- **OI·거래량 절댓값을 쓴 과거 결과**: 비율·z·변화율만 쓴 곳은 영향이 없다. 핵심 종목과 알트를 같은 절댓값 축에서 섞은 결과는 다시 봐야 한다(전수 판정은 하지 않음).
- 연구 스크립트들의 기본 평가기는 아직 `sim_rows`다. 새 연구는 `sim_book`/`frontier_book`을 쓴다(R3 기본 조건).
- 뉴스 분류: Ollaya(:11435)가 꺼져 있어 뉴스 60건이 전부 미분류다. 뉴스는 표시 전용(D-41)이라 연구 데이터가 아니다. 상주 기동은 승인 사항이라 손대지 않았다.
- 엔진 단계로 미룬 것: Tape 은퇴, `oi_aggregate` JSON → parquet(엔진 리더 영향). `trades_1m` 갱신기 없음(연구는 kline taker_buy로 CVD를 만들어 쓰지 않음).
- orca 제어 코드 소관이라 그대로 둔 것: `runs.jsonl` 회전, backtest-runner 매분 실행.
