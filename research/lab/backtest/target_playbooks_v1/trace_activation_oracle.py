import pickle,glob,os
from .integration.timeframes import FrameBook
from .integration.activation import Activation
from .rolling_market_facts import RollingMarketFacts

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 book=FrameBook(); act=Activation('A',1); facts=RollingMarketFacts(); tr=[]; prev={}
 keys=('expired_or_invalid','context_not_ready','target_already_passed','target_distance_below_cost','activated')
 for b in p['streams'][('BTCUSDT','5m')]:
  done=book.on_bar(b); f=facts.compact_before(done['15m'],1) if '15m' in done else None
  before={k:act.counts[k] for k in keys}; out,raw=act.on_bar(b,done,book,shared_facts=f)
  for k in keys:
   d=act.counts[k]-before[k]
   if d: tr.extend((b.close_at,k) for _ in range(d))
  if '15m' in done: facts.commit(done['15m'])
 print('counts',{k:act.counts[k] for k in keys},'setups',act.counts['setups'],'trace',len(tr),'first',tr[:12])
 pickle.dump(tr,open(r'research\lab\results\oracle_A_activation_trace.pkl','wb'))
if __name__=='__main__': main()
