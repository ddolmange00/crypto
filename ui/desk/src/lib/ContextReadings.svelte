<script lang="ts">
  import type { AxisView, Row } from './transport'
  import { CONTEXT_LABELS, selectedContextRows } from './context-view'
  import { formatField, formatTime } from './format'
  import { LABELS } from './fields'
  import ProjectionSource from './ProjectionSource.svelte'
  let { view, symbol, kinds, title, referenceTime, zone = 'Asia/Seoul', onselect }: {
    view?: AxisView; symbol: string; kinds: string[]; title: string; referenceTime?: number; zone?: string; onselect: (row: Row) => void;
  } = $props()
  const records = $derived(selectedContextRows(view?.snapshot?.rows ?? [], symbol, kinds, referenceTime))
  const available = $derived(records.filter(row => row.status !== 'MISSING' && row.status !== 'UNSUPPORTED'))
  const missing = $derived(records.filter(row => row.status === 'MISSING' || row.status === 'UNSUPPORTED'))
  const values = ['risk', 'direction', 'value', 'value_e8', 'percentile_e8', 'price_e8', 'z_e8', 'dollar_change_bp', 'rates_change_bp']
</script>

<section class="axis-section native-context" aria-label={title}>
  <div class="section-head"><h2>{title}</h2><ProjectionSource {view} {referenceTime}/></div>
  <p class="context-caution">기록된 컨텍스트 · 방향은 확률이나 매매 결정이 아닙니다.</p>
  {#if !records.length}<div class="state-message"><strong>{view?.state === 'LOADING' || !view ? '커널 기록을 읽는 중' : '실제 평가 기록 미게시'}</strong><code>{view?.reasons.join(' · ') || 'NO_NATIVE_ASSESSMENT_ROWS'}</code></div>
  {:else}{#if !available.length}<p class="context-reason">NATIVE_READING_DISABLED_OR_MISSING_AT_ASSESSMENT</p>{/if}<div class="context-records">{#each available as row (row.key)}
    <article class="context-record">
      <div class="context-record-head"><h3>{CONTEXT_LABELS[String(row.kind)] ?? row.kind}</h3><span class="chip" class:warn={row.status === 'MISSING' || row.status === 'UNSUPPORTED' || row.status === 'FALLBACK'}>{row.status}</span><button class="row-action" onclick={() => onselect(row)} aria-label="{CONTEXT_LABELS[String(row.kind)] ?? row.kind} 원본 보기">근거 ↗</button></div>
      {#if row.status !== 'MISSING' && row.status !== 'UNSUPPORTED'}
        <dl class="context-values">{#each values.filter(field => row[field] != null) as field}<div><dt>{row.kind === 'MACRO_REGIME' && field === 'value_e8' ? 'VIX' : LABELS[field] ?? field}</dt><dd class="mono">{formatField(field, row[field])}</dd></div>{/each}</dl>
        {#if row.statement}<p class="context-statement">{row.statement}</p>{/if}
      {/if}
      {#if row.reason}<code class="context-reason">{row.reason}</code>{/if}
      <div class="context-stamps"><span>평가 <time class="mono">{formatTime(row.assessed_at_us, zone)}</time></span><span>원본 가용 <time class="mono">{formatTime(row.available_at_us, zone)}</time></span>{#if row.evidence_fed != null}<span>{row.evidence_fed ? '해당 book step에 공급됨' : '평가됨 · evidence 미공급'}</span>{/if}</div>
    </article>
  {/each}</div>{#if missing.length}<details class="source-history"><summary>원래 평가의 결손 · {missing.length}개</summary><ul class="context-missing">{#each missing as row (row.key)}<li><span>{CONTEXT_LABELS[String(row.kind)] ?? row.kind}</span><code>{row.reason}</code><button class="row-action" onclick={() => onselect(row)}>기록 ↗</button></li>{/each}</ul></details>{/if}{/if}
</section>
