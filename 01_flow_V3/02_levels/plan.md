---
type: implementation_plan
status: active
updated: 2026-07-16
component: 02_levels
tags: [crypto, flow_v3, levels, vpvr, support-resistance]
authority: detailed implementation plan
---

# 02_levels 세부 구현계획

> Goal: `Goal.md`
> Research: `research.md`
> 구현 위치: `00_auto_trade/src/auto_trade/levels/`
> 입력: `auto_trade.observe.SymbolSnapshot`
> 출력: 불변 `LevelBook`

## 1. 완료 정의

02는 다음이 모두 성립할 때만 완료한다.

- `Level`, `LevelEvidence`, `LevelProvenance`, `ProfileLayer`, `LevelBook`, `LevelQuery` 타입이 유효성 검사를 가진다.
- VPVR가 닫힌 candle만 사용하고 range-overlap volume 보존을 증명한다.
- POC/HVN/LVN과 profile-shape 원시 지표를 결정론적으로 산출한다.
- swing/session/round/AVWAP 보조 evidence가 공통 candidate 계약으로 들어온다.
- merge와 major selection은 중복 제거·폭 상한·tick/ATR 척도를 지킨다.
- 실패 source와 정상 무레벨을 `quality/errors`로 구분한다.
- 04가 ID 기반으로 nearest/between/invalidation candidate를 질의한다.
- 01→02 integration, replay, property, lookahead 회귀 테스트가 통과한다.
- 기존 `trade/levels` 소비부의 이전·삭제 순서가 확정되고 평행 SSOT가 남지 않는다.

## 2. 생산 파일

```text
00_auto_trade/src/auto_trade/levels/
  __init__.py
  models.py          # 공개 schema와 검증
  config.py          # 불변 LevelConfig, fingerprint
  profile.py         # range-overlap histogram, VA, node/shape facts
  candidates.py      # 공통 LevelCandidate와 producer protocol
  swing.py           # confirmed swing adapter
  session.py         # previous day/week/session levels
  avwap.py           # anchored VWAP evidence
  merge.py           # uncertainty-aware cluster/dedup
  book.py            # build_level_book 단일 조립기
  query.py           # nearest/between/invalidation candidates
```

프로덕션 파일은 번호 폴더 아래 만들지 않는다. `00_auto_trade/02_levels/`는 문서 인덱스만 유지한다.

## 3. 구현 슬라이스

### L1. schema와 불변식

1. RED: 잘못된 band, 역할/kind 불일치, NaN strength, 중복 ID, watermark 이후 provenance를 거부하는 테스트.
2. GREEN: frozen dataclass + enum + tuple/mapping 불변 복사.
3. `LVN`은 `NODE` role만 허용한다.
4. `base_strength`는 `[0,1]`, `uncertainty >= 0`, `lo <= mid <= hi`를 강제한다.
5. book은 symbol/frame/config/as_of/watermark를 반드시 가진다.

### L2. 명시적 profile config

1. `LevelConfig`에 bucket count, value-area fraction, peak separation, HVN factor, max band width, tick size를 둔다.
2. 생산 함수 내부 `os.getenv` 호출을 금지하는 architecture test를 추가한다.
3. 앱 시작점이 env 숫자를 한 번 파싱해 config를 만들고 fingerprint를 journal에 남긴다.
4. 무효 env는 자동 무시가 아니라 startup validation 실패다.

### L3. VPVR histogram

1. RED: candle volume 총합과 histogram 총합의 오차 한계.
2. high-low overlap 비율 분배, doji 단일 bin, NaN/음수/역전 candle 거부.
3. tick-aware price range와 bucket 경계 결정.
4. 동일 입력의 결정론과 candle 순서 검증.
5. 입력 품질이 degraded면 결과도 degraded로 전파한다.

### L4. node와 profile shape facts

1. POC와 contiguous value area 산출.
2. 평활본은 peak 탐지에만 쓰고 raw histogram에서 가격/volume을 snap한다.
3. HVN 사이 valley만 LVN으로 생성한다.
4. entropy, skew, peak count, valley depth, resolution stability를 raw meta로 저장한다.
5. `D/P/b/bimodal`은 설명 라벨이며 매매 verdict가 아님을 타입명과 테스트로 고정한다.

### L5. 보조 candidate producers

