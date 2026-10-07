import test from 'node:test'
import assert from 'node:assert/strict'
import { calendarDays, latestDailyRows, selectedContextRows, relatedTextQuotes } from '../src/lib/context-view.ts'
import { formatField } from '../src/lib/format.ts'
import type { Row } from '../src/lib/transport.ts'

const cut = 1_791_244_800_000_000
test('an actual assessment keeps its original source/assessment clocks and exact values', () => {
  const row: Row = { key:'evaluated',symbol:'BTC',kind:'SENTIMENT',scope:'LAST_NATIVE_BOOK_ASSESSMENT',assessed_at_us:cut-3_600_000_000,available_at_us:cut-86_400_000_000,value_e8:'123456789012345678901',status:'ASSESSED' }
  const later: Row = { ...row,key:'future',available_at_us:cut+1 }
  assert.deepEqual(selectedContextRows([row,later], 'BTC',['SENTIMENT'],cut),[row])
  assert.equal(row.assessed_at_us,cut-3_600_000_000)
  assert.equal(formatField('value_e8',row.value_e8),'1,234,567,890,123.45678901')
  assert.equal(formatField('first_trade_id','18446744073709551615'),'18446744073709551615')
  assert.deepEqual(selectedContextRows([row], 'BTC',['SENTIMENT']),[])
})
test('the six-week grid includes a future release only when its original schedule was known at the cut', () => {
  const start = cut-32_400_000_000
  const rows: Row[] = [
    {key:'coverage',kind:'CALENDAR_COVERAGE',window_start_us:start,window_end_us:start+42*86_400_000_000,coverage_start_us:start,coverage_end_us:start+42*86_400_000_000},
    {key:'known',kind:'CALENDAR_EVENT',event:'CPI',release_at_us:start+86_400_000_000,available_at_us:cut-1},
    {key:'future-notice',kind:'CALENDAR_EVENT',event:'NFP',release_at_us:start+2*86_400_000_000,available_at_us:cut+1},
  ]
  const days = calendarDays(rows,cut)
  assert.equal(days.length,42)
  assert.deepEqual(days.flatMap(day=>day.events.map(event=>event.key)),['known'])
  assert.equal(calendarDays([{...rows[0],window_end_us:start+43*86_400_000_000}],cut).length,0)
})
test('daily source selection and text quote detail never fabricate future values or article fields', () => {
  const rows: Row[] = [
    {key:'old',kind:'MACRO_DAILY',series:'SP500',value_e8:'100',source_at_us:cut-2,available_at_us:cut-2},
    {key:'last',kind:'MACRO_DAILY',series:'SP500',value_e8:'200',source_at_us:cut-1,available_at_us:cut-1},
    {key:'future',kind:'MACRO_DAILY',series:'SP500',value_e8:'999',source_at_us:cut,available_at_us:cut+1},
    {key:'future-day',kind:'MACRO_DAILY',series:'SP500',value_e8:'999',source_at_us:cut+1,available_at_us:cut-1},
    {key:'quote1',kind:'TEXT_QUOTE',input_hash:'same',source_ref:'record-a',evidence_quote:'actual preserved quote'},
    {key:'quote2',kind:'TEXT_QUOTE',input_hash:'same',source_ref:'record-b',evidence_quote:'different original row'},
  ]
  assert.deepEqual(latestDailyRows(rows,cut).map(row=>row.key),['last'])
  assert.deepEqual(relatedTextQuotes(rows,{key:'record-a',input_hash:'same'}).map(row=>row.key),['quote1'])
  assert.deepEqual(relatedTextQuotes(rows,{key:'selected',kind:'TEXT_SELECTED',source_ref:'record-a',input_hash:'same'}).map(row=>row.key),['quote1'])
  assert.equal('headline' in rows[4],false)
})

test('cached quotes survive a raw tail and bind the same original index, symbol and assessment once', () => {
  const selected: Row = { key:'BTC:evaluated:TEXT_SELECTED',kind:'TEXT_SELECTED',symbol:'BTC',source_ref:'raw:text:0',assessed_at_us:cut-60_000_000 }
  const quote: Row = { key:'BTC:evaluated:TEXT_SELECTED:0:quote:0',kind:'TEXT_SELECTED_QUOTE',symbol:'BTC',source_ref:'raw:text:0',assessed_at_us:cut-60_000_000,ordinal:0,evidence_quote:'original retained quote' }
  const rows: Row[] = [quote,{...quote,key:'other-symbol',symbol:'ETH'},{...quote,key:'other-assessment',assessed_at_us:cut},{...quote,key:'other-original-index',source_ref:'raw:text:1'}]
  assert.deepEqual(relatedTextQuotes(rows,selected),[quote])
  const raw: Row = { key:'raw:text:0:quote:0',kind:'TEXT_QUOTE',source_ref:'raw:text:0',ordinal:0,evidence_quote:'original retained quote' }
  assert.deepEqual(relatedTextQuotes([...rows,raw],selected),[quote])
  assert.deepEqual(relatedTextQuotes([...rows,raw],{key:'raw:text:0',kind:'TEXT_CLASSIFICATION'}),[raw])
})
