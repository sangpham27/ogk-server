# Single-VPS deployment (production-like, US1 – US8, US10, US11)

How to run `main` for User Story 1 on one small Ubuntu 24.04 server. This is a
**production-like test deployment with synthetic data only**. It is not a statement of production
readiness: see the production blockers in `fastapi-cloud.md` and `client-ip.md`.

`<host>` stands for the server's public DNS name in every command and file. Since 2026-12-10 the
public name is **`api.openguardkids.com`** (see "Changing the public host"); the files in the
repository keep the placeholder, and evidence files show `<host>`. The name must resolve straight
to the droplet: no CDN or other proxy in front of nginx (see "Client addresses").

Commands run as the sudo user (`ogkadmin`) unless marked *local* (your workstation, Git Bash).
Each numbered step is done only after it has been approved.

For the setup only, `ogkadmin` has password-free sudo through `/etc/sudoers.d/90-ogk-setup`, which
the operator creates and checks with `visudo -c`. Step 12 removes it, so sudo asks for a password
again.

## Layout

```
client ──https:443──▶ nginx (Let's Encrypt; X-Forwarded-For overwritten; hashing limits;
                        │      device WebSocket upgraded on 443 as well)
                        └─https──▶ 127.0.0.1:8443  ogk serve (1 worker, user ogk, own loopback TLS)
                                                     └─ /var/lib/ogk/ogk.sqlite3
```

| Path | Owner, mode | Contents |
|---|---|---|
| `/opt/ogk/releases/<rev>/` | root, 755 | Source archive of one commit, plus its `venv/` |
| `/opt/ogk/current` | root | Symlink to the running release |
| `/etc/ogk/` | root:ogk, 750 | `ogk.env` (640) and `tls/` (750) |
| `/etc/ogk/ogk.env` | root:ogk, 640 | Settings and keys. **Losing it makes every backup unreadable** |
| `/etc/ogk/tls/upstream.{crt,key}` | root:ogk, 640 | Self-signed loopback certificate for the app |
| `/etc/nginx/ogk-upstream.crt` | root, 644 | nginx's pinned copy of that certificate (public part only) |
| `/etc/nginx/ogk-proxy-headers.conf` | root, 644 | The forwarding headers (the `X-Forwarded-For` overwrite), included by the site |
| `/var/lib/ogk/` | ogk, 700 | SQLite database, WAL files, instance lock |
| `/var/backups/ogk/` | ogk, 700 | Daily backups, 7 days kept |

The files in `deploy/vps/` are installed as described below:

- `ogk.service`: the app;
- `nginx-ogk.conf`: the site;
- `ogk-proxy-headers.conf`: the forwarding headers the site includes (from User Story 3);
- `ogk-backup.sh`, `ogk-backup.service`, `ogk-backup.timer`: backups.

## Why nginx re-encrypts to the app

In production the app refuses to start without its own TLS certificate (`OGK_TLS_CERT`,
`OGK_TLS_KEY`). `ogk serve` also refuses plaintext anywhere except development on loopback
(Constitution IX). So nginx doesn't forward plain HTTP:

- The app serves TLS on `127.0.0.1:8443` with a self-signed certificate made on the server, for
  the name `ogk-upstream`.
- nginx verifies that certificate against a pinned copy (`proxy_ssl_verify on`).
- Let's Encrypt renewals touch nginx only.

## Client addresses

- nginx **overwrites** `X-Forwarded-For` with the address that connected to it
  (`proxy_set_header X-Forwarded-For $remote_addr`). A client-supplied value is discarded. nginx
  also blanks `Forwarded`, `X-Real-IP`, `X-Forwarded-Host`, `X-Forwarded-Port`, `True-Client-IP`
  and `CF-Connecting-IP`. From User Story 3 these headers live in one shared file,
  `/etc/nginx/ogk-proxy-headers.conf`, included by the server block and by every location that
  sets its own headers (the WebSocket location), because such a location inherits none of the
  server's. `tests/integration/platform/test_nginx_config.py` checks the files in the repo.
- The app trusts only nginx: `OGK_TRUSTED_PROXIES=127.0.0.1`. `ogk serve` passes that same list
  to uvicorn, so `FORWARDED_ALLOW_IPS` stays unset. The unit removes it with `UnsetEnvironment`.
  T268 (a startup guard) is still planned.
- The app listens on 127.0.0.1 only, so it can't be reached except through nginx (client-ip.md
  step 4). ufw keeps allowing only 22, 80 and 443.
- **No CDN or proxy in front of nginx.** nginx must be the first hop: it overwrites
  `X-Forwarded-For` with the address that connected to it, so behind a CDN (for example a
  proxied, "orange cloud" DNS record) every client would be recorded and rate-limited as the
  CDN's address. The DNS record must point straight at the droplet (DNS only). This setup is not
  supported (client-ip.md).

### Firewalls: ufw and the DigitalOcean Cloud Firewall

Two layers, with the same rules:

| Layer | Inbound | Outbound |
|---|---|---|
| ufw on the droplet | TCP 22, 80, 443 | all |
| DigitalOcean Cloud Firewall `ogk-vps-fw`, applied to the droplet | TCP 22, 80, 443 from all IPv4 and all IPv6 | all (TCP, UDP, ICMP) to all IPv4 and IPv6 |

- **8443 is never opened, in either layer.** The app listens on 127.0.0.1:8443 only and is
  reached through nginx; the step 8 check `8443 not reachable` must stay true.
- **The device WebSocket uses 443**, like every other request: nginx upgrades
  `/api/v1/device/ws` and proxies it to the app. No other port is needed for User Story 3.
- Change both layers together, and check from your workstation afterwards (step 8 checks).
  The Cloud Firewall is managed in the DigitalOcean control panel; ufw with `sudo ufw status
  verbose`.

## Memory budget (1 GiB RAM + 1 GiB swap)

Argon2id stays at the project defaults: 64 MiB memory, 3 passes, parallelism 2
(`src/ogk/platform/security/passwords.py`). Each sign-in, password change, parent creation or
temporary-password reset hashes once and needs about 64 MiB while it runs. The app has no limit
of its own on hashes running at once.

| Item | Workstation (Windows) | Droplet, step 4 (2026-12-04; 1 vCPU, 1 GiB, Python 3.12.3) |
|---|---|---|
| App at rest after startup | ~90 MiB | 94 MiB RSS (152 MiB peak during startup) |
| One hash (sign-in): time | 65 ms | 0.34–0.36 s |
| One hash: app peak | ~154 MiB | 159 MiB, back to 95 MiB afterwards |
| Three hashes at once: time | n/a | 1.19–1.34 s for all three (one CPU shared) |
| Three hashes at once: app peak | n/a | 287 MiB in each of 3 rounds |
| Three hashes at once: lowest available (`free -m`, every 50 ms) | n/a | 405–407 MiB |
| Swap during the test | n/a | none: 0 MiB used, 0 pages swapped out |
| System before the test (OS and nginx) | n/a | 333 MiB used, 627 MiB available |

How step 4 measured:
- The release's own `ogk serve` ran as `ogk`, in development mode on loopback, with a private
  `/tmp`.
- Keys, database and one test account were throwaway and were deleted with the run.
- Each hash is a real sign-in.
- The app's figures come from `/proc/<pid>/status` (`VmRSS`, `VmHWM`). The memory peak that
  `systemd-run` reported for the unit (about 1 MiB) is not plausible and is not used.

Droplet history, from `free -m`:

| When | RAM total | Available | Swap |
|---|---|---|---|
| Step 1, 512 MiB plan | 458 MiB | 260 MiB, before nginx and the app | 1023 MiB, 5 MiB used |
| After resizing to 1 GiB (CPU and RAM only) | 961 MiB | 658 MiB | 1023 MiB, 0 used |
| After step 2 (nginx running; fwupd and multipathd off) | 961 MiB | 684 MiB | 1023 MiB, 0 used |

On 512 MiB, the forecast was the app at rest (~90 MiB) plus 3 hashes (3 × 64 MiB), about
282 MiB. That was more than the 260 MiB available, so the droplet was resized to 1 GiB rather
than lowering Argon2id. Swap stays at 1 GiB. On 1 GiB, step 4 left at least 405 MiB available
with three hashes running, well above the 100 MiB rule.

Limits:

- **nginx**:
  - at most 3 hashing requests in flight for the whole server, so the worst case is about
    94 + 3 × 64 ≈ 287 MiB for the app, as measured in step 4;
  - 30 requests a minute per address on those routes, with a burst of 30;
  - excess requests get `429 RATE_LIMITED` from nginx, with `Retry-After: 60`, an
    `X-Request-ID` header, and the contract's `ErrorResponse` body. The message is
    `Too many requests at the proxy. Retry later.`, which differs from the app's own
    `Too many requests. Retry later.`, so the two limits can be told apart. nginx never answers
    these with `503`, because in the contract `503` means `CLIENT_ADDRESS_UNAVAILABLE`.
- **systemd**: `MemoryHigh=450M` (throttle), `MemoryMax=600M` (hard limit), `MemorySwapMax=256M`,
  and `Restart=on-failure`.
  - The limits leave about 160 MiB above the measured 287 MiB peak, for later stories.
  - They stay below the ~680 MiB available on the 1 GiB droplet, so sshd and nginx keep room.
  - Memory pressure lands on `ogk`, not on sshd or nginx.
  - Step 7 cross-checks with `systemctl show ogk -p MemoryCurrent -p MemoryPeak`.

**Decision rule after step 4:** the measured peak (OS + nginx + app at rest + 3 hashes) must leave
at least about 100 MiB of RAM free. If it doesn't, stop and report: resize again rather than
lowering Argon2id.

## Disk budget (24 GB droplet disk)

From User Story 5 the database grows with activity events: about **1 KiB per event** including
its sync record and indexes (research R-58; the perf test measured 1 091 bytes per event,
`tests/perf/test_event_batches.py`). At the planning bound (50 000 events per device per
90 days, about 560 a day) that is about 0.55 MiB per device per day and **about 50 MiB per
device** at steady state, since events older than 90 days are deleted every hour.

The droplet's disk is **24 GB**; before User Story 5, `df -h` showed 4.4G used and **19G free**.
Step 10 keeps up to 8 daily copies on the same disk (copies older than 7 days are deleted), so
each device costs about 8 x 50 MiB = 400 MiB with its backups. Keeping about 3 GiB free for
releases, logs, the WAL and package updates leaves about 16 GiB:

