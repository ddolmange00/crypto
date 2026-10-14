from pathlib import Path
import os,sys,json,time,hashlib,datetime,zipfile
ROOT=Path("C:/Users/ddolm/orca/crypto");os.chdir(ROOT);sys.path.insert(0,str(ROOT))
LAB=ROOT/"research/lab/strategy_campaign_bt"
archive=ROOT/"research/lab/Kraken_OHLCVT.zip"
from __future__ import annotations
import inspect
from research.lab.strategy_campaign_bt.data.causal import detect_pivots
from research.lab.strategy_campaign_bt.data.models import EntrySignal
from research.lab.strategy_campaign_bt.state.models import MarketStage
from research.lab.strategy_campaign_bt.experiments import baseline as reference

def classify_window(bars, i, fast=5, slow=20):
    if i < slow or i >= len(bars):
        return MarketStage.UNKNOWN
    closes = [b.close for b in bars[max(0, i-max(slow, fast+1)+1):i+1]]
    ma_f = sum(closes[-fast:]) / fast
    ma_s = sum(closes[-slow:]) / slow
    prev_f = sum(closes[-fast-1:-1]) / fast
    rng = max(closes[-slow:]) - min(closes[-slow:])
    if rng > 0 and abs(bars[i].close-bars[i].open)/rng > .35 and abs(closes[-1]/closes[-2]-1) > .02:
        return MarketStage.SHOCK
    if ma_f > ma_s and closes[-1] >= prev_f: return MarketStage.ADVANCE
    if ma_f > ma_s and closes[-1] < prev_f: return MarketStage.PULLBACK
    if ma_f < ma_s and closes[-1] <= prev_f: return MarketStage.WEAKENING
    if ma_f < ma_s and closes[-1] > prev_f: return MarketStage.RESUME
    return MarketStage.UNKNOWN

class Prepared:
    def __init__(self, bars):
        if not bars: raise ValueError('Empty bars')
        self.bars = bars
        self.pivots = detect_pivots(bars)
        self._atrs = {}
        self.views = []
        self.resume_hi = []
        self.resume_lo = []
        lo = hi = None
        after_lo_hi = after_hi_lo = None
        j = 0
        for i in range(len(bars)):
            while j < len(self.pivots) and self.pivots[j].available_at <= i:
                p = self.pivots[j]
                if p.kind == 'LOW':
                    lo = p
                    after_lo_hi = None
                    if hi is not None and p.idx > hi.idx:
                        after_hi_lo = p.price if after_hi_lo is None else min(after_hi_lo, p.price)
                else:
                    hi = p
                    after_hi_lo = None
                    if lo is not None and p.idx > lo.idx:
                        after_lo_hi = p.price if after_lo_hi is None else max(after_lo_hi, p.price)
                j += 1
            self.views.append([p for p in (lo, hi) if p is not None])
            self.resume_hi.append(after_lo_hi)
            self.resume_lo.append(after_hi_lo)
    def signals(self, params, side='BOTH'):
        if side not in ('BOTH', 'LONG', 'SHORT'): raise ValueError(side)
        out = []
        for i in range(60, len(self.bars)):
            if len(self.views[i]) != 2: continue
            stage = classify_window(self.bars, i)
            px = self.bars[i].close
            eps = px * params.resume_epsilon_bps / 10000.0
            h, l = self.resume_hi[i], self.resume_lo[i]
            s = None
            if side in ('BOTH','LONG') and stage in (MarketStage.RESUME, MarketStage.ADVANCE) and h is not None and px > h+eps:
                s = 'LONG'
            elif side in ('BOTH','SHORT') and stage in (MarketStage.RESUME, MarketStage.WEAKENING) and l is not None and px < l-eps:
                s = 'SHORT'
            if s:
                out.append(EntrySignal(i, i, s, px, f'C-E1/{params.version}'))
        return out
    def atr(self, bars, i, n=14):
        if bars is not self.bars: raise ValueError('ATR cache belongs to a different dataset')
        k=(i,n)
        if k not in self._atrs:
            self._atrs[k]=reference._atr(bars,i,n)
        return self._atrs[k]
    def kernel(self):
        src = inspect.getsource(reference.run)
        old='used = any(key in c.consumed_keys for c in campaigns)'
        if src.count(old) != 1: raise RuntimeError('Unexpected reference consumption guard')
        src=src.replace(old, 'used = key in consumed_all')
        old='campaigns.append(active)'
        if src.count(old) != 1: raise RuntimeError('Unexpected reference insertion')
        src=src.replace(old, 'campaigns.append(active)'+chr(10)+'                consumed_all.update(active.consumed_keys)')
        src=src.replace('n_campaigns = 0', 'n_campaigns = 0'+chr(10)+'    consumed_all = set()')
        namespace = dict(vars(reference))
        namespace['detect_pivots'] = lambda bars: self.pivots if bars is self.bars else detect_pivots(bars)
        namespace['visible_pivots'] = lambda pivots, i: self.views[i]
        namespace['_atr'] = self.atr
        exec(compile(src, '<fast_lab_lookup_only>', 'exec'), namespace)
        return namespace['run']
    def run(self, signals, cfg, exp='E0', side='BOTH'):
        return self.kernel()(self.bars, signals, cfg, exp, side)

