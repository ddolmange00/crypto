//! GET-only HTTP boundary. Read model projections and built static assets only.
use std::path::{Component, PathBuf};
use std::sync::Arc;

use axum::body::Body;
use axum::extract::{Path, Query, State};
use axum::http::{HeaderValue, StatusCode, Uri, header};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::json;

use crate::readmodel_reader::{AXES, ReadmodelReader, SurfaceError};

#[derive(Clone)]
pub struct SurfaceState {
    pub reader: ReadmodelReader,
    pub dist: Arc<PathBuf>,
    /// `ctl` lifecycle directory; only the existence of its desire file is read.
    pub lifecycle: Option<Arc<PathBuf>>,
    /// Desk feed snapshots (`scripts/ops/crypto_desk_feed.py`, ARCHITECTURE §3-2 row z), served read-only.
    pub feed: Option<Arc<PathBuf>>,
}

pub fn build_router(reader: ReadmodelReader, dist: impl Into<PathBuf>) -> Router {
    build_router_with_control(reader, dist, None)
}

/// Same GET-only surface plus `/api/v1/control` read from the health projection and the ctl
/// desire file — the commander center's probes. Operator commands stay with `ctl`.
pub fn build_router_with_control(
    reader: ReadmodelReader,
    dist: impl Into<PathBuf>,
    lifecycle: Option<PathBuf>,
) -> Router {
    build_router_with_feed(reader, dist, lifecycle, None)
}

/// Control surface plus `/api/v1/feed/{name}` — the desk feed JSON snapshots (history and derived views
/// the readmodel does not carry). Read-only file serving under one root; anything else is 404.
pub fn build_router_with_feed(
    reader: ReadmodelReader,
    dist: impl Into<PathBuf>,
    lifecycle: Option<PathBuf>,
    feed: Option<PathBuf>,
) -> Router {
    Router::new()
        .route("/api/v1/health", get(read_health))
        .route("/api/v1/control", get(read_control))
        .route("/api/v1/control/{probe}", get(read_control_probe))
        .route("/api/v1/rm/{axis}", get(read_axis))
        .route("/api/v1/ws", get(crate::ws::subscribe))
        .route("/api/v1/feed/{*name}", get(read_feed))
        .fallback(get(read_static))
        .with_state(SurfaceState {
            reader,
            dist: Arc::new(dist.into()),
            lifecycle: lifecycle.map(Arc::new),
            feed: feed.map(Arc::new),
        })
}

/// One feed snapshot: `market.json` or `sym/<SYMBOL>.json`. Plain path components and `.json` only.
async fn read_feed(State(state): State<SurfaceState>, Path(name): Path<String>) -> Response {
    let Some(root) = state.feed.as_ref() else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let relative = std::path::Path::new(&name);
    let plain = relative.components().all(|c| matches!(c, Component::Normal(_)));
    let allowed = name.ends_with(".json") && name.len() <= 64 && name.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '/' | '_' | '-' | '.'));
    if !plain || !allowed {
        return StatusCode::BAD_REQUEST.into_response();
    }
    let Ok(base) = tokio::fs::canonicalize(root.as_ref()).await else {
        return StatusCode::SERVICE_UNAVAILABLE.into_response();
    };
    let path = match tokio::fs::canonicalize(base.join(relative)).await {
        Ok(path) if path.starts_with(&base) => path,
        _ => return StatusCode::NOT_FOUND.into_response(),
    };
    match tokio::fs::read(&path).await {
        Ok(bytes) => (
            [(header::CONTENT_TYPE, HeaderValue::from_static("application/json")), (header::CACHE_CONTROL, HeaderValue::from_static("no-store"))],
            Body::from(bytes),
        )
            .into_response(),
        Err(_) => StatusCode::NOT_FOUND.into_response(),
    }
}

/// Desire file `ctl bot start --backend native` writes and `stop` removes.
const DESIRE_FILE: &str = "autotrade_enabled";
/// A runtime heartbeat older than this is not live (resident publishes every completed cut).
const LIVE_AGE_US: i64 = 180_000_000;

