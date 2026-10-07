import type { Row } from './transport.ts'

export const CONTEXT_LABELS: Record<string, string> = {
  MACRO_REGIME: '미장 · 거시 국면', MACRO_SURPRISE: '발표 서프라이즈', CROSS_VENUE: 'Coinbase premium',
  SENTIMENT: '크립토 공포·탐욕', STABLECOIN_LIQUIDITY: '스테이블코인 공급 맥락', COT: 'CFTC 포지셔닝',
  OI_AGGREGATE: '공통 OI · 정산 펀딩', TEXT_SELECTED: '실제 선택된 분류', DVOL: 'DVOL', GEX: 'Dealer gamma',
  CALL_WALL: 'Call wall', PUT_WALL: 'Put wall', LIQ_MAP: '마지막 청산 추정 스냅샷',
}
export const BRIEFING_KINDS = ['MACRO_REGIME', 'MACRO_SURPRISE', 'CROSS_VENUE', 'SENTIMENT', 'STABLECOIN_LIQUIDITY', 'COT', 'OI_AGGREGATE', 'TEXT_SELECTED']
export const FLOW_KINDS = ['DVOL', 'GEX', 'CALL_WALL', 'PUT_WALL', 'LIQ_MAP']

export function visibleSourceRows(rows: Row[], cut?: number): Row[] {
  if (!Number.isSafeInteger(cut)) return []
  return rows.filter(row => [row.available_at_us, row.assessed_at_us, row.source_at_us].every(stamp => stamp == null || typeof stamp === 'number' && Number.isSafeInteger(stamp) && stamp <= cut!))
}
export function selectedContextRows(rows: Row[], symbol: string, kinds: string[], cut?: number): Row[] {
  return visibleSourceRows(rows, cut).filter(row => row.scope === 'LAST_NATIVE_BOOK_ASSESSMENT' && row.symbol === symbol && kinds.includes(String(row.kind)))
}
export function latestDailyRows(rows: Row[], cut?: number): Row[] {
  const latest = new Map<string, Row>()
  for (const row of visibleSourceRows(rows, cut).filter(row => row.kind === 'MACRO_DAILY')) {
    const key = String(row.series)
    if (!latest.has(key) || Number(row.source_at_us) > Number(latest.get(key)!.source_at_us)) latest.set(key, row)
  }
  return [...latest.values()]
}
export function relatedTextQuotes(rows: Row[], record: Row): Row[] {
  const originalRow = record.kind === 'TEXT_SELECTED' ? record.source_ref : record.key
  if (record.kind === 'TEXT_SELECTED') {
    const cached = rows.filter(row => row.kind === 'TEXT_SELECTED_QUOTE' && row.source_ref === originalRow && row.symbol === record.symbol && row.assessed_at_us === record.assessed_at_us)
    if (cached.length) return cached
  }
  return rows.filter(row => row.kind === 'TEXT_QUOTE' && row.source_ref === originalRow)
}

export interface CalendarDay { stamp: number; label: string; date: string; events: Row[]; covered: boolean }
export function calendarDays(rows: Row[], cut?: number): CalendarDay[] {
  const visible = visibleSourceRows(rows, cut)
  const coverage = visible.find(row => row.kind === 'CALENDAR_COVERAGE')
  if (!coverage || typeof coverage.window_start_us !== 'number' || typeof coverage.window_end_us !== 'number') return []
  const day = 86_400_000_000
  if (!Number.isSafeInteger(coverage.window_start_us) || coverage.window_end_us - coverage.window_start_us !== 42 * day) return []
  const events = visible.filter(row => row.kind === 'CALENDAR_EVENT' && typeof row.release_at_us === 'number')
  const dateLabel = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit' })
  return Array.from({ length: 42 }, (_, index) => {
    const stamp = Number(coverage.window_start_us) + index * day
    const date = dateLabel.format(new Date(stamp / 1000))
    return { stamp, date, label: date.slice(8) === '01' || index === 0 ? `${date.slice(5, 7)}/${date.slice(8)}` : date.slice(8),
      events: events.filter(row => Number(row.release_at_us) >= stamp && Number(row.release_at_us) < stamp + day),
      covered: typeof coverage.coverage_start_us === 'number' && typeof coverage.coverage_end_us === 'number' && stamp >= coverage.coverage_start_us && stamp + day <= coverage.coverage_end_us }
  })
}
