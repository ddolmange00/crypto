import pickle,glob,os
from .integration.timeframes import FrameBook

def main():
 p=pickle.load(open(max(glob.glob(r'research\lab\cache\target_playbooks_v1\*.pkl'),key=os.path.getsize),'rb'))
 setups,oracle=pickle.load(open(r'research\lab\results\oracle_A_activation_details.pkl','rb'))
 book=FrameBook(); si=0; armed=None; tr=[]
 for b in p['streams'][('BTCUSDT','5m')]:
  book.on_bar(b)
  if armed and b.available_at>armed[0]:
   at,trigger,inv,target=armed
   if b.close_at-at>1800 or b.c<=inv: tr.append((b.close_at,'expired_or_invalid')); armed=None
   elif b.c-trigger>b.c*5/10000:
    ctx=book.context(b.c,1,b.available_at)
    if not ctx['ready']: tr.append((b.close_at,'context_not_ready'))
    else:
     resistance=ctx['resistance'].price if ctx['resistance'] else None
     tgt=resistance if target is None else min(target,resistance) if resistance else target
     if tgt is not None and tgt-b.c<=b.c*2*(5+2)/10000:
      tr.append((b.close_at,'target_distance_below_cost')); armed=None
     else: tr.append((b.close_at,'activated')); armed=None
  while si<len(setups) and setups[si][0]==b.available_at:
   armed=setups[si]; si+=1
 print('native',len(tr),'oracle',len(oracle),'setups consumed',si)
 k=0
 while k<min(len(tr),len(oracle)) and tr[k]==oracle[k]: k+=1
 print('first_div',k,'native around',tr[max(0,k-3):k+5],'oracle around',oracle[max(0,k-3):k+5])
 print('counts',{x:sum(y[1]==x for y in tr) for x in ('expired_or_invalid','context_not_ready','target_distance_below_cost','activated')})
if __name__=='__main__':main()
