import type { Row } from './transport'

export type OverlayGroup = 'map' | 'scenario' | 'protection' | 'options'
export type PriceOverlay = { key: string; label: string; price: string; group: OverlayGroup; source: Row }
export function readOverlays(symbol: string, sources: { map: Row[]; cards: Row[]; campaigns: Row[]; derivs: Row[] }): PriceOverlay[] {
  const output: PriceOverlay[] = []
  function add(row: Row, field: string, label: string, group: OverlayGroup) {
    const price = row[field]
    if (typeof price === 'string' && /^-?\d+$/.test(price)) output.push({ key: `${row.key}:${field}`, label, price, group, source: row })
  }
  const relevant = (rows: Row[]) => rows.filter(row => row.symbol === symbol).slice(0, 40)
  for (const row of relevant(sources.map)) {
    add(row, 'lo_e8', `${row.tf ?? ''} 지도 하단`, 'map'); add(row, 'hi_e8', `${row.tf ?? ''} 지도 상단`, 'map')
  }
  for (const row of relevant(sources.cards).filter(row => row.kind === 'SUMMARY' || row.kind == null)) {
    for (const [field, label] of [['entry_e8', '진입 기준'], ['order_limit_e8', '주문 한계'], ['thesis_e8', '논지'], ['emergency_e8', '비상선'], ['t1_e8', 'T1'], ['t2_e8', 'T2']]) add(row, field, `${row.variant ?? ''} ${label}`, 'scenario')
  }
  for (const row of relevant(sources.campaigns).filter(row => row.kind === 'SUMMARY' || row.kind == null)) {
    if (String(row.status).startsWith('CLOSED')) continue
    for (const [field, label] of [['average_e8', '평균 진입'], ['realtime_stop_e8', 'E_rt'], ['close_stop_e8', 'S_close'], ['target_lo_e8', '목표 하단'], ['target_hi_e8', '목표 상단']]) add(row, field, `캠페인 ${label}`, 'protection')
  }
  for (const row of relevant(sources.derivs).filter(row => row.kind === 'CALL_WALL' || row.kind === 'PUT_WALL')) add(row, 'price_e8', String(row.kind), 'options')
  return output
}
