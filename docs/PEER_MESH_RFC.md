# RFC: 터틀넥 Peer Mesh + Vault

상태: 초안 (0단계, 구현 전)
기준일: 2026-12-14 Asia/Seoul
기준 코드: `origin/turtleneck` 7156ecb (플러그인 0.6.8)
원 명세: `peer-notes/docs/CLAUDE_TASK_PEER_MESH_VAULT.md` — 이 RFC는 그 명세의 "Lapal에 넣는다" 부분을 **터틀넥 본체 + Lapal 얇은 어댑터**로 재배치한다.

이 문서가 승인되기 전에는 Mesh·Vault 기능 구현을 확장하지 않는다 (`docs/CORE_CONTRACT.md` 원칙: 계약 먼저, 코드 나중).

---

## 1. 목표와 비목표

**목표**

- 사용자가 명시적으로 묶은 피어끼리 **작고 제한된 실시간 이벤트**(노트 패치, 진행률, 짧은 채팅)를 주고받는 앱 레벨 Mesh.
- 직접 연결 우선, 불가능할 때만 **평문을 볼 수 없는** 릴레이 fallback.
- 터틀넥 웹 입력 화면(`forms.collect_browser`의 localhost 일회용 폼)을 대체하는 **로컬 Vault**: 한 번 넣은 비밀은 다시 묻지 않고, 잠금·검증·키 교체·복구가 가능.

**비목표 (만들지 않는다)**

- 시스템 전체 VPN / macOS Network Extension / 임의 LAN 라우팅.
- 토렌트식 공개 배포, 임의 파일 공유.
- 전체 SQLite·녹음 원본·전체 시험 DB 동기화.
- 새 암호 알고리즘. 검증된 구현(rustls, Ed25519, AES-256-GCM, Argon2id)만 사용.
- 터틀넥 웹 화면 복제.

---

## 2. 현재 코드 조사 결과

### 2.1 터틀넥 (origin/turtleneck 0.6.8)

| 영역 | 위치 | 현재 동작 |
| --- | --- | --- |
| 계층 계약 | `docs/CORE_CONTRACT.md` | scripts/providers/storage/features 분리. `storage/`는 비밀값 저장 금지 |
| TLS 자격증명 | `providers/credentials.py` | 사이트+별칭 프로필. macOS는 Security.framework(ctypes)로 Keychain 직접 읽기/쓰기, fallback `security` CLI는 **stdin으로** 비밀 전달. Windows는 DPAPI. 서비스명 `university-agent/tls[/site]`, `.../tls-session[/site]` |
| Canvas·Moodle API 토큰 | `providers/canvas_credentials.py`, `moodle_api_credentials.py` | 별도 서비스명으로 OS 보호 저장소 |
| 에타 세션 | `integrations/everytime/scripts/session_store.py` | 쿠키 JSON을 Keychain/DPAPI에 보관 |
| 비밀 입력 UI ("터틀넥 웹") | `providers/forms.py` `collect_secure` | TTY가 있으면 `getpass`, 없으면 `127.0.0.1:0`에 **일회용 토큰 폼**을 띄우고 브라우저를 연다. AI/Lapal 아래에서는 항상 후자 → 사용자가 말한 "웹 띄우는" 불편의 원인 |
| 출력 차단기 | `features/secret_boundary.py` `redact_output` | 비밀 키 이름·인증 형태 문자열을 `[REDACTED]`로 치환 |
| 사설 파일 | `storage/private_files.py` | 폴더 700 / 파일 600, 심볼릭 링크 거부, 원자적 저장 |
| 로컬 웹 | `features/exam_web.py`, 보조 앱 대시보드 | `127.0.0.1` + 실행별 토큰 + Host/Origin 검사 |
| 원격 게이트웨이 | `server/app.py`, `server/local.py` | Custom GPT용 OAuth 게이트웨이를 cloudflared 터널로 노출. 토큰은 메모리 |
| 훅 | `hooks/turtleneck-guard.js` | AI 호스트의 Bash 호출에 런타임 계약 강제 |
| 네이티브 | `experiments/rust-core`, `providers/native_backend.py` | Rust는 **선택적 최적화**. 없으면 Python 경로 유지 |
| 의존성 | `packaging/desktop-requirements.txt` | 스크립트 모드는 표준 라이브러리 중심, 데스크톱 번들은 PyInstaller |

**기존 피어·메시·Vault 코드: 없음.**

제약: Python 표준 라이브러리에는 Ed25519, AES-GCM, X.509 생성이 없다. 스크립트 모드에 `cryptography` 의존성을 강제하면 "설치 없이 실행" 계약이 깨진다.

### 2.2 Lapal (peer-notes, study-tools 브랜치)

| 영역 | 위치 | 현재 동작 |
| --- | --- | --- |
| LAN 피어 | `core/src/lib.rs` | rcgen 자체 CA, rustls TLS 1.3 상호 인증, mDNS `_lapal._tcp.local.`, `offer/pair/peers/serve/send`. 피어 레코드 `peers/<fingerprint>.json`. 파일 단위 전송 |
| 세션 저장소 | `macos/Sources/Lapal/SessionVault.swift` | Keychain broker(`com.lapal.mac.session-vault`, ThisDeviceOnly) + AES-GCM 파일. 대화 재개 메타데이터 전용, provider 비밀 미보관 |
| 터틀넥 연동 | `core/src/mcp/turtleneck.rs` | 번들된 터틀넥 Python 스크립트를 subprocess로 실행. **`~/.university-agent/study-sessions.db`를 직접 열어 쓰기도 함**(시험 일시정지·삭제·복원) |

