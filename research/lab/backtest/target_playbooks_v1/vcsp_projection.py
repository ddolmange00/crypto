import numpy as np
from numba import njit
@njit(cache=True)
def project(ts,c,t1,h1,l1,t4,h4,l4):
 n=ts.size; ready=np.zeros(n,np.uint8);res=np.empty(n);res[:]=np.nan;i1=i4=0
 # bounded rolling pivot stores reproduce FrameState(history=96) eligibility
 p1=np.empty(96);p1t=np.empty(96,np.int64);n1=0;p4=np.empty(96);p4t=np.empty(96,np.int64);n4=0
 for i in range(n):
  now=ts[i]
  while i1<t1.size and t1[i1]<=now:
   if i1>=4:
    j=i1-2
    if h1[j]>h1[j-2] and h1[j]>h1[j-1] and h1[j]>h1[j+1] and h1[j]>h1[i1]:
     if n1<96:p1[n1]=h1[j];p1t[n1]=t1[i1];n1+=1
     else:p1[:-1]=p1[1:];p1t[:-1]=p1t[1:];p1[-1]=h1[j];p1t[-1]=t1[i1]
   i1+=1
  while i4<t4.size and t4[i4]<=now:
   if i4>=4:
    j=i4-2
    if h4[j]>h4[j-2] and h4[j]>h4[j-1] and h4[j]>h4[j+1] and h4[j]>h4[i4]:
     if n4<96:p4[n4]=h4[j];p4t[n4]=t4[i4];n4+=1
     else:p4[:-1]=p4[1:];p4t[:-1]=p4t[1:];p4[-1]=h4[j];p4t[-1]=t4[i4]
   i4+=1
  r1=i1>=20 and i1>0 and 0<=now-t1[i1-1]<3600; r4=i4>=20 and i4>0 and 0<=now-t4[i4-1]<14400; ready[i]=1 if r1 and r4 else 0
  if ready[i]:
   best=1e308
   for j in range(n1):
    if p1[j]>c[i] and p1[j]<best:best=p1[j]
   for j in range(n4):
    if p4[j]>c[i] and p4[j]<best:best=p4[j]
   if best<1e308:res[i]=best
 return ready,res
