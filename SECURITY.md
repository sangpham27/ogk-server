# Security

> Status: skeleton. Completed in tasks.md T253 after the ASVS L1 review.

## Reporting a vulnerability

Report suspected vulnerabilities privately to the project maintainers. Do not open a public issue.
Never test against real children's devices or unauthorized computers.

## Threat model (summary)

| Threat | Primary controls |
|---|---|
| Cross-household access | Deny by default; three-layer enforcement (route family, use case, repository `OwnerScope`); existence hiding (404) |
| Credential theft (parent) | Argon2id; lockout after 5 failures (15 min), and a locked account is answered exactly like a wrong password; IP rate limiting (20 attempts per 15 min, successful or not); HttpOnly, Secure, SameSite=Lax cookies; sessions end after 30 minutes unused or 12 h after sign-in, whichever comes first; a password change revokes every other session at once; CSRF tokens |
| Credential theft (device) | 15-minute opaque access tokens; refresh tokens rotate on every use; fingerprint binding; immediate revocation (closing open WebSockets arrives with User Story 3, T122). See [Device credentials](#device-credentials) |
| Policy tampering by the child | Ed25519 signatures (no signing secret on the device); anti-rollback `effective_revision` |
| Surveillance creep | Strict 7-field activity schema; prohibited-field rejection; log redaction |
| Audit tampering | Append-only tables protected by triggers; per-household hash chain (`ogk audit verify`) |
| Data restoration after deletion | Independent tombstones; a deletion journal outside the database, re-applied at every start before readiness, so a restored backup never serves deleted data; a database older than the journal covers is refused at start |

## Operational logging

One formatter writes operational logs (research R-15). It renders message arguments only for
allowlisted server templates, never a client address, and removes IP addresses (except loopback and
unspecified) and recognised credential forms from every emitted string. It replaces records it
cannot format or write with a fixed notice.

This is a safeguard, **not comprehensive secret detection**: code must not log secrets. Known gaps
include unlabelled secrets in free text, handlers added by a library after startup, output before
logging is configured, `print`, and platform or edge logs. Keep the server at its default log
level in reachable environments.

### Open logging follow-ups

Each item can defeat NFR-005 or Constitution XII in some case. **None is fixed yet.** The project
owner approved these milestones on 2026-11-29 as **planning decisions**. They add no task to
tasks.md and do not change the plan. Passing tests and cloud checks cover only the paths they
exercise: they do not show that NFR-005 holds in every case.

| ID | Concern | Proposed resolution | Approved milestone |
|---|---|---|---|
| LOG-1 | A secret in free text with no label or scheme is not detected | Do not log secrets or free-form request data; test each new secret type with canary values; verify every flow (T246) | From M1a for each new flow; complete at T246 |
| LOG-2 | Ambiguous or encoded addresses are not recognised (glued to a dotted number or to letters, inside host names, percent-encoded) | Never pass client addresses to log calls; assess the remaining forms in the ASVS review | T249 |
| LOG-3 | A handler that a library adds after startup bypasses the formatter | Extend the guard test to WebSocket traffic and background jobs; decide whether to enforce it at run time | Before M2 |
| LOG-4 | Output before logging is configured is not formatted. A refused `OGK_DATA_KEYS` entry repeated its name, so key material pasted there would have been printed | **Addressed within the tested scope (T257, accepted):** entries are named by position, and tests check startup output from the first byte on the CLI and ASGI paths. Early output is still not formatted, and what the CLI or platform prints is outside the application | T257 |
| LOG-5 | `print` output bypasses the formatter (the `ogk` command line prints, including startup refusals) | Review what each call can print; add a lint rule that limits `print` to approved command-line output | M1a |
| LOG-6 | Platform and edge logs are outside the application, and their retention and deletion controls are unconfirmed | Confirm the plan, retention, and controls with the provider (needs owner approval); until then synthetic data only | Before cloud authentication or real data |
| LOG-7 | A structured field that contains itself raises `RecursionError` to the caller; nothing is written (this behaviour predates the privacy fix) | Bound the recursion and write a fixed notice | M-S |

## Device credentials

Research R-10; FR-022.

- Only hashes are stored: SHA-256 of each token and HMAC of each pairing code and fingerprint.
- **Refresh reuse revokes the device.** Every refresh rotates the token. Presenting an already
  used refresh token (outside the 60-second retry grace for a lost response) revokes all of the
  device's credentials, moves an ACTIVE device to REVOKED, records a household audit entry with
  the device as actor, the request's address when one is known and origin `refresh-reuse`, plus a
  security event, and answers 401 `REFRESH_REUSED`. A request without a resolvable address is
  still revoked, never refused. The agent must be enrolled again.
- A refresh token presented for another device, or with another fingerprint, is refused with 401
  and a security event, and revokes nothing.
- **Revocation list.** A revoked credential is kept until 24 hours after it expires. Until then it
  is answered 403 `DEVICE_REVOKED`, not 401, so a revoked agent stops instead of retrying. An
  expired token is 401 even if it was also revoked.
- Refreshes are limited to 30 per 10 minutes per device, and enrollment attempts to 10 per
  10 minutes per client address.

## Policy signing and the device WebSocket

Research R-06, R-39, R-46; FR-092 – FR-097.

- **Signed policies.** Every policy document a device receives is signed with Ed25519
  (`OGK_POLICY_SIGNING_KEY`, key id `OGK_POLICY_SIGNING_KEY_ID`). The agent verifies the signature
  over the exact bytes with the public key it pinned at enrollment (or shipped in the installer)
  before applying anything, and refuses an unknown key id, a document for another device or child,
  and any revision lower than or equal to the one it holds (anti-rollback). Offline it keeps
  enforcing its last valid signed policy.
- **Signing-key rotation.** Install the new key under a **new** key id and restart. Every ACTIVE
  device's effective revision rises by one at its next heartbeat or fetch, so the agent fetches the
  document signed with the new key; the agent must already trust the new public key (installer or
  an earlier pinned set). Never reuse a key id for another key. The private key is never logged,
  returned or written to the database.
- **WebSocket authentication.** `/api/v1/device/ws` accepts the device access token only in the
  `Authorization: Bearer` header; a token in the query string is refused, as are expired, invalid
  and revoked tokens (HTTP 401 with the code, before the upgrade). An open socket whose access
  token expires without `auth.refresh` is closed with `4401`; a second connection for the same
  device closes the older one with `4409`.
- **Revocation closes the socket.** Revoking or removing a device closes its socket at once with
  `4403` and refuses reconnection; no `policy.updated` reaches a revoked device, whatever order
  concurrent transactions commit in. Messages are posted only after the commit.
- **Limits.** Frames are capped at 64 KiB, 8 outgoing messages may wait per socket (a 9th closes
  it with `1011`), and more than 40 incoming messages in 10 seconds close it with `4429`.
- **Policy writes need a client address.** A policy change without a resolvable client address
  is refused with 503, so every parent change is audited with its source address.

## Key management

Keys are supplied through environment variables or Docker secrets, never committed:
`OGK_DATA_KEYS` and `OGK_ACTIVE_DATA_KEY_ID` (AES-256-GCM), `OGK_INDEX_KEY` (HMAC), and
`OGK_POLICY_SIGNING_KEY` (Ed25519, with `OGK_POLICY_SIGNING_KEY_ID`).

- **Data keys**: rotate them with `ogk keys reencrypt`. A retired data key stays decrypt-only while
  any append-only audit row still references it (`ogk keys status`).
- **TLS keys**: the server certificate key is pinned by agents through its SPKI SHA-256. Always
  ship agents with a backup pin before rotating the server key.

## Administrator trust boundary

Administrators provision parent accounts, reset a parent's temporary password (which ends all of
that parent's sessions) and list accounts. In v1 they cannot disable, re-enable or delete
accounts, or edit the classification dataset or the exempted resources: that administration is
deferred (User Story 12, out of v1 scope), and the dataset and exemptions change only with a
release. They cannot read household data or issue device commands through the application. Operators with direct host or database access are outside the application's trust
boundary.
