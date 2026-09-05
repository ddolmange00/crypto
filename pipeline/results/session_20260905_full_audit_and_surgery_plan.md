---
type: result
status: active
updated: 2026-09-05
tags: [crypto, v3, audit, weapons, observe, manage, market-view, surgery]
---

# 전수 감사(무기·시나리오·관리·신호·데이터) + 갈아엎기 수술 계획 (2026-09-05)

> 지시 원문(대표님): "무기들 너가 한번 전부 싹 검토해서 논리, 알고리즘 타당성 판단하고 수정할거 수정하고 최적화
> … 전략, 시나리오, 포지션관리, 시그널들, 수집하는 데이터가 적절하게 배정되는지, 수집되는 데이터가 타당한지
> … 목표는 기계적 퀀트가 아니라 시장에 따라 정교하게 대응하고 수익 극대화하며 매일 자가발전하는 트레이딩 시스템."
> 판정 = 대표님(09-05): 재기동 승인 · keepalive 는 "수동 종료면 부활 금지, 수동 기동부터 재개" · DOGE 제외 ·
> 노출 예산 승인 · 관리는 고정 R 이 아니라 유동적으로.
> 편성: opus 감사 4렌즈(A조 추세/돌파 9종 · B조 평균회귀/레벨/수급 10종 · 관측 데이터 · 유동적 관리 설계, 전부
> read-only) → lead 통합 판정 → opus 코더(편집 전용·셸 금지, 검증은 lead 가 창 1개로 일괄).
> 부검 = `session_20260905_trading_postmortem_and_redesign.md`.

## 1. 감사 결론 — 네 렌즈가 독립적으로 같은 곳을 가리켰다

### 1-1. 무기 횡단 결함 (개별 무기보다 우선)
| # | 결함 | 근거 | 영향 |
|---|---|---|---|
| C1 (S1) | **RR 게이트 부재** — 시나리오 검증은 "보상 ≥ 비용하한 0.303%"뿐(`scenario/geometry.py:≈101-103`), 06 도 목표 ≥0.303%·`entry_cost_r ≤0.33` 뿐. `reward_to_risk|min_rr` grep 0건. BM1 blueprint 만 자체 `reward<risk` 거부 | A·B조 동시 지목 | 목표 0.303% vs 정책 스톱 0.5%/1.0% = **RR 0.3~0.6 트레이드 무제한 승인**. 09-04 12건 중 이익 1 과 정합 |
| C2 (S1) | **무기 기하가 집행에서 무시됨** — `stop_fraction = max(policy, invalidation)`(`risk/engine.py:≈264`) 라 B조 전 무기의 구조 무효화(0.04~0.4%)는 항상 정책 상수에 덮임 | B조 | 무기별 SL·RR·노이즈 버퍼 튜닝이 "쓰이지 않는 기하" 위에서 이뤄짐 |
| C3 (S1) | **주문흐름·파생 데이터 소비 0** — `BAR_FLOW`(봉 정렬 CVD) organ 완비·스냅샷 탑재인데 무기 선언 0, OI 는 레포 전체 전략 소비자 0, funding 은 A6 숏 1종(방향 역전) | A·B조·데이터 | "건강한 풀백 vs 말기 분배"를 가르는 1차 판별자를 안 읽음 = 09-04 롱 6/6 손실 구조 |
| C4 (S1) | **시장관 부재** — 어떤 무기도 다른 심볼을 읽지 않음, 상관 클러스터 전 심볼 단일 상수 | A·B조·데이터 | 알트 롱 5개 = BTC 롱 ×5 |
| C5 (S2) | 진입 밴드(트리거봉 몸통 6.8~13.2bps) < 집행 노이즈(5~37bps) | B조 | "밴드 안 체결 = 리스크 ≤ 예산" 불변식이 이 무기군에선 불성립 |
| C6 (S2) | 무기 내부 ADX 게이트가 regime 게이트에 흡수된 죽은 필터(RF1/RF4/RF6) | B조 | 검증 이력 미전이 |
| C7 (S2) | 목표 레벨이 전 TF 혼합 레벨북에서 거리만으로 선택(3m HVN 도 목표 가능) — S 만 SWING·H1 제한 | B조 | |
| C8 (S2) | `StrategyState` 에 passive(의견은 내되 진입은 안 함) 상태 부재 → 강등 시 관측 표본 단절·셀 졸업 영구 불가 | B조 | 로스터 축소의 선행 조건 |
| C-6 (S2) | `leg1_frac_high_conf 0.55 < low_conf 0.80` — 고확신일수록 LEG1 이 작고 ADD 발화에 의존 | A조 | ADD 발화율 낮으면 역전 |
| F5 (S2) | **심볼별 독립 시계** — 한 틱 안에서 심볼 간 captured_at 이 수 초~수십 초 벌어짐 | 데이터 | 상대강도·BTC bias 의 물리적 전제 부재 |
| F1 (S2) | OBI depth limit 100 → BTC/ETH 에서 ±10bps 밴드 못 덮어 상시 unusable(심볼 편향 census) | 데이터 | |
| F3/F4 (S2) | regime H1 입력에 신선도 게이트 없음 · mark 외 필드 실패가 HEALTHY 에 미반영·조용히 드롭 | 데이터 | 피드 정지 무계측 |
| 밀도 | REST 예산 ~7% 사용, 진입 판정은 45s mark. 공개 WS(markPrice@1s·kline·bookTicker·depth) allowlist·재연결 골격·`LocalOrderBook` 이 이미 있고 미배선 | 데이터 | 한계는 예산이 아니라 배선 |
| 관리 | 고정 R 상수는 대부분 charter(κ=ATR 정규화)로 이미 단위 변환됨. **유동화 seam(`kind_giveback_mult`·`kind_sample_count`·`derive_shrinkage_k`)이 만들어져 있고 값만 비어 있음**(`charter.py:≈465-478` 이 n>0 이면 raise). MAE durable 극값·time-to-MFE 미기록 | 관리 설계 | 잔여 EV 매 틱 최적화는 다중검정·룩어헤드로 기각(문헌·설계 §7.1) |

