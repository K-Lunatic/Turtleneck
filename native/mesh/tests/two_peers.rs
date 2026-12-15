//! Two real daemons on loopback: pairing, heartbeat link, note.patch round trip,
//! quota, restart with resend, and revocation (RFC §9 items 1, 4, 5, 6).
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

const BIN: &str = env!("CARGO_BIN_EXE_turtleneck-mesh");

fn cli(dir: &Path, args: &[&str]) -> Value {
    let out = Command::new(BIN)
        .args(args)
        .env("TURTLENECK_MESH_DIR", dir)
        .env("TURTLENECK_MESH_INSECURE_TEST_KEYSTORE", "1")
        .output()
        .unwrap();
    let value: Value = serde_json::from_slice(&out.stdout).unwrap_or_else(|_| panic!("{:?}", out));
    value
}

fn ok(dir: &Path, args: &[&str]) -> Value {
    let v = cli(dir, args);
    assert_eq!(v["ok"], true, "{args:?} -> {v}");
    v
}

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port()
}

struct Daemon(Child);
impl Drop for Daemon {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn serve(dir: &Path, port: u16) -> Daemon {
    let _ = std::fs::remove_file(dir.join("mesh.sock"));
    let child = Command::new(BIN)
        .args(["serve", "--listen", &format!("127.0.0.1:{port}")])
        .env("TURTLENECK_MESH_DIR", dir)
        .env("TURTLENECK_MESH_INSECURE_TEST_KEYSTORE", "1")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let deadline = Instant::now() + Duration::from_secs(5);
    while !dir.join("mesh.sock").exists() {
        assert!(Instant::now() < deadline, "daemon did not start");
        std::thread::sleep(Duration::from_millis(20));
    }
    Daemon(child)
}

struct App {
    write: UnixStream,
    read: BufReader<UnixStream>,
}

impl App {
    fn connect(dir: &Path, since: usize) -> App {
        let token = std::fs::read_to_string(dir.join("app-token")).unwrap();
        let write = UnixStream::connect(dir.join("mesh.sock")).unwrap();
        write.set_read_timeout(Some(Duration::from_millis(100))).unwrap();
        let mut app = App { read: BufReader::new(write.try_clone().unwrap()), write };
        app.send(json!({ "op": "hello", "token": token, "since": since }));
        app.wait(|v| v["op"] == "ready", Duration::from_secs(2)).expect("ready");
        app
    }

    fn send(&mut self, v: Value) {
        writeln!(self.write, "{v}").unwrap();
    }

    /// Read lines until one matches, or give up at the deadline.
    fn wait(&mut self, pred: impl Fn(&Value) -> bool, within: Duration) -> Option<Value> {
        let deadline = Instant::now() + within;
        while Instant::now() < deadline {
            let mut line = String::new();
            match self.read.read_line(&mut line) {
                Ok(0) => return None,
                Ok(_) => {
                    let v: Value = serde_json::from_str(&line).unwrap();
                    if pred(&v) {
                        return Some(v);
                    }
                }
                Err(_) => {} // read timeout, keep polling
            }
        }
        None
    }

    fn request(&mut self, v: Value, reply_op: &[&str]) -> Value {
        self.send(v);
        self.wait(|r| reply_op.iter().any(|op| r["op"] == *op), Duration::from_secs(2)).expect("reply")
    }

