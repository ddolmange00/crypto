# infra/notify — Telegram 알림 + 명령 봇 (완료보고서 · 엔진 대표 소개)

> ⚠️ 라벨 정정(2026-07-05 전면감사 P0-2): 본 파일 = **미러 스윕 완료보고서(감사 아카이브)** — 전향 작업계획(plan)이 아님. 신규 계획은 해당 10컴포넌트 `plan.md` 또는 `flow/SYSTEM_FLOW_MAP.md` Part D(로드맵) 소관.

> 미러 스윕 #20 leaf 완료(2026-06-22). engine 미러 = `engine/infra/notify/` (650 LOC, 3 파일).
> 자료조사·감사 = [research.md](research.md).
> **상태: ✅ 감사완료 — S0/S2=0. ⭐S1=1(token 로그 누수, Codex xhigh 재현) → 보완 완료 + 보안 게이트 fail-CLOSED 하드닝.**

---

## 1. 목적

**봇 ↔ 대표님 휴대폰 양방향 채널 — 알림(out) + 명령 원격제어(in).** review_optional 이나 **명령 봇이 kill-switch 토글을 노출**해 안전 경계 포함. 핵심:
1. **TelegramNotifier**(`telegram.py`) — 진입/포지션업데이트/청산/바이어스/이벤트/소셜쇼크 알림. `configured` 미설정 시 fail-safe no-op(실행 경로서 raise 금지).
2. **TelegramCommandBot**(`telegram_bot.py`) — long-poll 명령 디스패처. **chat_id allowlist 가 유일 인증 게이트**. 명령(handler)은 bot.py 가 주입.

**불변**: 알림 크래시가 매매/모니터 루프로 전파 0(전 호출부 try/except). 명령은 신규 주문 발주 0(status/kill-toggle/close-all/stop 만). token 은 로그/반환값으로 누수 0(#20 redaction). allowlist 빈값 → fail-CLOSED.

---

## 2. 구조도 (3 파일, 650 LOC)

```
engine/infra/notify/
├── telegram.py       (405)  TelegramNotifier — 알림 out. configured no-op 가드, 외부문자열 html.escape,
│                            _send_message(token redaction + no-raise 계약), broker-SSOT 우선 표시
├── telegram_bot.py   (240)  TelegramCommandBot — 명령 in. long-poll + chat_id allowlist(fail-CLOSED),
│                            _redact(token 마스킹), 고정 버튼판(IMP-294), poison-message 내성(offset 선행)
└── __init__.py         (5)
```

명령 등록(bot.py:520-543, handler 는 bot 측): start/help/bias/scan/positions/status/**kill/killoff/killall**/stop/stats/ai_status/gate_stats/policy_lab/**policy_enqueue**/diagnose/threshold_advice/review(s)/keyboard.

---

## 3. 핵심 알고리즘

### 3.1 TelegramCommandBot 디스패치 (chat_id fail-CLOSED 게이트)
`start_polling` → `_get_updates`(long-poll 30s) → `_dispatch`: ① `message or edited_message` ② `chat_id` 추출 ③ **`if not self._allowed_chat_id or chat_id != self._allowed_chat_id: return`**(빈 allowlist→전부거부, allowlist strip 저장으로 owner-lockout 방지) ④ 버튼라벨→명령 정규화 ⑤ handler 디스패치(예외 격리 + `_redact`). offset 을 dispatch 前 advance → poison-message 무한루프 차단.

### 3.2 TelegramNotifier 전송 (no-op·no-raise·no-leak)
`send_*` → `configured`(enabled+token+chat_id) 아니면 skip → `_format_*`(외부문자열 html.escape) → `_send_message`: try 안에서 Request 생성+transport, exc 별 분기, **모든 exc-bearing reason 을 `_redact`(token→"***")**, 광역 except 로 no-raise 계약 보장(malformed token InvalidURL 도 no-op 반환).

### 3.3 token redaction (#20 Codex S1)
token 은 url 에 f-string raw 삽입(`/bot{token}/`). scheme 없는 base→`ValueError(full-url)`, malformed token→`InvalidURL(token-path)` 가 token 을 예외 str 에 담아 raw 로깅 시 누수. → `str(value).replace(self._token, "***")` 가 전 로깅/반환 경로에서 마스킹(raw 삽입이라 단순 치환으로 완전 커버).

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa telegram 봇 알림/명령 보안 SOTA(Nova Quant: token=비밀·timeout·admin 원격제어) → research.md.
- [x] ② 구조매핑 — 2모듈(notifier/command-bot) + bot.py 명령 등록부(본 §2).
- [x] ③ 정밀감사 — 리드 2파일 전문 read + 명령별 동작/order-path 추적.
- [x] ④ 검수 — safety-reviewer 1렌즈(REFUTE) + **Codex xhigh 2축 REFUTE**(token 누수·kill 인증). ⭐Codex 가 self-stack "token 누수 이론상만" 을 REFUTE→S1 재현(CPython 3.9.6).
- [x] ⑤ 보완 3건 — token redaction(양 모듈)·fail-CLOSED allowlist+strip·no-raise 계약 복원.
- [x] ⑥ 재검수 — pytest 22 PASS(notify, 회귀테스트 4 포함) + 85 PASS(position_monitor/pipeline 소비처) + import OK.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #20.

---

## 5. 감사보고서 (S0~S3)

**결론: S0=0 · S2=0.** ⭐**S1=1(token 로그 누수) → 수정 완료.** 명령 order-path 누수 0·kill 우회 0·allowlist 우회 0·injection 0·crash 전파 0.

### ⭐ S1 — token 로그 누수 (Codex xhigh 재현, 수정 완료)
self-stack(safety-reviewer)이 "token 누수 이론상만" 으로 판정 → **Codex 가 독립 REFUTE 로 실재현**: scheme 없는 api_base→ValueError(full-url), malformed token→InvalidURL(token-path) 가 raw 로깅 시 token 누수. **이 캠페인 최고가치 패턴**(self-stack 맹점을 독립 2차 모델이 적발, #12 ratchet-SL·#13 preset_safety·#15 weapon_weight 에 이어 5회째). 수정=양 모듈 `_redact` + 회귀테스트(Codex repro 그대로 재현·마스킹 단언).

### ⭐ 보안 게이트 하드닝 (fail-CLOSED)
chat_id allowlist = kill 토글의 유일 게이트인데 class 자체엔 빈-allowlist 가드 부재(production 은 bot.py:337 의존). → strip 저장 + `not allowlist→거부` 로 class-level fail-CLOSED(owner-lockout 도 동시 수정).

### backlog (defer)
- token format 검증(config 층, InvalidURL 근원 — 누수는 redaction 으로 이미 차단) · kill 토글 reason-scope 2FA(다중관리자 시) · notifier timeout 매매루프 영향 측정.

> **인프라 5/7** — 다음 ws·backtest(2 leaf).
