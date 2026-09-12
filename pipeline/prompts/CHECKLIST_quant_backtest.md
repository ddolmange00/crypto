# Quant / Backtest Methodology Checklist (CRYPTO_PROJECT)

> Methodology-hygiene companion to `backtester.md`. It does **not** replace the
> project's pass thresholds (PF/WR/MDD/Sharpe) — it guards the *validity* of any
> number before it is trusted.
>
> Sources: standard quant practice cross-checked against the `wshobson/agents`
> `quantitative-trading` skill (`backtesting-frameworks`, `risk-metrics-calculation`)
> — **read as reference, not installed** (2026-06-08 review; see AGENTS.md
> §External Skill / Plugin / MCP Vetting Gate). Integrated with project doctrine.

## 0. Project doctrine first (these override generic quant advice)

- **Backtest validity = swing / higher-TF only.** Low-TF (scalp/1m–5m) backtest
  metrics are invalid here → do not promote from them; testnet/paper observation
  is the validation path. (memory: backtest-vs-testnet separation, IMP-352.)
- **Performance SSOT = net R via the position reconstructor**, not close-row
  hand-join gross R (gross +3.44 flipped to net −0.34 once). Always report
  fee/slippage-aware `net_r`. (memory: cohort stats use reconstructor.)
- **Simulator must stay zero-lookahead** (`engine/infra/backtest/simulator.py`).

## 0.5 백테스트는 유죄 추정 — 4단 통과 전 후보 아님 (2026-09-13)

> 근거 = aibrain `domains/invest/stocks/README.md` §백테스트 과최적화 함정(다중검정 문헌
> Bailey·López de Prado deflated Sharpe 계열과 정합). 아래 §1~§5 는 *개별 위생*이고,
> 이 절은 그 위생을 통과한 결과를 **믿어도 되는지**의 순서다. 기본값 = 유죄(과최적화).

- [ ] **①공통 요인 제거 후 잔차만 본다.** 다심볼 포트폴리오라도 실제로는 *하나의 상관 베팅*일 수
      있다. 크립토는 BTC 베타가 지배적이므로 심볼 수 = 독립 베팅 수가 아니다. 시장 공통 요인
      (BTC 수익률·전체 레짐)을 회귀로 빼고 **잔차 성과**가 남는지 본다. 남지 않으면 그 전략의
      엣지는 "롱 BTC"이다.
- [ ] **②OOS + 실비용 + 다중검정 보정 + 레짐 스트레스를 *전부* 통과해야 후보.** 넷 중 하나라도
      미실시면 결과는 `uncertain`이지 "통과"가 아니다(§2·§3·§4 가 각 항목의 실행 방법).
- [ ] **③탐색 횟수를 기록하고 보정한다.** 무작위 전략 1만 개를 돌리면 순수 노이즈도 인상적
      Sharpe 를 낸다 — **시도 횟수가 많을수록 우연한 승자가 나온다.** 파라미터 조합·전략 변형·
      심볼/기간 조합의 **누적 시행 횟수 N 을 산출물에 명시**하고, 유의성을 N 으로 deflate 한다
      (§2 홀드아웃 터치 카운트와 같은 축의 *탐색 전체* 판). N 미기록 = 통계 주장 무효.
- [ ] **④생존 가능한 사이즈.** 통과한 후보도 처음엔 **작게** 간다. 사이즈 판정은 별도 축이며
      (strategy-reviewer §9 risk-of-ruin), "백테 성과가 좋으니 크게"는 금지.

요약: **가장 높은 Sharpe 를 고르는 게 아니라, 모든 반증 시도에서 살아남은 것을 고른다.**

## 1. Bias prevention (must verify before trusting a result)

- [ ] **Look-ahead / lookahead bias** — only point-in-time data; no future bar,
      no future indicator value, no future close used in the same-bar decision.
- [ ] **Survivorship bias** — include delisted/expired symbols where relevant;
      don't test only on currently-listed survivors.
