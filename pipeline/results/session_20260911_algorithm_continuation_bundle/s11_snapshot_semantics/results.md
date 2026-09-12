# S11 대표 snapshot 원문·중복·집계 의미

**해당 자료 계약을 교정해 엔진7991 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일를 확인했습니다.** 전체 계획은 진행 중입니다.
후속 펀딩 판단의 미래 source 표본 S0는 별도 재현·보완 중이며, 이 전체 회귀 통과가 그 결함의 종결 근거는 아닙니다.

## 변경과 실제 반례

생산 코드 변경은 `observe/models.py`와 `observe/sources/binance_ws.py` 두 파일입니다. 기존 collector→ForceOrderRead→cascade→frame→scan→observation store→재시작 cutoff 경로를 확장했습니다. 테스트 네 파일과 합쳐 직전7926 소스 대비 정확히6파일입니다. [정규화 diff](source_delta.patch).

- 중복2.6M 원문이5.2M으로 저장되고 cascade 문턱을 넘던 반례를 교정했습니다. 전체 JSON 내용의 정확한 canonical identity로 중복을 묶고 최초 raw/수신시각, 마지막 수신시각과 중복 횟수를 보존합니다. 숫자26/26.0/26.00은 같으며 실제 값의 float ULP 이하 차이는 유지합니다.
- SELL/BUY 각45M을 먼저 받은 순서로45/5M 또는5/45M이 되던 집계를 정확한 Decimal 원합계 후 단일50M 비례 투영으로 교정했습니다. 기존5M 판정 문턱은 그대로입니다.
- `e/E/T/s/S/l/ap`를 검증하고 음수×음수·boolean·영 필드 fallback을 제거했습니다. raw의 `q/z/p`를 임의 체결량/체결가로 대신 쓰지 않습니다. 잘못된 입력은 진단과 불가용 상태로 전달합니다.
- 새 witness는 `force_order_closed_minute_v4`입니다. v3 직렬화 키와 과거 evidence ID는 보존합니다. 실제 저장/재개방·동일 watermark 물리 cutoff·부팅/scan/복구를 검증했습니다.
- 독립 검수에서 발견한 lowercase/공백 symbol과 범위 밖 T의 read 예외 두 건은 원 실패 보존→교정→최종 독립 재현으로 종결했습니다. 같은 분의 오염은 불가용이며 다음 정상 분에서 회복합니다.

