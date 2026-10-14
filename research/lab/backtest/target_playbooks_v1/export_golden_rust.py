import pickle,glob,os,struct
p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
o=pickle.load(open(r'research\lab\results\oracle_A_full_trace_v2.pkl','rb'))
bars=p['streams'][('BTCUSDT','5m')]
out=r'C:\Users\ddolm\orca\DDOL-X\01_MARKET\runtime\golden_events.bin'
with open(out,'wb') as f:
 f.write(struct.pack('<QQQ',len(bars),len(o['submitted']),len(o['effects'])))
 for b in bars:f.write(struct.pack('<qddddq',b.open_at,b.o,b.h,b.l,b.c,b.close_at))
 for e in o['effects']:
  a=e['action']; code={'FILL_DECISION':1,'ENTER':2,'ADD':3,'REENTER':4,'CLOSE':5,'REJECT':6,'CANCEL_GAP':7,'TIGHTEN':8,'EXTEND':9}.get(a,0)
  f.write(struct.pack('<Bqdddd',code,int(e.get('at',0)),float(e.get('quantity',e.get('filled_quantity',0)) or 0),float(e.get('price',0) or 0),float(e.get('fee',0) or 0),float(e.get('net',0) or 0)))
print(out,os.path.getsize(out))
