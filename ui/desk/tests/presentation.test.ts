import test from 'node:test'
import assert from 'node:assert/strict'
import { runtimeHeartbeat, sourceIsStale, cutIsStale } from '../src/lib/freshness.ts'
import { readOverlays } from '../src/lib/overlays.ts'
import type { Snapshot } from '../src/lib/transport.ts'

test('socket, runtime heartbeat, completed cut and original book source use distinct clocks', () => {
  const snapshot = { axis: 'health', as_of: 1_000_000 } as Snapshot
  assert.equal(cutIsStale(snapshot, 32_000), false)
  assert.equal(runtimeHeartbeat([{ key: 'runtime', heartbeat_us: 1_000_000 }], 32_000), 'STALE')
  assert.equal(runtimeHeartbeat([{ key: 'runtime' }], 32_000), 'UNSUPPORTED')
  assert.equal(sourceIsStale({ key: 'book', kind: 'BOOK_BID', source_at_us: 1_000_000 }, 6_000), false)
  assert.equal(sourceIsStale({ key: 'book', kind: 'BOOK_BID', source_at_us: 1_000_000 }, 6_001), true)
  assert.equal(cutIsStale(snapshot, 121_001), true)
})
test('chart overlays preserve exact native prices, two different stops and source identity', () => {
  const stop = '123456789012345678901'
  const campaign = { key: 'old-pin', kind: 'SUMMARY', symbol: 'BTC', status: 'OPEN', realtime_stop_e8: stop, close_stop_e8: '999', package_version: '0.39.0' }
  const overlays = readOverlays('BTC', { map: [], cards: [], campaigns: [campaign, { key: 'closed', kind: 'SUMMARY', symbol: 'BTC', status: 'CLOSED:Stop', realtime_stop_e8: '1' }], derivs: [{ key: 'wall', symbol: 'BTC', kind: 'CALL_WALL', price_e8: '111' }] })
  assert.deepEqual(overlays.map(row => row.price), [stop, '999', '111'])
  assert.equal(overlays[0].source, campaign)
  assert.equal(overlays[0].source.package_version, '0.39.0')
  assert.equal(readOverlays('ETH', { map: [], cards: [], campaigns: [campaign], derivs: [] }).length, 0)
})
