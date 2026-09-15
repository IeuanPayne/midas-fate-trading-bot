param(
    [string]$RepoPath = "C:\midas-fate-trading-bot",
    [string]$TaskPrefix = "MidasFateStrategy",
    [int[]]$Strategies = @(1, 2, 3, 4, 5, 6, 7),
    [int]$StartDelaySeconds = 60
)

$ErrorActionPreference = "Stop"

# Registers one Windows Scheduled Task per strategy (run at system boot), each
# running scripts/windows/run_tv_webhook_bot.ps1 against its own
# deployment/env/strategy-N.env file. All strategies share the same repo
# checkout/.venv but run as fully independent, isolated bot processes (own MT5
# account, own webhook port, own state file, own log file) - see
# deployment/env/strategy-N.env and README.md "Multi-strategy VPS setup".

$wrapperScript = Join-Path $RepoPath "scripts\windows\run_tv_webhook_bot.ps1"
if (-not (Test-Path $wrapperScript)) {
    throw "Wrapper script not found: $wrapperScript"
}

foreach ($n in $Strategies) {
    $envFile = Join-Path $RepoPath "deployment\env\strategy-$n.env"
    if (-not (Test-Path $envFile)) {
        Write-Warning "Skipping strategy $n - env file not found: $envFile"
        continue
    }

    $taskName = "$TaskPrefix-$n"
    $delay = [TimeSpan]::FromSeconds($StartDelaySeconds * $n)
    $delayIso = "PT" + [int]$delay.TotalSeconds + "S"

    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$wrapperScript`" -RepoPath `"$RepoPath`" -EnvFile `"$envFile`"" `
        -WorkingDirectory $RepoPath

    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = $delayIso

    $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Host "Registered task '$taskName' -> EnvFile=$envFile (boot delay=$delayIso)"
}

Write-Host "Done. Start each task now with: Start-ScheduledTask -TaskName '$TaskPrefix-<N>'"
