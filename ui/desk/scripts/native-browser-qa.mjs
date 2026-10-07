// Root-operated read-only QA against an already running native Desk. Starts only its own Chrome.
import { spawn } from 'node:child_process'
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { buildWorkerNetworkObservation, configurePausedWorker, connectPage,
  createSurfaceFaultHandshake, readJson, wait } from './browser-cdp.mjs'

const repo = fileURLToPath(new URL('../../../', import.meta.url))
const scratch = path.resolve(repo, 'pipeline/scratch/desk-native-browser')
const output = path.resolve(repo, 'pipeline/results/session_20261006_resident_completion_assets')
const base = 'http://127.0.0.1:9113'
const browserPath = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const args = process.argv.slice(2)
if (args.length !== 2 || args[0] !== '--surface-pid' || !/^\d+$/.test(args[1])
  || !Number.isSafeInteger(Number(args[1])) || Number(args[1]) <= 0) throw new Error('NATIVE_SURFACE_PID_PIN_REQUIRED: --surface-pid <root-verified-pid>')
const expectedSurfacePid = Number(args[1])
// Read the generated SSOT declaration without adding a TypeScript runtime or duplicating axes.
const contract = await readFile(new URL('../src/lib/readmodel.generated.ts', import.meta.url), 'utf8')
const axes = JSON.parse(contract.match(/^export const AXES = (\[[^\r\n]+\]) as const$/m)?.[1] ?? 'null')
if (!Array.isArray(axes) || axes.length !== 12 || new Set(axes).size !== 12 || !axes.includes('health') || axes.some(axis => typeof axis !== 'string' || !/^[a-z]+$/.test(axis))) throw new Error('NATIVE_AXIS_DECLARATION_REFUSED')
const limits = { getRequests: 192, responseBytes: 8 * 1024 * 1024, totalGetBytes: 64 * 1024 * 1024, rowsPerPage: 200, axisRows: 50_000, cdpEvents: 20000, workerSessions: 16, reportBytes: 256 * 1024, screenshotBytes: 16 * 1024 * 1024, surfaceReceiptWaitMilliseconds: 60_000 }
let getRequests = 0
let getBytes = 0
let cdp
let browser
let profile
let browserExit
let browserEnded = false
let browserGetBytes = 0
let surfaceFault
const workerSessions = new Set()
const workerTargets = new Map()
const registeredWorkers = new Set()
const blockedRequests = []
const socketEvents = []
const snapshotRequests = []
const inflightSnapshots = new Map()
const completedSnapshots = new Map()
let diagnosticPhase = 'initial'
const report = { schema: 'crypto.v3.native_desk_browser_qa.v1', scope: 'ACTUAL_READ_ONLY_DESK; ROOT_OPERATED_OWN_SURFACE_FAULT; NO_RUNTIME_CONTROL; NOT_FULL_DESK_OR_POSITION_ACCEPTANCE', base, expectedSurfacePid, observedAt: new Date().toISOString(), limits, findings: [], cleanup: {} }
const requireFact = (condition, reason) => { if (!condition) throw new Error(reason) }
const sameCut = (a, b) => a.as_of === b.as_of && a.ledger_ref === b.ledger_ref && a.policy_fingerprint === b.policy_fingerprint
const workerNetworkObservation = buildWorkerNetworkObservation({ base, axes, workerTargets,
  readPhase: () => diagnosticPhase,
  maxEvents: limits.cdpEvents, maxRows: limits.workerSessions })

function requestAllowed(method, value) {
  if (method !== 'GET') return false
  if (value === `${base.replace('http:', 'ws:')}/api/v1/ws`) return true // Read-only upgrade, subscription only.
  let url
  try { url = new URL(value) } catch { return false }
  if (url.origin !== base || /(?:\/fapi\/|\/dapi\/|\/sapi\/|\/private(?:\/|$)|\/order(?:\/|$)|\/account(?:\/|$)|\/listenKey(?:\/|$))/i.test(url.pathname)) return false
  if (!url.pathname.startsWith('/api/')) return true // Built assets, progress JSON and favicon.
  if (url.pathname === '/api/v1/health') return !url.search
  const axis = url.pathname.slice('/api/v1/rm/'.length)
  return url.pathname.startsWith('/api/v1/rm/') && axes.includes(axis)
    && [...url.searchParams].every(([key, value]) => ['page', 'size'].includes(key) && /^\d+$/.test(value) && Number.isSafeInteger(Number(value)) && (key === 'page' || Number(value) >= 1 && Number(value) <= limits.rowsPerPage))
}

async function readNative(relative) {
  requireFact(requestAllowed('GET', `${base}${relative}`), 'NATIVE_GET_PATH_REFUSED')
  requireFact(++getRequests <= limits.getRequests, 'NATIVE_GET_COUNT_BUDGET_EXCEEDED')
  const result = await readJson(`${base}${relative}`, { maxBytes: limits.responseBytes })
  getBytes += result.bytes
  requireFact(getBytes + browserGetBytes <= limits.totalGetBytes, 'NATIVE_GET_TOTAL_BYTE_BUDGET_EXCEEDED')
  requireFact(result.status === 200, `NATIVE_GET_FAILED:${relative}:${result.status}`)
  return result
}

