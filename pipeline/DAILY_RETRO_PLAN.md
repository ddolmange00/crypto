# 일일 자동 매매 회고 루틴 — 설계 계획 (2026-06-08)

> 5개 read-only researcher 실측(net-R SSOT·분석CLI·aibrain·스케줄링·거버넌스) 기반.
> **원칙: 새로 만들지 말고 엮어라.** 분석 자산 대부분이 이미 존재 — 회고는 오케스트레이션+스케줄+회고레이어.
> **거버넌스: observe/advisory 고정.** 파라미터 자동변경 금지(P7 승인 경유).

## 0. 한 줄 결론

이미 있는 것: net-R SSOT(`position_reconstructor`) · 일일리뷰 엔진(`daily_self_review`, **CLI 전용·미스케줄**) · 개선제안기(`improvement_proposer`) · 자동 데몬(`data_rollup`·`weekly_review`) · ~20개 진단 CLI(cohort/per-engine/early-exit/mfe/funnel/p4/calibration/ledger/paired).
**부족한 것 = (1) 일일 자동 트리거 (2) 진단들을 하나로 엮는 회고 aggregator (3) 회고 내러티브+제안→backlog 브리지 (4) 정합성 버그: `daily_self_review`가 venue 미필터로 paper+testnet 혼합.**

## 1. 아키텍처 — 2레이어 분리

```
[A] 결정론적 데이터/리포트 레이어  (봇 데몬, KST 리셋 직후)
     reconstruct_positions(venue=paper) → reports/daily_review/<date>.{json,md}
     + 진단 섹션 엮기(aggregator)
            │
            ▼
[B] 회고(reflective) 레이어  (선택: Gemini/aibrain LOOP)
     A의 리포트를 읽고 → "무엇이 통했나/안 통했나/원인가설/다음 씨앗" 내러티브
     → aibrain JOURNAL 기록 + 제안을 AB-#### backlog(승인필요)로
```
A는 숫자(진실), B는 해석(회고). 분리해야 LLM이 죽어도(=project_llm_saturation) A는 계속 돈다.

## 2. 일일 회고 리포트 구성 (각 섹션 = 기존 도구 재사용)

| # | 섹션 | 재사용 모듈 | 비고 |
|---|---|---|---|
| 0 | 헤더·데이터건강 | `crypto_ledger_audit` · `paired_trade_status` | KST날짜·venue=paper·LLM액션 가용여부·주의(funding 미반영/KST02-06 thin/n<30 관찰) |
| 1 | 성과(net-R) | `position_reconstructor.clean_stats` (venue=paper) | n_closed·WR·total_net_pnl·avg_net_r·PF·best/worst |
| 2 | 자산곡선/DD | `growth_metrics` (TWR/underwater vs BTC) | 현재 대시보드만 — 리포트에 표면화 |
| 3 | 엔진별 엣지 | `cohort_performance_report --by engine --venue paper` · `per_engine_edge` | net-R·PF·fee_drag·95%CI (n<30=관찰표시) |
| 4 | 청산 품질 | `analyze_early_exit`(capture/post-exit drift) · `analyze_mfe_path`(giveback/reach/enforce_ready) | 0608 exit-gate 진단 엔진 — 상시화 |
| 5 | 진입 퍼널 | `signal_block_funnel` | 게이트별 차단수 vs 체결 |
| 6 | LLM 관리 가치 | `p4_counterfactual_analytics` (review-only) | + 액션 가용성 |
| 7 | conviction 캘리브 | `confidence_calibration` (AUC/Spearman) | 메모: AUC≈0.49 무변별 — 추세 추적용 |
| 8 | 학습 준비도 | `paired_trade_status` · `activation_readiness` | observe→enforce 게이트 읽기전용 |
| 9 | 이상징후→제안 | `improvement_proposer`(개조) | loss_streak/killswitch/hold_ratio/llm_fallback → AB후보 |
| 10 | 회고 내러티브 | [B]레이어 LLM | 통한것/안통한것/원인/다음씨앗 → JOURNAL |

