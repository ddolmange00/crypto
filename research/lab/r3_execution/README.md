# R3 execution-realism LAB (독립 workspace)

- SSOT: 루트 `STRATEGY.md`는 건드리지 않는다. LAB 신호 입력은 호출자가 준 값 그대로만 쓴다.
- 금지: `00_auto_trade/**`·기존 tests/config/manifest 수정 금지, 주문·서명·계정 capability 0, 네트워크 0.
- 범위: 이 폴더(`research/lab/r3_execution/`) 안에서만 생성/수정.
- 전략 신호 수정 0: gross alpha는 프로파일과 무관하게 mid-to-mid로만 계산한다.

## 실행

```bash
.venv-win/Scripts/python.exe -m pytest -o addopts= -q research/lab/r3_execution/tests --basetemp=C:/pt/r3exec
```
