/// <reference lib="webworker" />
import { AXES, type Axis } from './lib/readmodel.generated'
import { applyDelta, validateSnapshot, type AxisView, type Delta, type Snapshot } from './lib/transport'
import { cutIsStale } from './lib/freshness'

const views = new Map<Axis, AxisView>()
const loading = new Set<Axis>()
const dirty = new Set<Axis>()
let socket: WebSocket | undefined
let reconnect: ReturnType<typeof setTimeout> | undefined
let heartbeat: ReturnType<typeof setTimeout> | undefined
let closed = false
let selected: Axis[] = [...AXES]

function publish(axis: Axis, view: AxisView) {
  views.set(axis, view)
  postMessage({ type: 'axis', axis, view })
}
function viewOf(snapshot: Snapshot): AxisView {
  const state = ['READY', 'EMPTY', 'STALE', 'UNSUPPORTED'].includes(snapshot.state) ? snapshot.state as AxisView['state'] : 'UNSUPPORTED'
  if ((state === 'READY' || state === 'EMPTY') && cutIsStale(snapshot)) return { state: 'STALE', snapshot, reasons: [...snapshot.reason_codes, 'COMPLETED_CUT_AGE_EXCEEDED'] }
  return { state, snapshot, reasons: snapshot.reason_codes }
}
const freshnessTimer = setInterval(() => {
  for (const [axis, view] of views) {
    if ((view.state === 'READY' || view.state === 'EMPTY') && view.snapshot && cutIsStale(view.snapshot)) publish(axis, viewOf(view.snapshot))
  }
}, 1000)
async function loadAxis(axis: Axis) {
  if (loading.has(axis)) { dirty.add(axis); return }
  loading.add(axis)
  const previous = views.get(axis)?.snapshot
  if (!previous) publish(axis, { state: 'LOADING', reasons: [] })
  try {
    const first = await fetchPage(axis, 0)
    const rows = [...first.rows]
    if (!Number.isSafeInteger(first.total) || (first.total ?? 0) > 50_000) throw new Error('ROW_BUDGET_EXCEEDED')
    for (let page = 1; rows.length < (first.total ?? rows.length); page++) {
      const next = await fetchPage(axis, page)
      if (next.gen !== first.gen || next.as_of !== first.as_of) throw new Error('SNAPSHOT_GENERATION_CHANGED')
      if (!next.rows.length) throw new Error('SNAPSHOT_PAGE_MISSING')
      rows.push(...next.rows)
    }
    const snapshot = validateSnapshot({ ...first, rows }, axis)
    const current = views.get(axis)?.snapshot
    if (current && current.gen > snapshot.gen) throw new Error('GENERATION_REGRESSION')
    publish(axis, viewOf(snapshot))
  } catch (error) {
    const reason = error instanceof Error ? error.message : 'SNAPSHOT_FAILED'
    publish(axis, { state: reason === 'SCHEMA_UNSUPPORTED' ? 'UNSUPPORTED' : 'ERROR', snapshot: previous, reasons: [reason] })
  } finally {
    loading.delete(axis)
    if (dirty.delete(axis) && !closed) void loadAxis(axis)
  }
}
async function fetchPage(axis: Axis, page: number): Promise<Snapshot> {
  const response = await fetch(`/api/v1/rm/${axis}?page=${page}&size=200`, { cache: 'no-store', signal: AbortSignal.timeout(8000) })
  const document: unknown = await response.json()
  if (!response.ok) {
    const reason = (document as { reason_codes?: string[] }).reason_codes?.[0] ?? 'SURFACE_UNAVAILABLE'
    throw new Error(reason)
  }
  return validateSnapshot(document, axis)
}
function connect() {
  if (closed) return
  postMessage({ type: 'connection', state: 'CONNECTING' })
  const url = new URL('/api/v1/ws', self.location.href)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  socket = new WebSocket(url)
  socket.onopen = () => {
    postMessage({ type: 'connection', state: 'CONNECTED' })
    subscribe()
    for (const axis of selected) void loadAxis(axis)
    armHeartbeat()
  }
  socket.onmessage = event => {
    armHeartbeat()
    try {
      const message = JSON.parse(event.data)
      if (message.type === 'heartbeat') return
      const axis = message.axis as Axis
      if (!selected.includes(axis)) return
      if (message.type === 'unavailable') { publish(axis, { state: 'ERROR', snapshot: views.get(axis)?.snapshot, reasons: message.reason_codes ?? ['PROJECTION_UNAVAILABLE'] }); return }
      if (message.replace) { void loadAxis(axis); return }
      const merged = applyDelta(views.get(axis)?.snapshot, message as Delta)
      if (!merged) { void loadAxis(axis); return }
      publish(axis, viewOf(merged))
    } catch { postMessage({ type: 'connection', state: 'MESSAGE_INVALID' }); socket?.close() }
  }
  socket.onerror = () => socket?.close()
  socket.onclose = () => {
    clearTimeout(heartbeat)
    postMessage({ type: 'connection', state: 'DISCONNECTED' })
    for (const axis of selected) {
      const view = views.get(axis)
      if (view?.snapshot) publish(axis, { ...view, state: 'STALE', reasons: ['SURFACE_DISCONNECTED'] })
    }
    if (!closed) reconnect = setTimeout(connect, 2000)
  }
}
function armHeartbeat() { clearTimeout(heartbeat); heartbeat = setTimeout(() => socket?.close(), 30_000) }
function subscribe() {
  if (socket?.readyState !== WebSocket.OPEN) return
  socket.send(JSON.stringify({ sub: selected, generations: Object.fromEntries([...views].filter(([, view]) => view.snapshot).map(([axis, view]) => [axis, view.snapshot?.gen])) }))
}
self.onmessage = event => {
  if (event.data.type === 'start') { connect(); for (const axis of selected) void loadAxis(axis) }
  if (event.data.type === 'refresh') for (const axis of selected) void loadAxis(axis)
  if (event.data.type === 'subscribe') { selected = event.data.axes.filter((axis: Axis) => AXES.includes(axis)); subscribe() }
  if (event.data.type === 'close') { closed = true; clearInterval(freshnessTimer); clearTimeout(reconnect); clearTimeout(heartbeat); socket?.close() }
}
