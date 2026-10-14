import pickle,glob,os,time,statistics
import numpy as np
from numba import njit

@njit(cache=True)
def kernel(ts,close,sa,st,si):
 n=ts.size; out_t=np.empty(2048,np.int64); out_k=np.empty(2048,np.int8); oi=0; sj=0; armed=False; at=0; trigger=0.; inv=0.
 for i in range(n):
  if armed and ts[i]>at:
   if ts[i]-at>1800 or close[i]<=inv: out_t[oi]=ts[i]; out_k[oi]=1; oi+=1; armed=False
   elif close[i]-trigger>close[i]*5/10000:
    # context-dependent branches intentionally deferred to precomputed causal context layer
    out_t[oi]=ts[i]; out_k[oi]=9; oi+=1; armed=False
  while sj<sa.size and sa[sj]==ts[i]:
   at=sa[sj]; trigger=st[sj]; inv=si[sj]; armed=True; sj+=1
 return out_t[:oi],out_k[:oi]

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb')); setups,oracle=pickle.load(open(r'research\lab\results\oracle_A_activation_details.pkl','rb'))
 b=p['streams'][('BTCUSDT','5m')]; ts=np.array([x.close_at for x in b],np.int64); c=np.array([x.c for x in b]); sa=np.array([x[0] for x in setups],np.int64); st=np.array([x[1] for x in setups]); si=np.array([x[2] for x in setups])
 kernel(ts[:10],c[:10],sa[:0],st[:0],si[:0]); xs=[]
 for _ in range(10): t=time.perf_counter(); ot,ok=kernel(ts,c,sa,st,si); xs.append(time.perf_counter()-t)
 print('VCSP_ACTIVATION_STAGE1 median',statistics.median(xs),'best',min(xs),'events',len(ot),'oracle',len(oracle)); print('kinds',{int(k):int((ok==k).sum()) for k in np.unique(ok)})
if __name__=='__main__':main()