Lapal과 터틀넥 모두 MIT, 동일 소유자 → Lapal의 rustls/mDNS 코드를 터틀넥으로 옮기는 데 라이선스 장애 없음 (터틀넥 외부 기여자 코드는 건드리지 않음).

### 2.3 로컬 체크아웃 주의

`~/Documents/Codex/turtleneck-source`는 `origin/turtleneck`과 초기 커밋 이후 분기(94 ahead / 489 behind, 0.5.5)했고 iCloud 오프로드로 git 객체 읽기가 실패한다. 이 RFC와 이후 작업은 `~/Code/Turtleneck` (origin 기준 클론)에서 한다. 구 체크아웃의 미커밋 `autonomous_sync` 작업은 손대지 않았다.

---

## 3. 소유권 경계: 터틀넥 ↔ Lapal

원칙: **프로토콜·키·정책·Vault는 터틀넥, 노트 데이터와 화면은 Lapal.**

| 책임 | 소유 | 비고 |
| --- | --- | --- |
| 기기 identity, 개인키 | 터틀넥 | OS 보호 저장소. Lapal은 공개 fingerprint만 받음 |
| Pairing offer/accept, PeerRecord, 상태 전이 | 터틀넥 | |
| Scope·quota 정책과 수신측 검증 | 터틀넥 | 서명된 pairing record 안 |
| 전송(직접·릴레이), heartbeat, ACK, 오프라인 큐 | 터틀넥 | |
| Vault(루트 키, envelope, 잠금, 교체, 복구) | 터틀넥 | |
| 노트·페이지·블록 내용, 패치 생성/적용, 충돌 표시 | **Lapal** | 터틀넥은 `note.patch` payload를 불투명 JSON으로 운반 |
| Mesh/Vault 설정 화면, 상태 배지 | **Lapal** (+ 터틀넥 보조 앱의 최소 상태판) | |
| 비밀 입력 UI | Lapal 네이티브 SecureField → 터틀넥 Vault | 6장 |
| `job.progress` (전사/OCR/출제) | 양쪽 생산 가능 | |

### 3.1 구현 형태

- 터틀넥 저장소에 Rust 크레이트 `native/mesh/` 추가 → 바이너리 `turtleneck-mesh`.
  - 이유: 2.1의 표준 라이브러리 제약. 기존 `experiments/rust-core`처럼 **선택 구성요소**로 둔다. 바이너리가 없으면 Mesh/Vault 상태는 `unavailable`, 기존 학사·학습 기능은 그대로 동작.
  - 씨앗 코드: Lapal `core/src/lib.rs`의 rcgen/rustls/mDNS 부분을 이식(복사 후 Lapal 쪽은 shim으로 축소).
- Python 진입점: `run_agent.py mesh …`, `run_agent.py vault …` 가 바이너리를 호출하고 결과에 `redact_output`을 적용.
- 데몬 모드: `turtleneck-mesh serve` 가 사용자별 Unix 도메인 소켓 `~/.university-agent/mesh/mesh.sock`(0600, 폴더 0700)으로 로컬 앱 채널을 연다. Windows는 named pipe + 현재 사용자 ACL.
- Lapal은 터틀넥 번들(`Lapal.app/Contents/Resources/Turtleneck`)의 바이너리를 실행하고 소켓에 접속하는 **어댑터**만 가진다.

### 3.2 로컬 앱 채널 계약 (Lapal ↔ turtleneck-mesh)

줄 단위 JSON. 로컬 소켓 접속 시 데몬이 만든 일회성 토큰 파일(`mesh/app-token`, 0600)을 첫 메시지로 제시해야 한다.

```text
→ {"op":"hello","app":"lapal","token":"…","handles":["note.patch","note.cursor","chat.message"]}
← {"op":"status","peers":[…],"link":{"peerId":…,"mode":"direct|relay|queued|offline","lastHandshake":…}}
→ {"op":"publish","kind":"note.patch","scope":{"repo":…,"note":…},"payload":{…}}
← {"op":"accepted","messageId":…} | {"op":"rejected","reason":"quota|scope|size|paused"}
← {"op":"deliver","envelope":{…}}      // 수신 이벤트, Lapal이 적용
→ {"op":"applied","messageId":…,"result":"ok|conflict"}
```

Lapal 쪽 신규 코드는 이 채널 클라이언트, 패치 생성/적용, 화면뿐이다.

### 3.3 마이그레이션 계획