    fn status_of(&mut self, peer: &str) -> Value {
        let s = self.request(json!({ "op": "status" }), &["status"]);
        s["peers"].as_array().unwrap().iter().find(|p| p["peerId"] == peer).cloned().unwrap()
    }
}

fn wait_mode(app: &mut App, peer: &str, mode: &str, within: Duration) {
    let deadline = Instant::now() + within;
    loop {
        let status = app.status_of(peer);
        if status["mode"] == mode {
            return;
        }
        assert!(Instant::now() < deadline, "expected {mode}, got {status}");
        std::thread::sleep(Duration::from_millis(100));
    }
}

fn patch(text: &str) -> Value {
    json!({ "op": "publish", "kind": "note.patch", "scope": { "repo": "r1", "note": "n1" },
            "payload": { "block": "b1", "baseRevision": 0, "text": text } })
}

#[test]
fn two_daemons_pair_and_exchange_events() {
    let (ta, tb) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
    let (a, b): (PathBuf, PathBuf) = (ta.path().join("m"), tb.path().join("m"));
    let (pa, pb) = (free_port(), free_port());

    let id_a = ok(&a, &["identity", "--alias", "A"])["peerId"].as_str().unwrap().to_string();
    let id_b = ok(&b, &["identity", "--alias", "B"])["peerId"].as_str().unwrap().to_string();

    let scope = r#"{"repos":["r1"],"notes":["n1"],"kinds":["note.patch","chat.message"]}"#;
    let offer = ok(&a, &["pair-offer", scope, "--addr", &format!("127.0.0.1:{pa}"), "--daily-bytes", "4000", "--max-message-bytes", "1500"]);
    let accepted = ok(&b, &["pair-accept", offer["offer"].as_str().unwrap(), "--addr", &format!("127.0.0.1:{pb}")]);
    let pending = ok(&a, &["pair-complete", accepted["accept"].as_str().unwrap()]);
    assert_eq!(pending["state"], "pending");
    assert_eq!(pending["sas"], accepted["sas"]);

    // Pending peers cannot link.
    let _da = serve(&a, pa);
    let db = serve(&b, pb);
    let mut app_a = App::connect(&a, 0);
    std::thread::sleep(Duration::from_millis(1500));
    assert_eq!(app_a.status_of(&id_b)["mode"], "pending");

    ok(&a, &["peer-approve", &id_b]);
    wait_mode(&mut app_a, &id_b, "direct", Duration::from_secs(5));
    let mut app_b = App::connect(&b, 0);
    assert!(app_b.status_of(&id_a)["lastHandshake"].is_i64());

    // 1. note.patch arrives within a second, both directions.
    let started = Instant::now();
    let reply = app_a.request(patch("hello"), &["accepted", "rejected"]);
    assert_eq!(reply["op"], "accepted", "{reply}");
    let got = app_b.wait(|v| v["op"] == "deliver", Duration::from_secs(1)).expect("delivered within 1s");
    assert!(started.elapsed() < Duration::from_secs(1));
    assert_eq!(got["event"]["envelope"]["payload"]["text"], "hello");
    assert_eq!(got["event"]["from"], id_a);
    app_b.request(json!({ "op": "publish", "kind": "chat.message", "scope": { "repo": "r1", "note": "n1" }, "payload": { "text": "hi" } }), &["accepted"]);
    assert!(app_a.wait(|v| v["op"] == "deliver" && v["event"]["envelope"]["kind"] == "chat.message", Duration::from_secs(1)).is_some());

    // Out of scope never leaves the sender.
    let reply = app_a.request(json!({ "op": "publish", "kind": "note.patch", "scope": { "repo": "r1", "note": "other-note" }, "payload": {} }), &["accepted", "rejected"]);
    assert_eq!(reply["op"], "rejected");

    // 6. B goes down; A keeps publishing into the queue; on restart only unACKed events arrive, once.
    drop(app_b);
    drop(db);
    wait_mode(&mut app_a, &id_b, "offline", Duration::from_secs(3));
    app_a.request(patch("while you were away"), &["accepted"]);
    assert_eq!(app_a.status_of(&id_b)["mode"], "queued");
    let _db = serve(&b, pb);
    let mut app_b = App::connect(&b, 1); // B's app already applied mailbox line 0
    let got = app_b.wait(|v| v["op"] == "deliver", Duration::from_secs(10)).expect("resent after reconnect");
    assert_eq!(got["index"], 1);
    assert_eq!(got["event"]["envelope"]["payload"]["text"], "while you were away");
    assert!(app_b.wait(|v| v["op"] == "deliver", Duration::from_millis(1500)).is_none(), "nothing applied twice");
    wait_mode(&mut app_a, &id_b, "direct", Duration::from_secs(3));
    assert_eq!(app_a.status_of(&id_b)["queued"], 0, "ACK cleared the queue");

    // 5. Quota: A refuses before sending once B's daily allowance (4000 bytes) would be exceeded.
    let filler = "x".repeat(1200);
    let mut refused = None;
    for _ in 0..5 {
        let reply = app_a.request(patch(&filler), &["accepted", "rejected"]);
        if reply["op"] == "rejected" {
            refused = Some(reply);
            break;
        }
    }
    let refused = refused.expect("quota enforced");
    assert!(refused["reason"].as_str().unwrap().contains("quota"), "{refused}");
    // The daemon is still responsive.
    assert_eq!(app_a.request(json!({ "op": "status" }), &["status"])["op"], "status");
    let too_big = app_a.request(patch(&"y".repeat(2000)), &["accepted", "rejected"]);
    assert_eq!(too_big["op"], "rejected");

    // 4. Revoked peer: link drops, and nothing it sends is applied.
    ok(&a, &["peer-revoke", &id_b]);
    wait_mode(&mut app_a, &id_b, "revoked", Duration::from_secs(3));
    let before = std::fs::read_to_string(a.join("state/delivered.jsonl")).unwrap().lines().count();
    app_b.request(json!({ "op": "publish", "kind": "chat.message", "scope": { "repo": "r1", "note": "n1" }, "payload": { "text": "let me in" } }), &["accepted", "rejected"]);
    std::thread::sleep(Duration::from_secs(3));
    let after = std::fs::read_to_string(a.join("state/delivered.jsonl")).unwrap().lines().count();
    assert_eq!(before, after, "revoked peer's event was applied");
    assert!(cli(&a, &["peer-resume", &id_b])["ok"] == false, "revocation is final");

    // Nothing secret on disk outside the (test-only) key file: no private key in identity or records.
    let identity = std::fs::read_to_string(a.join("identity.json")).unwrap();
    assert!(!identity.contains("PRIVATE"));
}
