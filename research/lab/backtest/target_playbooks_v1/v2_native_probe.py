import time, sqlite3, numpy as np
from numba import njit
DB=r'C:\Users\ddolm\orca\data\bars\crypto.sqlite3'

@njit(cache=True)
def kernel(t,o,h,l,c,v):
    n=len(t); gaps=0; n15=n1h=n4h=n1d=0; checksum=0.0
    last=-1
    for i in range(n):
        x=t[i]
        if last>=0 and x!=last: gaps+=1
        last=x+300
        checksum += (h[i]-l[i]) + c[i]*1e-12 + v[i]*1e-15
        e=x+300
        if e%900==0: n15+=1
        if e%3600==0: n1h+=1
        if e%14400==0: n4h+=1
        if e%86400==0: n1d+=1
    return gaps,n15,n1h,n4h,n1d,checksum

def main():
    con=sqlite3.connect(DB); cur=con.cursor()
    print(cur.execute("select name from sqlite_master where type='table'").fetchall())
    for table in ('bars','ohlcv','market_bars'):
        try:
            cols=[x[1] for x in cur.execute(f'pragma table_info({table})')]
            if cols: print(table,cols)
        except: pass
if __name__=='__main__': main()

# full 5Y SoA + native-loop probe
def bench():
    con=sqlite3.connect(DB); q="""select open_ts,open_i,high_i,low_i,close_i,volume_base,quote_scale from crypto_bars where venue='BINANCE_SPOT' and symbol='BTCUSDT' and timeframe='5m' and open_ts>=? and open_ts<? order by open_ts"""
    a=time.perf_counter(); rows=con.execute(q,(1577836800,1735689600)).fetchall(); read=time.perf_counter()-a
    a=time.perf_counter(); arr=np.asarray(rows,dtype=np.float64); t=arr[:,0].astype(np.int64); scale=arr[:,6]; den=np.power(10.0,scale); o=arr[:,1]/den; h=arr[:,2]/den; l=arr[:,3]/den; c=arr[:,4]/den; v=arr[:,5]; build=time.perf_counter()-a
    kernel(t[:10],o[:10],h[:10],l[:10],c[:10],v[:10])
    times=[]; out=None
    for _ in range(7):
        a=time.perf_counter(); out=kernel(t,o,h,l,c,v); times.append(time.perf_counter()-a)
    print('rows',len(t),'read',read,'soa_build',build,'kernel_times',times,'median',float(np.median(times)),'out',out)

if __name__=='__main__': bench()
