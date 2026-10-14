import numpy as np,time,os
D=r'research\lab\cache\target_playbooks_v2_soa'
N=['open_at','close_at','available_at','o','h','l','c','volume']
ts=[]
for _ in range(9):
    t=time.perf_counter()
    x=[np.load(os.path.join(D,'BTCUSDT_5m_'+n+'.npy'),mmap_mode='r') for n in N]
    # touch endpoints so mappings are real and validated
    z=x[0][0]+x[1][-1]+x[3][0]+x[6][-1]
    ts.append(time.perf_counter()-t)
print('times',ts,'median',float(np.median(ts)),'rows',len(x[0]),'check',z)
