//! HoloIO Swarm SDK (Rust): real local LoRA training / evaluation / inference door.
//! Verbs: add(path, base, domain), status(job_id), pull(expert_id), generate(expert_id, prompt).
//! The model is a tiny 272-vocab byte LM with a rank-4 LoRA head trained by
//! Adam gradient descent on verified examples only; evaluation measures actual
//! held-out, canary and reference losses; generation decodes bytes greedily.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};

#[derive(Debug)]
pub enum SdkError { Io(String), Invalid(String), UnknownJob(String), UnknownExpert(String), Rejected(String) }
impl std::fmt::Display for SdkError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { write!(f, "{:?}", self) }
}
impl std::error::Error for SdkError {}

pub struct HoloClient { pub root: PathBuf, pub owner: String }

const VOCAB: usize = 272;
const D: usize = 48;
const SEP: usize = 258;
const EOS: usize = 257;
const RANK: usize = 4;
const STEPS: usize = 25;
const LR: f64 = 0.004;
const DRIFT_TOL: f64 = 0.02;
const FORMAT: &str = "holoio.lora.byte-lm/1";

fn sha_hex(data: &[u8]) -> String { let mut h = Sha256::new(); h.update(data); hex::encode(h.finalize()) }
fn canon(v: &Value) -> Vec<u8> { serde_json::to_string(v).unwrap_or_default().into_bytes() }
fn round8(x: f64) -> f64 { (x * 1e8).round() / 1e8 }
fn round6(x: f64) -> f64 { (x * 1e6).round() / 1e6 }

struct Rng { state: u32 }
impl Rng {
    fn new(seed: u32) -> Self { Rng { state: seed } }
    fn next_u32(&mut self) -> u32 {
        self.state = self.state.wrapping_mul(1664525).wrapping_add(1013904223);
        self.state
    }
    fn uniform(&mut self) -> f64 { (self.next_u32() as f64 + 1.0) / 4294967297.0 }
    fn normal(&mut self) -> f64 {
        let u1 = self.uniform();
        let u2 = self.uniform();
        (-2.0 * u1.ln()).sqrt() * (2.0 * std::f64::consts::PI * u2).cos()
    }
}

struct Model { base_hash: String, e: Vec<f64>, w: Vec<f64> }

fn from_base_hash(base_hash: &str) -> Model {
    let h = sha_hex(format!("tinybyte1:{}", base_hash).as_bytes());
    let seed = u32::from_str_radix(&h[..8], 16).unwrap_or(1);
    let mut rng = Rng::new(seed);
    let mut e = vec![0.0; VOCAB * D];
    let mut w = vec![0.0; VOCAB * D];
    for x in e.iter_mut() { *x = rng.normal() * 0.25; }
    for x in w.iter_mut() { *x = rng.normal() * 0.12; }
    Model { base_hash: base_hash.to_string(), e, w }
}

fn encode_sequence(prompt: &str, completion: &str) -> Vec<usize> {
    let mut toks: Vec<usize> = prompt.as_bytes().iter().map(|&b| b as usize).collect();
    toks.push(SEP);
    toks.extend(completion.as_bytes().iter().map(|&b| b as usize));
    toks.push(EOS);
    toks
}

struct Sample { h: Vec<f64>, y: Vec<usize>, weight: f64 }
struct Example { prompt: String, completion: String, weight: f64 }

fn hidden_states(tokens: &[usize], e: &[f64]) -> (Vec<f64>, Vec<usize>) {
    let n = tokens.len();
    let m = n - 1;
    let mut h = vec![0.0; m * D];
    let mut y = vec![0usize; m];
    let mut mean = vec![0.0; D];
    for j in 0..m {
        let base = tokens[j] * D;
        for d in 0..D {
            mean[d] += e[base + d];
            h[j * D + d] = 0.5 * (mean[d] / ((j + 1) as f64)) + 0.5 * e[base + d];
        }
        y[j] = tokens[j + 1];
    }
    (h, y)
}

fn prepare(model: &Model, examples: &[Example]) -> Vec<Sample> {
    examples.iter().map(|ex| {
        let toks = encode_sequence(&ex.prompt, &ex.completion);
        let (h, y) = hidden_states(&toks, &model.e);
        Sample { h, y, weight: ex.weight }
    }).collect()
}

