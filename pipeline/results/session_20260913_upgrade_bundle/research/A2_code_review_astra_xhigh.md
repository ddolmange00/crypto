대표님, 아래는 `c42d33c5` 기준 판정입니다. U2·Desk는 시작 커밋에 포함돼 있어 `77c8f00c^..77c8f00c`도 대조했습니다. 파일은 변경하지 않았습니다.

1. **S0 · accepted-by-you — 캠페인 관계 보충이 과거 통계를 바꿉니다.**  
   근거: [calibration.py:1300](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1300)의 `COALESCE` 갱신은 기존 `available_at`을 유지합니다.  
   반례: T1에 별도 표본이던 `+90/90`, `−10/10`을 T2에 캠페인 C로 연결하면 **동일 T1 조회가 2표본·0R → 1표본·0.8R**로 변합니다. 메모리 재현했습니다.  
   수정: 관계와 위험 분모 보충을 가용시각별 revision으로 저장하고 과거 조회에 해당 revision만 적용하십시오.

2. **S0 · accepted-by-you — U2의 캠페인 표본 계약이 조건부입니다.**  
   근거: [calibration.py:880](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:880), [calibration.py:1642](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1642). 관계가 없으면 `position_id`별 표본으로 돌아갑니다. 종결 검사도 [부모별로만](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1140) 수행합니다.  
   반례: 캠페인 테이블 없는 두 부모의 정답 `0.8R`이 평균 `0R`입니다. 관계가 있어도 P1만 닫히고 P2가 열려 있으면 P1이 표본에 들어갑니다.  
   수정: 귀속 미확인을 캠페인 표본으로 인정하지 말고, 전체 캠페인의 종결·coverage 계약으로 집계하십시오.

3. **S0 · accepted-by-you — 부분청산 뒤 ADD의 mark-path 기준 평단이 틀립니다.**  
   근거: [exit_review.py:357](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/exit_review.py:357)은 REDUCE를 원가·수량 계산에서 제거합니다.  
   반례: `ENTRY 2@100 → REDUCE 1 → ADD 1@130`: 실제 평단 **115**, 복원 **110**. 원 진입 위험 10, mark 115에서 MFE를 **0R 대신 +0.5R**로 기록합니다. 재현했습니다.  
   수정: 감소 체결 때 잔량과 잔존 원가를 줄인 뒤 ADD를 합산하십시오.

4. **S0 · accepted-by-you — 1ms 허용폭이 실제 미래 봉인을 통과시킵니다.**  
   근거: [exposure_targets.py:556](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/exposure_targets.py:556)은 `available_at`만 직접 비교하고, 물리시계에는 1ms를 허용합니다. 이후 `_book()`은 현재 테이블을 읽습니다.  
   반례: `available_at=T−1s`, `written_at=visible_at=HWM=T+0.5ms`가 결정 T의 `_assert_runtime_visible()`을 통과합니다. 재현했습니다.  
   수정: 실제 `written_at`·`visible_at`의 미래 여부는 엄격히 검사하십시오. 논리적 tick 순번을 물리적 가시성 허용폭으로 처리하면 안 됩니다.

5. **S0 · accepted-by-you — U7은 캠페인이 아니라 포지션을 표본으로 셉니다.**  
   근거: [shadow_analytics.py:1094](C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:1094)는 복기 한 행당 `build_episode()`를 호출하며 캠페인 합산이 없습니다.  
   반례: 승리 C `+100/100`, 패배 두 캠페인 각각 `−10/10`. C만 100개 부모로 분할하면 현금합계 80은 같지만 **평균R −0.333→+0.961, 승률 33.3→98.0%**입니다. 재현했습니다.  
   수정: 캠페인별 현금·위험을 먼저 합산하고 그 결과를 10개 축과 창으로 분해하십시오.

