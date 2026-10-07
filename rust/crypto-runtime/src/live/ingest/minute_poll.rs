//! Existing R1/R3 task, with owner-issued bounded range windows and no transport cursor claim.
use super::*;

pub async fn run_minute_rest_poller(
    client: RestClient,
    endpoint: RestEndpoint,
    policy: LivePolicy,
    sender: mpsc::Sender<IngestInput>,
    clock: Arc<dyn WallClock>,
    mut stop: watch::Receiver<bool>,
    mut plans: watch::Receiver<ClosedMinutePollCommand>,
) {
    let mut completed = None;
    while !*stop.borrow() {
        let command = *plans.borrow_and_update();
        let plan = match command {
            ClosedMinutePollCommand::Waiting => {
                tokio::select! {
                    changed = plans.changed() => if changed.is_err() { return; },
                    _ = stop.changed() => return,
                }
                continue;
            }
            ClosedMinutePollCommand::Range(plan) => plan,
            ClosedMinutePollCommand::Ordinary => {
                // A finished startup resumes the original ordinary polling contract.
                run_rest_poller(
                    client,
                    endpoint,
                    policy,
                    sender,
                    clock,
                    stop,
                    BTreeMap::new(),
                )
                .await;
                return;
            }
        };
        if completed == Some(plan) {
            tokio::select! {
                changed = plans.changed() => if changed.is_err() { return; },
                _ = stop.changed() => return,
            }
            continue;
        }
        let mut failed = false;
        let mut pause = None;
        for symbol in CORE_SYMBOLS {
            let result = poll_closed_minutes_with_fetch(endpoint, symbol, plan, |request| {
                let client = &client;
                let clock = clock.as_ref();
                async move { client.fetch(&request, clock).await }
            })
            .await;
            let at = clock.read_now();
            let input = match result {
                Ok(frames) => IngestInput::RestPolled {
                    endpoint,
                    symbol,
                    frames,
                    trade_poll: None,
                    at,
                },
                Err(error) => {
                    failed = true;
                    pause = compute_rate_limit_pause(&error, &policy);
                    IngestInput::RestFailed {
                        endpoint,
                        symbol,
                        detail: error.to_string(),
                        at,
                    }
                }
            };
            if sender.send(input).await.is_err() {
                return;
            }
            if pause.is_some() {
                break;
            }
        }
        if !failed {
            completed = Some(plan);
        } else {
            let wait = pause.unwrap_or(policy.rest_poll.one_minute_offset.max(Dur::SECOND));
            if !sleep_until(
                clock.as_ref(),
                Ts(clock.read_now().0.saturating_add(wait.0)),
                &mut stop,
            )
            .await
            {
                return;
            }
        }
    }
}

pub(super) async fn poll_closed_minutes_with_fetch<F, Fut>(
    endpoint: RestEndpoint,
    symbol: Symbol,
    plan: ClosedMinutePlan,
    mut fetch: F,
) -> Result<Vec<DecodedFrame>, LiveError>
where
    F: FnMut(PublicRestRequest) -> Fut,
    Fut: std::future::Future<Output = Result<RestReply, LiveError>>,
{
    let request = PublicRestRequest::closed_minutes(endpoint, symbol, plan)?;
    let reply = fetch(request.clone()).await?;
    let frames = decode_rest_body(&request, &reply.body, reply.received_at)?;
    plan.validate_page(endpoint, symbol, &reply, &frames)?;
    Ok(frames)
}
