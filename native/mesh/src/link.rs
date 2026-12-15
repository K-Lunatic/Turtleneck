//! The daemon: mutual-TLS links to approved peers, heartbeat, ACK/resend, and the local app channel.
use crate::events::{self, Envelope, EventScope, State, Verdict};
use crate::identity::{self, Identity, TLS_NAME};
use crate::pairing::{self, PeerRecord, PeerState};
use crate::store;
use anyhow::{bail, Context, Result};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD as B64, Engine};
use rustls::pki_types::{CertificateDer, ServerName};
use rustls::RootCertStore;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::io::{AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, BufReader};
use tokio::net::{TcpListener, TcpStream, UnixListener};
use tokio::sync::{broadcast, mpsc};
use tokio_rustls::{TlsAcceptor, TlsConnector};

pub const HEARTBEAT: Duration = Duration::from_secs(5);
pub const DEAD_AFTER: Duration = Duration::from_secs(15);
const MAX_FRAME: usize = 1 << 20;
const MAX_BACKOFF: Duration = Duration::from_secs(60);

#[derive(Debug, Serialize, Deserialize)]
#[serde(tag = "t", rename_all = "lowercase")]
enum Frame {
    Env { env: Box<Envelope> },
    Ack { stream: String, sequence: u64 },
    Nack { stream: String, sequence: u64, message_id: String, reason: String },
    Hb,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LinkInfo {
    pub mode: String,
    pub last_handshake: i64,
}

/// Something the app should hear about without polling.
#[derive(Clone, Debug)]
enum Notice {
    Delivered(usize, Value),
    PeerRejected(Value),
    Link,
}

struct Daemon {
    dir: PathBuf,
    me: Identity,
    state: State,
    listening: bool,
    /// One lock for every read-modify-write of state files.
    lock: Mutex<()>,
    links: Mutex<HashMap<String, LinkInfo>>,
    outbox_changed: broadcast::Sender<String>,
    notices: broadcast::Sender<Notice>,
}

// shortcut: ring has no post-quantum key exchange; move to aws-lc-rs when the bundle can carry it.
#[allow(deprecated)]
fn provider() -> Arc<rustls::crypto::CryptoProvider> {
    Arc::new(rustls::crypto::ring::default_provider())
}

fn cert(b64: &str) -> Result<CertificateDer<'static>> {
    Ok(CertificateDer::from(identity::der(b64)?))
}

async fn read_frame<R: AsyncRead + Unpin>(r: &mut R) -> Result<Frame> {
    let len = r.read_u32().await? as usize;
    if len > MAX_FRAME {
        bail!("frame too large");
    }
    let mut buf = vec![0; len];
    r.read_exact(&mut buf).await?;
    Ok(serde_json::from_slice(&buf)?)
}

async fn write_frame<W: AsyncWrite + Unpin>(w: &mut W, frame: &Frame) -> Result<()> {
    let buf = serde_json::to_vec(frame)?;
    w.write_u32(buf.len() as u32).await?;
    w.write_all(&buf).await?;
    w.flush().await?;
    Ok(())
}

pub fn now_ms() -> i64 {
    events::now_ms()
}

impl Daemon {
    fn records(&self) -> Vec<PeerRecord> {
        pairing::list_records(&self.dir).unwrap_or_default()
    }

    fn approved(&self) -> Vec<PeerRecord> {
        self.records().into_iter().filter(|r| r.state == PeerState::Approved).collect()
    }

    fn audit(&self, peer: &str, kind: &str, size: usize, reason: &str) {
        // Metadata only: never payload text.
        let line = format!("{} peer={peer} kind={kind} size={size} reject={reason}\n", now_ms());
        let path = self.dir.join("state").join("audit.log");
        if let Ok(mut f) = std::fs::OpenOptions::new().append(true).create(true).open(path) {
            let _ = std::io::Write::write_all(&mut f, line.as_bytes());
        }
    }

    fn set_link(&self, peer: &str, info: Option<LinkInfo>) {
        {
            let mut links = self.links.lock().unwrap();
            match info {
                Some(info) => links.insert(peer.to_string(), info),
                None => links.remove(peer),
            };
            let _ = store::write_json(&self.dir.join("state").join("links.json"), &*links);
        }
        let _ = self.notices.send(Notice::Link);
    }

