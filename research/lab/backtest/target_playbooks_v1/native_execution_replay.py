import pickle,glob,os
from decimal import Decimal,ROUND_FLOOR

PRIO={'EXIT':0,'REDUCE':1,'TIGHTEN':2,'EXTEND':3,'ENTER':4,'REENTER':5,'ADD':6}
ROLES=(('CORE',.40),('TACTICAL',.35),('EXPANSION',.25))

def approve(price,stop,side,wanted,equity,gross):
 if side*(price-stop)<=0 or min(price,wanted,equity)<=0:return 0.0
 cap=max(0.0,equity-gross); q=min(wanted,cap/(price*(1+5/10000)))
 st=Decimal('0.00001'); q=float((Decimal(str(q))/st).to_integral_value(rounding=ROUND_FLOOR)*st)
 return q if q*price>=5 else 0.0

def usable(f,now,unit):
 return f and f['unit']==unit and f['observed_at']<=f['available_at']<=now<=f['expires_at']

def number(e,name,unit,now):
 f=e['facts'].get(name); return f['value'] if usable(f,now,unit) else None
class NativeExec:
 def __init__(self):
  self.cash=10000.0; self.campaigns={}; self.pending=[]; self.effects=[]; self.executed=set()
  self.active=set(); self.last_close=-1; self.mark=0.0; self.peak=10000.0; self.mdd=0.0
 def slip(self,p,side,opening): return p*(1+side*(1 if opening else -1)*2/10000)
 def equity(self,mark):
  return self.cash+sum(t['side']*(mark-t['entry'])*t['quantity'] for cid in self.active for t in self.campaigns[cid]['tranches'])
 def gross(self,mark): return sum(t['quantity']*mark for cid in self.active for t in self.campaigns[cid]['tranches'])
 def record(self,cid,action,at,**kw): self.effects.append(dict(campaign_id=cid,action=action,at=at,**kw))
 def submit(self,s):
  cid=s['scenario_id']
  if cid in self.campaigns:return
  self.campaigns[cid]={'s':s,'tranches':[],'thesis':True,'watch':False,'adds':0,'reentries':0,
                       'initial_quantity':0.0,'target':s['target'],'opposition':[],'proposed':set()}
  self.active.add(cid)
  self.pending.append((cid,{'intent_id':cid+':ENTER','action':'ENTER','event_id':s['event_ids'][-1],
                            'available_at':s['born_at'],'role':'','price':None,'reason':''}))
 def occupied(self):
  pids={cid for cid,_ in self.pending}
  return any(c['thesis'] and (c['tranches'] or cid in pids) for cid,c in self.campaigns.items() if cid in self.active)
 def close_inventory(self,cid,role,ref,at,reason):
  c=self.campaigns[cid]
  for t in list(c['tranches']):
   if role and role!=t['role']: continue
   price=self.slip(ref,t['side'],False); pnl=t['side']*(price-t['entry'])*t['quantity']
   fee=t['quantity']*price*5/10000; self.cash+=pnl-fee
   self.record(cid,'CLOSE',at,tranche_id=t['id'],role=t['role'],quantity=t['quantity'],price=price,pnl=pnl,fee=fee,
               net=pnl-fee-t['entry_fee'],reason=reason,entry_price=t['entry'],born_at=t['born_at'],original_r=t['original_r'])
   c['tranches'].remove(t)
  if not c['tranches']: c['watch']=c['thesis'] and reason not in ('INVALIDATE','STOP')
 def close_tranche(self,cid,t,price,at,reason):
  c=self.campaigns[cid]; rest=[x for x in c['tranches'] if x is not t]; c['tranches']=[t]
  self.close_inventory(cid,'',price,at,reason); c['tranches']=rest
  if rest:c['watch']=False
 def open_inventory(self,cid,i,b):
  c=self.campaigns[cid]; s=c['s']
  if (not c['thesis'] or i['available_at']>b.open_at or b.open_at-i['available_at']>900): return
  price=self.slip(b.o,s['side'],True); stop=s['initial_stop'] if i['action']=='ENTER' else i['price']
  if stop is None or (i['action']=='ENTER' and not(s['entry_low']<=price<=s['entry_high'])):
   self.record(cid,'REJECT',b.open_at,reason='ENTRY_BAND_OR_STOP'); return
  if i['action']=='ENTER' and b.open_at>s['expires_at']:
   self.record(cid,'REJECT',b.open_at,reason='SCENARIO_EXPIRED'); return
  wanted=100/abs(price-stop) if i['action']=='ENTER' and price!=stop else c['initial_quantity']*.25
  if i['action']=='ADD' and (not c['tranches'] or c['adds']>=2): return
  if i['action']=='REENTER' and (c['tranches'] or not c['watch'] or c['reentries']>=1): return
  q=approve(price,stop,s['side'],wanted,self.equity(b.o),self.gross(b.o))
  if not q:
   self.record(cid,'REJECT',b.open_at,reason='FEASIBILITY'); return
  self.record(cid,'FILL_DECISION',b.open_at,requested_quantity=wanted,filled_quantity=q,cancelled_quantity=max(0.,wanted-q))
  roles=ROLES if i['action']=='ENTER' else ((i['role'],1.0),)
  for role,w in roles:
   part=q*w; fee=part*price*5/10000; tid=cid+':'+str(len(self.effects))
   c['tranches'].append({'id':tid,'role':role,'side':s['side'],'quantity':part,'entry':price,'stop':stop,
                         'born_at':b.open_at,'entry_fee':fee,'event_id':i['event_id'],'original_r':abs(price-stop)})
   self.cash-=fee
   self.record(cid,i['action'],b.open_at,tranche_id=tid,role=role,quantity=part,price=price,fee=fee,
               event_id=i['event_id'],reason=i['reason'])
  if i['action']=='ENTER':c['initial_quantity']=q
  elif i['action']=='ADD':c['adds']+=1
  elif i['action']=='REENTER':c['reentries']+=1
  c['watch']=False; self.active.add(cid)
 def apply_intent(self,cid,i,b):
  c=self.campaigns[cid]
  if i['action'] in ('ENTER','ADD','REENTER'): return self.open_inventory(cid,i,b)
  if i['action'] in ('EXIT','REDUCE'): return self.close_inventory(cid,i['role'],b.o,b.open_at,i['reason'])
  if i['action']=='TIGHTEN' and i['price'] is not None:
   if c['s']['side']*(b.o-i['price'])<=0:return self.close_inventory(cid,'',b.o,b.open_at,'FLOOR_ALREADY_CROSSED')
   for t in c['tranches']:
    if t['side']*(i['price']-t['stop'])>0:t['stop']=i['price']
   self.record(cid,'TIGHTEN',b.open_at,price=i['price'])
  if i['action']=='EXTEND' and i['price'] is not None:
   if c['target'] is None or c['s']['side']*(i['price']-c['target'])>0:
    c['target']=i['price']; self.record(cid,'EXTEND',b.open_at,price=i['price'])
 def on_bar(self,b):
  if self.last_close>=0 and b.open_at>self.last_close:
   for cid,i in self.pending:
    if i['action'] in ('ENTER','ADD','REENTER'):self.record(cid,'CANCEL_GAP',b.open_at,event_id=i['event_id'])
   self.pending=[(cid,i) for cid,i in self.pending if i['action'] not in ('ENTER','ADD','REENTER')]
  if not self.active and not self.pending:
   self.mark=b.c; self.last_close=b.close_at; self.peak=max(self.peak,self.cash); return
  ready=[(cid,i) for cid,i in self.pending if i['available_at']<=b.open_at]
  self.pending=[(cid,i) for cid,i in self.pending if i['available_at']>b.open_at]
  for cid in sorted(self.active):
   c=self.campaigns[cid]
   for t in list(c['tranches']):
    if t['side']*(b.o-t['stop'])<=0:self.close_tranche(cid,t,b.o,b.open_at,'STOP')
  for cid,i in sorted(ready,key=lambda x:(PRIO[x[1]['action']],x[1]['intent_id'])):
   if i['intent_id'] not in self.executed:
    self.apply_intent(cid,i,b); self.executed.add(i['intent_id'])
  for cid in sorted(self.active):
   c=self.campaigns[cid]
   for t in list(c['tranches']):
    if (t['side']==1 and b.l<=t['stop']) or (t['side']==-1 and b.h>=t['stop']):
     self.close_tranche(cid,t,t['stop'],b.close_at,'STOP')
  pids={cid for cid,_ in self.pending}
  for cid in sorted(list(self.active)):
   c=self.campaigns[cid]
   if cid not in pids and not c['tranches'] and (not c['watch'] or b.close_at>c['s']['expires_at']):self.active.discard(cid)
  self.mark=b.c; self.last_close=b.close_at; eq=self.equity(b.c); self.peak=max(self.peak,eq); self.mdd=max(self.mdd,(self.peak-eq)/self.peak)
 def make_intent(self,cid,e,action,role='',price=None,reason=''):
  return {'intent_id':cid+':'+e['event_id']+':'+action+':'+role,'action':action,'event_id':e['event_id'],
          'available_at':e['available_at'],'role':role,'price':price,'reason':reason or e['kind']}
 def failed_opp(self,c,e):
  steps=('OPPOSING_SETUP','OPPOSING_INVALIDATED','RECLAIM','ACCEPT','RETEST_HOLD')
  if c['opposition'] and e['available_at']-c['opposition'][0]['available_at']>86400:c['opposition'].clear()
  if e['kind']==steps[0] and e['side']==-c['s']['side']:
   c['opposition']=[e]; return False
  n=len(c['opposition'])
  if not n or n>=len(steps) or e['kind']!=steps[n]:return False
  first,last=c['opposition'][0],c['opposition'][-1]; expect=-c['s']['side'] if n==1 else c['s']['side']
  if e['side']!=expect or e['observed_at']<=last['observed_at'] or e['level_id']!=first['level_id'] or e['opportunity_id']!=first['opportunity_id']:return False
  c['opposition'].append(e)
  if len(c['opposition'])==len(steps):c['opposition'].clear(); return True
  return False
 def on_management(self,cid,e,now):
  if cid not in self.active:return
  c=self.campaigns[cid]; s=c['s']
  if e['symbol']!=s['symbol'] or e['available_at']>now or e['ambiguous'] or e['available_at']<s['born_at']:return
  if e['event_id'] in c['proposed'] or now<e['observed_at']:return
  c['proposed'].add(e['event_id']); out=[]
  if e['kind']=='INVALIDATE' and e['opportunity_id']==s['opportunity_id']:
   c['thesis']=False; c['watch']=False
   self.pending=[(k,x) for k,x in self.pending if k!=cid or x['action'] not in ('ENTER','ADD','REENTER')]
   out=[self.make_intent(cid,e,'EXIT')]
  elif not c['thesis']:out=[]
  elif e['kind']=='OPPOSING_PLAYBOOK_EVENT' and e['side']==-s['side'] and e['playbook']!='PB02':out=[self.make_intent(cid,e,'REDUCE','TACTICAL')]
  elif e['side']==s['side'] and e['kind'] in ('TACTICAL_INVALID','EXPANSION_INVALID'):
   out=[self.make_intent(cid,e,'REDUCE',e['kind'].split('_')[0])]
  elif e['side']==s['side'] and e['kind']=='TARGET_REACHED':
   nxt=number(e,'next_target','price',now); floor=number(e,'confirmed_stop','price',now); payoff=number(e,'incremental_net','price',now); accepted=number(e,'target_accepted','boolean',now)
   out=[self.make_intent(cid,e,'REDUCE','TACTICAL')]
   if accepted==1 and floor is not None and nxt is not None and payoff is not None and payoff>0 and s['side']*(nxt-self.mark)>0:
    out += [self.make_intent(cid,e,'TIGHTEN',price=floor),self.make_intent(cid,e,'EXTEND',price=nxt)]
  elif e['side']==s['side'] and e['kind']=='STRUCTURE_ADVANCE':
   floor=number(e,'confirmed_stop','price',now); out=[self.make_intent(cid,e,'TIGHTEN',price=floor)] if floor is not None else []
  else:
   ready=self.failed_opp(c,e); fresh=e['kind'] in ('RESUME','RETEST_HOLD') and e['side']==s['side']
   if not (ready or fresh):out=[]
   else:
    floor=number(e,'confirmed_stop','price',now)
    if floor is not None and s['side']*(self.mark-floor)>0:
     if not c['tranches']:
      if c['watch'] and c['reentries']<1:out=[self.make_intent(cid,e,'REENTER','TACTICAL',floor)]
     elif c['adds']<2:
      pnl=sum(t['side']*(self.mark-t['entry'])*t['quantity'] for t in c['tranches'])
      if pnl>0 and all(s['side']*(floor-t['stop'])>=0 for t in c['tranches']):
       out=[self.make_intent(cid,e,'TIGHTEN',price=floor),self.make_intent(cid,e,'ADD','EXPANSION',floor,'FAILED_OPPOSITION_SEQUENCE' if ready else 'PULLBACK_RESUME')]
  for i in out:self.pending.append((cid,i))
 def report(self):
  closes=[x for x in self.effects if x['action']=='CLOSE']; wins=sum(x['net'] for x in closes if x['net']>0); losses=-sum(x['net'] for x in closes if x['net']<0)
  cnet={}
  for x in closes:cnet[x['campaign_id']]=cnet.get(x['campaign_id'],0.0)+x['net']
  cp=sum(x for x in cnet.values() if x>0); cl=-sum(x for x in cnet.values() if x<0)
  return {'closed_campaigns':len(cnet),'campaign_profit_factor':cp/cl if cl else None,'closed_tranches':len(closes),
          'terminal_equity':self.equity(self.mark) if self.mark else self.cash,'max_drawdown_close_to_close':self.mdd,
          'profit_factor_tranche_diagnostic':wins/losses if losses else None,'open_tranches':sum(len(c['tranches']) for c in self.campaigns.values()),
          'fees':sum(x.get('fee',0) for x in self.effects)}

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 o=pickle.load(open(r'research\lab\results\oracle_A_full_trace_v2.pkl','rb')); n=NativeExec()
 acts={}; mg={}
 for s in o['activated_scenarios']:acts.setdefault(s['born_at'],[]).append(s)
 for e in o['management']:mg.setdefault(e['available_at'],[]).append(e)
 deferred=0; submitted=[]
 for b in p['streams'][('BTCUSDT','5m')]:
  n.on_bar(b)
  for e in mg.get(b.close_at,[]):n.on_management(e['campaign_id'],e,b.available_at)
  for s in acts.get(b.close_at,[]):
   if n.occupied():deferred+=1
   else:n.submit(s); submitted.append(s['scenario_id'])
 rep=n.report(); oe=o['effects']; k=0
 while k<min(len(oe),len(n.effects)) and oe[k]==n.effects[k]:k+=1
 print('submitted/deferred',len(submitted),deferred,'management input',sum(map(len,mg.values())))
 print('effects oracle/native',len(oe),len(n.effects),'first_div',k)
 if k<min(len(oe),len(n.effects)):print('ORACLE',oe[k]); print('NATIVE',n.effects[k])
 print('report native',rep); print('report oracle',o['report'])
if __name__=='__main__':main()
