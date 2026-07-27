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
| **B4** | **섀도우 resting LIMIT 생존편향 함정** (stocks/09_실행 §2.1) | price 기반 취소 금지 — gap-through 손실 trade가 코호트에서 삭제되면 expectancy 상방 편향. reap은 시각/유동성만 | `execute/shadow.py`·`entry/watcher.py`(:128 시각축=안전 확인됨, **gap-through 처분 미확인**) | 감사 1회 |
| **B5** | **불타기 총-1R 불변 수학** (stocks/05 §5) | new_stop=raise_only(avg−total_1R/qty), total_1r **첫 add 동결**, high_water 리셋 안 함→giveback 민감화(보수) — `feedback_pyramid_situation_doctrine`("진짜 위험=평단↑×손절선 결합")을 상수로 묶는 장치 | `manage/adds.py`·`manage/stops.py` | 지식+수학 — B1 불타기 효과 측정 후 대조 |
| **B6** | **레벨 네임스페이스 격리 + 소스별 채움율 실측법** (stocks/02_스캔 §3·4) | 멀티TF 레벨 병합방향 규칙(buy-below→min·break-above→max) 침묵 임계변경 방지 · 소스별 채움율 표(vp 97.7% vs fib 4.7%)로 원료 확정 | `levels/{profile,book,query}.py` — 포획률 근본기전(그리드 해상도) 축의 직접 연장 | 감사+계측 |
| **B1-b** | **LiquidationCascadeFade 알파 무기** (quant §3-M: 현 배선은 억제뿐 — 스펙 §2 row2의 P0 알파 엔진은 미구현: 캐스케이드 반전 후 역방향 진입·SL=wick 외부·TP 1.5R·다음 캔들 open) | 스펙 완비·LiquidationCascadeFact를 BLOCK이 아닌 **진입 트리거**로 소비하는 신규 무기(1폴더 플러그인) | weapons/<신규>/ + fact 소비 배선 | 구현(중형) — U-1/U-2 census 후 |
| **B7+B3-① ✅완료** (`8120a83c`, 봇 PID 1873) | **close-reason 계보** — B3-① edge 코호트 위생 + B7 2차진입 census | ApprovedOrder.close_reason(protective 유도/reduce 필수+정규화)→order_facts→fills 전파·SYSTEM 제외 SSOT(kill/exchange_degraded/protection_debt + 포함 근거 명문)·제외 계측·recent_protective_loss_close judge·scan second_entry 태그(leg trigger 폴백). 3채널 S0=0 — grok S1(마이그레이션 오배치=전행 rewrite) 즉시 봉합+lock. **부스트(B7-b) 선결 3건(quant I)**: ①실패 fill의 strategy/position 귀인 축(교차전략 vs 자기 2차 분리) ②fills available_at 축(백데이팅 vs 봇 인지시각 — 부스트=결정이면 필수) ③태그 detail 이동(reasons 순서결합 해제). **census 노트**: 라이브 태그=진실(재계산=lookahead, 코드 lock)·과거 오염은 미제거(전향 위생만 — lineage epoch 이후 컷 권장)·ineligible 토큰(자격 분리)·prefix 네임스페이스(system:/manage:)·PROTECT e2e 테스트·exit_review 재배선(F10) 이월 | execute/models·infra/effect_store·learn/calibration·app/{manage_execution,scan,bootstrap} | 완료 |
| **B8** | **복원 중 강제청산 회계소실 + ADD 마커 fail-open 규율** (stocks/09 §2.4·5.1 실사고) | 복원 중 수집만·완료 후 일괄 / ADD·leg2 마커는 broker 콜 前 durable(유실=fail-OPEN=이중매수) | `infra/recovery.py`·`entry/idempotency.py` — B4(재시작 신뢰성) 로드맵 재료 | 감사 1회 |
| B9 | 사이징 소프트 배수 하한 boot-강제(regime_mult<0.5=boot fail) · 사다리 Bulkowski n=1,956(되돌림 59%·무효화 67%·50/50 실증) · evidence-only 리포트 표면 · 격리 스위치 의미론(진입만 veto) · 불장단타왕 룰 6종(IDEAS.md 기매핑) | — | risk/·scenario/ladder·대시보드·registry | 후순위(각 소형) |

## 기각 (전수 커버 증명 — 연구원 판정 채택)
create 전 도메인·LLM 로스터·에이전트 프레임워크·ai/coding(전역 @import 중복)·스킬 데크(symlink로 기가용)·주식 롱온리 카탈로그(CAN SLIM 등 이식불가)·코인 100선(기존재)·온체인 사이클(1d 지평 불일치)·GEX/LSR/이벤트윈도(기구현)·Wyckoff(S무기 동형).

## 채택 규율
백로그 착수 시: 이 원장 행 → 착수 게이트 → 구현/감사 → 검수 → 배포 → 행 상태 갱신. B1이 최상위(구조 갭 + 수치 명세 완비 + 혁신 상시승인 범위).
