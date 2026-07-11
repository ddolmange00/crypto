---
type: result
status: done
updated: 2026-07-11
component: 02_levels
campaign: trade-rebuild Wave 1
verdict: 완료 — S0/S1=0, 슬라이스 8커밋, 봇 라이브
---

# 02_levels 결과 — Wave 1 완료 기록

## 완료된 모습

- **레벨 계층 11모듈이 4개 폴더 산재 → `trade/levels/` 단일 트리로 수렴**: model(+tier) · api(병합·selector) · cluster(연속강도) · stops(손절) · targets(익절) · basis(SL 라벨) · sources/ 8파일(1기준점=1파일: swing·volume_profile·fib·key·round_number + 신설 vwap·liquidation·trendline). 구 engine/ 경로 잔존 0(도리 B). 살아있는 설계 = `trade/levels/DESIGN.md`.
- **빗각 매매 전략 라이브(대표님 지시의 본체)**: `TrendlineBounce` 엔진이 roster 55종에 default-ON 등재, 전략R catchall이 scout 0.25×로 흡수(성적 축적 → 승격/OFF 판정, OFF=`CRYPTO_TRENDLINE_BOUNCE_ENABLED=0`).
- 구 `flow/03_levels/` 3파일 은퇴(tombstone). 백서 02에 정오표(H-1·H-9).

## 슬라이스 커밋

| 슬라이스 | 커밋 | 내용 |
|---|---|---|
| 문서 | b9c076b | flow_V2 캠페인 개설 + trade 골격 |
| S1 | cd0de62 | sr_levels → model+api (로직 무변경) |
| S2 | 56b4d43 | sources 분해 + fibonacci·key_levels 이주 |
| S3 | 97dc056 | 신설 3소스(빗각·AVWAP·청산투영) + tier 라벨 |
| S7 | 6a2e31f | TrendlineBounce 라이브 배선 + 2-lens 수술 3건 |
| S4 | b497c51 | cluster 승계 + grade_zones·42필드 프룬(H-9 옵션 A) |
| S5 | ed45de5 | stops/targets/basis 이주(AST 파리티) |
| S6 | 9c657bf | DESIGN.md + flow 은퇴 + primitive 테스트 11 |
| 마감 | c48b761 | deep-review 채택 15항목 수술 |

## 검증 기록 (출력 실측)

- **pytest**: 최종 `EXIT=0`, 6,306 passed / 14 skipped(시작 baseline 6,257 → 신설 pin +49). 매 슬라이스 전체 스위트 + 봇 재기동 청정(ERROR/Traceback 0) 확인.
- **zstr 값-동일성 A/B probe(lead 실측)**: 구 zone_score(b497c51^) vs 신 cluster, 5,184 조합 — 도달 가능 전 TF에서 1e-12 이내 동일. 불일치 864건 = 전부 생산 불가능 "2h" TF(sr_levels 미생산, pin 테스트 고정).
- **2-lens REFUTE(S7)**: safety+quant — S0=0·S1=0, lookahead 3가설 실코드 반증 기각.
- **deep-review(41 에이전트, 6렌즈)**: confirmed 32(S2 12·S3 20)·refuted 1·could_not_break 7. **S0/S1=0. 이주 파리티 AST-identical 재확인 — Wave 1 회귀 0.** 처리: 수술 15항목(c48b761 — 무터치 발화 차단·내부 carve-out·wrong-side 가드·hvn 절단·문서 정합·pin 5종) / 잔여 등록 R-1~R-5(flow_V2/README) / 성적표 관찰 2건.
- **indie-review(로컬 deepseek-r1)**: 빗각 엔진 1파일 S0/S1 없음. **한계 정직 기록**: 나머지 3파일은 로컬 서버 n_ctx=4096 초과로 미검수 — ollama 컨텍스트 상향(서버 재기동 필요)은 별도 항목.

## 반증·정정 (캠페인 규칙 2의 실증)

- **H-1**: 백서 02 §1.7 "position_monitor가 tp_policy 소비" 반증 — 라이브 소비자는 백테 simulator뿐(grade×style TP 차등·Donchian 트레일 = 백테 전용). → Wave 3 배선 판정.
- **H-9**: "zone_score 소비자 0" 반증 — zstr strength 2필드는 entry_evidence tilt(기본 ON) order-path 입력. → 옵션 A(byte-identical 보존) + D4-b(오프라인 AUC 판정) 등록. S4 coder의 착수 전 STOP이 적발.
- **codec APPEND-ONLY**: 지시문대로 키 삭제했으면 과거 v2 레코드 전체 오독 — coder가 실코드 대조로 회피.

## 잔여 (2026-07-11 오후 대표님 지시 "한 사이클 완결"로 즉시 청산)

- **R-1 ✅ b680408** — paper resting/filled 디스크 영속+부팅 복원(체결→재시작→FILLED pin). **R-2 ✅ 9131d33** — 증거금 예약 SSOT(+2-lens 교차 적발 F1 자기예약 이중계상 제거·부팅 TTL 창·catchall validator)·scout 폴백·kill-resting pin, 2-lens REFUTE(safety+quant 손재계산) S0/S1=0. **R-3 ✅ b680408** — 큐잉 경로 warning 로깅.
- **R-4** → Wave 4(codec 스키마는 학습층 이주와 함께가 이원화 방지). **R-5 + F-2' 신선도 창·venue 태깅** → 관측 데이터 축적 필요(진짜 선결)만 잔존.
- R-1/R-2 검수 방식 기록: 직전 deep-review(41 에이전트)가 동일 영역을 커버한 직후라 이번 슬라이스는 2-lens(REFUTE·손 재계산·교차 적발 실증) + pin 테스트로 충족 판정 — 차기 wave의 deep-review pass에 이 diff 포함해 재확인.
- **D4-b** zstr tilt 유지/해제 = M3 오프라인 AUC 판정. **M3~M7**(Park-Irwin·anchor 자격·계단식 room·SL geometry 통합) = F2 백테 패리티 선결.
- **Wave 2 이관**: H-7(TP2 소유권) · F-1(scan facade 예외 격리) · vwap/liquidation 소스의 기존 전략 배선.
- 마감 수술(c48b761)의 stops/빗각 거동 변경분은 refuter 런타임 재현 기반 + pin 고정 — 차기 wave 검수 pass에서 재확인 대상으로 표기.
