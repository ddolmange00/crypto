import pickle,glob,os,numpy as np

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'));_,o=pickle.load(open(r'research\lab\results\oracle_A_activation_details.pkl','rb'));ref=np.load(r'research\lab\results\vcsp_context_A.npz');b=p['streams'][('BTCUSDT','5m')]
 ts=np.array([x.close_at for x in b],np.int64);opens=np.array([x.open_at for x in b],np.int64);idx={int(t):i for i,t in enumerate(ts)};need=np.array(sorted(set(idx[t] for t,_ in o)),np.int64)
 gaps=np.flatnonzero(opens[1:]!=ts[:-1])+1; bad=need[ref['ready'][need]==0]
 print('gaps',len(gaps),'notready_decisions',len(bad))
 for i in bad[:30]:
  g=gaps[gaps<=i]; last=int(g[-1]) if len(g) else -1; age=(int(ts[i])-int(opens[last])) if last>=0 else -1
  print(int(ts[i]),'gap_open',int(opens[last]) if last>=0 else None,'bars_since',int(i-last),'age_s',age)
if __name__=='__main__':main()
