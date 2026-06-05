# 인수인계 — 2026-06-04 세션 (다음 세션 부트스트랩)

> 다음 세션은 `PHASE_STATUS.md`(Immediate next task) → 본 파일 → 아래 개별 세션결과 순으로 읽으면 됩니다.

## 봇 현재 상태

- 가동 중: **PID 17055** (binance_virtual 모드, execute=True, 0 에러).
- **`.env CRYPTO_PRICE_AUTHORITY=mainnet_public`** (이번 세션 hybrid→변경, interim 가짜SL 차단).
- 코드 default ON 신기능(재시작 반영됨): IMP-346(algo order), 347(Kelly net-R), 349(엔진 풀 캐싱), 350(healthcheck).

## ⛔ 최우선 인지사항 (다음 세션 필독)

**테스트넷 net-R 성능검증은 신뢰 불가** (이번 세션 확정). hybrid authority 가 모니터 SL 트리거를
테스트넷 WS 로 돌려 메인넷에 없는 가짜 스파이크에 SL 오발화 → SL 93건 중 6~13% 가짜(전부 숏·
100% 최근 regime), 가짜 net-R −2.9~−4.5R. **net-R 기반 모든 결론(IMP-347/348/Phase3 promotion)은
메인넷-가격 데이터 보정 전까지 신뢰 보류.** 상세 `session_20260604_testnet_validity_fake_sl.md`.

## 이번 세션 완료 (IMP-346~352, 전부 회귀 0·Codex S0/S1=0)

| IMP | 내용 | 상태 |
|---|---|---|
| 346 | 조건부 STOP/TP → Binance Algo Order API 마이그레이션 (6개월 깨진 거래소 보호주문 복구) | ✅ 라이브 |
| 347 | Kelly gross→net-R + 학습 SSOT 위생 (no-wins→no-entry) | ✅ 라이브 (단 net-R 데이터 오염 주의) |
| 348 | metric SSOT 3분리 (paired_trade_status views) | ✅ |
| 349 | 시그널 엔진 풀 캐싱 + scan 직렬화 락 (HTF 쿨다운 보존, 로그 스팸 제거) | ✅ 라이브 |
| 350 | healthcheck 프로세스 매칭 엄격화 | ✅ |
| 351 | 아키텍처 정리 Phase 1 — `bot_state.py` 분리 (bot.py 4518→4458) | ✅ (Phase 2~5 대기) |
| 352 | 테스트넷 가짜 SL — interim authority=mainnet_public | ✅ interim (full 대기) |

마지막 회귀 baseline: **3370 passed / 0 failed**. `safety_invariant_check` PASS.

## 열린 작업 (우선순위 순)

1. **(최우선) full 메인넷-가격 PaperBroker 전환** — PnL 메인넷 좌표=완전 정직. 스코핑 완료:
   - bot.py main():3911 브로커선택 분기(env `CRYPTO_BROKER`=paper/binance_virtual, **default binance_virtual=라이브 무영향**) → paper 시 `PaperBroker(load_settings(mode=PAPER_MODE))`.
   - paper 시 authority=mainnet_public 강제 + testnet WS(ws_client)/user_stream init skip → 모든 가격 메인넷 REST.
   - PaperBroker 누락 메서드(reconcile_runtime/_save_positions_to_disk/_client/resync/cancel_protective)는 **bot 측 전부 hasattr/callable 게이트**(930/1809/1817/1854/3164/3340)라 stub 불요·안전 skip. ungated 누락 없음(Explore 확인).
   - 진입가 `signal.entry_price`(executor.py:769)=메인넷 캔들 기반·청산가=mainnet valuation → PaperBroker 가 그 가격으로 체결 → PnL 메인넷.
   - 절차: 플래그게이트 구축 → 회귀 3370 유지(default off) → paper dry-boot(테스트넷 봇 중단 후, Telegram 409 회피) 검증 → 스위치. **broker_adapter+price path = codex 검증 동반.**
   - <100줄 isolated. 상세 스코핑 `session_20260604_testnet_validity_fake_sl.md` §스코핑.

2. **아키텍처 정리 IMP-351 Phase 2~5** (일시중단, 계획서 `.claude/plans/velvety-swinging-moler.md`):
   - Phase 2 dashboard / 3 trade_logger / 4 bot handlers / 5 binance_virtual(최고위험·마지막).
   - 재export shim + ⛔monkeypatch/global lookup 미보존(이동 전 patch맵 작성). phase당 회귀 3370 + (bot 변경시)재시작 게이트.
   - 각 phase 가벼운 집중 세션에서 1개씩 권장(오류위험 최소화).

3. **net-R 결론 재평가** — 페이퍼-메인넷 데이터 누적 후 IMP-347 Kelly·348 metric·Phase3 promotion 재판정.

## 진행 중 클레임 (충돌 방지)

- 없음(이번 세션 모든 IMP 완료 또는 명시 대기). Phase 2~5/full-paper 는 미착수 = 자유.

## 운영 메모

- 봇 재시작: `bash scripts/restart_bot.sh --force`. 상태: `--status`. 로그 `/tmp/cryptobot.log`.
- 롤백: IMP-346/347/349 = 각 `.env` 플래그=0. IMP-352 interim = `.env CRYPTO_PRICE_AUTHORITY=hybrid`.
- IMP-351 Phase 1(bot_state.py) 롤백 = 역병합(git 미사용); behavior-preserving라 회귀가 안전망.
