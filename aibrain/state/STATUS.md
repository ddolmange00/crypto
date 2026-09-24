# STATUS — crypto 커서

> 한 화면. 지금·다음만. 목표 정본 = [STRATEGY.md](../../STRATEGY.md)(v3.1 시나리오 우선) · 열린 작업 = [PLAN.md](../../PLAN.md) · 세부 = [plan/scenario_first_v3.md](../../plan/scenario_first_v3.md) · 완료 = [CHANGELOG.md](../../CHANGELOG.md) · 화면 = [docs/cryptoplan.html](../../docs/cryptoplan.html).
> 갱신 2026-09-25 01:35 KST(`date` 실측). **봇·데스크 상태는 이 문서가 아니라 `./ctl bot status` 실측으로 확인한다.**

- **현재**: **진행률 0% — 10% 눈금 15/18 green**(남은 것 C10-13 회귀·C10-16 레거시 LG2·LG3·C10-18 정비 자동 실행) · **20% 눈금 C20-01~12 green**(H1 레이크 14 시리즈 적재 · `lake verify` 2회 PASS seal 동일 · holdout 로더 거부 · 봉·PIT · coverage · FX-0918-A · Kraken 교차검증 · 카탈로그) — 남은 것 C20-13(Arm A 원장 COLD)·C20-14 회귀. 결과 = `pipeline/results/session_20260925_v3_20pct_slice3.md`. 실시간 화면 = `http://127.0.0.1:5180/desk_v3_mockup.html`.
- **가동**: **봇 정지 — 섀도우 완전 구현 전까지 켜지 않는다**(대표님 2026-09-25). 2026-09-25 00:42 KST `./ctl bot status` 실측: 미가동 · kill 래치 ON epoch 103 · 열린 포지션 0 · 자동매매 의사 OFF(`data/auto_trade_runtime/autotrade_enabled` 없음 → 데스크·keepalive 자동 기동 불가) · 예약 작업은 `\crypto\crypto-v3-maintain-once` 1개(봇 기동 없음). Arm A 라이브는 영구 정지(D-36).
- **다음**: 레거시 LG2·LG3(C10-16, 약 38GB) · Arm A 원장 COLD(I20-e C20-13) → 10%·20% ⑦ 회귀 + 대표님 OK → 30% 지도 생산자(I23)·이관 동결(I30-a). C10-18은 예약 정비(매일 05:07) 결과로 판정. 데스크 뼈대(I35-a~d)는 20% 뒤.
- **결정 대기**: 없음 — 2026-09-24 대표님 "결정사항중에서 필요한거는 다 승인"으로 OWN-E·F·G(COLD = `G:\내 드라이브\crypto_cold\`)·H·I·J·L·M·N 기록(`PLAN.md` §3). OWN-N = 다시 봉인할 수 없는 보관 job은 운영자 명령으로 종결 기록, 파일 삭제 없음.