## 3. 만들 컴포넌트 (얇게)

- **C1 (정합성 수정, 우선):** `engine/learn/review/daily_self_review.py`의 `reconstruct_positions(trades)`(≈line 180·615)에 `venue=resolve_active_venue()` 주입 → paper/testnet 혼합 제거. ⚠️ **codex_required(리뷰·학습데이터 경로)** — Codex+Quant 검증 후 적용.
- **C2 (aggregator, read-only):** `scripts/daily_retro.py` — `generate_daily_report` + §2~§8 진단들을 호출해 `reports/daily_review/<date>_retro.{md,json}` 한 장으로 묶음. **새 분석 0**(기존 함수 호출만). 수동 실행부터 검증.
- **C3 (스케줄러):** `bot.py` 데몬 `_daily_retro_loop` — `self_evolution_scheduler`의 멱등 패턴(디스크 KST last-run + 부등호 게이트 + fail-soft) 복제. `CRYPTO_DAILY_RETRO_ENABLED`/`_INTERVAL_SEC`. KST 리셋 후(예 ≥02:10) 전일자 1회.
- **C4 (회고 레이어, 선택):** A 리포트 → Gemini(SCENARIO/리뷰 역할, 쿼터부활) 또는 aibrain LOOP가 내러티브 생성 → JOURNAL. LLM 실패 시 결정론 리포트만(폴백).
- **C5 (제안 브리지):** `improvement_proposer` 출력 → **frozen REGISTRY 아닌 aibrain `AB-####` frontmatter**(tag: engine-evolution, "자동적용X·승인필요" 배너) → `aibrain_validate_state.py --fix-status`. ⚠️ `_from_engine_underperform`의 "default OFF" 제안은 **CHARTER default-OFF 금지와 충돌 → 제거/무력화**.
- **C6 (전달, 선택):** `daily_self_review --telegram` 경로 재사용해 텔레그램 일일 요약(게이트).

## 4. 스케줄링 방식 비교

| 방식 | 장점 | 단점 | 권장 |
|---|---|---|---|
| **A. bot.py 데몬 스레드** | 인프로세스·라이브컨텍스트·in-repo 게이트·**승인경계 안넘음** | 봇 켜져있을 때만 | ✅ **결정론 리포트 기본** |
| B. system cron/launchd | 봇 uptime 무관 | **APPROVAL 경계 넘음**·외부·env주입 필요 | uptime독립 필요시만(승인) |
| C. Claude Code scheduled task | LLM 회고까지 자동 | headless Claude 의존 | ✅ **회고 레이어[B] 후보** |
| D. aibrain /loop | 자율 OODA에 자연 통합 | 현재 수동 기동 | [B] 대안 |

→ **권장 조합: A(숫자 리포트) + C 또는 D(LLM 회고).** 둘 분리.

## 5. 거버넌스 가드 (불변)

- **observe/log/propose만.** `run_daily_cycle(dry_run=False)`·`weapon_weights.json` 쓰기·파라미터 변경 **금지**.
- 제안은 backlog/JOURNAL로만. enforce/승격 = 소유자+Codex+Quant(P7), 한 번에 하나.
- **충분성 게이트:** n≥30 + 95%CI가 0 안 걸칠 때만 제안 강도↑. 단일일 표본은 "관찰".
- venue=paper(메인넷가격) 고정. 저TF testnet net-R 신뢰 금지. funding 미반영 명시.

## 6. 구현 단계 (관문)

| Phase | 내용 | 검증 | 롤백 | codex |
|---|---|---|---|---|
| R0 | C1 venue 정합성 수정 | pytest + cohort 수치 일치 | git revert | **필수(safety+quant)** |
| R1 | C2 aggregator(수동) | 리포트 산출·수치 SSOT 일치 | 파일 삭제 | 선택 |
| R2 | C3 봇 데몬 스케줄 | 멱등 1회 발화·재시작 중복X | `CRYPTO_DAILY_RETRO_ENABLED=0` | 선택(데몬) |
| R3 | C5 제안→AB 브리지 | AB frontmatter 유효·validate_state | 브리지 비활성 | **필수(학습루프)** |
| R4 | C4 회고 LLM + C6 텔레그램 | 폴백 동작·시크릿 미노출 | provider/telegram OFF | 선택 |

