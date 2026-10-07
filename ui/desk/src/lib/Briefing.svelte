<script lang="ts">
  import type { AxisView, Row } from './transport'
  import { BRIEFING_KINDS, latestDailyRows, visibleSourceRows } from './context-view'
  import { formatField, formatTime } from './format'
  import AxisSection from './AxisSection.svelte'
  import ContextReadings from './ContextReadings.svelte'
  import CalendarGrid from './CalendarGrid.svelte'
  import ProjectionSource from './ProjectionSource.svelte'
  let { view, referenceTime, zone = 'Asia/Seoul', onselect, onretry }: { view?: AxisView; referenceTime?: number; zone?: string; onselect: (row: Row) => void; onretry: () => void } = $props()
  let page = $state(0)
  const daily = $derived(latestDailyRows(view?.snapshot?.rows ?? [], referenceTime))
  const news = $derived(visibleSourceRows(view?.snapshot?.rows ?? [], referenceTime).filter(row => row.kind === 'TEXT_CLASSIFICATION'))
  const visibleNews = $derived(news.slice(page * 10, page * 10 + 10))
  const series: Record<string,string> = { SP500: 'S&P 500', VIXCLS: 'VIX', DGS10: '미 10년물 %', BROAD_DOLLAR: 'Broad dollar index' }
  $effect(() => { view?.snapshot?.gen; page = 0 })
</script>

<section class="axis-section daily-strip" aria-label="미국 거시 최초 발표 원본"><div class="section-head"><h2>미국 거시 · 최초 발표 기록</h2><ProjectionSource {view} {referenceTime}/></div>
  {#if !daily.length}<p class="context-reason">NO_ORIGINAL_DAILY_MACRO_ROWS_AT_CUT</p>{:else}<div class="daily-observations">{#each daily as row (row.key)}<button onclick={() => onselect(row)}><span>{series[String(row.series)] ?? row.series}</span><strong class="mono">{formatField('value_e8',row.value_e8)}</strong><small>관측 {formatTime(row.source_at_us,zone)} · 가용 {formatTime(row.available_at_us,zone)}</small></button>{/each}</div>{/if}
</section>
<ContextReadings {view} symbol="BTC" kinds={BRIEFING_KINDS} title="BTC · 실제 평가된 시장 컨텍스트" {referenceTime} {zone} {onselect}/>
<CalendarGrid {view} {referenceTime} {onselect}/>
<section class="axis-section text-classifications" aria-labelledby="classification-title"><div class="section-head"><h2 id="classification-title">뉴스 · 분류 원본</h2><ProjectionSource {view} {referenceTime}/></div>
  <p class="context-caution">원문 제목·URL·전문·발행자 미보존 · 분류 enum과 원래 인용문을 표시합니다.</p>
  {#if !news.length}<div class="state-message"><strong>원래 분류 outbox 기록 미게시</strong><code>NO_ORIGINAL_TEXT_OUTBOX_ROWS_AT_CUT</code></div>{:else}<ol class="text-feed">{#each visibleNews as row (row.key)}<li><div class="text-feed-head"><span class="chip" class:warn={row.status === 'FALLBACK'}>{row.status}</span><span>{row.event ?? 'FALLBACK 분류 기록'}</span><span class="muted">{row.affected_symbols != null ? `영향 ${row.affected_symbols || '없음'}` : `입력 ${row.instrument_ids || '미보존'}`}</span><button class="row-action" onclick={() => onselect(row)}>분류 / 인용 ↗</button></div>{#if row.statement}<p>{row.statement}</p>{/if}<div class="text-feed-meta"><span>{row.direction ?? row.reason}</span><span>{row.model} · {row.prompt_version}</span><time class="mono">가용 {formatTime(row.available_at_us,zone)} · 만료 {formatTime(row.expires_at_us,zone)}</time></div></li>{/each}</ol>
    {#if news.length > 10}<div class="pagination"><button class="quiet" disabled={page === 0} onclick={() => page--}>이전</button><span>{page + 1} 페이지 · {news.length}건</span><button class="quiet" disabled={(page + 1) * 10 >= news.length} onclick={() => page++}>다음</button></div>{/if}{/if}
</section>
<AxisSection axis="interpretation" {view} title="최근 서프라이즈 · MARKET_IMPLIED 기준" columns={['event','release_at_us','z_e8','direction','status','reason']} filter={row => row.kind === 'MACRO_SURPRISE_HISTORY'} onclick={onselect} {referenceTime} {onretry}/>
<details class="source-history"><summary>느린 데이터의 보관 원본 · 재평가 없음</summary><AxisSection axis="interpretation" {view} title="공포·탐욕 / 스테이블코인 / CFTC" columns={['axis','symbol','value_e8','source_at_us','available_at_us','status','reason']} filter={row => ['SENTIMENT_SOURCE','STABLECOIN_SOURCE','COT_SOURCE','CNN_SENTIMENT_SOURCE'].includes(String(row.kind))} onclick={onselect} {referenceTime} {onretry}/></details>
