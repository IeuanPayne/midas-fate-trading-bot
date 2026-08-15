param(
    [string]$RepoRoot = "C:\midas-fate-trading-bot",
    [string]$NginxRoot = "C:\nginx",
    [string]$TaskPrefix = "MidasFate",
    [int]$UiStartDelaySeconds = 20,
    [switch]$RunNow
)

$ErrorActionPreference = "Stop"

$uiTaskName = "$TaskPrefix-UI"
$nginxTaskName = "$TaskPrefix-Nginx"

$pythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $pythonExe)) {
    throw "Python executable not found: $pythonExe"
}

$nginxExe = Join-Path $NginxRoot "nginx.exe"
if (-not (Test-Path $nginxExe)) {
    throw "nginx executable not found: $nginxExe"
}

$uiScript = Join-Path $env:ProgramData "TradingBot\run-ui-server.ps1"
$nginxScript = Join-Path $env:ProgramData "TradingBot\run-nginx.ps1"
$uiScriptDir = Split-Path -Parent $uiScript
if (-not (Test-Path $uiScriptDir)) {
    New-Item -ItemType Directory -Path $uiScriptDir -Force | Out-Null
}

$uiScriptContent = @"
Set-Location "$RepoRoot"
`$env:BOT_UI_HOST = "127.0.0.1"
`$env:BOT_UI_PORT = "8081"
`$existing = Get-CimInstance Win32_Process | Where-Object {
    `$_.Name -ieq "python.exe" -and `$_.CommandLine -match "trading_bot\.ui_server"
}
if (`$existing) {
    exit 0
}
& "$pythonExe" -m trading_bot.ui_server
"@
Set-Content -Path $uiScript -Value $uiScriptContent -Encoding ascii

$nginxScriptContent = @"
`$nginxExe = "$nginxExe"
`$nginxRoot = "$NginxRoot"
`$existing = Get-Process -Name nginx -ErrorAction SilentlyContinue
if (`$existing) {
    & `$nginxExe -s reload -p "`$nginxRoot\\"
    exit 0
}
& `$nginxExe -p "`$nginxRoot\\"
"@
Set-Content -Path $nginxScript -Value $nginxScriptContent -Encoding ascii

$nginxAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$nginxScript`"" -WorkingDirectory $NginxRoot
$uiAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$uiScript`"" -WorkingDirectory $RepoRoot

$nginxTrigger = New-ScheduledTaskTrigger -AtStartup
$uiTrigger = New-ScheduledTaskTrigger -AtStartup
$uiTrigger.Delay = "PT${UiStartDelaySeconds}S"

$nginxPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$uiPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest

$nginxSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 0)
$uiSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 0)
$uiSettings.RestartCount = 999
$uiSettings.RestartInterval = "PT1M"
$uiSettings.DisallowStartIfOnBatteries = $false
$uiSettings.StopIfGoingOnBatteries = $false
$uiSettings.Priority = 7

Register-ScheduledTask -TaskName $nginxTaskName -Action $nginxAction -Trigger $nginxTrigger -Principal $nginxPrincipal -Settings $nginxSettings -Force | Out-Null
Register-ScheduledTask -TaskName $uiTaskName -Action $uiAction -Trigger $uiTrigger -Principal $uiPrincipal -Settings $uiSettings -Force | Out-Null

Write-Host "Registered scheduled tasks:"
Write-Host "- $nginxTaskName"
Write-Host "- $uiTaskName"

if ($RunNow) {
    Start-ScheduledTask -TaskName $nginxTaskName
    Start-ScheduledTask -TaskName $uiTaskName
    Write-Host "Started tasks immediately."
}