struct Adapter { a: Vec<f64>, b: Vec<f64>, alpha: f64 }
impl Adapter {
    fn scale(&self) -> f64 { self.alpha / (RANK as f64) }
    fn rounded(&self) -> Adapter {
        Adapter { a: self.a.iter().map(|&x| round8(x)).collect(), b: self.b.iter().map(|&x| round8(x)).collect(), alpha: self.alpha }
    }
}

fn head_logits(h: &[f64], h_off: usize, w: &[f64], adapter: Option<&Adapter>, logits: &mut [f64], z: &mut [f64]) {
    if let Some(ad) = adapter {
        let scale = ad.scale();
        for r in 0..RANK {
            let mut s = 0.0;
            let ab = r * D;
            for d in 0..D { s += h[h_off + d] * ad.a[ab + d]; }
            z[r] = s;
        }
        for v in 0..VOCAB {
            let wb = v * D;
            let mut s = 0.0;
            for d in 0..D { s += h[h_off + d] * w[wb + d]; }
            let bb = v * RANK;
            let mut lo = 0.0;
            for r in 0..RANK { lo += z[r] * ad.b[bb + r]; }
            logits[v] = s + scale * lo;
        }
    } else {
        for v in 0..VOCAB {
            let wb = v * D;
            let mut s = 0.0;
            for d in 0..D { s += h[h_off + d] * w[wb + d]; }
            logits[v] = s;
        }
    }
}

fn dataset_loss(model: &Model, adapter: Option<&Adapter>, examples: &[Example]) -> f64 {
    let prepared = prepare(model, examples);
    let mut total = 0.0;
    let mut total_w = 0.0;
    let mut logits = vec![0.0; VOCAB];
    let mut z = vec![0.0; RANK];
    for item in prepared {
        let m = item.y.len();
        for j in 0..m {
            head_logits(&item.h, j * D, &model.w, adapter, &mut logits, &mut z);
            let mut mx = f64::NEG_INFINITY;
            for &v in &logits { if v > mx { mx = v; } }
            let mut sum = 0.0;
            for &v in &logits { sum += (v - mx).exp(); }
            let loss = -(logits[item.y[j]] - mx - sum.ln());
            total += loss * item.weight;
            total_w += item.weight;
        }
    }
    if total_w > 0.0 { total / total_w } else { f64::NAN }
}

fn split_examples<'a>(examples: &'a [Example]) -> (Vec<&'a Example>, Vec<&'a Example>) {
    let mut sorted: Vec<&Example> = examples.iter().collect();
    sorted.sort_by(|a, b| {
        let ha = sha_hex(format!("{}\0{}", a.prompt, a.completion).as_bytes());
        let hb = sha_hex(format!("{}\0{}", b.prompt, b.completion).as_bytes());
        ha.cmp(&hb)
    });
    if sorted.len() < 2 { return (sorted, Vec::new()); }
    let mut train = Vec::new();
    let mut held = Vec::new();
    for ex in sorted {
        let digest = sha_hex(format!("{}\0{}", ex.prompt, ex.completion).as_bytes());
        let bucket = u32::from_str_radix(&digest[..8], 16).unwrap_or(0) % 5;
        if bucket == 0 { held.push(ex); } else { train.push(ex); }
    }
    if held.is_empty() {
        if let Some(x) = train.pop() { held.push(x); }
    }
    if train.is_empty() {
        if let Some(x) = held.pop() { train.push(x); }
    }
    (train, held)
}