- with the backups on this disk: about **40 devices** (16 GiB / 400 MiB);
- the database alone, with the backups on another volume: about 320 devices (16 GiB / 50 MiB).

The planning bound of 300 devices (about 15 GiB of database, about 120 GiB with 8 copies) does
not fit with the backups on this disk: a deployment of that size needs a larger disk or a
separate volume for the backups.

Check before and after each US5 rehearsal, update and smoke (numbers only):

```sh
df -h /var/lib/ogk /var/backups/ogk
sudo du -b /var/lib/ogk/ogk.sqlite3
```

## Step 1 — survey (read only)

```sh
ssh -i ~/.ssh/ogk_vps ogkadmin@<host>
lsb_release -ds; uname -r; nproc
python3 --version
free -m; swapon --show; df -h /
sudo ufw status verbose
sudo ss -tlnp
systemctl is-active nginx 2>/dev/null; command -v certbot sqlite3 || true
```

## Step 2 — packages

```sh
export DEBIAN_FRONTEND=noninteractive
sudo -E apt-get -o DPkg::Lock::Timeout=300 update
sudo -E apt-get -o DPkg::Lock::Timeout=300 install -y nginx certbot python3-venv sqlite3 openssl
nginx -v; certbot --version; sqlite3 --version; python3 -c "import ensurepip"
```

Installing nginx starts it with the stock default site on port 80. Step 8 uses that site for the
first certificate and then replaces it. The package also enables `certbot.timer` for renewals.

Disable services a droplet doesn't need, to save about 60 MiB:

- `fwupd`, the firmware updater. It is started on demand, so it is masked, not just disabled.
- `multipathd`, for multipath storage. The droplet's disks are plain virtio.

```sh
sudo systemctl disable --now fwupd-refresh.timer multipathd.socket multipathd.service
sudo systemctl stop fwupd.service
sudo systemctl mask fwupd.service
systemctl is-enabled fwupd.service fwupd-refresh.timer multipathd.service multipathd.socket
# expect: masked disabled disabled disabled
```

Undo with `sudo systemctl unmask fwupd.service`, then `sudo systemctl enable --now` for the other
three units.

## Step 3 — user and folders

```sh
sudo useradd --system --home-dir /var/lib/ogk --shell /usr/sbin/nologin ogk
sudo install -d -m 755 -o root -g root /opt/ogk /opt/ogk/releases
sudo install -d -m 700 -o ogk  -g ogk  /var/lib/ogk /var/backups/ogk
sudo install -d -m 750 -o root -g ogk  /etc/ogk /etc/ogk/tls
```

## Step 4 — install a release, then measure

*Local:* build from a clean checkout of the merged `main` commit:

```sh
REV=$(git rev-parse --short=12 origin/main)
W=$(mktemp -d)
git worktree add --detach "$W" "$REV"
( cd "$W" \
  && uv build --wheel --out-dir dist \
  && uv export --frozen --no-dev --no-emit-project --format requirements-txt -o dist/requirements.txt \
  && git archive --format=tar.gz -o dist/ogk-src.tar.gz HEAD )
scp -i ~/.ssh/ogk_vps "$W"/dist/* ogkadmin@<host>:/tmp/
git worktree remove "$W"
echo "$REV"
```

*Server:* use the same `REV` value:

```sh
REV=<rev>
R=/opt/ogk/releases/$REV
sudo install -d -m 755 "$R"
sudo tar -xzf /tmp/ogk-src.tar.gz -C "$R"
sudo python3 -m venv "$R/venv"
sudo "$R/venv/bin/pip" install --no-cache-dir --require-hashes -r /tmp/requirements.txt
sudo "$R/venv/bin/pip" install --no-cache-dir --no-deps /tmp/ogk_server-*.whl
sudo ln -sfn "$R" /opt/ogk/current
rm -f /tmp/ogk-src.tar.gz /tmp/requirements.txt /tmp/ogk_server-*.whl
```

Measure memory and hash time on the droplet, with no keys and no database:

```sh
free -m
/opt/ogk/current/venv/bin/python - <<'EOF'
import resource, time
from ogk.platform.security.passwords import PasswordHasher
rss = lambda: resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
import ogk.main  # the application's imports
print("after imports, peak MiB:", rss())
h = PasswordHasher()
t = time.perf_counter(); h.hash("Measure-Only-1"); dt = time.perf_counter() - t
print(f"one Argon2id hash: {dt*1000:.0f} ms, peak MiB: {rss()}")
EOF
```

Record the numbers in the "Memory budget" table and apply the decision rule **before** step 5.
After step 7, also record the running service:
`systemctl show ogk -p MemoryCurrent -p MemoryPeak`.

## Step 5 — keys, settings and the loopback certificate

New keys are generated on this server. Local and staging keys are never reused, and no value is
printed. The key ids are `vps-k1`; production refuses ids starting with `stg-` or `test-`. The
values are single-quoted, so systemd passes them through unchanged. The signing key is one line
with literal `\n`, which the settings accept. The script refuses to write any value that spans
lines. Never list this file with a command that prints whole lines: a multi-line key would be
printed. If a secret is ever printed, replace the file before anything uses it (`shred -u`, then
run this step again).

```sh
sudo /opt/ogk/current/venv/bin/python - <<'EOF'
import base64, json, os
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

path = "/etc/ogk/ogk.env"
kid = "vps-k1"
pem = Ed25519PrivateKey.generate().private_bytes(
    Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
).decode().replace(chr(10), chr(92) + "n")  # one line, with a literal backslash-n
values = {
    "OGK_ENV": "production",
    "OGK_DEPLOYMENT_MODE": "self_hosted",
    "OGK_DATA_DIR": "/var/lib/ogk",
    "OGK_BIND_HOST": "127.0.0.1",
    "OGK_BIND_PORT": "8443",
    "OGK_TLS_CERT": "/etc/ogk/tls/upstream.crt",
    "OGK_TLS_KEY": "/etc/ogk/tls/upstream.key",
    "OGK_TRUSTED_PROXIES": "127.0.0.1",
    "OGK_WORKERS": "1",
    "OGK_EXPOSE_DOCS": "false",
    "OGK_LOG_LEVEL": "INFO",
    "OGK_DATA_KEYS": json.dumps({kid: base64.b64encode(os.urandom(32)).decode()}),
    "OGK_ACTIVE_DATA_KEY_ID": kid,
    "OGK_INDEX_KEY": base64.b64encode(os.urandom(32)).decode(),
    "OGK_POLICY_SIGNING_KEY": pem,
    "OGK_POLICY_SIGNING_KEY_ID": kid,
    "OGK_CONSENT_TEXT_VERSION": "v1",  # not a secret; required from the US2 release (FR-016a)
}
for name, value in values.items():  # a multi-line value would leak in any line-based listing
    if chr(10) in value or "'" in value:
        raise SystemExit(f"{name} is not a single quoted line; nothing written")
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)  # never overwrites
with os.fdopen(fd, "w") as out:
    out.writelines(f"{k}='{v}'\n" for k, v in values.items())
print("wrote", path, "with", len(values), "settings (values not shown)")
EOF
sudo chown root:ogk /etc/ogk/ogk.env
# Shape check, printing names and ids only: every line must start with OGK_.
sudo awk -F= '{print $1}' /etc/ogk/ogk.env | grep -vc '^OGK_' || true   # expect 0
sudo grep -E '^OGK_(ACTIVE_DATA_KEY_ID|POLICY_SIGNING_KEY_ID)=' /etc/ogk/ogk.env

sudo openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 825 \
  -subj "/CN=ogk-upstream" -addext "subjectAltName=DNS:ogk-upstream" \
  -keyout /etc/ogk/tls/upstream.key -out /etc/ogk/tls/upstream.crt
sudo chown root:ogk /etc/ogk/tls/upstream.key /etc/ogk/tls/upstream.crt
sudo chmod 640 /etc/ogk/tls/upstream.key /etc/ogk/tls/upstream.crt
sudo install -m 644 /etc/ogk/tls/upstream.crt /etc/nginx/ogk-upstream.crt
sudo ls -l /etc/ogk /etc/ogk/tls
```

**Offline copy of the keys.**
- The operator copies `/etc/ogk/ogk.env` to offline storage right after this step, and again
  after any key change.
- The database stores e-mails, names and addresses encrypted, and looks e-mails up through a keyed
  index. **Without this file, the database and every backup are unreadable.** No recovery is
  possible.
- The copy is a secret: never commit it, paste it, or put it beside the backups.

**Consent text version (from the User Story 2 release).**
- Releases that contain User Story 2 require `OGK_CONSENT_TEXT_VERSION` (for example `v1`): the
  consent text version a parent acknowledges before a pairing code is issued (FR-016a).
- Without a valid value the service refuses to start with exit status 78, naming the setting but
  not its value, and systemd does not restart it. Add the line to `/etc/ogk/ogk.env` **before**
  switching `current` to such a release.
- It is not a secret. Health-only staging does not need it: it composes no business service and
  never issues a code.
- The generator above writes `v1`. A server set up before the User Story 2 release gets it in
  item 3 of "Updating to a new release".

The loopback certificate lasts 825 days. Renewing it means repeating the `openssl` command, the
`install` to nginx, and then `systemctl restart ogk` and `systemctl reload nginx`.

## Step 6 — migrations (0001 → 0002)

Production startup doesn't migrate; Alembic runs once per release, as `ogk`, with the service's
settings:

```sh
sudo systemd-run --quiet --wait --pipe --uid=ogk --gid=ogk \
  -p EnvironmentFile=/etc/ogk/ogk.env -p WorkingDirectory=/opt/ogk/current \
  /opt/ogk/current/venv/bin/alembic upgrade head
sudo systemd-run --quiet --wait --pipe --uid=ogk --gid=ogk \
  -p EnvironmentFile=/etc/ogk/ogk.env -p WorkingDirectory=/opt/ogk/current \
  /opt/ogk/current/venv/bin/alembic current      # expect: 0002 (head)
sudo ls -l /var/lib/ogk                           # files owned by ogk, directory mode 700
```

## Step 7 — the service

