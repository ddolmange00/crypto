import pickle,glob,os,time
import numpy as np
from .integration.timeframes import FrameBook

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb')); bars=p['streams'][('BTCUSDT','5m')]
 n=len(bars); ready=np.zeros(n,np.uint8); resist=np.full(n,np.nan); book=FrameBook(); t=time.perf_counter()
 for i,b in enumerate(bars):
  book.on_bar(b); ctx=book.context(b.c,1,b.available_at); ready[i]=ctx['ready']
  if ctx['resistance'] is not None: resist[i]=ctx['resistance'].price
 print('built',n,'seconds',time.perf_counter()-t,'ready',int(ready.sum()),'resist',int(np.isfinite(resist).sum()))
 np.savez(r'research\lab\results\vcsp_context_A.npz',ready=ready,resist=resist)
if __name__=='__main__':main()
