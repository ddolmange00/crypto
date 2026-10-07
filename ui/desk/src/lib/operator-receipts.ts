import type { AxisView, Row } from './transport.ts'

const unsigned = (value: unknown) => typeof value === 'string' && /^[0-9]+$/.test(value)
const positive = (value: unknown) => unsigned(value) && BigInt(value as string) > 0n
const digest = (value: unknown) => typeof value === 'string' && /^[0-9a-f]{64}$/i.test(value)
const time = (value: unknown) => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0

/** Presentation validates the supplied causal witness; it never reduces authority commands. */
export function hasOriginalCommandCut(row: Row): boolean {
  return row.kind === 'OPERATOR_RECEIPT' && positive(row.inbox_seq)
    && typeof row.nonce === 'string' && row.nonce.length > 0
    && time(row.requested_at_us) && time(row.confirmed_cut_us)
    && time(row.source_received_at_us) && time(row.source_available_at_us)
    && Number(row.source_available_at_us) <= Number(row.confirmed_cut_us)
    && digest(row.source_event_id) && digest(row.source_payload_hash)
    && positive(row.confirmed_chain_seq) && digest(row.confirmed_decision_hash)
    && positive(row.tape_first_seq) && positive(row.tape_last_seq)
    && BigInt(row.tape_last_seq as string) >= BigInt(row.tape_first_seq as string)
    && digest(row.tape_content_digest) && digest(row.tape_prefix_digest)
    && unsigned(row.cut_epoch_before) && unsigned(row.cut_epoch_after)
    && typeof row.cut_authority_before === 'string' && typeof row.cut_authority_after === 'string'
    && row.source_ref === 'ORIGINAL_R11_NATIVE_STEP_AND_COMMITTED_SESSION_POSITION'
}

export function commandReceipt(row: Row): Row {
  if (row.kind !== 'OPERATOR_RECEIPT' || !['APPLIED', 'REFUSED', 'STALE'].includes(String(row.state))) return row
  if (!hasOriginalCommandCut(row)) return { ...row, state: 'MISSING', reason: 'ORIGINAL_COMPLETED_COMMAND_CUT_PROOF_INCOMPLETE' }
  const applied = row.state !== 'APPLIED' || (
    positive(row.applied_inbox_seq) && BigInt(row.applied_inbox_seq as string) >= BigInt(row.inbox_seq as string)
    && (row.receipt_detail === 'NO_OP' && row.mode_changed === false
      || row.receipt_detail === 'MODE_CHANGED' && row.mode_changed === true
        && typeof row.applied_authority_mode === 'string' && unsigned(row.applied_kill_epoch))
  )
  return applied ? row : { ...row, state: 'MISSING', reason: 'ORIGINAL_COMPLETED_COMMAND_CUT_PROOF_INCOMPLETE' }
}

export function commandReceiptView(view?: AxisView): AxisView | undefined {
  if (!view?.snapshot) return view
  return { ...view, snapshot: { ...view.snapshot, rows: view.snapshot.rows.map(commandReceipt) } }
}
