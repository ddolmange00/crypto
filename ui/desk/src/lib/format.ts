export function formatScaled(value: unknown, scale = 8, decimals = 4): string {
  if (typeof value !== 'string' || !/^-?\d+$/.test(value)) return '미확인'
  const sign = value.startsWith('-') ? '−' : ''
  const digits = value.replace(/^-/, '').padStart(scale + 1, '0')
  const integer = digits.slice(0, -scale).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const fraction = digits.slice(-scale).slice(0, decimals).replace(/0+$/, '')
  return `${sign}${integer}${fraction ? `.${fraction}` : ''}`
}
export function formatTime(value: unknown, zone = 'Asia/Seoul'): string {
  if (typeof value !== 'number' || !Number.isSafeInteger(value)) return '미확인'
  return new Intl.DateTimeFormat('ko-KR', { timeZone: zone, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(new Date(value / 1000))
}
export function formatField(name: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return '미확인'
  if (name.endsWith('_e8')) return formatScaled(value, 8, 8)
  if (name.endsWith('_e16')) return formatScaled(value, 16, 6)
  if (name.endsWith('_every_us')) return `${String(value)} μs`
  if (name.endsWith('_us')) return formatTime(value)
  if (typeof value === 'boolean') return value ? '예' : '아니오'
  return String(value)
}
export function chartPrice(value: unknown): number | undefined {
  if (typeof value !== 'string' || !/^-?\d+$/.test(value)) return undefined
  const number = Number(value) / 100_000_000
  return Number.isFinite(number) ? number : undefined
}
export function chartTime(value: unknown): number | undefined {
  if (typeof value !== 'number' || !Number.isSafeInteger(value)) return undefined
  return Math.floor(value / 1_000_000)
}
export function isProjectionStale(asOf: number, nowMilliseconds = Date.now(), budgetMilliseconds = 120_000): boolean {
  // Completed bar/decision cuts: plan §6-4 close + 2m. Socket heartbeat uses a separate 30s clock.
  return nowMilliseconds * 1000 - asOf > budgetMilliseconds * 1000
}
