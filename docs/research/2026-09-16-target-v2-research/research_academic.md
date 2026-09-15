# 고수익 자동매매 정답지 — 학술·정량 근거 수집 (research / source-scout)

- 수집 세션: **2026-09-16 04:40–05:05 KST** (= 2026-09-15 19:40–20:05 UTC). 수집 시각 표기: `04:4x`= WebSearch 결과, `05:0x`= WebFetch로 초록 직접 확인.
- 등급: **P1** 동료심사 논문·공식 문서 / **P2** 워킹페이퍼(arXiv·SSRN·BIS·NBER)·저명 실무 리서치 / **P3** 실무자 글·강의노트·영상 / **P4** 익명·근거 미상 게시물.
- 확인 범위 표기: `초록(원문)` = WebFetch로 초록 본문을 직접 읽음 / `검색 스니펫` = 검색엔진 요약만 읽음(초록 원문 미확인) / `서지만` = 제목·저자·URL만 확인 / `본문 열람 실패` = 시도했으나 403·PDF 파싱 실패.
- **등급보다 강한 동사 금지**: 스니펫만 본 항목은 "…라고 보고됨"으로 적고 "입증됐다"로 쓰지 않았다.

## 0. 중복 확인 (먼저 수행)
- `~/aibrain/domains/invest/crypto/references/coin_bot_references_100.md` (177줄, 100건) = **제목만 있고 URL 0건**(파일 자체가 2026-08-16 정정으로 명시). 카테고리 A~C(거래소 API·백테스트 프레임워크)는 인프라 위주로 본 조사와 겹치지 않는다. D~G(perp/funding·microstructure·momentum·liquidation)는 **주제가 겹치지만 URL·수치·등급이 없어 이번 수집이 그 자리를 채운다**(중복 인용이 아니라 URL·수치 보강).
- `~/aibrain/domains/invest/crypto/research/sentiment_macro.md`(168줄), `~/aibrain/domains/invest/stocks/auto-trading/05_포지션관리.md`(464줄) 존재 — 본 조사에서 같은 논문을 재인용하지 않도록 서지 중복만 확인했고 본문 대조는 하지 않았다(확인 범위: 파일 존재·줄 수).
- aibrain 전체에 `arxiv.org/abs/...` 링크는 실측 0건(`grep -roh "arxiv.org/abs/[0-9.]*" ~/aibrain/domains` → 결과 없음). 즉 arXiv 계열은 신규 수집이다.

---

## 주제 1. 셋업 — 추세 눌림 재개 / 돌파 수용 / 스윕 후 회복 / 평균회귀 / 추세 전환

