import pickle,glob,os
from .integration.pipeline import run_streams

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 r=run_streams(p['streams'],'A',1,True); rep=r.sim.report()
 campaigns=[]; tranches=[]
 for cid,c in r.sim.campaigns.items():
  campaigns.append((cid,c.scenario.born_at,c.scenario.entry_low,c.scenario.entry_high,c.scenario.initial_stop,c.target))
  for t in c.tranches: tranches.append((cid,t.tranche_id,t.role,t.born_at,t.entry,t.stop,t.quantity,t.entry_fee))
 effects=[tuple(sorted(x.items())) for x in r.sim.effects]
 out={'counts':dict(r.counts),'activation':dict(r.activations['BTCUSDT'].counts),'campaigns':campaigns,
      'management':r.management_events,'tranches':tranches,'effects':effects,'report':rep}
 print('activated',r.counts['activated'],'deferred',r.counts['one_slot_deferred'],'campaigns',len(campaigns),'tranches',len(tranches),'management',len(r.management_events),'effects',len(effects))
 print('report',rep)
 pickle.dump(out,open(r'research\lab\results\oracle_A_full_trace.pkl','wb'))
if __name__=='__main__':main()