    fn connected(&self, peer: &str) -> bool {
        self.links.lock().unwrap().contains_key(peer)
    }

    fn server_config(&self) -> Result<Arc<rustls::ServerConfig>> {
        let mut roots = RootCertStore::empty();
        for record in self.approved() {
            roots.add(cert(&record.card.ca_der)?)?;
        }
        if roots.is_empty() {
            bail!("no approved peers");
        }
        let verifier = rustls::server::WebPkiClientVerifier::builder_with_provider(Arc::new(roots), provider()).build()?;
        Ok(Arc::new(
            rustls::ServerConfig::builder_with_provider(provider())
                .with_protocol_versions(&[&rustls::version::TLS13])?
                .with_client_cert_verifier(verifier)
                .with_single_cert(vec![cert(&self.me.card.leaf_der)?], self.me.tls_key())?,
        ))
    }

    fn client_config(&self, record: &PeerRecord) -> Result<Arc<rustls::ClientConfig>> {
        let mut roots = RootCertStore::empty();
        roots.add(cert(&record.card.ca_der)?)?;
        Ok(Arc::new(
            rustls::ClientConfig::builder_with_provider(provider())
                .with_protocol_versions(&[&rustls::version::TLS13])?
                .with_root_certificates(roots)
                .with_client_auth_cert(vec![cert(&self.me.card.leaf_der)?], self.me.tls_key())?,
        ))
    }

    /// Inbound frame from an approved, connected peer.
    fn handle_env(&self, peer: &str, env: Envelope) -> Result<Frame> {
        let _guard = self.lock.lock().unwrap();
        let record = pairing::load_record(&self.dir, peer)?;
        let mut inbox = self.state.inbox(peer)?;
        let mut quota = self.state.quota(peer)?;
        let now = now_ms();
        match events::check(&record, self.state.paused_all(), &inbox, &quota, &env, now) {
            Verdict::Accept => {
                self.state.deliver(peer, &env)?;
                events::record_accept(&mut inbox, &mut quota, &env, now);
                self.state.save_inbox(peer, &inbox)?;
                self.state.save_quota(peer, &quota)?;
                // shortcut: re-reads the mailbox to number the event; keep a counter once mailboxes grow large.
                let index = self.state.mailbox_from(0)?.len() - 1;
                let _ = self.notices.send(Notice::Delivered(index, json!({ "from": peer, "envelope": env })));
                Ok(Frame::Ack { stream: env.stream, sequence: env.sequence })
            }
            Verdict::Duplicate => Ok(Frame::Ack { stream: env.stream, sequence: env.sequence }),
            Verdict::Reject(reason) => {
                self.audit(peer, &env.kind, events::payload_size(&env.payload), &reason);
                Ok(Frame::Nack { stream: env.stream, sequence: env.sequence, message_id: env.message_id, reason })
            }
        }
    }

    fn handle_ack(&self, peer: &str, stream: &str, sequence: u64) -> Result<()> {
        let _guard = self.lock.lock().unwrap();
        let mut outbox = self.state.outbox(peer)?;
        if outbox.ack(stream, sequence) {
            self.state.save_outbox(peer, &outbox)?;
        }
        Ok(())
    }

    fn handle_nack(&self, peer: &str, stream: &str, sequence: u64, message_id: &str, reason: &str) -> Result<()> {
        {
            let _guard = self.lock.lock().unwrap();
            let mut outbox = self.state.outbox(peer)?;
            outbox.queue.retain(|e| !(e.stream == stream && e.sequence == sequence));
            self.state.save_outbox(peer, &outbox)?;
        }
        let _ = self.notices.send(Notice::PeerRejected(json!({ "peer": peer, "messageId": message_id, "reason": reason })));
        Ok(())
    }

    fn pending_after(&self, peer: &str, sent: &BTreeMap<String, u64>) -> Result<Vec<Envelope>> {
        let _guard = self.lock.lock().unwrap();
        Ok(self.state.outbox(peer)?.queue.into_iter().filter(|e| e.sequence > sent.get(&e.stream).copied().unwrap_or(0)).collect())
    }

    fn still_allowed(&self, peer: &str) -> bool {
        !self.state.paused_all()
            && pairing::load_record(&self.dir, peer).map(|r| r.state == PeerState::Approved).unwrap_or(false)
    }

