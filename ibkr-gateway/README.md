# IBKR Client Portal Gateway (OKE)

Runs IBKR's Client Portal Gateway (CPAPI v1) in-cluster so `maya-sawa` can read
the account balance. The gateway proxies to `api.ibkr.com` and holds the
authenticated session **in memory** — it is established by a human browser login
and is **not** persisted across pod restarts.

## What this deploys
- `Deployment/ibkr-gw` (1 replica, `Recreate`) on port 5000 (self-signed TLS).
- `Service/ibkr-gw` (ClusterIP) — internal only, no Ingress.
- `maya-sawa` reads it via `IBKR_GATEWAY_URL=https://ibkr-gw:5000` (verify=False).

`root/conf.yaml` allows the pod CIDR (`10.*`) so maya-sawa and the port-forward
localhost can reach it; without that the gateway returns 403.

## Build & deploy
This lives **inside the maya-sawa repo** (`maya-sawa/ibkr-gateway/`) and shares
maya-sawa's Jenkins pipeline — the `Build & Push IBKR Gateway` stage builds this
dir's image (`ghcr.io/vinskao/ibkr-gateway:latest`, build context `ibkr-gateway/`). The
Deploy stage applies and restarts `ibkr-gateway/k8s/deployment.yaml` **only when
`DEPLOY_IBKR_GATEWAY=true`**, because a restart drops the authenticated session.
A normal maya-sawa release leaves the gateway and its login alone. The maya-sawa `.dockerignore` excludes `ibkr-gateway/` so the
12MB vendored runtime doesn't bloat the maya-sawa image context.

Manual fallback (run from the `maya-sawa/` repo root):

```bash
docker build -t ghcr.io/vinskao/ibkr-gateway:latest ibkr-gateway
docker push ghcr.io/vinskao/ibkr-gateway:latest
kubectl apply -f ibkr-gateway/k8s/deployment.yaml
kubectl rollout restart deployment/ibkr-gw -n default
```

## Authenticating the gateway (required after every restart / ~daily)
IBKR has **no headless login** for retail accounts. Each time the session lapses
(hard expiry ~24h, or a pod restart), a human must log in through a browser.

From Windows, double-click `ibkr-gateway\IB登入.cmd` (a desktop shortcut to it works too). It runs the same script as the
command below, keeps the window open and tells you whether the login finished. You still type your IB user name and
password and approve 2FA on your phone: IBKR has no headless login, and the gateway has no public address.

### The button on the website (2026-12-25)
When IB is signed out, the owner sees "登入 IB" on the home page. It opens an `ib-login:` link, which starts the same
script on this computer. Install it once per computer (current user only, no administrator rights; `-Remove` undoes it):

```powershell
powershell -ExecutionPolicy Bypass -File ibkr-gateway\install-button.ps1
```

```mermaid
sequenceDiagram
  actor O as Owner
  participant W as Website (owner only)
  participant P as ib-login-button.cmd on this PC
  participant G as ibkr-gw (no public address)
  O->>W: press 登入 IB
  W->>P: ib-login: link, no parameters
  P->>G: oke-tunnel (phone code the first time)
  P->>O: opens the IB login page
  O->>G: user name, password, approval on the phone
  P->>G: opens the market-data session, closes the tunnel
  loop every 20 s, 12 minutes at most
    W->>W: POST /market/automation/check until IB is connected
  end
```

Why not a login page on the website: a signed-in gateway can place orders, so it stays unreachable from the internet,
and the IB password never passes through our servers.

**開發方法**: the button is `ty-multiverse-frontend/src/scripts/market/ibLogin.ts` (test `tests/market/ibLogin.test.ts`);
the program is `ib-login-button.cmd`, which must never read its arguments, because any website could open an `ib-login:`
link (test `tests/infrastructure/test_ib_login_button.py`). Try the installer with `-WhatIf` first.

The short form, from any terminal on the owner's PC (a one-line `ib-login.cmd` on the PATH; setup in the `ib-login` skill):

```powershell
ib-login
```

The script goes through `oke-tunnel` (one phone code in its own window, none while it stays open), because the bastion's
code prompt has nowhere to appear inside the script's hidden ssh.

Or from a terminal, one step (from the maya-sawa repo root):

```powershell
powershell -ExecutionPolicy Bypass -File ibkr-gateway\login.ps1
```

It opens the tunnel through `oke-node`, opens the login page, waits for your
user name, password and 2FA (typed by you, never stored), opens the market-data
session (`POST /iserver/auth/ssodh/init`) and closes the tunnel, including the
node's `kubectl port-forward`. If the session is already live it just exits.

A browser login alone signs in to the portal (`/sso/validate` answers 200) but
leaves `/iserver/auth/status` at `authenticated:false` until `ssodh/init`.
maya-sawa sends that itself for every new login (`AUTH_TIME`), so the manual
route below also works.

```mermaid
flowchart TD
  T[Every minute: POST /tickle] -.->|keeps it open| C
  C[Every 4 minutes: is the market-data session live?] -->|yes| L[Collect quotes and bars]
  C -->|no| K{Another session competing?<br/>phone app or TWS}
  K -->|yes| N[Leave it alone]
  K -->|no| S{Signed in?}
  S -->|no| P[Page asks for a login]
  S -->|new login| O[Open it at once]
  S -->|same login, it dropped| W[Reopen after 10, 30, 60,<br/>then every 120 minutes]
  O & W --> C
```

Using the IBKR phone app ends this session. Close the app and it comes back
within the wait above; there is no need to sign in again.

IBKR closes the market-data session after five minutes without a call and asks
for [`POST /tickle`](https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/ping-the-server)
about once a minute. Reading the portfolio does not count, so the refresh every
four minutes was not enough: a session reopened at 16:15 was gone by 16:23
(2026-12-25). `_ping_loop` in `services/ibkr_market.py` sends it; a ping neither
signs in nor takes the session back from the phone app.

Manual route:

```bash
# 1. Forward the in-cluster gateway to your machine
kubectl port-forward deployment/ibkr-gw 5000:5000 -n default

# 2. Open it, bypass the self-signed cert warning (type: thisisunsafe),
#    log in with IBKR username/password + 2FA, wait for "Client login succeeds"
open https://localhost:5000

# 3. Confirm the session is live
curl -sk https://localhost:5000/v1/api/portfolio/accounts
```

Within ~4 min maya-sawa's background refresh writes the IBKR snapshot to Redis
and the Account Portfolio card picks it up.

## Operational notes
- If the card shows no IBKR data, check: gateway pod running, session still
  authenticated (`portfolio/accounts` returns JSON not a login redirect), and
  `kubectl logs deployment/maya-sawa` isn't logging "Skipping IBKR merge".
- A pod restart (node drain, redeploy) drops the session — re-run the login.
- Alerting: the two market-analysis routines push a phone notification when the
  IB daily bars fall behind the last closed session, naming `login.ps1`.
- Ending a local `ssh -L ... "kubectl port-forward ..."` does not stop the
  port-forward on the node (no terminal, no hang-up); it keeps node port 5000
  and the next tunnel fails. Clean up with
  `pkill -f '[k]ubectl port-forward deployment/ibkr-gw'`.
- The gateway's upstream answers a POST without a body with HTTP 411.
