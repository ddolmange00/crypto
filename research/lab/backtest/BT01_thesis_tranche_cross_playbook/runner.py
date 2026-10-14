from __future__ import annotations
import csv, io, json, math, zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
ARCHIVE = ROOT / 'research/lab/Kraken_OHLCVT.zip'
START, END = 1577836800, 1735689600
FEE_BPS, SLIP_BPS = 5.0, 2.0

@dataclass
class Bar:
    ts:int; o:float; h:float; l:float; c:float; v:float

def load_bars():
    bars=[]
    with zipfile.ZipFile(ARCHIVE) as z:
        with z.open('master_q4/XBTUSD_15.csv') as fh:
            for r in csv.reader(io.TextIOWrapper(fh,encoding='utf-8')):
                ts=int(r[0])
                if ts<START: continue
                if ts>=END: break
                o,h,l,c,v=map(float,r[1:6])
                if not all(math.isfinite(x) for x in (o,h,l,c,v)): raise ValueError(ts)
                bars.append(Bar(ts,o,h,l,c,v))
    return bars

def atr(b,i,n=14):
    lo=max(1,i-n+1); xs=[]
    for j in range(lo,i+1):
        xs.append(max(b[j].h-b[j].l,abs(b[j].h-b[j-1].c),abs(b[j].l-b[j-1].c)))
    return sum(xs)/len(xs) if xs else b[i].h-b[i].l

from functools import lru_cache

def pivots(b,k=2):
    hi=[]; lo=[]
    for i in range(k,len(b)-k):
        w=b[i-k:i+k+1]
        if b[i].h==max(x.h for x in w): hi.append((i+k,i,b[i].h))
        if b[i].l==min(x.l for x in w): lo.append((i+k,i,b[i].l))
    return hi,lo

def stage(b,i):
    if i<20:return 'UNKNOWN'
    cs=[x.c for x in b[i-19:i+1]]; f=sum(cs[-5:])/5; s=sum(cs)/20
    pf=sum(cs[-6:-1])/5
    if f>s and cs[-1]>=pf:return 'ADVANCE'
    if f>s:return 'PULLBACK'
    if f<s and cs[-1]<=pf:return 'WEAKENING'
    if f<s:return 'RESUME'
    return 'UNKNOWN'

def fill(side,px,buy=True):
    sign=1 if ((side=='LONG')==buy) else -1
    return px*(1+sign*SLIP_BPS/10000)

def signals(b):
    hs,ls=pivots(b); ah=[]; al=[]; hp=lp=0; last_h=last_l=None; out=[]
    for i in range(len(b)):
        while hp<len(hs) and hs[hp][0]<=i: last_h=hs[hp]; hp+=1
        while lp<len(ls) and ls[lp][0]<=i: last_l=ls[lp]; lp+=1
        if i<60 or last_h is None or last_l is None: continue
        px=b[i].c; eps=px*0.0005; st=stage(b,i)
        if last_l[1]>last_h[1]:
            highs=[x for x in hs if x[0]<=i and x[1]>last_l[1]]
            if highs and st in ('RESUME','ADVANCE') and px>max(x[2] for x in highs)+eps:
                out.append((i,'LONG'))
        elif last_h[1]>last_l[1]:
            lows=[x for x in ls if x[0]<=i and x[1]>last_h[1]]
            if lows and st in ('RESUME','WEAKENING') and px<min(x[2] for x in lows)-eps:
                out.append((i,'SHORT'))
    return out

def close_pnl(side,ep,xp,q): return (xp-ep)*q*(1 if side=='LONG' else -1)
def fee(px,q): return abs(px*q)*FEE_BPS/10000

