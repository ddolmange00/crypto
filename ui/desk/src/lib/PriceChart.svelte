<script lang="ts">
  import { onMount } from 'svelte'
  import type { Row } from './transport'
  import { chartPrice, chartTime, formatScaled } from './format'
  import type { PriceOverlay, OverlayGroup } from './overlays'
  import type { IChartApi, ISeriesApi, IPriceLine, UTCTimestamp } from 'lightweight-charts'
  let { rows = [], symbol, tf = 'M1', overlays = [], onselect }: { rows: Row[]; symbol: string; tf?: string; overlays?: PriceOverlay[]; onselect?: (row: Row) => void } = $props()
  let host: HTMLDivElement
  let chart: IChartApi | undefined
  let series: ISeriesApi<'Candlestick'> | undefined
  let priceLines: IPriceLine[] = []
  let coordinates = $state<{ overlay: PriceOverlay; y: number }[]>([])
  let above = $state<PriceOverlay[]>([])
  let below = $state<PriceOverlay[]>([])
  let unscaled = $state<PriceOverlay[]>([])
  let paneHeight = $state(0)
  let coordinateFrame: number | undefined
  let enabled = $state<Record<OverlayGroup, boolean>>({ map: true, scenario: true, protection: true, options: true })
  const colors = { map: '#788aa8', scenario: '#bda2f7', protection: '#ee9d63', options: '#4dc4bd' }
  const bars = $derived(rows.filter(row => row.symbol === symbol && row.open_time_us != null && row.tf === tf))
  const visibleOverlays = $derived(overlays.filter(item => enabled[item.group]))
  onMount(() => {
    let cancelled = false
    void import('lightweight-charts').then(({ createChart, CandlestickSeries }) => {
      if (cancelled) return
      chart = createChart(host, { autoSize: true, layout: { background: { color: '#0b1220' }, textColor: '#aab6ca' },
        grid: { vertLines: { color: '#18243b' }, horzLines: { color: '#18243b' } },
        rightPriceScale: { borderColor: '#22314f', autoScale: true }, timeScale: { borderColor: '#22314f', timeVisible: true },
        localization: { locale: 'ko-KR' } })
      series = chart.addSeries(CandlestickSeries, { upColor: '#ff5468', downColor: '#4a8dff', borderVisible: false,
        wickUpColor: '#ff5468', wickDownColor: '#4a8dff' })
      chart.timeScale().subscribeVisibleLogicalRangeChange(scheduleCoordinates)
      chart.timeScale().subscribeSizeChange(scheduleCoordinates)
      chart.subscribeCrosshairMove(updateCoordinates)
      updateChart()
    })
    return () => { cancelled = true; if (coordinateFrame !== undefined) cancelAnimationFrame(coordinateFrame); chart?.remove(); chart = undefined; series = undefined }
  })
  function updateChart() {
    if (!series) return
    const data = bars.flatMap(row => {
      const time = chartTime(row.open_time_us), open = chartPrice(row.open_e8), high = chartPrice(row.high_e8), low = chartPrice(row.low_e8), close = chartPrice(row.close_e8)
      return time === undefined || open === undefined || high === undefined || low === undefined || close === undefined ? [] : [{ time: time as UTCTimestamp, open, high, low, close }]
    }).sort((left, right) => Number(left.time) - Number(right.time))
    const unique = new Map(data.map(bar => [bar.time, bar]))
    series.setData([...unique.values()])
    // The native candles in the visible time range determine the price scale.
    // All native lines remain attached; off-scale values stay in the price ladder.
    for (const line of priceLines) series.removePriceLine(line)
    priceLines = []
    for (const item of visibleOverlays) {
      const price = chartPrice(item.price)
      if (price !== undefined) priceLines.push(series.createPriceLine({ price, color: colors[item.group], lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: item.label }))
    }
    chart?.timeScale().fitContent()
    scheduleCoordinates()
  }
  function scheduleCoordinates() {
    if (coordinateFrame !== undefined) cancelAnimationFrame(coordinateFrame)
    coordinateFrame = requestAnimationFrame(() => { coordinateFrame = undefined; updateCoordinates() })
  }
  function updateCoordinates() {
    const candidates: { overlay: PriceOverlay; y: number }[] = []
    const higher: { overlay: PriceOverlay; y: number }[] = []
    const lower: { overlay: PriceOverlay; y: number }[] = []
    const unavailable: PriceOverlay[] = []
    paneHeight = chart?.paneSize().height ?? 0
    for (const overlay of visibleOverlays) {
      const price = chartPrice(overlay.price)
      const y = price === undefined ? null : series?.priceToCoordinate(price)
      if (y == null || !Number.isFinite(y) || paneHeight === 0) unavailable.push(overlay)
      else if (y < 0) higher.push({ overlay, y: Number(y) })
      else if (y > paneHeight) lower.push({ overlay, y: Number(y) })
      else candidates.push({ overlay, y: Number(y) })
    }
    candidates.sort((left, right) => left.y - right.y)
    above = higher.sort((left, right) => right.y - left.y).map(item => item.overlay)
    below = lower.sort((left, right) => left.y - right.y).map(item => item.overlay)
    unscaled = unavailable
    // Labels may hide at the same coordinate; every original line remains in the source list.
    coordinates = candidates.filter((item, index) => index === 0 || item.y - candidates[index - 1].y >= 16)
  }
  $effect(() => { bars; symbol; tf; visibleOverlays; updateChart() })