| # | 주장(수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정/반증 |
|---|---|---|---|---|---|---|---|---|
| 1 | 58개 유동 선물 전부가 양(+)의 time-series momentum 수익을 보였고 그중 52개가 5% 유의, 전 자산군 합성 포트폴리오 Sharpe ≈ 1.0. 지속은 1~12개월, 그 이후 부분 반전 | Moskowitz, Ooi, Pedersen (2012), "Time Series Momentum", JFE 104(2) — https://www.sciencedirect.com/science/article/pii/S0304405X11002613 · PDF https://w4.stern.nyu.edu/facdir/lpederse/papers/TimeSeriesMomentum.pdf | 실증(패널) | P1 | 검색 스니펫 | 09-16 04:4x | **계약(셋업)**: "추세 방향 정렬"을 셋업 전제 조건으로 명문화 | 지평이 월 단위다. 분·시간 단위 우리 엔진에 그대로 이전되지 않음 → 이전은 **가설**로만 |
| 2 | 크립토에도 강한 time-series momentum이 존재하며 투자자 관심(attention) 프록시가 미래 수익을 예측 | Liu & Tsyvinski (2021), "Risks and Returns of Cryptocurrency", RFS 34(6) 2689–2727 — https://academic.oup.com/rfs/article-abstract/34/6/2689/5912024 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(셋업)**: 크립토 추세 셋업의 근거 문헌으로 고정 | 일·주 지평. 2021년 표본이라 2023~2026 레짐 밖 |
| 3 | 크립토 수익의 공통 위험요인(시장·사이즈·모멘텀) 3요인 구조 제안 | Liu, Tsyvinski, Wu (2022), "Common Risk Factors in Cryptocurrency", Journal of Finance — https://onlinelibrary.wiley.com/doi/abs/10.1111/jofi.13119 | 실증 | P1 | 서지만 | 09-16 04:4x | **가설**: 로스터 코인 선택 시 사이즈·모멘텀 정렬 | 서지만 확인. 수치·표본 미확인 |
| 4 | 비트코인 일중(intraday) time-series momentum 문헌 존재 | Bitcoin Intraday Time-Series Momentum (U. of Reading CentAUR) — https://centaur.reading.ac.uk/100181/ | 실증 | P1(추정) | 본문 열람 실패(Anubis 차단) | 09-16 05:0x | **가설**: 일중 추세 지속을 우리 지평에 가장 가까운 선행연구로 추적 | 본문 못 봄 → 수치 인용 불가 |
| 5 | S&P500 ETF 1993–2013: 첫 30분 수익이 마지막 30분 수익을 예측(R²=1.6%, 12번째 30분과 결합 시 2.6%). 변동성·거래량 높은 날, 경기침체기, **주요 거시 발표일**에 더 강함 | Gao, Han, Li, Zhou (2018), "Market Intraday Momentum", JFE — https://www.sciencedirect.com/science/article/abs/pii/S0304405X18301351 · SSRN https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2440866 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(셋업·이벤트)**: 미장 세션에서 "개장 30분 방향 → 마감 30분" 셋업 + 거시 발표일 가중 | ETF 지수 레벨. 개별 코인 24h 시장엔 "개장"이 없음 → 크립토는 세션 대용 정의 필요 |
| 6 | KOSPI 지수에서도 market intraday momentum이 확인되며 거래비용에 robust하다고 보고됨 | "Market Intraday Momentum with New Measures for Trading Cost: Evidence from KOSPI Index", JRFM 15(11):523 — https://doi.org/10.3390/jrfm15110523 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **가설(셋업, 국장)**: 국장 일중 모멘텀 셋업 후보 | 지수 대상. 개별주·수급(개인 45%)까지 확장 근거 아님 |
| 7 | ORB(개장 range 돌파) 데이트레이딩, QQQ 2016–2023에서 수수료 차감 후 연 알파 33%; TQQQ 사용 시 누적 1,484% vs QQQ 169% | Zarattini & Aziz (2023), "Can Day Trading Really Be Profitable?", SSRN 4416622 — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4416622 | 실증(백테스트) | P2 | 검색 스니펫(SSRN 403으로 초록 원문 실패) | 09-16 04:4x/05:0x | **가설(셋업·진입)**: 돌파 수용 셋업의 파라미터(5분 ORB, ATR 스톱, 당일 청산) 참조 | 단일 종목·단일 표본·레버리지 ETF 의존. 독립 복제에서 **슬리피지 2.2¢/주에서 손익분기**, 확인 필터 PnL의 76%가 2022년 한 해에 집중 → https://github.com/giovannibrusco/zarattini-2023-orb-qqq (P3) |
| 8 | 같은 ORB를 7,000개 이상 미국 주식(2016–2023)으로 확장; 뉴스로 거래활동이 급증한 "Stocks in Play"로 제한할 때 거래비용 후에도 유의한 이득 | Zarattini, Barbon, Aziz (2024), "A Profitable Day Trading Strategy For The U.S. Equity Market", SSRN 4729284 — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4729284 | 실증 | P2 | 검색 스니펫 | 09-16 04:4x | **계약(스캔)**: "평소보다 활동이 튄 종목만 스캔" = 우리 스캔 정밀도 원칙의 외부 근거 | SSRN 워킹페이퍼(동료심사 아님). 미국 주식 전용 |
| 9 | 크립토 추세추종(Donchian 앙상블 + 변동성 사이징), 2015년 이후 생존편향 제거 데이터셋, Sharpe > 1.5, BTC 대비 연 알파 10.8% | Zarattini, Pagani, Barbon (2025), "Catching Crypto Trends", SSRN 5209907 / SFI RP 25-80 — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=5209907 | 실증 | P2 | 검색 스니펫(SSRN 403) | 09-16 04:4x/05:0x | **가설(셋업·사이징)**: Donchian 다기간 앙상블 + vol-target 사이징 | 일 단위 로테이션 전략. 진입 30일 중앙 거래대금 $2M 필터 등 표본 조건 확인 필요 |
| 10 | 외환 실주문 9,655건(총 $550억, 1999.8–2000.4): **익절 주문은 라운드넘버에 강하게 집중**(00으로 끝나는 호가에 전체의 약 10%), **손절 주문은 라운드넘버 바로 너머에 집중** → 지지·저항에서의 반전과 돌파 후 급행 추세를 동시에 설명 | Osler (2003), "Currency Orders and Exchange Rate Dynamics", Journal of Finance 58(5) — https://onlinelibrary.wiley.com/doi/abs/10.1111/1540-6261.00588 · NY Fed SR125 https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr125.pdf | 실증(주문장) | P1 | 검색 스니펫 | 09-16 04:4x | **계약(셋업)**: "스윕 후 회복"·"돌파 수용"을 **주문 클러스터 구조**로 정의(레벨 자체가 아니라 레벨 너머 스톱 밀집이 원인) | FX 딜러 1곳·2000년 표본. 크립토 청산가 밀집으로의 이전은 가설 |
| 11 | 손절 주문이 자기강화적 급등락("price cascade")을 유발하며, 라운드넘버 관통 직후 가속이 관측됨 | Osler (2005), "Stop-loss orders and price cascades in currency markets", JIMF 24(2) — https://www.sciencedirect.com/science/article/abs/pii/S0261560604001147 · NY Fed SR150 https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr150.pdf | 실증 | P1 | 초록(원문, PDF 일부 — 수치 표는 파싱 실패) | 09-16 05:0x | **계약(관리)**: 우리 스톱을 "라운드넘버 바로 너머"에 두지 않는 규칙 | 캐스케이드 빈도·크기 수치는 본문 표에 있고 이번에 못 읽음 |
| 12 | 비트코인 가격은 라운드넘버(00)에 10% 넘게 집중되지만 **라운드넘버 통과 후 수익의 유의한 패턴은 발견되지 않음**; ETH·XRP·LTC 1분 시가 라운드 집중률 5.29%/2.84%/2.97% | Urquhart (2017), "Price clustering in Bitcoin", Economics Letters — https://www.sciencedirect.com/science/article/abs/pii/S0165176517303233 · "Evidence for round number effects in cryptocurrencies prices", FRL (2022) https://www.sciencedirect.com/science/article/pii/S1544612322001179 · "Price clustering on cryptocurrency order books at a US-based exchange", JBEF 41 (2024) https://www.sciencedirect.com/science/article/abs/pii/S221463502400008X | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **함정 경고(셋업)**: 라운드넘버 집중은 사실이나 **그 자체로는 수익 신호가 아니다** → 스윕 셋업은 "클러스터 + 회복 확인"까지 있어야 채택 | #10·#11과 #12는 층위가 다름(주문 클러스터 존재 vs 가격 예측력). 혼동 금지 |
| 13 | 크립토 단기 반전: **대형 코인은 모멘텀, 중소형은 반전**이 우세하며 유동성 수준이 갈림길 | "Up or down? Short-term reversal, momentum, and liquidity effects in cryptocurrency markets" (IRFA, 2021) — https://www.researchgate.net/publication/354881251 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(셋업 선택)**: CORE_SYMBOLS(대형)에서는 평균회귀보다 추세·지속 셋업을 우선 | 우리 심볼은 전부 대형 → 이 결과대로면 레인지 평균회귀 셋업의 기대 엣지가 낮다(반증 대상) |
| 14 | 크로스마켓 매칭 측정에서 단기 반전 프리미엄은 **소형·저유동·저활동 페어에 집중** | "Short-horizon mean reversion in cryptocurrency markets: a matched cross-market measurement" — https://arxiv.org/html/2608.21888v1 | 실증(프리프린트) | P2 | 검색 스니펫 | 09-16 04:4x | **기각 근거**: 대형 5종목 평균회귀 전용 무기를 신설하지 않는다 | 프리프린트, 동료심사 전 |
| 15 | 비트코인 수익은 **비대칭 평균회귀**(하락 방향 반전이 더 빠르고 강함)를 분·시·일·주 전 빈도에서 보인다고 보고됨 | "Asymmetric mean reversion of Bitcoin price returns", IRFA (2019) — https://www.sciencedirect.com/science/article/abs/pii/S1057521918306136 · PDF https://shura.shu.ac.uk/23470/1/Asymmetric_Mean_Reversion_of_Bitcoin_Price_Returns.pdf | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **가설(셋업)**: 급락 후 회복(롱) 셋업이 급등 후 하락(숏)보다 반응이 빠르다 → 방향별 파라미터 분리 | 다른 연구는 주 단위에서 평균회귀 미발견(#13·#14와 충돌) |
| 16 | 100년치 DJIA에 26개 → 대규모 룰 유니버스로 확장해 White Reality Check로 데이터스누핑 보정 시, **그 후 10년 표본 외 수익성은 낮았다** | Sullivan, Timmermann, White (1999), Journal of Finance 54(5) 1647–1691 — https://onlinelibrary.wiley.com/doi/10.1111/0022-1082.00163 · PDF https://www.kevinsheppard.com/files/teaching/mfe/advanced-econometrics/Sullivan_Timmermann_White.pdf | 실증·방법론 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: 단일 룰 성과는 룰 유니버스 크기로 보정한 뒤에만 채택 | 주식 지수·일봉. 그러나 "룰을 많이 시도했다"는 우리 상황에 그대로 적용됨 |
| 17 | 기술적 매매 룰 수익성 문헌 리뷰(미국 선물시장 포함) 존재 — 거래비용 차감 순수익 기준으로 in-sample 선택 → out-of-sample 평가 절차를 제시 | Park & Irwin, AgMAS 리뷰 — https://farmdoc.illinois.edu/assets/marketing/agmas/AgMAS04_04.pdf · 선물시장편 https://farmdoc.illinois.edu/assets/marketing/agmas/AgMAS05_04.pdf | 리뷰 | P2 | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: 룰 선택은 **순수익(비용 차감)** 기준으로만 | 리뷰 내 긍정/부정 연구 건수는 이번에 확인 못 함 |
| 18 | 모멘텀 붕괴는 **예측 가능한 국면**(시장 급락 이후 + 고변동성 "패닉" 상태, 반등 시점)에 집중되며, 평균·분산 예측 기반 동적 모멘텀은 정적 대비 알파·Sharpe를 약 2배로 | Daniel & Moskowitz (2016), "Momentum Crashes", JFE — https://www.sciencedirect.com/science/article/pii/S0304405X16301490 · NBER w20439 https://www.nber.org/papers/w20439 | 실증 | P1 | 검색 스니펫(NBER PDF 파싱 실패) | 09-16 04:4x/05:0x | **계약(레짐·사이징)**: 급락 직후 + 고변동성 = 추세 무기 사이즈 축소 스위치 | 주식 횡단면 모멘텀. 우리 추세추종과 같은 대상이 아님 → 이전은 가설 |
| 19 | "돌파의 80%가 실패한다", "저거래량 돌파는 5봉 내 레인지 복귀율이 유의하게 높다" | 실무자 블로그 다수 (LuxAlgo, PFH Markets, FXNX 등) — https://www.luxalgo.com/library/concept/false-breakout/ · https://blog.pfhmarkets.com/market-structure/false-breakout-trading/ | 실무 주장 | **P4** | 검색 스니펫 | 09-16 04:4x | **기각(수치로는)**: 80%·5봉 수치는 출처·표본이 없어 정답지에 넣지 않는다. 다만 "거래량 확인" 아이디어는 **가설**로만 보관 | 동일 주장의 학술 출처를 이번 범위에서 찾지 못함(§반증·미확인 참조) |

## 주제 2. 사이징·복리 (Kelly·drawdown 제약·추가진입)

