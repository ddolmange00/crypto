// Shared driver for owned QA browsers. This module starts no browser or surface.
import { createConnection, createServer } from 'node:net'
import { lstat, open, realpath, writeFile } from 'node:fs/promises'
import path from 'node:path'

export const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds))

function buildProtocolError(failure, method, sessionId) {
  const error = new Error(JSON.stringify({ ...failure, method, sessionId: sessionId ?? null }))
  error.cdp = { ...failure, method, sessionId: sessionId ?? null }
  return error
}

export async function assertVacant(port, owner = 'fixture') {
  await new Promise((resolve, reject) => {
    const socket = createConnection({ host: '127.0.0.1', port })
    let settled = false
    const finish = error => { if (settled) return; settled = true; socket.destroy(); error ? reject(error) : resolve() }
    socket.once('connect', () => finish(new Error(`${owner} port ${port} is already occupied; no processes started`)))
    socket.once('error', error => finish(error.code === 'ECONNREFUSED' ? undefined : error))
    socket.setTimeout(1000, () => finish(new Error(`${owner} port ${port} vacancy unconfirmed; no processes started`)))
  })
}

export async function readVacantPort() {
  const server = createServer()
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve) })
  const port = server.address().port
  await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
  return port
}

// GET only, no redirect or external host; limits belong to this diagnostic, not the runtime.
export async function readJson(url, { maxBytes = 8 * 1024 * 1024, timeoutMs = 8000 } = {}) {
  const address = new URL(url)
  if (address.protocol !== 'http:' || address.hostname !== '127.0.0.1' || address.username || address.password) throw new Error('QA_GET_OWNER_REFUSED')
  const began = performance.now()
  const response = await fetch(address, { method: 'GET', redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(timeoutMs) })
  const chunks = []
  let bytes = 0
  try {
    for await (const chunk of response.body) {
      bytes += chunk.byteLength
      if (bytes > maxBytes) throw new Error('QA_GET_BYTE_BUDGET_EXCEEDED')
      chunks.push(chunk)
    }
  } catch (error) { await response.body?.cancel().catch(() => {}); throw error }
  if (!response.headers.get('content-type')?.includes('json')) throw new Error('QA_GET_JSON_REQUIRED')
  const document = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  return { document, status: response.status, headers: Object.fromEntries(response.headers), bytes, milliseconds: performance.now() - began }
}

