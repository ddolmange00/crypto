import os,time,numpy as np
from numba import njit
D=r'research\lab\cache\target_playbooks_v2_soa'
def load(n): return np.load(os.path.join(D,'BTCUSDT_5m_'+n+'.npy'),mmap_mode='r')
@njit(cache=True)
def frames(t,cl,o,h,l,c,v):
    steps=np.array((900,3600,14400,86400),np.int64); need=steps//300
    cnt=np.zeros(4,np.int64); incomplete=np.zeros(4,np.int64); gaps=0
    active=np.zeros(4,np.uint8); bucket=np.zeros(4,np.int64); n=np.zeros(4,np.int64)
    go=np.zeros(4); gh=np.zeros(4); gl=np.zeros(4); gc=np.zeros(4); gv=np.zeros(4)
    last=-1; checksum=0.0
    for i in range(len(t)):
        if last>=0 and t[i]!=last:
            gaps+=1; active[:]=0; n[:]=0
        last=cl[i]
        for j in range(4):
            b=t[i]//steps[j]*steps[j]
            if active[j] and bucket[j]!=b: incomplete[j]+=1; active[j]=0; n[j]=0
            if not active[j]:
                if t[i]!=b: continue
                active[j]=1; bucket[j]=b; n[j]=0; go[j]=o[i]; gh[j]=h[i]; gl[j]=l[i]; gc[j]=c[i]; gv[j]=0.0
            n[j]+=1; gh[j]=max(gh[j],h[i]); gl[j]=min(gl[j],l[i]); gc[j]=c[i]; gv[j]+=v[i]
            if cl[i]==b+steps[j]:
                if n[j]==need[j]: cnt[j]+=1; checksum+=go[j]+gh[j]+gl[j]+gc[j]+gv[j]*1e-9
                active[j]=0; n[j]=0
    return gaps,cnt,incomplete,checksum
def main():
    a=time.perf_counter(); x=[load(n) for n in ('open_at','close_at','o','h','l','c','volume')]; ld=time.perf_counter()-a
    frames(*(z[:20] for z in x))
    ts=[]; out=None
    for _ in range(9):
        a=time.perf_counter(); out=frames(*x); ts.append(time.perf_counter()-a)
    print('load',ld,'times',ts,'median',float(np.median(ts)))
    print('gaps',out[0],'counts',out[1].tolist(),'incomplete',out[2].tolist(),'checksum',out[3])
    print('oracle_expected',16,[175232,43801,10936,1811])
if __name__=='__main__': main()
