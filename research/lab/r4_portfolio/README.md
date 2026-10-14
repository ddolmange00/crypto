# R4 Portfolio Research Lab (독립 LAB)

- 역할: 개별 alpha 생성·튜닝 금지. PASS/WEAK 후보의 **trade stream만** 입력받아
  shared-capital 환경의 동시 포지션·노출 충돌·자산 집중·알파 상관·꼬리 의존을 분석한다.
- SSOT: 루트 `STRATEGY.md`(매매 논리 정본). 본 LAB은 정본의 포트폴리오 계약만 연구한다.
- 금지: `00_auto_trade/**`, `tests/**`, `config/**` 수정 금지. 런타임 동작 변경 금지.
- 범위: 이 폴더(`research/lab/r4_portfolio/`) 안에서만 생성/수정.
- 분리: 타 LAB(`research/lab/strategy_campaign_bt/` 등) 내부 모듈을 import하지 않는다.
  입력은 **직렬화된 trade stream JSON/CSV**(파일 경계) 로만 받는다. production import 0.
- 과적합 방지: 단순 baseline(B0)부터 시작. 모든 allocation rule은 `registry.py`에
  사전등록(사유·파라미터·적용 스플릿 동결) 후에만 평가. 과거 수익률 보고 규칙 추가 금지.

## 입력 계약 (trade stream)

```json
[
  {"alpha_id": "A1", "asset": "BTCUSDT", "side": "LONG",
   "entry_bar": 10, "exit_bar": 20, "pnl_net": 15.5}
]
```

- 필수: `alpha_id, asset, side(LONG|SHORT), entry_bar(int), exit_bar(int), pnl_net(float)`.
- 선택: `notional, entry_price, exit_price, reason`.
- 규칙: `exit_bar > entry_bar`, 같은 `(alpha_id, asset, entry_bar, side)` 중복 금지.
- `pnl_net`은 수수료·펀딩 반영 후 실현 손익(quote). 미실현 MTM은 계산하지 않는다(선언).

## Baseline

- B0 (ACTIVE): 공유 현금 + 동시 오픈 수 cap(`max_open_positions=6`) +
  동일 자산 반대방향 충돌 시 skip. 진입 순서 결정적(`alpha_id, asset, entry_bar` 정렬).
- B1/B2 (REGISTERED, 미평가): `registry.py` 참조. 결과 보고 규칙을 바꾸지 않는다.

## 실행

```bash
.venv-win/Scripts/python.exe research/lab/r4_portfolio/run.py --trades research/lab/r4_portfolio/fixtures/sample_trades.json
.venv-win/Scripts/python.exe -m pytest -o addopts= -q research/lab/r4_portfolio/tests --basetemp=C:/pt/r4p
```

## 증거 등급

- fixture·합성 입력 = `SYNTH_TEST` (단위·결정성 검증용).
- 실 trade stream 입력 = `REAL_RESEARCH` (스크리닝, holdout 1회 원칙은 alpha LAB 소유).
- 본 LAB은 수익 주장·승격 판정을 생산하지 않는다. 분석 리포트만 생산한다.
