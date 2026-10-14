import pickle,glob,os
from .integration.timeframes import FrameBook
from .rolling_market_facts import RollingMarketFacts
TARGET=1581218100
p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
book=FrameBook(); f=RollingMarketFacts()
for b in p['streams'][('BTCUSDT','5m')]:
 d=book.on_bar(b)
 if '15m' not in d: continue
 q=d['15m']; z=f.compact_before(q,1)
 if q.close_at==TARGET:
  print('target bar',q)
  print('before len seq last_close',len(f.d),f.seq,f.last_close)
  print('compact',z)
  print('trsum',f.tr_sum,'trlen',len(f.tr_q),'atr',f.tr_sum/31 if len(f.d)==32 else None)
  print('lohi',f.lo_q[0] if f.lo_q else None,f.hi_q[0] if f.hi_q else None)
  print('fast_hi',f.fast_hi_q[0] if f.fast_hi_q else None)
  if z: print('range/atr10/cond',z[8]-z[7],z[4]*10,(z[8]-z[7])<=z[4]*10)
  print('window firstlast',f.d[0].close_at if f.d else None,f.d[-1].close_at if f.d else None)
  break
 f.commit(q)
