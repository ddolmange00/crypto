대표님, **측정 계약을 먼저 고쳐야 합니다.** 현재 코드를 기준으로 보면 R2 일부 산식은 기존 구현보다 부정확하고, 봉 확장만으로 새 시나리오가 생성되는 경계도 있습니다.

아래 `accepted-by-you`는 검수자가 채택했다는 뜻입니다. 운영 중 발생까지 입증했다는 뜻은 아닙니다. 참조 문서·코드를 읽었으며, 산술 반례 5개와 실제 함수의 메모리 내 반례 1개를 실행했습니다. 회귀·봇 실행·파일 수정은 하지 않았습니다.

1. **S0 — `n_eff` 보정만으로 캠페인 중복 가중이 해결되지 않습니다.**  
   **accepted-by-you — 현행 평균 계산에서 확인했습니다.**  
   [calibration.py:1544](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1544)는 유효 표본 수를 보정하지만 평균·분산은 포지션 행별로 계산합니다. 독립 결과 `−1, −1, +1`에서 마지막 캠페인을 동일 R의 100개 소액 포지션으로 나누면 평균이 `−0.333 → +0.961`로 바뀝니다.  
   **수정:** 캠페인의 현금·위험 분모를 먼저 집계하고 기대값·PF·분산을 계산하십시오. 동시 시장 충격은 별도 블록으로 묶어 추론해야 합니다. 가족·시나리오별 귀속도 전체 합계와 대사해야 합니다.

2. **S0 — R2의 포획률 산식은 기존 현금 경로 계약을 퇴행시킵니다.**  
   **accepted-by-you — R2 §7과 내부 감사 §4.1이 충돌합니다.**  
   R2의 `RealizedGrossCashProfit / max GrossOpenCashPnL`은 부분청산 누적 실현분·비용을 분모에서 잃습니다. 현행 [attribution.py:340](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/attribution.py:340)는 체결 현금·펀딩·잔량 청산비용을 합산하고 종결점을 peak에 포함합니다.  
   **수정:** `Π(t)=누적 순현금+잔량 실행가능 청산가치`, `capture=Π(T)/max Π(t)`를 유지하십시오. ADD 이후 과거 고점에 새 수량을 곱하지 말고, peak≤0·경로 결측이면 null, 손실이면 음수를 허용해야 합니다. R 분모는 최초 승인위험·누적 승인위험·최대 동시위험 중 무엇인지 별도로 명명하십시오.

3. **S0 — 자가발전이 평가모형까지 바꾸면 자기 성과를 스스로 올릴 수 있습니다.**  
   **accepted-by-you — R2 §7의 자동 허용 목록에 평가모형 변경이 포함됩니다.**  
   `maker fill model parameter` 자동 변경은 같은 주문을 더 잘 체결된 것으로 만들 수 있습니다. TTL 변경도 평가 지평·표본 구성을 바꿉니다. ±10% 제한은 반복 적용 시 누적 한도가 아닙니다. 기존 [acceptance.py:601](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/acceptance.py:601)는 평가 전 데이터·정책·trial을 봉인합니다.  
   **수정:** 평가 중에는 체결·비용 모형, PIT/coverage 정의, 라벨·지평·R 분모, holdout·trial 기록을 자동 변경하지 마십시오. kill·risk·중복 방지·endpoint·서명 경계도 자동 변경 금지입니다. 평가모형 개선은 별도 버전으로 양쪽 정책을 함께 재평가하고, 전략 파라미터 자동 승격은 사전 위임된 누적 범위와 기존 봉인 계약 안에서만 수행해야 합니다.

4. **S1 — 청산 히트맵의 신규 재고 산식이 수량 보존을 깨뜨립니다.**  
   **accepted-by-you — R1 §1.2 산술 반례를 실행했습니다.**  
   `Δ(OI×가격)`에는 가격 재평가가 섞입니다. OI=100 고정, 가격100→110이면 신규 재고1,000이 생깁니다. 또한 ΔOI=10을 long8·short2로 나누면 신규 계약 양쪽의 대응 관계가 깨집니다. ΔOI=0이어도 기존 포지션 종료와 신규 진입이 교체될 수 있어 진입가 분포는 식별되지 않습니다.  
   **수정:** 수량 변화와 가격 재평가를 분리하고, 방향 prior는 양쪽 수량을 임의 분할하는 데 쓰지 마십시오. 초기 잔존 재고·교체·cross-margin·추가 증거금의 미식별성을 포함한 가정별 분포와 민감도를 표시해야 합니다. 단일 “예상 청산 USDT”의 정밀도는 정당화되지 않았습니다.

