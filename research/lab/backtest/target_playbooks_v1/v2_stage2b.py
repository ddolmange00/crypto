import os,time,numpy as np
from numba import njit
D=r'research\lab\cache\target_playbooks_v2_soa'
def A(tf,n): return np.load(os.path.join(D,f'BTCUSDT_{tf}_{n}.npy'),mmap_mode='r')
@njit(cache=True)
def facts15(t,cl,h,l,c):
    n=len(t); pivlo=0; pivhi=0; ready=0; checksum=0.0; seg=0
    tr=np.zeros(32); tq=0; tsum=0.0; closes=np.zeros(32); cq=0; csum=0.0
    last=-1
    for i in range(n):
        if last>=0 and t[i]!=last:
            seg=0; tq=0; tsum=0.0; cq=0; csum=0.0
        last=cl[i]; seg+=1
        if seg>=5:
            m=i-2
            if l[m]<l[i-4] and l[m]<l[i-3] and l[m]<l[i-1] and l[m]<l[i]: pivlo+=1
            if h[m]>h[i-4] and h[m]>h[i-3] and h[m]>h[i-1] and h[m]>h[i]: pivhi+=1
        if cq==32: csum-=closes[i%32]
        closes[i%32]=c[i]; csum+=c[i]; cq=min(32,cq+1)
        if seg>1:
            x=max(h[i]-l[i],abs(h[i]-c[i-1]),abs(l[i]-c[i-1]))
            if tq==31: tsum-=tr[(i-1)%32]
            tr[(i-1)%32]=x; tsum+=x; tq=min(31,tq+1)
        if cq==32 and tq==31:
            ready+=1; checksum+=csum/32.0+tsum/31.0
    return pivlo,pivhi,ready,checksum
def main():
    x=[A('15m',n) for n in ('open_at','close_at','h','l','c')]
    facts15(*(z[:40] for z in x)); ts=[]; out=None
    for _ in range(9):
        q=time.perf_counter(); out=facts15(*x); ts.append(time.perf_counter()-q)
    print('15m stored rows',len(x[0]),'out',out,'times',ts,'median',float(np.median(ts)))
    for tf in ('1h','4h'):
        y=[A(tf,n) for n in ('open_at','close_at','h','l','c')]; facts15(*(z[:40] for z in y)); tt=[]
        for _ in range(9): q=time.perf_counter(); z=facts15(*y); tt.append(time.perf_counter()-q)
        print(tf,'rows',len(y[0]),'pivot/rolling probe',z,'median',float(np.median(tt)))
if __name__=='__main__': main()
