---
type: session-result
status: partial
updated: 2026-09-13
tags: [crypto, dx00, s12, backtester, researcher, readonly]
---

## 2026-09-13 00:13:59 KST 자원 제한 최종 확인

**A RUNNING·B 대기, 경제 INCONCLUSIVE를 유지합니다.** 원 PID4개의 명령·생성시각이 모두 이전 인계와 일치하고 완료 파일4종은 여전히 없습니다. 직전 00:05 관측 이후 작업자 CPU **+231.671875초**, watch 역사 시각 **+25초**, 집계 관측 **+195**입니다. 최신 역사 시각은 **UTC 09-06 11:22:30 / KST 20:22:30**입니다. 펀딩 포함 순현금 **9,064.270734051064 USDT**·체결87건·열린 포지션2개는 직전과 같으며, 현금 재구성 잔차1.82e-12입니다. [최신 상태·13개 SELECT](status_20260913_0013.json), [원본 식별](capture_20260912T151357917200Z/processes.json), [복사 검증](capture_20260912T151357917200Z/index.json).

대표님이 전달한 최신 여유 RAM 약1.1GB/32GB를 작업 제약으로 적용했습니다(별도 CIM 재측정 없음). 기존 `capture_readonly.py`를 **1회만** 실행해 스트리밍 해시·파일 복사를 사용했고 원본을 `read_bytes()`로 통째로 읽지 않았습니다. 네 복사본은 첫 시도에 검증됐고 quick_check 모두ok입니다. 복사본 SELECT는 `mode=ro`, `query_only=ON`, SQLite cache512KiB로 제한했습니다. 원본 SQLite 연결·새 replay/LLM/browser/job 시작·프로세스 변경은0회입니다. 추가 자동 반복 캡처는 시작하지 않았습니다.

## 2026-09-13 00:05 KST 읽기 전용 갱신

**현재 S12는 RUNNING — A 실행 중·B 대기, 경제 비교는 INCONCLUSIVE입니다.** 00:05:37.978 KST에 원래 PID `41884 → 17256 → 44228 → 33404` 네 개의 명령·생성시각이 이전 인계와 모두 일치했습니다. 실제 A 작업자는 33404이며 B 프로세스/산출과 pair 최종 `execution.json`·`experiment.json`은 아직 없습니다. [최신 프로세스](capture_20260912T150536429801Z/processes.json), [산출 목록](capture_20260912T150536429801Z/artifacts.json).

기존 `capture_readonly.py`를 00:01:52와 00:05:37 KST에 실행했습니다. 원본 SQLite 연결은 **0회**, 안정적인 DB/WAL 파일 복사만 수행했고 원본 SHM은 해시 검사용 파일 읽기에만 사용했습니다. 네 DB씩 두 번, 총 **8개 복사본 quick_check=ok**, 각 복사는 첫 시도에 검증됐습니다. 이후 SELECT는 복사본 `mode=ro`·`query_only=ON`에서만 수행했습니다. 원본 취소·재시작·중복 실행·동결 소스 변경·신규 trial 등록은 없습니다. [첫 캡처](capture_20260912T150151376931Z/index.json), [최신 캡처](capture_20260912T150536429801Z/index.json).

| 진척 증거 | 최신 값 / 두 관측 간 변화 |
|---|---:|
| 관측 간 실제 경과 | 225.034238초 |
| PID 33404 CPU 증가 | 105.140625초 |
| watch 역사 시각 | UTC 2026-09-06 11:21:55 → 11:22:05, **10초 전진** |
| 최신 watch KST | 2026-09-06 20:22:05 |
| watch 관측 누적 변화 | +78행 집계, 최신 1,889,834 |
| trial / campaign / holdout 접근 | 4 / 1 / 0 |
| 확정된 paired 평가일 | **0** |

프로세스 존재와 함께 실제 CPU·watch 전진을 확인했습니다. 이 짧은 구간으로 전체 틱 완료율·ETA·성능 배속을 추정하지 않습니다. 기존 7일 창·seed10000·arm별 timeout172800초는 유지하며 timeout은 ETA가 아닙니다. DB별 복사 시점이 달라 cross-DB 원자 snapshot을 주장하지 않습니다. [13개 SELECT·진척 산식](status_20260913_0005.json), [첫 관측](status_20260913_0001.json).

