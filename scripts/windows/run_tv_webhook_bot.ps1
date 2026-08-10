param(
    [string]$RepoPath = "",
    [string]$PythonPath = "",
    [string]$Interval = "15m",
    [string]$StateFile = "mt5_trading_state.db",
    [Alias("Host")]
    [string]$BindHost = "0.0.0.0",
    [int]$Port = 80,
    [string]$Path = "/tradingview/webhook",
    [switch]$SingleRun,
    [int]$RestartDelaySeconds = 30
)

$ErrorActionPreference = "Stop"

$FallbackLogDir = Join-Path $env:ProgramData "TradingBot\logs"
$FallbackLog = Join-Path $FallbackLogDir "tv_webhook_wrapper.log"
$WrapperLog = ""

function Write-WrapperLog {
    param(
        [string]$Message
    )

    $stamp = (Get-Date).ToString("s")
    $line = "[$stamp] $Message"
    $targets = @($WrapperLog, $FallbackLog)

    foreach ($target in $targets) {
        if ([string]::IsNullOrWhiteSpace($target)) {
            continue
        }
        try {
            $targetDir = Split-Path -Parent $target
            if (-not [string]::IsNullOrWhiteSpace($targetDir) -and -not (Test-Path $targetDir)) {
                New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
            }
            Add-Content -Path $target -Value $line
            return
        } catch {
            continue
        }
    }
}

if ([string]::IsNullOrWhiteSpace($RepoPath)) {
    $RepoPath = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
}

if ([string]::IsNullOrWhiteSpace($PythonPath)) {
    $PythonPath = Join-Path $RepoPath ".venv\Scripts\python.exe"
}

$LogDir = Join-Path $RepoPath "logs"
$WrapperLog = Join-Path $LogDir "tv_webhook_wrapper.log"

try {
    Write-WrapperLog "Wrapper preflight: RepoPath=$RepoPath PythonPath=$PythonPath"

    if (-not (Test-Path $PythonPath)) {
        throw "Python executable not found at $PythonPath"
    }

    Set-Location $RepoPath
    $env:PYTHONPATH = $RepoPath

    $mode = if ($SingleRun) { "single-run" } else { "restart-loop" }
    Write-WrapperLog "Wrapper init: mode=$mode RepoPath=$RepoPath PythonPath=$PythonPath Interval=$Interval StateFile=$StateFile Host=$BindHost Port=$Port Path=$Path RestartDelaySeconds=$RestartDelaySeconds"

    while ($true) {
        Write-WrapperLog "Starting TradingView webhook bot"

        $botArgs = @(
            "-m", "trading_bot.bot",
            "--mode", "tv-webhook",
            "--interval", "$Interval",
            "--state-file", "$StateFile",
            "--tv-host", "$BindHost",
            "--tv-port", "$Port",
            "--tv-path", "$Path"
        )

        & $PythonPath @botArgs
        $exitCode = $LASTEXITCODE

        Write-WrapperLog "TradingView webhook bot exited with code $exitCode"

        if ($SingleRun) {
            exit $exitCode
        }

        # Exit cleanly when process exited without error.
        if ($exitCode -eq 0) {
            break
        }

        Write-WrapperLog "Restarting in $RestartDelaySeconds seconds"
        Start-Sleep -Seconds $RestartDelaySeconds
    }

    exit 0
} catch {
    Write-WrapperLog "Wrapper fatal error: $($_.Exception.Message)"
    Write-WrapperLog "Stack: $($_.ScriptStackTrace)"
    exit 1
}