def run_variant(b,sigs,name):
    all_hs,all_ls=pivots(b)
    flags={
      'B0':(False,False,False,False),'B1':(False,False,False,False),
      'B2':(True,False,False,False),'B3':(True,True,False,False),
      'B4':(True,True,False,False),'B5':(True,True,True,False),
      'B6':(True,True,True,True),'B7':(True,True,True,True),'B8':(True,True,True,True)}[name]
    tranche,protect,pyramid,reentry=flags; sm={i:s for i,s in sigs}; pos=[]; trades=[]; cooldown=-1
    realized=fees=0.; eqcurve=[]; initial=10000.; consumed=set(); last_target_event={}
    for i,bar in enumerate(b):
        if not pos and i>cooldown and i-1 in sm and (i-1,sm[i-1]) not in consumed:
            side=sm[i-1]; ep=fill(side,bar.o,True); r=2*atr(b,i-1); inv=b[i-1].c*(.97 if side=='LONG' else 1.03)
            weights=[('CORE',.4),('TACTICAL',.35),('EXPANSION',.25)] if tranche else [('WHOLE',1.)]
            for role,q in weights: pos.append({'side':side,'role':role,'ep':ep,'q':q,'stop':ep-r if side=='LONG' else ep+r,'r0':r,'inv':inv,'born':i,'partial':False})
            fees+=fee(ep,1.); consumed.add((i-1,side))
        # Stops/targets use protection known before this bar; updates apply next bar.
        closed=[]
        for p in pos:
            side=p['side']; stop=p['stop']; target=p['ep']+(2*p['r0'] if side=='LONG' else -2*p['r0'])
            inv=(bar.c<=p['inv'] if side=='LONG' else bar.c>=p['inv'])
            hs=(bar.l<=stop if side=='LONG' else bar.h>=stop); ht=(bar.h>=target if side=='LONG' else bar.l<=target)
            reason=x=None
            if inv: reason='INVALID'; x=bar.c
            elif hs: reason='STOP'; x=stop
            elif ht:
                if name in ('B7','B8') and p['role']=='CORE':
                    # target becomes event; keep runner, structural floor handled below
                    last_target_event[id(p)]=i
                elif tranche and p['role']=='TACTICAL' and not p['partial']:
                    q=p['q']; x=target; reason='TACTICAL_TARGET'
                else: x=target; reason='TARGET'
            if x is not None:
                xp=fill(side,x,False); pnl=close_pnl(side,p['ep'],xp,p['q']); f=fee(xp,p['q'])
                realized+=pnl; fees+=f; trades.append((side,p['role'],pnl-f,reason,i-p['born'])); closed.append(p)
        pos=[p for p in pos if p not in closed]
        # causal structural floor from pivots available by previous close
        if protect and pos and i>=2:
            hs0=[x for x in all_hs if x[0]<i]; ls0=[x for x in all_ls if x[0]<i]
            for p in pos:
                a=atr(b,i-1); buf=max(bar.c*.0005,a*.1,a*.25)
                if p['side']=='LONG' and ls0:
                    cand=ls0[-1][2]-buf
                    if cand>p['stop'] and cand<bar.c:p['stop']=cand
                elif p['side']=='SHORT' and hs0:
                    cand=hs0[-1][2]+buf
                    if cand<p['stop'] and cand>bar.c:p['stop']=cand
        # structural resume add: only fresh confirmed pivot sequence, max gross 1.5
        if pyramid and pos and i>0 and sum(p['q'] for p in pos)<1.5:
            side=pos[0]['side']; hs0=[x for x in all_hs if x[0]<=i]; ls0=[x for x in all_ls if x[0]<=i]; key=None
            if side=='LONG' and ls0 and hs0:
                low=ls0[-1]; after=[h for h in hs0 if h[1]>low[1]]
                if after and bar.c>after[-1][2]*1.0005:key=('L',low[1],after[-1][1])
            elif side=='SHORT' and hs0 and ls0:
                high=hs0[-1]; after=[l for l in ls0 if l[1]>high[1]]
                if after and bar.c<after[-1][2]*.9995:key=('S',high[1],after[-1][1])
            if key and key not in consumed:
                q=min(.25,1.5-sum(p['q'] for p in pos)); ep=fill(side,bar.c,True); r=2*atr(b,i)
                pos.append({'side':side,'role':'EXPANSION','ep':ep,'q':q,'stop':ep-r if side=='LONG' else ep+r,'r0':r,'inv':pos[0]['inv'],'born':i,'partial':False});fees+=fee(ep,q);consumed.add(key)
        if not pos and closed: cooldown=i if reentry else i+50
        mtm=sum(close_pnl(p['side'],p['ep'],bar.c,p['q']) for p in pos)
        eqcurve.append(initial+realized-fees+mtm)
    if pos:
        bar=b[-1]
        for p in pos:
            xp=fill(p['side'],bar.c,False); pnl=close_pnl(p['side'],p['ep'],xp,p['q']); f=fee(xp,p['q'])
            realized+=pnl;fees+=f;trades.append((p['side'],p['role'],pnl-f,'EOP',len(b)-1-p['born']))
    net=realized-fees; wins=[x[2] for x in trades if x[2]>0]; losses=[x[2] for x in trades if x[2]<0]
    peak=eqcurve[0] if eqcurve else initial; mdd=0.
    for e in eqcurve:
        peak=max(peak,e); mdd=max(mdd,(peak-e)/peak if peak>0 else float('inf'))
    return {'variant':name,'net_pnl':net,'terminal_equity':initial+net,'trades':len(trades),'win_rate':len(wins)/len(trades) if trades else 0,'profit_factor':sum(wins)/-sum(losses) if losses else None,'fees':fees,'max_drawdown':mdd,'adds':sum(1 for x in trades if x[1]=='EXPANSION'),'by_role':{r:sum(x[2] for x in trades if x[1]==r) for r in ('WHOLE','CORE','TACTICAL','EXPANSION')}}

def main():
    b=load_bars(); sig=signals(b); variants=[run_variant(b,sig,x) for x in [f'B{i}' for i in range(9)]]
    out={'coverage':{'start':'2020-01-01','end':'2024-12-31','bars':len(b),'expected':(END-START)//900,'missing':(END-START)//900-len(b)},'signals':len(sig),'costs':{'fee_bps_side':FEE_BPS,'slippage_bps_side':SLIP_BPS,'funding':0},'variants':variants,'limitations':['BTCUSD Kraken spot OHLCV only','B4 cross-playbook event has no independent PB02-PB05 historical event stream in current runner; equals B3','B5 uses causal pullback-resume proxy, not full failed-opposition sequence','fixed gross quantity research accounting; no futures margin/liquidation/funding history']}
    print(json.dumps(out,ensure_ascii=False))
if __name__=='__main__':main()
