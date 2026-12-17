//! Public /holoio/v1/bench: returns the latest finished bench cycle JSON written by the
//! chi-1 bench harness (signed item cairns; self-run, not a win). GET/HEAD only, no receipt.
use axum::{
    body::Body,
    http::{HeaderValue, Method, StatusCode},
    response::Response,
};

fn json_error(status: StatusCode, msg: &str) -> Response {
    let mut r = Response::new(Body::from(format!("{{\"error\":\"{}\"}}", msg)));
    *r.status_mut() = status;
    r.headers_mut().insert("content-type", HeaderValue::from_static("application/json"));
    r
}

pub async fn handle_bench(req: axum::extract::Request) -> Response {
    let method = req.method().clone();
    if method != Method::GET && method != Method::HEAD {
        let mut r = json_error(StatusCode::METHOD_NOT_ALLOWED, "method not allowed; GET and HEAD only");
        r.headers_mut().insert("allow", HeaderValue::from_static("GET, HEAD"));
        return r;
    }
    let path = std::env::var("HOLOIO_BENCH_FILE").unwrap_or_else(|_| "/mnt/holosol/holoio_bench_cycle.json".to_string());
    match std::fs::read(&path) {
        Ok(bytes) if !bytes.is_empty() => {
            let mut r = Response::new(if method == Method::HEAD { Body::empty() } else { Body::from(bytes) });
            *r.status_mut() = StatusCode::OK;
            r.headers_mut().insert("content-type", HeaderValue::from_static("application/json"));
            r
        }
        _ => json_error(StatusCode::NOT_FOUND, "no finished bench cycle yet"),
    }
}
