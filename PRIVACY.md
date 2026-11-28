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
| *(filled in as each table is implemented)* | | | |

## Retention summary

| Data | Retention |
|---|---|
| Activity events | 90 days, or until parent-requested deletion |
| Device daily usage | 90 days, or until parent-requested deletion |
| Policy versions and policy audit | Lifetime of the parent account |
| Administrative audit | 365 days |
| Security events | 365 days |
| Remote commands | 90 days after reaching a terminal state |
| Child requests | Pending requests expire after 30 days; deleted 90 days after resolution or expiry |
| Deletion requests and instructions | 90 days after all instructions are terminal |
| Deletion tombstones | Until `range_end` + 90 days |
| Sessions, credentials, enrollment codes | Expiry + 24 hours |
| Backups | 7 daily copies (deleted data can stay in backup files at rest for up to 7 days, but is never served again) |
