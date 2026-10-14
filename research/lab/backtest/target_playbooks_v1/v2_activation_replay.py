import os,time,numpy as np
from numba import njit
from .v2_activation_a import detect_A
D=r'research\lab\cache\target_playbooks_v2_soa'
def A(n): return np.load(os.path.join(D,'BTCUSDT_5m_'+n+'.npy'),mmap_mode='r')
@njit(cache=True)
def build15(t,cl,o,h,l,c,v):
    cap=len(t)//3+8; ot=np.empty(cap,np.int64); ct=np.empty(cap,np.int64)
    oh=np.empty(cap); ol=np.empty(cap); oc=np.empty(cap); oo=np.empty(cap); ov=np.empty(cap)
    nout=0; active=False; bucket=0; num=0; go=gh=gl=gc=gv=0.0; last=-1; gaps=0
    for i in range(len(t)):
        if last>=0 and t[i]!=last: active=False; num=0; gaps+=1
        last=cl[i]; b=t[i]//900*900
        if active and bucket!=b: active=False; num=0
        if not active:
            if t[i]!=b: continue
            active=True; bucket=b; num=0; go=o[i]; gh=h[i]; gl=l[i]; gc=c[i]; gv=0.0
        num+=1; gh=max(gh,h[i]); gl=min(gl,l[i]); gc=c[i]; gv+=v[i]
        if cl[i]==b+900:
            if num==3:
                ot[nout]=b; ct[nout]=b+900; oo[nout]=go; oh[nout]=gh; ol[nout]=gl; oc[nout]=gc; ov[nout]=gv; nout+=1
            active=False; num=0
    return ot[:nout],ct[:nout],oo[:nout],oh[:nout],ol[:nout],oc[:nout],ov[:nout],gaps
def main():
    x=[A(n) for n in ('open_at','close_at','o','h','l','c','volume')]
    build15(*(z[:100] for z in x)); q=time.perf_counter(); y=build15(*x); bt=time.perf_counter()-q
    detect_A(y[0][:100],y[1][:100],y[3][:100],y[4][:100],y[5][:100])
    ts=[]; out=None
    for _ in range(9):
        q=time.perf_counter(); out=detect_A(y[0],y[1],y[3],y[4],y[5]); ts.append(time.perf_counter()-q)
    print('built15',len(y[0]),'base_gaps',y[7],'build_seconds',bt)
    print('native replay detector',out,'oracle',13613,646,'median',float(np.median(ts)))
if __name__=='__main__': main()
