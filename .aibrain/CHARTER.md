# CHARTER — CRYPTO_PROJECT

> 코인선물 자동매매 봇. 미국 지수 관계성 + 이벤트 기반 롱·숏 방향성 매매.
> 자율 루프가 "무엇을 위해 일하나"의 SSOT. 엔진은 건드리지 않고 이 파일만 프로젝트별.

## 목표 (통합 뇌 — 둘 다)
- **[revenue]** testnet/paper 환경에서 수익 구조 개선: 진입품질·청산(TP/SL)·사이징·학습루프 정교화.
  목표 지표: PF ≥ 1.2 + 양수 누적 P&L (paper-clean 기준).
- **[code-quality]** 버그 수정·리팩터·테스트 보강·기술부채 해소로 시스템 자체 품질 향상.

## 범위
- 다룰 영역: `engine/`, `config/`, `scripts/`, `utils/`, `viz/`, `bot.py`, `main.py`, `tests/`, `pipeline/`
- 다루지 않을 영역: 주식봇(STOCKBOT) 파일 — 주인님 명시 요청 시에만.

## impact 우선순위 (CRYPTO 기준)
```
safety-fix(실거래누수·정책·kill·lookahead) > revenue(수익구조) > code-quality > docs
```

## ⛔ 절대 금지 (승인으로도 불가 — CLAUDE.md §2 정책 불가침)
- **Binance 메인넷 실거래 발주** / 실거래 연결 코드 추가. 제안조차 금지.
- 킬스위치 `should_block_entry()`/`should_block_exit()` 우회.
- 승인된 심볼(`config/settings.py` symbols, 기본 BTCUSDT/ETHUSDT) 외 거래.

## ⚠️ 도메인 승인 필요 (engine APPROVAL.md에 더해)
- Binance/뉴스/yfinance 등 외부 API 연동·키·엔드포인트 변경 → **주인님 승인**.
- `.env*` 시크릿 변경, 보안/인증 코드 → **주인님 승인**.
- learning_loop 구조 변경 → Codex + Quant 둘 다 감사(학습 오염=전 엔진 오염).

## 도메인 검증 주의사항 (CHECKS에서 강제)
- 퀀트 계산: division by zero / NaN / None 비교 / **lookahead bias** 확인 필수.
- 논리 검증: long에서 `stop_loss < entry`, `tp1 > entry`, `rr_ratio > 0`.
- 백테 파라미터는 봇 로직 일치 + (분/스캘프는) 테스트넷 관측 전 보류.
- 성과 venue 분리: 헤드라인 성과는 paper-clean. 테스트넷 net-R은 가짜 SL로 무효 가능.
