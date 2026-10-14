import pickle,glob,os,time,statistics
import numpy as np
from numba import njit
@njit(cache=True)
def k(ts,c,ready,resist,sa,st,si):
 ot=np.empty(1024,np.int64); ok=np.empty(1024,np.int8); oi=sj=0; armed=False; at=0; trig=inv=0.
 for i in range(ts.size):
  if armed and ts[i]>at:
   if ts[i]-at>1800 or c[i]<=inv: ot[oi]=ts[i];ok[oi]=1;oi+=1;armed=False
   elif c[i]-trig>c[i]*5/10000:
    if ready[i]==0: ot[oi]=ts[i];ok[oi]=2;oi+=1
    else:
     r=resist[i]
     if not np.isnan(r) and r-c[i]<=c[i]*14/10000: ot[oi]=ts[i];ok[oi]=4;oi+=1;armed=False
     else: ot[oi]=ts[i];ok[oi]=5;oi+=1;armed=False
  while sj<sa.size and sa[sj]==ts[i]: at=sa[sj];trig=st[sj];inv=si[sj];armed=True;sj+=1
 return ot[:oi],ok[:oi]
def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb')); setups,o=pickle.load(open(r'research\lab\results\oracle_A_activation_details.pkl','rb')); x=np.load(r'research\lab\results\vcsp_context_A.npz')
 b=p['streams'][('BTCUSDT','5m')]; ts=np.array([z.close_at for z in b],np.int64); c=np.array([z.c for z in b]); sa=np.array([z[0] for z in setups],np.int64); st=np.array([z[1] for z in setups]); si=np.array([z[2] for z in setups]); k(ts[:10],c[:10],x['ready'][:10],x['resist'][:10],sa[:0],st[:0],si[:0])
 xs=[]
 for _ in range(20): t=time.perf_counter();ot,ok=k(ts,c,x['ready'],x['resist'],sa,st,si);xs.append(time.perf_counter()-t)
 mp={1:'expired_or_invalid',2:'context_not_ready',4:'target_distance_below_cost',5:'activated'}; native=[(int(t),mp[int(q)]) for t,q in zip(ot,ok)]; d=0
 while d<min(len(native),len(o)) and native[d]==o[d]:d+=1
 print('median_ms',statistics.median(xs)*1000,'best_ms',min(xs)*1000,'native/oracle/div',len(native),len(o),d);print('counts',{v:sum(q==v for _,q in native) for v in mp.values()});print('around',native[max(0,d-2):d+3],o[max(0,d-2):d+3])
if __name__=='__main__':main()
