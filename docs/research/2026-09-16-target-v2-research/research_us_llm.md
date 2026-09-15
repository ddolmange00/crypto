# 미장 자동매매 정답지 재료 + LLM 배치 계약 근거 — 수집 원장

역할: research / source-scout · 수집 세션 2026-09-15T19:40~20:20Z (KST 2026-09-16 04:40~05:20)
등급: P1 = 동료심사·공식문서·거래소/SEC/FINRA/지수사 · P2 = 워킹페이퍼·학위논문·저명 실무서 · P3 = 실무자 글·영상 · P4 = 익명 게시
원칙: 등급보다 강한 동사를 쓰지 않는다. 표의 "규칙/주장"은 출처가 말한 것이고, 우리 시스템의 판정이 아니다.

---

## 0. 중복 확인 (먼저 수행)

| 기존 자산 | 경로 | 이번 조사와의 관계 |
|---|---|---|
| STOCKBOT V3 구현 지도 9종(시장분석·스캔·시나리오·진입/사이징·포지션관리·안전/전략카탈로그·측정학습·전략상세 S01~S10·실행 substrate) | `C:/Users/ddolm/aibrain/domains/invest/stocks/auto-trading/*.md` (총 약 191KB) | **중복 영역 존재**. S01=INTRADAY_ORB, S02=VWAP_RECLAIM, S05=MOMENTUM_CHASE, S07=EVENT_GAP_FILL, S08=EVENT_CONTINUATION 이 이미 선언돼 있고 manage 값(tp1 1.0R/40%·tp2 2.0R/50%·trail 1.0R·arm_r 0.35)도 적혀 있다. 단 그 문서는 **"우리 코드가 무엇을 하는가"의 설명서**이며 **외부 근거(논문·규정 URL)는 거의 없다**(자체 표기: "대부분 미검증 이론 prior"). |
| 주식 백과 표지 | `C:/Users/ddolm/aibrain/domains/invest/stocks/README.md` | TradingAgents·FinceptTerminal 등 멀티에이전트 스택 목록은 이미 있음 → 이번 §LLM 계약에서 중복 수집하지 않음 |
| — | — | **이번 산출의 고유 가치** = ① 시장 규격의 1차 출처 URL ② 이벤트 반응의 수치 근거 ③ LLM 계약(구조화 출력·룩어헤드)의 1차 근거 ④ 영상 자막 원문 기반 플레이북 8칸 번역 |

---

## 1. 주제별 표

### 1-A. 시장 규칙 (공식) — 정답지 "시장 규격" 층

