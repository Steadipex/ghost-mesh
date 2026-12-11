# Security notes

GhostMesh is a portfolio/educational prototype and has not been independently security audited. Do not rely on it for emergencies, sensitive communications, or production use.

## Threat model

Assuming the intended recipient fingerprint is independently verified and private keys are safe, a passive observer or intermediate relay should not be able to read the AES-GCM message payload. The signature detects envelope tampering and binds the sender signing identity; signed identity cards bind encryption keys. A relay can see routing metadata and can drop, delay, duplicate or withhold messages. A network attacker can disrupt discovery, impersonate a transport endpoint, deny service or introduce unrelated valid self-signed identities. Fingerprints verify keys, not real-world identities. Compare full fingerprints independently. This is not a trust management or PKI system.

## Known weaknesses and scope

- HTTP transport is not protected by TLS. Metadata and peer identity lists are observable; active traffic manipulation can prevent delivery. Signed envelopes do not guarantee availability.
- The static recipient private key can decrypt recorded past messages if compromised; this protocol does not implement full forward secrecy, post-compromise security or key rotation.
- `identity.json` contains raw private keys encoded in Base64. Unix file creation requests mode 0600; Windows ACLs depend on the environment. Local chat history is plaintext in SQLite. Use OS access controls and disk encryption, and never commit or share these files. Deleting local history does not revoke already-relayed messages.
- Unauthenticated mesh endpoints allow any reachable host to send valid self-signed cards or envelopes. Limits constrain storage but do not prevent Sybil attacks, queue exhaustion or CPU/bandwidth abuse. Keep the listener on a private trusted network and never port-forward it publicly.
- Discovery advertisements are untrusted hints; only signed cards establish cryptographic identity. There is no enforcement that a manually entered IP belongs to a particular person. The local UI is not an OS security boundary: other processes on the same machine can access it.
- Store-and-forward nodes must have reasonably accurate clocks. No guarantee that a message will arrive before expiry. A signed delivery receipt indicates processing by the recipient software, not human reading.
- No secure erasure, no cover traffic, no anonymous routing, no censorship-resistance guarantee, no malware scanning, no files or group chats.

The project uses standard cryptographic primitives from `cryptography`, not custom cryptography. Nevertheless the composition is a custom protocol, not an audited messaging standard. Use established audited systems for sensitive use.
