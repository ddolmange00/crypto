# S1 — 수익 반납 중 스탑 정체

[원인 산술]

제공된 마지막 원장은 `target_zone_reached / accepted`인 틱이며, 897회 `exhaustion_giveback / floor_no_improvement` 틱 각각의 mark·ATR·후보는 제공되지 않았다. 따라서 이 둘을 같은 틱으로 놓고 라이브 원인을 확정할 수 없다. `charter.py` 헤더의 정의대로 `S=1R`, `kappa=S/출생 ATR`, `phi=C×entry/S`, `floor_r=출생 floor/S`이고, 현재 stop과 entry의 차이 114달러는 초기 R 거리가 아니다. **재구성 가정**으로 기존 코드에 명시된 왕복 비용 `C=0.0012`를 쓰면 `S=77364.2×0.0012/0.316=293.788101`, `mark=77364.2−1.604×S=76892.963886`, 출생 ATR `S/0.907=323.911909`, 출생 floor `0.958×S≈281.449001`, 현 stop의 잠금은 `114/S≈0.388R`다. 이 출생 ATR를 현재에도 쓰면 현재 비용 floor `279.610778`, ATR floor `161.955954`, short 클램프 `77172.574663 < 77250.2`이므로 **개선 가능**하다. 즉 제시된 census만으로 차단을 증명하는 산술은 성립하지 않는다. 추가 테스트는 현재 ATR를 `3S=881.364304`로 확대한 조건을 명시적으로 재구성했다. 이때 `runner_trail_stop_outcome`은 구조 anchor와 conviction buffer로 개선 후보 `77168.373177`을 만들지만 ATR floor `440.682152` 때문에 `mark+ATR floor=77333.646037 ≥ 77250.2`가 된다. U15 `_self_financing_floored_stop`은 실제로 호출되며, short에서 `max(min(full, net_BE), mark+atr_floor)`를 반환한다. net-BE는 `77271.418629`이고 기존 stop보다 이미 느슨하며, 다시 적용되는 ATR floor가 그보다 더 느슨한 `77333.646037`을 강제하므로 `floor_no_improvement`가 된다. U15가 호출되지 않는 문제가 아니라 **면제가 net-BE에서 끝나고 ATR를 재적용하는 코드 경로**가 이 재구성의 차단 원인이다. 실제 실패 틱의 비용 설정·초기 R·현재 ATR·원후보는 미확인이다.

[규칙]

선출된 `EXHAUSTION_GIVEBACK`의 증명 러너는 출생 R에 따른 peak 잠금선 `entry ± (max_favorable_r − giveback_cap_r)×charter.stop_distance`로 이익을 보호하고, 유효한 스탑을 개선할 수 없으면 기존 부분청산으로 실현한다.

- 잠금선이 net-BE 이상이며 현재가의 유효한 스탑 쪽에 있으면, 기존 noise-floor 결과를 그 잠금선까지만 끌어올린다. 비용·ATR floor의 **값은 변경하지 않는다**. 잠금선보다 더 촘촘한 원후보까지 면제하지 않는다. 기존 no-retreat와 rung cap, downstream CAS를 계속 거친다.
- `현재 R < peak R − cap`이면 잠금선은 이미 현재가를 넘어섰다. EXHAUSTION의 정의 자체가 `peak−현재 > cap`이므로, 같은 R·entry 기준에서는 이 경우가 정상이다. 설치 불가능한 스탑 대신 `peak_lock_crossed` 결과를 기존 geometry 재선출 seam의 `PARTIAL_EXIT`로 연결했다. 생산자/노이즈 floor의 `no_improvement`도 해당 증명 러너에서 같은 부분청산 경로를 쓴다.
- 부분청산 비율은 기존 `config.tp1_scaleout_base`를 재사용한다(기본값 0.5). 기존 `build_reduce_directive`, 진행 중 청산 중복 방지, 잔여 러너 수량 cap을 그대로 사용한다. 새 액션·수치 상수·실행 경로는 추가하지 않았다.
- 최종 action을 resolver 내부에서 확정한 뒤 decision ID·멱등 키를 생성한다. 기존 `proposed_geometry`에 exit fraction이 들어가므로 resolver replay 입력에도 동일하게 보존된다. 상위 안전 상황 선출 및 PLAYBOOK_ONLY 억제 위치는 변경하지 않았다.

