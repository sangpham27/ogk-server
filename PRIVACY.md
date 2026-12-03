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
| household_audit_records.actor_user_id, occurred_at | Who made the change and when (FR-073a) | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.source_ip_enc | Source address of the change, encrypted with AES-GCM | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
| household_audit_records.previous_value, new_value | Which fields changed: the changed field names, each with `"[changed]"` in place of its value (email, display names, age band, time zone, password), plus the child profile's `version` and the account's `must_change_password` flag as stored. No other value is kept, so no child data survives a child deletion; a `CHILD_DELETED` record holds identifiers only | Lifetime of the parent account | Parent of that household only (read access planned with User Story 7); never child-view or admin |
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
| Sessions, credentials, enrollment codes | Expiry + 24 hours |
| Backups | 7 daily copies (deleted data can stay in backup files at rest for up to 7 days, but is never served again) |