`l*ap`는 마지막 체결 수량×주문 평균가의 **관측용 추정치**입니다. 정확한 개별 체결대금·전수 청산액 하한·주문별 누적 차액으로 해석하지 않습니다. 공개 source의1000ms 대표 snapshot 한계를 유지합니다. [공식 계약](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market#all-market-liquidation-order-streams), 보존 원문 `official_market_jina_20260911.txt`.

## 실행한 검증

| 실제 실행 | 결과 | 범위 |
|---|---|---|
| `run_checks.py full_engine tests/auto_trade` | **7991 passed / 1 skipped**, 실패·오류0 | [원 출력](full_engine/pytest.log) · [JUnit](full_engine/junit.xml) · [검증](full_engine/verification.json) |
| `run_checks.py consumers` + 기존6소비자파일 | **347 passed**, 실패·오류·skip0 | [실제 argv](consumers/started.json) · [검증](consumers/verification.json) |
| 작성자 `author_green_canonical_final` | 129 passed | 동일한 최종663파일, 관측/캡처 |
| `lead_integration_initial` | 6 passed | 당시 소스의 실제 저장/부팅 경계. 최종 전체 회귀에 재포함 |
| 최종 독립 `qa_v4_final_probe.py` | 6그룹 통과, exit0 | 최종 source ZIP 임시 사본, raw·시계·정밀 숫자·변조·회복 |

두 최종 회귀와 작성자129실행의 파일별 소스 해시는 일치합니다. 엔진 774.172초, 소비자 31.313초입니다. skip은 Windows symlink 권한 부족의 `test_process_lease_rejects_symlink_lock_path`이며 통과로 세지 않습니다.
전체 ZIP SHA256 `52e4b64f893b010db0538719764497141fa0861e2b4c9a9793438dd39ed55616`, 소비자 ZIP `1663c86eac8ef2e0e8d62304640bca972f0ad0c63c8a5028647e32c8c9b9146a`. ZIP 바이트 해시와 파일 내용 동일성은 구별합니다. 회귀·표적·probe 건수는 합산하지 않습니다.

기반7926 ZIP에서 legacy 고정 identity1pass, 중복 bootstrap2fail/quiet2pass, raw store1fail을 실제로 실행했습니다. 실패값은5.2M≠2.6M입니다. author의 malformed read2fail과 canonical numeric1fail도 보존했습니다. `author_projection_boundary_red`는 예상 문제가 **재현되지 않아2pass**였으며 이름을 실패 증거로 해석하지 않습니다.

## 작성·반증 검수와 처분

Sartre가 model/collector와 observe tests, lead가 저장/실제 부팅·회귀/증거 통합을 작성했습니다. Einstein은 [최초 반례](qa_results.md), [초기 v4 경계](qa_v4_results.md), [최종 재검증](qa_v4_final_results.md)을 맡았습니다. Euclid는 [설계 반증](quant_contract_refute_20260911.md)과 [고정 모델 산술](quant_v4_review_20260911.md)을 맡았습니다. Native는 동일 Astra 계열의 맥락 독립 검수이며 Sol/Terra/Luna 호출로 기록하지 않습니다.

산술 검수는 작성 중 고정한 모델 SHA f14785ae…의 범위입니다. Fraction 원합계·874 projection·24순열·ambient Decimal·v3 identity를 검증했습니다. 후속 canonical 수정까지 그 검수가 포함한다고 주장하지 않습니다. 극소량1e-600은 float0으로 투영되지만 실제 classifier는5M floor에서 abstain하며, 거래 방향 오류로 채택하지 않았습니다. 원합계는 보존됩니다.

로컬 DeepSeek 검수는258.109초·5406토큰·정상 stop으로 실제 완료했습니다. 입력은 고정한 strict JSON/typed snapshot/validator 발췌이며 최종 전체 소스 승인은 아닙니다. invalid 합산·symbol 중복·자체 포지션 관리 주장은 코드/범위와 맞지 않아 기각했고 구체 입력 없는 Decimal 우려는 uncertain입니다. [원 입력·출력과 처분](indie_snapshot_validation/disposition.md).

## 범위와 다음 작업

raw 보존 한도는30분 버킷×128개/분×16,384 **Unicode 문자/원문**입니다. byte 한도가 아니며 원문 용량 초과/누락은 minute을 불가용으로 처리합니다. 중복 후 과거 cutoff read는 mutable bucket을 불가용으로 두고, 이미 저장한 과거 개정은 그대로 보존합니다. 과거의 모든 수신 상태를 재구성하는 기능은 아닙니다.

후속 [펀딩 원 재현](../s11_funding_causality/initial_probe.json)은 default min-n20의 실제 TEMP store→reader→factor에서 source 시각+0.5초 표본이 rank0.05→1.0·funding_crowding not_fired→fired로 이어짐을 보였습니다. capture 오차 허용을 판단에도 적용한 별도 S0입니다. source cutoff를 집계 전에 적용하는 보완과 실행 중 S12 입력의 도달성 조사가 진행 중입니다. 주문 실행·현금 손실을 이 probe가 증명한 것은 아닙니다.

S12 고정7일 A/B는 이전7926 소스/입력을 동결해 계속 실행 중이며 이 청산 수정본을 이식하지 않았습니다. 경제 결과·S11 패밀리/펀딩 표본 의미·FVG·S06/S10·S13~S18은 열린 상태입니다. 사용 절차는 investigate, agent-reach 공식 문서 확인, safe-probe TEMP 격리, root-cause-trace입니다. 운영 봇/collector 시작·재시작, env·설치·자격증명·외부 발행·주문/서명 경로 변경은 없습니다.

[최종 봉인](final_verification.json) · [문서 ZIP](verified_docs.zip) · [전체 파일별 증거 해시](artifact_index_final.json). 후속 작업으로 바뀌는 live 문서는 이 ZIP의 당시 내용과 구별합니다.
