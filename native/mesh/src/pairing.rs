//! Invites, acceptance and the peer records both sides sign.
use crate::identity::{self, Identity, PeerCard};
use crate::store;
use anyhow::{bail, Context, Result};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD as B64, Engine};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::path::{Path, PathBuf};

pub const OFFER_PREFIX: &str = "tnmesh-offer1.";
pub const ACCEPT_PREFIX: &str = "tnmesh-accept1.";
pub const OFFER_TTL_SECS: u64 = 10 * 60;

/// Event kinds a peer may ever be granted. asset.offer waits for the asset slice.
pub const KINDS: [&str; 5] = ["note.patch", "note.cursor", "transcript.append", "job.progress", "chat.message"];

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Scope {
    pub repos: Vec<String>,
    #[serde(default)]
    pub notes: Vec<String>,
    pub kinds: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Quota {
    pub daily_bytes: u64,
    pub max_message_bytes: u64,
}

impl Default for Quota {
    /// Product defaults from the RFC; tests pass smaller values in the offer.
    fn default() -> Self {
        Quota { daily_bytes: 2 << 30, max_message_bytes: 256 << 10 }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct OfferBody {
    pub v: u32,
    pub nonce: String,
    pub expires_at: u64,
    pub issuer: PeerCard,
    pub addr: Option<String>,
    pub scope: Scope,
    pub quota: Quota,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Offer {
    pub body: OfferBody,
    pub sig: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AcceptBody {
    pub v: u32,
    pub offer_hash: String,
    pub acceptor: PeerCard,
    pub addr: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Accept {
    pub body: AcceptBody,
    pub sig: String,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum PeerState {
    Pending,
    Approved,
    Paused,
    Revoked,
}

/// What I know about one peer. `offer` and `accept` together are the record both sides signed.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PeerRecord {
    pub card: PeerCard,
    pub addr: Option<String>,
    pub state: PeerState,
    pub offer: Offer,
    pub accept: Accept,
    pub sas: String,
    pub created_at: u64,
}

impl PeerRecord {
    pub fn scope(&self) -> &Scope {
        &self.offer.body.scope
    }
    pub fn quota(&self) -> &Quota {
        &self.offer.body.quota
    }
}

pub fn now() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs()
}

/// serde_json objects are key-sorted, so this is a stable signing form.
pub fn canonical<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    Ok(serde_json::to_vec(&serde_json::to_value(value)?)?)
}

fn sha256_hex(data: &[u8]) -> String {
    hex::encode(ring::digest::digest(&ring::digest::SHA256, data))
}

fn random_hex(bytes: usize) -> String {
    let mut buf = vec![0u8; bytes];
    ring::rand::SecureRandom::fill(&ring::rand::SystemRandom::new(), &mut buf).expect("system random");
    hex::encode(buf)
}

pub fn new_message_id() -> String {
    format!("{:012x}-{}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis(), random_hex(8))
}

/// Short authentication string both people compare before the issuer approves.
pub fn sas(offer: &OfferBody, acceptor: &PeerCard) -> String {
    let input = format!("{}|{}|{}", offer.nonce, offer.issuer.public_key, acceptor.public_key);
    let digest = ring::digest::digest(&ring::digest::SHA256, input.as_bytes());
    let n = u32::from_be_bytes(digest.as_ref()[..4].try_into().unwrap()) % 1_000_000;
    format!("{n:06}")
}

pub fn validate_scope(scope: &Scope) -> Result<()> {
    // Sharing is granted per note, never a whole repository.
    if scope.repos.is_empty() || scope.notes.is_empty() {
        bail!("scope must name the repository and at least one note");
    }
    if scope.kinds.is_empty() || scope.kinds.iter().any(|k| !KINDS.contains(&k.as_str())) {
        bail!("scope kinds must be a non-empty subset of {KINDS:?}");
    }
    Ok(())
}

fn encode<T: Serialize>(prefix: &str, value: &T) -> Result<String> {
    Ok(format!("{prefix}{}", B64.encode(serde_json::to_vec(value)?)))
}

fn decode<T: for<'a> Deserialize<'a>>(prefix: &str, token: &str) -> Result<T> {
    let raw = token.trim().strip_prefix(prefix).with_context(|| format!("not a {prefix} token"))?;
    Ok(serde_json::from_slice(&B64.decode(raw).context("token is not base64")?)?)
}

fn peers_dir(dir: &Path) -> PathBuf {
    dir.join("peers")
}

fn record_path(dir: &Path, peer_id: &str) -> Result<PathBuf> {
    if peer_id.len() != 32 || !peer_id.bytes().all(|b| b.is_ascii_hexdigit()) {
        bail!("invalid peer id");
    }
    Ok(peers_dir(dir).join(format!("{peer_id}.json")))
}

pub fn load_record(dir: &Path, peer_id: &str) -> Result<PeerRecord> {
    store::read_json(&record_path(dir, peer_id)?)
}

pub fn save_record(dir: &Path, record: &PeerRecord) -> Result<()> {
    store::write_json(&record_path(dir, &record.card.peer_id)?, record)
}

pub fn list_records(dir: &Path) -> Result<Vec<PeerRecord>> {
    let mut out = Vec::new();
    let Ok(entries) = std::fs::read_dir(peers_dir(dir)) else { return Ok(out) };
    for entry in entries {
        let path = entry?.path();
        if path.extension().is_some_and(|e| e == "json") {
            out.push(store::read_json(&path)?);
        }
    }
    out.sort_by(|a: &PeerRecord, b| a.card.peer_id.cmp(&b.card.peer_id));
    Ok(out)
}

/// Issuer: create a one-time invite. The nonce is remembered so it can be used once.
pub fn offer(dir: &Path, me: &Identity, scope: Scope, quota: Quota, addr: Option<String>) -> Result<String> {
    validate_scope(&scope)?;
    let body = OfferBody { v: 1, nonce: random_hex(16), expires_at: now() + OFFER_TTL_SECS, issuer: me.card.clone(), addr, scope, quota };
    let offer = Offer { sig: me.sign(&canonical(&body)?), body };
    store::write_json(&dir.join("offers").join(format!("{}.json", offer.body.nonce)), &offer)?;
    encode(OFFER_PREFIX, &offer)
}

fn check_offer(offer: &Offer) -> Result<()> {
    let body = &offer.body;
    if body.v != 1 {
        bail!("unsupported offer version");
    }
    identity::check_card(&body.issuer)?;
    identity::verify(&body.issuer.public_key, &canonical(body)?, &offer.sig).context("offer signature")?;
    if body.expires_at < now() {
        bail!("offer expired");
    }
    validate_scope(&body.scope)
}

/// Acceptor: verify the invite, sign it back. The acceptor approves the issuer by accepting.
pub fn accept(dir: &Path, me: &Identity, token: &str, addr: Option<String>) -> Result<(String, PeerRecord)> {
    let offer: Offer = decode(OFFER_PREFIX, token)?;
    check_offer(&offer)?;
    if offer.body.issuer.peer_id == me.card.peer_id {
        bail!("cannot pair a device with itself");
    }
    if let Ok(existing) = load_record(dir, &offer.body.issuer.peer_id) {
        if existing.state == PeerState::Revoked {
            bail!("this device key was revoked; the issuer must pair with a new key");
        }
    }
    let body = AcceptBody { v: 1, offer_hash: sha256_hex(&canonical(&offer.body)?), acceptor: me.card.clone(), addr };
    let accept = Accept { sig: me.sign(&canonical(&body)?), body };
    let record = PeerRecord {
        card: offer.body.issuer.clone(),
        addr: offer.body.addr.clone(),
        state: PeerState::Approved,
        sas: sas(&offer.body, &me.card),
        offer,
        accept: accept.clone(),
        created_at: now(),
    };
    save_record(dir, &record)?;
    Ok((encode(ACCEPT_PREFIX, &accept)?, record))
}

/// Issuer: register the acceptor as pending. Approval is a separate, deliberate step after SAS comparison.
pub fn complete(dir: &Path, token: &str) -> Result<PeerRecord> {
    let accept: Accept = decode(ACCEPT_PREFIX, token)?;
    let body = &accept.body;
    if body.v != 1 {
        bail!("unsupported accept version");
    }
    identity::check_card(&body.acceptor)?;
    identity::verify(&body.acceptor.public_key, &canonical(body)?, &accept.sig).context("accept signature")?;
    let offers = dir.join("offers");
    let mut matched = None;
    for entry in std::fs::read_dir(&offers).context("no outstanding offers")? {
        let path = entry?.path();
        if path.extension().is_some_and(|e| e == "json") {
            let offer: Offer = store::read_json(&path)?;
            if sha256_hex(&canonical(&offer.body)?) == body.offer_hash {
                matched = Some((path, offer));
            }
        }
    }
    let (path, offer) = matched.context("accept does not match any outstanding offer (already used or never issued here)")?;
    if offer.body.expires_at < now() {
        std::fs::remove_file(&path)?;
        bail!("offer expired");
    }
    if let Ok(existing) = load_record(dir, &body.acceptor.peer_id) {
        if existing.state == PeerState::Revoked {
            bail!("this device key was revoked; pair it with a new key");
        }
    }
    // One use: the nonce file goes away once a device has claimed it.
    std::fs::remove_file(&path)?;
    let record = PeerRecord {
        card: body.acceptor.clone(),
        addr: body.addr.clone(),
        state: PeerState::Pending,
        sas: sas(&offer.body, &body.acceptor),
        offer,
        accept,
        created_at: now(),
    };
    save_record(dir, &record)?;
    Ok(record)
}

pub fn set_state(dir: &Path, peer_id: &str, state: PeerState) -> Result<PeerRecord> {
    let mut record = load_record(dir, peer_id)?;
    match (record.state, state) {
        (PeerState::Revoked, _) => bail!("peer is revoked; pair again with a new key"),
        (PeerState::Pending, PeerState::Paused) => bail!("approve the peer before pausing it"),
        _ => {}
    }
    record.state = state;
    save_record(dir, &record)?;
    if state == PeerState::Revoked {
        let _ = std::fs::remove_file(dir.join("state").join(format!("outbox-{peer_id}.json")));
    }
    Ok(record)
}

pub fn parse_scope(json: &str) -> Result<Scope> {
    let value: Value = serde_json::from_str(json).context("scope must be JSON")?;
    Ok(serde_json::from_value(value)?)
}
