import { AXES, type Axis, type ReadmodelRows } from './readmodel.generated.ts'

export type Row = ReadmodelRows[Axis] & { [field: string]: string | number | boolean | null | undefined }
export interface Snapshot {
  axis: Axis; schema: string; gen: number; as_of: number; state: string; reason_codes: string[];
  policy_fingerprint: string; ledger_ref: string; readmodel_path: string; rows: Row[];
  page?: number; size?: number; total?: number;
}
export interface Delta {
  axis: Axis; schema: string; gen: number; base_gen: number; as_of: number; state: string;
  reason_codes: string[]; policy_fingerprint: string; ledger_ref: string; readmodel_path: string;
  ops: ({ op: 'upsert'; key: string; value: Row } | { op: 'remove'; key: string })[];
}
export type AxisView = { state: 'LOADING' | 'READY' | 'EMPTY' | 'STALE' | 'UNSUPPORTED' | 'ERROR';
  snapshot?: Snapshot; reasons: string[] }

export function validateSnapshot(input: unknown, expected: Axis): Snapshot {
  if (!input || typeof input !== 'object') throw new Error('SNAPSHOT_INVALID')
  const snapshot = input as Snapshot
  if (snapshot.axis !== expected || snapshot.schema !== `readmodel.${expected}.v1`) throw new Error('SCHEMA_UNSUPPORTED')
  if (!Number.isSafeInteger(snapshot.gen) || snapshot.gen < 0 || !Number.isSafeInteger(snapshot.as_of) || snapshot.as_of < 0
    || !Array.isArray(snapshot.rows) || !Array.isArray(snapshot.reason_codes)) throw new Error('SNAPSHOT_INVALID')
  const keys = new Set<string>()
  for (const row of snapshot.rows) {
    if (!row || typeof row.key !== 'string' || !row.key || keys.has(row.key)) throw new Error('ROW_KEY_INVALID')
    keys.add(row.key)
  }
  return snapshot
}

export function applyDelta(current: Snapshot | undefined, delta: Delta): Snapshot | undefined {
  if (!current || delta.axis !== current.axis || delta.base_gen !== current.gen || delta.schema !== current.schema
    || !Number.isSafeInteger(delta.gen) || delta.gen <= current.gen || delta.as_of < current.as_of || !Array.isArray(delta.ops)) return undefined
  const rows = new Map(current.rows.map(row => [row.key, row]))
  for (const operation of delta.ops) {
    if (typeof operation.key !== 'string' || !operation.key) return undefined
    if (operation.op === 'remove') rows.delete(operation.key)
    else if (operation.op === 'upsert' && operation.value?.key === operation.key) rows.set(operation.key, operation.value)
    else return undefined
  }
  return { ...current, ...delta, rows: [...rows.values()] }
}

export function assessCoherence(views: Partial<Record<Axis, AxisView>>): { state: 'COHERENT' | 'INCOMPLETE' | 'MIXED'; axes: Axis[] } {
  const missing = AXES.filter(axis => !views[axis]?.snapshot || views[axis]?.state === 'ERROR' || views[axis]?.state === 'LOADING')
  if (missing.length) return { state: 'INCOMPLETE', axes: missing }
  const reference = views.health?.snapshot
  const mixed = AXES.filter(axis => {
    const snapshot = views[axis]?.snapshot
    return !reference || !snapshot || snapshot.as_of !== reference.as_of || snapshot.ledger_ref !== reference.ledger_ref || snapshot.policy_fingerprint !== reference.policy_fingerprint
  })
  return { state: mixed.length ? 'MIXED' : 'COHERENT', axes: mixed }
}
