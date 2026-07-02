# flow/observe/market_context — 자료조사·아이디어 (research)

> 코드 = `engine/observe/market_context/` · 계획·완료보고서 = [plan.md](plan.md) · 인덱스 [flow/README](../../README.md).
> 자료조사·감사 findings 누적(날짜 역순 최신 위). 2-파일 규칙(plan↔research).

---

## 2026-06-21 — 미러 스윕 #2 감사 (3파일) + SOTA 생성리서치

### 감사 findings (researcher, S0/S1=0, file:line)
- **S0/S1 = 0.** `micro_score`→risk/gate 경로는 **fail-safe**: `check_micro_hard_block` enforce 지점(bot_app/scan.py:829)은 *신호를 차단*(보수적)뿐, 실거래누수/킬스위치우회/과대 size 통과 아님. micro_score delta 는 confluence.score(0-100 클램프, confluence.py:373)로만 흘러 risk_pct/qty/leverage 직접 산식에 미유입(grep 확인). lookahead 없음(producer candles[-1]=확정봉). 계약 정합(producer microstructure_signal.py:532 ↔ consumer micro_score.py:93).
- **[S2 accepted] funding dead-store** — `micro_score.py:104-110`: funding_side/funding_str/funding_weight 계산 후 `_ = funding_side`·`_ = funding_str*cfg.funding_weight` 로 **폐기**. → config `funding_weight`/`extreme_funding_only` 가 score 에 **무영향**(silent no-op). 결함은 아니나(안전) misleading. 해소 = wire(behavior 변경, 데이터/Codex) vs remove(설계 결정) — defer.
- **[S2 accepted] tier_risk_multiplier dead** — `tier.py:41` 정의+re-export+`__all__` 뿐 소비자 0(IMP-085 1단계, sizing 미배선). slippage_model.py:68 의 동명-유사 `tier_multiplier`는 별개(충돌 X). IMP-085 2단계 배선 의향 = 대표님 결정 시 정리(투기 삭제 금지).
- **[S3 accepted] OBI/TFI 이중카운트** — producer(microstructure_signal.py:514)가 이미 OBI+TFI confluence 를 net_strength 에 가산 → micro_score.py:119-131 이 또 boost. 동일 신호 과대가중(문서화된 "academic boost", score 클램프로 폭주 불가). IC 데이터로 정합화(봇ON 후).
- **[S2 uncertain] neutral-net + confluence boost** — net_side="neutral"(base_delta=0)인데 boost 단독 delta(micro_score.py:129-133). producer 로직상 실데이터 공존 드묾 → cohort 검증.
- **tier 분류 중복 없음**: `classify_symbol_tier` 단일 SSOT(tier.py), 소비자(risk_engine·threshold_resolver·tier_policy_resolver·persona) 전부 동일 호출. tier_policy/persona=정책적용이지 재분류 아님.

### SOTA 생성리서치 (출처·hype판정·코드매핑)
> 현 market_context = **정적 하드코딩**(tier: BTC/major{ETH,SOL,XRP,BNB}/small / sector 5종 ~18심볼) — 시장데이터 무관. 코드 grep `amihud|illiq|turnover|kyle.lambda` = 구현 0건.

**TOP (실측 edge·구현가능·빈 곳 직격)**:
1. ⭐ **Amihud illiquidity (ILLIQ = |daily return|/dollar volume)** — 정적 명단 tier 를 *측정된 유동성*으로 보강. 출처 Brauneis et al. JBF 2021([sciencedirect S0378426620303022]) — "Amihud/Kyle-Obizhaeva 가 거래소간 유동성 차이 가장 신뢰성 식별". **REAL**(단 illiquidity-*premium* 수익예측은 크립토 약함 → 리스크/sizing 입력으로만, 방향예측 금지). 매핑=`tier.py` `compute_amihud(candles_1d)` 연속 illiq→분위 tier(정적 fallback). 데이터=일봉+24h volume(보유), 추가 API 0. **observe-safe·즉시 빌드 가능**.
2. **Square-root market-impact sizing** (impact ∝ √(Q/V)) — 저유동 심볼 사이즈 √법칙 축소. 출처 Bouchaud √-law(arxiv 1811.05230). **REAL**(코어 √, universal). ⚠️Talos sigmoid "4bp" 수치=벤더, 기각. **이미 `slippage_model.walk_slippage_bps`/`estimate_max_qty_within_bps` 존재하나 `CRYPTO_SLIPPAGE_WALK_ENABLED=0`(OFF)** → 검증 후 활성화+sizing 연결. order-path/risk=codex_required(S1), 마지막.
3. **micro-cap manipulation 가드** (volume-spike + depth-collapse + spread-spike 동시) — 출처 arxiv 2504.15790(펌프 전 거래량 70% 1h내 압축·dormancy→발산→재수렴). **REAL 시그니처**(수익분포 수치는 무관, 기각). alt_gate squeeze 일부 중복 → 진짜 additive 조합(depth-collapse+spread-spike)을 alt_gate에 직접 배선(근거수치 명기).

**TIER2**: ④size/momentum 팩터(Liu-Tsyvinski-Wu JoF 2022 — 장기 cross-section, 선물 방향엔 약·horizon 불일치) ⑤sector rotation(`compute_sector_strength` **이미 존재** relative_strength.py:158 → 소비처 배선 확인, novelty=배선) ⑥Roll/CHL spread proxy(orderbook 결측 fallback).

**기각(hype/벤더/근거불충분)**: Talos sigmoid 4bp(벤더 자랑)·Amihud premium 수익신호(크립토 약·horizon 불일치)·CoinGecko narrative "+2940%"(survivorship·단년극단·1·2등 익년 −50% 반증)·외부 manipulation 벤더(Nansen/LunarCrush, 내부 자급 가능)·pump-dump 수익분포를 임계로(공격자 관점).

**출처**: [Brauneis JBF 2021](https://www.sciencedirect.com/science/article/pii/S0378426620303022) · [Amihud 2002](https://www.cis.upenn.edu/~mkearns/finread/amihud.pdf) · [Liu-Tsyvinski-Wu JoF 2022](https://onlinelibrary.wiley.com/doi/abs/10.1111/jofi.13119) · [Bouchaud √-law](https://arxiv.org/pdf/1811.05230) · [Pump-Dump microstructure arxiv 2504.15790](https://arxiv.org/html/2504.15790v1).

### M-1 검증 (Codex xhigh 적대) — S0/S1/S2=0
- **A 공식 PASS**: `abs(close/prev_close−1)/(volume×close)` 평균 = 표준 Amihud ILLIQ. Binance kline row[5]=Candle.volume(base) → ×close=dollar_vol 구조 정확(binance_live_client.py:672). window `-(w+1):`→w returns, prev_close 유효-close만 갱신. lookahead PASS(candles_1d=`_closed_candles("1d",60)` forming 드롭 기본 ON).
- **B record-only PASS(핵심)**: 쓰기 1곳(engine_profile.py:1195), grep(execute/risk/manage/infra/learn/decide) 소비처 0. entry_evidence 명시키만 읽음(amihud_illiq 미读), scenario carry whitelist 미운반. classify_symbol_tier(risk 소비) 불변.
- **C/D PASS**: 빈/표본<2/0·음수vol/0·NaN close→None. 계약 유지(신함수만 __all__ 추가), ctx 실패 try/except 흡수.
- **S3 2건**: ①ratio 자체 finite 재검사 누락 → **수정 적용**(math.isfinite 가드, finite-or-None 계약 완성). ②window 비-int 타입 직접호출 예외 → 미수정(타입계약·호출부 default+try/except, order 영향 0).