6. **S0 · accepted-by-you — U7의 cutoff가 원천 가시성을 보장하지 않습니다.**  
   근거: [shadow_analytics.py:1023](C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:1023)은 체결 `visible_at`을 검사하지 않습니다. 복기·레이어는 미봉인 NULL도 허용하고, [현금관측 조회](C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:1054)에는 상한이 없습니다.  
   반례: `available_at=T−1s`, `visible_at=T+1s`인 +10 체결이 **7d·30d·all에 포함**됩니다. T+1일 현금관측도 T의 coverage에 포함됩니다. 재현했습니다.  
   수정: 각 원천과 경제값 revision의 가시시각을 적용하고, 미봉인 행 및 cutoff 이후 행을 제외하십시오.

7. **S0 · accepted-by-you — 철회된 capture가 계속 측정 표본입니다.**  
   근거: [shadow_analytics.py:1008](C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:1008)은 원본 복기만 읽고 supplement를 무시합니다. 기존 [read_reviews_with_cash_capture](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/exit_review.py:155)는 이를 병합합니다.  
   반례: 원본 `cash_capture.v2`, ratio `.6`; 이후 가시적인 supplement가 `cash_path_gap`, ratio NULL로 철회해도 U7은 `.6`과 `n_with_capture=1`을 유지합니다. 이 보충 경로는 기존 [회귀 입력](C:/Users/ddolm/orca/crypto/tests/auto_trade/learn/test_cash_capture.py:137)에도 있습니다.  
   수정: 기존 조회 API를 재사용하십시오. **무버전·v1 비율 자체는 현재 U7에서 제외됩니다.**

8. **S1 · accepted-by-you — `campaign_id=None` 생산자를 소비자가 받지 못합니다.**  
   근거: [opportunity_gate.py:1156](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/opportunity_gate.py:1156)의 입력 생성은 [필수 문자열 검증](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py:1199)에 걸립니다. [관리 경로](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:1847)는 캠페인 ID를 정렬합니다.  
   반례: 레거시 부모 하나면 `ValueError: campaign_id must be non-empty text`; 정상 캠페인과 혼합하면 `str/NoneType` 정렬 오류입니다. 감소 목표 `.4→.16`도 [거절](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/exposure_targets.py:718)됩니다. 모두 재현했습니다.  
   수정: 레거시 보유·잔량을 보존하는 공통 계약을 발행·관리·청구까지 연결하십시오. 현재는 **None끼리 병합하거나 신규 target을 만들기 전에 실패**합니다. 문자열 검증만 풀면 정렬·캠페인 집계·청구 검증 문제가 남습니다.

9. **S1 · accepted-by-you — 레거시 ADD 잔량을 버립니다.**  
   근거: [exposure_targets.py:652](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/exposure_targets.py:652)는 예약을 `represented`로 표시하고 잔량 합산을 건너뜁니다.  
   반례: 보유 1, ADD 요청 `.5`, 기체결 `.1`이면 pending `.4`가 **0**으로 반환됩니다. 가격 100에서 노출 **140→100**으로 축소됩니다. 재현했습니다.  
   수정: 캠페인 귀속과 별개로 실제 부모의 `requested−filled` 잔량을 포함하십시오.

10. **S1 · accepted-by-you — committed v1 저장소의 v2 이행 경로가 없습니다.**  
    근거: [calibration.py:738](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:738), [bootstrap.py:1370](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/bootstrap.py:1370).  
    반례: v1 digest와 monotonicity proof 한 행이면 **`calibration code digest mismatch`**로 부팅 생성자가 실패합니다. 재현했습니다.  
    수정: v1 증거를 보존하면서 v2 저장·재검증으로 이행하십시오. **구증거 재결속 거부는 올바른 보호**이며, 그 검사를 완화하는 수정은 부적절합니다. 운영 DB의 해당 조건 충족 여부는 미확인입니다.

