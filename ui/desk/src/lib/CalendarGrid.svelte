<script lang="ts">
  import type { AxisView, Row } from './transport'
  import { calendarDays, visibleSourceRows } from './context-view'
  import { formatTime } from './format'
  import ProjectionSource from './ProjectionSource.svelte'
  let { view, referenceTime, onselect }: { view?: AxisView; referenceTime?: number; onselect: (row: Row) => void } = $props()
  const days = $derived(calendarDays(view?.snapshot?.rows ?? [], referenceTime))
  const upcoming = $derived(visibleSourceRows(view?.snapshot?.rows ?? [], referenceTime).filter(row => row.kind === 'CALENDAR_EVENT' && Number(row.release_at_us) >= (referenceTime ?? Infinity)))
  const coverage = $derived(view?.snapshot?.rows.find(row => row.kind === 'CALENDAR_COVERAGE'))
</script>

<section class="axis-section calendar-section" aria-labelledby="calendar-title">
  <div class="section-head"><h2 id="calendar-title">경제지표 · 6주 KST</h2><ProjectionSource {view} {referenceTime}/></div>
  {#if !days.length}<div class="state-message"><strong>원래 달력 기록 미게시</strong><code>{coverage?.reason ?? 'NO_ORIGINAL_CALENDAR_OWNER'}</code></div>
  {:else}<div class="calendar-layout"><div><div class="calendar-board"><div class="calendar-weekdays" aria-hidden="true">{#each ['월','화','수','목','금','토','일'] as day}<span>{day}</span>{/each}</div>
    <div class="calendar-grid" role="list" aria-label="이번 주부터 6주간 알려진 발표 일정">{#each days as day (day.stamp)}
      <div class="calendar-day" role="listitem" class:outside={!day.covered} class:past={day.stamp + 86_400_000_000 <= (referenceTime ?? 0)}><time datetime={day.date}>{day.label}</time>
        {#each day.events as event (event.key)}<button onclick={() => onselect(event)} title="{event.event} · {formatTime(event.release_at_us)} · 원본 가용 {formatTime(event.available_at_us)}">{event.event}</button>{/each}
      </div>
    {/each}</div></div><p class="context-caution">빈 날짜는 발표 없음의 증거가 아닙니다. 컷까지 원래 알려진 일정만 표시합니다.</p></div>
    <div class="upcoming-releases"><h3>다가오는 발표</h3>{#if !upcoming.length}<p class="muted">보관된 예정 발표 0건</p><code>NO_KNOWN_UPCOMING_RELEASE_AT_CUT</code>{:else}<ol>{#each upcoming.slice(0, 12) as row (row.key)}<li><button onclick={() => onselect(row)}><strong>{row.event}</strong><time class="mono">{formatTime(row.release_at_us)}</time></button><small>원본 가용 {formatTime(row.available_at_us)}</small></li>{/each}</ol>{/if}<code class="context-reason">CONSENSUS_AND_PREVIOUS_VALUE_NOT_RETAINED_IN_NATIVE_OWNER</code></div>
  </div>{/if}
</section>
