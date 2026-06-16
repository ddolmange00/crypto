# CHARTER — CRYPTO_PROJECT

> 코인선물 자동매매 봇. 미국 지수 관계성 + 이벤트 기반 롱·숏 방향성 매매.
> 자율 루프가 "무엇을 위해 일하나"의 SSOT. 엔진은 건드리지 않고 이 파일만 프로젝트별.

## 목표 (통합 뇌 — 둘 다)
- **[revenue]** testnet/paper 환경에서 수익 구조 개선: 진입품질·청산(TP/SL)·사이징·학습루프 정교화.
  목표 지표: PF ≥ 1.2 + 양수 누적 P&L (paper-clean 기준).
- **[code-quality]** 버그 수정·리팩터·테스트 보강·기술부채 해소로 시스템 자체 품질 향상.
- **[architecture]** 대표님 예시를 좁은 기능으로 축소하지 않고, `Observe -> Scenario -> Thesis -> Order -> Manage`
  큰 틀에 흡수한다. 전략은 주문 코드가 아니라 Thesis 참고 의견을 생산하는 모듈로만 붙인다.

## 범위
- 다룰 영역: `engine/`, `config/`, `scripts/`, `utils/`, `viz/`, `bot.py`, `main.py`, `tests/`, `pipeline/`
- 다루지 않을 영역: 주식봇(STOCKBOT) 파일 — 주인님 명시 요청 시에만.

## impact 우선순위 (CRYPTO 기준)
```
safety-fix(실거래누수·정책·kill·lookahead) > revenue(수익구조) > code-quality > docs
```

## ⛔ 절대 금지 (승인으로도 불가 — CLAUDE.md §2 정책 불가침)
- **Binance 메인넷 실거래 발주**(실계좌·주인님 자금 주문) / 실계좌 주문 연결 코드 추가. 제안조차 금지.
  - 단 **mainnet 공개 마켓데이터 읽기**(무인증 GET klines/funding/OI/LSR 등)는 허용 — 금지선은 "실계좌 주문"뿐. 경계 기준 = CLAUDE.md §2 정책1 (주인님 판정 2026-06-08).
- 킬스위치 `should_block_entry()`/`should_block_exit()` 우회.
- 승인된 심볼(`config/settings.py` symbols, 기본 BTCUSDT/ETHUSDT) 외 거래.

## ⛔⛔ default-OFF 금지 (주인님 격노 2026-06-07 — 절대 규칙)
**검증해서 구현한 엔진/알고리즘/시그널을 default OFF로 박지 마라. 씨발 OFF 금지.**
- 이 프로젝트는 **paper/testnet 전용 = 지킬 시드도 자본위험도 없다.** "안전" 핑계로 OFF = 헛소리.
- 신규 엔진·알고리즘·전략은 **구현+검증(테스트 통과/Codex S0-S1=0) 되는 즉시 default ON** → 봇에 싹 넣어 돌리고 **데이터를 쌓아 결과로 판단**한다. OFF로 박으면 데이터가 영영 안 쌓이고 검증 자체가 불가능해진다.
- **OFF가 정당한 유일한 경우** = *다른 결과의 측정에 간섭하는 요소*를 효과분리(A/B on/off 비교)할 때뿐. 개별 엔진/알고리즘 설계를 "candidate니까 / 미승격이니까" OFF 박는 건 **금지**.
- "백테 승격 전까지 OFF"(구 candidate lifecycle) **폐기**. 저TF는 백테가 무효(스윙 전용) → paper 관측이 검증. ON으로 켜서 관측이 곧 승격 근거.
- 위반(검증된 알고리즘 OFF 박기) = 주인님 격노 사유. 절대 하지 마라.

## ⛔ 방식-레벨 토글 / 예시 전용 구현 금지

- 대표님이 든 예시는 기본적으로 **의도 설명용 샘플**이다. 명시적으로 "이 예시만 구현"이라고 하지 않은 한,
  구현 목표는 예시 하나가 아니라 그 예시를 포함하는 상위 구조다.
- 매매 방식은 env 토글로 껐다 켜지 않는다. 방식은 `Observe -> Scenario -> Thesis -> Order -> Manage` 로 고정한다.
- 전략 on/off 는 "해당 전략의 의견을 Thesis 생성에 참고할지"만 의미한다. 전략은 broker/executor/risk 를 직접 호출하지 않는다.
- 예시 전용 파일, 예시 전용 분기, 예시 전용 env, 예시 전용 order path 를 추가해 완료 처리하지 않는다.
- rollback flag 는 효과분리·진단·복구용이지, 큰 틀에 흡수하지 못한 기능을 방치하는 면허가 아니다.

## ⚠️ 도메인 승인 필요 (engine APPROVAL.md에 더해)
- Binance/뉴스/yfinance 등 외부 API 연동·키·엔드포인트 변경 → **주인님 승인**.
- `.env*` 시크릿 변경, 보안/인증 코드 → **주인님 승인**.
- learning_loop 구조 변경 → Codex + Quant 둘 다 감사(학습 오염=전 엔진 오염).

## 도메인 검증 주의사항 (CHECKS에서 강제)
- 퀀트 계산: division by zero / NaN / None 비교 / **lookahead bias** 확인 필수.
- 논리 검증: long에서 `stop_loss < entry`, `tp1 > entry`, `rr_ratio > 0`.
- 백테 파라미터는 봇 로직 일치 + (분/스캘프는) 테스트넷 관측 전 보류.
- 성과 venue 분리: 헤드라인 성과는 paper-clean. 테스트넷 net-R은 가짜 SL로 무효 가능.