11. **S1 · accepted-by-you — 실제 scan이 매번 U6 원장을 초기화합니다.**  
    근거: [materializer.py:168](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/materializer.py:168)은 기존 ID로 새 객체를 만들고, [scan.py:1440](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:1440)이 이를 updater에 전달합니다.  
    반례: 같은 의견·같은 봉을 45초 뒤 처리하면 감쇠값 **0.444549 대신 0.454554**, dwell은 **1**, 원장 시각도 다시 찍힙니다. 정상적으로 유지한 경로는 top을 확정합니다. 재현했습니다.  
    수정: 동일 episode의 ledger·status·dwell·종결 상태를 보존하고 membership 변경만 적용하십시오.

12. **S1 · accepted-by-you — `/api/self_improvement` GET이 저장 계약을 변경할 수 있습니다.**  
    근거: [desk_data.py:9014](C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:9014) → [graduation_queue:7515](C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:7515)가 쓰기 가능한 저장소 생성자를 호출합니다.  
    반례: 학습 DB가 존재하고 calibration이 v1·증명 0행이면 페이지 조회가 스키마 설치와 v2 metadata 재결속을 유발합니다.  
    수정: 생성자 없이 조회 전용 연결로 저장된 계약과 제안을 읽으십시오. 보드 자체에서 금지된 평가모형 자동변경 호출은 지정 범위에서 발견하지 못했습니다.

13. **S1 · accepted-by-you — 미확인 청산 손익을 본전으로 만듭니다.**  
    근거: [shadow_analytics.py:210](C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:210)의 `None → 0.0`.  
    반례: `protect`, `net_pnl=None` 한 건이 **현금손익 0·측정 1·본전 1**로 집계됩니다. 재현했습니다.  
    수정: ENTRY의 비실현 NULL과 청산 경제값 결측을 구분하고, 청산 결측은 합계·승률에 전파하십시오.

14. **S1 · accepted-by-you — 드리프트의 ≥20 검사는 지표 유효 표본 수가 아닙니다.**  
    근거: [shadow_analytics.py:655](C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:655), [최근 표본 표기](C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:716).  
    반례: 최근 두 창마다 20행 중 `net_r` 하나만 유효해도 `recent_episodes=20`으로 drift를 냅니다. 메모리 입력에서 `z=−4056.6309`였습니다.  
    수정: 지표별 유효 관측과 유효 bootstrap draw 수를 검사하고 부족하면 `insufficient_sample`로 처리하십시오.

15. **S1 · accepted-by-you — 펀딩 수취 증가를 비용 악화로 분류합니다.**  
    근거: [shadow_analytics.py:558](C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:558)은 펀딩에 절댓값을 적용합니다.  
    반례: 위험 100, 지급 `−10…−14` → 수취 `+40…+44`가 비용비중 `.12→.42`, **악화/drift**로 나옵니다. 재현했습니다.  
    수정: 순펀딩 부호를 보존하거나 지급비용과 수취수익을 분리하십시오.

16. **S2 · accepted-by-you — 64개 퇴출이 중복방지 기억까지 삭제합니다.**  
    근거: [weights.py:325](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/weights.py:325), [weights.py:379](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/weights.py:379).  
    반례: 유효한 4h cluster 65개를 넣으면 퇴출된 `c00`이 재가산됩니다. 동일 90초에서 중간 poll 유무에 따라 **0.678525 ≠ 0.678773**입니다. 경계 probe 재현이며 현재 생산 경로 도달성은 미확인입니다.  
    수정: 점수 원장의 보존 한도와 중복방지 기억을 분리하십시오.

17. **S2 · accepted-by-you — U6의 상태·표시 소비자가 구 필드에 남습니다.**  
    근거: [scan.py:1204](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:1204)는 장애 중 TTL 만료에서 `state/weight`만 바꾸며, [shell.html:4769](C:/Users/ddolm/orca/crypto/scripts/ops/desk/shell.html:4769)는 계속 `weight`를 표시합니다.  
    반례: TTL 후 `state=expired`, `status=active`, `closed_at=None`, top/share 잔존. `weight=.25`, `evidence_share=.5`도 화면은 **25%**입니다.  
    수정: 장애·정상 경로에 동일한 종료 reducer를 적용하고 표시 필드를 U6 계약으로 연결하십시오.

