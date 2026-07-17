# Stage 2 slice 10 — R4 tier sizing (2026-07-17)

## 결과

- R4-a~R4-e와 R4′ 구현 완료: `edge_risk_slope`를 research-grounded `style_base_r × tier_mult[style][band]`로 교체했다.
- 기본값: scalp base R 0.5%, C/B/A 0.6/1.0/1.3; day/swing base R 1.0%, C/B/A 0.7/1.0/1.4. C-tier는 항상 양수다.
- 09 최소 생산 계약은 미졸업 셀에도 typed `EdgeEstimate(graduated=False, n_eff=0)`를 반환한다. Full CellKey/CalibrationStore resolve는 E5c 범위로 남겼다.
- 경제 LCB와 edge capacity는 graduated-only다. Bootstrap은 freshness/identity/style/kill/heat/capacity 등 구조 게이트를 우회하지 않는다.
- `EntryIntent.style`과 `edge.style == intent.style`을 강제한다.
- 06 소유 cash `HeatBudget`과 risk-owned provisional sizing을 arbiter에 주입했다. 미등록 cluster는 fail-closed다.
- 동일 심볼 기존 포지션과 활성 reservation을 symbol/venue cap에서 차감한다. VenueBracket multi-tier parity는 R5 잔여다.
- execute/claim, `infra/kill.py`, `weapons/`, `trade/`, `bot_app/`는 이 slice에서 수정하지 않았다. Git commit도 생성하지 않았다.

## TDD 및 근본 보완

1. RED: 신규 계약 테스트 묶음은 `35 failed, 26 passed`로 시작했다.
2. GREEN 구현 뒤 집중 회귀를 통과시켰다.
3. 전체 회귀 중 order/reservation notional이 독립 부동소수점 산술 때문에 약 `2.27e-13` 어긋나는 근본 원인을 확인했다. `quantity_from_risk`가 반환하는 notional을 `quantity × entry_price`로 단일화해 exact binding을 복구했다.
4. 적대검수에서 venue bracket 누적 exposure, 100% heat cap의 fraction/cash 단위 충돌, arbitrary provisional cash seam을 발견해 각각 누적 차감, `<1` fail-closed, 06 risk-owned candidate factory로 봉합했다.

## 검수 판정

- accepted/fixed: venue 누적 cap, heat fraction 단위, risk-owned provisional sizing, exact notional binding, strict EdgeEstimate fixtures.
- rejected after code recheck: unknown stop/cluster fail-open, bootstrap의 safety gate 우회, C-tier entry skip. 현재 구현은 모두 fail-closed/positive-entry 계약을 만족한다.
- residual by scope: CellKey/full CalibrationStore(E5c), liquidation multi-tier parity(R5), production arbiter composition(Stage 3), bootstrap telemetry 후속 slice.
- 두 개의 서로 다른 read-only lens에서 현재 diff의 accepted S0-S2 correctness finding은 없었다. `/deep-review`는 `API Error: Unable to connect to API (ENOTFOUND)`, local `/indie-review`는 Ollama endpoint 접근 불가로 실행되지 않았다. 외부 fallback은 사용하지 않았다.

## 최종 검증 — exact commands and outputs

```text
$ PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
/Users/ljm/Library/Python/3.9/lib/python/site-packages/urllib3/__init__.py:35: NotOpenSSLWarning: urllib3 v2 only supports OpenSSL 1.1.1+, currently the 'ssl' module is compiled with 'LibreSSL 2.8.3'. See: https://github.com/urllib3/urllib3/issues/3020
  warnings.warn(
........................................................................ [ 13%]
........................................................................ [ 26%]
........................................................................ [ 39%]
........................................................................ [ 52%]
........................................................................ [ 65%]
........................................................................ [ 78%]
........................................................................ [ 91%]
..............................................                           [100%]
```

Exit code: `0`.

```text
$ PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
```

Output: empty. Exit code: `0`.

```text
$ python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
safety invariant check: PASS
```

Exit code: `0`.

Additional scoped `git diff --check`: empty output, exit code `0`.