5. **S1 — `forceOrder`로 실제 레버리지 분포·전체 청산량을 보정할 수 없습니다.**  
   **accepted-by-you — 관측 선택 방식이 공식 문서에 명시돼 있습니다.**  
   심볼별 1초 내 마지막 주문만 전달되므로 급격한 연쇄청산일수록 누락이 커집니다. 선택확률도 알 수 없습니다. 주문 평균 체결가는 청산을 촉발한 mark 가격과 다릅니다. 따라서 R1 §1.7의 recall·거래량 보정·상하한을 실제 전체 시장 기준으로 해석할 근거가 없습니다. [Binance 청산 스트림](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market)  
   **수정:** 평가대상을 **해당 스트림에서 관측될 사건**으로 제한하십시오. 학습·소진에 사용한 사건을 같은 예측의 정답으로 재사용하지 말고, 예측을 봉인한 뒤 미래 구간으로 평가해야 합니다. Brier는 이진 사건확률에 사용하며 count/intensity와 혼용하지 않습니다. 가격 통과 소진과 관측 청산 소진도 동일 사건을 이중 차감하지 않아야 합니다.

6. **S1 — 유지증거금 bracket 공급 계획이 무서명 제약과 닫히지 않았습니다.**  
   **accepted-by-you — R1 §1.4의 미확인 항목을 공식 문서로 확인했습니다.**  
   `/fapi/v1/leverageBracket`은 API key·서명이 필요한 `USER_DATA`입니다. 현재 [market_data.py:97](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/market_data.py:97)의 공개 allowlist와 충돌합니다. [Binance bracket API](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/account)  
   **수정:** 계정 API를 추가하지 마십시오. 공개적으로 검증한 표에 출처·효력시점·버전을 붙이거나, 가상 유지증거금 가정으로 명시해야 합니다. 확보하지 못한 최신 bracket을 캐시라는 이름으로 만들어서는 안 됩니다.

7. **S1 — 불규칙 REST 표본에 공통 차분을 적용하면 가짜 가속도가 생깁니다.**  
   **accepted-by-you — R1 §2.1 산식의 시간 단위가 불완전합니다.**  
   `x=t`, 수신 간격45초·90초에 고정45초 차분을 쓰면 속도가1→2, 가속도가 생깁니다. 현재 [flow_reader.py:217](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/flow_reader.py:217)의 과거 기준창·lag 허용오차 계약도 보존해야 합니다.  
   **수정:** 실제 시간 간격으로 미분하고 가속도도 다시 시간으로 나누십시오. 원천 버킷·개정 단위로 중복을 제거하며, 동일 값의 정상 새 관측과 오래된 응답 반복은 구분해야 합니다. 5분 자료를 1분 해상도로 보간하지 말고 공백·최소 독립 표본·σ=0 처리를 명시하십시오. CVD는 동일 창의 `ΔCVD/거래량`, funding은 추정 rate와 실제 정산을 분리해야 합니다. R1의 basis도 §2.3 `(perp−spot)/spot`과 §3.2의 반대 부호 중 하나로 통일해야 합니다.

8. **S1 — 횡단 dedup만으로 반복 log-odds 갱신을 막지 못합니다.**  
   **accepted-by-you — R2 §2에 사건 간·시간 간 중복 계약이 부족합니다.**  
   같은 5분 CVD를 매45초 재가산하면 새 정보 없이 확신이 커집니다. CVD·taker·흡수·OBI와 추정 히트맵이 같은 체결을 재표현할 수도 있습니다. `|ρ|>0.75`만으로는 이를 안정적으로 제거하지 못합니다. 현행 가설은 [materializer.py:74](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/materializer.py:74)처럼 서로 겹치는 해석이므로 다중클래스 확률로 강제 정규화하는 것도 부적절합니다.  
   **수정:** 원천 사건·파생 계보·겹치는 창을 추적하고 새 정보만 갱신하십시오. 감쇠는 경과시간 기준, TTL·구조 무효화는 hysteresis보다 우선해야 합니다. 상관·보정기는 과거 학습창에서 고정하십시오. R2의 `exp(logit)+ε`는 확률 하한도 아닙니다—실행 반례에서 ε=.05인데 확률은 .000352였습니다.