각 Phase 완료 = 변경파일+테스트+수치근거+session_result.

## 7. 대표님 결정 필요 (4)

1. **스케줄 방식:** A 봇데몬(권장) / B cron(uptime독립,승인) / C Claude scheduled(LLM회고).
2. **회고 LLM 레이어 시점:** 지금(Gemini) vs 결정론 먼저(LLM 포화 안정화 후). 권장=결정론 먼저, 회고는 Gemini 선택.
3. **텔레그램 일일 푸시:** on/off + 시각.
4. **발화 시각:** KST 02:10(리셋직후, 전일 데이터) 기본 — 확정 여부.

## 8. 비고 — 확인된 한계와 개선방안

- **funding 비용 net-R 미반영**(researcher 확인): 회고는 명시 표기, 정식 반영은 별도 IMP(데이터 소스 필요).
- **C1 venue 혼합**은 기존 일일리뷰의 잠재 정합성 결함 — 회고 도입 전 선수정 권장.
- LLM 액션 데이터가 최근 희소할 수 있음(봇 LLM 다운 이력) → 회고는 "데이터 가용성"을 먼저 보고.

---

## 9. 회고록(memoir) 확장 — 매매별 + 차트 + Claude 저작 (2026-06-08, 대표님 요청)

### 9-1. 요구사항
매매별 회고록(진입이유·잘한점·못한점·발전방향) + 그 시점 캔들차트에 지지/저항·SL/TP 시각화 +
**분석/계획 저작은 로컬LLM 아닌 Claude** + KST 오전 10~11시 루틴 + 알림/눈 확인.

### 9-2. 해결된 사실(researcher 3 + 실측)
- **Join spine = `trade_log opener.id`** (= CleanPosition.opener_id = mfe_path/response_log/ai_native_actions의 pair_id), entry는 `decision_id`. `analyze_mfe_path.py`가 검증한 join.
- **데이터 팩 조립기 `scripts/daily_retro_pack.py` 구현·검증 완료** — 4일치 실행, **17/17 매매 전 필드 join 100%**(conviction/bases/context/SL/TP/exit_reason/mfe/giveback/net-R/mgmt). 출력 `reports/daily_review/<date>/pack.json`. venue=paper 고정. read-only.
- **차트:** matplotlib/mplfinance/PIL/pandas 전부 설치됨 → **mplfinance PNG**(진입~청산 캔들 + entry/SL/TP 선 + `key_levels` 지지/저항). 과거 캔들 = `binance_live_client.get_klines_range`(공개 klines, read-only 허용).
- **⛔ 스케줄링 핵심 발견:** Claude Code는 **네이티브 스케줄러 없음**(`schedule`스킬·`scheduled-tasks`MCP·`CronCreate` 전부 이 환경 부재 확인). `.claude/scheduled_tasks.lock`=세션락(무관). → "매일 10시 Claude" = **외부 system cron이 `claude -p`(headless) 호출**. 단 ① **cron 활성화 = APPROVAL 경계(대표님 승인)** ② headless `claude -p` 인증(구독 로그인 vs ANTHROPIC_API_KEY) 미검증.
- **알림:** 텍스트 전송로만 존재(`daily_self_review._send_telegram`, `TelegramCommandBot.send`). **sendPhoto/sendDocument 없음** → 추가 시 multipart 헬퍼 필요(+신규 알림은 APPROVAL 경계 가능). 기본=텍스트 요약 + 산출물 경로/링크.
- **눈 확인 산출물:** `reports/daily_review/<date>/index.html`(차트 임베드) 자체완결 HTML. (선택) V3 :9101 대시보드 카드(크로스레포 = 별건).

