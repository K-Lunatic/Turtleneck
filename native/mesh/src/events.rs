//! Signed event envelopes, receiver checks, quota, and the durable outbox/mailbox.
use crate::identity::{self, Identity};
use crate::pairing::{canonical, new_message_id, PeerRecord, PeerState};
use crate::store;
use anyhow::{bail, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, VecDeque};
use std::io::Write;
use std::path::{Path, PathBuf};

pub const SCHEMA_VERSION: u32 = 1;
pub const MAX_SKEW_MS: i64 = 5 * 60 * 1000;
pub const RECENT_IDS: usize = 10_000;
pub const OUTBOX_MAX_EVENTS: usize = 1000;
pub const OUTBOX_MAX_BYTES: usize = 5 << 20;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct EventScope {
    pub repo: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Envelope {
    pub schema_version: u32,
    pub message_id: String,
    pub sender_peer_id: String,
    pub timestamp: i64,
    pub stream: String,
    pub sequence: u64,
    pub kind: String,
    pub scope: EventScope,
    pub payload: Value,
    #[serde(default)]
    pub sig: String,
}

impl Envelope {
    fn signing_bytes(&self) -> Result<Vec<u8>> {
        let mut value = serde_json::to_value(self)?;
        value.as_object_mut().unwrap().remove("sig");
        canonical(&value)
    }
}

/// Quota is metered on the canonical, uncompressed payload so compression cannot hide bytes.
pub fn payload_size(payload: &Value) -> usize {
    canonical(payload).map(|b| b.len()).unwrap_or(usize::MAX)
}

pub fn stream_of(kind: &str) -> &'static str {
    match kind {
        "note.patch" | "note.cursor" => "note",
        "chat.message" => "chat",
        "job.progress" => "job",
        _ => "transcript",
    }
}

pub fn now_ms() -> i64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis() as i64
}

fn utc_day(ms: i64) -> i64 {
    ms.div_euclid(86_400_000)
}

/// Does this record let `kind` about `scope` cross between the two devices?
pub fn in_scope(record: &PeerRecord, kind: &str, scope: &EventScope) -> bool {
    let granted = record.scope();
    granted.kinds.iter().any(|k| k == kind)
        && granted.repos.contains(&scope.repo)
        && scope.note.as_ref().is_some_and(|n| granted.notes.contains(n))
}

#[derive(Debug, Default, Serialize, Deserialize)]
pub struct InboxState {
    pub streams: BTreeMap<String, u64>,
    pub recent: VecDeque<String>,
}

#[derive(Debug, Default, Clone, Serialize, Deserialize)]
pub struct QuotaUse {
    pub day: i64,
    pub bytes: u64,
}

#[derive(Debug, PartialEq)]
pub enum Verdict {
    /// Apply it, then ACK.
    Accept,
    /// Already applied (a resend after reconnect): ACK again, do not apply.
    Duplicate,
    /// Never apply. The reason goes back to the sender and to the local audit log.
    Reject(String),
}

/// Receiver-side check, in the order the RFC fixes. Pure: callers persist state on Accept.
pub fn check(record: &PeerRecord, paused_all: bool, inbox: &InboxState, quota: &QuotaUse, env: &Envelope, now: i64) -> Verdict {
    let reject = |why: &str| Verdict::Reject(why.to_string());
    if record.state != PeerState::Approved || paused_all {
        return reject("peer not approved");
    }
    if env.sender_peer_id != record.card.peer_id {
        return reject("sender mismatch");
    }
    match env.signing_bytes() {
        Ok(bytes) if identity::verify(&record.card.public_key, &bytes, &env.sig).is_ok() => {}
        _ => return reject("bad signature"),
    }
    if env.schema_version != SCHEMA_VERSION {
        return reject("unsupported schema version");
    }
    if (env.timestamp - now).abs() > MAX_SKEW_MS {
        return reject("timestamp outside allowed clock skew");
    }
    if env.stream != stream_of(&env.kind) {
        return reject("wrong stream for kind");
    }
    let last = inbox.streams.get(&env.stream).copied().unwrap_or(0);
    if env.sequence <= last {
        return Verdict::Duplicate;
    }
    if inbox.recent.contains(&env.message_id) {
        return reject("replayed message id");
    }
    if !in_scope(record, &env.kind, &env.scope) {
        return reject("out of scope");
    }
    let size = payload_size(&env.payload) as u64;
    if size > record.quota().max_message_bytes {
        return reject("message too large");
    }
    let used = if quota.day == utc_day(now) { quota.bytes } else { 0 };
    if used + size > record.quota().daily_bytes {
        return reject("quota");
    }
    Verdict::Accept
}