| 단계 | 내용 | 되돌리기 |
| --- | --- | --- |
| M0 | 이 RFC 승인 | — |
| M1 | 터틀넥 `native/mesh` + CLI(`mesh identity/pair-offer/pair-accept/peers/peer-pause/peer-revoke/status`) | 바이너리 제거 시 기능만 꺼짐 |
| M2 | Lapal 어댑터: 상태 화면 + 소켓 클라이언트. 기존 `offer/pair/peers/serve/send`는 그대로 유지 | 어댑터 비활성화 |
| M3 | Lapal 기존 LAN 피어 레코드(`peers/*.json`, CA)를 터틀넥 PeerRecord로 **가져오기**(원본 보존, 재승인 필요 — scope/quota가 없으므로 자동 approved 금지) | 원본 그대로 |
| M4 | Lapal `offer/pair/peers`를 터틀넥 CLI로 넘기는 호환 shim으로 축소 | shim 제거 |
| V1 | 터틀넥 Vault 도입. 기존 Keychain 항목은 **그대로 두고** 읽기 fallback 유지 | Vault 삭제해도 기존 항목으로 동작 |
| V2 | 기존 항목 → envelope 복사·검증 후 신규 쓰기는 Vault로. 기존 항목 삭제는 한 릴리스 뒤, 사용자 확인 후 | V1으로 회귀 |
| V3 | Lapal 비밀 입력을 네이티브 시트로 전환(6.4), localhost 폼은 TTY·호스트 모두 없을 때만 | 폼 유지 |

Lapal `SessionVault.swift`는 provider 비밀이 아니라 Lapal 자체 대화 재개 정보이므로 **Lapal에 남긴다**. Lapal의 `study-sessions.db` 직접 쓰기는 기존 경계 부채로 기록만 하고, Mesh가 그 경로를 늘리지 않는다.

---

## 4. Mesh 설계

### 4.1 용어

| 용어 | 정의 |
| --- | --- |
| 사용자 | 사람. Mesh는 사용자 계정 서버를 두지 않는다. 사람 간 신뢰는 기기 pairing으로만 표현 |
| 기기(Device) | 하나의 OS 사용자 계정 위 터틀넥 설치. 장기 Ed25519 키 1개 |
| 피어(Peer) | 내 기기가 승인한 상대 기기. `peerId = base32(sha256(ed25519 공개키))[..26]` |
| 저장소/리소스(Scope) | 피어에게 허용한 Lapal 저장소·노트·블록 종류와 이벤트 종류의 목록 |

같은 사람의 두 기기도 서로 다른 피어로 pairing한다(특례 없음).

### 4.2 Identity

- `DeviceIdentity`: Ed25519 서명키(메시지 서명·pairing record 서명) + 전송용 TLS 인증서(같은 키로 서명한 자체 인증서, rcgen).
- 개인키는 macOS Keychain(`university-agent/mesh-device`, `kSecAttrAccessibleWhenUnlockedThisDeviceOnly`) / Windows DPAPI에만. 파일·로그·MCP 출력 금지.
- 키 교체: 새 키 생성 → 각 피어에 구 키로 서명한 `key.rotate` 이벤트 전송 → 상대가 승인하면 record 갱신. 승인 전까지 해당 피어 `paused`.

### 4.3 Pairing

```text
A: mesh pair-offer <scope-json>
   → PairOffer{v, nonce(128bit), expiresAt(+10분), issuerPeerId, issuerPubKey, addrHints, scope, quota} 를 A가 서명
   → 초대 문자열 lapal-mesh://… (QR/복사)
B: mesh pair-accept <offer>
   → 서명·만료·nonce 검증, B의 공개키 포함 PairAccept를 B가 서명해 A에 접속 전송
A: 상태 pending → 화면에 B fingerprint와 6자리 확인 코드(SAS = H(nonce‖A키‖B키) 앞 20bit) 표시
   사용자가 B 화면의 코드와 일치 확인 후 승인 → approved
   양측 서명이 모두 들어간 PairingRecord{peerIds, scope, quota, createdAt, revision} 저장
```

- nonce는 1회 사용. 사용·만료된 nonce는 만료 시각까지 기록해 재사용 거부.
- scope·quota 변경은 record `revision+1`에 양측 재서명이 있어야 유효.

### 4.4 Pairing 상태

```text
pending ──승인──▶ approved ◀──재개── paused
   │                 │  └──일시정지/quota/키교체 대기──▶ paused
   └──만료/거절──▶ (삭제)    └──────철회────────▶ revoked (종료 상태)
```

- `revoked`: 해당 피어 세션 즉시 종료, 오프라인 큐 폐기, 이후 같은 키 재연결 거부. 다시 연결하려면 **새 키로 새 pairing**.
- `Pause all sharing`: 모든 피어를 `paused`로 즉시 전환하고 열린 세션을 끊는다(로컬 플래그, 상대 서명 불필요).

### 4.5 연결 상태 (피어별)

```text
offline ─▶ discovering ─▶ connecting_direct ─성공─▶ direct
                              │실패(타임아웃 3s)
                              ▼
                        connecting_relay ─성공─▶ relay
                              │실패
                              ▼
                           queued (백오프 1,2,4…60s + jitter 재시도)
direct/relay ─heartbeat 3회 누락(15s)─▶ queued
relay 상태에서도 30s마다 direct 재시도, 성공 시 승격
```

UI에는 `direct / relay / queued / offline / paused(사유)`와 마지막 handshake 시각을 그대로 노출한다.

### 4.6 Data plane

