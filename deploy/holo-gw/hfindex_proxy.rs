//! Read-only /hfindex proxy: GET/HEAD only, strips /hfindex prefix, forwards to 127.0.0.1:8787,
//! no auth header passthrough, 60s cache for /bases and /counts, no hr1 receipt (index read != model answer).
use crate::state::AppState;
use axum::{
    body::{Body, Bytes},
    extract::{Request, State},
    http::{HeaderValue, Method, StatusCode},
    response::Response,
};
use std::{
    collections::HashMap,
    sync::{Arc, OnceLock},
    time::{Duration, Instant},
};
use tokio::sync::Mutex;

struct CacheEntry { at: Instant, status: StatusCode, content_type: Option<String>, body: Bytes }
static CACHE: OnceLock<Mutex<HashMap<String, CacheEntry>>> = OnceLock::new();

fn json_error(status: StatusCode, msg: &str) -> Response {
    let mut r = Response::new(Body::from(format!("{{\"error\":\"{}\"}}", msg)));
    *r.status_mut() = status;
    r.headers_mut().insert("content-type", HeaderValue::from_static("application/json"));
    r
}

fn build_response(status: StatusCode, content_type: Option<&str>, body: Bytes, is_head: bool) -> Response {
    let mut r = Response::new(if is_head { Body::empty() } else { Body::from(body) });
    *r.status_mut() = status;
    if let Some(ct) = content_type { if let Ok(v) = HeaderValue::from_str(ct) { r.headers_mut().insert("content-type", v); } }
    r
}

pub async fn handle_hfindex(State(state): State<Arc<AppState>>, req: Request) -> Response {
    let method = req.method().clone();
    if method != Method::GET && method != Method::HEAD {
        let mut r = json_error(StatusCode::METHOD_NOT_ALLOWED, "method not allowed; GET and HEAD only");
        r.headers_mut().insert("allow", HeaderValue::from_static("GET, HEAD"));
        return r;
    }
    let uri = req.uri().clone();
    let path = uri.path().to_string();
    if !(path == "/hfindex" || path.starts_with("/hfindex/")) { return json_error(StatusCode::NOT_FOUND, "not found"); }
    let suffix = if path == "/hfindex" { "/".to_string() } else { path["/hfindex".len()..].to_string() };
    let query = uri.query().map(|q| format!("?{}", q)).unwrap_or_default();
    let target = format!("http://127.0.0.1:8787{}{}", suffix, query);
    let is_head = method == Method::HEAD;
    let cacheable = suffix == "/bases" || suffix == "/counts";
    let cache_key = format!("{}{}", suffix, query);
    if cacheable && !is_head {
        let m = CACHE.get_or_init(|| Mutex::new(HashMap::new()));
        let guard = m.lock().await;
        if let Some(e) = guard.get(&cache_key) {
            if e.at.elapsed() < Duration::from_secs(60) {
                return build_response(e.status, e.content_type.as_deref(), e.body.clone(), false);
            }
        }
    }
    let mut rb = state.http.request(if is_head { reqwest::Method::HEAD } else { reqwest::Method::GET }, &target).timeout(Duration::from_millis(4500));
    // Only forward harmless Accept; never forward Authorization/Cookie/x-api-key/session headers.
    if let Some(accept) = req.headers().get("accept").and_then(|v| v.to_str().ok()) { rb = rb.header("accept", accept); }
    match rb.send().await {
        Ok(up) => {
            let status = up.status();
            let content_type = up.headers().get("content-type").and_then(|v| v.to_str().ok()).map(|s| s.to_string());
            let body = if is_head { Bytes::new() } else { up.bytes().await.unwrap_or_default() };
            if cacheable && !is_head {
                let m = CACHE.get_or_init(|| Mutex::new(HashMap::new()));
                m.lock().await.insert(cache_key, CacheEntry { at: Instant::now(), status, content_type: content_type.clone(), body: body.clone() });
            }
            build_response(status, content_type.as_deref(), body, is_head)
        }
        Err(_) => json_error(StatusCode::NOT_FOUND, "hfindex not available on this node"),
    }
}
