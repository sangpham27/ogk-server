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
| household_audit_records.hash_version | Which hash formula protects the entry: 1 for entries from before the device release, 2 (with the actor fields) for entries from the device release, 3 (with the origin fields) for every newer one (R-14) | Lifetime of the parent account | System |
| household_audit_records.origin, origin_run_at | For a `SYSTEM` entry, which migration or job wrote it and when that run started; `refresh-reuse` for the revocation after refresh-token reuse. Empty for every other entry | Lifetime of the parent account | System |
| household_audit_records.source_ip_enc | Source address of the change (for a device enrollment, the enrolling computer's request), encrypted with AES-GCM. A `SYSTEM` entry has none | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.previous_value, new_value | Which fields changed: the changed field names, each with `"[changed]"` in place of its value (email, display names, age band, time zone, password), plus the child profile's `version` and the account's `must_change_password` flag as stored. No other value is kept, so no child data survives a child deletion; a `CHILD_DELETED` record holds identifiers only | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records (device entries) | Pairing code issued, device enrolled, renamed, revoked, removed: status before and after, the consent text version at enrollment, `"consent": "WITHDRAWN"` on removal. Device names appear only as `"[changed]"`; no pairing code, fingerprint or token is ever recorded | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records (`COMMAND_ISSUED` entries) | Each remote command a parent issues (User Story 6): actor `PARENT` with the parent's user id and encrypted source address, target the device, values `{command_id, type}` only. A command that cannot be audited with an address is refused (503). Status changes after the issue (delivery, results, expiry, supersession, closure on revoke) are kept on the command row, not audited | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| enrollment_codes.code_hash, parent_id, child_id, created_at, expires_at, consumed_at, consumed_device_id, revoked_at | A one-time pairing code (10 minutes) for one child. Only a keyed hash (HMAC) of the code is stored, never the code | 24 hours after it expired or was used | System |
| enrollment_codes.consent_text_version, consent_at | The parent's consent, given when requesting the code (FR-016a) | As the code; the device keeps its own copy | System |
| devices.id, parent_id, child_id, status, enrolled_at, revoked_at, removed_at, version | The child's enrolled computer and its state (ACTIVE, REVOKED, REMOVED) | ACTIVE: while enrolled. REVOKED or REMOVED: deleted 90 days after the change (`purge_removed_devices`, FR-021a), together with its daily usage, activity events, sync records and remote commands; it waits only while its credentials are still on the revocation list or other data (deletion requests, child requests) refers to it. Revoking or removing a device closes its open commands at once (`EXPIRED`, never delivered) | Parent of that household |
| devices.name, agent_version, os_version | The computer's display name and software versions, so the parent can recognise it | As the device row | Parent of that household |
| devices.fingerprint_hmac | Keyed hash (HMAC) of the computer's fingerprint: one active enrollment per computer, and token binding. The fingerprint itself is never stored | As the device row | System |
| devices.consent_by_user_id, consent_at, consent_text_version | The consent record: who consented, when, and to which consent text version (FR-016a). **Removing the device withdraws the consent**: `removed_at` is set and a `DEVICE_REMOVED` audit entry records `"consent": "WITHDRAWN"`; the device can never be used again, and enrolling the same computer creates a new device with a new consent | As the device row; the audit entry stays for the lifetime of the parent account | Parent of that household |
| devices.command_seq | The last number given to one of the device's remote commands (User Story 6) | As the device row | System |
| remote_commands.id, parent_id, device_id, type, grant_minutes, seq, origin, issued_by_user_id, created_at, expires_at | A remote command a parent sent to one of their devices (User Story 6): `LOCK`, `UNLOCK` or `GRANT_EXTRA_TIME` (always 15 minutes), its number in the device's order, who issued it (`PARENT`), and when it expires (10 minutes for a lock or unlock; the next local midnight in the child's time zone for a grant). Nothing in it names or describes the child's activity | 90 days after it reached a terminal state (`retention_operational`, every 24 hours), or with its device when the device is purged | Parent of that household; the agent receives only the id, number, type, minutes and times, **never anything that names the parent** (FR-121) |
| remote_commands.status, delivered_at, acknowledged_at, completed_at, failure_code, closed_origin, superseded_by_id | Where the command is: `PENDING`, `DELIVERED`, `ACKNOWLEDGED`, then `EXECUTED`, `FAILED`, `EXPIRED` or `SUPERSEDED`, each step timed. A failure keeps **only a fixed reason code** (`EXPIRED_ON_DEVICE`, `SUPERSEDED_ON_DEVICE`, `ENFORCEMENT_ERROR`, `NOT_APPLICABLE`), never text from the agent. `closed_origin` says why it closed without running (expiry, a newer lock or unlock, the device revoked or removed) | As the command | Parent of that household |
| remote_commands.idempotency_key, request_hash | The parent client's `Idempotency-Key` and a SHA-256 hash of the request (device and type), so a retried request creates one command | As the command | System |
| device_credentials.token_hash, kind, family_id, expires_at, used_at, rotation_key, replaced_by_id, issued_with_id, revoked_at | The device's access (15 minutes) and refresh (90 days) tokens. Only a SHA-256 hash of each token is stored, never the token | 24 hours after it expired, **even if revoked**: until then a revoked token is answered 403 (revocation list, FR-022) | System |
| device_status.last_heartbeat_at, reported_state, applied_effective_revision, reported_at | Whether the device is online (a heartbeat in the last 180 seconds) and which policy it applied | As the device row | Parent of that household |
| device_daily_usage.device_id, child_id, local_date, used_sec, updated_at | Screen time used per day, **per device**: one row per device and local day of the child's time zone (a child with two computers has two rows for a day). The heartbeat reports today and up to 7 earlier days; a value never goes down. Which day is "today" follows the child's current time zone | 90 days, or until parent-requested deletion (the scheduled deletion of an active device's old usage arrives with User Story 8); a revoked or removed device's usage is deleted with the device, 90 days after the change | Parent of that household (device view); the child sees their own usage in the child view |
| policies.id, parent_id, child_id, scope, device_id, current_version, retired_at, updated_at | Which policy governs a child (scope `CHILD`) or one device (scope `DEVICE`, an override) and its current version | Lifetime of the parent account; a child's policy goes with the child, an override is retired when removed | Parent of that household; the child sees the policy governing their device |
| policy_versions (quotas, schedule, SafeSearch, content hash, author, time) and policy_app_rules, policy_domain_rules, policy_category_settings (action, match, value or domain, reason, category) | Each published version of a policy, immutable: screen-time quotas, the weekly schedule, SafeSearch, blocked or allowed apps and websites with the parent's reason, category settings. Rules name apps and websites chosen by the parent, never anything the child visited | Lifetime of the parent account | Parent of that household; the child sees the rules that apply to them |
| device_policy_state (policy, version, effective and input revisions, compiled document, signature, signing key id, updated_at) | The signed policy document the device must enforce and its revision, so an agent never applies an older one (FR-097). Holds no data beyond the policy itself, the child's time zone and the exempted resources | As the device row | System; the device fetches its own document |
| policy_audit_records.parent_id, seq, child_id, policy_id, device_id, action, policy_version, occurred_at, prev_hash, record_hash, hash_version, created_at | Tamper-evident history of the child's policies: created, published, override created or removed (FR-075, FR-091). `previous_value` and `new_value` hold the policy content before and after, which is the parent's own settings, not activity | Lifetime of the parent account; no job ever deletes these records (User Story 7) | Parent of that household, per child, including the overrides of the child's devices; **the child sees the history of their own policies** (child view): the same records, order and content as the parent, the source address included (Contract Pack v1.6.0); an administrator's identity is anonymised |
| policy_audit_records.actor_user_id, actor_role, source_ip_enc | Who changed the policy (`PARENT`, `ADMIN` or `SYSTEM`) and the source address of a parent's or administrator's change, encrypted with AES-GCM. A policy change without a resolvable client address is refused (503), so a `PARENT` record always has one | Lifetime of the parent account | Parent of that household and the child (child view), both with the address of a parent's change (Contract Pack v1.6.0); `SYSTEM` records have none |
| policy_audit_records.origin, origin_run_at (the backfill `SYSTEM` record) | Upgrading to the policy release gave every existing child without a policy the default policy, version 1, and wrote one `POLICY_CREATED` record per child with actor `SYSTEM`, no user, no address, origin `migration:0005_policies` and the time the upgrade started. No other data about the child is read or written | Lifetime of the parent account | Parent of that household; the child sees it in their policy history |
| domain_categories, domain_classifications, exempted_resources, system_revisions | Shared reference data and its revision counters: the website categories; the classification dataset, which holds **domain names and their category only** (no household, child, device or browsing data; shipped in `data/classification/v1/`, reviewed by the project team before release and loaded by migration 0006); and the websites that are never blocked, such as emergency and school services. No household data | Until changed by an administrator or a later dataset release | Administrators manage them; every device receives the exemptions and the category lists in its policy; the child sees the exemptions (label and purpose) in the child view |
| policy_audit_records (the `DATASET_CHANGED` `SYSTEM` record) | A dataset release (migration 0006 for dataset v1) writes **one record per child policy that had a device raised**: actor `SYSTEM`, no user, no address, no policy version, origin `migration:0006_seed_classification` and the time the upgrade started; `new_value` holds the dataset name, the versions before and after, the numbers of domains added, removed and changed, and the new revision of each raised device. No child activity is read or written | Lifetime of the parent account | Parent of that household; the child sees it in their policy history; a `SYSTEM` record has no address |
| activity_events.ts, device_id, child_id, type, duration_sec, policy_id | What the agent reports, and **only these seven fields** (FR-049): when, which device and child, the event type (app started or stopped, website looked up, app or website blocked, quota warning, locked, unlock requested, override granted), how long an app ran, and which policy applied. Anything else in an event (a window title, a URL or path, keystrokes, screenshots, file names, messages, any other key) makes the server reject that event: it is **never stored and never logged**. Events never change screen time, quotas or policies | 90 days after `ts`: deleted every hour by `retention_activity`, or with the device when it is purged, or on parent-requested deletion | Nobody yet: the reports (User Story 11) will show them to the parent of that household, and the child view will show the child their own (transparency) |
| activity_events.subject_enc, subject_index | The event's subject: an executable name (`game.exe`) or a registrable domain (`example.org`), never a path, a URL or a title (Contract Pack v1.4.1). Stored encrypted with AES-GCM (`subject_enc`), plus a keyed hash (HMAC-SHA256 with the index key, domain-separated from every other index) so reports can group equal subjects without decrypting (`subject_index`). Both empty for an event without a subject | As the event | As the event; only the rows a report shows are decrypted |
| event_sync_records.device_id, event_id, outcome, event_ts, activity_event_id, received_at | The agent's event id and whether the event was stored (`ACCEPTED`) or was already older than 90 days (`DISCARDED`), so a resent event is answered `DUPLICATE` and never stored twice (FR-052). Holds no event content | 90 days after the event's time (`retention_activity`), or with the device | System |
| security_events.id, type, user_id, device_id, occurred_at, source_ip_enc, reason_code, created_at | Security-relevant events, append-only and kept apart from the audit records: sign-in succeeded or failed, logout, lockout, an inactive account, password changes, rate limiting, pairing codes and enrollment, refresh-token failures and reuse, late command results, and **a parent's revoke (`DEVICE_REVOKED`) and removal (`DEVICE_REMOVED`) of a device** (User Story 7, reason code `PARENT`). The user and device by id only (`user_id` is empty for an unknown e-mail, which is never stored), a reason code, and the source address encrypted with AES-GCM. Never a password, a token, a cookie or a CSRF token | 365 days: deleted automatically every 24 hours by `retention_security`; until then the database refuses to delete or change them, except clearing the user or device id when that record is purged | Nobody in v1: there is no read route (administrators, User Story 12); **never shown to the child** |
| admin_audit_records.id, actor_user_id, action, target_type, target_id, occurred_at, source_ip_enc, previous_value, new_value, prev_hash, record_hash, created_at | Accountability of administrator actions: which administrator did what to which record and when, from which address (encrypted with AES-GCM), in one tamper-evident hash chain | 365 days; automatic deletion is added with the administration features (User Story 12); no record reaches 365 days before December 2027 | Administrators only; no read route in v1 |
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
- **Activity content is never logged**: no event subject, no rejected or prohibited field, no
  request body. An unexpected error while handling events keeps only the exception type, never
  its message or the request (research R-60). Each run of `retention_activity` and
  `purge_removed_devices` writes one log entry with the job, the run time and the numbers of
  deleted rows, and nothing else (research R-67). The same holds for `retention_operational`
  (deleted commands) and `expire_commands` (expired commands; it writes an entry only when it
  changed something): no device, command, child or parent is named. `retention_security` writes
  one entry per run with the run time and the number of deleted security events, never an id,
  an event type or an address.
- Source IP addresses in authorized security audit records are a separate matter: they are
  encrypted at rest and follow those records' access controls and retention.
- **The hosting platform and its network edge keep their own logs**, which this application cannot
  redact. On FastAPI Cloud staging only synthetic data is allowed
  ([staging guide](docs/deployment/fastapi-cloud.md)).

## Retention summary

| Data | Retention |
|---|---|
| Activity events | 90 days after the event's time (`retention_activity`, every hour), or until parent-requested deletion |
| Event sync records | 90 days after the event's time (`retention_activity`, every hour) |
| Device daily usage | 90 days, or until parent-requested deletion |
| Policy versions and policy audit | Lifetime of the parent account |
| Household audit (account and child-profile changes, values recorded only as "changed") | Lifetime of the parent account |
| Deleted child profile (name erased at once) | Until its devices are revoked or removed (at most 30 days) |
| Administrative audit | 365 days; automatic deletion is added with the administration features (User Story 12); no record reaches 365 days before December 2027 |
| Security events | 365 days (`retention_security`, every 24 hours) |
| Remote commands | 90 days after reaching a terminal state (`retention_operational`, every 24 hours); open commands of a revoked or removed device are closed at once; a purged device's commands are deleted with it |
| Child requests | Pending requests expire after 30 days; deleted 90 days after resolution or expiry |
| Deletion requests and instructions | 90 days after all instructions are terminal |
| Deletion tombstones | Until `range_end` + 90 days |
| Sessions | Expiry or revocation + 24 hours |
| Device credentials | Expiry + 24 hours, including revoked ones (revocation list) |
| Pairing codes | Expiry or use + 24 hours |
| Devices (revoked or removed) | 90 days after revocation or removal, with their daily usage, activity events, sync records and remote commands; the device waits while its credentials are on the revocation list or other data refers to it; an active device is kept while enrolled |
| Backups | 7 daily copies (deleted data can stay in backup files at rest for up to 7 days, but is never served again) |

## Deleting data

- **What a parent can delete in v1**: a child's activity data (all, or a date range), and a
  whole child, which erases the child's name at once and removes the child's data once its
  devices are revoked or removed (at most 30 days) (User Story 8, planned for v1 and not yet
  released).
- **Deleting the parent account is not available in v1.** There is no account purge: the parent
  account, its household audit history and its policy history are kept for as long as the
  account exists. Account deletion is future work (it was part of the deferred administration
  story). Where this table says "Lifetime of the parent account", that lifetime has no end in v1
  other than deleting each child.
- **Administrative audit records** are kept 365 days; the deletion job that enforces it is
  scheduled with the audit history work (User Story 7). Until then nothing deletes them.