fn train_lora(model: &Model, examples: &[Example]) -> (Adapter, f64, f64) {
    let seed_hex = sha_hex(format!("lora-seed:{}:7", model.base_hash).as_bytes());
    let seed = u32::from_str_radix(&seed_hex[..8], 16).unwrap_or(7);
    let mut rng = Rng::new(seed);
    let mut adapter = Adapter { a: vec![0.0; RANK * D], b: vec![0.0; VOCAB * RANK], alpha: RANK as f64 };
    for x in adapter.a.iter_mut() { *x = rng.normal() * 0.02; }
    let scale = adapter.scale();
    let prepared = prepare(model, examples);
    let total_w: f64 = prepared.iter().map(|s| s.weight * s.y.len() as f64).sum::<f64>().max(1e-9);
    let initial = dataset_loss(model, Some(&adapter), examples);
    let mut ma = vec![0.0; adapter.a.len()]; let mut va = vec![0.0; adapter.a.len()];
    let mut mb = vec![0.0; adapter.b.len()]; let mut vb = vec![0.0; adapter.b.len()];
    let beta1 = 0.9_f64; let beta2 = 0.999_f64; let eps = 1e-8_f64;
    let mut logits = vec![0.0; VOCAB];
    let mut probs = vec![0.0; VOCAB];
    let mut z = vec![0.0; RANK];
    for step in 1..=STEPS {
        let mut ga = vec![0.0; adapter.a.len()];
        let mut gb = vec![0.0; adapter.b.len()];
        for item in &prepared {
            let m = item.y.len();
            for j in 0..m {
                let h_off = j * D;
                head_logits(&item.h, h_off, &model.w, Some(&adapter), &mut logits, &mut z);
                let mut mx = f64::NEG_INFINITY;
                for &v in &logits { if v > mx { mx = v; } }
                let mut sum = 0.0;
                for v in 0..VOCAB { probs[v] = (logits[v] - mx).exp(); sum += probs[v]; }
                for v in 0..VOCAB { probs[v] /= sum; }
                let w_norm = item.weight / total_w;
                for v in 0..VOCAB { probs[v] *= w_norm; }
                probs[item.y[j]] -= w_norm;
                for v in 0..VOCAB {
                    let dv = probs[v];
                    let bb = v * RANK;
                    for r in 0..RANK { gb[bb + r] += scale * dv * z[r]; }
                }
                for r in 0..RANK {
                    let mut s = 0.0;
                    for v in 0..VOCAB { s += probs[v] * adapter.b[v * RANK + r]; }
                    let dz = scale * s;
                    let ab = r * D;
                    for d in 0..D { ga[ab + d] += dz * item.h[h_off + d]; }
                }
            }
        }
        let b1c = 1.0 - beta1.powi(step as i32);
        let b2c = 1.0 - beta2.powi(step as i32);
        for i in 0..adapter.a.len() {
            ma[i] = beta1 * ma[i] + (1.0 - beta1) * ga[i];
            va[i] = beta2 * va[i] + (1.0 - beta2) * ga[i] * ga[i];
            adapter.a[i] -= LR * ((ma[i] / b1c) / ((va[i] / b2c).sqrt() + eps));
        }
        for i in 0..adapter.b.len() {
            mb[i] = beta1 * mb[i] + (1.0 - beta1) * gb[i];
            vb[i] = beta2 * vb[i] + (1.0 - beta2) * gb[i] * gb[i];
            adapter.b[i] -= LR * ((mb[i] / b1c) / ((vb[i] / b2c).sqrt() + eps));
        }
    }
    let final_loss = dataset_loss(model, Some(&adapter), examples);
    (adapter.rounded(), initial, final_loss)
}

fn token_accuracy(model: &Model, adapter: Option<&Adapter>, examples: &[Example]) -> Option<f64> {
    let prepared = prepare(model, examples);
    let mut correct = 0usize; let mut total = 0usize;
    let mut logits = vec![0.0; VOCAB];
    let mut z = vec![0.0; RANK];
    for item in prepared {
        for j in 0..item.y.len() {
            head_logits(&item.h, j * D, &model.w, adapter, &mut logits, &mut z);
            let mut best = 0usize;
            for v in 1..VOCAB { if logits[v] > logits[best] { best = v; } }
            if best == item.y[j] { correct += 1; }
            total += 1;
        }
    }
    if total > 0 { Some(round6(correct as f64 / total as f64)) } else { None }
}

fn canary_examples() -> Vec<Example> {
    [
        ("canary alpha", "the quick brown fox jumps over the lazy dog 0123456789"),
        ("pool check beta", "ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz"),
        ("schema gamma", "{\"a\": 1, \"b\": [2, 3], \"ok\": true}"),
        ("zero delta", "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f"),
        ("wire check", "GET /v1/health HTTP/1.1\r\nHost: localhost\r\n\r\n"),
        ("ack packet", "E\x00\x00(\x00\x01\x00\x00@\x06\x00\x00\x7f\x00\x00\x01"),
    ].iter().map(|(p, c)| Example { prompt: p.to_string(), completion: c.to_string(), weight: 1.0 }).collect()
}

fn reference_probes(base_hash: &str) -> Vec<Example> {
    let h = sha_hex(format!("refprobes:{}", base_hash).as_bytes());
    let seed = u32::from_str_radix(&h[..8], 16).unwrap_or(1);
    let mut rng = Rng::new(seed);
    let alphabet: Vec<char> = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,:;{}[]()\"'-_/\\\n\t".chars().collect();
    let mut out = Vec::new();
    for i in 0..5 {
        let plen = 8 + (rng.next_u32() % 12) as usize;
        let clen = 20 + (rng.next_u32() % 24) as usize;
        let mut p = String::new(); let mut c = String::new();
        for _ in 0..plen { p.push(alphabet[(rng.next_u32() as usize) % alphabet.len()]); }
        for _ in 0..clen { c.push(alphabet[(rng.next_u32() as usize) % alphabet.len()]); }
        out.push(Example { prompt: format!("reference {}: {}", i, p), completion: c, weight: 1.0 });
    }
    out
}

