"""Synthetic contract evidence only. Never count fixtures as alpha samples."""
import unittest
from dataclasses import replace
from math import isnan
from .catalog import Policy, REGISTRY
from .models import Bar, Event, Fact
from .scenarios import ScenarioEngine
from .management import Campaign, TargetManager, Tranche
from .risk import ResearchProfile, approve_quantity
from .simulator import Simulator
from .adapters import cmc_global, korean_candles, korean_premium, residual_z
from .price_events import PriceEvents, DetectorConfig


def fact(v=1., unit='boolean', at=100):
    return Fact(v, unit, at, at, at+1000, 'synthetic-test', 'v1')


def event(kind, at=100, side=1, oid='OP1', **kw):
    default = dict(event_id=f'{oid}:{kind}:{at}', opportunity_id=oid, symbol='BTCUSDT',
                   side=side, kind=kind, observed_at=at, available_at=at,
                   anchor=100., invalidation=90. if side == 1 else 110.,
                   target=120. if side == 1 else 80., level_id='LEVEL1')
    default.update(kw)
    return Event(**default)


def scenario(sid='PB01', side=1):
    engine = ScenarioEngine(REGISTRY[sid])
    for n, kind in enumerate(REGISTRY[sid].sequence):
        vals = dict(event_strength=3, lookup_valid=1, blackout_clear=1, first_retest=1,
                    residual_z=2, beta_pit=1, market_recovered=1, funding_z=-2,
                    basis_bps=-10, spot_hold=1, spot_break=1)
        facts = {k: fact(vals[k], u, 100+n) for k, u in REGISTRY[sid].required}
        s = engine.on_event(event(kind, 100+n, side, facts=facts), 100+n)
    return s


def candle(open_at=104, o=100., h=103., l=98., c=102., symbol='BTCUSDT'):
    return Bar(symbol, open_at, open_at+1, open_at+1, o, h, l, c, 100., 'synthetic-test')


