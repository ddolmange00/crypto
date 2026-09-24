# STATUS — crypto 커서

> 한 화면. 지금·다음만. 목표 정본 = [STRATEGY.md](../../STRATEGY.md)(v3.1 시나리오 우선) · 열린 작업 = [PLAN.md](../../PLAN.md) · 세부 = [plan/scenario_first_v3.md](../../plan/scenario_first_v3.md) · 완료 = [CHANGELOG.md](../../CHANGELOG.md) · 화면 = [docs/cryptoplan.html](../../docs/cryptoplan.html).
> 갱신 2026-09-24 19:17 KST(`date` 실측). **봇·데스크 상태는 이 문서가 아니라 `./ctl bot status` 실측으로 확인한다.**

- **현재**: **진행률 0% — 10% 눈금 check 12/18 green · red 0**(대표님 2026-09-24 설계 확정·결정 전부 승인). 둘째 묶음 = kill 입력 단일화 C10-14 green(S0 검수 safety-auditor·opencode muse spark 1.3 모두 S0 0) · 기준선 봉인 C10-01 green · holdout C10-11 green · 처분 매니페스트 C10-15 green · 레거시 감축 C10-16 1차(파일 217개 29.8GB 회수) · 자동 트리거 C10-18 배선(48h 관찰 중) · 20% 선행 C20-07·C20-08 green. 결과 = `pipeline/results/session_20260924_v3_10pct_slice2.md`. 실시간 화면 = `http://127.0.0.1:5180/desk_v3_mockup.html`(ui/desk Vite 미리보기 — PLAN·설계 문서·`config/v3`·보관 매니페스트가 바뀌면 서버가 진행률·용량 데이터를 다시 만들고 그 밖에도 5분마다 다시 만든다. 화면은 5초마다 읽고, 10분 넘게 새 데이터가 없으면 칩이 '지연'으로 바뀐다).
- **가동**: **봇 정지**(2026-09-24 19:17 KST `./ctl bot status` 실측: 미가동 · kill 래치 ON epoch 103 `manual:telegram:/kill` · 열린 포지션 0). Arm A 라이브는 영구 정지(D-36). 데스크(:9103)는 orca 제어면이 관리하며 부속 수집기 4개는 09-24 제거(재기동 10:30:06 KST).
- **다음**: 09-25 10:32 KST 뒤 C10-02·03 판정 → 레거시 LG2·LG3(C10-16) · Arm A 원장 COLD(I20-e C20-13) → 09-26 C10-04 2회·C10-18 판정 → 09-28 C10-04 3회 → 10% 눈금 PASS(⑦ + 대표님 OK). 병행 20% 셋째 묶음: 레이크 reader·writer·매니페스트(C20-09) · holdout 로더 거부(C20-11) · 레지스트리 밖 핸들 거부(C20-12) · 봉·PIT(C20-10) · H1 레이크 적재(I21 C20-01~06). 그 뒤 데스크 뼈대(I35-a~d).
- **결정 대기**: 없음 — 2026-09-24 대표님 "결정사항중에서 필요한거는 다 승인"으로 OWN-E·F·G(COLD = `G:\내 드라이브\crypto_cold\`)·H·I·J·L·M·N 기록(`PLAN.md` §3). OWN-N = 다시 봉인할 수 없는 보관 job은 운영자 명령으로 종결 기록, 파일 삭제 없음.
