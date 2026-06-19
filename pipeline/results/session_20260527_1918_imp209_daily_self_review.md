# Session 2026-05-27 19:18 — IMP-209 일일 자가검토 시스템 도입

## 작업 목표

주인님 요청: "매일 그날 거래내역 보고 검토해서 자가발전할 수 있는 시스템으로 만들어줘".

CRYPTO_PROJECT 의 5개 데이터 소스 (`trade_log.json` / `ai_native_actions.jsonl` / `ai_native_entry_params.jsonl` / `kill_switch.json` / `trade_journal.jsonl`) 를 통합하여 **하루 단위 진단 + 개선 제안 자동 생성** 모듈을 추가.

자동 적용 (REGISTRY 자동 쓰기 / 정책 자동 변경) 은 **하지 않음** — 주인님 수동 검토 후 결정 (Phase 6 BLOCKED 정책 준수).

## 변경 파일 (신규 4개)

| 파일 | LOC | 역할 |
|---|---|---|
| `engine/learn/review/daily_self_review.py` | 388 | 데이터 수집 + 엔진별/LLM/entry_param 분석 + anomaly 감지 |
| `engine/learn/review/improvement_proposer.py` | 335 | DailyReport → Improvement 변환 + Telegram/Markdown/REGISTRY 포맷터 |
| `scripts/daily_self_review.py` | 170 | CLI 진입점 (`--date`, `--json`, `--markdown`, `--save-report`, `--llm`, `--telegram`) |
| `tests/test_daily_self_review.py` | 245 | 단위 테스트 20건 |

**기존 파일 수정 0건.** `bot.py` daemon 통합은 별도 follow-up IMP 로 분리 (default OFF env 토글 적용 시).

## 핵심 변경 요약

### 1. 데이터 수집 ([engine/learn/review/daily_self_review.py](engine/learn/review/daily_self_review.py))

- `collect_day_metrics(date_kst)` — 그날 closed pair 통계 (n_opened, n_closed, win_rate, best/worst, total_pnl)
- `analyze_engines(closed)` — 엔진별 n_trades / win_rate / total_pnl / PF (NaN/Inf 보호)
- `analyze_ai_native_actions(date_kst)` — LLM action 분포 + avg_confidence + fallback ratio
- `analyze_entry_params(date_kst)` — entry param 결정 + applied ratio + LLM unavailable
- `detect_anomalies(...)` — 5종 anomaly: loss_streak / kill_switch / hold_ratio / llm_fallback / engine_underperform

### 2. 개선 제안 ([engine/learn/review/improvement_proposer.py](engine/learn/review/improvement_proposer.py))

- `propose_improvements(report) -> list[Improvement]` — anomaly별 dispatch + overall metric 메타 제안
- 각 Improvement 는 `category / title / rationale / direction / expected_effect / phase / priority` 7요소 포함 (CLAUDE.md §0-E)
- 3종 포맷터: `format_for_telegram` (4000자 이내), `format_for_markdown` (상세 6섹션), `format_for_registry` (REGISTRY 등재용)

### 3. CLI ([scripts/daily_self_review.py](scripts/daily_self_review.py))

```
python3 scripts/daily_self_review.py                          # 콘솔 (어제 자동)
python3 scripts/daily_self_review.py --date 2026-05-26 --save-report
python3 scripts/daily_self_review.py --json
python3 scripts/daily_self_review.py --markdown
python3 scripts/daily_self_review.py --propose                # 개선 제안만 REGISTRY 포맷
python3 scripts/daily_self_review.py --llm                    # LLM pairwise 복기 추가
python3 scripts/daily_self_review.py --telegram               # default OFF — 명시 시에만
```

저장 경로: `reports/daily_review/YYYY-MM-DD.{json,md}`.

## 실행한 테스트와 결과

### 단위 테스트 (신규)
```
$ python3 -m pytest tests/test_daily_self_review.py -v
20 passed in 0.03s
```

### 전체 회귀
```
$ python3 -m pytest tests/
2191 passed, 1 warning in 33.36s
```

회귀 0건 (이전 2156 → +35 = 신규 20 + collected items 추가).

### 실데이터 Smoke Run
```
$ python3 scripts/daily_self_review.py --date 2026-05-26 --save-report
```

