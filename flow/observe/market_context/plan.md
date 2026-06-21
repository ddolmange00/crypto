# flow/observe/market_context — 시장맥락(tier·sector·micro) 엔진 계획

> 코드 = `engine/observe/market_context/` · **이 파일 = 계획→완료보고서** · 자료조사·감사 = [research.md](research.md) · 인덱스 [flow/README](../../README.md).
> 컴포넌트: ①시장분석 보조(심볼 분류/유동성 맥락) · 계층: Observe · 전역 phase: [[PHASE_STATUS]] · 미러 스윕 #2.

## 1. 목적
심볼을 **tier(메이저/알트/마이크로)·sector·미시구조 유동성**으로 분류해 하류(risk_engine cap·gate threshold·slippage·correlation)가
"이 심볼이 어떤 유동성/체급인가"를 알게 한다. = 사이징·게이트·상관의 *맥락 입력*.

## 2. 구조 (모듈 맵)
| 모듈 | 역할 | 상태 | 소비자 |
|---|---|---|---|
| `tier.py` | `classify_symbol_tier`(정적: BTC/major{ETH,SOL,XRP,BNB}/small) + `tier_risk_multiplier`(dead) | 🟢 라이브(분류) / 🔴 multiplier dead | risk_engine cap·threshold_resolver·tier_policy·persona·slippage |
| `sector.py` | 정적 SECTOR_MAP(layer1/2·defi·meme·btc_proxy ~18심볼) | 🟢 라이브 | sector_map shim·relative_strength.compute_sector_strength |
| `micro_score.py` | tier별 OBI/TFI/funding 방향 점수 + OBI hard-block | 🟢 라이브(score 가산) | confluence.score·bot_scan hard_block(enforce)·tiered_micro_scorer |
| `__init__.py` | 빈 패키지 | 🟢 | — |
> producer = `engine/microstructure_signal.py fetch_all`(OBI/TFI/funding/LSR dict, 공개 GET).

## 3. 감사 결과 (2026-06-21 — researcher, 상세 [research.md](research.md))
**S0/S1 = 0.** micro_score→risk/gate 는 fail-safe(차단 방향), sizing/leverage 직접 미유입, lookahead 없음, 계약 정합, tier 단일 SSOT(중복 없음).
발견(보완입력): **funding dead-store**(micro_score.py:104-110, config funding_weight 무영향)·**tier_risk_multiplier dead**(tier.py:41, IMP-085 미배선)·**OBI/TFI 이중카운트**(producer+scorer, score-clamp 보호)·neutral-net boost(uncertain).

## 4. 설계·업그레이드 계획 (data-first 금지 — 설계·observe-safe 먼저)
정적 하드코딩 → **측정된 유동성 맥락**으로 진화. 빌드 순서:
- **M-1 (헤드라인, 다음 빌드) — Amihud illiquidity observe metric**: `tier.py` 순수함수 `compute_amihud_illiquidity(candles_1d, window)` = mean(|ret|/dollar_vol). **record-only**(classify_symbol_tier 불변 — risk 소비 tier 미접촉). 일봉+24h volume(보유)·추가 API 0. 문헌 prior(Amihud 2002·JBF 2021, 0-A). 검증=순수함수 단위테스트. → 봇ON forward 후 illiq-percentile 로 tier 연속화(enforce=M-4, codex_required).
- **M-2 funding dead-store 해소**: wire(funding_weight 를 micro score 에 실반영 — behavior 변경, confluence score 영향 → Codex + cohort) vs remove(dead config 제거) — **대표님/설계 결정 후**. 현재는 문서화만.
- **M-3 sector_strength 배선 확인**: `relative_strength.compute_sector_strength`(이미 존재) 소비처 점검 → observe 미배선이면 연결(novelty=배선, observe-safe).
- **M-4 square-root impact sizing**: `slippage_model.walk_slippage_bps`(존재·OFF) 검증→활성화→sizing/gate 연결. **order-path/risk = codex_required(S1)**, 가장 마지막. mainnet 공개 GET·사이즈 *축소* 방향(누수 아님).
- **M-5 manipulation observe 플래그**: depth-collapse+spread-spike+rvol 발산 동시 → alt_gate observe(enforce=cohort 후).

**안전 게이트**: M-1/M-3/M-5 = observe-safe(record-only·분류 불변) → Stage 1 가능. M-2 wire·M-4 = risk/order-path → Codex 필수 + 봇ON 데이터. 성능검증(IC/PF) = 제일 마지막([[feedback_design_first_data_last]]).

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| 미러 스윕 #2 감사(3파일) + SOTA 리서치 + flow 폴더·계획 | 06-21 | researcher S0/S1=0, 소비경로 grep 추적 | (이 커밋) |
| **다음 = M-1 Amihud observe metric 구현**(record-only, 순수함수+테스트) | — | — | — |

> ⚠️ 이 폴더는 루프1(analysis)과 달리 즉시-안전 패치가 아니라 **설계 슬라이스**(Amihud 신규·dead-store 결정)가 진짜 보완 → M-1 을 다음 빌드로 큐잉(투기 패치 회피, 0-C). plan.md 는 M-1 완료 시 완료보고서로 갱신.