```text
presence → handshake(mTLS 1.3, 상호 핀 고정) → subscribe(scope) → event stream → ack → heartbeat(5s)
```

공통 envelope (모든 메시지):

```json
{"schemaVersion":1,"messageId":"uuidv7","senderPeerId":"…","timestamp":"RFC3339",
 "stream":"note|chat|job|asset","sequence":42,"kind":"note.patch",
 "scope":{"repo":"…","note":"…"},"payload":{…},"sig":"ed25519(canonical JSON without sig)"}
```

허용 이벤트 (그 외는 거부):

| kind | 내용 | 기본 |
| --- | --- | --- |
| `note.patch` | 블록 단위 작은 변경. `baseRevision` 포함 | 허용 |
| `note.cursor` | 현재 페이지·선택. 큐에 넣지 않음(최신 값만) | 선택 |
| `transcript.append` | 확정 전사 조각만. partial 금지 | 선택 |
| `job.progress` | `job_id, phase, done, total, error, resumeToken` | 허용 |
| `chat.message` | 사용자가 보낸 짧은 메시지 | 허용 |
| `asset.offer` | 해시·크기·MIME만. 바이트는 승인 후 별도 chunk 스트림 | 선택 |

수신 검증 순서 (하나라도 실패하면 거부 + 로컬 감사 로그에 kind·사유·크기만 기록):

1. 피어 상태 `approved` (paused/revoked/unknown 거부)
2. `sig` 검증 (record에 고정된 공개키)
3. `schemaVersion` 지원 범위
4. `timestamp` ±5분
5. `(senderPeerId, stream)`별 `sequence > lastApplied`, `messageId` 최근 10,000개 중복 아님
6. kind ∈ scope 허용 목록, scope ∈ record
7. 크기·quota (5장)

ACK와 재전송:

- 수신측은 적용 후 `ack{stream, sequence}`(누적 ACK). 송신측은 ACK 이후만 큐에서 제거.
- 재연결 시 송신측은 `lastAcked+1`부터 재전송, 수신측은 5번 규칙으로 중복 적용을 막는다.
- 오프라인 큐: 피어당 최대 1,000 이벤트 또는 5 MiB. 넘치면 `note.cursor`·`job.progress`를 먼저 버리고, `note.patch`·`chat.message`는 버리지 않고 피어 상태를 `queued(full)`로 표시하며 새 publish를 `rejected: queue_full`로 돌려준다. 로컬 편집 저장은 Mesh와 무관하게 계속된다.
- Backpressure: 앱 채널은 비동기. Lapal UI 스레드는 publish 응답을 기다리지 않는다.

충돌: `note.patch.baseRevision`이 수신측 블록 revision과 다르면 덮어쓰지 않고 `conflict` 결과와 양쪽 내용을 Lapal에 넘겨 충돌 블록으로 보존한다.

### 4.7 전송 계층 선택

| 단계 | 계층 | 근거 |
| --- | --- | --- |
| Slice 1 | 기존 방식: TCP + rustls TLS 1.3 상호 인증, mDNS 발견, 피어 키 핀 고정 | Lapal에서 검증된 코드 재사용, LAN에서 충분 |
| Slice 3 (NAT·릴레이) | **iroh** 우선 평가, 대안 rust-libp2p | iroh: QUIC, 공개키 기반 endpoint 인증, direct+relay+홀펀칭 내장, MIT/Apache-2.0. libp2p: 범용성 높지만 구성 요소와 바이너리 크기가 큼 |
| 사용 안 함 | WebRTC | 명세 금지(네이티브 기본 계층으로 부적합) |

결정 기준(Slice 3 착수 시 이 표를 갱신): 바이너리 증가량, NAT 통과율 실측, 릴레이 자가 호스팅 가능 여부, 라이선스, 유지보수 상태. **릴레이 운영 주체(자가 호스팅 vs 공개 릴레이)는 사용자 결정 사항**으로 남긴다(10장).

### 4.8 조정·릴레이에 보이는 것

| 보임 (메타데이터) | 보이지 않음 |
| --- | --- |
| 기기 공개키/peerId, IP·포트, 접속 시각, 트래픽 양·타이밍 | 노트·채팅·전사 내용, 이벤트 kind, scope 이름, 저장소/노트 이름, 비밀값, 개인키 |

릴레이는 종단 간 암호화된 QUIC/TLS 스트림만 중계한다. Slice 1에는 조정 서버가 없다(초대 문자열 + mDNS만).

---

## 5. Quota와 제한

수신 기기가 강제한다. 송신측 값은 참고용. scope와 quota는 서명된 PairingRecord에 포함된다.

| 항목 | 테스트 기본값 | 제품 기본값(제안, 설정 변경 가능) |
| --- | --- | --- |
| 피어별 일일 payload | 10 MiB | 50 MiB |
| 메시지 최대 크기 | 256 KiB | 256 KiB |
| 연결당 동시 stream | 4 | 4 |
| asset chunk | 256 KiB | 256 KiB |
| asset 최대 크기 | 5 MiB | 20 MiB |
| 릴레이 바이트/일 | 5 MiB | 20 MiB |
| 릴레이 연결 시간/일 | 30분 | 4시간 |

