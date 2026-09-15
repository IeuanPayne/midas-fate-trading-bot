param(
    [string]$RepoPath = "",
    [string]$PythonPath = "",
    [string]$EnvFile = "",
    [string]$Interval = "",
    [string]$StateFile = "",
    [Alias("Host")]
    [string]$BindHost = "",
    [int]$Port = 0,
    [string]$Path = "",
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

if (-not [string]::IsNullOrWhiteSpace($EnvFile) -and -not (Test-Path $EnvFile)) {
    throw "EnvFile not found at $EnvFile"
}

$LogDir = Join-Path $RepoPath "logs"
$WrapperLogSuffix = if (-not [string]::IsNullOrWhiteSpace($EnvFile)) { [IO.Path]::GetFileNameWithoutExtension($EnvFile) } else { "default" }
$WrapperLog = Join-Path $LogDir "tv_webhook_wrapper.$WrapperLogSuffix.log"

try {
    Write-WrapperLog "Wrapper preflight: RepoPath=$RepoPath PythonPath=$PythonPath EnvFile=$EnvFile"

    if (-not (Test-Path $PythonPath)) {
        throw "Python executable not found at $PythonPath"
    }

    Set-Location $RepoPath
    $env:PYTHONPATH = $RepoPath
    if (-not [string]::IsNullOrWhiteSpace($EnvFile)) {
        $env:TRADING_BOT_ENV_FILE = (Resolve-Path $EnvFile).Path
    }

    $mode = if ($SingleRun) { "single-run" } else { "restart-loop" }
    Write-WrapperLog "Wrapper init: mode=$mode RepoPath=$RepoPath PythonPath=$PythonPath EnvFile=$($env:TRADING_BOT_ENV_FILE) Interval=$Interval StateFile=$StateFile Host=$BindHost Port=$Port Path=$Path RestartDelaySeconds=$RestartDelaySeconds"

    while ($true) {
        Write-WrapperLog "Starting TradingView webhook bot"

        # Only pass these as explicit CLI overrides when given; otherwise let
        # trading_bot.config pick them up from EnvFile/.env so each strategy's
        # own settings (port, path, state file, etc.) take effect untouched.
        $botArgs = @("-m", "trading_bot.bot", "--mode", "tv-webhook")
        if (-not [string]::IsNullOrWhiteSpace($Interval)) { $botArgs += @("--interval", "$Interval") }
        if (-not [string]::IsNullOrWhiteSpace($StateFile)) { $botArgs += @("--state-file", "$StateFile") }
        if (-not [string]::IsNullOrWhiteSpace($BindHost)) { $botArgs += @("--tv-host", "$BindHost") }
        if ($Port -gt 0) { $botArgs += @("--tv-port", "$Port") }
        if (-not [string]::IsNullOrWhiteSpace($Path)) { $botArgs += @("--tv-path", "$Path") }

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
