# storage/ — 현재 `infra/` (R1이 여기로 이동, 일부는 `shared/`로 분리 예정)

**책임**: DB·append-only 원장·저장소 접근을 캡슐화하는 최하위 공용 계층(모든 계층이 의존 가능).

**입력**: 각 계층이 남기는 durable 이벤트/스냅샷/포지션 레코드.

**출력**: sqlite 커넥션, `EffectStore`/`ScenarioStore`/`TradeCampaignLedger` 등 저장소 API.

**절대 하지 않는 것**: 매매 판단 로직 포함 · append-only 원장의 과거 행 수정/삭제 · 상위 계층(strategies 등) 역참조.

**핵심 파일** (현재 `infra/`):
- `effect_store.py` = "이 예약·승인·효과를 원자적으로 어떻게 남기나?"
- `kill.py` = "지금 신규 진입이 허가된 상태인가(킬스위치)?"
- `trade_campaign_ledger.py` = "이 포지션의 캠페인 관계를 어떻게 durable하게 남기나?"
- `config.py` = "런타임 튜닝 키·범위(NUMERIC_TUNING_KEYS/BOUNDS)의 SSOT는 무엇인가?"
