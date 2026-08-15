param(
    [string]$Domain = "midas-trading.co.uk www.midas-trading.co.uk",
    [string]$NginxRoot = "C:\nginx",
    [string]$CertDir = "C:/nginx/certs",
    [string]$TargetConfRelativePath = "conf/trading-ui.conf",
    [switch]$SkipReload
)

$ErrorActionPreference = "Stop"

$scriptPath = Join-Path $PSScriptRoot "windows\setup-nginx-ui.ps1"
if (-not (Test-Path $scriptPath)) {
    throw "Windows setup script not found: $scriptPath"
}

& $scriptPath -Domain $Domain -NginxRoot $NginxRoot -CertDir $CertDir -TargetConfRelativePath $TargetConfRelativePath -SkipReload:$SkipReload
