import pickle,glob,os
from .integration.timeframes import FrameBook
from .integration.activation import Activation
from .rolling_market_facts import RollingMarketFacts

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 book=FrameBook(); a=Activation('A',1); f=RollingMarketFacts(); setups=[]; decisions=[]
 keys=('expired_or_invalid','context_not_ready','target_already_passed','target_distance_below_cost','activated')
 for b in p['streams'][('BTCUSDT','5m')]:
  done=book.on_bar(b); sf=f.compact_before(done['15m'],1) if '15m' in done else None
  before={k:a.counts[k] for k in keys}; out,raw=a.on_bar(b,done,book,shared_facts=sf)
  if a.compiled_final:
   s=a.armed.scenario if a.armed else None
   if s: setups.append((a.armed.armed_at,a.armed.trigger,s.invalidation,s.target))
  for k in keys:
   if a.counts[k]>before[k]: decisions.append((b.close_at,k))
  if '15m' in done:f.commit(done['15m'])
 print('setups',len(setups),'decisions',len(decisions),'counts',{k:a.counts[k] for k in keys})
 pickle.dump((setups,decisions),open(r'research\lab\results\oracle_A_activation_details.pkl','wb'))
if __name__=='__main__':main()