9. **S1 — 봉 확장이 새 시장 사건으로 오인돼 만료 가설을 재생성할 수 있습니다.**  
   **accepted-by-you — 해시 변경은 실제 함수로 재현했고 재생성 조건은 코드에서 확인했습니다.**  
   [market_view.py:149](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/market_view.py:149)는 전체 봉을 해시합니다. 마지막 봉·계산값·평가시각을 유지하고 앞쪽 봉만 추가해도 evidence ID가 바뀝니다. [materializer.py:138](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/materializer.py:138)은 그 digest 차이를 새 episode 조건으로 사용합니다.  
   **수정:** 실제 사용한 계산 구간의 revision과 새 종결봉 사건 ID를 분리하십시오. 과거 창 확대·재계산은 TTL 갱신이나 새 확인 횟수가 될 수 없습니다. 물리적 주문 TTL 우회까지 입증한 것은 아닙니다.

10. **S1 — 목표 노출보다 먼저 READY 청구·취소의 기존 불일치를 닫아야 합니다.**  
    **accepted-by-you — 진입·관리 배분 경로가 다릅니다.**  
    진입은 [opportunity_gate.py:512](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/opportunity_gate.py:512)에서 READY heat를 차감하지만, 관리 경로는 [885행](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/opportunity_gate.py:885)에서 incumbent에만 넣고 기존 heat로 배분합니다. 잔여100·미예약 READY80이면 관리 ADD에 다시100을 배분할 여지가 있습니다. 최종 risk 초과 체결은 미확인입니다.  
    **수정:** 두 경로의 미예약 청구 차감을 통일하십시오. 새 target은 filled·pending을 차감한 증분 상한으로 환산해 기존 `allocation_cap`과 **한 번 min-combine**해야 합니다. 현재 계수를 재곱하는 이중 사이징은 확인하지 못했습니다. net0이어도 long100+short100의 gross200은 남습니다. 또한 [joint_allocation.py:2131](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/joint_allocation.py:2131)은 deadband 적용 전에 취소를 생성합니다. 일반 목표의 deadband는 취소 판단 전 적용하되, 실제 위험 상한 위반은 즉시 처리해야 합니다.

11. **S1 — funding-aware BE 공식에 부분청산 실현분과 출구 비용이 빠져 있습니다.**  
    **accepted-by-you — R2 §5 산식에서 확인했습니다.**  
    잔량1@100, 기존 실현이익10, 지급 funding1이면 비용 없는 캠페인 현금 BE는91입니다. R2 식은101입니다. 잔량 자체의 BE와 캠페인 전체 BE를 혼동합니다.  
    **수정:** `누적 순현금 + 잔량 청산손익 − 실제 출구비용 = 0`을 수량·호가 깊이 기준으로 푸십시오. 예상 funding은 정산 현금과 별도 시나리오로 두고 지급·수취 부호, 정산 시점의 실제 수량을 반영해야 합니다. BE 변경 때문에 기존 보호 stop이 뒤로 이동해서도 안 됩니다.

12. **S1 — mark 저장량 증가만으로 기존 MAE/MFE 소비자가 바뀌지 않습니다.**  
    **accepted-by-you — 현재 복기는 관리 결정 표본을 소비합니다.**  
    [exit_review.py:1516](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/exit_review.py:1516)의 excursion 입력은 decision journal입니다. 결정 사이 급락·회복은 새 mark 저장소를 만들어도 여전히 빠집니다. mark 최고점과 해당 수량을 팔 수 있는 bid/VWAP 최고점도 다릅니다.  
    **수정:** 가격 경로→복기→통계 소비자까지 연결하고 mark·contract·실행가능 현금 극값을 분리하십시오. 수량 변경 시각에서 구간을 나누고 max-gap·수신율·가격원·지연을 보존해야 합니다. sampled path를 시장 전체의 정확한 극값이라고 표시하지 마십시오.