function validateAxis(axis, result, page = 0) {
  const value = result.document
  requireFact(value.axis === axis && value.schema === `readmodel.${axis}.v1` && Number.isSafeInteger(value.gen) && value.gen > 0
    && Number.isSafeInteger(value.as_of) && value.as_of >= 0 && typeof value.ledger_ref === 'string' && value.ledger_ref.length > 0
    && /^[0-9a-f]{64}$/.test(value.policy_fingerprint) && typeof value.state === 'string' && value.state.length > 0
    && typeof value.readmodel_path === 'string' && value.readmodel_path.length > 0
    && Array.isArray(value.reason_codes) && value.reason_codes.every(reason => typeof reason === 'string') && Array.isArray(value.rows)
    && value.rows.length <= limits.rowsPerPage && Number.isSafeInteger(value.total) && value.total >= value.rows.length && value.total <= limits.axisRows
    && value.page === page && value.size === limits.rowsPerPage, `NATIVE_AXIS_INVALID:${axis}`)
  requireFact(result.headers['x-rm-schema'] === value.schema && result.headers['x-rm-gen'] === String(value.gen)
    && result.headers['x-rm-as-of'] === String(value.as_of) && result.headers['cache-control'] === 'no-store', `NATIVE_HTTP_HEADER_MISMATCH:${axis}`)
  requireFact(value.rows.every(row => typeof row.key === 'string' && row.key.length > 0)
    && new Set(value.rows.map(row => row.key)).size === value.rows.length, `NATIVE_ROW_KEYS_INVALID:${axis}`)
  return value
}

async function readCoherentVector() {
  const observations = []
  for (let attempt = 0; attempt < 6; attempt++) {
    const meta = (await readNative('/api/v1/health')).document
    requireFact(meta.service === 'crypto-surface' && meta.mode === 'READ_ONLY' && Array.isArray(meta.axes)
      && meta.axes.length === axes.length && new Set(meta.axes.map(row => row.axis)).size === axes.length
      && meta.axes.every(row => axes.includes(row.axis)), 'NATIVE_HEALTH_META_INVALID')
    const samples = await Promise.all(axes.map(async axis => validateAxis(axis, await readNative(`/api/v1/rm/${axis}?page=0&size=${limits.rowsPerPage}`))))
    const reference = samples.find(value => value.axis === 'health')
    const mismatch = samples.filter(value => !sameCut(value, reference) || !meta.axes.some(row => row.axis === value.axis
      && row.schema === value.schema && row.gen === value.gen && row.as_of === value.as_of && row.state === value.state
      && JSON.stringify(row.reason_codes) === JSON.stringify(value.reason_codes))).map(value => value.axis)
    observations.push({ attempt, generations: Object.fromEntries(samples.map(value => [value.axis, value.gen])), mismatch })
    if (!mismatch.length) return { samples, observations, common: { as_of: reference.as_of, ledger_ref: reference.ledger_ref, policy_fingerprint: reference.policy_fingerprint } }
    await wait(250)
  }
  report.coherenceAttempts = observations
  throw new Error('NATIVE_COHERENT_VECTOR_NOT_OBSERVED_WITHIN_BUDGET')
}

async function observeBaseZero(vector) {
  const socket = new WebSocket(`${base.replace('http:', 'ws:')}/api/v1/ws`)
  try {
    const replacements = await new Promise((resolve, reject) => {
      const values = new Map()
      let messages = 0
      const timer = setTimeout(() => reject(new Error('NATIVE_WS_REPLACE_TIMEOUT')), 8000)
      const fail = error => { clearTimeout(timer); reject(error) }
      socket.onopen = () => socket.send(JSON.stringify({ sub: axes, generations: Object.fromEntries(axes.map(axis => [axis, 0])) }))
      socket.onerror = () => fail(new Error('NATIVE_WS_READ_FAILED'))
      socket.onclose = () => { if (values.size !== axes.length) fail(new Error('NATIVE_WS_CLOSED_BEFORE_REPLACE')) }
      socket.onmessage = ({ data }) => {
        try {
          requireFact(++messages <= 128 && typeof data === 'string' && Buffer.byteLength(data) <= 65536, 'NATIVE_WS_MESSAGE_BUDGET_EXCEEDED')
          const value = JSON.parse(data)
          if (value.type === 'heartbeat') return
          requireFact(axes.includes(value.axis) && value.replace === true && Number.isSafeInteger(value.gen)
            && value.gen >= vector.samples.find(row => row.axis === value.axis).gen && Number.isSafeInteger(value.as_of), 'NATIVE_WS_BASE_ZERO_DID_NOT_REPLACE')
          values.set(value.axis, { axis: value.axis, gen: value.gen, as_of: value.as_of })
          if (values.size === axes.length) { clearTimeout(timer); resolve([...values.values()]) }
        } catch (error) { fail(error) }
      }
    })
    const snapshots = await Promise.all(replacements.map(async value => {
      const snapshot = validateAxis(value.axis, await readNative(`/api/v1/rm/${value.axis}?page=0&size=${limits.rowsPerPage}`))
      requireFact(snapshot.gen >= value.gen && snapshot.as_of >= value.as_of, `NATIVE_WS_SNAPSHOT_REGRESSION:${value.axis}`)
      return { axis: value.axis, replaceGen: value.gen, snapshotGen: snapshot.gen, as_of: snapshot.as_of }
    }))
    return { subscription: 'ORIGINAL_BASE_ZERO', replacements, snapshots }
  } finally { socket.close() }
}

async function configurePageTarget() {
  report.pageTarget = { ...cdp.pageTargetInfo, sessionId: cdp.pageSessionId }
  await cdp.call('Runtime.enable')
  await cdp.call('Network.enable')
  await cdp.call('Fetch.enable', { patterns: [{ urlPattern: '*', requestStage: 'Request' }] })
}

