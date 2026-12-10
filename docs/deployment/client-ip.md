# Client IP addresses behind a reverse proxy

The server records the client IP in security events, admin audit records and household audit
records (FR-073a), and uses it for login rate limiting. A wrong address weakens all four. This page
explains where the address comes from and how to configure a proxy in front of the server.

## How the address is resolved

1. **The direct peer** is the TCP address of whatever connected to the server.
2. **`X-Forwarded-For` is honored only when that peer is listed in `OGK_TRUSTED_PROXIES`**
   (`src/ogk/platform/web/request_context.py`, `resolve_client_ip`). The rightmost entry that is
   not itself a trusted proxy is the client. A caller can't choose its address by adding entries
   at the front.
3. From any other peer, the forwarded header is **ignored** and the peer address is recorded.
4. A malformed header falls back to the peer. No peer gives no address: one is never invented.
   Every audited change, by a parent or an admin, is then refused with
   `503 CLIENT_ADDRESS_UNAVAILABLE` and nothing changes, rather than being recorded without an
   IP (research R-14). An admin's own password change writes no audit record and still works.
5. The `Forwarded` (RFC 7239), `X-Real-IP` and `CF-Connecting-IP` headers are never used.

`OGK_TRUSTED_PROXIES` takes single IP addresses, comma-separated. Wildcards and ranges are refused
at startup. The default is empty, which means no proxy is trusted.

## uvicorn's own proxy handling

uvicorn can rewrite the client address **before** the application sees it (`--proxy-headers`,
`--forwarded-allow-ips`, or the `FORWARDED_ALLOW_IPS` environment variable). The application
can't undo that rewrite.

- **`ogk serve`** (production) turns uvicorn's proxy handling on only when `OGK_TRUSTED_PROXIES`
  is set, and then trusts exactly that list (`src/ogk/cli.py`). With an empty list, uvicorn never
  rewrites the client. Both cases are tested in
  `tests/integration/platform/test_client_ip_proxy.py`.
- **Any other launcher** (`uvicorn ogk.main:app`, `fastapi run`, a platform runtime) uses
  uvicorn's defaults: proxy headers **on**, trusted for `127.0.0.1` and `::1`, or for whatever
  `FORWARDED_ALLOW_IPS` says. With `FORWARDED_ALLOW_IPS=*`, any caller can choose its recorded
  address. This is finding F-1 on cloud staging (see `fastapi-cloud.md`), where client addresses
  are therefore treated as unverified. The staging policy logs `client_ip_unverified` when it
  sees `*`.

Don't pass `--proxy-headers` or `--forwarded-allow-ips` by hand, and don't set
`FORWARDED_ALLOW_IPS`. Use `ogk serve` with `OGK_TRUSTED_PROXIES`.

Planned (task T268): in production, startup will warn when `FORWARDED_ALLOW_IPS` is set and
refuse to start when it is `*`.

## Deploying behind a proxy

1. Find the address the proxy connects **from**, as seen by the server (not its public address).
2. Set `OGK_TRUSTED_PROXIES` to that address. List every hop of a proxy chain.
3. Configure the proxy to **append** the client address to `X-Forwarded-For`, or to overwrite it.
   It must never pass a client-supplied value through as the only entry.
4. Make sure the server can't be reached except through the proxy (firewall or a private bind
   address). A peer that isn't a listed proxy is still served, with its own address recorded.
5. Check that clients are told apart, using the per-address sign-in limit (20 attempts in 15
   minutes, research R-09). From one client machine, send 20 sign-in attempts through the proxy
   with an e-mail address that has no account, so no real account is locked. The 21st attempt
   from that machine gets `429 RATE_LIMITED`. Then sign in from a second machine with a different
   address, also through the proxy: it must succeed. If it also gets `429`, the server sees every
   request as coming from the proxy, so recheck steps 1 to 3. Each attempt is recorded as a
   security event, and the first machine can sign in again after 15 minutes.

   Send all the attempts over **one connection** (HTTP keep-alive). A client behind a NAT with
   several outbound addresses (dual-WAN load balancing, a carrier NAT pool, some VPNs) can leave
   from a different address on each new connection. The server correctly counts each address
   separately, so such a machine can make more than 20 attempts in 15 minutes, and a check that
   opens a new connection per attempt can fail although the proxy is set up correctly. On the
   VPS deployment this happened, and a census of the recorded addresses showed two genuine
   public addresses and no forged one (docs/evidence/vps-us1.txt). There,
   `scripts/vps_ip_census.py` checks the recorded addresses directly, without printing them
   (vps.md step 11).

   The per-address limit only slows down a single source. It doesn't protect an account from an
   attacker with many addresses. The per-account lockout does that, whatever the number of
   addresses: 5 consecutive failures lock the account for 15 minutes, and a locked account gets
   the same `401 INVALID_CREDENTIALS` as a wrong password (research R-09).

   The addresses themselves are stored encrypted and are not written to the logs, so they can't
   be read today. A direct check, reading the latest `LOGIN_SUCCEEDED` event's address, becomes
   possible once the admin security-event listing exists (task T231).

With no proxy, leave `OGK_TRUSTED_PROXIES` empty.

**A CDN or other proxy in front of the trusted proxy is not supported.** On the VPS, nginx is the
first hop and overwrites `X-Forwarded-For` with the address that connected to it. Put a CDN in
front (for example a proxied DNS record) and that address is the CDN's: every client is recorded
in the audit and security events, and rate-limited, as the CDN. Point the public name
(`api.openguardkids.com`) straight at the server, DNS only.

## Policy writes and the device WebSocket

- **Policy writes are refused without a client address.** Publishing a child policy, setting or
  removing a device override answers `503 CLIENT_ADDRESS_UNAVAILABLE` when the client address
  cannot be resolved (for example a trusted proxy that sent no `X-Forwarded-For`). Nothing is
  written, so every policy audit record of a parent carries its source address (FR-075).
- **The WebSocket location keeps the address overwrite.** On the VPS, nginx serves
  `/api/v1/device/ws` from its own `location`, which includes the same shared header file as
  every other location (`deploy/vps/ogk-proxy-headers.conf`): `X-Forwarded-For` is overwritten
  with `$remote_addr`, and `Forwarded` and `X-Real-IP` are cleared. A location that sets any
  `proxy_set_header` without that include would stop inheriting it, so
  `tests/integration/platform/test_nginx_config.py` checks every location.
