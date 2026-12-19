# Privacy: Data Inventory

OpenGuard Kids is a supportive parental-control platform, **not** covert surveillance software.
The backend collects only the data listed here. Every field states its purpose, retention period,
and who may view it (Constitution VII, spec FR-083).

**Never collected, stored, logged, or exposed**: keystrokes, screenshots, screen recordings, full
URLs, window titles, private messages, email contents, document contents. Activity data is never
sent to third-party services.

**Transparency**: a child can see the same activity information about themselves that their parent
can see, and the history of policies that apply to them.

Every stored column of the database is listed below; a test
(`tests/privacy/test_privacy_md_covers_schema.py`) fails if one is missing or a listed one does not
exist. Technical tables are listed too, with "no personal data" as their purpose.

## Field inventory

| Table.field | Purpose | Retention | Viewers |
|---|---|---|---|
| users.id, role, status, version, created_by_user_id, created_at, updated_at | The account (a parent, or an administrator created with `ogk admin create`) and its state. In v1 an account stays `ACTIVE` | Lifetime of the account; deleting an account is not available in v1 | The account holder |
| users.email_index, email_enc | The sign-in e-mail address, encrypted with AES-GCM, plus a keyed hash (HMAC) of it so sign-in can find the account without decrypting | Lifetime of the account | The account holder |
| users.display_name_enc | The name shown in the app, encrypted with AES-GCM | Lifetime of the account | The account holder |
| users.password_hash, must_change_password, temp_password_expires_at, password_changed_at | An Argon2id hash of the password (never the password), and whether a temporary password must be changed and until when | Lifetime of the account | System |
| users.failed_login_count, locked_until | The lockout after repeated failed sign-ins | Lifetime of the account; reset by a successful sign-in | System |
| sessions.id, user_id, token_hash, csrf_token_hash, expires_at, revoked_at, password_change_only, created_at, last_used_at | A browser sign-in session (12 hours at most, ended after 30 idle minutes). Only SHA-256 hashes of the session and CSRF tokens are stored, never the tokens | 24 hours after it expired or was revoked (`cleanup_auth`) | System |
| children.id, parent_id, version, created_at, updated_at | A child profile in a household | Until the parent deletes the child (see `children.deleted_at`) | Parent of that household |
| children.display_name_enc, age_band, time_zone | The child's nickname (encrypted with AES-GCM), age band and IANA time zone, which defines the child's local day. No birth date, photo, school or contact data (FR-013) | Until the child is deleted: the row is then **erased** at once in place: the name becomes the encryption of an empty string, the age band `AGE_6_11` and the time zone `UTC`, fixed placeholders that are the same for every deleted child | Parent of that household |
| children.deleted_at | When the parent deleted the child. Every household query skips a deleted child | The erased row is deleted by `purge_deleted_children` once no device row of the child remains (each device is revoked when it confirms the deletion or after 30 days, then purged 90 days later) | System |
| children.idempotency_key, request_hash | The parent client's `Idempotency-Key` and a SHA-256 hash of the request, so a retried creation creates one child | As the child row | System |
| household_audit_records.id, parent_id, seq, prev_hash, record_hash | Household and tamper-evident chain order (FR-074) | Lifetime of the parent account | System |
| household_audit_records.action, target_type, target_id | What changed (password, parent profile, child created, updated, or deleted) and which record, by identifier only | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.actor_type, actor_user_id, actor_device_id, occurred_at | Who made the change and when (FR-073a, FR-022a): the parent (`PARENT`, their user id), a device enrolling itself (`DEVICE`, the device id), or the server (`SYSTEM`, no id: the revocation after refresh-token reuse, a background job, or a deletion re-applied at start) | Lifetime of the parent account; a device id stays after the device is purged, as an identifier only | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.hash_version | Which hash formula protects the entry: 1 for entries from before the device release, 2 (with the actor fields) for entries from the device release, 3 (with the origin fields) for every newer one (R-14) | Lifetime of the parent account | System |
| household_audit_records.origin, origin_run_at | For a `SYSTEM` entry, which migration or job wrote it and when that run started; `refresh-reuse` for the revocation after refresh-token reuse; `startup:replay` for a deletion re-applied from the deletion journal at start. Empty for every other entry | Lifetime of the parent account | System |
| household_audit_records.source_ip_enc | Source address of the change (for a device enrollment, the enrolling computer's request), encrypted with AES-GCM. A `SYSTEM` entry has none | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.previous_value, new_value | Which fields changed: the changed field names, each with `"[changed]"` in place of its value (email, display names, age band, time zone, password), plus the child profile's `version` and the account's `must_change_password` flag as stored. No other value is kept, so no child data survives a child deletion; a `CHILD_DELETED` record holds identifiers only | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records (device entries) | Pairing code issued, device enrolled, renamed, revoked, removed: status before and after, the consent text version at enrollment, `"consent": "WITHDRAWN"` on removal. Device names appear only as `"[changed]"`; no pairing code, fingerprint or token is ever recorded | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records (`COMMAND_ISSUED` entries) | Each remote command a parent issues (User Story 6): actor `PARENT` with the parent's user id and encrypted source address, target the device, values `{command_id, type}` only. A command that cannot be audited with an address is refused (503). Status changes after the issue (delivery, results, expiry, supersession, closure on revoke) are kept on the command row, not audited | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records (deletion entries) | A parent's deletion request (`ACTIVITY_DELETION_REQUESTED`: identifiers and the range only) and a child deletion (`CHILD_DELETED`: identifiers only), each with the parent's encrypted source address; a request without a resolvable address is refused (503). A deleted child's device revoked by its own confirmation is recorded with actor `DEVICE` and its address, after 30 days without confirmation with actor `SYSTEM` (origin `job:revoke_deleted_child_devices`, no address). A deletion re-applied from the deletion journal at start is recorded once with actor `SYSTEM`, origin `startup:replay` and no address | Lifetime of the parent account | Parent of that household only; never child-view or admin |
| household_audit_records (`CHILD_REQUEST_APPROVED` and `CHILD_REQUEST_REJECTED` entries) | A parent's decision on a child's request (User Story 10): actor `PARENT` with the parent's user id and encrypted source address, target the child, values `{request_id, type, command_id}` only (`command_id` only for an approved extra-time request). **Neither the parent's note nor the reported website is copied into the audit**: they stay only with the request and go with it. A decision that cannot be audited with an address is refused (503). A child's submission is not an audited change: the request itself is its record | Lifetime of the parent account | Parent of that household only; never child-view or admin |
| enrollment_codes.id, code_hash, parent_id, child_id, created_at, expires_at, consumed_at, consumed_device_id, revoked_at | A one-time pairing code (10 minutes) for one child. Only a keyed hash (HMAC) of the code is stored, never the code. Deleting the child revokes its unused codes at once | 24 hours after it expired or was used | System |
| enrollment_codes.consent_text_version, consent_at | The parent's consent, given when requesting the code (FR-016a) | As the code; the device keeps its own copy | System |
| devices.id, parent_id, child_id, status, enrolled_at, revoked_at, removed_at, version | The child's enrolled computer and its state (`ACTIVE`, `DELETION_PENDING` while its deleted child's data is being deleted on it, `REVOKED`, `REMOVED`) | ACTIVE: while enrolled. REVOKED or REMOVED: deleted 90 days after the change (`purge_removed_devices`, FR-021a), together with its daily usage, activity events, sync records and remote commands; it waits only while its credentials are still on the revocation list or other data (deletion requests, child requests) refers to it. Revoking or removing a device closes its open commands at once (`EXPIRED`, never delivered) | Parent of that household |
| devices.name, agent_version, os_version | The computer's display name and software versions, so the parent can recognise it | As the device row | Parent of that household |
| devices.fingerprint_hmac | Keyed hash (HMAC) of the computer's fingerprint: one active enrollment per computer, and token binding. The fingerprint itself is never stored | As the device row | System |
| devices.consent_by_user_id, consent_at, consent_text_version | The consent record: who consented, when, and to which consent text version (FR-016a). **Removing the device withdraws the consent**: `removed_at` is set and a `DEVICE_REMOVED` audit entry records `"consent": "WITHDRAWN"`; the device can never be used again, and enrolling the same computer creates a new device with a new consent | As the device row; the audit entry stays for the lifetime of the parent account | Parent of that household |
| devices.command_seq | The last number given to one of the device's remote commands (User Story 6) | As the device row | System |
| remote_commands.id, parent_id, device_id, type, grant_minutes, seq, origin, issued_by_user_id, created_at, expires_at | A remote command a parent sent to one of their devices (User Story 6): `LOCK`, `UNLOCK` or `GRANT_EXTRA_TIME` (always 15 minutes), its number in the device's order, who issued it (`PARENT`), and when it expires (10 minutes for a lock or unlock; the next local midnight in the child's time zone for a grant). Nothing in it names or describes the child's activity | 90 days after it reached a terminal state (`retention_operational`, every 24 hours), or with its device when the device is purged; a deleted child's devices' commands are deleted with the child's data | Parent of that household; the agent receives only the id, number, type, minutes and times, **never anything that names the parent** (FR-121) |
| remote_commands.status, delivered_at, acknowledged_at, completed_at, failure_code, closed_origin, superseded_by_id | Where the command is: `PENDING`, `DELIVERED`, `ACKNOWLEDGED`, then `EXECUTED`, `FAILED`, `EXPIRED` or `SUPERSEDED`, each step timed. A failure keeps **only a fixed reason code** (`EXPIRED_ON_DEVICE`, `SUPERSEDED_ON_DEVICE`, `ENFORCEMENT_ERROR`, `NOT_APPLICABLE`), never text from the agent. `closed_origin` says why it closed without running (expiry, a newer lock or unlock, the device revoked or removed) | As the command | Parent of that household |
| remote_commands.idempotency_key, request_hash | The parent client's `Idempotency-Key` and a SHA-256 hash of the request (device and type), so a retried request creates one command | As the command | System |
| remote_commands.child_request_id | For a 15-minute grant created by approving a child's extra-time request (origin `CHILD_REQUEST`), which request it came from; empty for every other command and once that request is deleted | As the command | Parent of that household; the child sees the grant's status on their own request |
| device_credentials.id, device_id, token_hash, kind, family_id, expires_at, used_at, rotation_key, replaced_by_id, issued_with_id, revoked_at | The device's access (15 minutes) and refresh (90 days) tokens. Only a SHA-256 hash of each token is stored, never the token | 24 hours after it expired, **even if revoked**: until then a revoked token is answered 403 (revocation list, FR-022) | System |
| device_status.device_id, last_heartbeat_at, reported_state, applied_effective_revision, reported_at | Whether the device is online (a heartbeat in the last 180 seconds) and which policy it applied | As the device row | Parent of that household |
| device_daily_usage.device_id, child_id, local_date, used_sec, updated_at | Screen time used per day, **per device**: one row per device and local day of the child's time zone (a child with two computers has two rows for a day). The heartbeat reports today and up to 7 earlier days; a value never goes down. Which day is "today" follows the child's current time zone | 90 days: a day's row is deleted by `retention_activity` once that day ended more than 90 days ago in every time zone (about one extra day: the job compares with today's date in UTC minus 91 days). Earlier on parent-requested deletion (see "Deleting data" for the deletion day); a revoked or removed device's usage is deleted with the device, 90 days after the change; a deleted child's usage is deleted at once, today's included | Parent of that household (device view); the child sees their own usage in the child view |
| policies.id, parent_id, child_id, scope, device_id, current_version, retired_at, updated_at | Which policy governs a child (scope `CHILD`) or one device (scope `DEVICE`, an override) and its current version | Lifetime of the parent account; a deleted child's policies and their versions are deleted with the child's data (the policy history keeps its records, see `policy_audit_records`); an override is retired when removed | Parent of that household; the child sees the policy governing their device |
| policy_versions.id, policy_id, version, weekday_quota_min, weekend_quota_min, schedule_slots, safesearch_enabled, content_hash, created_by_user_id, created_at | Each published version of a policy, immutable: screen-time quotas, the weekly schedule, SafeSearch, its content hash, author and time | Lifetime of the parent account, or until the child is deleted | Parent of that household; the child sees the rules that apply to them |
| policy_app_rules.id, policy_version_id, action, match_type, value, reason | Apps the parent blocked or allowed, with the parent's reason. Rules name apps chosen by the parent, never anything the child used | Lifetime of the parent account, or until the child is deleted | Parent of that household; the child sees the rules that apply to them |
| policy_domain_rules.id, policy_version_id, action, domain, include_subdomains, reason | Websites the parent blocked or allowed, with the parent's reason. Rules name websites chosen by the parent, never anything the child visited | Lifetime of the parent account, or until the child is deleted | Parent of that household; the child sees the rules that apply to them |
| policy_category_settings.policy_version_id, category_code, action | Which website categories the version blocks or allows | Lifetime of the parent account, or until the child is deleted | Parent of that household; the child sees the rules that apply to them |
| device_policy_state.device_id, policy_id, policy_version, effective_revision, classification_revision, exemption_revision, compiled_revision, compiled_document, signature, signing_key_id, updated_at | The signed policy document the device must enforce and its revision, so an agent never applies an older one (FR-097). Holds no data beyond the policy itself, the child's time zone and the exempted resources | As the device row; deleted with a deleted child's policies | System; the device fetches its own document |
| policy_audit_records.id, parent_id, seq, child_id, policy_id, device_id, action, policy_version, occurred_at, previous_value, new_value, prev_hash, record_hash, hash_version, created_at | Tamper-evident history of the child's policies: created, published, override created or removed (FR-075, FR-091). `previous_value` and `new_value` hold the policy content before and after, which is the parent's own settings, not activity | Lifetime of the parent account, **also after the child is deleted**; no job ever deletes these records (User Story 7) | Parent of that household, per child, including the overrides of the child's devices; **the child sees the history of their own policies** (child view): the same records, order and content as the parent, the source address included (Contract Pack v1.6.0); an administrator's identity is anonymised |
| policy_audit_records.actor_user_id, actor_role, source_ip_enc | Who changed the policy (`PARENT`, `ADMIN` or `SYSTEM`) and the source address of a parent's or administrator's change, encrypted with AES-GCM. A policy change without a resolvable client address is refused (503), so a `PARENT` record always has one | Lifetime of the parent account | Parent of that household and the child (child view), both with the address of a parent's change (Contract Pack v1.6.0); `SYSTEM` records have none |
| policy_audit_records.origin, origin_run_at (the backfill `SYSTEM` record) | Upgrading to the policy release gave every existing child without a policy the default policy, version 1, and wrote one `POLICY_CREATED` record per child with actor `SYSTEM`, no user, no address, origin `migration:0005_policies` and the time the upgrade started. No other data about the child is read or written | Lifetime of the parent account | Parent of that household; the child sees it in their policy history |
| domain_categories.code, label | No personal data: the website categories | Until changed by an administrator or a later dataset release | Administrators manage them; every device receives the category lists in its policy |
| domain_classifications.domain, category_code, updated_by_user_id, updated_at | No personal data: the classification dataset, **domain names and their category only** (no household, child, device or browsing data; shipped in `data/classification/v1/`, reviewed by the project team before release and loaded by migration 0006) | Until changed by an administrator or a later dataset release | Administrators manage it; every device receives it in its policy |
| exempted_resources.id, kind, value, include_subdomains, purpose, label, created_by_user_id | No personal data: the websites that are never blocked, such as emergency and school services | Until changed by an administrator or a later dataset release | Administrators manage them; every device receives them; the child sees them (label and purpose) in the child view |
| system_revisions.name, revision | No personal data: revision counters of the shared reference data | Kept | System |
| policy_audit_records (the `DATASET_CHANGED` `SYSTEM` record) | A dataset release (migration 0006 for dataset v1) writes **one record per child policy that had a device raised**: actor `SYSTEM`, no user, no address, no policy version, origin `migration:0006_seed_classification` and the time the upgrade started; `new_value` holds the dataset name, the versions before and after, the numbers of domains added, removed and changed, and the new revision of each raised device. No child activity is read or written | Lifetime of the parent account | Parent of that household; the child sees it in their policy history; a `SYSTEM` record has no address |
| activity_events.id, ts, device_id, child_id, type, duration_sec, policy_id | What the agent reports, and **only these seven fields** (FR-049): when, which device and child, the event type (app started or stopped, website looked up, app or website blocked, quota warning, locked, unlock requested, override granted), how long an app ran, and which policy applied. Anything else in an event (a window title, a URL or path, keystrokes, screenshots, file names, messages, any other key) makes the server reject that event: it is **never stored and never logged**. Events never change screen time, quotas or policies | 90 days after `ts`: deleted every hour by `retention_activity`, or with the device when it is purged, or on parent-requested deletion; a deleted child's events at once | Nobody yet: the reports (User Story 11) will show them to the parent of that household, and the child view will show the child their own (transparency) |
| activity_events.subject_enc, subject_index | The event's subject: an executable name (`game.exe`) or a registrable domain (`example.org`), never a path, a URL or a title (Contract Pack v1.4.1). Stored encrypted with AES-GCM (`subject_enc`), plus a keyed hash (HMAC-SHA256 with the index key, domain-separated from every other index) so reports can group equal subjects without decrypting (`subject_index`). Both empty for an event without a subject | As the event | As the event; only the rows a report shows are decrypted |
| event_sync_records.device_id, event_id, outcome, event_ts, activity_event_id, received_at | The agent's event id and whether the event was stored (`ACCEPTED`) or was already older than 90 days (`DISCARDED`), so a resent event is answered `DUPLICATE` and never stored twice (FR-052). Holds no event content | 90 days after the event's time (`retention_activity`), or with the device | System |
| security_events.id, type, user_id, device_id, occurred_at, source_ip_enc, reason_code, created_at | Security-relevant events, append-only and kept apart from the audit records: sign-in succeeded or failed, logout, lockout, an inactive account, password changes, rate limiting, pairing codes and enrollment, refresh-token failures and reuse, late command results, and **a parent's revoke (`DEVICE_REVOKED`) and removal (`DEVICE_REMOVED`) of a device** (User Story 7, reason code `PARENT`; reason code `CHILD_DELETED` when a deleted child's device is revoked). The user and device by id only (`user_id` is empty for an unknown e-mail, which is never stored), a reason code, and the source address encrypted with AES-GCM. Never a password, a token, a cookie or a CSRF token | 365 days: deleted automatically every 24 hours by `retention_security`; until then the database refuses to delete or change them, except clearing the user or device id when that record is purged | Nobody in v1: there is no read route (administrators, User Story 12); **never shown to the child** |
| admin_audit_records.id, actor_user_id, action, target_type, target_id, occurred_at, source_ip_enc, previous_value, new_value, prev_hash, record_hash, created_at | Accountability of administrator actions: which administrator did what to which record and when, from which address (encrypted with AES-GCM), in one tamper-evident hash chain | 365 days; automatic deletion is added with the administration features (User Story 12); no record reaches 365 days before December 2027 | Administrators only; no read route in v1 |
| data_deletion_requests.id, parent_id, child_id, scope, range_start, range_end, requested_by_user_id, created_at | A parent's deletion request: the child's activity data (`ACTIVITY`, all of it or a time range) or the whole child (`CHILD`). Identifiers and the range only; it has no link to the child row, so it outlives a purged child | 90 days after the request is `COMPLETED` and every instruction is closed (`retention_privacy`, every 24 hours) | Parent of that household |
| data_deletion_requests.server_status, server_completed_at, journal_seq | Whether the server's own deletion is done (`IN_PROGRESS`, `COMPLETED`) and the number of the request's line in the deletion journal | As the request | Parent of that household (the status); System |
| data_deletion_requests.idempotency_key, request_hash | The parent client's `Idempotency-Key` and a SHA-256 hash of the request, so a retried request creates one deletion | As the request | System |
| device_deletion_instructions.id, deletion_request_id, device_id, status, delivered_at, confirmed_at, closed_at | The instruction to each of the child's computers to delete its own copy (cached events, usage, policy), and where it is: `PENDING`, `DELIVERED`, `CONFIRMED` (only when the agent confirms, at the server's time; the agent's own time is checked, not stored) or `UNCONFIRMABLE` (the device was revoked or removed first) | With its request | Parent of that household; each device receives only its own instructions |
| deletion_tombstones.id, deletion_request_id, child_id, range_start, range_end, end_local_date, end_day_cleared_at, created_at | A marker of a deleted range, so data an agent sends again later is discarded and never comes back (events are answered `DISCARDED`, usage reports for deleted days are ignored). Holds no activity content | Until `range_end` + 90 days (`retention_privacy`), independently of its request | System |
| deletion_journal_state.id, applied_seq | No personal data: the highest deletion-journal line this database has applied (one row) | Kept; a restored database carries its backup's value | System |
| child_requests.id, parent_id, child_id, device_id, type, status, created_at | A child's request from the child view of one of their computers (User Story 10): more time (`ADDITIONAL_TIME`), or a report of a website (`BLOCKED_SITE`) or an application (`BLOCKED_APP`) they believe was blocked by mistake, which computer it came from, when, and where it stands (`PENDING`, `APPROVED`, `REJECTED`, `EXPIRED`). **The child sends no free text** | A pending request expires after 30 days (`expire_child_requests`); deleted 90 days after its resolution or expiry (`retention_operational`, every 24 hours), or at once with the child's data when the child is deleted (`privacy_deletions`); an activity-data deletion keeps it | Parent of that household; the child sees their own requests in the child view |
| child_requests.domain | For a website report only, the website's **registrable domain** (`m.youtube.com` is stored as `youtube.com`); never a full address, a path or a query | As the request | Parent of that household and the child |
| child_requests.executable | For an application report only, the program's **file name** as application rules name it (for example `scratch.exe`); never a folder path, a window title or what the program shows | As the request | Parent of that household and the child |
| child_requests.decided_by_user_id, decided_at, decision_note | Which parent decided and when (for an expired request, the expiry time), and the parent's optional note to the child (1 - 200 characters). Parents are advised to keep notes free of personal data | As the request; the note is never copied elsewhere | Parent of that household; the child sees the decision time and the note |
| child_requests.idempotency_key, request_hash | The child view's `Idempotency-Key` and a SHA-256 hash of the request, so a retried submission creates one request; no personal data | As the request | System |
| job_leases.name, owner, lease_until | No personal data: which background job runs now, so two runs never overlap | Kept, one row per job | System |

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
  an event type or an address. The deletion jobs (User Story 8) do the same: `retention_activity`
  adds the number of deleted usage days; `privacy_deletions`, `revoke_deleted_child_devices`,
  `purge_deleted_children` and the start-up replay of the deletion journal write an entry with
  their counts only when they changed something; `retention_privacy` writes one per run with the
  numbers of deleted tombstones and requests and pruned journal lines. None of them names a
  request, child, device or parent.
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
| Device daily usage | 90 days: deleted once the day ended more than 90 days ago in every time zone (about one extra day; `retention_activity`, every hour), or until parent-requested deletion |
| Policies and policy versions | Lifetime of the parent account; a deleted child's policies, their versions and rules are deleted with the child's data (`privacy_deletions`) |
| Policy audit (the policy history) | Lifetime of the parent account, also after the child is deleted |
| Household audit (account and child-profile changes, values recorded only as "changed") | Lifetime of the parent account |
| Deleted child profile (erased at once: empty name, placeholder age band `AGE_6_11` and time zone `UTC`) | Until no device row of the child remains: each device is revoked when it confirms or after 30 days, then purged 90 days later (`purge_deleted_children`, every hour) |
| Administrative audit | 365 days; automatic deletion is added with the administration features (User Story 12); no record reaches 365 days before December 2027 |
| Security events | 365 days (`retention_security`, every 24 hours) |
| Remote commands | 90 days after reaching a terminal state (`retention_operational`, every 24 hours); open commands of a revoked or removed device are closed at once; a purged device's commands are deleted with it |
| Child requests | Pending requests expire after 30 days (`expire_child_requests`, every hour); deleted 90 days after resolution or expiry (`retention_operational`, every 24 hours), or at once when the child is deleted (`privacy_deletions`); an activity-data deletion keeps them |
| Deletion requests and instructions | 90 days after the request completed and every instruction closed (`retention_privacy`, every 24 hours) |
| Deletion tombstones | Until `range_end` + 90 days (`retention_privacy`) |
| Deletion journal (file outside the database) | 30 days (`retention_privacy`) |
| Sessions | Expiry or revocation + 24 hours |
| Device credentials | Expiry + 24 hours, including revoked ones (revocation list) |
| Pairing codes | Expiry or use + 24 hours |
| Devices (revoked or removed) | 90 days after revocation or removal, with their daily usage, activity events, sync records and remote commands; the device waits while its credentials are on the revocation list or other data refers to it; an active device is kept while enrolled |
| Backups | 7 daily copies (deleted data can stay in backup files at rest for up to 7 days, but is never served again: the deletion journal is re-applied at every start) |