The unit runs with `WorkingDirectory=/opt/ogk/current`, because the app finds `migrations/` in its
working directory, and readiness compares the database with the newest migration there. From any
other folder, `/api/v1/health/ready` answers `503 unavailable` even though the database is at the
head. The folder is read-only to `ogk` and has no `.env`, and the app writes only under
`OGK_DATA_DIR`. Task T282 will resolve the migrations from the installed package instead.

```sh
sudo install -m 644 /opt/ogk/current/deploy/vps/ogk.service /etc/systemd/system/ogk.service
sudo systemctl daemon-reload
sudo systemctl enable --now ogk
systemctl status ogk --no-pager
sudo ss -tlnp | grep 8443                          # 127.0.0.1:8443 only
curl -s --cacert /etc/nginx/ogk-upstream.crt --resolve ogk-upstream:8443:127.0.0.1 \
  https://ogk-upstream:8443/api/v1/health/ready    # {"status":"ok"}
sudo journalctl -u ogk -n 20 --no-pager
systemctl show ogk -p MemoryCurrent -p MemoryPeak
```

## Step 8 — nginx and Let's Encrypt

The stock default site answers ACME challenges from `/var/www/html` for the first certificate.
Our site then replaces it and serves the same folder for renewals.

The Let's Encrypt account is registered without an e-mail address
(`--register-unsafely-without-email`); Let's Encrypt no longer sends expiry e-mails anyway.

**Renewal depends only on certbot's own systemd timer** (`certbot.timer`, enabled when the package
is installed, runs twice a day). certbot renews a certificate within 30 days of expiry, and the
`--deploy-hook` saved in `/etc/letsencrypt/renewal/<host>.conf` reloads nginx afterwards. Nobody
is notified if renewal fails. Check the timer and run `certbot renew --dry-run` after any change to
the site or the firewall.

```sh
HOST=...   # the real public name; the files in the repo keep the literal placeholder <host>
curl -sI "http://$HOST/" | head -1                 # the default site answers on port 80
sudo certbot certonly --webroot -w /var/www/html -d "$HOST"   --agree-tos --no-eff-email --register-unsafely-without-email --non-interactive   --deploy-hook "systemctl reload nginx"
sudo install -m 644 /opt/ogk/current/deploy/vps/ogk-proxy-headers.conf /etc/nginx/ogk-proxy-headers.conf
sed "s/<host>/$HOST/g" /opt/ogk/current/deploy/vps/nginx-ogk.conf   | sudo tee /etc/nginx/sites-available/ogk >/dev/null
sudo rm /etc/nginx/sites-enabled/default
sudo ln -s /etc/nginx/sites-available/ogk /etc/nginx/sites-enabled/ogk
sudo nginx -t && sudo systemctl reload nginx        # never reload without a passing nginx -t
```

Checks on the server:

```sh
sudo certbot renew --dry-run --no-random-sleep-on-renew   # renewal works through our site's webroot
systemctl list-timers certbot.timer --no-pager      # the timer that renews
sudo grep -E '^(renew_hook|authenticator|webroot_path)' /etc/letsencrypt/renewal/$HOST.conf
```

Checks from your workstation:

```sh
curl -sI http://<host>/api/v1/health/live | head -3          # 301 to https://<host>/...
curl -s https://<host>/api/v1/health/live                    # {"status":"ok"}
curl -s https://<host>/api/v1/health/ready                   # {"status":"ok"}
curl -s -D - -o /dev/null https://<host>/api/v1/health/ready | grep -i strict-transport   # GET: HEAD is 405
curl -s -o /dev/null -w '%{http_code}
' https://<host>/api/v1/docs   # 404 (docs off)
# SECLEVEL=0 lets the local OpenSSL offer TLS 1.0/1.1 at all, so a refusal comes from the server
for v in tls1 tls1_1; do openssl s_client -connect <host>:443 -servername <host> -$v -cipher 'DEFAULT:@SECLEVEL=0' </dev/null >/dev/null 2>&1   && echo "$v ACCEPTED (wrong)" || echo "$v refused"; done
for v in tls1_2 tls1_3; do openssl s_client -connect <host>:443 -servername <host> -$v </dev/null >/dev/null 2>&1   && echo "$v accepted" || echo "$v REFUSED (wrong)"; done
curl -s --max-time 5 -o /dev/null https://<host>:8443/ && echo "8443 REACHABLE (wrong)" || echo "8443 not reachable"
```

Proxy rate limits. Every limit answers 429 `RATE_LIMITED` in the app's error format, with the
message "Too many requests at the proxy. Retry later." and `Retry-After: 60`:

| Route | Per address | Burst | Behind it |
|---|---|---|---|
| sign-in, password change, parent provisioning, temporary password | 30 per minute, and 3 hashing requests at once across the server | 30 | the app's sign-in limit (20 per 15 minutes) |
| `/api/v1/device/enrollments` | 10 per minute | 20 | the app's limit: 10 attempts per address in 10 minutes |
| `/api/v1/device/tokens/refresh` | 60 per minute | 120 | the app's limit: 30 refreshes per device in 10 minutes |
| `/api/v1/device/ws` (upgrade requests) | 30 per minute | 60 | the app: one socket per device, a second closes the first with `4409` |

The device limits (T299) are flood guards set above the app's own, so normal traffic only meets
the app's limits; several devices of one household can share an address. Every limited location
inherits its upstream settings (TLS verification, timeouts, the `X-Forwarded-For` overwrite)
from the server block. A location that sets its own `proxy_set_header` drops all the inherited
ones, so it must include `/etc/nginx/ogk-proxy-headers.conf` itself; only the WebSocket location
does (it adds `Upgrade` and `Connection`, with 120 s read and send timeouts; the app pings every
30 s, so an idle socket stays open). To see what every location really gets on the server:
`sudo nginx -T | grep -nE 'location|include /etc/nginx/ogk-proxy-headers.conf|X-Forwarded-For'`. To test a limit, send the burst over one keep-alive connection: a client whose traffic
leaves through several public addresses (one per new connection, as the operator's did in the
US1 smoke test) spreads a parallel burst over several per-address buckets and seems unlimited.
To change the file on a running server: copy it to `ogk.bak-<UTC stamp>` first, run
`sudo nginx -t`, and reload only if it passes; otherwise restore the copy.

## Step 9 — the first administrator

The operator runs this in their own terminal. `--pty` gives the password prompt a terminal; the
password is never an argument.

```sh
ssh -t -i ~/.ssh/ogk_vps ogkadmin@<host> \
  sudo systemd-run --quiet --wait --pty --uid=ogk --gid=ogk \
    -p EnvironmentFile=/etc/ogk/ogk.env -p WorkingDirectory=/var/lib/ogk \
    /opt/ogk/current/venv/bin/ogk admin create --email <admin-email> --display-name Operator
```

## Step 10 — backups

```sh
sudo install -m 755 /opt/ogk/current/deploy/vps/ogk-backup.sh /usr/local/sbin/ogk-backup
sudo install -m 644 /opt/ogk/current/deploy/vps/ogk-backup.service /etc/systemd/system/
sudo install -m 644 /opt/ogk/current/deploy/vps/ogk-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ogk-backup.timer
sudo systemctl start ogk-backup.service            # one run now
sudo journalctl -u ogk-backup -n 5 --no-pager       # "ogk-backup: wrote ogk-<UTC stamp>.sqlite3"
sudo ls -l /var/backups/ogk
systemctl list-timers ogk-backup.timer --no-pager
```

What the backups do:
- `sqlite3 .backup` uses SQLite's online backup, which is safe while the app writes (WAL mode).
- Each copy is checked with `PRAGMA integrity_check` before it is kept.
- Copies older than 7 days are deleted.

Limits:
- **Same disk.** The copies are on the server's own disk, so they don't survive losing the
  droplet. Off-host copies are out of scope here.
- **Keys needed.** The copies are unreadable without `/etc/ogk/ogk.env` (step 5).
- **The deletion journal is not in the backups** (User Story 8). From the US8 release on, every
  deletion is also written to `/var/lib/ogk/journal/deletions.jsonl` (folder mode `700`, file
  mode `600`, owner `ogk`; identifiers, ranges and timestamps only, kept 30 days). At every
  start the app re-applies it **before** it serves anything, so a restored backup never brings
  deleted data back. **Never delete, edit or replace the journal**, and never restore an older
  copy of it over the current one.
- **Off-box copies.** Any copy of a backup that leaves the server must travel **with the newest
  copy of the journal** (taken at the same time or later), or a restore from it could bring
  deleted data back.

**Restore** (the replay is automatic):

1. Stop the app: `sudo systemctl stop ogk`.
2. Copy the backup over the database and remove the WAL files (no `-wal`/`-shm` from anywhere
   else):

   ```sh
   sudo install -o ogk -g ogk -m 600 /var/backups/ogk/<backup file> /var/lib/ogk/ogk.sqlite3
   sudo rm -f /var/lib/ogk/ogk.sqlite3-wal /var/lib/ogk/ogk.sqlite3-shm
   ```
3. **Always use the newest journal available**: leave `/var/lib/ogk/journal/deletions.jsonl` as
   it is. After losing the server, put back the newest journal copy you have, never an older one
   (owner `ogk`, mode `600`, folder mode `700`).
4. If the backup is from an older release than the one installed, migrate it (step 6).
5. Start the app: `sudo systemctl start ogk`. While the journal is re-applied, readiness answers
   503 (nginx: 502); then it answers `{"status":"ok"}`. Check what was replayed, counts only:

   ```sh
   sudo systemd-run --quiet --wait --pipe --uid=ogk --gid=ogk -p EnvironmentFile=/etc/ogk/ogk.env \
     -p WorkingDirectory=/var/lib/ogk /opt/ogk/current/venv/bin/ogk privacy journal-status
   # journal entries: N / pruned through: P / database applied sequence: N / entries to replay: 0
   ```

   If the start is refused with "the database is older than the deletion journal covers", the
   backup is older than the journal's 30 days: restore a newer backup. Do not edit the journal.

## Step 11 — smoke test (synthetic data only)

`scripts/vps_smoke_us1.py` uses the standard library only.
- It creates accounts under `@example.test` only.
- It prints PASS/FAIL lines without tokens, passwords, e-mail or client addresses, and shows the
  host as `<host>`.
