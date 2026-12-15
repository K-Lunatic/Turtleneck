use anyhow::{bail, Context, Result};
use serde_json::{json, Value};
use std::collections::HashMap;
use turtleneck_mesh::events::State;
use turtleneck_mesh::identity::Identity;
use turtleneck_mesh::link::{self, LinkInfo};
use turtleneck_mesh::pairing::{self, PeerState, Quota};
use turtleneck_mesh::store;

const USAGE: &str = "usage: turtleneck-mesh <command>
  identity [--alias NAME]
  pair-offer <scope-json> [--addr HOST:PORT] [--daily-bytes N] [--max-message-bytes N]
  pair-accept <offer-token> [--addr HOST:PORT]
  pair-complete <accept-token>          (issuer: registers the peer as pending)
  peers | status
  peer-approve|peer-pause|peer-resume|peer-revoke <peer-id>
  pause-all | resume-all
  serve [--listen HOST:PORT]";

fn flag(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

fn positional(args: &[String]) -> Result<&str> {
    args.get(1).filter(|a| !a.starts_with("--")).map(String::as_str).context(USAGE)
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(value) => println!("{value}"),
        Err(error) => {
            println!("{}", json!({ "ok": false, "error": format!("{error:#}") }));
            std::process::exit(1);
        }
    }
}

fn run(args: &[String]) -> Result<Value> {
    let dir = store::mesh_dir();
    let command = args.first().map(String::as_str).unwrap_or("");
    let state = State::new(&dir);
    Ok(match command {
        "identity" => {
            let me = Identity::load_or_create(&dir, flag(args, "--alias").as_deref().unwrap_or(""))?;
            json!({ "ok": true, "peerId": me.card.peer_id, "alias": me.card.alias })
        }
        "pair-offer" => {
            let me = Identity::load(&dir)?;
            let scope = pairing::parse_scope(positional(args)?)?;
            let mut quota = Quota::default();
            if let Some(n) = flag(args, "--daily-bytes") {
                quota.daily_bytes = n.parse()?;
            }
            if let Some(n) = flag(args, "--max-message-bytes") {
                quota.max_message_bytes = n.parse()?;
            }
            let token = pairing::offer(&dir, &me, scope, quota, flag(args, "--addr"))?;
            json!({ "ok": true, "offer": token, "expiresInSeconds": pairing::OFFER_TTL_SECS })
        }
        "pair-accept" => {
            let me = Identity::load(&dir)?;
            let (token, record) = pairing::accept(&dir, &me, positional(args)?, flag(args, "--addr"))?;
            json!({ "ok": true, "accept": token, "peerId": record.card.peer_id, "sas": record.sas })
        }
        "pair-complete" => {
            let record = pairing::complete(&dir, positional(args)?)?;
            json!({ "ok": true, "peerId": record.card.peer_id, "state": record.state, "sas": record.sas,
                    "next": "compare the 6-digit code on both devices, then run peer-approve" })
        }
        "peer-approve" | "peer-pause" | "peer-resume" | "peer-revoke" => {
            let peer = positional(args)?;
            let current = pairing::load_record(&dir, peer)?.state;
            let (from, to) = match command {
                "peer-approve" => (Some(PeerState::Pending), PeerState::Approved),
                "peer-pause" => (Some(PeerState::Approved), PeerState::Paused),
                "peer-resume" => (Some(PeerState::Paused), PeerState::Approved),
                _ => (None, PeerState::Revoked),
            };
            if from.is_some_and(|f| f != current) {
                bail!("peer is {current:?}; {command} needs {:?}", from.unwrap());
            }
            let record = pairing::set_state(&dir, peer, to)?;
            json!({ "ok": true, "peerId": peer, "state": record.state })
        }
        "pause-all" | "resume-all" => {
            state.set_paused_all(command == "pause-all")?;
            json!({ "ok": true, "pausedAll": state.paused_all() })
        }
        "peers" | "status" => {
            let links: HashMap<String, LinkInfo> = store::read_json_or(&dir.join("state").join("links.json"))?;
            let me = if dir.join("identity.json").exists() { Some(Identity::load(&dir)?.card.peer_id) } else { None };
            let mut status = link::status_of(&dir, &state, &links);
            status["ok"] = json!(true);
            status["peerId"] = json!(me);
            status
        }
        "serve" => {
            let listen = flag(args, "--listen").map(|a| a.parse()).transpose()?;
            tokio::runtime::Runtime::new()?.block_on(link::serve(dir, listen))?;
            json!({ "ok": true })
        }
        _ => bail!("{USAGE}"),
    })
}
