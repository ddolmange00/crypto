# Session 2026-09-16 — LAB R6 Adversarial Validation (read-only, no fixes)

> 역할: R6 (전략 개발·파라미터 최적화 금지). 타 LAB 결과물을 독립 공격·검증만 수행,
> FAIL reason + 최소 재현만 기록. 전략 수정·재튜닝 없음.
> 승인 범위: `feature/lab-r6-validation` 격리 브랜치, LAB 3종 read-only,
> HOLDOUT unlock·Production/C-E1 수정·실거래/API 금지. 커밋 없음(대표님 OK 대기).

## 1. 기준점·격리·무접촉 증적

- 시작 시 트리: `feature/lab-r3-execution` + untracked `research/`(타 연구원 결과 → read-only 취급).
- R6 브랜치 `feature/lab-r6-validation` 생성 후 검증 수행.
- 검증 중 병렬 R2 레인이 동일 트리에 `2144d129` (Kraken ingest) 커밋 + 브랜치 전환 발생.
  R6 대응: 작업트리 건드리지 않고 `git branch -f feature/lab-r6-validation HEAD`로
  동일 커밋에 브랜치만 이동(checkout no-op). 엔진 파일 동일성·HOLDOUT 미소비 재확인.
- 종료 상태: `git diff --stat` = tracked 변경 0. HOLDOUT `final_manifest.json`/`holdout.lock`
  모두 부재(미소비 유지). `run_final.py`·`run_alpha.py` 미실행(ledger.json 무수정).
  프로브 스크립트는 `C:/pt/r6probe/`에만 작성(레포 루트 오염 0). 네트워크·봇 기동 없음.

## 2. 실행한 테스트와 결과 (해당 테스트 1회씩)

- `pytest research/lab/strategy_campaign_bt/tests` — **45 passed** (1.83s, `--basetemp=C:/pt/r6a`)
- `pytest research/lab/r3_execution/tests research/lab/r4_portfolio/tests` — **33 passed** (0.37s, `--basetemp=C:/pt/r6b`)
- 내용: parity golden+tripwire, holdout lock 단일사용/드리프트, oracle 정적 격리,
  결정성, synthetic 증거 금지, Kraken integrity 14 gates — 전부 green.
- 가드는 통과하지만 아래 스크리닝 경제값에는 active FAIL이 있다(가드 범위 밖).

## 3. 검증 결론 (12항목)

| # | 항목 | 판정 | 한 줄 |
|---|---|---|---|
| 1 | lookahead/leakage | **FAIL (active)** | F1: 신호봉 종가 진입 + 같은 봉 pre-closeレンジ로 당일 청산 |
| 2 | selection bias | **FAIL (process)** | 후보 설계↔oracle 순위 선후관계 in-band unverifiable + LEDGER 구 harness 수치 잔존 |
| 3 | insufficient sample | **FAIL (active)** | TV 자산별 n=3~31, 단일 34일 창 |
| 4 | winner concentration | **FAIL (active)** | A3/BTC 1건이 EV의 68%, pooled oracle 98.08% BTC |
| 5 | regime dependence | **FAIL (active)** | 단일 구간 + regime proxy와 엔진 부호 반전 |
| 6 | parameter instability | **FAIL (active)** | A2/SOL LOO 부호 반전, 하드코딩 상수 민감도 0 |
| 7 | fee/slippage sensitivity | **FAIL (active, 확인)** | 왕복 14bps에 2x-cost 전멸 + funding 0 사각 |
| 8 | timestamp/index bugs | LATENT | 달력은 정렬 실측, loader 검사가 첫/끝+길이만 |
| 9 | resampling leakage | LATENT | 미정렬 입력 시 OHLC 오기입 + 빈 버킷 소실 (도달 경로 없음) |
| 10 | cross-asset contamination | **FAIL (active, pooling)** | 58,000x 명목 격차 합산 랭킹 (자산별 스크리닝 자체는 정렬) |
| 11 | portfolio accounting | PASS + WEAK 2건 | identity 강제됨; R4 realized-only 커브 + skip 기회비용 불가시 |
| 12 | unrealistic execution | **FAIL (active)** | 종가 taker 체결·qty=1·마진/청산 없음·임의 쿨다운 (R3 프로파일은 스크리닝 엔진 미배선) |

