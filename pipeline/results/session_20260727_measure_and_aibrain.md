# 측정 기반 3종 + aibrain 전수 흡수 (2026-07-27)

커밋 = measure feat 커밋(`git log` 최신) · 봇 PID 34988 배포 · pytest **4962 passed**

## [원인/목적]
대표님 "바로 착수, 디테일 살려서 + aibrain 싹 가져와" — '배포됨·효과 미측정' 스택의 판정 기반 마련 + 교차프로젝트 지식 흡수.

## [수정 내용]
1. **S8 regime 축 완전 정합** — 도착 행에 후보의 **mint regime**(`charter_spec.birth_regime`) 스탬프 + census regime 조건 술어 + **미라벨 행 존재 시 excess abstain**. 1차안(기록-tick 스탬프)을 quant 렌즈가 반증: 탄생-tick backfill(watermark=−inf)이 창 전체(최대 20h)를 탄생 regime으로 소급 라벨 = 과발화 방향(S2-1) · NULL 제외가 결측을 측정된 False로 위장 = OPPOSITE 반전 경보 침묵(S2-2, 공격 방향). λ̂ 분자(scan 처분)가 mint-tick regime이므로 mint 스탬프가 진짜 쌍둥이.
2. **판정자 코호트 키** — 저널 `conviction_delta`/`conviction_n_groups` sparse pair(provenance): 구 판정자(n_groups>0 ∧ delta≥0) vs 신 판정자(conformance≥0) 불일치율의 사후 측정 경로. provenance 판정은 quant가 확증(같은 frame_id 안에서 mark 갱신→delta 가변 → CONTENT면 phantom conflict).
3. **측정 리포트** `scripts/analysis/outlook_cohort_report.py`(read-only mode=ro) — 커버리지·conformance 분포·불일치율·**게이트 클래스 3분리** 소프튼 행렬(degree/degree∧realized/degree∧conviction/time-axis — 혼합 시 효과 오귀속, quant S2-4)·S8 excess·trough. **라이브 첫 실측**: P(conformance≥0)=**0.349**(중앙값 −0.25 — 신 판정자가 뚜렷이 보수적), SECONDARY add 2545:218(before 기준선), trough n=6 mean −0.176.
4. **aibrain 흡수** — 즉시 2건: `strategy-reviewer` 에이전트(quant-reviewer에 없는 4렌즈 — 홀드아웃 소진·레짐 knife-edge·민감도 고원·사이징 파산=S0) + `pipeline/prompts/quant_reviewer.md`의 purge된 V2 경로 드리프트 전면 봉합. 백로그 = `pipeline/material_intake/aibrain_sweep_20260727.md`(B1~B9 랭킹, 최상위=**LIQUIDATION_CASCADE 피드** — 소비자 5무기 배선된 채 생산자 부재, 수치 명세 완비).

## [검수 — quant(learning_loop 최중)+grok 2채널]
S0/S1=0. quant S2 6건·grok S2 3건 전건 같은 슬라이스 봉합(mint 재설계·abstain 가드·리포트 게이트 분리·`event_window_approaching` 오기·docstring 거짓 정정·fake 시그니처·quantile ceil·연결 위생). 기각(근거): taxonomy 불일치·PIT 훼손·provenance 과잉·mode=ro 쓰기 — 전부 실코드로 반박 실패. **잔여(문서 lock)**: 조건부 census는 `observed_at` 절단 없이는 replay 불가(소비자 0 — S0 아님, quant S2-6) · UNKNOWN regime 축의 소비자 정책 분기(latent).

## [검증 결과]
pytest **4962 passed**(mint 스탬프·abstain·regime census lock 신설). 배포 후 라이브 probe: 미라벨 레거시 1,463행 → excess 정직 abstain 중(신규 도착부터 라벨 축적). 리포트 라이브 실행 출력 인용 완료.

## [남은 위험 요소]
- 전환기: 레거시 1,463행이 창에서 빠질 때까지 excess abstain(최대 1 signal window) — 의도·문서화됨.
- 불일치율은 이번 배포 이후 행부터 측정 가능(키 동봉 시작).
- aibrain 백로그 B1~B9는 별도 착수(원장이 SSOT).