export async function connectPage(port, { isAlive = () => true, owner = 'fixture', maxEvents = 20000, expectedBrowserEndpoint } = {}) {
  let targets
  let address
  if (expectedBrowserEndpoint) {
    address = new URL(expectedBrowserEndpoint)
    if (address.protocol !== 'ws:' || address.hostname !== '127.0.0.1' || Number(address.port) !== port
      || address.username || address.password || address.search || address.hash
      || !/^\/devtools\/browser\/[0-9a-f-]{36}$/.test(address.pathname)) throw new Error('QA_BROWSER_ENDPOINT_OWNER_REFUSED')
  }
  for (let attempt = 0; attempt < 40; attempt++) {
    if (!isAlive()) throw new Error(`owned ${owner} process exited before CDP verification`)
    try {
      if (expectedBrowserEndpoint) {
        const version = (await readJson(`http://127.0.0.1:${port}/json/version`, { maxBytes: 1024 * 1024, timeoutMs: 2000 })).document
        if (version.webSocketDebuggerUrl !== expectedBrowserEndpoint) throw new Error('QA_BROWSER_ENDPOINT_IDENTITY_MISMATCH')
        targets = true
        break
      }
      targets = (await readJson(`http://127.0.0.1:${port}/json/list`, { maxBytes: 1024 * 1024, timeoutMs: 2000 })).document
      if (targets.some(target => target.type === 'page')) break
    } catch (error) { if (error.message === 'QA_BROWSER_ENDPOINT_IDENTITY_MISMATCH') throw error }
    await wait(250)
  }
  if (expectedBrowserEndpoint) {
    if (!targets) throw new Error(`${owner} browser CDP unavailable`)
  } else {
    const target = targets?.find(item => item.type === 'page')
    if (!target) throw new Error(`${owner} browser CDP unavailable`)
    address = new URL(target.webSocketDebuggerUrl)
  }
  if (address.protocol !== 'ws:' || address.hostname !== '127.0.0.1' || Number(address.port) !== port) throw new Error('QA_CDP_OWNER_REFUSED')
  const ws = new WebSocket(address)
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => { ws.close(); reject(new Error('QA_CDP_OPEN_TIMEOUT')) }, 8000)
    ws.onopen = () => { clearTimeout(timer); resolve() }
    ws.onerror = () => { clearTimeout(timer); reject(new Error('QA_CDP_OPEN_FAILED')) }
  })
  let identifier = 0
  let eventCount = 0
  let failure
  const pending = new Map()
  const listeners = new Map()
  const errors = []
  const requests = []
  let pageSessionId
  let pageTargetInfo
  const fail = error => {
    failure ??= error
    for (const operation of pending.values()) { clearTimeout(operation.timer); operation.reject(failure) }
    pending.clear()
  }
  ws.onmessage = ({ data }) => {
    try {
      const message = JSON.parse(data)
      if (message.id) {
        const operation = pending.get(message.id)
        pending.delete(message.id)
        clearTimeout(operation?.timer)
        if (message.error) operation?.reject(buildProtocolError(message.error, operation.method, operation.sessionId))
        else operation?.resolve(message.result)
      } else {
        if (++eventCount > maxEvents) { fail(new Error('QA_CDP_EVENT_BUDGET_EXCEEDED')); return }
        if (message.method === 'Runtime.exceptionThrown') errors.push(message.params.exceptionDetails)
        else if (message.method === 'Network.requestWillBeSent') requests.push({ method: message.params.request.method, url: message.params.request.url })
        for (const listener of listeners.get(message.method) ?? []) {
          try { Promise.resolve(listener(message.params, message.sessionId)).catch(fail) } catch (error) { fail(error) }
        }
      }
    } catch (error) { fail(error) }
  }
  ws.onerror = () => fail(new Error('QA_CDP_CONNECTION_ERROR'))
  ws.onclose = () => fail(new Error('QA_CDP_CONNECTION_CLOSED'))
  const call = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    if (failure) { reject(failure); return }
    if (ws.readyState !== WebSocket.OPEN) { reject(new Error('QA_CDP_NOT_OPEN')); return }
    const id = ++identifier
    const routedSession = sessionId ?? (method.startsWith('Browser.') || ['Target.getTargets', 'Target.attachToTarget', 'Target.detachFromTarget'].includes(method) ? undefined : pageSessionId)
    const timer = setTimeout(() => { pending.delete(id); reject(buildProtocolError({ message: 'QA_CDP_TIMEOUT' }, method, routedSession)) }, 10000)
    pending.set(id, { resolve, reject, timer, method, sessionId: routedSession })
    try { ws.send(JSON.stringify({ id, method, params, ...(routedSession ? { sessionId: routedSession } : {}) })) } catch (error) { pending.delete(id); clearTimeout(timer); reject(error) }
  })
  const evaluate = async (expression, sessionId) => {
    const result = await call('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }, sessionId)
    if (result.exceptionDetails) throw buildProtocolError({ message: 'QA_RUNTIME_EVALUATION_FAILED',
      exceptionDetails: result.exceptionDetails }, 'Runtime.evaluate', sessionId ?? pageSessionId)
    return result.result.value
  }
  const on = (method, listener) => {
    const set = listeners.get(method) ?? new Set()
    set.add(listener)
    listeners.set(method, set)
    return () => set.delete(listener)
  }
  const requestBrowserClose = () => {
    // The same Browser.close used by the fixture finally remains available after a QA failure.
    if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ id: ++identifier, method: 'Browser.close' }))
  }
  if (expectedBrowserEndpoint) {
    try {
      const { targetInfos } = await call('Target.getTargets')
      const page = targetInfos.find(target => target.type === 'page' && target.url === 'about:blank')
      if (!page || !isAlive()) throw new Error('QA_OWNED_PAGE_UNAVAILABLE')
      pageTargetInfo = { targetId: page.targetId, type: page.type, url: page.url }
      pageSessionId = (await call('Target.attachToTarget', { targetId: page.targetId, flatten: true })).sessionId
      if (typeof pageSessionId !== 'string' || !pageSessionId) throw new Error('QA_OWNED_PAGE_SESSION_REFUSED')
    } catch (error) { ws.close(); throw error }
  }
  return { ws, call, evaluate, on, errors, requests, requestBrowserClose, browserEndpoint: expectedBrowserEndpoint,
    pageSessionId, pageTargetInfo,
    assertHealthy: () => { if (failure) throw failure }, readEventCount: () => eventCount }
}