pub fn record_accept(inbox: &mut InboxState, quota: &mut QuotaUse, env: &Envelope, now: i64) {
    inbox.streams.insert(env.stream.clone(), env.sequence);
    inbox.recent.push_back(env.message_id.clone());
    while inbox.recent.len() > RECENT_IDS {
        inbox.recent.pop_front();
    }
    let day = utc_day(now);
    if quota.day != day {
        *quota = QuotaUse { day, bytes: 0 };
    }
    quota.bytes += payload_size(&env.payload) as u64;
}

/// Start of the next UTC day, when a quota pause lifts.
pub fn quota_resets_at(now: i64) -> i64 {
    (utc_day(now) + 1) * 86_400_000
}

#[derive(Debug, Default, Serialize, Deserialize)]
pub struct Outbox {
    pub next: BTreeMap<String, u64>,
    pub queue: Vec<Envelope>,
}

impl Outbox {
    fn bytes(&self) -> usize {
        self.queue.iter().map(|e| payload_size(&e.payload)).sum()
    }

    /// Bounded queue: progress and cursors are expendable, patches and chat are not.
    fn make_room(&mut self, incoming: usize) -> bool {
        loop {
            if self.queue.len() < OUTBOX_MAX_EVENTS && self.bytes() + incoming <= OUTBOX_MAX_BYTES {
                return true;
            }
            match self.queue.iter().position(|e| e.kind == "note.cursor" || e.kind == "job.progress") {
                Some(i) => {
                    self.queue.remove(i);
                }
                None => return false,
            }
        }
    }

    pub fn ack(&mut self, stream: &str, sequence: u64) -> bool {
        let before = self.queue.len();
        self.queue.retain(|e| !(e.stream == stream && e.sequence <= sequence));
        before != self.queue.len()
    }
}

/// Where per-peer runtime state lives.
pub struct State {
    dir: PathBuf,
}

impl State {
    pub fn new(mesh_dir: &Path) -> State {
        State { dir: mesh_dir.join("state") }
    }
    fn path(&self, name: &str, peer: &str) -> PathBuf {
        self.dir.join(format!("{name}-{peer}.json"))
    }
    pub fn outbox(&self, peer: &str) -> Result<Outbox> {
        store::read_json_or(&self.path("outbox", peer))
    }
    pub fn save_outbox(&self, peer: &str, outbox: &Outbox) -> Result<()> {
        store::write_json(&self.path("outbox", peer), outbox)
    }
    pub fn inbox(&self, peer: &str) -> Result<InboxState> {
        store::read_json_or(&self.path("inbox", peer))
    }
    pub fn save_inbox(&self, peer: &str, inbox: &InboxState) -> Result<()> {
        store::write_json(&self.path("inbox", peer), inbox)
    }
    pub fn quota(&self, peer: &str) -> Result<QuotaUse> {
        store::read_json_or(&self.path("quota", peer))
    }
    pub fn save_quota(&self, peer: &str, quota: &QuotaUse) -> Result<()> {
        store::write_json(&self.path("quota", peer), quota)
    }
    pub fn paused_all(&self) -> bool {
        self.dir.join("paused-all").exists()
    }
    pub fn set_paused_all(&self, paused: bool) -> Result<()> {
        if paused {
            store::write_private(&self.dir.join("paused-all"), b"1")
        } else {
            let _ = std::fs::remove_file(self.dir.join("paused-all"));
            Ok(())
        }
    }
    pub fn mailbox_path(&self) -> PathBuf {
        self.dir.join("delivered.jsonl")
    }

