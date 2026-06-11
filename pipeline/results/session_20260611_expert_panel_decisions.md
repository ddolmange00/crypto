# 세션 결과 — 전문가 패널 결정(주인님 대기항목) + −EV 진단 확정 (2026-06-11)

> 주인님 지시: "주인님 결정 대기 항목들을 코덱스·GPT-Pro + 전문 전략가 패널 소환해 토론·결정해 진행."
> 방식: 독립 Codex(gpt-5.5 xhigh) + 4-렌즈 전략가 패널(quant-EV·risk-survival·microstructure·regime-skeptic)
> 둘 다 **실측 데이터**로 판정. ⚠️ 승률 100%는 환상 — 목표=양(+) 위험조정 기대값 + 생존.

## ⛔ 냉정한 진단 (Codex+패널 5/5 합의, 실데이터 검증)
**시스템은 현재 edge 미입증 = 구조적 −EV.** 다중표본 엔진 전부 음수 net-R(Scalp1m −0.88·Scalp3m −0.35·
Breakdown −0.15·LSR −0.18·Day15m −0.04 …). 백테 selectivity sweep 140 spec **holdout 생존 0/140**(best
taker −0.0004/maker −0.0003). R5 grade_min sweep PF 0.50→0.73 단조개선이나 여전 음수. **튜닝·게이팅·
사이징·실행으로 못 고친다 = 진입 selection 자체가 레버**(median MFE 0.31R, 끝자락 진입).

## ⭐ D8 최우선 1수 실행 = regime net-R split (만장일치) → **어느 regime도 +EV 아님**
| regime | n | meanR | 해석 |
|---|---|---|---|
| down_chop | 1 | +0.34 | 노이즈(단일) |
| **down_trend** | 44 | **−0.129**(CI∋0) | 숏 home인데 음수, **37/44 TIME_STOP**=끝자락 숏·follow-through 부재 |
| **up_trend** | 23 | **−0.189** | 상승추세에 숏=역행 |
| **up_chop** | 12 | **−0.487** | up-chop에 숏=최악 |
→ regime gate로 구제 불가. **봇이 up_trend/up_chop에 숏쳐서(역행) 죽고, down_trend서도 끝자락이라 타임아웃.**

## 결정 (D1~D8, Codex+패널 합의)
- **D1 LSR symbol-blind**: 4/4 합의 = mis-spec(버그). **enforce 가능(suppression-only)**: 절대트리거 AND
  자기 percentile 극단(≥p90/≤p10)일 때만 발화 = entries만 *제거*(risk-monotonic, −EV book이라 무코호트 가능)
  + 심볼/일 LSR endorsement 캡. 단 microstructure가 짚은 **BTC/ETH 2.6–2.8 +0.149 pocket 보존**(절대=필요조건
  유지로 alt-median junk만 클립). 전체 percentile 치환은 observe 유지(cohort gate). **codex_required(/codex-quant)**.
  ⚠️Codex는 "지금 enforce 금지, observe 가속"으로 더 보수적 — 패널은 suppression-only는 risk-monotonic이라 OK.
- **D2 100% 숏 monoculture**: 4/4 = 제한 방향. **concentration 캡 = enforce-eligible(risk-monotonic)** +
  **up_trend/up_chop 숏 차단**(데이터: −0.19/−0.49 역행) = regime-confirmed shorts. blanket ban 금지.
  regime/structure confirmation은 observe-first. ⚠️**주인님 short-defer(0607)와 표면충돌 — 단 "숏 R&D 보류"와
  "live 100%숏 농도 캡"은 양립**(패널 만장일치 캡 권고). 재고 요청.
- **D3 rvol_tod**: 4/4 = **keep-observe(주인님 결정 ratify)**. +measurement/gating 디커플 옵션(학습입력은 tod, 게이팅은 보수).
- **D4 weapon LEARNED flag**: 4/4 = **OFF 유지**. 켜면 n≥50 도달 시 −EV·noise 표본으로 무리뷰 자동학습=anti-edge.
- **D5 maker testnet**: 4/4 = **defer**. maker=bleed 축소지 edge 생성 아님(0/140 생존). testnet=non-adversarial로 fill 과대.
- **D6 ladder/pyramid**: 4/4 = **defer**. force-multiplier가 −EV에 size 얹음. **hard blocker: SL-sign fix 미해결**.
- **D7 cohort 임계(n≥30/50)**: 4/4 = **유지(낮추지 마)**. 대신 **feature 단위 pooling**(over_extension n38·lsr_pct n42)
  + 저빈도 엔진은 **backtest holdout로 평가**(per-engine live n=50 영영 불가). ad hoc 하향 금지.
- **D8 META(만장일치)**: **machinery 확장 STOP, entry-selection으로 pivot**. regime split(완료=무 +EV) →
  **신규 anticipatory(움직임 *전*) 진입 family를 walk-forward holdout서 입증**(over_extension_gate 방향).
  stop-rule: 2~3개 다른 family도 0 생존이면 "이 TF/asset/style은 edge 없음" 정직 결론, 11번째 observe 플래그 금지.

## 의미 = 프로젝트 focus 전환
observe→enforce·codex·hygiene 규율은 **유지(좋음)**하되, **−EV 시스템을 정밀 계측만 하는 것 STOP**.
다음 고레버리지 = ①(즉시·hygiene) D1 suppression+D2 캡(codex-gated, risk-monotonic 출혈감소) ②(본질) D8
anticipatory entry family holdout 입증. R-트랙 enforce 대기는 "더 정밀한 −EV 측정"이라 후순위.

산출=`pipeline/results/session_20260611_expert_panel_decisions.md`. 워크플로 wl86jo927 + Codex thread 019eb527.
