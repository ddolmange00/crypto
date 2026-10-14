import pickle,glob,os,time,statistics
import numpy as np
from numba import njit

def load():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 bars=p['streams'][('BTCUSDT','5m')]
 return bars,np.fromiter((b.c for b in bars),float),np.fromiter((b.h for b in bars),float),np.fromiter((b.l for b in bars),float)

def primitive(c,h,l):
 acc=0.; n=len(c)
 for i in range(n): acc += c[i]*1e-12 + (h[i]-l[i])*1e-12
 return acc

@njit(cache=True)
def jitloop(c,h,l):
 acc=0.
 for i in range(c.size): acc += c[i]*1e-12+(h[i]-l[i])*1e-12
 return acc

def vector(c,h,l):
 mask=(h>c)|(l<c)
 idx=np.flatnonzero(mask)
 return float((c[idx]*1e-12+(h[idx]-l[idx])*1e-12).sum()),len(idx)
def sparse(c,h,l):
 # generic candidate-index replay substrate: state machine only visits candidate rows
 idx=np.flatnonzero((h>c)|(l<c)); acc=0.
 for i in idx: acc += c[i]*1e-12+(h[i]-l[i])*1e-12
 return acc,len(idx)

def bench(name,fn,*a):
 xs=[]; out=None
 for _ in range(5):
  t=time.perf_counter(); out=fn(*a); xs.append(time.perf_counter()-t)
 print(name,'best',min(xs),'median',statistics.median(xs),'runs',xs,'out',out)

def main():
 t=time.perf_counter(); bars,c,h,l=load(); print('load',time.perf_counter()-t,'bars',len(c))
 jitloop(c[:10],h[:10],l[:10]) # compile outside timer
 bench('primitive_python',primitive,c,h,l)
 bench('vector_candidate',vector,c,h,l)
 bench('sparse_replay',sparse,c,h,l)
 bench('numba_fused',jitloop,c,h,l)
if __name__=='__main__':main()
