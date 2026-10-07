import type { AxisView, Row } from './transport.ts'

const unsigned = (value: unknown) => typeof value === 'string' && /^[0-9]+$/.test(value)
const positive = (value: unknown) => unsigned(value) && BigInt(value as string) > 0n
const digest = (value: unknown) => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value)
const time = (value: unknown) => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0

export function isActivationRecord(row: Row): boolean {
  return ['ACTIVATION_RECEIPT', 'ACTIVATION_RECEIPT_SCOPE', 'ACTIVATION_REQUEST_PACKAGE'].includes(String(row.kind))
}

/** Validate the supplied native causal witness; never replay registry or authority decisions. */
export function hasOriginalActivationCut(row: Row): boolean {
  return row.kind === 'ACTIVATION_RECEIPT' && typeof row.command_id === 'string' && row.command_id.length > 0
    && typeof row.nonce === 'string' && row.nonce.length > 0 && digest(row.request_hash)
    && unsigned(row.expected_generation) && unsigned(row.expected_kill_epoch)
    && unsigned(row.before_registry_generation) && unsigned(row.activation_generation) && digest(row.active_hash)
    && time(row.requested_at_us) && time(row.activation_applied_at_us) && time(row.confirmed_cut_us)
    && row.activation_applied_at_us === row.confirmed_cut_us
    && time(row.source_received_at_us) && time(row.source_available_at_us)
    && Number(row.requested_at_us) <= Number(row.source_available_at_us)
    && Number(row.source_received_at_us) <= Number(row.source_available_at_us)
    && Number(row.source_available_at_us) <= Number(row.confirmed_cut_us)
    && digest(row.source_event_id) && digest(row.source_payload_hash)
    && (row.source_ingest_seq == null || unsigned(row.source_ingest_seq))
    && positive(row.confirmed_chain_seq) && digest(row.confirmed_decision_hash)
    && positive(row.tape_first_seq) && positive(row.tape_last_seq)
    && BigInt(row.tape_last_seq as string) >= BigInt(row.tape_first_seq as string)
    && digest(row.tape_content_digest) && digest(row.tape_prefix_digest)
    && unsigned(row.cut_epoch_before) && unsigned(row.cut_epoch_after)
    && row.receipt_detail === 'ORIGINAL_P0_ACTIVATION_RESULT'
    && row.source_ref === 'ORIGINAL_PACKAGE_ACTIVATION_P0_AND_COMMITTED_R11_POSITION'
}

export function activationReceipt(row: Row, projectionCut?: number): Row {
  if (row.kind !== 'ACTIVATION_RECEIPT' || !['APPLIED', 'REFUSED'].includes(String(row.state))) return row
  if (!hasOriginalActivationCut(row) || row.activation_verdict !== row.state
    || projectionCut !== undefined && (!time(projectionCut) || Number(row.confirmed_cut_us) > projectionCut)) {
    return { ...row, state: 'MISSING', reason: 'ORIGINAL_COMPLETED_ACTIVATION_CUT_PROOF_INCOMPLETE' }
  }
  return row
}

export function activationReceiptView(view?: AxisView): AxisView | undefined {
  if (!view?.snapshot) return view
  const rows = view.snapshot.rows.map(row => activationReceipt(row, view.snapshot?.as_of))
  const receipts = new Map(rows.filter(row => row.kind === 'ACTIVATION_RECEIPT').map(row => [row.request_hash, row]))
  return { ...view, snapshot: { ...view.snapshot, rows: rows.map(row => {
    if (row.kind !== 'ACTIVATION_REQUEST_PACKAGE') return row
    const receipt = receipts.get(row.request_hash)
    return receipt ? { ...row, state: receipt.state }
      : { ...row, state: 'MISSING', reason: 'ORIGINAL_ACTIVATION_REQUEST_RECEIPT_UNAVAILABLE' }
  }) } }
}

export interface ActivationRelations { packages: Row[]; cards: Row[]; campaigns: Row[] }
const packageIdentity = (row: Row): string | undefined => {
  if (typeof row.package_id !== 'string' || !row.package_id || typeof row.package_version !== 'string' || !row.package_version
    || !digest(row.content_hash) || !digest(row.ir_hash)) return undefined
  return JSON.stringify([row.package_id, row.package_version, row.content_hash, row.ir_hash])
}

/** Equality of original immutable identity only; this is not proof of entry causation. */
export function activationRelations(health: Row[], selected: Row | undefined, cards: Row[], campaigns: Row[]): ActivationRelations {
  if (!selected || !isActivationRecord(selected) || !digest(selected.request_hash)) return { packages: [], cards: [], campaigns: [] }
  const packages = health.filter(row => row.kind === 'ACTIVATION_REQUEST_PACKAGE' && row.request_hash === selected.request_hash)
  const identities = new Set(packages.map(packageIdentity).filter(identity => identity !== undefined))
  const matches = (row: Row) => {
    const identity = packageIdentity(row)
    return (row.kind == null || row.kind === 'SUMMARY') && identity !== undefined && identities.has(identity)
  }
  return { packages, cards: cards.filter(matches), campaigns: campaigns.filter(matches) }
}
