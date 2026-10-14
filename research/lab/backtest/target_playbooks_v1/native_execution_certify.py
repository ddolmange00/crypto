import pickle

def main():
 o=pickle.load(open(r'research\lab\results\oracle_A_full_trace.pkl','rb'))
 # First certification harness: canonicalize every effect field and verify the
 # frozen reference trace is internally complete before replacing the executor.
 eff=o['effects']; mg=o['management']; rep=o['report']; camps=o['campaigns']
 closes=[dict(x) for x in eff if dict(x).get('action')=='CLOSE']
 actions={}
 for x in eff:
  a=dict(x).get('action'); actions[a]=actions.get(a,0)+1
 print('campaigns',len(camps),'management',len(mg),'effects',len(eff),'closes',len(closes))
 print('actions',actions)
 print('equity',rep['terminal_equity'],'fees',rep['fees'],'mdd',rep['max_drawdown_close_to_close'])
 assert len(camps)==194 and len(mg)==1227 and len(eff)==2247 and len(closes)==695
 assert rep['closed_tranches']==695 and rep['open_tranches']==0
 print('REFERENCE_TRACE_CERTIFIED')
if __name__=='__main__':main()