import csv,io,math,dataclasses,itertools
from research.lab.strategy_campaign_bt.alpha import parity as P
from research.lab.strategy_campaign_bt.adapters.c_e1 import c_e1_signals
from research.lab.strategy_campaign_bt.campaign import layers
from research.lab.strategy_campaign_bt.data.models import Bar
from research.lab.strategy_campaign_bt.config import LabConfig
from research.lab.strategy_campaign_bt.experiments.baseline import run as original_run
cfg=LabConfig()
protected_paths=[LAB/p for p in ['adapters/c_e1.py','playbooks/pb01.py','config.py','experiments/baseline.py','data/c1_golden.json','data/c1_golden_v2.json','alpha/parity.py']]+[ROOT/'research/lab/_coord'/p for p in ['approvals.json','tasks.json']]
before={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in protected_paths}
P.require_parity()
label=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
OUT=ROOT/'pipeline/results'/('session_'+label+'_lab_5y_actual')
OUT.mkdir(exist_ok=False)
start=int(datetime.datetime(2020,1,1,tzinfo=datetime.timezone.utc).timestamp())
end=int(datetime.datetime(2025,1,1,tzinfo=datetime.timezone.utc).timestamp())
spec={'strategy':'C-E1 / PB01','management':'E0','side':'LONG','source':'local Kraken spot XBTUSD native 15m','start':'2020-01-01','end_inclusive':'2024-12-31','quantity_btc':1,'initial_cash_reference_usd':cfg.initial_cash,'fees_bps_per_side':cfg.costs.fee_bps,'slippage_bps_per_side':cfg.costs.slippage_bps,'funding_per_bar':0,'leverage_or_shared_capital':False,'grade':'IN_SAMPLE_RESEARCH_DIAGNOSTIC_NOT_PHASE2_OR_OOS','selection':'One existing strategy and management; no parameter search; excludes reserved 2025 final OOS','gap_policy':'Observed bars as-is; no imputation; original engine uses observed-bar index','source_hashes':before}
(OUT/'run_spec.json').write_text(json.dumps(spec,ensure_ascii=False,indent=2),encoding='utf-8')
archive_before=(archive.stat().st_size,archive.stat().st_mtime_ns)
t0=time.perf_counter(); bars=[]; digest=hashlib.sha256()
with zipfile.ZipFile(archive) as z:
    with z.open('master_q4/XBTUSD_15.csv') as fh:
        for row in csv.reader(io.TextIOWrapper(fh,encoding='utf-8',newline='')):
            ts=int(row[0])
            if ts<start: continue
            if ts>=end: break
            o,h,l,c,v=map(float,row[1:6])
            if not all(math.isfinite(x) for x in (o,h,l,c,v)) or min(o,h,l,c)<=0 or v<0 or l>min(o,c) or h<max(o,c):
                raise RuntimeError('Invalid OHLCV at '+str(ts))
            if bars and ts<=bars[-1].ts: raise RuntimeError('Timestamp order/duplicate')
            bars.append(Bar(len(bars),ts,o,h,l,c,v))
            digest.update((','.join(row)+chr(10)).encode())
