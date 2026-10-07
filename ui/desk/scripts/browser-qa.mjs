// Isolated presentation verification only; no operational runtime or store is opened.
import { spawn } from 'node:child_process'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { assertVacant, connectPage, wait } from './browser-cdp.mjs'

const repo = fileURLToPath(new URL('../../../', import.meta.url))
const scratch = path.resolve(repo, 'pipeline/scratch/desk-browser')
const output = path.resolve(repo, 'pipeline/results/session_20261006_resident_completion_assets')
const base = 'http://127.0.0.1:19213'
const browserPath = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
await readFile(path.join(scratch, 'readmodel-i35-context/health/gen-1.arrow'))
await Promise.all([assertVacant(19213), assertVacant(19214)])
await mkdir(output, { recursive: true })
const startSurface = () => spawn(path.join(repo, 'rust/target/debug/crypto-surface.exe'), [
  '--readmodel-root', path.join(scratch, 'readmodel-i35-context'), '--dist', path.join(repo, 'ui/desk/dist'), '--bind', '127.0.0.1:19213',
], { cwd: repo, windowsHide: true, stdio: 'ignore' })
let fixtureSurface = startSurface()
const browser = spawn(browserPath, ['--headless=new', '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
  '--disable-component-update', '--disable-sync', '--disable-extensions', '--disable-features=MediaRouter', '--no-proxy-server',
  '--remote-debugging-port=19214', `--user-data-dir=${path.join(scratch, 'profile')}`, 'about:blank'],
  { cwd: repo, windowsHide: true, stdio: 'ignore' })