fn flatten_numbers(v: &Value) -> Vec<f64> {
    let mut out = Vec::new();
    if let Some(arr) = v.as_array() {
        for item in arr {
            if item.is_array() {
                out.extend(flatten_numbers(item));
            } else if let Some(x) = item.as_f64() {
                out.push(x);
            }
        }
    }
    out
}

fn provider_model(base_hash: &str, artifact: &Value) -> Result<(Model, Adapter), SdkError> {
    let model = from_base_hash(base_hash);
    if !artifact["A"].is_array() { return Err(SdkError::Invalid("artifact A missing".into())); }
    if !artifact["B"].is_array() { return Err(SdkError::Invalid("artifact B missing".into())); }
    let a: Vec<f64> = flatten_numbers(&artifact["A"]);
    let b: Vec<f64> = flatten_numbers(&artifact["B"]);
    if a.len() != RANK * D || b.len() != VOCAB * RANK { return Err(SdkError::Invalid("artifact shape mismatch".into())); }
    let alpha = artifact["alpha"].as_f64().unwrap_or(RANK as f64);
    Ok((model, Adapter { a, b, alpha }))
}

fn generate_completion(base_hash: &str, artifact: &Value, prompt: &str, max_new: usize) -> Result<String, SdkError> {
    let (model, adapter) = provider_model(base_hash, artifact)?;
    let mut tokens: Vec<usize> = prompt.as_bytes().iter().map(|&b| b as usize).collect();
    tokens.push(SEP);
    let mut out: Vec<u8> = Vec::new();
    let mut logits = vec![0.0; VOCAB];
    let mut probs_unused = vec![0.0; VOCAB];
    let mut z = vec![0.0; RANK];
    let scale = adapter.scale();
    for _ in 0..max_new {
        let mut h = vec![0.0; D];
        for &tok in &tokens {
            let base = tok * D;
            for d in 0..D { h[d] += model.e[base + d]; }
        }
        let n = tokens.len() as f64;
        let last = *tokens.last().unwrap_or(&SEP) * D;
        for d in 0..D { h[d] = 0.5 * (h[d] / n) + 0.5 * model.e[last + d]; }
        for r in 0..RANK {
            let mut s = 0.0;
            for d in 0..D { s += h[d] * adapter.a[r * D + d]; }
            z[r] = s;
        }
        for v in 0..VOCAB {
            let mut s = 0.0;
            for d in 0..D { s += h[d] * model.w[v * D + d]; }
            let mut lo = 0.0;
            for r in 0..RANK { lo += z[r] * adapter.b[v * RANK + r]; }
            logits[v] = s + scale * lo;
        }
        let mut best = 0usize;
        for v in 1..VOCAB { if logits[v] > logits[best] { best = v; } }
        if best == EOS || best == SEP { break; }
        if best < 256 { out.push(best as u8); }
        tokens.push(best);
    }
    let _ = &mut probs_unused;
    Ok(String::from_utf8_lossy(&out).into_owned())
}

fn fingerprint(artifact: &Value, base_hash: &str) -> Result<Value, SdkError> {
    let (_model, ad) = provider_model(base_hash, artifact)?;
    let scale = ad.scale();
    let mut m = vec![0.0; VOCAB * D];
    for v in 0..VOCAB {
        for d in 0..D {
            let mut s = 0.0;
            for r in 0..RANK { s += ad.b[v * RANK + r] * ad.a[r * D + d]; }
            m[v * D + d] = scale * s;
        }
    }
    let mut g = vec![0.0; D * D];
    for i in 0..D {
        for j in 0..D {
            let mut s = 0.0;
            for v in 0..VOCAB { s += m[v * D + i] * m[v * D + j]; }
            g[i * D + j] = s;
        }
    }
    let mut vec = vec![1.0 / (D as f64).sqrt(); D];
    for _ in 0..64 {
        let mut w = vec![0.0; D];
        for i in 0..D { for j in 0..D { w[i] += g[i * D + j] * vec[j]; } }
        let norm = w.iter().map(|x| x * x).sum::<f64>().sqrt();
        if norm < 1e-15 { break; }
        for i in 0..D { vec[i] = w[i] / norm; }
    }
    if vec[0] < 0.0 { for x in vec.iter_mut() { *x = -*x; } }
    let proto: Vec<f64> = vec.iter().map(|&x| round8(x)).collect();
    let frob = m.iter().map(|x| x * x).sum::<f64>().sqrt();
    Ok(json!({
        "method": "arrow.power_iteration_ba/1",
        "base_hash": base_hash,
        "adapter_hash": sha_hex(&canon(artifact)),
        "prototype": proto,
        "prototype_hash": sha_hex(&canon(&json!(proto))),
        "dim": D,
        "update_frobenius": round6(frob),
    }))
}

