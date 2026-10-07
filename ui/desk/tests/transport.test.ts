import test from 'node:test'
import assert from 'node:assert/strict'
import { applyDelta, assessCoherence, validateSnapshot, type Delta, type Snapshot, type AxisView } from '../src/lib/transport.ts'
import { AXES, type Axis } from '../src/lib/readmodel.generated.ts'
import { formatScaled, isProjectionStale } from '../src/lib/format.ts'

const snapshot: Snapshot = { axis: 'campaigns', schema: 'readmodel.campaigns.v1', gen: 8, as_of: 2_000_000,
  state: 'READY', reason_codes: [], policy_fingerprint: 'policy-a', ledger_ref: 'ledger:42',
  readmodel_path: 'campaigns/gen-8.arrow', rows: [{ key: 'a', qty_e8: '123456789012345678901' }, { key: 'b', package_version: '0.39.0' }] }
const delta: Delta = { ...snapshot, gen: 9, base_gen: 8, as_of: 3_000_000, ops: [
  { op: 'upsert', key: 'a', value: { key: 'a', qty_e8: '123456789012345678900', package_version: '0.39.0' } },
  { op: 'remove', key: 'b' }, { op: 'upsert', key: 'c', value: { key: 'c', package_version: '0.40.0' } },
] }

test('delta preserves economic integers, old pin provenance and removes only explicit keys', () => {
  const result = applyDelta(snapshot, delta)
  assert.equal(result?.rows[0].qty_e8, '123456789012345678900')
  assert.equal(result?.rows[0].package_version, '0.39.0')
  assert.equal(result?.rows[1].package_version, '0.40.0')
  assert.deepEqual(snapshot.rows.map(row => row.key), ['a', 'b'])
})
test('missing base, reversed generation and older as-of all require snapshot resync', () => {
  assert.equal(applyDelta(snapshot, { ...delta, base_gen: 7 }), undefined)
  assert.equal(applyDelta(snapshot, { ...delta, gen: 8 }), undefined)
  assert.equal(applyDelta(snapshot, { ...delta, as_of: 1_000_000 }), undefined)
  assert.equal(applyDelta(undefined, delta), undefined)
})
test('malformed replacement keys and unsupported schema cannot enter the visible state', () => {
  assert.equal(applyDelta(snapshot, { ...delta, ops: [{ op: 'upsert', key: 'a', value: { key: 'wrong' } }] }), undefined)
  assert.throws(() => validateSnapshot({ ...snapshot, schema: 'readmodel.campaigns.v2' }, 'campaigns'), /SCHEMA_UNSUPPORTED/)
  assert.throws(() => validateSnapshot({ ...snapshot, rows: [{ key: 'a' }, { key: 'a' }] }, 'campaigns'), /ROW_KEY_INVALID/)
})
test('display formatting never rounds a large exact scaled integer via floating point', () => {
  assert.equal(formatScaled('123456789012345678901', 8, 8), '1,234,567,890,123.45678901')
  assert.equal(formatScaled('-1', 16, 16), '−0.0000000000000001')
  assert.equal(formatScaled(null), '미확인')
  assert.equal(isProjectionStale(1_000_000, 121_000), false)
  assert.equal(isProjectionStale(1_000_000, 121_001), true)
})
test('identical timestamps with different ledger or policy cuts never claim a coherent full screen', () => {
  const views: Partial<Record<Axis, AxisView>> = Object.fromEntries(AXES.map(axis => [axis, { state: 'READY', reasons: [], snapshot: { ...snapshot, axis, schema: `readmodel.${axis}.v1` } }]))
  assert.equal(assessCoherence(views).state, 'COHERENT')
  views.capital = { ...views.capital!, snapshot: { ...views.capital!.snapshot!, ledger_ref: 'ledger:43' } }
  assert.deepEqual(assessCoherence(views), { state: 'MIXED', axes: ['capital'] })
  views.capital.snapshot!.ledger_ref = snapshot.ledger_ref
  views.capital.snapshot!.policy_fingerprint = 'other-policy'
  assert.equal(assessCoherence(views).state, 'MIXED')
  delete views.capability
  assert.equal(assessCoherence(views).state, 'INCOMPLETE')
})
