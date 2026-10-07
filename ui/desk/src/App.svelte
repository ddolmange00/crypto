<script lang="ts">
  import { onMount } from 'svelte'
  import { readOverlays } from './lib/overlays'
  import { runtimeHeartbeat, sourceIsStale } from './lib/freshness'
  import AxisSection from './lib/AxisSection.svelte'
  import RecordDialog from './lib/RecordDialog.svelte'
  import PriceChart from './lib/PriceChart.svelte'
  import ProjectionSource from './lib/ProjectionSource.svelte'
  import Briefing from './lib/Briefing.svelte'
  import Flows from './lib/Flows.svelte'
  import OperatorReceipts from './lib/OperatorReceipts.svelte'
  import ActivationReceipts from './lib/ActivationReceipts.svelte'
  import { activationRelations, activationReceiptView, isActivationRecord } from './lib/activation-receipts'
  import { relatedTextQuotes } from './lib/context-view'
  import { AXES, type Axis } from './lib/readmodel.generated'
  import { assessCoherence, type AxisView, type Row } from './lib/transport'
  import { formatScaled, formatTime } from './lib/format'

  const pages = [ ['brief', '브리핑', '◈'], ['observe', '관찰', '⌖'], ['trade', '자동매매', '⇄'], ['replay', '백테스트', '↺'],
    ['progress', '진행률', '◷'], ['storage', '저장', '▤'], ['system', '시스템', '◇'], ['settings', '설정 / 정보', '⚙'] ] as const
  let page = $state('brief')
  let symbol = $state('BTC')
  let tf = $state('M1')
  let now = $state(Date.now())
  let tab = $state('campaigns')
  let sidebar = $state('expanded')
  let theme = $state('dark')
  let reduced = $state(false)
  let zone = $state('Asia/Seoul')
  let connection = $state('CONNECTING')
  let views = $state<Partial<Record<Axis, AxisView>>>({})
  let selectedRow = $state<Row>()
  let showSplash = $state(true)
  let palette: HTMLDialogElement
  let paletteQuery = $state('')
  let copied = $state('')
  let worker: Worker | undefined
  let root: HTMLDivElement
  let heading: HTMLHeadingElement
  let progress = $state<unknown>()
  const health = $derived(views.health?.snapshot?.rows ?? [])
  const authority = $derived(health.find(row => row.authority_mode != null))
  const runtime = $derived(health.find(row => row.key === 'runtime' || row.kind === 'runtime'))
  const watermarks = $derived(health.filter(row => row.watermark != null))
  const assets = $derived((views.assets?.snapshot?.rows ?? []).filter(row => row.kind !== 'BAR' && row.kind !== 'bar' && row.open_time_us == null))
  const activeTime = $derived(views.health?.snapshot?.as_of)
  const coherence = $derived(assessCoherence(views))
  const heartbeatState = $derived(runtimeHeartbeat(health, now))
  const overlays = $derived(readOverlays(symbol, { map: views.map?.snapshot?.rows ?? [], cards: views.cardbook?.snapshot?.rows ?? [], campaigns: views.campaigns?.snapshot?.rows ?? [], derivs: views.derivs?.snapshot?.rows ?? [] }))
  const selectedRelated = $derived(selectedRow ? [
    ...['cardbook', 'whynot', 'campaigns', 'orders', 'capital'].flatMap(axis => views[axis as Axis]?.snapshot?.rows ?? []).filter(row => (selectedRow?.card_id != null && row.card_id === selectedRow.card_id) || (selectedRow?.campaign_id != null && row.campaign_id === selectedRow.campaign_id)),
    ...relatedTextQuotes(views.interpretation?.snapshot?.rows ?? [],selectedRow),
  ] : [])
  const selectedActivation = $derived(activationRelations(activationReceiptView(views.health)?.snapshot?.rows ?? [], selectedRow,
    views.cardbook?.snapshot?.rows ?? [], views.campaigns?.snapshot?.rows ?? []))
  const headingLabel = $derived(pages.find(item => item[0] === page)?.[1] ?? '브리핑')

  onMount(() => {
    const ageTimer = setInterval(() => now = Date.now(), 1000)
    try {
      const preferences = JSON.parse(localStorage.getItem('crypto-desk-display') ?? '{}')
      theme = preferences.theme === 'light' ? 'light' : 'dark'
      reduced = preferences.reduced === true
      sidebar = ['expanded', 'rail', 'closed'].includes(preferences.sidebar) ? preferences.sidebar : 'expanded'
      zone = preferences.zone === 'UTC' ? 'UTC' : 'Asia/Seoul'
    } catch { /* Display storage failure does not affect kernel facts. */ }
    worker = new Worker(new URL('./desk.worker.ts', import.meta.url), { type: 'module' })
    const pending = new Map<Axis, AxisView>()
    let frame = 0
    worker.onmessage = event => {
      if (event.data.type === 'connection') connection = event.data.state
      if (event.data.type === 'axis') {
        pending.set(event.data.axis, event.data.view)
        if (!frame && !document.hidden) frame = requestAnimationFrame(publishPending)
      }
    }
    function publishPending() { frame = 0; for (const [axis, view] of pending) views[axis] = view; pending.clear() }
    const visible = () => { if (!document.hidden) { publishPending(); worker?.postMessage({ type: 'refresh' }) } }
    document.addEventListener('visibilitychange', visible)
    worker.postMessage({ type: 'start' })
    void fetch('/progress.v1.json', { cache: 'no-store' }).then(response => response.ok && response.headers.get('content-type')?.includes('json') ? response.json() : undefined).then(value => progress = value).catch(() => {})
    let short = false
    try { const day = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Seoul' }); short = localStorage.getItem('crypto-desk-open-day') === day; localStorage.setItem('crypto-desk-open-day', day) } catch {}
    const splash = setTimeout(() => showSplash = false, window.matchMedia('(prefers-reduced-motion: reduce)').matches || reduced ? 150 : short ? 2000 : 4000)
    const failSafe = setTimeout(() => showSplash = false, 6000)
    return () => { clearInterval(ageTimer); clearTimeout(splash); clearTimeout(failSafe); cancelAnimationFrame(frame); document.removeEventListener('visibilitychange', visible); worker?.postMessage({ type: 'close' }); worker?.terminate() }
  })
  $effect(() => {
    document.documentElement.dataset.theme = theme
    document.documentElement.dataset.reduced = String(reduced)
    try { localStorage.setItem('crypto-desk-display', JSON.stringify({ theme, reduced, sidebar, zone })) } catch {}
  })
  function navigate(destination: string) { page = destination; palette?.close(); requestAnimationFrame(() => heading?.focus()) }
  function refresh() { worker?.postMessage({ type: 'refresh' }) }
  function onKey(event: KeyboardEvent) {
    if (showSplash) { showSplash = false; return }
    const target = event.target as HTMLElement
    if (target.matches('input, textarea, select') || target.isContentEditable) return
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' || event.key === '/') {
      event.preventDefault(); paletteQuery = ''; palette.showModal()
    }
  }
  async function copyCommand(command: string) { try { await navigator.clipboard.writeText(command); copied = command } catch { copied = 'COPY_UNAVAILABLE · 아래 문구를 선택해 복사하십시오' } }
  function isPackage(row: Row) { return !isActivationRecord(row) && (String(row.kind ?? '').toUpperCase().includes('PACKAGE') || row.package_id != null) }
  function isSummary(row: Row) { return row.kind == null || row.kind === 'SUMMARY' }
  function isStorage(row: Row) { return row.kind === 'storage' || row.kind === 'STORAGE' || row.used_bytes != null || row.cap_bytes != null }
