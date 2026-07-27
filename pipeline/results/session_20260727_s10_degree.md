# 전담팀 S10 — Outlook degree 배선 (캠페인 S1~S10 완주, 2026-07-27)

커밋 `22d8bcb9` · 봇 PID 9555 배포 · pytest **4959 passed** · 설계 = `DESIGN_POSITION_TEAM.md` §6.4

## [원인/목적]
owner "어디 닿으면 딱 하는 게 아니라 큰 그림 그대로" — 관리 판단의 마지막 절반: 판단 주체를 "이 tick의 불리언"(`is_alive` delta≥0)에서 "지속된 그림"(outlook conformance)으로 교체. 격자·정책표·라우팅·완화하한 전부 불변, **judge만 교체**.

## [수정 내용]
- `_degree_judgment`: composed → (conformance, conformance≥0.0); charter-less/no_evidence → conviction 폴백(byte-identical). `conviction_permits_alternate`→`degree_permits_alternate` 전면 개명(라벨 정직 §3-J).
- P3 fraction: `tp1_scaleout_fraction(degree, config)` — degree 스칼라화(공식 불변). 트레일 ATR 버퍼는 의도적 conviction 유지(§6.4 스코프 = fraction만, payoff 헤더에 명문화).
- P5: `add_favorability(..., conformance=)` 5인자(0.3 티어, overlap 정직 표기).
- 합성 재배치: outlook을 resolve 전으로(pyramid·lifecycle 블록 일괄 이동 — 입력 재바인딩 0을 3렌즈가 전수 확인).

## [검수 — 3채널 REFUTE(quant·safety opus + grok) 합류 봉합]
**S0=0 (3채널 일치).** 합류 findings 전건 처리:

| 판정 | 내용 → 처리 |
|---|---|
| S1/S2 (3채널) | **리스크-증가 alternate가 그림만으로 열림**(SECONDARY HOLD→ADD, conviction-dead에서도) → resolver에 `risk_increase_conviction_permits` 병행 게이트(ACTION_ROUTE 구조 키 — 완화는 그림 단독 OK, 신규 리스크는 증거층 생존 필수). picture-only ADD 불가 lock 3건 |
| S2 (quant D·safety b·grok) | conformance가 평가불가 composite를 evaluable로 만듦(fail-closed 축소) → 평가가능성 = 직접 4-read만(conformance는 modifier) + unit lock |
| S2 (safety c) | 저널이 composed 0.0과 no_evidence 0.0 구분 불가 → **composed-only 저널**(chartered-but-keyless = 폴백 코호트, charter 키로 판별) |
| S2 (quant A) | "conformance≥0 = is_alive 미러" 과장 → "동일 컷·다른 분포" 정직화 + 컷 확정은 S9 저널 분포(P(conf≥0)·불일치율) 측정 후(0-A) |
| S1 (safety) | trough "S10 reads it" 주석 = 허위(reader 0) → **S11 명시 정정**(측정된 '한 단계' 정의 census-pending — 배선 아닌 주석이 결함) |
| S2/S3 문서 | 구 계약 문구(S9 "결정 후·소비 0")·"live conviction required" stale 주석·payoff 헤더·설계 naming(`outlook_permits_alternate`)·**설계 §6.4 signal_exit conviction seam 인용 = 오기**(그 seam 부재 — health·gamma 변조뿐) → 전부 정정 |
| 반박 실패(견고) | 재배치 데이터플로우(재바인딩 0)·P0/P1 타입 차단·mitigation floor·S4 AND-게이트·개명 완전성(잔존 0)·폴백 일관성·NaN/div0 |

측정 대기(저널 코호트): 컷 0.0 분포·소프튼율/fraction before/after·thesis 축 포화(MR hold_full 0.25 → +1 고정 편향)·approach 사분면(F6).

## [영향 범위]
manage(service·priority·payoff·adds·outlook)·app(저널 투영)·설계문서. kill·reverse·실거래 경계·저널 스키마 무변경.

## [검증 결과]
`pytest tests/auto_trade` → **4959 passed**. 신규 lock: picture-only ADD 불가(resolver·routing·secondary 3면)·평가가능성·배선 소스lock·P0/P1 무영향·`_degree_judgment` 7셀. 배포 후 봇 정상(PID 9555·하트비트·kill 0·5포지션).

## [남은 위험 요소]
새 판정자의 **미측정 분포**(3채널 공통 결론 — "수학이 아니라 분포") — S9 저널 키가 측정 경로. S11(trough 보수화)·측정 4건 이월.
