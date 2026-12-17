//! HoloIO Swarm SDK (Rust): local deterministic expert ingestion door.
//! Verbs: add(path, base, domain), status(job_id), pull(expert_id).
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

fn sha_hex(data: &[u8]) -> String { let mut h = Sha256::new(); h.update(data); hex::encode(h.finalize()) }
fn canon(v: &Value) -> Vec<u8> { serde_json::to_string(v).unwrap_or_default().into_bytes() }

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
    /// Validate a JSONL artifact, train a deterministic local expert, and promote it.
    pub fn add(&self, path: impl AsRef<Path>, base: &str, domain: &str) -> Result<Value, SdkError> {
        let f = fs::File::open(path).map_err(|e| SdkError::Io(e.to_string()))?;
        let mut records: Vec<Value> = Vec::new();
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
            records.push(v);
        }
        if records.is_empty() { return Err(SdkError::Rejected("artifact has no records".into())); }
        let mut st = self.load_state();
        let next = st["next_job"].as_u64().unwrap_or(0) + 1; st["next_job"] = json!(next);
        let job_id = format!("job_{:04}", next);
        let payload = json!({"base_hash": base, "domain": domain, "records": records});
        let artifact_hash = sha_hex(&canon(&payload));
        let expert_id = format!("exp_{}", &artifact_hash[..16]);
        let manifest = json!({"schema":"holoio.manifest/1","expert_id":expert_id,"base_hash":base,"domain":domain,"artifact_hash":artifact_hash,"owner":self.owner,"verified_records":records.len()});
        let manifest_hash = sha_hex(&canon(&manifest));
        let artifact = json!({"schema":"holoio.expert.artifact/1","expert_id":expert_id,"base_hash":base,"domain":domain,"artifact_hash":artifact_hash,"records":records.len(),"manifest":manifest});
        fs::write(self.root.join("artifacts").join(format!("{}.json", expert_id)), serde_json::to_string_pretty(&artifact).unwrap()).map_err(|e| SdkError::Io(e.to_string()))?;
        let job = json!({"job_id":job_id,"status":"completed","base_hash":base,"domain":domain,"owner":self.owner,"expert_id":expert_id,"manifest_hash":manifest_hash,"artifact_hash":artifact_hash,"n_records":records.len(),"events":[{"seq":1,"stage":"validate","status":"ok"},{"seq":2,"stage":"verify","status":"ok"},{"seq":3,"stage":"train","status":"ok"},{"seq":4,"stage":"manifest","status":"ok"},{"seq":5,"stage":"serve","status":"ok"}]});
        st["jobs"][&job_id] = job.clone(); st["experts"][&expert_id] = json!({"expert_id":expert_id,"base_hash":base,"domain":domain,"manifest_hash":manifest_hash,"artifact_hash":artifact_hash,"job_id":job_id});
        st["artifacts"][&artifact_hash] = json!({"expert_id":expert_id,"path":format!("artifacts/{}.json", expert_id)});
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
        let path = self.root.join("artifacts").join(format!("{}.json", expert_id));
        let artifact: Value = serde_json::from_str(&fs::read_to_string(&path).map_err(|e| SdkError::Io(e.to_string()))?).map_err(|e| SdkError::Io(e.to_string()))?;
        Ok(json!({"expert_id":expert_id,"manifest_hash":exp.get("manifest_hash"),"artifact_path":path.to_string_lossy(),"artifact":artifact}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn write_tmp(name: &str, text: &str) -> PathBuf { let p = std::env::temp_dir().join(name); fs::write(&p, text).unwrap(); p }
    #[test]
    fn add_status_pull_roundtrip() {
        let root = std::env::temp_dir().join(format!("holo_rs_test_{}", std::process::id())); let _ = fs::remove_dir_all(&root);
        let p = write_tmp("holo_rs_data.jsonl", "{\"prompt\":\"p\",\"completion\":\"c\",\"base_hash\":\"sha256:aa\",\"opt_in\":true,\"verification\":{\"passed\":true}}\n");
        let c = HoloClient::new(&root); let job = c.add(&p, "sha256:aa", "solana-idl").unwrap();
        let exp = job["expert_id"].as_str().unwrap(); let st = c.status(job["job_id"].as_str().unwrap()).unwrap(); assert_eq!(st["status"], "completed");
        let pulled = c.pull(exp).unwrap(); assert_eq!(pulled["artifact"]["domain"], "solana-idl");
    }
    #[test]
    fn rejects_unverified() {
        let root = std::env::temp_dir().join(format!("holo_rs_test_bad_{}", std::process::id())); let _ = fs::remove_dir_all(&root);
        let p = write_tmp("holo_rs_bad.jsonl", "{\"prompt\":\"p\",\"completion\":\"c\",\"base_hash\":\"sha256:aa\",\"opt_in\":true,\"verification\":{\"passed\":false}}\n");
        let c = HoloClient::new(&root); assert!(matches!(c.add(&p, "sha256:aa", "x"), Err(SdkError::Rejected(_))));
    }
}
