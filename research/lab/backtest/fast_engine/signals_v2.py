"""Strict O(N) C-E1 signal path: no historical pivot rescans."""
from __future__ import annotations
from collections import deque
from research.lab.strategy_campaign_bt.data.causal import detect_pivots
from research.lab.strategy_campaign_bt.data.models import Bar,EntrySignal
from research.lab.strategy_campaign_bt.state.models import MarketStage

def fast_ce1_signals_v2(bars:list[Bar],epsilon_bps:float=5.0)->list[EntrySignal]:
    by_avail={}
    for p in detect_pivots(bars): by_avail.setdefault(p.available_at,[]).append(p)
    last_low=last_high=None; max_high_after_low=None; min_low_after_high=None
    closes=deque(maxlen=21); out=[]
    for i,b in enumerate(bars):
        for p in by_avail.get(i,[]):
            if p.kind=='LOW':
                last_low=p; max_high_after_low=None
                if last_high is not None and p.idx>last_high.idx:
                    min_low_after_high=p.price if min_low_after_high is None else min(min_low_after_high,p.price)
            else:
                last_high=p; min_low_after_high=None
                if last_low is not None and p.idx>last_low.idx:
                    max_high_after_low=p.price if max_high_after_low is None else max(max_high_after_low,p.price)
        closes.append(b.close)
        if i<60 or last_low is None or last_high is None or len(closes)<21: continue
        c=list(closes); mf=sum(c[-5:])/5; ms=sum(c[-20:])/20; pf=sum(c[-6:-1])/5
        rng=max(c[-20:])-min(c[-20:]); stage=MarketStage.UNKNOWN
        if rng>0 and abs(b.close-b.open)/rng>0.35 and abs(c[-1]/c[-2]-1)>0.02: stage=MarketStage.SHOCK
        elif mf>ms and c[-1]>=pf: stage=MarketStage.ADVANCE
        elif mf>ms: stage=MarketStage.PULLBACK
        elif mf<ms and c[-1]<=pf: stage=MarketStage.WEAKENING
        elif mf<ms: stage=MarketStage.RESUME
        eps=b.close*epsilon_bps/10000
        if stage in (MarketStage.RESUME,MarketStage.ADVANCE) and max_high_after_low is not None and b.close>max_high_after_low+eps:
            out.append(EntrySignal(i,i,'LONG',b.close,'C-E1/c-e1-frozen-v1')); continue
        if stage in (MarketStage.RESUME,MarketStage.WEAKENING) and min_low_after_high is not None and b.close<min_low_after_high-eps:
            out.append(EntrySignal(i,i,'SHORT',b.close,'C-E1/c-e1-frozen-v1'))
    return out
