# Step 1: install the Python app and keep it running (run as Administrator).
# Creates only: a .venv folder inside this package, run.cmd, and one scheduled task named in settings.ps1.
# The app listens on 127.0.0.1 only, so it is not reachable from outside until step 2 adds the IIS site.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root "settings.ps1")

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Run PowerShell as Administrator." }

# 1. Python 3.13
$py = $null
try { $py = (& py -3.13 -c "import sys; print(sys.executable)") 2>$null } catch {}
if ($py -and -not (Test-Path ([string]$py).Trim())) { $py = $null }   # py prints "not found" text when 3.13 is missing
if (-not $py) { throw "Python 3.13 not found. Install it from python.org for all users (leave 'Add to PATH' off), then run this again." }
Write-Host "Python: $py"

# 2. Port must be free (or already ours)
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    Write-Host "Stopping the existing '$TaskName' task to update it..."
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*$Root*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Start-Sleep -Seconds 2
}
$busy = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
if ($busy) { throw "Port $Port is used by another program. Choose another port in settings.ps1." }

# 3. Private Python environment for this app only (does not touch other Python installs)
$venvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "Creating .venv ..."
    & $py -m venv (Join-Path $Root ".venv")
}
Write-Host "Installing packages (a few minutes the first time) ..."
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r (Join-Path $Root "requirements.txt") --quiet
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }

# 4. run.cmd: starts the app on 127.0.0.1:$Port, writes a log next to it
$run = @"
@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m uvicorn app.server:app --host 127.0.0.1 --port $Port --workers 1 >> "%~dp0coolcity.log" 2>&1
"@
Set-Content -Path (Join-Path $Root "run.cmd") -Value $run -Encoding ASCII

# 5. Scheduled task: start at boot, run as SYSTEM, restart if it stops
$action    = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$(Join-Path $Root 'run.cmd')`"" -WorkingDirectory $Root
$trigger   = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
             -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
    -Description "CoolCity AI web app on 127.0.0.1:$Port" -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

# 6. Wait until it answers
Write-Host "Starting the app (loading the model takes about 10-30 s) ..."
$ok = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 2
    try { if ((Invoke-WebRequest "http://127.0.0.1:$Port/api/meta" -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200) { $ok = $true; break } } catch {}
}
if ($ok) { Write-Host "`nCoolCity AI is running on http://127.0.0.1:$Port (only this server can reach it). Next: run 2-add-iis-site.ps1" -ForegroundColor Green }
else { Write-Host "`nThe app did not answer. Look at coolcity.log in $Root" -ForegroundColor Red; exit 1 }
