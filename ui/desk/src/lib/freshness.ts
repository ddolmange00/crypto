import type { Axis } from './readmodel.generated'
import type { Row, Snapshot } from './transport'
import { isProjectionStale } from './format.ts'

export const FRESHNESS = { heartbeat: 30_000, quote: 10_000, book: 5_000, cut: 120_000, storage: 300_000 } as const
export function cutBudget(axis: Axis): number { return axis === 'replay' ? Infinity : FRESHNESS.cut }
export function runtimeHeartbeat(rows: Row[], now = Date.now()): 'READY' | 'STALE' | 'UNSUPPORTED' {
  const stamp = rows.find(row => row.key === 'runtime')?.heartbeat_us
  return typeof stamp !== 'number' ? 'UNSUPPORTED' : isProjectionStale(stamp, now, FRESHNESS.heartbeat) ? 'STALE' : 'READY'
}
export function sourceBudget(row: Row): number | undefined {
  if (row.kind === 'STORAGE' && typeof row.free_every_us === 'number' && row.free_every_us > 0) return row.free_every_us / 1000
  if (String(row.kind).startsWith('BOOK_')) return FRESHNESS.book
  if (row.kind === 'TRADE_PRINT') return FRESHNESS.quote
  if (row.price_basis === 'TRADE_PRINT') return FRESHNESS.quote
  if (row.kind === 'TRADE_MINUTE') return FRESHNESS.cut
  if (row.kind === 'STORAGE' || row.used_bytes != null) return FRESHNESS.storage
  if (row.kind === 'BAR' || row.last_close_us != null) return FRESHNESS.cut
  return undefined
}
export function sourceIsStale(row: Row, now = Date.now()): boolean {
  if (row.kind === 'STORAGE' && typeof row.zone_every_us === 'number' && typeof row.free_every_us === 'number') {
    return [[row.zone_as_of_us, row.zone_every_us], [row.free_observed_at_us, row.free_every_us]].some(([stamp, period]) =>
      typeof stamp === 'number' && typeof period === 'number' && period > 0 && isProjectionStale(stamp, now, period / 1000))
  }
  const budget = sourceBudget(row)
  const stamp = row.price_as_of_us ?? (row.kind === 'TRADE_MINUTE' ? row.available_at_us : row.source_at_us) ?? row.last_close_us ?? row.as_of_us ?? row.available_at_us
  return budget !== undefined && typeof stamp === 'number' && isProjectionStale(stamp, now, budget)
}
export function cutIsStale(snapshot: Snapshot, now = Date.now()): boolean {
  return isProjectionStale(snapshot.as_of, now, cutBudget(snapshot.axis))
}