## Files outside the database

- **The deletion journal** (`<OGK_DATA_DIR>/journal/deletions.jsonl`, readable by the service
  user only): one line per deletion with identifiers, the range and timestamps only (sequence
  number, scope, request, parent and child ids, range start and end, the deletion day, creation
  time), never activity content, a name or an address. It is written before a deletion request is
  answered and re-applied at every start before the service reports ready, so restoring a backup
  never brings deleted data back. It is kept 30 days (`retention_privacy`), which covers every
  backup (7 days); a database older than the journal covers is refused at start. It lives outside
  the database file and is not part of the database backups. Viewers: the operator only.

## Deleting data

- **What a parent can delete in v1** (User Story 8): a child's activity data (all, or a time
  range), and a whole child. An activity deletion deletes the child's events in the range and the
  usage of every day in it at once. A child deletion erases the child's profile at once (empty
  name, placeholder age band `AGE_6_11` and time zone `UTC`), deletes all of the child's events,
  usage (today's included), policies and the commands of its devices, and the erased row itself
  once no device of the child remains. Each of the child's computers gets an instruction to delete
  its own copy and confirms it; a deleted child's computer is revoked when it confirms, or after
  30 days without confirming.
- **The deletion day**: for an activity deletion, the child's local day that contains the end of
  the range is the deletion day. Today's usage on that day keeps counting toward today's quota
  while that day lasts, so a deletion is not a way around a time limit; when the day ends its
  usage is deleted and every later report for it is discarded (FR-127). Data that an agent sends
  again for a deleted range is discarded and never stored.
- **Rule reasons stay in the policy history**: the reason a parent types for a blocked or allowed
  app or website is part of the policy, and the policy history (`policy_audit_records`, whose
  values hold each version's content) keeps it for the lifetime of the parent account, also
  after the rule is changed and after the child is deleted (FR-076a). A deleted child's policy
  rows, versions and rules themselves are deleted; only the history records stay. **Keep rule reasons free of personal data** (no names, no details about the child).
- **Deleting the parent account is not available in v1.** There is no account purge: the parent
  account, its household audit history and its policy history are kept for as long as the
  account exists. Account deletion is future work (it was part of the deferred administration
  story). Where this table says "Lifetime of the parent account", that lifetime has no end in v1
  other than deleting each child.
- **Administrative audit records** are kept 365 days; the deletion job that enforces it is
  scheduled with the audit history work (User Story 7). Until then nothing deletes them.
