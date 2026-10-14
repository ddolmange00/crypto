"""Strict-O(N) E0 reference-equivalent execution path."""
from __future__ import annotations
from collections import deque
from dataclasses import dataclass
from research.lab.strategy_campaign_bt.execution.costs import fee,slip_fill_price
from research.lab.strategy_campaign_bt.execution.accounting import position_pnl
from research.lab.strategy_campaign_bt.execution.fills import resolve_bar

@dataclass
class FastE0Result:
    realized:float=0.; fees:float=0.; mtm:float=0.; campaigns:int=0
    trades:int=0; wins:int=0; pnl_sum:float=0.; mfe_sum:float=0.; mae_sum:float=0.; hold_sum:int=0
    @property
    def equity(self): return 10000.+self.realized-self.fees+self.mtm

def run_e0_fast(bars,signals,cfg):
    r=FastE0Result(); sig={s.bar_idx:s for s in signals}; active=None; cooldown=-1
    trq=deque(); trsum=0.; atr=[0.]*len(bars)
    for i,b in enumerate(bars):
        if i>0:
            pc=bars[i-1].close; tr=max(b.high-b.low,abs(b.high-pc),abs(b.low-pc)); trq.append(tr); trsum+=tr
            if len(trq)>14: trsum-=trq.popleft()
            atr[i]=trsum/len(trq)
        if active is None and i>cooldown and i>=1 and (i-1) in sig:
            s=sig[i-1]; fill=slip_fill_price(s.side,b.open,cfg.costs,True); a=atr[i-1]
            stop=fill-2*a if s.side=='LONG' else fill+2*a
            inv=(s.anchor_low or bars[i-1].close*.97) if s.side=='LONG' else (s.anchor_high or bars[i-1].close*1.03)
            r.fees+=fee(fill,cfg.costs); r.campaigns+=1
            active=[s.side,fill,stop,inv,i,b.high,b.low]
        if active is None: continue
        side,entry,stop,inv,ei,hi,lo=active; hi=max(hi,b.high); lo=min(lo,b.low); active[5]=hi; active[6]=lo
        r0=abs(entry-stop) or b.close*.01; tgt=entry+2*r0 if side=='LONG' else entry-2*r0
        outcome=resolve_bar(side,b,entry,stop,tgt)
        exit_px=reason=None
        if (b.close<inv if side=='LONG' else b.close>inv): exit_px,reason=b.close,'INVALID'
        elif outcome in ('STOP','ORDER_AMBIGUOUS'): exit_px,reason=stop,'STOP'
        elif outcome=='TARGET': exit_px,reason=tgt,'TARGET'
        if exit_px is not None:
            fill=slip_fill_price(side,exit_px,cfg.costs,False); pnl=position_pnl(side,entry,fill,1.)
            r.realized+=pnl; r.pnl_sum+=pnl; r.fees+=fee(fill,cfg.costs); r.trades+=1; r.wins+=pnl>0
            r.mfe_sum+=(hi-entry if side=='LONG' else entry-lo); r.mae_sum+=(entry-lo if side=='LONG' else hi-entry); r.hold_sum+=i-ei
            active=None; cooldown=i+50
    if active is not None:
        side,entry,stop,inv,ei,hi,lo=active; r.mtm=position_pnl(side,entry,bars[-1].close,1.)
    return r
