# Session 2026-09-16 — LAB R6 re-audit: infra FIX F1/F2/F3 (read-only)

> 역할: R6 재감사. 구현 수정 없음, 전략/파라미터 수정 없음, HOLDOUT/OOS 접근 없음,
> production 변경 없음, golden 자동 재생성 없음. 브랜치 `feature/lab-r6-validation`,
> tracked 변경 0, 커밋 없음(대표님 OK 대기). 프로브는 `C:/pt/r6audit/`에만 작성.

## 1. 최종 판정

| 대상 | 판정 | 한 줄 |
|---|---|---|
| F1 chronology (signal-close → next-open, 신호봉 H/L 차단) | **PASS** | 독립 5건 전부 통과 + ATR 기준 분리 실측 |
| F2 normalized pooled evidence (scale 불변) | **PASS** | ×1000 스케일에서 0.01/0.01 정확 일치 |
| F2-B scale 미등록 silent default | **LATENT** | `scales.get(a,1.0)` — 호출자는 전 자산 전달하나 API가 미보장 |
| F3 sparse rho INCONCLUSIVE | **BLOCKER** | joint=0/each≥10/union≥20 → PASS (n_joint 계산만 되고 미사용) |
| Phase-1 verdict `INVALIDATED_BY_INFRA_ERRATUM` 보존 | **PASS** | ledger 2종 바이트 보존, HOLDOUT 파일 부재 유지 |
| golden parity failure (4 problems) | 예상·정상 (F1 제거의 직접 증거) | 재생성 안 함. F1 PASS 근거로 v2 재생성만 권고(구 golden/provenance 보존 조건) |
| `safety_invariant_check` 120s timeout | **infrastructure/runtime issue** (correctness failure 아님) | 5파일 스캔 0.24s PASS; 기본 env-lint가 vendored 11k+ .py 전수 판독 |

## 2. F1 PASS — 근거

구현: `execution/fills.py:18-24` (`earliest_executable_pos=p+1`) +
`experiments/baseline.py:124-137` (신호 `i-1` → `bars[i].open`+slip 체결, ATR은 신호봉) +
`i<entry_time` tripwire(`:179-180`) + MFE/MAE 창 `entry_time` 기점(`:221-222`).
portfolio 동일(`experiments/portfolio.py:119-163`). 기존 7건과 독립인 adversarial 5건:

- A1 SHORT mirror (기존은 LONG만): 신호봉 high 110 spike → SHORT는 entry=71, 미청산 유지, same-bar 없음.
- A2 ATR 기준 분리: ATR(p)=11.6429 vs ATR(e)=1.0000 구성에서 stop=fill−2·ATR(p) 정확 일치
  (`stop=76.7343`, e-기준이면 98.0200). 리스크 기준이 신호봉에 고정됨을 실측.
- A3 gap open +5%: fill=105.0210 = executable open+slip, 신호 종가(100) 미사용.
- A4 E2 build (close-fill 유지 경로): BUILD entry=82, 같은 봉 저점 90에도 당일 해소 없음
  (loop 순서상 해소가 다음 봉부터 — 세션 §7.3 개시와 일치). INITIAL의 82 STOP 청산은 진입 후
  구간이라 정당.
- 코드 assert (`baseline.py:134`, `portfolio.py:135`) + 양 엔진 tripwire 상시.

승인-spec 일치 판정: STRATEGY.md §2 (`미래 관측값은 X_t에 들어오지 않는다`)·OBS-01
(`available_at ≤ t`: close p 확정 → open p+1 집행)에 부합. erratum 승인 범위(§0)와 일치.
유일한 충돌 후보인 zoo prereg §7 "15m CLOSE fills"는 (i) SUBMITTED·미발효라 승인 spec이 아니고,
(ii) 1m carving 없는 15m-bar granularity 의미로 읽히며, F1은 그 granularity 안에 있다.
단 승인 전 §7에 next-open 집행 명시 1줄 보완이 필요하다는 LATENT(process) 의견을 남긴다
(현 문면대로면 구 chronology로 오독 가능).
C-E1 freeze 무결: `adapters/`·`playbooks/`에 erratum 마커 0, `CE1FrozenParams`
c-e1-frozen-v1/50/10/5.0·fee 5/slip 2/funding 0 불변, FLAGS 불변.

## 3. F2 PASS (+ LATENT 1) — 근거

- F2-A 스케일 불변: 동일 1% 무브를 75000 vs 75 명목에서
  `pooled_evidence_normalized` → contrib 0.01/0.01, pooled 0.02 정확 일치.
  raw 합산 BIG share 0.9990 → ban necessity 재확인.
-配線: `pipeline.py:90-192` (RAW `_pooled_map` 표시 전용 보존 + `_pooled_map_normalized` gate용),
  `runner.py:189-207,282-308,337-344` (cost gate=normalized 2x, rho 전 자산 PASS 필요,
  INCONCLUSIVE 콤보 제외). `require_no_raw_pool_evidence`는 호출형 ban(항상 raise).
- F2-B LATENT: `pooled_evidence_normalized({"BIG":750,"GHOST":5},{"BIG":75000})` →
  GHOST가 scale 1.0으로 raw 가중 통과, 에러 없음. 현 호출자(pipeline/runner)는 전 자산
  scale을 전달하므로 미발동. API 차원 `KeyError` 또는 문서화를 권고(수정하지 않음).

## 4. F3 BLOCKER — 근거 (최소 재현)