// The original Worker is paused before this gate is installed. Only native request
// envelopes are inspected; allowed calls keep the native network/message path.
export function buildWorkerRequestGate({ requestAllowedSource, base, axes, rowsPerPage }) {
  return `(() => {
    const base = ${JSON.stringify(base)}, axes = ${JSON.stringify(axes)}, limits = { rowsPerPage: ${JSON.stringify(rowsPerPage)} };
    const URL = self.URL, NativeApply = Reflect.apply, NativeConstruct = Reflect.construct;
    const requestAllowed = (${requestAllowedSource});
    if (Object.hasOwn(self, '__cryptoDeskQaReadNetworkGuard')) throw new Error('QA_WORKER_GUARD_ALREADY_INSTALLED');
    const NativeFetch = self.fetch, NativeRequest = self.Request, NativeSocket = self.WebSocket;
    const readUrl = Object.getOwnPropertyDescriptor(NativeRequest.prototype, 'url').get;
    const readMethod = Object.getOwnPropertyDescriptor(NativeRequest.prototype, 'method').get;
    const fetchByAxis = Object.fromEntries(axes.map(axis => [axis, 0]));
    let fetchRequests = 0, webSocketRequests = 0, blockedRequests = 0, otherGets = 0;
    function refused() { blockedRequests++; return new TypeError('QA_WORKER_REQUEST_ALLOWLIST_REFUSED'); }
    function guardedFetch(input, init) {
      let request;
      try {
        // Native Request evaluates method/URL/options once, preventing getter TOCTOU.
        request = new NativeRequest(input, init);
        const url = NativeApply(readUrl, request, []), method = NativeApply(readMethod, request, []);
        if (!requestAllowed(method, url)) return Promise.reject(refused());
        fetchRequests++;
        const axis = new URL(url).pathname.slice('/api/v1/rm/'.length);
        if (Object.hasOwn(fetchByAxis, axis)) fetchByAxis[axis]++; else otherGets++;
      } catch (error) { return Promise.reject(error); }
      return NativeApply(NativeFetch, this, [request]);
    }
    const guardedSocket = new Proxy(NativeSocket, { construct(target, args, newTarget) {
      const url = new URL(String(args[0]), self.location.href).href;
      if (url !== base.replace('http:', 'ws:') + '/api/v1/ws' || !requestAllowed('GET', url)) throw refused();
      webSocketRequests++;
      return NativeConstruct(target, [url, ...args.slice(1)], newTarget);
    } });
    Object.defineProperty(self, 'fetch', { value: guardedFetch, writable: false, configurable: false });
    Object.defineProperty(self, 'WebSocket', { value: guardedSocket, writable: false, configurable: false });
    Object.defineProperty(self, '__cryptoDeskQaReadNetworkGuard', { writable: false, configurable: false,
      value: () => ({ schema: 'crypto.v3.qa_worker_network_guard.v1', installed: true,
        base, axes: [...axes], rowsPerPage: limits.rowsPerPage, fetchRequests, webSocketRequests,
        blockedRequests, otherGets, fetchByAxis: { ...fetchByAxis } }) });
    return self.__cryptoDeskQaReadNetworkGuard();
  })()`
}

export async function configurePausedWorker(cdp, target, policy, beforeResume) {
  const sessionId = target.sessionId
  target.stage = 'Runtime.enable'
  await cdp.call('Runtime.enable', {}, sessionId)
  target.stage = 'Network.enable'
  await cdp.call('Network.enable', {}, sessionId)
  target.stage = 'INSTALLING_PRE_REQUEST_GATE'
  const proof = await cdp.evaluate(buildWorkerRequestGate(policy), sessionId)
  if (proof?.schema !== 'crypto.v3.qa_worker_network_guard.v1' || proof.installed !== true
    || proof.base !== policy.base || proof.rowsPerPage !== policy.rowsPerPage
    || JSON.stringify(proof.axes) !== JSON.stringify(policy.axes) || proof.blockedRequests !== 0) {
    throw new Error('NATIVE_WORKER_PRE_REQUEST_GUARD_NOT_INSTALLED')
  }
  target.guardInstalled = true
  beforeResume()
  target.stage = 'Runtime.runIfWaitingForDebugger'
  await cdp.call('Runtime.runIfWaitingForDebugger', {}, sessionId)
  target.stage = 'RESUMED_WITH_GUARD'
}

