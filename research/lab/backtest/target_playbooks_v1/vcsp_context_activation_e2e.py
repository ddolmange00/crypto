import pickle,glob,os,time,statistics
import numpy as np
from .vcsp_context_fused import agg_piv,pivots
from .vcsp_activation_exact import k

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb')); setups,o=pickle.load(open(r'research\lab\results\oracle_A_activation_details.pkl','rb')); ref=np.load(r'research\lab\results\vcsp_context_A.npz')
 b=p['streams'][('BTCUSDT','5m')];ts=np.array([x.close_at for x in b],np.int64);op=np.array([x.o for x in b]);h=np.array([x.h for x in b]);l=np.array([x.l for x in b]);c=np.array([x.c for x in b]);sa=np.array([x[0] for x in setups],np.int64);st=np.array([x[1] for x in setups]);si=np.array([x[2] for x in setups])
 # warm compiled kernels; projection remains certified primitive cache until fused projection lands
 a1=agg_piv(ts,op,h,l,c,3600);a4=agg_piv(ts,op,h,l,c,14400);pivots(a1[0],a1[1],a1[2]);pivots(a4[0],a4[1],a4[2]);k(ts,c,ref['ready'],ref['resist'],sa,st,si)
 xs=[]; ctxs=[]; acts=[]; native=None
 for _ in range(20):
  t=time.perf_counter(); a1=agg_piv(ts,op,h,l,c,3600);a4=agg_piv(ts,op,h,l,c,14400);p1=pivots(a1[0],a1[1],a1[2]);p4=pivots(a4[0],a4[1],a4[2]);t1=time.perf_counter();ot,ok=k(ts,c,ref['ready'],ref['resist'],sa,st,si);t2=time.perf_counter();ctxs.append(t1-t);acts.append(t2-t1);xs.append(t2-t)
 mp={1:'expired_or_invalid',2:'context_not_ready',4:'target_distance_below_cost',5:'activated'};native=[(int(x),mp[int(y)]) for x,y in zip(ot,ok)];d=0
 while d<min(len(native),len(o)) and native[d]==o[d]:d+=1
 print('CTX_ms',statistics.median(ctxs)*1000,'ACT_ms',statistics.median(acts)*1000,'E2E_ms',statistics.median(xs)*1000,'BEST',min(xs)*1000)
 print('PARITY',len(native),len(o),d,'EXACT',d==len(o)==len(native),'pivots',len(p1[0]),len(p4[0]))
 print('NOTE projection=certified cached arrays; aggregation+pivots are fresh VCSP each run')
if __name__=='__main__':main()
