# Contract Pack v1: external sign-off

Sign-off by external teams is tracked here and is **separate from backend implementation
completion** (research R-35). A backend task being done never implies an external sign-off.

| Team | Scope reviewed | Status | Date | Notes |
|---|---|---|---|---|
| Windows agent | agent-sync-protocol, websocket-protocol, vectors, TLS pins, exemption baseline | **PENDING** | — | Must confirm canonical-JSON and signature verification against `vectors/` |
| Dashboard (parent UI) | openapi.yaml (parent and admin routes), examples | **PENDING** | — | — |
| Tray UI (child view) | openapi.yaml (`/child-view/**`), child-view token flow | **PENDING** | — | — |
| Project owner | Production exemption baseline content | **PENDING** | — | The current baseline uses placeholder reserved domains |

Update a row only when the external team has confirmed the review.