| A 잠정 경제 값 (quote/USDT) | 값 |
|---|---:|
| 초기자본 | 10,000 |
| 실현손익, 비용 전 | -612.6942004119744 |
| 체결 수수료 | 321.91088594644594 |
| 저장 cash_balance | 9,065.394913641581 |
| 펀딩 순액 | -1.1241795905175378 |
| 펀딩 포함 순현금 | **9,064.270734051064** |
| 초기자본 대비 순현금 변화 | **-935.7292659489358** |
| 체결·정산 재구성 잔차 | 1.82e-12 |

동일 runtime 복사본에서 `seed + Σrealized_pnl − Σfee_quote + Σfunding_amount`와 `cash_balance + funding_pnl`을 대사했습니다. 저장 `last_equity=9342.845779154917`은 위 순현금과 구분합니다. 미종결 BNB long·SOL long 2개가 있어 이 값을 최종 청산 수익률이나 완료된 A/B 성과로 부르지 않습니다. 체결 **87건 = ENTRY34·ADD4·PROTECT30·REDUCE19**, 전부 taker; passive order0·maker fill0입니다. A의 maker0을 아직 실행되지 않은 B의 정책 효과로 해석하지 않습니다.

공통 측정은 enrollment와 observation ID **8개가 일치**, 최신 revision은 모두 completed/coverage_complete=1이며 누적 revision203개를 독립 표본203개로 세지 않았습니다. 전체 historical pair나 B 비교가 완료된 뜻은 아닙니다. MODELED book/queue/체결, ARCHIVE_EVENT_TIME_ASSUMED, SNAPSHOT_AT_DOWNLOAD 및 이전 원천 동일성 검수의 한계는 아래 역사 기록대로 유지합니다. 이번에 동결 arm 전체를 다시 해시한 것은 아닙니다.

**남은 조치:** 기존 실행의 실제 종료 후 원래 두 arm exit code와 `execution.json`/`experiment.json`을 확인하고, KST 7일 양팔 equity·현금/비용·funding·maker/taker/partial·censored·공통 cohort·trial/holdout을 대사합니다. 그때까지 **INCONCLUSIVE**입니다. 이 갱신은 bundle 증거만 추가했고 PHASE/CHECKLIST/중앙 PLAN 및 원본 실행 폴더를 수정하지 않았습니다.

실행 명령: `python -B pipeline/results/session_20260911_desk_exposure_execution_bundle/s12/capture_readonly.py`에 해당하는 `PYTHONDONTWRITEBYTECODE=1` 환경 호출 2회, 종료코드0. 저장된 정확한 SELECT와 산식은 위 두 status JSON에 있습니다. 앱/리플레이 테스트나 작업 시작 명령은 실행하지 않았습니다.

00:12 KST 저장 증거 검증에서 두 캡처의13개 SELECT씩을 다시 대조하고 현금 대사·진척 assertion이 통과했습니다. [S16 검증과 함께 기록한 출력](../s16_control/audit_validation_20260913.json). 이는 새 원본 관측이나 경제 완료 판정이 아닙니다.

## 2026-09-11 최초 인수 증거 (보존)

**당시 S12 고정 7일 pair는 RUNNING, A 실행 중·B 대기였습니다.** 아래는 2026-09-11 22:04:54 KST의 최초 관측 기록이며 최신 값은 위 갱신이 소유합니다. DX00 전체나 S12 경제 비교 완료를 뜻하지 않습니다.

이 보고서의 `s12_ab/` 약칭은 `pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/`입니다. `historical_arms_20260911/`도 그 아래 경로입니다.

1. **목적·범위:** 기존 실행을 중복 기동하지 않고 인수하여 PID·진행·산출·trial과 확보 가능한 잠정 현금을 확인했습니다. 역할은 backtester/researcher입니다. 산출은 이 `s12/` 아래에만 작성했습니다. 앱·테스트·공유 계획·동결 arm·trial 원본을 편집하지 않았고 replay/운영 프로세스 기동/정지, writable DB open, credential 조회, 외부 전송을 하지 않았습니다.

2. **실행 상태:** 부모 `41884 → 17256 → 44228 → 33404`이며 A 실제 작업자는 `33404`입니다. 네 PID의 생성시각과 명령행을 이전 인계 원문과 비교하여 모두 일치했습니다. 단순 PID 존재만으로 판정하지 않았습니다. [OS 근거](capture_20260911T130453557170Z/processes.json:3), [작업자](capture_20260911T130453557170Z/processes.json:59).

   22:03:11→22:04:54 KST의 두 관측에서 작업자 CPU가 **98.484375초** 증가했고 watch의 역사 시각은 **UTC 09-04 09:44:00→09:55:45**, 705초 전진했습니다. 따라서 조회 시점에 진행 중임을 확인했습니다. 최신 watch 시간은 KST 09-04 18:55:45입니다. 이 시각을 전체 틱 수나 ETA로 환산하지 않습니다. [진행 대사](status_evidence.json:256).

