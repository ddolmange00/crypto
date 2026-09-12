# Independent v4 initial-package QA

**새 accepted finding: malformed raw가 collector에 들어간 뒤 `read()`를 예외로 만드는 경로 2개입니다.** 작성자에게 먼저 전달했습니다. 정상 경로의 raw cross-field 검증·PIT·중복·보존 한도는 아래 범위에서 확인했습니다. 이 보고서의 대상은 수정 중인 main이 아니라 **`lead_integration_initial/source.zip` SHA `ee7b98aec675332ed6b603d6f04802820ce40989e1df3a12d303e460ff66498c`**입니다. 후속 수정 완료 판정은 하지 않습니다.

## Accepted findings

| ID / 우선순위 | 재현과 실제 출력 | 원인 |
|---|---|---|
| V4-QA-01 / S2 | 정상 프레임에서 `o.s="btcusdt"`만 변경 → `_ingest()`는 반환하지만 `read("BTCUSDT", cutoff)`가 **`ValueError: snapshot symbol disagrees with read`**. 같은 분에 정상 원문을 추가해도 같은 예외. | pinned `binance_ws.py:330`은 심볼을 upper하여 라우팅하고 raw는 보존합니다. `models.py:471`은 rejected body에도 raw 심볼과 read 심볼의 정확한 일치를 요구합니다. 두 계약이 충돌하여 진단용 MISSING 관측값도 만들지 못합니다. |
| V4-QA-02 / S2 | 정상 `E`와 `o.T=253402300800000` → **`ValueError: snapshot source clock cannot follow as_of`**. 정상 후속 원문으로도 해당 분의 read 예외가 유지됩니다. | `binance_ws.py:337–341`은 범위 밖 T를 cutoff 추적에서 제외하고 정상 E로 진단 bucket을 고릅니다. `models.py:473–475`는 raw의 모든 정수 T를 다시 미래 시각으로 거부합니다. 정상적인 범위 안 미래 E/T의 MISSING 차단은 작동하며, 이 finding은 out-of-domain 정수의 raw 진단 전파에 한정됩니다. |

직접 확인한 영향은 해당 collector read의 예외입니다. 실제 거래소가 이런 프레임을 보낸다거나 운영 봇이 중단된다는 주장은 하지 않습니다. 소스나 테스트에 패치를 적용하지 않았습니다.

**V4-QA-03 / accepted 상한 단위 사실, 수정 필요성은 계약에 따름:** `FORCE_ORDER_RAW_LIMIT=16384`는 `len(str)` 기준입니다. ASCII 16,384자는 accepted, 16,385자는 raw 보존 없이 `snapshot_raw_retention_limit`·dropped=1·MISSING입니다. 16,384자의 이모지 포함 원문은 **UTF-8 65,077바이트**, Python string 65,596바이트로 accepted됩니다. 따라서 이 구현을 **16KiB raw-byte 상한**으로 서술하면 틀립니다. 문자 수로는 유한하게 제한되며, 이 감사에서 무한 메모리 누수는 발견하지 않았습니다.

## 검증한 계약