- [ ] **Data-snooping / selection bias** — pre-register the hypothesis; don't
      cherry-pick the preset/symbol/period that happened to win.
- [ ] **Repainting indicators** — confirm no indicator (VWAP, ZigZag, pivots,
      Supertrend) silently uses future bars.

## 2. Train / validate / test discipline

- [ ] Three distinct periods: **Training** (build), **Validation** (pick params,
      no peeking at test), **Test** (final, untouched).
- [ ] Always reserve out-of-sample data; never optimize on full history.
- [ ] **Walk-forward analysis** (rolling train→test windows advancing in time)
      preferred over a single static split for any tuned parameter.
- [ ] **Holdout reuse budget (pipeline-level p-hacking)** — the test/holdout set
      is a consumable, not reusable. Track how many times a strategy has been
      adjusted → re-evaluated on the *same* holdout this cycle. Each look burns
      it: after N adjust→re-test loops one variant passes by luck and "test
      passed" becomes false comfort — §1 data-snooping guards a single run, this
      guards the *iteration loop*. Keep a touch-count per holdout segment; when
      the budget is spent, rotate to a fresh untouched segment (or nested
      walk-forward), and treat a pass on an over-touched holdout as `uncertain`,
      not confirmed.
- [ ] **홀드아웃 3요소 (평가 설계 — 2026-09-13)** — 홀드아웃을 "과거 구간 일부"로만 두면
      위 터치 예산을 지켜도 여전히 새는다. 설계 벤치 = Jane Street Kaggle "Real-Time Market
      Data Forecasting"(aibrain `domains/invest/stocks/README.md` §평가 설계 벤치). 3요소를
      **전부** 갖춘 홀드아웃만 "전방 검증"으로 인정한다:
      - **①제출 동결 후 전방 채점** — 파라미터·코드를 동결한 시점 이후에 *생성된* 데이터로만
        채점한다(동결 시점에 존재하지 않던 데이터). 과거 구간 분할은 아무리 untouched 여도
        "이미 존재하던 데이터"이므로 이 요건을 충족하지 못한다. 이 프로젝트에서 실행 가능한
        형태 = **동결 해시(코드·arsenal digest) + 그 이후 paper-shadow 관측 구간 채점.**
      - **②미지 자산 포함** — 채점 구간에 튜닝 때 보지 않은 심볼을 넣는다. 현 유니버스
        (BTC/ETH/SOL/XRP/BNB 5심볼)에서 5개 전부로 튜닝했다면 미지 자산이 0이므로, 유니버스
        일부를 튜닝에서 **의도적으로 제외**해 두지 않으면 이 요건은 충족 불가 — 충족 못 하면
        "미충족"으로 적고 통과로 세지 않는다.
      - **③0 기준선** — 점수 함수는 "아무것도 예측/진입하지 않으면 0, 나쁘면 음수"여야 한다.
        승률·PF 처럼 *거래한 것만* 모수로 잡는 지표는 이 성질이 없다(거래를 고르면 올라간다).
        관망을 0 으로 놓는 기준선 위에서만 "이 전략이 없는 것보다 낫다"가 판정된다.

## 3. Cost & execution realism

- [ ] Transaction **fees** modeled with realistic taker/maker rates.
- [ ] **Slippage** and market impact included (esp. thin-liquidity / KST 02–06).
- [ ] **Funding cost** treatment explicit in net-R for perp holds.
- [ ] Fills respect symbol precision / tick / step / minQty / minNotional.

## 4. Overfitting & robustness

- [ ] **Limit parameters** — fewer knobs = less curve-fit. Justify each.
- [ ] **Parameter stability** — result holds across nearby param values and
      across sub-periods (not a single fragile peak).
- [ ] **Monte Carlo / trade-shuffle** to bound outcome uncertainty.
- [ ] **Sample size** — total trades ≥ 30 for any statistical claim; below that,
      report numbers as `BASELINE_ESTABLISHED`, not pass/fail.

