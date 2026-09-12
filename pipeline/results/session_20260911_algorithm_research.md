# 크립토 자동매매의 전략·시나리오·포지션 관리와 데이터 개선 연구

## 초록

현재 시스템의 우선 과제는 전략 수나 정보 사이트를 늘리는 일이 아니라, **전략이 선언한 전제가 실제 진입 순간까지 유지되는지, 관리 성과가 같은 경제 단위로 측정되는지, 데이터가 화면을 넘어 어느 의사결정에 사용되는지**를 일치시키는 일입니다. 코드와 기존 테스트를 대조한 결과, 단일 실행 경로·손절 후퇴 방지·추가 진입 위험 재심사·시점 제한·상관 인지 배분 등 중요한 기반은 이미 구현돼 있습니다. 이를 없는 기능으로 간주해 다시 만드는 접근은 부적절합니다.

반면 추가 진입이 있는 거래의 수익 포획률에는 서로 다른 R 기준을 나누는 경로가 확인됐습니다. 시나리오 생성 때 검사한 조건이 대기 중 달라져도 같은 의미로 재검증되지 않는 경계, FVG 신선함의 생성·진입 판정 차이, 관리 결정 표본으로 보유 경로의 극값을 추정하는 한계도 발견했습니다. 이 중 일부는 명시적인 과거 정책 선택이며, 실제 손실 원인으로 확정할 수 있는 것은 아닙니다. 보고서는 **재현된 계산 결함, 확인된 설계 동작, 운영 발생 미확인 가설, 추가 데이터 제안**을 구분합니다.

개선 우선순위는 운영 일관성, 측정 정합성, 연구·수익 개선의 세 축으로 분리합니다. 시나리오의 지속 전제와 성과 원장 정합성을 먼저 닫되, 기존 재검증·재시작·maker 표본 수집 기능은 보존합니다. 목표는 좋은 설명을 생성하는 봇이 아니라, 진입 당시 알려진 정보와 실제 체결 가능한 조건으로 판단을 재현하고 개선 효과를 분리할 수 있는 봇입니다. 이 연구에서 수익성 우위나 개선 후 예상 수익률은 입증하지 않았습니다.

## 1. 연구 범위와 판단 기준

조사 기준은 2026-09-11 KST의 작업 트리이며 기준 커밋은 `d9e52681`입니다. 커밋 이후 미커밋 변경이 존재하므로 커밋만으로 이번 상태를 재현할 수는 없습니다. 운영 수치는 01:53:49 KST의 읽기 전용 응답과 뒤이은 원장 집계에 한정합니다. 전략·시나리오·진입·위험·집행·관리·학습·Desk의 연결을 조사했으며, 모든 함수와 모든 운영 이력을 전수 검증한 형식 증명은 아닙니다.

문헌은 원논문·연구기관·공식 API 문서를 우선했습니다. 주식 시장에서 발견한 관계를 코인 분봉 매매에 그대로 적용하지 않으며, 사전출판 논문과 동료심사 연구를 같은 증거 수준으로 취급하지 않습니다. 라이브 수익으로부터 전략의 인과적 기여를 역산하지 않았습니다. 논리 반례는 운영 원장을 수정하지 않는 순수 계산 또는 격리된 기존 테스트로 확인했습니다.

판정 용어는 다음과 같습니다.

| 판정 | 뜻 | 이번 보고서의 예 |
|---|---|---|
| 확인된 결함 | 구현 계약과 산술 의미가 충돌하고 반례가 재현됨 | 추가 진입 이후 포획률 R 분모 불일치 |
| 확인된 동작·설계 후보 | 코드와 테스트가 그 동작을 의도하지만 상위 목적과 충돌할 수 있음 | 생성 후 오버레이 재검사 생략 |
| 측정 한계 | 관측 범위 때문에 더 강한 결론을 낼 수 없음 | 결정 기록만으로 산출한 MAE |
| 운영 발생 미확인 | 실패 경로는 가능하지만 실제 발생·손익 기여를 확인하지 못함 | 관측 공백 중 무효화 후 회복 |
| 제안 | 아직 구현하거나 효과를 검증하지 않은 개선안 | 동일 현금손익 경로 기반 포획률 |

### 1.1 발견별 증거 수준과 주장 한계

E0=논리 가능성, E1=격리 테스트 동작 확인, E2=명시적 반례 재현, E3=운영 원장의 실제 발생 확인, E4=판단·손익 영향 경로 정량 확인, E5=수정 후 prospective paper-shadow 검증입니다. E6 실거래 canary는 본 프로젝트 적용 범위 밖이며 완료 조건에 넣지 않습니다. 코드 검토 자체는 C로 표시하고 E1/E2와 혼동하지 않습니다. 높은 번호가 자동으로 인과성을 보장하지도 않습니다.

| 발견 | 존재·동작 | 실행 도달 | 운영 발생 | 손익 영향 | 수정 효과 |
|---|---|---|---|---|---|
| 포획률 단위 불일치 | E2 산술 fixture | C 저장·복기 소비 확인 | 빈도 미집계 | 직접 주문 영향 미확인 | 미검증 |
| overlay 지속 재검사 생략 | C+E1 의도된 동작 | watcher INTENT 가능; 후단 가드 존재 | 미확인 | 미확인 | 미검증 |
| 침범 후 회복 누락 | E2 evaluator 반례 | 전체 주문 replay 아님 | 미확인 | 미확인 | 미검증 |
| FVG 생성/진입 의미 차이 | C+E2 개별 판정 | 전략별 종단 재현 필요 | 미확인 | 미확인 | 미검증 |
| geometry 조건 구분 | E2 동일 digest | C pristine 보존 경로 | 미확인 | 미확인 | 미검증 |
| 결정 표본 excursion | C 측정 범위 확인 | 분석 소비 | 실제 누락 극값 미측정 | 미확인 | 미검증 |
| funding 제외 BE | E2 함수 예 | 관리 입력 범위 확인 | 손실 발생 미확인 | 미확인 | 미검증 |
| 주문/재시작 방어 부재 주장 | 기각: C+E1 기존 방어 | 실제 배선 확인 | 장애 성능 미측정 | 미확인 | 변경 없음 |
| maker 영구 무표본 주장 | 기각: C+E1 MODEL 경로 | collector·resolver 배선 | 표본 대표성 미평가 | 미확인 | 변경 없음 |

따라서 반례 존재, 실행 가능성, 실제 발생 빈도, 경제적 영향, 개선 효과는 다섯 개의 별도 질문입니다. 이번 보강은 내부 감사의 재현성을 높이는 연구 개정이며 외부 독립 재현·수익성 입증이 완료된 학술 논문으로 표현하지 않습니다.

## 2. 현재 성적을 먼저 정확히 읽어야 합니다

### 2.1 날짜와 거래 단위

현재 스냅샷은 대표님이 수익권이라고 느끼신 특정 시점과 다를 수 있습니다. 실현손익과 미실현손익도 구별해야 합니다. 아래 수치만으로 대표님의 관찰이 틀렸다고 판단할 수 없습니다.

| 항목 | 관측값 | 범위 |
|---|---:|---|
| 9월 10일 KST 순실현 | −78.780915 USDT | 해당 날짜의 청산 체결 `net_pnl` 합 |
| 9월 11일 KST 순실현 | −21.354921 USDT | 01:53:49까지 조회된 해당 날짜 합 |
| 누적 순실현 | −1,068.828196 USDT | 조회 원장의 전체 청산 체결 합 |
| 청산 체결 수 | 166행 | 부분청산 포함, 종결 포지션 166개가 아님 |
| 관련 position_id | 86개 | 청산 체결이 연결된 ID 수, 전부 완전 종결이라는 뜻 아님 |
| 청산 체결 행 중 순손익 양수 비율 | 56.6265% | 기존 먼지 제외 기준의 양수 94행 / 166행 |
| 유효 청산 행의 보고된 net_r 평균 | +0.03672852R | 유효 `net_r` 166행의 단순평균 |

위 순실현은 청산 체결 기준입니다. 별도 계정의 펀딩 정산 `funding_pnl`까지 합친 전체 계좌 순손익은 아니며, 위 청산 합계에 펀딩 정산을 포함한 것으로 해석하지 않습니다. 미실현손익도 이 표에 포함하지 않았습니다.

근거는 [계좌 집계 구현](../../dashboard/crypto_reader.py) 2162·2316–2363행, [Desk 응답](../../scripts/ops/crypto_desk.py) 891–905행입니다. `v3_account(15)`의 15는 최근 화면 목록 제한이며 위 전체 집계의 표본 수가 아닙니다. 실제 응답·시각·읽기 전용 SQL 결과는 검증 부록에 명시했습니다.

**평균 R 양수와 금액 손실은 모순이 아닙니다.** 같은 경제 기준의 거래에서 손익은 `Σ(Rᵢ × 위험금액ᵢ)`이고 단순 평균 R은 `ΣRᵢ/n`입니다. 예를 들어 위험10에서 +1R, 위험100에서 −0.5R이면 평균은 +0.25R이지만 금액은 −40입니다. 이 예는 설명용이며 현재 손실을 사이징 하나로 귀속한 결과가 아닙니다. 부분청산을 여러 승리로 세면 포지션 단위 승률과도 달라집니다.

따라서 화면과 연구 자료는 **계좌 현금·청산 체결·완전 종결 포지션·동일 기회·정책 버전**의 다섯 단위를 분리해야 합니다. 현재 `learn/attribution.py:150`은 이미 포지션 체결을 합쳐 수량 정합성과 비용을 확인하므로 이 생산자를 재사용해야 합니다. 과거 자료와 새 버전 자료를 합쳐 새 정책의 승률이라고 표현하면 안 됩니다.

### 2.2 하락장 덕분인지 전략 덕분인지

숏 포지션이 하락장에서 이익을 냈다는 사실만으로 우연이라고 할 수도, 알파라고 할 수도 없습니다. 방향 선택 능력도 전략의 일부이기 때문입니다. 검증할 질문은 같은 기회·같은 위험금액·같은 체결 비용에서 단순 기준 전략보다 나았는가입니다.