[변경 파일:함수]

- `00_auto_trade/src/auto_trade/manage/service.py:run_manage_tick` — 실패한 증명 러너 스탑을 부분청산 geometry로 연결.
- `00_auto_trade/src/auto_trade/manage/service.py:_tighten_stop_candidate` — peak 잠금선 산출, 현재가 통과 검사, 잠금선까지 비용·ATR floor 면제.
- `00_auto_trade/src/auto_trade/manage/priority.py:_resolve_once` — EXHAUSTION이 이미 선출된 경우 exit-fraction geometry를 기존 PARTIAL_EXIT로 확정.
- `tests/auto_trade/manage/test_service_soft.py:test_proven_btc_giveback_locks_the_peak_or_banks_half` — **테스트 함수 1개 추가**. BTC 사례와 long 대칭, 원후보의 floor 차단, 절반 수량, 동일 입력의 멱등 키, 설치 가능한 잠금선 및 no-retreat 포화를 검사한다. 설치 가능한 잠금선 검사는 후보 함수의 직접 호출이며, 동일 기준의 EXHAUSTION이 그 가격에서 발화한다고 주장하지 않는다.

운영 코드 수정은 2개 파일이다. `payoff.py`의 공통 floor 함수, ADD/entry, 07 실행, risk, kill은 수정하지 않았다. 커밋 및 `C:/pt/S1.patch` 출력은 하지 않았다.

[테스트 실행 명령 + 요약 줄 원문]

수정 전: 추가한 테스트 함수를 `runpy.run_path`로 읽고 직접 1회 호출했다. 구조 후보 존재 및 `floor_no_improvement` 검사를 통과한 뒤 아래 기대 액션에서 RED를 확인했다.

```text
assert plan.decision.action is ManageAction.PARTIAL_EXIT
AssertionError
```

수정 후 지정 pytest 명령 **1회**, 종료 코드 0:

```text
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/manage/test_stop_noise_floor.py tests/auto_trade/manage/test_service_soft.py tests/auto_trade/manage/test_payoff.py --basetemp=C:/pt/wt_s1/.pt
163 passed in 1.76s
```

변경 경로만 안전 불변식 검사, 종료 코드 0:

```text
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/manage/service.py 00_auto_trade/src/auto_trade/manage/priority.py
safety invariant check: PASS
```

`git diff --check`: 종료 코드 0, 공백 오류 없음. 전체 스위트는 실행하지 않았다.

[남은 위험]

- 실제 차단 틱의 입력이 없으므로 실측 라이브 ATR와 R 거리의 정확한 복원 및 라이브 해소는 미확인이다. 재구성의 비용 12bp·현재 ATR 3R를 실측값으로 읽으면 안 된다.
- 출생 R 단위가 있는 charter 포지션에 한정한다. charter가 없는 기존 포지션은 R를 추정하지 않고 기존 동작을 유지한다. rung cap과 잔여 러너 수량 제한도 그대로 남는다.
- 비율은 기존 튜닝 값 `tp1_scaleout_base`를 따르므로, 운영 설정이 기본값 0.5와 다르거나 기존 수량 cap에 걸리면 실제 부분청산 수량은 절반과 다를 수 있다. 이 제한을 우회하지 않았다.
- Claude Opus에 diff와 경로 계약만 제공한 도구 없는 외부 검수를 시도했으나 90초 제한으로 종료됐다(`subprocess.TimeoutExpired`). 수신 finding이 없어 채택/기각 판정은 없으며, 외부 검수는 미완료다. 검수 종료 후 `git status`에서 의도치 않은 추가 변경은 확인되지 않았다.
- 운영 봇·저장소·포지션을 조회하거나 재기동하지 않았다. 본 산출물은 worktree 구현 및 오프라인 검증 결과다.
