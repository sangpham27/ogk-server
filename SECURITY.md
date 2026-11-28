# Security

> Status: skeleton. Completed in tasks.md T253 after the ASVS L1 review.

## Reporting a vulnerability

Report suspected vulnerabilities privately to the project maintainers. Do not open a public issue.
Never test against real children's devices or unauthorized computers.

## Threat model (summary)

| Threat | Primary controls |
|---|---|
| Cross-household access | Deny by default; three-layer enforcement (route family, use case, repository `OwnerScope`); existence hiding (404) |
| Credential theft (parent) | Argon2id; lockout after 5 failures (15 min); IP rate limiting; HttpOnly, Secure, SameSite=Lax cookies; 12 h sessions; CSRF tokens |
| Credential theft (device) | 15-minute opaque access tokens; rotating refresh tokens with reuse detection; fingerprint binding; immediate revocation, including on open WebSockets |
| Policy tampering by the child | Ed25519 signatures (no signing secret on the device); anti-rollback `effective_revision` |
| Surveillance creep | Strict 7-field activity schema; prohibited-field rejection; log redaction |
| Audit tampering | Append-only tables protected by triggers; per-household hash chain (`ogk audit verify`) |
| Data restoration after deletion | Independent tombstones; deletion journal replayed on backup restore |

## Key management

Keys are supplied through environment variables or Docker secrets, never committed:
`OGK_DATA_KEYS` and `OGK_ACTIVE_DATA_KEY_ID` (AES-256-GCM), `OGK_INDEX_KEY` (HMAC), and
`OGK_POLICY_SIGNING_KEY` (Ed25519).

- **Data keys**: rotate them with `ogk keys reencrypt`. A retired data key stays decrypt-only while
  any append-only audit row still references it (`ogk keys status`).
- **TLS keys**: the server certificate key is pinned by agents through its SPKI SHA-256. Always
  ship agents with a backup pin before rotating the server key.

## Administrator trust boundary

Administrators provision and disable parent accounts and manage the classification dataset and the
exempted resources. They cannot read household data or issue device commands through the
application. Operators with direct host or database access are outside the application's trust
boundary.