- The operator runs it and types the admin password at its prompt; the password isn't stored.
- State between parts (test-account passwords and one session) is kept in
  `~/.ogk-vps-smoke.json`. Delete it afterwards.
- Each part sends all its requests over **one kept-alive connection**, and part3 fails if it had
  to reconnect. A client behind a NAT with several outbound addresses can leave from a different
  address on every new connection. The server then counts it as several clients, and the
  20-attempt check stops meaning anything. That happened on 2026-12-05; see
  `docs/evidence/vps-us1.txt`.

The waits are real time, because the server's clock can't be faked:

| When | Command (*local* unless noted) | Checks |
|---|---|---|
| T | `python scripts/vps_smoke_us1.py part1 --base https://<host> --admin-email <admin-email> --evidence docs/evidence/vps-us1.txt` | Q1: temporary password gives 403 until changed; each parent sees only their own child; the other parent's child is 404. CSRF: a write without the token is 403 and creates nothing. Q2: 5 failures lock; the correct password then gets 401, identical to an unknown e-mail, with no `Retry-After` |
| T + 31 min | `python scripts/vps_smoke_us1.py part2 --evidence docs/evidence/vps-us1.txt` | Idle session: `401 SESSION_EXPIRED`, then `401 UNAUTHENTICATED`. Q2: the lock has ended; 4 new failures don't lock |
| T + 46 min | `python scripts/vps_smoke_us1.py part3 --evidence docs/evidence/vps-us1.txt` | client-ip.md step 5: 20 attempts, each with a different forged `X-Forwarded-For`, then the 21st is the **app's** `429 RATE_LIMITED`, so forged headers are ignored. Proxy limit: 40 rapid attempts trip nginx's per-address rate, and those answers are `429 RATE_LIMITED` with the proxy message, `Retry-After` and a body `request_id` equal to `X-Request-ID`; no answer is `503` |
| right after part3 | *On the server:* the census below, with `--since` set to the start time part3 prints | No recorded address is in the forged range `192.0.2.0/24`, so forged `X-Forwarded-For` values never reached the app. This is the direct check for F-1, independent of the rate limit |
| within 15 min of part3 | *On the server:* `python3 /opt/ogk/current/scripts/vps_smoke_us1.py second-client --base https://<host>` | A second machine (the server's own public address, through nginx) is not rate limited. Paste its output into the evidence file |

The census, `scripts/vps_ip_census.py`, runs as `ogk` with the service's settings:
- It decrypts the addresses of security events in memory, and prints only how many distinct
  addresses there were, and each one's category (IPv4/IPv6; global, private or loopback) and
  event counts. It never prints an address.
- It exits 1 if any address is in the forged range.
- It opens the database read-only.

```sh
sudo systemd-run --quiet --wait --pipe --collect --uid=ogk --gid=ogk   -p EnvironmentFile=/etc/ogk/ogk.env -p WorkingDirectory=/opt/ogk/current -p PrivateTmp=yes   /opt/ogk/current/venv/bin/python /opt/ogk/current/scripts/vps_ip_census.py   --since <part3 start, e.g. 2026-12-05T00:39:31Z>
```

Afterwards, on the server, check the journal for errors and the service's memory peak:

```sh
sudo journalctl -u ogk --since "1 hour ago" --no-pager | grep -c '"level": *"\(ERROR\|CRITICAL\)"'
systemctl show ogk -p MemoryPeak
```

Record both at the end of `docs/evidence/vps-us1.txt`, with the release commit.

### Running the smokes (rate limits and pacing)

The smokes run from one address, so the server's per-address limits apply to all of them
together. They are sliding windows kept in memory, and a refused attempt isn't counted:

| Limit | Value | Refusal |
|---|---|---|
| Sign-in attempts per address (every attempt counts, also a wrong password) | 20 per 15 minutes | 429 `RATE_LIMITED` |
| Enrolment attempts per address | 10 per 10 minutes | 429 `RATE_LIMITED` |
| Commands issued per device | 10 per minute | 429 (the US6 smoke checks it on purpose) |

What one run costs (measured on the offline runs; each smoke signs in as the admin, then as its
synthetic parent with the temporary password and with the new one):

| Smoke | Sign-ins | Enrolment attempts | Takes |
|---|---|---|---|
| US2 | 3 | 2 (one is a deliberate wrong code) | seconds |
| US3, US4, US5 | 3 each | 1 each | seconds |
| US6 | 3 | 3 | about 12 min (idle waits between rounds) |
| US7 | 3 | 2 | seconds |
| US8 | 3 | 3 | seconds |
| US10 | 3 | 2 | under a minute |

All eight are 24 sign-ins and 15 enrolment attempts, more than one window allows. Run them in
two batches:

1. US2, US3, US4, US5, US6, in that order (15 sign-ins, 8 enrolment attempts). US6's waits use
   most of the windows.
2. Only once **15 minutes have passed since US2 started**: US7, US8, US10 (9 sign-ins, 7
   enrolment attempts). Order alone isn't enough: US7 starts about 13 minutes after US2.

After any 429, wait 15 minutes before running anything again; a retry inside the window is
refused too and costs nothing, but gains nothing either. After a 401 on the administrator's
sign-in, check the variable before re-running: `echo ${#ADMIN}` must print the length of the
admin e-mail. A 401 counted as `UNKNOWN_ACCOUNT` (security events) means a wrong e-mail; it
doesn't count toward the account's 5-failure lockout, but every attempt still counts toward the
20 sign-ins. A sign-in that succeeds followed by 403 `ROLE_NOT_PERMITTED` on provisioning means
`$ADMIN` is not the administrator's e-mail (it holds another account's). Since 2026-12-18 every smoke revokes and removes the devices it enrolled even when a
step fails; a line `orphaned devices: N` means some could not be, and the run exits non-zero.

### User Story 2 smoke test

`scripts/vps_smoke_us2.py` runs after every update to a release with User Story 2 (item 6 of
"Updating to a new release"), from the repository root. It drives the simulated agent in
`tests/agent_sim`, so it needs the development environment, not only the standard library.
- The host and the admin e-mail are arguments; nothing is hard-coded. The operator types the
  admin password at its prompt; it is never echoed or stored.
- It creates one parent `smoke-us2-<run>@example.test` with one child, and nothing else.
- Every request goes over **one kept-alive connection**, and the run fails if it had to
  reconnect (see above).
- It prints PASS/FAIL lines without tokens, passwords, codes, ids, e-mail addresses or the host,
  and appends them to `--evidence`. The agent's state lives in a temporary folder deleted at the
  end.

```sh
PYTHONPATH=. python scripts/vps_smoke_us2.py --base https://<host> \
  --admin-email <admin-email> --evidence docs/evidence/vps-us2.txt
```

It checks, in order:
1. US1 sign-in still works: the existing administrator, then the new parent after changing the
   temporary password.
2. A pairing code with another consent text version is 422; with `v1` it is 201.
3. The simulated agent enrolls; the used code is 400 `PAIRING_CODE_INVALID`.
4. Refresh rotates the tokens, also after a lost response retried with the same
   `Idempotency-Key`; a child-view token works on `GET /child-view/me`.
5. The parent revokes the device. The agent's next call is 403 `DEVICE_REVOKED` and it wipes its
   state, and the old refresh token is 403 `DEVICE_REVOKED`. The parent then removes the device.

Afterwards, run `ogk audit verify` again (item 6): the chain now includes the new parent's
household and its device records, with 0 breaks.

### User Story 3 smoke test

`scripts/vps_smoke_us3.py` runs after every update to a release with User Story 3 (item 6),
from the repository root, like the US2 script: host and admin e-mail as arguments, the admin
password typed at its prompt, `@example.test` data only, PASS/FAIL lines without tokens,
passwords, codes, ids, e-mail addresses or the host. It uses **exactly one HTTP connection plus
one WebSocket** (`wss://<host>/api/v1/device/ws`, through nginx on 443), and fails if the HTTP
connection had to reconnect.

```sh
PYTHONPATH=. python scripts/vps_smoke_us3.py --base https://<host> \
  --admin-email <admin-email> --evidence docs/evidence/vps-us3.txt
```

It checks, in order: a new child has the default policy, version 1; the simulated agent enrolls
and opens the WebSocket with the header token (`hello`); the parent publishes version 2 and the
socket receives `policy.updated`; the signed fetch verifies with the key pinned at enrollment
and is applied; the same fetch with `If-None-Match` is 304; a heartbeat with usage shows in the
device view; an override set and removed raises the revision each time; the child view shows the
policy and its history, every parent change with its source address (as the parent sees it,
Contract Pack v1.6.0) and every `SYSTEM` record without one; the parent revokes the device, the
socket closes with `4403` and a REST call is 403 `DEVICE_REVOKED`; the agent wipes its state.

### User Story 4 smoke test

`scripts/vps_smoke_us4.py` runs after the update to the release with User Story 4 (item 6),
with the same arguments and rules as the US3 script: host and admin e-mail as arguments, the
admin password at its prompt, `@example.test` data only, PASS/FAIL lines without tokens,
passwords, codes, ids, e-mail addresses or the host, **exactly one HTTP connection plus one
WebSocket**. Record `MemoryCurrent` and the database size before the update and after the
smoke (numbers only):

```sh
systemctl show ogk -p MemoryCurrent -p MemoryPeak
sudo du -b /var/lib/ogk/ogk.sqlite3
PYTHONPATH=. python scripts/vps_smoke_us4.py --base https://<host>   --admin-email <admin-email> --evidence docs/evidence/vps-us4.txt
```

It checks: every classified category lists at least 20 domains in `/domain-categories` and
`UNCLASSIFIED` none; the lookup of `m.youtube.com` answers `youtube.com` with the category of
`youtube.com`; an IP literal is 422 `INVALID_HOSTNAME`; the simulated agent enrolls, opens the
WebSocket and applies revision 1 with its heartbeat at once; the document's dataset revision is
at least 1; a publish blocking `GAMING` is pushed, and the signed document verifies with the
pinned key, blocks `GAMING` with its domains and carries the Contract Pack v1.4.0 `precedence`;
`exemptions[]` (label and purpose) is in the parent's view and the same in the child view; the
simulated evaluator allows a host allowed by rule, and blocks it during a blocked schedule slot;
the parent revokes the device, the socket closes with `4403` and the agent wipes its state; the
device is removed.

