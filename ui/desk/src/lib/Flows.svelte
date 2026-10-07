<script lang="ts">
  import type { AxisView, Row } from './transport'
  import { FLOW_KINDS } from './context-view'
  import ContextReadings from './ContextReadings.svelte'
  import AxisSection from './AxisSection.svelte'
  let { view, symbol, referenceTime, zone = 'Asia/Seoul', onselect, onretry }: { view?: AxisView; symbol: string; referenceTime?: number; zone?: string; onselect: (row: Row) => void; onretry: () => void } = $props()
</script>

<ContextReadings {view} {symbol} kinds={FLOW_KINDS} title="{symbol} · 실제 평가된 파생 컨텍스트" {referenceTime} {zone} {onselect}/>
<AxisSection axis="derivs" {view} {symbol} title="청산 추정 · 마지막 평가 스냅샷" columns={['lo_e8','hi_e8','long_liq_e8','short_liq_e8','assessed_at_us','available_at_us','provenance']} filter={row => row.kind === 'LIQ_BUCKET'} onclick={onselect} {referenceTime} {onretry}/>
<AxisSection axis="derivs" {view} {symbol} title="청산 / 옵션 보존 범위" columns={['kind','intervals','intervals_with_oi','intervals_with_venue','bucket_width_e8','visible_rows','total_rows','status','reason']} filter={row => ['LIQ_MAP','LIQ_TIME_GRID','OPTIONS_STRIKES'].includes(String(row.kind))} onclick={onselect} {referenceTime} {onretry}/>
<AxisSection axis="derivs" {view} {symbol} title="실제 수신한 시장 흐름" columns={['kind','price_e8','qty_e8','value_e8','secondary_e8','rate_e8','taker_buy_e8','taker_sell_e8','first_trade_id','last_trade_id','available_at_us','status','reason']} filter={row => row.scope !== 'LAST_NATIVE_BOOK_ASSESSMENT' && row.kind !== 'OI_AGGREGATE_SOURCE'} onclick={onselect} {referenceTime} {onretry}/>
<AxisSection axis="derivs" {view} {symbol} title="거래소 공통 OI · 정산 펀딩 원본" columns={['value_e8','rate_e8','complete','venues_expected','venues_present','funding_venues','source_at_us','available_at_us','status','reason']} filter={row => row.kind === 'OI_AGGREGATE_SOURCE'} onclick={onselect} {referenceTime} {onretry}/>
