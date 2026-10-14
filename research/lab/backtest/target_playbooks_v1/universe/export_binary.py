import pickle,glob,os,struct,numpy as np,time
from . import MarketCompiler,UniverseSpec

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'));b=p['streams'][('BTCUSDT','5m')]
 t=time.perf_counter();u=MarketCompiler(UniverseSpec('BTCUSDT')).compile(b);path=r'research\lab\results\btc_universe_v0.bin'
 cols=[u.cols[k] for k in ('ts','open_at','o','h','l','c','v')]
 with open(path,'wb') as f:
  f.write(b'VCSPU001');f.write(struct.pack('<Q',len(cols[0])))
  for a in cols:f.write(np.ascontiguousarray(a).tobytes())
 print('EXPORT_MS',(time.perf_counter()-t)*1000,'PATH',path,'BYTES',os.path.getsize(path),'N',len(cols[0]))
if __name__=='__main__':main()