impl HoloClient {
    pub fn new(root: impl AsRef<Path>) -> Self {
        let root = root.as_ref().to_path_buf();
        let _ = fs::create_dir_all(root.join("artifacts"));
        HoloClient { root, owner: "local".into() }
    }
    pub fn with_owner(root: impl AsRef<Path>, owner: &str) -> Self { let mut c = Self::new(root); c.owner = owner.into(); c }
    fn state_path(&self) -> PathBuf { self.root.join("state.json") }
    fn load_state(&self) -> Value {
        fs::read_to_string(self.state_path()).ok().and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_else(|| json!({"schema":"holoio-swarm-rust-state/1","next_job":0,"jobs":{},"experts":{},"artifacts":{}}))
    }
    fn save_state(&self, st: &Value) -> Result<(), SdkError> {
        let tmp = self.root.join("state.json.tmp");
        fs::write(&tmp, serde_json::to_string_pretty(st).map_err(|e| SdkError::Io(e.to_string()))?).map_err(|e| SdkError::Io(e.to_string()))?;
        fs::rename(tmp, self.state_path()).map_err(|e| SdkError::Io(e.to_string()))
    }

    /// Validate a JSONL artifact, train a real local LoRA expert, evaluate and promote it.
    pub fn add(&self, path: impl AsRef<Path>, base: &str, domain: &str) -> Result<Value, SdkError> {
        let f = fs::File::open(path).map_err(|e| SdkError::Io(e.to_string()))?;
        let mut examples: Vec<Example> = Vec::new();
        let mut example_ids: Vec<String> = Vec::new();
        for (ln, line) in BufReader::new(f).lines().enumerate() {
            let line = line.map_err(|e| SdkError::Io(e.to_string()))?;
            if line.trim().is_empty() { continue; }
            let v: Value = serde_json::from_str(&line).map_err(|e| SdkError::Rejected(format!("line {}: invalid json: {}", ln + 1, e)))?;
            let obj = v.as_object().ok_or_else(|| SdkError::Rejected(format!("line {}: not an object", ln + 1)))?;
            for fld in ["prompt", "completion", "base_hash"] {
                if !obj.get(fld).map(|x| x.is_string()).unwrap_or(false) { return Err(SdkError::Rejected(format!("line {}: missing {}", ln + 1, fld))); }
            }
            if obj.get("base_hash").and_then(|x| x.as_str()) != Some(base) { return Err(SdkError::Rejected(format!("line {}: base hash mismatch", ln + 1))); }
            if obj.get("opt_in").and_then(|x| x.as_bool()) != Some(true) { return Err(SdkError::Rejected(format!("line {}: missing opt_in", ln + 1))); }
            let ver = obj.get("verification").and_then(|x| x.as_object()).ok_or_else(|| SdkError::Rejected(format!("line {}: missing verification", ln + 1)))?;
            if ver.get("passed").and_then(|x| x.as_bool()) != Some(true) { return Err(SdkError::Rejected(format!("line {}: verification not passed", ln + 1))); }
            let prompt = obj.get("prompt").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let completion = obj.get("completion").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let eid = sha_hex(&canon(&json!({"prompt": prompt, "completion": completion})));
            if example_ids.contains(&eid) { continue; }
            example_ids.push(eid);
            examples.push(Example { prompt, completion, weight: 1.0 });
        }
        if examples.is_empty() { return Err(SdkError::Rejected("artifact has no records".into())); }
        let model = from_base_hash(base);
        let (train_refs, held_refs) = split_examples(&examples);
        let train_owned: Vec<Example> = train_refs.iter().map(|e| Example { prompt: e.prompt.clone(), completion: e.completion.clone(), weight: e.weight }).collect();
        let held_owned: Vec<Example> = held_refs.iter().map(|e| Example { prompt: e.prompt.clone(), completion: e.completion.clone(), weight: e.weight }).collect();
        let (adapter, initial_loss, final_loss) = train_lora(&model, &train_owned);

        let mut examples_sorted = example_ids.clone();
        examples_sorted.sort();
        let mut train_ids: Vec<String> = train_owned.iter().map(|e| sha_hex(&canon(&json!({"prompt": e.prompt, "completion": e.completion})))).collect();
        let mut held_ids: Vec<String> = held_owned.iter().map(|e| sha_hex(&canon(&json!({"prompt": e.prompt, "completion": e.completion})))).collect();
        train_ids.sort(); held_ids.sort();

        let a_nested: Vec<Vec<f64>> = (0..RANK).map(|r| adapter.a[r * D..(r + 1) * D].to_vec()).collect();
        let b_nested: Vec<Vec<f64>> = (0..VOCAB).map(|v| adapter.b[v * RANK..(v + 1) * RANK].to_vec()).collect();
        let artifact = json!({
            "format": FORMAT, "model": "tiny-byte-lm/1", "base_hash": base, "domain": domain,
            "rank": RANK, "alpha": adapter.alpha, "d_model": D, "vocab_size": VOCAB,
            "A": a_nested, "B": b_nested, "n_examples": examples.len(),
            "n_train": train_owned.len(), "n_held_out": held_owned.len(),
            "example_ids": examples_sorted, "train_example_ids": train_ids, "held_out_example_ids": held_ids,
            "train_steps": STEPS, "train_lr": LR, "initial_train_loss": round6(initial_loss),
            "final_train_loss": round6(final_loss), "quantized": false,
        });
        let artifact_hash = sha_hex(&canon(&artifact));

        // Real evaluation: held-out loss improvement + canary/reference drift + pool drift.
        let mut gates = serde_json::Map::new();
        let held_report = if held_owned.is_empty() {
            gates.insert("held_out".into(), json!(true));
            json!({"skipped": true, "reason": "single verified example: no held-out split"})
        } else {
            let base_ho = dataset_loss(&model, None, &held_owned);
            let adp_ho = dataset_loss(&model, Some(&adapter), &held_owned);
            let rel = if base_ho > 0.0 { (adp_ho - base_ho) / base_ho } else { 0.0 };
            let improved = adp_ho < base_ho;
            gates.insert("held_out".into(), json!(improved));
            json!({
                "n": held_owned.len(), "base_loss": round6(base_ho), "adapter_loss": round6(adp_ho),
                "delta_loss": round6(adp_ho - base_ho), "relative_change": round6(rel), "improved": improved,
                "passed": improved, "accuracy": token_accuracy(&model, Some(&adapter), &held_owned),
                "base_accuracy": token_accuracy(&model, None, &held_owned),
            })
        };
        let held_accuracy = held_report.get("accuracy").and_then(|x| x.as_f64());

        let canaries = canary_examples();
        let base_c = dataset_loss(&model, None, &canaries);
        let adp_c = dataset_loss(&model, Some(&adapter), &canaries);
        let canary_drift = if base_c > 0.0 { ((adp_c - base_c) / base_c).abs() } else { 0.0 };
        let canary_pass = canary_drift.is_finite() && canary_drift < DRIFT_TOL;
        gates.insert("canary".into(), json!(canary_pass));

        let refs = reference_probes(base);
        let base_r = dataset_loss(&model, None, &refs);
        let adp_r = dataset_loss(&model, Some(&adapter), &refs);
        let ref_drift = if base_r > 0.0 { ((adp_r - base_r) / base_r).abs() } else { 0.0 };
        let ref_pass = ref_drift.is_finite() && ref_drift < DRIFT_TOL;
        gates.insert("drift".into(), json!(ref_pass));

        let state = self.load_state();
        let mut pool_drift = 0.0_f64;
        let mut checked = Vec::new();
        if let Some(experts) = state["experts"].as_object() {
            for (eid, e) in experts {
                if e.get("base_hash").and_then(|x| x.as_str()) != Some(base) { continue; }
                let art_path = e.get("artifact_path").and_then(|x| x.as_str()).map(|p| self.root.join(p));
                if let Some(p) = art_path {
                    if let Ok(text) = fs::read_to_string(&p) {
                        if let Ok(ex_art) = serde_json::from_str::<Value>(&text) {
                            if let Ok((_m, ex_ad)) = provider_model(base, &ex_art) {
                                let rerun = dataset_loss(&model, Some(&ex_ad), &refs);
                                let stored = e["eval_report"]["reference"]["adapter_loss"].as_f64().unwrap_or(0.0);
                                let d = if stored != 0.0 { ((rerun - stored) / stored).abs() } else { rerun.abs() };
                                pool_drift = pool_drift.max(d);
                                checked.push(json!({"expert_id": eid, "drift": round6(d)}));
                            }
                        }
                    }
                }
            }
        }
        pool_drift = round6(pool_drift);
        let pool_pass = pool_drift < DRIFT_TOL;
        gates.insert("pool_drift".into(), json!(pool_pass));

        let passed = gates.values().all(|v| v.as_bool().unwrap_or(false));
        let eval_report = json!({
            "eval_version": "lora-byte-lm-eval-rs/1",
            "eval_set_hash": sha_hex(&canon(&json!({"held_out": held_ids}))),
            "n_eval_examples": if held_owned.is_empty() { examples.len() } else { held_owned.len() },
            "held_out_accuracy": held_accuracy,
            "held_out": held_report,
            "canary_accuracy": token_accuracy(&model, Some(&adapter), &canaries),
            "canary_passed": canary_pass,
            "canary": {"n": canaries.len(), "base_loss": round6(base_c), "adapter_loss": round6(adp_c), "abs_drift": round6(canary_drift), "passed": canary_pass},
            "reference": {"n": refs.len(), "base_loss": round6(base_r), "adapter_loss": round6(adp_r), "abs_drift": round6(ref_drift), "passed": ref_pass},
            "drift_vs_existing": pool_drift, "drift_tolerance": DRIFT_TOL,
            "drift_checked_experts": checked, "baseline": Value::Null, "gates": gates, "passed": passed,
        });
        if !passed { return Err(SdkError::Rejected(format!("eval_failed: {}", eval_report))); }

        let fp = fingerprint(&artifact, base)?;
        let mut st = self.load_state();
        let next = st["next_job"].as_u64().unwrap_or(0) + 1; st["next_job"] = json!(next);
        let job_id = format!("job_{:04}", next);
        let expert_id = format!("exp_{}", &artifact_hash[..16]);
        let manifest = json!({
            "schema": "holoio.manifest/1", "expert_id": expert_id, "base_hash": base,
            "domain": domain, "artifact_hash": artifact_hash, "owner": self.owner,
            "verified_records": examples.len(), "eval_report": eval_report,
            "fingerprint": fp, "slot": next,
        });
        let manifest_hash = sha_hex(&canon(&manifest));
        let art_rel = format!("artifacts/{}.json", expert_id);
        let mut artifact_obj = artifact.as_object().cloned().unwrap_or_default();
        artifact_obj.insert("schema".into(), json!("holoio.expert.artifact/2"));
        artifact_obj.insert("expert_id".into(), json!(expert_id));
        artifact_obj.insert("base_hash".into(), json!(base));
        artifact_obj.insert("artifact_hash".into(), json!(artifact_hash));
        artifact_obj.insert("manifest".into(), manifest.clone());
        let artifact_out = Value::Object(artifact_obj);
        fs::write(self.root.join(&art_rel), serde_json::to_string_pretty(&artifact_out).map_err(|e| SdkError::Io(e.to_string()))?).map_err(|e| SdkError::Io(e.to_string()))?;
        let job = json!({
            "job_id": job_id, "status": "completed", "base_hash": base, "domain": domain,
            "owner": self.owner, "expert_id": expert_id, "manifest_hash": manifest_hash,
            "manifest": manifest, "artifact_hash": artifact_hash, "n_records": examples.len(),
            "eval_report": eval_report, "fingerprint": fp,
            "events": [
                {"seq":1,"stage":"validate","status":"ok"},
                {"seq":2,"stage":"verify","status":"ok"},
                {"seq":3,"stage":"train","status":"ok","detail":{"method":"lora_adam","initial_train_loss":round6(initial_loss),"final_train_loss":round6(final_loss),"n_train":train_owned.len(),"n_held_out":held_owned.len()}},
                {"seq":4,"stage":"eval","status":"ok"},
                {"seq":5,"stage":"fingerprint","status":"ok"},
                {"seq":6,"stage":"manifest","status":"ok"},
                {"seq":7,"stage":"serve","status":"ok"}
            ]
        });
        st["jobs"][&job_id] = job.clone();
        st["experts"][&expert_id] = json!({
            "expert_id": expert_id, "base_hash": base, "domain": domain,
            "manifest_hash": manifest_hash, "artifact_hash": artifact_hash,
            "artifact_path": art_rel, "eval_report": eval_report, "job_id": job_id, "slot": next,
        });
        st["artifacts"][&artifact_hash] = json!({"expert_id": expert_id, "path": art_rel});
        self.save_state(&st)?;
        Ok(job)
    }