| # | 규칙/주장 (수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 정답지 반영 제안 | 함정 |
|---|---|---|---|---|---|---|---|---|
| 1 | LULD Tier 1 = S&P500 + Russell 1000 + 선정 ETP, Tier 2 = 그 외 NMS(권리·워런트 제외). 밴드: $3.00 초과 Tier1 5% / Tier2 10%, $0.75~$3.00 = 20%, $0.75 미만 = min($0.15, 75%) | LULD Plan 공식 사이트, https://www.luldplan.com/ | 규정 | P1 | 사이트 본문 직접 인용 | 2026-09-15T19:45Z | 시장 규격: 심볼별 tier·밴드 테이블을 config로 고정. 밴드 근접 시 신규 진입 금지 게이트 | tier 판정은 지수 편입에 연동 → 리컨스티튜션(#20)마다 갱신 필요 |
| 2 | 밴드는 **정규장 마지막 25분(15:35~16:00 ET)** 에 Tier1 전 종목 및 $3 미만 Tier2에 대해 **2배**로 확대 | 같은 출처 | 규정 | P1 | 인용문 "Price Bands are doubled during last 25 minutes…" | 2026-09-15T19:45Z | 시장 규격: 15:35 이후 변동성 레짐 플래그 | 우리 쪽 "파워아워" 플레이북(#39·#40)과 시간대가 겹침 |
| 3 | Limit State 진입 후 **15초** 내 해소 안 되면 상장거래소가 **5분 거래정지**(추가 5분 연장 가능). 기준가 = 직전 **5분간 체결 산술평균** | 같은 출처 | 규정 | P1 | 인용문 4건 | 2026-09-15T19:45Z | 시장 규격: halt 상태를 1급 상태로 모델링(체결·주문 무효화 처리) | 정지 재개 시 슬리피지 급증 — 재개 직후 진입 금지 규칙 필요 |
| 4 | 시장 전체 서킷브레이커(MWCB) = 전일 S&P500 종가 대비 **7% / 13% / 20%** (Level 1/2/3) | NYSE Trading Information, https://www.nyse.com/markets/nyse/trading-info | 규정 | P1 | 페이지에 3개 수치·기준 명시. **정지 시간·15:25 컷오프는 이 페이지에 없었다(미확인)** | 2026-09-15T19:50Z | 시장 규격: 3단계 전역 킬 조건 | SEC investor.gov 원문은 403으로 미취득 → 정지 시간(15분)·15:25 규칙은 **추가 확인 필요** |
| 5 | 정규장 09:30~16:00 ET. NYSE Arca 프리 개시 **02:30 ET**, NYSE American/National 프리 **06:30 ET**, late session **20:00 ET**까지 | 같은 출처 | 규정 | P1 | 페이지 본문 | 2026-09-15T19:50Z | 시장 규격: 세션 달력 | 브로커별 실제 지원 시간은 다름(#53) |
| 6 | Nasdaq 프리마켓 04:00~09:30 ET, 애프터 16:00~20:00 ET. 일부 브로커는 24x5(오버나이트) 제공 | 검색 요약(Fidelity/Schwab/Nasdaq 페이지들) | 실무 | P3 | 검색 결과 요약만, 원문 각 페이지 미열람 | 2026-09-15T19:52Z | 시장 규격 후보 — **1차 출처로 재확인 필요** | 프리마켓 유동성은 정규장과 질적으로 다름(호가 스프레드·체결) |
| 7 | Reg SHO Rule 201: 전일 종가 대비 **장중 10% 하락** 시 발동, 해당일 잔여시간 + **익일**까지 NBB 초과가에서만 공매도 허용. 이미 발동 중 재차 10% 하락 시 재발동 | SEC Div. of Trading and Markets FAQ, https://www.sec.gov/rules-regulations/staff-guidance/trading-markets-frequently-asked-questions-7 (검색 요약 경유) | 규정 | P1(출처)·P2(경유) | 검색 요약. **SEC FAQ 원문 직접 열람 안 함** | 2026-09-15T19:48Z | 시장 규격: SSR 플래그 → 숏 진입 로직의 하드 게이트 | 롱 전용이면 무관하나, SSR 발동 자체가 "당일 -10%" 이벤트 신호 |
| 8 | **PDT 규칙 폐지**: FINRA Regulatory Notice 26-10(2026-04-20)은 Rule 4210의 day-trade 카운트 기반 "pattern day trader" 지정과 **$25,000 최소자기자본**을 전면 삭제하고 **intraday margin deficit** 기준으로 대체. 시행 **2026-06-04**, 이행 유예 **2027-10-20**까지 | FINRA Regulatory Notice 26-10, https://www.finra.org/rules-guidance/notices/26-10 | 규정 | P1 | 공지 원문 fetch, 시행일·유예기간·문구 확인 | 2026-09-15T19:55Z | 시장 규격: **"4회/5영업일" 카운터 설계 불필요**. 대신 일중 마진 익스포저 모니터 | 기존 문헌·영상(#43 Ross Cameron)은 전부 구 규칙 전제 — 옛 자료를 그대로 옮기면 오설계 |
| 9 | 결제주기 **T+1** (Rule 15c6-1 개정, 2024-05-28 시행). 주식·ETF·회사채·지방채 등 | 검색 요약(White&Case·FINRA·SEC risk alert) | 규정 | P1(출처)·P2(경유) | 요약만 | 2026-09-15T19:56Z | 시장 규격: 현금계좌 회전율 모델(당일 매도대금은 익영업일 결제) | 현금계좌 데이트레이딩은 T+1이라도 미결제금 재사용 제한 존재(#44 영상이 이 제약을 실제로 겪음) |
| 10 | SEC Section 31 수수료율 FY2026 = **$20.60 / 백만달러** 매도대금, **2026-04-04** 발효 (직전 $0.00에서 인상) | SEC Fee Rate Advisory 2026-2 / Federal Register 2026-04233 (검색 요약 경유) | 규정 | P1(출처)·P2(경유) | 요약만, 원문 미열람 | 2026-09-15T19:58Z | 시장 규격: 매도 측 비용 = notional × 20.6e-6 | 연 1회 이상 변경 → config 값 + 갱신 알림 |
| 11 | FINRA TAF = 커버드 주식 **매도 1주당 $0.000166**, 1거래당 **최대 $8.30**. 채권 $0.00105/bond(최대 $1.05), 옵션 $0.00279/계약. 매도 측에만 부과 | FINRA By-Laws Schedule A §1, https://www.finra.org/rules-guidance/rulebooks/corporate-organization/section-1-member-regulatory-fees | 규정 | P1 | 원문 fetch, 수치 3종 인용 | 2026-09-15T20:02Z | 시장 규격: 비용 모델 = 커미션 + Sec31 + TAF + 스프레드 + 슬리피지 | $8.30 캡 때문에 대량주문에서는 실효 요율이 체감됨 — 선형 가정 금지 |
| 12 | Russell 2026: rank day **4/30**, 예비 리스트 5/22, lock-down 6/8, **6/26 종가 후 확정**, 6/29 개장부터 신지수. 2026년부터 **반기(6월·12월) 리컨** 전환, 12월분은 12/11(둘째 금요일) | FTSE Russell 보도자료, https://www.lseg.com/en/media-centre/press-releases/ftse-russell/2026/russell-reconstitution-2026-schedule + FAQ PDF | 지수사 공식 | P1 | 보도자료·FAQ 두 건 교차 | 2026-09-15T20:05Z | 시장 규격(달력): 6/26·12/11 = 강제매매 이벤트일. 해당일 종가 근처 별도 레짐 | 2026이 반기 전환 첫 해 → 과거 백테스트의 "연 1회" 가정과 불일치 |
| 13 | S&P 500 / Nasdaq-100 분기 리밸런스는 3·6·9·12월 **셋째 금요일** 발효(옵션 만기일과 동일 = quadruple witching) | RS Fund Management 리밸런스 캘린더, https://rsfundmanagement.com/index_rebalance.html | 실무 집계 | P3 | 집계 페이지. **S&P DJI 공식 방법론 원문 미확인** | 2026-09-15T20:05Z | 시장 규격(달력): 셋째 금요일 종가 대량체결 | 집계 사이트 자체가 "공식 스케줄로 확인하라"고 명시 — P1 재확인 필요 |

### 1-B. 이벤트 반응 실증 — 정답지 "이벤트 규칙" 층

| # | 규칙/주장 (수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 반영 제안 | 함정 |
|---|---|---|---|---|---|---|---|---|
| 14 | PEAD 고전 추정: 호재(악재) SUE 종목이 **60거래일 약 +2%(−2%)** 드리프트 (Bernard & Thomas 1989) | Fink(2020) "A Review of the PEAD" 워킹페이퍼, https://static.uni-graz.at/fileadmin/sowi/Working_Paper/2020-04_Fink.pdf (검색 요약 경유; PDF 본문은 바이너리로 추출 실패) | 서베이 | P2 | **요약만. 원문 수치 직접 대조 실패** | 2026-09-15T20:00Z | 이벤트 규칙: 실적 서프라이즈 후 D+1~D+60 보유 후보 | 아래 #15와 충돌 — 최신 표본에서 약화 |
| 15 | 고전 SUE 기반 PEAD는 **최근 표본에서 0으로 수렴**. 텍스트 기반 서프라이즈(SUE.txt)는 전통 SUE 대비 이상수익 연관이 **2배 이상** (표본 2010Q1~2019Q4) | "PEAD.txt: Post-Earnings-Announcement Drift Using Text", JFQA, https://www.cambridge.org/core/services/aop-cambridge-core/content/view/5EB217BB68B5FB054FE38541BAAC4679/S0022109022001181a.pdf | 동료심사 | P1(출처)·P2(경유 요약) | 요약만 | 2026-09-15T20:00Z | 이벤트 규칙: **"숫자 서프라이즈만으로 드리프트를 먹는다"는 가정 금지**. 텍스트(가이던스 문구) 축이 필요 → LLM 배치의 유일한 실증 근거 | 이 논문 자체가 LLM/텍스트 기반이라 룩어헤드 논쟁(#33~#35) 대상 |
| 16 | 지수 편입 효과 소멸: S&P500 신규편입 이상수익이 1990년대 평균 **+7.4%** → 최근 10년 **+0.3%**. 제외 효과도 2010~2020 **−0.1%** 수준 | Greenwood & Sammon, "The Disappearing Index Effect", Journal of Finance 2025-04 / NBER WP 30748, https://www.nber.org/system/files/working_papers/w30748/w30748.pdf | 동료심사 | P1(출처)·P2(경유 요약) | 검색 요약. 원문 PDF 미열람 | 2026-09-15T20:01Z | 이벤트 규칙: **지수 편입 매수 플레이북 채택 금지**(또는 최하위 우선순위) | 구 교재·유튜브는 아직 +5~7%를 가르침 → 옛 지식 그대로 코딩하면 손실 |
| 17 | M&A: 타깃 3일 CAR 평균 **약 +16%**, 인수사는 0과 통계적으로 구분 안 됨 (Andrade·Mitchell·Stafford 2001, 4,000건+ 1973~1998) | 검색 요약(eventstudy.de 등 경유) | 동료심사 | P1(출처)·P2(경유) | 요약만 | 2026-09-15T20:01Z | 이벤트 규칙: M&A 타깃 = 갭 후 **레인지 고착**(딜 스프레드), 모멘텀 플레이북 부적합 | "인수사 숏" 일반화는 근거 약함(0과 구분 안 됨) |
| 18 | 임상시험 결과 이벤트: 발표일 중위 CAR **+0.8%(긍정) / −2.0%(부정)**, 익일 **+0.4% / −1.7%** (대형 바이오파마 표본) | PMC3737210, https://www.ncbi.nlm.nih.gov/pmc/articles/PMC3737210/ (검색 요약 경유) | 동료심사 | P1(출처)·P2(경유) | 요약만 | 2026-09-15T20:03Z | 이벤트 규칙: **대형주 바이오 이벤트는 수익률이 작다** | 소형주 PDUFA에서 "하루 40~200%"라는 주장은 P3 블로그 근거(#19) — 대형주 통계와 섞지 말 것 |
| 19 | PDUFA일 종목이 하루 **40~200%+** 움직인다 / AdCom 권고를 FDA가 **75~80%** 따른다 | biotechsign.com, dansfera.com 등 업계 블로그 | 실무 | P3 | 검색 요약 | 2026-09-15T20:03Z | 이벤트 규칙: 소형 바이오 = "고변동 종목" 버킷 태깅 근거 | 수치 원 출처 불명 — **정답지에 숫자로 쓰지 말고 "고변동 태그"로만** |
| 20 | 8-K: Lerman & Livnat — 신·구 모든 항목(item)이 이벤트일·접수일 주변에서 **비정상 거래량·수익률 변동성**과 연관, 일부 항목은 접수 후 드리프트 | Lerman & Livnat, "The New Form 8-K Disclosures", Review of Accounting Studies, https://pages.stern.nyu.edu/~jlivnat/f8k%20current.pdf | 동료심사 | P1(출처)·P2(경유) | 요약만 | 2026-09-15T20:04Z | 이벤트 규칙: 8-K item code를 1차 라우팅 키로 | 방향(±)이 아니라 **변동성**이 확인된 것 — 방향 예측 근거로 쓰지 말 것 |
| 21 | item code는 이벤트 분류로 불충분: 2.02·7.01·8.01은 이질적 내용이 섞이고, **가장 반응 큰 유형이 catch-all 8.01에 몰려 있음**. item 5.02 안에서도 CEO 이탈 1.32 vs 일상적 임원선임 1.06으로 반응 차이 | "Grounded Event Extraction from SEC 8-K Filings with a Fine-Grained Taxonomy", arXiv 2607.08346, https://arxiv.org/html/2607.08346 | 프리프린트 | P2 | 검색 요약 | 2026-09-15T20:04Z | **LLM 계약의 핵심 근거**: item code로 못 가르는 하위 유형 분류 = LLM이 할 일 | 수치(1.32/1.06)의 단위는 요약에 없음 — 인용 시 단위 미확인 표기 |

### 1-C. 거시 서프라이즈 → 섹터/ETF — 정답지 "이벤트 규칙(거시)" 층

| # | 규칙/주장 (수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 반영 제안 | 함정 |
|---|---|---|---|---|---|---|---|---|
| 22 | FOMC 타깃금리 **서프라이즈**만 주가를 움직이고 예상분은 안 움직인다. 10bp 서프라이즈 → 발표 후 **5분** 주가 **−46bp**. 변동성 효과는 최소 1시간 지속 | Chulia-Soler·Martens·van Dijk, "The Effects of Federal Funds Target Rate Changes on S&P100…", http://hdl.handle.net/1765/10610 | 동료심사 | P1(출처)·P2(경유 요약) | 요약만 | 2026-09-15T20:10Z | **결정적 판정식의 뼈대**: 행동 = f(실제 − 예상), 레벨 아님. 반응 창 = 발표 +5분 | 표본이 구형(S&P100, 2000년대) — 현재 계수 재추정 필요 |
| 23 | 같은 논문: 비대칭성. 호재(예상보다 인하) 5분 평균 **+12.2bp**, 악재(예상보다 인상) **−21.1bp**. 섹터 크기 순 = IT·금융·경기소비·통신 > 유틸·에너지·헬스케어 | 같은 출처 | 동료심사 | P1/P2 | 요약만 | 2026-09-15T20:10Z | 이벤트 규칙: 악재 반응 > 호재 반응 → 숏/회피 임계를 롱보다 낮게 | 3.6bp 서프라이즈(평균 절대치) 기준 −18.0bp vs +5.8bp — 소규모 서프라이즈에서 비대칭 큼 |
| 24 | 서프라이즈 **100bp 인상 → S&P500 당일 −2.48%** (95% CI −3.99~−0.97). 섹터: IT **−3.30%**, 금융 −2.87%, 유틸·필수소비·헬스케어는 미미(유틸은 유의하지 않음) | Verma & Unger (Jönköping 석사논문, 2025), http://urn.kb.se/resolve?urn=urn%3Anbn%3Ase%3Ahj%3Adiva-68994 | 학위논문 | P2 | 요약만 | 2026-09-15T20:10Z | 이벤트 규칙: 섹터 계수 테이블 초안(방향·상대크기) | 학위논문 = P2. 계수를 그대로 쓰지 말고 우리 데이터로 재추정 |
| 25 | 2년물 금리변화(=정책 서프라이즈 대용) 대비 섹터 ETF 고유반응: **XLF만 모든 모형에서 유의한 양(+)** (narrow window 계수 +0.125, wide +0.067, robust +0.050). XLY는 조건부 음(−0.037), XLK는 모형 의존적(강건성 없음) | Olsson Bergqvist (Mälardalen 학위논문, 2008~2025, FOMC 147회), https://mdu.diva-portal.org/smash/get/diva2:2073379/FULLTEXT01.pdf | 학위논문 | P2 | 요약만 | 2026-09-15T20:10Z | 이벤트 규칙: **금리 서프라이즈 → XLF 롱** 1개만 "고유반응"으로 취급, 나머지는 시장베타로 설명 | S&P500 통제 전에는 부호가 뒤집힘 — **시장 통제 없는 섹터 규칙은 가짜** |
| 26 | CaixaBank 분석: S&P500 11개 섹터 중 **6개(기술·경기소비·필수소비·금융·유틸·부동산, 지수의 65%)** 가 통화정책 서프라이즈에 민감. 금융만 **양(+)** 민감도, 나머지 5개는 음(−) | CaixaBank Research, https://www.caixabankresearch.com/en/economics-markets/financial-markets/us-monetary-policy-and-stock-market-performance | 기관 리서치 | P2 | 요약. 방법(24개월 롤링 회귀, 2000~2023) 명시됨 | 2026-09-15T20:10Z | 이벤트 규칙: 섹터 민감도는 **시변** → 롤링 추정 필수, 상수 테이블 금지 | "민감도는 항상 있는 게 아니다"라고 출처가 직접 경고 |
| 27 | 실업(NFP) 뉴스: 실업 증가는 **호황기엔 주식에 호재, 침체기엔 악재** (Boyd·Hu·Jagannathan 2005). 메커니즘 = 호황기엔 금리 뉴스로, 침체기엔 현금흐름 뉴스로 해석됨 | 검색 요약(Law·Yaron 워킹페이퍼 등 경유) | 동료심사 | P1(출처)·P2(경유) | 요약만 | 2026-09-15T20:11Z | **결정적 판정식에 레짐 스위치 필수**: NFP 규칙 = f(서프라이즈 부호, 경기국면) | "좋은 숫자 = 호재" 단순 규칙은 침체국면에서 부호가 뒤집힘 |
| 28 | CPI: 2021~2025 고인플레 국면에서 S&P500 반응이 **비대칭** — 디스인플레 신호에 훨씬 크게 보상, 인플레 신호엔 덜 처벌 | Applied Economics Letters (2026), https://www.tandfonline.com/doi/full/10.1080/13504851.2026.2624038 | 동료심사 | P1(출처)·P2(경유) | 요약만 | 2026-09-15T20:09Z | 이벤트 규칙: CPI 판정식에 국면(고인플레/정상) 축 + 비대칭 계수 | 표본이 특정 레짐(2021~2025) — 레짐 밖 일반화 금지 |
| 29 | CPI·core CPI·PPI 서프라이즈는 발표 1분 내 선물 거래량을 **2~3만 계약** 늘리는 데 그쳐 고용지표보다 반응이 작다 | CME Group Economic Research, https://www.cmegroup.com/insights/economic-research/2025/economic-indicators-that-most-impact-markets.html | 거래소 리서치 | P1 | 검색 요약 | 2026-09-15T20:09Z | 이벤트 규칙: 이벤트 **중요도 랭킹**(고용 > CPI)을 사이징에 반영 | 거래량 ≠ 가격영향. 크기 비교 근거로만 |
| 30 | pre-FOMC 드리프트: 1994년 이후 발표 **직전 24시간** 미국 주식 초과수익이 크며, 17년간 **미국 주식 리스크프리미엄의 80% 이상**을 설명. 발표일 초과수익은 비발표일의 30배 이상 | Lucca & Moench, NY Fed Staff Report 512, https://www.newyorkfed.org/research/staff_reports/sr512.html | 중앙은행 워킹페이퍼 | P1 | 검색 요약. **"49bp" 수치는 이번 검색에서 확인 못 함** | 2026-09-15T20:11Z | 이벤트 규칙: FOMC 전일 오후~발표 전 롱 바이어스 후보 | 발견 이후 표본에서 소멸 여부 논쟁 있음(#31) — 반드시 최근 표본 재검증 |
| 31 | pre-FOMC 드리프트의 "단명 vs 지속" 논쟁이 진행 중 | Applied Economics, https://www.tandfonline.com/doi/full/10.1080/00036846.2024.2322573 | 동료심사 | P1(출처)·P3(제목만 확인) | **제목만** | 2026-09-15T20:11Z | 미해결 — 채택 전 본문 필독 | — |

### 1-D. 멀티마켓(크립토·미장 동시 운용)

| # | 규칙/주장 (수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 반영 제안 | 함정 |
|---|---|---|---|---|---|---|---|---|
| 32 | 비트코인의 주식 베타가 **2020년 말 구조변화** 이후 유의하게 상승. Dow Jones 통제 후 **NASDAQ 베타는 유의하지 않음** → BTC는 "테크 자산"이 아니라 **광의 시장 심리 자산**. 10년물 국채 베타는 0과 구분 안 됨. post-2020 DJ 베타 평균 0.87(직교화 기준) | Chicago Fed WP 2026-16, Drexler, https://www.chicagofed.org/-/media/publications/working-papers/2026/wp2026-16.pdf | 중앙은행 워킹페이퍼 | P1 | Abstract·본문 하이라이트 다수 | 2026-09-15T20:12Z | **멀티마켓 배분의 핵심**: 크립토 + 미장 동시 롱은 **분산이 아니라 같은 베팅의 2배**. 총 리스크 예산을 마켓 합산으로 관리 | "BTC ≈ QQQ" 통념을 이 논문이 반박 — 우리가 QQQ를 헤지로 쓰면 오설계 |
| 33 | BTC–주식 롤링 상관: 2018년 0.13(VOO) / −0.13(QQQ) → 2022년 0.87/0.89 → 2024년 0.76/0.76. ETF 승인·MSTR의 Nasdaq100 편입이 변곡 | arXiv 2501.09911, https://arxiv.org/pdf/2501.09911 | 프리프린트 | P2 | Abstract·표 하이라이트 | 2026-09-15T20:12Z | 멀티마켓: 상관 0.7~0.9 구간에서는 크립토+미장 동시 진입 캡 | 상관은 레짐 의존(risk-on↑, risk-off 일시↓) — 상수 가정 금지 |
| 34 | 14개 미국 거시 서프라이즈가 BTC–주식 **동적 상관**을 시계(horizon)별로 움직임. CPI·Fed 발표는 **장기 horizon**에서 동조를 증폭 | Research Square rs-8081274, https://www.researchsquare.com/article/rs-8081274/v1.pdf | 프리프린트(미심사) | P2 | Abstract·본문 하이라이트 | 2026-09-15T20:12Z | 멀티마켓: **"미 CPI가 셋 다 흔든다"의 실증 뒷받침**. CPI 시각(08:30 ET = KST 21:30/22:30)에 크립토 포지션도 동결 대상 | 미심사 프리프린트. 결론 방향만 차용 |
| 35 | 미 통화정책이 BTC–전통자산 관계의 주요 동인, 긴축기 BTC는 음(−) 반응 (COVID 이후) | Economic Change and Restructuring 58(3), https://ideas.repec.org/a/kap/ecopln/v58y2025i3d10.1007_s10644-025-09876-1.html | 동료심사 | P1(출처)·P3(초록만) | 초록만 | 2026-09-15T20:12Z | 멀티마켓: 긴축 서프라이즈 = 크립토 리스크 축소 트리거 | — |

### 1-E. 실전 데이트레이딩 체계 — 영상 자막 원문 기반 (총 12편 다운로드, 9편 정독)

수집 방법: `yt-dlp --write-auto-sub` 로 자막(vtt) 직접 내려받아 중복 제거 후 전문 열람. 자막 원본 = `<scratchpad>/yt/*.en.vtt`, 정제본 = 같은 폴더 `*.txt`.

| # | 영상 (채널 · 업로드 · 조회수) | URL | 핵심 주장(수치 포함) | 등급 | 수집 시각 |
|---|---|---|---|---|---|
| 36 | HOW TO DAY TRADE GAP AND GO (STC · 2022-10-23 · 213회) | https://www.youtube.com/watch?v=DQaafPeGSMQ | 갭업 종목은 "gap and go" 또는 "gap fill" 둘 중 하나. 갭업을 트레이드하려면 **시장(SPY)도 같은 방향으로 갭업**이어야 함. 프리마켓 레인지 내 위치(고가 근처/저가 근처/중앙)로 후속 판단. 진입 = "먼저 사람들이 이익실현하게 두고" 프리마켓 지지선(예: whole number 155) 재테스트에서 | P3 | 2026-09-15T20:06Z |
| 37 | Master The Opening Range Break (5 Minute ORB) (Jdub Trades · 2024-12-04 · 168,595회) | https://www.youtube.com/watch?v=pOH-mjym2tE | 5분 ORB 고/저 표시 → 1분봉에서 **돌파 + displacement + 되돌림(retest) + 확인봉**에서 진입, 손절은 레벨 반대편, 목표 **최소 1:2 RR**. SPY 1개월 백테스트 결과 **12거래 11승 1패(91%)**, 평균 승 $1,200 / 평균 패 $500. 발표자 본인이 "월마다 90% 승률은 안 나온다, 1:2면 50%만 맞아도 된다"고 명시 | P3 | 2026-09-15T20:06Z |
| 38 | 15-Min ORB Strategy: Why Most Traders Lose (The Moving Average · 2025-06-06 · 448,290회) | https://www.youtube.com/watch?v=jlShztsY3oA | 반대 증언: 금 최근 8거래일 ORB = **2승 5패**, +4.5% / −5.0% = 순 −0.5%. "ORB는 컨텍스트(추세·구조·유동성)가 없다", 유동성 풀이 레인지 위아래에 있어 **페이크아웃이 기본**. 처방 = 상위 시간대 추세 방향으로만, 페이크아웃 후 레인지 복귀 진입 | P3 | 2026-09-15T20:06Z |
| 39 | Master VWAP Trading Strategy (Tom Crown · 2024-07-24 · 523,508회) | https://www.youtube.com/watch?v=SeqVUNanFeY | VWAP 위=강세/아래=약세, VWAP은 **숫자가 아니라 구역(area)**. 상·하단 밴드는 노이즈라 끄기 권장. anchor period(세션/주/월) 변경 → 상위 시간대 VWAP이 더 유의. 단독 사용 금지, confluence 도구 | P3 | 2026-09-15T20:07Z |
| 40 | 90% of Traders Use VWAP Wrong! (Trade Prime · 2024-11-20 · 532,957회) | https://www.youtube.com/watch?v=9LNiDc1KTH8 | 반대 설정: 밴드 multiplier를 **2·3으로** 두고 사용, 1σ 안에 가격 66%·2σ 안에 95%. 상승추세 정의 = ① 개장부터 VWAP 위 유지 **또는** ② 초반 아래로 갔다가 **5~6봉 내** 회복해 위 유지. 진입 = VWAP 되돌림. 실행 시간대 = **5분봉** | P3 | 2026-09-15T20:07Z |
| 41 | How to Day Trade BREAKING NEWS with a Scalping Strategy (Ross Cameron/Warrior Trading · 2024-08-12 · 166,347회) | https://www.youtube.com/watch?v=SLMXOd13uqI | **5 pillars 스캔 기준(메인 계좌)**: 가격 $2~$20 · 당일 +10% 이상 · 상대거래량 ≥5 · 뉴스 있음 · float < 20M주. 사례 종목 float 50만주. 진입 = 10초봉의 ABCD/flat-top/micro-pullback, 손절 = 직전 캔들 저가(1,500주 스타터에 약 $500 리스크), 추가매수마다 손절 상향(→ 본전). **개인 지표 공개: 최근 30일 692거래, 정확도 67%, 평균 승 $574 / 평균 패 $323, 평균 보유 승 5분·패 4분, 평균 포지션 7,175주, 평균 승 8센트/주·패 7센트/주**. 스프레드 5센트면 7,000주 = 즉시 $350 비용이라 사이즈를 줄인다고 명시. MACD가 시그널선 아래로 교차한 시점을 "안전구간 종료"로 씀 | P3 | 2026-09-15T20:07Z |
| 42 | PROVEN 3hr Day Trading Strategy (Highest Win Rate) — 소액계좌 챌린지 (Ross Cameron · 2024-09-28 · 160,639회) | https://www.youtube.com/watch?v=A3sbJBOLGuI | **소액계좌용으로 기준을 조인 버전**: 최대가 $9 · 당일 **+50% 이상** · 상대거래량 **100 이상 선호** · 뉴스 **필수** · float **< 5M주**(메인은 <20M). 보너스 기준: 전일 거래량 <100K인데 당일 수천만주 = 극단적 불균형. 손실의 비대칭 산술을 명시(−25% 후 복구엔 +33% 필요, −50% 후 +100%). 대형 유동주(BAC·NVDA·TSLA)는 HFT 영역이라 회피 | P3 | 2026-09-15T20:08Z |
| 43 | How To Day Trade POWER HOUR Like A Pro! (Ricky Gutierrez · 2023-07-08 · 12,567회) | https://www.youtube.com/watch?v=VqVPtK8X8C4 | 파워아워 = 장 마감 전 1시간, 큰 거래량이 종종 **조금 일찍** 시작. 전략: 방향(direction)만 본다, 5분봉, **EMA 돌파 후 되돌림에서 EMA 위 유지 확인 뒤** 진입. 사이징 = 처음 5~10%만 진입, **방향 확인되고 수익 중일 때만 증액**. 저점 매수 시도 대신 확인 우선 | P3 | 2026-09-15T20:08Z |
| 44 | End of Day Trading (Power Hour) Explained (Bullish Bears · 2023-10-19 · 5,898회) | https://www.youtube.com/watch?v=XecjqP9gXWE | 거래 집중 시간대 = 09:30~11:00/11:30 ET(1순위), 15:00~16:00 ET(2순위). 오전은 큰 캔들·높은 변동성, 오후로 갈수록 캔들이 작아지고 패턴이 정리됨. 프리마켓 고/저 + 당일 고/저를 구역으로 표시 후 반응 관찰 | P3 | 2026-09-15T20:08Z |
| 45 | What to Do When a Stock Gaps Below Your Stop Loss (SharePlanner · 2019-04-05 · 8,321회) | https://www.youtube.com/watch?v=WNx6pMCgWg8 | 실패 사례 원문. 손절 $67.23에 걸어뒀으나 뉴스(익명 소스 인수설)로 **갭다운 개장 → $66.26에 체결**(슬리피지 약 $0.97). "손절가에 안 왔다고 기다리지 않고 그 자리에서 손절". 안 했으면 장중 −10%였다고 기록 | P3 | 2026-09-15T20:06Z |
| 46 | Day Trading - Why You'll Almost Certainly Fail (Coffeezilla · 2020-06-04 · 851,763회) | https://www.youtube.com/watch?v=0M2sIpD9t4Q | 실패율 정리: 여러 연구에서 수익 데이트레이더 비율 36%/25%/19%. 대만 표본에서 **수수료 차감 후 예측가능·신뢰성 있게 초과수익 = 1% 미만**. 브라질 선물 표본 **1년 후 수익자 3%**, 최저임금 수준을 벌려면 **상위 2.7%** 안에 들어야 함 | P3(영상)·근거는 P1 논문 | 2026-09-15T20:09Z |
| 47 | The Biggest Reason Why 90% of Retail Traders Lose Money (InstituteofTrading · 2018-05-05 · 577,704회) | https://www.youtube.com/watch?v=kAk8iZowAOQ | 정성 주장만(수치 없음): 이해상충이 있는 정보원(브로커·강의)이 "쉽다"고 말한다. 검증 습관을 기본값으로 | P3 | 2026-09-15T20:09Z |

**#46의 1차 출처 검증 (P1로 승격 가능한 부분)**

| # | 규칙/주장 | 출처 | 등급 | 수집 시각 |
|---|---|---|---|---|
| 48 | 대만 1992~2006: 평균 연 약 45만명이 데이트레이딩, 연 20%가 수수료 후 흑자. 그러나 **전년 상위 4,000명(전체의 1% 미만)** 만 다음 해에도 신뢰성 있게 초과수익. 상위 500명 일간 초과수익 gross 61.3bp / net 37.9bp, 하위는 −11.5 / −28.9bp | Barber·Lee·Liu·Odean, "The cross-section of speculator skill", Journal of Financial Markets 18 (2013), https://doi.org/10.1016/j.finmar.2013.05.006 | P1 | 2026-09-15T20:13Z |
| 49 | 같은 데이터 다른 논문: 데이트레이더 **총합은 일간 gross −7bp, 비용 후 −23.9bp**. 데이트레이더의 **75%가 2년 내 이탈**, 거래량의 74%가 손실 이력자에게서 발생, **97%가 향후 손실 가능성** | Barber 외, "Learning, Fast or Slow", https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2535636 · http://faculty.haas.berkeley.edu/odean/papers/day%20traders/Day%20Trading%20and%20Learning%20110217.pdf | P1 | 2026-09-15T20:13Z |
| 50 | 브라질 주가지수 선물 2013~2015, **300일 이상 지속**한 개인 전수: **97%가 손실**, **0.4%만 은행창구직원($54/일) 이상**, 최고 개인도 $310/일에 표준편차 $2,560. **학습 증거 없음** | Chague·De-Losso·Giovannetti, "Day Trading for a Living?", https://www.academia.edu/109156765/Day_Trading_for_a_Living | P1(동료심사 전 단계 포함, 널리 인용) | 2026-09-15T20:13Z |

**영상 → 8칸 번역 (사전상태 · 앵커 · 가격기준 · 사건순서 · 확인 · 무효화 · 목표 · 관리)**

| 플레이북 | 사전 상태 | 앵커 | 가격 기준 | 사건 순서 | 확인 | 무효화 | 목표 | 관리 | 근거 # |
|---|---|---|---|---|---|---|---|---|---|
| **Gap-and-Go** | 시장(SPY)이 같은 방향 갭 · 종목에 뉴스 촉매 · 일/주봉이 과확장 아님 | 프리마켓 고/저, 라운드넘버, 전일 pivot high | 개장가가 프리마켓 레인지의 상단/하단/중앙 중 어디인가 | ① 프리마켓 갭·촉매 → ② 개장 첫 매도 소화 → ③ 프리마켓 지지 재테스트 | 지지 레벨에서 거래량 동반 반등 캔들 | 지지 레벨 하회 | 표시해 둔 다음 pivot (사례: 155 진입 → 157) | 프리마켓 고가 돌파에서 부분익절 시작, 목표에서 전량 | 36 |
| **5분 ORB (break & retest)** | 개장 후 5분 확정 | 5분 첫 봉 고/저 | 1분봉에서 그 고/저 | ① 5분 레인지 확정 → ② displacement 동반 돌파 → ③ 레벨 되돌림 | 되돌림에서 확인봉(강/약 캔들) 출현. 없으면 **무거래일** | 레인지 안으로 복귀 | 1:2 RR 고정 | 손절=레벨 반대편, 부분익절 없음(1:2 단일 청산) | 37 |
| **ORB 반증 버전** | 상위 시간대 추세가 ORB 방향과 일치할 때만 | 같음 | 같음 | ① 돌파 → ② **페이크아웃 확인** → ③ 레인지 복귀 진입 | 유동성 스윕 + 구조 전환 | 상위 추세선 위반 | 명시 없음 | 명시 없음 | 38 |
| **VWAP 되돌림** | 개장부터 VWAP 위 유지, 또는 **5~6봉 내** 회복해 위 유지 | 세션 VWAP(구역), 상위 anchor VWAP | 5분봉 | ① 추세 확인 → ② VWAP 되돌림 → ③ 반응 | 캔들패턴 + 수평 지지/저항과 겹칠 때 | VWAP 아래 고착 | 상단 밴드(2σ) 또는 상위 저항 | 손절 = VWAP 아래 | 39, 40 |
| **브레이킹뉴스 스캘프(소형주)** | 가격 $2~20 · 당일 +10%↑ · RVOL ≥5 · 뉴스 有 · float <20M (소액계좌판: ≤$9 · +50%↑ · RVOL 100↑ · 뉴스 필수 · float <5M) | 10초봉 micro-pullback, 라운드넘버($6·$7·$8) | 레벨2 스프레드(5센트면 사이즈 축소) | ① 스캐너 alert → ② 뉴스 확인 → ③ 스프레드·차트 확인 → ④ 스타터 → ⑤ 추가매수 | 직전 고가 돌파 유지 | 직전 캔들 저가 하회 / MACD 시그널 하향교차 = 구간 종료 | 8~15센트/주 | 스타터 1,500주 리스크 ≈ $500, 추가매수마다 손절 상향→본전, 보유 5분 내 | 41, 42 |
| **파워아워** | 15:00~16:00 ET, 오전 추세가 이어지거나 반전 | 5분 EMA, 당일 고/저, 프리마켓 고/저 | EMA 돌파 후 유지 여부 | ① 오전 레벨 표시 → ② 15:00 이후 EMA 돌파 → ③ 되돌림에서 EMA 위 유지 | 되돌림 후 상승 재개 | EMA 아래 복귀 | 직전 저항 구간 | **초기 5~10%만 진입, 수익 중일 때만 증액**, 저항 접근 시 이익실현 | 43, 44 |
| **갭다운 손절 사고 처리** | 포지션 보유 중 야간 뉴스 | 전일 종가·손절가 | 갭 시가 | ① 갭 하회 개장 → ② 손절가 미체결 | — | — | — | **"되돌아오기를 기다리지 않고 즉시 시장가 청산"**. 슬리피지 $0.97 실측 | 45 |

### 1-F. 뉴스·공시 자동해석 · LLM 함정 — 정답지 "LLM 계약" 층

| # | 규칙/주장 | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 반영 제안 | 함정 |
|---|---|---|---|---|---|---|---|---|
| 51 | FinBERT 등 금융 감성모델 벤치마크: 미국 금융뉴스에서 OPT 0.744 / BERT 0.725 / FinBERT 0.722 정확도. FinBERT는 PhraseBank zero-shot 정확도 0.9690 | 검색 요약(emergentmind·atlantis-press·MDPI 경유) | 집계 | P2/P3 | 요약만, 논문 원문 미열람 | 2026-09-15T20:14Z | LLM 계약: **감성 라벨 정확도는 72~74%대** → 단독 트리거 금지, 게이트 입력 1개로만 | 데이터셋마다 정확도가 0.72~0.97로 크게 달라 비교 불가 |
| 52 | FinBERT-LSTM으로 NASDAQ-100 예측 정확도 92.8%→95.5% 등 "감성 추가로 개선" 보고 다수 | 같은 출처 | 집계 | P3 | 요약만 | 2026-09-15T20:14Z | **채택 보류** | 가격 예측 "정확도 95%"류는 전형적 데이터 누수·스케일링 함정. 근거로 쓰지 말 것 |
| 53 | LLM 룩어헤드: 사전학습 코퍼스에 결과가 들어 있어 "예측"이 실은 **기억**일 수 있음. 백테스트 시점이 모델 컷오프 이전이면 사후 기사·회고 요약·애널리스트 코멘트가 원 기사와 섞여 흡수됨 | "Detecting Lookahead Bias in LLM Forecasts", arXiv 2512.23847, https://arxiv.org/html/2512.23847v2 · "DatedGPT", arXiv 2603.11838 | 프리프린트 | P2 | 검색 요약 | 2026-09-15T20:15Z | **LLM 계약 최상위 규칙(S0급)**: LLM을 쓴 백테스트는 기본적으로 룩어헤드 오염으로 간주. 오프라인 평가는 **모델 컷오프 이후 기간**에서만 | 우리 CRYPTO 지침의 "룩어헤드 = S0"와 동일 등급 |
| 54 | 완화책: 기업 식별자 마스킹, 엔티티 익명화, 컷오프 이전 콘텐츠로 프롬프트 제한, 타임스탬프 코퍼스로 누수 없는 모델 학습 | 같은 출처들 | 프리프린트 | P2 | 요약 | 2026-09-15T20:15Z | LLM 계약: 오프라인 평가 시 티커·회사명 마스킹 옵션 | 마스킹하면 실제 운영 입력과 달라짐(운영-평가 불일치) |
| 55 | MemGuard-Alpha: 멤버십 추론 + 교차모델 불일치로 기억 오염 신호를 탐지하는 파이프라인 | arXiv 2603.26797 | 프리프린트 | P2 | 요약 | 2026-09-15T20:15Z | LLM 계약: 평가 도구 후보 | 미검증 |
| 56 | **JSON mode는 구문만 보장**. 스키마 준수는 function calling / strict structured outputs / grammar-constrained decoding이 보장. **어느 것도 의미(semantics)는 보장하지 않는다** | OpenAI 공식 문서 https://developers.openai.com/api/docs/guides/structured-outputs · 발표문 https://openai.com/index/introducing-structured-outputs-in-the-api/ | 공식 문서 | P1 | 원문 하이라이트 다수 | 2026-09-15T20:16Z | **LLM 계약 골격**: 출력은 strict JSON Schema + enum. 단 "스키마 통과 = 정답"이 아니라는 문장을 계약서에 박아둔다 | "100% 스키마 유효"를 "100% 정확"으로 읽는 것이 전형적 사고 |
| 57 | 메커니즘: 스키마를 **CFG로 컴파일**해 매 토큰에서 위반 토큰 확률을 0으로 마스킹. 첫 요청은 그래머 컴파일 지연(보통 <10초, 복잡하면 최대 1분) | OpenAI 발표문 | 공식 문서 | P1 | 원문 | 2026-09-15T20:16Z | LLM 계약: **타임아웃 설계 시 첫 호출 지연을 별도 취급** | — |
| 58 | 실패 모드(공식 명시): ① 모델이 안전 거부하면 스키마 미준수 → `refusal` 필드로 탐지 ② `max_tokens` 등으로 중단되면 미준수 ③ 값 자체의 오류는 막지 못함 ④ **parallel function calls와 비호환** (`parallel_tool_calls: false` 필요) | OpenAI 발표문 | 공식 문서 | P1 | 원문 | 2026-09-15T20:16Z | LLM 계약: 이 4가지를 각각 **정적 안전관리로 폴백**하는 분기로 명시 | ③이 우리가 막아야 할 실제 위험 |
| 59 | 스키마 통과율: structured outputs 적용 시 복잡 스키마 준수 **약 100%**, 미적용 시 **40% 미만** | 실무 정리 글(https://dreaming.press/posts/json-mode-vs-function-calling-vs-constrained-decoding.html)이 OpenAI 자체 벤치를 인용 | 실무 | P3(경유)·P1(원 수치) | 요약 | 2026-09-15T20:16Z | LLM 계약: strict 모드 필수화 근거 | — |
| 60 | **필드 순서가 결과를 바꾼다**: LLM은 좌→우 생성이므로 `reasoning`을 `classification`보다 **앞에** 둬야 한다. 결론을 먼저 두면 사후합리화가 나오고, 때로 결론과 모순되는 근거가 나온다. 20지선다 enum을 첫 필드에 두면 입력 처리 전에 커밋됨 | https://tianpan.co/blog/2026/04/09/structured-output-failures-production-llm | 실무 | P3 | 원문 하이라이트 | 2026-09-15T20:17Z | **LLM 계약 스키마 규칙**: `evidence_quotes` → `reasoning` → `risk_level` → `action` 순서 고정 | 우리 CRYPTO LLM 관리 스키마도 같은 점검 필요 |
| 61 | 스키마 복잡도 비용: 단순 flat 스키마는 지연 +5~15%, 복잡 중첩은 +30~60%. 재귀 스키마는 CFG 기반 엔진 필요(FSM 기반은 거부하거나 조용히 깊이를 평탄화) | 같은 출처 | 실무 | P3 | 원문 | 2026-09-15T20:17Z | LLM 계약: **평탄한 10필드 ≤ 중첩 3객체**. 재귀 금지 | 조용한 평탄화 = 우리 지침의 "조용한 폴백" 금지 대상 |
| 62 | 체인 신뢰도 산술: 단계별 스키마 준수 97%면 10단계 74%, 20단계 54% | 같은 출처 | 실무 | P3 | 원문 | 2026-09-15T20:17Z | LLM 계약: **LLM 호출은 파이프라인당 1회**(멀티스텝 에이전트 금지) | — |
| 63 | "Let Me Speak Freely?"(EMNLP 2024)는 형식 제약이 추론을 저해한다고 보고, dottxt "Say What You Mean"은 반박(프롬프트 불일치·JSON모드와 constrained decoding 혼동). 합의점 = **자유 텍스트로 먼저 추론한 뒤 최종 객체만 제약** | https://dreaming.press/posts/json-mode-vs-function-calling-vs-constrained-decoding.html | 실무 정리(논문 2편 인용) | P3(경유)·P1/P2(원 논문) | 요약 | 2026-09-15T20:16Z | LLM 계약: 스키마에 `reasoning` 필드를 두어 스크래치패드 확보 | 원 논문 2편은 미열람 |
| 64 | 4계층 실패 모델: ①구문 ②스키마 ③의미 ④분포 드리프트. ③은 도메인 커스텀 검증, ④는 enum 값 분포·수치 범위 로깅으로만 탐지 가능(모델 교체 시 조용한 열화 탐지) | https://tianpan.co/blog/2026/04/09/structured-output-failures-production-llm | 실무 | P3 | 원문 | 2026-09-15T20:17Z | LLM 계약: 출력 enum 분포 모니터를 계약에 포함 | — |

### 1-G. 인프라

| # | 규칙/주장 (수치 포함) | 출처 | 유형 | 등급 | 확인 범위 | 수집 시각 | 반영 제안 | 함정 |
|---|---|---|---|---|---|---|---|---|
| 65 | SEC EDGAR 접근 제한 = **10 req/s per requester**(기기 수 무관, 2021-07-27부터), **User-Agent 헤더 필수**(없으면 403), API 키·등록·유료티어 없음. 초과 시 403 + 약 10분 IP 차단 | SEC 공식 https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data · https://www.sec.gov/about/developer-resources | 공식 | P1 | 원문 하이라이트 | 2026-09-15T20:14Z | 인프라: 스로틀 8 req/s 목표, UA에 연락처 | — |
| 66 | **EDGAR에 push/webhook 없음**. 실시간 8-K는 filing-index RSS/Atom 폴링 + 자체 필터가 유일. 지연 SLA 없음(best-effort) | 같은 공식 문서 + https://aifinhub.io/articles/sec-edgar-api-2026/ | 공식 + 실무 | P1/P3 | 요약 | 2026-09-15T20:14Z | 인프라: 8-K 감시 = 폴링 루프. **"실시간 공시"를 전제한 전략 금지** | full-text search는 실시간 알림용으로 부적합(출처가 직접 권고) |
| 67 | EFTS(full-text search) = `https://efts.sec.gov/LATEST/search-index`, 2001년 이후만 커버, **요청당 100 hits**, `from`+size **10,000 상한**(초과 시 ES 에러), 비공식·무보증 API. `hits.total.relation=="gte"` 면 절단된 결과 | https://themineworks.com/blog/sec-edgar-full-text-search-api/ · https://edgarkit.com/learn/edgar-full-text-search | 실무 | P3 | 원문 하이라이트 | 2026-09-15T20:14Z | 인프라: 날짜 슬라이스 페이징 | 두 출처가 페이지 크기를 100 vs 10으로 다르게 말함(#충돌) |
| 68 | Alpaca Basic(무료, 페이퍼·라이브 공통): 실시간은 **IEX만**, 웹소켓 **30심볼**, 히스토리컬 **최근 15분 제외**, REST **200 calls/min**. Algo Trader Plus **$99/월**: 전 미국 거래소(SIP), 무제한 심볼, 제한 없음, **10,000 calls/min**. 2016년 이후 히스토리 | Alpaca 공식 문서 https://docs.alpaca.markets/us/v1.4.2/docs/about-market-data-api · https://alpaca.markets/data | 공식 | P1 | 원문 표 인용 | 2026-09-15T20:15Z | 인프라: **페이퍼 기본값은 IEX = 전체 거래량의 일부만** → 갭·RVOL 스캔 신뢰도 낮음. SIP 필요 | 페이퍼-라이브 차이가 IEX/SIP에서 발생 → 페이퍼 성과 과신 위험 |
| 69 | Alpaca 페이퍼: 실시간 호가 기반 체결 시뮬. 라이브와 동일 API. **배당 미시뮬**, 대차수수료 미반영, 비마켓터블 지정가는 마켓터블이 될 때만 체결. 프리/애프터 지원 | https://docs.alpaca.markets/us/docs/paper-trading | 공식 | P1 | 원문 표 | 2026-09-15T20:15Z | 인프라: paper-shadow 원장 설계 시 동일 한계 명시 | "체결 가정·유동성 가정"이 실거래와 다르다고 공식이 명시 |
| 70 | 웹소켓 엔드포인트: `wss://stream.data.alpaca.markets/{v2/sip \| v2/iex \| v2/delayed_sip \| v1beta1/boats \| v1beta1/overnight}`. 구독 없는 피드 접속 시 인증 단계에서 에러 | https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data | 공식 | P1 | 원문 | 2026-09-15T20:15Z | 인프라: 오버나이트 피드 별도 존재 | — |
| 71 | Polygon(2025-10-30 Massive로 리브랜드, `api.polygon.io`·키 유지): Basic 무료 = EOD·**5 calls/min**, Starter $29(15분 지연), Developer $79(지연·무제한 호출), **Advanced $199 = 실시간 SIP·웹소켓·전체 히스토리**. **L2/MBO 호가 미판매** | https://aifinhub.io/articles/databento-vs-polygon-io-2026/ · https://tradingdatacompare.com/compare/databento-vs-polygon-io/ | 3자 비교 | P3 | 요약(공식 가격 페이지 미열람) | 2026-09-15T20:18Z | 인프라: 실시간 SIP 최저가 후보 | 가격은 재확인 필요(P3) |
| 72 | Databento: 히스토리컬 **GB 종량제**(신규 $125 크레딧, 6개월), 라이브는 구독 전환. Standard **$199/월**, Plus $1,750, Unlimited $4,500(데이터셋별 라이선스). **원 거래소 tick + L2/MBO 제공** | 같은 출처 | 3자 비교 | P3 | 요약 | 2026-09-15T20:18Z | 인프라: 마이크로구조·큐포지션 연구가 필요해지면 유일 선택지 | 종량제라 대량 백테스트 비용 폭발 가능 |
| 73 | IBKR: Tiered $0.0035/주(최소 $0.35/주문, 대량 시 $0.0005까지), Fixed $0.005/주(최소 $1.00), Lite $0(PFOF). **데모(페이퍼) 계좌 무료**, 시세는 별도 구독 | 같은 출처 | 3자 비교 | P3 | 요약 | 2026-09-15T20:18Z | 인프라: 스캘프(#41 8센트/주)에서 **$0.0035/주는 왕복 약 0.7센트 = 수익의 9%** | IBKR API pacing limit(50 msg/s 등)은 이번에 미확인 |
| 74 | Benzinga 뉴스 웹소켓: `wss://api.benzinga.com/api/v1/news/stream?token=...`, `tickers`·`channels` 필터, action = created/updated/deleted, `replay`로 최근 100건 재생, ping 30~60초, `id`로 중복 제거 | Benzinga 공식 문서 https://docs.benzinga.com/ws-reference/data-websocket/get-news-stream | 공식 | P1 | 원문 스펙 | 2026-09-15T20:18Z | 인프라: 뉴스 → LLM 파이프라인의 입력 어댑터 스펙. **updated/deleted 액션 처리 필수**(기사 정정 = 판단 번복 트리거) | 가격·지연 수치는 문서에 없음(미확인) |

---

## 2. 이벤트 → 결정 규칙 초안 (미장)

원칙: **숫자로 판정 가능한 것은 LLM에 보내지 않는다.** LLM은 "숫자가 없는 텍스트를 숫자/등급으로 바꾸는 자리"에만 둔다.

| 이벤트 | 입력 수치 | 판정식 초안 | 행동 | LLM 필요 여부 | 근거 # |
|---|---|---|---|---|---|
| CPI (08:30 ET) | actual, consensus, prior, 컨센 표준편차 → `z = (actual−consensus)/σ`; 국면 플래그(고인플레/정상) | `z ≤ −1` 이고 고인플레 국면 → risk-on 강, `z ≥ +1` → risk-off 약(비대칭: 호재 계수 > 악재 계수) | 지수 ETF(SPY/QQQ) 방향 바이어스 설정 + 금리민감 섹터 가중. **발표 ±5분 신규 진입 금지**(변동성 창) | **불필요** | 22, 28, 29 |
| NFP (08:30 ET, 첫 금요일) | `z` + 경기국면(NBER/실시간 대용) | 호황: 실업↑ = 완만한 호재 / 침체: 실업↑ = 악재 → **국면 스위치 필수** | 국면별 부호를 뒤집는 테이블 | **불필요** | 27, 29 |
| FOMC (14:00 ET) | 2년물 금리 당일 변화 Δy (정책 서프라이즈 대용) | 기본식: `ΔSPY ≈ −2.5% × (Δy/100bp)`. 섹터 고유반응은 **시장수익률 통제 후**에만: XLF `+0.05~+0.125 × Δy`, XLY 음(조건부), 그 외 무시 | Δy>0 → XLF 상대강세 후보, 성장·경기소비 회피. 발표 후 **첫 5분은 관망**, 5~60분은 변동성 구간 | **불필요** | 22, 23, 24, 25, 26 |
| FOMC 전일 | 캘린더만 | 발표 전 24시간 롱 바이어스(pre-FOMC drift) — **최근 표본 재검증 후에만 활성** | 기본 OFF, 검증 통과 시 소액 | **불필요** | 30, 31 |
| 실적 발표 (개장전/마감후) | EPS·매출 actual vs consensus → SUE; 옵션 implied move(ATM 스트래들); 갭% | 1차 게이트: `|갭%| > implied move` 인지. 2차: SUE 분위 | 숫자 서프라이즈만으로 드리프트 베팅 **금지**(#15). 갭+거래량 기반 인트라데이 플레이북으로 라우팅 | **가이던스 문구 해석에만 필요** | 14, 15 |
| 8-K 도착 | item code, 접수시각, 티커, 본문 | item code로 1차 라우팅 → **8.01/7.01/2.02는 하위유형 불명** → LLM 분류 | 하위유형 + 위험등급 → 스캔 후보 승격/제외 | **필요** (item code가 이질적) | 20, 21 |
| FDA (PDUFA/AdCom) | 캘린더 일자, 시총 버킷 | 대형주: 기대 반응 ±0.8~2.0% → 별도 플레이북 불필요. 소형 바이오: "고변동 태그"만 부여 | 소형 바이오는 사이즈 축소 + 갭 플레이북으로만 | 부분(뉴스문 해석) | 18, 19 |
| M&A 발표 | 인수가, 현재가, 현금/주식 여부 | 타깃: 발표 후 딜가 근처 고착 → **모멘텀 플레이북 비적용** | 타깃 진입 금지(스프레드는 별도 전략), 인수사 숏 금지(근거 약함) | 조건부(딜 구조 파싱) | 17 |
| 지수 편입/제외 | 지수사 공지, 발효일 | 편입 이상수익 ≈ **+0.3%** → **비활성** | 플레이북 채택 안 함. 단 6/26·12/11·셋째 금요일은 **유동성 레짐 플래그** | 불필요 | 12, 13, 16 |
| LULD 근접 | 현재가 vs 밴드 상·하한 | 밴드 1% 이내 → 신규 진입 금지. limit state → halt 대비 | 주문 억제 + 미체결 취소 | 불필요 | 1, 2, 3 |
| MWCB | S&P500 당일 변화율 | −7% / −13% / −20% | 단계별 전역 킬 | 불필요 | 4 |
| SSR 발동 | 당일 −10% | 숏 경로 차단 + "당일 급락" 태그 | 롱 전용이면 태그만 | 불필요 | 7 |
| 프리마켓 스캔 (07:00~09:15 ET) | 갭%, RVOL, float, 뉴스 유무, 프리마켓 거래량 | 기본형: 갭 ≥10% AND RVOL ≥5 AND float ≤20M AND 뉴스 有 AND 프리 거래량 ≥200K. 보수형: 갭 ≥50% AND RVOL ≥100 AND float ≤5M AND 뉴스 필수 | 후보 5~15개 shortlist | **뉴스 유무·유형 판정에만 필요** | 41, 42, 프리마켓 스캐너 실무글 |
| 마감 25분 (15:35~) | 시각 | LULD 밴드 2배 = 변동성 레짐 | 사이즈 축소 또는 신규 금지 | 불필요 | 2 |

---

## 3. LLM 배치 계약 초안

### 3-1. 쓰는 자리 (3곳만)

| 배치 | 입력 | 출력 스키마(필드 순서 고정) | enum | 타임아웃 | fallback | 근거 # |
|---|---|---|---|---|---|---|
| **A. 공시 하위유형 분류** (8-K, 특히 8.01/7.01/2.02) | item_code, 접수시각, 티커, 본문 발췌(≤4k자), **시각 이후 데이터 금지** | `evidence_quotes[]` → `reasoning` → `event_subtype` → `risk_level` → `confidence` | event_subtype: 기존 분류 enum만(신설 금지) / risk_level: `none\|low\|medium\|high\|halt_risk` | 8초(첫 호출은 그래머 컴파일 별도 허용) | **정적 안전 처리** = item_code 기본 매핑 + risk_level=`unknown` → 스캔 후보에서 제외 | 20, 21, 56~64 |
| **B. 뉴스 촉매 유효성 판정** (프리마켓 스캔 보조) | 헤드라인 + 본문 요약, 티커, 발표시각 | `evidence_quotes[]` → `reasoning` → `catalyst_type` → `catalyst_strength` → `confidence` | catalyst_strength: `none\|weak\|moderate\|strong` | 5초 | strength=`none` 취급 → 뉴스 없는 갭으로 분류(#41의 "촉매 없는 갭은 페이드" 규칙 적용) | 41, 42, 51 |
| **C. 실적 가이던스 문구 해석** (숫자 서프라이즈로 못 잡는 축) | 실적문·컨콜 서두 발췌, 발표시각 | `evidence_quotes[]` → `reasoning` → `guidance_direction` → `confidence` | guidance_direction: `raised\|maintained\|lowered\|withdrawn\|not_stated` | 8초 | `not_stated` → 숫자 서프라이즈만으로 판단, 드리프트 베팅 없음 | 15 |

### 3-2. 쓰지 않는 자리 (명시 금지)

| 금지 항목 | 이유 | 근거 # |
|---|---|---|
| CPI/NFP/FOMC/실적 **수치** 해석 | 결정적 판정식으로 완전 대체 가능. LLM은 계산·비교에서 비결정적 | 22~29 |
| 진입가·손절가·사이즈 산출 | 정수·틱·수수료 계산은 코드의 일. 스키마는 값의 정확성을 보장하지 않음 | 56, 58 |
| 최종 주문 집행 결정 | LLM은 제안만, 결정적 클램프·리스크 게이트·킬스위치 뒤 | CRYPTO AGENTS.md §3 기존 계약 계승 |
| 멀티스텝 에이전트 루프 | 97% 준수 × 10단계 = 74% | 62 |
| LLM 사용 구간의 백테스트 성과 인용 | 룩어헤드/기억 오염. 모델 컷오프 이전 구간 평가는 무효 | 53, 54, 55 |
| "정확도 95%" 류 감성→가격 예측 논문 인용 | 누수 가능성 높은 결과 | 52 |

### 3-3. 계약 불변식 (코드로 강제)

1. **strict JSON Schema + enum** 로만 파싱. JSON mode 단독 금지. `parallel_tool_calls: false`. (#56, #58)
2. 스키마는 **평탄**(top-level ≤10 필드), **재귀 금지**. (#61)
3. **필드 순서 = 근거 → 추론 → 결론**. 결론 필드를 앞에 두지 않는다. (#60)
4. `refusal` 필드 / `finish_reason` / 파싱 실패 / confidence 임계 미달 / 입력 stale → **전부 같은 정적 폴백 1경로**. 폴백은 "조용히 빈 값"이 아니라 **명시 라벨**(`unknown`)로 기록. (#58, 우리 §4 "조용한 폴백 금지")
5. 입력에 **판단 시각 이후 데이터 금지**(PIT 강제). 오프라인 평가는 **모델 지식 컷오프 이후 기간**에서만. (#53)
6. 출력 **enum 값 분포·confidence 분포를 상시 로깅**. 분포 이동 = 모델 교체/열화 신호. (#64)
7. LLM 실패가 리스크 통제를 우회하거나 주문 경로를 만들 수 없다. (기존 CRYPTO §3 계승)
8. 호출은 **파이프라인당 1회**. 재시도는 검증 에러 피드백 1회까지. (#62, #64)

---

## 4. 미수집 · 충돌

### 4-1. 미수집 (이번 세션에서 못 채운 것)

| 항목 | 상태 | 이유 |
|---|---|---|
| MWCB 정지 시간(Level 1·2 = 15분)과 **15:25 ET 컷오프 규칙** | **미확인** | SEC investor.gov 원문 403, NYSE trading-info 페이지에 미기재. FAQ PDF 별도 필요 |
| 실적 발표 시각 관행(개장전 vs 마감후 비율, 컨콜 시각) 통계 | **미수집** | WebSearch 예산 소진 시점에 미착수 |
| implied move(ATM 스트래들) vs 실현 이동의 **정량 편향치** | **부분** — "expected move가 실제보다 과대"라는 정성 서술만 확보, 수치 없음 | 1차 출처(ORATS/CBOE 연구) 미열람 |
| 8-K item별 CAR/변동성 **수치 테이블** | **미수집** | Lerman&Livnat 원문 PDF 미열람(요약만) |
| PEAD 최신 표본의 **연도별 감쇠 수치** | **미확인** | Fink(2020) PDF 바이너리 추출 실패 |
| pre-FOMC drift의 **최근 표본 잔존 여부** | **미해결** | 논쟁 논문 제목만 확인 |
| IBKR API **pacing limit**(msg/s, 히스토리컬 요청 제한) | **미수집** | 3자 비교 페이지에 없음 |
| Polygon/Databento **공식 가격 페이지** 직접 확인 | **미확인** | 3자 집계(P3)만. 가격은 변동 잦음 |
| 한국 시간대 기준 **국장·미장·크립토 동시성 운용 실무 사례** | **미수집** | 논문은 상관·스필오버까지만, 데스크 운영 설계 사례 없음 |
| 국내 계좌로 미장 **세금·환전 비용** | **범위 밖** | 지시에 없어 조사 안 함 |

### 4-2. 충돌 (둘 다 기록, 한쪽 채택 금지)

| # | 충돌 내용 | 판정 제안 |
|---|---|---|
| C1 | **PEAD**: 60일 +2% 드리프트(#14) vs 최근 표본 0으로 수렴(#15) | 표본 시점 차이. **최근 쪽(#15)을 기본 가정**으로, 고전 수치는 인용 금지 |
| C2 | **ORB**: SPY 1개월 12거래 91% 승률(#37) vs 금 8거래일 2승5패 순 −0.5%(#38) | **둘 다 표본이 극소**(12건 / 8건). 어느 쪽도 근거로 쓸 수 없음. Zarattini&Aziz 원논문도 독립 복제에서 full-sample Sharpe −0.06, OOS −0.84 보고(검색 요약, P3 경유) → **ORB는 "미검증"으로 분류** |
| C3 | **VWAP 밴드**: 밴드는 노이즈이므로 끄라(#39) vs 2σ·3σ로 켜서 과매수/과매도로 쓰라(#40) | 실무 관행 분기. **우리 기준으로 A/B 검증 대상**, 정답지에 한쪽만 쓰지 말 것 |
| C4 | **float 상한**: <20M(메인)(#41) vs <5M(소액계좌)(#42) | 같은 저자가 계좌 크기로 나눔 → **자본 규모 파라미터**로 설계 |
| C5 | **EFTS 페이지 크기**: 100 hits/req(#67 themineworks) vs 최대 10(#67 openapi yml) | 실제 호출로 확인 필요. 보수적으로 10 가정 후 실측 |
| C6 | **BTC 성격**: 테크자산(QQQ 상관 0.89, #33) vs Dow 통제 후 NASDAQ 베타 무의미(#32) | #32가 다요인 통제로 더 엄밀(중앙은행 WP). **"광의 시장 베타"로 취급**, QQQ 헤지 설계 금지 |
| C7 | **PDT**: 2026-06-04 폐지(#8) vs 거의 모든 교재·영상이 $25,000 전제(#41, #42, #46) | **#8이 1차 출처·최신**. 옛 자료의 PDT 제약 서사는 역사로만 |
| C8 | **LLM 구조화 출력이 추론을 해치나**: "Let Me Speak Freely?" vs dottxt 반박(#63) | 합의점(자유 추론 후 최종 객체만 제약) 채택 |

---

## 부록 · 원본 파일 위치

- 영상 자막 원본(vtt) 및 정제 텍스트: `C:/Users/ddolm/AppData/Local/Temp/claude/C--Users-ddolm-orca-crypto/3dacf5e1-8bed-4984-bc41-4035bd0df98d/scratchpad/yt/`
  - 영어 자막 확보 12편 / 정독 9편. 한국어 자막만 있는 6편(`*.ko.vtt`)은 검색 노이즈로 미사용.
- 다운로드한 PDF(추출 실패): `C:/Users/ddolm/.claude/projects/C--Users-ddolm-orca-crypto/3dacf5e1-8bed-4984-bc41-4035bd0df98d/tool-results/webfetch-1789502472798-fjvhrv.pdf` (Fink 2020 PEAD 서베이)
