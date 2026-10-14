"""S001 Compression Resolution Atlas — causal snapshot + future-only labels."""
from __future__ import annotations
from dataclasses import dataclass,asdict
import json,math,statistics
from pathlib import Path
from research.lab.marketdata_v1_adapter import load_bars

ASSETS=('BTCUSDT','ETHUSDT','SOLUSDT','XRPUSDT')
@dataclass
class Event:
    asset:str; tf:str; idx:int; ts:int; width_ratio:float; atr_ratio:float
    volume_ratio:float; slope:float; close_pos:float; ret20:float
    label:str=''; fwd_ret:float=0.; mfe:float=0.; mae:float=0.; resolve_bars:int=0

def mean(x): return sum(x)/len(x) if x else 0.
def detect(b,asset,tf='15m',w=24):
    out=[]
    for i in range(max(60,2*w),len(b)-48):
        cur=b[i-w+1:i+1]; prev=b[i-2*w+1:i-w+1]
        hi=max(x.high for x in cur); lo=min(x.low for x in cur); phi=max(x.high for x in prev); plo=min(x.low for x in prev)
        width=(hi-lo)/b[i].close; pwidth=(phi-plo)/b[i-w].close
        if pwidth<=0 or width/pwidth>.70: continue
        trs=[x.high-x.low for x in cur]; ptr=[x.high-x.low for x in prev]
        atrr=mean(trs)/(mean(ptr) or 1); vr=mean([x.volume for x in cur])/(mean([x.volume for x in prev]) or 1)
        if atrr>.80: continue
        slope=(cur[-1].close-cur[0].close)/(cur[0].close*w); pos=(b[i].close-lo)/(hi-lo or 1)
        out.append(Event(asset,tf,i,b[i].ts,width/pwidth,atrr,vr,slope,pos,b[i].close/b[i-20].close-1))
    return out
def label(b,e,h=48,threshold=.015):
    entry=b[e.idx].close; fut=b[e.idx+1:e.idx+h+1]
    rets=[x.close/entry-1 for x in fut]; e.mfe=max(rets); e.mae=min(rets); e.fwd_ret=rets[-1]
    up=next((j+1 for j,r in enumerate(rets) if r>=threshold),None); dn=next((j+1 for j,r in enumerate(rets) if r<=-threshold),None)
    if up and (not dn or up<dn): e.label='UP'; e.resolve_bars=up
    elif dn: e.label='DOWN'; e.resolve_bars=dn
    else: e.label='NO_RESOLUTION'; e.resolve_bars=h
    return e

def main():
    events=[]
    for a in ASSETS:
        b=load_bars(a,'15m'); es=detect(b,a); events.extend(label(b,e) for e in es); print(a,len(es),flush=True)
    root=Path(__file__).parent/'results'/'S001'; root.mkdir(parents=True,exist_ok=True)
    (root/'events.jsonl').write_text('\n'.join(json.dumps(asdict(e)) for e in events),encoding='utf-8')
    labels={k:sum(e.label==k for e in events) for k in ('UP','DOWN','NO_RESOLUTION')}
    summary={'events':len(events),'labels':labels,'up_rate':labels['UP']/len(events),'down_rate':labels['DOWN']/len(events),
             'mean_mfe':mean([e.mfe for e in events]),'mean_mae':mean([e.mae for e in events])}
    (root/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8'); print(summary)
if __name__=='__main__': main()