## 4. FAIL 상세 + 최소 재현 (고치지 않음)

### F1. Same-bar entry→exit lookahead — `experiments/baseline.py:90-109,161-220`
신호(`bar_idx=i`, 종가 생성)를 같은 봉 종가에 진입시킨 뒤, 같은 iteration에서
같은 봉의 high/low로 stop/target/invalidate를 판정한다. 진입 전 발생한 봉중
레인지를 진입 후 미래인 것처럼 사용한다. `experiments/portfolio.py:119-172` 동일 패턴.
```python
bars = [flat 100.0]*70 + [Bar(70, open=100, high=100.5, low=90, close=100)] + [flat]*9
sig = [EntrySignal(70, 70, "LONG", 100.0, "R6-PROBE")]
r = run(bars, sig, LabConfig(), "E0", "BOTH")
# 실측: entry_time=70 exit_time=70 reason=STOP (low 90은 close 100 이전 발생)
assert r.campaigns[0].layers[0].entry_time == r.campaigns[0].layers[0].exit_time == 70
```

### F2. 희소 rho 게이트 vacuity — `alpha/validate.py:25-45,86-94`
2317 길이 0-충전 계열에 3~6개 0-아닌 값 → `rho≈+0.0001~0.0006`, `|rho|<0.4` 항상 통과.
독립성이 아니라 희소성을 잰다. 실측(A2/SOL TV): seg_n=2317, trades=6, nz=6, rho=+0.0001 → PASS.
`pearson` 분모 0 → 0.0 반환(`validate.py:43-44`)이라 attach 실패 시에도 통과한다(현재 attach는 6/6 정상 — 경로는 latent).

### F3. 표본·집중·풀링 — `ledger.json`(frozen REAL 3311봉) + `alpha/oracle.py:146-160`
- TV: A2/ETH n=3, A3/BTC n=4, A2/SOL n=6, A1 n=27~31. HOLDOUT 미사용(정상)이라 유효 n은 TV가 전부.
- A3/BTC EV +3610.45 중 최대 1건 +2444.04 (68%). A2/SOL EV +0.09, LOO [−1.67,+1.69] 부호 반전.
- pooled base_ev 중 BTC 98.08% (BTC +35888.33 / ETH +672.32 / SOL +28.34 / XRP +0.10).
  원인: `qty=1.0` 고정 → 명목 BTC 75,894 vs XRP 1.30 (58,000x). `_pool_reports` 무정규화 합산.
- `O_side`는 ex-post 유리 side만 남기고 패자는 제거(trade set 변경), `O_size`는 사후 부호로
  사이징 → uplift끼리 비교 불가한 upper bound들의 나열. pooled map 1위 sizing이 후보 근거로 읽히면 안 된다.

### F4. Regime proxy≠엔진 — `alpha/validate.py:97-116`
A1/BTC TV: proxy 합계 +5549.60 (H=20 종가간, 비용·청산·무효화 없음) vs 엔진 EV −6421.55 (부호 반전).
proxy 신호 n=188 vs 엔진 체결 n=27 (단일 active + 쿨다운 50 필터). 국면 의존 분석이 proxy에
걸려 있으면 거래 불가 결론이다. frozen 창 34.48일 단일 구간(`manifest.json`:
1786554000000→1789533000000, gaps 0 — 달력 자체는 4자산 완전 일치 실측).

### F5. 비용 — `config.py:8-11`, `execution/costs.py`
스크리닝 왕복 14bps(편도 fee 5 + slip 2). ledger `cost2x`가 사실상 전멸(A1/BTC −8345 등).
`funding_per_bar=0.0` → 34일 보유 캐리 사각(보유 며칠짜리 청산이 funding 0으로 평가).
R3 `execution_profiles.py` optimistic(VIP1+BNB+20% rebate+funding 0+fill 1.0)은 best-case
stacking이며 spread/slip/latency/impact는 `# unverified initial` — 스크리닝 엔진에는 미배선이라
스크리닝 EV는 realism-gross다.

