//! In-memory HTTP replies exercise the actual pagination and decoder; no sockets or runtime stores.
use super::*;
use std::collections::VecDeque;
use std::future::{pending, ready};

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn policy() -> LivePolicy {
    let mut policy = LivePolicy::initial();
    policy.rest_poll.agg_trades_limit = 2;
    policy.rest_poll.agg_trades_max_pages = 3;
    policy
}

fn reply(ids: &[u64]) -> Result<RestReply, LiveError> {
    let rows: Vec<_> = ids
        .iter()
        .map(|id| {
            serde_json::json!({"a": id, "p": "100", "q": "1", "T": 1_700_000_000_000_i64, "m": false})
        })
        .collect();
    Ok(RestReply {
        requested_at: Ts(1_700_000_001_000_000),
        body: serde_json::to_vec(&rows).map_err(|e| LiveError::frame(e.to_string()))?,
        received_at: Ts(1_700_000_001_000_000),
    })
}

async fn poll_replies(
    policy: &LivePolicy,
    cursors: &mut BTreeMap<Symbol, u64>,
    replies: Vec<Result<RestReply, LiveError>>,
) -> (Result<PolledFrames, LiveError>, Vec<String>) {
    let mut replies = VecDeque::from(replies);
    let mut requests = Vec::new();
    let outcome = poll_symbol_with_fetch(
        RestEndpoint::AggTrades,
        Symbol::BTC,
        policy,
        cursors,
        |request| {
            requests.push(request.url().to_string());
            ready(
                replies
                    .pop_front()
                    .unwrap_or_else(|| Err(LiveError::frame("unexpected extra page"))),
            )
        },
    )
    .await;
    (outcome, requests)
}

#[tokio::test]
async fn later_page_failure_retries_all_undelivered_ids() -> TestResult {
    let failures = vec![
        Err(LiveError::RateLimited {
            endpoint: RestEndpoint::AggTrades,
            status: 429,
            retry_after_s: Some(1),
        }),
        Err(LiveError::Transport {
            detail: "page two failed".to_string(),
        }),
        Ok(RestReply {
            body: b"not json".to_vec(),
            requested_at: Ts(1_700_000_001_000_000),
            received_at: Ts(1_700_000_001_000_000),
        }),
        reply(&[103, 105]),
    ];
    for failure in failures {
        let mut cursors = BTreeMap::from([(Symbol::BTC, 100), (Symbol::ETH, 900)]);
        let original = cursors.clone();
        let (failed, requests) =
            poll_replies(&policy(), &mut cursors, vec![reply(&[101, 102]), failure]).await;
        assert!(failed.is_err());
        assert_eq!(cursors, original);
        assert_eq!(requests.len(), 2);
        assert!(requests[0].ends_with("&fromId=101"));
        assert!(requests[1].ends_with("&fromId=103"));

        let (retried, requests) = poll_replies(
            &policy(),
            &mut cursors,
            vec![reply(&[101, 102]), reply(&[103])],
        )
        .await;
        let ids: Vec<_> = retried?
            .frames
            .iter()
            .filter_map(|frame| frame.venue_seq)
            .collect();
        assert_eq!(ids, vec![101, 102, 103]);
        assert!(requests[0].ends_with("&fromId=101"));
        assert_eq!(cursors.get(&Symbol::BTC), Some(&103));
        assert_eq!(cursors.get(&Symbol::ETH), Some(&900));
    }
    Ok(())
}

#[tokio::test]
async fn page_limit_commits_only_the_successfully_returned_prefix() -> TestResult {
    let mut policy = policy();
    policy.rest_poll.agg_trades_max_pages = 2;
    let mut cursors = BTreeMap::new();
    let (outcome, requests) = poll_replies(
        &policy,
        &mut cursors,
        vec![reply(&[101, 102]), reply(&[103, 104])],
    )
    .await;
    assert_eq!(outcome?.frames.len(), 4);
    assert_eq!(requests.len(), 2);
    assert!(!requests[0].contains("fromId="));
    assert!(requests[1].ends_with("&fromId=103"));
    assert_eq!(cursors.get(&Symbol::BTC), Some(&104));

    let (outcome, requests) = poll_replies(&policy, &mut cursors, vec![reply(&[105])]).await;
    assert_eq!(outcome?.frames.len(), 1);
    assert!(requests[0].ends_with("&fromId=105"));
    assert_eq!(cursors.get(&Symbol::BTC), Some(&105));
    Ok(())
}

