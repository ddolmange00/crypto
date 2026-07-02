# 세션 결과 — 매매 시스템 냉정 진단 (4렌즈 교차 감사, 2026-07-02 21:17)

> 대표님 지시: "현재 시스템이 뭐가 문제이고 어떻게 수정해야 할지 꼼꼼하게 분석, 갈아엎어도 좋으니 냉정한 피드백.
> 전략A/B 번들(엔진+시장상황+조건) default-OFF 플러그인 구조로 업그레이드하고 싶다."
> 방법: read-only 4렌즈 병렬(실동작 추적 / 하드코딩 / 성과 실증 / 전략 적합성) — 전 주장 file:line·실데이터 근거.
> 성과 SSOT = reconstruct_positions net-R, paper(메인넷-가격) 6/5~7/2, guard 적용 n=178. testnet 구간 무효 처리.

## 1. 종합 판정 (냉정 버전)

**"체결 안 되는 봇" 시대는 끝났고, 지금은 "체계적으로 지는 봇"이다.**
- n=178: WR 37.6% · meanR **−0.236** · PF **0.389** · net **−623 USDT**. 95%CI가 0 위인 cohort 0개.
- 단일 지배 실패 모드: **HARD_SL 49건 = −49.5R (전체 손실 −41.9R보다 큼).** 나머지 청산 전부 합치면 +7.6R.
  = 청산·게이트·사이징 문제가 아니라 **"틀린 방향에 자리 잡는" 상류 문제** 하나가 시스템 전체를 침몰시킴.
- 진입 자리 자체는 좋아졌다(71%가 지지/저항 여유 자리) — 그런데 그 "좋은자리" cohort가 −0.405R.
  끝물 FOMO(born_pct 97%)를 고쳤더니 **반대 극단(역국면 dip 매수→chop/추세반대에 썰림)** 으로 이동.
- 엣지가 애초에 얇음: med MFE 0.27R, MFE≥1R 도달 13% — 진입 후 순행이 안 나옴. 청산 튜닝으로 못 고침.
- **갈아엎기 판정: 골격은 살리고 '뇌'를 갈아엎어라.** 파이프라인 골격(enqueue→watcher→fire 3단, 주문
  단일경로, 안전가드 4종, 큐 churn 치료)은 검증됐고 견고 — 재작성 대상 아님. 갈아엎을 것은
  ①방향(국면) 결정층 ②근거 0 결정 상수층 ③열려있는 학습 루프 ④전략 번들층(부재).

## 2. 렌즈별 핵심 (상세 = 각 감사 원문, 본 파일은 종합)

### A. 실동작 (파이프라인)
- 실경로: scan(19엔진→심볼당 max-score 1후보) → build_entry_decision → **enqueue→zone-watcher→fire 3단**
  → executor(게이트 ~16) → risk_engine(reasons 전수누적 ~20) → broker preflight. 단일경로 검증, S0 위반 0.
