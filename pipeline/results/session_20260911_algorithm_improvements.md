# 2026-09-11 알고리즘 연구 보강판 — 1차 구현·통합

대표님 지시: 연구 보강판을 바탕으로 lead가 지휘하고 난이도에 맞춰 서브에이전트에 구현·검수를 배정한다. 이번 범위는 S03/S08의 시나리오 수명과 S13/S14의 경제 단위·대사 계약이다. 연구 전체나 수익성 검증의 완료 선언이 아니다.

## 반영 내용

| 계약 | 실제 변경과 근거 |
|---|---|
| 포획률 | `learn/attribution.py:115`의 `CashCapture`·`derive_cash_capture`가 체결 식별자·종결 수량·진입 수수료 배분·펀딩 완전성·현금 항등식을 검사한다. `cash_capture.v1`은 종결 현금만 증명하며 ratio는 null이다. 기존 BlendedR/EntryR 나눗셈을 새 포획률로 저장하지 않는다. |
| 저장→소비 | `learn/exit_review.py:355`의 version/status/basis/coverage/reason/terminal cash를 실제 review 생성·직렬화·역직렬화에 연결했다. `scripts/analysis/daily_self_review.py`, `capture_audit.py`, `dashboard/crypto_reader.py:2292`는 역사 R 비율을 별도 legacy 진단으로 보존하고 현금 포획률과 합치거나 결측을 재산출하지 않는다. 원장 역사 payload는 수정하지 않았다. |
| excursion | 기존 결정 표본에서 산출한 극값에 basis·coverage·최대 표본 공백을 기록한다. 시장 경로 전체·실행 가능 청산가격의 극값이라는 주장을 하지 않는다. `learn/excursion_stats.py`, `exit_review.py` 생산·저장 경로에 연결했다. |
| 계좌 대사 | `daily_self_review.py:177`이 SQLite mode=ro + 단일 read transaction으로 현금·체결 손익·수수료·펀딩·잔량을 대사한다. 소급청산 이후 원문으로 남은 펀딩은 기존 effect store의 observed_at 역보정 계약에 따라 제외하고 제외 금액·건수를 공개한다. 청산 행 수와 종결 position_id 수를 분리한다. |
| 시나리오 침범 | `entry/invalidation.py:69`·`watcher.py`는 시나리오 생성 이후 확정봉의 terminal 침범을 접어 침범→회복 누락을 교정한다. 범용 callback은 현재 프레임 계약을 보존하고, candle-only 선언만 과거 봉을 검사한다. L2 실제 registry에도 선언을 배선했다. |
| 의미 동일성 | `infra/scenario_store.py:511`은 geometry 지문과 별도로 blueprint 버전·typed thesis 조건·실패 정책·배분 선언을 비교한다. pristine의 조건 변경 누락을 교정하고, 동일 ID의 의미 충돌은 거부한다. 진행 레그·READY intent는 유지한다. 참고 문구나 관측 프레임 갱신은 의미 변경으로 취급하지 않는다. |
| FVG | L1 detector의 출생 시 신선함 근거와 현재 mark-window 검사를 별도 사실로 보존한다. 현재 evaluator가 신선함을 다시 검증했다고 표현하지 않는다. |

계좌 대사 공식의 생산자 근거는 `infra/effect_store.py:9772`의 cash/fees 갱신과 `:9619` 이후 소급청산 funding 역보정, `risk/portfolio_reducer.py:337`의 equity 조립이다. 조회 시점 누적 대사는 과거 KST account-day equity 증명이 아니다. 정렬된 현재 mark가 없는 equity는 미측정이다.

## 지휘·역할·검수

현 도구와 로컬 설정에 sol/terra/luna 선택 항목이 없어 기본 모델 서브에이전트를 사용했으며 이 제한을 착수 중 통보했다. 고난도는 high reasoning, 범위가 좁은 소비자 교정은 medium reasoning으로 배정했다. 동시에 같은 파일의 작성자를 겹치지 않았다.

| 역할 | 담당·범위 | 결과 |
|---|---|---|
| lead | 범위·설계·통합, 계좌 대사, 일일 복기·Desk 소비, 전체 검증·문서 | 사용자 dirty 변경을 보존하고 필요한 hunk만 추가 |
| Euler / high | learn capture·excursion 구현 | learn 전체 610 passed; 이후 본인이 작성하지 않은 entry 코드의 safety REFUTE 54 passed |
| Boyle / high | scenario·entry·L1/L2 구현 | 최종 actual registry 포함 167 passed, 별도 scenario store 100 passed |
| Nietzsche / medium | capture audit 소비자 구현 | 23 passed, 기존 9개 테스트 보존 |
| Heisenberg / high | 작성자 외 quant/QA REFUTE: 현금·단위·legacy·PIT·소비 | 펀딩 역보정·nonnull 계약 발견 후 최종 18 passed, 57 deselected |

사용 스킬: `investigate`(코드베이스 모드), `safe-probe`, `root-cause-trace`. `session_bootstrap.py --latest 2` 및 `task_packet.py --goal ... --paths ...` 실행. task packet의 V3 위험영역 분류는 일부 unknown이라 안전·학습 검수를 별도로 적용했다.

`.claude/rules/review_stack.md`와 `deep-review.js`를 읽고 Attack→Refute→잔여 범위 점검을 네이티브 역할로 수행했다. 해당 JS 하니스를 실행하는 도구는 노출되지 않았으므로 JS 하니스 실행이라고 표현하지 않는다. 위 네이티브 검수는 작성자/맥락 독립이며 모델 독립이라고 주장하지 않는다.