| # | 주장(수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정/반증 |
|---|---|---|---|---|---|---|---|---|
| 20 | 드로다운 확률을 제약으로 넣은 Kelly(RCK): 드로다운 확률의 **상한(bound)** 을 쓰면 문제가 **볼록(convex)** 이 되어 제약 충족이 보장되고, 시뮬레이션에서 **같은 드로다운 위험 수준에서 fractional Kelly보다 우수**. 위험회피 파라미터 1개로 성장률↔드로다운을 조절 | Busseti, Ryu, Boyd (2016), "Risk-Constrained Kelly Gambling", arXiv:1603.06183 / J. of Investing 25(3) — https://arxiv.org/abs/1603.06183 | 이론+시뮬 | P1 | **초록(원문)** | 09-16 05:0x | **계약(사이징)**: 사이징 목적함수 = log 성장 최대화 **s.t. 드로다운 확률 제약**. "계좌 일손실 킬" 대신 이 형태를 택함 = 대표님 철학과 정합 | 바운드의 정확한 수식(예: P(min W < α) ≤ α^λ)은 초록에 없고 본문에 있음 → 구현 전 본문 확인 필요 |
| 21 | 분포 불확실성까지 넣은 분포 강건 Kelly(수익 분포를 모르는 경우) 정식화 | Sun & Boyd (2018), "Distributional Robust Kelly Gambling" — https://web.stanford.edu/~boyd/papers/pdf/robust_kelly.pdf | 이론 | P2 | 본문 열람 실패(PDF 파싱 불가) | 09-16 05:0x | **가설**: 추정오차가 큰 우리 상황에 RCK보다 더 맞을 수 있음 | 미확인. 수식 인용 금지 |
| 22 | 풀 Kelly는 장기 성장에서 압도적이지만 **단기 위험이 크고**, 유리한 베팅이라도 나쁜 시퀀스로 자본 대부분을 잃을 수 있다. fractional Kelly(현금 혼합)는 경로를 매끄럽게 하는 대신 기대 최종부를 낮춘다 | MacLean, Thorp, Ziemba, "Good and Bad Properties of the Kelly Criterion" / "Long-term capital growth…", Quantitative Finance 10(4) — https://www.worldscientific.com/doi/abs/10.1142/9789814293501_0039 · https://papers.ssrn.com/sol3/papers.cfm?abstract_id=1797366 | 이론+실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(사이징)**: 기본은 fractional(≤0.5) Kelly, 풀 Kelly 금지 | "하이리스크 하이리턴" 지시와 충돌 가능 → 드로다운 제약(#20)으로 조정하는 편이 일관됨 |
| 23 | 파라미터 불확실성 하에서는 베팅을 **축소(shrink)** 해야 표본 외 성과가 개선되며, 2결과 베팅에서 최적 축소계수(Kelly 대비 비율)를 도출 | Baker & McHale (2013), "Optimal Betting Under Parameter Uncertainty: Improving the Kelly Criterion", Decision Analysis 10(3) — https://dl.acm.org/doi/abs/10.1287/deca.2013.0271 | 이론 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(사이징)**: Kelly 분수 f를 **표본 수·추정분산의 함수**로 만든다(고정 상수 금지) | 2결과 단순 베팅 가정. 연속 수익 분포로의 이전은 가설 |
| 24 | 완전정보 fractional Kelly ≈ **축소추정량 기반 full Kelly** 와 동치라는 결과가 보고됨(Rising & Wyner) | 인용: arXiv:2508.18868 "Tackling estimation risk in Kelly investing using options" — https://arxiv.org/html/2508.18868v1 | 2차 인용 | P2 | 검색 스니펫(2차 인용, 원문 미확인) | 09-16 04:4x | **가설**: "f 축소"와 "추정치 축소"는 같은 손잡이 — 둘을 동시에 적용해 이중 축소하지 말 것 | 원논문 미확인 |
| 25 | 최대 드로다운 제약 하 최적 투자: 위험자산 배분이 **쿠션(cushion) = (Dmax − Dt)에 비례** — 즉 고점 대비 손실이 커질수록 노출을 선형으로 줄인다 | Grossman & Zhou (1993) 및 확장(Yu et al. 2014, REDD) — https://onlinelibrary.wiley.com/doi/10.1155/2014/787943 · https://arxiv.org/pdf/1110.6289 | 이론 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(사이징)**: 계좌 킬스위치 대신 **연속적 쿠션 비례 축소** 규칙 | 로그정규·연속 리밸런싱 가정. 점프(청산 캐스케이드) 시장엔 낙관적 |
| 26 | 변동성 타게팅은 **위험자산(주식·크레딧)에서는 Sharpe를 개선**하나 채권·FX·원자재에서는 개선이 미미하고, **모든 자산군에서 극단수익 발생확률과 최대 드로다운을 줄인다**(60개 자산) | Harvey, Hoyle, Korgaonkar, Rattray, Sargaison, Van Hemert (2018), "The Impact of Volatility Targeting", JPM 45(1) — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3175538 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(사이징)**: 포지션 notional을 최근 변동성으로 나눈다(vol-target). 크립토=위험자산 계열 | 크립토 표본 아님. "좌측 꼬리는 고변동성 시점에 온다"는 전제가 크립토 급락에도 성립하는지 미확인 |
| 27 | Kelly + 손절 규칙을 결합한 성장최적 전략 정식화 | "The Kelly growth optimal strategy with a stop-loss rule", arXiv:1311.2550 — https://arxiv.org/pdf/1311.2550 | 이론 | P2 | 서지만 | 09-16 04:4x | **가설**: 우리 구조(진입마다 스톱 존재)를 Kelly와 정합시키는 수학적 틀 | 미확인 |
| 28 | 피라미딩(이익 포지션 추가)의 **학술 실증은 이번 범위에서 미발견**. 실무 가이드는 "추가분은 직전보다 작게", "분기마다 피라미딩 거래의 기대값을 단일진입과 비교 감사"를 권고 | 실무 블로그 (heygotrade, QuantStrategy.io, Wikipedia "Pyramid trading") — https://en.wikipedia.org/wiki/Pyramid_trading · https://quantstrategy.io/blog/the-mathematics-of-pyramiding-calculating-position-sizes/ | 실무 주장 | **P3/P4** | 검색 스니펫 | 09-16 04:4x | **가설(관리)**: "추가분 < 직전분" + "피라미딩 vs 단일진입 기대값 비교 감사"만 채택. 수익률 주장은 채택하지 않음 | 학술 근거 없음. 평단·보호선 수학은 우리가 직접 유도해야 함(§반증·미확인) |

## 주제 3. 스톱·트레일·목표·부분청산

| # | 주장(수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정/반증 |
|---|---|---|---|---|---|---|---|---|
| 29 | **랜덤워크 하에서는 0/1 손절 규칙이 기대수익을 항상 낮추고**, 수익에 양의 자기상관(모멘텀)이 있을 때만 "stopping premium"이 양수이며 그 크기는 지속성 크기에 비례. 미국 주식 1950–2004 실증에서 특정 손절 규칙이 손절 구간 동안 **월 50~100bp**를 더함 | Kaminski & Lo (2014), "When do stop-loss rules stop losses?", Journal of Financial Markets — https://www.sciencedirect.com/science/article/abs/pii/S138641811300030X · PDF https://dspace.mit.edu/bitstream/handle/1721.1/114876/Lo_When%20Do%20Stop-Loss.pdf | 이론+실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(관리)**: 손절의 정당화는 "리스크 관리"가 아니라 **해당 구간에 모멘텀이 있다는 가정** — 레인지 레짐에서는 손절이 기대값을 깎는다고 명시 | 월간 데이터·주식/채권 스위치 구조. 분 단위 선물에 그대로 적용 불가 |
| 30 | 크립토 모멘텀 포트폴리오에서 **10%·20%·30% 손절이 40%·50%보다 우수** — "손실은 늦게보다 이르게 실현" | "Stop-loss rules and momentum payoffs in cryptocurrencies", J. of Behavioral and Experimental Finance (2023) — https://www.sciencedirect.com/science/article/abs/pii/S2214635023000473 | 실증 | P1 | 검색 스니펫(ScienceDirect 403) | 09-16 04:4x/05:0x | **가설(관리)**: 손절 폭 탐색 범위를 넓게(≥40%) 두지 않는다 | 포트폴리오·일 단위 손절. 우리 트레이드 단위 스톱과 층위 다름 |
| 31 | 저변동성 크립토 포트폴리오에 손절 규칙을 더하면 롱온리 Sharpe가 상승한다고 보고됨 | "Low-volatility strategies for highly liquid cryptocurrencies", Finance Research Letters (2021) — https://www.sciencedirect.com/science/article/pii/S1544612321004116 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **가설** | 롱온리·포트폴리오 단위 |
| 32 | 트레일링 스톱의 최적 수준(기대 할인 수익 최대화)을 확률근사로 푸는 정식화, 및 OU 과정에서 최대 드로다운 정지 해석 | "Optimal Trading with a Trailing Stop", arXiv:1701.03960 — https://arxiv.org/pdf/1701.03960 · arXiv:1507.01610 — https://arxiv.org/pdf/1507.01610 | 이론 | P2 | 서지만 | 09-16 04:4x | **가설(관리)**: 트레일 폭을 임의 상수가 아니라 **가정 프로세스(추세 ABM vs 평균회귀 OU)** 별로 다르게 | 프로세스 가정이 틀리면 결론이 뒤집힘 |
| 33 | 트레일링 스톱은 손절과 익절의 혼합으로, 특정 조건에서 buy&hold를 개선할 수 있으나 보유기간이 길어질수록 "이익 보호"와 "손실 제한"이 서로를 상쇄 | Acar & Toffel (2000), "Stop-loss and Investment Returns" — https://www.actuaries.org.uk/system/files/documents/pdf/stop-loss-and-investment-returns.pdf | 실증(실무 연구) | P2 | 검색 스니펫 | 09-16 04:4x | **가설** | 2000년 FX/주식 |
| 34 | MFE(최대 유리 움직임)/MAE(최대 불리 움직임) 분포는 "스톱이 너무 타이트한가 / 목표가 너무 이른가"를 손익·승률이 답하지 못하는 방식으로 답한다(Sweeney 1996 정식화) | 실무 표준 문헌·툴 문서 — https://www.quantifiedstrategies.com/maximum-adverse-excursion-mae-maximum-favorable-excursion-mfe-explained-quantifiedstrategies-com/ · https://www.tradesviz.com/blog/mfe-mae-charts/ | 방법론 | P3 | 검색 스니펫 | 09-16 04:4x | **계약(검증·관리)**: 섀도우 원장에서 **트레이드별 MFE/MAE + 도달 소요시간** 분포를 상시 산출하고 스톱·목표를 그 분포로만 바꾼다 | 사후 분포에 스톱을 맞추면 그 자체가 과적합 → 표본 외 검증 필수 |
| 35 | 부분청산은 **승리 트레이드의 기대 R을 수학적으로 낮춘다**(예: 1R에서 50% 청산 + 나머지 2R → 혼합 1.5R). 정당화는 "후반 반전 스톱아웃 회피"가 실제로 더 큰 총성과를 낼 때만 | 실무 분석 — https://www.metriclan.com/blog/partial-profit-taking · https://traderssecondbrain.com/guides/take-profit-methods | 실무 주장 | **P3/P4** | 검색 스니펫 | 09-16 04:4x | **계약(관리)**: 부분청산을 기본값으로 두지 않고, **MFE 분포로 "후반 반전 손실 > 상단 포기 손실"이 실측될 때만** 켠다 | 학술 근거 없음. "심리적 이점"은 자동매매에 무의미 |
| 36 | 자율 에이전트 군집의 SL/TP 파라미터 최적화에서 **75% 부분익절 비중**이 반복적으로 선택됨(초기 소량 디리스킹은 불충분) | "Optimal Stop-Loss and Take-Profit Parameterization for Autonomous Trading Agent Swarm", arXiv:2604.27150 — https://arxiv.org/pdf/2604.27150 | 실증(프리프린트) | P2 | 검색 스니펫 | 09-16 04:4x | **가설**: 부분익절을 쓸 경우 비중은 25%가 아니라 큰 쪽(≥50%) 후보 | 프리프린트·특정 샘플. 단일 수치를 정답지에 박지 말 것 |

