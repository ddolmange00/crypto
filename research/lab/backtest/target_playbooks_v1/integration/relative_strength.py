"""C seed: synchronized 15m BTC/asset, beta estimated strictly before current bar."""
from collections import Counter, deque
from dataclasses import dataclass
from math import log, sqrt
from ..models import Event, Fact


@dataclass(frozen=True)
class RSConfig:
    estimation_returns: int = 64
    setup_window: int = 16
    pullback_fraction: float = .01
    min_residual_z: float = 1.0
    ttl_seconds: int = 3600
    epsilon_bps: float = 5.0
    stop_buffer_fraction: float = .002

    def __post_init__(self):
        if self.estimation_returns < 3 or not 2 <= self.setup_window <= self.estimation_returns:
            raise ValueError('INVALID_RS_WINDOWS')
        if not 0 < self.pullback_fraction < 1 or self.ttl_seconds < 1:
            raise ValueError('INVALID_RS_CONFIG')


class RelativeStrength:
    def __init__(self,symbol,cfg=RSConfig()):
        if symbol == 'BTCUSDT': raise ValueError('BENCHMARK_CANNOT_BE_OWN_ASSET')
        self.symbol, self.cfg = symbol,cfg
        self.history = deque(maxlen=cfg.estimation_returns+1)
        self.track = None
        self.counts = Counter()

    def reset(self):
        self.history.clear()
        self.track = None
        self.counts['reset'] += 1

    def beta_residual(self,asset,market):
        pairs = list(self.history)
        x = [log(b[1].c/a[1].c) for a,b in zip(pairs,pairs[1:])]
        y = [log(b[0].c/a[0].c) for a,b in zip(pairs,pairs[1:])]
        mx,my = sum(x)/len(x),sum(y)/len(y)
        xx = sum((v-mx)**2 for v in x)
        if xx <= 1e-18: return None
        beta = sum((a-mx)*(b-my) for a,b in zip(x,y))/xx
        residual = [b-my-beta*(a-mx) for a,b in zip(x,y)]
        sd = sqrt(sum(v*v for v in residual)/(len(residual)-2))
        if sd <= 1e-12: return None
        current = log(asset.c/pairs[-1][0].c)-my-beta*(log(market.c/pairs[-1][1].c)-mx)
        return beta,current/sd,pairs[-1][0].close_at

    def on_pair(self,asset,market):
        if asset is None or market is None:
            self.reset()
            return []
        if (asset.symbol != self.symbol or market.symbol != 'BTCUSDT'
                or asset.open_at != market.open_at or asset.close_at != market.close_at
                or asset.close_at-asset.open_at != 900
                or asset.source.split('|')[0] != market.source.split('|')[0]):
            raise ValueError('RS_REQUIRES_SYNCHRONIZED_SAME_VENUE_15M')
        if self.history and asset.open_at != self.history[-1][0].close_at:
            if asset.open_at < self.history[-1][0].close_at:
                raise ValueError('RS_DUPLICATE_OR_OUT_OF_ORDER')
            self.reset()
        out = self.evaluate(asset,market) if len(self.history) == self.history.maxlen else []
        self.history.append((asset,market))
        return out

    def evaluate(self,a,m):
        estimate = self.beta_residual(a,m)
        if estimate is None:
            self.counts['unmeasured_variance'] += 1
            return []
        beta,z,estimated_through = estimate
        past = list(self.history)[-self.cfg.setup_window:]
        now = max(a.available_at,m.available_at)
        if self.track and (now-self.track['born'] > self.cfg.ttl_seconds or a.c <= self.track['stop']):
            self.track = None
            self.counts['expired_or_invalid'] += 1
        if self.track is None:
            drawdown = m.c/max(x[1].h for x in past)-1
            if drawdown > -self.cfg.pullback_fraction: return []
            self.track = {'born':now, 'cursor':0, 'anchor':max(x[0].h for x in past),
                          'stop':min(x[0].l for x in past)*(1-self.cfg.stop_buffer_fraction),
                          'market_recovery':m.h, 'hold_fact':None}
        t = self.track
        eps = a.c*self.cfg.epsilon_bps/10000
        cursor = t['cursor']
        ok = (True if cursor == 0 else z >= self.cfg.min_residual_z if cursor == 1
              else m.c > t['market_recovery'] if cursor == 2 else a.c > t['anchor']+eps)
        if not ok: return []
        oid = f'{self.symbol}:C:RS:{t["born"]}'
        kind = ('MARKET_PULLBACK','RS_HOLD','MARKET_RECOVERY','OWN_BREAK')[cursor]
        expiry = t['born']+self.cfg.ttl_seconds
        if cursor == 1:
            t['hold_fact'] = Fact(z,'zscore',a.close_at,now,expiry,'paired-15m-residual','rs-seed-v1')
        facts = {'beta_pit':Fact(float(estimated_through < a.close_at),'boolean',a.close_at,now,expiry,'prior-only-beta','rs-seed-v1'),
                 'beta':Fact(beta,'ratio',a.close_at,now,expiry,'prior-only-beta','rs-seed-v1'),
                 'market_recovered':Fact(float(cursor >= 2),'boolean',a.close_at,now,expiry,'BTC-price','rs-seed-v1')}
        if t['hold_fact']: facts['residual_z'] = t['hold_fact']
        event = Event(oid+':'+kind,oid,self.symbol,1,kind,a.close_at,now,t['anchor'],t['stop'],
                      playbook='RS',facts=facts,level_id=oid+':level',entry_price=a.c)
        t['cursor'] += 1
        if t['cursor'] == 4: self.track = None
        self.counts['events'] += 1
        return [event]
