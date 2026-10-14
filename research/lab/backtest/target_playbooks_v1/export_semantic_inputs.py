import pickle,glob,os,struct,json
p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
o=pickle.load(open(r'research\lab\results\oracle_A_full_trace_v2.pkl','rb'))
bars=p['streams'][('BTCUSDT','5m')]
base=r'C:\Users\ddolm\orca\DDOL-X\01_MARKET\runtime'
# bars are strategy-independent market input
with open(base+r'\semantic_bars.bin','wb') as f:
 f.write(struct.pack('<Q',len(bars)))
 for b in bars:f.write(struct.pack('<qddddq',b.open_at,b.o,b.h,b.l,b.c,b.close_at))
# strategy package + management feed are semantic certification inputs; effects are NOT exported
with open(base+r'\semantic_strategy.json','w',encoding='utf-8') as f:json.dump({'activated_scenarios':o['activated_scenarios'],'management':o['management']},f,separators=(',',':'))
print('bars',len(bars),'scenarios',len(o['activated_scenarios']),'management',len(o['management']))