class Contracts(unittest.TestCase):
    def test_roster_identity(self):
        self.assertEqual(len(REGISTRY), 11)
        self.assertEqual(REGISTRY['A'].family, 'PB02')
        self.assertNotEqual(REGISTRY['A'].sequence, REGISTRY['PB02'].sequence)

    def test_all_templates_emit(self):
        for sid, spec in REGISTRY.items():
            with self.subTest(strategy=sid):
                s = scenario(sid, spec.side or 1)
                self.assertIsNotNone(s)
                self.assertEqual(s.strategy_id, sid)
                self.assertEqual(len(s.event_ids), len(spec.sequence))

    def test_skip_sequence_does_not_emit(self):
        e = ScenarioEngine(REGISTRY['PB01'])
        self.assertIsNone(e.on_event(event('RESUME'), 100))
        self.assertEqual(e.tracks, {})

    def test_future_event_not_seen(self):
        e = ScenarioEngine(REGISTRY['PB01'])
        self.assertIsNone(e.on_event(event('TREND', 101), 100))
        self.assertEqual(len(e.seen), 0)

    def test_same_bar_not_multiple_confirmations(self):
        e = ScenarioEngine(REGISTRY['PB01'])
        for kind in REGISTRY['PB01'].sequence:
            self.assertIsNone(e.on_event(event(kind), 100))
        self.assertIn('SEQUENCE_NOT_STRICTLY_LATER', [r for _, r in e.rejections])

    def test_anchor_cannot_migrate(self):
        e = ScenarioEngine(REGISTRY['PB01'])
        e.on_event(event('TREND'), 100)
        e.on_event(event('PULLBACK', 101, anchor=101), 101)
        self.assertEqual(e.rejections[-1][1], 'ANCHOR_MIGRATION')

    def test_missing_external_data_is_not_zero(self):
        e = ScenarioEngine(REGISTRY['D'])
        for n, k in enumerate(REGISTRY['D'].sequence):
            s = e.on_event(event(k, 100+n), 100+n)
        self.assertIsNone(s)
        self.assertTrue(e.rejections[-1][1].startswith('DATA_UNAVAILABLE'))

    def test_unit_and_staleness(self):
        self.assertFalse(fact(1, 'percent').usable(100, 'bps'))
        self.assertFalse(fact().usable(1101, 'boolean'))
        self.assertFalse(fact().usable(99, 'boolean'))
        self.assertFalse(replace(fact(), value=float('nan')).usable(100, 'boolean'))

    def test_invalid_bar(self):
        with self.assertRaises(ValueError): candle(l=110)
        with self.assertRaises(ValueError): candle(c=float('nan'))
        with self.assertRaises(ValueError): replace(candle(), available_at=103)

    def test_symbol_and_side_not_interchangeable(self):
        e = ScenarioEngine(REGISTRY['PB01'])
        e.on_event(event('TREND', symbol='ETHUSDT'), 100)
        self.assertIsNone(e.on_event(event('PULLBACK', 101), 101))
        self.assertIsNone(e.on_event(event('PULLBACK', 101, side=-1), 101))

    def test_duplicate_and_consumed_opportunity(self):
        e = ScenarioEngine(REGISTRY['PB01'])
        x = event('TREND')
        e.on_event(x, 100); e.on_event(x, 100)
        self.assertEqual(len(next(iter(e.tracks.values())).events), 1)
        for n, kind in enumerate(REGISTRY['PB01'].sequence[1:], 101):
            s = e.on_event(event(kind, n), n)
        self.assertIsNotNone(s)
        self.assertIsNone(e.on_event(event('TREND', 200), 200))

    def test_invalidation_dominates_later_signal(self):
        e = ScenarioEngine(REGISTRY['PB01'])
        e.on_event(event('TREND'), 100)
        e.on_event(event('INVALIDATE', 101), 101)
        self.assertIsNone(e.on_event(event('PULLBACK', 102), 102))

    def test_ambiguous_event_blocked(self):
        e = ScenarioEngine(REGISTRY['PB01'])
        self.assertIsNone(e.on_event(event('TREND', ambiguous=True), 100))
        self.assertEqual(e.rejections[-1][1], 'ORDER_AMBIGUOUS')

    def test_expiry(self):
        e = ScenarioEngine(REGISTRY['PB01'], Policy(ttl_seconds=1))
        e.on_event(event('TREND'), 100)
        self.assertIsNone(e.on_event(event('PULLBACK', 102), 102))
        self.assertEqual(e.rejections[-1][1], 'EXPIRED')

    def test_no_entry_on_signal_bar(self):
        sim = Simulator('BTCUSDT'); sim.submit(scenario())
        sim.on_bar(candle(open_at=102))
        self.assertEqual(len(sim.effects), 0)
        sim.on_bar(candle(open_at=104))
        self.assertEqual(sum(x['action'] == 'ENTER' for x in sim.effects), 3)

    def test_roundtrip_fees_reconcile(self):
        sim = Simulator('BTCUSDT'); s = scenario(); sim.submit(s)
        sim.on_bar(candle()); sim.close_inventory(s.scenario_id, '', 105., 106, 'MANUAL_TEST')
        closes = [x for x in sim.effects if x['action'] == 'CLOSE']
        self.assertAlmostEqual(sum(x['net'] for x in closes), sim.cash-10000)
        self.assertTrue(all(x['original_r'] > 0 for x in closes))

    def test_capital_feasibility_and_step(self):
        p = ResearchProfile(quantity_step=.1)
        q = approve_quantity(100., 90., 1, 1000., 50., 0., 5., p)
        self.assertEqual(q, .4)
        self.assertEqual(approve_quantity(100, 110, 1, 1, 10000, 0, 5, p), 0)
        self.assertEqual(approve_quantity(100, 90, 1, 1, -1, 0, 5, p), 0)

    def test_actual_partial_quantity_only(self):
        sim = Simulator('BTCUSDT', ResearchProfile(fill_fraction=.5)); s=scenario(); sim.submit(s)
        sim.on_bar(candle())
        qty = sum(t.quantity for t in sim.campaigns[s.scenario_id].tranches)
        self.assertLess(qty, sim.profile.campaign_risk_seed/(100.02-90))
        self.assertAlmostEqual(qty, sim.campaigns[s.scenario_id].initial_quantity)

    def test_gap_stop_at_open_not_unreachable_stop(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s); sim.on_bar(candle())
        sim.on_bar(candle(open_at=106, o=80., h=85., l=75., c=82.))
        exits=[x for x in sim.effects if x['action']=='CLOSE']
        self.assertEqual(len(exits), 3)
        self.assertTrue(all(x['price'] < 80 for x in exits))

    def test_stop_and_target_stop_wins(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s)
        sim.on_bar(candle(h=125., l=85.))
        self.assertEqual(len(sim.campaigns[s.scenario_id].tranches), 0)
        self.assertTrue(all(x['reason']=='STOP' for x in sim.effects if x['action']=='CLOSE'))

    def test_no_automatic_one_r_action(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s); sim.on_bar(candle(h=113,c=112))
        self.assertTrue(all(t.stop==90 for t in sim.campaigns[s.scenario_id].tranches))
        self.assertEqual(sim.campaigns[s.scenario_id].adds, 0)

    def test_tighten_only_next_bar_and_no_retreat(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s); sim.on_bar(candle())
        sim.on_event(event('STRUCTURE_ADVANCE', 105, facts={'confirmed_stop':fact(99,'price',105)}),105)
        self.assertTrue(all(t.stop==90 for t in sim.campaigns[s.scenario_id].tranches))
        sim.on_bar(candle(open_at=106, o=102, l=100))
        self.assertTrue(all(t.stop==99 for t in sim.campaigns[s.scenario_id].tranches))
        sim.on_event(event('STRUCTURE_ADVANCE', 107, facts={'confirmed_stop':fact(95,'price',107)}),107)
        sim.on_bar(candle(open_at=108, o=102, l=100))
        self.assertTrue(all(t.stop==99 for t in sim.campaigns[s.scenario_id].tranches))

    def test_failed_opposition_alone_does_not_add(self):
        c=Campaign(scenario()); m=TargetManager()
        self.assertEqual(m.on_event(c,event('OPPOSING_INVALIDATED',side=-1),100,110),[])

    def test_complete_failed_opposition_sequence(self):
        c=Campaign(scenario()); m=TargetManager()
        steps=('OPPOSING_SETUP','OPPOSING_INVALIDATED','RECLAIM','ACCEPT','RETEST_HOLD')
        for n,kind in enumerate(steps):
            ready=m.failed_opposition(c,event(kind,100+n,-1 if n<2 else 1,oid='OPPOSING'))
            self.assertEqual(ready,n==4)

    def test_opposition_sequence_wrong_level_rejected(self):
        c=Campaign(scenario()); m=TargetManager()
        m.failed_opposition(c,event('OPPOSING_SETUP',side=-1))
        self.assertFalse(m.failed_opposition(c,event('OPPOSING_INVALIDATED',101,-1,level_id='OTHER')))

    def test_target_partial_preserves_core(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s); sim.on_bar(candle())
        sim.on_event(event('TARGET_REACHED',105),105); sim.on_bar(candle(open_at=106))
        self.assertEqual({t.role for t in sim.campaigns[s.scenario_id].tranches},{'CORE','EXPANSION'})

    def test_range_target_no_trailing(self):
        c=Campaign(scenario('PB04')); m=TargetManager()
        self.assertEqual(m.on_event(c,event('STRUCTURE_ADVANCE'),100,100),[])
        self.assertEqual(m.on_event(c,event('TARGET_REACHED',200),200,100)[0].action,'EXIT')

    def test_target_extension_requires_all_evidence(self):
        c=Campaign(scenario()); m=TargetManager()
        fs={'next_target':fact(130,'price'),'confirmed_stop':fact(108,'price'),
            'incremental_net':fact(5,'price'),'target_accepted':fact(1)}
        out=m.on_event(c,event('TARGET_REACHED',200,facts=fs),200,120)
        self.assertEqual([x.action for x in out],['REDUCE','TIGHTEN','EXTEND'])

    def test_invalidation_cancels_unfilled_entry(self):
        sim=Simulator('BTCUSDT'); sim.submit(scenario())
        sim.on_event(event('INVALIDATE',104),104); sim.on_bar(candle(open_at=105))
        self.assertFalse(any(x['action']=='ENTER' for x in sim.effects))

    def test_role_reduction_not_campaign_exit(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s); sim.on_bar(candle())
        sim.on_event(event('TACTICAL_INVALID',105),105); sim.on_bar(candle(open_at=106))
        c=sim.campaigns[s.scenario_id]
        self.assertTrue(c.thesis_alive)
        self.assertEqual({t.role for t in c.tranches},{'CORE','EXPANSION'})

    def test_cmc_actual_timestamp_not_query_grid(self):
        row={'timestamp':'2020-01-01T00:02:00Z','btc_dominance':60,
             'quote':{'USD':{'total_market_cap':100,'total_volume_24h':10}}}
        facts=cmc_global(row,1577836920,1577837220)
        self.assertFalse(facts['btc_dominance'].usable(1577836800,'percent'))

    def test_korean_candle_forming_and_received_time(self):
        row={'market':'KRW-BTC','candle_date_time_utc':'2020-01-01T00:00:00',
             'opening_price':100,'high_price':110,'low_price':90,'trade_price':105,'candle_acc_trade_volume':1}
        self.assertEqual(korean_candles([row],'upbit',5,1577836800),[])
        bars=korean_candles([row],'bithumb',5,1577837400)
        self.assertEqual(bars[0].available_at,1577837400)
        self.assertEqual(bars[0].source,'bithumb:spot:KRW')

    def test_korean_premium_needs_fx_and_synchronization(self):
        self.assertAlmostEqual(korean_premium(fact(140000,'KRW/base'),fact(100,'USDT/base'),fact(1400,'KRW/USDT'),100),0.)
        self.assertIsNone(korean_premium(fact(140000,'KRW/base'),fact(100,'USDT/base'),fact(1400,'USD/KRW'),100))

    def test_price_scanner_bounded_and_gap_reset(self):
        scanner=PriceEvents('PB02',1)
        for n in range(100): scanner.on_bar(candle(open_at=1000+n))
        self.assertEqual(len(scanner.history),32)
        scanner.on_bar(candle(open_at=2000))
        self.assertEqual(len(scanner.history),1)

    def test_future_prefix_determinism(self):
        a,b=PriceEvents('PB02',1),PriceEvents('PB02',1)
        prefix=[candle(open_at=1000+i) for i in range(45)]
        self.assertEqual([a.on_bar(x) for x in prefix],[b.on_bar(x) for x in prefix])

    def test_derivatives_need_enriched_feed(self):
        for sid in ('PB06','C','D'):
            with self.assertRaises(ValueError): PriceEvents(sid,1)

    def test_raw_detector_rejects_symbol_mixing(self):
        scanner=PriceEvents('PB01',1)
        scanner.on_bar(candle())
        with self.assertRaises(ValueError): scanner.on_bar(candle(open_at=105,symbol='ETHUSDT'))

    def test_repeated_submission_not_double_entry(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s); sim.submit(s); sim.on_bar(candle())
        self.assertEqual(len(sim.campaigns),1)
        self.assertEqual(sum(x['action']=='ENTER' for x in sim.effects),3)

    def test_period_end_preserves_open_inventory(self):
        sim=Simulator('BTCUSDT'); sim.submit(scenario()); sim.on_bar(candle())
        report=sim.report()
        self.assertEqual(report['open_tranches'],3)
        self.assertIsNone(report['liquidation'])
        self.assertIsNone(report['funding'])
        self.assertAlmostEqual(report['terminal_equity'],sim.equity(102))

    def test_gap_stop_cannot_be_resurrected_by_pending_add(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s); sim.on_bar(candle(c=110,h=111))
        sim.on_event(event('RESUME',105,facts={'confirmed_stop':fact(105,'price',105)}),105)
        sim.on_bar(candle(open_at=106,o=80,h=85,l=75,c=82))
        self.assertEqual(len(sim.campaigns[s.scenario_id].tranches),0)
        self.assertEqual(sim.campaigns[s.scenario_id].adds,0)

    def test_prebirth_event_cannot_manage_new_campaign(self):
        c=Campaign(scenario()); m=TargetManager()
        self.assertEqual(m.on_event(c,event('TARGET_REACHED',100),200,120),[])

    def test_pending_future_entry_stays_cancellable(self):
        sim=Simulator('BTCUSDT'); s=scenario(); sim.submit(s); sim.on_bar(candle(open_at=101))
        sim.on_event(event('INVALIDATE',103),103); sim.on_bar(candle(open_at=104))
        self.assertFalse(any(x['action']=='ENTER' for x in sim.effects))

    def test_price_events_to_scenario_to_inventory(self):
        detector=PriceEvents('A',1); engine=ScenarioEngine(REGISTRY['A']); sim=Simulator('BTCUSDT')
        seq=[(100,101,99,100)]*33 + [(100,104,100,103),(103,104,102,103),(103,103.5,100.9,102),(102,103,101,102.5)]
        emitted=[]
        for n,(o,h,l,c) in enumerate(seq):
            b=candle(open_at=1000+n,o=o,h=h,l=l,c=c)
            sim.on_bar(b)
            for e in detector.on_bar(b):
                emitted.append(e.kind)
                sc=engine.on_event(e,e.available_at)
                if sc: sim.submit(sc)
        self.assertEqual(emitted[:4],['COMPRESSION','BREAK','ACCEPT','FIRST_RETEST'])
        self.assertEqual(len(sim.campaigns),1)
        self.assertEqual(sum(x['action']=='ENTER' for x in sim.effects),3)


if __name__=='__main__': unittest.main(verbosity=2)
