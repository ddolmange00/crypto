import pickle,glob,os,time,statistics,numpy as np
from .vcsp_context_fused import agg_piv
from .vcsp_projection_sparse import project_needed
def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'));s,o=pickle.load(open(r'research\lab\results\oracle_A_activation_details.pkl','rb'));ref=np.load(r'research\lab\results\vcsp_context_A.npz');b=p['streams'][('BTCUSDT','5m')]
 ts=np.array([x.close_at for x in b],np.int64);op=np.array([x.o for x in b]);h=np.array([x.h for x in b]);l=np.array([x.l for x in b]);c=np.array([x.c for x in b]);idx={int(t):i for i,t in enumerate(ts)};need=np.array(sorted(set(idx[t] for t,_ in o)),np.int64)
 a1=agg_piv(ts,op,h,l,c,3600);a4=agg_piv(ts,op,h,l,c,14400);project_needed(ts,c,a1[0],a1[1],a4[0],a4[1],need);xs=[]
 for _ in range(20):q=time.perf_counter();r,z=project_needed(ts,c,a1[0],a1[1],a4[0],a4[1],need);xs.append(time.perf_counter()-q)
 rr=ref['ready'][need];rz=ref['resist'][need]; ready_match=int((r==rr).sum()); finite=np.isfinite(z)&np.isfinite(rz); price_match=int(np.isclose(z[finite],rz[finite],rtol=0,atol=1e-12).sum());
 print('median_ms',statistics.median(xs)*1000,'best',min(xs)*1000,'points',len(need));print('ready native/ref/match',int(r.sum()),int(rr.sum()),ready_match);print('res finite native/ref',int(np.isfinite(z).sum()),int(np.isfinite(rz).sum()),'price_match',price_match,'bothfinite',int(finite.sum()))
 bad=np.flatnonzero(r!=rr);print('ready_bad_first',[(int(ts[need[i]]),int(r[i]),int(rr[i])) for i in bad[:10]])
if __name__=='__main__':main()