## Step 12 — end password-free sudo

Done last, after step 11:

```sh
# One root shell while the password-free rule still applies: once the file is gone,
# a separate `sudo visudo -c` would itself ask for the password.
sudo sh -c 'rm /etc/sudoers.d/90-ogk-setup && visudo -c'   # every remaining file: parsed OK
sudo -k                            # forget any cached sudo login
sudo -n true                       # expect: "sudo: a password is required"
```

If `visudo -c` reports an error, fix it from the still-open session or the provider's console
before logging out.

Keep the SSH session open until a fresh login confirms that `sudo` asks for the password and
accepts it. That way a mistake can't lock the operator out.

### User Story 5 smoke test

`scripts/vps_smoke_us5.py` runs after the update to the release with User Story 5 (item 6), with
the same arguments and rules as the US4 script: host and admin e-mail as arguments, the admin
password at its prompt, `@example.test` data only, PASS/FAIL lines without tokens, passwords,
codes, ids, e-mail addresses, event content or the host, **exactly one HTTP connection**. Note
the time before starting it, record the disk and the memory before the update and after the
smoke (numbers only), and count the smoke's sentinel in the service log, which must be **0**:

```sh
systemctl show ogk -p MemoryCurrent -p MemoryPeak
df -h /var/lib/ogk /var/backups/ogk
sudo du -b /var/lib/ogk/ogk.sqlite3
date -u +%Y-%m-%dT%H:%M:%SZ                     # the smoke's start
PYTHONPATH=. python scripts/vps_smoke_us5.py --base https://<host>   --admin-email <admin-email> --evidence docs/evidence/vps-us5.txt
# the script prints "sentinel run id: <run id>"; count it in the service log since the start
sudo journalctl -u ogk --since '<smoke start>' --no-pager | grep -c '<run id>'   # expect 0
```

It checks: a valid batch is `ACCEPTED`, and its replay `DUPLICATE`; a mixed batch with a
per-run sentinel in a prohibited field and an invalid subject is answered per event (outcomes
only; the sentinel never appears in a response); 501 events are 413 `BATCH_TOO_LARGE`; a
repeated `event_id` is 422 `MALFORMED_BATCH`; another device's id is `DEVICE_MISMATCH`; the time
of one 500-event batch; after the parent revokes the device an upload is 403 `DEVICE_REVOKED` and
stores nothing; the device is removed. The script never reads the server's disk: compare the
`df` and `du` numbers with "Disk budget" above.

### User Story 6 smoke test

`scripts/vps_smoke_us6.py` runs after the update to the release with User Story 6 (item 6),
with the same rules as the US5 script: host and admin e-mail as arguments, the admin password at
its prompt, `@example.test` data only, PASS/FAIL lines without tokens, passwords, codes, ids,
e-mail addresses or the host. Record the memory before the update and after the smoke (numbers
only):

```sh
systemctl show ogk -p MemoryCurrent -p MemoryPeak
sudo du -b /var/lib/ogk/ogk.sqlite3
PYTHONPATH=. python scripts/vps_smoke_us6.py --base https://<host>   --admin-email <admin-email> --evidence docs/evidence/vps-us6.txt
systemctl show ogk -p MemoryCurrent -p MemoryPeak
```