    /// One live link. Returns when the peer goes quiet, is paused/revoked, or the socket fails.
    async fn session<S: AsyncRead + AsyncWrite + Unpin + Send + 'static>(self: &Arc<Self>, peer: String, stream: S) -> Result<()> {
        if self.connected(&peer) {
            bail!("already connected");
        }
        self.set_link(&peer, Some(LinkInfo { mode: "direct".into(), last_handshake: now_ms() }));
        let result = self.run_session(&peer, stream).await;
        self.set_link(&peer, None);
        result
    }

    async fn run_session<S: AsyncRead + AsyncWrite + Unpin + Send + 'static>(self: &Arc<Self>, peer: &str, stream: S) -> Result<()> {
        let (mut reader, mut writer) = tokio::io::split(stream);
        let (tx, mut rx) = mpsc::channel::<Frame>(256);
        let write_task = tokio::spawn(async move {
            while let Some(frame) = rx.recv().await {
                if write_frame(&mut writer, &frame).await.is_err() {
                    break;
                }
            }
        });
        // Resend everything not yet ACKed; the receiver drops what it already applied.
        let mut sent: BTreeMap<String, u64> = BTreeMap::new();
        let mut changed = self.outbox_changed.subscribe();
        let flush = |sent: &mut BTreeMap<String, u64>| -> Result<Vec<Frame>> {
            let envs = self.pending_after(peer, sent)?;
            Ok(envs
                .into_iter()
                .map(|env| {
                    sent.insert(env.stream.clone(), env.sequence);
                    Frame::Env { env: Box::new(env) }
                })
                .collect())
        };
        for frame in flush(&mut sent)? {
            tx.send(frame).await?;
        }
        let mut tick = tokio::time::interval(Duration::from_secs(1));
        let mut last_heard = Instant::now();
        let mut last_beat = Instant::now();
        let outcome: Result<()> = loop {
            tokio::select! {
                frame = read_frame(&mut reader) => {
                    let frame = match frame { Ok(f) => f, Err(e) => break Err(e) };
                    last_heard = Instant::now();
                    match frame {
                        Frame::Env { env } => {
                            let reply = self.handle_env(peer, *env)?;
                            tx.send(reply).await?;
                        }
                        Frame::Ack { stream, sequence } => self.handle_ack(peer, &stream, sequence)?,
                        Frame::Nack { stream, sequence, message_id, reason } => self.handle_nack(peer, &stream, sequence, &message_id, &reason)?,
                        Frame::Hb => {}
                    }
                }
                changed_peer = changed.recv() => {
                    if matches!(changed_peer.as_deref(), Ok(p) if p == peer) || changed_peer.is_err() {
                        for frame in flush(&mut sent)? { tx.send(frame).await?; }
                    }
                }
                _ = tick.tick() => {
                    if !self.still_allowed(peer) { break Ok(()); }
                    if last_heard.elapsed() > DEAD_AFTER { break Err(anyhow::anyhow!("peer went quiet")); }
                    if last_beat.elapsed() >= HEARTBEAT {
                        last_beat = Instant::now();
                        tx.send(Frame::Hb).await?;
                    }
                }
            }
        };
        drop(tx);
        write_task.abort();
        outcome
    }

    async fn accept_one(self: Arc<Self>, socket: TcpStream) -> Result<()> {
        let config = self.server_config()?;
        let tls = tokio::time::timeout(Duration::from_secs(5), TlsAcceptor::from(config).accept(socket)).await??;
        let leaf = tls.get_ref().1.peer_certificates().and_then(|c| c.first()).context("client certificate missing")?;
        let leaf = B64.encode(leaf.as_ref());
        let peer = self
            .approved()
            .into_iter()
            .find(|r| r.card.leaf_der == leaf)
            .context("certificate does not belong to an approved peer")?
            .card
            .peer_id;
        self.session(peer, tls).await
    }

    async fn dial(self: Arc<Self>, record: PeerRecord) -> Result<()> {
        let addr: SocketAddr = record.addr.as_deref().context("no address")?.parse()?;
        let socket = tokio::time::timeout(Duration::from_secs(3), TcpStream::connect(addr)).await??;
        let tls = TlsConnector::from(self.client_config(&record)?).connect(ServerName::try_from(TLS_NAME)?, socket).await?;
        let leaf = tls.get_ref().1.peer_certificates().and_then(|c| c.first()).context("server certificate missing")?;
        if B64.encode(leaf.as_ref()) != record.card.leaf_der {
            bail!("server certificate is not the pinned one");
        }
        self.session(record.card.peer_id.clone(), tls).await
    }

    /// The lower peer id dials when both listen; a side that cannot listen always dials.
    fn should_dial(&self, record: &PeerRecord) -> bool {
        record.addr.is_some() && (!self.listening || self.me.card.peer_id < record.card.peer_id)
    }

    async fn dial_loop(self: Arc<Self>) {
        let mut backoff: HashMap<String, (Instant, Duration)> = HashMap::new();
        let mut tick = tokio::time::interval(Duration::from_millis(250));
        loop {
            tick.tick().await;
            if self.state.paused_all() {
                continue;
            }
            for record in self.approved() {
                let peer = record.card.peer_id.clone();
                if !self.should_dial(&record) || self.connected(&peer) {
                    continue;
                }
                if backoff.get(&peer).is_some_and(|(at, _)| Instant::now() < *at) {
                    continue;
                }
                let delay = backoff.get(&peer).map(|(_, d)| (*d * 2).min(MAX_BACKOFF)).unwrap_or(Duration::from_secs(1));
                backoff.insert(peer.clone(), (Instant::now() + delay, delay));
                let daemon = self.clone();
                tokio::spawn(async move {
                    if let Err(error) = daemon.dial(record).await {
                        eprintln!("mesh: link to {peer} ended: {error:#}");
                    }
                });
            }
            // A live link resets that peer's backoff.
            backoff.retain(|peer, _| !self.connected(peer));
        }
    }

    pub fn status(&self) -> Value {
        status_of(&self.dir, &self.state, &self.links.lock().unwrap())
    }

    fn publish(&self, request: &Value) -> Result<Value> {
        let kind = request["kind"].as_str().context("kind required")?;
        let scope: EventScope = serde_json::from_value(request["scope"].clone()).context("scope {repo, note?} required")?;
        let payload = request.get("payload").cloned().unwrap_or(Value::Null);
        let published = {
            let _guard = self.lock.lock().unwrap();
            events::publish(&self.me, &self.records(), &self.state, kind, scope, payload)?
        };
        for p in &published {
            let _ = self.outbox_changed.send(p.peer.clone());
        }
        Ok(json!({ "op": "accepted", "published": published }))
    }

    async fn app_client(self: Arc<Self>, socket: tokio::net::UnixStream, token: String) -> Result<()> {
        let (read, mut write) = socket.into_split();
        let mut lines = BufReader::new(read).lines();
        let hello: Value = serde_json::from_str(&lines.next_line().await?.context("no hello")?)?;
        if hello["op"] != "hello" || hello["token"].as_str() != Some(token.as_str()) {
            bail!("app channel: bad token");
        }
        // Subscribe before replaying so nothing slips between the two.
        let mut notices = self.notices.subscribe();
        let since = hello["since"].as_u64().unwrap_or(0) as usize;
        let send = |v: Value| format!("{v}\n");
        write.write_all(send(json!({ "op": "ready", "peerId": self.me.card.peer_id })).as_bytes()).await?;
        let backlog = self.state.mailbox_from(since)?;
        let mut next_index = since + backlog.len();
        for (i, item) in backlog.into_iter().enumerate() {
            write.write_all(send(json!({ "op": "deliver", "index": since + i, "event": item })).as_bytes()).await?;
        }
        loop {
            tokio::select! {
                line = lines.next_line() => {
                    let Some(line) = line? else { return Ok(()) };
                    let request: Value = match serde_json::from_str(&line) { Ok(v) => v, Err(_) => continue };
                    let reply = match request["op"].as_str() {
                        Some("publish") => self.publish(&request).unwrap_or_else(|e| json!({ "op": "rejected", "reason": format!("{e:#}") })),
                        Some("status") => self.status(),
                        Some("pause-all") => {
                            let paused = request["paused"].as_bool().unwrap_or(true);
                            match self.state.set_paused_all(paused) {
                                Ok(()) => self.status(),
                                Err(e) => json!({ "op": "error", "reason": format!("{e:#}") }),
                            }
                        }
                        _ => json!({ "op": "error", "reason": "unknown op" }),
                    };
                    write.write_all(send(reply).as_bytes()).await?;
                }
                notice = notices.recv() => {
                    let out = match notice {
                        Ok(Notice::Delivered(index, event)) if index >= next_index => {
                            next_index = index + 1;
                            json!({ "op": "deliver", "index": index, "event": event })
                        }
                        Ok(Notice::Delivered(..)) => continue,
                        Ok(Notice::PeerRejected(v)) => json!({ "op": "peer-rejected", "detail": v }),
                        Ok(Notice::Link) => self.status(),
                        // Fell behind: tell the app to reconnect with its cursor.
                        Err(_) => json!({ "op": "resync" }),
                    };
                    write.write_all(send(out).as_bytes()).await?;
                }
            }
        }
    }
}