권장 분석은 두 층입니다. 첫째, 실제 포지션 수량 경로에 직전 시점 정보로 추정한 BTC 베타를 적용해 시장 노출 기여와 잔차를 기술적으로 분해합니다. 둘째, 동일 후보에서 단순 추세 방향·현 전략 진입·현 관리 정책을 각각 대조합니다. 첫 번째 잔차를 곧바로 인과적 알파라고 부르지 않습니다. 베타 오차, 비선형 노출, 체결 선택, 포지션 변화가 잔차에 남기 때문입니다.

권장 식은 `ΔΠ_market,t ≈ Σ(qᵢ,t− × Pᵢ,t− × βᵢ,t− × r_BTC,t)`입니다. 수량은 부호가 있는 직전 수량이며, 베타는 그 시점 이후 자료로 추정하지 않습니다. 수수료·펀딩은 별도 비용 축으로 대사합니다. 기존 [교차자산 연구 함수](../../00_auto_trade/src/auto_trade/learn/cross_symbol_predictive.py)는 공통 베타 제거·블록 재표본·다중시험을 다루므로 재사용 후보입니다. 다만 현재 계좌 P&L 귀속에 이 식이 배선됐다는 주장은 하지 않습니다.

### 2.3 계좌 원장 대사와 성과 단위 사전

기존 체결 원장의 `infra/effect_store.py:9772`는 실현손익에서 수수료를 차감해 현금을 갱신하고, `risk/portfolio_reducer.py:337`은 현금·별도 펀딩·미실현손익으로 equity를 구성합니다. 따라서 신규 원장을 만드는 것이 아니라 기존 생산자를 동일 cutoff·가격 기준으로 대사하고 잔차와 완전성을 남기는 것이 개선 범위입니다. 현금에서 수수료를 다시 차감하면 안 됩니다.

| 단위 | 정의와 집계 계약 |
|---|---|
| fill | 체결 사건; 분할·합병해도 경제적 합계 불변 |
| order / execution attempt | 승인 수량의 집행 시도; 체결 건수와 구분 |
| position episode | 잔량 0에서 시작해 다시 0이 되는 구간; 미종결은 right-censoring 표시 |
| opportunity | 재시도·복수 leg를 묶는 경제적 기회; 독립 표본 여부는 별도 검토 |
| account-day | KST 경계 equity 변화; 전일 보유분의 미실현 변화 포함 |
| policy cohort | 진입·관리·집행 정책 버전별 집단; 오픈 포지션의 정책 승계 명시 |

```text
ΔEquity = 외부 순입출금 + 실현 거래손익 + Δ미실현손익
          + 펀딩 - 수수료 + 리베이트 + 기타 정산 + 담보 평가변화 + residual
abs(residual) <= 사전 정의한 화폐·반올림 허용오차
```

이 식은 일반 계약입니다. 현재 지원하지 않는 정산 종류를 관측값 0으로 만들지 않습니다. `net_pnl`의 비용 포함 범위, 진입·부분청산 수수료 귀속, 펀딩 사건 귀속, 비결제자산 수수료 환산시각, 내부 이동, ADL·강제청산 등 적용 가능 정산, 날짜 경계를 metric dictionary에 명시합니다. 과거 HTTP 응답과 SQL 집계는 동일 트랜잭션 snapshot이 아니므로 이번 수치가 계좌 전체와 대사됐다고 주장하지 않습니다. seed 대비 balance 변화와 청산 행 합계 차이를 즉시 결함으로 판정하지도 않습니다.

## 3. 유지해야 할 기존 구조

현재 경로는 공개 관측 → 전략 의견 → 시나리오 도면 → 진입 감시 → 위험 승인 → paper-shadow 체결 → 관리 → 학습입니다. 전략은 독립 주문기가 아니며, 기존 `bootstrap → scan → StrategyEvaluator → materialize_scenario → ScenarioStore → watch_leg → build_entry_intent` 연결을 확인했습니다. [전략 평가기](../../00_auto_trade/src/auto_trade/strategy/evaluator.py), [시나리오 생성기](../../00_auto_trade/src/auto_trade/scenario/materializer.py), [진입 감시기](../../00_auto_trade/src/auto_trade/entry/watcher.py)가 핵심 경계입니다.

다음 항목은 새로 만들 기능 목록에서 제외해야 합니다.

- 같은 evidence group 내 `strength × reliability` 값은 [confluence.py](../../00_auto_trade/src/auto_trade/strategy/confluence.py) 24–29행에서 최댓값으로 합칩니다. 단순 투표 수를 무조건 더한다는 비판은 현재 구현에 맞지 않습니다.
- [joint_allocation.py](../../00_auto_trade/src/auto_trade/risk/joint_allocation.py)는 상관과 방향을 고려한 공동 배분을 갖고 있습니다. 여러 코인의 동시 숏을 독립 위험으로만 본다는 주장도 부정확합니다.
- 관리의 손절 no-retreat·버전 CAS, 추가 진입의 합산 위험·레버리지·최악 체결가·kill 재심사, 부분청산 후 잔량 보호주문 재설치가 존재합니다.
- 이벤트 시각의 FUTURE·STALE·범위 이전·일정 소진은 [event_window.py](../../00_auto_trade/src/auto_trade/observe/event_window.py) 290행 이후에서 구분합니다. 경제 이벤트 기능이 전혀 없다는 설명은 사실이 아닙니다.
- 사후 markout과 당시 관리 입력의 분리, 학습 가시 시각 제한, 계수 수축, 보류·거절 원장의 미측정 표시가 있습니다.

기반이 있다는 사실은 수익성이 검증됐다는 뜻이 아닙니다. 이번 연구의 목적은 이 기반을 대체하기보다 각 경계의 의미를 닫는 것입니다.

## 4. 주요 발견과 개선 설계

### 4.1 포획률의 경제 단위 불일치 — 최우선 계산 교정

[attribution.py](../../00_auto_trade/src/auto_trade/learn/attribution.py) 121행은 실현 결과를 BlendedR로, 599행은 보유 중 최고 유리 이동을 EntryR로 설명합니다. 그러나 [exit_review.py](../../00_auto_trade/src/auto_trade/learn/exit_review.py) 1312행은 둘을 그대로 나눠 `capture_ratio`를 만듭니다. 같은 파일의 설명은 1을 최고점 청산, 0.4를 60% 반납으로 해석합니다.

추가 진입이 있는 예에서 최초1개@100·최초위험10, 추가1개@110·추가위험5, 최고점120 전량청산을 가정하면 현금손익은30입니다. 실현은30/15=2 BlendedR이고, 평단105에서 최고점까지의 이동을 최초 단위위험10으로 나누면1.5 EntryR입니다. 이 둘을 나눈 값은1.3333입니다. 서로 다른 경제 좌표 때문에 최고점에서 청산했는데도133.3%가 됩니다. 비용0의 단순 예이므로 수수료 추정과 무관한 반례입니다.

권고는 **동일한 포지션 현금손익 경로**를 분모·분자로 쓰는 것입니다. 시각 t의 누적 실현손익, 잔량의 실행 가능 가격 청산가치, 이미 발생한 비용, 남은 예상 청산비용을 합친 `Π_liquidatable(t)`를 정의하고, 실제 종결 순손익을 그 경로의 최대값과 비교합니다. 추가 진입 시점·수량 변화가 반영돼야 합니다. 최대값≤0이거나 관측 범위가 부족하면 비율을 계산하지 않습니다. 이것도 미래 최고점을 알 수 있는 실행 정책이 아니라 사후 기술 통계입니다.

교정 전 기존 포획률로 ‘관리기가 수익의 몇 %를 반납했다’고 단정하거나 임계를 조정하면 안 됩니다. 과거 행을 덮어쓰지 않고 metric version과 계산 근거를 별도로 남기는 방법이 적합합니다. 이 포획률의 직접 소비는 복기·감사 표시에서 확인됐으며, 이번 조사만으로 이 수치가 실제 주문을 잘못 만들었다고 결론내리지 않습니다.

기존 Desk의 `crypto_reader.py:2263`은 이미 ADD 거래의 포획률을 계산하지 않고 단위 불일치 사유를 표시합니다. 따라서 결함 범위는 `exit_review` 저장값과 일일 복기·감사 경로이며 화면 전체가 같은 오류를 낸다는 뜻이 아닙니다. 위 예는 현재 `_favorable_r` 함수로 MFE1.5를 확인한 산술 fixture이며 실제 승인·체결 replay는 아닙니다.

현금 경로의 제안 계약은 다음과 같습니다.

```text
Π(t) = 누적 실현 거래손익 + 잔량 실행가능 청산손익
       - 발생 수수료 + 리베이트 + 정산 펀딩 - 잔량 예상 청산비용
Π(T) = 실제 종결 순손익  # 종결 시 추정비용을 실제비용으로 치환
peak = max(t≤T) Π(t)    # 종결점을 반드시 포함
capture = Π(T) / peak   # peak>0, coverage 충분한 경우만
불변식: Π(T) ≤ peak, capture ≤ 1
```

손실 종결이면 포획률은 음수가 가능하므로 [0,1]로 자르지 않습니다. 위반은 측정 오류로 기록합니다. 이는 제안 계약이며 현재 저장값에 구현됐다는 뜻이 아닙니다.

최초 승인 위험, ADD 증분 승인 위험 합, 최대 동시 하방 위험, 고점 대비 반납 위험은 서로 다릅니다. `learn/attribution.py:194`의 초기 위험 합과 `risk/management.py:389`의 현재 수량·손절 기준 위험을 구분합니다. 이익을 잠근 손절에서는 현재 하방 위험이 0일 수도 있습니다. 현금손익을 원장 기준으로 두고 `terminal_pnl / initial_risk`, `terminal_pnl / peak_open_risk` 등을 평가가격·비용·충격 가정과 함께 파생합니다. 손절 기준 위험을 gap까지 포함한 절대 최대손실이라고 부르지 않습니다.

