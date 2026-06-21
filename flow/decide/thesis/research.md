# flow/decide/thesis — 자료조사·아이디어 (research)

> 코드 = `engine/decide/thesis/` · 계획·완료보고서 = [plan.md](plan.md) · 인덱스 [flow/README](../../README.md).
> ⚠️ order-path(thesis=생각→주문 veto/RR 게이트). thesis veto=방향 hard-veto 재도입 위험 = 최우선 감사축.

---

## 2026-06-22 — 미러 스윕 #7 감사 (3파일 thesis veto/RR 게이트)

### 감사 findings (researcher, **S0/S1 code defect 0** — 키스톤 양호)
thesis_builder.py(17.6KB D1~D8)·thesis_type.py(9.7KB observe 라우팅)·__init__ + 의존(pipeline·entry_quality_score·regime_side_gate·regime_classifier) 전수.

**⭐D1~D8 방향-veto 판정 (도리#1 완전 준수 — 방향 hard-veto ZERO):**
| Dim | active? | veto 종류 | 도리#1 |
|---|---|---|---|
| D1 좌표(:191) | ✅ hard-None | **안전**(기하무결성, 방향무관 sl<mark<tp) | ✅ |
| D2 RR/eqs_poor(:199) | ✅ disq | **품질/안전**(rr<1=구조 −EV, 롱숏 대칭) | ✅ |
| D3 regime momentum(:202-219) | ❌ veto 아님 | **journal/observe만**(disq 미기록, `_thesis_misaligned` 삭제) | ✅ 방향 veto **폐기 confirmed** |
| D4 eligibility(:221) | ❌ defer | comment block, code path 0 | ✅ |
| D5 conviction(:226) | ❌ OFF | confidence 순위만 | ✅ |
| D6 approach panic(:230-239) | ✅ disq | **안전**(panic ∧ misaligned 둘다 필요=breakdown 시그니처, side 아님) | ✅ |
| D7 over_ext(:244-251) | ⚠️ mode-gated dormant | **품질**(default observe, enforce 모드만 차단) | ✅ |
| D8 | — | **코드 부재**(D-series는 D7까지) | n/a |
→ active veto = {D1 좌표-안전·D2 RR-안전·D6 panic-안전} **전부 방향무관**. 방향 hard-veto 0. 5개 전용 테스트가 regime block 하에 is_valid=True 핀(test_ada_style_counter_trend_not_vetoed_by_regime 등).

- **S0 lookahead clean**: D3 recompute 순수·closed-candle만(rvol `vols[-21:-1]/20` forming 제외), trend len≥51 게이트, 미래 인덱싱 0.
- **부호 정확**: D2 compute_rr 부호(롱 risk=e-sl/reward=tp-e, 숏 미러)·D1 좌표 동일 규약, degenerate→None.
- **중복관계**: `decide/signal/thesis_builder·thesis_type` = thin legacy re-export wrapper(로직 0, 동일 객체 identity, test_p3 핀). 중복엔진 아님, decide/thesis=owner.
- **fail-CLOSED**: thesis build 예외=skip(pipeline.py:218, 2026-06-21 Codex S1). kill_switch=veto 후 최종게이트(우회불가).

### findings (보완)
- **[S2 accepted→수정] stale docstring**: thesis_builder.py:27-28 이 "배선=bot.py _fire_fn"이라는데 실제=`pipeline.py:187`(2026-06-16 이전, bot.py 직접참조 0). 감사 오판 위험 → **정정**(doc only).
- **[S1 uncertain→backlog] D3 rvol 드리프트-트랩**: rvol `vols[-21:-1]/20`(thesis_builder.py:150)이 engine_profile prep 의 hand-mirror(1줄 복사, 주석 자인) — canonical 변경 시 silent 발산. parity 테스트 부재. 현재 일치 → backlog(helper 추출=order-path=Codex 게이트).
- **[S3] dead**: THESIS_DEFAULT_STYLE/thesis_default_style 라이브 소비자 0(P5 cohort 대기, 문서화됨).

### SOTA (중복 회피 — 낭비 방지)
thesis = 다증거→conviction→act/skip 결정. 이 영역 SOTA(meta-labeling act/skip·Bayesian 증거집계·conformal·triple-barrier)는 **analysis/signal 루프(미러스윕 #1·#5)서 이미 심층 조사·backlog 등재**. 중복 검색=codex_delegation §2.2 "낭비" → 재실행 안 함. 적용: D2 RR 게이트를 expected-net-R/meta-label 로 강화(decide/scenario research.md TOP-2와 동일 backlog, order-path enforce=Codex 게이트).

### 검증 (자급 — Codex 다운)
docstring 정정=doc only, 46 thesis 테스트 PASS. 코드 결함 0(D1~D8 방향-veto ZERO·lookahead clean·부호 정확). ⚠️모델-독립 아님 — order-path veto 라 Codex 복구 시 `/codex-safety` 교차 권장(현재 doc 정정뿐 S0위험 0).

### backlog
- D3 rvol parity(helper 추출 or parity test, order-path=Codex 게이트).
- D4/D5/D7 enforce 승격 = order-path 게이트 변경(대표님+Codex+cohort n≥30, silent flip 금지).
- THESIS_DEFAULT_STYLE wire-or-remove(P5).
- D2 RR→expected-net-R/meta-label 강화(decide/scenario backlog 공유).