async function observeStoppedSurfaceGet() {
  const url = `${base}/api/v1/health`
  requireFact(requestAllowed('GET', url) && ++getRequests <= limits.getRequests, 'NATIVE_STOPPED_GET_PATH_OR_COUNT_REFUSED')
  try {
    const result = await readJson(url, { maxBytes: limits.responseBytes })
    getBytes += result.bytes
    requireFact(getBytes + browserGetBytes <= limits.totalGetBytes, 'NATIVE_GET_TOTAL_BYTE_BUDGET_EXCEEDED')
  } catch (error) {
    const cause = error.cause
    if (cause?.code === 'ECONNREFUSED' || (cause?.errors?.length > 0 && cause.errors.every(value => value.code === 'ECONNREFUSED'))) {
      return { url, state: 'ACTUAL_CONNECTION_REFUSED', error: error.message, code: 'ECONNREFUSED', observedAt: new Date().toISOString() }
    }
    throw error
  }
  throw new Error('NATIVE_STOPPED_SURFACE_GET_NOT_CONNECTION_REFUSED')
}

async function beginOfflineNativeObservation() {
  report.offlineGuardBefore = await readWorkerNetworkGuards()
  diagnosticPhase = 'offline-transition'
  await surfaceFault.request('STOPPED')
  diagnosticPhase = 'offline'
  report.stoppedSurfaceGetBefore = await observeStoppedSurfaceGet()
  const began = performance.now()
  // Click the existing App.svelte action; its original handler asks the original
  // Worker to fetch. No Worker message/data or socket is injected by this runner.
  await cdp.evaluate(`(() => {const buttons=Array.from(document.querySelectorAll('.page-tools button.quiet')).filter(button=>button.textContent.trim()==='↻ 새로 읽기');if(buttons.length!==1)throw new Error('NATIVE_REFRESH_ACTION_UNAVAILABLE');buttons[0].click();return true})()`)
  return began
}

async function validateOfflineNativeObservation() {
  report.offlineNetwork = workerNetworkObservation.read()
  report.offlineGuardAfter = await readWorkerNetworkGuards()
  requireFact(report.offlineNetwork.allRegisteredWorkersCovered && !report.offlineNetwork.offlineNativeRequestFinished,
    'NATIVE_STOPPED_SURFACE_WORKER_REFUSED_REQUEST_AND_SOCKET_CLOSE_NOT_OBSERVED')
  requireFact(report.offlineGuardBefore.every(before => {
    const after = report.offlineGuardAfter.find(value => value.sessionId === before.sessionId)
    return after && axes.every(axis => after.fetchByAxis[axis] > before.fetchByAxis[axis])
  }), 'NATIVE_OFFLINE_ORIGINAL_WORKER_REFRESH_NOT_OBSERVED')
}

async function registerWorkerTarget(event) {
  const target = { sessionId: event.sessionId, targetId: event.targetInfo?.targetId,
    type: event.targetInfo?.type, url: event.targetInfo?.url, stage: 'REGISTERING' }
  requireFact(workerTargets.size < limits.workerSessions && !workerTargets.has(event.sessionId), 'NATIVE_WORKER_SESSION_BUDGET_EXCEEDED')
  workerTargets.set(event.sessionId, target)
  requireFact(target.type === 'worker' && typeof target.targetId === 'string' && target.targetId.length > 0
    && typeof event.sessionId === 'string' && event.sessionId.length > 0
    && event.waitingForDebugger === true, 'NATIVE_PAUSED_DEDICATED_WORKER_REQUIRED')
  const registrations = await cdp.evaluate('window.__cryptoDeskQaObserved?.workers')
  requireFact(Array.isArray(registrations) && registrations.length <= limits.workerSessions, 'NATIVE_WORKER_REGISTRATION_MISSING')
  const matches = registrations.filter(row => row.created === true && row.type === 'module'
    && row.url === target.url && !registeredWorkers.has(row.id))
  requireFact(matches.length === 1, 'NATIVE_EXACT_WORKER_REGISTRATION_REQUIRED')
  target.registrationId = matches[0].id
  registeredWorkers.add(target.registrationId)
  return target
}

async function readWorkerNetworkGuards() {
  requireFact(workerTargets.size > 0, 'NATIVE_REGISTERED_WORKER_NOT_OBSERVED')
  return Promise.all([...workerTargets.values()].map(async target => {
    requireFact(target.guardInstalled && workerSessions.has(target.sessionId), 'NATIVE_GUARDED_WORKER_UNAVAILABLE')
    const proof = await cdp.evaluate('self.__cryptoDeskQaReadNetworkGuard?.()', target.sessionId)
    requireFact(proof?.installed === true && proof.blockedRequests === 0
      && proof.fetchRequests > 0 && proof.webSocketRequests > 0,
    'NATIVE_WORKER_NATIVE_REQUEST_GUARD_NOT_OBSERVED')
    return { sessionId: target.sessionId, targetId: target.targetId, ...proof }
  }))
}

async function readOwnedBrowserEndpoint() {
  for (let attempt = 0; attempt < 80; attempt++) {
    requireFact(!browserEnded && typeof browser.pid === 'number', 'QA_OWNED_BROWSER_EXITED_BEFORE_IDENTITY')
    try {
      const text = await readFile(path.join(profile, 'DevToolsActivePort'), 'utf8')
      const lines = text.trim().split(/\r?\n/)
      requireFact(text.length <= 256 && lines.length === 2 && /^\d+$/.test(lines[0])
        && Number(lines[0]) >= 1 && Number(lines[0]) <= 65535
        && /^\/devtools\/browser\/[0-9a-f-]{36}$/.test(lines[1]), 'QA_PROFILE_BROWSER_IDENTITY_INVALID')
      const ownedProfile = await realpath(profile)
      requireFact(path.dirname(ownedProfile) === await realpath(scratch) && path.basename(ownedProfile) === report.runId, 'QA_PROFILE_BROWSER_IDENTITY_OWNER_REFUSED')
      return { port: Number(lines[0]), endpoint: `ws://127.0.0.1:${Number(lines[0])}${lines[1]}` }
    } catch (error) { if (error.code !== 'ENOENT') throw error }
    await wait(250)
  }
  throw new Error('QA_PROFILE_BROWSER_IDENTITY_NOT_OBSERVED')
}

