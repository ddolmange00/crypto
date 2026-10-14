import numpy as np
from numba import njit
@njit(cache=True)
def ready_from_gaps(ts,opens,need,gaps):
 out=np.zeros(need.size,np.uint8)
 for q in range(need.size):
  i=need[q];last=-1
  for z in range(gaps.size):
   if gaps[z]<=i:last=gaps[z]
   else:break
  # exact complete aligned HTF bars after reset; partial first buckets discarded
  start=0 if last<0 else last
  t0=opens[start]; now=ts[i]; n1=0;n4=0; last1=-1;last4=-1
  first1=((t0+3599)//3600)*3600; first4=((t0+14399)//14400)*14400
  if first1<t0:first1+=3600
  if first4<t0:first4+=14400
  close1=first1+3600;close4=first4+14400
  if now>=close1:n1=(now-close1)//3600+1;last1=close1+(n1-1)*3600
  if now>=close4:n4=(now-close4)//14400+1;last4=close4+(n4-1)*14400
  fresh1=n1>=20 and 0<=now-last1<3600;fresh4=n4>=20 and 0<=now-last4<14400
  out[q]=1 if fresh1 and fresh4 else 0
 return out
