---
type: reference
title: 데이터 생명주기 맵 (무한증식 방지 현황)
updated: 2026-06-06
source: AB-0011 OBSERVE (data_rollup.py + bot.py 배선 실측)
---

# 📦 데이터 생명주기 — 무한증식 방지 현황 (MISSION 기둥2)

> AB-0011 검증 결론: **주 증식원(active_log)은 이미 자동 prune으로 bounded.** 새 rotation 불필요.

## 분류

| 카테고리 | 파일 | 증식 제어 | 상태 |
|---|---|---|---|
| **자동 prune (bounded)** | `entry_decisions.jsonl`(59M) · `shadow_trades.jsonl` · `reports/trade_journal.jsonl`(12M) | `data_rollup.run_daily_rollup` — retain **14일**(`CRYPTO_ROLLUP_RETAIN_DAYS`) + gzip 아카이브 + atomic 재작성. **bot.py `_data_rollup_loop` 데몬 자동 실행**(매일 1회 멱등). 소비처 window-aware(>14일 미사용). | ✅ 해결 |
| **SSOT 보존(아카이브만)** | `data/trade_log.json` | 자가발전 진실원 → prune X, critical_backup 아카이브만 | ✅ 의도된 보존 |
| **압축됨(가역)** | `data/backups/**` · `*.backup_*` | `scripts/aibrain_housekeeping.py --apply` gzip(2026-06-06, 13.4MB) | ✅ |
| **재생성가능** | `data/backtest_cache/**`(109M) | 과거 캔들 캐시. 무한증식 아님(신규 심볼/TF 백테 시만). backtest.py reader가 `.jsonl` glob만 → .gz 미지원(압축하려면 reader 갱신 선행) | 🟡 보류 (AB-0018) |
| **⚠️ 미prune (잠재 증식)** | `response_log.jsonl`(11M) · `ai_native_entry_params.jsonl`(21M) | data_rollup prune 목록에 없음. 11일+ 과거 누적 확인. 소비처 "most recent"(window)로 보이나 learning-adjacent | 🔴 AB-0017 (codex-gated) |

## 결론
- **active_log 무한증식 = 이미 통제됨**(data_rollup 14일 retain, 자동). 주인님 "무한증식 방지" 핵심 우려는 기존 코드가 해결 중.
- 남은 정밀 작업: response_log/ai_native_entry_params를 같은 prune에 **안전 추가**(AB-0017, learning_loop라 Codex+Quant) + backtest_cache .gz reader(AB-0018, 선택).

## 운영 메모
- retain 조정: `.env CRYPTO_ROLLUP_RETAIN_DAYS` (기본 14).
- 백업 압축 주기 실행: `python3 scripts/aibrain_housekeeping.py --apply`.
- 인벤토리: `python3 scripts/aibrain_housekeeping.py --report-json aibrain/state/data_inventory.json`.
