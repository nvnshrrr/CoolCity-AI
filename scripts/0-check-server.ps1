# Step 0: READ-ONLY check of the server. Changes nothing.
# Shows what is already running so CoolCity AI does not clash with your current projects.

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root "settings.ps1")

function Write-Ok($m)   { Write-Host "  [OK]   $m" -ForegroundColor Green }
function Write-Warn($m) { Write-Host "  [WARN] $m" -ForegroundColor Yellow }
function Write-Bad($m)  { Write-Host "  [STOP] $m" -ForegroundColor Red }

Write-Host "`nCoolCity AI server check for $Domain (app port $Port)`n" -ForegroundColor Cyan

Write-Host "Python"
$py = $null
try { $py = (& py -3.13 -c "import sys; print(sys.executable)") 2>$null } catch {}
if ($py -and -not (Test-Path ([string]$py).Trim())) { $py = $null }   # py prints "not found" text when 3.13 is missing
if ($py) { Write-Ok "Python 3.13 found: $py" } else { Write-Bad "Python 3.13 not found. Install it from python.org for all users (leave 'Add to PATH' off)." }

Write-Host "`nPorts"
$listen = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue
foreach ($p in 80, 443) {
    $c = $listen | Where-Object LocalPort -eq $p | Select-Object -First 1
    if ($c) {
        $proc = (Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue).ProcessName
        if ($c.OwningProcess -eq 4) { $proc = "System (http.sys, normally IIS)" }
        Write-Host "  Port $p is used by: $proc"
    } else { Write-Host "  Port $p is free" }
}
$mine = $listen | Where-Object LocalPort -eq $Port | Select-Object -First 1
if ($mine) {
    $proc = (Get-Process -Id $mine.OwningProcess -ErrorAction SilentlyContinue).ProcessName
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task -and $task.State -eq "Running") { Write-Ok "Port $Port is used by CoolCity AI itself (already installed)." }
    else { Write-Bad "Port $Port is already used by '$proc'. Pick another port in settings.ps1." }
} else { Write-Ok "Port $Port is free for CoolCity AI." }

Write-Host "`nOther web servers"
$others = Get-Process nginx, caddy, httpd, apache, traefik -ErrorAction SilentlyContinue
if ($others) { Write-Warn ("Found: " + (($others.ProcessName | Sort-Object -Unique) -join ", ") + ". If this serves ports 80/443 instead of IIS, see README-DEPLOY.md, section 'Not using IIS'.") }
else { Write-Ok "No nginx / Caddy / Apache running." }

Write-Host "`nIIS"
$w3 = Get-Service W3SVC -ErrorAction SilentlyContinue
if (-not $w3) { Write-Warn "IIS is not installed." }
else {
    Write-Ok "IIS is installed ($($w3.Status))."
    $sites = $null
    try { Import-Module WebAdministration -ErrorAction Stop; $sites = @(Get-Website -ErrorAction Stop) } catch {}
    if ($null -eq $sites) {
        Write-Warn "Could not read the IIS site list. Run PowerShell as Administrator and run this again."
    } else {
        Write-Host "  Existing websites (these will NOT be changed):"
        $sites | ForEach-Object {
            $b = ($_.bindings.Collection | ForEach-Object { "$($_.protocol) $($_.bindingInformation)" }) -join "; "
            Write-Host ("    - {0} [{1}]  {2}" -f $_.Name, $_.State, $b)
        }
        $ours = $sites | Where-Object Name -eq $SiteName
        $clash = $sites | Where-Object { $_.Name -ne $SiteName -and ($_.bindings.Collection | Where-Object { $_.bindingInformation -like "*:$Domain" }) }
        if ($clash) { Write-Bad "$Domain is already bound to site '$($clash[0].Name)'. Pick a different subdomain." }
        elseif ($ours) { Write-Ok "The '$SiteName' site already exists (installed before)." }
        else { Write-Ok "$Domain is not used by any existing site." }
    }

    if (Test-Path "$env:windir\System32\inetsrv\rewrite.dll") { Write-Ok "URL Rewrite module installed." }
    else { Write-Bad "URL Rewrite module missing. Install: https://www.iis.net/downloads/microsoft/url-rewrite" }
    if (Test-Path "$env:ProgramFiles\IIS\Application Request Routing\requestRouter.dll") { Write-Ok "Application Request Routing (ARR) installed." }
    else { Write-Bad "ARR missing. Install: https://www.iis.net/downloads/microsoft/application-request-routing" }
}

Write-Host "`nDNS"
try {
    $ips = (Resolve-DnsName $Domain -ErrorAction Stop | Where-Object Type -eq "A").IPAddress
    if ($ips) { Write-Ok "$Domain points to $($ips -join ', ')" } else { Write-Warn "$Domain has no A record yet." }
} catch { Write-Warn "$Domain does not resolve yet. Add an A record for it at your DNS provider (pointing to this server's public IP)." }

Write-Host "`nDone. Nothing was changed.`n" -ForegroundColor Cyan
