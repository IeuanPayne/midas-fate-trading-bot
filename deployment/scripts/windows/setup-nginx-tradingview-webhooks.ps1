param(
    [Parameter(Mandatory = $true)]
    [string]$PublicIp,
    [string]$NginxRoot = "C:\nginx",
    [string]$TargetConfRelativePath = "conf/tradingview-webhooks.conf",
    [switch]$SkipReload
)

$ErrorActionPreference = "Stop"

function Resolve-NginxExe {
    param([string]$PreferredRoot)

    $candidates = @()
    if (-not [string]::IsNullOrWhiteSpace($PreferredRoot)) {
        $candidates += (Join-Path $PreferredRoot "nginx.exe")
        $candidates += (Join-Path $PreferredRoot "sbin\nginx.exe")
    }
    $candidates += @(
        "C:\nginx\nginx.exe",
        "C:\Program Files\nginx\nginx.exe",
        "C:\tools\nginx\nginx.exe",
        "C:\ProgramData\chocolatey\bin\nginx.exe"
    )
    try {
        $cmd = Get-Command nginx -ErrorAction Stop
        if ($cmd -and $cmd.Source) { $candidates += $cmd.Source }
    } catch {}

    foreach ($candidate in ($candidates | Select-Object -Unique)) {
        if (Test-Path $candidate) { return (Resolve-Path $candidate).Path }
    }
    return ""
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$sourceConf = Join-Path $repoRoot "deployment\nginx\tradingview-webhooks.conf"
if (-not (Test-Path $sourceConf)) {
    throw "Source config not found: $sourceConf"
}

$nginxExe = Resolve-NginxExe -PreferredRoot $NginxRoot
if (-not $nginxExe) {
    throw "nginx.exe not found. Install Nginx on Windows and rerun, or pass the correct -NginxRoot."
}

$NginxRoot = Split-Path -Parent $nginxExe
if ((Split-Path -Leaf $NginxRoot).ToLowerInvariant() -eq "sbin") {
    $NginxRoot = Split-Path -Parent $NginxRoot
}

$mainConf = Join-Path $NginxRoot "conf\nginx.conf"
if (-not (Test-Path $mainConf)) {
    throw "Could not find conf\nginx.conf under detected Nginx root: $NginxRoot. Pass -NginxRoot to your actual Nginx install root."
}

$targetConf = Join-Path $NginxRoot ($TargetConfRelativePath -replace "/", "\")
$targetDir = Split-Path -Parent $targetConf
if (-not (Test-Path $targetDir)) {
    New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
}

Write-Host "Using nginx executable: $nginxExe"
Write-Host "Using nginx root: $NginxRoot"

$configText = Get-Content -Path $sourceConf -Raw
$configText = $configText -replace "CHANGE_ME_VPS_PUBLIC_IP", $PublicIp

$tempConf = Join-Path $env:TEMP ("tradingview-webhooks.conf." + [guid]::NewGuid().ToString("N") + ".tmp")
Set-Content -Path $tempConf -Value $configText -NoNewline -Encoding ascii
Copy-Item -Path $tempConf -Destination $targetConf -Force
Remove-Item -Path $tempConf -Force
Write-Host "Installed: $targetConf"

$mainText = Get-Content -Path $mainConf -Raw
$includeLine = ($TargetConfRelativePath -replace "^conf/", "")
if (
    $mainText -notmatch "(?i)include\s+(conf/)?\*\.conf;" -and
    $mainText -notmatch [regex]::Escape($includeLine)
) {
    $backupPath = "$mainConf.bak"
    Copy-Item -Path $mainConf -Destination $backupPath -Force
    $mainText = [regex]::Replace($mainText, "(?is)http\s*\{", "http {`r`n    include $includeLine;", 1)
    Set-Content -Path $mainConf -Value $mainText -NoNewline -Encoding ascii
    Write-Host "Added 'include $includeLine;' to nginx.conf (backup: $backupPath)"
}

Write-Host "Validating nginx config..."
& $nginxExe -t -p $NginxRoot

if (-not $SkipReload) {
    Write-Host "Reloading nginx..."
    & $nginxExe -s reload -p $NginxRoot
    Write-Host "Nginx reload complete."
} else {
    Write-Host "Skipping reload due to -SkipReload."
}

Write-Host "Done. TradingView webhook URLs:"
Write-Host "  Main bot:    http://$PublicIp/tradingview/webhook"
1..7 | ForEach-Object { Write-Host "  Strategy $_: http://$PublicIp/tradingview/strategy-$_/webhook" }
