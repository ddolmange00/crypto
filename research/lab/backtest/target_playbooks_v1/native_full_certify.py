import pickle,glob,os
from dataclasses import asdict
from .native_execution_replay import NativeExec
from .primitive_management_feed import PrimitiveFeed
from .integration.timeframes import FrameBook
from .rolling_market_facts import RollingMarketFacts
from .integration.activation import Activation

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 o=pickle.load(open(r'research\lab\results\oracle_A_full_trace_v2.pkl','rb')); n=NativeExec(); feed=PrimitiveFeed(); book=FrameBook(); facts=RollingMarketFacts()
 evidence=[Activation(pb,sign) for pb in ('PB01','PB02','PB03','PB05') for sign in (1,-1)]
 acts={}
 for s in o['activated_scenarios']:acts.setdefault(s['born_at'],[]).append(s)
 mg=[]; submitted=[]; deferred=0
 for b in p['streams'][('BTCUSDT','5m')]:
  n.on_bar(b); done=book.on_bar(b); ev=[]
  if '15m' in done:
   for det in evidence:
    sf=facts.compact_before(done['15m'],det.side); det.on_bar(b,done,book,shared_facts=sf); ev += [asdict(x) for x in det.compiled_final]
  for cid in sorted(list(n.active)):
   c=n.campaigns[cid]
   if book.gap:feed.memory.pop(cid,None); c['opposition'].clear()
   for e in feed.on_close(cid,c,b,book):mg.append(e); n.on_management(cid,e,b.available_at)
   for x in ev:
    for e in feed.register_opposition(cid,c,x,b):mg.append(e); n.on_management(cid,e,b.available_at)
  for s in acts.get(b.close_at,[]):
   if n.occupied():deferred+=1
   else:n.submit(s); submitted.append(s['scenario_id'])
  if '15m' in done:facts.commit(done['15m'])
 omg=o['management']; ofx=o['effects']; km=0; kf=0
 while km<min(len(mg),len(omg)) and mg[km]==omg[km]:km+=1
 while kf<min(len(n.effects),len(ofx)) and n.effects[kf]==ofx[kf]:kf+=1
 print('submit oracle/native/deferred',len(o['submitted']),len(submitted),deferred)
 print('management oracle/native/first_div',len(omg),len(mg),km)
 if km<min(len(mg),len(omg)):print('MG_ORACLE',omg[km]); print('MG_NATIVE',mg[km])
 print('effects oracle/native/first_div',len(ofx),len(n.effects),kf)
 if kf<min(len(n.effects),len(ofx)):print('FX_ORACLE',ofx[kf]); print('FX_NATIVE',n.effects[kf])
 print('report native',n.report()); print('report oracle',o['report'])
 print('submitted_ids_exact',submitted==list(o['submitted'].keys()))
 if len(mg)==len(omg)==km and len(n.effects)==len(ofx)==kf and submitted==list(o['submitted'].keys()):
  print('NATIVE_FULL_PARITY_EXACT')
if __name__=='__main__':main()