- **계량 기준**: `payload`를 정규화 JSON(UTF-8, 키 정렬, 공백 없음)으로 직렬화한 바이트 수. 전송 계층 압축과 무관하며, 압축된 payload는 허용하지 않는다(압축 우회 차단).
- 일 단위는 수신 기기 로컬 자정 기준. 카운터는 `~/.university-agent/mesh/quota.db`에 저장(재시작으로 초기화 불가).
- 초과 시 해당 피어 `paused(quota)` + `resumeAt` 표시, 추가 payload는 `rejected: quota`. 앱은 멈추지 않는다.

---

## 6. Vault 설계

### 6.1 무엇을 담나

- TLS·Canvas·Moodle API·에타 자격증명과 세션 (현재 개별 Keychain 항목)
- Mesh가 아닌 로컬 전용 비밀. **Vault 내용은 어떤 경우에도 Mesh payload가 되지 않는다.**
- Mesh 기기 개인키와 Vault 루트 키는 Vault 파일이 아니라 OS 보호 저장소에 직접.

### 6.2 저장 모델

- 루트 키: 256-bit, Keychain `university-agent/vault-root`(ThisDeviceOnly) / DPAPI.
- 위치: `~/.university-agent/vault/` (명세의 `~/Library/Application Support/Lapal/vault/` 대신 터틀넥 데이터 폴더. 터틀넥이 소유하므로)
- 레코드 envelope (파일 하나당 레코드 하나, 0600):

```json
{"recordId":"uuid","kind":"tls.password|tls.session|canvas.token|everytime.session|…",
 "version":3,"createdAt":"…","updatedAt":"…","keyGeneration":2,
 "aad":"recordId|kind|schemaVersion|deviceId","nonce":"96bit","ciphertext":"AES-256-GCM"}
```

- AAD에 `recordId+kind+schemaVersion+deviceId`를 묶어 레코드 바꿔치기·다른 기기 파일 이식을 막는다.
- 메타데이터(`vault list-metadata`)는 recordId·kind·사이트·별칭·updatedAt만. 값은 출력 경로가 없다.

### 6.3 키 교체·잠금·복구

- `vault rotate-key`: 새 세대 키 생성 → `vault/gen-N+1/`에 전체 rewrap → fsync → 전부 복호 검증 → `vault/CURRENT` 포인터를 원자적 rename으로 교체 → 구 세대는 다음 성공 검증까지 보존. 도중 강제 종료 시 `CURRENT`가 가리키는 세대가 항상 완전하다.
- `vault lock`: 메모리의 루트 키 폐기. `unlock`: OS 보호 저장소에서 다시 읽기(macOS 사용자 인증 프롬프트 가능).
- Keychain 접근 불가: Vault는 `locked(read-only)` 상태가 되고 학사 조회 등 캐시 기능은 계속 동작. 새 비밀은 저장하지 않고 재입력을 요청한다. **평문 legacy 파일로 fallback하지 않는다.**
- 복구: `vault export`가 사용자 복구 암호에서 Argon2id로 유도한 키로 전체를 감싼 파일을 만든다. 복구 암호는 6.4의 네이티브 입력으로만 받고 AI·MCP·로그·argv로 보내지 않는다.

### 6.4 "터틀넥 웹" 대체: 비밀 입력 채널

현재 `collect_secure` = TTY면 getpass, 아니면 localhost 브라우저 폼. 세 번째 경로를 추가한다.

- 호스트 앱(Lapal)이 터틀넥을 실행할 때 상속 파이프 FD를 열고 `TURTLENECK_SECRET_FD=<n>`을 전달.
- 터틀넥은 폼 정의(필드 이름·라벨, 값 없음)를 stdout 이벤트로 알리고, Lapal은 네이티브 SecureField 시트를 띄워 값을 그 FD로만 써 넣는다.
- 값은 argv·환경변수·MCP·AI 대화·로그를 지나지 않는다. 받은 값은 바로 Vault에 저장하고 이후 재입력하지 않는다.
- 호스트·TTY 둘 다 없을 때만 기존 localhost 폼 사용.

---

## 7. 위협 모델

전제: 같은 OS 사용자 권한으로 임의 명령을 실행하는 프로세스(AI 포함)는 Keychain·메모리를 의도적으로 읽을 수 있다(`SECURITY.md`와 동일). Mesh/Vault는 이를 막는다고 주장하지 않는다.

