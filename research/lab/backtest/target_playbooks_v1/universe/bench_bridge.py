import pickle,glob,os,time
from dataclasses import asdict
from . import MarketCompiler,UniverseSpec
from ..native_execution_replay import NativeExec
from ..primitive_management_feed import PrimitiveFeed
from ..integration.timeframes import FrameBook
from ..rolling_market_facts import RollingMarketFacts
from ..integration.activation import Activation

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb')); bars=p['streams'][('BTCUSDT','5m')]
 oracle=pickle.load(open(r'research\lab\results\oracle_A_full_trace_v2.pkl','rb'))
 t=time.perf_counter();u=MarketCompiler(UniverseSpec('BTCUSDT')).compile(bars);t1=time.perf_counter()
 n=NativeExec();feed=PrimitiveFeed();book=FrameBook();facts=RollingMarketFacts();evidence=[Activation(pb,s) for pb in ('PB01','PB02','PB03','PB05') for s in (1,-1)]
 acts={}
 for s in oracle['activated_scenarios']:acts.setdefault(s['born_at'],[]).append(s)
 mg=[];submitted=[];t2=time.perf_counter()
 for b in bars:
  n.on_bar(b);done=book.on_bar(b);ev=[]
  if '15m' in done:
   for det in evidence:
    sf=facts.compact_before(done['15m'],det.side);det.on_bar(b,done,book,shared_facts=sf);ev += [asdict(x) for x in det.compiled_final]
  for cid in sorted(list(n.active)):
   c=n.campaigns[cid]
   if book.gap:feed.memory.pop(cid,None);c['opposition'].clear()
   for e in feed.on_close(cid,c,b,book):mg.append(e);n.on_management(cid,e,b.available_at)
   for x in ev:
    for e in feed.register_opposition(cid,c,x,b):mg.append(e);n.on_management(cid,e,b.available_at)
  for s in acts.get(b.close_at,[]):
   if not n.occupied():n.submit(s);submitted.append(s['scenario_id'])
  if '15m' in done:facts.commit(done['15m'])
 t3=time.perf_counter();om=oracle['management'];of=oracle['effects'];km=kf=0
 while km<min(len(mg),len(om)) and mg[km]==om[km]:km+=1
 while kf<min(len(n.effects),len(of)) and n.effects[kf]==of[kf]:kf+=1
 exact=len(mg)==len(om)==km and len(n.effects)==len(of)==kf and submitted==list(oracle['submitted'].keys())
 print('UNIVERSE_COMPILE_MS',(t1-t)*1000);print('STRATEGY_BRIDGE_MS',(t3-t2)*1000);print('TOTAL_AFTER_RAW_MS',(t3-t)*1000)
 print('PARITY',exact,'MG',km,len(om),'FX',kf,len(of),'SUB',len(submitted));print('REPORT',n.report())
if __name__=='__main__':main()