3. **실제 산출:** 원 실행 위치는 `pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/`입니다. A 원장은 `runs/arm-a/replay-bed7a25c0e862959/`에 있습니다. 이 디렉터리의 파일 목록과 python 프로세스 검색 범위에서 B 실행 산출을 찾지 못했습니다. `child_processes.json`은 A 실행인 child 3까지 시작을 기록했고 B 데이터 실행 기록은 아직 없습니다. `execution.json`, `experiment.json`, `child_03.stdout.txt`, `child_04.stdout.txt`도 관측 시점에는 없습니다. [파일별 실제 목록·완료파일 검사](capture_20260911T130453557170Z/artifacts.json:181). 원 runner는 자식 종료 후 stdout/stderr 및 exit code를 기록하므로 이 파일 부재만으로 실패라고 하지 않습니다. 근거: `s12_ab/run_historical_pair_20260911.py:147`, `:155`, `:199`.

4. **동결 계약·trial:** core5, UTC 09-02 15:00~09-09 15:00, KST 09-03~09의 7일, step1m, warmup58499, planned120972, 공유 seed10000, 각 arm timeout172800초입니다. timeout은 ETA가 아닙니다. 선언 근거: `s12_ab/historical_full_pair_20260911/declaration.json:5` 및 `s12_ab/historical_results.md:29`.

   실제 trial 복사본에는 campaign1·trial4·holdout 접근0이 있습니다. resource A/B 2건은 05:08:59 UTC, full A/B 2건은 05:18:48.422174 UTC에 사전 등록되어 A 시작 05:18:48.471032 UTC보다 빠릅니다. **B trial 등록은 B 실행 완료를 의미하지 않습니다.** 동일 arm의 resource/full code digest가 같고 네 trial의 data/config digest도 같습니다. [등록 행](status_evidence.json:188), [full A](status_evidence.json:220), [full B](status_evidence.json:230), [holdout](status_evidence.json:240).

   Full A trial은 `trial-354e2f3354d71577c7034178`, B는 `trial-dec1379c9484e290645188fc`입니다. 원 ledger는 `s12_ab/historical_trials_20260911.sqlite3`이며 추가 trial을 등록하지 않았습니다. Fermat researcher의 별도 재해시에서 A/B 각각329파일이 보존 hash map과 일치했고, 실제 차이는 `entry/execution_policy.py`의 최종 반환 한 구간뿐이었습니다. runner·원본ZIP·geometry/검증 JSON의 선언 SHA256과 입력 manifest5개도 일치했습니다. **geometry 내부 source map은 최종 B와 `replay/report.py` 한 파일이 다르므로 생성 시점 source까지 전부 동일하다고 확대하지 않습니다.** 입력 객체3,185개 전체의 현재 바이트는 재검증하지 않았습니다. [독립 검수·구체 한계](source_identity_review.md:8).

5. **잠정 경제 대사:** 아래는 22:04 KST에 복사한 A 원장의 실제 저장값입니다. 7일 최종 결과가 아닙니다. 금액은 quote/USDT 단위입니다. [SQL·원값](status_evidence.json:59), [산술 대사](status_evidence.json:246).

   | 항목 | 값 |
   |---|---:|
   | 초기자본 | 10,000 |
   | 실현손익(비용 전) | -441.0526405715721 |
   | 체결 수수료 | 172.27650520815445 |
   | 저장 cash_balance | 9,386.670854220278 |
   | 펀딩 순액 | +0.142114421046027 |
   | 펀딩 포함 순현금 | **9,386.812968641323** |
   | 초기자본 대비 순현금 변화 | **-613.1870313586769** |
   | 체결·정산으로 재구성한 값과 잔차 | 3.64e-12 |

   식은 `seed + Σrealized_pnl − Σfee_quote + Σfunding_amount`입니다. 실제 동결 reducer/driver도 `cash_balance + funding_pnl`을 사용합니다. 근거: `historical_arms_20260911/arms/A/00_auto_trade/src/auto_trade/risk/portfolio_reducer.py:335`, `replay/driver.py:1634`, `infra/effect_store.py:10249`. 청산별 net_pnl 합은 -608.3202925896469로 계좌 현금과 다릅니다. 열린 포지션 2개가 있어 미귀속 진입비용·펀딩/미실현을 분리해야 하며 청산 net 합으로 현금을 대체하지 않았습니다.

   체결37행=ENTRY17·ADD3·PROTECT13·REDUCE4, 전부 taker입니다. 실제 passive order0·maker fill0, 보유는 ETH long와 BNB short 2개입니다. 공통 측정의 enrollment/root identity는 3개가 일치하며 최신 revision은 모두 completed입니다. 누적 revision76행을 76개 독립 표본으로 계산하지 않습니다. 세 root는 서로 다른 context입니다. [체결·보유·maker](status_evidence.json:72), [공통 root·최신 상태](status_evidence.json:130).

