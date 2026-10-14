import pickle,glob,os
from .integration.timeframes import FrameBook
from .integration.activation import Activation
from .rolling_market_facts import RollingMarketFacts

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 bars=p['streams'][('BTCUSDT','5m')]; book=FrameBook(); act=Activation('A',1); facts=RollingMarketFacts(); tr=[]
 for b in bars:
  done=book.on_bar(b)
  f=facts.compact_before(done['15m'],1) if '15m' in done else None
  _,raw=act.on_bar(b,done,book,shared_facts=f)
  for e in raw: tr.append((e.observed_at,e.kind,e.opportunity_id,e.anchor,e.invalidation))
  if '15m' in done: facts.commit(done['15m'])
 print('oracle trace',len(tr),'setups',act.counts['setups'],'first',tr[:8]); pickle.dump(tr,open(r'research\lab\results\oracle_A_trace.pkl','wb'))
if __name__=='__main__': main()