| 위협 | 대응 | 남는 위험 |
| --- | --- | --- |
| 잘못되거나 유출된 초대 링크 | 10분 만료, 1회 nonce, 발급자 서명. 수락자는 `pending`으로만 들어오고 SAS 6자리 대면 확인 후 승인 | 사용자가 확인 없이 승인 |
| 재생 공격 | 서명된 envelope + 스트림별 sequence + messageId 중복 창 + ±5분 시각 | 시계가 크게 틀어진 기기는 연결 불가(명시적 오류) |
| 중간자 | 초대에 발급자 공개키 포함, TLS 상호 인증서 핀 고정, SAS 비교 | 초대 전달 채널과 SAS 확인을 동시에 속이는 공격 |
| 폐기된 기기 | `revoked`는 키 기준 영구 거부, 세션 즉시 종료, 큐 폐기 | 폐기 전에 이미 받은 데이터는 회수 불가 |
| 도난·분실 기기 | 다른 기기에서 철회. 개인키는 ThisDeviceOnly 저장 | 잠금 해제된 도난 기기 |
| 릴레이 운영자 | 종단 간 암호화. 메타데이터만 노출(4.8) | 트래픽 분석 |
| quota 우회 | 수신측 계량, 압축 payload 금지, 영속 카운터, 서명된 quota | 여러 피어로 나눈 총량은 피어별 한도의 합까지 |
| 범위 밖 데이터 요청 | kind·scope 화이트리스트, 파일 경로를 payload로 받지 않음 | Lapal 패치 적용 코드의 버그 |
| 로컬 다른 프로세스가 앱 채널 접속 | 소켓 0600 + 일회성 앱 토큰 | 같은 사용자 권한 프로세스(전제) |
| 비밀값 유출(Mesh/로그/MCP) | Vault는 Mesh 경로 없음, envelope 메타만 출력, 출력에 `redact_output`, 감사 로그는 kind·크기만 | 사용자가 채팅 본문에 직접 비밀을 붙여 넣는 경우 |
| Vault 레코드 바꿔치기/롤백 | AAD 바인딩, 레코드 version. 롤백은 `CURRENT` 세대 + 레코드 version 단조 검사 | 루트 키까지 탈취한 공격자 |
| 키 교체 중 크래시 | 세대 디렉터리 + 원자적 포인터 | — |

---

## 8. 실패 시 UX

| 상황 | 표시 | 동작 |
| --- | --- | --- |
| 직접 연결 실패 | `relay` 배지 | 자동 릴레이, 30초마다 direct 재시도 |
| 모든 연결 실패 | `queued` + 다음 재시도 시각 | 백오프 재시도, 로컬 편집 계속 |
| 큐 가득 | `queued(full)` | 새 공유 이벤트 거부 안내, 편집은 로컬 저장 |
| quota 초과 | `paused(quota)` + 재개 시각 | 자동 재개 |
| 사용자가 일시정지 | `paused` | `Resume` 버튼 |
| 상대가 철회 | `revoked` | 재연결 시 새 pairing 안내 |
| 키 교체 대기 | `paused(re-auth)` | 상대 승인 대기 |
| Keychain 잠금 | Vault `locked(read-only)` | 캐시 기능 유지, 새 비밀만 재입력 요청 |

모든 상태 변화는 현재 창 안에서 갱신한다. 새 창·새 브라우저 탭을 만들지 않는다.

---

## 9. 테스트 계획

명세 5단계 acceptance criteria와의 대응:

| # | 검증 | 위치 |
| --- | --- | --- |
| 1 | 두 로컬 프로세스 pairing 후 heartbeat + `note.patch` 1초 이내 왕복 | `native/mesh` 통합 테스트 (임시 HOME 2개, 실 Keychain 대신 테스트 키 저장소) |
| 2 | 같은 테스트를 direct / relay 각각 | relay는 Slice 3에서 로컬 릴레이 프로세스로 |
| 3 | 릴레이 로그에 평문 없음 | 알려진 canary 문자열을 payload에 넣고 릴레이 로그·캡처 grep |
| 4 | 중복 message, 오래된 sequence, 잘못된 서명, 폐기된 peer 거부 | 단위 테스트 (검증 순서 7단계 각각) |
| 5 | quota 초과 거부, 프로세스 응답 유지 | 테스트 quota 10 MiB/256 KiB |
| 6 | 재연결 후 ACK 이후만 재전송, 중복 적용 없음 | 수신측 강제 종료 후 재시작 |
| 7 | Keychain 접근 불가 주입 → read-only, legacy 평문 미생성 | 보호 저장소 trait mock + 파일시스템 검사 |
| 8 | 키 교체 중 강제 종료 → 이전 또는 새 세대 완전 복구 | 교체 각 단계에 실패 주입 |
| 9 | 기존 테스트 통과 | 터틀넥 `python3 -m unittest discover -s skills/university-agent/tests`, `python3 -m unittest discover -s server -p 'test_*.py'`, Lapal `./macos/checks/run.sh`, `cargo test --manifest-path core/Cargo.toml` |
| 10 | UI가 현재 창 안에서 갱신, 하단바 이동 없음 | Lapal 수동 확인 + 스냅샷 |

진행 상태는 `job_id, phase, done, total, error, resumeToken`으로 저장한다.

---

## 10. 결정이 필요한 것

1. 릴레이 운영: 자가 호스팅(사용자 서버/집 PC) vs 공개 릴레이(iroh 기본 릴레이 등). Slice 3 전에 결정.
2. 제품 quota 기본값(5장 제안값) 확정.
3. Mesh 바이너리 배포: 터틀넥 데스크톱 번들에 포함 + Lapal 번들 재사용. 스크립트 모드 사용자는 Mesh 미지원으로 둘지.
4. 서로 다른 사람 사이 pairing에서 공유 범위 UI를 저장소 단위로 시작할지 노트 단위로 시작할지.

---

## 11. 다음 vertical slice (Slice 1)

