import pickle,glob,os
from dataclasses import asdict
from .integration.pipeline import run_streams

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 r=run_streams(p['streams'],'A',1,True); rep=r.sim.report()
 submitted={cid:asdict(c.scenario) for cid,c in r.sim.campaigns.items()}
 out={'counts':dict(r.counts),'activation':dict(r.activations['BTCUSDT'].counts),'activated_scenarios':r.scenarios,
      'submitted':submitted,'management':r.management_events,'effects':r.sim.effects,'report':rep}
 print('activated',len(r.scenarios),'submitted',len(submitted),'deferred',r.counts['one_slot_deferred'],
       'management',len(r.management_events),'effects',len(r.sim.effects),'closed',rep['closed_tranches'])
 pickle.dump(out,open(r'research\lab\results\oracle_A_full_trace_v2.pkl','wb'))
if __name__=='__main__':main()
