import pickle,glob,os,time,statistics,numpy as np
from .vcsp_context_fused import agg_piv
from .vcsp_projection import project
from .vcsp_activation_exact import k
def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'));setups,o=pickle.load(open(r'research\lab\results\oracle_A_activation_details.pkl','rb'));b=p['streams'][('BTCUSDT','5m')]
 ts=np.array([x.close_at for x in b],np.int64);op=np.array([x.o for x in b]);h=np.array([x.h for x in b]);l=np.array([x.l for x in b]);c=np.array([x.c for x in b]);sa=np.array([x[0] for x in setups],np.int64);st=np.array([x[1] for x in setups]);si=np.array([x[2] for x in setups])
 a1=agg_piv(ts,op,h,l,c,3600);a4=agg_piv(ts,op,h,l,c,14400);r,z=project(ts,c,a1[0],a1[1],a1[2],a4[0],a4[1],a4[2]);k(ts,c,r,z,sa,st,si)
 xs=[];parts=[]
 for _ in range(10):
  t=time.perf_counter();a1=agg_piv(ts,op,h,l,c,3600);a4=agg_piv(ts,op,h,l,c,14400);t1=time.perf_counter();r,z=project(ts,c,a1[0],a1[1],a1[2],a4[0],a4[1],a4[2]);t2=time.perf_counter();ot,ok=k(ts,c,r,z,sa,st,si);t3=time.perf_counter();xs.append(t3-t);parts.append((t1-t,t2-t1,t3-t2))
 mp={1:'expired_or_invalid',2:'context_not_ready',4:'target_distance_below_cost',5:'activated'};native=[(int(x),mp[int(y)]) for x,y in zip(ot,ok)];d=0
 while d<min(len(native),len(o)) and native[d]==o[d]:d+=1
 med=lambda q:statistics.median([x[q] for x in parts])*1000
 print('AGG_ms',med(0),'PROJECT_ms',med(1),'ACT_ms',med(2),'RAW_E2E_ms',statistics.median(xs)*1000,'BEST',min(xs)*1000)
 print('PARITY',len(native),len(o),d,'EXACT',d==len(o)==len(native));print('counts',{v:sum(y==v for _,y in native) for v in mp.values()})
 if d<len(o):print('DIV',native[max(0,d-2):d+3],o[max(0,d-2):d+3])
if __name__=='__main__':main()
