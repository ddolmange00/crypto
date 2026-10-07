<script lang="ts">
  import type { AxisView } from './transport'
  import { formatTime } from './format'
  let { view, referenceTime }: { view?: AxisView; referenceTime?: number } = $props()
  const stale = $derived(view?.state === 'STALE' || (referenceTime !== undefined && view?.snapshot && view.snapshot.as_of !== referenceTime))
</script>

<div class="section-source">
  {#if stale}<span class="chip warn">STALE</span>{/if}
  {#if view?.snapshot}
    <details class="source"><summary title="출처 정보">{formatTime(view.snapshot.as_of)} <span>↗</span></summary>
      <dl><dt>Schema</dt><dd>{view.snapshot.schema}</dd><dt>Generation</dt><dd>{view.snapshot.gen}</dd>
        <dt>Policy</dt><dd>{view.snapshot.policy_fingerprint}</dd><dt>Ledger</dt><dd>{view.snapshot.ledger_ref}</dd>
        <dt>Projection</dt><dd>{view.snapshot.readmodel_path}</dd></dl>
    </details>
  {:else}<span class="muted mono">{view?.state ?? 'LOADING'}</span>{/if}
</div>