범위: **LAN 전용**, 로컬 pairing → heartbeat → `note.patch` → quota → 상태 표시. 릴레이·asset·Vault 제외.

터틀넥:

- `native/mesh/Cargo.toml`, `src/{identity,pairing,envelope,quota,link,app_channel,main}.rs`
- `skills/university-agent/scripts/run_agent.py`: `mesh` 하위 명령 연결
- `skills/university-agent/tests/test_mesh_cli.py`
- `native/mesh/tests/two_peers.rs` (acceptance 1, 4, 5, 6)

Lapal:

- `core/src/mcp/turtleneck.rs` 또는 새 `core/src/mesh_client.rs`: 앱 채널 클라이언트
- `macos/Sources/Lapal/MeshSettings.swift`: 기기 fingerprint, 피어 목록·상태, `Pause all sharing`
- 기존 `offer/pair/peers/serve/send`는 변경하지 않음

완료 조건: 9장 1·4·5·6번 통과, 기존 테스트 통과, 상태 화면이 direct/queued/paused를 실시간 반영.

---

## 12. Slice 1 구현 기록 (2026-12-14)

구현: `native/mesh/` (Rust, 바이너리 `turtleneck-mesh`), `features/mesh.py`, `run_agent.py mesh …`, 실행 가드.

검증:

- `cargo test` (native/mesh): 수신 검증 7단계·pairing 위조/재사용 단위 테스트, 실제 데몬 2개 통합 테스트(9장 1·4·5·6번) 통과. 4회 반복 모두 통과.
- `python3 -m unittest tests.test_mesh_bridge tests.test_execution_guard`: 15개 통과.

초안과 달라진 점 (구현이 기준):

| 항목 | 초안 | 구현 |
| --- | --- | --- |
| pairing 왕복 | B가 A에 접속해 accept 전송 | accept 문자열을 A에 다시 붙여넣기(`pair-complete`) → `pending` → SAS 확인 후 `peer-approve`. 네트워크 없이 끝나며 서명·1회 nonce·SAS 보장은 동일 |
| peerId | base32 26자 | SHA-256(공개키) 앞 16바이트 hex 32자 |
| quota 저장 | `quota.db` | `state/quota-<peer>.json` (수신), `state/quota-sent-<peer>.json` (송신측 선검사) |
| 일 단위 | 로컬 자정 | UTC 자정 (shortcut: 시간대 설정 연결 시 변경) |
| TLS | — | 기기별 CA + leaf(같은 Ed25519 키), rustls TLS 1.3 상호 인증 + leaf DER 핀 고정. ring provider |
| 발견 | mDNS | Slice 1은 초대에 담긴 주소만. mDNS는 Slice 2 |
| 실행기 정책 | — | `pair-accept/peer-approve/peer-resume/resume-all`은 `--confirm` 필수, `serve`는 실행기에서 금지(앱 전용) |

알려진 한계 (코드에 `shortcut:` 주석):

- Keychain 항목이 기본 접근성(ThisDeviceOnly 아님). 서명된 배포 바이너리에서 data-protection keychain으로 전환.
- Windows 보호 저장소 미연결 → Windows에서는 Mesh `unavailable`.
- 수신 이벤트 번호 매길 때 mailbox 전체를 다시 읽음.
- 연결당 동시 stream 수, 릴레이 quota, asset은 아직 없음.

### 재개 지점

1. **Lapal 어댑터** (peer-notes): `mesh.sock` 클라이언트 + `MeshSettings.swift`(내 fingerprint, 피어 목록/모드/마지막 handshake, SAS 확인 후 승인, `Pause all sharing`), `note.patch` 생성·적용과 충돌 블록. Lapal 번들에 `turtleneck-mesh` 포함.
2. Slice 2: mDNS 발견, 키 교체(`key.rotate`), 동시 stream 제한.
3. Slice 3: 10장 1번(릴레이 운영) 결정 후 iroh 평가.
4. Vault(6장)는 Mesh와 별도 slice로.

## 13. 결정 (2026-12-15)

| # | 결정 |
| --- | --- |
| 공유 범위 | **노트 단위만.** scope에 저장소와 노트 1개 이상이 필수이고, 이벤트는 허용 노트를 지정해야 통과한다. 저장소 전체 공유는 없다 (구현 반영) |
| 기본 quota | 피어별 일일 payload **2 GiB**(구현 반영). 메시지 최대 256 KiB는 유지(이벤트용). 자료 전송은 asset chunk 경로에서 별도 한도로 정하며, 기본 최대 파일 크기는 asset slice에서 1 GiB 이상으로 잡는다 |
| 릴레이 | 사용자가 서버를 운영하지 않는다. 후보: iroh의 직접 연결·홀펀칭(공개 자료상 약 70~90% 직접 연결) + n0 공개 릴레이 fallback(무료, 속도 제한, SLA 없음, 공식 문서는 운영 환경 비권장). 공개 릴레이마저 실패하면 `queued`. Tailscale을 이미 쓰는 기기는 tailnet 주소를 그대로 초대 주소로 쓸 수 있다. Slice 3에서 실측 후 확정 |
| 작업 순서 | Lapal 어댑터 → Vault |
| Windows | 이번 범위에서 제외, 방학 중 처리 |

