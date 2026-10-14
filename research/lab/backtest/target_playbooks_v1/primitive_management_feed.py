class PrimitiveFeed:
 def __init__(self): self.memory={}
 def mem(self,cid):
  if cid not in self.memory:self.memory[cid]={'targets':set(),'accept_target':None,'accepts':0,'last_pivot':-1,'resume':None,'opposition':None,'role_keys':set()}
  return self.memory[cid]
 @staticmethod
 def fact(value,unit,b):
  return {'value':value,'unit':unit,'observed_at':b.close_at,'available_at':b.available_at,'expires_at':b.available_at,'source':'management-feed-v0.2','version':'research-seed-v1'}
 def event(self,cid,c,b,kind,facts=None,side=None,origin=None,suffix=''):
  s=c['s']; oid=origin['opportunity_id'] if origin else s['opportunity_id']; level=origin['level_id'] if origin else s['level_id']
  anchor=origin['anchor'] if origin else (s['entry_low']+s['entry_high'])/2; inv=origin['invalidation'] if origin else s['invalidation']
  playbook=origin['playbook'] if origin else 'PB02'; eid=f'{cid}:{kind}:{b.close_at}:{suffix}'
  return {'campaign_id':cid,'event_id':eid,'opportunity_id':oid,'symbol':b.symbol,'side':s['side'] if side is None else side,
          'kind':kind,'observed_at':b.close_at,'available_at':b.available_at,'anchor':anchor,'invalidation':inv,'target':c['target'],
          'playbook':playbook,'facts':facts or {},'level_id':level,'ambiguous':False,'entry_price':b.c}
 def register_opposition(self,cid,c,e,b):
  s=c['s']
  if (not c['thesis'] or not c['tranches'] or e['side']!=-s['side'] or e['symbol']!=s['symbol'] or e['available_at']<s['born_at'] or e['playbook']=='PB02'):return []
  m=self.mem(cid)
  if m['opposition'] and m['opposition'][0]['opportunity_id']==e['opportunity_id']:return []
  m['opposition']=(e,0,b.close_at)
  return [self.event(cid,c,b,'OPPOSING_PLAYBOOK_EVENT',side=e['side'],origin=e,suffix=e['event_id']),self.event(cid,c,b,'OPPOSING_SETUP',side=e['side'],origin=e,suffix=e['event_id'])]
 def opposition_step(self,cid,c,b,book,m):
  if m['opposition'] is None:return []
  e,stage,last_at=m['opposition']
  if b.close_at<=last_at:return []
  if b.available_at-e['available_at']>86400:m['opposition']=None; return []
  side=c['s']['side']; eps=b.c*book.cfg.epsilon_bps/10000; favorable=side*(b.c-e['anchor'])>eps
  touched=b.l<=e['anchor']+eps if side==1 else b.h>=e['anchor']-eps
  ok=e['side']*(b.c-e['invalidation'])<=0 if stage==0 else (favorable and touched if stage==3 else favorable)
  if not ok:return []
  kinds=('OPPOSING_INVALIDATED','RECLAIM','ACCEPT','RETEST_HOLD'); floor=book.floor(side,b.available_at,c['s']['born_at'])
  facts={'confirmed_stop':self.fact(floor[0],'price',b)} if floor else {}
  out=self.event(cid,c,b,kinds[stage],facts,e['side'] if stage==0 else side,e,e['event_id'])
  m['opposition']=None if stage==3 else (e,stage+1,b.close_at)
  return [out]
 def role_events(self,cid,c,b,book,m):
  out=[]
  for role,tf in (('TACTICAL','15m'),('EXPANSION','5m')):
   if not any(t['role']==role for t in c['tranches']):continue
   born=max(t['born_at'] for t in c['tranches'] if t['role']==role)
   piv=[p for p in book.states[tf].pivots if p.formed_at>=born and p.available_at<=b.available_at and p.kind==('LOW' if c['s']['side']==1 else 'HIGH')]
   if not piv:continue
   p=piv[-1]; key=(role,p.formed_at)
   if key not in m['role_keys'] and c['s']['side']*(b.c-p.price)<0:
    out.append(self.event(cid,c,b,role+'_INVALID',suffix=str(p.formed_at))); m['role_keys'].add(key)
  return out
 def target_events(self,cid,c,b,book,m,floor):
  target=c['target']; side=c['s']['side']
  if target is None:return []
  if m['accept_target']!=target:m['accept_target']=target; m['accepts']=0
  eps=b.c*book.cfg.epsilon_bps/10000; m['accepts']=m['accepts']+1 if side*(b.c-target)>eps else 0
  touched=b.h>=target if side==1 else b.l<=target; accepted=m['accepts']>=book.cfg.acceptance_bars; phase='accepted' if accepted else 'touch'
  if not touched or (target,phase) in m['targets']:return []
  m['targets'].add((target,phase)); facts={'target_accepted':self.fact(float(accepted),'boolean',b)}
  ctx=book.context(b.c,side,b.available_at); nxt=ctx['resistance']
  if accepted and floor and ctx['ready'] and nxt and side*(nxt.price-target)>0:
   cost=b.c*2*(5+2)/10000
   facts.update(confirmed_stop=self.fact(floor[0],'price',b),next_target=self.fact(nxt.price,'price',b),incremental_net=self.fact(side*(nxt.price-b.c)-cost,'price',b))
  return [self.event(cid,c,b,'TARGET_REACHED',facts,suffix=phase)]
 def on_close(self,cid,c,b,book):
  s=c['s']
  if b.symbol!=s['symbol'] or b.available_at<s['born_at']:return []
  m=self.mem(cid)
  if not c['thesis']:return []
  if s['side']*(b.c-s['invalidation'])<=0:m['opposition']=None; return [self.event(cid,c,b,'INVALIDATE')]
  if not c['tranches'] and not c['watch']:return []
  out=self.opposition_step(cid,c,b,book,m); floor=book.floor(s['side'],b.available_at,s['born_at'])
  if floor and floor[1].formed_at!=m['last_pivot']:
   value,pivot=floor; m['last_pivot']=pivot.formed_at; h=list(book.states['15m'].bars)
   threshold=max(x.h for x in h[-3:]) if s['side']==1 else min(x.l for x in h[-3:])
   m['resume']=(threshold,value,b.close_at,pivot.formed_at)
   if c['tranches'] and all(s['side']*(value-t['stop'])>=0 for t in c['tranches']):
    out.append(self.event(cid,c,b,'STRUCTURE_ADVANCE',{'confirmed_stop':self.fact(value,'price',b)}))
  if m['resume']:
   trigger,stop,formed,key=m['resume']
   if b.close_at>formed and s['side']*(b.c-trigger)>b.c*book.cfg.epsilon_bps/10000:
    out.append(self.event(cid,c,b,'RESUME',{'confirmed_stop':self.fact(stop,'price',b)},suffix=str(key))); m['resume']=None
   elif s['side']*(b.c-stop)<=0:m['resume']=None
  if c['tranches']:
   out+=self.role_events(cid,c,b,book,m); out+=self.target_events(cid,c,b,book,m,floor)
  return out
