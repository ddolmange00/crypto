# STATUS — crypto 커서

> 한 화면. 지금·다음만. 목표 정본 = [STRATEGY.md](../../STRATEGY.md)(v3.1 시나리오 우선) · 열린 작업 = [PLAN.md](../../PLAN.md) · 세부 = [plan/scenario_first_v3.md](../../plan/scenario_first_v3.md) · 완료 = [CHANGELOG.md](../../CHANGELOG.md) · 화면 = [docs/cryptoplan.html](../../docs/cryptoplan.html).
> 갱신 2026-09-25 04:35 KST(`date` 실측). **봇·데스크 상태는 이 문서가 아니라 `./ctl bot status` 실측으로 확인한다.**

- **현재**: **진행률 0%** — 10% 15/18 green · 20% C20-01~13 green · **30% C30-01~11 green**(지도 생산자·뷰·T1 · 오라클 기간 레벨 mismatch 0 · Python parity mismatch 0 · 증분 = 일괄 · perf · 밀도 · FX-0918-A · I30-a 처분표·golden) + 회귀(Rust 249 · Python 114 passed). 각 눈금 `완료`는 대표님 OK 대기. 결과 = `pipeline/results/session_20260925_v3_{20pct_slice3,30pct_slice1}.md`. 실시간 화면 = `http://127.0.0.1:5180/desk_v3_mockup.html`.
- **가동**: **봇 정지 — 섀도우 완전 구현 전까지 켜지 않는다**(대표님 2026-09-25). 2026-09-25 00:42 KST `./ctl bot status` 실측: 미가동 · kill 래치 ON epoch 103 · 열린 포지션 0 · 자동매매 의사 OFF(`data/auto_trade_runtime/autotrade_enabled` 없음 → 데스크·keepalive 자동 기동 불가) · 예약 작업은 `\crypto\crypto-v3-maintain-once` 1개(봇 기동 없음). Arm A 라이브는 영구 정지(D-36).
- **다음**: 대표님 OK(10%·20%·30%) → 40% 레벨 상태기계(I24)·추세·rank(I25) — 착수 전 점검: 1층 병합 부모 MAJOR 전파(FX 2곳) · 지도 증분 builder(close당 1.94 s). 병행 대기: LG2 `runtime.sqlite3`(데스크 정지 창) · LG3 · LG5 · C10-18(예약 정비 05:07 결과).
- **결정 대기**: 없음 — 2026-09-24 대표님 "결정사항중에서 필요한거는 다 승인"으로 OWN-E·F·G(COLD = `G:\내 드라이브\crypto_cold\`)·H·I·J·L·M·N 기록(`PLAN.md` §3). OWN-N = 다시 봉인할 수 없는 보관 job은 운영자 명령으로 종결 기록, 파일 삭제 없음.
