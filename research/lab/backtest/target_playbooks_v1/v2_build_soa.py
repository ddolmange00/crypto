import glob,pickle,time,os,json
import numpy as np
OUT=r'research\lab\cache\target_playbooks_v2_soa'
os.makedirs(OUT,exist_ok=True)
fs=glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl')
f=max(fs,key=os.path.getsize)
t0=time.perf_counter(); p=pickle.load(open(f,'rb')); t1=time.perf_counter()
meta={}
for (sym,tf),bars in p['streams'].items():
    pre=f'{sym}_{tf}'
    arrays={
      'open_at':np.fromiter((b.open_at for b in bars),dtype=np.int64,count=len(bars)),
      'close_at':np.fromiter((b.close_at for b in bars),dtype=np.int64,count=len(bars)),
      'available_at':np.fromiter((b.available_at for b in bars),dtype=np.int64,count=len(bars)),
      'o':np.fromiter((b.o for b in bars),dtype=np.float64,count=len(bars)),
      'h':np.fromiter((b.h for b in bars),dtype=np.float64,count=len(bars)),
      'l':np.fromiter((b.l for b in bars),dtype=np.float64,count=len(bars)),
      'c':np.fromiter((b.c for b in bars),dtype=np.float64,count=len(bars)),
      'volume':np.fromiter((b.volume for b in bars),dtype=np.float64,count=len(bars))}
    for name,a in arrays.items(): np.save(os.path.join(OUT,f'{pre}_{name}.npy'),a,allow_pickle=False)
    meta[pre]={'rows':len(bars),'first':bars[0].open_at,'last':bars[-1].close_at}
json.dump(meta,open(os.path.join(OUT,'meta.json'),'w'),indent=2)
print('pickle_load',t1-t0,'total_build',time.perf_counter()-t0,'meta',meta)