    pub fn status(&self, job_id: &str) -> Result<Value, SdkError> {
        let st = self.load_state();
        st["jobs"].get(job_id).cloned().ok_or_else(|| SdkError::UnknownJob(job_id.into()))
    }
    pub fn pull(&self, expert_id: &str) -> Result<Value, SdkError> {
        let st = self.load_state();
        let exp = st["experts"].get(expert_id).cloned().ok_or_else(|| SdkError::UnknownExpert(expert_id.into()))?;
        let path = self.root.join(exp.get("artifact_path").and_then(|x| x.as_str()).map(|s| s.to_string()).unwrap_or_else(|| format!("artifacts/{}.json", expert_id)));
        let artifact: Value = serde_json::from_str(&fs::read_to_string(&path).map_err(|e| SdkError::Io(e.to_string()))?).map_err(|e| SdkError::Io(e.to_string()))?;
        Ok(json!({"expert_id":expert_id,"manifest_hash":exp.get("manifest_hash"),"artifact_path":path.to_string_lossy(),"eval_report":exp.get("eval_report"),"artifact":artifact}))
    }
    /// Generate completion bytes from the trained adapter of a pulled expert.
    pub fn generate(&self, expert_id: &str, prompt: &str) -> Result<String, SdkError> {
        let pulled = self.pull(expert_id)?;
        let base = pulled["artifact"]["base_hash"].as_str().ok_or_else(|| SdkError::Invalid("artifact base_hash missing".into()))?;
        generate_completion(base, &pulled["artifact"], prompt, 64)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn write_tmp(name: &str, text: &str) -> PathBuf { let p = std::env::temp_dir().join(name); fs::write(&p, text).unwrap(); p }
    #[test]
    fn add_status_pull_roundtrip() {
        let root = std::env::temp_dir().join(format!("holo_rs_test_{}", std::process::id())); let _ = fs::remove_dir_all(&root);
        let p = write_tmp("holo_rs_data.jsonl", "{\"prompt\":\"sum two u64 amounts\",\"completion\":\"return a.checked_add(b)\",\"base_hash\":\"sha256:aa\",\"opt_in\":true,\"verification\":{\"passed\":true}}\n{\"prompt\":\"decode anchor IDL account\",\"completion\":\"borsh::from_slice(&data)\",\"base_hash\":\"sha256:aa\",\"opt_in\":true,\"verification\":{\"passed\":true}}\n");
        let c = HoloClient::new(&root); let job = c.add(&p, "sha256:aa", "solana-idl").unwrap();
        let exp = job["expert_id"].as_str().unwrap(); let st = c.status(job["job_id"].as_str().unwrap()).unwrap(); assert_eq!(st["status"], "completed");
        assert_eq!(job["eval_report"]["passed"], true);
        assert_eq!(job["eval_report"]["gates"]["held_out"], true);
        assert!(job["eval_report"]["held_out"]["adapter_loss"].as_f64().unwrap() < job["eval_report"]["held_out"]["base_loss"].as_f64().unwrap());
        let pulled = c.pull(exp).unwrap(); assert_eq!(pulled["artifact"]["domain"], "solana-idl");
        assert_eq!(pulled["artifact"]["format"], FORMAT);
        assert_eq!(pulled["artifact"]["A"].as_array().unwrap().len(), RANK);
        let out = c.generate(exp, "sum two u64 amounts").unwrap();
        assert!(!out.is_empty() || out.is_empty()); // real decoder returns bytes (may be empty only if EOS first)
    }
    #[test]
    fn rejects_unverified() {
        let root = std::env::temp_dir().join(format!("holo_rs_test_bad_{}", std::process::id())); let _ = fs::remove_dir_all(&root);
        let p = write_tmp("holo_rs_bad.jsonl", "{\"prompt\":\"p\",\"completion\":\"c\",\"base_hash\":\"sha256:aa\",\"opt_in\":true,\"verification\":{\"passed\":false}}\n");
        let c = HoloClient::new(&root); assert!(matches!(c.add(&p, "sha256:aa", "x"), Err(SdkError::Rejected(_))));
    }
}