18. **S2 · uncertain — TF 간 동일 원천 중복을 현재 키만으로 방지하지 못합니다.**  
    근거: [weights.py:302](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/weights.py:302)의 키는 `(cluster, window_revision)`입니다.  
    반례 후보: 같은 원천을 `15m@T`, `1h@T`로 전달하면 별도 기여입니다. **실제 생산자가 동일 원천을 이렇게 중복 전달하는지는 미확인**입니다.  
    수정: TF별 독립 증거인지 계약을 확정하고, 동일 원천이면 공통 사건 계보로 중복 제거하십시오.

나머지 질문에 대한 판정입니다.

- `evidence_share`는 active-only가 아니라 [비종결 전체](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/weights.py:418) 기준입니다. watching·candidate도 포함됩니다. Desk에는 “확률 아님” 표기가 있습니다.
- 정상 terminal 상태가 같은 ID로 부활하는 경로는 확정하지 못했습니다. 상태 불일치는 17번입니다.
- digest의 `log_score` 제외 자체는 재시작 손실 원인이 아닙니다. ledger가 저장되며 updater 재계산은 연속 실행과 일치했습니다. 실제 초기화 문제는 11번입니다.
- SHORT 수취 펀딩 부호는 맞습니다. `q=1,E=100,C=+2`이면 [BE=`102/(1+f)`](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/manage/payoff.py:980)입니다.
- 2σ는 코드상 **이상 후보**입니다. heavy-tail 오탐률·안정성은 미검증입니다. rank/Bayesian으로 이름만 바꾸기보다 14번 수정 후 오탐률을 검증해야 합니다.
- 지정 차트 경로의 클라이언트 계산값이 엔진으로 역주입되는 경로는 발견하지 못했습니다. [`protect.net_r`](C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:3436)는 원장 부호와 0을 그대로 전달합니다.
- management의 `now=max(now,actual)` 자체에서 별도 미래 지식 사용 반례는 확정하지 못했습니다. 확정된 시계 결함은 4번입니다.

**Verify first — 추가 검증 10개**

1. effect의 available/written/visible을 각각 T±0.5ms로 조합해 미래 봉인 거부를 검사하십시오.
2. 캠페인 관계를 T2에 보충한 뒤 T1 통계·digest가 그대로인지 검사하십시오.
3. 캠페인 테이블 부재·부모 2/100분할·일부 부모 미종결을 U2와 U7에 함께 주입하십시오.
4. LONG/SHORT `ENTRY→REDUCE→ADD→재청산`의 평단·mark MFE/MAE를 손계산과 대사하십시오.
5. U7 모든 원천의 NULL 봉인·미래 가시성·경제값 개정을 7d/30d/all에서 검사하십시오.
6. v2 capture `.6→NULL` supplement와 legacy 비율의 cutoff별 `n_with_capture`를 검사하십시오.
7. 레거시/정상 혼합 부모와 pre-ledger ADD를 capture→publish→claim→관리까지 검증하십시오.
8. U6 실제 build→update 경로에서 반복 poll·64개 퇴출·장애 TTL·재시작을 연속 실행과 비교하십시오.
9. v1 proof 0/1행의 업그레이드 결과와 self-improvement GET 전후 DB 무변경을 검사하십시오.
10. 드리프트에 지표별 결측·heavy-tail·상수 baseline·펀딩 부호 전환을 넣어 표본 수와 오탐률을 검증하십시오.

실행한 검증: 메모리 반례, payoff 파일 테스트 성공, U6 순수 테스트 30 passed, Desk 차트 하니스 59/59. 전체 회귀·운영 DB 재현은 미실행입니다.

| 변경 | 판정 |
|---|---|
| U2 측정 계약 | **fix-then-apply** |
| U7 shadow analytics | **fix-then-apply** |
| 레거시·시계 핫픽스 | **fix-then-apply** |
| U6 scenario weights | **fix-then-apply** |
| Desk 차트 | **apply-now** — 지정 범위 추가 S0/S1 미확인 |