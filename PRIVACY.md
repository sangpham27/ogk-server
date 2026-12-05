# Privacy: Data Inventory

OpenGuard Kids is a supportive parental-control platform, **not** covert surveillance software.
The backend collects only the data listed here. Every field states its purpose, retention period,
and who may view it (Constitution VII, spec FR-083).

**Never collected, stored, logged, or exposed**: keystrokes, screenshots, screen recordings, full
URLs, window titles, private messages, email contents, document contents. Activity data is never
sent to third-party services.

**Transparency**: a child can see the same activity information about themselves that their parent
can see, and the history of policies that apply to them.

> Status: skeleton. The table is completed from data-model.md §5 as each table is implemented. A
> test (`tests/privacy/test_privacy_md_covers_schema.py`) fails if any stored column is missing here.

## Field inventory

| Table.field | Purpose | Retention | Viewers |
|---|---|---|---|
| household_audit_records.parent_id, seq, prev_hash, record_hash | Household and tamper-evident chain order (FR-074) | Lifetime of the parent account | System |
| household_audit_records.action, target_type, target_id | What changed (password, parent profile, child created, updated, or deleted) and which record, by identifier only | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.actor_type, actor_user_id, actor_device_id, occurred_at | Who made the change and when (FR-073a, FR-022a): the parent (`PARENT`, their user id), a device enrolling itself (`DEVICE`, the device id), or the server (`SYSTEM`, no id; the revocation after refresh-token reuse) | Lifetime of the parent account; a device id stays after the device is purged, as an identifier only | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.hash_version | Which hash formula protects the entry: 1 for entries from before the device release, 2 (with the actor fields) for every newer one (R-14) | Lifetime of the parent account | System |
| household_audit_records.source_ip_enc | Source address of the change (for a device enrollment, the enrolling computer's request), encrypted with AES-GCM. A `SYSTEM` entry has none | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.previous_value, new_value | Which fields changed: the changed field names, each with `"[changed]"` in place of its value (email, display names, age band, time zone, password), plus the child profile's `version` and the account's `must_change_password` flag as stored. No other value is kept, so no child data survives a child deletion; a `CHILD_DELETED` record holds identifiers only | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records (device entries) | Pairing code issued, device enrolled, renamed, revoked, removed: status before and after, the consent text version at enrollment, `"consent": "WITHDRAWN"` on removal. Device names appear only as `"[changed]"`; no pairing code, fingerprint or token is ever recorded | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| enrollment_codes.code_hash, parent_id, child_id, created_at, expires_at, consumed_at, consumed_device_id, revoked_at | A one-time pairing code (10 minutes) for one child. Only a keyed hash (HMAC) of the code is stored, never the code | 24 hours after it expired or was used | System |
| enrollment_codes.consent_text_version, consent_at | The parent's consent, given when requesting the code (FR-016a) | As the code; the device keeps its own copy | System |
| devices.id, parent_id, child_id, status, enrolled_at, revoked_at, removed_at, version | The child's enrolled computer and its state (ACTIVE, REVOKED, REMOVED) | ACTIVE: while enrolled. REVOKED or REMOVED: deleted 90 days after the change, once no other data refers to it (`purge_removed_devices`, FR-021a) | Parent of that household |
| devices.name, agent_version, os_version | The computer's display name and software versions, so the parent can recognise it | As the device row | Parent of that household |
| devices.fingerprint_hmac | Keyed hash (HMAC) of the computer's fingerprint: one active enrollment per computer, and token binding. The fingerprint itself is never stored | As the device row | System |
| devices.consent_by_user_id, consent_at, consent_text_version | The consent record: who consented, when, and to which consent text version (FR-016a). **Removing the device withdraws the consent**: `removed_at` is set and a `DEVICE_REMOVED` audit entry records `"consent": "WITHDRAWN"`; the device can never be used again, and enrolling the same computer creates a new device with a new consent | As the device row; the audit entry stays for the lifetime of the parent account | Parent of that household |
| devices.command_seq | Order of remote commands (User Story 5) | As the device row | System |
| device_credentials.token_hash, kind, family_id, expires_at, used_at, rotation_key, replaced_by_id, issued_with_id, revoked_at | The device's access (15 minutes) and refresh (90 days) tokens. Only a SHA-256 hash of each token is stored, never the token | 24 hours after it expired, **even if revoked**: until then a revoked token is answered 403 (revocation list, FR-022) | System |
| device_status.last_heartbeat_at, reported_state, applied_effective_revision, reported_at | Whether the device is online (a heartbeat in the last 180 seconds) and which policy it applied | As the device row | Parent of that household |
| device_daily_usage.device_id, child_id, local_date, used_sec, updated_at | Screen time used per day | 90 days, or until parent-requested deletion; a removed device is never purged while it still has usage rows | Parent of that household; the child will see their own (child view, later in User Story 2) |
| *(other tables are filled in as each is implemented)* | | | |

## Operational logs

Operational logs are for running the service. They are separate from audit records, security
events, and activity data.

- **Client IP addresses are redacted**: public, private-network, and link-local. Loopback and
  unspecified server bind addresses may appear.
- Server log messages never include the client address.
- Passwords, tokens, cookies, and keys must not be logged. Recognised credential forms are also
  redacted as a safeguard. **This cannot detect every secret written as free text**
  (research R-15 lists the limits).
- Request ids and diagnostics such as method, path, status, and duration are kept.
- Source IP addresses in authorized security audit records are a separate matter: they are
  encrypted at rest and follow those records' access controls and retention.
- **The hosting platform and its network edge keep their own logs**, which this application cannot
  redact. On FastAPI Cloud staging only synthetic data is allowed
  ([staging guide](docs/deployment/fastapi-cloud.md)).

## Retention summary

| Data | Retention |
|---|---|
| Activity events | 90 days, or until parent-requested deletion |
| Device daily usage | 90 days, or until parent-requested deletion |
| Policy versions and policy audit | Lifetime of the parent account |
| Household audit (account and child-profile changes, values recorded only as "changed") | Lifetime of the parent account |
| Deleted child profile (name erased at once) | Until its devices are revoked or removed (at most 30 days) |
| Administrative audit | 365 days |
| Security events | 365 days |
| Remote commands | 90 days after reaching a terminal state |
| Child requests | Pending requests expire after 30 days; deleted 90 days after resolution or expiry |
| Deletion requests and instructions | 90 days after all instructions are terminal |
| Deletion tombstones | Until `range_end` + 90 days |
| Sessions | Expiry or revocation + 24 hours |
| Device credentials | Expiry + 24 hours, including revoked ones (revocation list) |
| Pairing codes | Expiry or use + 24 hours |
| Devices (revoked or removed) | 90 days after revocation or removal, once no other data refers to the device; an active device is kept while enrolled |
| Backups | 7 daily copies (deleted data can stay in backup files at rest for up to 7 days, but is never served again) |