fn read_control_document(state: &SurfaceState) -> serde_json::Value {
    let desired = state
        .lifecycle
        .as_ref()
        .map(|dir| dir.join(DESIRE_FILE).is_file());
    let health = state.reader.load("health").ok();
    let mode = health.as_ref().and_then(|snapshot| {
        snapshot
            .rows
            .iter()
            .find_map(|row| row.get("authority_mode").and_then(|v| v.as_str()))
            .map(str::to_owned)
    });
    let now_us = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| i64::try_from(d.as_micros()).unwrap_or(i64::MAX))
        .unwrap_or(0);
    let age_us = health.as_ref().map(|s| now_us.saturating_sub(s.as_of));
    let live = age_us.is_some_and(|age| (0..LIVE_AGE_US).contains(&age));
    let normalized = mode.as_deref().map(|m| m.to_ascii_uppercase());
    let clear = normalized.as_deref().is_some_and(|m| m == "CLEAR");
    let flatten = normalized.as_deref().is_some_and(|m| m == "FLATTEN" || m == "KILL_FLATTEN");
    json!({"bot_desired": desired, "runtime_live": live, "heartbeat_age_s": age_us.map(|a| a / 1_000_000),
        "authority_mode": mode, "autotrade_on": clear, "kill_flatten": flatten})
}

async fn read_control(State(state): State<SurfaceState>) -> Response {
    match tokio::task::spawn_blocking(move || read_control_document(&state)).await {
        Ok(document) => {
            let mut response = Json(document).into_response();
            response
                .headers_mut()
                .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
            response
        }
        Err(_) => error_response(SurfaceError::new("READER_BUSY", "control task unavailable")),
    }
}

/// 200 when the named state holds, 503 otherwise (`bot` = desire ON, `live` = fresh heartbeat,
/// `autotrade` = authority CLEAR, `kill` = KILL_FLATTEN).
async fn read_control_probe(
    State(state): State<SurfaceState>,
    Path(probe): Path<String>,
) -> Response {
    let field = match probe.as_str() {
        "bot" => "bot_desired",
        "live" => "runtime_live",
        "autotrade" => "autotrade_on",
        "kill" => "kill_flatten",
        _ => return StatusCode::NOT_FOUND.into_response(),
    };
    let document = match tokio::task::spawn_blocking(move || read_control_document(&state)).await {
        Ok(document) => document,
        Err(_) => return error_response(SurfaceError::new("READER_BUSY", "control task unavailable")),
    };
    let holds = document.get(field).and_then(|v| v.as_bool()) == Some(true);
    let status = if holds { StatusCode::OK } else { StatusCode::SERVICE_UNAVAILABLE };
    (status, Json(json!({"probe": probe, "holds": holds, "control": document}))).into_response()
}

#[derive(Debug, Deserialize)]
pub struct PageQuery {
    pub page: Option<usize>,
    pub size: Option<usize>,
}

async fn read_axis(
    State(state): State<SurfaceState>,
    Path(axis): Path<String>,
    Query(query): Query<PageQuery>,
) -> Response {
    let page = query.page.unwrap_or(0);
    let size = query.size.unwrap_or(50);
    if size == 0 || size > 200 {
        return error_response(SurfaceError::new(
            "PAGE_REFUSED",
            "size must be between 1 and 200",
        ));
    }
    let reader = state.reader.clone();
    let loaded = tokio::task::spawn_blocking(move || reader.load(&axis)).await;
    let snapshot = match loaded {
        Ok(Ok(snapshot)) => snapshot,
        Ok(Err(error)) => return error_response(error),
        Err(_) => {
            return error_response(SurfaceError::new(
                "READER_BUSY",
                "projection task unavailable",
            ));
        }
    };
    let Some(start) = page.checked_mul(size) else {
        return error_response(SurfaceError::new("PAGE_REFUSED", "page overflow"));
    };
    let total = snapshot.rows.len();
    let document = json!({"axis":snapshot.axis,"schema":snapshot.schema,"gen":snapshot.generation,
        "as_of":snapshot.as_of,"state":snapshot.state,"reason_codes":snapshot.reason_codes,
        "policy_fingerprint":snapshot.policy_fingerprint,"ledger_ref":snapshot.ledger_ref,
        "readmodel_path":snapshot.readmodel_path,"rows":snapshot.rows.iter().skip(start).take(size).collect::<Vec<_>>(),
        "page":page,"size":size,"total":total});
    let mut response = Json(document).into_response();
    for (name, value) in [
        ("x-rm-schema", snapshot.schema.clone()),
        ("x-rm-gen", snapshot.generation.to_string()),
        ("x-rm-as-of", snapshot.as_of.to_string()),
    ] {
        match HeaderValue::from_str(&value) {
            Ok(value) => {
                response.headers_mut().insert(name, value);
            }
            Err(_) => {
                return error_response(SurfaceError::new(
                    "PROJECTION_INVALID",
                    "invalid projection header",
                ));
            }
        }
    }
    response
        .headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}