### 4.2 생성 때의 실행 전제가 진입 때까지 유효한가

전략 평가·시나리오 생성 시 detector 요구사항과 허용 오버레이를 검사하지만, [watcher.py](../../00_auto_trade/src/auto_trade/entry/watcher.py) 209–225행은 생성 이후 오버레이 변화를 재검사하지 않는다고 명시합니다. [test_watcher.py](../../tests/auto_trade/entry/test_watcher.py) 548행 인근 테스트도 이 동작을 보장합니다. 생성 시 정상 국면이었지만 대기 중 변동성 충격이 발생해도 기존 무효화·현재 트리거 등 watcher 조건을 통과하면 감시 단계의 INTENT가 생성될 수 있습니다.

이는 ‘모든 오버레이가 켜지면 진입 금지’ 규칙을 추가할 근거가 아닙니다. 파생상품 괴리나 청산 연쇄를 거래하는 전략은 해당 상태에서만 기회가 생길 수 있습니다. 필요한 것은 **전략별 실행 전제의 소유권을 저장된 시나리오까지 전달하는 계약**입니다. 생성 전제와 지속 전제, 반드시 새로 확인할 진입 증거, 관측 불가 시 행동을 나눠야 합니다.

예를 들어 동일한 VOL_SHOCK에 대해 추세 재가속 전략은 재평가, 얕은 평균회귀 전략은 일시 부적격, 이벤트 대응 전략은 허용을 선언할 수 있습니다. 정확한 정책은 검증 대상입니다. 이번 발견은 감시 단계의 경계이며, 후단 위험 엔진의 독립 조건까지 모두 통과해 실제 잘못된 체결이 발생했다는 증거는 아닙니다.

### 4.3 무효화는 순간 상태인가, 한 번 발생하면 남는 사건인가

[invalidation.py](../../00_auto_trade/src/auto_trade/entry/invalidation.py) 81–90행은 마지막 마감 봉 하나를 봅니다. 직전 봉이 경계를 침범했고 마지막 봉은 회복한 입력은 무효화 False, 침범 봉만 있는 입력은 True입니다. 관측 공백 동안 무효화됐다 회복하면 이전 시나리오가 살아남을 가능성이 있습니다. 실제 해당 운영 공백의 발생 빈도는 확인하지 않았습니다.

먼저 전략별 의미를 결정해야 합니다. ‘현재 경계 안이면 유지’가 의도라면 현 동작은 일관됩니다. ‘생성 이후 한 번의 확정 침범은 해당 기회의 종료’라면 마지막 검증 watermark 이후의 봉을 순서대로 검사하고 종료 사건을 영속화해야 합니다. 모든 과거 봉을 매번 훑거나 현재 시각 이전 전체를 검사하면 생성 전 사건으로 새 기회를 죽일 수 있습니다. 종료 후 새로운 회복 전략은 새 opportunity로 표현해야 합니다.

### 4.4 FVG의 신선함과 진입 설명 사이의 의미 차이

[L1 detector](../../00_auto_trade/src/auto_trade/weapons/L1_fvg_reclaim_day/detectors.py) 42–55행의 `_fresh`는 생성 시 마지막 트리거 봉을 제외한 중간 봉의 고가·저가 관통을 검사합니다. 그러나 [등록 evaluator](../../00_auto_trade/src/auto_trade/weapons/L1_fvg_reclaim_day/evaluators.py) 8–14행의 `anchor_fresh_and_mark_inside_fvg_band`는 [trigger.py](../../00_auto_trade/src/auto_trade/entry/trigger.py) 101–120행의 현재 마크 밴드 포함 함수로 연결됩니다. 그 함수는 전달된 leg·snapshot에서 현재 anchor 신선함을 조회하거나 재검증하지 않습니다.

생성 후 wick이 갭을 관통하고 종가는 회복했으며 후속 프레임에서 그 침범 봉이 중간 봉이 된 경우, 생성 때의 신선함 정의는 깨졌지만 종가 무효화와 마크 진입은 통과할 여지가 있습니다. 이 관계는 이름의 미관 문제가 아니라 **과거에 확인한 사실을 현재 확인한 사실처럼 읽는 문제**입니다. 신선함을 일회성 출생 사실로 취급한다면 설명을 그렇게 명시해야 합니다. 지속 조건이라면 anchor 소진 사건·원천 시각·새 검증 결과가 기존 trigger 계약에 들어가야 합니다.

### 4.5 가격 도면의 동일성과 실행 의미의 동일성

[scenario_store.py](../../00_auto_trade/src/auto_trade/infra/scenario_store.py) 440–506행의 geometry digest는 가격·배분·트리거 종류 중심이며 thesis 조건과 일부 정책을 제외합니다. 같은 setup의 pristine 동일 geometry는 최초 row를 유지합니다(1093–1101행). 가격은 그대로인데 실행 조건이 바뀌어도 같은 도면으로 취급할 수 있는 경계입니다.

모든 관측 내용이나 문장을 hash에 넣으면 매 프레임 새 시나리오가 돼 대기창 초기화 문제가 돌아옵니다. 권고는 **가격·주문 기하의 동일성, 실행 의미의 개정, 참고 관측의 갱신**을 분리하는 것입니다. 실행 전제의 개정만 별도 semantic revision으로 묶고, 진행 중 레그를 새로 초기화하지 않도록 해야 합니다.

동일 geometry의 종료 후 재생성은 현재 명시적으로 허용됩니다. 이는 멱등성 결함이 아닙니다. 다만 같은 구조를 새 정보 없이 반복 거래하는지 평가하려면 종료 사유·새 anchor·새 확인 사건·비용 변화로 정의한 opportunity lineage가 필요합니다. 일괄 cooldown 시간을 임의로 추가하는 것보다 재시도에 필요한 새 증거를 명시하는 편이 목적에 맞습니다. 다른 계층의 기회 제한까지 없는 것으로 단정하지 않습니다.

### 4.6 관리 기록의 극값과 보유 경로의 극값

[manage_execution.py](../../00_auto_trade/src/auto_trade/app/manage_execution.py) 2238행 인근은 동일 관측 구간의 무효과 재판정을 합칩니다. 이는 기록 폭증을 줄이는 기능입니다. [exit_review.py](../../00_auto_trade/src/auto_trade/learn/exit_review.py) 1269행은 결정 기록으로 excursion을 만들고 [excursion_stats.py](../../00_auto_trade/src/auto_trade/learn/excursion_stats.py) 215행 인근은 남은 표본의 극값을 접습니다.

두 기록 사이의 큰 역행 후 회복은 표본 기반 MAE에 남지 않을 수 있습니다. 따라서 이 값은 결정 표본에서 관측된 극값이며 시장 경로 전체의 정확한 극값이 아닙니다. 모든 무효과 결정을 다시 저장하는 것이 해결책은 아닙니다. 기존 가격 관측 경로에서 구간 고저·최대 관측 공백·커버리지·수량 변경 시각을 압축 보존하고, 결정 표본과 관측 경로 표본을 구분해야 합니다.

실행 가능 매수·매도 호가를 쓰면 비용까지 반영한 청산가치를 측정할 수 있지만, 주문 크기에 비해 깊이가 부족하면 최우선 호가만으로 전량 청산할 수 없습니다. 이때는 수량별 호가 깊이·가정 슬리피지와 함께 품질을 표시해야 합니다. 사후 최고점은 정책 입력에 넣지 않고 평가 전용으로 유지합니다.

### 4.7 ‘순손익분기’의 비용 범위

[payoff.py](../../00_auto_trade/src/auto_trade/manage/payoff.py) 867행 이후의 손익분기 계산은 평균 진입가와 설정된 왕복 비용을 사용합니다. 실제 펀딩 정산은 [manage_execution.py](../../00_auto_trade/src/auto_trade/app/manage_execution.py) 1748행 인근에 있지만 이 함수 입력에 누적 펀딩은 없습니다. 이미 펀딩1을 지급했다면 수수료 기준 손익분기 가격에 청산해도 포지션 전체 순손익은 −1일 수 있습니다.

잔량만의 향후 손익분기와 전체 opportunity의 누적 손익분기는 서로 다른 질문입니다. 추가·부분청산이 있을 때는 누적 실현분, 기지급 비용, 잔량의 청산 비용까지 연결해야 합니다. 가격 손익분기·수수료/가정 슬리피지 손익분기·전체 현금 손익분기의 세 정의를 구분하는 공통 비용 계약을 권고합니다. 펀딩 포함 여부를 바꾸는 것은 라벨 수정만이 아니라 관리 정책 변경이므로 별도 검증이 필요합니다.

### 4.8 확신의 방향과 근거의 충분성

[conviction.py](../../00_auto_trade/src/auto_trade/manage/conviction.py) 219행 이후는 감쇠된 가중치로 분자와 분모를 함께 정규화합니다. 단일 +1 근거만 남으면 반감기10회 후에도 평균은 +1입니다. 기존 테스트가 의도한 상대 가중 방식이므로 회귀 오류는 아닙니다. upstream의 유효 필드 필터도 존재합니다.

문제는 이 값을 ‘충분하고 최신인 여러 근거의 강한 합의’로 해석할 때 생깁니다. 방향 평균 `δ`, 유효 근거 충족도 `coverage`, 감쇠 후 총 정보량 `evidence_mass`를 분리하는 것이 타당합니다. 새 점수 하나로 다시 합칠 필요는 없습니다. 관리 정책이 어떤 수준의 정보 부재를 감수할지 명시하면 됩니다. 오래된 단일 근거·상반된 최신 근거·모든 근거 결측의 반례를 대조해야 합니다.

### 4.9 계산 가능한 목표와 수익성 있는 기회

