---
type: plan
status: active
updated: 2026-07-12
campaign: trade-rebuild Wave 5
scope: 01_observation + 05_risk + 08_infra_ops 통합 마스터 계획 (01/05 plan.md 는 본 문서 참조)
basis: [01_observation/research.md, 05_risk/research.md, 08_infra_ops/research.md]
---

# Wave 5 마스터 계획 — 틀 이주 + engine/ 소멸

## 0. 실행 계약 (goal-contract)

- **목표 결과**: ①`engine/` 트리 소멸(rmdir + 삭제-pin 테스트) ②전 모듈이 trade/ 단일 트리 ③안전코어 AST-identical 증거 ④crash-window 4건 봉합 ⑤라이브 봇 신경로 재기동 정상.
- **검증**: 슬라이스마다 `python3 -m pytest tests/ -q` EXIT=0 + 변경 모듈 import 검증 + 구경로 grep 0(해당 prefix). 안전코어 슬라이스 = AST 골든 대조 + 2-lens REFUTE. 마감 = deep-review + indie-review + 봇 재기동 boot audit OK.
- **제약**: 판정 로직·상수·fail-방향 diff 0(안전코어) · whitepaper 본문 무수정(정오표 append만) · 텔레그램 포맷/대시보드/F2 백테 개편 무접촉(마감순서 ③④·별도 트랙) · 실거래 게이트 불가침.
- **byte-identical 재정의(본 계획으로 확정)**: engine/ 소멸 목적상 순수 byte 동일은 불가(import 재배선 불가피) → **"import 라인 제외 AST-identical + import diff만 허용"**. 검증 하니스 = 07_learn L-B 의 ast_compare 패턴 재사용. 이하 "AST-identical"로 표기.
- **경계(건드리지 않음)**: config/(settings·universe — 잔류 SSOT) · bot.py·main.py·bot_app/(잔류층 — import 재배선만) · tests/(재배선+pin만) · whitepaper 본문 · 텔레그램 메시지 문구 · 대시보드 로직 · 백테 알고리즘.
- **일시정지 조건**: S0 발견 · 안전코어 AST 불일치 · 전체 pytest 실패가 슬라이스 3회 연속 미해결 · 오픈 포지션 존재 상태에서 브로커 슬라이스 재기동 필요 시.
- **봇 재기동 규율**: 구경로 삭제 슬라이스 커밋 직후 즉시 재기동(라이브 프로세스의 lazy import 가 삭제 경로를 참조하는 창 최소화 — kill_switch lazy 소비 실재). 재기동 전 오픈 포지션 확인, boot audit OK 인용.

## 1. 슬라이스 순서 (연구 3건 제약 병합 — 근거는 각 research.md)