### 1-2. 무기별 판정 (19종)
| 무기 | 판정 | 핵심 근거 |
|---|---|---|
| B_breakout_day | **활성**(1순위) | 돌파 3요소(구조·수용·거래량) 전부 요구 + 추격 상한 1.5ATR 기하. 결함: 리테스트 3봉 고정 → 6봉 창 |
| A5_htf_day_pullback | 활성 | 유일하게 replay 프로브 근거 다이얼. 결함: VOLUME_FLOW 부재, 진입 밴드 far edge = 트리거 종가 |
| A6_breakdown_short_swing | 수정 후 활성 | 논지 구현 밀도 최고(4중 데드캣). 결함: 펀딩 게이트 방향 역전(롱 과밀일 때 숏을 끔), 스톱이 반등 고점 미반영 |
| BM2_vol_contraction_scalp | 수정 후 활성 | 압축→확장 논지 정확. 결함: 스톱 후보 `max` = 가장 타이트(SMA20 에 붙음) |
| S_sweep_reversal_swing | **활성**(B조 1순위) | 논지·데이터·레벨(H1+ SWING) 전부 성립. 결함: SPEC/blueprint regime 불일치 1줄 |
| L1_fvg_reclaim_day | 수정 후 활성 | 유일하게 노이즈 바닥 보유. 결함: `_fresh` 가 종가만 봐 갭 관통을 못 잡음 |
| RF3_crowd_fade_scalp | 수정 후 활성 | z 파이프라인 lookahead-clean. 결함: taker 확인이 16분 묵은 5m 버킷 → BAR_FLOW 로 교체 |
| A_pullback_swing | **passive** | 풀백 정의 부재(깊이·거래량·HTF 구조 0), 강도식 역방향(이격 최대=확신 최대), 밴드두께 스톱(어제 노이즈 스톱 생산자), 1h 트리거 60분 지연. 09-04 6/6 손실 |
| BM1 | passive | 11조건 AND 과잉 접속 + 내부 모순(모멘텀 필터가 모멘텀 차단) → 발화 0 수렴 |
| BM3 | passive | Supertrend flip 지연 + 임펄스 상단 절반 진입 + 5m 트리거에 3ATR 스톱 |
| C1 | passive | 거래량 0 + 고정 strength 0.78 + 6 detector 다중비교 |
| C2 | passive(수정 후 재검토) | 폴/플래그 기하는 타당, 거래량 증거 0 |
| L2 | passive | 거리창 0.30ATR(0.075%) < 수수료 바닥 0.303% → 창의 75% 구조적 거부 |
| L3 | passive | 41개 기울기 격자 + 공허한 touch 계수 = 과최적화, 노이즈 바닥 없음 |
| L4 | passive | TP=BB 중앙선(0.08~0.15%) < 바닥 0.303%, RR ≤0.6 |
| RF1 | passive(VWAP 서브타입만 재검토) | Keltner+RSI50 교차 논리 모순(zero-fire 의심), "VWAP" 이 29봉 롤링 VWMA |
| RF4 | passive | 임계 0.0005 는 시스템 자체 정의(0.003)의 1/6 + **가격 트리거 없음(조건≠이벤트)** → 반복 진입 |
| RF6 | passive | 자인된 채굴 부분집합(+EV 포켓 선택) + 펀딩 flat 조건 자기모순 |
| R_gex | passive | day 정책 스톱 1.0% 대비 보상 ≈0.3% = RR≈0.3, max-pain pinning 의 crypto 유효성 근거 0 |

룩어헤드(S0): 네 렌즈 전부 **0건**(확정봉 절단·admission bound·z 자기제외·PIT 시계 다층).

## 2. 수술 계획 (슬라이스 · 소유 파일 · 검증)

**배치 1 (09-05 착수, 병렬 4)**
1. **06 RR 하드 게이트** — `RiskLimits.min_reward_to_risk` 1.2(prior), `reward_to_risk_below_floor` deny(수수료 바닥 직후·타깃 없는 intent 는 제외). 파일 risk/engine·models, config, bootstrap.
2. **시장관 층** — `observe/market_view.py`: 틱 공통 시계(F5) · BTC 선행 · `btc_bias(UP/DOWN/NEUTRAL)`(H4·H1 구조+regime) · 상대강도(gk_vol 정규화 1h/4h 수익률 랭크, 같은 close_time 기준) · 선별(BTC 항상, 롱=RS 1위 if bias≠DOWN, 숏=RS 최하 if bias≠UP) · 노출 예산(롱/숏 각 ≤2R, 넷 ≤2R). 04 arbiter/opportunity_gate 에 binary 유니버스 규칙(`market_view:not_selected`·`market_view:exposure_budget`), MarketView 부재 시 선별 미적용+사유(공급 0 회귀 금지).
3. **PASSIVE_OBSERVE + 로스터** — ACTIVE 7(B·A5·A6·BM2·S·L1·RF3) / PASSIVE 12. B 리테스트 6봉 창 · S regime 정합 · L1 갭 관통 판정.
4. **데이터 층** — OBI depth 500 · LSR 중복 fetch 제거 · 계정/계정 divergence 추가 · regime H1 신선도(라벨 유지+사유) · 부분 결측 사유 기록 · PRICE_FILTER tickSize.

**배치 2** 5. A6 펀딩 게이트→evidence 대칭 · A6 스톱에 반등 고점 · BM2 스톱 min · RF3 BAR_FLOW 배선. 6. **유동적 관리** M-A excursion 원장(MAE durable 극값·time-to-peak) → M-B 셀별 MFE/MAE 분위수 + `derive_shrinkage_k` 실측 → M-C `kind_giveback_mult`/`kind_sample_count` seam 점화(정책 v5, n=0 이면 book 값 = 현행) → M-D 시간축(charter v3). "논지 사망" 조기청산 = BTC bias 반전 × MFE<proof → 연속 소프트 배수(이진 게이트 금지).
**배치 3** 7. C2(정책 스톱 캡화) — blueprint 가 `min_stop_fraction` 을 알고 그 위에서 TP 를 잡는 계약 역전(정책급, 2렌즈+모델독립). 8. 진입 maker resting(풀백/레인지) + C5 밴드 폭. 9. 공개 WS(markPrice@1s·kline·bookTicker·depth+LocalOrderBook) + 15m 마감 이벤트 스캔 + manage mark 전용 갱신 + reducer 레인 큐.
**측정 계약** — 매일 00:05 KST: 진입 수·승률·E[R]·payoff·RR 분포·drift·deny census·선별/예산 적중·정지 시간. 정책 버전 코호트(v4/v5)로 판독. 2주 전엔 효과 단정 금지.