6. **일 분모·판정:** 계획 분모는 완전한 KST 7일입니다. A 진행시각은 그 중 두 번째 날짜에 있으며 완료된 양팔 일별 보고서가 없어 **확정된 paired 평가일은 0, 최종 일별 equity/return 분모는 미검증**입니다. 현재 A의 maker0은 taker 대조군 관측이며 B 정책 노출 부재 판정으로 확대하지 않습니다. 경제적 A/B 결론은 **PENDING / INCONCLUSIVE(미완료)**로 남깁니다. MODELED book/queue/체결, ARCHIVE_EVENT_TIME_ASSUMED, SNAPSHOT_AT_DOWNLOAD 한계를 유지합니다. [현재 판정](status_evidence.json:267).

7. **실행 명령·검증:** 원본 SQLite 연결은 0회입니다. 원본 DB/WAL/SHM 전후 크기·mtime·SHA256이 안정적인 구간에서 DB+WAL을 복사하고, 복사본 해시를 대조한 뒤 `?mode=ro`와 `PRAGMA query_only=ON`으로만 열었습니다. 원본 SHM은 해시용 파일 읽기만 수행했으며 복사하거나 SQLite로 열지 않았습니다. 각 DB는 별도 시점의 복사본으로 cross-DB 원자 snapshot을 주장하지 않습니다. 현금 대사는 같은 runtime 복사본 내부에서 수행했습니다. 두 차례에 걸쳐 작은 DB4개씩 복사했고 quick_check8건은 모두 `ok`였습니다. 대형 observation/capture/learning DB는 열거나 복사하지 않았습니다. [읽기 제한 구현](capture_readonly.py:82), [복사 검증](capture_20260911T130453557170Z/runtime/1/capture_proof.json:1), [모든 DB 결과](capture_20260911T130453557170Z/index.json:1).

   실행한 명령은 아래와 같습니다. 첫 명령은 두 번 실행했고 각각 종료코드0입니다. SQL 수집은 `.venv/Scripts/python.exe -B -`의 stdlib stdin probe로 실행했으며 정확한 SELECT는 `status_evidence.json`의 `queries`에 보존했습니다. 아래 마지막 명령으로 저장된 13개 SELECT와 산술·진행 assertion을 재실행했습니다. 앱 회귀 테스트는 실행하지 않았습니다(앱 변경 없음).

   ```powershell
   .venv/Scripts/python.exe -B pipeline/results/session_20260911_desk_exposure_execution_bundle/s12/capture_readonly.py
   .venv/Scripts/python.exe -B pipeline/results/session_20260911_desk_exposure_execution_bundle/s12/verify_saved_evidence.py
   ```

   마지막 검증 결과는 종료코드0, `saved_queries_matched=13`, `cash_reconciliation=PASS`, `progress=RUNNING`, `original_db_connections=0`, `copy_mode=ro`입니다.

   OS 조회는 `Get-CimInstance Win32_Process -Filter "Name='python.exe'"` 후 기존 runner/pair 경로만 필터했습니다. 정확한 명령은 [process_command.json](capture_20260911T130453557170Z/process_command.json:1)에 보존했습니다. 명령행의 원문은 출력하지 않고 과거 인계와의 동일성 boolean만 기록했습니다.

8. **잔여·인계:** 기존 실행은 그대로 두고 DX01 공급자 mapper로 역할 전환할 수 있습니다. S12 소유자는 완료 후 원 `execution.json`/`experiment.json`·두 arm exit code·7일 날짜/축·종결 현금·maker/부분·잔여·cohort·trial/holdout을 대사해야 합니다. 이번 sidecar는 성공 창을 찾는 재시도·창 변경·동결 소스 교체를 하지 않았습니다. 현재 추가 대표님 승인이 필요한 조치는 없습니다. 공유 PLAN/CHECKLIST/PHASE는 변경하지 않았습니다.