13. **S2 — 차트 확장이 엔진과 다른 과거 사실·수집 부하를 만들 수 있습니다.**  
    **accepted-by-you — 표시용 별도 GET과 pivot 확인시각을 확인했습니다.**  
    [desk_data.py:3491](/C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:3491)은 6개 TF를 별도 조회합니다. 봉만 늘리면 엔진과 다른 revision·cutoff를 보여줄 수 있습니다. [SwingTouch.confirmed_at](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/levels/swing.py:157)을 버리고 pivot 시각부터 추세선을 유효한 것으로 그리면 사후 작도가 당시 판단처럼 보입니다.  
    **수정:** 판단 근거 화면은 저장된 snapshot/digest를 소비하고 최신 차트는 시점을 구분하십시오. 추세선의 확인시각·계산창·선형/로그 가격축을 보존하고, 확대 조회의 공유 요청 예산·429·캐시 동시 요청도 검증해야 합니다.

계획에 추가해야 할 항목은 다음과 같습니다.

- **42시간 현금 관측 결측의 증거 처리:** 재기동 성공과 과거 측정 복구는 별개입니다. 원본 보존, 영향 캠페인 목록, 지표별 적격성, 복원 불가능한 항목의 null을 명시하십시오. 이후 자료로 과거 가시성을 소급하면 안 됩니다.
- **전제 재검증의 전체 경로:** digest 비교 외에 birth/persistent/trigger 전제, `validated_through`, 미관측 시 행동, semantic revision을 저장하고 intent→예약→submit→pending/partial까지 결속해야 합니다. 기존 [watcher.py:234](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/entry/watcher.py:234)의 잔여 전제 문제를 대상으로 삼으십시오.
- **실험의 분모·계보:** 미체결·거절·미종결·결측을 포함하고, 시간 겹침 제거·시장 충격 블록·전체 시도 횟수·고정 S12 arm·holdout 소진을 기존 DX08에 연결하십시오. “200 campaigns”만으로 독립성이나 충분한 검정력이 생기지 않습니다.

**삭제·연기:** R2의 gross 포획률 공식과 bracket 계정 API 의존은 삭제하십시오. 레버리지 prior 학습·청산 절대량 보정·자동 승격은 관측모형과 평가 계약을 먼저 확정한 뒤 진행해야 합니다. FVG birth/live 라벨 분리는 [이미 구현돼 있으므로](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/weapons/L1_fvg_reclaim_day/evaluators.py:30) 재구현 대신 지속 전제 검증에 집중하십시오. 순서는 **receipt·사건 식별·현금/표본 단위 → 관리·노출 통합 → 파생 특징·추정모형 → 성과 평가 → 최종 UI 정돈**이 타당합니다.

최소 검증 세트는 아래 10개입니다. 새로 제안하는 검증이며 실행 완료 목록이 아닙니다.

1. 늦은 수신·개정→구판 재수신·저장 실패·재시작을 주입해 과거 cutoff의 입력·결정이 변하지 않는지 검사합니다.
2. 불규칙45/90초 ramp·상수·중복 버킷·공백에서 속도·가속도·z-score가 수집 빈도에 왜곡되지 않는지 검사합니다.
3. OI 고정+가격 변화, ΔOI 양측 보존, spot/perp 시간 불일치·basis 부호 반례를 검사합니다.
4. 완전 청산 tape를 “심볼별1초 마지막 사건”으로 축약해 보정 편향을 측정하고 미래 label 변경이 과거 예측을 바꾸지 못하게 합니다.
5. 동일 체결의 CVD/taker/흡수/히트맵 파생·반복 polling·과거 봉 추가가 정보량·확인 횟수·episode를 늘리지 않는지 검사합니다.
6. 생성 전/후 FVG 침범·회복, 미허용 overlay, TTL 경계, pivot 확인 지연을 trigger→pending→partial→재시작까지 검사합니다.
7. filled+READY+예약+pending 취소 경합에서 배분 보존·min-cap·gross/net·deadband·긴급축소 불변식을 검사합니다.
8. ENTRY→ADD→부분청산→re-add→양·음 funding→종결 손계산으로 현금 BE·peak·포획률·R 분모를 대사합니다.
9. 결정 사이 급락·회복과 수량 변경을 넣어 mark MAE/MFE·실행가능 현금 극값·gap 표시 및 복기 소비를 검사합니다.
10. 승리 캠페인100분할·평가모형 변경·holdout 재사용·반복 자동 조정을 주입해 통계와 승격의 분할 불변성·봉인 거부를 검사합니다.