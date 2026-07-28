# aibrain 전수 발굴 원장 (2026-07-27, 대표님 지시 "코인이던 주식이던 싹 가져와")

> researcher(opus) 전수조사 산출을 lead가 실코드 대조 후 등재. 즉시 흡수 2건은 완료, 나머지는
> 랭킹 백로그(각 항목에 CRYPTO 적용처 file 수준 매핑 완료 — 착수 시 이 원장이 SSOT).
> 원 조사 상세 = 본 파일이 요약 SSOT (조사 에이전트 산출 전문은 세션 transcript).

## 즉시 흡수 완료 (2026-07-27 같은 커밋)

| # | 자산 | 처리 |
|---|---|---|
| A1 | `strategy-reviewer` 에이전트 (aibrain invest/agents — quant-reviewer에 없는 4렌즈: 홀드아웃 소진·레짐 knife-edge·파라미터 민감도 고원/봉우리·**사이징 파산위험=S0**) | `.claude/agents/strategy-reviewer.md` 복사 완료 — 전략 산출물 라이브 전 게이트로 가용 |
| A2 | `pipeline/prompts/quant_reviewer.md` **드리프트 봉합** (연구원 실측: §1·§4가 purge된 V2 `engine/**` 경로 지시 — 검수가 존재하지 않는 파일을 읽으러 감) | When-to-use·cohort SSOT·드리프트 표 전부 V3 트리로 재작성 완료 |

## 랭킹 백로그 (착수 순위 — 적용처 실코드 대조 완료분)