// These maps contain only native CDP envelope metadata. Every entry is bounded
// by the caller's original event budget; report retention is separately explicit.
export function buildWorkerNetworkObservation({ base, axes, workerTargets, readPhase, maxEvents, maxRows }) {
  const requests = new Map(), sockets = new Map()
  const counts = { requests: 0, failed: 0, finished: 0, sockets: 0, socketClosed: 0, socketErrors: 0 }
  const key = (event, sessionId) => `${sessionId ?? 'browser'}:${event.requestId}`
  const boundedSet = (map, identifier, value) => {
    if (!map.has(identifier) && map.size >= maxEvents) throw new Error('NATIVE_NETWORK_OBSERVATION_EVENT_BUDGET_EXCEEDED')
    map.set(identifier, value)
  }
  const recordRequest = (event, sessionId) => {
    if (readPhase() !== 'offline') return
    const url = new URL(event.request.url), axis = url.pathname.slice('/api/v1/rm/'.length)
    if (url.origin !== base || !url.pathname.startsWith('/api/v1/rm/') || !axes.includes(axis)) return
    const target = workerTargets.get(sessionId)
    counts.requests++
    boundedSet(requests, key(event, sessionId), { sessionId: sessionId ?? null, requestId: event.requestId,
      targetId: target?.targetId ?? null, axis, method: event.request.method, url: event.request.url, phase: readPhase() })
  }
  const recordCompletion = (event, sessionId, failed) => {
    const request = requests.get(key(event, sessionId))
    if (!request) return
    counts[failed ? 'failed' : 'finished']++
    Object.assign(request, failed ? { errorText: event.errorText, canceled: event.canceled === true } : { finished: true })
  }
  const recordSocket = (event, sessionId) => {
    if (event.url !== `${base.replace('http:', 'ws:')}/api/v1/ws`) return
    counts.sockets++
    boundedSet(sockets, key(event, sessionId), { sessionId: sessionId ?? null, requestId: event.requestId,
      targetId: workerTargets.get(sessionId)?.targetId ?? null, url: event.url, createdPhase: readPhase() })
  }
  const recordSocketEvent = (event, sessionId, kind) => {
    const socket = sockets.get(key(event, sessionId))
    if (!socket) return
    if (kind === 'handshake') socket.handshakeStatus = event.response.status
    else if (kind === 'closed') { counts.socketClosed++; socket.closedPhase = readPhase() }
    else { counts.socketErrors++; socket.errorText = event.errorMessage; socket.errorPhase = readPhase() }
  }
  return { register: cdp => {
    cdp.on('Network.requestWillBeSent', recordRequest)
    cdp.on('Network.loadingFailed', (event, sessionId) => recordCompletion(event, sessionId, true))
    cdp.on('Network.loadingFinished', (event, sessionId) => recordCompletion(event, sessionId, false))
    cdp.on('Network.webSocketCreated', recordSocket)
    cdp.on('Network.webSocketHandshakeResponseReceived', (event, sessionId) => recordSocketEvent(event, sessionId, 'handshake'))
    cdp.on('Network.webSocketClosed', (event, sessionId) => recordSocketEvent(event, sessionId, 'closed'))
    cdp.on('Network.webSocketFrameError', (event, sessionId) => recordSocketEvent(event, sessionId, 'error'))
  }, read: () => readWorkerNetworkEvidence({ requests, sockets, counts, workerTargets, axes, maxRows }) }
}