로컬 `independent_review.py --provider local`의 DeepSeek R1 7b도 실제 호출했다. signal-side는 함수 중첩·없는 메서드를 주장해 기각했다. learning-loop 전체 diff는 4096 context 초과로 실패했고, 원 코드의 제한된 excerpt로 재실행했다. 원문·입력은 [증거 묶음](session_20260911_algorithm_improvements_bundle/README.md)에 보존했다. 모델의 근거 없는 `S0 present? yes`는 아래 실코드 대조로 기각했으며 독립 모델의 승인으로 사용하지 않는다.

### Finding 처분

| finding | 처분·근거 |
|---|---|
| ADD 이후 R 분모 불일치·감사 도구의 결측 재산출 | accepted, 새 production 경로에서 제거; 역사 scalar helper는 원 연구 재현용으로만 보존 |
| 현재 사실을 가진 범용 callback을 과거 봉 prefix마다 실행 | accepted, `ClosedBarTerminalEvaluator` 명시 선언으로 한정; 일반 callback 현재 계약 회귀와 L2 production 배선 검증 |
| 소급청산 뒤 보존된 원문 funding을 단순 합산 | accepted S2, 실제 effect_store 계약과 동일한 observed_at 필터·±금액 반례·실제 체결 fixture로 교정 |
| bool/NaN을 숫자 필터로 없앤 뒤 versioned null 계약 검사 | accepted, 원값 `is not None` 검사; bool·NaN·inf·문자열 반례 통과 |
| 계좌 테스트의 DB byte 불변 간헐 실패 | accepted test-fixture issue, 생성자 pool/fixture writer 미종료로 지연 WAL checkpoint 발생. fixture에서 명시 close 후 baseline을 채집; 초기 실패 JUnit 보존 |
| 로컬 모델: 함수가 registry 생성자 안에 중첩됐다는 주장 | rejected, 함수는 module-level이며 제시한 긴 메서드 이름은 코드에 존재하지 않음 |
| 로컬 모델: tolerance 2종이 너무 엄격 | rejected, 기존 quantity 계약을 재사용하며 구체 실패 입력 없음; 근거 없이 허용오차 완화하지 않음 |
| 로컬 모델: 이유 문자열 3건·overflow logging·체크 순서 | rejected, 안정된 typed 사유와 unavailable 전파가 이미 존재하며 새 로깅/문구 리팩터는 이번 결함 범위 밖 |
| 로컬 모델: 현금 계산 전에 path ratio가 필요·path availability 검사 없음·S0 선언 | rejected, 종결 현금과 미관측 peak는 별개다. ratio는 구조적으로 null이며 terminal_only를 명시한다. 실거래/가드 우회/미래값 사용 반례 없음 |

## 실행 증거

- 소비자 통합: `python -m pytest tests/test_daily_self_review.py tests/test_capture_audit_cell_decomposition.py tests/test_crypto_dashboard_app.py -o addopts='' -q --basetemp <TEMP> --junitxml .../consumers.xml` → **172 passed (25.67s)**.
- 엔진 전체: `python -m pytest tests/auto_trade -o addopts='' -q -p no:cacheprovider --basetemp <TEMP> --junitxml .../engine.xml` → **7435 passed, 1 skipped (923.10s), exit0**. skip은 Windows 심볼릭 링크 생성 권한 부족(`test_process_lease_rejects_symlink_lock_path`)이다. 검증 전후 source/test655개 SHA256 동일, `source_verification.json` 보존.
- 변경 Python12파일 `py_compile` 및 범위 지정 `git diff --check` → exit0. 최종 안전 검사도 PASS.
- 실행 경로 안전 검사: `scripts/diagnostics/safety_invariant_check.py --paths <변경 엔진 파일> --skip-env-keys` → **PASS**. `.env` 값은 변경하지 않았다.
- 현재 원장 읽기 전용 probe: SQLite 접속에 mode=ro를 강제하는 audit hook, network/subprocess 금지. **2026-09-11 03:10:10 KST** 한 read transaction에서 체결264·청산행167·완전종결 position_id84·열린2, 수량 불일치0. cash 잔차 약−2.18e−11, realized 약2.27e−13, fees 약1.14e−13, funding0 → 허용오차 내 대사 일치. 이는 수익성·전체 equity 검증이 아니다.
- 실행 중 운영 프로세스는 자연스럽게 상태를 갱신하므로 운영 DB mtime 불변을 주장하지 않는다. probe는 read-only이며 테스트 쓰기는 TEMP SQLite에만 격리했다. 운영 시작·중단·재시작·설정 변경·설치·외부 발행은 수행하지 않았다.

## 중앙 큐에 남기는 계약

1. S12 → S13/S14: 실제 tape/book·수량 경로·비용·펀딩을 결속한 보유 중 실행 가능 현금 경로, terminal 포함 peak, coverage와 정렬된 equity 대사. 현금 포획률 수치의 완성은 이 단계다.
2. S03/S08: 영속 검증 cursor·유실/퇴출 봉·재시작 공백 coverage; 현재 전달된 봉 이력 검사만으로 전체 수명 이력을 증명하지 않는다.
3. S03/S08→07: semantic digest는 중복 판별 키다. intent→risk→claim→pending/partial fill의 의미 개정 토큰·원자 재검증은 별도 미완이다.
4. L1: 지속 FVG lifecycle 재검증은 미완이다. 이번 변경은 출생 근거와 현재 검사 의미를 정직하게 분리했다.
5. S13/S14/S15: funding 포함 관리 손익분기·근거 충족도·패밀리별 관리·계좌 paired 효과 비교는 기존 S12 선행 큐에 유지한다. 기존 임계나 사이징 정책은 조정하지 않았다.

이번 소스 반영을 수익 향상·운영 반영·모든 보고서 제안 완료로 표현하지 않는다. 원 연구 HTML/Markdown과 재현 bundle은 역사 연구 증거로 보존한다.
