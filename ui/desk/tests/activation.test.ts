import test from 'node:test'
import assert from 'node:assert/strict'
import { activationReceipt, activationReceiptView, activationRelations } from '../src/lib/activation-receipts.ts'
import { commandReceipt } from '../src/lib/operator-receipts.ts'
import type { Row, AxisView } from '../src/lib/transport.ts'

function receipt(overrides: Partial<Row> = {}): Row {
  return { key: 'original-activation', kind: 'ACTIVATION_RECEIPT', command_id: 'original-command', nonce: 'original-nonce',
    request_hash: 'a'.repeat(64), expected_generation: '9007199254740993', expected_kill_epoch: '7',
    before_registry_generation: '9007199254740993', activation_generation: '9007199254740994', active_hash: 'b'.repeat(64),
    state: 'APPLIED', activation_verdict: 'APPLIED', requested_at_us: 1_000_000, activation_applied_at_us: 60_000_000,
    confirmed_cut_us: 60_000_000, source_received_at_us: 2_000_000, source_available_at_us: 2_000_000,
    source_event_id: 'c'.repeat(64), source_payload_hash: 'd'.repeat(64), source_ingest_seq: '18446744073709551615',
    confirmed_chain_seq: '18446744073709551615', confirmed_decision_hash: 'e'.repeat(64),
    tape_first_seq: '9007199254740993', tape_last_seq: '9007199254740999',
    tape_content_digest: 'f'.repeat(64), tape_prefix_digest: '0'.repeat(64), cut_epoch_before: '6', cut_epoch_after: '8',
    receipt_detail: 'ORIGINAL_P0_ACTIVATION_RESULT', source_ref: 'ORIGINAL_PACKAGE_ACTIVATION_P0_AND_COMMITTED_R11_POSITION', ...overrides }
}
function view(rows: Row[], asOf = 60_000_000): AxisView {
  return { state: 'READY', reasons: [], snapshot: { axis: 'health', schema: 'readmodel.health.v1', gen: 1, as_of: asOf,
    state: 'READY', reason_codes: [], policy_fingerprint: 'original', ledger_ref: 'original', readmodel_path: 'health/gen-1.arrow', rows } }
}
const originalPackage: Row = { key: 'request-package', kind: 'ACTIVATION_REQUEST_PACKAGE', request_hash: 'a'.repeat(64),
  package_id: 'REFERENCE_A', package_version: '0.46.0', content_hash: '1'.repeat(64), ir_hash: '2'.repeat(64), state: 'APPLIED' }

test('actual activation applied/refused proof preserves original result and exact integer strings', () => {
  const applied = receipt()
  assert.equal(activationReceipt(applied, 60_000_000), applied)
  assert.equal(applied.expected_generation, '9007199254740993')
  assert.equal(applied.source_ingest_seq, '18446744073709551615')
  // Another original command may change epoch in the same cut; UI never evaluates that gate.
  assert.equal(activationReceipt(receipt({ before_registry_generation: '0', source_ingest_seq: null })).state, 'APPLIED')
  const refused = receipt({ state: 'REFUSED', activation_verdict: 'REFUSED', reason: 'original registry generation conflict', activation_generation: '0' })
  assert.equal(activationReceipt(refused), refused)
})

test('queued/staged and journal-only historical result never become applied', () => {
  for (const state of ['QUEUED', 'STAGED']) {
    const row = receipt({ state, confirmed_cut_us: null })
    assert.equal(activationReceipt(row), row)
  }
  const journal = receipt({ state: 'MISSING', confirmed_cut_us: null, tape_content_digest: null,
    receipt_detail: 'DUPLICATE_NATIVE_JOURNAL_RECEIPT;ORIGINAL_APPLICATION_CUT_PROOF_MISSING', source_ref: 'ORIGINAL_NATIVE_REGISTRY_JOURNAL' })
  assert.equal(activationReceipt(journal), journal)
  assert.equal(journal.activation_applied_at_us, 60_000_000)
  const kill = { key: 'kill', kind: 'OPERATOR_RECEIPT', state: 'QUEUED', command: 'KILL_ENTRIES' }
  assert.equal(activationReceipt(kill), kill)
  assert.equal(commandReceipt(kill), kill)
})

test('incomplete, conflicting or future original cut proof becomes Missing without relabeling source verdict', () => {
  for (const fields of [{ confirmed_cut_us: null }, { tape_prefix_digest: null }, { source_event_id: null },
    { activation_applied_at_us: 61_000_000 }, { source_available_at_us: 61_000_000 }, { requested_at_us: 3_000_000 },
    { receipt_detail: 'STAGED' }, { source_ref: 'LATEST_HEARTBEAT' }, { activation_verdict: 'REFUSED' }]) {
    const row = receipt(fields)
    const result = activationReceipt(row)
    assert.equal(result.state, 'MISSING')
    assert.equal(result.activation_verdict, row.activation_verdict)
    assert.equal(row.state, 'APPLIED')
  }
  assert.equal(activationReceipt(receipt(), 59_000_000).state, 'MISSING')
  const guarded = activationReceiptView(view([receipt({ tape_prefix_digest: null }), originalPackage]))
  assert.equal(guarded?.snapshot?.rows[1].state, 'MISSING')
  assert.equal(originalPackage.state, 'APPLIED')
  assert.equal(activationReceiptView(undefined), undefined)
})

test('request package and current card/immutable pin relations require exact original identity', () => {
  const card: Row = { ...originalPackage, key: 'card', kind: 'SUMMARY', card_id: '100', symbol: 'BTC' }
  const oldPin: Row = { ...card, key: 'campaign', campaign_id: '200', registry_generation: 1 }
  const wrongVersion = { ...oldPin, key: 'wrong-version', package_version: '0.45.0' }
  const wrongHash = { ...oldPin, key: 'wrong-hash', content_hash: '3'.repeat(64) }
  const sameNonceOtherRequest = { ...originalPackage, key: 'other-request', request_hash: '9'.repeat(64) }
  const related = activationRelations([originalPackage, sameNonceOtherRequest], receipt(), [card], [oldPin, wrongVersion, wrongHash])
  assert.deepEqual(related.packages, [originalPackage])
  assert.deepEqual(related.cards, [card])
  assert.deepEqual(related.campaigns, [oldPin])
  assert.equal(related.campaigns[0].registry_generation, 1, 'retain actual old pin generation; do not retarget to activation generation')
  assert.deepEqual(activationRelations([originalPackage], undefined, [card], [oldPin]), { packages: [], cards: [], campaigns: [] })
})
