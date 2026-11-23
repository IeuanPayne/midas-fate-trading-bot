param(
    [Parameter(Mandatory=$true)][string]$Terminal,
    [int]$Limit = 1,
    [int]$StartIndex = 0,
    [ValidateRange(1,1440)][int]$TimeoutMinutes = 60
)
$ErrorActionPreference = 'Stop'
$Terminal = (Resolve-Path $Terminal).Path
$Root = Split-Path $Terminal
$Jobs = @(Import-Csv (Join-Path $PSScriptRoot 'manifest.csv'))
if ($Limit -lt 1) { throw 'Limit must be at least 1.' }
if ($StartIndex -lt 0 -or $StartIndex -ge $Jobs.Count) { throw 'StartIndex is outside the manifest.' }
if (Get-Process terminal -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $Terminal }) {
    throw 'Close the dedicated test terminal first. Do not use the live trading installation.'
}
if (-not (Test-Path (Join-Path $Root 'BATCH_TEST_ONLY.txt'))) {
    throw 'Use a dedicated portable test installation; follow README.md and create BATCH_TEST_ONLY.txt there.'
}
foreach ($Job in $Jobs) {
    if ($Job.spread_points -notmatch '^[1-9][0-9]*$') { throw 'Draft batch: configure broker spreads and regenerate first.' }
    if (-not (Test-Path (Join-Path $Root ('MQL4\Experts\' + $Job.ea + '.ex4')))) { throw ('Compile EA first: ' + $Job.ea) }
}
New-Item -ItemType Directory -Force (Join-Path $Root 'batch_reports') | Out-Null
New-Item -ItemType Directory -Force (Join-Path $Root 'tester') | Out-Null
foreach ($Job in ($Jobs | Select-Object -Skip $StartIndex -First $Limit)) {
    $Name = $Job.name
    $Report = Join-Path $Root ('batch_reports\' + $Name + '.htm')
    if (Test-Path $Report) { throw "Report already exists: $Report. Use a fresh test installation/batch or resume at the next index." }
    Copy-Item (Join-Path $PSScriptRoot "presets\$Name.set") (Join-Path $Root "tester\$Name.set")
    $Config = Join-Path $PSScriptRoot "configs\$Name.ini"
    Write-Host "Testing $Name"
    $Process = Start-Process -FilePath $Terminal -ArgumentList @('/portable', ('"' + $Config + '"')) -WorkingDirectory $Root -PassThru
    if (-not $Process.WaitForExit($TimeoutMinutes * 60000)) {
        throw "Timed out: $Name. Terminal left running for inspection; batch stopped."
    }
    if (-not (Test-Path $Report)) { throw "No report: $Name. Inspect tester logs before continuing." }
    $Text = Get-Content $Report -Raw
    if ($Text -notmatch 'Total net profit' -or $Text -notmatch [regex]::Escape($Job.symbol)) {
        throw "Unexpected report: $Name. Set MT4 to English and inspect the tester log."
    }
    $BarsMatch = [regex]::Match($Text, '(?is)Bars in test</td>\s*<td[^>]*>\s*([\d,]+)')
    $TicksMatch = [regex]::Match($Text, '(?is)Ticks modelled</td>\s*<td[^>]*>\s*([\d,]+)')
    if (-not $BarsMatch.Success -or -not $TicksMatch.Success -or
        [long]($BarsMatch.Groups[1].Value -replace ',', '') -le 0 -or
        [long]($TicksMatch.Groups[1].Value -replace ',', '') -le 0) {
        throw "No usable history in report: $Name. Import M1 history for $($Job.symbol), then rerun this test."
    }
    Copy-Item $Report (Join-Path $PSScriptRoot "reports\$Name.htm")
    $Graph = [IO.Path]::ChangeExtension($Report, '.gif')
    if (Test-Path $Graph) { Copy-Item $Graph (Join-Path $PSScriptRoot "reports\$Name.gif") }
    if (Test-Path (Join-Path $Root 'tester\logs')) {
        Copy-Item (Join-Path $Root 'tester\logs') (Join-Path $PSScriptRoot "reports\${Name}_logs") -Recurse
    }
    [pscustomobject]@{name=$Name;finished_utc=[DateTime]::UtcNow.ToString('o');status='report_created_review_required'} |
        Export-Csv (Join-Path $PSScriptRoot 'completed.csv') -Append -NoTypeInformation
}