## 14. Lapal 어댑터 A-1 (2026-12-15)

peer-notes `macos/Sources/Lapal/Mesh.swift`:

- `MeshService`: 앱 시작 시 identity가 있으면 `turtleneck-mesh serve --listen 0.0.0.0:47801`을 실행하거나 이미 떠 있는 데몬에 붙는다. `mesh.sock` + `app-token`으로 hello, 상태 수신, `pause-all`.
- 설정 창 `공유` 탭: 이 Mac 설정(키 생성), 노트 하나를 골라 초대 만들기, 초대·응답 붙여넣기, 확인 코드, 기기별 승인/일시정지/재개/제거, 모든 공유 일시정지.
- 번들: `LAPAL_MESH_BIN`이 있으면 `build-app.sh`가 `Resources/turtleneck-mesh`로 넣고 서명.
- 검증: Mesh.swift를 단독 하네스로 컴파일해 데몬 실행 → 소켓 연결 → 상태 → 일시정지 왕복 확인. Lapal `checks/run.sh` 통과.

아직 하지 않은 것 (A-2): 받은 이벤트를 노트에 적용하지 않는다(개수만 셈, 메일함 커서 유지). 노트 공유에는 기기 간 노트·페이지·블록 공용 ID 매핑, 최초 스냅샷, `baseHash` 기반 충돌 블록이 필요하다.

### 발견: 키체인 허용 창으로 Lapal 시작이 멈춤

`SessionVault`가 앱 시작 중 메인 스레드에서 `SecItemCopyMatching`을 호출한다. Lapal은 빌드마다 ad-hoc 서명(`codesign --sign -`)되어 서명 해시가 바뀌므로, 이전 빌드에 준 "항상 허용"이 맞지 않아 키체인 허용 창이 다시 뜨고 그동안 앱이 멈춘다. 반복되는 암호 입력 요구의 유력한 원인이다. Vault 단계에서 (1) 시작 경로의 키체인 호출을 비대화형·백그라운드로 바꾸고 (2) 안정적인 서명 신원을 쓰는 방안을 다룬다.

## 15. Lapal A-2 노트 공유 + B 진행 (2026-12-15)

**A-2** (peer-notes `core/src/mesh_share.rs`, `Mesh.swift`):

- 공유 노트의 페이지·블록에 기기 독립 키(`<만든 기기>:p<id>` / `:b<id>`)를 주고, 기기마다 `mesh-shares.json`에 키 → 로컬 ID를 기록한다.
- 보내기: 2초마다 공유 노트를 마지막 교환 상태와 비교해 바뀐 페이지만 `page.sync`(블록 순서 + 바뀐 블록 내용 + `baseHash`, 일반 페이지의 필기)로 발행.
- 받기: 메일함 순서대로 적용하고 위치(커서)를 기기 ID별로 저장. 적용한 페이지는 `notes/mcp-edits.jsonl`에 기록해 열린 편집기가 다시 읽는다.
- 충돌: 보낸 쪽의 `baseHash`가 내 현재 내용과 같을 때만 덮어쓴다. 아니면 양쪽이 같은 승자(내용 해시가 큰 쪽)를 제자리에 두고 다른 버전을 같은 파생 키(`<블록 키>~<해시>`)로 바로 뒤에 남긴다. 동시에 보내도 두 기기가 같은 결과로 수렴하고 중복이 생기지 않는다.
- 검증: cargo 단위 테스트 4개(왕복·삭제·순차 충돌·교차 충돌·필기), 하네스로 Mesh.swift 두 인스턴스를 실제 데몬 두 개에 붙인 종단 테스트(최초 사본 즉시, 반대 방향 수정 약 2초, 교차 충돌 1초 내 수렴, 이후 재전송 없음) 2회 통과.
- 아직 없음: PDF·이미지 바탕 파일 전송(asset slice), 페이지 삭제 전파, 200 KiB 넘는 페이지 분할, 필기 동시 수정 병합(이 기기 필기 유지).

**B 키체인** (peer-notes `SessionVault.swift`, `Keychain.swift`; Turtleneck PR #14 `vault_cli.py`):

- 시작·자동 저장 경로는 `SecKeychainSetUserInteractionAllowed(false)`로 허용 창 없이 읽고, "키체인 접근 허용" 버튼만 창을 띄운다. `LAContext.interactionNotAllowed`와 `kSecUseAuthenticationUIFail`은 로그인 키체인의 앱별 허용 창을 막지 못함을 실험으로 확인했다.
- 자체 서명 인증서로 서명을 고정해도 팀 ID가 없으면 키체인 항목이 바이너리 해시 단위로 묶여 빌드마다 다시 묻는다(실험 확인). Apple 개발 인증서(팀 ID)가 근본 해결이며 Touch ID 보호 키체인 항목의 전제다.
- 키체인 탭: Lapal·터틀넥 항목을 속성만으로 나열, 학교 계정 추가(stdin → 터틀넥 저장), 삭제(학교 계정은 터틀넥 `forget_account`, 나머지는 `/usr/bin/security`). 추가·삭제와 Mesh의 초대·수락·승인·재개는 Touch ID 또는 Mac 암호를 요구한다.