### 9-3. 컴포넌트 (✅=완료)
- ✅ **M1 데이터 팩** `scripts/daily_retro_pack.py` (read-only, 검증완료)
- ⬜ **M2 차트 렌더러** `scripts/render_trade_charts.py` — 팩의 매매별 entry/SL/TP + key_levels로 mplfinance PNG (read-only, public klines). **승인 불필요 → 다음 구현**
- ⬜ **M3 HTML 리포트** — 팩 + 차트 + (Claude 저작 전이면 빈) 회고 슬롯 → `index.html` (승인 불필요)
- ⬜ **M4 Claude 저작 레이어** — Claude(서브에이전트 매매당 병렬)가 팩+차트 읽고 매매별 회고+일일계획 작성 → HTML/MD 채움. 트리거: (a)외부 cron `claude -p`(승인) / (b)대표님이 여는 인터랙티브 세션 / (c)aibrain 루프
- ⬜ **M5 스케줄** KST 10:30 — **대표님 승인 필요**(cron). 대안: bot.py 데몬은 *데이터/차트*(M1-M3)만 생성하고 Claude 저작(M4)은 분리 트리거
- ⬜ **M6 알림** 텔레그램 텍스트 요약+경로 (신규 sendPhoto는 승인 검토)

### 9-4. 거버넌스
M1-M3=read-only 안전. M4 회고=observe/advisory(제안은 backlog AB로, 자동 파라미터 변경 X). M5 cron·M6 신규알림=APPROVAL 경계 → 대표님 결정.

### 9-5. 대표님 결정 필요
1. **Claude 저작 트리거(M4/M5):** 외부 cron `claude -p` 자동(승인+headless 인증 셋업) vs 반자동(봇이 데이터/차트 매일 생성 → 대표님이 트리거/세션에서 회고) — 권장: **먼저 반자동**(M1-M3 자동 + M4 수동 트리거)으로 품질 확인 후 cron 승격.
2. **알림:** 텍스트만(기본·승인불요) vs 차트 PNG 첨부(sendPhoto 추가).
3. **시각:** KST 10:30 확정 여부.

### 9-6. 뉴스 연계 — 매매별 뉴스-의사결정 분석 (대표님 강조, 2026-06-08)

**요구:** 매매별로 진입/보유/추매/익절 판단을 **그 시점 뉴스와 엮어** 세밀히 분석(예: 물렸을 때 뉴스 보고 홀딩→손절 / 뉴스 근거 추매·불탔다 / 익절권 뉴스로 홀딩). 회고가 끝이 아니라 **다음 발전의 토대 자료**가 되도록.

**⛔ 실측된 전제 결손:**
- 뉴스 API 키 전부 unset → 봇이 뉴스 0건 수집(`macro_metrics.news_sentiment` 전부 null).
- 뉴스가 매매별 디스크 기록 없음(entry_decisions/trade_log/journal/response_log 어디에도).
- 관리 LLM 컨텍스트에 뉴스 미주입.
- 과거 매매 뉴스 **소급 불가**(키 없음 + 무료 뉴스API는 최근만 조회). → 뉴스 회고는 **forward-only**.

**뉴스 전략 (forward):**
- **N0 (선결·대표님):** 뉴스 소스 활성 — CryptoPanic 무료 키 권장(crypto 특화) → `.env`에 `CRYPTOPANIC_API_KEY`(=APPROVAL 경계, 대표님 승인). 없으면 뉴스 섹션은 "데이터 없음"으로 비활성.
- **N1 (진입 뉴스 기록):** entry 시점 `social_events`+`news_sentiment`(심볼 관련 headline+sentiment+ts)를 decision에 함께 로깅(신규 `data/news_log.jsonl` 또는 entry_decisions context 확장, record-only·fail-soft). codex_optional(로깅).
- **N2 (보유구간 뉴스 + 관리주입):** 포지션 보유 중 심볼 뉴스 이벤트를 position에 타임스탬프로 기록 + 관리 LLM 컨텍스트에 뉴스 주입 → 관리 `reasoning`이 뉴스를 인용 가능(=물렸을때/익절권 뉴스 판단의 진짜 근거 기록). **codex_required(관리경로·learning).**
- **N3 (메모아 뉴스 섹션):** 회고록 매매별로 "진입뉴스 / 보유중 뉴스이벤트 / 관리판단 vs 뉴스 / 결과" 서술. 뉴스 없으면 "뉴스 데이터 없음(소스 활성 일자)" 명시.

