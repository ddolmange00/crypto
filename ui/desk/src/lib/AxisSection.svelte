<script lang="ts">
  import type { Axis } from './readmodel.generated'
  import type { AxisView, Row } from './transport'
  import { formatTime, formatField } from './format'
  import { LABELS, TITLES } from './fields'
  import ProjectionSource from './ProjectionSource.svelte'
  import { sourceIsStale, sourceBudget } from './freshness'

  let { axis, view, columns, symbol = '', filter, title, onclick, referenceTime, onretry }: {
    axis: Axis; view?: AxisView; columns: string[]; symbol?: string; filter?: (row: Row) => boolean;
    title?: string; onclick?: (row: Row) => void; referenceTime?: number; onretry?: () => void;
  } = $props()
  let page = $state(0)
  let now = $state(Date.now())
  $effect(() => { const timer = setInterval(() => now = Date.now(), 1000); return () => clearInterval(timer) })
  const filtered = $derived((view?.snapshot?.rows ?? []).filter(row => (!symbol || !row.symbol || row.symbol === symbol) && (!filter || filter(row))))
  const rows = $derived(filtered.slice(page * 50, page * 50 + 50))
  $effect(() => { axis; symbol; filter; view?.snapshot?.gen; page = 0 })
</script>

<section class="axis-section" aria-labelledby="section-{axis}-{title ?? ''}">
  <div class="section-head">
    <h2 id="section-{axis}-{title ?? ''}">{title ?? TITLES[axis]}</h2>
    <ProjectionSource {view} {referenceTime}/>
  </div>
  {#if !view || view.state === 'LOADING'}
    <div class="state-message skeleton"><strong>프로젝션을 읽는 중</strong><span>{axis} · 실제 커널 기록을 기다립니다</span></div>
  {:else if view.state === 'ERROR' || view.state === 'UNSUPPORTED'}
    <div class="state-message"><strong>{view.state === 'UNSUPPORTED' ? '지원 계약 확인 필요' : '조회 실패'}</strong>
      <code>{view.reasons.join(' · ') || 'PROJECTION_UNAVAILABLE'}</code>
      {#if view.snapshot}<span>마지막 수신 기록: {formatTime(view.snapshot.as_of)} · 현재 상태는 미확인</span>{/if}
      <button class="quiet" onclick={onretry}>다시 읽기</button>
    </div>
  {:else if !filtered.length}
    <div class="state-message"><strong>{symbol ? `${symbol} 기록 미발견` : '아직 게시된 기록이 없습니다'}</strong>
      <code>{view.reasons.join(' · ') || (symbol ? 'NO_ROWS_FOR_SELECTED_SYMBOL' : 'NO_PROJECTED_ROWS')}</code></div>
  {:else}
    {#if view.reasons.length}<p class="inline-reason"><code>{view.reasons.join(' · ')}</code></p>{/if}
    <div class="table-scroll"><table><caption class="sr-only">{title ?? TITLES[axis]} · 커널 원본 투영</caption>
      <thead><tr>{#each columns as column}<th scope="col">{LABELS[column] ?? column}</th>{/each}{#if onclick}<th scope="col">근거</th>{/if}</tr></thead>
      <tbody>{#each rows as row (row.key)}<tr>
        {#each columns as column}<td class:mono={column !== 'statement'} class:status={column.includes('status') || column === 'state'} title={formatField(column, row[column])}>{formatField(column, row[column])}{#if (column === 'status' || column === 'state') && sourceIsStale(row, now)} <span class="chip warn" title="원천 시각 기준 {sourceBudget(row)! / 1000}s 표시 예산">SOURCE STALE</span>{/if}</td>{/each}
        {#if onclick}<td><button class="row-action" onclick={() => onclick?.(row)} aria-label="{row.symbol ?? row.key} 근거 보기">상세 ↗</button></td>{/if}
      </tr>{/each}</tbody>
    </table></div>
    {#if filtered.length > 50}<div class="pagination"><button class="quiet" disabled={page === 0} onclick={() => page--}>이전</button>
      <span>{page + 1} 페이지 · {filtered.length}개 기록</span><button class="quiet" disabled={page * 50 + 50 >= filtered.length} onclick={() => page++}>다음</button></div>{/if}
  {/if}
</section>
