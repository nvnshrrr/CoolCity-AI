# Step 2: add a NEW IIS website for the subdomain that forwards to the app (run as Administrator).
# Creates only: one app pool and one website, both named in settings.ps1, bound to $Domain only.
# Existing websites, bindings and app pools are not modified.
#
# Usage:
#   .\2-add-iis-site.ps1                          # HTTP only (for a first test)
#   .\2-add-iis-site.ps1 -CertThumbprint ABC123...  # add HTTPS with a certificate already in LocalMachine\My
#   .\2-add-iis-site.ps1 -RedirectHttps             # HTTPS binding already made (e.g. by win-acme): just redirect http to https

param([string]$CertThumbprint = "", [switch]$RedirectHttps)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root "settings.ps1")

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Run PowerShell as Administrator." }
if (-not (Get-Service W3SVC -ErrorAction SilentlyContinue)) { throw "IIS is not installed. See README-DEPLOY.md, section 'Not using IIS'." }
if (-not (Test-Path "$env:windir\System32\inetsrv\rewrite.dll")) { throw "Install the IIS URL Rewrite module first: https://www.iis.net/downloads/microsoft/url-rewrite" }
if (-not (Test-Path "$env:ProgramFiles\IIS\Application Request Routing\requestRouter.dll")) { throw "Install IIS Application Request Routing first: https://www.iis.net/downloads/microsoft/application-request-routing" }
Import-Module WebAdministration

# The app must be running first
try { $null = Invoke-WebRequest "http://127.0.0.1:$Port/api/meta" -UseBasicParsing -TimeoutSec 10 }
catch { throw "The app is not answering on 127.0.0.1:$Port. Run 1-setup-app.ps1 first." }

# Safety: the subdomain must not belong to another site
$sites = @(Get-Website)
$ours = $sites | Where-Object Name -eq $SiteName
$clash = $sites | Where-Object { $_.Name -ne $SiteName -and ($_.bindings.Collection | Where-Object { $_.bindingInformation -like "*:$Domain" }) }
if ($clash) { throw "$Domain is already bound to IIS site '$($clash[0].Name)'. Nothing was changed." }

# 1. ARR proxy switch (server-wide). It only affects sites that have proxy rewrite rules,
#    so sites without such rules behave exactly as before. Left alone if already on.
$proxy = Get-WebConfigurationProperty -PSPath "MACHINE/WEBROOT/APPHOST" -Filter "system.webServer/proxy" -Name "enabled"
if (-not $proxy.Value) {
    Set-WebConfigurationProperty -PSPath "MACHINE/WEBROOT/APPHOST" -Filter "system.webServer/proxy" -Name "enabled" -Value $true
    Write-Host "Turned on ARR proxying (needed for reverse proxy rules)."
} else { Write-Host "ARR proxying was already on; left as is." }

# 2. web.config: optional HTTPS redirect, then forward everything to the app
$siteDir = Join-Path $Root "iis-site"
New-Item -ItemType Directory -Force $siteDir | Out-Null
$redirect = ""
if ($CertThumbprint -or $RedirectHttps) {
    $redirect = @"
        <rule name="CoolCity to HTTPS" stopProcessing="true">
          <match url="(.*)" />
          <conditions><add input="{HTTPS}" pattern="off" /></conditions>
          <action type="Redirect" url="https://{HTTP_HOST}/{R:1}" redirectType="Permanent" />
        </rule>
"@
}
$webConfig = @"
<?xml version="1.0" encoding="UTF-8"?>
<configuration>
  <system.webServer>
    <rewrite>
      <rules>
        <rule name="ACME challenge" stopProcessing="true">
          <match url="^\.well-known/acme-challenge/" />
          <action type="None" />
        </rule>
$redirect        <rule name="CoolCity to app" stopProcessing="true">
          <match url="(.*)" />
          <action type="Rewrite" url="http://127.0.0.1:$Port/{R:1}" />
        </rule>
      </rules>
    </rewrite>
    <httpErrors existingResponse="PassThrough" />
  </system.webServer>
</configuration>
"@
Set-Content -Path (Join-Path $siteDir "web.config") -Value $webConfig -Encoding UTF8

# 3. Own app pool (no .NET needed)
if (-not (Test-Path "IIS:\AppPools\$AppPool")) {
    New-WebAppPool -Name $AppPool | Out-Null
    Set-ItemProperty "IIS:\AppPools\$AppPool" -Name managedRuntimeVersion -Value ""
    Write-Host "Created app pool '$AppPool'."
}
& icacls $siteDir /grant "IIS AppPool\$($AppPool):(OI)(CI)RX" | Out-Null

# 4. Own website, bound to the subdomain only
if (-not $ours) {
    New-Website -Name $SiteName -PhysicalPath $siteDir -ApplicationPool $AppPool -Port 80 -HostHeader $Domain | Out-Null
    Write-Host "Created website '$SiteName' for http://$Domain"
} else { Write-Host "Website '$SiteName' already exists; updated its web.config." }

# 5. Optional HTTPS binding with SNI (does not affect other sites' certificates)
if ($CertThumbprint) {
    $CertThumbprint = $CertThumbprint -replace "\s", ""
    if (-not (Test-Path "Cert:\LocalMachine\My\$CertThumbprint")) { throw "Certificate $CertThumbprint not found in LocalMachine\My." }
    if (-not (Get-WebBinding -Name $SiteName -Protocol https -ErrorAction SilentlyContinue)) {
        New-WebBinding -Name $SiteName -Protocol https -Port 443 -HostHeader $Domain -SslFlags 1
    }
    (Get-WebBinding -Name $SiteName -Protocol https).AddSslCertificate($CertThumbprint, "My")
    Write-Host "HTTPS added for https://$Domain (SNI)."
}

Start-Website -Name $SiteName
Write-Host "`nDone. Open http://$Domain$(if ($CertThumbprint) {' (it redirects to https)'})" -ForegroundColor Green