</script>

<nav class="overlay-controls" aria-label="차트 레이어">{#each [['map', '지도'], ['scenario', '시나리오'], ['protection', '보호 / 목표'], ['options', '옵션 벽']] as [id, label]}<button class="quiet" aria-pressed={enabled[id as OverlayGroup]} onclick={() => enabled[id as OverlayGroup] = !enabled[id as OverlayGroup]}>{label}</button>{/each}</nav>
<div class="scaled-chart"><div class="price-chart" role="img" aria-label="{symbol} {tf} 확정봉과 커널 가격선" bind:this={host} onwheel={scheduleCoordinates}></div>
  <div class="price-ladder" aria-label="확정봉 가격축과 범위 밖 원래 수준의 사다리">
    {#each coordinates as item (item.overlay.key)}<div class="price-tick" style:top="{item.y}px" style:color={colors[item.overlay.group]} title="{item.overlay.label} · {formatScaled(item.overlay.price, 8, 8)}"><span>{item.overlay.label}</span><b class="mono">{formatScaled(item.overlay.price, 8, 8)}</b></div>{/each}
    {#if above.length}
      <details class="ladder-overflow ladder-above">
        <summary><span>↑ 가격축 위 · {above.length}개</span><b class="mono">{formatScaled(above[0].price, 8, 8)}</b></summary>
        <div>{#each above as item (item.key)}<button class="quiet" style:color={colors[item.group]} onclick={() => onselect?.(item.source)} title="{item.label} · {formatScaled(item.price, 8, 8)}"><span>{item.label}</span><b class="mono">{formatScaled(item.price, 8, 8)}</b></button>{/each}</div>
      </details>
    {/if}
    {#if below.length}
      <details class="ladder-overflow ladder-below" style:top="{paneHeight}px">
        <summary><span>↓ 가격축 아래 · {below.length}개</span><b class="mono">{formatScaled(below[0].price, 8, 8)}</b></summary>
        <div>{#each below as item (item.key)}<button class="quiet" style:color={colors[item.group]} onclick={() => onselect?.(item.source)} title="{item.label} · {formatScaled(item.price, 8, 8)}"><span>{item.label}</span><b class="mono">{formatScaled(item.price, 8, 8)}</b></button>{/each}</div>
      </details>
    {/if}
  </div>
</div>
{#if !bars.length}<div class="chart-empty"><strong>{tf} 확정봉 프로젝션을 기다립니다</strong><code>BAR_PROJECTION_UNAVAILABLE</code></div>{/if}
{#if unscaled.length}<p class="ladder-status">{unscaled.length}개 수준의 가격축 좌표 미확인 · 원래 값은 가격선 출처에서 확인</p>{/if}
<details class="overlay-list"><summary>가격선 출처 · {visibleOverlays.length}개 · 겹친 가격선 포함 · 소유 축별 최대 40개 기록</summary><div>{#each visibleOverlays as item (item.key)}<button class="quiet" onclick={() => onselect?.(item.source)}>{item.label} <b class="mono">{formatScaled(item.price, 8, 8)}</b></button>{/each}</div></details>

<style>
  .ladder-overflow { position: absolute; left: 0; right: 0; z-index: 1; background: var(--s1); border-block: 1px solid var(--line); font-size: 9px; }
  .ladder-above { top: 0; }
  .ladder-below { transform: translateY(-100%); }
  .ladder-overflow summary { display: flex; flex-direction: column; gap: 2px; padding: 4px 6px; cursor: pointer; color: var(--ink2); }
  .ladder-overflow summary b { font-weight: 500; overflow-wrap: anywhere; }
  .ladder-overflow > div { max-height: 85px; overflow-y: auto; }
  .ladder-overflow button { width: 100%; display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 5px 6px; font-size: 9px; text-align: left; border-top: 1px solid var(--line); overflow-wrap: anywhere; }
  .ladder-overflow button b { font-weight: 500; }
  .ladder-status { margin-top: 8px; color: var(--ink3); font-size: 11px; }
</style>
