<script lang="ts">
  import AxisSection from './AxisSection.svelte'
  import type { AxisView, Row } from './transport'
  import { commandReceiptView } from './operator-receipts'
  let { view, onselect, onretry }: { view?: AxisView; onselect: (row: Row) => void; onretry: () => void } = $props()
  const receipts = $derived(commandReceiptView(view))
  const scope = $derived(receipts?.snapshot?.rows.find(row => row.kind === 'OPERATOR_RECEIPT_SCOPE'))
</script>

<section class="axis-section command-guide" aria-labelledby="operator-contract">
  <h2 id="operator-contract">Native 명령 처리 근거</h2>
  <p>QUEUED는 원래 inbox 기록 관측입니다. APPLIED는 원래 명령을 소비한 확정 cut의 증거이며, NO_OP는 커서를 소비했지만 권한 변경 row가 생기지 않은 경우입니다. REFUSED / STALE은 해당 cut에서 소비되지 않은 원래 입력입니다.</p>
  <p>명령별 적용 모드는 MODE_CHANGED의 원래 row에만 표시합니다. cut 종료 권한은 같은 cut의 다른 명령·inbox 관측까지 포함합니다. 과거 checkpoint 이전의 정확한 적용 cut은 이 세션 cache로 확인하지 않습니다.</p>
  {#if scope}<p class="inline-reason"><code>{scope.state} · {scope.reason} · 제외된 최근 cache 기록 {scope.evicted_receipts ?? '미확인'}</code></p>{/if}
</section>
<AxisSection axis="health" view={receipts} title="운영 명령 · nonce별 원래 receipt"
  columns={['inbox_seq','nonce','command','state','receipt_detail','requested_at_us','confirmed_cut_us','applied_authority_mode','cut_authority_after','reason']}
  filter={row => row.kind === 'OPERATOR_RECEIPT'} onclick={onselect} onretry={onretry}/>