async fn read_health(State(state): State<SurfaceState>) -> Response {
    let reader = state.reader.clone();
    let result = tokio::task::spawn_blocking(move || {
        AXES.iter().map(|axis| match reader.load(axis) {
            Ok(snapshot) => json!({"axis": axis, "schema": snapshot.schema, "gen": snapshot.generation,
                "as_of": snapshot.as_of, "state": snapshot.state, "reason_codes": snapshot.reason_codes}),
            Err(error) => json!({"axis": axis, "state": "UNAVAILABLE", "reason_codes": [error.code]}),
        }).collect::<Vec<_>>()
    }).await;
    match result {
        Ok(axes) => Json(json!({"service": "crypto-surface", "mode": "READ_ONLY", "axes": axes}))
            .into_response(),
        Err(_) => error_response(SurfaceError::new("READER_BUSY", "health task unavailable")),
    }
}

pub fn error_response(error: SurfaceError) -> Response {
    let status = match error.code {
        "AXIS_UNSUPPORTED" => StatusCode::NOT_FOUND,
        "PAGE_REFUSED" | "PATH_REFUSED" => StatusCode::BAD_REQUEST,
        "SCHEMA_UNSUPPORTED" => StatusCode::UNPROCESSABLE_ENTITY,
        _ => StatusCode::SERVICE_UNAVAILABLE,
    };
    (
        status,
        Json(
            json!({"state": "UNAVAILABLE", "reason_codes": [error.code], "message": error.message}),
        ),
    )
        .into_response()
}

async fn read_static(State(state): State<SurfaceState>, uri: Uri) -> Response {
    if uri.path().starts_with("/api/") {
        return StatusCode::NOT_FOUND.into_response();
    }
    let requested = uri.path().trim_start_matches('/');
    let relative = std::path::Path::new(requested);
    if relative
        .components()
        .any(|component| !matches!(component, Component::Normal(_)))
        || requested.contains('%')
    {
        return StatusCode::BAD_REQUEST.into_response();
    }
    let root = match tokio::fs::canonicalize(state.dist.as_ref()).await {
        Ok(root) => root,
        Err(_) => {
            return (
                StatusCode::SERVICE_UNAVAILABLE,
                "Desk build unavailable; run the approved ui/desk build.",
            )
                .into_response();
        }
    };
    let selected = if requested.is_empty()
        || !requested
            .rsplit('/')
            .next()
            .is_some_and(|name| name.contains('.'))
    {
        root.join("index.html")
    } else {
        root.join(relative)
    };
    let path = match tokio::fs::canonicalize(selected).await {
        Ok(path) if path.starts_with(&root) => path,
        _ => return StatusCode::NOT_FOUND.into_response(),
    };
    let metadata = match tokio::fs::metadata(&path).await {
        Ok(metadata) => metadata,
        Err(_) => return StatusCode::NOT_FOUND.into_response(),
    };
    if !metadata.is_file() || metadata.len() > 5_000_000 {
        return StatusCode::NOT_FOUND.into_response();
    }
    let mime = match path.extension().and_then(|v| v.to_str()) {
        Some("html") => "text/html; charset=utf-8",
        Some("js") => "text/javascript; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("woff2") => "font/woff2",
        Some("json") => "application/json",
        _ => "application/octet-stream",
    };
    match tokio::fs::read(path).await {
        Ok(bytes) => {
            let mut response = Response::new(Body::from(bytes));
            response
                .headers_mut()
                .insert(header::CONTENT_TYPE, HeaderValue::from_static(mime));
            response
                .headers_mut()
                .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-cache"));
            response.headers_mut().insert(
                "x-content-type-options",
                HeaderValue::from_static("nosniff"),
            );
            response.headers_mut().insert("content-security-policy", HeaderValue::from_static("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"));
            response
        }
        Err(_) => StatusCode::NOT_FOUND.into_response(),
    }
}
