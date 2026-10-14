import pickle,glob,os,time,statistics
import numpy as np
from numba import njit
@njit(cache=True)
def agg_piv(ts,o,h,l,c,step):
 n=ts.size; cap=n//(step//300)+2; ct=np.empty(cap,np.int64); ch=np.empty(cap);cl=np.empty(cap);cc=np.empty(cap); m=0; i=0
 while i<n:
  bucket=(ts[i]-300)//step*step; need=step//300
  if (ts[i]-300)==bucket and i+need<=n and ts[i+need-1]==bucket+step:
   hi=h[i];lo=l[i]
   for j in range(i+1,i+need): hi=max(hi,h[j]);lo=min(lo,l[j])
   ct[m]=ts[i+need-1];ch[m]=hi;cl[m]=lo;cc[m]=c[i+need-1];m+=1;i+=need
  else:i+=1
 return ct[:m],ch[:m],cl[:m],cc[:m]
@njit(cache=True)
def pivots(t,h,l):
 n=t.size; pt=np.empty(n,np.int64);pp=np.empty(n);pk=np.empty(n,np.int8);m=0
 for i in range(2,n-2):
  if l[i]<l[i-2] and l[i]<l[i-1] and l[i]<l[i+1] and l[i]<l[i+2]:pt[m]=t[i+2];pp[m]=l[i];pk[m]=-1;m+=1
  if h[i]>h[i-2] and h[i]>h[i-1] and h[i]>h[i+1] and h[i]>h[i+2]:pt[m]=t[i+2];pp[m]=h[i];pk[m]=1;m+=1
 return pt[:m],pp[:m],pk[:m]
def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'));b=p['streams'][('BTCUSDT','5m')];ts=np.array([x.close_at for x in b],np.int64);o=np.array([x.o for x in b]);h=np.array([x.h for x in b]);l=np.array([x.l for x in b]);c=np.array([x.c for x in b])
 agg_piv(ts[:100],o[:100],h[:100],l[:100],c[:100],3600); xs=[]
 for _ in range(10):
  q=time.perf_counter();a1=agg_piv(ts,o,h,l,c,3600);a4=agg_piv(ts,o,h,l,c,14400);p1=pivots(a1[0],a1[1],a1[2]);p4=pivots(a4[0],a4[1],a4[2]);xs.append(time.perf_counter()-q)
 print('VCSP_CONTEXT_SUBSTRATE median_ms',statistics.median(xs)*1000,'best_ms',min(xs)*1000,'1h',len(a1[0]),'4h',len(a4[0]),'pivots',len(p1[0]),len(p4[0]))
if __name__=='__main__':main()
