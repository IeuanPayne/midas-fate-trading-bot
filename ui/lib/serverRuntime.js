import fs from 'fs';
import path from 'path';
import { execFileSync } from 'child_process';

export function getProjectRoot() {
    return path.join(process.cwd(), '..');
}

export function getDeploymentEnvPath() {
    return path.join(getProjectRoot(), 'deployment', 'env', '.env.production');
}

export function parseEnvFile(envPath) {
    if (!fs.existsSync(envPath)) {
        return {};
    }

    const text = fs.readFileSync(envPath, 'utf8');
    const result = {};

    for (const rawLine of text.split(/\r?\n/)) {
        const line = rawLine.trim();
        if (!line || line.startsWith('#')) {
            continue;
        }

        const sep = line.indexOf('=');
        if (sep <= 0) {
            continue;
        }

        const key = line.slice(0, sep).trim();
        let value = line.slice(sep + 1).trim();
        if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
            value = value.slice(1, -1);
        }
        result[key] = value;
    }

    return result;
}

export function isBotProcessCommand(command) {
    if (typeof command !== 'string') {
        return false;
    }

    const normalized = command.trim();
    if (!normalized) {
        return false;
    }

    if (/\bgrep\b/i.test(normalized)) {
        return false;
    }

    const tokens = normalized.split(/\s+/).filter(Boolean);
    let cursor = 0;

    // Skip a leading `env` and inline env assignments (for commands like `PYTHONPATH=... python -m ...`).
    if (tokens[cursor] && tokens[cursor].toLowerCase() === 'env') {
        cursor += 1;
    }
    while (tokens[cursor] && /^[A-Za-z_][A-Za-z0-9_]*=.*/.test(tokens[cursor])) {
        cursor += 1;
    }

    const leadingToken = (tokens[cursor] || '').replace(/^['\"]|['\"]$/g, '');
    const looksLikePythonInterpreter = /(?:^|[\\/])(python|python3|py)(?:\d+(?:\.\d+)?)?(?:\.exe)?$/i.test(leadingToken);
    if (!looksLikePythonInterpreter) {
        return false;
    }

    return /(?:^|\s)(?:-m\s+)?trading_bot(?:\.bot)?(?:\/bot\.py)?\b/i.test(normalized) || /(?:^|[\\/])trading_bot[\\/]bot\.py\b/i.test(normalized);
}

export function parsePsEtimeToSeconds(value) {
    if (typeof value !== 'string') {
        return 0;
    }

    const text = value.trim();
    if (!text) {
        return 0;
    }

    let days = 0;
    let clock = text;

    if (text.includes('-')) {
        const [dayPart, timePart] = text.split('-', 2);
        days = Number(dayPart);
        clock = timePart || '';
    }

    const parts = clock.split(':').map((part) => Number(part));
    if (!parts.length || parts.some((part) => Number.isNaN(part))) {
        return 0;
    }

    let hours = 0;
    let minutes = 0;
    let seconds = 0;

    if (parts.length === 3) {
        [hours, minutes, seconds] = parts;
    } else if (parts.length === 2) {
        [minutes, seconds] = parts;
    } else if (parts.length === 1) {
        [seconds] = parts;
    } else {
        return 0;
    }

    if ([days, hours, minutes, seconds].some((part) => Number.isNaN(part) || part < 0)) {
        return 0;
    }

    return (days * 86400) + (hours * 3600) + (minutes * 60) + seconds;
}

function findBotProcessFromPsLines(lines, parseMatch) {
    for (const line of lines) {
        if (line.includes('grep')) {
            continue;
        }

        const parsed = parseMatch(line);
        if (!parsed) {
            continue;
        }

        if (!isBotProcessCommand(parsed.command)) {
            continue;
        }

        return {
            running: true,
            pid: parsed.pid,
            uptimeSeconds: parsed.uptimeSeconds,
            command: parsed.command,
            platform: process.platform,
        };
    }

    return null;
}

function detectProcessLinux() {
    try {
        const gnuOutput = execFileSync('bash', ['-lc', 'ps -eo pid,etimes,command'], { encoding: 'utf8' });
        const gnuLines = gnuOutput.split(/\r?\n/).slice(1).filter(Boolean);
        const gnuResult = findBotProcessFromPsLines(gnuLines, (line) => {
            const match = line.trim().match(/^(\d+)\s+(\d+)\s+(.*)$/);
            if (!match) {
                return null;
            }

            return {
                pid: Number(match[1]),
                uptimeSeconds: Number(match[2]),
                command: match[3],
            };
        });
        if (gnuResult) {
            return gnuResult;
        }
    } catch {
        // Ignore detection failures.
    }

    try {
        const bsdOutput = execFileSync('bash', ['-lc', 'ps -axo pid,etime,command'], { encoding: 'utf8' });
        const bsdLines = bsdOutput.split(/\r?\n/).slice(1).filter(Boolean);
        const bsdResult = findBotProcessFromPsLines(bsdLines, (line) => {
            const match = line.trim().match(/^(\d+)\s+([0-9:-]+)\s+(.*)$/);
            if (!match) {
                return null;
            }

            return {
                pid: Number(match[1]),
                uptimeSeconds: parsePsEtimeToSeconds(match[2]),
                command: match[3],
            };
        });
        if (bsdResult) {
            return bsdResult;
        }
    } catch {
        // Ignore detection failures.
    }

    return {
        running: false,
        pid: null,
        uptimeSeconds: 0,
        command: '',
        platform: process.platform,
    };
}

function detectProcessWindows() {
    try {
        const script = `
$ErrorActionPreference = 'Stop'

$candidates = Get-CimInstance Win32_Process |
    Where-Object {
        $_.CommandLine -and (
            $_.CommandLine -match 'trading_bot\\.bot' -or
            $_.CommandLine -match 'trading_bot[\\\\/]bot\\.py'
        )
    } |
    Select-Object ProcessId, CommandLine

if (-not $candidates) {
    return
}

$results = @()
foreach ($proc in $candidates) {
    $startTime = $null

    try {
        $startTime = (Get-Process -Id $proc.ProcessId -ErrorAction Stop).StartTime
    } catch {
        # Fall back to CIM CreationDate only if StartTime is unavailable.
        try {
            $procById = Get-CimInstance Win32_Process -Filter ("ProcessId = " + $proc.ProcessId) |
                Select-Object -First 1 CreationDate

            if ($procById -and $procById.CreationDate) {
                if ($procById.CreationDate -is [datetime]) {
                    $startTime = $procById.CreationDate
                } else {
                    $startTime = [Management.ManagementDateTimeConverter]::ToDateTime([string]$procById.CreationDate)
                }
            }
        } catch {
            $startTime = $null
        }
    }

    $uptime = 0
    if ($startTime) {
        $uptime = [math]::Max(0, [math]::Floor(((Get-Date) - $startTime).TotalSeconds))
    }

    $results += [PSCustomObject]@{
        ProcessId = $proc.ProcessId
        CommandLine = $proc.CommandLine
        UptimeSeconds = [int]$uptime
    }
}

$results | ConvertTo-Json -Compress
`;
        const output = execFileSync('powershell', ['-NoProfile', '-Command', script], { encoding: 'utf8' }).trim();
        if (!output) {
            throw new Error('No process payload');
        }

        const parsed = JSON.parse(output);
        const processes = Array.isArray(parsed) ? parsed : [parsed];
        const matched = processes.find((proc) => isBotProcessCommand(proc.CommandLine || ''));

        if (!matched) {
            return {
                running: false,
                pid: null,
                uptimeSeconds: 0,
                command: '',
                platform: 'win32',
            };
        }

        const uptimeSeconds = Math.max(0, Number(matched.UptimeSeconds || 0));
        const command = matched.CommandLine || '';

        return {
            running: true,
            pid: Number(matched.ProcessId),
            uptimeSeconds,
            command,
            platform: 'win32',
        };
    } catch {
        return {
            running: false,
            pid: null,
            uptimeSeconds: 0,
            command: '',
            platform: 'win32',
        };
    }
}

export function detectBotProcess() {
    if (process.platform === 'win32') {
        return detectProcessWindows();
    }
    return detectProcessLinux();
}

function readJsonFile(filePath) {
    if (!fs.existsSync(filePath)) {
        return {};
    }
    try {
        return JSON.parse(fs.readFileSync(filePath, 'utf8'));
    } catch {
        return {};
    }
}

function readStateStats(dbPath) {
    if (!dbPath || !fs.existsSync(dbPath)) {
        return { openPositions: 0, totalVolume: 0 };
    }

    try {
        const script = `
import json
import sqlite3
import sys

db_path = sys.argv[1]
conn = sqlite3.connect(db_path)
cur = conn.cursor()
rows = cur.execute('SELECT payload FROM positions').fetchall()
open_positions = len(rows)
total_volume = 0.0
for row in rows:
    payload = json.loads(row[0])
    total_volume += abs(float(payload.get('volume', 0) or 0))
conn.close()
print(json.dumps({'openPositions': open_positions, 'totalVolume': total_volume}))
`;
        const output = execFileSync('python', ['-c', script, dbPath], { encoding: 'utf8' }).trim();
        const parsed = JSON.parse(output);
        return {
            openPositions: Number(parsed.openPositions || 0),
            totalVolume: Number(parsed.totalVolume || 0),
        };
    } catch {
        return { openPositions: 0, totalVolume: 0 };
    }
}

function resolveStateDbPath(envMap, projectRoot) {
    const raw = envMap.MT5_STATE_FILE || 'mt5_trading_state.db';
    if (path.isAbsolute(raw)) {
        return raw;
    }
    return path.join(projectRoot, raw);
}

function toNumber(value, fallback = 0) {
    const num = Number(value);
    return Number.isFinite(num) ? num : fallback;
}

export function buildRuntimeSnapshot() {
    const projectRoot = getProjectRoot();
    const envPath = getDeploymentEnvPath();
    const envMap = parseEnvFile(envPath);
    const processState = detectBotProcess();

    const metricsPath = path.join(projectRoot, 'deployment', 'env', 'dashboard-metrics.json');
    const metrics = readJsonFile(metricsPath);
    const stateDbPath = resolveStateDbPath(envMap, projectRoot);
    const stateStats = readStateStats(stateDbPath);

    const accountBalanceUsd = toNumber(metrics.accountBalanceUsd, toNumber(envMap.DASHBOARD_BALANCE_USD, 0));
    const pnlTodayUsd = toNumber(metrics.pnlTodayUsd, toNumber(envMap.DASHBOARD_PNL_TODAY_USD, 0));
    const pnlTodayPct = toNumber(metrics.pnlTodayPct, toNumber(envMap.DASHBOARD_PNL_TODAY_PCT, 0));
    const exposurePct = toNumber(metrics.exposurePct, toNumber(envMap.DASHBOARD_EXPOSURE_PCT, 0));

    return {
        ...processState,
        stateDbPath,
        accountBalanceUsd,
        pnlTodayUsd,
        pnlTodayPct,
        exposurePct,
        openPositions: stateStats.openPositions,
        totalVolume: stateStats.totalVolume,
        botName: envMap.DASHBOARD_BOT_NAME || 'Trading Bot',
        environment: envMap.DASHBOARD_ENVIRONMENT || 'Live',
        exchange: envMap.DASHBOARD_EXCHANGE || 'MT5',
    };
}