// Passive tap of the original Worker message delivered to App.svelte. No view, message,
// worker code, economic field or user action is changed; retain only twelve metadata rows.
function workerMetadataTap() {
  return `(() => {
    const axes = ${JSON.stringify(axes)};
    const observation = { epoch: 0, axes: Object.create(null), workers: [] };
    Object.defineProperty(window, '__cryptoDeskQaObserved', { value: observation });
    const NativeWorker = window.Worker;
    window.Worker = new Proxy(NativeWorker, { construct(target, args, newTarget) {
      if (observation.workers.length >= ${limits.workerSessions}) throw new Error('NATIVE_WORKER_REGISTRATION_BUDGET_EXCEEDED');
      const url = new URL(String(args[0]), document.baseURI).href;
      if (new URL(url).origin !== ${JSON.stringify(base)} || args[1]?.type !== 'module') throw new Error('NATIVE_WORKER_REGISTRATION_OWNER_REFUSED');
      const registration = { id: observation.workers.length + 1, url, type: args[1].type, created: false };
      observation.workers.push(registration);
      const worker = Reflect.construct(target, args, newTarget);
      registration.created = true;
      worker.addEventListener('message', event => {
        const data = event.data;
        if (data?.type !== 'axis' || !axes.includes(data.axis)) return;
        const view = data.view, snapshot = view?.snapshot;
        observation.axes[data.axis] = { epoch: observation.epoch, state: view?.state,
          reasons: view?.reasons, ...(snapshot ? { axis: snapshot.axis, schema: snapshot.schema,
          gen: snapshot.gen, as_of: snapshot.as_of, ledger_ref: snapshot.ledger_ref,
          policy_fingerprint: snapshot.policy_fingerprint, total: snapshot.total,
          rows: Array.isArray(snapshot.rows) ? snapshot.rows.length : null } : {}) };
      });
      return worker;
    } });
  })()`
}

async function recordCompletedSnapshot(event, sessionId) {
  const key = `${sessionId ?? 'page'}:${event.requestId}`
  const request = inflightSnapshots.get(key)
  inflightSnapshots.delete(key)
  if (!request || request.phase !== 'online') return
  requireFact(request.response?.status === 200, `NATIVE_RESYNC_HTTP_NOT_SUCCESSFUL:${request.axis}:${request.page}`)
  const result = await cdp.call('Network.getResponseBody', { requestId: event.requestId }, sessionId)
  const bytes = Buffer.from(result.body, result.base64Encoded ? 'base64' : 'utf8')
  browserGetBytes += bytes.length
  requireFact(bytes.length <= limits.responseBytes && browserGetBytes + getBytes <= limits.totalGetBytes, 'NATIVE_RESYNC_RESPONSE_BYTE_BUDGET_EXCEEDED')
  const headers = Object.fromEntries(Object.entries(request.response.headers).map(([key, value]) => [key.toLowerCase(), String(value)]))
  requireFact(headers['content-type']?.includes('json'), 'NATIVE_RESYNC_JSON_REQUIRED')
  const snapshot = validateAxis(request.axis, { document: JSON.parse(bytes.toString('utf8')), headers }, request.page)
  let group = completedSnapshots.get(request.axis)
  if (group && group.snapshot.gen > snapshot.gen) return
  if (!group || group.snapshot.gen !== snapshot.gen) {
    group = { snapshot: { axis: snapshot.axis, schema: snapshot.schema, gen: snapshot.gen, as_of: snapshot.as_of,
      ledger_ref: snapshot.ledger_ref, policy_fingerprint: snapshot.policy_fingerprint, total: snapshot.total }, pages: new Map() }
    completedSnapshots.set(request.axis, group)
  }
  requireFact(sameCut(group.snapshot, snapshot) && group.snapshot.total === snapshot.total, 'NATIVE_RESYNC_PAGE_TUPLE_MISMATCH')
  group.pages.set(snapshot.page, snapshot.rows.length)
}

async function awaitCompletedResync(vector) {
  for (let attempt = 0; attempt < 80; attempt++) {
    cdp.assertHealthy()
    const observation = await cdp.evaluate('window.__cryptoDeskQaObserved')
    const matched = vector.samples.every(snapshot => {
      const view = observation?.axes[snapshot.axis], group = completedSnapshots.get(snapshot.axis)
      if (!view || view.epoch !== observation.epoch || ['ERROR', 'LOADING'].includes(view.state)
        || view.reasons?.includes('SURFACE_DISCONNECTED') || view.gen !== snapshot.gen || !sameCut(view, snapshot)
        || view.schema !== snapshot.schema || view.total !== snapshot.total || view.rows !== snapshot.total
        || !group || group.snapshot.gen !== snapshot.gen || !sameCut(group.snapshot, snapshot)) return false
      const pages = Math.max(1, Math.ceil(snapshot.total / limits.rowsPerPage))
      return group.pages.size === pages && [...Array(pages).keys()].every(page => group.pages.has(page))
        && [...group.pages.values()].reduce((sum, rows) => sum + rows, 0) === snapshot.total
    })
    if (matched) {
      await cdp.evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))')
      await awaitUiCoherence('online original all-axis consume')
      const rendered = (await readUi()).sources
      requireFact(rendered.length > 0 && rendered.every(source => {
        const snapshot = vector.samples.find(row => row.schema === source.Schema)
        return snapshot && Number(source.Generation) === snapshot.gen && source.Policy === snapshot.policy_fingerprint
          && source.Ledger === snapshot.ledger_ref && source.Projection === snapshot.readmodel_path
      }), 'NATIVE_RESYNC_RENDERED_PROJECTION_TUPLE_MISMATCH')
      return { state: 'ORIGINAL_WORKER_COMPLETE_PAGES_AND_SERVER_VECTOR_MATCHED', axes: vector.samples.map(snapshot => ({
        ...observation.axes[snapshot.axis], successfulPages: completedSnapshots.get(snapshot.axis).pages.size })), renderedSources: rendered }
    }
    await wait(250)
  }
  throw new Error('NATIVE_RESYNC_COMPLETE_PAGES_AND_UI_TUPLE_NOT_OBSERVED')
}