## 5. Risk metrics (compute correctly)

- [ ] Use **multiple** metrics — no single measure suffices.
- [ ] Sharpe / Sortino: consistent return frequency + annualization + stated
      risk-free assumption; Sortino uses downside deviation.
- [ ] Max Drawdown (peak-to-trough) + Calmar (return/MDD).
- [ ] VaR / CVaR (expected shortfall) for tail risk.
- [ ] **Do not assume normality** — crypto returns are fat-tailed; lookback long
      enough to span regime changes.

## 6. Before promotion (gate)

- [ ] Independent quant review via **`/deep-review` + `/indie-review`** (look-ahead, formula,
      fee/slippage, over-fit — review_stack.md) — Claude/backtester is breadth, not the verifier.
- [ ] Any threshold/leverage/TP-SL/universe change stays review-only until its
      sample floor + Phase 4/5 gates pass (AGENTS.md Candidate Evaluation).
- [ ] **모델-독립 감사 게이트 ×2 — 계획 1회 + 코드 1회 (2026-09-13)**
      전략 연구의 표준 순서는 **Claude 계획 → 모델-독립 감사 → Claude 구현 → 모델-독립 감사 →
      그 다음에야 백테/replay 실행**이다. 근거(aibrain `domains/invest/stocks/README.md`
      §직무 분리 백테스트): 실사고에서 **월별 리밸런스가 일별로 구현**됐는데 코드는 멀쩡히 돌고
      결과도 그럴듯했고, 잡은 것은 테스트가 아니라 외부 모델 감사였다. 교훈 =
      **AI 코드는 완벽히 실행되면서 틀린 전략을 구현할 수 있다** — 그래서 감사 대상은 "코드가
      도는가"가 아니라 "**구현이 계획한 전략과 같은 것인가**"이다(리밸런스 주기·바 정렬·시그널
      시점·비용 반영 지점을 계획 문장과 1:1 대조).
      - 산출은 "바로 거래 가능한 시스템"이 아니라 **감사 기록 2건이 붙은 1차 프로토타입**이며,
        그 2건을 세션결과에 첨부하지 못하면 백테 숫자를 인용하지 않는다.
      - **채널 우선순위**(실존 확인 = 실행 후 버전 인용, 이름만 보고 가용 가정 금지):
        ① `codex`(2026-09-13 실측 `codex --version` → `codex-cli 0.154.0`, 실사용 기록 =
        `01_flow_V3/06_risk/research.md` "Codex PM-B gpt-6-astra" 2026-09-08 · `pipeline/results/
        codex_astra_opinion_20260907.md`) ② `grok`(2026-09-13 실측 `grok --version` →
        `grok 1.0.5` — review_stack.md §1 ③ 채널) ③ `/indie-review`(로컬 deepseek-r1, 유출 0 —
        review_stack.md §1 ③′).
      - **대체 채널 규칙**: ①이 불가하면(한도·미설치) ②, ②도 불가하면 ③으로 내려가되
        **세션결과 verdict 에 `self-reviewed, no cross-model` 또는 실제 사용 채널을 정직 표기**
        한다. 3채널 모두 불가하면 감사 미수행으로 적고 "감사 완료"라 쓰지 않는다.
      - **⚠️ 미해소 드리프트(대표님 판정 필요)**: `AGENTS.md` §V3 팀 편성 표와 팀 불변 규칙 1은
        Codex 를 **"중단 (2026-07-18 대표님 — 사용량 한도. 재개는 대표님 지시로만)"** 으로 적고
        있으나, 위 실사용 기록은 2026-09-07/08 자다. 이 절은 대표님의 중단 지시를 뒤집지 않으며
        (그 판정은 대표님 몫), **재개가 확인되기 전에는 ②grok 이 기본 채널**이다.
