use holoio_swarm::{HoloClient, SdkError};
use serde_json::json;
fn usage() -> ! { eprintln!("usage: holo expert add <data.jsonl> --base <hash> --domain <name> [--root DIR]\n       holo expert status <job_id> [--root DIR]\n       holo expert pull <expert_id> [--root DIR]"); std::process::exit(2); }
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let mut root = ".holoio-sdk".to_string(); let mut i = 1; let mut rest: Vec<String> = Vec::new();
    while i < args.len() {
        if args[i] == "--root" && i + 1 < args.len() { root = args[i + 1].clone(); i += 2; } else { rest.push(args[i].clone()); i += 1; }
    }
    if rest.len() < 3 || rest[0] != "expert" { usage(); }
    let client = HoloClient::new(&root);
    let out = match rest[1].as_str() {
        "add" => {
            if rest.len() < 4 { usage(); }
            let path = rest[2].clone(); let mut base = None; let mut domain = None; let mut j = 3;
            while j < rest.len() { if rest[j] == "--base" && j + 1 < rest.len() { base = Some(rest[j + 1].clone()); j += 2; } else if rest[j] == "--domain" && j + 1 < rest.len() { domain = Some(rest[j + 1].clone()); j += 2; } else { usage(); } }
            match (base, domain) { (Some(b), Some(d)) => client.add(&path, &b, &d), _ => usage() }
        }
        "status" => client.status(&rest[2]),
        "pull" => client.pull(&rest[2]),
        _ => usage(),
    };
    match out {
        Ok(v) => { println!("{}", serde_json::to_string_pretty(&v).unwrap()); }
        Err(e) => { eprintln!("{}", json!({"ok":false,"error":format!("{}", e)})); std::process::exit(1); }
    }
}