1. confirmed swing: 좌우 확인 봉이 닫힌 이후 `confirmed_at`부터 노출.
2. session: UTC/KST 혼합 금지, exchange event time 기준으로 전일/전주 경계를 명시.
3. round: symbol tick/price scale 기반, 독립 major 승격 금지.
4. AVWAP: anchor 종류와 anchor time을 provenance에 기록.
5. projected liquidation: observed/projected를 구분하고 evidence only.
6. fib와 trendline은 이 층 기본 producer에서 제외한다.

### L6. merge와 major selection

1. candidate를 가격 정렬 후 complete-link 폭 상한으로 묶어 chain megaband를 방지한다.
2. center 평균이 아니라 volume/provenance-aware 대표가를 사용한다.
3. 합쳐진 source별 실패/품질을 보존한다.
4. 현 가격을 관통하는 band도 support와 resistance 양쪽에 중복 저장하지 않는다.
5. LVN은 node 목록에만 둔다.
6. major selection은 최소 가격 간격과 uncertainty overlap을 적용하며 결과 개수보다 구조 다양성을 우선한다.

### L7. query API

```python
build_level_book(snapshot, config) -> LevelBook
nearest_support(book, price, query) -> Level | None
nearest_resistance(book, price, query) -> Level | None
levels_between(book, price_a, price_b, query) -> tuple[Level, ...]
invalidation_candidates(book, side, entry_band, query) -> tuple[Level, ...]
```

- query는 필터일 뿐 새 레벨을 계산하지 않는다.
- 반환 정렬과 tie-break를 고정한다.
- 하위 층은 Level ID를 journal에 저장한다.

### L6a. SL/TP 선택 쿼리 중앙화 + LVN 회피 (04 소비 계약) [3-part 검토 2026-07-17]

> 근거(lead CONFIRMED): A3 좌표 매핑("HVN outer edge SL·**LVN 안쪽 SL 금지**")을 강제할 쿼리 표면이 전무 — `invalidation_candidates`·`levels_between`은 **소비자 0건(dead)**이고, outer-edge SL 선택 로직이 blueprint들(pullback·breakout·sweep_reversal·_single_leg 등)에 **로컬 중복 하드코딩**됨. 04가 로컬 재발명으로 좌표 SSOT를 깨는 구조(§3-J latent coupling).

1. RED: (a) 반환된 invalidation 후보 boundary가 어떤 LVN node band와도 안 겹침 (b) HVN outer edge(support=.lo−unc / resistance=.hi+unc) 기준 정렬 (c) LVN 안쪽 SL 후보 미반환.
2. `invalidation_candidates(book, side, entry_band, *, avoid_lvn=True)` 확장 — `book.nodes`의 `VPVR_LVN` band 회피.
3. `sl_boundary(level, side, *, buffer_uncertainty=True)` 헬퍼 신설 → blueprint 중복 산식을 단일 함수로 치환(04 wiring 시).
4. `levels_between`은 04 소비 배선과 동시 채택하거나 제거(dead 유지 금지 — 평행 SSOT 방지).

### L6b. uncertainty band 정밀화 (research §5.4 승격) [3-part]

- 현 `uncertainty=bin_size/2` 단일 근사(`book.py`) → bucket size·tick size·multi-resolution 분산 결합으로 대체. `Level.uncertainty`는 이미 04 SL이 소비 중(pullback:53) — SL 버퍼 정밀도 직결, 저비용 고효과.
- RED: 동일 config 결정론 · tick 확대 시 단조 증가 · multi-res 불안정 노드에서 증가.

### L6c. major selection 구체화 (기존 L6 — 미착수) [3-part]

- complete-link 폭 상한(`config.max_band_width` **필드 신설** — L2에 누락 확인) merge · 대표가=volume/provenance-aware(center 평균 금지) · 최소 간격=ATR·tick 명시 조합 · LVN은 node만(S/R 오라벨 금지).
- ⚠️ 현재 book이 전 TF HVN을 **미병합 flat list**로 방출 → 04가 원시 레벨 소비 중. L6 착지 시 좌표 변동(S2 latent) — 04 배선 전 완결 필수.

### L8. 통합과 replay

1. `SymbolSnapshot.candles`의 `Observed` metadata와 watermark를 book provenance로 이어 붙인다.
2. core 6 fixture로 empty/degraded/normal profile을 재생한다.
3. cutoff N과 N+1 결과에서 과거 confirmed level version이 소급 변경되지 않는지 검사한다.
4. serialization round-trip과 hash stability를 검사한다.

