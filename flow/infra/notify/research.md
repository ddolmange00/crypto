# infra/notify — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #20 leaf. engine 미러 = `engine/infra/notify/` (650 LOC, 3 파일). Telegram 알림(notifier) + long-poll 명령 봇. review_optional 이나 **명령 봇이 kill-switch 토글·close-all·stop 노출** → 안전 경계 검수 대상.
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/infra/notify/plan.md`.
> 검수 = 리드 직접 read(2파일 전문) + safety-reviewer 1렌즈(REFUTE) + **Codex xhigh 2축 REFUTE** + 자급검증(4 회귀테스트).

---

## 2026-06-22 — ① 자료조사 (telegram trading bot 알림/명령 보안 SOTA, exa)
- ⭐**Nova Quant Lab**(2026-03): Telegram 봇 알림 시스템 SOTA — ① **token = exchange API key/은행 비번 급 비밀**(하드코딩·repo 노출 절대금지, 탈취 시 봇 하이재킹). ② **Timeout 관리**(알림 지연이 매매 루프를 멈추면 안 됨, `timeout=5` 강제, 실패 시 로그만 찍고 스캔 복귀). ③ 명령 봇은 chat_id 파싱으로 `/pause_trading`·`/close_all_positions`·`/status` 같은 **admin 원격제어**를 수행 → 휴대폰이 HFT 인프라의 원격 터미널.
- **CRYPTO 대조**: notifier(`telegram.py`)=fail-safe no-op(`configured` 미설정 시) + timeout(8s notifier/10s bot). 명령 봇(`telegram_bot.py`)=chat_id allowlist 게이트 + kill/killoff/killall/stop/scan admin 명령. 갭=token 노출 방어(아래 Codex S1)·token format 검증 부재.

---

## 2026-06-22 — ③④⑤ 정밀 감사 (safety-reviewer 1렌즈 + Codex xhigh 2축 REFUTE)

### 결론: **S0 = 0 · S2 = 0.** ⭐**S1 = 1(token 로그 누수, Codex 재현)** → 보완 완료. + 보안 게이트 fail-CLOSED 하드닝.

### 렌즈 A — safety-reviewer(Claude breadth, REFUTE)
- **chat_id allowlist 우회 = NO**: `telegram_bot.py:200` 단일 게이트, `bot.py:337` 빈 chat_id 부팅차단(production fail-OPEN 도달불가). edited_message 동일 게이트. str==str 견고.
- **명령 order-path 누수 = NO(S0=0)**: kill/killoff/killall/stop/scan/policy_enqueue 어느 것도 신규 주문 발주·kill_switch 우회 없음. killoff=owner-only 의도된 토글, killall=ALL_BLOCK(보호 SL carve-out 유지=포지션 SL無 방치 없음), scan=단일 risk-gated 경로, policy_enqueue=offline queue only.
- **HTML injection = NO**: 외부문자열 전부 `html.escape`. **crash 전파 = NO**: 전 `send_*` 호출부 try/except 격리(position_monitor·pipeline:344).
- 자기-한계 정직 표기: "token 누수 = 이론상만(urllib 예외 str 에 URL 미포함)" 결론이 **CPython 버전 의존이라 가장 취약** → Codex 교차 권고.

### 렌즈 B — Codex xhigh(독립 2차 모델, CPython 3.9.6 실재현)
- ⭐**축1 token 누수 = REFUTE, S1 잔존(재현됨)**: self-stack "이론상만" 이 **틀림**. HTTPError/URLError/OSError(정상 네트워크 오류)는 URL 미포함 맞으나, **Request 생성/path 검증 단계**(네트워크 前)에서:
  1. **scheme 없는 api_base**(`"api.telegram.org"`) → `urllib.request.Request` 가 `ValueError('unknown url type: <full-url with token>')` raise (stdlib `urllib/request.py:372-375`). raw 로깅(`telegram_bot.py:106/128/162/179`) → token 누수.
  2. **malformed token**(공백/제어문자) → `http.client.InvalidURL` 가 token path 를 str() 에 담음 (`http/client.py:1197`). `bot.py:337` 는 빈값만 검사, format 미검증.
- **축2 kill 토글 인증 = production clean(S0/S1=0)**: allowlist 가 handler 前 검사(`:196-201`), /killoff=`reset_kill()` owner-only(single-admin trust model). killall ALL_BLOCK 보호 SL carve-out 배선 확인(`kill_switch.py:242-259`·`position_monitor.py:348-360`·`risk_engine.py:223-228`). class 단독 빈 allowlist fail-OPEN 재현(production 미도달이나 class 하드닝 근거).

### ⭐ 보완 적용 (3건 + 회귀테스트 4)
1. **token redaction(S1 수정 — 양 모듈)**: `telegram_bot._redact(value)` = `str(value).replace(self._token,"***")`, 전 exc 로깅 6사이트(`:106,125,128,162,179,239`)+user-send 래핑. `telegram.py._send_message` = Request 를 try 안으로 이동(InvalidURL 가 raw 전파→pipeline:345 logger.debug 누수 차단) + 광역 except + `_redact` reason. token 은 f-string 으로 url 에 raw 삽입이라 항상 raw 등장 → 단순 치환으로 전 경로 커버.
2. **보안 게이트 fail-CLOSED + strip**: `telegram_bot:53` allowlist `.strip()` 저장(env 양끝 공백 owner-lockout 수정) + `:200` `if not self._allowed_chat_id or ...`(빈 allowlist→전부거부, class 단독 fail-OPEN 차단).
3. **telegram.py no-raise 계약 복원**: Request 생성 ValueError/InvalidURL 가 docstring("no raising") 위반하며 caller 로 전파하던 것 → 광역 except 로 no-op 반환.
- **회귀테스트 4**: token redaction(bot 로그·notifier reason, Codex repro 그대로 재현) + fail-CLOSED allowlist(빈/공백, chat.id 누락) + whitespace strip(owner-lockout). pytest 22 PASS(notify) + 85 PASS(소비처 회귀).

### 기타 (S3 — defer)
| sev | finding | 처리 |
|---|---|---|
| S3 | (해소) whitespace chat_id owner-lockout → strip 으로 수정 | done |
| S3 | token format 검증 부재(`bot.py:337` 빈값만 검사) → malformed token InvalidURL 의 *근원*. redaction 으로 누수는 차단됨 | backlog(config 층, 누수 이미 차단) |

### 생성 아이디어
1. ⭐**token redaction**(=보완 적용) — secret 로그 누수 차단.
2. **token format 검증**(`bot.py:337` / Settings): `^\d+:[A-Za-z0-9_-]+$` 위반 시 ConfigurationError → InvalidURL 근원 차단(belt-and-suspenders, redaction 과 직교).
3. **kill 토글 2FA(reason-scope)**: /killoff 가 kill reason/mode 무관 전역 해제 → single-admin 신뢰모델상 충분하나, 향후 다중관리자 시 reason-scoped 해제(특정 kill 만) hardening 후보.

### 백로그
- token format 검증(config) · kill 토글 reason-scope · notifier timeout 알림 루프 영향 측정(SOTA Nova Quant timeout 강조).
