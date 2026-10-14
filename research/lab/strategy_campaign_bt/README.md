# Strategy Campaign Backtest Lab (독립 Lab)

- SSOT: 루트 `STRATEGY.md` (매매 논리 정본). Lab은 정본의 목표 계약을 구현.
- 금지: `00_auto_trade/**`, 기존 tests/config/manifest 수정 금지, runtime 동작 변경 금지.
- 범위: 이 폴더(`research/lab/strategy_campaign_bt/`) 안에서만 생성/수정.
- production은 READ-ONLY import 또는 adapter(`adapters/c_e1.py`)로만 사용.
  production 계약(`1R 자동 BE`, `R 도달 기반 pyramid`, `산술 rung`)은 baseline/comparator로만 사용하고
  STRATEGY.md 목표 정책처럼 가져오지 않는다.
- PB01 first: PB01만 완전히 구현. PB02~PB05는 계약 스텁.

## 실행

```bash
.venv-win/Scripts/python.exe research/lab/strategy_campaign_bt/run.py --help
.venv-win/Scripts/python.exe research/lab/strategy_campaign_bt/run.py --bars 2000 --seed 7
.venv-win/Scripts/python.exe -m pytest -o addopts= -q research/lab/strategy_campaign_bt/tests --basetemp=C:/pt/lab
```
