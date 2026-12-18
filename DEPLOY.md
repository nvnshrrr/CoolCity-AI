# Deploy CoolCity AI to a Windows server (IIS) as a subdomain

This is how the live site https://coolcity.orbool.com runs. Change `settings.ps1` for your own domain.

The app gets its **own** subdomain, IIS website, app pool, private Python environment and port.
Nothing that serves your current projects is edited. Every script prints what it does, and
`scripts\0-check-server.ps1` changes nothing at all.

```
visitor -> https://coolcity.orbool.com -> IIS (new site, host binding) -> 127.0.0.1:8765 -> CoolCity AI (Python)
```

## Before you start

1. **Choose the subdomain and port.** Edit `settings.ps1` (default `coolcity.orbool.com`, port `8765`).
2. **DNS:** at the DNS provider for orbool.com, add an **A record** for `coolcity` pointing to the
   server's public IP (the same IP as your other sites, if they are on this server).

## On the server (over RDP)

1. Clone or copy this repository to **`C:\apps\CoolCity-AI`** (not inside a user profile).
2. Install **Python 3.13** (64-bit) from python.org for all users, **without** *Add python.exe to PATH*,
   so the `python` command used by other projects does not change. The scripts find it through the `py` launcher.
3. If IIS does not have them yet, install the two IIS add-ons:
   - URL Rewrite: https://www.iis.net/downloads/microsoft/url-rewrite
   - Application Request Routing 3.0: https://www.iis.net/downloads/microsoft/application-request-routing
4. Open **PowerShell as Administrator** and run:

```powershell
cd C:\apps\CoolCity-AI\scripts
Set-ExecutionPolicy -Scope Process Bypass
.\0-check-server.ps1      # read-only: lists your sites and ports, flags any clash
.\1-setup-app.ps1         # installs the app and starts it on 127.0.0.1:8765 (auto-starts after reboot)
.\2-add-iis-site.ps1      # adds the new IIS site for the subdomain (HTTP)
```

5. Open `http://coolcity.orbool.com`. You should see the Jaipur heat map.

## HTTPS

Pick one:

- **You already have a wildcard certificate** (`*.orbool.com`) in IIS: copy its thumbprint
  (IIS Manager > Server Certificates) and run
  `.\2-add-iis-site.ps1 -CertThumbprint <thumbprint>`.
- **Free Let's Encrypt certificate:** download win-acme (https://www.win-acme.com), run `wacs.exe`,
  choose *Create certificate (default settings)*, pick the **CoolCity AI** site and the
  `coolcity.orbool.com` binding (HTTP validation). It adds the HTTPS binding and renews it automatically.
  Then run `.\2-add-iis-site.ps1 -RedirectHttps` once to add the HTTP-to-HTTPS redirect.
  The site's `web.config` leaves `/.well-known/acme-challenge/` to IIS, so validation and renewals keep working.

The HTTPS binding uses SNI (*Require Server Name Indication*), so other sites' certificates are untouched.

## Why it does not affect your current projects

| What the scripts create | Shared with other projects? |
|---|---|
| Folder `C:\apps\CoolCity-AI` with its own `.venv` | No |
| Scheduled task **CoolCity AI** (runs as SYSTEM, starts at boot, restarts if it stops) | No |
| Port 8765 on 127.0.0.1 only (not opened in the firewall) | No; script 0 checks it is free |
| IIS app pool **CoolCityAI** | No |
| IIS website **CoolCity AI**, bound only to `coolcity.orbool.com` | No; script 2 refuses if the name is taken |
| ARR "enable proxy" switch (server-wide) | Turned on only if off. It affects only sites that have proxy rules, so other sites behave as before |

No firewall rule is added, and existing sites, bindings and `web.config` files are not touched.

## Day to day

- **Logs:** `C:\apps\CoolCity-AI\coolcity.log`
- **Restart the app:** `Stop-ScheduledTask "CoolCity AI"; Start-ScheduledTask "CoolCity AI"`
- **Update the app:** `git pull` (or copy new `app\` and `data\` folders over the old ones), then run `.\1-setup-app.ps1` again.
- **Remove everything:** `.\9-remove.ps1`, then delete the folder.
- **Memory:** about 1 GB while running; one worker is enough for a demo.
- The street map under the heat colours loads from Esri, so the visitor's browser needs internet (it always will).

## Not using IIS

If ports 80/443 are served by nginx or Caddy instead of IIS, run only `0-check-server.ps1` and
`1-setup-app.ps1`, then add a new server block for the subdomain:

```nginx
server {
    listen 80;
    server_name coolcity.orbool.com;
    location / { proxy_pass http://127.0.0.1:8765; proxy_set_header Host $host; }
}
```

Caddy: `coolcity.orbool.com { reverse_proxy 127.0.0.1:8765 }` (gets HTTPS automatically).
