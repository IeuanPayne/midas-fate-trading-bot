param(
    [string]$Domain = "midas-trading.co.uk www.midas-trading.co.uk",
    [string]$NginxRoot = "C:\nginx",
    [string]$CertDir = "C:/nginx/certs",
    [string]$TargetConfRelativePath = "conf/trading-ui.conf",
    [switch]$SkipReload
)

$ErrorActionPreference = "Stop"

function Resolve-NginxExe {
    param(
        [string]$PreferredRoot
    )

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
        if ($cmd -and $cmd.Source) {
            $candidates += $cmd.Source
        }
    } catch {
    }

    foreach ($candidate in ($candidates | Select-Object -Unique)) {
        if (Test-Path $candidate) {
            return (Resolve-Path $candidate).Path
        }
    }

    return ""
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$sourceConf = Join-Path $repoRoot "deployment\nginx\trading-ui.conf"
$nginxExe = Resolve-NginxExe -PreferredRoot $NginxRoot
if (-not $nginxExe) {
    throw "nginx.exe not found. Install Nginx on Windows and rerun, or pass the correct -NginxRoot. Example root: C:\nginx"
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
$tempConf = Join-Path $env:TEMP ("trading-ui.conf." + [guid]::NewGuid().ToString("N") + ".tmp")
$certDirFs = $CertDir -replace "/", "\"
$certCrt = Join-Path $certDirFs "cloudflare-origin.crt"
$certKey = Join-Path $certDirFs "cloudflare-origin.key"

if (-not (Test-Path $sourceConf)) {
    throw "Source config not found: $sourceConf"
}

Write-Host "Using nginx executable: $nginxExe"
Write-Host "Using nginx root: $NginxRoot"

if (-not (Test-Path $certCrt) -or -not (Test-Path $certKey)) {
    throw "Missing TLS cert files. Expected: $certCrt and $certKey. Create Cloudflare Origin Certificate files and place them there, then rerun."
}

if (-not (Test-Path $targetDir)) {
    New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
}

# Rewrite server_name and cert paths for host-native Windows Nginx install.
$configText = Get-Content -Path $sourceConf -Raw
$configText = [regex]::Replace($configText, "(?m)^\s*server_name\s+.*;", "    server_name $Domain;")
$configText = [regex]::Replace($configText, "(?m)^\s*ssl_certificate\s+.*;", "    ssl_certificate $CertDir/cloudflare-origin.crt;")
$configText = [regex]::Replace($configText, "(?m)^\s*ssl_certificate_key\s+.*;", "    ssl_certificate_key $CertDir/cloudflare-origin.key;")

Set-Content -Path $tempConf -Value $configText -NoNewline -Encoding ascii
Copy-Item -Path $tempConf -Destination $targetConf -Force
Remove-Item -Path $tempConf -Force

if (Test-Path $mainConf) {
    $mainText = Get-Content -Path $mainConf -Raw

    # Ensure hostname hash size is sufficient for multi-name vhosts.
    if ($mainText -match "(?im)^\s*server_names_hash_bucket_size\s+\d+;") {
        $updatedMainText = [regex]::Replace(
            $mainText,
            "(?im)^\s*server_names_hash_bucket_size\s+\d+;",
            "    server_names_hash_bucket_size 128;"
        )
        if ($updatedMainText -ne $mainText) {
            Set-Content -Path $mainConf -Value $updatedMainText -NoNewline -Encoding ascii
            $mainText = $updatedMainText
            Write-Host "Set server_names_hash_bucket_size to 128 in nginx.conf"
        }
    } elseif ($mainText -match "(?is)http\s*\{") {
        $updatedMainText = [regex]::Replace(
            $mainText,
            "(?is)http\s*\{",
            "http {`r`n    server_names_hash_bucket_size 128;",
            1
        )
        Set-Content -Path $mainConf -Value $updatedMainText -NoNewline -Encoding ascii
        $mainText = $updatedMainText
        Write-Host "Added server_names_hash_bucket_size 128 to nginx.conf"
    }

    # Normalize older injected line that breaks on Windows (conf/conf/trading-ui.conf).
    $normalizedMainText = [regex]::Replace($mainText, "(?im)^\s*include\s+conf/trading-ui\.conf;", "    include trading-ui.conf;")
    if ($normalizedMainText -ne $mainText) {
        Set-Content -Path $mainConf -Value $normalizedMainText -NoNewline -Encoding ascii
        $mainText = $normalizedMainText
        Write-Host "Normalized nginx include path to: include trading-ui.conf;"
    }

    if (
        $mainText -notmatch "(?i)include\s+(conf/)?\*\.conf;" -and
        $mainText -notmatch "(?i)include\s+(conf/)?trading-ui\.conf;"
    ) {
            $backupPath = "$mainConf.bak"
            Copy-Item -Path $mainConf -Destination $backupPath -Force

            if ($mainText -match "(?is)http\s*\{") {
                $mainText = [regex]::Replace(
                    $mainText,
                    "(?is)http\s*\{",
                "http {`r`n    include trading-ui.conf;",
                    1
                )
                Set-Content -Path $mainConf -Value $mainText -NoNewline -Encoding ascii
            Write-Host "Updated nginx.conf to include trading-ui.conf (backup: $backupPath)"
            } else {
            Write-Warning "Could not locate http block in nginx.conf. Add this line inside http { }: include trading-ui.conf;"
            }
    }
}

Write-Host "Validating nginx config..."
& $nginxExe -t -p "$NginxRoot\" -c "conf/nginx.conf"
if ($LASTEXITCODE -ne 0) {
    throw "nginx -t failed."
}

if (-not $SkipReload) {
    Write-Host "Reloading nginx..."
    & $nginxExe -s reload -p "$NginxRoot\"
    if ($LASTEXITCODE -ne 0) {
            Write-Host "Reload failed (typically first run). Attempting start..."
        & $nginxExe -p "$NginxRoot\"
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to reload or start nginx."
        }
    }
}

Write-Host "Installed config: $targetConf"
Write-Host "Done. Ensure the UI is running on 127.0.0.1:8081 before testing domain access."