async function awaitUi(predicate, label, attempts = 80) {
  for (let attempt = 0; attempt < attempts; attempt++) {
    cdp.assertHealthy()
    const value = await cdp.evaluate(predicate)
    if (value) return value
    await wait(250)
  }
  throw new Error(`NATIVE_UI_NOT_OBSERVED:${label}`)
}

async function readUi() {
  return cdp.evaluate('({title:document.title,state:document.querySelector(".top-state")?.innerText,cutWarning:document.querySelector(".cut-warning")?.innerText??null,overflow:document.documentElement.scrollWidth>innerWidth,width:innerWidth,canvas:document.querySelectorAll(".price-chart canvas").length,text:document.querySelector("main")?.innerText.slice(0,16000),sources:Array.from(document.querySelectorAll(".section-source dl")).map(dl=>Object.fromEntries(Array.from(dl.querySelectorAll("dt")).map(dt=>[dt.textContent.trim(),dt.nextElementSibling?.textContent.trim()])))})')
}

// App.svelte renders this warning from the original all-axis assessCoherence consumer.
async function awaitUiCoherence(label) {
  return awaitUi('(() => {const state=document.querySelector(".top-state")?.innerText;return state?.includes("SURFACE 연결")&&document.querySelector("main")&&!document.querySelector(".splash")&&!document.querySelector(".cut-warning")?{state,coherence:"ORIGINAL_UI_ALL_AXIS_COHERENT"}:false})()', label)
}

async function navigate(title) {
  await cdp.evaluate(`(() => {const button=Array.from(document.querySelectorAll('.sidebar nav button')).find(row=>row.title===${JSON.stringify(title)});if(!button)throw new Error('native page button missing');button.click();return true})()`)
  await cdp.evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))')
}

async function screenshot(name) {
  const value = await cdp.call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
  const bytes = Buffer.from(value.data, 'base64')
  requireFact(bytes.length <= limits.screenshotBytes, 'NATIVE_SCREENSHOT_BYTE_BUDGET_EXCEEDED')
  const filename = `desk_actual_${report.runId}_${name}.png`
  await writeFile(path.join(output, filename), bytes, { flag: 'wx' })
  return { filename, bytes: bytes.length }
}

async function readNativeDetails(axis, rows) {
  const opened = await cdp.evaluate(`(() => {const section=Array.from(document.querySelectorAll('section.axis-section')).find(value=>value.getAttribute('aria-labelledby')?.startsWith('section-${axis}-')&&value.querySelector('.row-action'));const button=section?.querySelector('.row-action');if(!button)return false;button.click();return true})()`)
  if (!opened) return { state: 'NOT_OBSERVED', reason: 'NO_VISIBLE_NATIVE_DETAIL_BUTTON' }
  await awaitUi('document.querySelector(".record-dialog")?.open', `${axis} detail`, 12)
  const detail = await cdp.evaluate('({title:document.querySelector("#record-title")?.innerText,text:document.querySelector(".record-dialog")?.innerText.slice(0,16000),facts:Array.from(document.querySelectorAll(".record-dialog .record-facts dt")).map(dt=>({label:dt.innerText,value:dt.nextElementSibling?.innerText}))})')
  const original = rows.find(row => typeof row.card_id === 'string' && detail.text.includes(row.card_id))
  await cdp.evaluate('document.querySelector(".record-dialog").close()')
  await cdp.evaluate('new Promise(resolve=>requestAnimationFrame(()=>resolve(true)))')
  return { state: original ? 'ORIGINAL_ID_BOUND' : 'NOT_BOUND_TO_SAMPLED_NATIVE_ROWS', originalKey: original?.key, cardId: original?.card_id, detail }
}

