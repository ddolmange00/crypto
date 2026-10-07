//! Bounded, handmade context presentation inputs. Every axis carries FIXTURE metadata.
use serde_json::{Value, json};

const CUT: i64 = 1_791_158_400_000_000;
const HOUR: i64 = 3_600_000_000;
const DAY: i64 = 24 * HOUR;

pub(super) fn append_rows(axis: &str, rows: &mut Vec<Value>) {
    match axis {
        "interpretation" => append_briefing(rows),
        "derivs" => append_flows(rows),
        _ => {}
    }
}

fn append_briefing(rows: &mut Vec<Value>) {
    for (series, value) in [
        ("SP500", "620025000000"),
        ("VIXCLS", "1825000000"),
        ("DGS10", "415000000"),
        ("BROAD_DOLLAR", "10412000000"),
    ] {
        rows.push(json!({"key":format!("fixture:daily:{series}"),"kind":"MACRO_DAILY","series":series,"scope":"ORIGINAL_SOURCE_ROWS","source_at_us":CUT-DAY,"available_at_us":CUT-HOUR,"value_e8":value,"segment":0,"source_ref":"fixture:daily-original","status":"FIRST_RELEASE_OBSERVATION"}));
    }
    rows.extend([
        json!({"key":"fixture:daily:future-day","kind":"MACRO_DAILY","series":"SP500","source_at_us":CUT+DAY,"available_at_us":CUT-HOUR,"value_e8":"99999900000000","scope":"ORIGINAL_SOURCE_ROWS","status":"FIXTURE_FUTURE_GUARD"}),
        json!({"key":"fixture:calendar:coverage","kind":"CALENDAR_COVERAGE","scope":"ORIGINAL_SOURCE_ROWS","coverage_start_us":CUT-7*DAY,"coverage_end_us":CUT+42*DAY,"window_start_us":CUT,"window_end_us":CUT+42*DAY,"status":"RECORDED_COVERAGE","source_ref":"fixture:calendar-original"}),
        json!({"key":"fixture:calendar:CPI","kind":"CALENDAR_EVENT","event":"CPI","scope":"ORIGINAL_SOURCE_ROWS","release_at_us":CUT+DAY,"available_at_us":CUT-DAY,"status":"KNOWN_SCHEDULE","source_ref":"fixture:calendar-original","reason":"CONSENSUS_AND_PREVIOUS_VALUE_NOT_RETAINED_IN_NATIVE_OWNER"}),
        json!({"key":"fixture:calendar:future-notice","kind":"CALENDAR_EVENT","event":"FUTURE_NOTICE_BLOCKED","scope":"ORIGINAL_SOURCE_ROWS","release_at_us":CUT+2*DAY,"available_at_us":CUT+DAY,"status":"FIXTURE_FUTURE_GUARD"}),
        json!({"key":"BTC:evaluated:MACRO_REGIME","symbol":"BTC","kind":"MACRO_REGIME","scope":"LAST_NATIVE_BOOK_ASSESSMENT","risk":"Neutral","above_trend":true,"value_e8":"1825000000","dollar_change_bp":"-24","rates_change_bp":"8","dollar_stress":false,"rates_stress":false,"assessed_at_us":CUT-60_000_000,"available_at_us":CUT-HOUR,"evidence_fed":true,"status":"ASSESSED","provenance":"C_MODELLED","source_ref":"fixture:last-assessed-context"}),
        json!({"key":"BTC:evaluated:SENTIMENT","symbol":"BTC","kind":"SENTIMENT","scope":"LAST_NATIVE_BOOK_ASSESSMENT","direction":"Fear","value_e8":"3200000000","assessed_at_us":CUT-60_000_000,"available_at_us":CUT-DAY,"evidence_fed":true,"status":"ASSESSED","source_ref":"fixture:last-assessed-context"}),
        json!({"key":"BTC:evaluated:CROSS_VENUE","symbol":"BTC","kind":"CROSS_VENUE","scope":"LAST_NATIVE_BOOK_ASSESSMENT","direction":"Positive","value_e8":"1234567","assessed_at_us":CUT-60_000_000,"available_at_us":CUT-120_000_000,"evidence_fed":true,"status":"ASSESSED","source_ref":"fixture:last-assessed-context"}),
        json!({"key":"BTC:evaluated:COT","symbol":"BTC","kind":"COT","scope":"LAST_NATIVE_BOOK_ASSESSMENT","assessed_at_us":CUT-60_000_000,"status":"MISSING","reason":"NATIVE_READING_DISABLED_OR_MISSING_AT_ASSESSMENT","evidence_fed":true}),
        json!({"key":"raw:text:7","kind":"TEXT_CLASSIFICATION","scope":"ORIGINAL_SOURCE_ROWS","instrument_ids":"BTC, ETH","affected_symbols":"BTC","event":"ETF_FLOW","direction":"POSITIVE","risk":"LOW","horizon":"DAYS","magnitude":1,"confidence_e8":"75000000","policy_tone":"NOT_STATED","statement":"ISOLATED_PRESENTATION_FIXTURE · 원래 인용 범위의 분류 기록","model":"fixture-classifier","prompt_version":"fixture-v1","input_hash":"fixture:same-input","generated_at_us":CUT-180_000_000,"available_at_us":CUT-120_000_000,"expires_at_us":CUT+HOUR,"status":"VALID","reason":"ARTICLE_HEADLINE_URL_AND_FULLTEXT_NOT_RETAINED","source_ref":"fixture:text-outbox"}),
        json!({"key":"raw:text:7:quote:0","kind":"TEXT_QUOTE","scope":"ORIGINAL_SOURCE_ROWS","ordinal":0,"input_hash":"fixture:same-input","evidence_quote":"FIXTURE_EXACT_QUOTE · 실제 원본 행 7의 인용문","available_at_us":CUT-120_000_000,"source_ref":"raw:text:7","status":"RECORDED_QUOTE"}),
        json!({"key":"raw:text:8:quote:0","kind":"TEXT_QUOTE","scope":"ORIGINAL_SOURCE_ROWS","ordinal":0,"input_hash":"fixture:same-input","evidence_quote":"FIXTURE_OTHER_ROW_QUOTE_MUST_NOT_MIX","available_at_us":CUT-120_000_000,"source_ref":"raw:text:8","status":"RECORDED_QUOTE"}),
        json!({"key":"raw:text:9","kind":"TEXT_CLASSIFICATION","scope":"ORIGINAL_SOURCE_ROWS","instrument_ids":"ETH","affected_symbols":null,"model":"fixture-classifier","prompt_version":"fixture-v1","input_hash":"fixture:fallback","generated_at_us":CUT-180_000_000,"available_at_us":CUT-120_000_000,"expires_at_us":CUT+HOUR,"status":"FALLBACK","reason":"Timeout","source_ref":"fixture:text-outbox"}),
        json!({"key":"BTC:evaluated:TEXT_SELECTED","symbol":"BTC","kind":"TEXT_SELECTED","scope":"LAST_NATIVE_BOOK_ASSESSMENT","instrument_ids":"BTC, ETH","affected_symbols":"BTC","event":"ETF_FLOW","direction":"POSITIVE","statement":"ISOLATED_PRESENTATION_FIXTURE · raw tail 밖에 남은 원래 선택 행 1","model":"fixture-classifier","prompt_version":"fixture-v1","input_hash":"fixture:outside-tail","assessed_at_us":CUT-60_000_000,"available_at_us":CUT-2*HOUR,"expires_at_us":CUT+HOUR,"evidence_fed":true,"status":"VALID","source_ref":"raw:text:1"}),
        json!({"key":"BTC:evaluated:TEXT_SELECTED:1:quote:0","symbol":"BTC","kind":"TEXT_SELECTED_QUOTE","scope":"LAST_NATIVE_BOOK_ASSESSMENT","input_hash":"fixture:outside-tail","ordinal":0,"evidence_quote":"FIXTURE_CACHED_QUOTE_OUTSIDE_RAW_TAIL","assessed_at_us":CUT-60_000_000,"available_at_us":CUT-2*HOUR,"evidence_fed":true,"source_ref":"raw:text:1","status":"RECORDED_QUOTE"}),
        json!({"key":"fixture:surprise:CPI","kind":"MACRO_SURPRISE_HISTORY","event":"CPI","direction":"Above","release_at_us":CUT-DAY,"available_at_us":CUT-DAY,"z_e8":"123456789","scope":"ORIGINAL_SOURCE_ROWS","status":"MEASURED_SOURCE_ROW","reason":"MARKET_IMPLIED_EXPECTATION;SURVEY_CONSENSUS_ACTUAL_AND_IMPLIED_LEVELS_NOT_RETAINED","source_ref":"fixture:surprise-original"}),
        json!({"key":"fixture:sentiment","kind":"SENTIMENT_SOURCE","axis":"SENTIMENT","value_e8":"3200000000","source_at_us":CUT-DAY,"available_at_us":CUT-DAY,"scope":"ORIGINAL_SOURCE_ROWS","status":"RECORDED_SOURCE_VALUE"}),
        json!({"key":"fixture:stablecoin","kind":"STABLECOIN_SOURCE","axis":"STABLECOIN_LIQUIDITY","value_e8":"123456789012345678901","source_at_us":CUT-DAY,"available_at_us":CUT-HOUR,"scope":"ORIGINAL_SOURCE_ROWS","status":"RECORDED_SOURCE_VALUE"}),
        json!({"key":"fixture:cot","kind":"COT_SOURCE","symbol":"BTC","axis":"COT","value_e8":null,"source_at_us":CUT-4*DAY,"release_at_us":CUT-DAY,"available_at_us":CUT-DAY,"scope":"ORIGINAL_SOURCE_ROWS","status":"INCOMPLETE_WEEK","reason":"MISSING_MARKET_OR_OPEN_INTEREST"}),
        json!({"key":"fixture:article-source","kind":"NEWS_ARTICLE_SOURCE","scope":"ORIGINAL_SOURCE_ROWS","status":"UNSUPPORTED","reason":"HEADLINE_URL_FULLTEXT_AND_PUBLISHER_NOT_RETAINED_IN_NATIVE_OUTBOX"}),
        json!({"key":"fixture:cnn","kind":"CNN_SENTIMENT_SOURCE","scope":"ORIGINAL_SOURCE_ROWS","status":"UNSUPPORTED","reason":"SOURCE_NOT_CONNECTED"}),
    ]);
}

