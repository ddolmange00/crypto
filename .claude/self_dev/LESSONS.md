# LESSONS — 실수·갭 → 개선 원장 (append-only, SSOT)

> `/self-improve` Reflect 단계가 여기 미해결분을 먼저 읽고, 새 실수/갭을 append 한다.
> 각 항목: 무엇 / 근본 / 도출 가드(또는 스킬·도구) / 상태(open|folded|done).

---

## L-0001 — 진단 probe 가 라이브 상태 오염 (2026-06-21) · 상태: folded
- **무엇:** trade_log 경로버그 디버깅 중 `PaperBroker(s).submit_order(ETH SELL qty=1.0)` probe 를 돌렸는데,
  PaperBroker 가 공유 `data/positions_paper.json` 에 영속(_save_positions_to_disk on FILLED) → 가짜 ETH 숏이
  라이브 paper 상태에 기록 → 봇이 orphan 입양·관리(가짜 TP1) → 대표님께 "갑자기 생긴 포지션"으로 보임.
- **근본:** 상태-영속 컴포넌트를 "읽기 전용 계산"인 줄 알고 라이브 data dir 에 인스턴스화·실행. 부작용 미인지.
- **도출 가드:** **상태-영속 컴포넌트(broker/store/logger)는 진단 probe 로 라이브 data dir 에 절대 실행 금지.**
  필요 시 ①격리 temp dir(설정 data_dir 오버라이드) ②persist off 플래그 ③정적 분석/read-only 메서드만.
  → 스킬 `safe-probe`(`.claude/skills/safe-probe/`) 로 굳힘 + memory project_tp_room_zero_fill_diagnosed 기록.
- **상태:** folded (스킬화 완료).

## L-0002 — dirname-카운트 _PROJECT_ROOT 가 모듈 이동에 취약 (2026-06-21) · 상태: folded
- **무엇:** `trade_logger.py`·`kill_switch.py` 가 engine/{learn/review,risk/risk}/ 로 3단계 깊이 이동했는데
  `_PROJECT_ROOT = dirname×3`(2단계 기준) 그대로 → engine/data/ 에 오기록 → 대시보드·학습 SSOT(data/) 와 분리.
- **근본:** 경로 루트를 상대 dirname 카운트로 계산 = 모듈 위치 변경 시 조용히 깨짐(테스트도 못 잡음).
- **도출 가드:** 모듈을 더 깊은 디렉터리로 옮기면 dirname-기반 ROOT 계산을 *반드시* 재확인. 가능하면
  마커-기반(루트의 known 파일 탐색) 또는 settings 주입으로 견고화. → `/self-improve` Reflect 가 path-root
  계산을 주기 점검 후보로 추적(WISHLIST: root-resolver 견고화).
- **상태:** folded (이번에 ×4 교정 + memory 기록; 견고화는 WISHLIST W-0001).

## L-0004 — paper cash 재설정에 *잘못된 net* 사용 (2026-06-21) · 상태: folded
- **무엇:** probe 오염 정리 시 cash 를 `5000 + 0.4384` 로 설정했는데, 0.4384 는 raw trade_log `net_pnl`
  (=gross − *청산 fee만*)이었음. 대시보드 순P&L(IMP-354, *양쪽 fee*) = **−0.5615** 가 진짜 net.
  → cash 5000.4384(+) 인데 거래는 −0.5615(−) = 모순(대표님 적발). 올바름 = 5000 − 0.5615 = 4999.4385.
- **근본:** 회계 재구성에 raw 필드(부분 fee)를 그대로 신뢰. 진입 fee 안분(양쪽 fee) net 을 안 씀.
- **도출 가드:** **paper cash/PnL 재구성은 canonical net(reconstructor 의 net_r / 대시보드 IMP-354 순P&L,
  양쪽 fee)만 사용. raw `net_pnl`(청산 fee만) 신뢰 금지.** memory `feedback_cohort_stats_use_reconstructor`
  (cohort 성과는 reconstruct net) 와 동일 원칙 — cash 재설정에도 적용. 교정: cash=4999.4385, 봇 재시작 검증.
- **상태:** folded (기존 reconstructor 원칙에 cash-reset 케이스 추가).

## L-0003 — 근본추적 디버깅법이 효과적이었다 (2026-06-21, 강화할 강점) · 상태: done
- **무엇:** "대시보드 메타 null" 증상에서 멈추지 않고 mtime→경로계산→런타임 probe→백업의 데이터 대조로
  *진짜 근본*(경로버그)을 끝까지 추적. 표면 패치를 피함(대표님 도리 "겉보기 수정 금지"와 정합).
- **강점 패턴:** 증상 → 데이터 흐름 역추적(생산자→소비자) → mtime/경로/런타임으로 가설 검증 → 백업 대조.
  → 스킬 `root-cause-trace`(`.claude/skills/root-cause-trace/`) 로 재사용 가능하게 굳힘.
- **상태:** done (스킬화).

---

## 스킬 도메인 사례 (2026-07-02 스킬 단일화로 이관)

> `root-cause-trace`·`safe-probe` 스킬 SSOT를 `~/aibrain/main/skills/`(일반화판)로 단일화하면서,
> CRYPTO 프로젝트판 SKILL.md에만 있던 **도메인 구체 사례**를 여기 보존한다(무손실 이관).

### safe-probe — CRYPTO 구체 적용 (원 사고: L-0001)
- **대상 상태-영속 컴포넌트(이 프로젝트):** `PaperBroker`·`BinanceFuturesVirtualBroker`·`PositionStateStore`·
  `TradeLogger`·`KillSwitch` — 전부 디스크/공유 상태에 영속.
- **실사고(2026-06-21):** `PaperBroker(s).submit_order(ETH SELL qty=1.0)` probe가 공유
  `data/positions_paper.json`에 영속 → 라이브 봇이 그 가짜 포지션을 orphan으로 입양·관리(가짜 TP1).
- **격리 구체 수단:** ① `settings.data_dir`/생성자 path 인자를 `tempfile.mkdtemp()`로 오버라이드
  (예: `TradeLogger(log_path=Path(tempfile.gettempdir())/"probe.json")`) ② persist-off 플래그
  `CRYPTO_PAPER_PERSIST=0` ③ read-only 계산부만(예: fill_price 산출식·gate 판정).
- **probe 후 검증 대상 파일:** `data/positions_*.json`·`data/trade_log.json` mtime/내용 —
  바뀌었으면 즉시 백업복원 + 대표님 통보. 봇 가동 중이면 write-write race 주의(가능하면 봇 정지 후).
- 관련 memory: `project_tp_room_zero_fill_diagnosed`.

### root-cause-trace — CRYPTO 실증 (원 사고: L-0002/L-0003)
- **실증(2026-06-21):** "대시보드 청산내역 메타 전부 —" → trade_log mtime=06-15(오늘 안 씀) →
  `_PROJECT_ROOT` 런타임 resolve=`engine/` → dirname×3 버그 발견(모듈 3단계 이동이 근본).
  표면(대시보드)이 아니라 경로버그가 근본 — 고치자 learning_loop 데이터 누락도 동시 해소(진짜 근본의 신호).
- **이 프로젝트의 경로 probe 포인트:** `_PROJECT_ROOT`/`settings.data_dir` 런타임 resolve 값 출력.
- **상태:** 기록 보존용 (스킬 본체 = `~/aibrain/main/skills/{safe-probe,root-cause-trace}/SKILL.md`).