**every-trade 원칙:** 회고록은 **모든 매매**에 (차트 이미지 + 진입이유·잘한점·못한점·발전방향 + 뉴스 연계)를 포함. M4는 매매당 서브에이전트 병렬로 이 형식을 저작.

**토대화:** 각 매매의 "발전방향"은 backlog AB 후보(근거=데이터+뉴스+차트)로 적재 → 다음 업데이트의 입력. observe/advisory(자동변경 X).

### 9-8. Codex 설계검수 반영 (2026-06-08, xhigh)
- **반영함:** 정량 패널(R분포·최대연속손실·KST세션별·fee-drag) + 관리액션 효과표(실행률·observe) → daily_retro_pack 집계 + html 패널. "edge 부재 실증"(n=17)→"관측 후보" 표현 완화.
- **defer (다음 enhancement — cross-day 인프라 필요):**
  - ⭐ **반복실수 추적표** (mistake_id/count/last_seen/status, cross-day ledger) = "측정가능 발전"의 핵심. 회고 교훈이 다음날 반복됐는지·제안 채택/효과 추적. → 별도 AB 후보(자가발전 키스톤).
  - 안 한 매매/차단 기회비용(signal_block_funnel join) · 진입계획 vs 실제 표 · context factor heatmap.
- **표현 가드(M4 프롬프트 보강 필요):** 저TF 개선안은 "백테 검증" 금지 → "paper/testnet observe cohort"로. enforce 후보 문장엔 "observe-only/n≥30/Codex/승인 전 금지" 고정 prefix.

### 9-7. 뉴스 소스 결정 + 외부소스 검수 (2026-06-08)
**방향 (A) 확정:** 뉴스를 봇의 실제 판단 입력으로(관리 LLM 주입) + 결정과 동시 기록 → 회고가 *실제 참고 뉴스* 분석. forward-only(켜는 시점부터, 과거 소급 X·날조 X). **소스 = Finnhub(키) + 직접 RSS(무키) 조합.**

**소스 스택:**
- **Finnhub(무료키, 60/분, 기관급)** = 1차 키 소스. `GET /api/v1/news?category=crypto&token=` (스키마는 키 발급 후 라이브 1콜로 확정 — JS docs라 WebFetch 미확정).
- **직접 RSS(Coindesk/Cointelegraph/Decrypt, 무키)** = 권위 백본, 쿼터 0(`feedparser` 기존).
- **cryptocurrency.cv(무키 GET, 보조)** — sentiment/entity 보너스, 단 untrusted·보조용.

**cryptocurrency.cv 8종 위협 검수 결과:**
- ✅ 사용 가능 형태 = **호스팅 무키 GET(`/api/news`,`/api/rss`)만** (코드 설치 0). exfiltration 없음(무키), env/destructive/obfuscation N/A(코드 미실행).
- ❌ **MCP/SDK/npm 설치 금지**(supply-chain — 불필요).
- ⚠️ **prompt-injection**: 뉴스 본문(200+ 소스 집계)이 관리/회고 LLM에 주입되므로 *모든 소스 공통* 위험 → **N2는 뉴스 텍스트를 untrusted로 sanitize, 절대 지시문으로 해석 금지**(codex_required 관리경로).
- ⚠️ 단일 메인테이너 무료서비스 + 100/일 한도 → **보조용**(주력은 Finnhub+RSS), 단독 의존 금지.
- 판정: **보조 소스로 keyless GET만 채택, MCP/SDK reject.**
