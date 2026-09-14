# structure/ — 현재 `levels/` (R1이 여기로 이동)

**책임**: 확정 봉 기준으로 가격 구조·레벨(지지/저항/POC/스윙 등)을 산출한다.

**입력**: market_data의 확정 캔들, `levels/config.py`의 `LevelConfig`.

**출력**: `LevelBook`(levels/models.py), `Level`, 지지/저항 질의 결과.

**절대 하지 않는 것**: 전략 의견 생성 · 미확정(진행 중) 봉으로 레벨 확정(lookahead) · 매매 판단.

**핵심 파일** (현재 `levels/`):
- `book.py` = "이 레벨들을 하나의 불변 LevelBook으로 어떻게 조립하나?"
- `query.py` = "이 가격에서 가장 가까운 지지/저항은 어디인가?"
- `swing.py`/`naked_poc.py`/`round_grid.py` = "이 계보가 만드는 레벨은 무엇인가?"
- `config.py` = "레벨 산출에 쓰는 검증된 설정값은 무엇인가?"
