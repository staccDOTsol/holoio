//! HoloIO benchmark public read API (v0.50): latest cycle, cycles, items, series, diff, SSE events.
use axum::{
    body::Body,
    extract::{Path, Query, Request},
    http::{header, HeaderValue, Method, StatusCode},
    response::Response,
};
use serde_json::{json, Value};
use std::{collections::{HashMap, HashSet}, convert::Infallible, path::PathBuf, time::{Duration, Instant}};
use tokio::sync::mpsc;
use tokio_stream::wrappers::ReceiverStream;

const BENCH_DIR: &str = "/mnt/holosol/bench";

fn json_resp(status: StatusCode, v: Value, cache: Option<&str>) -> Response {
    let mut r = Response::new(Body::from(v.to_string()));
    *r.status_mut() = status;
    r.headers_mut().insert(header::CONTENT_TYPE, HeaderValue::from_static("application/json"));
    if let Some(c) = cache { if let Ok(hv) = HeaderValue::from_str(c) { r.headers_mut().insert(header::CACHE_CONTROL, hv); } }
    r
}
fn err(status: StatusCode, msg: &str) -> Response { json_resp(status, json!({"error": msg}), None) }
fn read_json(path: &PathBuf) -> Option<Value> { std::fs::read_to_string(path).ok().and_then(|s| serde_json::from_str(&s).ok()) }
fn cache_for(cycle: &Value) -> &'static str {
    if cycle.get("status").and_then(|v| v.as_str()) == Some("finished") { "max-age=86400" } else { "max-age=5" }
}
fn row_label(row: &Value) -> &'static str {
    let other = row.get("other_side");
    if let Some(v) = other {
        if v.is_number() || (v.is_object() && v.get("score").map(|x| !x.is_null()).unwrap_or(false)) { return "outside"; }
    }
    let cat = row.get("category").and_then(|v| v.as_str()).unwrap_or("").to_lowercase();
    if cat.contains("protocol") { return "holoio_only"; }
    let pending = row.get("harness_pending").and_then(|v| v.as_bool()).unwrap_or(false);
    let harness = row.get("harness").and_then(|v| v.as_str()).unwrap_or("");
    if pending || harness.is_empty() { return "harness_pending"; }
    "not_matched"
}
fn decorate_cycle(mut c: Value) -> Value {
    if let Some(rows) = c.get_mut("rows").and_then(|r| r.as_object_mut()) {
        for (_k, row) in rows.iter_mut() {
            if row.is_object() { let lab = row_label(row); row["label"] = Value::String(lab.to_string()); }
        }
    }
    c
}
fn load_cycle(cid: &str) -> Option<Value> {
    if cid.is_empty() || cid.contains('/') || cid.contains("..") { return None; }
    read_json(&PathBuf::from(format!("{}/cycles/{}/cycle.json", BENCH_DIR, cid))).map(decorate_cycle)
}
fn load_latest() -> Option<Value> { read_json(&PathBuf::from(format!("{}/current.json", BENCH_DIR))).map(decorate_cycle) }
fn all_cycle_ids() -> Vec<String> {
    let mut ids = Vec::new();
    if let Ok(rd) = std::fs::read_dir(format!("{}/cycles", BENCH_DIR)) {
        for e in rd.flatten() {
            if let Ok(ft) = e.file_type() { if ft.is_dir() { if let Some(n) = e.file_name().to_str() { ids.push(n.to_string()); } } }
        }
    }
    ids
}
fn items_for(cid: &str) -> Vec<Value> {
    let p = PathBuf::from(format!("{}/cycles/{}/items.jsonl", BENCH_DIR, cid));
    let mut out = Vec::new();
    if let Ok(s) = std::fs::read_to_string(p) {
        for line in s.lines() {
            if line.trim().is_empty() { continue; }
            if let Ok(v) = serde_json::from_str::<Value>(line) { out.push(v); }
        }
    }
    out
}
fn digest(c: &Value) -> Value {
    let summary = c.get("summary");
    let rows = c.get("rows").and_then(|r| r.as_object());
    json!({
        "cycle_id": c.get("cycle_id").cloned().unwrap_or(Value::Null),
        "status": c.get("status").cloned().unwrap_or(Value::Null),
        "started_unix": c.get("started_unix").cloned().unwrap_or(Value::Null),
        "finished_unix": c.get("finished_unix").cloned().unwrap_or(Value::Null),
        "model": c.get("model").cloned().unwrap_or(Value::Null),
        "seed": c.get("seed").cloned().unwrap_or(Value::Null),
        "harness_box": c.get("harness_box").cloned().unwrap_or(Value::Null),
        "usd": c.get("usd_so_far").cloned().unwrap_or(Value::Null),
        "protocol_ok": summary.and_then(|s| s.get("protocol_ok")).cloned().unwrap_or(Value::Null),
        "protocol_n": summary.and_then(|s| s.get("protocol_n")).cloned().unwrap_or(Value::Null),
        "suites": rows.map(|m| m.len()).unwrap_or(0),
        "items": c.get("items_scored").cloned().unwrap_or(Value::Null),
        "counts": c.get("counts").cloned().unwrap_or(Value::Null),
    })
}

