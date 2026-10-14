import numpy as np
from numba import njit
@njit(cache=True)
def resistance_event(ts,c,need,ready,t1,h1,t4,h4,gap_open):
 out=np.empty(need.size);out[:]=np.nan;i1=i4=gi=0;p1=np.empty(96);p4=np.empty(96);n1=n4=0
 for q in range(need.size):
  now=ts[need[q]]
  while gi<gap_open.size and gap_open[gi]<now:
   g=gap_open[gi]
   while i1<t1.size and t1[i1]<g:i1+=1
   while i4<t4.size and t4[i4]<g:i4+=1
   n1=0;n4=0;gi+=1
  while i1<t1.size and t1[i1]<=now:
   if i1>=4:
    j=i1-2
    if h1[j]>h1[j-2] and h1[j]>h1[j-1] and h1[j]>h1[j+1] and h1[j]>h1[i1]:
     if n1<96:p1[n1]=h1[j];n1+=1
     else:p1[:-1]=p1[1:];p1[-1]=h1[j]
   i1+=1
  while i4<t4.size and t4[i4]<=now:
   if i4>=4:
    j=i4-2
    if h4[j]>h4[j-2] and h4[j]>h4[j-1] and h4[j]>h4[j+1] and h4[j]>h4[i4]:
     if n4<96:p4[n4]=h4[j];n4+=1
     else:p4[:-1]=p4[1:];p4[-1]=h4[j]
   i4+=1
  if ready[q]:
   best=1e308
   for j in range(n1):
    if p1[j]>c[need[q]] and p1[j]<best:best=p1[j]
   for j in range(n4):
    if p4[j]>c[need[q]] and p4[j]<best:best=p4[j]
   if best<1e308:out[q]=best
 return out