## 주제 4. 레짐·변동성·세션

| # | 주장(수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정/반증 |
|---|---|---|---|---|---|---|---|---|
| 37 | Kalman 필터 + Markov-switching 레짐 신호 전략이 2022년까지 학습 후 2023–2024 표본 외에서 **Sharpe −1.65로 결정적으로 실패** | "When the Rules Change: Adaptive Signal Extraction via Kalman Filtering and Markov-Switching Regimes", arXiv:2601.05716 — https://arxiv.org/pdf/2601.05716 | 실증(프리프린트) | P2 | 검색 스니펫 | 09-16 04:4x | **함정 경고(레짐)**: 레짐 모델은 **표본 외에서 부호가 뒤집힐 수 있다** → 레짐은 사이즈 축소용으로만 쓰고 방향 신호로 쓰지 않는다 | 단일 사례. 그러나 레짐 낙관론의 직접 반증 |
| 38 | HMM 레짐 + 강화학습 배분이 70/30 분할의 표본 외 구간에서 Sharpe 0.83, 누적 131.4% | "Regime-Based Portfolio Allocation Using Hidden Markov Models and Reinforcement Learning", arXiv:2605.27848 — https://arxiv.org/pdf/2605.27848 | 실증(프리프린트) | P2 | 검색 스니펫 | 09-16 04:4x | **가설** | 단일 분할(70/30)은 CPCV 기준 미달 → #47~#50 기준으로 재검증해야 |
| 39 | 일반화 Hurst 지수(GHE) 기반 페어 선택이 2022–2023 크립토 표본 외에서 Distance·Correlation·Cointegration 대비 일관되게 우수; H<0.5(반지속) 스프레드가 유의하게 빨리 평균회귀 | MDPI Mathematics 12(18):2911 (2024) — https://www.mdpi.com/2227-7390/12/18/2911 · Computational Economics (2025) https://link.springer.com/article/10.1007/s10614-025-11149-y | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **가설(레짐)**: Hurst를 **"평균회귀 무기 on/off" 게이트**로만 사용(방향 신호 아님) | 페어트레이딩 맥락. 단일 자산 추세 판정으로의 이전은 미검증 |
| 40 | BOCPD(Adams & MacKay 2007): run-length 사후분포를 메시지 패싱으로 온라인 갱신 — 스트리밍 구조변화 탐지의 표준 | Adams & MacKay (2007), arXiv:0710.3742 — https://arxiv.org/abs/0710.3742 | 방법론 | P2 | 검색 스니펫 | 09-16 04:4x | **가설(레짐)**: 레짐 전환 후보 탐지기(확률·불확실성 동반 출력) | 탐지 ≠ 수익. 하이퍼파라미터(해저드율) 민감 |
| 41 | 크립토 변동성·거래량에 **요일·시각·시간 내(intra-hour) 주기성**이 실증됨: 매시 첫 1분에 큰 변동성 급증, 15·30·45분 직후 중간 급증, 5분마다 작은 급증. 주중 변동성 상승·주말 하락 | "Periodicity in Cryptocurrency Volatility and Liquidity" (J. Financial Econometrics 계열) — https://www.researchgate.net/publication/354950011 · Quantpedia 요약 https://quantpedia.com/periodicity-in-cryptocurrencies-recurrent-patterns-in-volatility-and-volume/ | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(셋업·집행)**: 스캔·진입 타이밍에서 **정시·15/30/45분 경계 직후 1분은 별도 취급**(스프레드·슬리피지 급증 구간) | 알고리즘 주문 주기 효과이므로 거래소·연도에 따라 변할 수 있음 |
| 42 | 크립토 유동성은 **미국·런던 주식시장이 함께 열린 시간대에 최대**, 주말에 거래활동 저하·스프레드 확대 | 위 #41 및 "High-frequency dynamics of Bitcoin futures" (2025) — https://www.sciencedirect.com/science/article/pii/S2214845025001188 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(집행·사이징)**: 세션별 비용 프로파일을 사이즈·목표에 반영 | 우리 호스트 WS 제약(aibrain 메모)과 별개 사안 |
| 43 | 비트코인 일중 추세추종에서 "Monday Asia Open Effect"(월요일 아시아 개장 고빈도 추세)가 2018–2025에 문서화됐다고 보고됨 | Concretum Group, "Seasonality in Bitcoin Intraday Trend Trading" — https://concretumgroup.com/seasonality-in-bitcoin-intraday-trend-trading/ | 실무 리서치 | P3 | 검색 스니펫 | 09-16 04:4x | **가설(세션)**: 월요일 아시아 개장 구간 별도 셋업 후보 | 실무 블로그. 다중검정 보정 없음 → 계절성 주장은 P3 이상으로 올리지 말 것 |
| 44 | BTC 영구선물 청산 캐스케이드 7건(2022–2025, 2025-10-10 $19B 포함) 분석: **테이커 주문흐름 분산 압축만이 전 사건 공통 선행지표**(Fisher 결합 p ≈ 5e-6), critical slowing down은 7건 중 5건에서만 관측되고 뉴스충격 2건에서는 부재. 2025-10 사건은 가격이 아니라 **레버리지**에서 신호가 나타남 | Garcia Seuma (2026-07-29), arXiv:2607.27070 — https://arxiv.org/html/2607.27070 | 실증(프리프린트) | P2 | **초록(원문)** | 09-16 05:0x | **가설(리스크)**: 청산 캐스케이드 경보는 가격 변동성이 아니라 **테이커 OF 분산 + 레버리지(OI) 지표**로 만든다 | 저자 본인이 "집단 수준 지표이지 개별 사건 예측기가 아니다"라고 한정. 개별 신호로 쓰면 오경보 |
| 45 | 크립토 선물 carry(선물−현물)는 **연 60%까지** 치솟고 평균이 연 10%를 넘으며(주식·채권·FX·원자재보다 훨씬 큼), **높은 carry가 미래 급락을 예측** | Schmeling, Schrimpf, Todorov (2023), "Crypto carry", BIS Working Paper 1087 — https://www.bis.org/publ/work1087.pdf | 실증 | P2(BIS WP) | **초록/요약(원문)** | 09-16 05:0x | **계약(리스크 레짐)**: funding/basis 확대 = **청산 위험 상승 레짐** → 신규 진입 사이즈 축소 트리거 | 방향 신호가 아니라 위험 레짐 신호. carry 수취 전략과 혼동 금지 |
| 46 | 영구선물 무차익 가격 도출: 롱이 숏에게 (perp−index) 차이에 비례한 funding을 주기적으로 지급하며, **크립토의 무차익 이탈은 전통 통화시장보다 크고, 통화 간 동조하며, 시간이 갈수록 축소**. 함의된 차익전략은 높은 Sharpe | He, Manela, Ross, von Wachter, "Fundamentals of Perpetual Futures", arXiv:2212.06888 (v6, 2024-08-21) — https://arxiv.org/abs/2212.06888 | 이론+실증 | P2 | **초록(원문)** | 09-16 05:0x | **계약(집행)**: funding 비용을 보유시간 비용 모델에 명시적으로 포함 | 차익전략 자체는 우리 범위 밖(현물 미보유) |