```python
n = 2317; a = [0.0]*n; b = [0.0]*n
for i in range(0, 15): a[i] = 1.0 + 0.1*i      # support 0..14
for i in range(100, 115): b[i] = -1.0 - 0.1*(i-100)  # support 100..114, disjoint
g = V.correlation_gate(a, b, 0.4)
# 실측: rho=+0.0061, n_a=15, n_b=15, joint=0, union=30 → decision=PASS
```

지시(불충분한 joint observations → 반드시 INCONCLUSIVE)와 정면 충돌한다.
`correlation_gate`(`validate.py:115-147`)는 `n_joint`을 계산만 하고 판정에 사용하지 않으며,
union(`RHO_MIN_UNION=20`)만 본다. joint=0 쌍이 `PASS`를 받아 zoo 콤보 게이트
(`runner.py:343-344`, PASS+|rho|<0.3+양쪽 TEST EV>0)에 진입 가능 — 콤보가 보려는
공유 스트레스 구간의 동시 움직임에 대해 상관값이 아무것도 측정하지 않은 채 통과하는
 folding이다. 경계는 spec대로 동작한다(9/9/u18→INCONCLUSIVE, 10/10/u20→rho 판정,
동일 30건→FAIL 도달 가능 확인). 수정 방향은 `RHO_MIN_JOINT` 추가 또는 union-기준
spec 개정+근거 중 하나 (R6는 구현하지 않음). **verdict-bearing 실행은 BLOCKER 해소 전까지 금지.**

## 5. Erratum 보존 PASS — 근거

- `alpha/ledger.json` (mtime 02:03, fix 이전): `_pooled_map_normalized` 없음,
  후보행 `rho_decision` 없음 → 재실행 없음.
- `alpha/zoo/ledger_zoo.json` (mtime 02:17): verdict Z1 WEAK/Z2 DEAD/Z3 DEAD/Z4 WEAK/Z5 WEAK
  유지, `pair_rho_decision_tv` 없음 → 구 verdict 바이트 보존.
- HOLDOUT `final_manifest.json`/`holdout.lock` 부재 유지. `run_final.py`·`run_alpha.py` 미실행.

## 6. Golden parity — 재생성 없이 실측만

- `test_c1_parity.py::test_c1_golden_parity_holds` 재실행(read-only): 4 problems 재현
  (첫 항목 `trade structure differs at entry 65`, fees/ev/equity drift).
  entry +1 이동(64→65, 132→133) + 구 132→132 same-bar STOP이 133→134으로 해소 — F1 제거의 직접 증거.
- `data/c1_golden.json` mtime 01:59 유지, v2 파일 없음 → 구 golden/provenance 보존.
- 권고(조건부): **F1 PASS를 근거로 golden fixture v2 재생성을 권고**한다. 단 절차는
  (i) C-E1 freeze 절차 + 대표님 승인 하에, (ii) 구 `c1_golden.json`을 별도 경로에 원본 보존하고
  provenance(구 fixture 해시·F1 erratum ref)를 v2 메타에 동봉, (iii) F3 BLOCKER 해소 전까지
  verdict-bearing 실행(run_alpha/runner/조합)은 여전히 금지. 그 전까지 `require_parity`
  진입점 3곳의 결과 생성 거부는 정상 동작이다.

## 7. safety timeout 분류 — infrastructure/runtime issue

- 동일 5파일 `--skip-env-keys` 실행: **0.24s에 `safety invariant check: PASS`**.
- 기본 경로는 `main()`이 `--paths`와 무관하게 항상 `scan_orphan_env_keys`를 수행하고,
  `collect_env_key_usage`(`safety_invariant_check.py:229-245`)가 repo 전체 `rglob("*.py")`를
  전수 판독한다. 제외 목록에 `.venv`/`.venv-win`/worktrees가 없어 실측
  `.venv-win` 7814 + `.venv` 3305 (+76 LAB) 등 11k+ vendored 파일을 매 실행 읽는다 → 120s 초과.
- invariant 로직 자체의 correctness failure가 아니다(놓친 finding 없음, 5파일 PASS로 확인).
  권고: venv/build/worktree 제외 추가 또는 LAB-전용 실행 문서화(수정하지 않음).

## 8. 실행한 테스트와 결과

- `tests/test_c1_parity.py` — 1 failed(예상된 golden 4 problems, §6) + 1 passed (read-only 관찰).
- `safety_invariant_check.py --paths <5파일> --skip-env-keys` — PASS (0.24s).
- 독립 프로브 `C:/pt/r6audit/a_f1.py` (4건) + `a_f2f3.py` (F2 3건 + F3 3건) — §2~§4 실측값.
- 기존 `test_infra_erratum.py` 7건은 재실행하지 않음(작성자 실행 7 passed를 세션 기록으로 인용,
  R6는 독립 케이스로 교차 확인). 전체 회귀(⑦)는 대표님 OK 단계로 이월.

## 9. 남은 위험·인계

1. F3 BLOCKER 해소 전 verdict-bearing 실행 금지(run_alpha/runner/combo 포함).
2. golden v2는 §6 절차로만 (C-E1 freeze + 승인 + 구본 보존). 자동 재생성 금지 유지.
3. pyramid/build close-fill vs initial next-open 비대칭은 개시된 상태로 PASS이나,
   엄밀 통일을 원하면 후속 승인 필요(세션 §7.3과 동일).
4. RHO guard 임계(10/20)·equal-notional scale(첫 close)은 `# unverified initial` 유지.
5. 외부 검수(§11)는 본 재감사에서 수행하지 않음 — 대표님이 채널 지정 시 브리핑 후 반영.