</script>

<svelte:window onkeydown={onKey} />
<div class="desk" bind:this={root} class:reduce-motion={reduced} data-sidebar={sidebar}>
  <a class="skip-link" href="#main">본문으로 건너뛰기</a>
  <header class="topbar">
    <button class="icon-button" onclick={() => sidebar = sidebar === 'expanded' ? 'rail' : sidebar === 'rail' ? 'closed' : 'expanded'} aria-label="사이드바 {sidebar === 'closed' ? '열기' : '전환'}" aria-expanded={sidebar === 'expanded'}>☰</button>
    <a class="brand" href="#brief" onclick={() => navigate('brief')}>CRYPTO <span>v3</span></a>
    <span class="chip paper">PAPER-SHADOW</span>
    <div class="top-state"><span class="chip" class:warn={connection !== 'CONNECTED'}>{connection === 'CONNECTED' ? 'SURFACE 연결' : connection}</span>
      <span class="chip" class:warn={authority?.authority_mode !== 'CLEAR' && authority?.authority_mode !== 'Clear'}>{authority?.authority_mode ?? '권한 미확인'} <span class="mono">{authority?.kill_epoch != null ? `e${authority.kill_epoch}` : ''}</span>{#if views.health?.state === 'STALE'} · STALE{/if}</span>
      {#if runtime}<span class="chip" class:warn={heartbeatState !== 'READY'}>Runtime {heartbeatState === 'READY' ? 'heartbeat 정상' : heartbeatState === 'STALE' ? 'heartbeat STALE' : 'heartbeat 미게시'}</span>{/if}
      {#each watermarks.slice(0, 1) as row}<span class="chip warn">{row.watermark}</span>{/each}
    </div>
    <button class="quiet search-button" onclick={() => palette.showModal()} aria-label="페이지 검색">⌕ <span>페이지</span> <kbd>Ctrl K</kbd></button>
    <span class="snapshot-clock mono">{activeTime != null ? formatTime(activeTime, zone) : '커널 시각 미확인'}<small>{zone === 'UTC' ? 'UTC' : 'KST'} · projection</small></span>
  </header>

  <div class="market-tape" aria-label="5개 자산의 커널 투영 가격">
    {#if !assets.length}<span class="muted">가격 프로젝션을 기다립니다 · {views.assets?.reasons.join(' · ') || 'PROJECTION_UNAVAILABLE'}</span>
    {:else}{#each assets as row (row.key)}<button onclick={() => { symbol = String(row.symbol ?? 'BTC'); navigate('observe') }}><strong>{row.symbol}</strong><span class="mono">{formatScaled(row.price_e8, 8, 8)}</span><small>{row.price_basis === 'TRADE_PRINT' ? '마지막 trade' : row.price_basis === 'LAST_1M_CLOSE' ? '마지막 M1 종가' : row.status ?? '미확인'}{sourceIsStale(row, now) ? ' · SOURCE STALE' : ''}</small></button>{/each}{/if}
  </div>
  <div class="annunciator" aria-live="polite"><span class="lamp" class:connected={connection === 'CONNECTED'}></span>
    <span>{connection === 'CONNECTED' ? '읽기 전용 연결' : '연결 확인 중 · 마지막 기록은 현재 상태의 증거가 아닙니다'}</span>
    {#if coherence.state !== 'COHERENT'}<code class="cut-warning" title="{coherence.axes.join(', ')}">{coherence.state === 'MIXED' ? 'PROJECTION_CUT_MISMATCH · 원장 컷 불일치' : 'PROJECTION_INCOMPLETE · 축 수신 대기'}</code>{/if}
    {#if authority?.reason}<code>{authority.reason}</code>{/if}
    <small>결정 컷 120s · runtime heartbeat 30s · Surface 연결 별도</small>
    <span class="annun-end">원장 → Rust projection → Desk</span>
  </div>

  <div class="workspace">
    <aside class="sidebar" aria-label="주 메뉴"><nav>{#each pages as [id, label, icon]}
      <button aria-current={page === id ? 'page' : undefined} class:active={page === id} onclick={() => navigate(id)} title={label}><span class="nav-icon" aria-hidden="true">{icon}</span><span class="nav-label">{label}</span></button>
    {/each}</nav><div class="sidebar-foot"><button class="quiet" onclick={() => theme = theme === 'dark' ? 'light' : 'dark'} aria-label="테마 전환">{theme === 'dark' ? '☼' : '☾'} <span class="nav-label">{theme === 'dark' ? '라이트 모드' : '다크 모드'}</span></button></div></aside>
    <main id="main" tabindex="-1">
      <div class="page-head"><div><h1 tabindex="-1" bind:this={heading}>{headingLabel}</h1><p>{page === 'observe' ? `${symbol} · 지도 / 시나리오 / 근거` : page === 'trade' ? '기록된 판단, 핀과 보호 상태' : page === 'system' ? '권한과 데이터의 현재 증거' : '커널이 게시한 사실'}</p></div>
        <div class="page-tools">{#if page === 'observe' || page === 'trade'}<label class="sr-only" for="symbol-select">심볼</label><select id="symbol-select" bind:value={symbol}>{#each ['BTC', 'ETH', 'SOL', 'XRP', 'BNB'] as item}<option>{item}</option>{/each}</select>{/if}<button class="quiet" onclick={refresh}>↻ 새로 읽기</button></div>
      </div>

      {#if page === 'brief'}
        <AxisSection axis="assets" view={views.assets} columns={['symbol', 'price_e8', 'open_cards', 'status', 'last_close_us']} filter={row => row.open_time_us == null} referenceTime={activeTime} onretry={refresh} />
        <Briefing view={views.interpretation} referenceTime={activeTime} {zone} onselect={row => selectedRow = row} onretry={refresh}/>
        <AxisSection axis="capability" view={views.capability} columns={['symbol', 'capability', 'state', 'reason']} title="원천 상태" referenceTime={activeTime} onretry={refresh} />
        <AxisSection axis="cardbook" view={views.cardbook} columns={['symbol', 'variant', 'side', 'tf', 'net_room_e8', 'ttl_deadline_us', 'status', 'entry_allowed']} title="대기 시나리오" filter={isSummary} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh} />
      {:else if page === 'observe'}
        <section class="chart-section"><div class="section-head"><h2>{symbol} · 확정봉 / 원본 가격선</h2><div class="chart-tools"><label class="sr-only" for="tf-select">차트 시간대</label><select id="tf-select" bind:value={tf}>{#each ['M1', 'M5', 'M15', 'H1', 'H4', 'D1'] as item}<option>{item}</option>{/each}</select><ProjectionSource view={views.assets} referenceTime={activeTime}/></div></div><div class="chart-wrap"><PriceChart rows={views.assets?.snapshot?.rows ?? []} {symbol} {tf} {overlays} onselect={row => selectedRow = row}/></div>
          <details class="chart-data"><summary>봉과 지도 원본 표</summary><AxisSection axis="assets" view={views.assets} columns={['open_time_us', 'tf', 'open_e8', 'high_e8', 'low_e8', 'close_e8']} {symbol} filter={row => row.open_time_us != null && row.tf === tf} onretry={refresh}/><AxisSection axis="map" view={views.map} columns={['tf', 'phase', 'lo_e8', 'hi_e8']} {symbol} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/></details></section>
        <AxisSection axis="cardbook" view={views.cardbook} columns={['variant', 'side', 'tf', 'net_room_e8', 'room_verdict', 'ttl_deadline_us', 'status', 'entry_allowed']} {symbol} filter={isSummary} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/>
        <AxisSection axis="whynot" view={views.whynot} columns={['kind', 'stage', 'ordinal', 'reference', 'truth', 'issue', 'reason', 'count', 'at_us']} {symbol} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/>
        <Flows view={views.derivs} {symbol} referenceTime={activeTime} {zone} onselect={row => selectedRow = row} onretry={refresh}/>
      {:else if page === 'trade'}
        <nav class="tabs" aria-label="자동매매 상세">{#each [['campaigns', '포지션'], ['orders', '주문'], ['capital', '공유 자본'], ['packages', '패키지 / 핀']] as [id, label]}<button aria-current={tab === id ? 'page' : undefined} class:active={tab === id} onclick={() => tab = id}>{label}</button>{/each}</nav>
        {#if tab === 'campaigns'}<AxisSection axis="campaigns" view={views.campaigns} columns={['symbol', 'side', 'qty_e8', 'average_e8', 'realtime_stop_e8', 'close_stop_e8', 'management_reason', 'package_version']} title="포지션 · 핀과 보호" filter={isSummary} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/>
          <AxisSection axis="campaigns" view={views.campaigns} columns={['symbol', 'realized_e16', 'unrealized_e16', 'fees_e16', 'funding_e16', 'net_e16', 'equity_delta_e16', 'thesis_phase', 'management_revision']} filter={isSummary} title="원장 순손익 · 관리 논지" onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/>
          <AxisSection axis="whynot" view={views.whynot} columns={['symbol', 'package_id', 'recipe', 'reason', 'source_ref']} title="왜 진입하지 않았나" referenceTime={activeTime} onretry={refresh}/>
        {:else if tab === 'orders'}<AxisSection axis="orders" view={views.orders} columns={['kind','symbol','side','grant_qty_e8','current_target_e8','remaining_qty_e8','current_emergency_e8','current_u_e8','limit_e8','qty_e8','fill_price_e8','fee_e16','state','pending_cancel','reduce_only','filled_at_us']} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/>
        {:else if tab === 'capital'}<AxisSection axis="capital" view={views.capital} columns={['kind', 'symbol', 'equity_e16', 'notional_e16', 'planned_risk_e16', 'filled_risk_e16', 'outstanding_risk_e16', 'claim_total_e16', 'cost_budget_e16', 'net_e16', 'status']} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/>
        {:else}<AxisSection axis="health" view={views.health} columns={['value', 'registry_generation', 'technical_status', 'economic_status', 'state']} filter={isPackage} title="활성 패키지 · 기술 적격 / 경제성" onclick={row => selectedRow = row} onretry={refresh}/>
          <AxisSection axis="campaigns" view={views.campaigns} columns={['symbol', 'package_id', 'package_version', 'registry_generation', 'card_revision', 'content_hash', 'ir_hash']} title="기존 캠페인의 불변 핀" filter={isSummary} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/>
        {/if}
      {:else if page === 'replay'}
        <AxisSection axis="replay" view={views.replay} columns={['run_key', 'state', 'steps', 'decision_hash', 'reason']} onclick={row => selectedRow = row} referenceTime={activeTime} onretry={refresh}/>
      {:else if page === 'progress'}
        <section class="axis-section"><h2>플랫폼 인수 진행률</h2>{#if progress}<details open><summary>정본 생성기 결과 · 읽기 전용</summary><pre>{JSON.stringify(progress, null, 2)}</pre></details>{:else}<div class="state-message"><strong>진행률 생성기 산출물 미게시</strong><code>PROGRESS_NOT_PUBLISHED</code><span>검증된 정본 값이 도착하면 표시합니다.</span></div>{/if}</section>
      {:else if page === 'storage'}
        <AxisSection axis="health" view={views.health} columns={['key','used_bytes','cap_bytes','free_bytes','watermark','state','observed_at_us','zone_as_of_us','free_observed_at_us','reason']} filter={isStorage} title="저장 예산 · 상한과 워터마크" onclick={row => selectedRow = row} onretry={refresh}/>
      {:else if page === 'system'}
        <AxisSection axis="health" view={views.health} columns={['kind','state','authority_mode','kill_epoch','value','observed_at_us','reason']} title="권한 · 런타임 · 정합" filter={row => !isPackage(row) && !isStorage(row) && !String(row.kind ?? '').startsWith('OPERATOR_RECEIPT') && !isActivationRecord(row)} onclick={row => selectedRow = row} onretry={refresh}/>
        <OperatorReceipts view={views.health} onselect={row => selectedRow = row} onretry={refresh}/>
        <ActivationReceipts view={views.health} onselect={row => selectedRow = row} onretry={refresh}/>
        <AxisSection axis="capability" view={views.capability} columns={['symbol', 'capability', 'state', 'as_of_us', 'reason']} referenceTime={activeTime} onretry={refresh}/>
      {:else if page === 'settings'}
        <section class="axis-section preferences"><h2>표시 설정</h2><div><label for="theme">테마</label><select id="theme" bind:value={theme}><option value="dark">다크</option><option value="light">라이트</option></select></div>
          <div><label for="sidebar">사이드바</label><select id="sidebar" bind:value={sidebar}><option value="expanded">펼침</option><option value="rail">레일</option><option value="closed">닫힘</option></select></div>
          <div><label for="zone">시간대</label><select id="zone" bind:value={zone}><option value="Asia/Seoul">KST</option><option value="UTC">UTC</option></select></div>
          <div><label for="motion">모션 줄이기</label><input id="motion" type="checkbox" bind:checked={reduced}/></div>
        </section>
        <section class="axis-section"><h2>계약 정보</h2><div class="table-scroll"><table><thead><tr><th scope="col">축</th><th scope="col">스키마</th><th scope="col">세대</th><th scope="col">상태</th></tr></thead><tbody>{#each AXES as axis}<tr><td>{axis}</td><td class="mono">{views[axis]?.snapshot?.schema ?? `readmodel.${axis}.v1`}</td><td class="mono">{views[axis]?.snapshot?.gen ?? '미확인'}</td><td>{views[axis]?.state ?? 'LOADING'}</td></tr>{/each}</tbody></table></div></section>
        <section class="axis-section command-guide"><h2>Native 명령 참고 · 복사 전용</h2><p>기존 ./ctl 단일 inbox writer가 QUEUED와 원래 seq·nonce를 반환합니다. 실제 소비는 시스템 화면의 확정 cut receipt로 확인합니다. 이 화면은 명령을 실행하지 않습니다. 전체 감축과 킬 해제는 대표님 승인 사항입니다.</p>
          {#each [['진입 차단', './ctl bot kill-manual --backend native --entries-only --reason "<note>" --nonce "<unique-nonce>"'], ['전체 감축 · 대표님 승인', './ctl bot kill-manual --backend native --reason "<note>" --nonce "<unique-nonce>"'], ['킬 해제 · 대표님 승인', './ctl bot kill-clear --backend native --reason "<note>" --nonce "<unique-nonce>"']] as [label, command]}
            <div class="command-row"><span>{label}</span><code>{command}</code><button class="quiet" onclick={() => copyCommand(command)}>복사</button></div>
          {/each}{#if copied}<p class="muted">{copied.startsWith('COPY_UNAVAILABLE') ? copied : '복사됨 · 명령은 실행되지 않았습니다'}</p>{/if}
        </section>
      {/if}
      <footer class="desk-footer">PAPER-SHADOW · 매매 판단·손익 계산은 Rust 커널이 소유합니다. <span>연결: {connection}</span></footer>
    </main>
  </div>
  <RecordDialog row={selectedRow} related={selectedRelated} activation={selectedActivation} onclose={() => selectedRow = undefined}/>
  <dialog bind:this={palette} class="palette" aria-labelledby="palette-title"><h2 id="palette-title">페이지 이동</h2><label class="sr-only" for="palette-query">페이지 검색</label><input id="palette-query" bind:value={paletteQuery} placeholder="페이지 이름 검색" autocomplete="off"/>
    <nav>{#each pages.filter(([, label]) => label.includes(paletteQuery)) as [id, label, icon]}<button onclick={() => navigate(id)}><span aria-hidden="true">{icon}</span> {label}</button>{/each}</nav><button class="quiet" onclick={() => palette.close()}>닫기 · Esc</button></dialog>
  {#if showSplash}<div class="splash" role="status"><button class="splash-dismiss" onclick={() => showSplash = false} aria-label="시작 화면 건너뛰기"><span class="splash-word">CRYPTO</span><span class="splash-sub">v3 paper-shadow desk</span>
    <span class="boot-checks"><span>Surface <b>{connection}</b></span><span>Readmodel <b>{views.health?.state ?? 'LOADING'}</b></span><span>Authority <b>{authority?.authority_mode ?? 'UNVERIFIED'}</b></span><span>Capability <b>{views.capability?.state ?? 'LOADING'}</b></span></span><small>아무 키 또는 클릭으로 열기</small></button></div>{/if}
</div>
