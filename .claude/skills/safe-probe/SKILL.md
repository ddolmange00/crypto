---
name: safe-probe
description: 진단·디버깅용 일회성 probe를 라이브 상태를 오염시키지 않고 안전하게 실행하는 절차. broker/store/logger 등 상태-영속 컴포넌트를 인스턴스화하기 전에 반드시 적용. (CRYPTO_PROJECT, 2026-06-21 L-0001 사고에서 도출)
---

# safe-probe — 라이브 오염 없는 진단 probe

## 언제
코드 동작을 확인하려 컴포넌트를 *직접 인스턴스화·호출*하는 일회성 probe를 짤 때. 특히
`PaperBroker`·`BinanceFuturesVirtualBroker`·`PositionStateStore`·`TradeLogger`·`KillSwitch` 등
**디스크/공유 상태에 영속**하는 컴포넌트.

## 왜 (사고 L-0001)
2026-06-21: `PaperBroker(s).submit_order(ETH SELL qty=1.0)` probe 가 공유 `data/positions_paper.json`
에 영속 → 라이브 봇이 그 가짜 포지션을 orphan 으로 입양·관리. 진단이 라이브를 오염시킴.

## 절차 (probe 작성 전 체크)
1. **이 컴포넌트가 상태를 영속하나?** grep `_save`/`persist`/`open(`/`.json`/`to_disk`/`append`.
   - 영속 안 함(순수 계산·read-only) → 그냥 실행 OK.
   - 영속함 → 아래 격리 필수.
2. **격리 3선택지(우선순위):**
   - (a) **read-only 메서드/정적분석만** — 가능하면 부작용 메서드(submit/log/save) 호출 자체를 피하고
     계산부만 확인(예: fill_price 산출식, gate 판정).
   - (b) **temp data_dir 오버라이드** — `settings.data_dir`/생성자 path 인자를 `tempfile.mkdtemp()`로.
     예: `TradeLogger(log_path=Path(tempfile.gettempdir())/"probe.json")`.
   - (c) **persist off 플래그** — 컴포넌트가 지원하면(예: `CRYPTO_PAPER_PERSIST=0`) 설정 후 인스턴스화.
3. **probe 후 검증:** 라이브 상태 파일(`data/positions_*.json`·`data/trade_log.json` 등) mtime/내용이
   probe 로 안 바뀌었는지 확인. 바뀌었으면 즉시 백업복원 + 대표님 통보.
4. **봇 가동 중이면** 추가 주의 — 공유 파일 write-write race. 가능하면 probe 는 봇 정지 후 또는 (a) read-only.

## 한 줄
**상태-영속 컴포넌트는 라이브 data dir 에 절대 probe 하지 말 것. read-only 계산 / temp dir / persist-off 중 하나.**
관련: `.claude/self_dev/LESSONS.md` L-0001, memory `project_tp_room_zero_fill_diagnosed`.
