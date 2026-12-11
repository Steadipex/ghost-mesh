# GhostMesh

**Offline, decentralized, end-to-end encrypted LAN messaging with delay-tolerant store-and-forward routing.**

GhostMesh is an educational networking and security engineering project. It creates an application-layer mesh over existing IPv4 connections (Wi-Fi, Ethernet, hotspot or other IP links), without a central server or internet access during operation. Nodes automatically discover each other on a broadcast-capable LAN, or are connected manually by IP address. They exchange signed identities and missing encrypted messages. A relay can hold a message when the recipient is offline and deliver it after reconnecting.

It is not a new radio protocol, a Bluetooth mesh, Wi-Fi Direct implementation, anonymous messaging system, or emergency communications product. Physical devices still need an IP path to at least one peer, either immediately or at different times. LAN client isolation, firewall rules, lack of broadcast forwarding, or no physical link can prevent communication.

## 1. Quick start (Windows / VS Code)

Extract this ZIP, open the `GhostMesh` folder in VS Code, and run these commands in its PowerShell terminal:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m ghostmesh --name Alice --data ghostmesh-data
```

If `py -3.11` is not available, substitute an installed Python 3.10+ (e.g. `python -m venv .venv`). Dependency installation needs internet once, or pre-downloaded compatible wheels. Operation itself does not. Open **http://127.0.0.1:8080** in your browser. No Node.js, cloud credentials or AI API key required. Python 3.13 was used for the included Linux tests. Windows setup is provided but has not been independently run on a Windows machine.

Linux/macOS:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m ghostmesh --name Alice --data ghostmesh-data
```

## 2. See a working mesh on one laptop

With the same environment (use `.\.venv\Scripts\python.exe` on Windows):

```powershell
.\.venv\Scripts\python.exe -m examples.launch_demo
```

Three local dashboards open:

| Node | Dashboard | Mesh port | Direct links |
|---|---|---|---|
| Alice | http://127.0.0.1:8091 | 45901 | Relay |
| Relay | http://127.0.0.1:8092 | 45902 | Alice, Bob |
| Bob | http://127.0.0.1:8093 | 45903 | Relay |

Select Bob in Alice's contacts after a few sync cycles. Send a message. Bob receives it and Alice sees `delivered` when the signed encrypted receipt returns. The Relay's chat history remains empty. Alice and Bob have no direct application-layer link configured. The dashboard shows direct configured/discovered links only, not an inferred full network graph. `Ctrl+C` stops all three nodes. Demo identities and messages remain in `demo-data/`; delete that directory only if you want to reset the demo (this deletes the local identities and history). If ports are occupied, stop other instances or use the separate commands below.

For an automated test including an offline recipient and a relay restart:

```powershell
.\.venv\Scripts\python.exe -m examples.relay_demo
```

This starts separate nodes with their own temporary SQLite databases and actual HTTP sockets on loopback; it does not rely on the web UI or mock networking. It prints measured latencies for that run. It is not a physical-device or Wi-Fi performance benchmark.

## 3. Connect two or more real laptops

1. Install the dependencies on each device in advance. Connect devices to the same trusted Wi-Fi network or a phone/laptop hotspot. No internet service is required. Use a network you are authorized to use.
2. Start one node per device, using a distinct name and a separate local data directory. For example on laptop B: `.\.venv\Scripts\python.exe -m ghostmesh --name Bob --data ghostmesh-data`.
3. Allow inbound TCP 45871 and UDP 45870 for Python **on a trusted/private network only**, if your firewall prompts you. The UI listens only on 127.0.0.1:8080. Do not expose the mesh listener to the public internet or disable the firewall globally.
4. Visit the local dashboard on each device. Automatic discovery advertises the mesh TCP port via UDP broadcast every 3 seconds. Allow several sync cycles. If discovery fails, use `ipconfig` on Windows (or `ip addr` on Linux) to find a peer's IPv4 address, then add `IPv4:45871` in the dashboard. CLI equivalent: `python -m ghostmesh --name Alice --peer 192.168.1.20:45871` (replace example IP). Manual peers are persisted. Discovery may re-add a removed peer when enabled.
5. Compare the recipient's **full 64-character identity fingerprint** via an independent trusted channel before sending sensitive content. Display names are not unique or authenticated human identities. The dashboard exposes full fingerprints in the selected contact panel and via copy button for the local identity.
6. Select a known recipient, write a message, choose expiry and send. A contact must have been learned (directly or by gossip) before sending. The recipient need not be currently reachable.

Campus Wi-Fi may block direct device communication or broadcast. Try a trusted private hotspot if manual IP connection fails. A firewall may still block TCP. GhostMesh is not a way to bypass network access controls.

## 4. Architecture

```mermaid
flowchart LR
    A[Alice UI] --> AN[Alice node]
    AN <-->|HTTP inventory + encrypted envelopes| R[Relay node]
    R <-->|HTTP inventory + encrypted envelopes| B[Bob node]
    B --> BU[Bob UI]
    AN --- AS[(Local SQLite)]
    R --- RS[(Relay SQLite)]
    B --- BS[(Local SQLite)]
```

