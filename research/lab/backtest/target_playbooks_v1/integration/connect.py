"""Explicit CLI: audit / wire(no PnL) / offline one-account price-only replay."""
import argparse
import hashlib
import json
import subprocess
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from .data_reader import Selection, SYMBOLS, MODES, read_selection, utc_seconds
from .hot_cache import load as load_hot_cache, save as save_hot_cache
from .pipeline import run_streams


def write_json(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def source_hashes():
    package = Path(__file__).resolve().parents[1]
    return {p.relative_to(package).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(package.rglob('*.py')) if '__pycache__' not in p.parts}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--db',type=Path,required=True)
    ap.add_argument('--start',required=True,help='UTC timestamp, inclusive')
    ap.add_argument('--end',required=True,help='UTC timestamp, exclusive; development data only')
    ap.add_argument('--as-of',required=True,help='Acquisition snapshot cutoff; not backdated')
    ap.add_argument('--symbols',nargs='+',choices=SYMBOLS,default=list(SYMBOLS))
    ap.add_argument('--availability',choices=MODES,default=MODES[0])
    ap.add_argument('--mode',choices=('audit','wire','replay'),default='audit')
    ap.add_argument('--strategy',choices=('PB01','PB02','PB03','PB04','PB05','PB06','A','B','C','D','E'),default='A')
    ap.add_argument('--side',type=int,choices=(-1,1),default=1)
    ap.add_argument('--max-rows',type=int,default=50000)
    ap.add_argument('--read-seconds',type=float,default=10.0,
                    help='Bounded SQLite read snapshot budget; raise explicitly for long research windows')
    ap.add_argument('--hot-cache',type=Path,default=None,
                    help='Validated research cache directory; strict DB audit is used on cache miss')
    ap.add_argument('--out',type=Path,required=True)
    args = ap.parse_args()
    sel = Selection(utc_seconds(args.start),utc_seconds(args.end),utc_seconds(args.as_of),
                    symbols=tuple(args.symbols),availability=args.availability,max_rows=args.max_rows,
                    read_seconds=args.read_seconds)
    if sel.end > 1735689600:
        ap.error('Reserved 2025+ data is NOT enabled by this development connector.')
    if args.mode != 'audit' and sel.availability != 'BACKFILL_CLOSE_ASSUMPTION':
        ap.error('wire/replay requires explicit historical availability assumption; strict audit remains default.')
    args.out.mkdir(parents=True,exist_ok=False)
    hashes = source_hashes()
    git = subprocess.run(['git','rev-parse','HEAD'],capture_output=True,text=True,check=False)
    manifest = {'version':'target-integration-v0.2-research','selection':asdict(sel),
                'created_at':datetime.now(timezone.utc).isoformat(),'mode':args.mode,
                'strategy':args.strategy,'side':args.side,'source_hashes':hashes,
                'commit':git.stdout.strip() if git.returncode == 0 else None,
                'market_db':str(args.db),'source_db_writes':0,'status':'STARTED'}
    write_json(args.out/'manifest.json',manifest)
    started = time.perf_counter()
    try:
        cached = load_hot_cache(args.hot_cache,args.db,sel) if args.hot_cache is not None else None
        cache_hit = cached is not None
        if cache_hit:
            streams,audit = cached
        else:
            streams,audit = read_selection(args.db,sel)
            if args.hot_cache is not None: save_hot_cache(args.hot_cache,args.db,sel,streams,audit)
        read_seconds = time.perf_counter()-started
        write_json(args.out/'data_audit.json',audit)
        print('READ_COMPLETE rows='+str(sum(len(b) for b in streams.values())),flush=True)
        result = {'grade':'READ_ONLY_AUDIT','portfolio':None}
        if args.mode != 'audit':
            pipeline = run_streams(streams,args.strategy,args.side,args.mode=='replay')
            result = pipeline.summary()
            with (args.out/'scenarios.jsonl').open('w',encoding='utf-8') as f:
                for s in pipeline.scenarios: f.write(json.dumps(s,ensure_ascii=False)+'\n')
            if pipeline.sim:
                write_json(args.out/'effects.json',pipeline.sim.effects)
                write_json(args.out/'management_events.json',pipeline.management_events)
                write_json(args.out/'equity_curve.json',pipeline.sim.curve)
            if result['derived_mismatches']:
                raise ValueError('DERIVED_CANDLE_PARITY_FAILED')
        result['timing_seconds'] = {'read':read_seconds,'total':time.perf_counter()-started}
        result['cache_hit'] = cache_hit
        result['real_market_backtest_executed'] = args.mode == 'replay'
        result['source_code_unchanged_during_run'] = hashes == source_hashes()
        if not result['source_code_unchanged_during_run']:
            raise ValueError('CONCURRENT_SOURCE_CHANGE')
        write_json(args.out/'summary.json',result)
        manifest['status'] = 'COMPLETED'
        print(json.dumps(result,ensure_ascii=False,allow_nan=False),flush=True)
    except Exception as exc:
        manifest['status'],manifest['error'] = 'FAILED',str(exc)
        raise
    finally:
        write_json(args.out/'manifest.json',manifest)


if __name__ == '__main__':
    main()