function readWorkerNetworkEvidence({ requests, sockets, counts, workerTargets, axes, maxRows }) {
  const rows = [...requests.values()]
  const socketRows = [...sockets.values()]
  const bound = row => workerTargets.get(row.sessionId)?.guardInstalled === true
    && workerTargets.get(row.sessionId)?.targetId === row.targetId
  const coverage = [...workerTargets.values()].map(target => ({ sessionId: target.sessionId, targetId: target.targetId,
    failedAxesWithConnectionRefused: [...new Set(rows.filter(row => row.sessionId === target.sessionId && bound(row)
      && row.method === 'GET' && row.errorText === 'net::ERR_CONNECTION_REFUSED' && !row.canceled && !row.finished).map(row => row.axis))],
    originalSocketClosedWhileOffline: socketRows.some(row => row.sessionId === target.sessionId && bound(row)
      && row.createdPhase === 'initial' && row.handshakeStatus === 101
      && ['offline-transition', 'offline'].includes(row.closedPhase)) }))
  return { counts: { ...counts }, requestRows: rows.slice(0, maxRows), requestRowsTotal: rows.length,
    requestRowsTruncated: Math.max(0, rows.length - maxRows), socketRows: socketRows.slice(0, maxRows),
    socketRowsTotal: socketRows.length, socketRowsTruncated: Math.max(0, socketRows.length - maxRows), coverage,
    allRegisteredWorkersCovered: coverage.length > 0 && coverage.every(row => row.originalSocketClosedWhileOffline
      && axes.every(axis => row.failedAxesWithConnectionRefused.includes(axis))),
    offlineNativeRequestFinished: rows.some(row => row.finished) }
}

function validateSurfaceOwner(owner, expectedPid) {
  if (!owner || !Number.isSafeInteger(owner.pid) || owner.pid <= 0 || (expectedPid && owner.pid !== expectedPid)
    || !['executable', 'commandLine', 'creationTime', 'readmodelRoot', 'distRoot'].every(key => typeof owner[key] === 'string' && owner[key])
    || path.basename(owner.executable).toLowerCase() !== 'crypto-surface.exe'
    || !path.isAbsolute(owner.executable) || !path.isAbsolute(owner.readmodelRoot) || !path.isAbsolute(owner.distRoot)
    || !Number.isFinite(Date.parse(owner.creationTime)) || !/(?:Z|[+-]\d{2}:\d{2})$/.test(owner.creationTime)
    || owner.bind !== '127.0.0.1:9113') throw new Error('NATIVE_SURFACE_FAULT_OWNER_IDENTITY_REFUSED')
}

function sameSurfaceOwner(left, right) {
  return ['pid', 'executable', 'commandLine', 'creationTime', 'readmodelRoot', 'distRoot', 'bind'].every(key => left?.[key] === right?.[key])
}

function validateSurfaceReceipt(receipt, request, originalOwner) {
  if (receipt.schema !== 'crypto.v3.native_desk_surface_fault_receipt.v1' || receipt.requestId !== request.requestId
    || receipt.runId !== request.runId || receipt.phase !== request.phase || receipt.base !== request.base
    || !Number.isFinite(Date.parse(receipt.after?.observedAt))
    || Date.parse(receipt.after.observedAt) < Date.parse(request.requestedAt)) throw new Error('NATIVE_SURFACE_FAULT_RECEIPT_BINDING_REFUSED')
  validateSurfaceOwner(receipt.before, request.expectedPid)
  if (Date.parse(receipt.before.creationTime) > Date.parse(receipt.after.observedAt)) throw new Error('NATIVE_SURFACE_FAULT_OWNER_TIME_REFUSED')
  if (request.phase === 'STOPPED') {
    if (receipt.action !== 'STOP_PROCESS_EXACT_OWNER' || receipt.after.originalProcessExited !== true
      || receipt.after.portVacant !== true) throw new Error('NATIVE_SURFACE_STOP_RECEIPT_REFUSED')
  } else {
    if (!originalOwner || !sameSurfaceOwner(receipt.before, originalOwner)) throw new Error('NATIVE_SURFACE_RESTORE_ORIGINAL_OWNER_REFUSED')
    validateSurfaceOwner(receipt.after.owner)
    if (receipt.action !== 'START_SAME_NATIVE_SURFACE' || receipt.after.portListening !== true
      || receipt.after.portOwnerPid !== receipt.after.owner.pid
      || !['executable', 'commandLine', 'readmodelRoot', 'distRoot', 'bind'].every(key => receipt.after.owner[key] === originalOwner[key])
      || Date.parse(receipt.after.owner.creationTime) <= Date.parse(originalOwner.creationTime)
      || Date.parse(receipt.after.owner.creationTime) > Date.parse(receipt.after.observedAt)) throw new Error('NATIVE_SURFACE_RESTORE_RECEIPT_REFUSED')
  }
}