#[tokio::test]
async fn empty_page_preserves_known_or_absent_cursor() -> TestResult {
    for cursor in [None, Some(100)] {
        let mut cursors = BTreeMap::new();
        if let Some(id) = cursor {
            cursors.insert(Symbol::BTC, id);
        }
        let original = cursors.clone();
        let (outcome, requests) = poll_replies(&policy(), &mut cursors, vec![reply(&[])]).await;
        assert!(outcome?.frames.is_empty());
        assert_eq!(requests.len(), 1);
        assert_eq!(cursors, original);
    }
    Ok(())
}

#[tokio::test]
async fn cancelled_later_page_does_not_publish_tentative_cursor() -> TestResult {
    let mut cursors = BTreeMap::from([(Symbol::BTC, 100)]);
    let original = cursors.clone();
    let mut requests = Vec::new();
    let policy = policy();
    let first = reply(&[101, 102])?;
    let cancelled = {
        let poll = poll_symbol_with_fetch(
            RestEndpoint::AggTrades,
            Symbol::BTC,
            &policy,
            &mut cursors,
            |request| {
                requests.push(request.url().to_string());
                let first_page = requests.len() == 1;
                let reply = first.clone();
                async move {
                    if first_page {
                        Ok(reply)
                    } else {
                        pending::<Result<RestReply, LiveError>>().await
                    }
                }
            },
        );
        tokio::select! {
            biased;
            _ = poll => false,
            _ = ready(()) => true,
        }
    };
    assert!(cancelled);
    assert_eq!(requests.len(), 2);
    assert_eq!(cursors, original);
    Ok(())
}

#[tokio::test]
async fn saturated_prefix_has_no_coverage_but_empty_terminal_page_uses_query_start() -> TestResult {
    let mut policy = policy();
    policy.rest_poll.agg_trades_max_pages = 2;
    let mut cursors = BTreeMap::from([(Symbol::BTC, 100)]);
    let (result, _) = poll_replies(
        &policy,
        &mut cursors,
        vec![reply(&[101, 102]), reply(&[103, 104])],
    )
    .await;
    let polled = result?;
    let receipt = polled.trade_poll.ok_or("missing receipt")?;
    assert_eq!(
        receipt.validate(
            &polled.frames,
            Symbol::BTC,
            Ts(1_700_000_002_000_000),
            &policy
        )?,
        None
    );
    let mut terminal = reply(&[])?;
    terminal.requested_at = Ts(1_700_000_003_000_000);
    terminal.received_at = Ts(1_700_000_004_000_000);
    let (result, _) = poll_replies(
        &policy,
        &mut cursors,
        vec![reply(&[105, 106]), Ok(terminal)],
    )
    .await;
    let polled = result?;
    let receipt = polled.trade_poll.ok_or("missing receipt")?;
    assert_eq!(
        receipt.validate(
            &polled.frames,
            Symbol::BTC,
            Ts(1_700_000_005_000_000),
            &policy
        )?,
        Some(Ts(1_700_000_003_000_000))
    );
    assert_eq!(cursors[&Symbol::BTC], 106);
    Ok(())
}

#[tokio::test]
async fn cross_page_gap_overflow_oversize_and_backwards_clocks_do_not_commit_cursor() -> TestResult
{
    let mut backwards = reply(&[103])?;
    backwards.requested_at = Ts(backwards.received_at.0 + 1);
    let mut previous_page = reply(&[103])?;
    previous_page.requested_at = Ts(previous_page.received_at.0 - 1);
    for (pages, expected_requests) in [
        (vec![reply(&[101, 102]), reply(&[104, 105])], 2),
        (vec![reply(&[101, 102]), Ok(backwards)], 2),
        (vec![reply(&[101, 102]), Ok(previous_page)], 2),
        (vec![reply(&[101, 102, 103])], 1),
        (vec![reply(&[102, 103])], 1),
    ] {
        let mut cursors = BTreeMap::from([(Symbol::BTC, 100)]);
        let original = cursors.clone();
        let (result, requests) = poll_replies(&policy(), &mut cursors, pages).await;
        assert!(result.is_err());
        assert_eq!(cursors, original);
        assert_eq!(
            requests.len(),
            expected_requests,
            "known-invalid page must stop HTTP pagination immediately"
        );
    }
    for cursor in [u64::MAX - 1, u64::MAX] {
        let mut cursors = BTreeMap::from([(Symbol::BTC, cursor)]);
        let original = cursors.clone();
        let (result, _) = poll_replies(&policy(), &mut cursors, vec![reply(&[u64::MAX])]).await;
        assert!(result.is_err());
        assert_eq!(cursors, original);
    }
    Ok(())
}
