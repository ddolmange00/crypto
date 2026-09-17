"""Recovered integration contracts after interrupted transfer on 2026-09-17."""
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from ..models import Bar
from ..test_contracts import scenario, event
from .data_reader import Selection, connect_readonly, normalize
from .execution import ScopedSimulator
from .pipeline import run_streams
from .relative_strength import RelativeStrength
from .timeframes import FrameBook


def bar(i=0,o=100,h=101,l=99,c=100,symbol='BTCUSDT',seconds=300):
    h=max(h,o,c); l=min(l,o,c)
    return Bar(symbol,i*seconds,(i+1)*seconds,(i+1)*seconds,o,h,l,c,1.,'BINANCE_SPOT|fixture')


def db_row(i=0,**kwargs):
    row={'venue':'BINANCE_SPOT','symbol':'BTCUSDT','timeframe':'5m','open_ts':i*300,'close_ts':(i+1)*300-1,
         'open_i':10000000000,'high_i':10100000000,'low_i':9900000000,'close_i':10000000000,
         'volume_base':'1.0','volume_quote':'100.0','trades':1,'quote_scale':100000000,
         'source':'fixture','fetched_at':'2026-09-16T00:00:00+00:00'}
    row.update(kwargs); return row


def selection(end=900):
    return Selection(0,end,2_000_000_000,symbols=('BTCUSDT',),timeframes=('5m',),
                     availability='BACKFILL_CLOSE_ASSUMPTION')

class IntegrationContracts(unittest.TestCase):
    def test_normalize_close_boundary(self):
        b=normalize(db_row(),selection())
        self.assertEqual((b.open_at,b.close_at,b.available_at),(0,300,300))
        self.assertEqual(b.c,100.0)

    def test_framebook_only_closed_higher_frames(self):
        fb=FrameBook()
        completed={}
        for i in range(12): completed=fb.on_bar(bar(i,c=100+i*.1))
        self.assertIn('1h',completed)
        self.assertEqual(completed['1h'].close_at,3600)

    def test_readonly_rejects_write(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.sqlite3'; c=sqlite3.connect(p)
            c.execute('create table t(x)'); c.commit(); c.close()
            ro=connect_readonly(p)
            with self.assertRaises(sqlite3.OperationalError): ro.execute('insert into t values(1)')
            ro.close()

    def test_pipeline_wire_mode_has_no_pnl(self):
        streams={}
        for sym in ('BTCUSDT','ETHUSDT','SOLUSDT','XRPUSDT'):
            streams[(sym,'5m')]=[bar(i,symbol=sym,c=100+i*.01) for i in range(100)]
        p=run_streams(streams,'A',1,replay=False)
        result=p.summary()
        self.assertEqual(result['grade'],'REAL_DATA_WIRING_ONLY_NO_PNL')
        self.assertIsNone(result['portfolio'])

    def test_relative_strength_requires_15m_and_is_prior_only(self):
        rs=RelativeStrength('ETHUSDT')
        with self.assertRaises(ValueError): rs.on_pair(bar(),bar(symbol='BTCUSDT'))
        out=[]
        for i in range(70):
            market=bar(i,c=100-i*.03,symbol='BTCUSDT',seconds=900)
            asset=bar(i,c=100-i*.005,symbol='ETHUSDT',seconds=900)
            out += rs.on_pair(asset,market)
        self.assertIsInstance(out,list)

    def test_scoped_management_does_not_broadcast(self):
        sim=ScopedSimulator('BTCUSDT')
        a=replace(scenario('A'),symbol='BTCUSDT',scenario_id='A',strategy_id='PB01'); b=replace(a,scenario_id='B')
        sim.submit(a); sim.submit(b)
        sim.mark=100.0
        t=a.born_at+1
        e=event('x','OPPOSING_PLAYBOOK_EVENT',side=-1,available_at=t,observed_at=t,playbook='PB03')
        e=replace(e,symbol='BTCUSDT',opportunity_id=a.opportunity_id,level_id=a.level_id,playbook='PB04',side=-a.side)
        sim.on_campaign_event(a.scenario_id,e,t)
        self.assertIn(e.event_id,sim.campaigns['A'].proposed_events)
        self.assertNotIn(e.event_id,sim.campaigns['B'].proposed_events)

    def test_derived_parity_fixture(self):
        fb=FrameBook(); completed={}
        for i in range(3): completed=fb.on_bar(bar(i,o=100+i,h=102+i,l=99+i,c=101+i))
        x=completed['15m']
        self.assertEqual((x.o,x.h,x.l,x.c),(100,104,99,103))

    def test_gap_resets_higher_frame_state(self):
        fb=FrameBook()
        for i in range(6): fb.on_bar(bar(i))
        fb.on_bar(Bar('BTCUSDT',2100,2400,2400,100,101,99,100,1.,'BINANCE_SPOT|fixture'))
        self.assertTrue(fb.gap)
        self.assertEqual(fb.counts['gaps'],1)


if __name__=='__main__': unittest.main()