pub async fn handle_latest(req: Request) -> Response {
    if req.method() != Method::GET && req.method() != Method::HEAD { return err(StatusCode::METHOD_NOT_ALLOWED, "method not allowed"); }
    match load_latest() {
        Some(c) => { let cache = cache_for(&c).to_string(); json_resp(StatusCode::OK, c, Some(&cache)) }
        None => err(StatusCode::NOT_FOUND, "not found"),
    }
}
pub async fn handle_cycles(Query(q): Query<HashMap<String,String>>, req: Request) -> Response {
    if req.method() != Method::GET && req.method() != Method::HEAD { return err(StatusCode::METHOD_NOT_ALLOWED, "method not allowed"); }
    let limit = q.get("limit").and_then(|s| s.parse::<usize>().ok()).unwrap_or(50).clamp(1, 200);
    let mut cycles: Vec<Value> = all_cycle_ids().iter().filter_map(|id| load_cycle(id)).collect();
    cycles.sort_by(|a,b| b.get("started_unix").and_then(|v| v.as_u64()).unwrap_or(0).cmp(&a.get("started_unix").and_then(|v| v.as_u64()).unwrap_or(0)));
    let list: Vec<Value> = cycles.into_iter().take(limit).map(|c| digest(&c)).collect();
    json_resp(StatusCode::OK, json!({"schema":"holoio/bench_cycles/1","cycles":list}), Some("max-age=5"))
}
pub async fn handle_cycle(Path(cid): Path<String>, req: Request) -> Response {
    if req.method() != Method::GET && req.method() != Method::HEAD { return err(StatusCode::METHOD_NOT_ALLOWED, "method not allowed"); }
    match load_cycle(&cid) {
        Some(c) => { let cache = cache_for(&c).to_string(); json_resp(StatusCode::OK, c, Some(&cache)) }
        None => err(StatusCode::NOT_FOUND, "not found"),
    }
}
pub async fn handle_items(Path(cid): Path<String>, Query(q): Query<HashMap<String,String>>, req: Request) -> Response {
    if req.method() != Method::GET && req.method() != Method::HEAD { return err(StatusCode::METHOD_NOT_ALLOWED, "method not allowed"); }
    let cyc = match load_cycle(&cid) { Some(c) => c, None => return err(StatusCode::NOT_FOUND, "not found") };
    let suite_f = q.get("suite").cloned().filter(|s| !s.is_empty());
    let pass_f: Option<bool> = q.get("pass").and_then(|s| match s.as_str() { "false" => Some(false), "true" => Some(true), _ => None });
    let mut items = items_for(&cid);
    items.sort_by(|a,b| a.get("t_unix").and_then(|v| v.as_u64()).unwrap_or(0).cmp(&b.get("t_unix").and_then(|v| v.as_u64()).unwrap_or(0)).then(a.get("i").and_then(|v| v.as_i64()).unwrap_or(0).cmp(&b.get("i").and_then(|v| v.as_i64()).unwrap_or(0))));
    let mut out = Vec::new();
    for mut it in items {
        if let Some(sf) = &suite_f { if it.get("suite").and_then(|v| v.as_str()) != Some(sf.as_str()) { continue; } }
        if let Some(pf) = pass_f { if it.get("pass").and_then(|v| v.as_bool()) != Some(pf) { continue; } }
        if let Some(obj) = it.as_object_mut() { obj.remove("suite"); obj.remove("cycle_id"); }
        out.push(it);
    }
    let cache = cache_for(&cyc).to_string();
    json_resp(StatusCode::OK, json!({"schema":"holoio/bench_items/1","cycle_id":cid,"items":out}), Some(&cache))
}
pub async fn handle_series(Query(q): Query<HashMap<String,String>>, req: Request) -> Response {
    if req.method() != Method::GET && req.method() != Method::HEAD { return err(StatusCode::METHOD_NOT_ALLOWED, "method not allowed"); }
    let suite_f = q.get("suite").cloned().filter(|s| !s.is_empty());
    let model_f = q.get("model").cloned().filter(|s| !s.is_empty());
    let mut cycles: Vec<Value> = all_cycle_ids().iter().filter_map(|id| load_cycle(id)).collect();
    cycles.sort_by(|a,b| a.get("started_unix").and_then(|v| v.as_u64()).unwrap_or(0).cmp(&b.get("started_unix").and_then(|v| v.as_u64()).unwrap_or(0)));
    let mut points = Vec::new();
    for c in cycles {
        if let Some(mf) = &model_f { if c.get("model").and_then(|v| v.as_str()) != Some(mf.as_str()) { continue; } }
        let cid = c.get("cycle_id").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let status = c.get("status").cloned().unwrap_or(Value::Null);
        let t_unix = if c.get("finished_unix").map(|v| !v.is_null()).unwrap_or(false) { c.get("finished_unix").cloned().unwrap_or(Value::Null) } else {
            let its = items_for(&cid); its.iter().filter_map(|x| x.get("t_unix").and_then(|v| v.as_u64())).max().map(Value::from).unwrap_or(Value::Null)
        };
        if let Some(rows) = c.get("rows").and_then(|r| r.as_object()) {
            let suites: Vec<&String> = match &suite_f { Some(sf) => rows.get(sf).map(|_| vec![sf]).unwrap_or_default(), None => rows.keys().collect() };
            for s in suites {
                let r = &rows[s];
                points.push(json!({
                    "cycle_id": cid, "t_unix": t_unix, "status": status, "model": c.get("model").cloned().unwrap_or(Value::Null),
                    "seed": c.get("seed").cloned().unwrap_or(Value::Null),
                    "passed": r.get("passed").cloned().unwrap_or(Value::Null), "items": r.get("items").cloned().unwrap_or(Value::Null),
                    "usd_per_item": r.get("usd_per_item").cloned().unwrap_or(Value::Null),
                    "time_p50_ms": r.get("time_p50_ms").cloned().unwrap_or(Value::Null), "time_p95_ms": r.get("time_p95_ms").cloned().unwrap_or(Value::Null),
                    "time_basis": r.get("time_basis").cloned().unwrap_or(Value::Null),
                    "category": r.get("category").cloned().unwrap_or(Value::Null), "label": r.get("label").cloned().unwrap_or(Value::Null),
                    "other_side": r.get("other_side").cloned().unwrap_or(Value::Null), "partial": r.get("partial").cloned().unwrap_or(Value::Null),
                    "overlap_13gram": r.get("overlap_13gram").cloned().unwrap_or(Value::Null),
                }));
            }
        }
    }
    json_resp(StatusCode::OK, json!({"schema":"holoio/bench_series/1","series":points}), Some("max-age=5"))
}
pub async fn handle_diff(Query(q): Query<HashMap<String,String>>, req: Request) -> Response {
    if req.method() != Method::GET && req.method() != Method::HEAD { return err(StatusCode::METHOD_NOT_ALLOWED, "method not allowed"); }
    let from_id = match q.get("from") { Some(s) if !s.is_empty() => s.clone(), _ => return err(StatusCode::NOT_FOUND, "not found") };
    let to_id = match q.get("to") { Some(s) if !s.is_empty() => s.clone(), _ => return err(StatusCode::NOT_FOUND, "not found") };
    let from_c = match load_cycle(&from_id) { Some(c) => c, None => return err(StatusCode::NOT_FOUND, "not found") };
    let to_c = match load_cycle(&to_id) { Some(c) => c, None => return err(StatusCode::NOT_FOUND, "not found") };
    let seeds_differ = from_c.get("seed") != to_c.get("seed");
    let models_differ = from_c.get("model") != to_c.get("model");
    let frows = from_c.get("rows").and_then(|r| r.as_object()); let trows = to_c.get("rows").and_then(|r| r.as_object());
    let mut names: HashSet<String> = HashSet::new();
    if let Some(m) = frows { for k in m.keys() { names.insert(k.clone()); } }
    if let Some(m) = trows { for k in m.keys() { names.insert(k.clone()); } }
    let mut suites = serde_json::Map::new(); let mut settings_differ = false;
    let fix_row = |v: Option<&Value>| -> Value {
        match v { None => Value::Null, Some(r) => {
            let mut r = r.clone();
            let tb = r.get("time_basis").and_then(|x| x.as_str()).unwrap_or("").to_lowercase();
            if !(tb.contains("end-to-end") || tb.contains("end to end")) { if let Some(o) = r.as_object_mut() { o.insert("time_p50_ms".into(), Value::Null); } }
            r
        }}
    };
    for n in names {
        let a = frows.and_then(|m| m.get(&n)); let b = trows.and_then(|m| m.get(&n));
        if let (Some(ra), Some(rb)) = (a,b) {
            if ra.get("harness") != rb.get("harness") || ra.get("shots") != rb.get("shots") { settings_differ = true; }
        }
        suites.insert(n, json!({"from": fix_row(a), "to": fix_row(b)}));
    }
    json_resp(StatusCode::OK, json!({"schema":"holoio/bench_diff/1","from":from_id,"to":to_id,"seeds_differ":seeds_differ,"models_differ":models_differ,"settings_differ":settings_differ,"suites":Value::Object(suites)}), Some("max-age=5"))
}
pub async fn handle_events(req: Request) -> Response {
    if req.method() != Method::GET { return err(StatusCode::METHOD_NOT_ALLOWED, "method not allowed"); }
    let last_id = req.headers().get("last-event-id").and_then(|v| v.to_str().ok()).map(|s| s.to_string());
    let latest = load_latest();
    let cid = last_id.as_ref().and_then(|s| s.split(':').next()).filter(|c| load_cycle(c).is_some()).map(|s| s.to_string())
        .or_else(|| latest.as_ref().and_then(|c| c.get("cycle_id")).and_then(|v| v.as_str()).map(|s| s.to_string()));
    let cid = match cid { Some(c) => c, None => return err(StatusCode::NOT_FOUND, "not found") };
    let (tx, rx) = mpsc::channel::<Result<Bytes, Infallible>>(32);
    tokio::task::spawn(async move {
        let mut emitted: usize = 0;
        let mut initialized = false;
        let mut last_hb = Instant::now();
        loop {
            let lines = items_for(&cid);
            if !initialized {
                if let Some(lid) = &last_id {
                    let mut found = None;
                    for (idx, line) in lines.iter().enumerate() {
                        let eid = format!("{}:{}:{}", cid, line.get("suite").and_then(|v| v.as_str()).unwrap_or(""), line.get("i").and_then(|v| v.as_i64()).unwrap_or(-1));
                        if &eid == lid { found = Some(idx); break; }
                    }
                    emitted = found.map(|i| i + 1).unwrap_or(0);
                }
                initialized = true;
            }
            while emitted < lines.len() {
                let line = &lines[emitted];
                let suite = line.get("suite").and_then(|v| v.as_str()).unwrap_or("").to_string();
                let i = line.get("i").and_then(|v| v.as_i64()).unwrap_or(-1);
                let eid = format!("{}:{}:{}", cid, suite, i);
                let payload = format!("id: {}\ndata: {}\n\n", eid, line.to_string());
                if tx.send(Ok(Bytes::from(payload))).await.is_err() { return; }
                emitted += 1;
            }
            if last_hb.elapsed() >= Duration::from_secs(15) {
                if tx.send(Ok(Bytes::from_static(b": heartbeat\n\n"))).await.is_err() { return; }
                last_hb = Instant::now();
            }
            tokio::time::sleep(Duration::from_millis(500)).await;
        }
    });
    let stream = ReceiverStream::new(rx);
    let mut r = Response::new(Body::from_stream(stream));
    *r.status_mut() = StatusCode::OK;
    r.headers_mut().insert(header::CONTENT_TYPE, HeaderValue::from_static("text/event-stream"));
    r.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static("no-cache"));
    r.headers_mut().insert("x-accel-buffering", HeaderValue::from_static("no"));
    r
}
use bytes::Bytes;