## 주제 5. 집행 — 지정가/시장가·큐·비용

| # | 주장(수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정/반증 |
|---|---|---|---|---|---|---|---|---|
| 47 | 단기 구간의 가격변화는 주로 **최우선 호가의 주문흐름 불균형(OFI)** 으로 설명되며, **가격변화 ≈ 선형(OFI)이고 기울기는 시장 깊이에 반비례**. 일중 계절성·시간척도·종목 간에 안정적 | Cont, Kukanov, Stoikov (2014), "The Price Impact of Order Book Events", J. of Financial Econometrics 12(1) 47–88 — https://academic.oup.com/jfec/article-abstract/12/1/47/816163 · arXiv https://arxiv.org/pdf/1011.6402 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(집행·셋업)**: 슬리피지 예측과 "스윕 확인"을 **OFI/깊이**로 정량화(호가 mid 프레임에 이미 근접한 데이터 존재) | 주식 LOB 기준. 크립토 perp에서 계수 재추정 필요 |
| 48 | 시장충격은 **주문크기의 제곱근에 가깝게(강한 오목성)** 증가하며, Almgren–Chriss는 영구충격(선형)+일시충격+위험회피로 최적 스케줄을 푼다 | Almgren & Chriss (2000) 및 square-root law 강의노트 — https://mfe.baruch.cuny.edu/wp-content/uploads/2012/09/Chicago2016OptimalExecution.pdf · 캘리브레이션 arXiv:1206.0682 https://arxiv.org/pdf/1206.0682 | 이론+실증 | P3(강의노트)/P2(arXiv) | 검색 스니펫 | 09-16 04:4x | **계약(집행)**: 분할 집행 필요 크기 판정 기준 = 주문/일평균거래량 대비 제곱근 충격 | 우리 규모에서는 충격보다 **스프레드·수수료가 지배적**일 가능성 — 먼저 측정 |
| 49 | maker-taker 구조에서 **테이커 수수료/메이커 리베이트를 없애면 지정가 큐 길이가 줄고 체결확률이 개선**되며, 체결확률 저하 때문에 maker-taker 거래소의 실질 거래비용이 무수수료 거래소보다 높다는 준자연실험 증거 | "Does maker-taker limit order subsidy improve market outcomes?", J. of Banking & Finance (2024) — https://www.sciencedirect.com/science/article/pii/S0378426624002449 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(집행)**: 메이커 수수료 절감이 **미체결·역선택 비용**을 초과하는지 실측 전에는 "지정가가 싸다"고 단정하지 않는다 | 주식시장 제도 연구. 크립토 perp로 직접 이전 불가 |
| 50 | 크립토 이상현상(anomaly)의 경제적 실현: **사이즈·거래량 이상현상은 초소형 코인에서만** 발생하고, **모멘텀은 대형에서 나타나지만 상당한 거래비용을 수반하며 알파의 대부분이 숏 사이드에서** 나옴 | "Cryptocurrency anomalies and economic constraints", IRFA 94 (2024) — https://www.sciencedirect.com/science/article/abs/pii/S1057521924001509 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: 어떤 엣지든 **비용 차감 후 + 롱/숏 분해**로 보고한다 | 일 단위 횡단면. 우리 5종목·일중과는 층위 다름 |
| 51 | 크립토 기술적 룰 연구에서 거래비용·버블 구간 처리가 결론을 바꾼다: 비용은 XRP·LTC 수익성을 낮추지만 BTC·ETH에서는 반대 방향 결과도 보고됨. **일 단위 거래가 비용에 더 robust** | "Technical analysis in cryptocurrency markets: Do transaction costs and bubbles matter?", JIFMIM (2022) — https://www.sciencedirect.com/science/article/abs/pii/S1042443122000816 · "Are simple technical trading rules profitable in bitcoin markets?" IRFA (2024) https://www.sciencedirect.com/science/article/abs/pii/S1059056024003010 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: 빈도를 올릴수록 비용 민감도가 급격히 커진다 — 최소 보유시간·최소 목표를 비용 하한에서 유도 | 결과가 코인별로 엇갈림(§충돌) |
| 52 | 크립토 유동성 실측: 상위 거래소 BTC 스프레드가 1bp 미만인 구간이 있는 반면, 비스테이블 페어 평균 스프레드는 Binance에서 약 0.55%로 보고되는 등 **자료마다 자릿수가 다름**. $1,000만 시장가는 명목 유동성에도 불구하고 50bp 이상 밀린다는 추정 | ResearchGate 유동성 측정 도표 https://www.researchgate.net/figure/Liquidity-measures-quoted-spread-effective-spread-price-impact-average-BBO-depth-as_fig3_363303686 · MDPI JRFM 18(3):124 "Order Book Liquidity on Crypto Exchanges" https://www.mdpi.com/1911-8074/18/3/124 · Amberdata 블로그 https://blog.amberdata.io/how-liquidity-really-works-in-crypto-markets | 실증/실무 | P1(MDPI)/P3(블로그) | 검색 스니펫 | 09-16 04:4x | **계약(집행)**: 외부 수치를 쓰지 말고 **우리 체결 로그로 심볼·세션별 실효 스프레드를 자체 측정**한다 | 수치 충돌이 커서 인용 부적합(§충돌) |
| 53 | 지연(latency)이 최적 집행 정책에 미치는 영향을 정식화 | arXiv:2504.00846 — https://arxiv.org/pdf/2504.00846 | 이론 | P2 | 서지만 | 09-16 04:4x | **가설(집행)**: 우리 45s/WS 프레임 지연을 비용 항으로 모델링 | 미확인 |

## 주제 6. 검증 방법 (M 사다리의 근거)

