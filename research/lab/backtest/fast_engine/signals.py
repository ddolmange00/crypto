"""O(N) equivalent C-E1/PB01 signal generator for large LAB histories."""
from __future__ import annotations
from collections import deque
from research.lab.strategy_campaign_bt.data.causal import detect_pivots
from research.lab.strategy_campaign_bt.data.models import Bar,EntrySignal
from research.lab.strategy_campaign_bt.state.models import MarketStage

def fast_ce1_signals(bars:list[Bar],epsilon_bps:float=5.0)->list[EntrySignal]:
    piv=detect_pivots(bars); by_avail={}
    for p in piv: by_avail.setdefault(p.available_at,[]).append(p)
    lows=[]; highs=[]; out=[]; closes=deque(maxlen=21)
    for i,b in enumerate(bars):
        for p in by_avail.get(i,[]): (lows if p.kind=='LOW' else highs).append(p)
        closes.append(b.close)
        if i<60 or not lows or not highs or len(closes)<21: continue
        c=list(closes); ma_f=sum(c[-5:])/5; ma_s=sum(c[-20:])/20; prev_f=sum(c[-6:-1])/5
        rng=max(c[-20:])-min(c[-20:]); stage=MarketStage.UNKNOWN
        if rng>0 and abs(b.close-b.open)/rng>0.35 and abs(c[-1]/c[-2]-1)>0.02: stage=MarketStage.SHOCK
        elif ma_f>ma_s and c[-1]>=prev_f: stage=MarketStage.ADVANCE
        elif ma_f>ma_s: stage=MarketStage.PULLBACK
        elif ma_f<ma_s and c[-1]<=prev_f: stage=MarketStage.WEAKENING
        elif ma_f<ma_s: stage=MarketStage.RESUME
        eps=b.close*epsilon_bps/10000
        last_low=lows[-1]; hs=[p for p in highs if p.idx>last_low.idx]
        if stage in (MarketStage.RESUME,MarketStage.ADVANCE) and hs and b.close>max(p.price for p in hs)+eps:
            out.append(EntrySignal(i,i,'LONG',b.close,'C-E1/c-e1-frozen-v1')); continue
        last_high=highs[-1]; ls=[p for p in lows if p.idx>last_high.idx]
        if stage in (MarketStage.RESUME,MarketStage.WEAKENING) and ls and b.close<min(p.price for p in ls)-eps:
            out.append(EntrySignal(i,i,'SHORT',b.close,'C-E1/c-e1-frozen-v1'))
    return out