## 4. 기존 파일 수정·삭제·보완 계획

| 기존 파일/영역 | 조치 | 시점과 이유 |
|---|---|---|
| `trade/observe/analysis/volume_profile.py` | V3 소비 연결 금지. 수식/테스트 참고 후 V3 `profile.py`로 이식 | L3~L4. env 직접 읽기와 v1 bonus 제거 |
| `trade/levels/model.py` | V3 schema로 대체 후 legacy adapter만 잠시 유지 | L1 이후. provenance/quality 부재 해결 |
| `trade/levels/api.py` | 모든 소비자가 V3 query로 이동한 뒤 삭제 대상 | L8 및 04 wiring 이후. 평행 Level SSOT 제거 |
| `trade/levels/cluster.py` | 운영 점수 소비 제거, 필요한 raw normalization만 validator로 이동 | 03/09 이후. 검증되지 않은 합성 strength 차단 |
| `trade/levels/sources/volume_profile.py` | V3 사용 금지 후 삭제 | L4 완료 후 |
| `trade/levels/sources/swing.py` | confirmed-at 계약으로 이식 | L5 |
| `trade/levels/sources/key.py`, `round_number.py` | session/round adapter로 이식 | L5 |
| `trade/levels/sources/vwap.py` | provenance 강화 후 이식 | L5 |
| `trade/levels/sources/fib.py` | 기본 운영 경로에서 제거; 연구 fixture만 보존 가능 | L5 |
| `trade/levels/sources/trendline.py` | 03 dynamic structure evidence로 이동 | 03 구현 시 |
| `trade/levels/sources/liquidation.py` | projected evidence 타입으로 격리 | L5 |
| `trade/levels/stops.py`, `targets.py` | 04 scenario geometry로 소유권 이동 | 04 구현 시 |
| 기존 zone/scenario의 로컬 S/R 계산 | V3 Level ID query로 치환 후 삭제 | 04 integration |
| 레벨 관련 env | 숫자 config로만 중앙 파싱; 기능/방식 토글 제거 | L2와 최종 00 조립 |

삭제는 참조가 0이고 replay 비교가 통과한 뒤 한 번에 수행한다. env OFF로 legacy/V3를 전환하는 경로는 만들지 않는다.

## 5. 테스트 명령

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/levels
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/observe tests/auto_trade/levels
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n "os\.getenv|except Exception.*pass" 00_auto_trade/src/auto_trade/levels
```

추가 property matrix:

- 무작위 유효 OHLCV에서 histogram volume 보존.
- 모든 Level의 finite/band/role 불변.
- 입력 prefix replay에서 lookahead 없음.
- candidate 순서를 섞어도 merged book 동일.
- config fingerprint 변경 시에만 결과 version이 변경.

## 6. 진행 체크리스트

- [x] 기존 생산자·소비자·테스트 inventory
- [x] research와 자산 처분 결정
- [x] L1 schema RED
- [x] L1 schema GREEN
- [x] L2 config
- [x] L3 profile histogram
- [ ] L4 node/shape (POC/HVN/LVN·entropy/skew/peak/valley facts 완료, multi-resolution pending)
- [x] L4a `NakedPocFact` UTC-daily profile epoch: 완결 24개 H1, stable profile ID/config fingerprint,
  POC bin band, post-close touch lifecycle, UNKNOWN/gap fail-close, prefix replay N/N+1 불변 테스트
- [ ] L5 producer adapters
- [ ] L6 merge/major (L6c 구체화 — max_band_width 신설 포함)
- [x] L7 query — ⚠️단 `invalidation_candidates`·`levels_between` 소비 0(dead), A3 LVN 회피 미표현 → L6a
- [ ] L6a SL/TP 선택 쿼리 중앙화 + LVN 회피 (blueprint 중복 치환)
- [ ] L6b uncertainty band 정밀화
- [ ] `LevelEvidence.touch_count/age_bars` 미충전(book이 volume_share만 설정) — L5 이후 채움, 03 소비 계약 확인 필요
- [ ] L8 observe integration/replay (frame/quality wiring 완료, replay/property pending)
- [ ] 04 실제 소비 배선
- [ ] legacy 참조 0 확인 및 삭제