### F6. 문서 provenance — `alpha/LEDGER.md:65-75` vs `alpha/ledger.json`
LEDGER.md Outcomes 표(bars=2000/seed=7/H=20: A1 +9.37 n=18 …)는 구 harness 수치인데
같은 파일이 "SUPERSEDED, ledger.json이 real-data screening"이라 선언한다.
현 ledger.json(frozen REAL)의 후보별 verdict 행이 없다(A3/BTC +3610 n=4 같은 tiny-n
양수가 verdict 없이 방치). 후보 설계가 oracle pooled 순위(§4 ceiling) 이후인지 in-band로
검증 불가(untracked, 설계시점 freeze 없음 — HOLDOUT manifest는 freeze-시점만 커버하고 미소비).
→ PASS 주장 없음은 유지되나, FAIL verdict의 현행 데이터 근거가 비어 있다.

### LATENT 3건 (현 트리거 없음, 계약 미비)
- L1 `data/real_data.py:61-68`: `load_all`이 첫/끝 ts+길이만 검사(중간 ts 불일치 통과 가능).
  현 frozen은 전 벡터 일치 실측(P1)이라 미발동.
- L2 `data/kraken_resample.py:64-88`: `members[0].open`/`members[-1].close`가 입력 순서 의존.
  재현: 단일 3m UTC 버킷에 [b2,b0,b1] 입력 → open=102 (정답 100). 빈 버킷 skip → gap 소실·후단
  positional idx 이동. 현 inventory 스트림은 정렬 입력이라 미발동.
- L3 `data/kraken_mtf.py:40-48`: close-gated 경계 정확(`close_ts<=decision_ts`, P8 실측).
  단 `decision_ts` 규약(봉 open vs close 기준)이 미정의이고 소비자 배선 0(테스트만 사용) —
  1m/15m/4h triplet(`:57-63`)의 1/15/240 고정은 단일-15m 스크리닝과 무관한 하드코딩.

### WEAK 3건 (회계·테스트 위생, 전략 아님)
- W1 R4 `baseline.py:61,66-67`: 커브 = cash+realized, MTM 레그 없음 + admitted-only 통계라
  skip된 질량의 기회비용 불가시. `report.py` note는 screening-only 선언(위생은 양호).
- W2 R3 `attribution.py:118-120`: fee = 진입 명목×2 (청산 명목 드리프트, ±5%급 근사).
  slip/latency/spread/impact 분리 계산이라 이중 차감은 없음(확인됨).
- W3 R4 `tests/test_r4_portfolio.py:29`: `assert ... or True` 항등식(죽은 assertion).

## 5. 공격 실패 항목 ( backyard — 증거와 함께 기각)
- pivot lookahead: `detect_pivots` 전구간 계산 후 `visible_pivots` 게이트를 모든 소비자가
  경유(`baseline.py:72,132`, `candidates.py:69`, `pb01.py:34`) + `validation/lookahead.py` 감사 → 침투 없음.
- oracle→신호 유입: `test_oracle_static_isolation` green + oracle 함수 `diagnostic_only` assert → 격리 유효.
- HOLDOUT 선행 소비: manifest/lock 부재 + `run.py`/`run_alpha.py`/`pipeline.py`에 HOLDOUT 명칭 없음
  (`test_screening_paths_never_name_holdout` green) → tail ~994봉 미접촉 유지.
- Kraken↔store stitching: `assert_no_stitch` + overlap 비교만(세션 `session_20260916_kraken_ingest.md` §5와 일치).
- frozen改ざん: 4자산 sha_ok + 행수 3311 + gap 0 + dataset_id 일치(P1 실측).

## 6. 남은 위험·인계
1. F1 수정 시 파급: 진입을 다음 봉 open/tick으로 옮기면 신호·슬리피지·cooldown·parity golden
   (`data/c1_golden.json`) 전부 재생성 대상 — R6는 손대지 않음. C-E1 freeze 절차生效 후 별도 승인 필요.
2. 현 ledger.json의 후보 verdict 부재: 다음 LAB이 frozen-REAL 기준으로 PASS/FAIL 행을 채우기 전에는
   어떤 후보도 인용 금지(특히 A3/BTC +3610 n=4, A4/BTC +2912 — 진단용).
3. pooled oracle map의 BTC 98% 지배: map을 전략 우선순위 근거로 사용 금지(정규화 없는 합산).
4. 동일 트리 병렬 레인(R2 Kraken) 가동 중 — R6 파일은 `pipeline/results/session_20260916_lab_r6_validation.md`
   1건만 추가했고 tracked 수정 0. 전체 회귀(⑦)는 대표님 OK 단계에서 1회로 이월.