산출:
- `reports/daily_review/2026-05-26.json` (18 KB)
- `reports/daily_review/2026-05-26.md` (2.5 KB)

진단 결과 (2026-05-26):
- 진입 18건 / 청산 22건 / win_rate **31.82%** / total_pnl **-0.0266%**
- Best: XRPUSDT Scalp3m +0.7433% (TP2_HIT)
- Worst: ETHUSDT Scalp3m -0.3413% (HARD_SL_HIT)
- 엔진 1위 Day15m (WR 66.67%, PF 1.953) — 잘 작동
- 엔진 부진 Breakdown / TrendPullback / Day5m — 1일 표본
- AI Native 35건 (HOLD 24 / TIGHTEN_SL 11) avg_conf 0.575
- Entry param 결정 2122건 / applied 1892 (89.2%) / LLM unavailable 203
- **🚨 Anomaly**: 연속 7 손절 감지 (임계 3 — critical)
- **ℹ️ Anomaly**: 엔진 'Breakdown' WR 0% (n=3)

자동 생성 개선 제안:
1. [P1] 연속 손절 7건 — 일일 cooldown 도입 검토 (Phase 5, V2 risk_governor 이식 권장)
2. [P2] 엔진 'Breakdown' 단기 부진 — 1주 누적 후 재검토 또는 default OFF

## 아직 찝찝한 부분

1. **본 모듈은 진단만, 자동 적용 X** — Phase 6 BLOCKED 정책 준수. 다만 향후 Bayesian threshold (IMP-C4) 와 결합 시 자동 grade cutoff 조정이 가능할 수도 있으나, 30+ paired trade 누적 후만.
2. **bot.py daemon 통합 미진행** — 별도 follow-up. 현재는 cron 또는 수동 호출 필요.
3. **LLM pairwise 복기 (--llm)** 는 기존 `engine/learn/review/llm_trade_reviewer.py` 호출 — Ollama 가용성 의존.
4. **entry_params analytics 가 2122건 / 1일** — `data/ai_native_entry_params.jsonl` 의 stale `cpv-...` broker id 정리 작업 (별도 P0) 진행 권장.

## 운영 전에 확인해야 할 점

1. **cron 등록 검토** — KST 매일 02:00 또는 09:00 자동 실행 시:
   ```
   0 2 * * * cd /Users/ljm/CRYPTO_PROJECT && python3 scripts/daily_self_review.py --save-report >> /tmp/daily_review.log 2>&1
   ```
2. **reports/daily_review/ 디스크 사용량** — 일일 약 20 KB → 1년 약 7 MB. 1년 후 archive 결정.
3. **Telegram 발송 활성 시** — `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` 필요. `--telegram` 옵션 명시 시에만 전송.
4. **개선 제안 등재 절차** — `--propose` 출력 → 주인님 검토 → 적절한 IMP 번호로 REGISTRY.md 미분류 대기 섹션 수동 추가.

## Phase 영향

- **Phase 3 (ACTIVE / PARTIAL)** — 직접적 evidence 누적 가속은 아니지만, 다음 작업의 진단 도구 제공 → 의사결정 속도 ↑.
- **Phase 6 (BLOCKED)** — 자동 정책 조정의 토대. 30~50 paired trade 누적 후 본 모듈의 진단을 `engine/risk/risk/bayesian_threshold.py` 로 자동 적용 검토 가능.

## Applied Now

- `engine/learn/review/daily_self_review.py` 신규
- `engine/learn/review/improvement_proposer.py` 신규
- `scripts/daily_self_review.py` 신규
- `tests/test_daily_self_review.py` 신규 (20 PASS)
- `reports/daily_review/` 디렉터리 신설
- 실데이터 2026-05-26 smoke run 완료

## Deferred

| 작업 | 사유 / 트리거 |
|---|---|
| `bot.py` daemon 통합 (KST 02:00 자동) | 별도 follow-up IMP (default OFF env 토글 검토) |
| LLM 패턴 분석 (Ollama 자체 다일치 trend) | `--llm` 옵션은 있으나 default OFF. 향후 trend 추출 함수 추가 검토 |
| 주간/월간 집계 (`--weekly`, `--monthly`) | 일일 안정화 후 |
| REGISTRY 자동 등재 | Phase 6 BLOCKED 해제 후 |
| Telegram daemon 통합 | 사용자 결재 후 |