It checks, through nginx and the real network: three synthetic agents on the WebSocket, one per
type, 20 trials each (issue → `command.deliver` → `command.ack` → `command.result` → the parent
reads `EXECUTED`), kept within 10 per device per minute, so about two minutes; it prints the p95
per type against SC-004's 5 s. Then, offline: a repeated `Idempotency-Key` returns the same
command; a LOCK followed by an UNLOCK is `SUPERSEDED` and the next heartbeat executes the newer
one, never the LOCK; an eleventh command within a minute is 429 with `Retry-After`; revoking a
device with open commands closes them (`EXPIRED`) and a new command is 409; a result sent after
a LOCK's 10-minute expiry is answered `EXPIRED`, unchanged. That expiry makes the whole run take
about **12 minutes**. Every device it enrols is revoked and removed at the end. (Another
household's device being 404 is covered by the in-process journeys; the smoke has one parent.)

Unlike the US2–US5 scripts it idles: 6.5 s between rounds, 61 s before the offline part and about
10 minutes before the late result. Its client keeps an idle connection for 30 s (httpx's default
is 5 s), so the rounds share one connection; after each of the two long waits either side may
close it, and one new connection each is allowed. Any other reconnect fails the run. (On
2026-12-13 the first run counted 21 connections: the 5 s default closed the connection between
every round; see `docs/evidence/vps-us6.txt`.)

The expiry job (`expire_commands`, every 10 s) writes a log line only when it expired something,
so a quiet journal does not show that it runs. Its lease row does: the job writes `lease_until`
after every run. This reads it twice, 12 s apart, read-only, and prints the number of commands
expired by expiry; the two times must differ and the second be within about 10 s of `now`:

```sh
sudo systemd-run --quiet --wait --pipe --collect --uid=ogk --gid=ogk -p EnvironmentFile=/etc/ogk/ogk.env /opt/ogk/current/venv/bin/python -c "import os, sqlite3, time, datetime as d; p = os.environ.get('OGK_DATABASE_PATH') or os.path.join(os.environ['OGK_DATA_DIR'], 'ogk.sqlite3'); q = lambda: sqlite3.connect('file:' + p + '?mode=ro', uri=True); r = lambda: q().execute(\"SELECT lease_until FROM job_leases WHERE name = 'expire_commands'\").fetchone(); a = r(); time.sleep(12); b = r(); print('now', d.datetime.now(d.UTC).isoformat(timespec='seconds'), 'lease_until', a, '->', b, 'expired by expiry', q().execute(\"SELECT count(*) FROM remote_commands WHERE status = 'EXPIRED' AND closed_origin = 'EXPIRY'\").fetchone()[0])"
```

`/etc/ogk/ogk.env` sets `OGK_DATA_DIR` but **not** `OGK_DATABASE_PATH` (step 5). The app uses
`OGK_DATABASE_PATH` when it is set and `OGK_DATA_DIR/ogk.sqlite3` otherwise, and so does this
command. The rehearsal's read-only checks can use `OGK_DATABASE_PATH` directly because their
second `EnvironmentFile` sets it.

## Updating to a new release

> **User Story 8 and rollback.** From the first release that contains User Story 8 (migration
> 0009), a rollback to the User Story 7 release is allowed **only while the deletion journal is
> empty**, that is, before any deletion was made:
>
> ```sh
> sudo sh -c 'test -s /var/lib/ogk/journal/deletions.jsonl && wc -l < /var/lib/ogk/journal/deletions.jsonl || echo 0'
> ```
>
> `0`: a rollback (below) is still possible. Anything else: **roll forward only** (fix and
> release again); the US7 release does not know the journal, and restoring the pre-update backup
> would bring deleted data back. So the US8 update keeps its rollback window **before** any smoke
> test that creates a deletion: run the US2 – US7 smokes, decide, and only then run the US8 smoke.

1. Repeat step 4 into a new `/opt/ogk/releases/<rev>`, but leave out its `ln -sfn` line, so
   `current` isn't switched yet. Keep the previous release folder for rollback.
2. Run `sudo systemctl start ogk-backup.service`, and note the file name from
   `sudo journalctl -u ogk-backup -n 5 --no-pager`. The backup folder is readable by root only, so
   a glob after `sudo` would be expanded by your own shell and match nothing; let root expand it,
   and keep the name for the rehearsal and a rollback:

   ```sh
   sudo sh -c 'ls -t /var/backups/ogk/ogk-*.sqlite3 | head -1' | tee ~/ogk-update-backup.txt
   ```
3. **Only for the first release that contains User Story 2**: make sure the settings name the
   consent text version, **before** switching `current`, or the restart is refused (exit 78). The
   check prints a count, never a value:

   ```sh
   sudo grep -c '^OGK_CONSENT_TEXT_VERSION=' /etc/ogk/ogk.env     # 1: nothing to do
   # 0: add it (not a secret)
   echo "OGK_CONSENT_TEXT_VERSION='v1'" | sudo tee -a /etc/ogk/ogk.env > /dev/null
   ```

   **Only for the first release that contains User Story 3** (migration 0005, the policy tables
   and the default-policy backfill): rehearse the migration on a copy of the backup from item 2
   **first**, on the VPS, as for T298. The data key never leaves the VPS. Every command runs as
   `ogk` with the service's settings plus **a second `EnvironmentFile` loaded after
   `/etc/ogk/ogk.env`** that overrides only `OGK_DATABASE_PATH` and `OGK_DATA_DIR`.

   Do **not** override them with `-p Environment=OGK_DATA_DIR=...`: in systemd, values from
   `EnvironmentFile=` always win over `Environment=`, so such an override is silently ignored
   and the command would run against the real database. A later `EnvironmentFile=` does
   override an earlier one. Always print the resolved values (step b) before any write.

   ```sh
   REV=<rev>                                   # the new release folder
   BACKUP=$(cat ~/ogk-update-backup.txt)        # the backup from item 2
   # a) private folder (owner ogk, mode 700) and the copy
   REH=$(sudo -u ogk mktemp -d /var/tmp/ogk-rehearsal.XXXXXX)
   sudo -u ogk cp "$BACKUP" "$REH/ogk.sqlite3"
   printf 'OGK_DATABASE_PATH=%s\nOGK_DATA_DIR=%s\n' "$REH/ogk.sqlite3" "$REH" \
     | sudo -u ogk tee "$REH/rehearsal.env" > /dev/null
   RUN="sudo systemd-run --quiet --wait --pipe --collect --uid=ogk --gid=ogk -p EnvironmentFile=/etc/ogk/ogk.env -p EnvironmentFile=$REH/rehearsal.env"
   # b) the override must win: both lines must name the rehearsal folder, not /var/lib/ogk
   $RUN /usr/bin/env | grep -E '^OGK_(DATABASE_PATH|DATA_DIR)='
   # c) before: the current release on the copy (still at the previous head)
   $RUN -p WorkingDirectory=$REH /opt/ogk/current/venv/bin/ogk audit verify
   # d) upgrade the copy with the new release, then again (must be a no-op)
   $RUN -p WorkingDirectory=/opt/ogk/releases/$REV /opt/ogk/releases/$REV/venv/bin/alembic upgrade head
   $RUN -p WorkingDirectory=/opt/ogk/releases/$REV /opt/ogk/releases/$REV/venv/bin/alembic upgrade head
   $RUN -p WorkingDirectory=/opt/ogk/releases/$REV /opt/ogk/releases/$REV/venv/bin/alembic current
   # e) after: the new release on the copy
   $RUN -p WorkingDirectory=$REH /opt/ogk/releases/$REV/venv/bin/ogk audit verify
   # f) the real database is untouched (still at the previous head)
   sudo systemd-run --quiet --wait --pipe --collect --uid=ogk --gid=ogk -p EnvironmentFile=/etc/ogk/ogk.env \
     -p WorkingDirectory=/opt/ogk/current /opt/ogk/current/venv/bin/alembic current
   # g) clean up
   sudo rm -rf "$REH"
   ```

   **Only for the first release that contains User Story 4** (migration 0006, the classification
   dataset v1; task T348): rehearse the same way, steps a) to g) above, with these additions.
   Before d) and after the first upgrade in d), record the database size and the dataset
   revision of the copy, and time the first upgrade (read-only; no write to the copy):

   ```sh
   $RUN /usr/bin/du -b "$REH/ogk.sqlite3"
   $RUN /opt/ogk/releases/$REV/venv/bin/python -c "import os, sqlite3; c = sqlite3.connect('file:' + os.environ['OGK_DATABASE_PATH'] + '?mode=ro', uri=True); print('dataset revision', c.execute(\"SELECT revision FROM system_revisions WHERE name = 'classification'\").fetchone()[0], 'domains', c.execute('SELECT count(*) FROM domain_classifications').fetchone()[0])"
   time $RUN -p WorkingDirectory=/opt/ogk/releases/$REV /opt/ogk/releases/$REV/venv/bin/alembic upgrade head
   ```

   Expected, exactly:

   - **Household chain** (first line of `ogk audit verify`): households, records and breaks the
     same before and after (`breaks: 0`). Migration 0006 writes no household record.
   - **Policy chain** (second line): `breaks: 0` before and after; households checked unchanged;
     records checked grows by exactly **N**, the number of children that have at least one
     ACTIVE device with a policy-state row (one `DATASET_CHANGED` record per such child, however
     many devices it has). A device gets its state row the first time it fetches its policy (or
     when a publish or a time-zone change raises it), so without SQL: N is the number of
     children with a computer that is still ACTIVE (not revoked, not removed) and has fetched
     its policy at least once; the parent's device view shows such a computer with an applied
     revision. The US2 and US3 smoke scripts revoke and remove every device they enrol, so
     **N = 0 if no real computer is enrolled and active**, and then the policy chain's counts are
     unchanged.
   - **Dataset**: revision **0** before and **1** after; domains **0** before and **210** (the v1
     count) after.
   - **Second upgrade**: a no-op (no output beyond the context lines, `alembic current` shows
     `0006 (head)`, and the dataset line and both chains are the same as after the first).
   - **Real database untouched**: step f) still shows the previous head (`0005`).

   Record the counts, sizes and duration (no host, no paths) in section "Migration 0006
   rehearsal" of `docs/evidence/vps-us4.txt`. Any other result: stop, keep the old release.

   **Only for the first release that contains User Story 5** (migration 0007, the activity
   tables; task T367): rehearse the same way, steps a) to g) above, with these additions. Before
   d) and after the first upgrade in d), record the disk, the database size and the two tables
   of the copy, and time the first upgrade (read-only; no write to the copy):

   ```sh
   df -h /var/lib/ogk /var/backups/ogk
   $RUN /usr/bin/du -b "$REH/ogk.sqlite3"
   $RUN /opt/ogk/releases/$REV/venv/bin/python -c "import os, sqlite3; c = sqlite3.connect('file:' + os.environ['OGK_DATABASE_PATH'] + '?mode=ro', uri=True); print([(t, c.execute('SELECT count(*) FROM ' + t).fetchone()[0]) for (t,) in c.execute(\"SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('activity_events', 'event_sync_records') ORDER BY name\")])"
   time $RUN -p WorkingDirectory=/opt/ogk/releases/$REV /opt/ogk/releases/$REV/venv/bin/alembic upgrade head
   ```

   Expected, exactly: both chains of `ogk audit verify` unchanged, with `breaks: 0` (migration
   0007 writes no audit record); the table line `[]` before and
   `[('activity_events', 0), ('event_sync_records', 0)]` after; `alembic current` shows
   `0007 (head)` and the second upgrade is a no-op; step f) still shows `0006`. Record the
   counts, sizes, `df` lines and duration (no host, no paths) in section "Migration 0007
   rehearsal" of `docs/evidence/vps-us5.txt`. Any other result: stop, keep the old release.

   **Only for the first release that contains User Story 6** (migration 0008, the
   `remote_commands` table and the rebuild of `household_audit_records` that allows the
   `COMMAND_ISSUED` action; task T387): rehearse the same way, steps a) to g) above. The rebuild
   copies every household audit record in order and re-creates the table's constraints and both
   immutability triggers, so the household chain must verify **exactly as before**. Before d) and
   after the first upgrade in d), record the disk, the database size, the household record count
   and the integrity checks of the copy, and time the first upgrade (read-only; no write to the
   copy):

   ```sh
   df -h /var/lib/ogk /var/backups/ogk
   $RUN /usr/bin/du -b "$REH/ogk.sqlite3"
   $RUN /opt/ogk/releases/$REV/venv/bin/python -c "import os, sqlite3; c = sqlite3.connect('file:' + os.environ['OGK_DATABASE_PATH'] + '?mode=ro', uri=True); print('household records', c.execute('SELECT count(*) FROM household_audit_records').fetchone()[0], 'triggers', c.execute(\"SELECT count(*) FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'household_audit_records'\").fetchone()[0], 'commands', [c.execute('SELECT count(*) FROM remote_commands').fetchone()[0] for (t,) in c.execute(\"SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'remote_commands'\")], 'integrity', c.execute('PRAGMA integrity_check').fetchone()[0], 'foreign keys', len(c.execute('PRAGMA foreign_key_check').fetchall()))"
   time $RUN -p WorkingDirectory=/opt/ogk/releases/$REV /opt/ogk/releases/$REV/venv/bin/alembic upgrade head
   ```

   Expected, exactly: **both chains** of `ogk audit verify` the same before and after (households
   and records checked unchanged, `breaks: 0`; migration 0008 writes no audit record); the
   household record count the same before and after; `triggers 2` before and after; `commands
   []` before and `commands [0]` after; `integrity ok` and `foreign keys 0` before and after;
   `alembic current` shows `0008 (head)` and the second upgrade is a no-op; step f) still shows
   `0007`. Record the counts, sizes, `df` lines and duration (no host, no paths) in section
   "Migration 0008 rehearsal" of `docs/evidence/vps-us6.txt`. Any other result: stop, keep the
   old release. **No nginx change**: the command routes sit under the existing `/api/v1/`
   location, and commands reach agents over the existing WebSocket and heartbeat.

   Continue only if the household chain's counts are unchanged, the policy chain holds exactly
   one backfill record per live child, both show 0 breaks, the second upgrade is a no-op and the
   real database is still at the previous head. Record the counts (no host, no paths). Also
   install the shared header file and the new site **before** the restart, keeping a copy of
   the old one:

   ```sh
   HOST=api.openguardkids.com   # the current public name
   STAMP=$(date -u +%Y%m%dT%H%M%SZ)
   sudo cp /etc/nginx/sites-available/ogk /etc/nginx/ogk.bak-$STAMP
   sudo install -m 644 /opt/ogk/releases/<rev>/deploy/vps/ogk-proxy-headers.conf /etc/nginx/ogk-proxy-headers.conf
   sed "s/<host>/$HOST/g" /opt/ogk/releases/<rev>/deploy/vps/nginx-ogk.conf | sudo tee /etc/nginx/sites-available/ogk >/dev/null
   sudo nginx -t        # on failure: restore /etc/nginx/ogk.bak-$STAMP and stop
   sudo nginx -T 2>/dev/null | grep -c 'include /etc/nginx/ogk-proxy-headers.conf'   # 2: server and WebSocket
   sudo systemctl reload nginx
   ```

   For the User Story 5 release, install the site the same way (it adds the event-upload
   location with its own flood guard, and a 413 handler that answers `PAYLOAD_TOO_LARGE` in the
   API's error format), and check both after `nginx -t`:

   ```sh
   sudo nginx -T 2>/dev/null | grep -c 'location = /api/v1/device/event-batches'   # 1
   sudo nginx -T 2>/dev/null | grep -c 'ogk_proxy_too_large'                        # 2
   ```

   **Only for the first release that contains User Story 8** (migration 0009, the deletion
   tables, `deletion_journal_state` and the rebuild of `household_audit_records` for the new
   actions; task T424): rehearse the same way, steps a) to g) above, with these additions.
   Before d) and after the first upgrade in d), record the disk, the database size and these
   counts of the copy, and time the first upgrade (read-only; no write to the copy):

   ```sh
   df -h /var/lib/ogk /var/backups/ogk
   $RUN /usr/bin/du -b "$REH/ogk.sqlite3"
   $RUN /opt/ogk/releases/$REV/venv/bin/python -c "import os, sqlite3; c = sqlite3.connect('file:' + os.environ['OGK_DATABASE_PATH'] + '?mode=ro', uri=True); names = ('data_deletion_requests', 'device_deletion_instructions', 'deletion_tombstones'); print('household records', c.execute('SELECT count(*) FROM household_audit_records').fetchone()[0], 'triggers', c.execute(\"SELECT count(*) FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'household_audit_records'\").fetchone()[0], 'privacy tables', [c.execute('SELECT count(*) FROM ' + n).fetchone()[0] for n in names if c.execute(\"SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = ?\", (n,)).fetchone()[0]], 'applied', [r[0] for r in c.execute('SELECT applied_seq FROM deletion_journal_state')] if c.execute(\"SELECT count(*) FROM sqlite_master WHERE name = 'deletion_journal_state'\").fetchone()[0] else None, 'integrity', c.execute('PRAGMA integrity_check').fetchone()[0], 'foreign keys', len(c.execute('PRAGMA foreign_key_check').fetchall()))"
   time $RUN -p WorkingDirectory=/opt/ogk/releases/$REV /opt/ogk/releases/$REV/venv/bin/alembic upgrade head
   $RUN -p WorkingDirectory=$REH /opt/ogk/releases/$REV/venv/bin/ogk privacy journal-status
   ```

   Expected, exactly: **both chains** of `ogk audit verify` the same before and after (migration
   0009 writes no audit record); the household record count the same; `triggers 2` before and
   after; `privacy tables []` and `applied None` before, `privacy tables [0, 0, 0]` and
   `applied [0]` after; `integrity ok` and `foreign keys 0` before and after; `alembic current`
   shows `0009 (head)` and the second upgrade is a no-op; `journal-status` on the copy prints
   `journal entries: 0` and `entries to replay: 0`; step f) still shows `0008`. Record the counts,
   sizes, `df` lines and duration (no host, no paths) in `docs/evidence/vps-us8-rehearsal.txt`.
   Any other result: stop, keep the old release. **No nginx change** (the deletion routes sit
   under `/api/v1/`, instructions reach agents over the existing WebSocket and heartbeat).

   **Only for the first release that contains User Story 10** (migration 0010, the
   `child_requests` table, the `remote_commands.child_request_id` link with its partial unique
   index and CHECK, and the rebuild of `household_audit_records` for the two decision actions;
   task T450): rehearse the same way, steps a) to g) above, with these additions. Before d) and
   after the first upgrade in d), record the disk, the database size and these counts of the
   copy, and time the first upgrade (read-only; no write to the copy):

   ```sh
   df -h /var/lib/ogk /var/backups/ogk
   $RUN /usr/bin/du -b "$REH/ogk.sqlite3"
   $RUN /opt/ogk/releases/$REV/venv/bin/python -c "import os, sqlite3; c = sqlite3.connect('file:' + os.environ['OGK_DATABASE_PATH'] + '?mode=ro', uri=True); has = lambda n: c.execute(\"SELECT count(*) FROM sqlite_master WHERE name = ?\", (n,)).fetchone()[0]; print('sqlite_version', sqlite3.sqlite_version, 'household records', c.execute('SELECT count(*) FROM household_audit_records').fetchone()[0], 'triggers', c.execute(\"SELECT count(*) FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'household_audit_records'\").fetchone()[0], 'requests', [c.execute('SELECT count(*) FROM child_requests').fetchone()[0]] if has('child_requests') else [], 'links', [c.execute('SELECT count(*), count(child_request_id) FROM remote_commands').fetchone()] if any(r[1] == 'child_request_id' for r in c.execute('PRAGMA table_info(remote_commands)')) else [], 'link index', has('uq_remote_commands_child_request_id'), 'integrity', c.execute('PRAGMA integrity_check').fetchone()[0], 'foreign keys', len(c.execute('PRAGMA foreign_key_check').fetchall()))"
   time $RUN -p WorkingDirectory=/opt/ogk/releases/$REV /opt/ogk/releases/$REV/venv/bin/alembic upgrade head
   ```

   After the second upgrade in d), and only on the copy, run the release's check script with
   **the release's own Python** (its `sqlite3` module is the one the service uses, not the
   sqlite3 CLI). It prints that module's `sqlite_version` (about 3.45 on the VPS, 3.53 in
   development), sets `foreign_keys=ON`, takes a real parent, child and device from the copy,
   and inside one transaction that it **rolls back** checks the new column, the unique index (a
   second link is refused), the CHECK (a link on a `LOCK` is refused) and SET NULL (deleting the
   request clears the grant's link); then `integrity_check` and `foreign_key_check`. Counts and
   verdicts only:

   ```sh
   $RUN /opt/ogk/releases/$REV/venv/bin/python /opt/ogk/releases/$REV/scripts/rehearse_0010.py; echo "exit $?"
   # sqlite_version 3.x.y / foreign_keys 1 / four [PASS] lines /
   # rolled back: requests 0 commands +0 / integrity ok / foreign_key_check 0 / exit 0
   ```

   `[FAIL] no device of a live child on the copy` means the copy holds nothing to check with
   (every device row belongs to a deleted child): stop and report; don't enrol a device for it.
   `[REFUSED] …` (exit 2) means the path is not a rehearsal copy: the script refuses anything
   under `/var/lib/ogk` (the live database included) and any database without a
   `rehearsal.env` beside it naming it (step a). Check step b) and the `$RUN` line; never work
   around it.

   Expected, exactly: **both chains** of `ogk audit verify` the same before and after (migration
   0010 writes no audit record); the household record count the same; `triggers 2` before and
   after; `requests []`, `links []` and `link index 0` before; `requests [0]`, `links [(N, 0)]`
   (N the command count, every link NULL) and `link index 1` after; `integrity ok` and
   `foreign keys 0` before and after; `alembic current` shows `0010 (head)` and the second
   upgrade is a no-op; the check script as above with exit 0; step f) still shows `0009`. Record
   the `sqlite_version`, counts, sizes, `df` lines and duration (no host, no paths) in
   `docs/evidence/vps-us10-rehearsal.txt`. Any other result: stop, keep the old release. **No
   nginx change** (the request routes sit under `/api/v1/`; a grant reaches the agent as an
   ordinary command over the existing WebSocket and heartbeat).