| 순위 | 자산 | 핵심 | CRYPTO 적용처 | 성격 |
|---|---|---|---|---|
| **B1 ✅완료** (`f0e94ab5`, 봇 PID 21169) | **LIQUIDATION_CASCADE 피드 — V3 최초 공개 WS** | ForceOrderCollector(!forceOrder@arr·관측 커버리지 epoch·분 합산 cap 50M·l×ap)+스펙 §1.6 literal 분류기(누계 5M·2×ATR15 pinned 20봉·반전종가)+overlay 졸업(비강등 — 수명 ~1분 유계, DERIVATIVE_DISLOCATION 선례). 3채널 검수 S0=0·S1/S2 전건 봉합(blind-as-quiet·frame_id SSOT·레벨북 계기창 abstain·egress 차단). **잔여 census**: 발화율(U-2)·payload 문서 대조(U-1)·지평 감쇠 N(S2-4)·condition_revision(S2-8). DROUGHT = 공식 부재 사유 정정(OBI census-pending). **라이브 확증 대기**: fapi 순단(TLS RST) 해소 후 | observe/{sources/binance_ws,cascade}.py | 완료 |
| **B2** | **승자 포획 2축 giveback + Chandelier max-결합** (stocks/05_포지션관리.md §3④·§4) | arm(MFE≥1R 전 미평가=노이즈청산 방지) × 반납비율(40%) 2축 — 현 CRYPTO는 R 절대량 단축(cap 0.5R). Chandelier는 max-결합이라 **스톱을 절대 느슨하게 못 만듦** + atr_at_entry 동결(PIT). ⚠️문헌 상충 명시(트레일 우위 양립 불가) → **파라미터가 아니라 코호트 대조가 해법** | `manage/stops.py`·`manage/lifecycle.py:52-80`·signal_exit giveback 다이얼 | 지식+prior — 포획률 39% 캠페인의 직접 비교 후보(측정 후) |
| **B3 🟡감사완료·①은 B7과 통합** | **측정 위생 2종** | ②미래키 fail-loud: **감사 확정 — V3 표면 부재**(학습 조인 경로 = 고정 필드 dataclass(ShadowFillRecord)·JSON은 event-id 목록뿐 — STOCKBOT의 자유-dict 스냅샷 클래스가 구조적으로 없음, via-negativa 코드 불요). ①edge 코호트 시스템-청산 제외: **갭 확정** — ShadowFillRecord에 close-reason 필드 부재(실측: 21필드 전수)라 kill/reducer/stale 청산이 신호 청산과 구분 불가 → **B7과 통합 슬라이스**(아래) | learn/calibration.py:588-660(_fold_shadow_fills) | ②완료·①통합 |
| **B4 ✅감사완료** (`715277de`) | **섀도우 생존편향 감사** — 전제 기각: 라이브 resting LIMIT 생산자 0·가격취소 0(§2.1③④ 충족). 실발견=**보호청산 레인만 슬리피지 0**(S2-1, BE 스톱아웃 유령 +2λ) → **수정 배포**(λ 불리곱+fee/role='taker'+모델 v2, 잔여 +1λ=진입λ 이중계상 정직 명문). 이월=②레인선점 S2-2(manage 청산이 스톱관통 봉 선점 — close_reason 표본 축적 후 원장 실측) ③어댑터 선행조건(가격조건 abandon 3종 pre-send 이동 — resting 어댑터 슬라이스 착수 조건 명문) | execute/shadow·app/{exit_execution,ticks,bootstrap,fees} | 완료 |
| **B5 ✅감사완료** (`715277de`) | **총-1R 대조 감사** — ①④⑤ 동치/우위(평단식 byte동일·R분모 ENTRY 동결=교리보다 강함·peak 단조), ② 구조상이(V3=커밋前 사이징, 크래시창 없음=우위), ③ 형태동치·**앵커 열위**(F-1: 우변이 동결 1R 아닌 tick 예산 — 밴드드리프트 2배·언더사이징 보충 반례 성립). **수정 배포**=F-2 proof-cushion 합성바운드(fav≥proof 레거시 유지+pullback 정확해 — 구 무제한 구멍 봉합, 잠금 11종)·F-4 주석 정직화. 이월=F-1(측정 선행: blended_risk/entry_risk 비율 저널 계측 후 동결 여부 판정 — 측정 없이 동결하면 '먹을때크게' 충돌)·F-3 size_ratios 배선(사이징 변경 전용 슬라이스, census-only 명문 완료)·F-5 kappa 코호트 분포·fill-slip 보수화(quant F1, slip-R 실측 후) | manage/{adds,service,charter} | 완료 |
| **B6 ✅감사완료** (`715277de`) | **레벨 격리 감사** — ①병합기 부재로 방향규칙 위반 기전 자체 불성립(격리 실재) ②클러스터 첫값/스팬캡 충족. 실발견=**continuation_break 역전**(S1: role이 build mark 기준이라 진짜 held break은 SUPPORT 재라벨→dead, 반납케이스만 발화 — 리스크증가 PYRAMID 게이트) → **수정 배포**(role-agnostic 몸통관통 + 2봉 신선성[reclaim FP 차단, grok S1] + mark-hold[스파이크-페이드 차단, quant F4] — 3채널이 1차 수정의 과대집합 결함을 적발해 같은 슬라이스 봉합). 이월 중 **TP 앵커 kind 계약 ✅완료**(`119507ee` 07-28 — 생산자 유니버스 소스+런타임 2층 · 13무기 전수 표(swing 전용 A/B/S·any_sr 10종) · 재료화 실증 2건, 5027 tests). **POC nodes 사문 ✅판정완료**(`d60f1e5f` 07-28 — 배선 기각[봉우리창=POC≈top HVN 중복·평탄창=노이즈]·4집합 정직화(manage 3곳 {HVN}·pattern_retest {POC})·소비자⊆표면 계약 잠금·프로덕션 no-op). 잔여 이월=스냅 분리거리 property | manage/barrier_facts·levels | 완료 |
| **B1-b** | **LiquidationCascadeFade 알파 무기** (quant §3-M: 현 배선은 억제뿐 — 스펙 §2 row2의 P0 알파 엔진은 미구현: 캐스케이드 반전 후 역방향 진입·SL=wick 외부·TP 1.5R·다음 캔들 open) | 스펙 완비·LiquidationCascadeFact를 BLOCK이 아닌 **진입 트리거**로 소비하는 신규 무기(1폴더 플러그인) | weapons/<신규>/ + fact 소비 배선 | 구현(중형) — U-1/U-2 census 후 |
| **B7+B3-① ✅완료** (`8120a83c`, 봇 PID 1873) | **close-reason 계보** — B3-① edge 코호트 위생 + B7 2차진입 census | ApprovedOrder.close_reason(protective 유도/reduce 필수+정규화)→order_facts→fills 전파·SYSTEM 제외 SSOT(kill/exchange_degraded/protection_debt + 포함 근거 명문)·제외 계측·recent_protective_loss_close judge·scan second_entry 태그(leg trigger 폴백). 3채널 S0=0 — grok S1(마이그레이션 오배치=전행 rewrite) 즉시 봉합+lock. **부스트(B7-b) 선결 3건(quant I)**: ①실패 fill의 strategy/position 귀인 축(교차전략 vs 자기 2차 분리) ②fills available_at 축(백데이팅 vs 봇 인지시각 — 부스트=결정이면 필수) ③태그 detail 이동(reasons 순서결합 해제). **census 노트**: 라이브 태그=진실(재계산=lookahead, 코드 lock)·과거 오염은 미제거(전향 위생만 — lineage epoch 이후 컷 권장)·ineligible 토큰(자격 분리)·prefix 네임스페이스(system:/manage:)·PROTECT e2e 테스트·exit_review 재배선(F10) 이월 | execute/models·infra/effect_store·learn/calibration·app/{manage_execution,scan,bootstrap} | 완료 |
| **B8 ✅감사완료** (무수정) | **복원 회계·ADD 마커 감사** — ①복원 중 mutation 0(수집→일괄 준수, V3엔 강제청산 종 자체가 없어 교리보다 보수) ②ENTRY/leg=원자 트랜잭션(교리 초과충족)·ADD 마커=prepare durable(claim/fill 前) ③분기표 fail-CLOSED(4항 AND·스톱 날조 금지·kill 유지). 이월=PYRAMID coid rung-비안정(S2 uncertain: 동적밴드→재시도 identity 이동 — **이중매수 경로 없음 확증**(동기 fill·드레이너 부재), 잔여=outbox row 누적뿐)·은퇴래치 in-process·동일 owner_id fence(안전방향) | infra/{recovery,ownership,effect_store}·entry | 완료 |
| B9 | 사이징 소프트 배수 하한 boot-강제(regime_mult<0.5=boot fail) · 사다리 Bulkowski n=1,956(되돌림 59%·무효화 67%·50/50 실증) · evidence-only 리포트 표면 · 격리 스위치 의미론(진입만 veto) · 불장단타왕 룰 6종(IDEAS.md 기매핑) | — | risk/·scenario/ladder·대시보드·registry | 후순위(각 소형) |

## 기각 (전수 커버 증명 — 연구원 판정 채택)
create 전 도메인·LLM 로스터·에이전트 프레임워크·ai/coding(전역 @import 중복)·스킬 데크(symlink로 기가용)·주식 롱온리 카탈로그(CAN SLIM 등 이식불가)·코인 100선(기존재)·온체인 사이클(1d 지평 불일치)·GEX/LSR/이벤트윈도(기구현)·Wyckoff(S무기 동형).

## 채택 규율
백로그 착수 시: 이 원장 행 → 착수 게이트 → 구현/감사 → 검수 → 배포 → 행 상태 갱신. B1이 최상위(구조 갭 + 수치 명세 완비 + 혁신 상시승인 범위).