- **Transport**: asynchronous HTTP over TCP (aiohttp); no cloud or broker. UDP broadcast for best-effort discovery. IPv4 only.
- **Routing**: bounded epidemic/anti-entropy replication, not shortest-path routing. Each node advertises its inventory and signed identity cards. Set differences determine what to send/request in batches (up to 24 envelopes). Nodes retain envelopes until their expiry and reject duplicates by message ID. This supports intermittent connections and arbitrary relay chains subject to limits. Gossip can be bandwidth-heavy; it is intended for small meshes.
- **Encryption**: Ed25519 signatures authenticate cards and entire envelopes. Node ID is SHA-256 of its Ed25519 public key. A signed card binds the X25519 encryption public key to the signing identity. Each outgoing envelope uses an ephemeral X25519 private key, HKDF-SHA256 and AES-256-GCM (random 96-bit nonce, authenticated header). Only the matching recipient private key can decrypt the payload, assuming trusted fingerprints and uncompromised keys. No custom cipher or home-grown cryptographic primitive.
- **Durability**: SQLite WAL mode persists encrypted envelopes, identities, acknowledgement markers, manual peers, and local history. Outbound message and envelope are committed together. Unprocessed recipient envelopes are retried on restart. Duplicate acknowledgements can occur in a narrow crash window but are idempotent for delivery status.
- **Delivery status**: `queued` = persisted locally, awaiting recipient acknowledgement; `delivered` = a valid encrypted receipt signed by the intended recipient was processed; `expired` = expiry elapsed before the sender processed a receipt. A late valid receipt can update an expired status. Delivery is not a read receipt.
- **UI**: responsive HTML/CSS/JavaScript dashboard served locally by the node. No CDNs or external web assets. Loopback-only UI listener, host checks and a per-process mutation token separate local API from the mesh endpoints.

### Packet layout

```text
Envelope
  header: version, random message ID, sender ID, recipient ID,
          creation and expiry timestamps, ephemeral X25519 public key
  card: sender ID, display name, Ed25519 key, X25519 key, card signature
  nonce: 96-bit random value
  ciphertext: AES-GCM encrypted JSON payload (text or delivery receipt)
  sig: Ed25519 signature over the canonical JSON envelope
```

The header, sender card, message ID, timestamps and ciphertext size are visible to peers. Payload is encrypted. Each node stores its own history in plaintext for local viewing. Clocks should be reasonably synchronized; nodes reject expired envelopes and those created more than five minutes in the future.

### Protocol endpoints

Mesh listener (default TCP 45871):

| Endpoint | Purpose |
|---|---|
| GET `/mesh/state` | Protocol version, signed identity cards, unexpired envelope IDs |
| POST `/mesh/exchange` | Import signed cards and encrypted envelopes; return requested envelopes |

Local UI listener (default TCP 8080): `/`, `/api/state`, `/api/session`, `/api/send`, `/api/peer`, `/api/remove`. POST routes require the local session token. The UI is not accessible from the mesh listener.

### Repository layout

```text
GhostMesh/
  ghostmesh/
    __main__.py          CLI and process lifecycle
    node.py              discovery, networking, anti-entropy, UI API
    crypto.py            identity cards, encryption, verification
    store.py             SQLite persistence and queue management
    static/              dashboard (HTML/CSS/JavaScript)
  examples/
    launch_demo.py       three interactive nodes on one laptop
    relay_demo.py        automated offline/restart/multi-hop scenario
  tests/                 unit and async HTTP integration tests
  .github/workflows/     Linux/Windows CI configuration
  requirements.txt
  pyproject.toml
  README.md
  TEST_RESULTS.txt
  SECURITY.md
```

## 5. Test and demonstrate

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m examples.relay_demo
```

See `TEST_RESULTS.txt` for the actual included run. Tests cover encryption/decryption, tampering, identity persistence, invalid inputs, expiry, duplicate suppression, receipt forgery, local UI route isolation, actual HTTP message exchange, offline relaying, relay restart, and recovery of pending local processing. The interactive browser rendering and physical-device discovery are not independently verified by these tests. The CI workflow is included but has not been run on GitHub.

## 6. Design tradeoffs and limitations

- Small trusted LAN deployment; mesh transport is unencrypted HTTP carrying signed encrypted envelopes, and metadata is visible. No anonymity, no audited security, no mutual transport authentication or DoS-resistant peer admission.
- Static recipient X25519 key: ephemeral sender keys do not provide full forward secrecy against later compromise of the recipient's long-term key. No double ratchet or key rotation protocol. Identity files and local history are not encrypted at rest. See SECURITY.md.
- Max 64 direct peers, 256 known identities including self, 1,000 live envelopes per node, 24 envelopes per batch, 4,000 text characters and 7-day maximum TTL. Retained envelopes consume storage even after delivery; queues can fill. History is not automatically deleted, and the UI displays the latest 500 messages across conversations. Expiry removes relay envelopes, not local history.
- No phone-native app, file transfer, multicast group chats, NAT traversal, Bluetooth or direct radio implementation. It works over existing IP connectivity. It cannot send to a device with no path ever to another peer.
- One process per data directory; keep identities and databases private. The demo topology is application-level, not three separate physical computers. No production-grade availability guarantee.

## 7. Portfolio / interview

Suggested resume entry after running and understanding the project:

**GhostMesh — Offline Decentralized P2P Messaging Network**  
Python | AsyncIO | TCP/UDP | X25519 | Ed25519 | AES-GCM | SQLite

- Implemented a serverless LAN messaging network with UDP peer discovery and multi-hop store-and-forward delivery across intermittently connected peers.
- Designed signed identity exchange, end-to-end encrypted envelopes, TTL-based expiry, deduplication and authenticated delivery receipts.
- Built an asynchronous web dashboard and validated message persistence and relay recovery through automated unit and HTTP integration tests.

Key interview questions: Why epidemic routing instead of Dijkstra? How do inventory set differences suppress duplicates? Why authenticate headers? Why is a signed identity not automatically a trusted human identity? What happens when a recipient disappears? Why is ephemeral-static X25519 not full forward secrecy? How could buffer-aware forwarding or Bloom filters reduce bandwidth?

A strong next experiment is to measure delivery ratio, median latency, transferred bytes and queue occupancy at different topology sizes and peer churn rates, comparing inventory-based replication with naive flooding. Report your own measured data, and be transparent about the work you personally implemented or modified.