[economic_geometry.py](../../00_auto_trade/src/auto_trade/risk/economic_geometry.py) 832행의 `net_reward > 0` 조건은 목표 도달 시 왕복 비용을 갚을 수 있다는 뜻입니다. 이것만으로 양의 기대값을 보장하지 않습니다. `E[Π] = p×W − (1−p)×L`이며 W와 L을 비용 포함으로 정의하면 비용을 다시 빼지 않아야 합니다. 필요한 p는 도달 확률과 손절·관리 경로에 따라 달라집니다.

현재 조건은 탐색 단계의 의도된 기하 제약입니다. 임의 RR1.2 또는 새 승률 임계로 되돌리는 것을 권고하지 않습니다. 기존 셀 학습·수축·공동 배분에 **목표 도달 빈도, 실제 손실 꼬리, 수량별 비용, 관리 후 전체 보상 분포**를 같은 단위로 연결해야 합니다. 목표에 닿으면 남는가, 실제로 닿는가, 닿기 전 어떻게 관리되는가를 별도로 평가합니다.

### 4.10 결정 시점 일관성과 마지막 재검증

검증 경계는 생성→watcher에서 끝나지 않습니다. `watcher → intent → risk → submit → pending → partial fill → cancel/fill` 전체에 동일한 의미가 전달돼야 합니다. 다음은 기존 모델과 대조해 통합할 **제안 필드**이며 모두 부재라는 판정이 아닙니다.

```text
scenario_id, opportunity_id, semantic_revision
snapshot_id, evaluated_through, evidence_watermark
decision_as_of, valid_until, policy_version
```

제출 직전에는 semantic revision 일치, 유효시간, 필수 지속 전제의 VALID 여부, `evidence.decision_visible_at ≤ decision_as_of`를 원자적 승인·예약 경계에 연결해야 합니다. 불일치는 최신 값으로 덮어쓰지 않고 STALE_INTENT로 거절하고 재평가합니다. 단순 비교 후 주문까지 다시 틈이 생기지 않도록 CAS와 집행 소유권의 경계를 함께 정의해야 합니다. 제출 후 시장 변화까지 없앨 수는 없으므로 대기 주문 취소 정책이 별도로 필요합니다.

**현재 구현 대조:** `infra/effect_store.py:4679,4747`의 claim은 트랜잭션 내 소유권 fencing·승인·setup terminal 상태를 확인합니다. `app/entry_execution.py:1643`의 `_fill_time_gate_reason`은 stop 관통·기하·잔여 자원·공동배분·진입 영역을 재검증하고, `:2691`의 taker fallback은 만료·authority·reservation·setup 무효화·잔량·비용예산을 확인합니다. 따라서 재검증 자체가 없다는 주장은 기각합니다. 남는 쟁점은 이 자원·집행 검증이 최초 전략의 어떤 의미 조건까지 보존해야 하는가입니다.

### 4.11 주문 대기·부분체결·재시작 계약

주문 상태 체계의 설계 점검표는 CREATED, SUBMITTING, ACK_UNKNOWN, NEW, PARTIALLY_FILLED, CANCEL_REQUESTED, CANCELED, FILLED, REJECTED, EXPIRED, RECONCILIATION_REQUIRED입니다. 이는 현재 enum을 그대로 옮긴 목록이 아니라 실패 상태를 누락하지 않기 위한 개념표입니다. 기존 집행기·원장의 대응 상태를 재사용해야 합니다.

시나리오 종료 시 신규 의도 차단→미체결 잔량 취소→취소와 경합한 fill 반영→체결분 보호→최종 잔량 대사를 연결합니다. 제출 ACK 손실에서는 새 ID로 중복 주문하지 않고 동일 attempt/client ID로 상태를 대사합니다. 재시작 시 로컬 상태, shadow execution ledger, fill ledger, 현재 잔량, 보호주문 credit을 같은 cutoff로 비교합니다. 본 프로젝트에는 실거래 주문 경로를 추가하지 않습니다.

```text
누적 체결 + 취소·거절·만료로 종료된 잔량 + 아직 열린 잔량 = 승인 주문수량
현재 잔량 = 진입 fill 합 - 청산 fill 합  # 방향 전환 episode는 별도 처리
실제로 추가 청산 가능한 수량은 현재 잔량을 초과하지 않음
```

STOP과 TP 같은 대안 주문의 명목 수량을 모두 더해 보유량 이하라고 요구하면 잘못된 검증입니다. 기존 `execute/lifecycle.py:479,507`은 parent별 max credit을 사용하고 `execute/shadow.py:541`은 OCO 형제 취소를 처리합니다. 검증 대상은 parent별 credit·잔량·중복 발동 방지입니다. 이미 존재하는 방어를 미구현으로 분류하지 않습니다.

**현재 구현 대조:** `app/entry_execution.py:2077`은 확정 부분체결을 취소 이전에 보호하고 `:2255`는 maker 누적 체결을 delta와 delta 수수료로 기록합니다. `infra/effect_store.py:3919`는 취소 요청 cutoff까지 tape coverage를 기다려 확정하고 `:8507`은 취소 이전 역사적 체결과 신규 권한 검사를 구분합니다. `app/entry_execution.py:1993`은 재시작 시 durable acceptance가 없으면 최신 호가로 과거 큐를 재구성하지 않습니다. 따라서 취소·부분체결·재시작 계약의 전면 부재는 반증됩니다. 실제 장애의 복구 지연·운영 발생률은 미확인입니다.

### 4.12 상태·관측·의미의 상세 계약

| 대상 | 보강할 계약과 실패 경계 |
|---|---|
| 같은 봉의 사건 순서 | trigger와 invalidation이 같은 OHLC에 있으면 tick/하위봉으로 복원하거나 AMBIGUOUS 처리. 유리한 순서 임의 선택 금지 |
| 무효화 가격 | venue·last/mark/index/bid/ask·wick/close/body·비교 연산·tick tolerance·봉 확정 및 수정 revision 명시 |
| FVG 상태 | anchor·gap 경계·생성·최초 touch·최대 penetration·body/wick·fully filled·close through·reclaim·validated-through를 구분. pristine/partial mitigation/fill-reclaim 전략의 의미를 분리 |
| 식별자 | opportunity 아래 geometry·semantic revision·observation revision·decision snapshot·execution attempt·position episode 계보 보존 |
| 의미 개정 | INFORMATIONAL / REVALIDATE / TERMINAL / NEW_OPPORTUNITY를 구별. 모든 문구 변경이 새 거래가 되는 것은 아님 |
| digest | 각 ID의 책임에 맞게 instrument·venue·contract·side·TF·tick/lot·strategy/policy·hash schema를 정규화. Decimal canonical 표현과 key 정렬 사용 |
| excursion | decision-sampled와 path-observed를 분리하고 mark/trigger/executable-liquidation 극값도 분리 |
| coverage | 구간·max gap·가격원·book depth·수량 충족·latency 가정·quality를 보존. path-observed도 공백이 있으면 시장 전체 극값이 아님 |
| 손익분기 | accounting / executable / opportunity-cash / horizon 추정치를 분리. ADD·부분청산·펀딩·비선형 비용을 포함하면 단일 고정가격이 아닐 수 있음 |
| conviction | direction·coverage·evidence mass·diversity·disagreement·freshness·calibration을 구분 |
| 근거 계보 | root_evidence_id·derived_from·transformation_type 보존. OHLC→Pine→LLM 재표현을 독립 근거로 가산하지 않음 |

손익 공식의 단순 예는 선형 결제 구조를 전제로 합니다. inverse/quanto로 일반화하려면 계약별 손익 함수를 새로 검증해야 합니다. 이항 기대값 식은 설명용이며 실제 평가는 `E[Π | family, regime, execution policy, size]`의 경로 분포입니다. 부분익절·ADD·시간청산·미체결·전환·펀딩을 포함한 순기대손익과 Expected Shortfall, 낙폭, 자본 점유시간, 상관 노출, 체결 용량·불확실성을 함께 비교합니다.

## 5. 외부 연구가 지지하는 것과 지지하지 않는 것

### 5.1 시장 요인과 국면 의존성

