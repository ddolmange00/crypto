import pickle,glob,os,time
from dataclasses import asdict
from .native_execution_replay import NativeExec
from .primitive_management_feed import PrimitiveFeed
from .integration.timeframes import FrameBook
from .rolling_market_facts import RollingMarketFacts
from .integration.activation import Activation

def main():
 t0=time.perf_counter(); p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb')); t1=time.perf_counter()
 o=pickle.load(open(r'research\lab\results\oracle_A_full_trace_v2.pkl','rb')); t2=time.perf_counter()
 n=NativeExec(); feed=PrimitiveFeed(); book=FrameBook(); facts=RollingMarketFacts(); evidence=[Activation(pb,s) for pb in ('PB01','PB02','PB03','PB05') for s in (1,-1)]
 acts={}
 for s in o['activated_scenarios']: acts.setdefault(s['born_at'],[]).append(s)
 mg=[]; submitted=[]; deferred=0; t3=time.perf_counter()
 for b in p['streams'][('BTCUSDT','5m')]:
  n.on_bar(b); done=book.on_bar(b); ev=[]
  if '15m' in done:
   for det in evidence:
    sf=facts.compact_before(done['15m'],det.side); det.on_bar(b,done,book,shared_facts=sf); ev += [asdict(x) for x in det.compiled_final]
  for cid in sorted(list(n.active)):
   c=n.campaigns[cid]
   if book.gap: feed.memory.pop(cid,None); c['opposition'].clear()
   for e in feed.on_close(cid,c,b,book): mg.append(e); n.on_management(cid,e,b.available_at)
   for x in ev:
    for e in feed.register_opposition(cid,c,x,b): mg.append(e); n.on_management(cid,e,b.available_at)
  for s in acts.get(b.close_at,[]):
   if n.occupied(): deferred+=1
   else: n.submit(s); submitted.append(s['scenario_id'])
  if '15m' in done: facts.commit(done['15m'])
 t4=time.perf_counter(); omg=o['management']; ofx=o['effects']; km=kf=0
 while km<min(len(mg),len(omg)) and mg[km]==omg[km]: km+=1
 while kf<min(len(n.effects),len(ofx)) and n.effects[kf]==ofx[kf]: kf+=1
 exact=len(mg)==len(omg)==km and len(n.effects)==len(ofx)==kf and submitted==list(o['submitted'].keys())
 t5=time.perf_counter()
 print('DATA_LOAD',t1-t0,'ORACLE_LOAD',t2-t1,'SETUP',t3-t2,'KERNEL',t4-t3,'VERIFY',t5-t4,'TOTAL',t5-t0)
 print('BARS',len(p['streams'][('BTCUSDT','5m')]),'MG',len(mg),'FX',len(n.effects),'EXACT',exact)
if __name__=='__main__': main()
