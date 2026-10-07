import test from 'node:test'
import assert from 'node:assert/strict'
import { commandReceipt, commandReceiptView } from '../src/lib/operator-receipts.ts'
import type { Row } from '../src/lib/transport.ts'

function receipt(overrides: Partial<Row> = {}): Row {
  return { key: 'observed:operator:9', kind: 'OPERATOR_RECEIPT', inbox_seq: '9', nonce: 'original-nonce',
    command: 'KILL_ENTRIES', state: 'APPLIED', requested_at_us: 1_000_000, confirmed_cut_us: 60_000_000,
    source_received_at_us: 2_000_000, source_available_at_us: 2_000_000,
    source_event_id: 'a'.repeat(64), source_payload_hash: 'b'.repeat(64),
    confirmed_chain_seq: '18446744073709551615', confirmed_decision_hash: 'c'.repeat(64),
    tape_first_seq: '9007199254740993', tape_last_seq: '9007199254740999',
    tape_content_digest: 'd'.repeat(64), tape_prefix_digest: 'e'.repeat(64),
    cut_epoch_before: '9007199254740993', cut_epoch_after: '9007199254740995',
    cut_authority_before: 'FLATTEN', cut_authority_after: 'CLEAR', applied_inbox_seq: '10',
    receipt_detail: 'NO_OP', mode_changed: false,
    source_ref: 'ORIGINAL_R11_NATIVE_STEP_AND_COMMITTED_SESSION_POSITION', ...overrides }
}

test('no-op consumption preserves exact nonce/cut without inventing a per-command mode', () => {
  const row = receipt()
  assert.equal(commandReceipt(row), row)
  assert.equal(commandReceipt(row).applied_authority_mode, undefined)
  assert.equal(commandReceipt(row).cut_authority_after, 'CLEAR')
  assert.equal(commandReceipt(row).cut_epoch_before, '9007199254740993')
  assert.equal(commandReceipt(row).tape_first_seq, '9007199254740993')
})

test('latest cursor, heartbeat, or incomplete source alone cannot display applied', () => {
  for (const overrides of [{ confirmed_cut_us: null }, { tape_prefix_digest: null },
    { source_available_at_us: 61_000_000 }, { applied_inbox_seq: '8' },
    { receipt_detail: 'MODE_CHANGED', mode_changed: true }, { inbox_seq: null }]) {
    assert.equal(commandReceipt(receipt(overrides)).state, 'MISSING')
  }
  const queued = receipt({ state: 'QUEUED', confirmed_cut_us: null })
  assert.equal(commandReceipt(queued), queued)
  assert.equal(commandReceiptView(undefined), undefined)
})

test('original changed row, refused and stale cut witnesses remain distinct', () => {
  const changed = receipt({ receipt_detail: 'MODE_CHANGED', mode_changed: true,
    applied_authority_mode: 'FLATTEN', applied_kill_epoch: '9007199254740994' })
  assert.equal(commandReceipt(changed), changed)
  for (const state of ['REFUSED', 'STALE']) {
    const row = receipt({ state, applied_inbox_seq: null })
    assert.equal(commandReceipt(row), row)
    assert.equal(commandReceipt({ ...row, source_event_id: null }).state, 'MISSING')
  }
})
