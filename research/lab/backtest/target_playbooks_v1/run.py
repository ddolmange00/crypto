"""CLI: catalog, causal event replay, or one price-template scan. No defaults run data."""
import argparse
import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from .catalog import SPECS, REGISTRY
from .models import Bar, Event, Fact
from .scenarios import ScenarioEngine
from .price_events import PriceEvents


def read_event(row):
    row = dict(row)
    row['facts'] = {k: Fact(**v) for k, v in row.get('facts', {}).items()}
    return Event(**row)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--catalog', action='store_true')
    ap.add_argument('--events', type=Path)
    ap.add_argument('--bars', type=Path)
    ap.add_argument('--strategy', choices=REGISTRY)
    ap.add_argument('--side', type=int, choices=(-1, 1), default=1)
    ap.add_argument('--out', type=Path)
    args = ap.parse_args()
    if args.catalog:
        print(json.dumps([asdict(x) for x in SPECS], ensure_ascii=False, indent=2))
        return
    if not args.strategy or not args.out or bool(args.events) == bool(args.bars):
        ap.error('provide --strategy, --out, and exactly one of --events / --bars')
    args.out.mkdir(parents=True, exist_ok=False)
    engine = ScenarioEngine(REGISTRY[args.strategy])
    detector = PriceEvents(args.strategy, args.side) if args.bars else None
    source = args.events or args.bars
    digest, n, previous = hashlib.sha256(), 0, -1
    with source.open('rb') as fh, (args.out/'scenarios.jsonl').open('w', encoding='utf-8') as dest:
        for line in fh:
            digest.update(line)
            row = json.loads(line)
            events = detector.on_bar(Bar(**row)) if detector else [read_event(row)]
            for event in events:
                if event.available_at < previous: raise ValueError('OUT_OF_ORDER_AVAILABLE_TIME')
                previous = event.available_at
                s = engine.on_event(event, event.available_at)
                if s:
                    dest.write(json.dumps(asdict(s), ensure_ascii=False)+'\n')
                    n += 1
    summary = {'status': 'SCENARIO_REPLAY_ONLY', 'strategy': args.strategy, 'scenarios': n,
               'source_sha256': digest.hexdigest(), 'pnl': None,
               'rejections': engine.rejections, 'note': 'Not a profitability backtest.'}
    (args.out/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