| # | 슬라이스 | 내용 | 원 제안 | 재기동 |
|---|---|---|---|---|
| **W5-S0** | 계약·판정 (코드 최소) | ①AST-identical 계약+골든 하니스 확정 ②via-negativa 판정 4건: adaptive_grade(DEAD·소비 0 → 삭제) · execution/position_state(소비 0 → 삭제) · low_vol_entry_gate(IMP-357 live 딱지 모순 — 재검 후 판정) · news_classifier(H-3 소비 0 — 재검 후 판정) ③H-2 pin 테스트(trend_phase↔detect_capitulation_breakdown 경로) ④H-1 문서화(scanner WS binance_virtual 실배선 — via-negativa 금지 명시) | X-0+R5-0+O-0 | 불요 |
| **W5-S1** | trade/infra/ 기저 | common(atomic_io·env) + state 6종(singleton_guard 포함) 이주 + 전 소비처 재배선(≈60사이트) + 구경로 삭제 | X-1 | ① |
| **W5-S2** | trade/execute/ 1차(순수) | base.py(no-retreat SSOT) + 위성 게이트 16종 + ladder/maker 순수군 + scenario wrapper 2종 삭제(테스트 5파일 재배선). decide 역의존 5모듈은 engine.decide 임시 유지(tail 등록) | X-2 | ② |
| **W5-S3** | trade/risk/ 전체 | 코어 4(kill_switch·risk_engine·liquidation_gate·regime_limits — **한 슬라이스, 상호 import**) + 가드·모니터 12 + engine/decide shim 3종 처분 + 소스텍스트 핀 2파일·문자열 monkeypatch 1건·conftest 갱신. 검증 +: kill_switch 판정함수 diff 0·배치A pin 5종 GREEN | R5-1+R5-2 | ③ |
| **W5-S4** | trade/observe/ 1차 | indicators+technical(primitive — trade/levels 5파일·엔진 전부 재배선) → 심볼 관측 파생 21모듈 + market_context/ | O-1+O-2 | (커밋만) |
| **W5-S5** | trade/observe/ 2차 | scanner 수집층 + 루트 위성 4(macro_bias·macro_regime_provider·event_calendar·microstructure_signal) + 국면·바이어스층(confluence 재수출 표면 보존) + 안전 모니터 2종(kill_switch 신경로 소비 — S3 후행 제약 충족) | O-3+O-4+O-5 | ④ |
| **W5-S6** | trade/execute/ 2차(안전코어 브로커) | paper_broker·binance_virtual·risk_submit·event_reduce_executor·exit/external_close_accounting·registry/lifecycle. AST 골든 + mainnet 3중 게이트·재무장·coid 멱등 pin 전량 GREEN. **+ crash-window 봉합 4건**: leg2-lost-ack(submit 예외 시 get_order 조회 후 remove 판정) · ghost 회계 크래시 창(회계 pending 영속 or drop 전 원자화) · adoption-TOCTOU(_position_guard 스냅샷) · slless-maxloss(MAX_LOSS_R 을 no-SL continue 앞으로) — 각각 2-lens REFUTE | X-4+§5 | ⑤(오픈 포지션 0 확인 필수) |
| **W5-S7** | trade/infra/ 나머지 | ws(user_data_stream fail-CLOSED 보존)·notify(포맷 무수정)·ops(대시보드 무개편)·policy·backtest(F2 무개편, scripts 재배선 포함) | X-5 | ⑥ |
| **W5-S8** | tail-1: 조립층 | engine/decide 34파일 → thesis/score_funnel 계열=trade/entry · 신호종합(engine_profile·alt_gate·multi_tf_confluence·entry_evidence 등)=trade/strategy · wrapper 12종 재배선+삭제 · execute/entry 플러그인 11파일 → trade/strategy(기존 registry.py 와 이원화 판정 선행) · S2 잔여 decide 역의존 재배선 | X-6 전반 | ⑦ |
| **W5-S9** | tail-2: 최종 소멸 | ai_native 15파일+llm_advisor → trade/learn/ai_native(review_priority — 2-lens) · 톱레벨 4모듈(time_utils→trade/infra/common·매크로 3종→trade/observe) · **engine/ rmdir + 삭제-pin 테스트**(test_p4 선례 동형) | X-6 후반 | ⑧(최종) |
| **W5-S10** | 마감 | deep-review(focus: order-path+general) + indie-review · 백서 01/05/08 정오표 append · O-6 소속 재배치 판정 집행(entry_quality→trade/entry 등 4건) · flow/ 구문서 tombstone · result.md 3건 + README·PROGRESS·메모리 갱신 | — | — |

## 2. 유실 금지 강제 장치

- 각 이주 coder 에게 해당 research.md §봉합 자국 표를 **프롬프트에 인라인** — 이주 후 대조 체크리스트로 사용.
- 안전코어 파일은 AST 골든 대조 출력(diff=import-only)을 result.md 에 인용.
- grep 으로 안 잡히는 참조 3종(문자열 monkeypatch·소스텍스트 핀·importlib 문자열)은 S3 슬라이스 프롬프트에 개별 명시(05 research §5).

## 3. 리스크와 완화

| 리스크 | 완화 |
|---|---|
| 라이브 봇 lazy import 가 삭제된 구경로 참조 | 슬라이스 커밋 직후 즉시 재기동(계약 §0) |
| H-2 silent capitulation 유실 | S0 에서 pin 선행 — S2(support_resistance_gate 이주)·S5(trend_phase 이주) 양쪽에서 pin GREEN 확인 |
| 대량 기계 치환의 오탈(≈1,400 사이트) | 슬라이스별 전체 pytest(≈6,400) + import 검증 + prefix grep 0 |
| 브로커 이주 중 크래시/재기동 사고 | S6 은 오픈 포지션 0 확인 후 착수, 유령 포지션 사건 절차(boot audit 인용) 준용 |
| tail 조립층 이원화(execute/entry vs trade/strategy/registry) | S8 착수 전 이원화 판정 문서화(재설계 vs 확장 — 소스 단일화 우선) |