/// Status for CLI and app: pairing state plus what the daemon last reported.
pub fn status_of(dir: &Path, state: &State, links: &HashMap<String, LinkInfo>) -> Value {
    let now = now_ms();
    let peers: Vec<Value> = pairing::list_records(dir)
        .unwrap_or_default()
        .into_iter()
        .map(|r| {
            let peer = &r.card.peer_id;
            let quota = state.quota(peer).unwrap_or_default();
            let used = if quota.day == now.div_euclid(86_400_000) { quota.bytes } else { 0 };
            let queued = state.outbox(peer).map(|o| o.queue.len()).unwrap_or(0);
            let link = links.get(peer);
            let (mode, resume_at) = match r.state {
                PeerState::Revoked => ("revoked", None),
                PeerState::Pending => ("pending", None),
                PeerState::Paused => ("paused", None),
                _ if state.paused_all() => ("paused", None),
                _ if used >= r.quota().daily_bytes => ("paused_quota", Some(events::quota_resets_at(now))),
                _ if link.is_some() => ("direct", None),
                _ if queued > 0 => ("queued", None),
                _ => ("offline", None),
            };
            json!({
                "peerId": peer, "alias": r.card.alias, "state": r.state, "mode": mode,
                "lastHandshake": link.map(|l| l.last_handshake), "queued": queued,
                "receivedToday": used, "dailyBytes": r.quota().daily_bytes, "resumeAt": resume_at,
                "scope": r.scope(), "sas": r.sas,
            })
        })
        .collect();
    json!({ "op": "status", "pausedAll": state.paused_all(), "peers": peers })
}