| # | 주장(수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정/반증 |
|---|---|---|---|---|---|---|---|---|
| 54 | Deflated Sharpe Ratio: **선택편향(다중검정)과 비정규성(왜도·첨도)** 두 요인을 보정해 Sharpe의 유의성을 재판정 | Bailey & López de Prado (2014), "The Deflated Sharpe Ratio", J. of Portfolio Management — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551 | 방법론 | P1 | 검색 스니펫(SSRN 403) | 09-16 04:4x | **계약(검증)**: M1(엣지 하한>0) 판정을 **DSR>0.95 수준**으로 정의(시도 횟수 N을 기록해야 계산 가능) | 시도 횟수 N을 기록하지 않으면 DSR을 계산할 수 없다 → 실험 원장 필수 |
| 55 | PBO(백테스트 과적합 확률)를 CSCV(조합대칭 교차검증)로 수치 추정하는 프레임워크 | Bailey, Borwein, López de Prado, Zhu, "The Probability of Backtest Overfitting" — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2326253 | 방법론 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: 파라미터 탐색을 한 무기는 PBO를 함께 보고 | 조합 수가 커지면 계산량 급증 |
| 56 | PSR·**최소 트랙레코드 길이(MinTRL)**: 관측 Sharpe가 기준치를 넘는다고 주장하려면 **음의 왜도·양의 초과첨도일수록 더 긴 트랙레코드**가 필요 | Bailey & López de Prado (2012), "The Sharpe Ratio Efficient Frontier", J. of Risk — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=1821643 · https://www.davidhbailey.com/dhbpapers/sharpe-frontier.pdf | 방법론 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: M2(월)·M3(일) 승격 게이트를 **MinTRL 계산값**으로 정의 — "몇 개월 관찰"을 감이 아니라 수식으로 | 수익률 IID 가정. 우리 거래 수익은 자기상관·중첩 가능 |
| 57 | 합성 통제 환경 비교에서 **CPCV가 K-Fold·Purged K-Fold·Walk-Forward보다 PBO가 낮고 DSR이 높다** | Arian, Norouzi M., Seco, "Backtest Overfitting in the Machine Learning Era", Expert Systems with Applications (2024) — https://www.sciencedirect.com/science/article/abs/pii/S0950705124011110 · SSRN 4686376 | 실증(방법론) | P1 | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: 리플레이 검증 기본을 **워크포워드 단일 경로 → CPCV 다중 경로**로 | CPCV는 거래 시퀀스 의존 전략(포지션 이월)에 그대로 적용하기 어렵다 |
| 58 | Purging(테스트 라벨과 시간 중첩되는 학습샘플 제거) + Embargo(테스트 직후 버퍼 제거)가 없으면 라벨 중첩으로 누수가 발생. "예측 불가능한 타깃에서 나이브 CV가 R²≈0.83–0.91을 보고한다"는 예시 | Wikipedia "Purged cross-validation" https://en.wikipedia.org/wiki/Purged_cross-validation · 구현 https://github.com/eslazarev/purged-cross-validation · 블로그 https://bhakta-works.medium.com/the-pitfalls-of-standard-cross-validation-in-financial-machine-learning-aec03f672179 | 방법론 | P3(2차) | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: 학습·평가 분할에 purge + embargo 의무화 | R² 0.83–0.91 수치는 **블로그 예시**이며 원논문 확인 못 함 → 수치 인용 금지 |
| 59 | 수백 개 요인이 발표된 상황에서 신규 요인은 **t > 3.0**을 넘어야 한다(다중검정 보정, 1967년 이후 임계값 시계열 제시) | Harvey, Liu, Zhu (2016), "…and the Cross-Section of Expected Returns", RFS 29(1) 5–68 — https://academic.oup.com/rfs/article-abstract/29/1/5/1843824 · NBER w20592 https://www.nber.org/papers/w20592 | 방법론 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(검증)**: 신규 무기·팩터 채택 임계 = **t>3.0** (t>2 금지) | 횡단면 요인 기준. 우리처럼 한 전략을 여러 파라미터로 시도한 경우엔 DSR/PBO가 더 적합 |
| 60 | 백테스트 없이(경로 시뮬레이션으로) 최적 매매 룰(익절·손절 임계)을 정하는 절차 | López de Prado & Bailey, "Determining Optimal Trading Rules without Backtesting", arXiv:1408.1159 — https://arxiv.org/pdf/1408.1159 | 방법론 | P2 | 서지만 | 09-16 04:4x | **가설(관리)**: TP/SL 격자 탐색 대신 OU 가정 하 해석적 산출 | 프로세스 가정 의존 |

## 주제 7. 이벤트·거시 (수치만으로 판단 가능한 영역)

| # | 주장(수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정/반증 |
|---|---|---|---|---|---|---|---|---|
| 61 | **표준화된 서프라이즈(실제−예상)/표준편차** 가 고빈도 환율의 조건부 평균에 점프를 만든다. 반응은 **비대칭**(악재 반응이 호재보다 큼) | Andersen, Bollerslev, Diebold, Vega (2003), "Micro Effects of Macro Announcements", AER 93(1) 38–62 — https://www.aeaweb.org/articles?id=10.1257/000282803321455151 · NBER w8959 https://www.nber.org/papers/w8959 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(이벤트)**: 이벤트 모듈은 LLM 없이 **표준화 서프라이즈 z = (actual−consensus)/σ** 만으로 방향·강도를 산출한다 + 악재 가중치 > 호재 | FX 1992–1998. 크립토 계수는 자체 추정 필요 |
| 62 | 예상 밖 **25bp 금리 인하 → 광범위 주가지수 약 +1%**, 주된 경로는 기대초과수익(리스크 프리미엄) 변화 | Bernanke & Kuttner (2005), "What Explains the Stock Market's Reaction to Federal Reserve Policy?", Journal of Finance 60(3) 1221–1257 — https://www.nber.org/papers/w10402 · https://www.federalreserve.gov/pubs/feds/2004/200416/200416pap.pdf | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(이벤트)**: 금리 서프라이즈 → 위험자산 방향의 부호·크기 앵커(25bp ↔ 1%) | 미국 주식·1990~2000년대. 크립토 민감도는 다름 |
| 63 | FOMC **발표 전 24시간에 미국 주식 평균 +49bp**(1994-09~2011-03), 연간 수익의 약 80%에 해당. 국채·MM선물에는 같은 현상 없음 | Lucca & Moench (2015), "The Pre-FOMC Announcement Drift", Journal of Finance — https://www.newyorkfed.org/research/staff_reports/sr512.html · https://papers.ssrn.com/sol3/papers.cfm?abstract_id=1923197 | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **가설(이벤트)**: FOMC 전일 위험자산 롱 편향 | **반증 있음**: "The disappearing pre-FOMC announcement drift", Finance Research Letters (2021) — https://www.sciencedirect.com/science/article/abs/pii/S1544612320315956 → 최근 표본에서 소멸 보고 |
| 64 | 비트코인: FOMC 성명 시각 **시간당 절대수익 평균 0.66% → 1.25%**(+0.59%p), 거래대금 **2.54배**. 발표 전일 +0.96%, 발표일 −1% 보고 | Nazaruk (2026), "Bitcoin's Reaction to U.S. FOMC and CPI Announcements", KSE 석사논문 — https://kse.ua/wp-content/uploads/2026/05/illia-nazaruk_268722_assignsubmission_file_nazaruk_final_thesis.pdf · "Scheduled FOMC statements and intraday macro event risk in cryptocurrency markets", FRL (2026) https://www.sciencedirect.com/science/article/abs/pii/S1544612326006021 | 실증 | P2(학위논문)/P1(FRL) | 검색 스니펫 | 09-16 04:4x | **계약(이벤트)**: FOMC/CPI 시각 = **변동성·비용 급등 창** → 신규 진입 정지 또는 사이즈 축소(방향 베팅 아님) | 다른 연구는 BTC 가격에 대한 FOMC·CPI 효과가 **미미**하다고 보고(아래 #65) → 방향 베팅 금지 |
| 65 | 비트코인 변동성은 미국 뉴스 항목의 **약 1/3**(CPI·소비자신뢰·주택착공·FOMC 금리결정 등)에 유의하게 반응하며 CPI·FOMC는 **발표 전부터** 변동성이 상승. 반면 가격 수준 효과는 미미하다는 연구도 있음 | "Exploring volatility reactions in cryptocurrency markets using intraday macroeconomic news analysis", IRFA (2025) — https://www.sciencedirect.com/science/article/pii/S1059056025006720 · "Do FOMC and macroeconomic announcements affect Bitcoin prices?", FRL (2019) https://www.sciencedirect.com/science/article/abs/pii/S154461231930159X | 실증 | P1 | 검색 스니펫 | 09-16 04:4x | **계약(이벤트)**: 이벤트는 **변동성 레짐 스위치**로 취급하고 방향 신호로 쓰지 않는다 | #64와 방향성 결론이 충돌(§충돌) |
| 66 | 거시발표 프리미엄(announcement premium) 문헌: FOMC·NFP·GDP·ISM·CPI/PPI 발표일에 체계적 초과수익이 집중 | Ai, Bansal 외, "Macroeconomic Announcement Premium", NBER w31923 — https://www.nber.org/system/files/working_papers/w31923/w31923.pdf | 실증 | P2 | 검색 스니펫 | 09-16 04:4x | **가설(이벤트)** | 미국 주식. 크립토 이전 미검증 |
| 67 | 고빈도 식별 관행: 발표 **−10분 ~ +20분(30분 창)** 수익으로 반응을 측정하고, 단위가 다른 지표는 서프라이즈를 표준화해 계수 비교 | KC Fed RWP 25-03 — https://www.kansascityfed.org/documents/10867/rwp25-03-anstedmanlusompa.pdf | 방법론 | P2 | 검색 스니펫 | 09-16 04:4x | **계약(이벤트)**: 이벤트 창 정의를 −10/+20분으로 고정하고 그 밖 구간은 이벤트 효과로 귀속하지 않는다 | 미국 주식 관행 |

## 주제 8. LLM의 자리 (무엇을 시키고 무엇을 금지할 것인가)