- 게이트 총량: hard ~43 + soft 12 + 엔진내부 조건 수백 — "67단 AND-체인" 규모는 유효하나 성격이
  hard-veto→score-ensemble 감점으로 다수 전환됨(P1a·도리#1 반영).
- **병목 1위 = enqueue 좌표 산출 75% 탈락(52,718/70,386)인데 사유 분해 계측이 없음(블랙박스).**
- 학습루프: 스케줄러·rollup·shadow 전부 가동 중이나 **라이브를 바꾼 실적 = Kelly 사이징 1개.**
  weapon_weights 영속 0회(WFA kept=0 + cell N<50), lifecycle.json 부재(전 엔진 ACTIVE), eligibility 맵 부재,
  threshold 학습 dormant. "학습하는 시스템"이 아니라 "기록하는 시스템".
- LLM 관리(qwen2.5:3b): 배선 완전·실효는 TIGHTEN_SL 전용(440건 중 집행 213 전부 TIGHTEN_SL, 나머지 8종 0건,
  wrong-side 환각 61건을 가드가 필터). "LLM-assisted 동적 매니저" 목표 대비 크게 미달.
- 문서 stale: SYSTEM_FLOW_MAP "0-fill 직결 갭 2개"는 P1a로 해소됐는데 문서 미갱신. scan.py:731 주석 stale.

### B. 하드코딩
- 수치 사용처 ~475 중 **직관 하드코딩 ~60건/18모듈**. 최악 5개가 전부 라이브 결정경로 척추:
  ①confluence.py 가산상수 전체(자인된-결함 설계가 여전히 grade→leverage 구동) ②TF boost +5/+12/+20/+30
  ③grade 80/70/60 ④레버리지표 ⑤threshold_resolver vol_state **주석(placeholder-OFF) vs 코드(default-ON) 모순
  — SL geometry 직결, 우선 확인 필요.**
- 중복 정의 8클러스터(SEQ RR 문서 1.5 vs 코드 1.3 드리프트 확정, SL버퍼 3값 3경로, funding 임계 SSOT 이탈 2곳).
- 정답 인프라(threshold_resolver YAML+env+학습 3계층)는 실존 — 최대 임팩트 상수들이 그 **밖**에 있는 게 문제.
- 모범 규약(신규 모듈 confidence 태그)이 잘 작동 중 — 레거시 소급이 저비용 고효율.

### C. 성과 실증 (paper n=178)
- cohort: ZoneScenario −17.2R(최대 손실원) · fade 계열(FearGreed/LSR) 합 −12R(과거 "fade −EV 격리" 결론이
  paper에서 재현 — **격리 미집행**) · 신뢰가능 +cohort 없음 · QUEUE_PULLBACK(−0.115)이 상대 최선.
- 청산: TIME_STOP ≈ 0R(과거 "조기청산 기회비용" 패턴 현재 무효), 트레일 +0.189, **HARD_SL −1.009×49건이 주범.**
- fee 드래그 0.107R/건(손실의 45%), gross-win→net-loss 뒤집힘 13건. maker/taker 비중 측정 불가(paper 플랫 요율).
- 계측 갭: enqueue 사유 미기록, entry_decisions 6/21 이전 소실(join 42/177), healthcheck cron 경로 부재로 상시 실패.

### D. 전략 적합성
- CRYPTO_* 플래그 **435개 중 전략성 3개** — 대표님 진단("부품 단위 토글 난립") 정량 확인.
- 그러나 번들 빌딩블록 전부 라이브 실존: PRESETS(엔진셋)·regime_preset_selector·paired_challenger(번들 A/B
  섀도우)·lifecycle EXPERIMENTAL(shadow 단계)·trading_modes("1키→N설정" 주입 선례)·(engine,regime,style) 귀속 키.
- StrategyOpinion 계약은 문서에만(코드 0건). 현재 "전략 추가가 자연스럽게 녹아드는가" = **NO** (엔진 추가는 YES).
- 설계 3안 비교 → **C안 권장: StrategySpec 선언 레지스트리**(frozen dataclass: engines/regime_condition/style/
  gate_overrides/sizing/manage/enabled/stage) + strategy_id 태깅 + 기존 메커니즘 파라미터 주입. 주문경로 불변,
  신설 최소(1파일+태깅+배선). 부속 규약: env 플래그 신설 금지(전략 파라미터=spec 필드), stage: shadow→live.

## 3. 업그레이드 청사진 (우선순위 — 데이터가 정한 순서)

- **P0 지혈 (즉시, 며칠):**
  ① TrendPhase S2 소비 완성(dip-long 억제 + flip 승격 — HARD_SL −49.5R 직격, 이미 설계·S1 완료 상태)
  ② fade 엔진 격리 **집행**(결론은 이미 남 — lifecycle DISABLED_MAINTENANCE 적용, −12R 제거)
  ③ vol_state 주석-코드 모순 해소(SL geometry) ④ enqueue block 사유 분해 계측(1위 병목 블랙박스 제거,
  reason 필드 1개) ⑤ healthcheck cron 경로 수정 ⑥ 문서 드리프트 3건(SEQ RR·FLOW_MAP·scan 주석) 정정.
- **P1 전략 번들층 (C안 구현):** StrategySpec 레지스트리 + strategy_id 귀속 + default-OFF→shadow→live 규약.
  첫 전략은 데이터가 가리키는 조합으로: 전략A = "순국면 + 좋은자리 + QUEUE_PULLBACK 스윙"(현 최선 셀 조합),
  전략B = "추세초입 breakout"(TrendPhase 초입 판별 활용). fade류는 전략으로 묶어 default-OFF 격리.
- **P2 결정 상수 근거화:** confluence 가산·TF boost·grade 경계·레버리지표를 threshold_resolver/spec으로 승격,
  A' observe(effective_breadth)의 검정 트리거(봇ON cohort n) 명시 — 레거시-신식 영구 이원화 차단.
- **P3 학습 폐루프:** strategy_id 단위 성과 귀속 → WFA 게이트 유지한 채 전략 승격/강등 자동화. weapon_weights의
  cell N<50 미달은 전략 번들 단위로 집계하면 표본이 모임(엔진×레짐×스타일보다 셀이 굵음).
- **P4 LLM 관리 재결정:** 3b 전용화(TIGHTEN_SL만 살리고 나머지 8종 액션 룰로 공식 이관) vs 상위 모델 승격 —
  둘 중 하나로 정직하게. 현 상태(8종 선언·1종 발화)는 목표 문구만 부풀린 상태.

## 4. 측정 불가·정직 한계
maker/taker 비중(paper 플랫 요율) · 6/21 이전 자리품질(데이터 소실) · enqueue 사유(계측 부재 — P0④가 해소) ·
n<10 cohort(참고만) · 표본 전체가 봇 단속 가동 구간이라 시장국면 편향 가능(6/16~6/29 공백).

## 5. 검증
- read-only 감사 — 코드 무변경. 수치 전부 reconstruct_positions SSOT + guard(entry_stale 1건 제외) 산출.
- 분석 스크립트: scripts/analysis/cohort_performance_report.py·signal_block_funnel.py 재사용 + scratchpad 신규 2종.