pub fn socket_path(dir: &Path) -> PathBuf {
    dir.join("mesh.sock")
}

pub async fn serve(dir: PathBuf, listen: Option<SocketAddr>) -> Result<()> {
    let me = Identity::load(&dir)?;
    store::private_dir(&dir.join("state"))?;
    let token = hex::encode({
        let mut b = [0u8; 32];
        ring::rand::SecureRandom::fill(&ring::rand::SystemRandom::new(), &mut b).expect("system random");
        b
    });
    store::write_private(&dir.join("app-token"), token.as_bytes())?;
    let sock = socket_path(&dir);
    let _ = std::fs::remove_file(&sock);
    let app = UnixListener::bind(&sock)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&sock, std::fs::Permissions::from_mode(0o600))?;
    }
    let daemon = Arc::new(Daemon {
        dir: dir.clone(),
        me,
        state: State::new(&dir),
        listening: listen.is_some(),
        lock: Mutex::new(()),
        links: Mutex::new(HashMap::new()),
        outbox_changed: broadcast::channel(1024).0,
        notices: broadcast::channel(1024).0,
    });
    let _ = store::write_json(&dir.join("state").join("links.json"), &HashMap::<String, LinkInfo>::new());
    tokio::spawn(daemon.clone().dial_loop());
    if let Some(addr) = listen {
        let listener = TcpListener::bind(addr).await?;
        let d = daemon.clone();
        tokio::spawn(async move {
            loop {
                let Ok((socket, _)) = listener.accept().await else { continue };
                let d = d.clone();
                tokio::spawn(async move {
                    if let Err(error) = d.accept_one(socket).await {
                        eprintln!("mesh: inbound link ended: {error:#}");
                    }
                });
            }
        });
    }
    println!("{}", json!({ "op": "serving", "peerId": daemon.me.card.peer_id, "socket": sock, "listen": listen }));
    loop {
        let (socket, _) = app.accept().await?;
        let d = daemon.clone();
        let token = token.clone();
        tokio::spawn(async move {
            if let Err(error) = d.app_client(socket, token).await {
                eprintln!("mesh: app channel closed: {error:#}");
            }
        });
    }
}