load_seconds=time.perf_counter()-t0
expected=(end-start)//900
if not bars or bars[0].ts!=start or bars[-1].ts!=end-900: raise RuntimeError('Five-year endpoint coverage is not exact')
gaps=[(a.ts,b.ts,(b.ts-a.ts)//900-1) for a,b in zip(bars,bars[1:]) if b.ts-a.ts!=900]
print('REAL_5Y_DATA_LOADED',len(bars),'expected',expected,'missing',expected-len(bars),'seconds',round(load_seconds,3),flush=True)
# Recheck equivalence on actual source/data before using the already tested lookup accelerator.
tv=time.perf_counter(); small=bars[:2000]; prep_small=Prepared(small)
s0=c_e1_signals(small,prep_small.pivots,cfg.ce1,'LONG');s1=prep_small.signals(cfg.ce1,'LONG')
assert s0==s1,'Signal mismatch'
layers._counter=itertools.count(1); ref=original_run(small,s0,cfg,'E0','LONG')
layers._counter=itertools.count(1); accelerated=prep_small.run(s1,cfg,'E0','LONG')
assert dataclasses.asdict(ref)==dataclasses.asdict(accelerated),'Complete state mismatch'
validation_seconds=time.perf_counter()-tv
print('CURRENT_SOURCE_FULL_STATE_EQUIVALENCE_PASS',flush=True)
t1=time.perf_counter(); prepared=Prepared(bars); signals=prepared.signals(cfg.ce1,'LONG'); prep_seconds=time.perf_counter()-t1
layers._counter=itertools.count(1); t2=time.perf_counter(); result=prepared.run(signals,cfg,'E0','LONG'); execution_seconds=time.perf_counter()-t2
closed=[]
for campaign in result.campaigns:
    for layer in campaign.layers:
        if layer.exit_time is None: continue
        q=layer.quantity
        gross=(layer.exit_price-layer.entry_price)*q
        fees=(abs(layer.entry_price*q)+abs(layer.exit_price*q))*cfg.costs.fee_bps/10000
        closed.append({'entry_utc':datetime.datetime.fromtimestamp(bars[layer.entry_time].ts,datetime.timezone.utc).isoformat(),'exit_bar_open_utc':datetime.datetime.fromtimestamp(bars[layer.exit_time].ts,datetime.timezone.utc).isoformat(),'entry_idx':layer.entry_time,'exit_idx':layer.exit_time,'entry_price':layer.entry_price,'exit_price':layer.exit_price,'quantity':q,'gross_pnl_usd':gross,'fees_usd':fees,'net_pnl_usd':gross-fees,'reason':layer.exit_reason})
net=[t['net_pnl_usd'] for t in closed];win=sum(x>0 for x in net);loss=sum(x<0 for x in net)
profit=sum(x for x in net if x>0); lost=-sum(x for x in net if x<0)
by_year=[]
for year in range(2020,2025):
    tr=[t for t in closed if int(t['exit_bar_open_utc'][:4])==year]
    by_year.append({'year':year,'closed_trades':len(tr),'net_pnl_usd':sum(t['net_pnl_usd'] for t in tr),'wins_net':sum(t['net_pnl_usd']>0 for t in tr)})
assert before=={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in protected_paths},'Protected file changed'
assert archive_before==(archive.stat().st_size,archive.stat().st_mtime_ns),'Raw archive changed'
summary={'status':'COMPLETED','spec':spec,'observed_bars':len(bars),'expected_bars':expected,'missing_bars':expected-len(bars),'gap_events':len(gaps),'max_gap_minutes':max([(b-a)/60 for a,b,n in gaps],default=0),'observed_rows_sha256':digest.hexdigest(),'signals':len(signals),'campaigns':len(result.campaigns),'closed_trades':len(closed),'wins_net':win,'losses_net':loss,'win_rate_net':win/len(closed) if closed else None,'profit_factor_net':profit/lost if lost else None,'closed_net_pnl_usd':sum(net),'ledger_realized_gross_usd':result.ledger.realized,'fees_usd':result.ledger.fees,'funding_usd':result.ledger.funding,'end_open_mtm_usd':result.counts.get('mtm',0),'total_net_pnl_usd':result.counts['equity']-cfg.initial_cash,'reference_end_equity_usd':result.counts['equity'],'capital_constrained':False,'open_layers_end':sum(l.exit_time is None for c in result.campaigns for l in c.layers),'years':by_year,'timing_seconds':{'data_load':load_seconds,'equivalence_check':validation_seconds,'signal_preparation':prep_seconds,'backtest':execution_seconds,'load_plus_calculation':load_seconds+prep_seconds+execution_seconds},'source_and_approvals_unchanged':True,'artifact_dir':str(OUT),'limitations':['Fixed 1 BTC without cash/margin constraints: PnL is NOT investable portfolio return.','Single long-only E0; no averaging/pyramiding or full management comparison.','Gaps are not filled; original engine counts observed bars.','Original E0 simulation assumptions preserved; not a production-parity/OOS approval.']}
(OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
with (OUT/'trades.csv').open('w',encoding='utf-8',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(closed[0]) if closed else ['entry_utc']);w.writeheader();w.writerows(closed)
(OUT/'gaps.json').write_text(json.dumps(gaps),encoding='utf-8')
print('FIVE_YEAR_RESULT '+json.dumps(summary,ensure_ascii=False),flush=True)
