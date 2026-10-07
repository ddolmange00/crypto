<script lang="ts">
  import AxisSection from './AxisSection.svelte'
  import type { AxisView, Row } from './transport'
  import { activationReceiptView } from './activation-receipts'
  let { view, onselect, onretry }: { view?: AxisView; onselect: (row: Row) => void; onretry: () => void } = $props()
  const receipts = $derived(activationReceiptView(view))
  const scope = $derived(receipts?.snapshot?.rows.find(row => row.kind === 'ACTIVATION_RECEIPT_SCOPE'))
</script>

<section class="axis-section command-guide" aria-labelledby="activation-contract">
  <h2 id="activation-contract">패키지 activation · 원래 처리 근거</h2>
  <p>QUEUED는 로컬 transport 기록입니다. STAGED는 미확정 입력이며 적용 완료로 표시하지 않습니다. APPLIED / REFUSED는 원래 P0 결과와 확정 R11 cut의 증거가 함께 게시된 경우입니다. transport seq는 kill cursor나 registry 세대가 아닙니다.</p>
  <p>MISSING에서 원래 journal 결과와 적용 시각이 남아 있어도 과거 적용 cut의 근거는 미확인입니다. 요청 package 범위, 게시된 카드, 기존 캠페인의 불변 핀은 상세에서 원래 identity로 연결됩니다.</p>
  {#if scope}<p class="inline-reason"><code>{scope.state} · {scope.reason} · 제외된 최근 cache 기록 {scope.evicted_receipts ?? '미확인'}</code></p>{/if}
</section>
<AxisSection axis="health" view={receipts} title="패키지 요청 · command / nonce별 원래 receipt"
  columns={['transport_seq','command_id','nonce','state','activation_verdict','expected_generation','activation_generation','requested_at_us','activation_applied_at_us','confirmed_cut_us','reason']}
  filter={row => row.kind === 'ACTIVATION_RECEIPT'} onclick={onselect} onretry={onretry}/>