| # | 주장(수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정/반증 |
|---|---|---|---|---|---|---|---|---|
| 68 | 학습 컷오프 **이후** 헤드라인에서 GPT-4가 초기 시장반응을 포착해 **포트폴리오-일 적중률 약 90%**(거래 불가한 초기 반응 기준), 이후 드리프트도 유의하게 예측(특히 소형주·악재). 모델 크기가 클수록 예측력↑. **LLM 채택률이 오르면서 전략 수익은 감소** | Lopez-Lira & Tang, arXiv:2304.07619 (v6, 2025-10-28) — https://arxiv.org/abs/2304.07619 | 실증 | P2 | **초록(원문)** | 09-16 05:0x | **계약(LLM)**: LLM은 **뉴스→반응 방향 분류기**로만 쓰고, 그 신호의 수명이 짧다고 전제(감쇠 가정) | 90%는 "거래 불가한 초기 반응"에 대한 수치 — 실제 체결 가능 수익이 아니다. 오독 금지 |
| 69 | LLM 백테스트의 두 편향 분리: **look-ahead bias**(학습기간 내 결과를 이미 앎)와 **distraction effect**(기업 지식이 감성 측정을 방해). 학습기간 내에서는 **기업명을 익명화한 헤드라인이 원본보다 성과가 좋았다**(대형주에서 두드러짐) = distraction이 우세. 학습창 밖에서는 look-ahead 문제 미검출 | Glasserman & Lin (2023), arXiv:2309.17322 — https://arxiv.org/abs/2309.17322 | 실증 | P2 | **초록(원문)** | 09-16 05:0x | **계약(LLM)**: 프롬프트에서 **티커·기업명·코인명을 익명화**하고 수치·사실만 준다 | 크립토 5종목은 익명화해도 문맥으로 식별될 수 있음 → 효과 제한 |
| 70 | 룩어헤드를 구조적으로 제거하려면 **연대기적으로 일관된(cutoff 1999–2024) 사전학습 모델**이 필요하다는 접근 | He, Lv, Manela, Wu, "Chronologically Consistent LLMs", arXiv:2502.21206 — https://arxiv.org/html/2502.21206v1 | 방법론 | P2 | 검색 스니펫 | 09-16 04:4x | **계약(검증·LLM)**: **LLM을 과거 구간 백테스트에 쓰지 않는다**(우리는 섀도우=현재 시점 전진 검증만) — 이 제약을 정답지에 명문화 | 우리는 전진 섀도우라 이 함정에서 구조적으로 자유롭다 = 강점으로 기록 |
| 71 | end-to-end LLM 트레이딩 에이전트(FinCon·FinMem·TradingAgents·FinAgent·QuantAgent·FLAG-Trader)들이 보고한 Sharpe는 **배치 근거로 취급해선 안 된다**; 시간 무결성·실제 마찰·반사실 강건성·예측 캘리브레이션·수치 실행·다중에이전트 분해 6개 구조 검증을 통과해야 한다. "언어적 확신은 거래 가능한 확률이 아니다" | Ye 외 (2026-05-16), "The Alpha Illusion", arXiv:2605.16895 — https://arxiv.org/html/2605.16895v1 | 포지션 논문 | P2 | **초록(원문)** | 09-16 05:0x | **계약(LLM)**: LLM 산출은 **확률로 취급 금지** — 결정론적 클램프 통과 후에만 효력(현행 §3 안전 아키텍처의 외부 근거) | 포지션 논문(실증 아님). 다만 우리 설계 방향과 일치 |
| 72 | LLM 금융지식은 **기업 규모·최신성에 강하게 편향**(1995년 소형·오래된 기업 매출 정답률 6.32% 수준까지 하락, 대형·최신일수록 환각률 상승). StockBench(2025-03~07 DJIA)에서 **대부분의 LLM 에이전트가 buy-and-hold를 못 이김** | 위 #71 논문 내 인용 — https://arxiv.org/html/2605.16895v1 | 2차 인용 | P2 | 초록/본문 요약(원 StockBench 논문 미확인) | 09-16 05:0x | **계약(LLM)**: LLM에 **가격·수치 판단을 시키지 않는다**(사실 추출·분류만) | 2차 인용 — StockBench 원문 미확인 |
| 73 | 형식 제약(JSON/XML 강제)은 LLM 추론 성능을 유의하게 떨어뜨리고, **제약이 엄격할수록 열화가 커진다** | Tam 외 (2024), "Let Me Speak Freely?", arXiv:2408.02442 (EMNLP 2024) — https://arxiv.org/abs/2408.02442 | 실증 | P2 | **초록(원문)** | 09-16 05:0x | **계약(LLM)**: 스키마 강제는 유지하되 **추론→결론 2단(자유서술 후 스키마 변환)** 으로 분리 | "10–15% 열화", "최대 27%p" 같은 수치는 **2차 블로그 주장**이며 초록에 없다 → 수치 인용 금지 |
| 74 | JSONSchemaBench: 실제 JSON 스키마 10K개로 6개 제약 디코딩 프레임워크(Guidance·Outlines·llama.cpp·XGrammar·OpenAI·Gemini)를 **효율·커버리지·품질** 3축으로 평가 | Geng 외 (2025), arXiv:2501.10868 — https://arxiv.org/abs/2501.10868 | 벤치마크 | P2 | **초록(원문)** | 09-16 05:0x | **계약(LLM)**: 스키마 준수는 프레임워크에 위임하되 **스키마 복잡도를 낮게 유지**(enum + 얕은 필드) | 프레임워크별 커버리지 차이 수치는 본문에 있음(미확인) |
| 75 | 금융 뉴스 구조화 추출: **LLM 특징 + FinBERT 조합이 7개 이벤트 유형 전부에서 FinBERT 단독을 능가**. 단, LLM 단독은 표준화된 실적 언어에서 FinBERT에 열세(격차 0.15~0.33). 원핫 인코딩 로지스틱 회귀에서는 LLM 특징 F1 0.330 vs FinBERT 0.230 | "Beyond Sentiment: Structured Information Extraction from Financial News", arXiv:2607.28496 — https://arxiv.org/html/2607.28496 | 실증(프리프린트) | P2 | 검색 스니펫 | 09-16 04:4x | **계약(LLM)**: LLM의 자리 = **이벤트 유형·대상·위험도 구조화 추출**, 감성 점수 자체는 소형 전용모델이 더 나을 수 있음 | 프리프린트. 주식 뉴스 기준 |
| 76 | FinBERT는 FinancialPhraseBank에서 88–97% 정확도/0.88–0.96 Macro-F1 수준, GPT-4 계열은 약 90–93%지만 문서당 비용 300–500배·지연 20–40배라고 보고됨 | 검색 요약이 종합한 복수 출처(FinBERT 원 논문 미확인) — https://arxiv.org/pdf/2410.01987 · https://arxiv.org/pdf/2509.12638 | 2차 종합 | **P3** | 검색 스니펫(원 논문 미확인) | 09-16 04:4x | **가설(LLM)**: 단문 분류는 소형 전용모델(로컬)로, 장문·구조화 추출은 LLM으로 역할 분담 | 수치의 원 출처가 불명확 → 비교 수치는 정답지에 박지 말 것 |
| 77 | FinLlama(Llama2-7B 파인튜닝)가 FinBERT 대비 누적수익 44.7% 초과, Sharpe 상승·연변동성 하락 보고 | "FinLlama: Financial Sentiment Classification for Algorithmic Trading", arXiv:2403.12285 — https://arxiv.org/pdf/2403.12285 | 실증(프리프린트) | P2 | 검색 스니펫 | 09-16 04:4x | **가설** | 백테스트 기반 수익 주장 → #71 기준으로는 배치 근거 아님 |

---

## 정답지에 넣을 산식·파라미터 후보 (출처 번호 표기)

