# STATUS — crypto 커서

> 한 화면. 지금·다음만. 목표 정본 = [STRATEGY.md](../../STRATEGY.md)(v3.1 시나리오 우선) · 열린 작업 = [PLAN.md](../../PLAN.md) · 세부 = [plan/scenario_first_v3.md](../../plan/scenario_first_v3.md) · 완료 = [CHANGELOG.md](../../CHANGELOG.md) · 화면 = [docs/cryptoplan.html](../../docs/cryptoplan.html).
> 갱신 2026-09-25 00:45 KST(`date` 실측). **봇·데스크 상태는 이 문서가 아니라 `./ctl bot status` 실측으로 확인한다.**

- **현재**: **진행률 0% — 10% 눈금 check 12/18 green · red 0**(날짜 게이트 대기). **20% 셋째 묶음**: 레이크 계약 4종 · crypto-store lake(적재·검증·PIT reader·holdout 가드) · holdout 로더 거부 C20-11 · 봉·PIT C20-10 · StorageBudget·Z1 상한·레지스트리 핸들 C20-12 · Python 적재·다운로드·coverage·Kraken·카탈로그 도구 — 회귀 Rust 222 passed · Python 107 passed. 실제 적재 BTC·ETH 봉·mark 4/10(매니페스트 4세대), **09-25 00:31 메모리 부족으로 적재 루프 중단 → 대표님 지시 뒤 재개**. 결과 = `pipeline/results/session_20260925_v3_20pct_slice3.md`. 실시간 화면 = `http://127.0.0.1:5180/desk_v3_mockup.html`.
- **가동**: **봇 정지**(2026-09-24 19:17 KST `./ctl bot status` 실측: 미가동 · kill 래치 ON epoch 103 `manual:telegram:/kill` · 열린 포지션 0). Arm A 라이브는 영구 정지(D-36). 데스크(:9103)는 orca 제어면이 관리하며 부속 수집기 4개는 09-24 제거(재기동 10:30:06 KST).
- **다음**: 적재 재개(SOL·XRP·BNB 6 + Kraken 4 시리즈 → `lake verify` 2회 → prune → coverage → fixture → catalog; `_download` 캐시는 09-27 12:4x UTC 뒤 정비가 회수) · 09-25 10:32 KST 뒤 C10-02·03 판정 → 레거시 LG2·LG3(C10-16) · Arm A 원장 COLD(I20-e C20-13) → 09-26 C10-04 2회·C10-18 판정 → 09-28 C10-04 3회 → 10% 눈금 PASS. 그 뒤 데스크 뼈대(I35-a~d).
- **결정 대기**: 없음 — 2026-09-24 대표님 "결정사항중에서 필요한거는 다 승인"으로 OWN-E·F·G(COLD = `G:\내 드라이브\crypto_cold\`)·H·I·J·L·M·N 기록(`PLAN.md` §3). OWN-N = 다시 봉인할 수 없는 보관 job은 운영자 명령으로 종결 기록, 파일 삭제 없음.
