# 뇌 아키텍처 비전 — 세계 최고의 brain-like 자동매매 시스템 (2026-06-07)

> 주인님 /goal: "인간 뇌구조를 닮은, 복잡하지만 정교하고 완벽한, 그 누구보다 뛰어난 시스템."
> 9개 뇌기능 전문에이전트가 실코드를 매핑하고 생성한 36 아이디어(13 transformative)의 종합.
> SSOT 아님 — 비전·백로그. 활성화는 project_brain/state/backlog 로 승격.

## 1. 시스템 = 뇌 (현 성숙도: 9기능 전부 **partial**)
이 봇은 이미 뇌의 **모든 핵심 기능을 갖췄으나** 어느 것도 완숙하지 않다 — "복잡하지만 정교화 여지가 큰" 상태.

| 뇌 기능 | 현 구현(실모듈) | 성숙 | 핵심 갭 |
|---|---|---|---|
| **지각**(감각피질) | scanner/market_data·microstructure_signal(6채널 융합)·WS CVD·deribit | partial | AI인지 키드리프트(✅fix)·감각충돌 미검출·정적OBI(스푸핑)·통합 신뢰도 부재 |
| **주의**(salience망) | alt_gate·regime/vol_of_vol gate·suppression | partial | 게이트=차단만, 균일스캔(큰움직임 심볼=죽은심볼 동일주의)·주의 가소성 0 |
| **패턴인식**(측두엽) | signal/ 수십 엔진 | partial | argmax 단일선택(증거 곱셈 confluence 미사용)·novelty/OOD 무감각 |
| **작업기억**(전전두) | state·monitor·position_monitor | partial | **직전 결정+결과 미주입(history=[] dead slot)**·cross-position 맥락 0 |
| **장기기억**(해마-피질) | review·self_evolution·engine_profile | partial | episodic(유사과거거래) 인출 0·regime-keyed 의미기억 미세분 |
| **추론**(전전두 계획) | ai_native(LLM)·daily_bias | partial | 단발 액션(if-then 조건부 계획 X)·심적시뮬 0 |
| **가치평가**(OFC·변연계) | risk/kelly·seq_quality·confluence | partial | conviction→size 회로 dead·점수→확률 캘리브레이션 부재 |
| **운동**(소뇌 정밀) | execution/ | partial | book-aware 슬리피지 예산 미연결(slippage_model dead)·maker 라우터 미구현 |
| **메타인지**(ACC 모니터링) | self_evolution·suppression·kill_switch | partial | 확신 캘리브레이션(Brier) 0·메타학습(학습률 자가조절) 0·gross/net metric 불일치 |

## 2. 즉시 구현 큐 (now-feasible · 비-게이트 · 충돌무관)
1. ✅ **지각 키드리프트 수정**(완료): LLM 이 OBI/OI/청산을 영구 0.0 받던 버그 → producer 실키로 교정 + 청산 USD(liquidation_usdt) + 계약테스트. **LLM 의 눈을 뜨게 함.**
2. ⭐ **결정-피드백 작업기억**(transformative): orchestrator.py:720 history=[] dead slot 을 response_log 직전 N결정+결과로 배선. context_builder 슬롯·response_log 이미 존재 = **최소변경·대효과**(LLM 이 "방금 뭘 했고 어떻게 됐나"를 봄, dlPFC 보상유도 작업기억).
3. **Portfolio 작업기억**: per-position LLM 입력에 cross-position(heat·correlation·other positions) 슬롯. ExposureStateStore·correlation_guard 인프라 존재.
4. **Surprise-gated 주의**: salience_score(z(rvol)+z(|liq|)+z(funding)+z(vol_of_vol))로 심볼 스캔 우선순위. observe.
5. **Book-aware 슬리피지 예산**: slippage_model(walk_slippage_bps·estimate_max_qty) 이미 구현·테스트됐으나 live 호출 0 → _position_size 후 게이트.
6. **Graduated suppression**: suppression.py gross→net-R SSOT 일원화 + binary→LCB 연속 throttle.

## 3. Transformative 비전 (대부분 data-gated — 체결 누적 후)
- **지각**: L2 호가 시계열 동역학(book pressure decay·spoofing 내성 OBI) — 시각피질 운동선택성.
- **주의**: 게이트 임계 자가조정 폐루프(gate_opportunity_cost RPE) — 주의 가소성.
- **패턴**: 직교증거 베이지안 합의 conviction + Novelty/OOD 보수화 — 다단서 통합 + 친숙성 회로.
- **장기기억**: regime-keyed 의미기억(engine×regime weapon weight) + Episodic k-NN 인출(pattern completion).
- **추론**: 조건부 계획(if-then) 출력 — 전전두 다단계 계획.
- **가치평가**: ConvictionSizer 부활 + 점수→확률 캘리브레이션 — OFC 가치-확률 보정.
  > ⚠️ **2026-06-07 실증 정정**: conviction 이 net-R 을 거의 변별 못함(AUC 0.49) + 9개 집계 대안
  > 전부 동전던지기 미달 = **집계(베이지안) 재설계 시기상조**(증거가 노이즈). 선결: 상류 증거품질
  > (profile 59% generic 제거)+깨끗한 측정(IMP-352). `METACOGNITION_CALIBRATION_2026-06-07.md` 참조.
- **운동**: Maker-first 적응형 진입 라우터(taker escalation) — 소뇌 feedforward+피드백.
- **메타인지**: 확신 캘리브레이션 루프(Brier/meta-d') + 메타학습 감독자(학습률 자가조절) — 도파민성 메타-RL.
  > ✅ **2026-06-07 측정 side 착수**: `confidence_calibration.py`(AUC/Spearman/reliability, OFFLINE) +
  > estimator 실험 — 캘리브레이션 *측정* organ 가동(가치평가 enforce 전 선결 측정). 폐루프(자가조절)는 다음.

## 4. 사령 원칙 (뇌의 통합)
세계최고는 기능 합이 아니라 **통합**이다: 지각(신뢰도)→주의(salience)→패턴(증거합의)→작업기억(맥락)
→추론(계획)→가치평가(캘리브레이션된 확신→사이즈)→운동(정밀집행)→메타인지(자가교정 학습률). 각 단계가
"불확실성"을 정직히 전파(베이지안)하는 게 핵심 — 현 시스템은 단계마다 불확실성을 버린다(점수=확신 가정).