    /// Durably append a received event before it is ACKed.
    pub fn deliver(&self, from: &str, env: &Envelope) -> Result<()> {
        store::private_dir(&self.dir)?;
        let mut options = std::fs::OpenOptions::new();
        options.append(true).create(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        let mut file = options.open(self.mailbox_path())?;
        let line = serde_json::to_string(&serde_json::json!({ "from": from, "envelope": env }))?;
        file.write_all(line.as_bytes())?;
        file.write_all(b"\n")?;
        file.sync_data()?;
        Ok(())
    }

    pub fn mailbox_from(&self, since: usize) -> Result<Vec<Value>> {
        let Ok(text) = std::fs::read_to_string(self.mailbox_path()) else { return Ok(vec![]) };
        text.lines().skip(since).map(|l| Ok(serde_json::from_str(l)?)).collect()
    }
}

#[derive(Debug, Serialize)]
pub struct Published {
    pub peer: String,
    pub message_id: String,
}

/// Queue one event for every approved peer whose scope covers it. Sender-side checks
/// mirror the receiver's so a doomed event is refused at once.
pub fn publish(me: &Identity, records: &[PeerRecord], state: &State, kind: &str, scope: EventScope, payload: Value) -> Result<Vec<Published>> {
    if state.paused_all() {
        bail!("paused: all sharing is paused");
    }
    let size = payload_size(&payload);
    let mut out = Vec::new();
    let mut refused = Vec::new();
    for record in records.iter().filter(|r| r.state == PeerState::Approved && in_scope(r, kind, &scope)) {
        let peer = &record.card.peer_id;
        if size as u64 > record.quota().max_message_bytes {
            refused.push(format!("{peer}: message too large"));
            continue;
        }
        let used = state.quota(&format!("sent-{peer}"))?;
        let today = if used.day == utc_day(now_ms()) { used.bytes } else { 0 };
        if today + size as u64 > record.quota().daily_bytes {
            refused.push(format!("{peer}: quota"));
            continue;
        }
        let mut outbox = state.outbox(peer)?;
        if kind == "note.cursor" {
            outbox.queue.retain(|e| e.kind != "note.cursor");
        }
        if !outbox.make_room(size) {
            refused.push(format!("{peer}: queue_full"));
            continue;
        }
        let stream = stream_of(kind).to_string();
        let sequence = outbox.next.get(&stream).copied().unwrap_or(0) + 1;
        outbox.next.insert(stream.clone(), sequence);
        let mut env = Envelope {
            schema_version: SCHEMA_VERSION,
            message_id: new_message_id(),
            sender_peer_id: me.card.peer_id.clone(),
            timestamp: now_ms(),
            stream,
            sequence,
            kind: kind.to_string(),
            scope: scope.clone(),
            payload: payload.clone(),
            sig: String::new(),
        };
        env.sig = me.sign(&env.signing_bytes()?);
        out.push(Published { peer: peer.clone(), message_id: env.message_id.clone() });
        outbox.queue.push(env);
        state.save_outbox(peer, &outbox)?;
        let mut sent = used;
        record_sent(&mut sent, size as u64);
        state.save_quota(&format!("sent-{peer}"), &sent)?;
    }
    if out.is_empty() {
        if refused.is_empty() {
            bail!("no approved peer is allowed this kind and scope");
        }
        bail!("{}", refused.join("; "));
    }
    Ok(out)
}

fn record_sent(quota: &mut QuotaUse, size: u64) {
    let day = utc_day(now_ms());
    if quota.day != day {
        *quota = QuotaUse { day, bytes: 0 };
    }
    quota.bytes += size;
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pairing::{self, Quota, Scope};
    use serde_json::json;

    /// Two identities in temp dirs, paired: returns (sender, receiver's record of the sender).
    fn pair() -> (Identity, PeerRecord, tempfile::TempDir, tempfile::TempDir) {
        std::env::set_var("TURTLENECK_MESH_INSECURE_TEST_KEYSTORE", "1");
        let (da, db) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
        let a = Identity::load_or_create(da.path(), "a").unwrap();
        let b = Identity::load_or_create(db.path(), "b").unwrap();
        let scope = Scope { repos: vec!["r1".into()], notes: vec!["n1".into()], kinds: vec!["note.patch".into()] };
        let offer = pairing::offer(da.path(), &a, scope, Quota { daily_bytes: 100, max_message_bytes: 60 }, None).unwrap();
        let (_, record) = pairing::accept(db.path(), &b, &offer, None).unwrap();
        (a, record, da, db)
    }

    fn env(a: &Identity, sequence: u64, payload: Value) -> Envelope {
        let mut e = Envelope {
            schema_version: SCHEMA_VERSION,
            message_id: new_message_id(),
            sender_peer_id: a.card.peer_id.clone(),
            timestamp: now_ms(),
            stream: "note".into(),
            sequence,
            kind: "note.patch".into(),
            scope: EventScope { repo: "r1".into(), note: Some("n1".into()) },
            payload,
            sig: String::new(),
        };
        e.sig = a.sign(&e.signing_bytes().unwrap());
        e
    }

    fn resign(a: &Identity, mut e: Envelope) -> Envelope {
        e.sig = a.sign(&e.signing_bytes().unwrap());
        e
    }

    #[test]
    fn receiver_checks() {
        let (a, record, _da, _db) = pair();
        let (mut inbox, mut quota) = (InboxState::default(), QuotaUse::default());
        let now = now_ms();
        let first = env(&a, 1, json!({"t": "x"}));
        assert_eq!(check(&record, false, &inbox, &quota, &first, now), Verdict::Accept);
        record_accept(&mut inbox, &mut quota, &first, now);

        // Resent after reconnect, or replayed with an old sequence: not applied again.
        assert_eq!(check(&record, false, &inbox, &quota, &first, now), Verdict::Duplicate);
        // Same message id under a new sequence: replay.
        let mut replay = env(&a, 2, json!({}));
        replay.message_id = first.message_id.clone();
        let replay = resign(&a, replay);
        assert_eq!(check(&record, false, &inbox, &quota, &replay, now), Verdict::Reject("replayed message id".into()));

        let mut tampered = env(&a, 2, json!({"t": "x"}));
        tampered.payload = json!({"t": "y"});
        assert_eq!(check(&record, false, &inbox, &quota, &tampered, now), Verdict::Reject("bad signature".into()));

        let stale = resign(&a, Envelope { timestamp: now - MAX_SKEW_MS - 1, ..env(&a, 2, json!({})) });
        assert!(matches!(check(&record, false, &inbox, &quota, &stale, now), Verdict::Reject(r) if r.contains("skew")));

        let out_of_scope = resign(&a, Envelope { scope: EventScope { repo: "r2".into(), note: Some("n1".into()) }, ..env(&a, 2, json!({})) });
        assert_eq!(check(&record, false, &inbox, &quota, &out_of_scope, now), Verdict::Reject("out of scope".into()));

        let wrong_kind = resign(&a, Envelope { kind: "chat.message".into(), stream: "chat".into(), ..env(&a, 2, json!({})) });
        assert_eq!(check(&record, false, &inbox, &quota, &wrong_kind, now), Verdict::Reject("out of scope".into()));

        let big = env(&a, 2, json!({"t": "x".repeat(80)}));
        assert_eq!(check(&record, false, &inbox, &quota, &big, now), Verdict::Reject("message too large".into()));

        // Daily quota is 100 bytes: fill it, then the next one is refused.
        let mut seq = 2;
        loop {
            let e = env(&a, seq, json!({"t": "x".repeat(30)}));
            match check(&record, false, &inbox, &quota, &e, now) {
                Verdict::Accept => record_accept(&mut inbox, &mut quota, &e, now),
                verdict => {
                    assert_eq!(verdict, Verdict::Reject("quota".into()));
                    break;
                }
            }
            seq += 1;
            assert!(seq < 10, "quota never enforced");
        }

        let next = env(&a, seq, json!({}));
        assert_eq!(check(&record, true, &inbox, &QuotaUse::default(), &next, now), Verdict::Reject("peer not approved".into()));
        let revoked = PeerRecord { state: PeerState::Revoked, ..record.clone() };
        assert_eq!(check(&revoked, false, &inbox, &QuotaUse::default(), &next, now), Verdict::Reject("peer not approved".into()));
    }

    #[test]
    fn pairing_rejects_forgery_and_reuse() {
        std::env::set_var("TURTLENECK_MESH_INSECURE_TEST_KEYSTORE", "1");
        let (da, db, dc) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
        let a = Identity::load_or_create(da.path(), "a").unwrap();
        let b = Identity::load_or_create(db.path(), "b").unwrap();
        let c = Identity::load_or_create(dc.path(), "c").unwrap();
        let scope = Scope { repos: vec!["r1".into()], notes: vec!["n1".into()], kinds: vec!["note.patch".into()] };
        let offer = pairing::offer(da.path(), &a, scope.clone(), Quota::default(), None).unwrap();

        // Widening the scope inside a captured invite breaks its signature.
        let mut forged: pairing::Offer = serde_json::from_slice(
            &base64::Engine::decode(&base64::engine::general_purpose::URL_SAFE_NO_PAD, offer.strip_prefix(pairing::OFFER_PREFIX).unwrap()).unwrap(),
        ).unwrap();
        forged.body.scope.repos.push("everything".into());
        let forged = format!("{}{}", pairing::OFFER_PREFIX, base64::Engine::encode(&base64::engine::general_purpose::URL_SAFE_NO_PAD, serde_json::to_vec(&forged).unwrap()));
        assert!(pairing::accept(db.path(), &b, &forged, None).is_err());

        let (accept_b, record_b) = pairing::accept(db.path(), &b, &offer, None).unwrap();
        let pending = pairing::complete(da.path(), &accept_b).unwrap();
        assert_eq!(pending.state, PeerState::Pending);
        assert_eq!(pending.sas, record_b.sas, "both sides must show the same code");

        // The invite is single use: a second device presenting it is refused.
        let (accept_c, _) = pairing::accept(dc.path(), &c, &offer, None).unwrap();
        assert!(pairing::complete(da.path(), &accept_c).is_err());

        pairing::set_state(da.path(), &b.card.peer_id, PeerState::Revoked).unwrap();
        assert!(pairing::set_state(da.path(), &b.card.peer_id, PeerState::Approved).is_err());
    }
}
