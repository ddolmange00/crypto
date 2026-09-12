# Final pinned S11 QA — CLOSED (bounded findings only)

**V4-QA-01·02 모두 CLOSED입니다.** 이전에 봉인한 반례 원문을 최종 ZIP의 임시 복사본에 다시 입력했습니다. 독립 probe **6개 그룹 통과, exit 0**이며, 이 검수 범위에서 신규 accepted S0/S1 또는 미해결 반례는 발견하지 않았습니다. 전체 S0 승인·시스템 완료·S12 완료 판정은 아닙니다.

| 검증 대상 | 실제 출력 | 판정 |
|---|---|---|
| QA-01: `o.s="btcusdt"` | 처음 MISSING·raw 1개·`invalid_snapshot_symbol`; 정상 같은 분 후속 입력 뒤 MISSING·raw 2개. 두 read 모두 예외 없음. 다음 분 DELIVERED·raw 1개·2,600,000 proxy. | CLOSED |
| QA-01의 주변 공백 입력 `"  btcusdt  "` | 위와 같은 진단·후속 입력·다음 분 회복. 타 심볼 허용으로 확대되지 않음은 별도 변조 probe로 확인. | 통과 |
| QA-02: `o.T=253402300800000` | 처음 및 정상 같은 분 후속 입력 뒤 모두 MISSING·raw 0개·proxy 0, 예외 없음. 원천 시각이 cutoff 뒤이므로 진단 raw도 숨김. 다음 분 DELIVERED·raw 1개·2,600,000 proxy. | CLOSED |
| JSON 숫자 `26 / 26.0 / 26.00 / 2.6000e1` | digest 하나, raw 1개, duplicate_count=3, proxy 2,600,000. 최초 raw·최초 수신시각 보존, 마지막 수신시각만 갱신. JSON 문자열 `"26"`은 별도 identity 유지. | 통과 |
| float로 구분 불가능한 독립 입력 두 쌍 | `26.0000000000000001 / 26.0000000000000002` 및 `9007199254740992 / 9007199254740993`: 각각 서로 다른 digest·raw 2개. 전자 uncapped 합 `5200000.0000000000300000`, 후자 `1801439850948198500000`. | 통과 |
| 같은 숫자값의 E 정수 / E 소수 표기 | 정수 E는 유효하고 `.00` 표기는 schema 진단 대상. 두 입력 순서 모두 raw 1개·duplicate_count=1·`invalid_snapshot_event_clock`·MISSING. 중복 경로가 진단을 제거하지 않음. | 통과 |

수신·PIT 제어: 숫자 표기만 다른 중복이 `as_of+1µs`에 도착하면 기존 cutoff에서는 raw 없는 MISSING이고, 그 수신시각에서는 최초 원문과 갱신된 마지막 수신시각을 가진 DELIVERED로 반환됩니다. 새 open-minute 입력은 이미 알려진 closed-minute 측정을 숨기지 않습니다. 유효한 미래 E는 E 직전 MISSING, E에서 DELIVERED입니다. fake clock을 뒤로 움직여 고유 입력과 중복을 추가해도 symbol/bucket/raw 마지막 수신시각이 역행하지 않았습니다.

영향 경로의 변조 5건은 모두 거부됐습니다: canonical-equivalent raw 중복 삽입 → `duplicate snapshot identity in witness`; ULP 이하 raw 변경 후 기존 합 유지 → `snapshot raw sum disagrees with witness`; 타 심볼 → `snapshot symbol disagrees with read`; 범위 밖 미래 T 주입 → `snapshot source clock cannot follow as_of`; 일관되게 위조한 미래 receipt metadata → `last_received_at cannot follow as_of`. 정상 read payload는 모두 roundtrip과 evidence ID 동일성을 확인했습니다.

## AST 범위와 보존 검사

초기 ZIP과 최종 ZIP 사이 파일 변경은 production 2개·test 2개입니다. production 함수 AST 변경은 `_snapshot_canonical_json`, `ForceOrderRead._validate_snapshots`, `fold_force_order_event`, `ForceOrderCollector._ingest`뿐입니다. 차이는 `qa_v4_final_pin.json`·`qa_v4_final_source_delta.patch`에 보존했습니다.

직접 소스 대조 결과 dedup branch는 같은 snapshot 목록 안의 대표 항목과 진단을 교체합니다. raw 개수 한도·초과 처리·30버킷 퇴출·재연결 clear·생성자·read 함수 AST는 변경되지 않았습니다. 따라서 **3,840개 raw 보존 suite는 재실행하지 않았습니다.** 기존 16,384 한도는 여전히 Unicode 문자 수이며 UTF-8 byte 한도로 바뀐 것은 아닙니다. 관련 주석만 명확해졌습니다. 메모리 전체 재승인이나 새로운 RSS 측정은 하지 않았습니다.

## 실행과 정확한 해시

실행: `.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/qa_v4_final_probe.py` → exit 0, 6/6 그룹 통과. 작성자 129개 테스트나 전체 엔진은 재실행하지 않았습니다.

| 대상 | SHA-256 |
|---|---|
| 최종 `author_green_canonical_final/source.zip` | `535f2a44958eee29064221d7fe7c70e2a73ddafa6929bcc9d2e8e9ea563185c9` |
| 비교 초기 `lead_integration_initial/source.zip` | `ee7b98aec675332ed6b603d6f04802820ce40989e1df3a12d303e460ff66498c` |
| 최종 `observe/models.py` | `533ae65031f0925e3bb206e59ddc7aae4b0e9b9be86f503163fcbd5082f58117` |
| 최종 `observe/sources/binance_ws.py` | `e8baadd01dce152fda11fcab5c1a3d3a7bd45616faf1d3e0f5ba9a5d63a8a135` |
| `qa_v4_final_probe.py` | `90e7223eb4f0745d0370970361406b92ea4cf6875809e1b8e6cc470563d0ffbe` |
| `qa_v4_final_raw.json` | `70fa2319404898fd92cd378c92b6a18c18bf882cbb6246e9d5da077bca9d672a` |

`qa_v4_final_raw.json`에는 입력 문자열·수신시각·출력 payload·digest·오류 및 source 329파일 해시를 보존했습니다. safe-probe 적용: inert 생성자만 사용하고 fake clock으로 `_ingest`와 `read`를 호출했습니다. audit hook으로 socket/SQLite/DB/subprocess 접근과 허용 증거 경로 밖 쓰기를 금지하고 Thread.start를 차단했습니다. 금지 시도 0, thread 목록 불변, TEMP source 329파일 및 이전 qa 증거 7파일 해시 전후 불변입니다. main 코드·테스트·문서·역사 산출물에는 쓰지 않았으며, main과 ZIP의 동기화 여부는 이 보고서의 판정 대상이 아닙니다.
