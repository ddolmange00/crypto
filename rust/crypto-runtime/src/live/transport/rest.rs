//! Public REST GET client (reqwest, rustls). One method: [`RestClient::fetch`] of a
//! [`PublicRestRequest`]. Redirects are refused (a redirect could leave the allowlisted host),
//! plain HTTP is refused, and no default header is set.
use reqwest::StatusCode;
use reqwest::header::RETRY_AFTER;

use crate::live::clock::WallClock;
use crate::live::endpoint::PublicRestRequest;
use crate::live::error::LiveError;
use crate::live::policy::TransportPolicy;

use super::to_std_duration;

/// A response body and the instant its last byte was read (`received_at`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RestReply {
    pub body: Vec<u8>,
    pub requested_at: crypto_domain::num::Ts,
    pub received_at: crypto_domain::num::Ts,
}

/// Public GET client with the policy deadline.
#[derive(Debug, Clone)]
pub struct RestClient {
    http: reqwest::Client,
}

impl RestClient {
    /// Builds the client (no network access).
    pub fn build(policy: &TransportPolicy) -> Result<RestClient, LiveError> {
        let http = reqwest::Client::builder()
            .timeout(to_std_duration(policy.rest_timeout))
            .connect_timeout(to_std_duration(policy.rest_timeout))
            .redirect(reqwest::redirect::Policy::none())
            .https_only(true)
            .build()
            .map_err(|error| LiveError::Transport {
                detail: error.to_string(),
            })?;
        Ok(RestClient { http })
    }

    /// GET `request`. HTTP 429 / 418 → [`LiveError::RateLimited`] with `Retry-After` seconds
    /// when given (the caller waits; Arm A `DEPTH_RESNAPSHOT_COOLDOWN_FALLBACK_SECONDS` is the
    /// fallback wait there); any other non-2xx → [`LiveError::HttpStatus`].
    pub async fn fetch(
        &self,
        request: &PublicRestRequest,
        clock: &dyn WallClock,
    ) -> Result<RestReply, LiveError> {
        let transport = |error: reqwest::Error| LiveError::Transport {
            detail: error.to_string(),
        };
        let requested_at = clock.read_now();
        let response = self
            .http
            .get(request.url())
            .send()
            .await
            .map_err(transport)?;
        let status = response.status();
        if status == StatusCode::TOO_MANY_REQUESTS || status.as_u16() == 418 {
            let retry_after_s = response
                .headers()
                .get(RETRY_AFTER)
                .and_then(|value| value.to_str().ok())
                .and_then(|text| text.trim().parse::<u64>().ok());
            return Err(LiveError::RateLimited {
                endpoint: request.endpoint(),
                status: status.as_u16(),
                retry_after_s,
            });
        }
        if !status.is_success() {
            return Err(LiveError::HttpStatus {
                endpoint: request.endpoint(),
                status: status.as_u16(),
            });
        }
        let body = response.bytes().await.map_err(transport)?.to_vec();
        Ok(RestReply {
            body,
            requested_at,
            received_at: clock.read_now(),
        })
    }
}