## 3. 대표님 판정 사항(잔여)
- keepalive 활성화 = control 레지스트리 staged 잡 커맨드 `bot start`→`bot keepalive` + jobs 이동(타 세션 작업 중이라 lead 미접촉).
- `min_reward_to_risk` 1.2 prior 동의(실현 RR 분포로 재산출 예정) · 노출 예산 롱 2R/숏 2R/**gross 3R**(§6 — 첫 판의 "넷 2R" 은 양측 상한 아래서 항진명제라 gross 로 교체, R = 기준 트레이드 1건 리스크) · 활성 7/passive 12.

## 4. 실행 결과 (09-05, 배치 1~3 — 코더 8 편집 전용·셸 금지, lead 일괄 검증)
| 슬라이스 | 결과 |
|---|---|
| 06 RR 하드 게이트 | `RiskLimits.min_reward_to_risk` 1.2(prior) · `reward_to_risk_below_floor`(수수료 바닥 직후, 타깃 없는 intent 제외) · 다이얼/예시/라벨 · 기존 RR<1.2 픽스처 4건은 기하 불변·한도만 명시. ADD 레인 RR 게이트는 보고만(no-retreat 로 조여진 스톱에서 비가 발산 — 별도 판정) |
| 시장관 층 | `observe/market_view.py`(bias UP/DOWN/NEUTRAL = H1·H4 구조 일치 ∧ regime≠RANGE ∧ taker z 비모순 · RS = 변동성 정규화 1h/4h 분수 랭크 평균, 같은 close_time · 선별 · 노출 예산) · scan 틱 공통 시계·BTC 선행·관측행 `tick_as_of`/`market_view_json` · 04 게이트 `market_view:not_selected`/`:exposure_budget`(부재·stale 시 fail-open + 사유) · bootstrap 단일 홀더 주입 + 다이얼 `market_view.max_side_r/max_gross_r`(§6 에서 단위·gross 교정). Hurst 롤링 밴드는 측정 후 미채택 유지 |
| 로스터 | `StrategyState.PASSIVE_OBSERVE`(탐지·원장 O, materialize X — `REJECT:passive_observe`) · ACTIVE 7 / PASSIVE 12 · composition `runs_detectors` · scan `strategy_state=spec.state` · 데스크 "관측 전용" 칩 · B 리테스트 6봉 창 · S regime 정합(SPEC 쪽) · L1 갭 관통 판정 |
| 활성 무기 수정 | A6 펀딩 게이트 → 대칭 evidence(차단 0) · A6 스톱 = max(EMA20+1.5ATR, 반등 고점+0.25ATR) + noise_buffer 선언 · BM2 스톱 min(band.middle 제거) · RF3 taker → `BAR_FLOW.delta_z` organ(5m 버킷은 기록만) · RF3 RR 주석 → 06 게이트 |
| 데이터 층 | OBI depth 100→500(BTC 밴드는 여전히 부족 — 테스트에 명시) · LSR 중복 fetch 제거(13 GET/심볼) · regime H1 stale 라벨 유지+사유 · 결측 사유 census · PRICE_FILTER tickSize 수집(소비 미배선 — LevelConfig fingerprint 판정 대기) · D-3 계정/계정 divergence 생산 + allowlist + replay 컬럼(소비자 0, z 임계 재보정 필요) |
| WebSocket | `binance_streams.py` MarketStreamCache/Collector/StreamBackedPublicSource(markPrice@1s·kline 확정만·bookTicker·depth@100ms + LocalOrderBook 배선) · capture WS-first census seam · REST 폴백 byte-identical · 소켓 사망 = blind ≠ quiet · 정책 점검 S0 0 · REST 삭감은 다음 슬라이스 |
| 유동 관리 | `learn/excursion_stats.py`(position_excursions·management_coefficients, PIT 봉인) · exit_review 에 mae_r/peak_giveback/time_to_peak · `derive_shrinkage_k` 첫 소비 · charter `_shrinkage_weight(n,k)` 점화 · 정책 v5 · bootstrap 배선(excursion_store → exit_review·entry_pipeline) · 빈 store = book 값(데이터 롤백) |
| 일일 리포트 | `scripts/analysis/daily_self_review.py` + `daily_retro_notify.py` 전면 교체(죽은 V2 pack 리더) · 00:05 KST `--serve` · once-marker · 조정 후보 규칙(자동 적용 0). 봇 내부 레인 편입은 후속 |
| **회귀** | `tests/auto_trade` **6,281 passed, 1 skipped**(replay e2e 6건 = 스크립트 데이터셋 A5 기하 RR<1.2 → 테스트 config 로 RR 하한 명시 후 45/45) · `tests/` 514 passed(일일 리포트 반올림 허용오차 1건 정정 후 25/25) |

## 5. 재기동 실측 (09-05 07:38 KST, PID 31476)
- 부팅 `reconciling → running` 0.02s · 튜닝 `risk.per_leg_margin_fraction=0.1` 로드 · 심볼 5 · 열린 포지션 1 복귀 · Traceback 0.
- **시장관 층 가동**: `market view[1]: bias=neutral active=True long=[BTC, ETH] short=[BTC, XRP] ranks={ETH:1, SOL:2, BNB:3, XRP:4}` — 첫 틱부터 선별 활성.
- **WebSocket 실측 — 호스트 제약 발견**: 결합 스트림 연결·`bookTicker`·`depth@100ms` 정상(5심볼 로컬 호가북 60s 내 전부 synced), 그러나 `markPrice@1s`·`kline_*` 프레임은 **0**. 단일 스트림 프로브(`/ws/btcusdt@markPrice`, `@markPrice@1s`, `!markPrice@arr@1s`, `@kline_1m`, `@aggTrade`, `@miniTicker`, `continuousKline`)도 전부 연결은 되지만 **프레임 0**, `fstream-mm` 는 403. 오프라인 캔 프레임으로 파서는 3종 전부 정상 → 코드 결함이 아니라 **이 호스트(한국)에서 바이낸스 선물이 해당 스트림을 배달하지 않는 지역 제약**으로 판정. REST 폴백이 설계대로 mark·klines 를 계속 공급하므로 거동 무영향(census `mark=0 bars=0` 은 정직한 0). 후속: 무배달 스트림은 구독 제외 + "venue silent" WARN 1회, mark 지연 축소는 REST 주기 단축/`bookTicker` mid 활용으로 우회 검토.

## 6. 배치 1~3 적대 검수 (09-05 오전, safety-auditor + quant-reviewer · opus · read-only · diff 56파일 +4,820) → 조치

**S0 = 0 (양 렌즈 일치).** 실거래/서명/listenKey 신설 0 · kill/청산버퍼/no-retreat/06 단일경로 무손상 · WS kline `x==true` 만 admit + REST 우선 · excursion 원장 PIT 이중 봉인 · PASSIVE materialize 차단 단일 호출부 확인.

| # | 렌즈 | 판정 | 내용 | 조치 |
|---|---|---|---|---|
| S1 | 양쪽 | **accepted** | **노출 예산이 발화 불가**: `side_exposure` 가 risk_cash/equity(자본 비율)를 2.0 과 비교 — heat 캡 6% 아래서 최대 0.06. 대표님 승인 가드가 무효였고, 테스트도 같은 단위 오해(risk_cash = 1.9×equity)를 박제해 못 잡음 | R = 기준 트레이드 1건 리스크(`max(style_base_r)`=1%) 배수로 정의(`unit_risk_fraction` **필수** 인자) · 게이트 후보도 같은 단위 · 도달 가능성 테스트(3×1R 롱 → 2R 상한 발화) 추가 |
| S1-1 | quant | accepted | RR 게이트 분자(불리한 진입가 앵커) / 분모(reference 앵커) 불일치 → 비 ~30% 과대(선언 1.2, 실효 ≈0.93) | 두 다리 모두 불리한 진입가 기준 `(target−adverse)/(adverse−armed_stop)` · 진입가가 스톱 도달/관통이면 거부 |
| S1-2 | quant | accepted | 집행 tail R→가격 환산이 무효화 거리(정책 스톱이 바인딩하면 과소) | 무장 스톱 거리(`stop_fraction×reference`)로 환산 — ADD 레인과 동일 정의 |
| S2-2 | safety | accepted | RR 하한이 ADD/LEG2 레인(`risk/management.py`)에는 없음 — "universal" 주장 거짓 | ADD 레인에 동일 정의로 `reward_to_risk_below_floor` 추가(리스크 = 무장 `current_stop`) |
| S2-2 | quant | accepted | 넷 상한 `\|롱−숏\|≤2R` 은 양측 2R 아래서 항진명제(죽은 조항) — 2R+2R 북이 "넷 0" 으로 통과 | **gross** `롱+숏 ≤ 3R` 로 교체(다이얼 `market_view.max_gross_r`, 구 키는 부팅 실패로 잡힘) |
| S2-3 | safety | accepted | 시장관 stale 한도가 코드 기본 45s×2 상수 + 틱 시작 시각 기준 → 스캔 주기 다이얼 올리면 선별 조용히 영구 해제 | bootstrap 이 **설정된** 주기 × 3(2 cadence + 틱 소요) 주입 · 기본 상수도 3× |
| S2-5 | quant | accepted | B 무기 `max_extension` 가드가 최대 6봉(90분) 과거 수용봉에서 판정 → 달아난 돌파를 계속 발화 | 최신 확정봉으로 "경계 반대편 마감 아님 ∧ 이격 ≤ 상한" 재판정(수용봉==최신봉이면 byte-identical) |
| S2-6 | safety | accepted | 로컬북 재동기화 루프가 `CooldownRequired` 를 삼키고 5s 마다 weight-20 GET 재발화 → 429 그라인드 | 루프 전체를 `Retry-After`(없으면 60s) 동안 정지 |
| S2-7 | safety | accepted | PASSIVE 강등 이전에 쓰인 durable 시나리오의 READY intent 는 05→06→07 로 계속 진입(materializer 는 신규만 방어) | 04 게이트에 강등 무기 **deny-list**(`specs − entering_specs`) → `strategy:not_entering` 보류(TTL 만료). allow-list 는 하니스 픽스처 무기에서 fail-closed 라 기각. `entering_specs` 첫 소비자(S3-12) |
| S2-7 | quant | accepted | 호라이즌 참여 수 다른 심볼의 분수 랭크 평균(4h 결측 심볼이 1h 만으로 1위 가능) | 전 호라이즌 참여 심볼만 순위(`rank_partial_horizons:<sym>` 사유) |
| S2-4/5 | 양쪽 | accepted(부분) | charter `kind_mult×kappa_scale` 곱이 κ 이중계상 + 상한 1.6→2.56× 로 확대 · k 가 net_r 로 측정돼 giveback 신용도에 전용("MEASURED" 라벨 거짓) · `derive_shrinkage_k` "live 미호출" 주석 거짓 | 곱을 `[0.6,1.6]` 로 클램프(상한 종전 복귀) · 라벨을 "net_r 프록시 k" 로 정직화 · 주석 교정. **κ 정규화 분모·giveback 자체 k 측정은 미완**(계수 실효 가중 승격 전 필수) |
| S2-1 | quant | uncertain→기록 | RS 분모가 자기 총변동성이라 알트 전부 BTC 추종 시 변동성 정렬로 붕괴 | 코드 주석에 한계 명시. 교체는 `market_view_json` 원장으로 두 순서 대조 후 |
| S2-8 | safety | uncertain | 공급 축소 5중 복합(7무기·유니버스·RR·A6/BM2 스톱 확대→RR 하락·예산) | 06 deny 사유·04 defer 사유 census 를 일일 리포트에서 확인(측정 전 단정 금지) |
| S2-9/S3-10 | safety | accepted(문서) | `book_ticker` 는 신선 시 GET 을 건너뜀 — "same REST requests" 주장 거짓 | 클래스 docstring 을 override 별로 정직화(≤1s 스트림 호가 vs REST RTT 비교 명시) |
| S3-11 | safety | accepted(문서) | `rest_depth` 는 현재 `depth` 미오버라이드라 alias | bootstrap 주석 정직화(미래 오버라이드 대비 핀) |
| S3-14 | safety | 기록 | BTC 선행 캡처가 H1 경계에서 BTC 만 새 봉 결측 → 그 틱 `bar_misaligned` 전원 → 선별 off(fail-open, 시간당 1틱) | 미조치 — 관측 후 판정 |
| S3-13 | safety | 기록 | `crowd_top_account_divergence` 소비자 0 | 잔여 판정(기존) |

기각(실코드 대조): 타깃 없는 intent 우회(무기 15종 전부 tp1 단일) · 다중 TP 과차단 · CellKey 대소문자 조인 · 스트림 kline close_time 관례 · A6 구조선 출생 즉시 무효화 · 소켓 사망 후 stale 북 · MAD 0 inf · PASSIVE 판정 사이트 누락.

## 7. 라이브 사고 — 로컬 호가북 hot path 가 manage 워커를 죽임 (09-05 08:19~08:43 KST, PID 31476)

**증상**(`ctl bot status` 실측 08:44): 하트비트 5.9분 정지 · kill 래치 ON `worker_critical:manage`(epoch 26) · scan `deadline_skipped` 5심볼 전부 · `MarkUnavailable` · 시장관 `anchor_frame_missing`. 로그: 08:19 부터 manage/exit 틱 `TimeoutError` 5연속(manage 틱 4.6~5.0s, `flow_reads` 2.6s·`lease_acquire` 1.3s — cpu 0.02s 인데 wall 초 단위 = 대기) → 08:24 manage/exit 워커 사망 → 08:38 재시작 예산 소진 → kill 트립 → 08:43 scan 워커도 사망. slow op 히스토그램: 어제 ≤31/h → 재기동 후 75·221/h.

**근본원인**(py-spy dump, 추정 아님): 스레드 `market-stream-collector` 가 프로세스 CPU **2,791s/3,061s(91%)** 를 점유하며 `LocalOrderBook.apply → _validate_current → _make_view(None)` 에서 실행 중 — **diff 프레임마다 양측 전체 정렬 + BookLevel 전량 생성**. 1000-레벨 시드가 diff 로 수천 레벨로 자라고(설계상 의도), 실측 depth 28 프레임/s(+bookTicker 132/s) 에서 O(N log N)/프레임 → GIL 독점 → 전 레인 sqlite 대기 → 틱 타임아웃. 전날엔 WS 평면이 없어 미발현(배치 2 가 도입한 회귀).

**수정**(`ad4f210e`): 프레임당 검증을 교차 여부(`max(bids) >= min(asks)`)로 축소 — 정렬·유일성은 dict 구조상 보장, 뷰는 읽기 시 1회(scan 틱당 심볼 1회). 테스트: apply 200회에 `_make_view` 호출 0 + 교차 계약 유지. **재기동 08:50 KST(PID 46972)** 후 실측: 부팅 0.005s → running · 첫 틱 5심볼 healthy·시장관 활성(long BTC/SOL, short BTC/XRP) · 하트비트 4s · slow op 0 · 114s 시점 프로세스 CPU 21.3s(부팅 포함) / 최고 스레드 9s(**8%**, 종전 91%). 잔존 래치는 조작자 CLI `kill-clear --metric worker_critical:` 로 해제(08:51, 원인 제거 후) → `kill_entries=0`.

**잔여**: ① 구 프로세스 graceful 종료 시 `RuntimeCleanupError: telegram command desk did not stop before the shutdown deadline` 1회(종료 경로, 거동 무영향 — 별도 판정) ② 북 크기 상한 없음(거래소 실제 잔량 수준으로 유계, 메모리 104MB — 관측 유지) ③ 이 사고는 정적 검수 2렌즈가 못 잡은 **환경·시간 개입 계열**(§3-O⑥) — 실가동 30분 내 발현. 재발 감사 = `ctl bot status` 의 하트비트·slow op 카운트를 일일 리포트에 편입(후속).

## 8. 데스크 UI/UX — 캠페인 3차 생산자의 첫 화면 소비자 (09-05 오전, 대표님 "추가된 데이터·오더북 표시 · PC+모바일 · aibrain uiux 참고 · LLM gemma 반영")

**참고 근거**: aibrain `main/teams/uiux`(팀 폴더는 비어 있음 — 역할은 `role-links.v1.json` uiux-production, 자산은 `apps/uiux-archive` Frontend Atlas · 승인 컬렉션 0건) → impeccable 카탈로그 검색 3회(trading terminal/order book/mobile dense dashboard: uxsnaps crypto-exchange·stock-market dashboard, ui-ux-pro-max Data-Dense Dashboard — 라이브 열람은 uxsnaps 429 로 `latest check unavailable`) + `reference/product.md`(register=product: 밀도·일관 어휘·상태 모션만·표시 폰트 금지). 기존 토큰(그라파이트 램프·`--rise`/`--fall`·`.card/.kv/.strip`)을 그대로 쓰고 새 카드 3종만 얹었다(Atlas DESIGN: 값과 이름만, 장식 0).

**데이터층(`desk_data.py`, 읽기 전용·재계산 0)**: `market_view_payload/for_symbol`(observation_snapshots.market_view_json 최신 틱 — 편향·상대강도·롱/숏 유니버스·사유 KR·stale=주기×3) · `order_book_payload/board`(obi_json — 불균형·매수/매도 명목·스프레드·레벨·밴드 커버·출처: 레벨 수 > REST 한도면 "로컬 호가북(WS 전량)" 사실 추정, 아니면 미구분 명시) · `exposure_from_claims`(순수)+`exposure_budget_payload`(포지션 mark 기준 risk_cash + 활성 예약, R=`max(style_base_r)`, 상한=코드 기본+튜닝 override — 04 게이트와 같은 산식) · `parse_census_line`+`stream_plane_payload`(census 로그 2줄 → 프레임/s·동기·침묵) · `excursion_census_payload`(learning.sqlite3 excursion/계수 — 0건이면 "book 값" 명시) · `GATE_REASON_KR` 에 04 보류 코드 3종+06 신설 사유 등록.
**서버(`crypto_desk.py`)**: `/api/trade` 에 5섹션(`_section` = 실패도 사유로 도달), `/api/observe` 에 `order_book`·`market_view`.
**UI(`desk_ui.html`)**: 운영 뷰 KPI 스트립 아래 **시장관 밴드**(3칸: 시장관 / 방향 노출 예산 게이지 / 호가 압력 ±10bp 5심볼 + WS 평면) · 관찰 페이지 aside **호가북 카드**(양측 명목 바·불균형·스프레드·레벨·시장관 멤버십·출처) · 운영 우열 **유동 관리 표본** 카드. 반응형: 72rem 2칸(호가 압력 풀폭) · 56rem 1칸(Atlas 구분선) · 게이지/바 `prefers-reduced-motion` 무효 · `role=meter`/`aria-label`.
**검증**: `tests/test_crypto_desk.py` +4(원장 인용·R 산식·census 파서·배선/모바일 CSS/사유 표기/서버 섹션) → 88 passed(node --check 포함) · 데스크 재기동(`--teardown/--ensure`, 봇 무영향) 후 실브라우저: 1440px 3칸 밴드·375px 1열 스택·관찰 호가북 카드 "로컬 호가북(WS 전량)" 표기, 실값 = 시장관 중립·롱 BNB/BTC·숏 BTC/XRP·숏 0.51R/2R·WS 281 f/s·동기 5/5·침묵 3스트림.
**LLM**: 타 세션의 `ollama_client.DEFAULT_MODEL` gemma4:12b 교체 + `think:false`(사고형 모델 JSON 공백 방지) 확인 — ollama `/api/ps` 에 gemma4:12b 적재 실측, 테스트 4 passed. 데스크·복기·관리 shadow·브리핑 스크립트 문서의 `qwen2.5:14b` 잔존 5곳을 기본값 참조로 정직화(소비자는 전부 `ollama_model()` 경유라 코드 변경 0).
**미완/정직**: OBI 출처 provenance 는 원장이 안 남겨 화면 추정(레벨 수 규칙)에 의존 — 생산자에 `source` 필드 추가는 후속 · uxsnaps 라이브 열람 실패 · 디자인 승인 컬렉션이 0건이라 "Atlas ID 차용" 없음(기존 제품 토큰 우선 규칙 적용).

### 8-b. 2차(10:20, 대표님 "남은 작업 전부 · 외부 오픈소스·트위터 디자인 참고")
**참고 수집(agent-reach: Twitter via OpenCLI 사용자 Chrome 세션 · GitHub gh · Exa)**: X 검색 4회(trading terminal/order book/mobile crypto/fintech dashboard) 상위 게시물 열람 — 거래소 터미널(차트 중심 + 우측 호가 ladder, 누적 depth 배경 바), 다크 네이비 차트 터미널(핵심 레벨 표기), 모바일 디자인 시스템(Inter Tight 22/28 semibold −0.7px · 그룹 카드 · 44px 타깃), 관제형 대시보드(KPI+피드) · GitHub `NoFxAiOS/nofx`(12.8k★ — KPI 스트립 + "recent decisions" 피드 + 포지션 표) · `RAYDENFLY/quantumterminal`(호가 히트맵·누적 depth·멀티패널 L1·상단 tape) · Vercel Web Interface Guidelines(command.md 190줄) 대조. 채택 = ①ladder(누적 배경 바·벽 ◆) ②상단 tape ③결정 피드 ④44px 터치·touch-action·theme-color·text-wrap. 기각 = 히트맵(WS 원장 없음·CPU 사고 직후라 프레임 처리 추가 금지)·마퀴 티커(product register: 장식 모션 금지)·글래스/그라디언트.
**구현(`09f5134c` 후속 커밋)**: 관찰 호가북 카드에 **호가 사다리**(데스크 직접 공개 depth 50 → 양측 10레벨, 누적 명목 배경 바·양측 공통 분모·벽 = 중앙값 3배, mid·스프레드, 출처 "봇 원장 아님" 명시, 5초 캐시·가중치 2) · 브리핑 **코어 5 테이프**(가격·24h·호가 압력 바·시장관 앵커/롱/숏/RS — 매매 표면 인용) + **봇 결정 피드**(관리 판정 최근 6) · 차트 폴링 **증분 update**(같은 창이면 꼬리 1~2봉만 `series.update`, 세로 창 applyOptions 는 변경 시만) · 모바일 44px 타깃(`.btn.mini/.tabs/.brief-lenses/레일`)·`touch-action: manipulation`·`theme-color`·`text-wrap: balance`. 테스트 +2(사다리 순수 함수·배선) → 86 passed. 실브라우저 1440/375 확인(사다리 벽 6개 실표시, 테이프 5행, 피드 6행).
**정직**: 트위터는 사용자 Chrome 세션(OpenCLI)으로 읽기만 했고 쿠키 저장·게시 0 · 참고 이미지는 브라우저로 열람만(다운로드 0) · 히트맵/L1 멀티패널은 미채택(근거 위) · OBI provenance 생산자 필드는 여전히 후속.

## 9. 전수 검수 — 대표님 "FINNHUB/FRED 키 없음 · LLM 배선 어긋남 · 폴더·파일·코드 샅샅이 전수조사해 흠없게" (09-05 11:00)

**증상 2건의 근본원인**
- "FINNHUB 키 없음 · FRED 키 없음": 키는 `.env` 에 있음(길이 40/32). 데스크는 `--ensure` 분리 기동이라 `.env` 를 읽지 않았고(`crypto_ctl` 만 봇에 소싱), `macro_source_capabilities` 가 `os.environ` 에서 못 찾아 "missing_credential". → `crypto_desk.main()` 에서 `crypto_ctl.load_env_file` 로 프로세스에 소싱(값 비노출, 셸 값 우선). 재기동 후 `/api/markets.macro_capabilities` = finnhub/fred `configured`.
- "최근 갱신 실패 ValueError — unknown keys: analysis, summary_kr, trading_signals · STALE qwen2.5:14b 08-21": gemma4 가 자유 JSON 모드에서 임의 키를 덧붙여 fail-closed 검증이 브리핑을 통째로 거부 → 2주 전 qwen 브리핑이 STALE 로 남음. 실측 3종 실패(임의 키·`B_breakout_day` 를 근거 id 로·영어 답·라운드 숫자 80,000). → `ollama_client.generate_json(schema=)` Ollama structured outputs(JSON Schema, `additionalProperties:false`, `evidence_ids` enum=허용 목록) + 미지 키/근거 id 는 drop(명시) + 한국어 검증 + 숫자 verbatim 규칙 + 검증 사유 피드백 재시도 3회.

**전수 검수(도구 설치: ruff 0.16.6 · vulture 2.16, venv)**: `ruff --select F,E9,B,PLE` 248건 → **0건**, `compileall` 0 에러, vulture 90%+ 검토.
- **실결함**: `app/manage_execution.py` ADD 레인 post-risk 처분 `except ReservationCapExceeded` / `except ApprovalConflict` 가 **미임포트** → 그 경로가 발화하면 NameError 가 원래 예외를 덮음(ADD 예약 경합 시). 임포트 추가.
- F821 나머지 21건 = 문자열 타입 주석(Conviction·ManageDecision·ManageDecisionRecord·DecisionContextSnapshotV1·ExecutionEvent·SemanticReplayResult·Mapping·Optional) → TYPE_CHECKING 블록·typing 보강(런타임 무영향).
- 데드코드: 미사용 import 98 · placeholder 없는 f-string 80 · 미사용 지역변수 33(무기 detector 8종의 버려지는 `closes/prior/bars_1h` 계산 — 호출마다 낭비) 제거. 부수효과 있는 바인딩(검증·출력)은 표현식으로 유지.
- 오탐: `redirect_request(..., newurl)`·`log_message(fmt)` 시그니처 인자 — 유지.
- 회귀: **6,458 passed**(데스크 브리핑 검증 계약 갱신분 포함) · 봇 재기동(PID 28980, 하트비트 정상, kill 0) · 데스크 재기동.

**LLM 수렴 과정(정직 기록)**: 재생성 6회 — ①임의 키 3종 → 스키마 ②근거 id 에 전략명 → enum ③영어 → 한국어 검증+피드백 ④80,000(뉴스 "80K" 축약) → k/m/b 확장 ⑤79,000·⑥79,600(반올림 단위만 바뀜) → 규칙 문장으로는 수렴 안 함 → **검증기의 관측 숫자 집합(164개)을 CITABLE_NUMBERS 로 프롬프트에 직접 제시** + …000/…500 반올림 인정. 결과: 7회차 실행에서 3회차 시도 통과 → **gemma4:12b 한국어 브리핑 저장(02:24Z)**, 데스크 `/api/briefing.ai` = model gemma4:12b · stale False · last_error None. 다른 생산자: manage_shadow 1건 생성 OK · trade_review 대상 없음(정상). `ollama_client` 의 `num_ctx 20,480` 은 aibrain/control 세션의 공유 계약(다른 num_ctx 호출이 모델을 재적재시키는 실측)을 그대로 커밋에 포함.

**WS 코더(편집 전용) 결과**: `SUBSCRIBED_STREAMS` 단일 목록 · 종류별 침묵 창(`max(300s, 2×발행주기)`, kline_15m 1800s) · 무배달 종류는 다음 재연결부터 구독 제외 + WARN 1회 · 전부 침묵이면 전량 재구독 · `live_quote_mid`(라벨 필수, REST 폴백 없음) · manage `_arm_stop` 손실측 가드만 live mid 로 교체. **프레임 mark 교체는 정직하게 보류** — `ManageFrame.mark_price`/`max_favorable_r` 은 decision record 의 `available_at`(=watermark) 에 digest 되므로 watermark 이후 수신 호가를 넣으면 09 원장 lookahead(S0 클래스). 해제 경로 = manage 틱이 자기 PIT 프레임을 발행하도록 재설계(별도 슬라이스).

## 10. 분석 알고리즘 전수 감사 — 대표님 "지지·저항선이 미친듯이 촘촘 · 차트분석·지표분석·예측 알고리즘 전부 뜯어 타당성·개선·더 좋은 방법 조사해 업데이트" (09-05 12:00~13:30 KST)

**편성**: quant-reviewer 3렌즈(opus, read-only) = ①레벨/S-R ②지표·레짐·수급 ③예측·점수·캘리브레이션 → lead 측정 → 코더 5(opus, 편집 전용·셸 금지, 파일 소유 분리) → lead 회귀 1회. 모델-독립 채널 미사용(self-reviewed, no cross-model — 신호·수식 변경 P1/P2/P4 는 측정 결과로 **기각·보류**했으므로 코드에 반영된 것은 계약·비용·이원화 교정만).

**측정 먼저(§3-N — 렌즈 가설을 숫자로 대조)**
- **밀도의 실체(U-1/U-3, BTC·ETH·SOL 라이브)**: 데스크 차트가 그리던 것 = 봇 레벨북 원시 레벨 최근접 10+10+8. 그중 6/10 이 **1h SWING 2-터치 선**(0.1~0.4% 간격). 원시 개수 = 1h swing 17~22 · 4h swing 6~10 · HVN TF당 1~3. 프로미넌스 θ 게이트(렌즈 R3 제안)는 **무효**: 1h swing prominence_atr 최소 1.1, θ=2 에서도 22→20. k 스윕 = BTC 1h k=2 22(3터치+ 14) · k=3 13(7) · k=4 8(5) · k=5 7(2). **k·터치 하한은 파라미터 판정(효과 미측정)이라 코드 미변경, 대표님 판정 항목으로 올림.**
- **06 24h census**(risk_decisions): allowed 4 / deny 452 — `size_below_economic_floor` 282 는 **전부 09-04 04~09 UTC**(레그당 증거금 다이얼 활성·재기동 전, margin_capacity 30 USDT 바인딩) → 이미 해소. 09-04 22 UTC 이후 활성 deny = `reward_to_risk_below_floor` 12(L1 10·A5·A6) + fee floor 1 → 04 목표 하한을 06 자(RR×무장스톱)와 결속하는 것이 정확한 다음 레버.
- **레짐 축 census**(신설 `scripts/analysis/regime_axis_census.py`, 6심볼×1,018 H1): ADX decisive 75~79% · Hurst 0.1~0.4%(SOL 34%, ADX 합치 57%=동전) · **Lo-MacKinlay VR(q=8) 강건 z* decisive 0.0%**(렌즈 P2 "Hurst→VR 대체" **기각** — 같은 창에선 VR 도 死축) · ER(14)≥p80 의 ADX 추세진입 선행 중앙값 0~1봉(렌즈 P1 "ADX 26봉 지연→ER 축" **미지지**). 축 교체 근거 없음 → 비용 결함(리플레이 Hurst 21회/프레임)만 제거.
- **점수 캘리브레이션**(신설 `scripts/analysis/score_calibration.py`, PIT visible_at 조인): 짝 33건(점수 시나리오 5,943 중) · structure ρ=0.15 n=26 평균 −0.42R · 전 그룹 표본부족. 현 점수는 실현 R 을 예측한다는 증거 없음 — 2주 표본 후 재측정.

**반영(코더 5 + lead 마감, 회귀 = tests 전체 PASS, 변경 파일 ruff 0)**
1. **레벨북 교차-TF 동종 병합**(`levels/book.py`): 같은 kind(SWING↔SWING, HVN↔HVN, POC/LVN) 이 여러 TF 창에서 같은 가격에 발행되면 하나로 — swing `_cluster` 와 같은 2조건(대표가 간격≤분리거리 ∧ 합집합 스팬≤분리거리), 자 = 관측 도메인 1개, 앵커 = 최저속 TF 멤버의 **실좌표**, touch_count=max(합산 금지: 4h 피벗봉이 1h 피벗봉을 포함), provenance 최저속 우선 정렬 + `metadata.confluence/merged_timeframes`. kind 는 절대 넘지 않음(소비자 kind 필터 보존). `query.level_horizon_seconds` slowest-wins 가 계약→실거동. 새 상수 0.
2. **04 목표 하한 = 06 자**(`structural_target.py` `StructuralTargetPolicy.min_reward_to_risk`+`stop_fraction_by_style`, bootstrap 주입 = `limits.min_reward_to_risk`·`style_base_r/target_notional_fraction` → day 1.2%·swing 1.2%·scalp 0.6%): `nearest_target_clearing_cost(..., style=)` — **13 무기 + pattern_retest + R_gex 핀 전부** 배선(코더가 8종 하고 멈춘 것을 lead 가 §3-K 로 전수 마감). 검증 경로(geometry.validate·entry/manage_execution·risk/management)는 수수료 하한 유지(선택>검증 = 안전 방향, 문서화).
3. **day/swing TP 후보 H1+ 필터**(A5·A6·BM3, `query.level_meets_min_timeframe` 공개) — 3m/5m 매물대가 day/swing TP 되는 경로 차단. scalp(BM2·RF1·RF3·RF4·RF6)는 의도적 무필터(주석).
4. **레짐 리플레이 = ADX 축 단독**(`conditions.py` P3): 프레임당 Hurst 21→1, 480봉 경계 넘김이 만들던 가짜 revision 제거. 라벨표 단일화(`_regime_from_axes`).
5. **앵커 bias 흐름 부호 = `bar_delta_ratio`**(P6): `h1_delta_z` 는 자기 분포 대비 상대값이라 추세 중 순매수 봉이 z<0 → NEUTRAL 붕괴 경로 제거. `MarketViewInput.h1_delta_ratio` 신설, z 는 census 용 보존(문서 정정).
6. **RSI 무변동 창 → None**(봇 `wilder_rsi` + 데스크 `_rsi14`, 7 소비자 None 처리 확인) · **H4 공급 바닥**(`MARKET_VIEW_H4_MIN_HISTORY_BARS`=150, A6 로스터 의존 제거) · level_regime 문서 [0,1] · desk `_gk_variance` 음수 가드.
7. **학습**: `cost_r_tail` = q90 상위 순서통계(평균 바닥, `net_r_lcb` 재유도로 EdgeEstimate 4 불변식 유지) · `edge_sizing(..., execution_cost_tail_r=)` 3 호출자에 04 feasibility tail 배선(자기참조 게이트 제거) · `PositionOutlook.n_groups` 커버리지 · `derive_shrinkage_k` EPV/n_eff 편향 문서. **미반영 = n<2 LCB 거부**(테스트 5건이 n=1 arm 을 전제 — 별도 슬라이스).
8. **데스크**: 차트 구조층 = **zones**(≤5/측, 합류·터치 가중 선), 마이크로층 = micro zones, 노드 = 1h+만, 0.0006 매직 → 서버 `separation_fraction` · `_cluster_live_zones` 2조건+스팬 캡 2×gap(표시용 미검증 prior) · `_live_level_config()` = 수수료 다이얼 SSOT · 방향 판독 flow 그룹 = 직전 확정봉 `delta_ratio`(영구 ABSTAIN 해소, 도달성 테스트 3건) · payoff 정의 = daily_self_review(승>0·패<0·본전 분리).

**대표님 판정 항목(코드 미변경, 데이터 첨부)**
- 1h SWING 밀도 자체: `swing_pivot_k` 2→3 이면 1h 선 22→13(BTC)·20→13(ETH)·17→7(SOL), 또는 구조 TP 앵커에 touch≥3 요구. 두 안 모두 P&L 효과 미측정 — 표본 없이 바꾸면 §3-N 위반. 제 추천 = 병합+표시 교정(반영됨)으로 2주 관찰 후 k 판정.
- 예측 렌즈 정책급: `bootstrap_mult`(부트스트랩 사이즈 1.0 > 졸업 C밴드 0.6~0.7 역전 — 사이즈 축소 방향) · walk-forward monotonicity 히스테리시스(학습 루프 정책, 모델독립 REFUTE 필요) · 밴드 연속 매핑·deflated threshold.
- 거부(측정으로): Hurst→VR 대체 · ER 추세축 추가 · RS 베타잔차(원장 두 서열 비교 후에만).

**남은 위험**: 새 상수 = `_COST_TAIL_QUANTILE` 0.9 · 데스크 스팬 캡 2× (둘 다 미검증 prior 표기+테스트) · RR 결속은 04 가 tail·티어 배수를 모르므로 06 이 여전히 권위(04 는 사전필터) · `h1_delta_z` 는 src 소비자 0(census 전용 필드).

**재기동 실측(13:23 KST, 커밋 747d17ce → PID 3112)**: 하트비트 정상·kill 0·포지션 1 복귀·시장관 첫 틱 bias=up active(long BNB·BTC)·WS 5심볼 synced. 데스크 재기동 후 실브라우저(1440px, 관찰 BTC 15m): 차트 구조층 = 저항 5 띠 + 지지 5 띠(라벨 `저항 · 1h · 2회 확인`, `지지 · 1h+1d · 3회 확인`), 마이크로 1~2, 점선 다발 소멸 · 구간 폭 최대 0.121%(캡 0.2% 이내) · 병합 실물 = `1h+4h · 4회 확인`, `1h+1d` · 방향 판독 flow 그룹에 `직전 확정봉 기준` 표기(현재는 구조 + / 확정 체결 − 로 균형 0.00 → 정당한 보류, 영구 보류 아님). **관측된 부수 결함(이번 배치 무관, 미수정)**: 구 프로세스 graceful stop 이 `RuntimeCleanupError: telegram command desk did not stop before the shutdown deadline` 로 종료 — 최근 4회 stop 중 2회(23:50Z·04:23Z) 재발, ctl escalate 로 회수됨. 후속 = telegram desk 스레드 stop 데드라인 조인 수정.