function questionEvidence(vector, cardDetail, positionDetail) {
  const byAxis = Object.fromEntries(vector.samples.map(row => [row.axis, row]))
  const cards = byAxis.cardbook.rows.filter(row => row.kind == null || row.kind === 'SUMMARY')
  const positions = byAxis.campaigns.rows.filter(row => (row.kind == null || row.kind === 'SUMMARY') && typeof row.qty_e8 === 'string' && /^-?\d+$/.test(row.qty_e8) && BigInt(row.qty_e8) !== 0n)
  const source = (question, rows, fields, detail) => {
    const bound = detail?.state === 'ORIGINAL_ID_BOUND' && rows.some(row => row.key === detail.originalKey)
    return { question, state: bound ? 'ORIGINAL_SOURCE_OBSERVED; QUESTION_ACCEPTANCE_NOT_INFERRED' : 'NOT_EVALUATED',
      reason: !rows.length ? 'NO_ACTUAL_NATIVE_CARD_OR_HELD_POSITION' : bound ? 'DETAIL_BOUND_TO_ORIGINAL_NATIVE_ROW' : 'DETAIL_NOT_BOUND_TO_ACTUAL_CARD_OR_HELD_POSITION',
      sampledRows: rows.slice(0, 3).map(row => ({ key: row.key, ...Object.fromEntries(fields.filter(field => row[field] != null).map(field => [field, row[field]])) })) }
  }
  return { sampledPagesOnly: true, cardsSampled: cards.length, cardsTotalRows: byAxis.cardbook.total, heldPositionsSampled: positions.length, campaignTotalRows: byAxis.campaigns.total,
    Q1: source('왜 들어왔나 / 왜 안 들어왔나', cards, ['card_id', 'symbol', 'entry_allowed', 'variant', 'package_id'], cardDetail),
    Q2: source('지금 어떤 상태인가', cards, ['card_id', 'symbol', 'status', 'tf'], cardDetail),
    Q3: source('무엇을 기다리나', cards, ['card_id', 'status', 'ttl_deadline_us', 'entry_allowed'], cardDetail),
    Q4: source('추가와 보호는 어디인가', positions, ['card_id', 'campaign_id', 'qty_e8', 'realtime_stop_e8', 'close_stop_e8', 'target_lo_e8', 'target_hi_e8'], positionDetail),
    Q5: source('무엇이 깨지면 나가나', positions, ['card_id', 'thesis_phase', 'thesis_dead', 'management_reason', 'emergency_e8'], positionDetail),
    Q6: source('비용 후 얼마인가', positions, ['card_id', 'realized_e16', 'unrealized_e16', 'fees_e16', 'funding_e16', 'net_e16', 'equity_delta_e16'], positionDetail) }
}