4. Stop the app (`sudo systemctl stop ogk`), switch the link
   (`sudo ln -sfn /opt/ogk/releases/<rev> /opt/ogk/current`), and run step 6.
5. Start it again: `sudo systemctl start ogk`.
6. Check it. The readiness path is `/api/v1/health/ready`; `/health/ready` is a 404. From the
   User Story 2 release on, also verify every household's audit hash chains. From the User Story 3
   release on it prints **two lines**, one for the household audit and one for the policy audit
   (counts only), and its exit status is 0 only when every chain of both verifies:

   ```sh
   curl -s https://<host>/api/v1/health/ready      # {"status":"ok"}
   readlink /opt/ogk/current                       # /opt/ogk/releases/<rev>
   sudo systemd-run --quiet --wait --pipe --uid=ogk --gid=ogk      -p EnvironmentFile=/etc/ogk/ogk.env -p WorkingDirectory=/var/lib/ogk      /opt/ogk/current/venv/bin/ogk audit verify
   # household audit: households checked: N, records checked: M, breaks: 0
   # policy audit: households checked: P, records checked: Q, breaks: 0
   ```

   Right after `systemctl start ogk` the readiness call can briefly answer **502** from nginx
   while the app is still starting (seen once on 2026-12-14, US7 update): wait a few seconds and
   retry; only a 502 that persists means a failed start (`systemctl status ogk`).

   On any break, or "could not be read", stop and investigate before parents use the release;
   if the update caused it, roll back as below. Then run the User Story 2 smoke test
   (step 11, `scripts/vps_smoke_us2.py`), from User Story 3 also `scripts/vps_smoke_us3.py`, and
   `ogk audit verify` once more. For the User Story 4 release, also run
   `scripts/vps_smoke_us4.py`, then record `MemoryCurrent` and the database size again. For the
   User Story 5 release, run `scripts/vps_smoke_us5.py` (step 11, "User Story 5 smoke test")
   and `scripts/vps_smoke_us4.py`, count the smoke's sentinel in the service log (0), and record
   `MemoryCurrent`, `MemoryPeak`, the database size and `df -h /var/lib/ogk /var/backups/ogk`
   again, compared with "Disk budget". For the User Story 6 release, run
   `scripts/vps_smoke_us6.py` (step 11, "User Story 6 smoke test"), `scripts/vps_smoke_us5.py`
   and `ogk audit verify` once more, and record `MemoryCurrent`, `MemoryPeak` and the database
   size again.

   For the User Story 8 release, in this order:

   a) the deletion journal and the new jobs (the jobs run once at start, so their lease rows
      exist right after it):

      ```sh
      sudo systemd-run --quiet --wait --pipe --uid=ogk --gid=ogk -p EnvironmentFile=/etc/ogk/ogk.env \
        -p WorkingDirectory=/var/lib/ogk /opt/ogk/current/venv/bin/ogk privacy journal-status
      # journal entries: 0 / pruned through: 0 / database applied sequence: 0 / entries to replay: 0
      sudo systemd-run --quiet --wait --pipe --uid=ogk --gid=ogk -p EnvironmentFile=/etc/ogk/ogk.env \
        /opt/ogk/current/venv/bin/python -c "import os, sqlite3; c = sqlite3.connect('file:' + os.environ['OGK_DATABASE_PATH'] + '?mode=ro', uri=True); print(sorted(n for (n,) in c.execute(\"SELECT name FROM job_leases WHERE name IN ('privacy_deletions', 'revoke_deleted_child_devices', 'purge_deleted_children', 'retention_privacy')\")))"
      # the four names
      ```

   b) the US2 – US7 smokes (none of them creates a deletion) and `ogk audit verify`;
   c) **the rollback window ends here**: decide now whether to roll back to the US7 release
      (the journal is still empty);
   d) only then `scripts/vps_smoke_us8.py` (it creates deletions), then the journal checks:
      its line count grows by 2 per smoke run, and the modes stay as they are:

      ```sh
      sudo sh -c 'wc -l < /var/lib/ogk/journal/deletions.jsonl'
      sudo stat -c '%a %U %n' /var/lib/ogk/journal /var/lib/ogk/journal/deletions.jsonl
      # 700 ogk /var/lib/ogk/journal
      # 600 ogk /var/lib/ogk/journal/deletions.jsonl
      ```

   e) `sudo systemctl restart ogk`, readiness again and `ogk privacy journal-status` (`entries to
      replay: 0`: a normal restart replays nothing), `MemoryCurrent`, `MemoryPeak` and the
      database size.

   For the User Story 10 release, after the checks above:

   a) the new job ran at start, so its lease row exists (it runs hourly):

      ```sh
      sudo systemd-run --quiet --wait --pipe --uid=ogk --gid=ogk -p EnvironmentFile=/etc/ogk/ogk.env         /opt/ogk/current/venv/bin/python -c "import os, sqlite3; c = sqlite3.connect('file:' + os.environ['OGK_DATABASE_PATH'] + '?mode=ro', uri=True); print(sorted(n for (n,) in c.execute(\"SELECT name FROM job_leases WHERE name IN ('expire_child_requests', 'retention_operational', 'privacy_deletions')\")))"
      # the three names
      ```

   b) the US2 – US8 smokes (unchanged; the US8 smoke creates deletions as before) and `ogk audit
      verify`;
   c) `scripts/vps_smoke_us10.py` (synthetic household only), recording the p95 of the list,
      submit and approve routes it prints; then `ogk audit verify` once more,
      `MemoryCurrent`, `MemoryPeak` (US8 peak about 168 MiB) and the database size. The 30-day
      expiry and the 90-day retention can't be waited for: check only that the
      `expire_child_requests` and `retention_operational` lease rows move on later days.

   For the User Story 11 release (usage reports), after the checks above:

   a) **before switching `current`**, run the report benchmark as the `ogk` user. It builds its
      own synthetic 500 000-event database in a private temp folder — it refuses any path under
      `/var/lib/ogk`, so it never touches the live data — times every report under `nice -n 19`,
      and exits non-zero if any p95 exceeds 1 s. A non-zero exit **stops the update**:

      ```sh
      sudo -u ogk env OGK_DATABASE_PATH=/dev/null /opt/ogk/current/venv/bin/python \
        /opt/ogk/current/scripts/bench_reports.py
      echo "exit: $?"   # must be 0; read the printed p95 per report and the peak RSS
      ```

   b) the US2 – US10 smokes (unchanged) and `ogk audit verify`;
   c) `scripts/vps_smoke_us11.py` (synthetic household only), recording the p95 per report type it
      prints; then `MemoryCurrent`, `MemoryPeak` and the database size. The parent and child-view
      bodies are asserted byte-for-byte identical and reading writes no audit record.

