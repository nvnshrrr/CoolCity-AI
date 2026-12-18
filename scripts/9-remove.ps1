# Removes CoolCity AI from the server (run as Administrator).
# Deletes only what this package created: its scheduled task, IIS website and app pool.
# The ARR proxy switch is left on, because other sites may rely on it.

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root "settings.ps1")

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task '$TaskName'."
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*$Root*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

if (Get-Service W3SVC -ErrorAction SilentlyContinue) {
    Import-Module WebAdministration
    if (Get-Website -Name $SiteName -ErrorAction SilentlyContinue) { Remove-Website -Name $SiteName; Write-Host "Removed website '$SiteName'." }
    if (Test-Path "IIS:\AppPools\$AppPool") { Remove-WebAppPool -Name $AppPool; Write-Host "Removed app pool '$AppPool'." }
}
Write-Host "Done. You can now delete the folder $Root"