async function readSurfaceReceipt(filename, directory, maxBytes) {
  const info = await lstat(filename)
  if (!info.isFile() || info.isSymbolicLink() || path.dirname(await realpath(filename)) !== directory) throw new Error('NATIVE_SURFACE_RECEIPT_PATH_REFUSED')
  const file = await open(filename, 'r')
  try {
    const stat = await file.stat()
    if (!stat.isFile() || stat.size > maxBytes) throw new Error('NATIVE_SURFACE_RECEIPT_BYTE_BUDGET_EXCEEDED')
    const chunks = []
    let bytes = 0
    for await (const chunk of file.createReadStream({ autoClose: false })) {
      bytes += chunk.length
      if (bytes > maxBytes) throw new Error('NATIVE_SURFACE_RECEIPT_BYTE_BUDGET_EXCEEDED')
      chunks.push(chunk)
    }
    return JSON.parse(Buffer.concat(chunks).toString('utf8'))
  } finally { await file.close() }
}

// The root operator performs process actions. This owner only writes two bounded
// requests and reads their confined receipts; neither receipt is transport proof.
export function createSurfaceFaultHandshake({ directory, runId, base, expectedPid, maxBytes, waitMilliseconds, onPoll }) {
  const state = { directory, expectedPid, requests: {}, receipts: {} }
  const requestPhase = async phase => {
    if (state.requests[phase]) throw new Error('NATIVE_SURFACE_FAULT_PHASE_ALREADY_REQUESTED')
    if (!['STOPPED', 'RESTORED'].includes(phase) || (phase === 'RESTORED' && !state.receipts.STOPPED)) throw new Error('NATIVE_SURFACE_FAULT_PHASE_ORDER_REFUSED')
    const stem = phase.toLowerCase(), requestFile = path.join(directory, `${stem}-request.json`), receiptFile = path.join(directory, `${stem}-receipt.json`)
    const request = { schema: 'crypto.v3.native_desk_surface_fault_request.v1', requestId: `${runId}:${phase}`,
      runId, phase, base, expectedPid, requestedAt: new Date().toISOString(), receiptFile,
      ...(phase === 'RESTORED' ? { originalOwner: state.receipts.STOPPED.before } : {}) }
    const wire = `${JSON.stringify(request)}\n`
    if (Buffer.byteLength(wire) > maxBytes || await realpath(directory) !== directory) throw new Error('NATIVE_SURFACE_FAULT_REQUEST_OWNER_OR_BUDGET_REFUSED')
    await writeFile(requestFile, wire, { flag: 'wx' })
    state.requests[phase] = request
    process.stdout.write(`${JSON.stringify({ schema: 'crypto.v3.native_desk_surface_fault_ready.v1', event: phase === 'STOPPED' ? 'SURFACE_STOP_REQUESTED' : 'SURFACE_RESTORE_REQUESTED',
      runId, phase, base, expectedPid, requestFile, receiptFile, timeoutMilliseconds: waitMilliseconds })}\n`)
    const began = performance.now()
    while (performance.now() - began <= waitMilliseconds) {
      onPoll(phase)
      try {
        const receipt = await readSurfaceReceipt(receiptFile, directory, maxBytes)
        validateSurfaceReceipt(receipt, request, state.receipts.STOPPED?.before)
        state.receipts[phase] = receipt
        return receipt
      } catch (error) { if (error.code !== 'ENOENT') throw error }
      const remaining = waitMilliseconds - (performance.now() - began)
      if (remaining <= 0) break
      await wait(Math.min(250, remaining))
    }
    throw new Error(`NATIVE_SURFACE_FAULT_RECEIPT_TIMEOUT:${phase}`)
  }
  return { request: requestPhase, read: () => ({ ...state, requests: { ...state.requests }, receipts: { ...state.receipts } }),
    needsRestoreRequest: () => Boolean(state.receipts.STOPPED && !state.requests.RESTORED),
    isSafeToCleanup: () => !state.requests.STOPPED || Boolean(state.receipts.RESTORED) }
}