7. Roll back by pointing `current` at the previous release, but only if no migration ran; otherwise
   restore the backup taken in item 2.

**From the User Story 8 release on, check the journal first** (the box at the top of this
section): roll back to the US7 release only while it is empty; otherwise roll forward.

**User Story 10 and rollback.** A rollback from the US10 release to the US8 release
(`eccc8834e789`) is allowed **at any time, but only by restoring the pre-update backup** and
pointing `current` back (the steps below). The US8 release replays the deletion journal at every
start, so a deletion made under US10 is applied again to the restored database (US10 adds no
journal entry kind and keeps the journal format). Pointing `current` back **without** the restore
is not possible: the database is then at 0010, which the US8 release doesn't know (not ready).
Requests, decisions and grants written since the backup are lost with the restore.

**User Story 10 BLOCKED_APP (migration 0011) and rollback.** The release that adds
blocked-application reports carries migration `0011_blocked_app_requests`, which rebuilds
`child_requests` to add the `executable` column and the `BLOCKED_APP` request type and
**preserves every `remote_commands.child_request_id` link** across the rebuild (the links are
saved to a temporary table and restored). Back up first (item 2). Record the link count on the
live database **before** the update and again **after**; the two MUST be equal:

```sh
sudo systemd-run --quiet --wait --pipe --uid=ogk --gid=ogk -p EnvironmentFile=/etc/ogk/ogk.env   -p WorkingDirectory=/var/lib/ogk   /opt/ogk/current/venv/bin/python -c "import os, sqlite3; c = sqlite3.connect('file:' + os.environ['OGK_DATABASE_PATH'] + '?mode=ro', uri=True); print('links', c.execute('SELECT count(*) FROM remote_commands WHERE child_request_id IS NOT NULL').fetchone()[0])"
```

After the upgrade, `PRAGMA foreign_key_check` returns no rows, `alembic current` shows
`0011 (head)`, and `ogk audit verify` is unchanged (0011 writes no audit record). Roll back only
by restoring the pre-update backup and pointing `current` back (as for US10 above); **never run
`alembic downgrade` on the VPS** — downgrading 0011 refuses while any `BLOCKED_APP` request
exists, because 0010 cannot hold that type.

**User Story 11 and rollback.** User Story 11 adds **no migration** (reports read the existing
tables) and writes nothing on the read path. Roll back by pointing `current` back at the previous
release (`ee207c7c6f3a`) and restarting; no database restore is needed and the deletion-journal
concern above does not apply, because the update changed no data.

**Never run `alembic downgrade` on the VPS.** From the User Story 2 release on, migration 0003
cannot be downgraded once the application has written any household audit entry: every new entry
uses hash version 2, which revision 0002 cannot verify (research R-14), so the downgrade refuses.
After a US2 release has started, roll back like this, and only like this:

1. Stop the app: `sudo systemctl stop ogk`.
2. Restore the backup taken in item 2, the one made just before this update (step 10 shows how):

   ```sh
   BACKUP=$(cat ~/ogk-update-backup.txt)
   sudo install -o ogk -g ogk -m 600 "$BACKUP" /var/lib/ogk/ogk.sqlite3
   sudo rm -f /var/lib/ogk/ogk.sqlite3-wal /var/lib/ogk/ogk.sqlite3-shm
   ```
3. Point `current` back at the previous release:
   `sudo ln -sfn /opt/ogk/releases/<previous-rev> /opt/ogk/current`.
4. Start it again (`sudo systemctl start ogk`) and repeat the checks of item 6.

Anything written between the update and the rollback is lost with the restore.

The User Story 3 nginx site also works with an older release (the WebSocket path is then a 404
from the app), so a rollback need not touch nginx; to restore it anyway, copy
`/etc/nginx/ogk.bak-<stamp>` back, run `sudo nginx -t`, and reload.

## Changing the public host

Done on 2026-12-10 to move to `api.openguardkids.com`. The app has no host setting on the VPS
(`OGK_ALLOWED_HOSTS` is for cloud staging only), so only DNS, the certificate and the nginx site
change. Every step needs approval; keep the SSH session open throughout.

1. **DNS**: an `A` (and, if used, `AAAA`) record for the new name pointing straight at the
   droplet, **not proxied by a CDN** (see "Client addresses"). Check from your workstation:
   `dig +short <new-name>` shows the droplet's address.
2. **Temporary port-80 block for ACME.** The site answers only the current name; any other name
   on port 80 hits the `default_server` block, which returns 444 (connection closed), so the first
   ACME challenge for the new name fails. Add a temporary block for the new name:

   ```sh
   NEW=api.openguardkids.com
   OLD=<the previous name>
   sudo tee /etc/nginx/sites-enabled/ogk-acme-tmp > /dev/null <<EOF
   server {
       listen 80;
       listen [::]:80;
       server_name $NEW;
       location ^~ /.well-known/acme-challenge/ { root /var/www/html; }
       location / { return 404; }
   }
   EOF
   sudo nginx -t && sudo systemctl reload nginx
   ```

3. **Certificate** for the new name, through the same webroot:

   ```sh
   sudo certbot certonly --webroot -w /var/www/html -d "$NEW" --agree-tos --no-eff-email \
     --register-unsafely-without-email --non-interactive --deploy-hook "systemctl reload nginx"
   ```

4. **Remove the temporary block**: `sudo rm /etc/nginx/sites-enabled/ogk-acme-tmp`.
5. **Regenerate the site** for the new name from the running release, keeping a copy:

   ```sh
   STAMP=$(date -u +%Y%m%dT%H%M%SZ)
   sudo cp /etc/nginx/sites-available/ogk /etc/nginx/ogk.bak-$STAMP
   sed "s/<host>/$NEW/g" /opt/ogk/current/deploy/vps/nginx-ogk.conf | sudo tee /etc/nginx/sites-available/ogk > /dev/null
   sudo nginx -t        # on failure: restore /etc/nginx/ogk.bak-$STAMP and stop
   sudo nginx -T 2>/dev/null | grep -c 'include /etc/nginx/ogk-proxy-headers.conf'   # 2
   sudo systemctl reload nginx
   ```

6. **Delete the old certificate** (its renewal would otherwise keep running and fail):
   `sudo certbot delete --cert-name "$OLD" --non-interactive`.
7. **Renewal**: `sudo certbot renew --dry-run --no-random-sleep-on-renew` must succeed, and
   `/etc/letsencrypt/renewal/$NEW.conf` must name the webroot and the reload hook (step 8 checks).
8. **Checks from your workstation**: the step 8 checks with the new name (`http` → 301, live and
   ready 200, HSTS, TLS 1.0/1.1 refused, 8443 not reachable), then `scripts/vps_smoke_us3.py
   --base https://<new-name>` (one HTTP connection plus one WebSocket through 443).

Agents pin the server's public key (SPKI). The new certificate has a new key, so once real agents
exist, ship them a backup pin for the new key **before** changing the name (SECURITY.md, Key
management). Until then nothing is affected: the simulated agent pins only the policy-signing
key, not the TLS key.

## Maintenance: SSH hardening and old releases (2026-12-13)

The project owner runs these commands; nothing here is automated.

### Refuse root logins over SSH

The drop-in's name sorts before the image's `50-cloud-init.conf`, and for `sshd` the first value
read wins, so this setting is the one that applies:

```sh
printf 'PermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/01-ogk-hardening.conf
sudo chmod 644 /etc/ssh/sshd_config.d/01-ogk-hardening.conf
sudo sshd -t                                   # the whole configuration parses: no output
sudo systemctl reload ssh
sudo sshd -T | grep -i permitrootlogin          # expect: permitrootlogin no
```

**Keep the current session open.** From a second terminal, log in again as the operator account
and run `sudo -v`; only when that works, close the first session. If it fails, delete the drop-in
from the still-open session and reload `ssh`.

### Keep two releases

Keep only the release `current` points to and the one before it in `/opt/ogk/releases`, so a
rollback stays one `ln -sfn` away and the disk budget holds.

```sh
readlink -f /opt/ogk/current                    # the release in use: never delete this one
ls -lt /opt/ogk/releases                        # newest first: the first two stay
sudo rm -rf -- /opt/ogk/releases/<old-rev>      # one explicit name per command, never a glob
ls /opt/ogk/releases                            # two directories remain
df -h /                                         # the disk use after the cleanup
```

Check each `<old-rev>` against the `readlink` output before deleting it.

## Not covered

- Off-host backups.
- Monitoring and alerting.
- Unattended upgrades.
- SSH hardening.
- WebSocket proxying for later stories: nginx would need `Upgrade` handling.
- Raising HSTS beyond one day.