Liu·Tsyvinski의 초기 연구는 크립토 고유 모멘텀·관심 변수의 설명력을 보고했습니다. 후속 공동요인 연구는 크립토 시장·규모·모멘텀 요인을 다룹니다. 이 결과는 시장 노출을 분리할 필요성을 뒷받침하지만 현재 코어 코인 분봉 전략의 순수익을 입증하지 않습니다. 데이터 시기·유니버스·보유 지평·비용이 다릅니다.[1](https://www.nber.org/papers/w24877)[2](https://www.nber.org/papers/w25882)

NY Fed의 2023년 연구는 Bitcoin과 거시 뉴스의 단절을 보고한 반면, Kyriazis 등의 2023년 사전출판 연구는 통화정책 surprise의 BTC·ETH 영향과 시기별 변동성 차이를 보고했습니다. 두 결과를 ‘둘 중 하나가 틀렸다’고 단순화하지 않습니다. 사건 정의·기간·자산·측정 지평 차이가 있는 만큼 실제 수집한 동일 이벤트로 검증해야 합니다.[3](https://www.newyorkfed.org/research/staff_reports/sr1052)[4](https://arxiv.org/abs/2302.10252)

### 5.2 미시구조는 방향 단독 신호보다 실행 조건으로 먼저

Cont·Kukanov·Stoikov는 미국 주식의 단기 가격 변화와 주문 흐름 불균형·시장 깊이의 관계를 분석했습니다. 이는 단순 거래량보다 매수·매도·취소와 깊이의 결합을 볼 이유를 주지만, 주식의 계수를 코인에 복사할 근거는 아닙니다.[5](https://arxiv.org/abs/1011.6402)

2026년 Jeon의 사전출판 논문은 BTC·ETH의 이벤트 창에서 L2 상태를 기준으로 추가 흐름 정보의 증분 가치를 평가합니다. 목표가 **유동성 상태 전이**이며 가격 방향 예측이 아니라는 점이 중요합니다. 이 연구는 ‘데이터를 추가했다’가 아니라 ‘기존 L2 기준을 같은 표본에서 넘어섰다’를 요구하는 실험 설계의 참고 자료로만 채택합니다. 동료심사와 독립 재현은 이번 조사에서 확인하지 않았습니다.[6](https://arxiv.org/abs/2607.09230)

BIS의 crypto carry 연구는 선물·현물 괴리, 레버리지 수요, 차익거래 자본 제약과 급락 위험의 연관성을 제시합니다. carry는 과열·혼잡도의 자료이지 ‘양의 펀딩이면 즉시 숏’ 명령이 아닙니다. 만기 선물 basis와 무기한 선물 funding은 계약 구조가 달라 같은 수치로 혼용하면 안 됩니다.[7](https://www.bis.org/publ/work1087.pdf)

### 5.3 좋은 백테스트를 고르는 것과 좋은 전략은 다릅니다

Bailey 등의 PBO 연구는 여러 시도 중 최고 결과를 선택하는 편향을 다룹니다. DSR은 다중 시도·비정규 수익률 때문에 부풀려진 Sharpe의 해석을 보완합니다. 두 방법 모두 누락된 비용, 잘못된 체결, 미래 정보 사용을 고쳐 주지는 않습니다. PBO를 위해서는 같은 시점에 정렬된 여러 trial의 결과가 필요하며, 한 전략의 손익 요약만으로 계산할 수 없습니다.[8](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf)[9](https://doi.org/10.2139/ssrn.2460551)

현재 프로젝트의 trial·holdout·paired block 구조를 유지하면서 정책 변경마다 평가 자료가 재사용되는지 추적해야 합니다. 단순히 ‘테스트215개 통과’ 또는 ‘며칠 수익’은 이 증거를 대체하지 못합니다.

## 6. 크립토에 필요한 데이터 수집과 표현

### 6.1 사이트 수 대신 데이터 계약으로 선정

| 데이터 | 기존 상태·우선순위 | 수집·정규화 | 판단 소비와 화면 표현 |
|---|---|---|---|
| 실제 호가·체결·스프레드·깊이 | 기존 수집·S12 확장 우선 | snapshot+delta 순서, 거래 ID, 수신·거래소 시각, gap/resync, 수량별 체결가 | 진입/청산 비용과 대기주문 fill 모델. 수량별 예상비용·최근 커버리지 |
| OI·funding·basis·강제청산 | 기존 경로 감사·보강 우선 | 단위·정산 주기·거래소별 coverage, 관측0과 무수신 분리 | 혼잡도·괴리·청산 상태. 가격·OI·흐름의 동시 변화와 상충 해석 |
| CPI·고용·FOMC·정책 발언 | 기존 달력/이력/해석 경로 보강 | 예정시각·실제 게시시각·처음 수신시각·최초치·수정치·예상 vintage | 이벤트 환경·surprise·반응. 날짜 하나의 발표 카드와 이력 차트 |
| BTC·알트·미국 위험자산·달러·금리 | 기존 시장관·관계 연구 재사용 | 동기화, 거래시간·휴장, 실제 지평, 과거 정보만으로 beta | 시장 노출과 잔차 성과, 상관 변화. 예측으로 검증 안 된 관계는 참고로 표시 |
| 공개 고래 포지션 | 기존 Desk 관측 유지·해석 정교화 | 고정 관측 지갑군, 증감/신규/이탈, 가격 평가효과와 수량효과 | ‘이 모집단의 포지션 변화’. 전체 시장 자금 유입 또는 의도라고 단정하지 않음 |
| 옵션 IV·skew·만기별 OI | 기존 Deribit 경로·품질 확인 후 | 동일 만기·delta·통화 단위, 양방향 호가, 신선도 | 이벤트 변동성·꼬리 위험의 보조 근거. OI만으로 딜러 포지션 부호를 추정하지 않음 |
| ETF·스테이블코인·거래소 수급 | 보완 후보, 단기 필수 입력 아님 | 출처별 게시 지연·개정, 가격평가와 실제 수량 분리 | 느린 시장 환경. 해당 날짜에 아직 안 알려진 최종 수치를 소급 사용하지 않음 |
| 해킹·상장폐지·거래소 장애 | 조건부 신규/보완 후보 | 공식 공지와 거래소 상태, 자산·체인·venue 매핑, 중복 사건 연결 | 보유 자산 노출과 관련성. 출처 불명 루머는 검증 상태로 분리 |
| TradingView 조건 알림 | 낮은 우선순위·조건부 | 아래 webhook 계약, 자체 봉 재검증 | 로컬에 없는 전략 표현 또는 독립 구현 비교. 기존 신호와 같은 근거면 중복투표 금지 |

이 표는 모든 후보 수집을 시작했다는 뜻이 아닙니다. 실제 권한·라이선스·API 가용성·저장 비용과 현재 소비자가 확인된 항목부터 기존 경로를 확장해야 합니다. 최신 가격 하나가 있다고 연속적인 깊이·체결 이력이 있는 것도 아닙니다.

### 6.2 모든 자료에 붙일 공통 메타데이터

기존 provenance 계약을 확장해 `event_time`, `published_at`, `received_at`, `available_at`, `revision`, `source_id`, `instrument`, `venue`, `unit`, `coverage`, `status`, `evidence_id`를 소비자까지 보존합니다. 필드 이름은 실제 기존 스키마와 대조해 재사용하고 독립된 두 번째 모델을 만들지 않습니다. 동일 관측이 뉴스·LLM 요약·Pine 신호로 세 번 변환돼도 원천 evidence 연결을 보존해야 합니다.

지연 자료의 원래 사건 시각을 알고 있다는 이유로 그 시각에 봇도 알았다고 처리하면 안 됩니다. 예를 들어 당월 CPI 최신 vintage를 과거 발표 당시 최초치로 쓰는 것은 다른 자료입니다. BLS API는 공식 시계열 자료의 원천이며, FRED/ALFRED는 개정 전후 vintage를 구분하는 방법을 제공합니다. 컨센서스는 공식 실제치와 별도 공급 계약이며, 사전에 저장한 조사치가 없으면 모델 예측과 명확히 분리해야 합니다.[10](https://www.bls.gov/developers/api_signature_v2.htm)[11](https://fred.stlouisfed.org/docs/api/fred/alfred.html)

### 6.3 고래 차트가 의미 있으려면

공개 지갑군의 순명목 변화에는 가격 변화, 수량 변화, 관측군 편입·이탈이 섞입니다. 연속 두 시점의 공통 지갑군에 대해 `Δ(qP)=P₀Δq+q₀ΔP+ΔqΔP`를 분해하고 신규·이탈 지갑 기여를 따로 표시할 수 있습니다. 이는 제안된 회계 분해이며 매수 의도를 식별한 인과 모형이 아닙니다.

화면은 ‘순명목이 증가했다’ 다음에 고정군 수량 증가인지 가격 상승인지, 전체 관측군 중 몇 %를 설명하는지, 반대편 시장 흐름은 어떤지를 보여줘야 합니다. Hyperliquid의 공개 계정 상태는 해당 venue의 관측 자료이며 다른 거래소·현물·헤지 포지션 전체를 대표하지 않습니다.[12](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint)

### 6.4 이벤트는 한 가지 차단 스위치보다 상태 기계로

예정 → 발표 대기 → 수집 지연 → 실제치 확인 → 가격 반응 관측 → 정상화의 상태를 구분하는 설계를 제안합니다. 진입·ADD·기존 포지션 보호에 같은 행동을 강제하지 않습니다. 이벤트에 대한 이론적 방향, 시장이 이미 반영한 기대, 실제 유동성 충격도 분리합니다.

검증할 정책은 일괄 차단, 스프레드·깊이 기반 진입 조건, event-aware 수량 조정, 특정 패밀리만 허용 등입니다. 어느 정책이 우월한지는 동일 이벤트·동일 기회 집합과 비용으로 비교해야 합니다. 대표님의 예시 −30/+15분을 근거 없이 최적값으로 채택하지 않습니다. ‘손절을 더 타이트하게’ 역시 변동성이 커진 사건에서 체결 비용과 불필요한 청산을 늘릴 수 있으므로 자동 정답이 아닙니다.

### 6.5 데이터가 화면에 있다고 엔진이 쓰는 것은 아닙니다

현재 [MarketContext](../../00_auto_trade/src/auto_trade/observe/market_context.py)와 [manage/service.py](../../00_auto_trade/src/auto_trade/manage/service.py) 1344행의 소비 경로가 존재합니다. 별도 [N5 관계 detector](../../00_auto_trade/src/auto_trade/strategy/macro_relation_detector.py)는 미등록임을 명시합니다. Desk의 월별 CPI 이력·고래 LLM 해석이 곧바로 진입 판단에 사용된다고 표시해서는 안 됩니다.

각 위젯에 ‘화면 참고’, ‘관리 판단 사용’, ‘위험 판단 사용’, ‘전략 의견 사용’을 작은 소비 상태로 표현하는 것이 유용합니다. 자료원 품질과 판단 사용 여부를 한 개 정상 아이콘으로 합치지 않습니다. [conditions.py](../../00_auto_trade/src/auto_trade/observe/conditions.py) 326–341행의 CONTAGION·LIQUIDITY_DROUGHT·EXCHANGE_DEGRADED는 명시적인 미구현 생산자 상태입니다. 특히 유동성 고갈은 호가 데이터 부재가 아니라 판정식 미완성입니다.

### 6.6 데이터원별 coverage와 시점 계약

| 자료 | coverage 종류 | 주장할 수 없는 것 |
|---|---|---|
| book delta | CONTIGUOUS_SEQUENCE | 연결 성공만으로 book 정합성 보장 |
| OI·계좌 polling | POLLING_SNAPSHOT | polling 사이의 전체 사건 복원 |
| forceOrder | REPRESENTATIVE_SNAPSHOT | 전체 청산량·전체 사건 수 |
| 경제 발표 | REVISIONED_RELEASE | 최신 수정치를 과거 최초 발표치로 사용 |
| TradingView | BEST_EFFORT_WEBHOOK | 중복·유실 없는 전달 |
| 고래 저장 이력 | LOCALLY_ARCHIVED_HISTORY | 수집 이전의 완전한 계좌 경로 |

시점은 `received_at`(원문 수신), `persisted_at`(내구 저장), `normalized_at`, `decision_visible_at`(판단이 합법적으로 읽을 수 있는 최초 시각)으로 구분합니다. 재현에서는 마지막 시각이 decision_as_of 이하인 자료만 사용합니다. 기존 available_at과의 의미 매핑을 먼저 작성하며 이름만 늘리지 않습니다. sequence·schema/producer version·raw hash/ref·ingest run·clock offset/uncertainty·backfill/live 구분·gap reason·supersedes ID·quality flag를 자료 성격에 맞게 보존합니다.

Binance 변경 이력의 2026-04-10 항목은 4월14일 적용으로 forceOrder의 1초 대표값 설명을 latest에서 largest로 변경했다고 기록합니다. 반면 현재 market catalog에는 latest가 남아 있습니다. 따라서 **손실성 대표 snapshot**이라는 공통 사실만 채택하고 전체 tape로 취급하지 않습니다. `exhaustive=false`, 집계는 기술적 관측 합계, coverage는 연결 범위이며 사건 완전성과 다릅니다. 폐기된 Python connector를 최신 계약의 권위로 인용하지 않습니다. [공식 변경 이력](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/change-log), [현재 market catalog](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market), [connector 폐기 안내](https://github.com/binance/binance-futures-connector-python).

로컬 book 검증은 snapshot 연결 조건과 연속 delta의 `pu == previous_u`, 0수량 레벨 삭제를 별도로 검사해야 합니다. gap이면 INVALID→snapshot 재동기화→buffer 재적용→회복시각 기록이며 그동안 비용·fill을 정상값이나 0으로 만들지 않고 NOT_EVALUABLE_GAP으로 남깁니다. 이는 검증할 계약이며 이번 문서 보강에서 수집기를 수정한 것은 아닙니다.

### 6.7 옵션·지갑·webhook의 정확한 사용 범위

Deribit의 book summary만으로 delta 기준 skew가 완성되지는 않습니다. instrument metadata와 동일 만기 chain에 `public/ticker`의 bid/ask/mark IV 및 개별 옵션 delta를 연결하고 OI 단위·양방향 호가 freshness·유효 수량을 확인합니다. mark IV를 실행 가능한 IV로 부르지 않습니다. [공식 ticker](https://docs.deribit.com/api-reference/market-data/public-ticker).

Hyperliquid userFillsByTime은 응답당 최대 2,000개이며 최근 10,000개 이력만 제공하므로 나중 조회만으로 장기 경로가 복원된다고 가정할 수 없습니다. cohort version·편입 이유·최초 관측·주기 snapshot·pagination·complete-through·신규/이탈·계정 매핑을 보존하고 성과를 보고 지갑군을 교체하는 선택 편향을 통제합니다. [공식 Info endpoint](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint).

TradingView 재전송은 모든 실패에 적용되지 않습니다. 504를 제외한 HTTP 500–599 응답에 5초 간격으로 최대 3회 재전송되어 총 4회가 될 수 있습니다. **내구 저장을 마친 뒤 빠른 2xx ACK**를 반환하고 비동기 dedupe·시점/버전 검증·자체 OHLCV 검증으로 연결합니다. ACK 뒤 저장하면 그 사이 장애로 유실됩니다. source·script version·instrument·TF·bar close·condition ID·payload hash를 중복 판정에 사용하되 수정 알림의 의미도 별도로 정의합니다. [공식 재전송 조건](https://www.tradingview.com/support/solutions/43000735201-webhook-resubmission/).

## 7. 주신 일곱 사이트 제안의 재평가

| 자료/사이트 | 크립토에서의 판단 | 이유와 조건 |
|---|---|---|
| TradingView | 선택적 보조·우선순위 뒤 | 독립적인 새 데이터가 아니라 동일 OHLCV의 재표현일 수 있음. Pine 전용 정의가 필요할 때 검토 |
| Finviz | 이번 단기 코인 핵심 경로에서 제외 | 미국 주식 스크리닝을 코인 진입 점수로 그대로 옮길 근거 부족 |
| TipRanks | 직접 진입보다 느린 참고 | 애널리스트 자료를 코인 분봉 수익률에 연결하는 추가 검증 필요 |
| WhaleWisdom/13F | 기관 보유의 지연 자료 | 공시는 통상 분기 종료 후45일 이내, 실시간 포지션 흐름이 아님 |
| OpenInsider/Form4 | 코인 직접 신호에서 제외 | 일반적인 Form4 공개는 거래 후2영업일 이내. 회사 내부자 행위와 코인 단기 수급은 다른 질문 |
| Investing.com 달력 | 보조 대조 가능 | 일정·컨센서스 사용 조건 확인. 실제치는 공식 원천·vintage와 연결 |
| CompaniesMarketCap | 분류 참고 | 시총은 가격×공급량이며 실제 신규 자금 유입이나 즉시 실행 유동성이 아님 |

13F에는 비공개 취급·정정과 휴일에 따른 제출 기한 예외도 있으므로 ‘최대45일이면 모든 기관 포지션을 정확히 안다’고 표현하면 안 됩니다. Form4의 거래 코드도 공개시장 매수·주식 보상·세금 납부 등을 구분해야 합니다. 이는 SEC 공식 설명과 대조했습니다.[13](https://www.sec.gov/divisions/investment/13ffaq.htm)[14](https://www.sec.gov/files/forms-3-4-5.pdf)

주신 TradingView 링크는 커뮤니티의 자동화 설명입니다. 시스템 계약의 권위는 공식 webhook·Pine 문서로 바꿔 확인했습니다. 공식 문서는 요청 제한시간3초, 전달 실패 가능성, 특정 서버 오류에서 재전송을 설명합니다. 따라서 수신→내구 저장→빠른 수락→중복 제거→시각 검증→기존 의견 경로의 순서가 필요합니다. 고유 이벤트 ID·script version·bar close time·instrument·timeframe을 묶고 늦은 이벤트가 현재 상태를 덮지 못하게 해야 합니다.[15](https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts/)[16](https://www.tradingview.com/support/solutions/43000735201-webhook-resubmission/)

Pine의 미확정 봉과 고차 시간축 자료는 역사·실시간 동작이 다를 수 있습니다. ‘봉 마감만 사용’은 기본 비교 축이 될 수 있지만 모든 intrabar 전략이 잘못됐다는 뜻은 아닙니다. intrabar 전략은 그 중간 경로를 재현할 데이터와 검증이 필요합니다.[17](https://www.tradingview.com/pine-script-docs/concepts/repainting/)

## 8. 관리 정책을 패밀리별로 개선하는 방법

먼저 청산 결과를 보기 전에 각 패밀리가 무엇을 기다리는지 정해야 합니다. 다음은 구현 완료 목록이 아니라 S13의 비교 설계입니다.

| 패밀리 | 원래 기회가 사라지는 조건 | 관리에서 비교할 행동 | 잘못된 단순화 |
|---|---|---|---|
| 추세·돌파·재가속 | 구조적 추세 실패, 후속 흐름 부재 | 잔량 추적·구조 기반 stop·진행 실패 시간 | 첫 수익이면 모두 부분익절 |
| 눌림·리테스트 | 회복 실패, 지지/저항 역할 전환 | 확인 사건 이후 보호 전진, 새 구조에서만 ADD | 싸졌다는 이유만으로 추가 진입 |
| 평균회귀·과열 역행 | 회귀 기준 자체 이동, 강한 추세 전환 | 목표 평균 도달 후 가치·반전 근거 재평가 | 추세처럼 무한히 runner 유지 |
| 청산·파생 괴리·흐름 | 불균형 해소, 유동성 회복, 새 반대 충격 | 짧은 정보 유효기간·비용 민감 청산 | funding 또는 OI 부호 하나로 지속 보유 |

동일 진입을 고정한 관리 비교에서는 현재 정책, 고정 구조 손절/목표, 부분청산 없는 정책, 부분청산+잔량 추적, 조건부 ADD를 비교할 수 있습니다. 실험 전 정책 후보와 비교 지평을 고정합니다. 최고 수익 곡선을 본 뒤 후보를 계속 늘리면 최적화 편향이 생깁니다.

최종 채택은 개별 거래의 MFE 포획률 최대화가 아니라 전체 계좌 순보상·손실 꼬리·자본 점유시간·상관 노출·체결 가능성으로 판단합니다. 관리가 빨리 끝나면 후속 기회가 달라지므로, 동일 진입 실험은 관리 메커니즘을 분리하는 중간 실험이고 계좌 수준 replay가 최종 비교입니다.

ADD는 최초 거래와 별도 공짜 기회가 아닙니다. 새로운 증거가 있는지, 평단 변화 후 무효화·목표·청산 비용이 어떻게 변하는지, 기존 포지션과 합친 기대 분포를 봐야 합니다. 현재 합산 위험 재심사는 유지하고 보상 측 근거를 추가합니다. 최근 손실 복구라는 계좌 감정 상태를 개별 거래의 기대수익 근거로 쓰지 않습니다.

## 9. 검증 설계와 실행 순서

### 9.1 우선순위

| 순서 | 변경 목적 | 기존 소유 영역 | 완료 판단 |
|---|---|---|---|
| 1 | 경제 단위·포획률·집계 단위 교정 | S13/S14, attribution·exit_review·Desk | 추가/부분청산 반례, 현금 원장 대사, metric version, 과거 기록 보존 |
| 2 | 시나리오 실행 전제의 수명 정합성 | S03/S08, scenario·entry·weapons | 생성 후 조건 변화·gap·소진 후 회복·의미 개정 재현 |
| 3 | 실제 tape/book과 비용 비교 증거 | 기존 S12 | 동일 root·수량·지평·coverage로 maker/taker 평가, 불완전 표본 표시 |
| 4 | 관측 극값·비용·근거 충족도 연결 | S13/S14 | 결정 빈도 변화에 대한 측정 일관성, funding·잔량 비용 대사 |
| 5 | 패밀리별 관리·상관 노출 공동 평가 | S13→S14→S15 | 관리 단독 대조 후 계좌 paired 비교, 정책별 코호트·미사용 평가 자료 |
| 6 | 이벤트·옵션·고래 등 증분 데이터 | Observe 및 S11/S18·Desk | baseline 대비 조건부 추가 가치와 소비 경로 확인 |

포획률 계산 교정과 시나리오 의미 계약은 새 수익률 임계 튜닝 전에 진행할 수 있습니다. 관리·사이징 정책의 효과 비교는 S12와 기존 의존성을 따릅니다. 이번 보고서가 중앙 계획의 미완료 작업을 완료 처리하거나 별도 master plan을 만드는 것은 아닙니다.

위 표는 연구 의존성 순서이며 운영 영향의 단일 위험 순위가 아닙니다. 실제 우선순위는 다음 세 축으로 관리합니다.

| 축 | 먼저 검증할 순서 |
|---|---|
| 운영 일관성 | 지속 전제/UNKNOWN·STALE → 기존 최종 재검증의 의미 범위 → 대기·부분체결 경합 → 재시작·멱등성 대사 → feed gap |
| 측정 정합성 | 동일 cutoff equity 대사 → fill/episode/opportunity → 현금 포획률 → excursion coverage·실행가격 → funding 비용 |
| 연구·수익 개선 | 기존 maker/taker 공통 표본 품질 → paired opportunity → 계좌 자본 제약 replay → 패밀리 관리 → 외부자료 증분 가치 |

capture ratio의 복기 오류와 신규 진입의 지속 전제 문제는 소비 경로가 다르므로 운영 손익 영향이 같은 것으로 취급하지 않습니다.

### 9.2 반드시 포함할 반례

1. LONG/SHORT 대칭, 가격 배율 변경, 수량 분할·추가 후 같은 현금 경로에서 같은 경제 결과.
2. 원래 시나리오 생성 전 침범은 새 기회를 무효화하지 않지만, 생성 후 지속 조건 위반은 선언대로 처리.
3. 관측 공백·재연결·역순 수신·재시작 후 무효화 사건과 판단 watermark 보존.
4. 같은 가격 도면의 참고 문구 변화는 대기창을 초기화하지 않고, 실행 의미 변화는 조용히 사라지지 않음.
5. 펀딩 지급·수취, 부분청산 수수료 배분, ADD 후 평균가, 잔량의 청산 비용이 이중 계산되지 않음.
6. 미측정 피드·진짜0·오래된 단일 근거가 서로 다른 상태로 소비됨.
7. 늦은 CPI 최초치·수정치·사후 컨센서스가 발표 당시 입력으로 소급되지 않음.
8. webhook 중복·지연·같은 봉 수정·동일 OHLCV 재표현이 새로운 독립 증거로 증폭되지 않음.
9. 하루에 여러 부분익절을 한 거래가 독립 승리 여러 건으로 학습 표본 수를 부풀리지 않음.
10. 조기청산 이후의 미래 가격을 당시 관리 판단 입력에 넣지 않음.

추가 반례 11–20은 같은 봉 trigger/무효화 순서 불명확성, watcher 이후 stale intent, maker 대기 중 무효화·부분체결 경합, ACK 손실·동일 ID 대사, fill 분할/합병 경제 불변성, 가격10배·수량1/10배 불변성, book sequence gap, maker 표본0 bootstrap, KST 자정·펀딩·부분청산 중복 방지, 오픈 포지션의 정책 버전 승계입니다. 주문수량 배율 검증에는 tick/lot/최소명목 제약이 함께 변하는지 명시합니다.

forceOrder에는 분봉 종료 후 최초 연결, 재연결 이전 구간 소급 금지, 보존 구간 내 지연 사건 배치, 오래된 사건의 현재 분 오염 금지, 0과 미수신 구분, 재시작 watermark·unavailable-through 보존을 추가합니다. 이 목록은 제안 회귀 계약이며 전부 테스트를 새로 작성·통과했다는 뜻이 아닙니다.

### 9.3 수익 개선을 주장할 기준

정책 전후 원시 누적손익만 비교하지 않습니다. 정책 버전·데이터 vintage·집행 모형·거래 기회·시장 구간을 고정하고, 전체 계좌 보상과 기회 단위 결과를 함께 남깁니다. 유효 표본 수는 체결 행 수와 구별하며 상관·시간 중첩을 고려합니다. 일/이벤트/동일 opportunity 기준의 블록 비교를 병행하고, 분석자가 본 holdout을 최종 검증 자료로 재사용하지 않습니다.

경제적으로 의미 있는 개선 폭은 데이터 확인 전 선언해야 합니다. 표본이 모자라면 ‘유의하지 않으므로 효과0’가 아니라 ‘판단 보류’입니다. 반대로 양의 점추정만으로 승격하지 않습니다. 누락 데이터가 특정 불리한 상황에 집중되면 평가 가능한 표본만의 좋은 결과도 편향됩니다. 기존 S12의 미평가 후보·coverage 계약을 함께 사용해야 합니다.

### 9.4 실험 registry와 maker 표본 bootstrap

maker 표본0→taker 선택→maker 영구 미측정이라는 가설은 현재 코드에서 반증됩니다. `app/entry_execution.py:1166`은 분기 전에 MODEL 측정을 만들며 `:2605`는 원래 book·수량·시각·지평을 보존합니다. `app/bootstrap.py:1393,1657`은 판단과 tape collector에 배선합니다. `test_entry_execution.py:3471,3540`과 `test_passive_tape.py:462`에는 무표본 taker의 측정 생성·완성 표본 소비 검증이 있습니다.

따라서 새 병렬 측정기를 제안하지 않습니다. 기존 MODEL의 queue 가정, 미완료/미측정 비율, 표본 대표성과 불확실성 구간을 검증합니다. 상태는 INSUFFICIENT_EVIDENCE / MAKER_BETTER / TAKER_BETTER / INCOMPARABLE_COVERAGE로 구분하고 같은 root·수량·시작시각·지평·coverage에서만 비교합니다. MODEL fill은 실제 maker fill의 실증이 아닙니다.

실험 registry는 성공·실패·중단 trial, 수동으로 본 결과, LLM 제안 후보, 파라미터/정책 버전, 동일 시점 P&L series, 데이터 vintage, holdout 열람·재사용 이력을 모두 남겨야 합니다. PBO의 동기화 T×N 행렬과 DSR의 선택 이력은 정확한 비용·시점 계약을 대체하지 못합니다. 후속 prospective 검증은 프로젝트 범위의 paper-shadow이며 실거래 canary를 승인하거나 요구하지 않습니다.

## 10. 오픈소스 도입 판단

[HftBacktest](https://github.com/nkaz001/hftbacktest)는 큐 위치·지연·tick/depth 기반 집행 모델을 대조할 자료입니다. 공식 문서는 replay가 실제 시장을 바꾸지 않으며 시장 충격을 반영하지 않는다는 한계를 밝힙니다. 따라서 설치만으로 실제 체결을 재현했다고 할 수 없습니다. 기존 S12의 특정 fill 가정을 동일 데이터로 반증하는 비교 도구가 적합한 용도입니다.[18](https://hftbacktest.readthedocs.io/en/latest/order_fill.html)

이번 조사에서는 저장소·MIT 라이선스·공식 설명을 확인했으며 설치하거나 기존 실행기를 교체하지 않았습니다. 현재 원천 수집·정규화·replay 계약을 두고 별도 주문·거래 프레임워크를 병렬로 붙이는 것은 권고하지 않습니다. 새 패키지가 기존 코드보다 무엇을 더 검증하는지 명확해야 합니다.

HftBacktest의 NoPartialFill은 taker를 최우선 수량과 무관하게 채울 수 있고 PartialFill도 자신의 주문으로 시장 book이 바뀌지 않습니다. MBO가 없으면 큐 위치는 모형 가정입니다. 도입 검증은 기존 S12와 동일 tape를 사용한 주문 크기·queue·latency·spread/depth 충격 민감도 및 평가 불가 영역 비교여야 합니다. [공식 fill 한계](https://hftbacktest.readthedocs.io/en/latest/order_fill.html).

## 11. 화면에 추가할 정보

승인된 운영의 6개 포지션 배치는 유지합니다. 여기에 모든 연구 지표를 넣지 않습니다. 운영에서는 선택 포지션의 **원래 전제 / 지금도 유효한 전제 / 달라진 사실 / 다음 관리 행동의 조건**을 짧게 보여주는 것이 우선입니다. 비용을 포함한 잔량 청산가치와 손익분기의 계산 범위도 명확히 합니다.

분석에는 계좌 금액·포지션 R·부분청산 수·정책 버전·시장 노출 기여·비용 기여를 같은 기간으로 연결합니다. 포획률은 계산 버전과 coverage가 확인된 자료만 집계합니다. 미측정 거절의 수익을0으로 넣지 않으며 최근50개 거절 목록을 전체 놓친 수익으로 표현하지 않습니다.

브리핑의 이벤트 카드에는 최초 발표치·사전 예상·이전 최초치·개정치·surprise·발표 후 가격 반응·해석의 근거 시각을 분리합니다. 인물 레이더는 발언 원문→요지→기존 기대와 차이→관련 자산→반대 증거 순서가 적합합니다. 고래는 고정군 수량·가격 평가·관측군 변화 분해를 사용합니다. 이 모든 카드에 실제 판단 소비 여부를 명시합니다.

LLM의 역할은 근거를 연결하고 불확실성을 설명하는 것입니다. 결정론적 코드라고 항상 타당한 것도 아니고, LLM을 사용했다고 재현이 원천적으로 불가능한 것도 아닙니다. 핵심은 입력·출력·모델/프롬프트 버전·근거 ID를 보존하고, 검증되지 않은 서사가 실행 권한을 얻지 못하도록 기존 경계를 유지하는 것입니다. 현 단계에서는 고정 규칙이 소비할 수 있는 구조화된 사실과 사람이 읽는 설명을 구분하는 편이 적합합니다.

## 12. 결론과 한계

현재 봇을 ‘전략이 전부 잘못됐다’고 판정할 증거는 없습니다. 그렇다고 최근 숏 수익을 시스템 전체의 우위로 볼 근거도 없습니다. 확인된 문제의 공통점은 **한 단계에서 참인 정보가 다음 단계에서도 같은 뜻과 같은 단위로 전달된다고 가정하는 것**입니다. 출생 때 신선했던 anchor, 서로 다른 R, 결정 기록의 극값, 화면에 있는 자료의 실행 사용 여부가 그 예입니다.

가장 먼저 경제 단위와 시나리오의 지속 전제를 교정하고, 실제 체결 가능한 비용과 관측 경로를 연결해야 합니다. 그 위에서 패밀리별 관리와 추가 데이터의 증분 가치를 평가하는 것이 권고 순서입니다. 새 사이트·새 점수·더 높은 레버리지를 먼저 추가할 이유는 이번 조사에서 확인되지 않았습니다.

이번 결과는 연구·설계 산출물입니다. 운영 알고리즘·설정·수집기·매매 상태를 변경하지 않았습니다. 모든 전략의 독립 수익성, 시장 베타를 제거한 실제 알파, 개선안의 기대 수익률, 모든 운영 공백의 발생률은 미확인입니다. 이는 후속 검증에서 분리해 밝혀야 할 질문입니다.

## 참고문헌

외부 출처 확인일은 2026-09-11입니다. 각 자료에서 도출한 설계 권고는 본 보고서의 분석이며 원저자의 해당 봇에 대한 권고가 아닙니다.

1. Liu, Y.; Tsyvinski, A. (2018; 출판본2021). [Risks and Returns of Cryptocurrency](https://www.nber.org/papers/w24877). NBER24877.
2. Liu, Y.; Tsyvinski, A.; Wu, X. (2019). [Common Risk Factors in Cryptocurrency](https://www.nber.org/papers/w25882). NBER25882.
3. Benigno, G.; Rosa, C. (2023). [The Bitcoin–Macro Disconnect](https://www.newyorkfed.org/research/staff_reports/sr1052). NY Fed Staff Report1052.
4. Kyriazis, A. et al. (2023). [Monetary Policy, Digital Assets, and DeFi Activity](https://arxiv.org/abs/2302.10252). 사전출판.
5. Cont, R.; Kukanov, A.; Stoikov, S. (2014, 최초원고2010). [The Price Impact of Order Book Events](https://arxiv.org/abs/1011.6402). Journal of Financial Econometrics.
6. Jeon, J. (2026). [When Does Order Flow Matter? State-Dependent L2 Liquidity-State Transitions in Crypto Futures](https://arxiv.org/abs/2607.09230). 사전출판.
7. Schmeling, M.; Schrimpf, A.; Todorov, K. (2023, 개정2025). [Crypto carry](https://www.bis.org/publ/work1087.pdf). BIS1087.
8. Bailey, D. et al. [The Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf). 저자 공개 원문.
9. Bailey, D.; López de Prado, M. (2014). [The Deflated Sharpe Ratio](https://doi.org/10.2139/ssrn.2460551). Journal of Portfolio Management40(5).
10. BLS. [Public Data API Signatures v2](https://www.bls.gov/developers/api_signature_v2.htm).
11. Federal Reserve Bank of St. Louis. [ALFRED API](https://fred.stlouisfed.org/docs/api/fred/alfred.html), [Data Revisions with FRED](https://www.stlouisfed.org/publications/page-one-economics/2022/08/01/data-revisions-with-fred).
12. Hyperliquid. [Info endpoint](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint).
13. SEC. [Frequently Asked Questions About Form13F](https://www.sec.gov/divisions/investment/13ffaq.htm).
14. SEC. [Insider Transactions and Forms3,4,5](https://www.sec.gov/files/forms-3-4-5.pdf).
15. TradingView. [How to configure webhook alerts](https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts/).
16. TradingView. [Webhook resubmission](https://www.tradingview.com/support/solutions/43000735201-webhook-resubmission/).
17. TradingView. [Repainting](https://www.tradingview.com/pine-script-docs/concepts/repainting/).
18. HftBacktest. [Order Fill](https://hftbacktest.readthedocs.io/en/latest/order_fill.html), [공식 저장소](https://github.com/nkaz001/hftbacktest).
19. Deribit. [public/get_book_summary_by_currency](https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency). 옵션·파생 단위와 mark IV/OI 자료 범위 참고.
20. Binance. [공식 변경 이력](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/change-log), [현재 market catalog](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market). latest/largest 문구 불일치 및 손실성 대표 snapshot의 범위는 6.6절 참조.

## 검증 부록

전략·시나리오 역할은 `tests/auto_trade/entry/test_watcher.py`, `tests/auto_trade/infra/test_scenario_store.py`에 overlay/terminal_sibling/same_setup/same_geometry/production_reclaim/freshness_gate 선택 조건으로 **16passed,112deselected**를 확인했습니다. 관리 검수는 stops·conviction·payoff·capture_ratio·management_intent·exit_review_excursion·attribution_isolation 관련 기존 테스트 **215passed**를 확인했습니다. 별도 순수 반례는 미래 정보·운영 주문 없이 수행했습니다. 테스트 통과는 현재 동작과 기존 계약의 증거이며 이번 제안의 수익 개선을 검증한 결과가 아닙니다.

실제 성과 증거 위치: `C:/Users/ddolm/AppData/Local/Temp/desk-ro-performance-scope-7mmhxm2r/{overview.json,perf_series.json,capture.json,scope_counts.json}`. HTTP200, 공개 화면용 GET와 SQLite mode=ro 집계입니다. 운영은 자연스럽게 계속되므로 운영 DB의 mtime 불변을 주장하지 않습니다.

추가 잠재 경계: [crypto_reader.py](../../dashboard/crypto_reader.py) 5651·5749행 인근의 일일 복기는 최근4000행을 읽고7일 전 KST 날짜부터 포함해 필터링한 뒤, 브리핑에서 최근7개 달력일로 표시하며 완전성 필드를 확인하지 못했습니다. 현재 실제 entry86행·exit_review80행으로 상한 미도달이므로 **현재 집계 누락 원인이 아닙니다**. 후속 coverage 계약에 흡수할 조건부 항목입니다.

독립 역할: researcher(전략·시나리오·진입), qa(관리·위험·측정), test_contracts(데이터·원장 범위), root(공식 문헌·최종 코드 대조·통합). 역할은 맥락 독립이며 모델 독립 검수를 수행했다고 주장하지 않습니다. root-cause-trace·safe-probe·agent-reach·deep-research 지침을 적용했습니다. 외부 검색은 Exa·공식 웹·GitHub 공개 자료를 이용했고 X/Reddit 로그인 경로는 사용 가능한 인증/연결이 확인되지 않아 직접 원문 조사 범위에 포함하지 않았습니다. 도구 최신성은 연구 결론의 근거로 사용하지 않습니다.

새로 작성한 것은 본 연구 보고서·읽기용 렌더·자료 intake와 중앙 계획의 연구 결과 연결입니다. 이번에 조사한 소스 코드와 정책을 수정하지 않았으며, 수정 승인을 받은 것으로 해석하지 않습니다.

순수 관리 반례 재현: `C:/Users/ddolm/AppData/Local/Temp/manage-contract-repro-_vajmuh9/probe.py`와 `output.json`. 실행은 `.venv-win/Scripts/python.exe -B -X utf8 <probe.py> C:/Users/ddolm/orca/crypto`. MFE1.5·BlendedR2·capture1.3333333333333333을 확인했습니다.

진입 순수 반례 재현: `C:/Users/ddolm/AppData/Local/Temp/algorithm-entry-probe-44d0886dda11404089e853d16d5aef72/probe.py`와 `output.json`. 침범 후 회복False·침범만True, mark-only확인True/beyondFalse, typed thesis 조건 변경 후 geometry digest동일True. 후단 risk/engine의 edge·동일심볼·KILL 및 app/entry_execution의 현재 hazard 사이징은 별도로 존재합니다.


### 보강판 재현성 및 검증 범위

[재현 bundle](session_20260911_algorithm_research_bundle/README.md)에 순수 반례 스크립트·출력, 기존 성과 응답, 소스 snapshot·해시, 범위가 명시된 diff와 환경 버전, 실행 명령을 보존합니다. 위 TEMP 경로는 최초 채집 출처이며 새 검증은 bundle을 기준으로 합니다. manifest의 포함·제외 범위가 재현 범위의 권위입니다. 현재 DB를 복사해 과거 시각의 snapshot이라고 부르지 않습니다. 역사 DB snapshot·정확한 당시 SQL 실행문이 확보되지 않은 범위는 원장 독립 재현 미완으로 남깁니다. 환경변수 전체·credential·운영 상태는 묶지 않습니다.

보강판 역할 검수는 researcher(최종 재검증·부분체결·restart·maker), qa(현금 포획률·위험 분모·계좌·OCO), test_contracts(재현 bundle), root(문헌·통합·추가 테스트·렌더)입니다. 모두 같은 모델 계열일 수 있으므로 모델 독립 검증으로 표현하지 않습니다. 기존 구현 부재 주장은 기각했고, E6 live canary는 적용 범위에서 제외했습니다. 이번 보강에서 알고리즘·설정·운영 상태를 변경하지 않았습니다.

보강판 root 검증: 관리·측정 7개 파일과 shadow account ledger·portfolio reducer 2개 파일의 기존 계약 테스트 **276 passed (13.99s)**. JUnit은 `session_20260911_algorithm_research_bundle/tests/contracts.xml`입니다. researcher의 실행·수집 검증은 **192 passed**, entry MODEL 선택 검증은 **6 passed, 95 deselected**입니다. 새 제안의 구현·수익 효과 검증과는 구분합니다.
