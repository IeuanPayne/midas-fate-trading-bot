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

function parseWindowsCreationDate(raw) {
    if (!raw || raw.length < 14) {
        return null;
    }

    const normalized = raw.replace(/\..*/, '');
    const year = Number(normalized.slice(0, 4));
    const month = Number(normalized.slice(4, 6)) - 1;
    const day = Number(normalized.slice(6, 8));
    const hour = Number(normalized.slice(8, 10));
    const minute = Number(normalized.slice(10, 12));
    const second = Number(normalized.slice(12, 14));

    if ([year, month, day, hour, minute, second].some((v) => Number.isNaN(v))) {
        return null;
    }

    return new Date(Date.UTC(year, month, day, hour, minute, second));
}

function detectProcessLinux() {
    try {
        const output = execFileSync('bash', ['-lc', 'ps -eo pid,etimes,command'], { encoding: 'utf8' });
        const lines = output.split(/\r?\n/).slice(1).filter(Boolean);

        for (const line of lines) {
            if (!line.includes('trading_bot.bot')) {
                continue;
            }
            if (line.includes('grep')) {
                continue;
            }

            const match = line.trim().match(/^(\d+)\s+(\d+)\s+(.*)$/);
            if (!match) {
                continue;
            }

            return {
                running: true,
                pid: Number(match[1]),
                uptimeSeconds: Number(match[2]),
                command: match[3],
                platform: 'linux',
            };
        }
    } catch {
        // Ignore detection failures.
    }

    return {
        running: false,
        pid: null,
        uptimeSeconds: 0,
        command: '',
        platform: 'linux',
    };
}

function detectProcessWindows() {
    try {
        const script = "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'trading_bot\\.bot' } | Select-Object -First 1 ProcessId,CreationDate,CommandLine | ConvertTo-Json -Compress";
        const output = execFileSync('powershell', ['-NoProfile', '-Command', script], { encoding: 'utf8' }).trim();
        if (!output) {
            throw new Error('No process payload');
        }

        const proc = JSON.parse(output);
        const startedAt = parseWindowsCreationDate(proc.CreationDate);
        const uptimeSeconds = startedAt ? Math.max(0, Math.floor((Date.now() - startedAt.getTime()) / 1000)) : 0;

        return {
            running: true,
            pid: Number(proc.ProcessId),
            uptimeSeconds,
            command: proc.CommandLine || '',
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