**사이징**
1. `maximize E[log(1 + f·r)] s.t. P(drawdown ≥ D) ≤ ε` — 드로다운 확률 제약 Kelly. 볼록 근사 + 위험회피 파라미터 1개로 성장↔드로다운 조절. [#20] (바운드 수식은 본문 확인 후 확정 — 현재 **미확인**)
2. `w_t ∝ (D_max − D_t)` — 고점 대비 쿠션 비례 노출. 계좌 일손실 킬 대신 연속 축소. [#25]
3. `notional_t = target_vol / σ̂_t × equity` — 변동성 타게팅(위험자산 계열에서 Sharpe 개선, 전 자산군 꼬리 완화). [#26]
4. `f_used = k(N, σ̂) × f_Kelly`, `k<1`이고 표본 수 N↓·추정분산↑일수록 k↓ — 추정오차 축소계수. [#23][#24]
5. 상한: **풀 Kelly 금지, fractional ≤ 0.5 기본**. [#22]

**셋업·진입**
6. 스윕 셋업 조건 = `라운드/스윙 레벨 너머 스톱 클러스터 추정` ∧ `관통 후 레인지 내부 재수용` — 클러스터 존재만으로는 신호 아님. [#10][#11][#12]
7. 돌파 수용 조건 = `돌파 봉 거래량/평균 ≥ c` (c는 우리 데이터로 추정, 외부 "2배" 수치는 P4라 미채택). [#19 함정]
8. 미장 일중: `sign(첫 30분 수익)` → 마감 30분 방향, 고변동성·고거래량·거시발표일 가중. [#5][#6]
9. 대형 코인(CORE_SYMBOLS)에서는 **추세·지속 우선, 레인지 평균회귀 무기 신설 보류**. [#13][#14]
10. 추세 무기 파라미터 출발점: **Donchian 다기간 앙상블 + 변동성 사이징**. [#9]

**관리(스톱·목표)**
11. 손절 정당화 조건 = `해당 레짐의 자기상관 ρ > 0` — 레인지 레짐에서 타이트 스톱은 기대값을 깎는다. [#29]
12. 스톱 배치 금칙: **라운드넘버 바로 너머 금지**(스톱 클러스터 지대). [#10][#11]
13. 스톱·목표 갱신 근거 = **MFE/MAE 분포 + 도달 소요시간 분포**(우리 섀도우 원장), 사후 최적화 방지를 위해 표본 외 창으로 검증. [#34]
14. 부분익절은 기본 off. 켤 경우 비중은 ≥50% 후보. [#35][#36]

**집행**
15. `Δp ≈ β · OFI / depth` — 슬리피지·스윕 확인의 정량화(β는 심볼별 자체 추정). [#47]
16. 충격 ≈ `σ · (Q/V)^{1/2}` — 분할 집행 필요 여부 판정. [#48]
17. 최소 목표(비용 하한): `TP_min > 2×(taker_fee) + effective_spread + expected_slippage + funding_cost×holding_time` — **실효 스프레드는 외부 수치 대신 자체 체결 로그로 측정**. [#49][#51][#52][#46]
18. 정시·15/30/45분 경계 직후 1분은 비용 급증 구간으로 별도 취급. [#41]

**검증(M 사다리)**
19. M1 게이트 = `DSR > 0.95` (시도 횟수 N 기록 필수). [#54]
20. M1 보조 = `PBO < 0.5` (CSCV). [#55]
21. M2/M3 관찰기간 = `MinTRL(왜도·첨도 반영)` 계산값. [#56]
22. 분할 = **CPCV(purge + embargo)**, 워크포워드 단일 경로는 보조. [#57][#58]
23. 신규 팩터·무기 채택 임계 = `t > 3.0`. [#59]
24. 모든 성과는 **비용 차감 + 롱/숏 분해**로 보고. [#50]

**이벤트**
25. `z = (actual − consensus) / σ_surprise` — 표준화 서프라이즈. 악재 가중치 > 호재. **LLM 불필요 영역**. [#61]
26. 이벤트 창 = 발표 **−10분 ~ +20분**. [#67]
27. 금리 서프라이즈 앵커: 예상 밖 −25bp ↔ 주가 +1%(미국 주식 기준, 크립토 계수는 자체 추정). [#62]
28. CPI/FOMC 시각 = **변동성 레짐 스위치(신규 진입 축소·정지)**, 방향 베팅 금지. [#64][#65]
29. funding/basis 확대 = 청산 위험 레짐 상승 → 사이즈 축소. [#45]
30. 청산 캐스케이드 경보 후보 = **테이커 주문흐름 분산 압축 + 레버리지(OI)** (집단 지표, 개별 예측기 아님). [#44]

**LLM**
31. 역할 = **이벤트 구조화 추출·분류만**. 가격·확률·사이즈 판단 금지. [#71][#72][#75]
32. 프롬프트 = 티커·코인명 익명화 + 수치 사실만. [#69]
33. 출력 = 얕은 스키마 + enum, **자유서술 → 스키마 변환 2단** 구조. [#73][#74]
34. LLM을 과거 구간 백테스트에 사용하지 않는다(전진 섀도우 전용). [#70]

---

## 반증·미확인

**(A) 찾으려 했으나 학술 근거를 못 찾은 것**
1. **추세 눌림 재개(pullback continuation)의 직접적 학술 실증** — "pullback vs breakout 진입 비교"는 검색 결과 전부 실무자 블로그(P3/P4)뿐이었다. 가장 가까운 학술 결과는 오히려 반대 방향이다: "buy the dip"은 S&P500 1965–2025의 196개 변형에서 추세추종 대비 Sharpe가 평균 0.20 낮고 추세추종과 상관 −0.14 (AQR Alternative Thinking 2025 Q4, https://www.aqr.com/-/media/AQR/Documents/Alternative-Thinking/AQR-Alternative-Thinking---Hold-the-Dip.pdf, P2, 확인 범위: 검색 스니펫; 학술판 Bonini, Shohfi, Simaan, "Buy the dip?", European Financial Management 2024, https://onlinelibrary.wiley.com/doi/10.1111/eufm.12465, 확인 범위: 서지만). **정답지 반영 제안: "눌림 진입"을 검증된 엣지로 쓰지 말고 가설로 강등하거나, 추세 정렬 필터를 반드시 얹은 형태로만 테스트.**
2. **피라미딩(불타기)의 평균단가·보호선·기대 로그성장 변화에 관한 학술 수식** — 미발견. 실무 자료(P3/P4)만 존재. [#28]
3. **본전(BE) 이동의 기대값 영향**에 관한 직접 실증 — 미발견(확인한 범위: 트레일링 스톱·부분청산 검색 2회). MFE/MAE 분포로 자체 산출해야 한다.
4. **크립토 perp의 심볼별 실효 스프레드·슬리피지 bp 실측 학술 수치** — 자료마다 자릿수가 달라 인용 불가(#52). 자체 측정 필요.
5. **변동성 수축→확장(NR7·squeeze)의 학술 실증** — 검색 결과가 전부 실무 블로그였다. 변동성 군집(Mandelbrot 1963, Cont 2001)은 표준 문헌이지만 **이번 세션에서 URL을 수집하지 못했으므로 인용하지 않는다**(확인 범위: 미수집).
6. **국장(KOSPI) 개별주 일중 셋업 실증** — 지수 레벨 연구(#6)만 확인. 개인 수급 45% 통계는 스니펫 수준.

**(B) 서로 충돌하는 결과**
1. **크립토 단기 반전 vs 모멘텀**: 대형=모멘텀/소형=반전(#13), 소형·저유동에 반전 집중(#14) vs 주 단위 평균회귀 미발견 보고와 비대칭 평균회귀 존재(#15). → 우리 5개 대형 심볼에서는 **평균회귀 무기의 기대 엣지가 낮다**는 쪽이 다수설.
2. **FOMC/CPI의 크립토 가격 효과**: 발표 전일 +0.96%·발표일 −1%(#64) vs 가격 효과 미미(#65). **변동성 효과는 양쪽 다 인정**. → 방향 베팅 기각, 변동성 레짐 스위치만 채택.
3. **pre-FOMC drift**: Lucca & Moench의 +49bp(#63) vs "disappearing pre-FOMC drift"(2021). → 최근 표본에서 소멸 가능 → 채택 보류.
4. **레짐 모델의 표본 외 성과**: Sharpe −1.65 실패(#37) vs Sharpe 0.83 성공(#38) vs Hurst 페어선택 일관 우수(#39). → 레짐은 **사이즈 축소용**으로만, 방향 신호로는 쓰지 않는다.
5. **손절의 가치**: 랜덤워크에서는 항상 기대수익 감소(#29) vs 크립토 실증에서 10~30% 손절이 Sharpe 개선(#30·#31). → 모순이 아니라 **레짐 조건부**(모멘텀 존재 여부)로 정리됨.
6. **기술적 룰 수익성**: 데이터스누핑 보정 후 표본 외 소멸(#16) vs 크립토에서 비용 차감 후에도 유의(#51 일부·#9). → 코인·빈도·표본별로 엇갈림. 우리 판정은 DSR/PBO(#54·#55)로만.
7. **LLM 뉴스 신호**: 적중률 ~90%·드리프트 예측(#68) vs 보고된 알파는 배치 근거가 아님(#71)·대부분 buy&hold 미달(#72). → **분류기로만 채택, 수익 주장은 기각**.

**(C) 확인 실패로 남은 접근 제약**
- SSRN(papers.ssrn.com) 초록 페이지는 WebFetch에서 **HTTP 403**으로 전부 차단됨(#7·#9·#30·#54 등) → 해당 행은 검색 스니펫 등급으로만 기재.
- ScienceDirect 초록도 403(#30).
- PDF 다수(NBER w20439, Stanford robust_kelly, Reading CentAUR)는 FlateDecode/봇 차단으로 본문 추출 실패.
- 위 출처들의 **수치는 원문 재확인 전까지 정답지에 확정 파라미터로 넣지 않는다**.
