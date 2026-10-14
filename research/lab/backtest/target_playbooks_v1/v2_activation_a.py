import os,time,numpy as np
from numba import njit
D=r'research\lab\cache\target_playbooks_v2_soa'
def A(tf,n): return np.load(os.path.join(D,f'BTCUSDT_{tf}_{n}.npy'),mmap_mode='r')
@njit(cache=True)
def detect_A(t,cl,h,l,c):
    # exact compact A detector on stored 15m stream; emits event/setup counts
    win=32; fastn=5; maxage=64; events=setups=invalid=gap=0
    active=0; cursor=0; age=0; boundary=stop=0.0; count=0; last=-1
    for i in range(len(t)):
        if last>=0 and t[i]!=last: active=0; gap+=1
        last=cl[i]
        if i>=win and (i==win or t[i-win]==cl[i-win-1] if i-win-1>=0 else True):
            lo=1e300; hi=-1e300; slow=0.0; fast=0.0; tr=0.0
            ok=True
            for j in range(i-win,i):
                if j>i-win and t[j]!=cl[j-1]: ok=False
                lo=min(lo,l[j]); hi=max(hi,h[j]); slow+=c[j]
                if j>=i-fastn: fast+=c[j]
                if j>i-win: tr+=max(h[j]-l[j],abs(h[j]-c[j-1]),abs(l[j]-c[j-1]))
            if ok:
                atr=tr/(win-1); eps=abs(c[i])*.0005; buf=atr*.25
                if active==0 and hi-lo<=atr*10.0:
                    active=1; cursor=0; age=count; boundary=hi; stop=min(lo,l[i])-buf
                if active:
                    if count-age>maxage or c[i]<stop: events+=1; invalid+=1; active=0
                    else:
                        cond=False
                        if cursor==0: cond=True
                        elif cursor==1: cond=c[i-1]<=boundary and c[i]>boundary+eps
                        elif cursor==2: cond=c[i]>boundary+eps
                        else:
                            if l[i]<=boundary+eps and c[i]<=boundary+eps: events+=1; invalid+=1; active=0
                            elif l[i]<=boundary+eps and c[i]>boundary+eps: cond=True
                        if active and cond:
                            events+=1; cursor+=1
                            if cursor==4: setups+=1; active=0
        count+=1
    return events,setups,invalid,gap
def main():
    x=[A('15m',n) for n in ('open_at','close_at','h','l','c')]
    detect_A(*(z[:100] for z in x)); ts=[]; out=None
    for _ in range(7):
        q=time.perf_counter(); out=detect_A(*x); ts.append(time.perf_counter()-q)
    print('native',out,'oracle full activation events/setups',13613,646)
    print('times',ts,'median',float(np.median(ts)))
if __name__=='__main__': main()
