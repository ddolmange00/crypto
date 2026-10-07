//! Handmade presentation fixtures, explicitly marked by every axis metadata; not economic evidence.
use serde_json::{Value, json};

pub(super) fn enrich_rows(axis: &str, rows: &mut Vec<Value>) {
    let stamp = 1791158400000000_i64;
    match axis {
        "cardbook"=>{
            if let Some(row)=rows.first_mut().and_then(Value::as_object_mut){
                for (key,value) in json!({"kind":"SUMMARY","card_id":"fixture-card-a","entry_e8":"6400000000000","order_limit_e8":"6400000000000","thesis_e8":"6360000000000","emergency_e8":"6320000000000","t1_e8":"6410000000000","t2_e8":"6440000000000","net_room_e8":"150000000","room_verdict":"Pass","ttl_deadline_us":stamp+3600000000,"entry_allowed":false}).as_object().expect("fixture object") {row.insert(key.clone(),value.clone());}
            }
            rows.push(json!({"key":"fixture-card-a:stage:0","kind":"STAGE","card_id":"fixture-card-a","symbol":"BTC","ordinal":0,"stage":"Confirmation","filled":false,"anchor_kind":"ENTRY_BAND","entry_e8":"6400000000000","source_ref":"fixture:stage"}));
        }
        "whynot"=>rows.push(json!({"key":"fixture-card-a:atom:0","kind":"ORDERED_ATOM","card_id":"fixture-card-a","symbol":"BTC","ordinal":0,"reference":"BookReady","truth":"Unknown","issue":"Missing","at_us":stamp,"source_ref":"fixture:ordered-atom"})),
        "campaigns"=>{
            if let Some(row)=rows.first_mut().and_then(Value::as_object_mut){
                for (key,value) in json!({"kind":"SUMMARY","campaign_id":"fixture-campaign-a","net_e16":"123444789012345678901","unrealized_e16":"2000000000000000000","equity_delta_e16":"125444789012345678901","history_scope":"ISOLATED_PRESENTATION_FIXTURE","thesis_phase":"Testing","thesis_risk_active":false,"management_revision":2}).as_object().expect("fixture object"){row.insert(key.clone(),value.clone());}
            }
            rows.extend([
                json!({"key":"fixture-campaign-a:open","kind":"EVENT","campaign_id":"fixture-campaign-a","symbol":"BTC","event":"OPENED","event_at_us":stamp-1800000000,"source_ref":"fixture:timeline"}),
                json!({"key":"fixture-campaign-a:stop","kind":"STOP","campaign_id":"fixture-campaign-a","symbol":"BTC","event":"REALTIME_STOP_EFFECTIVE","event_at_us":stamp-60000000,"price_e8":"6320000000000","stop_version":2,"source_ref":"fixture:stop"}),
            ]);
        }
        "capital"=>rows.push(json!({"key":"common-equity","kind":"EQUITY","equity_e16":"10000000000000000000000","status":"FIXTURE"})),
        "derivs"=>rows.extend([
            json!({"key":"fixture:wall","symbol":"BTC","kind":"CALL_WALL","price_e8":"6410000000000","available_at_us":stamp,"status":"FIXTURE","source_ref":"fixture:options"}),
            json!({"key":"fixture:pressure","symbol":"BTC","kind":"LIQUIDATION_PRESSURE","status":"UNSUPPORTED","reason":"EVALUATED_LIQ_MAP_SNAPSHOT_NOT_RETAINED;SOURCE_FACTS_ONLY"}),
        ]),
        "health"=>{if let Some(row)=rows.first_mut().and_then(Value::as_object_mut){row.insert("heartbeat_us".into(),json!(stamp));}},
        _=>{}
    }
}
