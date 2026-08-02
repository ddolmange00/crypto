# Replay 백테스트 런북 — 새 컴퓨터 이식·즉시 실행 (2026-08-02)

> 대표님 결정: 백테스트 실행은 새 컴퓨터 구입 후. 이 문서 = 그날 터미널에서 위에서부터
> 순서대로 실행하면 끝나는 완결 절차. 코드는 전부 커밋돼 있고(transport 사전파싱 캐시 포함),
> 빠진 것은 "실행"뿐이다.

## 0. 옮길 것

| 대상 | 방법 | 비고 |
|---|---|---|
| 코드 | git clone (원격 ddolmange00/crypto) | 전부 커밋됨 — 이것만으로 충분 |
| `data/replay/datasets/` | (선택) 통째 복사 | 안 옮겨도 됨 — §1 빌드가 아카이브에서 재다운로드(이어받기 지원) |
| `data/replay/batches/`·`strategy_history/` | (선택) 복사 | 기존 성적표·변천사 보존용 |

## 1. 데이터셋 준비 (다운로드만 — 공개 아카이브, 키 불필요)

```bash
cd CRYPTO_PROJECT
# 5년 창(2021-08~2026-07): metrics 시리즈 2020-09부터 존재 실측 — 전 구간 커버 확인됨
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.replay.dataset --symbol BTCUSDT --end 2026-07-30 --days 1825
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.replay.dataset --symbol ETHUSDT --end 2026-07-30 --days 1825
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.replay.dataset --symbol SOLUSDT --end 2026-07-30 --days 1825
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.replay.dataset --symbol XRPUSDT --end 2026-07-30 --days 1825
```
- 심볼당 ~2.4만 파일·~370MB. 중단돼도 재실행하면 받은 파일은 재사용(skip_existing).
- 12개월 축약판이 필요하면 `--days 365`(기구축 4종은 이 창 — manifest가 digest 로 식별).
- bookTicker 는 이 창에서 아카이브 미발행 → 자동으로 모델북(1bp 보수) 폴백, 성적표에
  `MODELED` 명시. 정상이다.

## 2. 첫 실행 = 최적화 동일성 검증 (필수 — 가장 먼저)

transport 사전파싱 캐시(`5b50d133`)는 replay 테스트 120건 PASS 상태지만, **풀런
byte-identical 프로브는 실행 보류 중**(로컬 렉 금지로 중단). 새 컴 첫 작업으로 이것부터:

```bash
PYTHONPATH=00_auto_trade/src python3 - <<'EOF'
import json, time
from pathlib import Path
from auto_trade.replay.driver import run_replay
runs = Path("data/replay/verify_runs")   # 격리 store — 기존 runs 는 건드리지 않는다
t0 = time.monotonic()
r = run_replay('data/replay/datasets/BTCUSDT_2026-07-01_2026-07-30_3c5a186bee3f', runs_root=runs)
new = r.as_document()
old = json.load(open('data/replay/runs/replay-3f5f31eb120629d2/report.json'))
print("소요(s):", round(time.monotonic()-t0), "| run_id 동일:", new['run_id']==old['run_id'])
print("economics 동일:", new['economics']==old['economics'], "| funnel 동일:", new['funnel']==old['funnel'])
EOF
```
- 셋 다 True + 소요가 종전(~26분)보다 크게 짧아야 채택 확정. False 가 하나라도 나오면
  `5b50d133` revert 후 원인 조사(성적표 신뢰가 속도보다 우선).
- (기존 runs 를 안 옮겼으면 비교 기준이 없다 — 그 경우 같은 명령을 두 번 돌려 두 결과가
  동일한지로 갈음.)

## 3. 본 실행 — 전판 성적표

```bash
# 데이터셋 순차 × 전략 4청크 병렬 · step=5m(병목 실측 판정값 — 15m 은 8종 전멸시킴)
nohup bash scripts/replay/run_batch_pipeline.sh \
  data/replay/datasets/BTCUSDT_2021-*_2026-07-30_* \
  data/replay/datasets/ETHUSDT_2021-*_2026-07-30_* \
  data/replay/datasets/SOLUSDT_2021-*_2026-07-30_* \
  data/replay/datasets/XRPUSDT_2021-*_2026-07-30_* > /tmp/batch_5y.log 2>&1 &
tail -f /tmp/batch_5y.log
```
- 소요 추정치는 §2 실측으로 갱신(구 코드 로컬 280ms/틱 기준 5년 = 전략당 41h — 캐시 수술로
  큰 폭 단축 기대, 수치는 미확인이므로 §2 가 답을 준다).
- 산출 = `data/replay/batches/<dataset_id>__5m.json` + 전략 소스 스냅샷 + 변천사 원장 자동.

## 4. 결과 소비 (자동 — 손댈 것 없음)

- 데스크탑 앱 → 자동매매 → 보유 전략 → 전략 클릭: "백테스트" 슬롯(측정/진입0/판정불가
  3분류)·"변천사" 섹션이 batches·history 파일을 자동으로 읽는다.
- Replay Lab 화면: 결과 리포트에 전체 평균 + 시장 방향별(하락장 대비) + **연도별** 분해 표.
  실행 중엔 진행바(%·경과·예상 잔여).
- roster 재구성 판정 재료 = 심볼 4 × 5년 성적표(장세·연도 분해 포함). 임계 확정은 대표님 몫.

## 5. (대안) Kaggle 외부 실행 — 로컬을 아끼고 싶을 때

킷 완성 상태(`scripts/replay/kaggle/launch.py`): package → upload → bench(속도·funnel 동일성
프로브 겸용) → launch(벤치 ms/tick 으로 커널 분할 자동 산정) → pull(성적표 회수·병합).
계정 토큰 `~/.kaggle/kaggle.json` 필요. 캐글 CPU 실측 689ms/틱(캐시 수술 전) — 수술 후
벤치를 다시 떠서 판단. 12h/커널 제한 때문에 5년은 전략×기간 분할이 필요하며, 새 컴 성능이
충분하면 로컬(§3)이 더 단순하다.

## 부록 — 이번 세션까지 확정된 실측 사실

- step=15m 은 트리거 대기 900~4500s 전략 8종을 관측 0~5회로 전멸시킨다(라이브는 30s
  케이던스 — L1 라이브 intent 1,397건 대조). **표준 step=5m.**
- 수급 계열(RF1/RF4/RF6/R_gex)은 BTC 에서 구조적 무발화(라이브 후보 4,776건 중 BTC 0건,
  BTC LSR 극단 미도달) — BTC 성적표의 후보 0 은 "판정불가(심볼 궁합)"이지 전략 결함이 아니다.
- 틱 비용의 97%는 transport 반복 파싱이었다(스택 덤프 실측) → 사전파싱 캐시로 수술,
  동일성 최종 검증만 §2 로 남음.