let ws
try {
  const driver = await connectPage(19214, { isAlive: () => browser.exitCode === null && fixtureSurface.exitCode === null })
  ws = driver.ws
  const { call, evaluate, errors, requests } = driver
  const readDialog = async () => {
    await evaluate('new Promise(resolve => requestAnimationFrame(() => resolve(true)))')
    return evaluate('({open:document.querySelector(".record-dialog").open,title:document.querySelector("#record-title").innerText,text:document.querySelector(".record-dialog").innerText})')
  }
  const closeDialog = () => evaluate('new Promise(resolve => { const dialog=document.querySelector(".record-dialog"); if (!dialog.open) throw new Error("expected an open detail before closing"); dialog.addEventListener("close", () => requestAnimationFrame(() => resolve(true)), {once:true}); dialog.close(); })')
  await call('Runtime.enable')
  await call('Page.enable')
  await call('Network.enable')
  await call('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false })
  await call('Page.navigate', { url: base })
  await wait(4800)
  const desktop = await evaluate('({title:document.title, text:document.body.innerText, overflow:document.documentElement.scrollWidth>innerWidth, state:document.querySelector(".top-state")?.innerText})')
  if (!desktop.text.includes('ISOLATED_PRESENTATION_FIXTURE') || !desktop.text.includes('64,000')) throw new Error('fixture facts not rendered')
  const briefing = await evaluate('({days:document.querySelectorAll(".calendar-day").length,daily:document.querySelectorAll(".daily-observations button").length,text:document.querySelector("main").innerText})')
  if (briefing.days !== 42 || briefing.daily !== 4 || !briefing.text.includes('CPI') || briefing.text.includes('FUTURE_NOTICE_BLOCKED') || briefing.text.includes('999,999')) throw new Error('native briefing source clocks or six-week calendar presentation failed')
  if (!briefing.text.includes('영향 BTC') || !briefing.text.includes('입력 ETH') || !briefing.text.includes('FALLBACK') || !briefing.text.includes('원본 가용') || !briefing.text.includes('평가')) throw new Error('original input/affected tags or assessment/source clock distinction missing')
  await evaluate('document.querySelector(".text-classifications .row-action").click()')
  const textDetail = await readDialog()
  if (!textDetail.open || !textDetail.text.includes('FIXTURE_EXACT_QUOTE') || textDetail.text.includes('FIXTURE_OTHER_ROW_QUOTE_MUST_NOT_MIX') || !textDetail.text.includes('원래 입력 심볼') || !textDetail.text.includes('원래 영향 심볼') || !textDetail.text.includes('원문 제목')) throw new Error(`exact original text binding or article absence presentation failed: ${JSON.stringify({...textDetail,text:textDetail.text.slice(0,2400)})}`)
  // Deliberately reopen within the same task, before the old native close event is delivered.
  await evaluate('new Promise(resolve => { const dialog=document.querySelector(".record-dialog"); dialog.addEventListener("close", () => requestAnimationFrame(() => resolve(true)), {once:true}); dialog.close(); Array.from(document.querySelectorAll(".context-record")).find(a=>a.querySelector("h3")?.innerText.includes("실제 선택된 분류")).querySelector(".row-action").click(); })')
  const retainedTextDetail = await readDialog()
  if (!retainedTextDetail.open || !retainedTextDetail.title.includes('TEXT_SELECTED') || !retainedTextDetail.text.includes('FIXTURE_CACHED_QUOTE_OUTSIDE_RAW_TAIL') || retainedTextDetail.text.includes('FIXTURE_EXACT_QUOTE') || retainedTextDetail.text.includes('FIXTURE_OTHER_ROW_QUOTE_MUST_NOT_MIX')) throw new Error(`cached original selected quote was lost or mixed with the raw tail: ${JSON.stringify({...retainedTextDetail,text:retainedTextDetail.text.slice(0,2400)})}`)
  await closeDialog()
  const desktopScreen = await call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
  await writeFile(path.join(output, 'desk_context_desktop.png'), Buffer.from(desktopScreen.data, 'base64'))
  await evaluate('Array.from(document.querySelectorAll(".sidebar nav button")).find(b=>b.title === "관찰").click()')
  await wait(700)
  const chart = await evaluate('({canvas:document.querySelectorAll(".price-chart canvas").length,text:document.querySelector("main").innerText})')
  if (chart.canvas < 1 || !chart.text.includes('CAPABILITY_MISSING')) throw new Error('chart or why-not fixture missing')
  const overlays = await evaluate('({lines:document.querySelectorAll(".price-tick").length, controls:document.querySelectorAll(".overlay-controls button").length, timeframe:document.querySelector("#tf-select")?.value, geometry: {hostWidth:document.querySelector(".price-chart").clientWidth, hostHeight:document.querySelector(".price-chart").clientHeight, nativeTableWidth:document.querySelector(".price-chart table").getBoundingClientRect().width, nativeTableHeight:document.querySelector(".price-chart table").getBoundingClientRect().height, paneWidth:Math.max(...Array.from(document.querySelectorAll(".price-chart tr:first-child td")).map(cell=>cell.clientWidth))}})')
  if (overlays.lines < 1 || overlays.controls !== 4 || overlays.timeframe !== 'M1') throw new Error('shared price ladder or timeframe controls missing')
  if (overlays.geometry.nativeTableWidth > overlays.geometry.hostWidth + 2 || overlays.geometry.nativeTableHeight > overlays.geometry.hostHeight + 2) throw new Error('native chart geometry escaped host')
  if (overlays.geometry.paneWidth < overlays.geometry.hostWidth * 0.65) throw new Error('candle pane clipped by product table styles')
  const flows = await evaluate('({text:document.querySelector("main").innerText,buckets:Array.from(document.querySelectorAll("section")).find(s=>s.querySelector("h2")?.innerText.includes("마지막 평가 스냅샷"))?.querySelectorAll("tbody tr").length})')
  if (flows.buckets !== 3 || !flows.text.includes('D_ESTIMATED') || !flows.text.includes('1,234,567,890,123.45678901') || !flows.text.includes('18446744073709551615') || !flows.text.includes('TIME_GRID_INTENSITY_AND_TOP3_NOT_RETAINED')) throw new Error('retained liquidation bounds, exact decimal/u64, or missing time-grid contract failed')
  await evaluate(`document.querySelector('section[aria-labelledby^="section-cardbook-"] .row-action').click()`)
  const card = await readDialog()
  if (!card.open || !card.text.includes('TTL 만료') || !card.text.includes('BookReady') || !card.text.includes('Confirmation')) throw new Error('card plan or ordered assessment unavailable')
  await closeDialog()
  await evaluate('Array.from(document.querySelectorAll(".sidebar nav button")).find(b=>b.title === "자동매매").click()')
  await wait(100)
  await evaluate('document.querySelector(".row-action").click()')
  await wait(100)
  const dialog = await evaluate('({open:document.querySelector(".record-dialog").open,text:document.querySelector(".record-dialog").innerText})')
  if (!dialog.open || !dialog.text.includes('0.39.0') || !dialog.text.includes('fixture:content:a')) throw new Error(`campaign pin provenance unavailable: ${JSON.stringify(dialog)}`)
  if (!dialog.text.includes('OPENED') || !dialog.text.includes('REALTIME_STOP_EFFECTIVE') || !dialog.text.includes('실현 순손익')) throw new Error('native-field timeline or net accounting presentation unavailable')
  await closeDialog()
  await evaluate('Array.from(document.querySelectorAll(".sidebar nav button")).find(b=>b.title === "설정 / 정보").click()')
  const settings = await evaluate('document.querySelector("main").innerText')
  if (!settings.includes('대표님 승인') || !settings.includes('readmodel.health.v1')) throw new Error('read-only settings contract missing')
  await evaluate('Array.from(document.querySelectorAll(".sidebar nav button")).find(b=>b.title === "자동매매").click()')
  await call('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
  await wait(300)
  const mobile = await evaluate('({overflow:document.documentElement.scrollWidth>innerWidth, width:innerWidth, tableScroll:document.querySelector(".table-scroll").scrollWidth>document.querySelector(".table-scroll").clientWidth, bounds:["html","body",".desk",".workspace","main",".table-scroll","table"].map(s=>({selector:s,width:document.querySelector(s).getBoundingClientRect().width,minWidth:getComputedStyle(document.querySelector(s)).minWidth}))})')
  await evaluate('Array.from(document.querySelectorAll(".sidebar nav button")).find(b=>b.title === "브리핑").click()')
  await wait(100)
  const mobileBriefing = await evaluate('({overflow:document.documentElement.scrollWidth>innerWidth,days:document.querySelectorAll(".calendar-day").length,buttonHeight:document.querySelector(".calendar-day button")?.getBoundingClientRect().height,boardScroll:document.querySelector(".calendar-board").scrollWidth>document.querySelector(".calendar-board").clientWidth})')
  if (mobileBriefing.overflow || mobileBriefing.days !== 42 || mobileBriefing.buttonHeight < 44) throw new Error(`mobile context layout failed ${JSON.stringify(mobileBriefing)}`)
  const mobileScreen = await call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
  await writeFile(path.join(output, 'desk_context_mobile.png'), Buffer.from(mobileScreen.data, 'base64'))
  if (desktop.overflow || mobile.overflow || mobile.width !== 390 || errors.length) throw new Error(`browser verification failed ${JSON.stringify({ desktopOverflow: desktop.overflow, mobile, errors })}`)
  const mutations = requests.filter(request => !['GET', 'HEAD'].includes(request.method))
  if (mutations.length) throw new Error(`unexpected mutation requests ${JSON.stringify(mutations)}`)
  fixtureSurface.kill()
  await wait(700)
  const disconnected = await evaluate('document.querySelector(".top-state").innerText')
  if (!disconnected.includes('DISCONNECTED') || !disconnected.includes('STALE')) throw new Error('disconnect state was not exposed')
  fixtureSurface = startSurface()
  let reconnected = false
  for (let attempt = 0; attempt < 16; attempt++) {
    await wait(250)
    const state = await evaluate('document.querySelector(".top-state").innerText')
    if (state.includes('SURFACE 연결') && state.includes('Entries')) { reconnected = true; break }
  }
  if (!reconnected) throw new Error('snapshot reconnect did not restore the fixture authority display')
  const durations = []
  for (let sample = 0; sample < 20; sample++) {
    const start = performance.now()
    const response = await fetch(`${base}/api/v1/rm/campaigns?size=50`)
    if (!response.ok) throw new Error('fixture REST measurement failed')
    await response.arrayBuffer()
    durations.push(performance.now() - start)
  }
  durations.sort((left, right) => left - right)
  const report = { fixture: 'ISOLATED_PRESENTATION_FIXTURE', desktop: { title: desktop.title, overflow: desktop.overflow, state: desktop.state }, mobile, canvasCount: chart.canvas,
    briefing: { sixWeekCalendarDays: briefing.days, firstReleaseSeries: briefing.daily, futureSourceExcluded: true, originalInputAndAffectedSeparated: true, exactTextRowQuoteBinding: true, cachedQuoteOutsideRawTailRetained: true, staleCloseCannotClearReopenedSelection: true },
    flows: { retainedBucketRows: flows.buckets, exactEconomicDecimalsAndU64Ids: true, missingTimeGridExplicit: true }, mobileBriefing,
    campaignPinDialog: true, cardPlanAndOrderedAssessment: true, sharedPriceLadder: overlays, retainedCampaignTimeline: true, readOnlySettings: true, disconnectExposed: true, reconnectResynced: true, consoleExceptions: errors.length, mutationRequests: mutations.length,
    fixtureWarmRestP95Milliseconds: durations[18], fixtureRestSamples: durations.length,
    nativeKernelIntegration: 'separate Cargo tests; fixture browser is presentation evidence only' }
  await writeFile(path.join(scratch, 'context-browser-report.json'), JSON.stringify(report, null, 2))
  process.stdout.write(`${JSON.stringify(report)}\n`)
} finally {
  if (ws?.readyState === WebSocket.OPEN) { ws.send(JSON.stringify({ id: 999999, method: 'Browser.close' })); await wait(300) }
  ws?.close()
  // Only subprocess handles created in this script are terminated.
  fixtureSurface.kill()
  browser.kill()
}