fn append_flows(rows: &mut Vec<Value>) {
    rows.retain(|row| row.get("key").and_then(Value::as_str) != Some("fixture:pressure"));
    rows.extend([
        json!({"key":"BTC:evaluated:LIQ_MAP","symbol":"BTC","kind":"LIQ_MAP","scope":"LAST_NATIVE_BOOK_ASSESSMENT","source_at_us":CUT-60_000_000,"assessed_at_us":CUT-60_000_000,"available_at_us":CUT-120_000_000,"epoch_us":CUT-DAY,"bucket_width_e8":"10000000000","intervals":24,"intervals_with_oi":20,"intervals_with_venue":24,"visible_rows":3,"total_rows":3,"evidence_fed":true,"provenance":"D_ESTIMATED","status":"ASSESSED","source_ref":"fixture:last-assessed-liq"}),
        json!({"key":"BTC:evaluated:DVOL","symbol":"BTC","kind":"DVOL","scope":"LAST_NATIVE_BOOK_ASSESSMENT","value":"Elevated","value_e8":"6530000000","percentile_e8":"81000000","assessed_at_us":CUT-60_000_000,"available_at_us":CUT-HOUR,"evidence_fed":true,"status":"ASSESSED","source_ref":"fixture:last-assessed-options"}),
        json!({"key":"BTC:evaluated:GEX","symbol":"BTC","kind":"GEX","scope":"LAST_NATIVE_BOOK_ASSESSMENT","value":"Negative","value_e8":"-123456789012345678901","assessed_at_us":CUT-60_000_000,"available_at_us":CUT-HOUR,"evidence_fed":true,"status":"ASSESSED","source_ref":"fixture:last-assessed-options"}),
        json!({"key":"BTC:evaluated:CALL_WALL","symbol":"BTC","kind":"CALL_WALL","scope":"LAST_NATIVE_BOOK_ASSESSMENT","price_e8":"6410000000000","assessed_at_us":CUT-60_000_000,"available_at_us":CUT-HOUR,"evidence_fed":true,"status":"ASSESSED","source_ref":"fixture:last-assessed-options"}),
        json!({"key":"BTC:evaluated:PUT_WALL","symbol":"BTC","kind":"PUT_WALL","scope":"LAST_NATIVE_BOOK_ASSESSMENT","assessed_at_us":CUT-60_000_000,"evidence_fed":true,"status":"MISSING","reason":"NATIVE_READING_DISABLED_OR_MISSING_AT_ASSESSMENT"}),
        json!({"key":"BTC:evaluated:LIQ_TIME_GRID","symbol":"BTC","kind":"LIQ_TIME_GRID","scope":"LAST_NATIVE_BOOK_ASSESSMENT","assessed_at_us":CUT-60_000_000,"status":"UNSUPPORTED","reason":"PRICE_BUCKET_SNAPSHOT_ONLY;TIME_GRID_INTENSITY_AND_TOP3_NOT_RETAINED"}),
        json!({"key":"BTC:evaluated:OPTIONS_STRIKES","symbol":"BTC","kind":"OPTIONS_STRIKES","scope":"LAST_NATIVE_BOOK_ASSESSMENT","assessed_at_us":CUT-60_000_000,"status":"UNSUPPORTED","reason":"FULL_OPTIONS_CHAIN_STRIKE_EXPOSURES_AND_MAX_PAIN_NOT_RETAINED"}),
        json!({"key":"fixture:trade-minute","symbol":"BTC","kind":"TRADE_MINUTE","scope":"ORIGINAL_SOURCE_ROWS","source_at_us":CUT-120_000_000,"available_at_us":CUT-60_000_000,"taker_buy_e8":"120000000","taker_sell_e8":"100000000","first_trade_id":"18446744073709551614","last_trade_id":"18446744073709551615","status":"RECORDED_SOURCE_FACT","source_ref":"fixture:trade-minute"}),
        json!({"key":"fixture:oi-aggregate","symbol":"BTC","kind":"OI_AGGREGATE_SOURCE","scope":"ORIGINAL_SOURCE_ROWS","value_e8":"123456789012345678901","rate_e8":"-1250","source_at_us":CUT-HOUR,"available_at_us":CUT-120_000_000,"complete":true,"venues_expected":"binance, bybit","venues_present":"binance, bybit","funding_venues":"binance, bybit","status":"COMPLETE_HOUR","source_ref":"fixture:oi-original"}),
    ]);
    for index in 0..3_i64 {
        rows.push(json!({"key":format!("BTC:evaluated:LIQ_BUCKET:{index}"),"symbol":"BTC","kind":"LIQ_BUCKET","scope":"LAST_NATIVE_BOOK_ASSESSMENT","ordinal":index as u64,"lo_e8":(6_380_000_000_000_i64+index*10_000_000_000).to_string(),"hi_e8":(6_390_000_000_000_i64+index*10_000_000_000).to_string(),"long_liq_e8":"123456789012345678901","short_liq_e8":"1200000000","assessed_at_us":CUT-60_000_000,"source_at_us":CUT-60_000_000,"available_at_us":CUT-120_000_000,"evidence_fed":true,"provenance":"D_ESTIMATED","source_ref":"fixture:last-assessed-liq","status":"ASSESSED"}));
    }
}

pub(super) fn align_calendar(axis: &str, rows: &mut [Value], cut: i64) {
    if axis != "interpretation" {
        return;
    }
    let day = (cut + 9 * HOUR).div_euclid(DAY);
    let start = (day - (day + 3).rem_euclid(7)) * DAY - 9 * HOUR;
    for row in rows {
        if row.get("kind").and_then(Value::as_str) == Some("CALENDAR_COVERAGE") {
            let fields = row.as_object_mut().expect("fixture calendar object");
            fields.insert("window_start_us".into(), json!(start));
            fields.insert("window_end_us".into(), json!(start + 42 * DAY));
            fields.insert("coverage_start_us".into(), json!(start));
            fields.insert("coverage_end_us".into(), json!(start + 42 * DAY));
        }
    }
}
