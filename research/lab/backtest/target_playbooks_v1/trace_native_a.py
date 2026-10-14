import pickle,numpy as np
from .v2_activation_replay import A,build15

def native_trace(t,cl,h,l,c):
 tr=[]; active=False; cursor=age=count=0; boundary=stop=0.; last=-1; epoch_start=0
 for i in range(len(t)):
  if last>=0 and t[i]!=last:
   active=False; epoch_start=i
  last=cl[i]
  # Oracle RollingMarketFacts resets on a causal 15m gap and needs 32
  # committed bars in the new epoch before compact_before() becomes ready.
  if i-epoch_start>=32:
   lo=min(l[i-32:i]); hi=max(h[i-32:i]); dclose=c[i-32:i]
   atr=sum(max(h[j]-l[j],abs(h[j]-c[j-1]),abs(l[j]-c[j-1])) for j in range(i-31,i))/31
   eps=abs(c[i])*.0005; buf=atr*.25
   if not active and hi-lo<=atr*10: active=True; cursor=0; age=count; boundary=hi; stop=min(lo,l[i])-buf
   if active:
    kind=None
    if count-age>64 or c[i]<stop: kind='INVALIDATE'; active=False
    elif cursor==0: kind='COMPRESSION'; cursor=1
    elif cursor==1 and c[i-1]<=boundary and c[i]>boundary+eps: kind='BREAK'; cursor=2
    elif cursor==2 and c[i]>boundary+eps: kind='ACCEPT'; cursor=3
    elif cursor==3 and l[i]<=boundary+eps:
     kind='FIRST_RETEST' if c[i]>boundary+eps else 'INVALIDATE'; active=False
    if kind: tr.append((int(cl[i]),kind,int(cl[i] if kind=='COMPRESSION' else 0),float(boundary),float(stop)))
  count+=1
 return tr
def main():
 x=[A(n) for n in ('open_at','close_at','o','h','l','c','volume')]; y=build15(*x)
 nt=native_trace(y[0],y[1],y[3],y[4],y[5]); ot=pickle.load(open(r'research\lab\results\oracle_A_trace.pkl','rb'))
 # compare time+kind first; opportunity metadata diverges only after event divergence
 nkeys=[(x[0],x[1]) for x in nt]; okeys=[(x[0],x[1]) for x in ot]
 k=0
 while k<min(len(nkeys),len(okeys)) and nkeys[k]==okeys[k]: k+=1
 print('lens oracle/native',len(ot),len(nt),'first_div_index',k)
 print('oracle around',ot[max(0,k-3):k+5]); print('native around',nt[max(0,k-3):k+5])
 pickle.dump(nt,open(r'research\lab\results\native_A_trace.pkl','wb'))
if __name__=='__main__': main()