- **이전 raw 벡터 재사용 / 새 oracle:** 옛 `qa_raw.json`의 동일 원문을 반복해도 2.6M 유지, raw 1개·duplicate_count=1. key 순서/공백이 다른 동일 내용도 한 identity이며 최초 raw body가 보존됩니다. E만 바꾸면 별도 내용 2개·5.2M입니다. 내용 identity를 거래소 주문/fill identity라고 해석하지 않습니다.
- 같은 SELL/BUY 45M 집합은 양방향 도착 순서 모두 25M/25M. 이 항목은 이전 반례의 회귀 확인만 했고, Decimal/projection의 정밀 수학 검수는 Quant 소유로 남겼습니다.
- 부분체결 벡터는 **680을 유지**합니다. 계약은 `l×order-average ap` proxy이며, `z×ap=800`으로 바꾸는 정답을 도입하지 않았습니다. 음수 두 필드·boolean quantity·numeric/string zero·null l은 모두 raw를 보존한 MISSING 진단, 숫자 0으로 반환됩니다. q/p fallback은 작동하지 않습니다.
- **변조 14건 거부:** raw l 변경, projected 값 변경, uncapped 값 변경, 타 심볼, 다른 분, 미래 T, 미래 receipt, epoch 이전 receipt, bucket receipt 불일치, 중복 raw entry, 거짓 NO_EVENT, raw 제거 후 sum 유지, 진단 없는 drop count, 음수 duplicate_count. 정상 payload roundtrip/evidence ID는 유지됩니다. 이는 필드 간 계약 검증이며 외부 원문의 암호학적 진위 인증을 뜻하지 않습니다.
- **PIT:** source E보다 앞선 cutoff 및 후속 duplicate receipt보다 앞선 cutoff는 raw snapshots도 노출하지 않는 MISSING. E에 도달하면 측정값이 보입니다. 후속 중복으로 원래 cutoff를 복원하지 못하는 것은 현재 mutable bucket의 fail-closed 계약이며, 미래 정보를 포함한 과거 측정을 만들지 않았습니다.
- **E/e/st 제어:** 이 고정 ZIP은 이미 누락/잘못된 E/e와 `st=2`를 raw 진단으로 보존하고 MISSING을 반환합니다. lead가 알려준 E/e 보완 항목을 새 finding으로 중복 등록하지 않았습니다.
- **128/30 retention:** 128개 고유 원문까지 128 snapshot·정상 proxy. 같은 원문을 반복하면 count만 증가. 129번째 고유 원문부터 snapshot 128개 유지·dropped=1·MISSING이며, 보존하지 않은 같은 초과 원문을 다시 주면 dropped=2입니다. dropped raw의 dedup을 증명한다고 해석하지 않습니다.
- **31분×128개 = 3,968개 입력:** 최종 **30버킷·3,840 snapshot·수신시각 항목 30개**. 이 작은 원문 fixture의 Python raw string 합계는 668,160바이트이며 전체 프로세스 RSS 측정은 아닙니다. 첫 분이 퇴출된 뒤 과거 read는 MISSING, 같은 퇴출 원문을 재전달해도 bucket을 부활시키지 않습니다. 최신 분은 정상 128 proxy를 반환합니다.
- **epoch/recovery:** 새 inert instance의 prior observation 복구에서 raw bucket/receipt dict는 비어 있고, 연결도 복구하지 않습니다. 동일 instance의 재연결 raw 정리는 `_loop()`의 clear 구간(`binance_ws.py:279–282`)을 정적으로 확인했습니다. 실제 loop·WS·thread는 실행하지 않았습니다.

## 실행·증거

명령: `.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/qa_v4_probe.py` → **exit 0, 7개 probe 그룹 완료**. 위 예외 반례는 의도적으로 기록하는 finding이므로 exit 0을 제품 전면 통과로 읽으면 안 됩니다. 실행 전체 pytest·DB 통합 검사는 하지 않았습니다.

- `qa_v4_pinned_source.json`: ZIP 해시와 안전한 TEMP 추출 경로.
- `qa_v4_probe.py`: 작성자 테스트를 import하지 않는 독립 probe.
- `qa_v4_raw.json`: 원문·변조 payload·시점·정상 출력과 예외·전체 memory fixture 원문·소스 해시. SHA **`c34575586687b116ad0f95c62980e4eadda212cdbf3e400e3d7a358e7dd90d7b`**.

safe-probe: 생성자는 URL 값과 메모리 lock/dict/Event만 만듦을 직접 읽었습니다. imports는 TEMP의 pinned source에서만 했고 source 329파일 해시가 전후 동일합니다. audit hook은 DB 파일·SQLite·socket·subprocess를 금지하고 쓰기는 `qa_v4_*`만 허용했습니다. `Thread.start`도 금지 함수로 교체했습니다. 금지 동작 시도 0, thread 목록 전후 동일입니다. 기존 `qa_probe.py`·`qa_raw.json`·`qa_results.md` 해시 불변이며 역사 A/B 산출물은 수정하지 않았습니다. Legacy identity 보존은 lead의 별도 검증 소유로 중복 실행하지 않았습니다.