try {
  // Probe the existing service before creating an owned browser. Never start/stop its owner.
  const first = await readNative(`/api/v1/rm/health?page=0&size=${limits.rowsPerPage}`)
  validateAxis('health', first)
  report.firstRequest = { url: `${base}/api/v1/rm/health?page=0&size=${limits.rowsPerPage}`, milliseconds: first.milliseconds, bytes: first.bytes, scope: 'FIRST_REQUEST_BY_THIS_RUNNER; SERVER_COLD_CACHE_NOT_ASSERTED' }
  const vector = await readCoherentVector()
  report.axes = vector.samples.map(value => ({ axis: value.axis, schema: value.schema, gen: value.gen, as_of: value.as_of, ledger_ref: value.ledger_ref, policy_fingerprint: value.policy_fingerprint, readmodel_path: value.readmodel_path, state: value.state, reasons: value.reason_codes, total: value.total, sampledRows: value.rows.length }))
  report.common = vector.common
  report.coherenceAttempts = vector.observations
  report.baseZero = await observeBaseZero(vector)
  const durations = []
  for (let sample = 0; sample < 20; sample++) {
    const value = await readNative(`/api/v1/rm/campaigns?page=0&size=${limits.rowsPerPage}`)
    validateAxis('campaigns', value)
    durations.push(value.milliseconds)
  }
  report.warmRest = { url: `${base}/api/v1/rm/campaigns?page=0&size=${limits.rowsPerPage}`, samples: durations.length, p95Milliseconds: [...durations].sort((a, b) => a - b)[18], milliseconds: durations, acceptanceThreshold: 'NONE_INVENTED' }
  await mkdir(scratch, { recursive: true })
  await mkdir(output, { recursive: true })
  profile = await mkdtemp(path.join(scratch, `desk-actual-${Date.now()}-${process.pid}-`))
  report.runId = path.basename(profile)
  const controlDirectory = path.join(await realpath(profile), 'surface-control')
  await mkdir(controlDirectory)
  requireFact(path.dirname(await realpath(controlDirectory)) === await realpath(profile), 'NATIVE_SURFACE_CONTROL_DIRECTORY_OWNER_REFUSED')
  surfaceFault = createSurfaceFaultHandshake({ directory: await realpath(controlDirectory), runId: report.runId, base,
    expectedPid: expectedSurfacePid, maxBytes: limits.reportBytes, waitMilliseconds: limits.surfaceReceiptWaitMilliseconds,
    // Restoration of root's Surface must still be acknowledged after a browser
    // failure; normal acceptance checks the same latched CDP failure afterward.
    onPoll: phase => { if (phase === 'STOPPED') cdp.assertHealthy() } })
  browser = spawn(browserPath, ['--headless=new', '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions', '--disable-features=MediaRouter', '--no-proxy-server', '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'], { cwd: repo, windowsHide: true, stdio: 'ignore' })
  browserExit = new Promise(resolve => { browser.once('exit', (code, signal) => { browserEnded = true; resolve({ code, signal }) }); browser.once('error', error => { browserEnded = true; resolve({ error: error.message }) }) })
  report.chrome = { pid: browser.pid, profile, path: browserPath, identitySource: 'NOT_YET_CONFIRMED', requestedPort: 0 }
  const owned = await readOwnedBrowserEndpoint()
  report.chrome = { pid: browser.pid, cdpPort: owned.port, browserEndpoint: owned.endpoint, identitySource: 'OWN_UNIQUE_PROFILE_DEVTOOLS_ACTIVE_PORT', profile, path: browserPath }
  cdp = await connectPage(owned.port, { owner: 'native QA', isAlive: () => !browserEnded, maxEvents: limits.cdpEvents, expectedBrowserEndpoint: owned.endpoint })
  requireFact(cdp.browserEndpoint === owned.endpoint, 'QA_BROWSER_ENDPOINT_CONNECTION_OWNER_REFUSED')
  workerNetworkObservation.register(cdp)
  cdp.on('Fetch.requestPaused', async (event, sessionId) => {
    if (requestAllowed(event.request.method, event.request.url)) await cdp.call('Fetch.continueRequest', { requestId: event.requestId }, sessionId)
    else {
      if (blockedRequests.length < 64) blockedRequests.push({ method: event.request.method, url: event.request.url })
      await cdp.call('Fetch.failRequest', { requestId: event.requestId, errorReason: 'BlockedByClient' }, sessionId)
    }
  })
  cdp.on('Target.attachedToTarget', async event => {
    const target = await registerWorkerTarget(event)
    await configurePausedWorker(cdp, target, { requestAllowedSource: requestAllowed.toString(),
      base, axes, rowsPerPage: limits.rowsPerPage }, () => workerSessions.add(target.sessionId))
  })
  cdp.on('Target.detachedFromTarget', event => workerSessions.delete(event.sessionId))
  cdp.on('Network.webSocketCreated', event => {
    if (socketEvents.length < 64) socketEvents.push({ phase: diagnosticPhase, url: event.url })
    requireFact(event.url === `${base.replace('http:', 'ws:')}/api/v1/ws`, 'NATIVE_BROWSER_WS_PATH_REFUSED')
  })
  cdp.on('Network.requestWillBeSent', (event, sessionId) => {
    const url = new URL(event.request.url)
    if (url.pathname.startsWith('/api/v1/rm/')) {
      const axis = url.pathname.split('/').at(-1)
      if (snapshotRequests.length < 512) snapshotRequests.push({ phase: diagnosticPhase, axis, method: event.request.method })
      if (diagnosticPhase === 'online') {
        requireFact(requestAllowed(event.request.method, event.request.url) && axes.includes(axis), 'NATIVE_RESYNC_REQUEST_REFUSED')
        const page = Number(url.searchParams.get('page') ?? 0)
        requireFact(page < Math.max(1, Math.ceil(limits.axisRows / limits.rowsPerPage)) && Number(url.searchParams.get('size')) === limits.rowsPerPage, 'NATIVE_RESYNC_PAGE_BUDGET_REFUSED')
        requireFact(inflightSnapshots.size < axes.length * Math.max(1, Math.ceil(limits.axisRows / limits.rowsPerPage)), 'NATIVE_RESYNC_INFLIGHT_BUDGET_EXCEEDED')
        inflightSnapshots.set(`${sessionId ?? 'page'}:${event.requestId}`, { phase: diagnosticPhase, axis, page })
      }
    }
  })
  cdp.on('Network.responseReceived', (event, sessionId) => {
    const request = inflightSnapshots.get(`${sessionId ?? 'page'}:${event.requestId}`)
    if (request) request.response = event.response
  })
  cdp.on('Network.loadingFailed', (event, sessionId) => inflightSnapshots.delete(`${sessionId ?? 'page'}:${event.requestId}`))
  cdp.on('Network.loadingFinished', recordCompletedSnapshot)
  await configurePageTarget()
  await cdp.call('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: true, flatten: true })
  await cdp.call('Page.enable')
  await cdp.call('Page.addScriptToEvaluateOnNewDocument', { source: workerMetadataTap() })
  await cdp.call('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false })
  await cdp.call('Page.navigate', { url: base })
  report.initialUiCoherence = await awaitUiCoherence('initial connected all-axis coherent view')
  await navigate('관찰')
  report.desktop = await readUi()
  requireFact(!report.desktop.overflow, 'NATIVE_DESKTOP_OVERFLOW')
  report.desktopScreenshot = await screenshot('desktop')
  report.cardDetail = await readNativeDetails('cardbook', vector.samples.find(row => row.axis === 'cardbook').rows)
  await navigate('자동매매')
  report.positionsUi = await readUi()
  report.positionDetail = await readNativeDetails('campaigns', vector.samples.find(row => row.axis === 'campaigns').rows)
  report.questions = questionEvidence(vector, report.cardDetail, report.positionDetail)
  const why = vector.samples.find(row => row.axis === 'whynot')
  report.whyNotObservation = { scope: 'ORIGINAL_SOURCE_AND_VISIBLE_UI_ONLY', sourceTotal: why.total, sampledReasons: why.rows.slice(0, 20).map(row => ({ key: row.key, reason: row.reason, truth: row.truth, issue: row.issue })), visibleText: report.positionsUi.text, fullQuestionOrPositionAcceptance: false }
  await cdp.call('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
  await navigate('브리핑')
  report.mobile = await readUi()
  requireFact(!report.mobile.overflow && report.mobile.width === 390, 'NATIVE_MOBILE_OVERFLOW')
  report.mobileScreenshot = await screenshot('mobile')
  const offlineBegan = await beginOfflineNativeObservation()
  report.disconnected = await awaitUi('(() => {const state=document.querySelector(".top-state")?.innerText;return state?.includes("DISCONNECTED")&&state.includes("STALE")?{state}:false})()', 'root-stopped native Surface DISCONNECTED/STALE', 144)
  report.disconnectedScreenshot = await screenshot('disconnected')
  while (performance.now() - offlineBegan <= 30_000) { cdp.assertHealthy(); await wait(250) }
  report.disconnected.offlineMilliseconds = performance.now() - offlineBegan
  requireFact(report.disconnected.offlineMilliseconds > 30_000, 'NATIVE_OFFLINE_MINIMUM_ELAPSED_NOT_OBSERVED')
  report.disconnected.stateAfterMinimum = await awaitUi('(() => {const state=document.querySelector(".top-state")?.innerText;return state?.includes("DISCONNECTED")&&state.includes("STALE")?state:false})()', 'offline state after original 30s minimum')
  report.stoppedSurfaceGetAfter = await observeStoppedSurfaceGet()
  await validateOfflineNativeObservation()
  await cdp.evaluate('(() => {const observation=window.__cryptoDeskQaObserved;if(!observation)throw new Error("original worker observation missing");observation.epoch++;observation.axes=Object.create(null);return observation.epoch})()')
  // Observe native retries from the instant the restore request is published;
  // root may start the server before its process/listener receipt is written.
  diagnosticPhase = 'online'
  await surfaceFault.request('RESTORED')
  report.reconnected = await awaitUi('(() => {const state=document.querySelector(".top-state")?.innerText;return state?.includes("SURFACE 연결")?{state}:false})()', 'actual online consume')
  for (let attempt = 0; attempt < 80 && !axes.every(axis => snapshotRequests.some(row => row.phase === 'online' && row.axis === axis)); attempt++) { cdp.assertHealthy(); await wait(250) }
  requireFact(socketEvents.some(row => row.phase === 'online') && axes.every(axis => snapshotRequests.some(row => row.phase === 'online' && row.axis === axis)), 'NATIVE_RECONNECT_WHOLE_AXIS_RESYNC_NOT_OBSERVED')
  const restored = await readCoherentVector()
  report.reconnected.common = restored.common
  report.reconnected.generations = Object.fromEntries(restored.samples.map(row => [row.axis, row.gen]))
  report.reconnected.consumerProof = await awaitCompletedResync(restored)
  report.reconnected.uiCoherence = await awaitUiCoherence('online original all-axis consume')
  report.reconnectedScreenshot = await screenshot('reconnected')
  cdp.assertHealthy()
  report.workerNetworkGuards = await readWorkerNetworkGuards()
  const unexpected = cdp.requests.filter(row => !requestAllowed(row.method, row.url))
  requireFact(!blockedRequests.length && !unexpected.length && !cdp.errors.length, 'NATIVE_BROWSER_UNEXPECTED_NETWORK_OR_RUNTIME_EXCEPTION')
  report.result = 'READ_ONLY_TRANSPORT_AND_PRESENTATION_OBSERVED; FULL_DESK_ACCEPTANCE_NOT_CLAIMED'
} catch (error) {
  report.result = 'NOT_ACCEPTED'
  report.findings.push({ reason: error.message, phase: diagnosticPhase, ...(error.cdp ? { cdp: error.cdp } : {}) })
  process.exitCode = 1
} finally {
  if (surfaceFault?.needsRestoreRequest()) {
    try {
      diagnosticPhase = 'restore-after-failure'
      await surfaceFault.request('RESTORED')
      report.cleanup.surfaceRestoredAfterFailure = true
    } catch (error) { report.cleanup.surfaceRestoreRefused = error.message; report.result = 'NOT_ACCEPTED'; process.exitCode = 1 }
  }
  if (surfaceFault) report.surfaceFault = surfaceFault.read()
  if (cdp) report.network = { observedRequests: cdp.requests.length, blockedRequests,
    unexpectedRequests: cdp.requests.filter(row => !requestAllowed(row.method, row.url)).slice(0, 64), socketEvents,
    onlineSnapshotAxes: [...new Set(snapshotRequests.filter(row => row.phase === 'online').map(row => row.axis))],
    runtimeExceptions: cdp.errors.slice(0, 16), cdpEvents: cdp.readEventCount(),
    workerTargets: [...workerTargets.values()], workerOfflineEvidence: workerNetworkObservation.read() }
  if (browser) {
    if (cdp?.browserEndpoint && cdp.browserEndpoint === report.chrome?.browserEndpoint) {
      try { cdp.requestBrowserClose() } catch { /* Fallback is only the child handle created here. */ }
    } else if (!browserEnded) {
      report.cleanup.identityUnconfirmed = true
      browser.kill()
    }
    let ended = await Promise.race([browserExit, wait(10000).then(() => undefined)])
    if (!ended && !browserEnded) {
      report.cleanup.ownedChildTermination = browser.kill()
      ended = await Promise.race([browserExit, wait(10000).then(() => undefined)])
    }
    report.cleanup.browserExit = ended ?? null
    if (!ended) { report.cleanup.refused = 'OWNED_BROWSER_EXIT_UNCONFIRMED; PROFILE_PRESERVED'; report.result = 'NOT_ACCEPTED'; process.exitCode = 1 }
    cdp?.ws.close()
  }
  if (profile && surfaceFault && !surfaceFault.isSafeToCleanup()) {
    report.cleanup.refused = 'ROOT_SURFACE_RESTORE_UNCONFIRMED; PROFILE_PRESERVED'
    report.result = 'NOT_ACCEPTED'
    process.exitCode = 1
  } else if (profile && (!browser || report.cleanup.browserExit)) {
    try {
      const root = await realpath(scratch)
      const resolved = await realpath(profile)
      requireFact(path.dirname(resolved) === root && path.basename(resolved) === report.runId && report.runId.startsWith('desk-actual-'), 'QA_PROFILE_CLEANUP_OWNER_REFUSED')
      await rm(resolved, { recursive: true, force: false })
      report.cleanup.ownedProfileRemoved = true
    } catch (error) { report.cleanup.refused = error.message; report.result = 'NOT_ACCEPTED'; process.exitCode = 1 }
  }
  report.getRequests = getRequests
  report.getBytes = getBytes
  report.browserResyncGetBytes = browserGetBytes
  report.finishedAt = new Date().toISOString()
  if (!report.runId) report.runId = `preflight-${Date.now()}-${process.pid}`
  const wire = `${JSON.stringify(report, null, 2)}\n`
  requireFact(Buffer.byteLength(wire) <= limits.reportBytes, 'NATIVE_QA_REPORT_BYTE_BUDGET_EXCEEDED')
  await mkdir(output, { recursive: true })
  const destination = path.join(output, `desk_actual_${report.runId}.json`)
  await writeFile(destination, wire, { flag: 'wx' })
  process.stdout.write(`${JSON.stringify({ result: report.result, report: destination, cleanup: report.cleanup })}\n`)
}
